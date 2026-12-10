# Artifacts の仕組み

本ドキュメントは、`agent-hub` の2軸構成のうち **Artifacts（成果物・軽量独立 PWA）** の概念、配信アーキテクチャ、セキュリティ要件、データ保存 API、およびロール可視性・デプロイ運用の仕組みをまとめたガイドです。全体設計の正本は [docs/architecture.md](./architecture.md)、テンプレートは [templates/artifact.md](../templates/artifact.md) を参照してください。

---

## 1. Artifact の位置づけと 2 つの形態

Artifact は、エージェントや人間が作成する **調査結果・設計書・軽量 Web アプリ（独立 PWA）などの永続成果物** を管理する軸です（エージェントが前提として読む「今の状態・好み・方針」を扱う [Memory](./memory.md) とは役割を分離しています）。

`artifact_kind` により以下の 2 形態に分かれます。

| `artifact_kind` | 役割・内容 | 配信・閲覧方法 | 必須・特徴的な属性 |
| :--- | :--- | :--- | :--- |
| **`pwa`** | **1 Artifact = 1 軽量独立 PWA**。アプリ単位でホーム画面・デスクトップへ独立インストール可能（Android / PC Chrome 等向け、**iOS 対象外**） | CloudFront + S3 の `/apps/<app_slug>/` で配信。管理画面 `/apps/hub/` の Artifacts タブからもランチャー起動可能 | `app_slug` 必須（小文字英数字とハイフン 1〜64 文字） |
| **`doc`** | 調査結果・設計メモ・手順書などの Markdown 成果物 | AWS DynamoDB（`body_md`）に保存し、管理画面 `/apps/hub/` で `DOMPurify` 経由で閲覧（公開可能な汎用資料のみ GitHub `artifacts/` にも配置可） | `body_md`（UTF-8 最大 300KB） |

---

## 2. 「1 Artifact = 1 独立 PWA」の配信アーキテクチャ

本基盤では、`agent-hub` の管理画面自体（`/apps/hub/`）やアイデアメモ（`/apps/ideas/`）も含め、すべての Web ツールを **同一 CloudFront + S3（OAC）配下の独立 PWA** として配信します。

```text
https://<cloudfront-domain>/
├── auth/
│   └── callback/               # 全 PWA 共通の Cognito PKCE ログインコールバック（1箇所集約）
├── shared/
│   ├── auth.js                 # 全 PWA 共通の PKCE 認証・トークン管理・apiFetch クライアント
│   ├── config.json             # CDK デプロイ時に動的生成（API URL / Cognito 設定）
│   └── vendor/                 # セルフホスト済み marked / DOMPurify（外部 CDN 依存なし）
└── apps/
    ├── hub/                    # agent-hub 管理画面 Artifact（Artifacts / Memory 2タブ構成）
    │   ├── index.html
    │   ├── app.js
    │   ├── style.css
    │   ├── manifest.webmanifest  (id / start_url / scope = "/apps/hub/")
    │   ├── sw.js               (scope = "/apps/hub/")
    │   └── icons/
    ├── ideas/                  # アイデアメモ用 Artifact PWA（外出先メモ・ローカル改修依頼）
    └── <app-slug>/             # その他の個別 Artifact PWA
```

### 独立インストールと配信の仕組み
- **CloudFront Function による `index.html` 補完**: S3 OAC（REST エンドポイント）構成ではサブディレクトリの `index.html` が自動補完されないため、Viewer Request の CloudFront Function で `/apps/<slug>`・`/apps/<slug>/`・`/auth/callback` 等を `.../index.html` へリライトします。
- **独立マニフェスト & Service Worker**: 各 PWA の `manifest.webmanifest` で `id`・`start_url`・`scope` を `/apps/<app-slug>/` に閉じ、`sw.js` も各サブパスで独立登録することで、OS・ブラウザ上で別個のアプリとしてインストールできます。
- **Cognito コールバック集約**: ログイン時のコールバック URL を `/auth/callback` に 1 箇所集約することで、PWA を増やしても Cognito や CORS 設定を変更せずに済みます。ログイン前の元 URL は `sessionStorage` 等で保持し、`/apps/` 始まりの同一オリジン相対パスのみ許可してオープンリダイレクトを防止します。

### 標準 Artifact PWA
1. **管理画面 PWA（`/apps/hub/`）**: 2 タブ構成。
   - **Artifacts タブ**: 登録済み Artifact 一覧、各独立 PWA（`/apps/<app-slug>/`）へのランチャーリンク、Markdown Artifact の閲覧（`DOMPurify` サニタイズ）。
   - **Memory タブ**: ロール別フィルタ、作成・編集、履歴閲覧と 1 クリック非破壊ロールバック。
