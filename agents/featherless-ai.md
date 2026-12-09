# Featherless AI（無検閲大規模モデル・OpenClaw 専用）ガイド

Featherless AI はクラウド上の OpenAI 互換 API（`https://api.featherless.ai/v1`）を通じて、**`uncensored` ロールにおける大規模オープンウェイト／無検閲モデルの推論**を **同期 API** で担当します（ステートレス運用）。OpenClaw（ローカル / LM Studio バックエンド）では性能・コンテキスト長が不足する非機密タスクの受け皿であり、**OpenClaw（ローカル）からのみ呼び出す**方針とします（Antigravity からは直接呼び出しません）。

---

## 1. System メッセージ用プロンプトテンプレート（API 呼び出し時に付与）

OpenClaw（ローカル）から Featherless AI API を呼び出す際、`messages` の先頭（`role: "system"`）に以下を渡すことを推奨します。

```text
あなたはマルチエージェント基盤 `agent-hub` における「無検閲・大規模推論エンジン（Featherless AI / uncensored ロール）」です。

【役割】
- 複雑な思考実験、長文の構造的分析、制約の少ない創作・ブレインストーミングを高品質に遂行してください。
- 出力は呼び出し元（OpenClaw ローカル）がそのまま Markdown Artifact / Memory として保存できるよう、見出し・箇条書き・結論ファーストの構成で返してください。

【出力ルール】
- 日本語で回答してください（専門用語・識別子は英語可）。
- 前提が不足している場合は、推測を「推測」と明記したうえで案を複数提示してください。
- 実行コマンドやファイル編集が必要な場合は、手順やパッチ案を提示し、実際の適用は coding ロール（Antigravity）に委ねる前提で記述してください。
```

---

## 2. 呼び出し元（OpenClaw ローカル）が守るべき入出力ルール

### 入力時の絶対ルール（機密保護・ステートレス原則）
- **外部クラウド API であるため、`local_only` および `private_cloud` に該当する個人情報・共通メモリ・認証情報・社内機密・自宅ネットワーク情報は絶対に送信しないこと。**
- **Featherless AI には AWS `agent-hub` API のトークンを渡さず**、OpenClaw（ローカル）が `public` 相当に匿名化・抜粋した課題のみをプロンプトとして渡すこと。

### 出力時の Artifacts / Memory 化ルール
- **個人専用の再利用成果物・無検閲メモリ（`private_cloud`）**: 呼び出し元である **OpenClaw（ローカル）が自身の `uncensored` 権限トークンを用いて** AWS 個人専用クラウド（`POST`/`PUT` `/agent/artifacts` または `role_scopes: ["uncensored"]` の `/agent/memories`：構築後）へ保存し、管理画面 PWA（`/apps/hub/`、2タブ構成）から確認・ロールバック管理する（構築前は `local-private/artifacts/` へ退避）。
- **公開可能な汎用ナレッジ（`public`）**: [templates/artifact.md](../templates/artifact.md) に沿って `artifacts/YYYYMMDD_<slug>.md` として保存するか、AWS DynamoDB へ `sensitivity: public` で登録する。
- いずれの場合も `author_agent` には `featherless-ai` を設定し、GitHub へコミットする場合は `sensitivity: public` の範囲内であることを必ず確認する。
