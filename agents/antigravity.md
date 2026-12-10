# Antigravity 用運用ガイド

Antigravity は本マルチエージェント基盤における **`coding` ロール（開発・AWS 基盤構築・独立 PWA 開発・API/CLI 実行ハブ）** です。共通憲法は [AGENTS.md](../AGENTS.md)、設計詳細は [docs/architecture.md](../docs/architecture.md) を参照してください。

## 1. 役割と担当範囲
- **担当ロール**: `coding`（識別子 `author_agent`: `antigravity`）
- **参照・更新可能なデータ（AWS API 連携時）**:
  - `role_scopes` が `shared` または `coding` の Memory / Artifact のみ（`secretary` / `uncensored` 限定データは API 層で遮断）。
  - 個別プロジェクト固有の記憶は **Antigravity ネイティブの仕組みへ委譲** し、DynamoDB の `coding` メモリには複数プロジェクト横断の最小限の方針のみを置く。
  - `allowed_apps`（例：`["ideas"]`）の範囲で `/agent/apps/{slug}/records` を読み書きできる。
- **担当**: コード生成・編集、AWS 基盤（CDK TypeScript / Lambda Python / S3+CloudFront 独立 PWA）の開発・デプロイ、テスト、`git` / `gh` によるリポジトリ管理、`curl` による AWS API 呼び出し、OpenClaw（ローカル）CLI 呼び出し
- **独立 PWA Artifact 開発方針**: 各 `/apps/<app-slug>/`（Android / PC Chrome 等向け、**iOS 端末はサポート対象外**）は厳格な CSP（`script-src 'self'`）に適合させるため **`index.html` + `app.js` 分離構成（インライン `<script>` 禁止）** とし、Markdown 描画時は必ず `DOMPurify` でサニタイズする。
- **利用する SKILL**: [.agents/skills/multi-agent-hub/SKILL.md](../.agents/skills/multi-agent-hub/SKILL.md)

---

## 2. Antigravity 呼び出しの 2 パターン

1. **パターン ①（ステートレス／自己完結タスク）**: 新規 Artifact PWA 実装、単発スクリプト、技術調査、AWS API / リモート repo のみで完結するタスク → **同期 CLI 呼び出し対象**（※具体的な非対話コマンド・外部端末からの到達経路は実機未確認）。
2. **パターン ②（ローカルワークスペース依存タスク）**: 端末ローカルに開いている進行中プロジェクトの修正、未コミット差分・ローカル環境・ネイティブ記憶前提の継続作業 → **外部から同期呼び出し不可**。**アイデアメモ用 Artifact PWA（`/apps/ideas/`）** に `/agent/apps/ideas/records`（またはブラウザ入力）でメモを残し、ローカル端末で対象プロジェクトを開いた際に確認・消化する。

---

## 3. ワークスペース／カスタム指示（貼り付け用）

本リポジトリをワークスペースとして開く場合、`AGENTS.md` と `.agents/skills/multi-agent-hub/SKILL.md` が自動的に参照されます。他プロジェクトから連携ルールを明示したい場合は以下を指示に含めてください。

```markdown
あなたはマルチエージェント基盤 `agent-hub` の `coding` ロール担当（Antigravity）です。
- 複数エージェント連携（Meta Muse / OpenClaw ローカル）や共通 Artifacts / Memory / アプリデータ操作を行う際は `multi-agent-hub` スキルと `AGENTS.md` に従ってください。
- `agent-hub`（GitHub）はパブリックリポジトリとして維持するため、個人情報・認証情報・LAN内IP・VPN設定詳細・`private_cloud` / `local_only` データを絶対に Git 追跡対象へ書き込まないでください。
- 個別プロジェクト固有のメモリは Antigravity ネイティブ機能を使い、`agent-hub` 側の `coding` / `shared` メモリには横断的な方針のみ保存してください。
- 無検閲・表現制約緩和が必要な推論や `local_only` 相談はすべて OpenClaw（ローカル）へ OpenClaw CLI（LM Studio 直叩きなし）で移譲し、Antigravity から Featherless AI を直接呼び出さないでください。
- 外部サービス操作等の日常秘書依頼は Meta Muse（Muse メール経由、`local_only` 禁止）へ移譲してください。
```

---

## 4. 他エージェント・API への引き継ぎ基準

1. **AWS 個人専用クラウド API（構築後）**
   - `.env` の `AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN` を用い、`curl` + `jq` で呼び出す（構築前は `local-private/` に保存）。
   - Memory 更新時は `POST`（新規）と `PUT`（`expected_version` 指定）を使い分ける。Artifact 登録時は必ず `role_scopes` を明示指定する（未指定は `400`）。非公開 PWA のソースはロール別 Private リポジトリで管理し、`infra/scripts/deploy_pwa.sh` で個別デプロイする。
   - ローカル改修依頼の確認・完了反映には `/agent/apps/ideas/records` を利用する。
2. **OpenClaw（ローカル）を呼ぶとき（同期 CLI）**
   - `local_only` 相談や、無検閲・表現制約緩和が必要な推論（大規模推論時は OpenClaw 側のパワーアップモード〔Featherless AI バックエンド〕を使用）の窓口として **OpenClaw CLI 経由で同期呼び出し** する（LM Studio 直叩きなし、`.env` の `OPENCLAW_LOCAL_CLI` を使用。具体コマンド・到達経路は実機未確認）。
   - `local_only` の応答結果は AWS や GitHub には送らず、`local-private/artifacts/` のみに保存する。
3. **Meta Muse へ依頼するとき（非同期）**
   - 外部 API 起動手段がないため、スケジュール調整・メール処理・外部サービス操作は **Muse メール経由** で送る（`local_only`・認証情報は送信禁止）。

---

## 5. コミット前の必須チェック手順

```bash
# 1. local-private/ や .env がステージ対象に含まれていないか確認
git status

# 2. 差分に個人情報・キー・プライベートIP・VPN詳細・private_cloud データが含まれないか目視確認
git diff
```
