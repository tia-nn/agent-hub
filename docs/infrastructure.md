# AWS インフラ構成図・運用ガイド（Infrastructure）

本ドキュメントは、`infra/`（AWS CDK TypeScript）で構築・運用している **agent-hub AWS 個人専用クラウド基盤** の詳細構成図・リソース仕様・セキュリティ設定・運用手順をまとめたものです。

全体アーキテクチャおよびマルチエージェント連携の正本は [docs/architecture.md](./architecture.md) を参照してください。

---

## 1. AWS インフラ構成図

```mermaid
flowchart TB
    Browser["ユーザー（Android / PC ブラウザ・独立 PWA）"]
    Agents["エージェント（Meta Muse / OpenClaw / Antigravity）"]

    subgraph Edge["フロントエンド配信（CloudFront + S3）"]
        CF["CloudFront Distribution（HTTPS強制・CACHING_OPTIMIZED）"]
        CFFn["CloudFront Function（Viewer Request: サブディレクトリ index.html 補完 / ルート→/apps/hub/）"]
        RHP["Response Headers Policy（厳格CSP・HSTS・DENY・nosniff）"]
        S3["S3 Bucket（OAC・BlockPublicAccess全面ON・SSE-S3・RETAIN）"]
    end

    subgraph Auth["ブラウザ認証（Amazon Cognito）"]
        Cognito["Cognito User Pool（Essentials・セルフサインアップ無効・TOTP MFA必須・RETAIN）"]
        HostedUI["Cognito Hosted UI（Authorization Code + PKCE・/auth/callback集約）"]
    end

    subgraph ApiLayer["API 層（API Gateway HTTP API + Lambda 3関数）"]
        APIGW["API Gateway HTTP API（CORS: CloudFrontオリジンのみ許可）"]
        JwtAuth["Cognito JWT Authorizer（/web/{proxy+}）"]
        LambdaAuth["AuthorizerFunction（Python 3.13 ARM64・/agent/{proxy+}・結果5分キャッシュ）"]
        ApiFn["ApiFunction（Python 3.13 ARM64・256MB・Timeout 30s）"]
        PushFn["PushSenderFunction（Node.js 24 ARM64・256MB・Timeout 20s・Web Push送信）"]
    end

    subgraph DataAndSecrets["データ・シークレット・ログ"]
        DDB["DynamoDB agent-hub-items（PAY_PER_REQUEST・TTL: ttl・GSI1・RETAIN）"]
        SSM["SSM Parameter Store（SecureString: /agent-hub/agent-tokens, /agent-hub/vapid-keys 等）"]
        SSMVapidPub["SSM Parameter Store（String: /agent-hub/vapid-public-key）"]
        KMS["AWS KMS（ssm.ap-northeast-1経由のみDecrypt許可）"]
        Logs["CloudWatch Logs（Api / Authorizer / PushSender 各14日保持）"]
    end

    Browser -->|"HTTPS 静的配信"| CF
    CF --- CFFn
    CF --- RHP
    CF -->|"OAC 経由取得"| S3

    Browser -->|"PKCE ログイン"| HostedUI
    HostedUI --- Cognito

    Browser -->|"HTTPS + Cognito JWT（/web/*）"| APIGW
    Agents -->|"HTTPS + Bearer Token（/agent/*）"| APIGW

    APIGW --> JwtAuth
    JwtAuth --> ApiFn
    APIGW --> LambdaAuth
    LambdaAuth -->|"SHA-256照合（300秒キャッシュ）"| SSM
    SSM -.->|"復号"| KMS
    LambdaAuth -->|"認可結果（allowed_roles / allowed_apps / deployable_apps）"| ApiFn

    ApiFn -->|"CRUD / TransactWriteItems / GSI1"| DDB
    ApiFn -->|"PWAバンドル（apps/*のみ・apps/hub/*は明示Deny）"| S3
    ApiFn -->|"CreateInvalidation（対象Distribution限定）"| CF
    ApiFn -->|"VAPID 公開鍵取得（String）"| SSMVapidPub
    ApiFn -->|"Invoke（Web Push 暗号化送信）"| PushFn
    PushFn -->|"VAPID 鍵取得（SecureString）"| SSM
    ApiFn -.-> Logs
    LambdaAuth -.-> Logs
    PushFn -.-> Logs
```

