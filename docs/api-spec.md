# agent-hub REST API 仕様書（API Specification）

本ドキュメントは、`backend/src/`（API Gateway HTTP API v2.0 + Lambda Python）が提供する全エンドポイントの **認証・認可・リクエスト／レスポンス・エラー・制約** を実装ベースでまとめた API 仕様書です。

- 具体的な `curl` / `jq` 呼び出し例・CLI パターンは [docs/api-patterns.md](./api-patterns.md) を参照してください。
- AWS インフラ構成・デプロイ・トークン発行手順は [docs/infrastructure.md](./infrastructure.md) を参照してください。

---

## 1. データストア設計（DynamoDB / S3）

本 API が操作するバックエンドストレージ（DynamoDB シングルテーブルおよび S3 静的配信バケット）のスキーマ・パス構造です。

### 1.1 DynamoDB シングルテーブル設計（`agent-hub-items`）
- **テーブル設定**: オンデマンド課金（`PAY_PER_REQUEST`）、プライマリキー `PK` (String) / `SK` (String)、TTL 属性 `ttl`、疎インデックス `GSI1`（`GSI1PK` / `GSI1SK`、`ALL` 射影）、`RemovalPolicy.RETAIN`。

| レコード種別 | `PK` | `SK` | `GSI1PK` | `GSI1SK` | TTL・特記事項 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Artifact（最新）** | `ITEM#<id>` | `META` | `TYPE#artifact` | `<updated_at>#<id>` | `version` 楽観ロック（履歴退避なし） |
| **Memory（最新）** | `ITEM#<id>` | `META` | `TYPE#memory` | `<updated_at>#<id>` | `version` 楽観ロック |
| **Memory 更新履歴** | `ITEM#<id>` | `VER#<6桁ゼロ埋め>` | （付与しない） | （付与しない） | `ttl = archived_epoch + 90日 (7,776,000秒)`、`archived_at` 付与。GSI1 を付けず一覧混入を防止 |
| **アプリ汎用レコード** | `APP#<app_slug>` | `DATA#<key>` | （付与しない） | （付与しない） | `PK` 直接 Query。予約キー（`PK`/`SK`/`GSI1*`/`app_slug`/`key`/`created_at`/`updated_at`）は自動管理 |
| **権限リクエスト** | `PERM_REQ#<id>` | `META` | `TYPE#permission_request` | `<updated_at>#<id>` | `status`（`pending` / `approved` / `rejected`）、承認時に SSM `/agent-hub/agent-tokens` を直接更新 |
| **プッシュ通知購読** | `PUSH#<app_slug>` | `SUB#<sha256(endpoint)>` | （付与しない） | （付与しない） | アプリ別 Web Push 購読（`endpoint` / `keys` / `principal` / `created_at` / `updated_at`）。404/410 応答時に自動削除 |

- **主要属性（`ITEM#<id>` / `META`）**:
  - 共通: `id`, `type` (`"artifact"` / `"memory"`), `title`, `author_agent`, `status`, `sensitivity`, `role_scopes`, `version`, `tags`, `body_md`（UTF-8 最大 300KB）, `created_at`, `updated_at`
  - Artifact 固有: `artifact_kind` (`"pwa"` / `"doc"`), `app_slug`（`pwa` 時必須）, `related_ids`
  - Memory 固有: `tier` (`"core"` / `"on_demand"`), `restored_from_version`（ロールバック直後のみ）
- **レスポンス時の除外**: API 応答では内部キー（`PK`, `SK`, `GSI1PK`, `GSI1SK`）を除外し、一覧 API（`GET /{ch}/artifacts`, `GET /{ch}/memories`）ではさらに `body_md` を除外します。

### 1.2 S3 パス設計（独立 PWA 配信バケット・OAC 非公開）
- **バケット設定**: パブリックアクセス全面ブロック、SSE-S3 暗号化、SSL 強制、`RemovalPolicy.RETAIN`。CloudFront OAC 経由でのみ配信し、S3 には実データを置かず空のアプリシェルのみを配置します。

| S3 キープレフィックス | 公開 URL パス | デプロイ主体 | API（`ApiFunction`）の権限・保護 |
| :--- | :--- | :--- | :--- |
| `auth/login/`, `auth/callback/` | `/auth/login/`, `/auth/callback` | CDK `BucketDeployment`（`web/`） | **操作不可**（IAM 非付与・公開） |
| `shared/auth.css`, `shared/auth.js`, `shared/vendor/` | `/shared/...` | CDK `BucketDeployment`（`web/`） | **操作不可**（IAM 非付与・公開） |
| `shared/config.json` | `/shared/config.json` | CDK `BucketDeployment`（デプロイ時動的生成） | **操作不可**（IAM 非付与） |
| `apps/hub/` | `/apps/hub/`（Signed Cookies 有効時は `/` から `302` リダイレクト） | CDK `BucketDeployment`（`web/`） | **書込・削除禁止**（アプリ層 `403` ＋ IAM 明示 `Deny` の多層防御。`GET` のみ `deployable_apps` 許可時可） |
| `apps/<app_slug>/` | `/apps/<app_slug>/` | PWA バンドル API（`/{ch}/apps/{slug}/bundle`）または `deploy_pwa.sh` | `apps/*` のみ `ListBucket` / `GetObject` / `PutObject` / `DeleteObject`（`deployable_apps` 認可・`Cache-Control: no-cache`・更新/削除時 `/apps/<slug>/*` Invalidation）。CDK 側は `prune: false` で保護 |

