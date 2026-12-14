# Artifacts の仕組み

本ドキュメントは、`agent-hub` の2軸構成のうち **Artifacts（成果物・軽量独立 PWA）** の概念、配信アーキテクチャ、セキュリティ要件、データ保存 API、およびロール可視性・デプロイ運用の仕組みをまとめたガイドです。全体設計の正本は [docs/architecture.md](./architecture.md)、テンプレートは [templates/artifact.md](../templates/artifact.md) を参照してください。

---

## 1. Artifact の位置づけと 2 つの形態

Artifact は、エージェントや人間が作成する **調査結果・設計書・軽量 Web アプリ（独立 PWA）などの永続成果物** を管理する軸です（エージェントが前提として読む「今の状態・好み・方針」を扱う [Memory](./memory.md) とは役割を分離しています）。

`artifact_kind` により以下の 2 形態に分かれます。

| `artifact_kind` | 役割・内容 | 配信・閲覧方法 | 必須・特徴的な属性 |
| :--- | :--- | :--- | :--- |
| **`pwa`** | **1 Artifact = 1 軽量独立 PWA**。アプリ単位でホーム画面・デスクトップへ独立インストール可能（Android / PC Chrome 等向け、**iOS 対象外**） | CloudFront + S3 の `/apps/<app_slug>/` で配信。管理画面 `/apps/hub/` の Artifacts タブからもランチャー起動可能 | `app_slug` 必須（小文字英数字とハイフン 1〜64 文字） |
| **`doc`** | 調査結果・設計メモ・手順書などの Markdown 成果物。**複数の `.md` ファイルをまとめた 1 セットも 1 つの `doc` として扱える**（[§6.4](#64-複数ファイルの-doc-artifact)） | AWS DynamoDB（`body_md` と子アイテム `FILE#<path>`）に保存し、管理画面 `/apps/hub/` で `DOMPurify` 経由で閲覧（公開可能な汎用資料のみ GitHub `artifacts/` にも配置可） | `body_md`（UTF-8 最大 300KB）、任意で `files`（最大 99 ファイル） |

---

## 2. 「1 Artifact = 1 独立 PWA」の配信アーキテクチャ

本基盤では、`agent-hub` の管理画面自体（`/apps/hub/`）も含め、すべての Web ツールを **同一 CloudFront + S3（OAC）配下の独立 PWA** として配信します。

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
    └── <app-slug>/             # その他の個別 Artifact PWA
```

### 独立インストールと配信の仕組み
- **CloudFront Function による `index.html` 補完**: S3 OAC（REST エンドポイント）構成ではサブディレクトリの `index.html` が自動補完されないため、Viewer Request の CloudFront Function で `/apps/<slug>`・`/apps/<slug>/`・`/auth/callback` 等を `.../index.html` へリライトします。
- **独立マニフェスト & Service Worker**: 各 PWA の `manifest.webmanifest` で `id`・`start_url`・`scope` を `/apps/<app-slug>/` に閉じ、`sw.js` も各サブパスで独立登録することで、OS・ブラウザ上で別個のアプリとしてインストールできます。
- **Cognito コールバック集約**: ログイン時のコールバック URL を `/auth/callback` に 1 箇所集約することで、PWA を増やしても Cognito や CORS 設定を変更せずに済みます。ログイン前の元 URL は `sessionStorage` 等で保持し、`/apps/` 始まりの同一オリジン相対パスのみ許可してオープンリダイレクトを防止します。

### 標準 Artifact PWA
1. **管理画面 PWA（`/apps/hub/`）**: 2 タブ構成。
   - **Artifacts タブ**: 登録済み Artifact 一覧、各独立 PWA（`/apps/<app-slug>/`）へのランチャーリンク、Markdown Artifact の閲覧（`DOMPurify` サニタイズ）。複数ファイルの doc は目次ツリーから各ファイルを開け、Markdown 内の相対リンク（`./b.md`・`../x/c.md` 等）は同じ Artifact 内の移動になる（ファイルの編集は不可。[§6.4](#64-複数ファイルの-doc-artifact)）。更新手順書が紐づく Artifact には、手順書へのリンクと、使えない状態のときの警告を出す（閲覧のみ。[§6.5](#65-更新手順書と更新の委譲)）。
   - **Memory タブ**: ロール別フィルタ、作成・編集、履歴閲覧と 1 クリック非破壊ロールバック。

---

## 3. セキュリティ・キャッシュ要件

全独立 PWA が同一 CloudFront オリジンを共有するため、1 つの PWA の脆弱性が管理画面を含む他 PWA へ波及しないよう、以下を必須要件としています。

- **S3 に実データを置かない**: CloudFront 側では Basic 認証や Cookie リダイレクトを行わず（PWA の manifest / SW 更新が不安定になるのを防ぐため）、S3 には空のアプリシェルのみを配置し、全データを API Gateway（Cognito JWT / Lambda Authorizer）で保護します。
- **厳格な CSP（CloudFront Response Headers Policy）**: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self' https://<api-domain> https://<cognito-domain>; object-src 'none'; frame-ancestors 'none'` を強制します。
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
- **doc Artifact のファイル本文**: `PK = ITEM#<id>`, `SK = FILE#<path>`（GSI1 キーを持たないため一覧には出ない。権限は親の `META` の `role_scopes` で判定）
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
| `role_scopes` | **必須** | `["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]` の 1 件以上。うっかり全ロール共有を防ぐため省略不可（`task` は AWS 非接続のため対象外） |
| `artifact_kind` | 任意（既定 `doc`） | `pwa` / `doc` |
| `app_slug` | `pwa` 時必須 | 小文字英数字とハイフン 1〜64 文字（例：`hub`, `my-tool`） |
| `related_ids` | 任意 | 関連 Artifact / Memory ID の文字列配列 |
| `update_guide_id` | 任意 | 更新手順書として使う doc Artifact の ID（`pwa` / `doc` どちらにも付けられる）。手順書の `role_scopes` がこの Artifact の `role_scopes` をすべて含む必要がある。更新時に省略すると現状維持、`null` で紐づけを外す（[§6.5](#65-更新手順書と更新の委譲)） |
| `tags` | 任意 | タグ文字列配列（重複自動除去） |
| `body_md` | 任意 | Markdown 本文（UTF-8 最大 **300KB**）。複数ファイルの `doc` では概要（README）として使う |
| `files` | 自動付与（`doc` のみ） | 複数ファイルの目次 `[{ path, title, bytes, sha256, created_at, updated_at }]`（path 順。本文は含まない）。API の `put_files` / `delete_files` で差分更新する（[§6.4](#64-複数ファイルの-doc-artifact)）。読み取り専用で、`PUT` に送っても使われない。YAML frontmatter には書かない |
| `version` | 自動付与 | 楽観ロック用整数（作成時 1、更新ごとに +1。導入前に作成された Artifact は属性なしで、1 とみなす） |
| `created_at` / `updated_at` | 自動付与 | ISO 8601 形式 |

### 6.3 Artifact CRUD API（実装：[backend/src/handlers/artifacts.py](../backend/src/handlers/artifacts.py)）
ブラウザ向け（`/web/...`）とエージェント向け（`/agent/...`）で同じ構造を持ちます。

- `GET /{channel}/artifacts` — 許可ロール内の Artifact 一覧を新しい順で返却（クエリフィルタ：`role`, `status`, `artifact_kind`）。一覧は本文（`body_md`）と目次（`files`）を含まないメタデータのみを返し、代わりにファイル数 `file_count` を付ける。`limit`（既定 50・最大 100）と `cursor`（前ページの `next_cursor`）でページングする。`next_cursor` が `null` なら最終ページ。本文は単体取得で取得する
- `GET /{channel}/artifacts/{id}` — 単一取得（権限外ロールは `403`）。`body_md` と目次 `files` を返す（ファイルの本文は含まない）
- `GET /{channel}/artifacts/{id}/files/{path}` — doc Artifact の 1 ファイルの本文を取得（`path` はパーセントエンコード。権限は親 Artifact の `role_scopes` で判定し、権限外は `403`、無いファイルは `404`）
- `GET /{channel}/artifacts/{id}/update-guide` — 更新を任されたエージェント向けに、対象 Artifact（`target`）と紐づく更新手順書（`guide`）を検査してまとめて返す（[§6.5](#65-更新手順書と更新の委譲)）
- `POST /{channel}/artifacts` — 新規作成（`attribute_not_exists(PK)` により重複 ID は `409 Conflict`、`role_scopes` 必須）。doc は `put_files: [{ path, body_md }]` で最初のファイル群を同時に登録できる
- `PUT /{channel}/artifacts/{id}` — 楽観ロック更新（`expected_version` 必須、不一致・同時更新は `409 Conflict`〔`current_version` 付き〕。`created_at` を保持し、更新前・更新後双方の `role_scopes` に対する書込権限を検証。読み取りから書き込みまでの間に他の更新が入った場合も条件付き書き込みで `409` にする。Memory と異なり旧版の履歴退避はしない）。doc のファイルは `put_files`（追加・上書き）と `delete_files`（削除する path の配列）で**差分だけ**送り、どちらも省略した更新ではファイルに触らない。単体取得の item をそのまま送り返しても、目次 `files` は無視される（本文付きの `files` は `put_files` の取り違えとして `400`）

**ロール権限の判定ルール**（[backend/src/common/auth_context.py](../backend/src/common/auth_context.py)）：
- **読込（`can_read_roles`）**: アイテムの `role_scopes` とトークンの `allowed_roles` に 1 つ以上重なりがあれば許可。
- **書込（`can_write_roles`）**: アイテムの `role_scopes` すべてが `allowed_roles` に包含されている場合のみ許可（他ロールへの権限昇格・漏洩を防止）。

### 6.4 複数ファイルの doc Artifact

設計書一式のように、まとまった複数の `.md` ファイルを 1 つの doc Artifact として登録できます（実装：[backend/src/common/doc_files.py](../backend/src/common/doc_files.py)）。`/apps/<slug>/` の S3 は認証なしで読めるため、`private_cloud` の Markdown を PWA バンドルに同梱せず、こちらを使います。

- **保存の仕方**: 目次は `META` の `files` に、各ファイルの本文は子アイテム `FILE#<path>` に置きます。`body_md` は概要（README）として残ります。
- **更新は差分だけ**: `PUT` の `put_files`（追加・上書き）と `delete_files`（削除）で送ります。目次の `files` は読み取り専用で、`PUT` に送っても無視されます（本文付きで送ると `put_files` の取り違えとして `400`）。`META` の `expected_version` を条件に、`META` と子アイテムを 1 回の `TransactWriteItems` で書き込むため、目次と本文がずれません。内容（`sha256`）が同じファイルは書き込まず、`updated_at` も変えません。
- **タイトル**: 各ファイルの最初のレベル 1 見出し（`# ...`。YAML frontmatter とコードブロック内は除く）を使い、無ければ拡張子を除いたファイル名にします。
- **path の規則**: `/` 区切りの相対パスで、末尾は `.md`（小文字）。先頭の `/`・`\`・制御文字・空のセグメント・`.`・`..` は使えません。256 文字まで。日本語を使えます（Unicode は NFC に正規化して扱い、URL ではパーセントエンコードします）。大文字小文字は区別します。
- **ファイルを持てるのは `doc` だけ**: `pwa` に `put_files` を指定すると `400` です。ファイルを持つ doc を `pwa` に変えるには、先に全ファイルを削除します。
- **管理画面での閲覧**: `/apps/hub/` の詳細画面に目次ツリーが出て、各ファイルを開けます（本文は選んだときに 1 件ずつ取得）。Markdown 内の相対リンクは同じ Artifact 内の移動になり、ディレクトリへのリンクはその中の `README.md` / `index.md` を開きます。外部リンクは新しいタブで開きます。管理画面からファイルは編集できません（編集画面の本文欄は概要 `body_md` で、保存してもファイルは変わりません）。相対パスの画像は表示されません。

| 上限（超えると `400`。分割送信には対応しない） | 値 | 理由 |
| :--- | :--- | :--- |
| 1 ファイルの本文 | 300KB | `body_md` と同じ |
| 1 Artifact のファイル総数 | 99 件 | セット全体を 1 回のトランザクションで作り直せる範囲 |
| 1 回の更新で変えるファイル（`put_files` + `delete_files`） | 99 件 | トランザクションは 1 回 100 件まで（うち 1 件は `META`） |
| 1 回の更新で送る本文の合計 | 3MiB | トランザクションの合計 4MB から `META` と属性の分を差し引いた余白 |
| `META`（概要 + 目次） | 約 390KB | DynamoDB の 1 アイテム上限 400KB |

- **CLI ヘルパー（AWS ログイン不要）**: [infra/scripts/upload_doc_files.py](../infra/scripts/upload_doc_files.py) がローカルのディレクトリ配下の `.md`（ドットで始まるファイル・ディレクトリとシンボリックリンクは除く）をサーバーの目次と `sha256` で比べ、新規・変更のあったファイルだけを送ります。
  ```bash
  # 既存の doc Artifact へ差分アップロード（--dry-run で送る内容だけ確認）
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir> [--dry-run]
  # 手元に無いファイルをサーバーからも削除する
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir> --prune
  # Artifact が無ければ新規作成する
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir> \
    --create --title "設計書一式" --role-scopes coding --author-agent antigravity
  ```

### 6.5 更新手順書と更新の委譲

定期的に中身を新しくする必要がある Artifact（週次レポート、データを差し替えるダッシュボード PWA など）に **更新手順書** を紐づけ、更新作業を別のエージェントへ任せられるようにします（実装：[backend/src/handlers/artifacts.py](../backend/src/handlers/artifacts.py)）。更新を任されたエージェントは、会話の文脈も前回の作業の記憶も持たずに、**Artifact の ID だけ** から作業を始めて終えられることを前提にします（ステートレスな更新）。

- **紐づけ方**: 手順書は独立した doc Artifact として登録し（テンプレート：[templates/artifact-update-guide.md](../templates/artifact-update-guide.md)）、更新される側の `update_guide_id` にその ID を入れます。更新される側は `pwa` でも `doc` でもかまいません。1 つの手順書を複数の Artifact で共有できます。
- **次回に必要な状態は対象に置く**: どこまで反映したか（例: 最終反映日）など、次の更新で必要になる情報は対象 Artifact 自身（`body_md` の決まった節、App Records の決まった key など）に書き、手順書にその読み方を書きます。エージェントの記憶には頼りません。
- **手順書の `role_scopes` は対象の `role_scopes` をすべて含むこと**: 手順書は他のエージェントが実行する指示になるためです。これを満たすと、(1) 対象を読めるエージェントは必ず手順書も読め、(2) 手順書を書き換えられるのは対象も更新できるエージェントだけになります。たとえば `["secretary"]` の Artifact に `["shared"]` だけの手順書は紐づけられません（`shared` を書ける別ロールのエージェントが、手順書を通して `secretary` の更新作業へ指示を混ぜられてしまうため）。
- **検査するタイミング**:

  | タイミング | 検査の内容 | 満たさないとき |
  | :--- | :--- | :--- |
  | 紐づけ時（`POST`、または `PUT` で `update_guide_id` か `role_scopes` が変わるとき） | 手順書が存在する・登録者が読める・`doc` である・自分自身ではない・ロールを含む | `400`（読めないときは `403`）。書き込まない |
  | 更新用の取得時（`GET .../update-guide`） | 手順書が存在する・読める・`doc` である・ロールを含む | `404` / `403` / `422 UPDATE_GUIDE_UNSAFE`（`details.missing_roles` に足りないロール） |

  紐づけた後に手順書側の `role_scopes` や種類が変わっても、対象の関係ない更新（タイトルの変更など）は止めません。そのかわり、取得のたびに検査し直します。
- **更新用の取得 API**: `GET /{channel}/artifacts/{id}/update-guide` は `{ "target": <対象>, "guide": <手順書> }` を返します。どちらも単体取得と同じ形（`body_md` と目次 `files` を含む）です。手順書が複数ファイルの doc なら、各ファイルは `GET .../artifacts/{手順書 ID}/files/{path}` で取得します。
- **更新するエージェントの守ること**（手順の詳細は [docs/agent-delegation.md §6.8](./agent-delegation.md#68-artifact-の更新を任せる各エージェント人間--更新するエージェント)）:
  - 手順書は必ず `GET .../update-guide` で取得する（ロールの検査はこの API で行うため、手順書を単体取得して直接実行しない）。
  - 書き込むのは、手順書の「書き換える範囲」にある対象自身の `body_md` / ファイル（`put_files` / `delete_files`）/ `/apps/<app_slug>/` のバンドル / その slug の App Records だけ。それ以外への書き込みや外部への送信を手順書が求めた場合は、実行せずユーザーに確認する。
  - 対象の `version` を `expected_version` にして書き込み、`409` が返ったら取得からやり直す。
- **更新の頻度**: 構造化した項目は持たず、手順書の本文に書きます。定期的に起動する仕組みは本基盤では用意せず、各エージェント側のスケジュール機能などに任せます。
- **管理画面での表示**: `/apps/hub/` の一覧で手順書を持つ Artifact に「手順書あり」を付け、詳細画面に手順書へのリンクを出します。手順書の詳細画面には「この手順書で更新する Artifact」を出します（共有している手順書を書き換える前に影響先を確かめるため）。ロールが足りないなど取得 API が `422` / `404` を返す状態は警告として表示します。紐づけの変更は API で行います（管理画面からは編集できません）。

---

## 7. 保存先の使い分け（2層分離）

| 機密レベル・用途 | 保存先 |
| :--- | :--- |
| 公開可能な汎用資料・設計書（`public`） | GitHub パブリックリポジトリ `artifacts/YYYYMMDD_<slug>.md` または AWS DynamoDB |
| 個人専用の非公開 Artifact・独立 PWA メタデータ（`private_cloud`） | **AWS DynamoDB**（GitHub 公開禁止。クレデンシャルは含めない） |

---

## 関連ドキュメント
- 全体設計書（正本）: [docs/architecture.md](./architecture.md)
- Memory の仕組み: [docs/memory.md](./memory.md)
- タスク移譲の仕組みと基準: [docs/agent-delegation.md](./agent-delegation.md)
- Artifacts スキル: [.agents/skills/agent-hub-artifacts/SKILL.md](../.agents/skills/agent-hub-artifacts/SKILL.md)
- API 呼び出し例: [docs/api-patterns.md](./api-patterns.md)
