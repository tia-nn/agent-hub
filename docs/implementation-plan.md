# AWS 個人専用クラウド 実装プラン（構築完了記録）

> [!NOTE]
> 本プランで対象とした AWS 個人専用クラウド基盤（Phase 1〜6）および後追い追加された **PWA バンドル API（`app_bundles.py` / `deployable_apps` / `deploy_pwa_api.py`）** は **実装・デプロイ済みで実運用中** です。
> 最新の構成図・運用手順は [docs/infrastructure.md](./infrastructure.md)、API 仕様は [docs/api-spec.md](./api-spec.md) を正本として参照してください。

本ドキュメントは、全体設計書（[docs/architecture.md](./architecture.md)）に基づき、AWS 個人専用クラウド基盤（**AWS CDK TypeScript + Lambda Python + API Gateway HTTP API + DynamoDB + S3 / CloudFront 独立 PWA + Cognito**）を段階的に実装・検証するための実行計画です。

ローカル環境で完結する実装・自動テスト（Phase 1〜4）を先行させ、その後 AWS 環境準備・デプロイ・E2E 検証（Phase 5〜6）へ進みます。

---

## 全体ロードマップ

```text
[Phase 1] backend/ (Lambda Python + 単体テスト)
    ↓
[Phase 2] infra/ (AWS CDK TypeScript + cdk synth / Assertions テスト)
    ↓
[Phase 3] web/auth/ & web/shared/ (PKCE 共通認証・API クライアント・CSP 対応ライブラリ)
    ↓
[Phase 4] web/apps/hub/ (管理画面 2タブ PWA)
    ↓
[Phase 5] AWS 環境準備 → cdk deploy → Cognito / SSM 初期設定 → E2E 疎通確認
    ↓
[Phase 6] ドキュメント同期・運用手順整備・公開前セキュリティチェック
```

---

## Phase 1：`backend/`（Lambda Python API・Authorizer・単体テスト）

Lambda は **Python 標準ライブラリ ＋ 組み込み `boto3` のみ**（外部 pip 依存なし・Python 3.12 / 3.13 互換構文）で実装し、Docker ビルド不要で CDK からそのままデプロイできる軽量構成とします。

### 実装内容
- `backend/src/authorizer.py`：`/agent/*` 用 Lambda Authorizer。`Authorization: Bearer <token>` の SHA-256 ハッシュを SSM Parameter Store（`SecureString`）と照合し、`allowed_roles` / `allowed_apps` をリクエストコンテキストに付与（コンテナ内キャッシュで KMS 呼び出しを最小化）。
- `backend/src/common/`：DynamoDB ヘルパー、共通バリデーション（`sensitivity` を `public` / `private_cloud` のみに制限し不正値を `400 Bad Request` で拒否、必須メタデータ検証）、ロール可視性チェック、レスポンス整形。
- `backend/src/handlers/memories.py`：
  - `GET /agent/memories`、`GET /web/memories`（GSI1 取得 ＋ ロールフィルタ）
  - `POST /agent/memories`、`POST /web/memories`（`version = 1` 自動採番、`attribute_not_exists(PK)` 条件）
  - `PUT /agent/memories/{id}`、`PUT /web/memories/{id}`（`expected_version` 楽観ロック、`TransactWriteItems` で旧版を `VER#<6桁ゼロ埋め>`・TTL 約 90 日で退避、競合時は `409 Conflict`）
  - `GET /web/memories/{id}/versions`（履歴一覧）
  - `POST /web/memories/{id}/rollback`（非破壊ロールバック：`version + 1` で新版として復元）
- `backend/src/handlers/artifacts.py`：`GET / POST / PUT`（`role_scopes` 必須指定でうっかり共有を防止）。
- `backend/src/handlers/app_records.py`：`/web/apps/{slug}/records[/{key}]`・`/agent/apps/{slug}/records[/{key}]`（`allowed_apps` 検証）の `GET / PUT / DELETE`。
- `backend/src/handlers/app_bundles.py`（後追い追加）：`/{channel}/apps/{slug}/bundle[/{file_path}]`（`deployable_apps` 検証・予約 `hub` 保護・JSON/ZIP 両対応・S3 同期＋CloudFront Invalidation）。
- `backend/tests/`：`pytest`（＋モック）による単体テスト。

