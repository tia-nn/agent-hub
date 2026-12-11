# Memory の仕組み

本ドキュメントは、`agent-hub` の2軸構成のうち **Memory（共通メモリ）** の概念、ロール別可視性分離、ネイティブ記憶への委譲方針、および「承認なし自動保存 ＋ 事後ロールバック型」ガードレールの実装仕様をまとめたガイドです。全体設計の正本は [docs/architecture.md](./architecture.md)、テンプレートは [templates/memory.md](../templates/memory.md) を参照してください。

---

## 1. Memory の位置づけ（Artifacts との違い）

Memory は、各エージェントがタスク実行時に前提として参照する **「今の状態・好み・進行中の方針」** を保持する軸です。

| 観点 | Memory | Artifacts（参考） |
| :--- | :--- | :--- |
| **役割** | エージェントが前提として読む現在の状態・好み・横断ルール | 調査結果・設計書・軽量独立 PWA などの永続成果物 |
| **更新スタイル** | **トピック別短文の上書き更新**（肥大化を防ぎ最新状態を維持） | 新規作成・適宜更新（`pwa` / `doc`） |
| **履歴・保護** | **`expected_version` 楽観ロック ＋ 旧版自動退避（TTL 90 日）＋ 非破壊ロールバック** | `POST` / `PUT` 分離（履歴退避なし） |
| **読込優先度** | `tier`（`core` 常時読込 / `on_demand` 必要時読込）で分類 | 一覧・ランチャー・ID 参照 |

---

## 2. ロール別可視性（`role_scopes`）× 機密レベル（`sensitivity`）

Memory は `role_scopes` によってロール間の可視性を厳格に分離し、許可外ロールのメモリは API 層で物理的に遮断します。

| メモリ区分 | `role_scopes` | `sensitivity` / 保存先 | 扱う内容の例・運用方針 |
| :--- | :--- | :--- | :--- |
| **全ロール共通** | `["shared"]` | `private_cloud`（AWS DynamoDB）<br>※公開可能な基本方針のみ GitHub `memory/context.md`（`public`） | 回答スタイル、言語方針、自分の大枠プロファイル、横断目標 |
| **秘書ロール限定** | `["secretary"]` | `private_cloud`（AWS DynamoDB）<br>※認証情報は各ツール独自管理（保存禁止） | 日常の予定傾向、生活習慣、人間関係メモ、外部サービス連携の前提 |
| **無検閲ロール限定** | `["uncensored"]` | `private_cloud`（AWS DynamoDB、極秘相談含む正本。認証情報は保存禁止） | 創作の世界観・キャラ設定、表現制約緩和が要る思考実験や個人・極秘相談の文脈 |
| **コーディング横断** | `["coding"]` | `private_cloud`（AWS DynamoDB、最小限） | 複数プロジェクト横断の技術方針・共通環境メモのみ |

※`task` ロール（Gemini Tasks）は現時点で AWS API へ直接アクセスできないため、Memory の `role_scopes` は非対応（対象外）としています。Gemini Tasks の成果物を AWS へ残す場合は、回収側のエージェントが自身の許可ロールまたは `shared` で保存します。

