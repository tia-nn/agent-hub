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

  test("CloudWatch Logs の保持期間（14日）が API/Authorizer/Batch すべてに設定されていること", () => {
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

  test("BatchConstruct が既定 DISABLED・最小権限・DynamoDB 権限なしで構成されること", () => {
    // BatchFunction: Python 3.13 ARM64 / 512MB / 300s、resultAppSlug 未指定のため環境変数なし
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "batch_probe.lambda_handler",
      Runtime: "python3.13",
      Architectures: ["arm64"],
      MemorySize: 512,
      Timeout: 300,
      Environment: Match.absent(),
    });

    // EventBridge Scheduler: 既定 DISABLED / Asia/Tokyo / cron(30 5 * * ? *) / FlexibleTimeWindow OFF
    template.hasResourceProperties("AWS::Scheduler::Schedule", {
      Name: "agent-hub-batch-probe",
      State: "DISABLED",
      ScheduleExpression: "cron(30 5 * * ? *)",
      ScheduleExpressionTimezone: "Asia/Tokyo",
      FlexibleTimeWindow: {
        Mode: "OFF",
      },
      Target: Match.objectLike({
        Input: JSON.stringify({ job_id: "scheduled-probe", targets: [] }),
        RetryPolicy: {
          MaximumRetryAttempts: 0,
          MaximumEventAgeInSeconds: 300,
        },
      }),
    });

    // Scheduler ロール: scheduler.amazonaws.com が SourceAccount/SourceArn 条件付きで Assume し、対象 Lambda の InvokeFunction のみ許可
    const roles = template.findResources("AWS::IAM::Role");
    const schedulerRoleEntry = Object.entries(roles).find(([logicalId]) =>
      logicalId.includes("BatchSchedulerRole")
    );
    expect(schedulerRoleEntry).toBeDefined();
    const [schedulerRoleLogicalId, schedulerRoleResource] = schedulerRoleEntry!;
    expect(
      schedulerRoleResource.Properties.AssumeRolePolicyDocument.Statement
    ).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          Action: "sts:AssumeRole",
          Effect: "Allow",
          Principal: { Service: "scheduler.amazonaws.com" },
          Condition: {
            StringEquals: {
              "aws:SourceAccount": "111122223333",
              "aws:SourceArn": {
                "Fn::Join": [
                  "",
                  [
                    "arn:",
                    { Ref: "AWS::Partition" },
                    ":scheduler:ap-northeast-1:111122223333:schedule/default/agent-hub-batch-probe",
                  ],
                ],
              },
            },
          },
        }),
      ])
    );

    const policies = template.findResources("AWS::IAM::Policy");
    const schedulerPolicies = Object.values(policies).filter((pol) =>
      (pol.Properties.Roles ?? []).some(
        (r: { Ref?: string }) => r.Ref === schedulerRoleLogicalId
      )
    );
    expect(schedulerPolicies.length).toBe(1);
    expect(schedulerPolicies[0].Properties.PolicyDocument.Statement).toEqual([
      expect.objectContaining({
        Action: "lambda:InvokeFunction",
        Effect: "Allow",
      }),
    ]);

    // resultAppSlug 未指定時、BatchFunction のロールに DynamoDB 権限が付与されていないこと
    const batchRoleEntry = Object.entries(roles).find(([logicalId]) =>
      logicalId.includes("BatchFunctionServiceRole")
    );
    expect(batchRoleEntry).toBeDefined();
    const [batchRoleLogicalId] = batchRoleEntry!;
    const batchPolicies = Object.values(policies).filter((pol) =>
      (pol.Properties.Roles ?? []).some(
        (r: { Ref?: string }) => r.Ref === batchRoleLogicalId
      )
    );
    for (const pol of batchPolicies) {
      for (const stmt of pol.Properties.PolicyDocument.Statement) {
        const actions = Array.isArray(stmt.Action) ? stmt.Action : [stmt.Action];
        expect(
          actions.some((a: string) => a.toLowerCase().startsWith("dynamodb:"))
        ).toBe(false);
      }
    }

    template.hasOutput("BatchFunctionName", {});
    template.hasOutput("BatchScheduleName", { Value: "agent-hub-batch-probe" });
    template.hasOutput("BatchScheduleState", { Value: "DISABLED" });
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

