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
    expect(values[0].Properties.CorsConfiguration.AllowMethods).toContain("PATCH");
  });

  test("CloudWatch Logs の保持期間（14日）が API/Authorizer/PushSender に設定されていること", () => {
    template.resourcePropertiesCountIs(
      "AWS::Logs::LogGroup",
      { RetentionInDays: 14 },
      3
    );
  });

  test("/web/{proxy+} と /agent/{proxy+} のルートおよび Authorizer が定義されていること", () => {
    for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE"]) {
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
          VAPID_PUBLIC_KEY_PARAM_NAME: "/agent-hub/vapid-public-key",
          VAPID_CACHE_TTL_SECONDS: "300",
          PUSH_SENDER_FUNCTION_NAME: Match.anyValue(),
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
            Action: "lambda:InvokeFunction",
          }),
          Match.objectLike({
            Action: "ssm:GetParameter",
            Resource:
              "arn:aws:ssm:ap-northeast-1:111122223333:parameter/agent-hub/vapid-public-key",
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

    // ApiFunction は秘密鍵入り VAPID パラメータ（/agent-hub/vapid-keys）への権限を持たないこと
    const policies = template.findResources("AWS::IAM::Policy");
    const apiPolicy = Object.entries(policies).find(([logicalId]) =>
      logicalId.includes("ApiFunctionServiceRoleDefaultPolicy")
    );
    expect(apiPolicy).toBeDefined();
    const apiStatements: Array<{ Resource?: unknown }> =
      apiPolicy![1].Properties.PolicyDocument.Statement;
    const serializedApiStatements = JSON.stringify(apiStatements);
    expect(serializedApiStatements).not.toContain("parameter/agent-hub/vapid-keys");
  });

  test("Web Push 送信 Node.js Lambda（ARM64・最小権限）と VAPID 2 パラメータ出力が構成されていること", () => {
    template.hasResourceProperties("AWS::Lambda::Function", {
      Runtime: "nodejs24.x",
      Architectures: ["arm64"],
      Handler: "index.handler",
      Environment: {
        Variables: {
          VAPID_PARAM_NAME: "/agent-hub/vapid-keys",
          VAPID_CACHE_TTL_SECONDS: "300",
        },
      },
    });
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: "ssm:GetParameter",
            Resource:
              "arn:aws:ssm:ap-northeast-1:111122223333:parameter/agent-hub/vapid-keys",
          }),
          Match.objectLike({
            Action: "kms:Decrypt",
            Condition: {
              StringEquals: {
                "kms:ViaService": "ssm.ap-northeast-1.amazonaws.com",
              },
            },
          }),
        ]),
      },
    });
    template.hasOutput("VapidKeysParamName", {
      Value: "/agent-hub/vapid-keys",
    });
    template.hasOutput("VapidPublicKeyParamName", {
      Value: "/agent-hub/vapid-public-key",
    });
  });

  test("vapidParamName / vapidPublicKeyParamName props の上書きと不正値バリデーションが機能すること", () => {
    const customApp = new cdk.App();
    const customStack = new AgentHubStack(customApp, "TestCustomVapidStack", {
      env: { account: "111122223333", region: "ap-northeast-1" },
      cognitoDomainPrefix: "agent-hub-custom-vapid",
      vapidParamName: "/custom/vapid-keys",
      vapidPublicKeyParamName: "/custom/vapid-public-key",
    });
    const customTemplate = Template.fromStack(customStack);
    customTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "index.handler",
      Environment: {
        Variables: {
          VAPID_PARAM_NAME: "/custom/vapid-keys",
          VAPID_CACHE_TTL_SECONDS: "300",
        },
      },
    });
    customTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "app.lambda_handler",
      Environment: {
        Variables: Match.objectLike({
          VAPID_PUBLIC_KEY_PARAM_NAME: "/custom/vapid-public-key",
        }),
      },
    });
    customTemplate.hasOutput("VapidKeysParamName", {
      Value: "/custom/vapid-keys",
    });
    customTemplate.hasOutput("VapidPublicKeyParamName", {
      Value: "/custom/vapid-public-key",
    });

    // 空文字・先頭 '/' なし・ワイルドカード・末尾 '/'・空セグメント・相対パス・空白・同一パラメータ名は拒否
    for (const badProps of [
      { vapidParamName: "" },
      { vapidParamName: "no-leading-slash" },
      { vapidParamName: "/" },
      { vapidParamName: "/agent-hub/*" },
      { vapidParamName: "/agent-hub/vapid-?" },
      { vapidParamName: "/agent-hub/vapid-keys/" },
      { vapidParamName: "/agent-hub//vapid-keys" },
      { vapidParamName: "/agent-hub/../other" },
      { vapidParamName: "/agent-hub/./other" },
      { vapidParamName: "/agent-hub/vapid keys" },
      { vapidPublicKeyParamName: "" },
      { vapidPublicKeyParamName: "no-leading-slash" },
      { vapidPublicKeyParamName: "/agent-hub/*" },
      { vapidPublicKeyParamName: "/agent-hub/vapid-public-key/" },
      { agentTokensParamName: "/agent-hub/*" },
      { agentTokensParamName: "/agent-hub/agent-tokens/" },
      {
        vapidParamName: "/same/param",
        vapidPublicKeyParamName: "/same/param",
      },
    ]) {
      const badApp = new cdk.App();
      expect(
        () =>
          new AgentHubStack(badApp, "BadVapidStack", {
            env: { account: "111122223333", region: "ap-northeast-1" },
            cognitoDomainPrefix: "agent-hub-bad-vapid",
            ...badProps,
          })
      ).toThrow();
    }
  });
});

