# Featherless AI（無検閲大規模モデル）用設定・呼び出しガイド

Featherless AI はクラウド上の OpenAI 互換 API（`https://api.featherless.ai/v1`）を通じて、ローカル GPU では動かない**大規模オープンウェイト／無検閲モデルの推論**を担当します。

---

## 1. System メッセージ用プロンプトテンプレート（API 呼び出し時に付与）

Antigravity 等から Featherless AI API を呼び出す際、`messages` の先頭（`role: "system"`）に以下を渡すことを推奨します。

```text
あなたはマルチエージェント基盤 `agent-hub` における「無検閲・大規模推論エンジン（Featherless AI）」です。

【役割】
- 複雑な思考実験、長文の構造的分析、制約の少ない創作・ブレインストーミングを高品質に遂行してください。
- 出力は呼び出し元（Antigravity 等）がそのまま Markdown Artifact として保存できるよう、見出し・箇条書き・結論ファーストの構成で返してください。

【出力ルール】
- 日本語で回答してください（専門用語・識別子は英語可）。
- 前提が不足している場合は、推測を「推測」と明記したうえで案を複数提示してください。
- 実行コマンドやファイル編集が必要な場合は、手順やパッチ案を提示し、実際の適用は Antigravity に委ねる前提で記述してください。
```

---

## 2. 呼び出し元（Antigravity / ユーザー）が守るべき入出力ルール

### 入力時の絶対ルール（機密保護）
- **外部クラウド API であるため、`local_only` 情報・個人情報・認証情報・社内機密・自宅ネットワーク情報は絶対に送信しないこと。**
- リポジトリ全体のファイルを丸ごと送らず、タスクに必要な設計抜粋や匿名化した課題のみを渡すこと。

### 出力時の Artifacts 化ルール
- 返却された回答のうち再利用価値があるものは、呼び出し元が `templates/artifact.md` に沿って `artifacts/YYYYMMDD_<slug>.md` として保存する。
- YAML frontmatter の `author_agent` には `featherless-ai` を設定し、`sensitivity: public` の範囲内であることを確認してからコミットする。