---

## 2. CDK スタック・Construct 構成

エントリポイントは [infra/bin/agent-hub.ts](../infra/bin/agent-hub.ts)、スタック本体は [infra/lib/agent-hub-stack.ts](../infra/lib/agent-hub-stack.ts) です。既定リージョンは `ap-northeast-1`（東京）です。

循環参照を回避するため、`AgentHubStack` 内で以下の **一方向依存** で Construct を組み立てています。

`DataConstruct` → `WebConstruct` → `AuthConstruct` → `ApiConstruct` → `WebDeployment`（`BucketDeployment`）

| Construct | 定義ファイル | 主なリソース・設定 | RemovalPolicy |
| :--- | :--- | :--- | :--- |
| **`DataConstruct`** | [data-construct.ts](../infra/lib/constructs/data-construct.ts) | DynamoDB テーブル `agent-hub-items`（`PK` / `SK`、`PAY_PER_REQUEST`、TTL 属性 `ttl`、疎インデックス `GSI1`〔`GSI1PK` / `GSI1SK`・`ALL` 射影〕） | `RETAIN` |
| **`WebConstruct`** | [web-construct.ts](../infra/lib/constructs/web-construct.ts) | S3 バケット（OAC・パブリックアクセス全面ブロック・`S3_MANAGED` 暗号化・SSL 強制）、CloudFront Distribution（`defaultRootObject: apps/hub/index.html`・`CACHING_OPTIMIZED`）、CloudFront Function（JS 2.0）、Response Headers Policy | S3: `RETAIN` |
| **`AuthConstruct`** | [auth-construct.ts](../infra/lib/constructs/auth-construct.ts) | Cognito User Pool（`Essentials` ティア・セルフサインアップ無効・メールサインイン・TOTP MFA 必須・SMS 無効・パスワード 12 文字以上大小英数字）、Hosted UI ドメイン、PKCE クライアント（`generateSecret: false`、コールバック `/auth/callback` 集約、ログアウト `/apps/hub/`） | `RETAIN` |
| **`ApiConstruct`** | [api-construct.ts](../infra/lib/constructs/api-construct.ts) | API Gateway HTTP API（`agent-hub-http-api`）、`ApiFunction`（Python 3.13 / ARM64 / 256MB / 30s）、`AuthorizerFunction`（Python 3.13 / ARM64 / 256MB / 10s）、`PushSenderFunction`（Node.js 24 / ARM64 / 256MB / 20s・Web Push 送信）、Cognito JWT Authorizer（`/web/{proxy+}`）、Lambda Authorizer（`/agent/{proxy+}`・Simple レスポンス・5 分キャッシュ）、CloudWatch Logs（14 日保持） | LogGroup: `DESTROY` |
| **`WebDeployment`** | [agent-hub-stack.ts](../infra/lib/agent-hub-stack.ts) | `web/` アセットと動的生成 `shared/config.json` を S3 へ配備（`prune: false`・`Cache-Control: no-cache`・CloudFront `/*` Invalidation） | — |

### 動的設定ファイル（`shared/config.json`）
実アカウント固有のエンドポイントや Cognito ID を Git に含めないため、`cdk deploy` 時に `BucketDeployment` が以下の JSON を生成して S3 の `shared/config.json` へ配備します。

```json
{
  "apiBaseUrl": "<ApiBaseUrl>",
  "cognitoDomain": "<CognitoDomain>",
  "cognitoClientId": "<UserPoolClientId>",
  "region": "<StackRegion>",
  "cloudfrontAuthEnabled": true
}
```

---

## 3. セキュリティ・キャッシュ設計（実装ベース）

### 3.1 CloudFront レスポンスヘッダー（厳格 CSP）
全 PWA が同一オリジンを共有するため、[web-construct.ts](../infra/lib/constructs/web-construct.ts) で以下のレスポンスヘッダーを強制（`override: true`）しています。

