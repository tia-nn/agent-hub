# Antigravity 用運用ガイド

Antigravity は本マルチエージェント基盤における **`coding` ロール（独自 VM を持たず、常駐エージェント VM・ユーザー環境上でオンデマンド動作するコーディング・AWS 基盤構築・独立 PWA 開発・API/CLI 実行担当）** です。共通憲法は [AGENTS.md](../AGENTS.md)、設計詳細は [docs/architecture.md](../docs/architecture.md) を参照してください。

## 1. 役割と担当範囲
- **担当ロール**: `coding`（識別子 `author_agent`: `antigravity`）
- **参照・更新可能なデータ（AWS API 連携時）**:
  - `role_scopes` が `shared` または `coding` の Memory / Artifact のみ（`secretary` / `uncensored` 限定データは API 層で遮断）。
  - 個別プロジェクト固有の記憶は **Antigravity ネイティブの仕組みへ委譲** し、DynamoDB の `coding` メモリには複数プロジェクト横断の最小限の方針のみを置く。
  - `allowed_apps`（例：`["my-tool"]`）の範囲で `/agent/apps/{slug}/records` を読み書きできる。
- **担当**: コード生成・編集、AWS 基盤（CDK TypeScript / Lambda Python / S3+CloudFront 独立 PWA）の開発・デプロイ、テスト、`git` / `gh` によるリポジトリ管理、`curl` による AWS API 呼び出し、OpenClaw（ローカル）CLI 呼び出し
- **独立 PWA Artifact 開発方針**: 各 `/apps/<app-slug>/`（Android / PC Chrome 等向け、**iOS 端末はサポート対象外**）は厳格な CSP（`script-src 'self'`）に適合させるため **`index.html` + `app.js` 分離構成（インライン `<script>` 禁止）** とし、Markdown 描画時は必ず `DOMPurify` でサニタイズする。
- **利用する SKILL**: [.agents/skills/multi-agent-hub/SKILL.md](../.agents/skills/multi-agent-hub/SKILL.md)

---

## 2. 実行モデル（オンデマンド実行と IDE からの依頼）

1. **オンデマンド実行（常駐エージェント VM 内）**: 独自の常駐 VM を持たないため、常駐エージェント（**Meta Muse のクラウド常駐 VM** または **OpenClaw のローカル常駐 VM**）の内部で Antigravity CLI として同期実行される（※具体的な非対話コマンドは実機未確認）。実行先 VM 上でセッションを継続することも可能で、自 VM 内のクレデンシャル参照可（外部・DB・メール転記は禁止）。
2. **Antigravity IDE（ローカル作業時の発信元）**: 人間がローカル端末のユーザー環境で開いている Antigravity IDE は外部から呼び出す宛先にはしないが、**発信元**として OpenClaw（同期 CLI）や Meta Muse（Muse メール）へタスクを依頼できる。

---

## 3. ワークスペース／カスタム指示（貼り付け用）

本リポジトリをワークスペースとして開く場合、`AGENTS.md` と `.agents/skills/multi-agent-hub/SKILL.md` が自動的に参照されます。他プロジェクトから連携ルールを明示したい場合は以下を指示に含めてください。

```markdown
あなたはマルチエージェント基盤 `agent-hub` の `coding` ロール担当（Antigravity）です。
- 複数エージェント連携（Meta Muse / OpenClaw ローカル）や共通 Artifacts / Memory / アプリデータ操作を行う際は `multi-agent-hub` スキルと `AGENTS.md` に従ってください。
- `agent-hub`（GitHub）はパブリックリポジトリとして維持するため、個人情報・認証情報・LAN内IP・VPN設定詳細・`private_cloud` データを絶対に Git 追跡対象へ書き込まないでください（クレデンシャルは各環境独自の仕組みで管理し、エージェント間でも受け渡しません）。
- 個別プロジェクト固有のメモリは Antigravity ネイティブ機能を使い、`agent-hub` 側の `coding` / `shared` メモリには横断的な方針のみ保存してください。
- 無検閲・表現制約緩和が必要な推論や、外部クラウドに出さない完全ローカル推論はすべて OpenClaw（ローカル）へ OpenClaw CLI（LM Studio 直叩きなし）で移譲し、Antigravity から Featherless AI を直接呼び出さないでください。
- 外部サービス操作等の日常秘書依頼は Meta Muse（Muse メール経由、認証情報・クレデンシャル禁止）へ移譲してください。
```

---

## 4. 他エージェント・API への引き継ぎ基準

1. **AWS 個人専用クラウド API**
   - 実行環境の環境変数 `AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN` を用い、`curl` + `jq` で呼び出す。
   - Memory 更新時は `POST`（新規）と `PUT`（`expected_version` 指定）を使い分ける。Artifact 登録時は必ず `role_scopes` を明示指定する（未指定は `400`）。非公開 PWA のソースは個人用 Private リポジトリまたは Git なし（S3 正本）で管理し、PWA バンドル API（`/agent/apps/{slug}/bundle` / `infra/scripts/deploy_pwa_api.py`）で個別デプロイする。
2. **OpenClaw（ローカル）を呼ぶとき（同期 CLI）**
   - 外部クラウドへ出さない完全ローカル推論や、無検閲・表現制約緩和が必要な推論（大規模推論時は OpenClaw 側のパワーアップモード〔Featherless AI バックエンド〕を使用）の窓口として **OpenClaw CLI 経由で同期呼び出し** する（LM Studio 直叩きなし、環境変数 `OPENCLAW_LOCAL_CLI` を使用。具体コマンド・到達経路は実機未確認）。
   - クレデンシャルはエージェント間で受け渡さない。
3. **Meta Muse へ依頼するとき（非同期）**
   - 外部 API 起動手段がないため、スケジュール調整・メール処理・外部サービス操作は **Muse メール経由** で送る（認証情報・クレデンシャルは送信禁止）。

---

## 5. コミット前の必須チェック手順

```bash
# 1. 秘密鍵や一時的なローカル設定ファイル等がステージ対象に含まれていないか確認
git status

# 2. 差分に個人情報・キー・プライベートIP・VPN詳細・private_cloud データが含まれないか目視確認
git diff
```
