---
name: multi-agent-hub
description: >-
  Use this skill when deciding which agent (Antigravity, Meta Muse, or OpenClaw (local) with LM Studio / Featherless AI backend)
  should handle a task, calling OpenClaw (local) via CLI, or reading, creating, and updating shared artifacts,
  memories, and app records in agent-hub.
---

# Multi-Agent Hub Skill

`coding` ロール（Antigravity）が 3エージェント・3ロール構成の中で **同期ファースト** にタスクを移譲し、AWS 個人専用クラウド（構築予定）およびローカル構成を使って **Artifacts（独立 PWA 含む）・Memory・アプリ汎用データ** を安全に運用するための実行手順書です。設計全体・マトリクスの正本は [docs/architecture.md](../../../docs/architecture.md)、共通憲法は [AGENTS.md](../../../AGENTS.md) を参照してください。

---

## 1. 事前ガードレール（最優先）

タスクの移譲やファイル・API への書き込みを行う前に、必ず以下を確認する。

1. **機密レベル (`sensitivity`) の判定**:
   - `local_only`: クレデンシャル・API キー・パスワード・秘密鍵・VPN/LAN 実設定専用 → **GitHub 追跡・AWS 送信・Featherless AI 送信・Muse メール送信すべて禁止**。必ず `.env` / `local-private/` のみで扱い、推論先は **OpenClaw（ローカル / LM Studio）** に固定する。
   - `private_cloud`: 個人専用のロール別共通メモリ・非公開 Artifacts・無検閲／極秘相談（クレデンシャル除く）・アプリデータ → **AWS 個人専用クラウド（構築予定）** に保存する（構築前は `local-private/` へ一時退避）。**GitHub パブリックリポジトリへの保存は禁止**（OpenClaw パワーアップモード〔Featherless AI〕への送信は可）。
   - `public`: 公開リポジトリ（`agent-hub`）保存可。
2. **ロール境界 (`role_scopes`)・アプリ権限 (`allowed_apps`)・ネイティブ委譲**:
   - Memory および Artifact（いずれも **必須**）は `role_scopes`（`shared` / `secretary` / `coding` / `uncensored`）で可視性が分離される。許可外ロールの限定データを参照・改変しない。
   - 個別 PWA データ（`/agent/apps/{slug}/records`）はトークンに紐づく `allowed_apps` の範囲内のみ操作する。
   - **個別プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` の `coding` メモリには複数プロジェクト横断の最小限の方針のみを置く。
   - Memory 更新時は **`POST`（新規）と `PUT`（`expected_version` 指定）を使い分け**、DynamoDB 履歴退避（`VER#000001`・TTL 約 3 ヶ月）による事後ロールバック可能性を保つ。
3. **禁止情報の混入チェック**:
   - 実名、連絡先、API キー、パスワード、VPN PSK、自宅機器型番、LAN 内プライベート IP、VPN 経路情報を GitHub の追跡対象ファイルに絶対に含めない。

---

## 2. 移譲判定手順（Antigravity 起点・同期ファースト）

1. **クレデンシャル・自宅ネットワーク設定あり (`local_only`)** → **OpenClaw（ローカル / LM Studio）** へ OpenClaw CLI で同期呼出（LM Studio 直叩きなし、結果は `local-private/` へ）。
2. **無検閲・表現制約緩和が必要 (`uncensored`)** → すべて **OpenClaw（ローカル）** へ OpenClaw CLI で同期移譲する（**Antigravity から Featherless AI を直接呼ばない**。大規模推論時は OpenClaw 側が同一 Identity/Soul のパワーアップモード〔Featherless AI バックエンド、`local_only` 送信禁止〕で処理する）。
3. **コーディング・開発 (`coding`)**:
   - **パターン ①（ステートレス／自己完結）**: 新規独立 PWA や単発スクリプト・調査 → そのまま同期実行し、必要に応じて AWS へ登録。
   - **パターン ②（ローカルワークスペース依存）**: 未開の別ローカルプロジェクト改修メモを残す場合 → `/agent/apps/ideas/records`（構築前は `local-private/`）へ記録し、対象プロジェクトを開いた際に確認・実行。
4. **スマホ起点・スケジュール/メール/外部サービス操作 (`secretary`)** → **Meta Muse**（**Muse メール経由**・`local_only` 送信禁止）。

---

## 3. 同期呼び出し手順（OpenClaw CLI / AWS Hub）

共通 MCP サーバーは使わず、`.env` の環境変数と各 CLI / `curl` + `jq` を用いて呼び出す。
具体的なコマンドパターンは [API・CLI 呼び出しリファレンス](./references/api-patterns.md) を参照する。

1. `.env`（存在しない場合は `.env.example` を元にユーザーへ設定案内）から対象コマンド・URL・トークンを読み込む。
2. **OpenClaw（ローカル）の場合**: LM Studio API 直叩きは行わず、`OPENCLAW_LOCAL_CLI`（実機確認後に設定）経由で同期実行する。到達できない場合は VPN 接続や実機側の起動・到達経路を確認するよう案内する。
3. **AWS 個人専用クラウド API の場合（構築後）**: `AGENT_HUB_API_BASE_URL` と `AGENT_HUB_API_TOKEN` を用い、Memory（`GET`/`POST`/`PUT`）、Artifact（`POST`/`PUT`）、アプリデータ（`/agent/apps/{slug}/records`）を操作する（未構築時および `local_only` 時は `local-private/` を使用）。

---

## 4. Artifact / Memory / 独立 PWA 作成・更新ルール

- **独立 PWA Artifact（`artifact_kind: pwa`）**:
  - `/apps/<app_slug>/`（Android / PC Chrome 等向け・**iOS 対象外**）として構築し、管理画面 PWA（`/apps/hub/`、2タブ構成）から一覧・起動できるようにする。
  - 厳格な CSP（`script-src 'self'`）に適合させるため、**`index.html` + `app.js` 分離構成（インライン `<script>` 禁止）** とし、Markdown 描画時は必ず **`DOMPurify`** を通す。
- **AWS 個人専用クラウド構築済みの場合**: `private_cloud` / `public` な Memory や Artifact メタデータは API 経由で DynamoDB へ登録・更新する（Artifact でも必ず `role_scopes` を明示指定する）。非公開 PWA のソースコードは Public `agent-hub` に置かず、ロール別 Private リポジトリから `infra/scripts/deploy_pwa.sh` で個別デプロイする。
- **AWS 構築前、または `local_only` の場合**: [templates/artifact.md](../../../templates/artifact.md) / [templates/memory.md](../../../templates/memory.md) に沿って `local-private/artifacts/` または `local-private/memory/` へ保存する。
- **GitHub へ公開してよい設計・汎用資料（`public`）のみ**: `artifacts/YYYYMMDD_<slug>.md` としてリポジトリへ保存する。

---

## 5. 検証チェックリスト（完了前）

- [ ] `git status` で `.env` や `local-private/` が追跡対象に入っていないこと。
- [ ] `git diff` に個人情報・キー・IP アドレス・機器型番・`private_cloud` データが含まれていないこと。
- [ ] Artifact / Memory の必須メタデータ項目（`id`, `type`, `title`, `author_agent`, `status`, `sensitivity`, `role_scopes`〔必須〕等）が埋まっていること。
- [ ] CLI / API 呼び出しを行った場合、終了コード・HTTP ステータスおよび応答内容が正常であること。