- **`Content-Security-Policy`**:
  ```text
  default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self' https://*.execute-api.<region>.amazonaws.com https://*.auth.<region>.amazoncognito.com; object-src 'none'; frame-ancestors 'none'; base-uri 'self'
  ```
  - `connect-src` は `WebConstruct` と `AuthConstruct` / `ApiConstruct` の循環参照を避けるため、自リージョンの API Gateway / Cognito ドメインに限定したワイルドカードとしています。
  - `img-src` は外部画像表示のため `https:` を許可していますが、`script-src` / `connect-src` は緩めません。
- **その他セキュリティヘッダー**:
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `Strict-Transport-Security: max-age=31536000; includeSubDomains`

### 3.2 CloudFront Function（URL リライト）および `/apps/*` Signed Cookies 保護
S3 OAC（REST エンドポイント）はサブディレクトリの `index.html` を自動補完しないため、Viewer Request でリライトします。

- **CloudFront Signed Cookies 有効時（`-c cloudfrontPublicKeyPath=...` 指定デプロイ時）**:
  - `defaultBehavior`（公開）: `/` は `302 /apps/hub/` へリダイレクトし、`/auth/*`・`/shared/*` のみ `index.html` 補完して配信（それ以外は `404` で遮断）。
  - `/apps/*` Behavior（保護）: `TrustedKeyGroups` による Signed Cookies 検証通過後にサブディレクトリ `index.html` を補完。未認証・期限切れ時の `403` はカスタムエラー応答で公開ページ `/auth/login/index.html`（HTTP 403 維持・TTL 0）を返却。
  - `/web/auth/session` Behavior: 循環参照を避けるため CORS 不要の専用 `SessionHttpApi` をオリジンとして紐づけ、同一オリジン上で `POST /web/auth/session`（Signed Cookies 発行・`Path=/apps/; HttpOnly; Secure; SameSite=Lax`・既定 30 日）および `DELETE /web/auth/session`（即時失効）を処理。
- **CloudFront Signed Cookies 無効時（従来互換）**:
  - `/` → `/apps/hub/index.html`、`/` 終端や拡張子なしパスへ `index.html` を補完。

### 3.3 IAM 最小権限・多層防御
- **`ApiFunction`**:
  - DynamoDB: `agent-hub-items`（および GSI1）への読み書きのみ。
  - S3: `s3:ListBucket`（`s3:prefix` が `apps/*` のみ）、`s3:GetObject` / `s3:PutObject` / `s3:DeleteObject`（`<bucket>/apps/*` のみ）。
  - **多層防御（`hub` 保護）**: `<bucket>/apps/hub/*` に対する `s3:PutObject` / `s3:DeleteObject` を **IAM レベルで明示 `Deny`**。
  - CloudFront: 対象 Distribution ARN に対する `cloudfront:CreateInvalidation` のみ。
  - Lambda / SSM（Web Push）: `PushSenderFunction` への `lambda:InvokeFunction`、および VAPID 公開鍵専用パラメータ（既定 `/agent-hub/vapid-public-key`, `String`）への `ssm:GetParameter` のみ（秘密鍵入りパラメータへはアクセス不可）。
- **`PushSenderFunction`**:
  - SSM: VAPID 秘密鍵入りパラメータ（既定 `/agent-hub/vapid-keys`, `SecureString`）への `ssm:GetParameter` のみ。
  - KMS: `kms:ViaService = ssm.<region>.amazonaws.com` 条件付きの `kms:Decrypt` のみ。
- **`AuthorizerFunction`**:
  - SSM: 指定パラメータ（既定 `/agent-hub/agent-tokens`）への `ssm:GetParameter` のみ。
  - KMS: `kms:ViaService = ssm.<region>.amazonaws.com` 条件付きの `kms:Decrypt` のみ。
- **CORS**: API Gateway HTTP API の `AllowOrigins` は `https://<CloudFrontDomain>` の 1 オリジンのみ許可（`*` 禁止）。

### 3.4 キャッシュ・デプロイ保護
- `WebDeployment` は **`prune: false`** を設定しており、`cdk deploy` を実行しても個別デプロイ済みの `/apps/<slug>/` は削除されません。
- `WebDeployment` および個別デプロイ手段は `Cache-Control: no-cache` を付与し、デプロイ後に CloudFront Invalidation を実行します。

