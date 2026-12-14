import * as cdk from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { AgentHubStack } from "../lib/agent-hub-stack";

describe("AgentHubStack", () => {
  let template: Template;

  beforeAll(() => {
    const app = new cdk.App();
    const stack = new AgentHubStack(app, "TestAgentHubStack", {
      env: { account: "111122223333", region: "ap-northeast-1" },
      cognitoDomainPrefix: "agent-hub-test-domain",
    });
    template = Template.fromStack(stack);
  });

  test("Cognito User Pool でセルフサインアップ無効かつ TOTP MFA 必須であること", () => {
    template.hasResourceProperties("AWS::Cognito::UserPool", {
      AdminCreateUserConfig: {
        AllowAdminCreateUserOnly: true,
      },
      MfaConfiguration: "ON",
      EnabledMfas: ["SOFTWARE_TOKEN_MFA"],
    });
  });

  test("DynamoDB テーブルがオンデマンド・TTL 有効・GSI1 付きであること", () => {
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      TableName: "agent-hub-items",
      BillingMode: "PAY_PER_REQUEST",
      TimeToLiveSpecification: {
        AttributeName: "ttl",
        Enabled: true,
      },
      GlobalSecondaryIndexes: Match.arrayWith([
        Match.objectLike({
          IndexName: "GSI1",
          KeySchema: [
            { AttributeName: "GSI1PK", KeyType: "HASH" },
            { AttributeName: "GSI1SK", KeyType: "RANGE" },
          ],
        }),
      ]),
    });
  });

  test("S3 バケットでパブリックアクセスブロックが全面有効であること", () => {
    template.hasResourceProperties("AWS::S3::Bucket", {
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
  });

  test("CloudFront に厳格 CSP（script-src 'self' 等）が設定されていること", () => {
    const policies = template.findResources(
      "AWS::CloudFront::ResponseHeadersPolicy"
    );
    const values = Object.values(policies);
    expect(values.length).toBeGreaterThanOrEqual(1);

    const csp =
      values[0].Properties.ResponseHeadersPolicyConfig.SecurityHeadersConfig
        .ContentSecurityPolicy.ContentSecurityPolicy;
    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("script-src 'self'");
    expect(csp).toContain("img-src 'self' data: https:");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("https://*.execute-api.ap-northeast-1.amazonaws.com");
  });

  test("API Gateway HTTP API の CORS でワイルドカード '*' が許可されていないこと", () => {
    const apis = template.findResources("AWS::ApiGatewayV2::Api");
    const values = Object.values(apis);
    expect(values.length).toBe(1);

    const allowOrigins: unknown[] =
      values[0].Properties.CorsConfiguration.AllowOrigins;
    expect(allowOrigins.length).toBe(1);
    expect(allowOrigins).not.toContain("*");
  });

  test("CloudWatch Logs の保持期間（14日）が API/Authorizer 双方に設定されていること", () => {
    template.resourcePropertiesCountIs(
      "AWS::Logs::LogGroup",
      { RetentionInDays: 14 },
      2
    );
  });

  test("/web/{proxy+} と /agent/{proxy+} のルートおよび Authorizer が定義されていること", () => {
    for (const method of ["GET", "POST", "PUT", "DELETE"]) {
      template.hasResourceProperties("AWS::ApiGatewayV2::Route", {
        RouteKey: `${method} /web/{proxy+}`,
        AuthorizationType: "JWT",
      });
      template.hasResourceProperties("AWS::ApiGatewayV2::Route", {
        RouteKey: `${method} /agent/{proxy+}`,
        AuthorizationType: "CUSTOM",
      });
    }
  });

  test("WebDeployment が prune: false かつ個別デプロイ用 Outputs が出力されること", () => {
    template.hasResourceProperties("Custom::CDKBucketDeployment", {
      Prune: false,
    });
    template.hasOutput("WebBucketName", {});
    template.hasOutput("DistributionId", {});
  });

  test("API Lambda に PWA バンドル用の最小権限（apps/* S3 と CloudFront Invalidation）が付与されていること", () => {
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "app.lambda_handler",
      Environment: {
        Variables: Match.objectLike({
          TABLE_NAME: Match.anyValue(),
          WEB_BUCKET_NAME: Match.anyValue(),
          DISTRIBUTION_ID: Match.anyValue(),
          AGENT_TOKENS_PARAM_NAME: "/agent-hub/agent-tokens",
          PERMISSION_CACHE_TTL_SECONDS: "360",
        }),
      },
    });
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "authorizer.lambda_handler",
      Environment: {
        Variables: Match.objectLike({
          AGENT_TOKENS_PARAM_NAME: "/agent-hub/agent-tokens",
          TOKEN_CACHE_TTL_SECONDS: "60",
        }),
      },
    });
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: "s3:ListBucket",
            Condition: {
              StringLike: {
                "s3:prefix": ["apps/*"],
              },
            },
          }),
          Match.objectLike({
            Action: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
          }),
          Match.objectLike({
            Effect: "Deny",
            Action: ["s3:PutObject", "s3:DeleteObject"],
          }),
          Match.objectLike({
            Action: "cloudfront:CreateInvalidation",
          }),
          Match.objectLike({
            Action: ["ssm:GetParameter", "ssm:PutParameter"],
            Resource:
              "arn:aws:ssm:ap-northeast-1:111122223333:parameter/agent-hub/agent-tokens",
          }),
          Match.objectLike({
            Action: ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"],
            Condition: {
              StringEquals: {
                "kms:ViaService": "ssm.ap-northeast-1.amazonaws.com",
              },
            },
          }),
        ]),
      },
    });
  });
});
