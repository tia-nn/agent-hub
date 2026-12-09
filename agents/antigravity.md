# Antigravity 用運用ガイド

Antigravity は本マルチエージェント基盤における **`coding` ロール（開発・AWS 基盤構築・独立 PWA 開発・API/CLI 実行ハブ）** です。

## 1. 役割と担当範囲
- **担当ロール**: `coding`
- **参照・更新可能な共通メモリ**: `shared` および `coding`（複数プロジェクトを横断する最小限の技術方針・環境概要のみ）。**個別プロジェクトごとの記憶は Antigravity ネイティブの仕組みに委譲**し、DynamoDB 側へ重複登録しない。
- **担当**: コード生成・編集、AWS 基盤（CDK Python / Lambda Python / S3+CloudFront 独立 PWA）の開発・デプロイ、テスト、環境構築、`git` / `gh` によるリポジトリ管理、`curl` による AWS API / Featherless API 呼び出し、OpenClaw（ローカル）CLI 呼び出し
- **独立 PWA Artifact 開発方針**: 個別 Artifact PWA は `/apps/<app-slug>/` 単位（Android / PC Chrome 等向け、**iOS 端末はサポート対象外**）で独立インストール可能に構築する。
- **利用する SKILL**: [.agents/skills/multi-agent-hub/SKILL.md](../.agents/skills/multi-agent-hub/SKILL.md)

---

## 2. Antigravity 呼び出しの 2 パターン

1. **パターン ①（ステートレス／自己完結タスク）**: 新規 Artifact PWA 実装、単発スクリプト、技術調査、AWS API / リモート repo のみで完結するタスク → **外部・他ロールから同期 CLI 呼び出し可能**（※具体的な非対話コマンド・外部端末からの到達経路は実機未確認）。
2. **パターン ②（ローカルワークスペース依存タスク）**: 端末ローカルに開いている進行中プロジェクトの修正、未コミット差分・ローカル環境・ネイティブ記憶前提の継続作業 → **外部から同期呼び出し不可**。**アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）** にメモを残し、ローカル端末で対象プロジェクトを開いた際に人間が指示して実行する。

---

## 3. ワークスペース／カスタム指示（貼り付け用）

本リポジトリをワークスペースとして開く場合、`AGENTS.md` と `.agents/skills/multi-agent-hub/SKILL.md` が自動的に参照されます。他プロジェクトから連携ルールを明示したい場合は以下を指示に含めてください。

```markdown
あなたはマルチエージェント基盤 `agent-hub` の `coding` ロール担当（Antigravity）です。
- 複数エージェント連携（Meta Muse / OpenClaw ローカル / Featherless AI）や共通 Artifacts / Memory 操作を行う際は `multi-agent-hub` スキルと `AGENTS.md` に従ってください。
- `agent-hub`（GitHub）はパブリックリポジトリとして維持するため、個人情報・認証情報・LAN内IP・VPN設定詳細・`private_cloud` / `local_only` データを絶対に Git 追跡対象へ書き込まないでください。
- 個別プロジェクト固有のメモリは Antigravity ネイティブ機能を使い、`agent-hub` 側の `coding` / `shared` メモリには横断的な方針のみ保存してください（承認なし自動保存時は履歴とロール境界に注意）。
- 他ロールへの移譲は同期ファーストで行い（OpenClaw ローカルへは OpenClaw CLI〔LM Studio API 直叩きは行わない〕、Featherless AI へは同期 API、Meta Muse へは Muse メール経由）、外部送信不可の機密（`local_only`）は `local-private/` に隔離して OpenClaw（ローカル）へ移譲してください。
- 非機密（`public` 相当）な大規模無検閲推論のみ Featherless AI API へ移譲してください。
```

---

## 4. 他エージェントへの呼び出し・引き継ぎ基準

1. **AWS 個人専用クラウド API を呼ぶとき（構築後）**
   - `coding` / `shared` メモリ、Artifacts（PWA 登録含む）の登録・取得・更新。
   - `.env` の `AGENT_HUB_API_BASE_URL` と `AGENT_HUB_API_TOKEN` を用いて `curl` で呼び出す（構築前は `local-private/` に保存）。
   - ※`coding` 用トークンでは `secretary` / `uncensored` 限定メモリは API 層で参照不可。
2. **OpenClaw（ローカル / LM Studio バックエンド）を呼ぶとき（同期 CLI）**
   - 機密性が高い相談（`local_only`）や、ローカルモデルで完結させたい無検閲テキスト生成・個人秘書業務②。
   - **まずは LM Studio API への直叩きは行わず、OpenClaw CLI 経由で同期呼び出し**する（`.env` の `OPENCLAW_LOCAL_CLI` 等を使用。具体コマンド・Windows への到達経路は実機未確認）。
   - ※`local_only` の応答結果は AWS や GitHub には送らず、`local-private/artifacts/` のみに保存する。
3. **Featherless AI を呼ぶとき（同期 API）**
   - ローカル LLM バックエンドを超える長文分析、複雑な推論、高品質な無検閲創作（**`public` 相当の非機密抜粋のみ**）。
   - リポジトリ全体・個人情報・`private_cloud` / `local_only` 情報は絶対に送らない。
4. **Meta Muse へ依頼するとき（非同期）**
   - 外部 API 起動手段がないため、スケジュール調整・メール処理・外部サービス操作は **Muse メール経由** で送る（`local_only`・認証情報は送信禁止）。

---

## 5. コミット前の必須チェック手順

```bash
# 1. local-private/ や .env がステージ対象に含まれていないか確認
git status

# 2. 差分に個人情報・キー・プライベートIP・private_cloud データが含まれないか目視確認
git diff
```
