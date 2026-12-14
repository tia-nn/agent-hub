# API・CLI 呼び出し・同期コマンドリファレンス

本ドキュメントは共通スキル（`agent-hub-artifacts` / `agent-hub-delegation`）から参照する、`curl` + `jq` / OpenClaw CLI / `git` / `gh` を使った実行パターン集です。
シェル変数の直接文字列連結による JSON エスケープ破損を防ぐため、ペイロード組み立てには **`jq -n`** を使用します。

---

## 1. 利用する環境変数（各実行環境で設定）

クレデンシャル管理は各エージェント環境独自の仕組みへ委譲しており、本リポジトリには `.env.example` 等の設定ファイルを置きません。CLI から API や外部コマンドを呼び出す際は、実行環境に以下の環境変数を設定して利用します（実トークンや実 IP は Git に保存禁止）。

| 環境変数名 | 用途 | 設定例 |
| :--- | :--- | :--- |
| `AGENT_HUB_API_BASE_URL` | AWS 個人専用クラウド API Gateway のベース URL | `https://<api-id>.execute-api.ap-northeast-1.amazonaws.com` |
| `AGENT_HUB_API_TOKEN` | エージェント用 Bearer トークン（`generate_agent_token.py` で発行）。**Meta Muse では設定しない**（下記の注記を参照） | `<YOUR_AGENT_BEARER_TOKEN>` |
| `OPENCLAW_LOCAL_CLI` | OpenClaw（ローカル）同期 CLI コマンドまたは SSH ラッパー（実機確認後） | `<openclaw-cli-command-or-ssh-wrapper>` |
| `AGENT_HUB_DIR` | 各環境に clone した `agent-hub` リポジトリのローカルパス（スキルからの `docs/` 参照用） | `/path/to/agent-hub` |
| `AGENT_HUB_REPO` | `gh` CLI 連携用の GitHub リポジトリ識別子（任意） | `<github-owner>/<repo-name>` |

> [!IMPORTANT]
> **Meta Muse の例外**: Meta Muse 環境では平文トークンを環境変数に置かない。Bearer トークンは Meta Muse のネイティブなシークレット保管機構に登録し、Meta Muse 側の専用ヘルパー経由で付与する（ヘルパーの使い方は Meta Muse 側で管理し、本リポジトリには記載しない）。また Meta Muse VM 内では `gh` CLI の認証を完了できないため、GitHub 操作は公式 GitHub コネクター経由とする。

---

## 2. AWS 個人専用クラウド API（デプロイ済み・実運用中）

> [!NOTE]
> 以下はデプロイ済み AWS 基盤（`infra/`・`backend/`）のエンドポイント例です。Meta Muse 環境では平文トークンを環境変数に置けないため、本章の `curl` 例はそのまま使わず、ネイティブなシークレット保管機構に登録したトークンを専用ヘルパー経由で付与して呼び出します（実機確認済み。§1 の注記を参照）。
> クレデンシャルや接続秘匿情報は AWS API にも送信しないでください。

### 2.1 Memory の一覧取得・新規作成（`POST`）・更新（`PUT`）・ロールバック
```bash
# 自ロールで参照許可された Memory 一覧の取得（例：coding トークンなら shared + coding のみ返却）
# 一覧は本文（body_md）を含まないメタデータのみ。limit（既定 50・最大 100）と cursor でページングする
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/memories?limit=50"

# 続きのページは、前のレスポンスの next_cursor をそのまま cursor に渡す（next_cursor が null なら最終ページ）
curl -sS --max-time 15 -G \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  --data-urlencode "cursor=${NEXT_CURSOR}" \
  "${AGENT_HUB_API_BASE_URL}/agent/memories"

# 本文は単体取得で取得する
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/memories/mem-coding-style-001"

# Memory の新規作成（サーバ側で version = 1 採番・既存 ID への誤上書きを防止）
jq -n \
  --arg id "mem-coding-style-001" \
  --arg title "コーディング横断方針" \
  --arg author "antigravity" \
  --arg body $'# 横断方針\n\n個別プロジェクト記憶は Antigravity ネイティブへ委譲する。' \
  '{
    id: $id,
    title: $title,
    author_agent: $author,
    status: "active",
    sensitivity: "private_cloud",
    role_scopes: ["coding"],
    tier: "core",
    tags: ["memory", "coding"],
    body_md: $body
  }' | curl -sS --max-time 15 \
  -X POST "${AGENT_HUB_API_BASE_URL}/agent/memories" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# Memory の更新（expected_version 必須：TransactWriteItems で旧版を VER#000001〔TTL 約90日〕へ退避）
jq -n \
  --arg title "コーディング横断方針" \
  --arg author "antigravity" \
  --argjson expected_version 1 \
  --arg body $'# 横断方針\n\n個別プロジェクト記憶は Antigravity ネイティブへ委譲し、共通方針のみ維持する。' \
  '{
    title: $title,
    author_agent: $author,
    status: "active",
    sensitivity: "private_cloud",
    role_scopes: ["coding"],
    tier: "core",
    expected_version: $expected_version,
    tags: ["memory", "coding"],
    body_md: $body
  }' | curl -sS --max-time 15 \
  -X PUT "${AGENT_HUB_API_BASE_URL}/agent/memories/mem-coding-style-001" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-
```