### 完了条件（検証ゲート）
- [x] Memory / Artifact / AppRecords の全 CRUD が単体テストで通ること。
- [x] 楽観ロック競合（`409`）、`VER#` 退避＆非破壊ロールバックがテストで通ること。
- [x] 他ロール遮断（`403`）、`allowed_apps` 遮断（`403`）、不正 `sensitivity` 拒否（`400`）がテストで通ること。

---

## Phase 2：`infra/`（AWS CDK TypeScript・インフラ定義）

実アカウント固有の URL や Cognito ID を GitHub パブリックリポジトリに残さないよう、フロントエンド向け公開設定は CDK デプロイ時に `web/shared/config.json` として動的生成し S3 へ配備します。

### 実装内容
- `infra/` 初期化（`package.json`, `tsconfig.json`, `cdk.json`, `infra/.gitignore`）。
- 1 スタック（例：`AgentHubStack`）内で Construct を分割し、循環参照を回避：
  - `DataConstruct`：DynamoDB `agent-hub-items`（オンデマンド課金、GSI1、TTL 属性 `ttl` 有効化）。
  - `AuthConstruct`：Cognito User Pool（セルフサインアップ無効、MFA〔TOTP〕必須、Lite / Essentials ティア、Hosted UI / Managed Login ドメイン、PKCE クライアント、コールバック `/auth/callback`）。
  - `ApiConstruct`：API Gateway HTTP API、Cognito JWT Authorizer（`/web/*`）、Lambda Authorizer（`/agent/*`）、Lambda 関数（ARM64、CloudWatch Logs 保持期間 14〜30 日）、CORS（CloudFront オリジンのみ許可）。
  - `WebConstruct`：S3（パブリックアクセスブロック ON）、CloudFront（OAC）、CloudFront Function（`/apps/<slug>` や `/auth/callback` 等を `.../index.html` へリライト）、Response Headers Policy（厳格 CSP：`script-src 'self'` 等）、キャッシュ制御（`index.html` / `sw.js` / `manifest.webmanifest` は `Cache-Control: no-cache`）、`BucketDeployment`（`web/` ＋ 動的 `shared/config.json`）。
- `infra/scripts/`：エージェントトークン生成 ＋ SSM Parameter Store 登録用ヘルパースクリプト（ローカル実行用・平文トークンは Git 管理外）。
- `infra/test/`：CDK Assertions テスト。

### 完了条件（検証ゲート）
- [x] `npx cdk synth` がエラーなく完了すること。
- [x] CDK Assertions テストで以下を自動検証できること：
  - Cognito セルフサインアップ無効化
  - S3 パブリックアクセスブロック ON
  - 厳格 CSP ヘッダー設定
  - CORS が `*` 許可でないこと
  - CloudWatch Logs の保持期間設定

---

## Phase 3：`web/auth/` & `web/shared/`（共通認証・CSP 対応基盤）

### 実装内容
- `web/auth/callback/index.html` + `callback.js`：Authorization Code + PKCE トークン交換、戻り先 URL が `/apps/` 始まりの同一オリジン相対パスであることを検証してリダイレクト（オープンリダイレクト防止）。
- `web/shared/auth.js`：`/shared/config.json` 読込、`localStorage` でのトークン保持・リフレッシュ、401 時のログイン誘導、共通 `apiFetch` クライアント。
- `web/shared/vendor/`：厳格 CSP（`script-src 'self'`）下で外部 CDN に依存しないため、`marked` と `DOMPurify` をセルフホスト配置。

### 完了条件（検証ゲート）
- [x] インライン `<script>` が一切含まれないこと（`index.html` + `.js` 分離徹底）。
- [x] オープンリダイレクト防止（`/apps/` 以外の戻り先拒否）の検証が完了すること。

---

## Phase 4：`web/apps/hub/`（管理画面 PWA）

対象クライアントは Android / PC（Chrome 等）とし、iOS 端末はサポート対象外とします。

### 実装内容
- **`/apps/hub/`（管理画面 Artifact PWA・2タブ構成）**：
  - `index.html` + `app.js` + `style.css` + `manifest.webmanifest` + `sw.js` + `icons/`
  - **Artifacts タブ**：登録済み Artifact 一覧、独立 PWA（`/apps/<app-slug>/`）へのランチャーリンク、Markdown Artifact の `DOMPurify` 経由閲覧。
  - **Memory タブ**：ロール別フィルタ（`shared` / `secretary` / `coding` / `uncensored`）、新規作成・編集、更新履歴（TTL 90 日以内）の閲覧と 1 クリック非破壊ロールバック。
