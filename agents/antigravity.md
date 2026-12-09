# Antigravity 用運用ガイド

Antigravity は本マルチエージェント基盤における **`coding` ロール（開発・AWS 基盤構築・独立 PWA 開発・API/CLI 実行ハブ）** です。

## 1. 役割と担当範囲
- **担当ロール**: `coding`
- **参照・更新可能な共通メモリ**: `shared` および `coding`（複数プロジェクトを横断する最小限の技術方針・環境概要のみ）。**個別プロジェクトごとの記憶は Antigravity ネイティブの仕組みに委譲**し、DynamoDB 側へ重複登録しない。
- **担当**: コード生成・編集、AWS 基盤（CDK Python / Lambda Python / S3+CloudFront 独立 PWA）の開発・デプロイ、テスト、環境構築、`git` / `gh` によるリポジトリ管理、`curl` による AWS API・他モデル API 呼び出し
- **独立 PWA Artifact 開発方針**: 個別 Artifact PWA は `/apps/<app-slug>/` 単位（Android / PC Chrome 等向け、**iOS 端末はサポート対象外**）で独立インストール可能に構築する。
- **利用する SKILL**: [.agents/skills/multi-agent-hub/SKILL.md](../.agents/skills/multi-agent-hub/SKILL.md)

---

## 2. ワークスペース／カスタム指示（貼り付け用）

本リポジトリをワークスペースとして開く場合、`AGENTS.md` と `.agents/skills/multi-agent-hub/SKILL.md` が自動的に参照されます。他プロジェクトから連携ルールを明示したい場合は以下を指示に含めてください。

```markdown
あなたはマルチエージェント基盤 `agent-hub` の `coding` ロール担当（Antigravity）です。
- 複数エージェント連携（Meta Muse / LM Studio / Featherless AI）や共通 Artifacts / Memory / Handoffs 操作を行う際は `multi-agent-hub` スキルと `AGENTS.md` に従ってください。
- `agent-hub`（GitHub）はパブリックリポジトリとして維持するため、個人情報・認証情報・LAN内IP・VPN設定詳細・`private_cloud` / `local_only` データを絶対に Git 追跡対象へ書き込まないでください。
- 個別プロジェクト固有のメモリは Antigravity ネイティブ機能を使い、`agent-hub` 側の `coding` / `shared` メモリには横断的な方針のみ保存してください（承認なし自動保存時は履歴とロール境界に注意）。
- `secretary` / `uncensored` への依頼は `target_role` を指定した Handoff（必要最小限の要約のみ）で行い、外部送信不可の機密（`local_only`）は `local-private/` に隔離して LM Studio へ移譲してください。
- 非機密（`public` 相当）な大規模無検閲推論のみ Featherless AI API へ移譲してください。
```

---

## 3. 他エージェント・他ロールへの呼び出し・引き継ぎ基準

1. **AWS 個人専用クラウド API を呼ぶとき（構築後）**
   - `coding` / `shared` メモリ、Artifacts（PWA 登録含む）、Handoffs の登録・取得・更新。
   - `.env` の `AGENT_HUB_API_BASE_URL` と `AGENT_HUB_API_TOKEN` を用いて `curl` で呼び出す（構築前は `local-private/` に保存）。
   - ※`coding` 用トークンでは `secretary` / `uncensored` 限定メモリは API 層で参照不可。
2. **LM Studio を呼ぶとき**
   - 機密性が高い相談（`local_only`）や、ローカルモデルで完結させたい無検閲テキスト生成・個人秘書業務②。
   - `.env` の `LM_STUDIO_BASE_URL` に対して `curl` で OpenAI 互換 API を呼び出す（LAN 内 または RTX1200 L2TP/IPsec VPN 経由）。
   - ※`local_only` の応答結果は AWS や GitHub には送らず、`local-private/artifacts/` のみに保存する。
3. **Featherless AI を呼ぶとき**
   - ローカルモデルを超える長文分析、複雑な推論、高品質な無検閲創作（**`public` 相当の非機密抜粋のみ**）。
   - リポジトリ全体・個人情報・`private_cloud` / `local_only` 情報は絶対に送らない。
4. **他ロール（`secretary` / `uncensored`）へ引き継ぐとき**
   - スケジュール調整・メール処理・スマホからの日常操作は `target_role: secretary`（必要に応じて `target_agent: meta-muse`）で AWS `/agent/handoffs` へ登録する。
   - 無検閲推論を非同期に回す場合は `target_role: uncensored` で登録する。
   - 構築前かつ非機密の場合は `handoffs/inbox/` または GitHub Issue を利用する。

---

## 4. コミット前の必須チェック手順

```bash
# 1. local-private/ や .env がステージ対象に含まれていないか確認
git status

# 2. 差分に個人情報・キー・プライベートIP・private_cloud データが含まれないか目視確認
git diff
```