- **非破壊ロールバック（管理画面 `/apps/hub/` 用・Cognito JWT 保護）**:
  - `POST ${AGENT_HUB_API_BASE_URL}/web/memories/{id}/rollback`（指定バージョンの内容を `version + 1` の新版として復元）

### 2.2 Artifact の新規作成（`POST`）・更新（`PUT`）
Artifact でも `role_scopes` の指定が必須です（うっかり全ロール共有になるのを防ぐため）。Memory と同様にロール可視性が強制されます。

```bash
# Artifact の新規登録（例：独立 PWA を管理画面 /apps/hub/ に登録する場合）
jq -n \
  --arg id "art-20261209-001" \
  --arg title "agent-hub 管理画面 PWA" \
  --arg author "antigravity" \
  --arg body $'# agent-hub 管理画面\n\nArtifacts / Memory の 2タブ統合 PWA。' \
  '{
    id: $id,
    title: $title,
    author_agent: $author,
    status: "active",
    sensitivity: "private_cloud",
    role_scopes: ["shared"],
    artifact_kind: "pwa",
    app_slug: "hub",
    tags: ["pwa", "hub"],
    body_md: $body
  }' | curl -sS --max-time 15 \
  -X POST "${AGENT_HUB_API_BASE_URL}/agent/artifacts" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# Artifact の更新（PUT /agent/artifacts/{id}、expected_version 必須：取得時の version を指定し、不一致は 409）
jq -n \
  --argjson expected_version 1 \
  --arg title "agent-hub 管理画面 PWA" \
  --arg author "antigravity" \
  --arg body $'# agent-hub 管理画面\n\n更新後の概要。' \
  '{
    expected_version: $expected_version,
    title: $title,
    author_agent: $author,
    status: "active",
    sensitivity: "private_cloud",
    role_scopes: ["shared"],
    artifact_kind: "pwa",
    app_slug: "hub",
    tags: ["pwa", "hub"],
    body_md: $body
  }' | curl -sS --max-time 15 \
  -X PUT "${AGENT_HUB_API_BASE_URL}/agent/artifacts/art-20261209-001" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-
```