2. **アイデアメモ PWA（`/apps/ideas/`）**: 外出先の思いつきや、別ローカルプロジェクトの改修依頼（[Antigravity パターン②](./agent-delegation.md#32-antigravity-呼び出しの-2-パターン)）を記録・消化する独立 PWA。汎用データ API `/web/apps/ideas/records` および `/agent/apps/ideas/records` を利用します。

---

## 3. セキュリティ・キャッシュ要件

全独立 PWA が同一 CloudFront オリジンを共有するため、1 つの PWA の脆弱性が管理画面を含む他 PWA へ波及しないよう、以下を必須要件としています。

- **S3 に実データを置かない**: CloudFront 側では Basic 認証や Cookie リダイレクトを行わず（PWA の manifest / SW 更新が不安定になるのを防ぐため）、S3 には空のアプリシェルのみを配置し、全データを API Gateway（Cognito JWT / Lambda Authorizer）で保護します。
- **厳格な CSP（CloudFront Response Headers Policy）**: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self' https://<api-domain> https://<cognito-domain>; object-src 'none'; frame-ancestors 'none'` を強制します。
  - **インライン `<script>` 禁止**: 各 PWA は必ず `index.html` + `app.js` の分離構成にします。
  - 外部 CDN スクリプトを使わず、`marked` / `DOMPurify` は `/shared/vendor/` でセルフホストします。
- **XSS 対策**: Markdown → HTML 変換の描画時は必ず `DOMPurify` でサニタイズしてから DOM へ挿入します。
- **Cognito トークンの保持**: 上記の厳格な CSP + `DOMPurify` を前提に `localStorage` へ保持し、同一オリジン上の独立 PWA 間でログイン状態を共有します。
- **キャッシュ制御 & Service Worker**:
  - `index.html` / `sw.js` / `manifest.webmanifest` は `Cache-Control: no-cache` で配信し、古いシェルが残るのを防ぎます。
  - Service Worker はアプリシェル（HTML/JS/CSS/アイコン）のみ **Network-First** とし、**認証済み API レスポンスは絶対にキャッシュしません**。
- **CORS 制限**: API Gateway の CORS は CloudFront 配信オリジンのみに限定します（`*` 禁止）。

---

## 4. 非公開 Artifact PWA のソース分離と個別デプロイ

`agent-hub` はパブリックリポジトリのため、非公開・ロール限定の個人用 PWA ソースコードは配置しません。

- **Public リポジトリ（`agent-hub`）**: 基盤コードと汎用 PWA（`/apps/hub/`, `/apps/ideas/` 等）を管理。CDK の `BucketDeployment` は `prune: false` とし、個別デプロイ済みの他 PWA を消さないようにします。
- **ロール別 Private リポジトリ**: 非公開 PWA のソースを管理し、[infra/scripts/deploy_pwa.sh](../infra/scripts/deploy_pwa.sh) を使って `/apps/<app-slug>/` 単位で個別デプロイします（内部で `aws s3 sync --delete --cache-control no-cache` と CloudFront Invalidation `/apps/<app-slug>/*` を実行）。
  ```bash
  ./infra/scripts/deploy_pwa.sh <app-slug> <source-dir> [--profile agent-hub-prd] [--region ap-northeast-1] [--stack AgentHubStack]
  ```
- 必要に応じて推測困難な `app_slug` を採用し、静的 HTML/JS 内に機密文言を埋め込まない運用とします。

---

## 5. 個別 Artifact PWA 向け汎用データ API（App Records）

個別 PWA が専用 Lambda を毎回書かずに構造化データを永続化できるよう、DynamoDB の `PK = APP#<app_slug>, SK = DATA#<key>` にアクセスする共通エンドポイントを提供しています（実装：[backend/src/handlers/app_records.py](../backend/src/handlers/app_records.py)）。

| チャネル | 認証・認可 | エンドポイント |
| :--- | :--- | :--- |
| **ブラウザ向け** | Cognito JWT（個人専用ユーザーは全アプリ `*` 許可） | `GET /web/apps/{slug}/records`<br>`GET / PUT / DELETE /web/apps/{slug}/records/{key}` |
| **エージェント向け** | Bearer トークン + Lambda Authorizer（**`allowed_apps`** に `{slug}` が含まれる場合のみ許可、権限外は `403`） | `GET /agent/apps/{slug}/records`<br>`GET / PUT / DELETE /agent/apps/{slug}/records/{key}` |

- `key` は先頭英数字・以降英数字/`._-` の 1〜128 文字。
- ペイロード内のネスト構造を含めて `sensitivity: "local_only"` が含まれている場合は `400 Bad Request` で拒否されます。
- ペイロードサイズ上限は UTF-8 で **300KB（`MAX_BODY_BYTES`）** です。
- `PK` / `SK` / `GSI1*` / `app_slug` / `key` / `created_at` / `updated_at` はシステム予約キーとして自動管理されます。

---

## 6. Artifact メタデータ仕様・CRUD API・権限制御

### 6.1 DynamoDB キー設計（テーブル `agent-hub-items`）
- **アイテム本体**: `PK = ITEM#<id>`, `SK = META`
- **一覧用疎インデックス（GSI1）**: `GSI1PK = TYPE#artifact`, `GSI1SK = <updated_at>#<id>`（更新日時降順で取得）

### 6.2 メタデータ属性（YAML frontmatter / DynamoDB 共通）

| 属性 | 必須 | 制約・値の例 |
| :--- | :---: | :--- |
| `id` | 必須 | 先頭英数字・以降英数字/`._-` の 1〜128 文字（例：`art-20261209-001`） |
| `type` | 必須 | `artifact` 固定 |
| `title` | 必須 | 空でない文字列（最大 512 文字） |
| `author_agent` | 必須 | `antigravity` / `meta-muse` / `openclaw-local` / `user`（最大 128 文字） |
| `status` | 任意（既定 `active`） | `draft` → `active` → `archived` |
| `sensitivity` | 任意（既定 `private_cloud`） | `public` / `private_cloud`（**`local_only` は AWS API で `400` 拒否**） |
| `role_scopes` | **必須** | `["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]` の 1 件以上。うっかり全ロール共有を防ぐため省略不可 |
| `artifact_kind` | 任意（既定 `doc`） | `pwa` / `doc` |
| `app_slug` | `pwa` 時必須 | 小文字英数字とハイフン 1〜64 文字（例：`hub`, `ideas`） |
| `related_ids` | 任意 | 関連 Artifact / Memory ID の文字列配列 |
| `tags` | 任意 | タグ文字列配列（重複自動除去） |
| `body_md` | 任意 | Markdown 本文（UTF-8 最大 **300KB**） |
| `created_at` / `updated_at` | 自動付与 | ISO 8601 形式 |

### 6.3 Artifact CRUD API（実装：[backend/src/handlers/artifacts.py](../backend/src/handlers/artifacts.py)）
ブラウザ向け（`/web/...`）とエージェント向け（`/agent/...`）で同じ構造を持ちます。

- `GET /{channel}/artifacts` — 許可ロール内の Artifact 一覧を新しい順で返却（クエリフィルタ：`role`, `status`, `artifact_kind`）
- `GET /{channel}/artifacts/{id}` — 単一取得（権限外ロールは `403`）
- `POST /{channel}/artifacts` — 新規作成（`attribute_not_exists(PK)` により重複 ID は `409 Conflict`、`role_scopes` 必須）
- `PUT /{channel}/artifacts/{id}` — 更新（`created_at` を保持。更新前・更新後双方の `role_scopes` に対する書込権限を検証）

**ロール権限の判定ルール**（[backend/src/common/auth_context.py](../backend/src/common/auth_context.py)）：
- **読込（`can_read_roles`）**: アイテムの `role_scopes` とトークンの `allowed_roles` に 1 つ以上重なりがあれば許可。
- **書込（`can_write_roles`）**: アイテムの `role_scopes` すべてが `allowed_roles` に包含されている場合のみ許可（他ロールへの権限昇格・漏洩を防止）。

---

## 7. 保存先の使い分け（3層分離）

| 機密レベル・用途 | 保存先 |
| :--- | :--- |
| 公開可能な汎用資料・設計書（`public`） | GitHub パブリックリポジトリ `artifacts/YYYYMMDD_<slug>.md` または AWS DynamoDB |
| 個人専用の非公開 Artifact・独立 PWA メタデータ（`private_cloud`） | **AWS DynamoDB**（構築前は `local-private/artifacts/` へ一時退避）。GitHub 公開禁止 |
| クレデンシャル等を含む成果物（`local_only`） | **`local-private/artifacts/` のみ**（AWS・GitHub・外部送信厳禁） |

---

## 関連ドキュメント
- 全体設計書（正本）: [docs/architecture.md](./architecture.md)
- Memory の仕組み: [docs/memory.md](./memory.md)
- タスク移譲の仕組みと基準: [docs/agent-delegation.md](./agent-delegation.md)
- API 呼び出し例: [.agents/skills/multi-agent-hub/references/api-patterns.md](../.agents/skills/multi-agent-hub/references/api-patterns.md)