---

## 4. スタック出力（CfnOutputs）

| OutputKey | 用途 |
| :--- | :--- |
| `CloudFrontUrl` | 独立 PWA 配信ベース URL（`https://<domain>`） |
| `WebBucketName` | PWA 配信用 S3 バケット名（`deploy_pwa.sh` 参照用） |
| `DistributionId` | CloudFront Distribution ID（Invalidation 用） |
| `ApiBaseUrl` | API Gateway HTTP API ベース URL（`AGENT_HUB_API_BASE_URL` に設定） |
| `UserPoolId` | Cognito User Pool ID（管理者ユーザー作成用） |
| `UserPoolClientId` | Cognito PKCE クライアント ID |
| `CognitoDomain` | Cognito Hosted UI ベース URL |
| `TableName` | DynamoDB テーブル名（既定 `agent-hub-items`） |
| `AgentTokensParamName` | エージェントトークン格納先 SSM パラメータ名（既定 `/agent-hub/agent-tokens`） |
| `VapidKeysParamName` | Web Push VAPID 鍵ペア（`SecureString`）格納先 SSM パラメータ名（既定 `/agent-hub/vapid-keys`） |
| `VapidPublicKeyParamName` | Web Push VAPID 公開鍵（`String`）格納先 SSM パラメータ名（既定 `/agent-hub/vapid-public-key`） |
| `CloudFrontAuthEnabled` | `/apps/*` の CloudFront Signed Cookies 保護が有効かどうか（`true` / `false`） |
| `CloudFrontKeyPairId` | CloudFront PublicKey ID（Signed Cookies 有効時のみ出力） |
| `CloudFrontSigningKeyParamName` | CloudFront 署名用秘密鍵 SSM パラメータ名（Signed Cookies 有効時のみ出力・既定 `/agent-hub/cloudfront-signing-key`） |

---

## 5. デプロイ・運用手順

### 5.1 CDK テスト・synth・deploy（`/apps/*` Signed Cookies 保護有効化）
`/apps/*` の静的ファイル（HTML/JS/CSS/manifest 等）に CloudFront Signed Cookies 認証をかける場合は、初回のみ RSA-2048 鍵ペアを生成して秘密鍵を SSM Parameter Store（`SecureString`）へ登録し、公開鍵ファイルパスを `-c cloudfrontPublicKeyPath=...` で渡してデプロイします（`*.pem` は `.gitignore` 対象）。

```bash
# 1. 初回のみ: RSA-2048 鍵ペア生成＋秘密鍵を SSM (/agent-hub/cloudfront-signing-key) へ登録
python3 infra/scripts/setup_cloudfront_signing_key.py

# 2. CDK テスト・synth・deploy
cd infra
npm ci
npm test
npx cdk synth -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem
npx cdk deploy \
  -c cognitoDomainPrefix=<unique-prefix> \
  -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem
```
- `infra/bin/agent-hub.ts` は `-c cloudfrontPublicKeyPath`（または `-c cloudfrontPublicKeyPem` / 環境変数 `CLOUDFRONT_PUBLIC_KEY_PATH`）が未指定の場合にエラーで停止し、付け忘れによる `/apps/*` 認証解除を防止します。また、`cognitoDomainPrefix` も環境変数 `COGNITO_DOMAIN_PREFIX` で指定できます（`-c` 指定が優先）。
- `infra/test/agent-hub.test.ts` の Assertions テストで、Cognito セルフサインアップ無効・S3 パブリックアクセスブロック・厳格 CSP・CORS 非ワイルドカード・ログ 14 日保持・`prune: false`・`hub` 明示 Deny に加え、Signed Cookies 有効時の PublicKey / KeyGroup・`/apps/*` 保護・403 カスタムエラー応答・SSM 秘密鍵最小権限を自動検証します。

### 5.2 初回 Cognito ユーザー作成（自分専用 1 アカウント）
セルフサインアップは無効化されているため、AWS CLI の管理者コマンドでユーザーを作成します。初回ログイン時にパスワード変更と TOTP（認証アプリ）設定を求められます。