#### 複数ファイルの doc Artifact（`put_files` / `delete_files`）
doc Artifact は複数の `.md` ファイルを持てます（仕様は [docs/artifacts.md §6.4](./artifacts.md#64-複数ファイルの-doc-artifact)）。ローカルのディレクトリをまとめて送る場合は CLI ヘルパー `./infra/scripts/upload_doc_files.py` を使うのが簡単です。

```bash
# 1) ローカルディレクトリの .md を差分アップロード（無ければ --create で新規作成）
./infra/scripts/upload_doc_files.py art-20261214-docs ./path/to/docs \
  --create --title "設計書一式" --role-scopes coding --author-agent antigravity

# 2) API を直接使う場合: ファイルを追加・上書き（put_files）し、不要なファイルを削除（delete_files）する
#    送るのは差分だけ。どちらも省略すればファイルには触らない
#    （GET が返す files は目次で読み取り専用。PUT に送っても無視され、本文付きで送ると 400）
jq -n \
  --argjson expected_version 1 \
  --arg readme $'# 設計書一式\n\n更新後の README' \
  --arg api $'# API 設計\n\n...' \
  '{
    expected_version: $expected_version,
    put_files: [
      { path: "README.md", body_md: $readme },
      { path: "設計/api.md", body_md: $api }
    ],
    delete_files: ["old/memo.md"]
  }' | curl -sS --max-time 30 \
  -X PUT "${AGENT_HUB_API_BASE_URL}/agent/artifacts/art-20261214-docs" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# 3) 目次（files）を取得し、1 ファイルの本文を取得する（path はパーセントエンコード）
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/artifacts/art-20261214-docs" | jq '.item.files'

curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/artifacts/art-20261214-docs/files/$(jq -rn --arg p '設計/api.md' '$p | @uri')"
```

#### 更新手順書（`update_guide_id`）と更新の委譲
更新手順書は独立した doc Artifact として登録し、更新される側の `update_guide_id` で紐づけます（仕様は [docs/artifacts.md §6.5](./artifacts.md#65-更新手順書と更新の委譲)。手順書の `role_scopes` は対象の `role_scopes` をすべて含む必要があります）。

```bash
# 1) 更新手順書を doc Artifact として登録する（templates/artifact-update-guide.md の本文を使う）
jq -n --rawfile body ./weekly-report-guide.md \
  '{
    id: "art-20261214-guide-weekly",
    title: "週次レポートの更新手順",
    author_agent: "antigravity",
    sensitivity: "private_cloud",
    role_scopes: ["secretary"],
    artifact_kind: "doc",
    tags: ["update-guide"],
    body_md: $body
  }' | curl -sS --max-time 15 \
  -X POST "${AGENT_HUB_API_BASE_URL}/agent/artifacts" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# 2) 更新される側に紐づける（外すときは update_guide_id: null）
jq -n '{ expected_version: 3, update_guide_id: "art-20261214-guide-weekly" }' \
  | curl -sS --max-time 15 \
  -X PUT "${AGENT_HUB_API_BASE_URL}/agent/artifacts/art-20261201-weekly-report" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# 3) 更新を任されたエージェントは、対象と手順書をこの API でまとめて取得する
#    404（手順書なし・消えた）/ 403 / 422 UPDATE_GUIDE_UNSAFE（ロール不足など）なら更新しない
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/artifacts/art-20261201-weekly-report/update-guide" \
  | jq '{version: .target.version, guide: .guide.body_md}'
```

### 2.3 個別 Artifact PWA 用 汎用データ API（エージェント向け / ブラウザ向け）
個別 Artifact PWA（`/apps/<app_slug>/`）が専用 Lambda を都度書かずに DynamoDB（`PK = APP#<slug>, SK = DATA#<key>`）を読み書きするための共通エンドポイントです。

- **ブラウザ向け（Cognito JWT 保護）**:
  - 一覧・取得: `GET ${AGENT_HUB_API_BASE_URL}/web/apps/{slug}/records` / `GET .../records/{key}`
  - 保存・更新: `PUT ${AGENT_HUB_API_BASE_URL}/web/apps/{slug}/records/{key}`
  - 削除: `DELETE ${AGENT_HUB_API_BASE_URL}/web/apps/{slug}/records/{key}`
- **エージェント向け（Bearer トークン + `allowed_apps` 検証）**:
  - 一覧・取得・保存・削除: `/agent/apps/{slug}/records`・`/agent/apps/{slug}/records/{key}`

```bash
# 例: 個別 PWA（/apps/my-tool/）へのレコード登録（allowed_apps に "my-tool" を含むトークン）
jq -n \
  --arg title "API エラーハンドリング改善" \
  --arg note "backend/ の 409 Conflict 応答を確認する" \
  --arg author "meta-muse" \
  '{
    title: $title,
    note: $note,
    status: "open",
    author_agent: $author
  }' | curl -sS --max-time 15 \
  -X PUT "${AGENT_HUB_API_BASE_URL}/agent/apps/my-tool/records/item-20261209-001" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# 例: 個別 PWA レコード一覧を取得
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/apps/my-tool/records"
```

### 2.4 個別 Artifact PWA バンドル API（AWS ログイン不要デプロイ・取得・削除）
`deployable_apps` に許可された slug（または `"*"`）を持つトークンで、`/apps/{slug}/` 配下のファイルを S3 同期＋CloudFront Invalidation まで一括実行できます（予約 slug `hub` は不可）。

```bash
# 1) JSON 形式でデプロイ（エージェントが直接ファイルを組み立てて送信する場合）
jq -n \
  --arg html '<!doctype html><meta charset="utf-8"><script src="./app.js" defer></script><h1>My Tool</h1>' \
  --arg js 'console.log("hello");' \
  '{
    files: {
      "index.html": $html,
      "app.js": { content: $js, encoding: "utf-8" }
    }
  }' | curl -sS --max-time 30 \
  -X PUT "${AGENT_HUB_API_BASE_URL}/agent/apps/my-tool/bundle" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d @-

# 2) ZIP 形式でデプロイ（ローカルディレクトリをまとめて送る場合）
./infra/scripts/deploy_pwa_api.py my-tool ./path/to/my-tool-dir

# 3) デプロイ済みファイル一覧・中身の取得（Git なし PWA を後から改修する用）
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/apps/my-tool/bundle?include_content=true"

# 単一ファイル取得
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/apps/my-tool/bundle/app.js"

# 4) デプロイ済みバンドルの削除
curl -sS --max-time 15 \
  -X DELETE \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/apps/my-tool/bundle"
```

---

## 3. OpenClaw（ローカル）同期 CLI 呼び出し

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> - OpenClaw CLI の正確なサブコマンド・フラグ名、および Windows デスクトップへの実行到達経路（自宅 VPN 経由の SSH ラッパー等）は **実機未確認** です。
> - まずは LM Studio API への直叩きは行わず、実機で CLI コマンドと到達経路を確認したうえで実行環境の `OPENCLAW_LOCAL_CLI` に確定させてください。

```bash
# プレースホルダー例（実際のコマンド・引数は実機確認後に確定）
# ${OPENCLAW_LOCAL_CLI} <subcommand> "<prompt>"
```

---

## 4. Featherless AI バックエンド API（OpenClaw ローカル・パワーアップモード用リファレンス）

> [!CAUTION]
> - Featherless AI の認証情報は OpenClaw 独自のクレデンシャル管理機構で保持し、通常は OpenClaw（ローカル）側のバックエンド切替（切替仕様は実機未確認）で利用します。以下は OpenClaw 環境での単体疎通検証用の参考コマンドです。
> - **Antigravity（`coding`）からは直接呼び出さないでください。**
> - 送信前には、プロンプト内にクレデンシャル（API キー・AWS トークン・自宅 VPN/LAN 詳細等）が含まれていないこと、およびクレデンシャルを扱ったセッションからの途中切替でないことを確認してください（クレデンシャルを含まない `private_cloud` の極秘相談等は送信可）。

### 4.1 チャット補完の呼び出し（`jq -n` 使用例）
```bash
# ※ --arg sys は疎通確認用の仮メッセージ（実運用では OpenClaw の Identity / Soul を使用）
jq -n \
  --arg model "${FEATHERLESS_DEFAULT_MODEL}" \
  --arg sys "あなたは無検閲・大規模推論エンジンです。日本語で構造化Markdownで回答してください。" \
  --arg user "ここに推論依頼を入れる（クレデンシャルは含めない）" \
  '{
    model: $model,
    messages: [
      {role: "system", content: $sys},
      {role: "user", content: $user}
    ],
    max_tokens: 2048,
    temperature: 0.7
  }' | curl -sS --max-time 120 \
  -X POST "${FEATHERLESS_BASE_URL:-https://api.featherless.ai/v1}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${FEATHERLESS_API_KEY}" \
  -d @-
```

---

## 5. `git` / `gh` によるリポジトリ同期

```bash
# 最新リポジトリの同期
git pull --rebase

# Issue / PR の確認（公開リポジトリ上の開発管理用）
gh issue list --repo "${AGENT_HUB_REPO}" --state open
```
