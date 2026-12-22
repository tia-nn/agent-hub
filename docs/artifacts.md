# Artifacts の仕組み

本ドキュメントは、`agent-hub` の2軸構成のうち **Artifacts（成果物・軽量独立 PWA）** の概念、配信アーキテクチャ、セキュリティ要件、データ保存 API、およびロール可視性・デプロイ運用の仕組みをまとめたガイドです。全体設計の正本は [docs/architecture.md](./architecture.md)、テンプレートは [templates/artifact.md](../templates/artifact.md) を参照してください。

---

## 1. Artifact の位置づけと 2 つの形態

Artifact は、エージェントや人間が作成する **調査結果・設計書・軽量 Web アプリ（独立 PWA）などの永続成果物** を管理する軸です（エージェントが前提として読む「今の状態・好み・方針」を扱う [Memory](./memory.md) とは役割を分離しています）。

`artifact_kind` により以下の 2 形態に分かれます。

| `artifact_kind` | 役割・内容 | 配信・閲覧方法 | 必須・特徴的な属性 |
| :--- | :--- | :--- | :--- |
| **`pwa`** | **1 Artifact = 1 軽量独立 PWA**。アプリ単位でホーム画面・デスクトップへ独立インストール可能（Android / PC Chrome 等向け、**iOS 対象外**） | CloudFront + S3 の `/apps/<app_slug>/` で配信。管理画面 `/apps/hub/` の Artifacts タブからもランチャー起動可能 | `app_slug` 必須（小文字英数字とハイフン 1〜64 文字） |
| **`doc`** | 調査結果・設計メモ・手順書などの Markdown 成果物（単一 Markdown または複数 `.md`＋画像バンドル） | 単一 Markdown は DynamoDB（`body_md`）、複数ファイル一式は S3（`/apps/_docs/<id>/`、CloudFront Signed Cookies 保護）に保存し、管理画面 `/apps/hub/` で閲覧 | `body_md`（UTF-8 最大 300KB）、複数ファイル時は `bundle_files` / `bundle_file_count`（自動管理） |

---

## 2. 「1 Artifact = 1 独立 PWA」の配信アーキテクチャ

本基盤では、`agent-hub` の管理画面自体（`/apps/hub/`）も含め、すべての Web ツールを **同一 CloudFront + S3（OAC）配下の独立 PWA** として配信します。

