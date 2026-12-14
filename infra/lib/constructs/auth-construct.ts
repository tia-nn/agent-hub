import { Names, RemovalPolicy, Stack } from "aws-cdk-lib";
import * as cognito from "aws-cdk-lib/aws-cognito";
import { Construct } from "constructs";

export interface AuthConstructProps {
  /** CloudFront 配信ドメイン（コールバック URL 設定用） */
  readonly distributionDomainName: string;
  /** Cognito Hosted UI ドメインプレフィックス（未指定時は決定的な一意値） */
  readonly cognitoDomainPrefix?: string;
}

/**
 * 自分専用 Cognito User Pool（セルフサインアップ無効・TOTP MFA 必須・PKCE）。
 */
export class AuthConstruct extends Construct {
  public readonly userPool: cognito.UserPool;
  public readonly userPoolClient: cognito.UserPoolClient;
  public readonly cognitoDomainUrl: string;

  constructor(scope: Construct, id: string, props: AuthConstructProps) {
    super(scope, id);

    const region = Stack.of(this).region;

    this.userPool = new cognito.UserPool(this, "UserPool", {
      // 管理者コマンドで作成した自分専用 1 アカウントのみ許可する
      selfSignUpEnabled: false,
      signInAliases: { email: true },
      mfa: cognito.Mfa.REQUIRED,
      // SMS 課金を避けるため TOTP（認証アプリ）のみ有効化する
      mfaSecondFactor: {
        sms: false,
        otp: true,
      },
      // Plus ティア（無料枠なし）を回避し、10,000 MAU Always Free の Essentials を明示
      featurePlan: cognito.FeaturePlan.ESSENTIALS,
      passwordPolicy: {
        minLength: 12,
        requireLowercase: true,
        requireUppercase: true,
        requireDigits: true,
        requireSymbols: false,
      },
      accountRecovery: cognito.AccountRecovery.EMAIL_ONLY,
      removalPolicy: RemovalPolicy.RETAIN,
    });

    const domainPrefix =
      props.cognitoDomainPrefix ??
      `agent-hub-${Names.uniqueId(this).toLowerCase().slice(-8)}`;

    const domain = this.userPool.addDomain("CognitoDomain", {
      cognitoDomain: { domainPrefix },
    });

    this.cognitoDomainUrl = `https://${domain.domainName}.auth.${region}.amazoncognito.com`;

    // コールバック先を /auth/callback の 1 箇所へ集約し、PWA 追加時の設定変更を不要にする
    this.userPoolClient = this.userPool.addClient("WebPwaClient", {
      generateSecret: false,
      oAuth: {
        flows: {
          authorizationCodeGrant: true,
        },
        scopes: [
          cognito.OAuthScope.OPENID,
          cognito.OAuthScope.EMAIL,
          cognito.OAuthScope.PROFILE,
        ],
        callbackUrls: [`https://${props.distributionDomainName}/auth/callback`],
        logoutUrls: [
          `https://${props.distributionDomainName}/auth/login/`,
          `https://${props.distributionDomainName}/apps/hub/`,
        ],
      },
      preventUserExistenceErrors: true,
    });
  }
}