### 個別プロジェクト記憶の委譲方針（`coding` ロール）
- **個別プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` の `coding` メモリには重複登録しません。
- `agent-hub` 側の `coding` メモリには、複数プロジェクトを横断する最小限の技術方針・共通環境メモのみを保持します。

### API 層でのロール権限チェック（実装：[backend/src/common/auth_context.py](../backend/src/common/auth_context.py)）
- **エージェント向け（`/agent/*`）**: Lambda Authorizer が Bearer トークンに紐づく `allowed_roles` を付与します。
  - **読込（`can_read_roles`）**: アイテムの `role_scopes` と `allowed_roles` に 1 つ以上重なりがあれば許可。
  - **書込（`can_write_roles`）**: アイテムの `role_scopes` すべてが `allowed_roles` に包含されている場合のみ許可（更新時は変更前・変更後双方を検証し、権限外ロールへの改変・漏洩を防止）。
- **ブラウザ向け（`/web/*`）**: 個人専用 Cognito ユーザーは全ロール（`shared` / `secretary` / `coding` / `uncensored`）の閲覧・編集・ロールバックが可能です。

---

## 3. 「承認なし自動保存 ＋ 事後ロールバック型」ガードレール

日々の運用摩擦を減らすためエージェントによる承認なし更新を許可する一方、誤上書きやデータ破損を防ぐための多層ガードレールをバックエンド API（[backend/src/handlers/memories.py](../backend/src/handlers/memories.py)）で強制しています。

```mermaid
sequenceDiagram
    participant Agent as エージェント / 管理画面 PWA
    participant API as Lambda (memories.py)
    participant DDB as DynamoDB (agent-hub-items)

    Agent->>API: POST /memories (新規作成)
    API->>DDB: PutItem (SK=META, version=1, attribute_not_exists(PK))
    DDB-->>Agent: 201 Created (重複時は 409 Conflict)

    Agent->>API: PUT /memories/{id} (expected_version=1)
    API->>DDB: TransactWriteItems<br/>1) Put SK=META (version=2, 条件: version=1)<br/>2) Put SK=VER#000001 (旧版退避, ttl=+90日, GSI1なし)
    DDB-->>Agent: 200 OK (競合時は 409 Conflict)

    Agent->>API: POST /web/memories/{id}/rollback (target_version=1)
    API->>DDB: GetItem SK=VER#000001
    API->>DDB: TransactWriteItems<br/>1) Put SK=META (version=3, restored_from_version=1)<br/>2) Put SK=VER#000002 (現在版退避, ttl=+90日)
    DDB-->>Agent: 200 OK (非破壊復元)
```

### 4 つの保護メカニズム
1. **`POST`（新規）と `PUT`（更新）の分離**:
   - `POST` はサーバ側で `version = 1` を自動採番し、`ConditionExpression="attribute_not_exists(PK)"` により既存 ID への誤上書きを `409 Conflict` で防ぎます。
   - `PUT` は `expected_version`（1 以上の整数）を必須とし、バージョン不一致時は `409 Conflict`（`current_version` 付き）を返して先書き消失を防ぎます。
2. **`TransactWriteItems` による旧版の自動退避（TTL 90 日）**:
   - 更新成功と同時に、旧版スナップショットを `SK = VER#<6桁ゼロ埋め>`（例：`VER#000001`、辞書順ソート保証）としてアトミックに保存します。
   - 退避レコードには **`ttl = now + 90日（7,776,000 秒）`** と `archived_at` を付与し、約 3 ヶ月後に DynamoDB TTL で自動整理します。
   - 退避レコードには **`GSI1PK` / `GSI1SK` を付与しない**（疎インデックス）ため、一覧クエリに過去履歴が混入しません。
3. **管理画面 PWA からの非破壊ロールバック**:
   - `/apps/hub/` の Memory タブから `GET /web/memories/{id}/versions` で履歴を確認し、`POST /web/memories/{id}/rollback` で 1 クリック復元できます。
   - 復元時は現在版も `VER#` へ退避したうえで **`version + 1` の新版**（`restored_from_version` 付き）として書き込むため、ロールバック自体もやり直し可能です。
4. **機密レベルの厳格検証とサイズ上限**:
   - `sensitivity` は `public` / `private_cloud` のみを許可し、それ以外の値は `400 Bad Request` で拒否します（クレデンシャル等は各エージェント独自の仕組みで管理し、Memory には保存しません）。
   - `body_md` のサイズ上限は UTF-8 で **300KB（`MAX_BODY_BYTES`）** に制限し、冗長ログ蓄積による肥大化を防ぎます。

---

## 4. DynamoDB スキーマ・メタデータ仕様・API 一覧

### 4.1 DynamoDB キー設計（テーブル `agent-hub-items`）
- **最新アイテム**: `PK = ITEM#<id>`, `SK = META`
- **更新履歴スナップショット**: `PK = ITEM#<id>`, `SK = VER#<6桁ゼロ埋め>`（`ttl` 付き、`GSI1` 属性なし）
- **一覧用疎インデックス（GSI1）**: `GSI1PK = TYPE#memory`, `GSI1SK = <updated_at>#<id>`（更新日時降順で取得）

### 4.2 メタデータ属性（YAML frontmatter / DynamoDB 共通）

| 属性 | 必須 | 制約・値の例 |
| :--- | :---: | :--- |
| `id` | 必須 | 先頭英数字・以降英数字/`._-` の 1〜128 文字（例：`mem-coding-style-001`） |
| `type` | 必須 | `memory` 固定 |
| `title` | 必須 | 空でない文字列（最大 512 文字） |
| `author_agent` | 必須 | `antigravity` / `meta-muse` / `openclaw-local` / `user`（最大 128 文字） |
| `status` | 任意（既定 `active`） | `draft` → `active` → `archived` |
| `sensitivity` | 任意（既定 `private_cloud`） | `public` / `private_cloud`（これ以外の値は `400` 拒否） |
| `role_scopes` | **必須** | `["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]` の 1 件以上（`task` は AWS 非接続のため対象外） |
| `tier` | 任意（既定 `on_demand`） | `core`（常時読込） / `on_demand`（必要時のみ読込） |
| `version` | 自動管理 | 楽観ロック用整数（新規は `1`、更新・ロールバックごとに `+1`） |
| `tags` | 任意 | タグ文字列配列（重複自動除去） |
| `body_md` | 任意 | Markdown 本文（UTF-8 最大 **300KB**） |
| `created_at` / `updated_at` | 自動付与 | ISO 8601 形式 |

### 4.3 Memory API エンドポイント

| エンドポイント | チャネル | 用途・主なパラメータ |
| :--- | :--- | :--- |
| `GET /{channel}/memories` | `web` / `agent` | 許可ロール内の Memory 一覧を新しい順で取得（クエリフィルタ：`role`, `status`, `tier`, `tag`）。一覧は本文（`body_md`）を含まないメタデータのみを返し、`limit`（既定 50・最大 100）と `cursor`（前ページの `next_cursor`）でページングする。`next_cursor` が `null` なら最終ページ。本文は単体取得で取得する |
| `GET /{channel}/memories/{id}` | `web` / `agent` | 単一取得（権限外ロールは `403`） |
| `POST /{channel}/memories` | `web` / `agent` | 新規作成（`version = 1` 自動採番、重複 ID は `409`） |
| `PUT /{channel}/memories/{id}` | `web` / `agent` | 楽観ロック更新（`expected_version` 必須、旧版を `VER#` へ退避、競合は `409`） |
| `GET /web/memories/{id}/versions` | `web` のみ | 退避済み更新履歴（`VER#`）を降順で一覧取得 |
| `POST /web/memories/{id}/rollback` | `web` のみ | 非破壊ロールバック（`target_version` 必須、`expected_version` 任意） |

---

## 5. 保存先の使い分け（2層分離）

| 機密レベル・用途 | 保存先 |
| :--- | :--- |
| 公開可能な基本方針コンテキスト（`public`） | GitHub パブリックリポジトリ [memory/context.md](../memory/context.md) または AWS DynamoDB |
| 個人専用のロール別共通メモリ（`private_cloud`） | **AWS DynamoDB**（GitHub 公開禁止。クレデンシャルは各エージェント独自管理とし保存しない） |

---

## 関連ドキュメント
- 全体設計書（正本）: [docs/architecture.md](./architecture.md)
- Artifacts の仕組み: [docs/artifacts.md](./artifacts.md)
- タスク移譲の仕組みと基準: [docs/agent-delegation.md](./agent-delegation.md)
- API 呼び出し例: [docs/api-patterns.md](./api-patterns.md)