```text
https://<cloudfront-domain>/
├── auth/
│   ├── login/                  # 公開ログイン入口（未認証・Cookie 期限切れ時の自動復帰・ログイン誘導）
│   └── callback/               # 全 PWA 共通の Cognito PKCE ログインコールバック（1箇所集約）
├── shared/
│   ├── auth.css                # 公開認証ページ共通スタイル
│   ├── auth.js                 # 全 PWA 共通の PKCE 認証・Signed Cookies 管理・apiFetch クライアント
│   ├── push.js                 # 全 PWA 共通の Web Push 購読管理クライアント（AgentHubPush）
│   ├── push-sw.js              # 各 PWA の Service Worker から importScripts する共通プッシュ受信処理
│   ├── config.json             # CDK デプロイ時に動的生成（API URL / Cognito / Signed Cookies 設定）
│   └── vendor/                 # セルフホスト済み marked / DOMPurify（外部 CDN 依存なし）
├── web/
│   └── auth/session            # CloudFront 同一オリジン経由の Signed Cookies 発行・削除（SessionHttpApi）
└── apps/                       # CloudFront Signed Cookies（Trusted Key Group）で認証保護
    ├── hub/                    # agent-hub 管理画面 Artifact（Artifacts / Memory / 権限 3タブ構成）
    │   ├── index.html
    │   ├── app.js
    │   ├── style.css
    │   ├── manifest.webmanifest  (id / start_url / scope = "/apps/hub/")
    │   ├── sw.js               (scope = "/apps/hub/")
    │   └── icons/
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

---

## 3. セキュリティ・キャッシュ要件

全独立 PWA が同一 CloudFront オリジンを共有するため、1 つの PWA の脆弱性が管理画面を含む他 PWA へ波及しないよう、以下を必須要件としています。

- **静的ファイル保護（CloudFront Signed Cookies）**: `-c cloudfrontPublicKeyPath=...` で公開鍵を指定してデプロイすると、`/auth/*`・`/shared/*` のみを公開し、`/apps/*` 全体（`hub` を含む）を CloudFront Trusted Key Group（Signed Cookies 必須）で保護します。未認証・Cookie 期限切れ時の `403` は `/auth/login/index.html` を返し、リフレッシュトークンが残っていれば自動で Cookie を再発行して元の URL へ復帰します。
  - **PWA マニフェスト要件**: `/apps/*` 配下の `manifest.webmanifest` に Cookie を送信させるため、各 PWA の `index.html` では `<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">` を必ず指定します。
- **S3 に機密クレデンシャルを置かない**: CloudFront Signed Cookies で `/apps/*` の HTML/JS も認証保護できますが、運用データは引き続き API Gateway（Cognito JWT / Lambda Authorizer）経由で管理し、`credential` / `local` は S3 にも API にも置きません。
- **厳格な CSP（CloudFront Response Headers Policy）**: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self' https://*.execute-api.<region>.amazonaws.com https://*.auth.<region>.amazoncognito.com; object-src 'none'; frame-ancestors 'none'; base-uri 'self'` を強制します（HSTS 等のセキュリティヘッダー詳細は [docs/infrastructure.md](./infrastructure.md) 参照）。
  - **インライン `<script>` 禁止**: 各 PWA は必ず `index.html` + `app.js` の分離構成にします。
  - 外部 CDN スクリプトを使わず、`marked` / `DOMPurify` は `/shared/vendor/` でセルフホストします。
- **XSS 対策**: Markdown → HTML 変換の描画時は必ず `DOMPurify` でサニタイズしてから DOM へ挿入します。
- **Cognito トークンの保持**: 上記の厳格な CSP + `DOMPurify` を前提に `localStorage` へ保持し、同一オリジン上の独立 PWA 間でログイン状態を共有します。
- **キャッシュ制御 & Service Worker**:
  - `index.html` / `sw.js` / `manifest.webmanifest` は `Cache-Control: no-cache` で配信し、古いシェルが残るのを防ぎます。
  - Service Worker はアプリシェル（HTML/JS/CSS/アイコン）のみ **Network-First** とし、**認証済み API レスポンスは絶対にキャッシュしません**。
- **CORS 制限**: API Gateway の CORS は CloudFront 配信オリジンのみに限定します（`*` 禁止）。

---

## 4. Artifact PWA のソース管理と API 経由デプロイ

Artifact の機密レベル（`public` / `private_cloud`）と、ソースコードの保管場所（`agent-hub` に公開するか否か）は切り離して運用します。

### 4.1 ソース管理の 3 パターン

| 区分 | 対象の例 | ソースコードの置き場所 | デプロイ手段 |
| :--- | :--- | :--- | :--- |
| **① 基盤・標準 PWA** | `/apps/hub/`（管理画面）、公開前提の汎用テンプレート | **`agent-hub`（Public）** の `web/apps/` | CDK デプロイ（`BucketDeployment`, `prune: false`） |
| **② 継続保守する個人用 PWA**<br>（`public` / `private_cloud` 両方） | `public` だが `agent-hub` へ置きたくない便利ツール、非公開・ロール限定 PWA | **個人用 Private リポジトリ**（必要に応じロール別分割。テンプレート：[agent-hub-artifacts-template](https://github.com/tia-nn/agent-hub-artifacts-template)） | **PWA バンドル API**（`deploy_pwa_api.py` または `curl`） |
| **③ 使い捨て・軽量生成 PWA**<br>（`public` / `private_cloud` 両方） | エージェントがその場で生成した一時ビューア・実験ツール | **Git なし（S3 正本）** | **PWA バンドル API**（後から `GET .../bundle` で読み出して改修可） |

- **② 用テンプレートリポジトリ**: [tia-nn/agent-hub-artifacts-template](https://github.com/tia-nn/agent-hub-artifacts-template)（Public / GitHub Template Repository）。`apps/<slug>/` モノレポ構成で、厳格 CSP・`/shared/auth.js`・App Records API 対応のサンプル PWA、新規 PWA 雛形生成 CLI（`scripts/new_app.py`）、自己完結型のデプロイ CLI（`scripts/deploy_pwa_api.py`）、および `AGENTS.md` を同梱しています。**Use this template** から個人用 Private リポジトリを作成して利用します。

### 4.2 PWA バンドル API（AWS ログイン不要のデプロイ・取得・削除）

各エージェント環境で AWS ログイン（IAM 認証情報）を持たずに済むよう、既存の `/agent/*` Bearer トークン（または `/web/*` Cognito JWT）で S3（`/apps/<slug>/`）同期と CloudFront キャッシュ無効化を一括実行する API を提供します（実装：[backend/src/handlers/app_bundles.py](../backend/src/handlers/app_bundles.py)）。

他エージェント（OpenClaw ローカル / Meta Muse 等）がユーザーから Artifact 作成依頼を受けた際は、**コーディング自体は Antigravity へ委譲しつつ、受け取った成果物を依頼元エージェント環境から本 API でデプロイ**する運用が可能です。

| エンドポイント | 用途 | 入力・仕様 |
| :--- | :--- | :--- |
| `PUT` / `POST /{channel}/apps/{slug}/bundle` | `/apps/<slug>/` へ一括同期デプロイ（余剰ファイル削除 + CloudFront Invalidation） | **JSON 形式**（`Content-Type: application/json`、`files` マップで `utf-8` / `base64` 両対応）および **ZIP 形式**（`Content-Type: application/zip`）の両対応 |
| `GET /{channel}/apps/{slug}/bundle` | デプロイ済みファイル一覧を取得 | `?include_content=true` で各ファイルの中身（`utf-8` / `base64`）も返却 |
| `GET /{channel}/apps/{slug}/bundle/{path}` | デプロイ済みの単一ファイルを取得 | パス指定で単一ファイルの中身を返却 |
| `DELETE /{channel}/apps/{slug}/bundle` | `/apps/<slug>/*` を全削除し CloudFront Invalidation | 存在しない場合は `404` |

- **認可（`deployable_apps`）**: SSM トークン定義（`/agent-hub/agent-tokens`）に `deployable_apps`（例：`["*"]` や `["my-tool"]`、未指定時は `[]` で拒否）を設定したトークンのみ操作可能。`generate_agent_token.py --deployable-apps` で生成します。
- **セキュリティガードレール**:
  - 予約アプリ（`hub`）は API 経由の上書き・削除を `403` 拒否（CDK デプロイ専用）。
  - S3 IAM 権限は `apps/*` プレフィックスのみに限定（`/shared/`・`/auth/` は不可）。
  - パストラバーサル（`..`・先頭 `/`）禁止、許可拡張子ホワイトリスト、ルート直下 `index.html` 必須、最大 50 ファイル / 展開後合計 4MiB 上限を検証。
  - 必要に応じて推測困難な `app_slug` を採用し、静的 HTML/JS 内に機密文言を埋め込まない運用とします。
- **CLI ヘルパー（AWS ログイン不要）**:
  ```bash
  # ローカルディレクトリを ZIP 化して API 経由デプロイ
  ./infra/scripts/deploy_pwa_api.py <app-slug> <source-dir>
  # 一覧確認 / 削除
  ./infra/scripts/deploy_pwa_api.py <app-slug> --list [--include-content]
  ./infra/scripts/deploy_pwa_api.py <app-slug> --delete
  ```
  ※AWS 管理者向けの直接同期フォールバックとして [infra/scripts/deploy_pwa.sh](../infra/scripts/deploy_pwa.sh) も残置しています。

---

## 5. 個別 Artifact PWA 向け汎用データ API（App Records）

個別 PWA が専用 Lambda を毎回書かずに構造化データを永続化できるよう、DynamoDB の `PK = APP#<app_slug>, SK = DATA#<key>` にアクセスする共通エンドポイントを提供しています（実装：[backend/src/handlers/app_records.py](../backend/src/handlers/app_records.py)）。

| チャネル | 認証・認可 | エンドポイント |
| :--- | :--- | :--- |
| **ブラウザ向け** | Cognito JWT（個人専用ユーザーは全アプリ `*` 許可） | `GET /web/apps/{slug}/records`<br>`GET / PUT / DELETE /web/apps/{slug}/records/{key}` |
| **エージェント向け** | Bearer トークン + Lambda Authorizer（**`allowed_apps`** に `{slug}` が含まれる場合のみ許可、権限外は `403`） | `GET /agent/apps/{slug}/records`<br>`GET / PUT / DELETE /agent/apps/{slug}/records/{key}` |

> [!WARNING]
> レコード API には現時点で楽観ロック（`expected_version`）がなく、`PUT` は無条件上書きです。ブラウザ側の更新とエージェント側の更新が重なると後勝ちで消える可能性があるため、大きなデータは `meta` + チャンク分割（例: `items-000`…）で競合範囲を小さくし、更新直前に読み直す運用を推奨します。版管理の追加は今後の検討事項です。

- `key` は先頭英数字・以降英数字/`._-` の 1〜128 文字。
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
| `sensitivity` | 任意（既定 `private_cloud`） | `public` / `private_cloud`（これ以外の値は `400` 拒否） |
| `role_scopes` | **必須** | `["shared"]` / `["secretary"]` / `["uncensored"]` の 1 件以上（`coding` は `shared` 扱い、`task` は AWS 非接続のため対象外。全体定義は [docs/architecture.md §1.1](./architecture.md#11-データ分類モデル保存公開境界-4区分--ロール可視性-3区分) 参照） |
| `artifact_kind` | 任意（既定 `doc`） | `pwa` / `doc` |
| `app_slug` | `pwa` 時必須 | 小文字英数字とハイフン 1〜64 文字（例：`hub`, `my-tool`） |
| `related_ids` | 任意 | 関連 Artifact / Memory ID の文字列配列 |
| `tags` | 任意 | タグ文字列配列（重複自動除去） |
| `body_md` | 任意 | Markdown 本文（UTF-8 最大 **300KB**）。複数ファイルバンドル併用時は概要として表示 |
| `bundle_files` | 自動付与 | doc バンドル登録時のファイル一覧メタデータ（`[{path, size, content_type}]`）。一覧 API では省略 |
| `bundle_file_count` | 自動付与 | doc バンドル登録時のファイル総数（一覧 API にも返却） |
| `version` | 自動付与 | 楽観ロック用整数（作成時 1、更新ごとに +1。導入前に作成された Artifact は属性なしで、1 とみなす） |
| `created_at` / `updated_at` | 自動付与 | UTC ISO 8601 形式（`YYYY-MM-DDTHH:MM:SSZ`） |

### 6.3 Artifact CRUD API（実装：[backend/src/handlers/artifacts.py](../backend/src/handlers/artifacts.py)）
全エンドポイントの詳細仕様は [docs/api-spec.md](./api-spec.md) を参照してください。ブラウザ向け（`/web/...`）とエージェント向け（`/agent/...`）で同じ構造を持ちます。

- `GET /{channel}/artifacts` — 許可ロール内の Artifact 一覧を新しい順で返却（クエリフィルタ：`role`, `status`, `artifact_kind`）。一覧は本文（`body_md`）を含まないメタデータのみを返し、`limit`（既定 50・最大 100）と `cursor`（前ページの `next_cursor`）でページングする。`next_cursor` が `null` なら最終ページ。本文は単体取得で取得する
- `GET /{channel}/artifacts/{id}` — 単一取得（権限外ロールは `403`）
- `POST /{channel}/artifacts` — 新規作成（`attribute_not_exists(PK)` により重複 ID は `409 Conflict`、`role_scopes` 必須）
- `PUT /{channel}/artifacts/{id}` — 楽観ロック更新（`expected_version` 必須、不一致・同時更新は `409 Conflict`〔`current_version` 付き〕。`created_at` を保持し、更新前・更新後双方の `role_scopes` に対する書込権限を検証。読み取りから書き込みまでの間に他の更新が入った場合も条件付き書き込みで `409` にする。Memory と異なり旧版の履歴退避はしない）

**ロール権限の判定ルール**（[backend/src/common/auth_context.py](../backend/src/common/auth_context.py)）：
- **読込（`can_read_roles`）**: アイテムの `role_scopes` とトークンの `allowed_roles` に 1 つ以上重なりがあれば許可。
- **書込（`can_write_roles`）**: アイテムの `role_scopes` すべてが `allowed_roles` に包含されている場合のみ許可（他ロールへの権限昇格・漏洩を防止）。

### 6.4 doc Artifact 専用バンドル（複数 Markdown + 画像）（実装：[backend/src/handlers/doc_bundles.py](../backend/src/handlers/doc_bundles.py)）

設計書一式のようなまとまった複数の `.md` ファイルと画像（`.png` / `.jpg` / `.jpeg` / `.webp` / `.gif` / `.svg`）を、1 つの `doc` Artifact に紐づけて S3（`apps/_docs/<id>/`）へ保存・閲覧できます。

- **認証・認可**:
  - 配信（ブラウザ閲覧）は CloudFront の `/apps/*` Signed Cookies 保護がそのまま効きます（CDK 変更不要）。
  - API 操作（`PUT` / `POST` / `GET` / `DELETE /{channel}/artifacts/{id}/bundle` および `GET .../bundle/{path}`）は、親 Artifact の **`role_scopes`** で認可します（`deployable_apps` 承認は不要）。`_docs` は PWA `slug` 規約外のため、既存の `/apps/{slug}/bundle` からはアクセスできません。
- **制約**:
  - 対象は `artifact_kind == "doc"` の Artifact のみ（ID に `..` は不可）。
  - 最低 1 件の `.md` ファイルが必須。パスは Unicode NFC 正規化、256 文字以内、ドット始まり・`..` 禁止、日本語パス可。
  - 最大 **100 ファイル**、展開後合計 **4MiB（4,194,304 bytes）**。JSON / ZIP 両対応。
- **hub での閲覧**:
  - 目次ツリーから `.md` を切り替えて閲覧でき、YAML frontmatter は折りたたまれます。
  - Markdown 内の相対パス画像は `/apps/_docs/<id>/...` へ解決され Signed Cookies 付きで描画されます。相対リンクは同一 Artifact 内のファイル遷移（ディレクトリリンクは `README.md` / `index.md` 優先）、外部リンクは新しいタブで開きます。
  - 編集画面から概要（`body_md`）等を保存しても `bundle_files` は保持されます。
- **CLI ヘルパー（AWS ログイン不要）**:
  ```bash
  # 既存 doc Artifact へ .md + 画像を ZIP デプロイ
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> <source-dir>
  # 親 doc Artifact を新規作成してからデプロイ
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> <source-dir> --create --title "設計書一式" --role shared
  # 一覧確認 / 削除
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> --list [--include-content]
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> --delete
  ```

---

## 7. 保存先の使い分け（保存・公開境界 4区分）

| 区分・用途 | 保存先 |
| :--- | :--- |
| 公開可能な汎用資料・設計書（`public`） | GitHub パブリックリポジトリ `artifacts/YYYYMMDD_<slug>.md` または AWS DynamoDB |
| 個人専用の非公開 Artifact・独立 PWA メタデータ（`private_cloud`） | **AWS DynamoDB**（GitHub 公開禁止） |
| 外部クラウド送信禁止（`local`）・認証情報（`credential`） | **Artifact として GitHub / AWS へ保存しない**（ローカル環境または各常駐環境ネイティブ管理のみ） |

---

## 関連ドキュメント
- 全体設計書（正本）: [docs/architecture.md](./architecture.md)
- AWS インフラ構成図・運用ガイド: [docs/infrastructure.md](./infrastructure.md)
- REST API 仕様書: [docs/api-spec.md](./api-spec.md)
- API 呼び出し例: [docs/api-patterns.md](./api-patterns.md)
- PWA プッシュ通知基盤: [docs/push-notifications.md](./push-notifications.md)
- Memory の仕組み: [docs/memory.md](./memory.md)
- タスク移譲の仕組みと基準: [docs/agent-delegation.md](./agent-delegation.md)
- Artifacts スキル: [.agents/skills/agent-hub-artifacts/SKILL.md](../.agents/skills/agent-hub-artifacts/SKILL.md)