```bash
aws cognito-idp admin-create-user \
  --user-pool-id <UserPoolId> \
  --username <your-email> \
  --user-attributes Name=email,Value=<your-email> Name=email_verified,Value=true
```

### 5.3 エージェントトークンの発行・SSM 登録・ローテーション
トークンの平文は Git や SSM に残さず、**SHA-256 ハッシュと権限スコープのみ** を SSM Parameter Store（`/agent-hub/agent-tokens`・`SecureString`）に登録します。

1. **トークンと SSM エントリ JSON を生成**:
   ```bash
   python3 infra/scripts/generate_agent_token.py \
     --name <agent-name> \
     --roles shared,secretary \
     --apps <app-slug-1>,<app-slug-2> \
     --deployable-apps <app-slug-1>
   ```
   - 標準出力に **平文トークン**（一度だけ表示）と **SSM 登録用 JSON エントリ** が出力されます。
   - 平文トークンは対象エージェント環境のネイティブシークレット保管機構（または環境変数 `AGENT_HUB_API_TOKEN`）へ設定します。
2. **SSM Parameter Store へ登録・更新**:
   - パラメータ `/agent-hub/agent-tokens` の JSON 形式 `{"tokens": [ ... ]}` の `tokens` 配列にエントリを追加し、`--type SecureString --overwrite` で更新します。
   - ローテーション時は、新しいエントリを追加 → 各エージェント環境のトークンを差し替え → 旧エントリを `tokens` 配列から削除、の順で行うと無停止で切り替えられます。
   - **反映タイミングの注意**: `AuthorizerFunction` 内の SSM キャッシュ（`TOKEN_CACHE_TTL_SECONDS=300`）および API Gateway Authorizer 結果キャッシュ（5 分）があるため、トークン追加・失効の完全反映には最大数分かかります。

### 5.4 独立 PWA の個別デプロイ
`agent-hub` パブリックリポジトリ外の個人ツール・非公開 PWA は、以下のいずれかで `/apps/<slug>/` へ個別デプロイします。

1. **推奨：PWA バンドル API 経由（AWS ログイン不要）** — [infra/scripts/deploy_pwa_api.py](../infra/scripts/deploy_pwa_api.py)
   - `deployable_apps` 権限を持つエージェントトークン（`AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN`）のみでデプロイ・一覧確認・削除が可能です。
   ```bash
   # ディレクトリを ZIP 化（上限 4MB・ルート直下に index.html 必須）して PUT /agent/apps/{slug}/bundle
   ./infra/scripts/deploy_pwa_api.py <app-slug> <source-dir>

   # デプロイ済みファイル一覧確認（--include-content で中身も表示）
   ./infra/scripts/deploy_pwa_api.py <app-slug> --list

   # デプロイ済みバンドル削除
   ./infra/scripts/deploy_pwa_api.py <app-slug> --delete
   ```
2. **補助：AWS CLI 直接同期** — [infra/scripts/deploy_pwa.sh](../infra/scripts/deploy_pwa.sh)
   - AWS CLI 権限のあるローカル環境から S3 へ直接 `aws s3 sync --delete --cache-control "no-cache"` と CloudFront Invalidation を行います（予約 slug `hub` はスクリプト側で拒否）。
   ```bash
   ./infra/scripts/deploy_pwa.sh <app-slug> <source-dir> [--profile PROFILE] [--region ap-northeast-1] [--stack AgentHubStack]
   ```

### 5.5 PWA プッシュ通知用 VAPID 鍵の初回登録
PWA プッシュ通知を有効化する場合は、[infra/scripts/generate_vapid_keys.mjs](../infra/scripts/generate_vapid_keys.mjs)（`--subject` 必須）で鍵ペアを生成し、出力手順に従って公開鍵専用パラメータ（既定 `/agent-hub/vapid-public-key`, `String`）と秘密鍵入りパラメータ（既定 `/agent-hub/vapid-keys`, `SecureString`・一時ファイル経由 `--cli-input-json` 推奨）の 2 つを SSM Parameter Store へ登録します。詳細は [docs/push-notifications.md](./push-notifications.md) を参照してください。
