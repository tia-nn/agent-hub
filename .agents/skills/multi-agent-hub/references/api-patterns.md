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

## 2. LM Studio（Windows デスクトップ）OpenAI 互換 API

同一 LAN 内、または RTX1200 L2TP/IPsec VPN 経由で Windows 端末へ接続します。

### 2.1 疎通確認・ロード済みモデル一覧の取得
```bash
curl -sS --max-time 5 \
  -H "Authorization: Bearer ${LM_STUDIO_API_KEY:-lm-studio}" \
  "${LM_STUDIO_BASE_URL}/models"
```
※タイムアウトや接続拒否になる場合：Windows 側で `lms server start --bind 0.0.0.0` が起動しているか、Windows ファイアウォールで LAN/VPN サブネットが許可されているか、VPN が接続済みかを確認してください。

### 2.2 チャット補完の呼び出し
```bash
curl -sS --max-time 120 \
  -X POST "${LM_STUDIO_BASE_URL}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${LM_STUDIO_API_KEY:-lm-studio}" \
  -d '{
    "model": "'"${LM_STUDIO_DEFAULT_MODEL}"'",
    "messages": [
      {"role": "system", "content": "あなたは個人秘書②です。日本語で結論ファースト・構造化Markdownで回答してください。"},
      {"role": "user", "content": "ここに依頼内容を入れる"}
    ],
    "temperature": 0.7
  }'
```

---

## 3. Featherless AI OpenAI 互換 API

> [!CAUTION]
> 送信前に、プロンプト内に個人情報・認証情報・`local_only` 内容が含まれていないことを必ず確認してください。

### 3.1 チャット補完の呼び出し
```bash
curl -sS --max-time 120 \
  -X POST "${FEATHERLESS_BASE_URL:-https://api.featherless.ai/v1}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${FEATHERLESS_API_KEY}" \
  -d '{
    "model": "'"${FEATHERLESS_DEFAULT_MODEL}"'",
    "messages": [
      {"role": "system", "content": "あなたは無検閲・大規模推論エンジンです。日本語で構造化Markdownで回答してください。"},
      {"role": "user", "content": "ここに非機密の推論依頼を入れる"}
    ],
    "max_tokens": 2048,
    "temperature": 0.7
  }'
```

---

## 4. `git` / `gh` による Artifacts・Handoffs 連携（Meta Muse フォールバック含む）

### 4.1 リポジトリ同期
```bash
git pull --rebase
```

### 4.2 Meta Muse からの Issue 経由ハンドオフ確認（フォールバック運用時）
```bash
# 未対応の Issue 一覧を確認
gh issue list --repo "${AGENT_HUB_REPO}" --state open

# 特定 Issue の詳細確認
gh issue view <ISSUE_NUMBER> --repo "${AGENT_HUB_REPO}"

# 処理完了後の報告コメントとクローズ
gh issue close <ISSUE_NUMBER> --repo "${AGENT_HUB_REPO}" --comment "対応完了しました。成果物: artifacts/YYYYMMDD_<slug>.md"
```