- **Service Worker（各 `sw.js`）**：アプリシェル（HTML/JS/CSS/アイコン）のみ Network-First とし、**認証済み API レスポンスは一切キャッシュしない**。

### 完了条件（検証ゲート）
- [x] 各 PWA が `index.html` + `app.js` 分離構成であり、インライン `<script>` を含まないこと。
- [x] `manifest.webmanifest` の `id`・`start_url`・`scope` が自身のサブパス（`/apps/hub/`）に閉じていること。

---

## Phase 5：AWS 環境準備・初回デプロイ・E2E 疎通確認

### 実施内容
1. AWS CLI 導入・認証設定、AWS Budgets アラート設定（月額 \$1〜\$5 推奨）、`npx cdk bootstrap` 実行。
2. `npx cdk deploy` を実行し、出力から CloudFront URL・API Gateway URL・Cognito User Pool ID を確認。
3. 管理者コマンドで自分専用 Cognito ユーザー（1 アカウントのみ）を作成し、初回パスワード・TOTP MFA を設定。
4. SSM Parameter Store（Standard `SecureString`）へ `coding` 等ロール別のエージェントトークンハッシュを登録し、各エージェント環境（または CLI 実行環境）に `AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN` を設定（Meta Muse はトークンを環境変数に置かず、ネイティブなシークレット保管機構に登録する）。
5. 初期 Artifact として `/apps/hub/` のメタデータを登録。

### 完了条件（検証ゲート）
- [ ] PC / Android Chrome で PKCE + TOTP ログイン、独立 PWA インストール、CSP エラー 0 件を確認すること。
- [ ] 管理画面 `/apps/hub/` で Memory 更新 → 履歴確認 → 非破壊ロールバックが動作すること。
- [ ] `curl` + `jq` で [API・CLI 呼び出しリファレンス](./api-patterns.md) の呼び出しが通り、ロール越境（`403`）・楽観ロック競合（`409`）・不正 `sensitivity`（`400`）が正しく拒否されること。

---

## Phase 6：ドキュメント同期・仕上げ

### 実施内容
- [x] [docs/architecture.md](./architecture.md)・[README.md](../README.md)・[AGENTS.md](../AGENTS.md) ほかの「構築予定」表記を実構成に合わせて更新し、実機確認済みの内容（Meta Muse の Bearer トークン連携、Antigravity CLI の非対話実行とセッション継続）を反映する（2026-12-11）。
- [x] インフラ構成図・デプロイ手順・トークンローテーション手順（[docs/infrastructure.md](./infrastructure.md)）および全エンドポイントの API 仕様書（[docs/api-spec.md](./api-spec.md)）を整備する（2026-12-14）。
- [x] `git status` / `git diff` を確認し、個人情報・認証情報・AWS アカウント固有値が Git 追跡対象に混入していないことを最終確認する。

### 完了条件（検証ゲート）
- [x] 実構成とドキュメントの齟齬がないこと（Memory 詳細仕様のみ継続検討中）。
- [x] 秘密鍵や認証情報等の機密ファイルがステージ対象に含まれていないこと。

---

## 確定した設計判断

| 項目 | 確定内容（推奨案を採用） | 備考・トレードオフ |
| :--- | :--- | :--- |
| **1. デプロイ先リージョン & ドメイン** | 東京リージョン（`ap-northeast-1`）、初期は **CloudFront / API Gateway デフォルトドメイン（\$0）** で構築 | 独自ドメイン（Route 53 ホストゾーン \$0.50/月 ＋ ドメイン年額）は後から ACM と併せて追加可能 |
| **2. Lambda 関数の分割粒度** | **2 関数構成（Authorizer 1 関数 ＋ API ルーター本体 1 関数）**（コード内はハンドラー別にモジュール分割） | リソース別（4 関数）分割に比べ、コールドスタートと CDK 定義をシンプルに抑えられる |
| **3. 着手順序** | AWS CLI セットアップを待たず、**Phase 1（`backend/` 実装＆単体テスト）から着手** | ローカル完結フェーズを先に終えて手戻りを防ぐ |
