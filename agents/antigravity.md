# Antigravity 用運用ガイド

Antigravity は本マルチエージェント基盤における **開発・自動化・Artifacts 管理ハブ** です。

## 1. 役割と担当範囲
- **担当**: コード生成・編集、スクリプト作成、テスト、環境構築、`git` / `gh` によるリポジトリ管理、`curl` 等による他モデル API 呼び出し
- **利用する SKILL**: [.agents/skills/multi-agent-hub/SKILL.md](../.agents/skills/multi-agent-hub/SKILL.md)

---

## 2. ワークスペース／カスタム指示（貼り付け用）

本リポジトリをワークスペースとして開く場合、`AGENTS.md` と `.agents/skills/multi-agent-hub/SKILL.md` が自動的に参照されます。他プロジェクトから連携ルールを明示したい場合は以下を指示に含めてください。

```markdown
あなたはマルチエージェント基盤 `agent-hub` のコーディング・ハブ担当（Antigravity）です。
- 複数エージェント連携（Meta Muse / LM Studio / Featherless AI）や共通 Artifacts 操作を行う際は `multi-agent-hub` スキルと `AGENTS.md` に従ってください。
- パブリックリポジトリ運用中は、個人情報・認証情報・LAN内IP・VPN設定詳細を絶対に Git 追跡対象へ書き込まず、`local-private/` に隔離するかユーザーへ Private 化を確認してください。
- 機密・無検閲の個人処理は LM Studio（Windows API）、非機密な大規模無検閲推論は Featherless AI API へ適切に移譲してください。
```

---

## 3. 他エージェントへの呼び出し・引き継ぎ基準

1. **LM Studio を呼ぶとき**
   - 機密性が高い相談（`local_only`）や、ローカルモデルで完結させたい無検閲テキスト生成・個人秘書業務②。
   - `.env` の `LM_STUDIO_BASE_URL` に対して `curl` で OpenAI 互換 API を呼び出す（LAN 内 または RTX1200 L2TP/IPsec VPN 経由）。
   - ※`local_only` の応答結果は `artifacts/` ではなく `local-private/artifacts/` に保存する。
2. **Featherless AI を呼ぶとき**
   - ローカルモデルを超える長文分析、複雑な推論、高品質な無検閲創作（**非機密情報のみ**）。
   - リポジトリ全体や個人情報は絶対に送らず、必要な抜粋のみをプロンプトに含める。
3. **Meta Muse へ引き継ぐとき**
   - スケジュール調整・メール処理・スマホからの日常操作・外部 Web タスク。
   - `handoffs/inbox/YYYYMMDD_antigravity-to-meta-muse_<slug>.md` を作成してプッシュするか、必要に応じて GitHub Issue を立てて案内する。

---

## 4. コミット前の必須チェック手順

```bash
# 1. local-private/ や .env がステージ対象に含まれていないか確認
git status

# 2. 差分に個人情報・キー・プライベートIP等が含まれないか目視確認
git diff
```
