# API 呼び出し・同期コマンドリファレンス

本ドキュメントは `multi-agent-hub` スキルから参照する、`curl` / `git` / `gh` を使った実行パターン集です。

---

## 1. 環境変数の読み込み

リポジトリ直下の `.env` を読み込んで実行します（`.env` は `.gitignore` 除外対象）。

```bash
set -a
source .env
set +a
```

---

## 2. AWS 個人専用クラウド API（設計仕様・構築後に利用可能）

> [!NOTE]
> 以下は AWS 基盤（`infra/`・`backend/`）をデプロイした後に利用可能となる設計上のエンドポイント例です。現時点では未デプロイのため、構築前は `local-private/` を一時保存先として使用してください。
> `local_only` のデータは AWS API にも送信しないでください。

### 2.1 Memory の一覧取得・作成/更新（ロール権限・履歴保護あり）
```bash
# 自ロールで参照許可された Memory 一覧の取得（例：coding トークンなら shared + coding のみ返却）
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/memories"

# Memory の登録・更新（承認なし自動保存＋version 楽観ロック＋旧版履歴 VER#<n> 自動保存）
curl -sS --max-time 15 \
  -X POST "${AGENT_HUB_API_BASE_URL}/agent/memories" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d '{
    "id": "mem-coding-style-001",
    "title": "コーディング横断方針",
    "author_agent": "antigravity",
    "status": "active",
    "sensitivity": "private_cloud",
    "role_scopes": ["coding"],
    "tier": "core",
    "version": 1,
    "tags": ["memory", "coding"],
    "body_md": "# 横断方針\n\n個別プロジェクト記憶は Antigravity ネイティブへ委譲する。"
  }'
```

### 2.2 Artifact の登録・取得（独立 PWA / Markdown 共通）
```bash
# Artifact の登録（例：独立 PWA を管理画面 /apps/hub/ に登録する場合）
curl -sS --max-time 15 \
  -X POST "${AGENT_HUB_API_BASE_URL}/agent/artifacts" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d '{
    "id": "art-20261209-001",
    "title": "agent-hub 管理画面 PWA",
    "author_agent": "antigravity",
    "status": "active",
    "sensitivity": "private_cloud",
    "artifact_kind": "pwa",
    "app_slug": "hub",
    "tags": ["pwa", "hub"],
    "body_md": "# agent-hub 管理画面\n\nArtifacts / Memory / Handoffs の 3タブ統合 PWA。"
  }'
```

### 2.3 Handoff の登録・状態確認（`target_role` ベース）
```bash
# 自ロール宛ての未処理（pending）Handoff 確認
curl -sS --max-time 15 \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  "${AGENT_HUB_API_BASE_URL}/agent/handoffs?target_role=coding&status=pending"

# ロールまたぎ Handoff の起票（限定メモリは丸ごと入れず必要要約のみ記載）
curl -sS --max-time 15 \
  -X POST "${AGENT_HUB_API_BASE_URL}/agent/handoffs" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${AGENT_HUB_API_TOKEN}" \
  -d '{
    "id": "ho-20261209-001",
    "title": "予定確認の依頼",
    "author_agent": "antigravity",
    "target_role": "secretary",
    "target_agent": "meta-muse",
    "status": "pending",
    "sensitivity": "private_cloud",
    "related_ids": [],
    "tags": ["handoff"],
    "body_md": "## 依頼内容\n来週の空き時間候補を整理してください。"
  }'
```

### 2.4 個別 Artifact PWA 用 汎用データ API（設計仕様・Cognito JWT 保護）
個別 Artifact PWA（`/apps/<app_slug>/`）が専用 Lambda を都度書かずに DynamoDB を読み書きするためのブラウザ向けエンドポイント仕様です（Authorization ヘッダーに Cognito JWT を付与）。
- 取得・一覧: `GET ${AGENT_HUB_API_BASE_URL}/web/apps/{slug}/records` / `GET .../records/{key}`
- 保存・更新: `PUT ${AGENT_HUB_API_BASE_URL}/web/apps/{slug}/records/{key}`（DynamoDB `PK = APP#<slug>`, `SK = DATA#<key>` に保存）
- 削除: `DELETE ${AGENT_HUB_API_BASE_URL}/web/apps/{slug}/records/{key}`

---

## 3. LM Studio（Windows デスクトップ）OpenAI 互換 API

同一 LAN 内、または RTX1200 L2TP/IPsec VPN 経由で Windows 端末へ接続します。

### 3.1 疎通確認・ロード済みモデル一覧の取得
```bash
curl -sS --max-time 5 \
  -H "Authorization: Bearer ${LM_STUDIO_API_KEY:-lm-studio}" \
  "${LM_STUDIO_BASE_URL}/models"
```
※タイムアウトや接続拒否になる場合：Windows 側で `lms server start --bind 0.0.0.0` が起動しているか、Windows ファイアウォールで LAN/VPN サブネットが許可されているか、VPN が接続済みかを確認してください。

### 3.2 チャット補完の呼び出し
```bash
curl -sS --max-time 120 \
  -X POST "${LM_STUDIO_BASE_URL}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${LM_STUDIO_API_KEY:-lm-studio}" \
  -d '{
    "model": "'"${LM_STUDIO_DEFAULT_MODEL}"'",
    "messages": [
      {"role": "system", "content": "あなたは個人秘書②兼 無検閲ローカルアシスタントです。日本語で結論ファースト・構造化Markdownで回答してください。"},
      {"role": "user", "content": "ここに依頼内容を入れる"}
    ],
    "temperature": 0.7
  }'
```

---

## 4. Featherless AI OpenAI 互換 API

> [!CAUTION]
> 送信前に、プロンプト内に `local_only` および `private_cloud` の情報（個人情報・認証情報・ロール限定メモリ）が含まれていないことを必ず確認してください。

### 4.1 チャット補完の呼び出し
```bash
curl -sS --max-time 120 \
  -X POST "${FEATHERLESS_BASE_URL:-https://api.featherless.ai/v1}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${FEATHERLESS_API_KEY}" \
  -d '{
    "model": "'"${FEATHERLESS_DEFAULT_MODEL}"'",
    "messages": [
      {"role": "system", "content": "あなたは無検閲・大規模推論エンジンです。日本語で構造化Markdownで回答してください。"},
      {"role": "user", "content": "ここに非機密（public相当）の推論依頼を入れる"}
    ],
    "max_tokens": 2048,
    "temperature": 0.7
  }'
```

---

## 5. `git` / `gh` によるリポジトリ同期・暫定フォールバック運用

### 5.1 リポジトリ同期
```bash
git pull --rebase
```

### 5.2 Meta Muse からの Issue 経由ハンドオフ確認（AWS 構築前・非機密フォールバック時）
```bash
# 未対応の Issue 一覧を確認
gh issue list --repo "${AGENT_HUB_REPO}" --state open

# 特定 Issue の詳細確認
gh issue view <ISSUE_NUMBER> --repo "${AGENT_HUB_REPO}"

# 処理完了後の報告コメントとクローズ（公開可能な成果物のみ言及）
gh issue close <ISSUE_NUMBER> --repo "${AGENT_HUB_REPO}" --comment "対応完了しました。成果物: artifacts/YYYYMMDD_<slug>.md"
```