describe("AgentHubStack (BatchConstruct オプション指定時)", () => {
  let template: Template;

  beforeAll(() => {
    const app = new cdk.App();
    const stack = new AgentHubStack(app, "TestBatchEnabledStack", {
      env: { account: "111122223333", region: "ap-northeast-1" },
      cognitoDomainPrefix: "agent-hub-test-batch",
      batchScheduleName: "custom-batch-probe",
      batchScheduleExpression: "rate(1 day)",
      batchScheduleEnabled: true,
      batchScheduleInput: {
        job_id: "daily-poc",
        targets: [{ name: "sample", url: "https://example.com/" }],
      },
      batchResultAppSlug: "batch-probe-poc",
    });
    template = Template.fromStack(stack);
  });

  test("resultAppSlug 指定時に環境変数と LeadingKeys 条件付き PutItem 権限が付与されること", () => {
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "batch_probe.lambda_handler",
      Environment: {
        Variables: {
          RESULT_APP_SLUG: "batch-probe-poc",
          TABLE_NAME: Match.anyValue(),
        },
      },
    });

    const roles = template.findResources("AWS::IAM::Role");
    const batchRoleEntry = Object.entries(roles).find(([logicalId]) =>
      logicalId.includes("BatchFunctionServiceRole")
    );
    expect(batchRoleEntry).toBeDefined();
    const [batchRoleLogicalId] = batchRoleEntry!;

    const policies = template.findResources("AWS::IAM::Policy");
    const batchPolicies = Object.values(policies).filter((pol) =>
      (pol.Properties.Roles ?? []).some(
        (r: { Ref?: string }) => r.Ref === batchRoleLogicalId
      )
    );
    expect(batchPolicies.length).toBe(1);
    expect(batchPolicies[0].Properties.PolicyDocument.Statement).toEqual([
      expect.objectContaining({
        Action: "dynamodb:PutItem",
        Effect: "Allow",
        Condition: {
          "ForAllValues:StringEquals": {
            "dynamodb:LeadingKeys": ["APP#batch-probe-poc"],
          },
        },
      }),
    ]);

    template.hasResourceProperties("AWS::Scheduler::Schedule", {
      Name: "custom-batch-probe",
      State: "ENABLED",
      ScheduleExpression: "rate(1 day)",
      ScheduleExpressionTimezone: "Asia/Tokyo",
      Target: Match.objectLike({
        Input: JSON.stringify({
          job_id: "daily-poc",
          targets: [{ name: "sample", url: "https://example.com/" }],
        }),
        RetryPolicy: {
          MaximumRetryAttempts: 0,
          MaximumEventAgeInSeconds: 300,
        },
      }),
    });

    // scheduleName 変更時に BatchSchedulerRole の aws:SourceArn も追随すること
    const schedulerRoleEntry = Object.entries(roles).find(([logicalId]) =>
      logicalId.includes("BatchSchedulerRole")
    );
    expect(schedulerRoleEntry).toBeDefined();
    expect(
      schedulerRoleEntry![1].Properties.AssumeRolePolicyDocument.Statement
    ).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          Condition: {
            StringEquals: {
              "aws:SourceAccount": "111122223333",
              "aws:SourceArn": {
                "Fn::Join": [
                  "",
                  [
                    "arn:",
                    { Ref: "AWS::Partition" },
                    ":scheduler:ap-northeast-1:111122223333:schedule/default/custom-batch-probe",
                  ],
                ],
              },
            },
          },
        }),
      ])
    );

    template.hasOutput("BatchScheduleName", { Value: "custom-batch-probe" });
    template.hasOutput("BatchScheduleState", { Value: "ENABLED" });
  });

  test("不正な batchResultAppSlug および予約スラッグ hub を指定すると例外が送出されること", () => {
    for (const badSlug of [
      "",
      "hub",
      "Invalid_Slug",
      "-leading-hyphen",
      "a".repeat(65),
    ]) {
      const app = new cdk.App();
      expect(
        () =>
          new AgentHubStack(app, "BadBatchSlugStack", {
            env: { account: "111122223333", region: "ap-northeast-1" },
            cognitoDomainPrefix: "agent-hub-test-bad-slug",
            batchResultAppSlug: badSlug,
          })
      ).toThrow(/resultAppSlug/);
    }
  });

  test("不正な batchScheduleExpression・scheduleInput サイズ超過・有効化時 targets 空を拒否すること", () => {
    for (const badExpr of ["", "every 5 minutes", "cron()", "invalid(1 day)"]) {
      const app = new cdk.App();
      expect(
        () =>
          new AgentHubStack(app, "BadScheduleExprStack", {
            env: { account: "111122223333", region: "ap-northeast-1" },
            cognitoDomainPrefix: "agent-hub-test-bad-expr",
            batchScheduleExpression: badExpr,
          })
      ).toThrow(/scheduleExpression/);
    }

    // 16KB を超える scheduleInput は拒否されること
    {
      const app = new cdk.App();
      expect(
        () =>
          new AgentHubStack(app, "HugeScheduleInputStack", {
            env: { account: "111122223333", region: "ap-northeast-1" },
            cognitoDomainPrefix: "agent-hub-test-huge-input",
            batchScheduleInput: {
              job_id: "huge",
              padding: "x".repeat(17 * 1024),
            },
          })
      ).toThrow(/scheduleInput/);
    }

    // batchScheduleEnabled=true で targets が空または省略（他ペイロードキーなし）は拒否されること
    for (const badInput of [
      undefined,
      { job_id: "empty", targets: [] },
      { job_id: "missing-targets" },
      {},
    ]) {
      const app = new cdk.App();
      expect(
        () =>
          new AgentHubStack(app, "EmptyEnabledTargetsStack", {
            env: { account: "111122223333", region: "ap-northeast-1" },
            cognitoDomainPrefix: "agent-hub-test-empty-targets",
            batchScheduleEnabled: true,
            batchScheduleInput: badInput,
          })
      ).toThrow(/scheduleEnabled/);
    }

    // 将来の別形式ペイロード（targets 以外の対象指定キーあり）は batchScheduleEnabled=true でも許可されること
    {
      const app = new cdk.App();
      const stack = new AgentHubStack(app, "FuturePayloadEnabledStack", {
        env: { account: "111122223333", region: "ap-northeast-1" },
        cognitoDomainPrefix: "agent-hub-test-future-payload",
        batchScheduleEnabled: true,
        batchScheduleInput: {
          job_id: "future-master",
          target_source: "ddb:sites-master",
        },
      });
      Template.fromStack(stack).hasResourceProperties(
        "AWS::Scheduler::Schedule",
        { State: "ENABLED" }
      );
    }
  });
});