describe("AgentHubStack (CloudFront Signed Cookies 有効時)", () => {
  let template: Template;

  // テスト用のダミー RSA 公開鍵 PEM（構文確認のみ・実運用鍵ではない）
  const dummyPublicKeyPem = [
    "-----BEGIN PUBLIC KEY-----",
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAtestdummykeyforcdk01",
    "-----END PUBLIC KEY-----",
  ].join("\n");

  beforeAll(() => {
    const app = new cdk.App();
    const stack = new AgentHubStack(app, "TestSignedCookiesStack", {
      env: { account: "111122223333", region: "ap-northeast-1" },
      cognitoDomainPrefix: "agent-hub-test-signed",
      cloudfrontPublicKeyPem: dummyPublicKeyPem,
    });
    template = Template.fromStack(stack);
  });

  test("CloudFront PublicKey・KeyGroup と /apps/* の TrustedKeyGroups・403 カスタムエラーが構成されること", () => {
    template.resourceCountIs("AWS::CloudFront::PublicKey", 1);
    template.resourceCountIs("AWS::CloudFront::KeyGroup", 1);

    template.hasResourceProperties("AWS::CloudFront::Distribution", {
      DistributionConfig: {
        CacheBehaviors: Match.arrayWith([
          Match.objectLike({
            PathPattern: "/apps/*",
            TrustedKeyGroups: Match.arrayWith([
              Match.objectLike({
                Ref: Match.stringLikeRegexp("AppsSigningKeyGroup"),
              }),
            ]),
          }),
          Match.objectLike({
            PathPattern: "/web/auth/session",
          }),
        ]),
        CustomErrorResponses: Match.arrayWith([
          Match.objectLike({
            ErrorCode: 403,
            ResponseCode: 403,
            ResponsePagePath: "/auth/login/index.html",
            ErrorCachingMinTTL: 0,
          }),
        ]),
      },
    });
  });

  test("API Lambda に CloudFront 署名用の環境変数と SSM 秘密鍵 GetParameter 権限が付与されること", () => {
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "app.lambda_handler",
      Environment: {
        Variables: Match.objectLike({
          CLOUDFRONT_DOMAIN: Match.anyValue(),
          CLOUDFRONT_KEY_PAIR_ID: Match.anyValue(),
          CLOUDFRONT_SIGNING_KEY_PARAM_NAME: "/agent-hub/cloudfront-signing-key",
          CLOUDFRONT_COOKIE_TTL_SECONDS: "2592000",
        }),
      },
    });

    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: "ssm:GetParameter",
            Resource:
              "arn:aws:ssm:ap-northeast-1:111122223333:parameter/agent-hub/cloudfront-signing-key",
          }),
        ]),
      },
    });

    template.hasOutput("CloudFrontAuthEnabled", { Value: "true" });
    template.hasOutput("CloudFrontKeyPairId", {});
    template.hasOutput("CloudFrontSigningKeyParamName", {});
  });
});