---

## 2. チャネル・認証・認可

すべてのエンドポイントは `/web/...` または `/agent/...` の 2 チャネルで提供されます（ルーター実装：[backend/src/app.py](../backend/src/app.py)）。

| チャネル | 想定クライアント | 認証方式 | 認可スコープ |
| :--- | :--- | :--- | :--- |
| **`/web/*`** | ブラウザ（`/apps/hub/` および個別独立 PWA） | API Gateway Cognito JWT Authorizer（`Authorization: Bearer <JWT>`、`claims.sub` 必須） | 個人専用 1 アカウント前提で **全ロール・全アプリ（`*`）・全デプロイ（`*`）を許可** |
| **`/agent/*`** | 各エージェント・CLI（Antigravity / Meta Muse / OpenClaw） | Lambda Authorizer（`Authorization: Bearer <token>`、`backend/src/authorizer.py`） | SSM Parameter Store（`/agent-hub/agent-tokens`）の SHA-256 照合で付与される **`allowed_roles` / `allowed_apps` / `deployable_apps`** の範囲のみ許可 |

### 認可判定ルール（[backend/src/common/auth_context.py](../backend/src/common/auth_context.py)）
- **ロール可視性（Memory / Artifact）**:
  - **読込（`GET`）**: アイテムの `role_scopes` とトークンの `allowed_roles` に **1 つ以上重なり（交差）** があれば許可。権限外は一覧から自動除外、単体取得は `403 FORBIDDEN`。
  - **書込（`POST` / `PUT`）**: アイテムの `role_scopes` **すべてが `allowed_roles` の部分集合** である場合のみ許可（更新時は変更前・変更後双方を検証）。権限外は `403 FORBIDDEN`。
- **アプリデータ（`records`）**: `allowed_apps` に `"*"` または対象 `{slug}` が含まれる場合のみ許可（権限外は `403 FORBIDDEN`）。
- **PWA バンドル（`bundle`）**: `deployable_apps` に `"*"` または対象 `{slug}` が含まれる場合のみ許可（権限外は `403 FORBIDDEN`）。さらに予約スラッグ `hub` の書込・削除は全チャネルで `403 FORBIDDEN`。

---

## 3. 共通仕様

