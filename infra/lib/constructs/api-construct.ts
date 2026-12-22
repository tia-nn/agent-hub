import * as path from "path";
import { Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import * as apigwv2 from "aws-cdk-lib/aws-apigatewayv2";
import * as authorizers from "aws-cdk-lib/aws-apigatewayv2-authorizers";
import * as integrations from "aws-cdk-lib/aws-apigatewayv2-integrations";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import { Construct } from "constructs";

export interface ApiConstructProps {
  readonly table: dynamodb.ITable;
  readonly userPool: cognito.IUserPool;
  readonly userPoolClient: cognito.IUserPoolClient;
  readonly distributionDomainName: string;
  readonly webBucket: s3.IBucket;
  readonly distribution: cloudfront.IDistribution;
  /** エージェントトークン定義を格納する SSM Parameter Store 名 */
  readonly agentTokensParamName?: string;
  /** Web Push VAPID 鍵ペア JSON（秘密鍵含む）を格納する SSM Parameter Store 名 */
  readonly vapidParamName?: string;
  /** Web Push VAPID 公開鍵（String）のみを格納する SSM Parameter Store 名 */
  readonly vapidPublicKeyParamName?: string;
  /** VAPID 鍵キャッシュ TTL（秒・既定 300） */
  readonly vapidCacheTtlSeconds?: number;
  /** CloudFront Signed Cookies 用の Key Pair ID（指定時のみ /web/auth/session が有効化） */
  readonly cloudfrontKeyPairId?: string;
  /** CloudFront 署名用秘密鍵 PEM を格納する SSM Parameter Store 名 */
  readonly cloudfrontSigningKeyParamName?: string;
  /** CloudFront Signed Cookies の有効期限（秒・既定 30 日） */
  readonly cloudfrontCookieTtlSeconds?: number;
  /** CloudFront 同一オリジン配下の /web/auth/session 用 HttpApi（循環参照回避のため外部注入） */
  readonly sessionHttpApi?: apigwv2.HttpApi;
}

const SSM_PARAM_NAME_PATTERN = /^\/[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*$/;

function validateSsmParamName(value: string, propName: string): string {
  const trimmed = value.trim();
  if (!trimmed) {
    throw new Error(`${propName} は空文字にできません`);
  }
  if (
    !SSM_PARAM_NAME_PATTERN.test(trimmed) ||
    trimmed.split("/").some((seg) => seg === "." || seg === "..")
  ) {
    throw new Error(
      `${propName} は先頭 '/' 始まりの有効な SSM パラメータパスで指定してください: ${value}`
    );
  }
  return trimmed;
}

/**
 * API Gateway HTTP API + Lambda 3 関数（API 本体・Authorizer・Web Push 送信）構成。
 */
export class ApiConstruct extends Construct {
  public readonly httpApi: apigwv2.HttpApi;
  public readonly apiFunction: lambda.Function;
  public readonly authorizerFunction: lambda.Function;
  public readonly pushSenderFunction: lambda.Function;
  public readonly agentTokensParamName: string;
  public readonly vapidParamName: string;
  public readonly vapidPublicKeyParamName: string;
  public readonly cloudfrontSigningKeyParamName: string;

  constructor(scope: Construct, id: string, props: ApiConstructProps) {
    super(scope, id);

    const stack = Stack.of(this);
    this.agentTokensParamName =
      props.agentTokensParamName !== undefined
        ? validateSsmParamName(props.agentTokensParamName, "agentTokensParamName")
        : "/agent-hub/agent-tokens";
    this.vapidParamName =
      props.vapidParamName !== undefined
        ? validateSsmParamName(props.vapidParamName, "vapidParamName")
        : "/agent-hub/vapid-keys";
    this.vapidPublicKeyParamName =
      props.vapidPublicKeyParamName !== undefined
        ? validateSsmParamName(
            props.vapidPublicKeyParamName,
            "vapidPublicKeyParamName"
          )
        : "/agent-hub/vapid-public-key";
    if (this.vapidParamName === this.vapidPublicKeyParamName) {
      throw new Error(
        "vapidParamName と vapidPublicKeyParamName には別々の SSM パラメータ名を指定してください"
      );
    }
    this.cloudfrontSigningKeyParamName =
      props.cloudfrontSigningKeyParamName !== undefined
        ? validateSsmParamName(
            props.cloudfrontSigningKeyParamName,
            "cloudfrontSigningKeyParamName"
          )
        : "/agent-hub/cloudfront-signing-key";

    const vapidCacheTtlSeconds = props.vapidCacheTtlSeconds ?? 300;
    if (!Number.isInteger(vapidCacheTtlSeconds) || vapidCacheTtlSeconds < 0) {
      throw new Error(
        `vapidCacheTtlSeconds は 0 以上の整数で指定してください: ${String(props.vapidCacheTtlSeconds)}`
      );
    }

    const backendSrcPath = path.join(__dirname, "../../../backend/src");
    const pushSenderPath = path.join(__dirname, "../../../backend/push-sender");

    // CloudWatch Logs の無期限蓄積を防ぐため 14 日保持を明示設定する
    const apiLogGroup = new logs.LogGroup(this, "ApiFunctionLogGroup", {
      retention: logs.RetentionDays.TWO_WEEKS,
      removalPolicy: RemovalPolicy.DESTROY,
    });

    const authorizerLogGroup = new logs.LogGroup(
      this,
      "AuthorizerFunctionLogGroup",
      {
        retention: logs.RetentionDays.TWO_WEEKS,
        removalPolicy: RemovalPolicy.DESTROY,
      }
    );

    const pushSenderLogGroup = new logs.LogGroup(
      this,
      "PushSenderFunctionLogGroup",
      {
        retention: logs.RetentionDays.TWO_WEEKS,
        removalPolicy: RemovalPolicy.DESTROY,
      }
    );

    this.pushSenderFunction = new lambda.Function(this, "PushSenderFunction", {
      runtime: lambda.Runtime.NODEJS_24_X,
      architecture: lambda.Architecture.ARM_64,
      handler: "index.handler",
      code: lambda.Code.fromAsset(pushSenderPath, {
        exclude: ["*.test.mjs"],
      }),
      memorySize: 256,
      timeout: Duration.seconds(20),
      logGroup: pushSenderLogGroup,
      environment: {
        VAPID_PARAM_NAME: this.vapidParamName,
        VAPID_CACHE_TTL_SECONDS: String(vapidCacheTtlSeconds),
      },
    });

    this.apiFunction = new lambda.Function(this, "ApiFunction", {
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: "app.lambda_handler",
      code: lambda.Code.fromAsset(backendSrcPath),
      memorySize: 256,
      timeout: Duration.seconds(30),
      logGroup: apiLogGroup,
      environment: {
        TABLE_NAME: props.table.tableName,
        WEB_BUCKET_NAME: props.webBucket.bucketName,
        DISTRIBUTION_ID: props.distribution.distributionId,
        AGENT_TOKENS_PARAM_NAME: this.agentTokensParamName,
        VAPID_PUBLIC_KEY_PARAM_NAME: this.vapidPublicKeyParamName,
        VAPID_CACHE_TTL_SECONDS: String(vapidCacheTtlSeconds),
        PUSH_SENDER_FUNCTION_NAME: this.pushSenderFunction.functionName,
        // API Gateway Authorizer キャッシュ（5分）＋ Authorizer Lambda 内キャッシュ（60秒）の合計最大値
        PERMISSION_CACHE_TTL_SECONDS: "360",
        ...(props.cloudfrontKeyPairId
          ? {
              CLOUDFRONT_DOMAIN: props.distributionDomainName,
              CLOUDFRONT_KEY_PAIR_ID: props.cloudfrontKeyPairId,
              CLOUDFRONT_SIGNING_KEY_PARAM_NAME:
                this.cloudfrontSigningKeyParamName,
              CLOUDFRONT_COOKIE_TTL_SECONDS: String(
                props.cloudfrontCookieTtlSeconds ?? 2592000
              ),
            }
          : {}),
      },
    });
    props.table.grantReadWriteData(this.apiFunction);

    // PWA バンドル API 用に S3 の apps/* プレフィックスのみ最小権限で読み書き・削除を許可する
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["s3:ListBucket"],
        resources: [props.webBucket.bucketArn],
        conditions: {
          StringLike: {
            "s3:prefix": ["apps/*"],
          },
        },
      })
    );
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
        resources: [`${props.webBucket.bucketArn}/apps/*`],
      })
    );
    // 多層防御: 管理画面 hub は CDK デプロイ専用とし、IAM 層でも上書き・削除を明示拒否する
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.DENY,
        actions: ["s3:PutObject", "s3:DeleteObject"],
        resources: [`${props.webBucket.bucketArn}/apps/hub/*`],
      })
    );
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["cloudfront:CreateInvalidation"],
        resources: [
          `arn:aws:cloudfront::${stack.account}:distribution/${props.distribution.distributionId}`,
        ],
      })
    );

    this.authorizerFunction = new lambda.Function(this, "AuthorizerFunction", {
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: "authorizer.lambda_handler",
      code: lambda.Code.fromAsset(backendSrcPath),
      memorySize: 256,
      timeout: Duration.seconds(10),
      logGroup: authorizerLogGroup,
      environment: {
        AGENT_TOKENS_PARAM_NAME: this.agentTokensParamName,
        // API Gateway 側（5分）との2層キャッシュによる反映遅延を抑えるため 60 秒に短縮
        TOKEN_CACHE_TTL_SECONDS: "60",
      },
    });

    // SSM Parameter Store の対象パラメータのみ最小権限で読み書き・復号を許可する
    const normalizedParam = this.agentTokensParamName.replace(/^\/+/, "");
    const agentTokensParamArn = `arn:aws:ssm:${stack.region}:${stack.account}:parameter/${normalizedParam}`;
    const normalizedVapidParam = this.vapidParamName.replace(/^\/+/, "");
    const vapidParamArn = `arn:aws:ssm:${stack.region}:${stack.account}:parameter/${normalizedVapidParam}`;
    const normalizedVapidPublicKeyParam = this.vapidPublicKeyParamName.replace(
      /^\/+/,
      ""
    );
    const vapidPublicKeyParamArn = `arn:aws:ssm:${stack.region}:${stack.account}:parameter/${normalizedVapidPublicKeyParam}`;

    // PushSenderFunction のみ秘密鍵入り VAPID パラメータの読み取り・復号権限を持つ
    this.pushSenderFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["ssm:GetParameter"],
        resources: [vapidParamArn],
      })
    );
    this.pushSenderFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["kms:Decrypt"],
        resources: ["*"],
        conditions: {
          StringEquals: {
            "kms:ViaService": `ssm.${stack.region}.amazonaws.com`,
          },
        },
      })
    );

    // ApiFunction へ PushSenderFunction の Invoke 権限と公開鍵専用 SSM パラメータの読み取り権限のみ付与する
    this.pushSenderFunction.grantInvoke(this.apiFunction);
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["ssm:GetParameter"],
        resources: [vapidPublicKeyParamArn],
      })
    );

    // 管理画面からのエージェント権限承認・取消用に ApiFunction へ対象パラメータのみ読み書きを許可する
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["ssm:GetParameter", "ssm:PutParameter"],
        resources: [agentTokensParamArn],
      })
    );
    if (props.cloudfrontKeyPairId) {
      const normalizedSigningParam =
        this.cloudfrontSigningKeyParamName.replace(/^\/+/, "");
      const signingKeyParamArn = `arn:aws:ssm:${stack.region}:${stack.account}:parameter/${normalizedSigningParam}`;
      this.apiFunction.addToRolePolicy(
        new iam.PolicyStatement({
          actions: ["ssm:GetParameter"],
          resources: [signingKeyParamArn],
        })
      );
    }
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"],
        resources: ["*"],
        conditions: {
          StringEquals: {
            "kms:ViaService": `ssm.${stack.region}.amazonaws.com`,
          },
        },
      })
    );

    this.authorizerFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["ssm:GetParameter"],
        resources: [agentTokensParamArn],
      })
    );
    this.authorizerFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["kms:Decrypt"],
        resources: ["*"],
        conditions: {
          StringEquals: {
            "kms:ViaService": `ssm.${stack.region}.amazonaws.com`,
          },
        },
      })
    );

    // CORS は CloudFront 配信オリジンのみ許可（* 許可はしない）
    this.httpApi = new apigwv2.HttpApi(this, "HttpApi", {
      apiName: "agent-hub-http-api",
      corsPreflight: {
        allowOrigins: [`https://${props.distributionDomainName}`],
        allowMethods: [
          apigwv2.CorsHttpMethod.GET,
          apigwv2.CorsHttpMethod.POST,
          apigwv2.CorsHttpMethod.PUT,
          apigwv2.CorsHttpMethod.PATCH,
          apigwv2.CorsHttpMethod.DELETE,
          apigwv2.CorsHttpMethod.OPTIONS,
        ],
        allowHeaders: ["Authorization", "Content-Type"],
        maxAge: Duration.hours(1),
      },
    });

    const apiIntegration = new integrations.HttpLambdaIntegration(
      "ApiLambdaIntegration",
      this.apiFunction
    );

    const webJwtAuthorizer = new authorizers.HttpUserPoolAuthorizer(
      "WebCognitoAuthorizer",
      props.userPool,
      {
        userPoolClients: [props.userPoolClient],
      }
    );

    const agentLambdaAuthorizer = new authorizers.HttpLambdaAuthorizer(
      "AgentTokenAuthorizer",
      this.authorizerFunction,
      {
        responseTypes: [authorizers.HttpLambdaResponseType.SIMPLE],
        resultsCacheTtl: Duration.minutes(5),
      }
    );

    const apiMethods = [
      apigwv2.HttpMethod.GET,
      apigwv2.HttpMethod.POST,
      apigwv2.HttpMethod.PUT,
      apigwv2.HttpMethod.PATCH,
      apigwv2.HttpMethod.DELETE,
    ];

    this.httpApi.addRoutes({
      path: "/web/{proxy+}",
      methods: apiMethods,
      integration: apiIntegration,
      authorizer: webJwtAuthorizer,
    });

    this.httpApi.addRoutes({
      path: "/agent/{proxy+}",
      methods: apiMethods,
      integration: apiIntegration,
      authorizer: agentLambdaAuthorizer,
    });

    // CloudFront 同一オリジン経由の Signed Cookies 発行・削除ルート（CORS 不要のため別 HttpApi へ分離）
    if (props.sessionHttpApi) {
      const sessionIntegration = new integrations.HttpLambdaIntegration(
        "SessionLambdaIntegration",
        this.apiFunction
      );
      const sessionJwtAuthorizer = new authorizers.HttpUserPoolAuthorizer(
        "SessionCognitoAuthorizer",
        props.userPool,
        {
          userPoolClients: [props.userPoolClient],
        }
      );
      props.sessionHttpApi.addRoutes({
        path: "/web/auth/session",
        methods: [apigwv2.HttpMethod.POST, apigwv2.HttpMethod.DELETE],
        integration: sessionIntegration,
        authorizer: sessionJwtAuthorizer,
      });
    }
  }
}