### 3.1 エラーレスポンス形式
すべてのエラーレスポンスは以下の統一 JSON 形式（`Content-Type: application/json; charset=utf-8`）で返却されます。

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "エラー内容の説明",
    "details": {}
  }
}
```
※ `details` は競合時の `{"current_version": 2}` など補足情報がある場合のみ付与されます。

| HTTP ステータス | 主な `error.code` | 発生条件 |
| :---: | :--- | :--- |
| `400` | `VALIDATION_ERROR` | JSON 構文不正、必須項目欠落、形式・サイズ・拡張子・`cursor`・`limit` 違反、不正な `sensitivity` 等 |
| `401` | `UNAUTHORIZED` | 認証ヘッダー欠落・無効トークン・認証コンテキスト不足 |
| `403` | `FORBIDDEN` | `allowed_roles` / `allowed_apps` / `deployable_apps` 権限外、予約スラッグ `hub` の変更・削除 |
| `404` | `NOT_FOUND` | 存在しないルート、対象 ID / レコード / バンドル / ファイル / バージョン未存在 |
| `409` | `CONFLICT` | `POST` 時の ID 重複、`PUT` / `rollback` 時の `expected_version` 不一致または同時更新競合 |
| `413` | `PAYLOAD_TOO_LARGE` | バンドル取得時のサイズ上限超過 |
| `500` | `CONFIG_ERROR` / `INTERNAL_SERVER_ERROR` | サーバー環境変数未設定または予期しない内部エラー |

### 3.2 一覧ページネーション（Artifacts / Memory）
- `GET /{channel}/artifacts` および `GET /{channel}/memories` は、GSI1（更新日時降順）を走査し、本文（`body_md`）を省いたメタデータ配列と `next_cursor` を返します。
- **クエリパラメータ**:
  - `limit`: 1〜100 の整数（既定 `50`）
  - `cursor`: 前回レスポンスの `next_cursor`（Base64URL エンコードされた不透明カーソル。最終ページでは `next_cursor: null`）

### 3.3 共通フィールド制約（[backend/src/common/validation.py](../backend/src/common/validation.py)）

| 項目 | 制約・許可値 |
| :--- | :--- |
| `id` | `^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$`（1〜128 文字） |
| `key`（アプリレコード） | `^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$`（1〜128 文字、階層キー用に `:` 許可） |
| `app_slug` | `^[a-z0-9][a-z0-9-]{0,63}$`（小文字英数字とハイフン 1〜64 文字） |
| `title` | 空でない文字列（最大 512 文字、前後空白トリム） |

### 3.4 レスポンス圧縮（gzip）
- リクエストヘッダー `Accept-Encoding` に `gzip` を含み、かつ JSON レスポンス本文が `1024 bytes` 以上の場合、Lambda 側で gzip 圧縮（`Content-Encoding: gzip`, `Vary: Accept-Encoding`, `isBase64Encoded: true`）して返却します。
| `author_agent` | 空でない文字列（最大 128 文字、前後空白トリム） |
| `status` | `"draft"` / `"active"` / `"archived"`（新規既定 `"active"`） |
| `sensitivity` | `"public"` / `"private_cloud"` のみ（新規既定 `"private_cloud"`。`local` / `credential` 等は `400` 拒否） |
| `role_scopes` | 1 件以上の配列（重複除去・順序維持）。有効値: `"shared"`, `"secretary"`, `"uncensored"`（`coding` は `shared` 扱い） |
| `body_md` | 文字列、UTF-8 最大 **300KB（307,200 bytes）** |
| `created_at` / `updated_at` | サーバー自動付与、UTC ISO 8601 形式（`YYYY-MM-DDTHH:MM:SSZ`） |

---

## 4. エンドポイント一覧

| カテゴリ            | メソッド           | パス                                      | チャネル            | 概要                                                        |
| :-------------- | :------------- | :-------------------------------------- | :-------------- | :-------------------------------------------------------- |
| **ブラウザ認証セッション** | `POST`         | `/web/auth/session`                     | `web` のみ        | `/apps/*` 用 CloudFront Signed Cookies 発行（`Set-Cookie` 3種） |
|                 | `DELETE`       | `/web/auth/session`                     | `web` のみ        | `/apps/*` 用 CloudFront Signed Cookies 即時失効（`Max-Age=0`）   |
| **Artifacts**   | `GET`          | `/{ch}/artifacts`                       | `web` / `agent` | Artifact 一覧取得（ページング、`body_md` 省略）                         |
|                 | `POST`         | `/{ch}/artifacts`                       | `web` / `agent` | Artifact 新規作成（`version=1`）                                |
|                 | `GET`          | `/{ch}/artifacts/{id}`                  | `web` / `agent` | Artifact 単体取得（`body_md` 含む）                               |
|                 | `PUT`          | `/{ch}/artifacts/{id}`                  | `web` / `agent` | Artifact 楽観ロック更新（部分更新）                                    |
| **PWA バンドル**    | `PUT` / `POST` | `/{ch}/apps/{slug}/bundle`              | `web` / `agent` | PWA バンドル一括同期デプロイ（JSON / ZIP）                              |
|                 | `GET`          | `/{ch}/apps/{slug}/bundle`              | `web` / `agent` | デプロイ済みファイル一覧取得（任意で中身込み）                                   |
|                 | `GET`          | `/{ch}/apps/{slug}/bundle/{file_path}`  | `web` / `agent` | デプロイ済み単一ファイル取得                                            |
|                 | `DELETE`       | `/{ch}/apps/{slug}/bundle`              | `web` / `agent` | デプロイ済みバンドル全削除                                             |
| **App Records** | `GET`          | `/{ch}/apps/{slug}/records`             | `web` / `agent` | アプリ汎用レコード全件取得                                             |
|                 | `GET`          | `/{ch}/apps/{slug}/records/{key}`       | `web` / `agent` | アプリ汎用レコード単体取得                                             |
|                 | `PUT`          | `/{ch}/apps/{slug}/records/{key}`       | `web` / `agent` | アプリ汎用レコード作成・上書き保存                                         |
|                 | `DELETE`       | `/{ch}/apps/{slug}/records/{key}`       | `web` / `agent` | アプリ汎用レコード削除                                               |
| **Memories**    | `GET`          | `/{ch}/memories`                        | `web` / `agent` | Memory 一覧取得（ページング、`body_md` 省略）                           |
|                 | `POST`         | `/{ch}/memories`                        | `web` / `agent` | Memory 新規作成（`version=1`）                                  |
|                 | `GET`          | `/{ch}/memories/{id}`                   | `web` / `agent` | Memory 単体取得（`body_md` 含む）                                 |
|                 | `PUT`          | `/{ch}/memories/{id}`                   | `web` / `agent` | Memory 楽観ロック更新（旧版を `VER#` 退避）                             |
|                 | `GET`          | `/web/memories/{id}/versions`           | **`web` のみ**    | 退避済み更新履歴一覧取得（降順）                                          |
|                 | `POST`         | `/web/memories/{id}/rollback`           | **`web` のみ**    | 指定バージョンからの非破壊ロールバック                                       |
| **権限リクエスト**     | `POST`         | `/agent/permission-requests`            | **`agent` のみ**  | 新規アプリ権限（`allowed_apps` / `deployable_apps`）要求             |
|                 | `GET`          | `/{ch}/permission-requests`             | `web` / `agent` | 権限リクエスト一覧取得（`agent` は自リクエストのみ）                            |
|                 | `GET`          | `/{ch}/permission-requests/{id}`        | `web` / `agent` | 権限リクエスト単体取得（`agent` は自リクエストのみ）                            |
|                 | `POST`         | `/web/permission-requests/{id}/approve` | **`web` のみ**    | 権限リクエスト承認・SSM パラメータ更新                                     |
|                 | `POST`         | `/web/permission-requests/{id}/reject`  | **`web` のみ**    | 権限リクエスト却下（SSM 未変更）                                        |
| **エージェント権限**    | `GET`          | `/web/agents`                           | **`web` のみ**    | エージェント一覧と現在権限取得（`sha256` 除外）                              |
|                 | `PUT`          | `/web/agents/{name}/apps`               | **`web` のみ**    | エージェントの `allowed_apps` / `deployable_apps` 直接更新           |
| **プッシュ通知**      | `GET`          | `/web/push/vapid-public-key`            | **`web` のみ**    | VAPID 公開鍵取得（SSM 未設定時 `503`）                                |
|                 | `POST`         | `/web/apps/{slug}/push/subscriptions`   | **`web` のみ**    | アプリ別 PushSubscription upsert（`hub` 以外は Artifact 存在確認）        |
|                 | `DELETE`       | `/web/apps/{slug}/push/subscriptions`   | **`web` のみ**    | 指定 `endpoint` の購読削除（未存在でも成功）                              |
|                 | `POST`         | `/agent/apps/{slug}/push/send`          | **`agent` のみ**  | アプリ別プッシュ通知送信（`allowed_apps`＋Artifact `role_scopes` 認可）     |

---

## 5. Artifacts API（[artifacts.py](../backend/src/handlers/artifacts.py)）

削除エンドポイントは持たず、`status: "archived"` で論理管理します。履歴退避は行いません。

### `GET /{channel}/artifacts`
- **クエリ**: `role`, `status`, `artifact_kind`（`"pwa"` / `"doc"`）, `limit`, `cursor`
- **レスポンス `200 OK`**: `{"items": [ArtifactSummary...], "next_cursor": "<cursor>|null"}`（`body_md`・`bundle_files` は除外。doc バンドルがある場合は `bundle_file_count` を含む）

### `GET /{channel}/artifacts/{id}`
- **レスポンス `200 OK`**: `{"item": Artifact}`（`body_md` および doc バンドル登録時は `bundle_files`・`bundle_file_count` を含む）
- **主なエラー**: `403 FORBIDDEN`（権限外ロール）、`404 NOT_FOUND`

### `POST /{channel}/artifacts`
- **リクエストボディ（JSON）**:
  - 必須: `id`, `title`, `author_agent`, `role_scopes`（1 件以上）, `app_slug`（`artifact_kind == "pwa"` 時）
  - 任意: `status`（既定 `"active"`）, `sensitivity`（既定 `"private_cloud"`）, `artifact_kind`（`"pwa"` / `"doc"`、既定 `"doc"`）, `app_slug`, `related_ids`（文字列配列）, `tags`（文字列配列）, `body_md`（既定 `""`）
- **レスポンス `201 Created`**: `{"item": Artifact}`（`version: 1` 自動付与）
- **主なエラー**: `400 VALIDATION_ERROR`, `403 FORBIDDEN`, `409 CONFLICT`（ID 重複）

### `PUT /{channel}/artifacts/{id}`
- **リクエストボディ（JSON）**:
  - 必須: `expected_version`（1 以上の整数。`version` 属性未付与の旧データは `1` とみなす）
  - 任意（省略フィールドは既存値を維持する部分更新）: `title`, `author_agent`, `status`, `sensitivity`, `role_scopes`, `artifact_kind`, `app_slug`（`null` で解除可、ただし `pwa` 時は必須）, `related_ids`, `tags`, `body_md`
- **レスポンス `200 OK`**: `{"item": Artifact}`（`version = expected_version + 1`、`created_at`・`bundle_files`・`bundle_file_count` は維持）
- **主なエラー**: `400`, `403`（変更前後いずれかの `role_scopes` 権限外）, `404`, `409`（`details.current_version` 付き）

### doc Artifact 専用バンドル API（[doc_bundles.py](../backend/src/handlers/doc_bundles.py)）
S3 の `apps/_docs/{id}/` 配下に複数 `.md`＋画像を保存し、更新・削除時に CloudFront（`/apps/_docs/{id}/*`）のキャッシュ無効化と親 Artifact `META` の `bundle_files` / `bundle_file_count` 同期を行います。認可は親 Artifact の `role_scopes` で判定します（`artifact_kind == "doc"` かつ `id` に `..` を含まないこと）。

- **共通制約**: パスは Unicode NFC 正規化・最大 256 文字・ドット始まり/`..` 禁止・日本語可。許可拡張子は `.md`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.svg`。最低 1 件の `.md` 必須、最大 **100 ファイル**・展開後合計 **4MiB**。
- **`PUT` / `POST /{channel}/artifacts/{id}/bundle`**: JSON（`{"files": {...}}`）または ZIP（`Content-Type: application/zip`）で一括同期デプロイ。`200 OK`: `{"artifact_id", "url_path", "uploaded", "deleted", "total_bytes", "bundle_file_count", "invalidation_id"}`
- **`GET /{channel}/artifacts/{id}/bundle`**: ファイル一覧（`?include_content=true` で中身込み、合計文字数上限超過時は `413`）。`200 OK`: `{"artifact_id", "url_path", "files": [...]}`
- **`GET /{channel}/artifacts/{id}/bundle/{file_path}`**: 単一ファイル取得。`200 OK`: `{"artifact_id", "path", "size", "content_type", "encoding", "content"}`
- **`DELETE /{channel}/artifacts/{id}/bundle`**: S3 バンドル全削除＋CloudFront Invalidation＋`META` の `bundle_files` / `bundle_file_count` 削除。`200 OK`: `{"deleted": true, "artifact_id", "deleted_files", "invalidation_id"}`

---

## 6. PWA バンドル API（[app_bundles.py](../backend/src/handlers/app_bundles.py)）

S3 の `apps/{slug}/` 配下を管理し、更新・削除時に CloudFront（`/apps/{slug}/*`）のキャッシュ無効化を実行します。

### 共通制約
- **予約スラッグ保護**: `slug == "hub"` の `PUT` / `POST` / `DELETE` は `403 FORBIDDEN`（CDK デプロイ専用）。
- **ファイルパス検証**: 最大 256 文字、`\`・先頭/末尾 `/`・制御文字・`.` / `..` / 空セグメント禁止。
- **許可拡張子（16 種）**: `.html`, `.js`, `.mjs`, `.css`, `.json`, `.webmanifest`, `.svg`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.ico`, `.txt`, `.md`, `.woff2`（`Content-Type` はサーバー側で決定）。
- **サイズ・件数上限**: 最大 **50 ファイル**、展開後合計 **4MiB（4,194,304 bytes）**、ルート直下 `index.html` 必須。

### `PUT` / `POST /{channel}/apps/{slug}/bundle`
- **リクエスト（2 形式対応）**:
  1. **JSON 形式**（`Content-Type: application/json` または省略）:
     ```json
     {
       "files": {
         "index.html": "<!doctype html>...",
         "app.js": { "content": "console.log('ok');", "encoding": "utf-8" },
         "icons/icon.png": { "content": "<base64>", "encoding": "base64" }
       }
     }
     ```
  2. **ZIP 形式**（`Content-Type: application/zip` または `application/octet-stream`）: ルート直下に `index.html` を含む ZIP バイナリ（ZIP 爆弾対策・重複パス検証あり）。
- **動作**: 全ファイルを `CacheControl: no-cache` で S3 へアップロードし、バンドルに含まれない既存オブジェクトを削除後、CloudFront Invalidation を発行。
- **レスポンス `200 OK`**:
  ```json
  {
    "app_slug": "my-tool",
    "url_path": "/apps/my-tool/",
    "uploaded": ["app.js", "index.html"],
    "deleted": ["old.js"],
    "total_bytes": 1234,
    "invalidation_id": "IXXXXXXXX"
  }
  ```

### `GET /{channel}/apps/{slug}/bundle`
- **クエリ**: `include_content`（`true` / `1` / `yes` で各ファイルの中身を同梱。合計文字数が `4,194,304` 超の場合は `413 PAYLOAD_TOO_LARGE`）
- **レスポンス `200 OK`**:
  ```json
  {
    "app_slug": "my-tool",
    "url_path": "/apps/my-tool/",
    "files": [
      {
        "path": "index.html",
        "size": 512,
        "last_modified": "2026-12-14T00:00:00+00:00",
        "content_type": "text/html; charset=utf-8",
        "encoding": "utf-8",
        "content": "..."
      }
    ]
  }
  ```
  ※ `include_content` 未指定時は `content_type` / `encoding` / `content` を含みません。テキスト拡張子は `utf-8`、バイナリは `base64`。
- **主なエラー**: `403`, `404`（未デプロイ）, `413`

### `GET /{channel}/apps/{slug}/bundle/{file_path}`
- **パス**: `{file_path}` はサブディレクトリを含む相対パス（例：`icons/icon-192.png`）。
- **レスポンス `200 OK`**: `{"app_slug", "path", "size", "content_type", "encoding", "content"}`
- **主なエラー**: `400`（パス/拡張子不正）, `403`, `404`, `413`

### `DELETE /{channel}/apps/{slug}/bundle`
- **動作**: `apps/{slug}/` 配下の全オブジェクトを削除し、CloudFront Invalidation を発行。
- **レスポンス `200 OK`**: `{"deleted": true, "app_slug": "my-tool", "deleted_files": [...], "invalidation_id": "..."}`
- **主なエラー**: `403`（`hub` または権限外）, `404`（未デプロイ）

---

## 7. アプリ汎用データ API（[app_records.py](../backend/src/handlers/app_records.py)）

DynamoDB の `PK = APP#<slug>, SK = DATA#<key>` を操作します（`allowed_apps` 認可）。楽観ロックは未実装で、`PUT` / `PATCH` / `batch` は上書きまたはマージ更新です。

### `GET /{channel}/apps/{slug}/records`
- **クエリパラメータ（すべて任意）**:
  - `prefix`: `key` の前方一致（`begins_with(SK, 'DATA#' + prefix)`）。`from` / `to` と同時指定は `400`。
  - `from` / `to`: `key` の範囲指定（`SK BETWEEN`）。`from > to` は `400`。
  - `order`: `asc`（既定） / `desc`（`SK` 降順）。
  - `limit`: `1〜500` の整数（既定 `100`）。
  - `cursor`: 前回レスポンスの `next_cursor`（Base64URL 不透明カーソル。別アプリ・不正形式は `400`）。
  - `fields`: 取得するトップレベル属性名のカンマ区切り指定（最大 30 件、DynamoDB `ProjectionExpression` で転送量削減。`app_slug`・`key` は常時含まれます）。
- **レスポンス `200 OK`**: `{"app_slug": "<slug>", "items": [Record...], "next_cursor": "<cursor>|null"}`

### `GET /{channel}/apps/{slug}/records/{key}`
- **レスポンス `200 OK`**: `{"item": Record}`（存在しない場合は `404 NOT_FOUND`）

### `PUT /{channel}/apps/{slug}/records/{key}`
- **リクエストボディ**: 任意の JSON オブジェクト（UTF-8 シリアライズ後 **300KB 上限**）。システム予約キー（`PK`, `SK`, `GSI1PK`, `GSI1SK`, `app_slug`, `key`, `created_at`, `updated_at`）は自動管理され、リクエスト内の同名キーは無視されます。
- **レスポンス `200 OK`**: `{"item": Record}`（既存レコードがある場合は `created_at` を保持し、それ以外の属性は完全置換）

### `PATCH /{channel}/apps/{slug}/records/{key}`
- **リクエストボディ**: 更新したいトップレベル属性の JSON オブジェクト（UTF-8 **300KB 上限**、予約キー除外後に 1 属性以上必須）。
- **動作**: DynamoDB `UpdateItem` 1 往復で指定属性のみをマージ更新（`created_at` は `if_not_exists` で自動設定、`updated_at` を更新。未存在キーでも upsert 作成）。
- **レスポンス `200 OK`**: `{"item": Record}`（更新後の全属性を返却）

### `POST /{channel}/apps/{slug}/records/batch`
- **リクエストボディ**: `{"put": [{"key": "...", "data": {...}}], "delete": ["..."]}`（`put` / `delete` 合計 **1〜100 件**、同一リクエスト内のキー重複は `400`、各 `data` は 300KB 上限）。
- **動作**: 25 件ずつ `BatchWriteItem` で一括書き込み・削除（`put` は無条件上書き、`created_at` / `updated_at` ともに現在時刻を設定）。
- **レスポンス `200 OK`**: `{"app_slug": "<slug>", "put_count": N, "deleted_count": M}`

### `POST /{channel}/apps/{slug}/records/batch-get`
- **リクエストボディ**: `{"keys": ["k1", "k2"], "fields": ["title", "price"]}`（`keys` は **1〜100 件**、`fields` は任意）。
- **動作**: `BatchGetItem` で一括取得し、指定キー順の `items` と未存在キーの `missing_keys` を返却。
- **レスポンス `200 OK`**: `{"app_slug": "<slug>", "items": [Record...], "missing_keys": ["..."]}`

### `DELETE /{channel}/apps/{slug}/records/{key}`
- **レスポンス `200 OK`**: `{"deleted": true, "app_slug": "<slug>", "key": "<key>"}`
- **主なエラー**: `403`, `404`（対象レコードが存在しない場合）

---

## 8. Memory API（[memories.py](../backend/src/handlers/memories.py)）

> [!NOTE]
> Memory の運用仕様は一部検討中のため、以下は現行実装のリファレンスです。削除エンドポイントは持たず、`status: "archived"` で論理管理します。

### `GET /{channel}/memories`
- **クエリ**: `role`, `status`, `tier`（`"core"` / `"on_demand"`）, `tag`, `limit`, `cursor`
- **レスポンス `200 OK`**: `{"items": [MemorySummary...], "next_cursor": "<cursor>|null"}`（`body_md` 除外）

### `GET /{channel}/memories/{id}`
- **レスポンス `200 OK`**: `{"item": Memory}`（`body_md` 含む）

### `POST /{channel}/memories`
- **リクエストボディ**: 必須 `id`, `title`, `author_agent`, `role_scopes`／任意 `status`（既定 `"active"`）, `sensitivity`（既定 `"private_cloud"`）, `tier`（既定 `"on_demand"`）, `tags`, `body_md`
- **レスポンス `201 Created`**: `{"item": Memory}`（`version: 1` 自動付与、重複 ID は `409 CONFLICT`）

### `PUT /{channel}/memories/{id}`
- **リクエストボディ**: 必須 `expected_version`／任意（部分更新） `title`, `author_agent`, `status`, `sensitivity`, `role_scopes`, `tier`, `tags`, `body_md`
- **動作**: `TransactWriteItems` で `SK = META` を `version + 1` へ更新すると同時に、旧版を `SK = VER#<6桁ゼロ埋め>`（`ttl = +90日`, `archived_at` 付き, GSI1 属性なし）へアトミック退避。
- **レスポンス `200 OK`**: `{"item": Memory}`（競合時 `409 CONFLICT`）

### `GET /web/memories/{id}/versions`（`web` 専用）
- **レスポンス `200 OK`**: `{"memory_id": "<id>", "items": [ArchivedMemory...]}`（`VER#` 降順、各要素に `body_md`・`archived_at`・`ttl` を含む）

### `POST /web/memories/{id}/rollback`（`web` 専用）
- **リクエストボディ**: 必須 `target_version`（1 以上の整数）、任意 `expected_version`
- **動作**: 現在版を `VER#` へ退避したうえで、指定バージョンの内容を `version + 1`・`restored_from_version: target_version` として非破壊復元。
- **レスポンス `200 OK`**: `{"item": Memory}`（競合時 `409`、対象バージョンなし `404`）

---

## 9. 権限リクエスト・エージェント権限 API（[permission_requests.py](../backend/src/handlers/permission_requests.py)）

エージェントから新規アプリの `allowed_apps` / `deployable_apps` 権限を要求し、管理画面（`/apps/hub/` の「権限」タブ）からユーザーが承認・却下・取消するためのエンドポイントです。承認・更新時は SSM Parameter Store（`/agent-hub/agent-tokens`, `SecureString`）を直接更新します（API Gateway 5 分＋Authorizer Lambda 60 秒の 2 層キャッシュにより、エージェント側反映まで最大約 6 分）。予約スラッグ `hub` は要求・設定できません。

### `POST /agent/permission-requests`（`agent` 専用）
- **リクエストボディ**: 必須 `app_slug`／任意 `permissions`（`["allowed_apps"]` / `["deployable_apps"]` / 両方、既定 `["allowed_apps"]`）, `reason`（最大 1000 文字）
- **動作**: `agent_name` はトークン主体を自動設定。既に権限保持済み（SSM 最新状態含む）または重複する `pending` リクエストがある場合は `409 CONFLICT`、予約スラッグ `hub` は `403 FORBIDDEN`。
- **レスポンス `201 Created`**: `{"item": PermissionRequest}`

### `GET /{channel}/permission-requests` / `GET /{channel}/permission-requests/{id}`
- **クエリ（一覧）**: `status`（`pending` / `approved` / `rejected`）, `agent_name`（`web` のみ）, `limit`, `cursor`
- **可視性**: `agent` チャネルでは自エージェントのリクエストのみ参照可能（他エージェント ID 指定は `403 FORBIDDEN`）。
- **レスポンス `200 OK`**: 一覧 `{"items": [...], "next_cursor": "...|null"}`／単体 `{"item": PermissionRequest}`

### `POST /web/permission-requests/{id}/approve`（`web` 専用）
- **リクエストボディ（任意・空可）**: `permissions`（省略時は申請内容をそのまま承認。片方のみの部分承認や、管理者判断で両方付与する上書きも可）, `review_note`（最大 500 文字）
- **動作**: DynamoDB を条件付きで `approved` へ遷移させたうえで SSM `/agent-hub/agent-tokens` の対象エージェントに権限を重複なく追加（SSM 更新失敗時は `pending` へロールバック）。
- **レスポンス `200 OK`**: `{"item": PermissionRequest, "agent": SanitizedAgent, "cache_ttl_seconds": 360}`（`sha256` は含めない）

### `POST /web/permission-requests/{id}/reject`（`web` 専用）
- **リクエストボディ（任意・空可）**: `review_note`（最大 500 文字）
- **動作**: SSM を変更せず `status = "rejected"` へ更新。
- **レスポンス `200 OK`**: `{"item": PermissionRequest}`

### `GET /web/agents`（`web` 専用）
- **動作**: SSM から全エージェントの `{name, allowed_roles, allowed_apps, deployable_apps}`（`sha256` 除外、同一 `name` の複数トークンは集約）を返却。
- **レスポンス `200 OK`**: `{"agents": [SanitizedAgent...], "cache_ttl_seconds": 360}`

### `PUT /web/agents/{name}/apps`（`web` 専用）
- **リクエストボディ**: `allowed_apps` / `deployable_apps`（少なくとも一方、`*` または有効な slug 配列、`hub` 不可）を指定し、SSM を直接更新（取消・手動追加用）。
- **レスポンス `200 OK`**: `{"agent": SanitizedAgent, "cache_ttl_seconds": 360}`

---

## 10. PWA プッシュ通知 API（[push.py](../backend/src/handlers/push.py)）

アプリ単位（`/apps/<slug>/` の Service Worker スコープ単位）で Web Push（VAPID / RFC 8291 `aes128gcm`）購読と通知送信を行うエンドポイントです。導入・組み込み手順や制約・未確認事項は [docs/push-notifications.md](./push-notifications.md) を参照してください。

### `GET /web/push/vapid-public-key`（`web` 専用）
- **動作**: SSM Parameter Store の公開鍵専用パラメータ（既定 `/agent-hub/vapid-public-key`, `String`）から公開鍵（base64url）を読み込み返却（TTL 既定 300 秒キャッシュ、`VAPID_CACHE_TTL_SECONDS`）。`ApiFunction` は秘密鍵入りパラメータ（`/agent-hub/vapid-keys`）へアクセスしません。
- **レスポンス `200 OK`**: `{"publicKey": "<base64url>"}`（`Cache-Control: no-store`）
- **主なエラー**: `403 FORBIDDEN`（`agent` チャネル呼び出し）、`503 PUSH_NOT_CONFIGURED`（SSM パラメータ未設定・形式不正）

### `POST /web/apps/{slug}/push/subscriptions`（`web` 専用）
- **リクエストボディ**: `{"endpoint": "https://...", "keys": {"p256dh": "<base64url 65B>", "auth": "<base64url 16B>"}}`
  - `endpoint` は `https://`・ポート 443・認証情報なし・`#fragment` / 制御文字なし・空パス `/` 禁止・既知プッシュサービスホスト（`fcm.googleapis.com`, `web.push.apple.com`, `*.push.apple.com`, `updates.push.services.mozilla.com`, `*.notify.windows.com`）のみ許可（SSRF 対策）。
  - `slug != "hub"` の場合は GSI1（`TYPE#artifact`）で `app_slug == slug` かつ `artifact_kind == "pwa"` かつ `status != "archived"` の Artifact 存在確認を実施（0 件は `404`）。
  - アプリ当たりの購読上限は 100 件（新規超過は `400`、既存 `endpoint` の upsert は許可）。
- **動作**: `PK = PUSH#{slug}, SK = SUB#{sha256(endpoint)}` へ upsert（既存時は `created_at` を保持）。
- **レスポンス `200 OK`**: `{"subscribed": true, "app_slug": "<slug>", "created_at": "...", "updated_at": "..."}`（`endpoint`・鍵は返さない）

### `DELETE /web/apps/{slug}/push/subscriptions`（`web` 専用）
- **リクエストボディ**: `{"endpoint": "https://..."}`
- **動作**: 該当購読を削除（存在しない場合も成功扱い）。
- **レスポンス `200 OK`**: `{"deleted": true, "app_slug": "<slug>"}`

### `POST /agent/apps/{slug}/push/send`（`agent` 専用）
- **認可**:
  1. `auth.can_access_app(slug)`（`allowed_apps` に `{slug}` または `"*"`）必須（権限外は `403`）。※`hub` は予約 slug のため `allowed_apps` に個別付与できず、`"*"` を持つエージェントのみ送信可。
  2. `slug != "hub"` の場合、GSI1 から `app_slug == slug` かつ `artifact_kind == "pwa"` かつ `status != "archived"` の Artifact を全件収集し、0 件は `404`、全件の `role_scopes` を `auth.can_read_roles(...)` で満たさなければ `403`（フェイルクローズ）。
- **リクエストボディ**:
  - 必須: `title`（1〜200 文字）, `body`（1〜1000 文字）
  - 任意: `url`（既定 `/apps/{slug}/`、自アプリ配下 `/apps/{slug}/` 始まりの同一オリジン相対パスのみ・他アプリ/外部 URL/`//`/`..`/制御文字不可）, `tag`（最大 128 文字）, `ttl`（整数 `0〜2419200`、既定 `86400`）, `urgency`（`"very-low"` / `"low"` / `"normal"` / `"high"`、既定 `"normal"`）
  - ペイロード上限: 通知 JSON（UTF-8）が 3,993 バイト超の場合は購読 0 件でも `400 VALIDATION_ERROR`。
- **動作**: `PK = PUSH#{slug}` の全購読を取得。購読 0 件なら `PushSenderFunction` を呼ばず `200 {sent:0, failed:0, removed:0}` を返却。1 件以上ある場合は Node.js 送信 Lambda（`PushSenderFunction`）を Invoke し、プッシュサービスが `404` / `410` を返した購読を個別に DynamoDB から自動削除します。
- **レスポンス `200 OK`**: `{"app_slug": "<slug>", "sent": N, "failed": M, "removed": K}`（件数のみ。`endpoint`・鍵は返さない）
- **主なエラー**: `400 VALIDATION_ERROR`, `403 FORBIDDEN`, `404 NOT_FOUND`, `502 PUSH_SEND_FAILED`, `503 PUSH_NOT_CONFIGURED`
