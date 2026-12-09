---
name: multi-agent-hub
description: >-
  Use this skill when deciding which agent (Antigravity, Meta Muse, OpenClaw (local), or Featherless AI)
  should handle a task, calling OpenClaw (local) via CLI or Featherless AI via OpenAI-compatible API,
  or reading, creating, and updating shared Markdown artifacts and memories in agent-hub.
---

# Multi-Agent Hub Skill

4エージェント・**3ロール（`secretary` / `coding` / `uncensored`）** 間で **同期ファースト** にタスクを移譲し、AWS 個人専用クラウド（構築予定）およびローカル構成を使って **2軸（Artifacts〔独立 PWA 含む〕/ Memory〔ロール別可視性〕）** を安全に運用するための手順書です。
※秘書ロール（Meta Muse / OpenClaw ローカル）のシステムプロンプトは OpenClaw 側の Identity / Soul に委譲しており、本リポジトリ側では定義しません。

---

## 1. 事前ガードレール（最優先）

タスクの移譲やファイル・API への書き込みを行う前に、必ず以下を確認する。

1. **機密レベル (`sensitivity`) の判定**:
   - `local_only`: 認証情報、API キー、VPN/LAN 実設定、外部クラウド送信不可の無検閲相談 → **GitHub 追跡・AWS 送信・外部 AI 送信・Muse メール送信すべて禁止**。必ず `local-private/` のみで扱い、推論先は **OpenClaw（ローカル）** に固定する。
   - `private_cloud`: 個人専用のロール別共通メモリ、進行中プロジェクト、非公開 Artifacts → **AWS 個人専用クラウド（認証付き DynamoDB + 独立 PWA 群：構築予定）** に保存する（AWS 構築前は `local-private/` へ一時退避）。**GitHub パブリックリポジトリおよび Featherless AI への保存・送信は禁止**。
   - `public`: 公開リポジトリ（`agent-hub`）保存可・Featherless AI へ抜粋送信可。
2. **ロール境界 (`role_scopes`) とネイティブ委譲の確認**:
   - メモリは `shared` / `secretary` / `coding` / `uncensored` の可視性で分離される。許可外ロールの限定メモリを参照・転記しない。
   - **個別プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` の `coding` メモリには複数プロジェクト横断の最小限の方針・環境概要のみを置く。
   - 承認なし自動保存を行う場合でも、DynamoDB の履歴スナップショット（`version` 楽観ロック）で事後ロールバックできる構造を維持し、不用意な上書きを避ける。
3. **禁止情報の混入チェック**:
   - 実名、連絡先、API キー、パスワード、L2TP PSK、LAN 内プライベート IP、VPN 経路情報を GitHub の追跡対象ファイルに絶対に含めない。

---

## 2. エージェント連携マップと移譲判定手順（同期ファースト）

以下の優先順位で上から判定し、原則その場で同期的に処理する（同期不可の境界のみ非同期手段を使用）。

1. **外部クラウド送信不可・認証情報あり (`local_only`)** → **OpenClaw（ローカル / LM Studio バックエンド）**（OpenClaw CLI による同期呼出、LM Studio 直叩きなし、結果は `local-private/` へ）
2. **コード変更・CDK/Python 実装・独立 PWA 開発・CLI 実行・テスト・Git 操作が必要（`coding` ロール）**
   - **パターン ①（ステートレス／自己完結タスク）**: 新規 Artifact PWA や単発スクリプト・調査 → **Antigravity 同期 CLI**（到達可能時 ※実機コマンド・到達経路は未確認）
   - **パターン ②（ローカルワークスペース依存タスク）**: 端末ローカルに開いている進行中プロジェクトの改修 → 同期呼び出し不可のため **アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）** に記録し、ローカル端末で人間が指示して実行
3. **無検閲・表現制約緩和が必要（`uncensored` ロール）**
   - 軽〜中規模・対話的処理 → **OpenClaw（ローカル）**（OpenClaw CLI による同期呼出）
   - 大規模モデル・長文分析・高品質創作（`public` 相当の非機密のみ） → **Featherless AI**（同期 API、非機密抜粋のみ送信、AWS トークン非付与）
4. **スマホ起点・スケジュール/メール/外部サービス操作（`secretary` ロール）** → **Meta Muse**（他エージェントからの非同期依頼は **Muse メール経由**、`local_only` 送信禁止）

---

## 3. 同期呼び出し手順（OpenClaw CLI / Featherless AI / AWS Hub）

共通 MCP サーバーは使わず、`.env` の環境変数と各 CLI / `curl` を用いて呼び出す。
具体的なコマンドパターンは [API・CLI 呼び出しリファレンス](./references/api-patterns.md) を参照する。

### 実行フロー
1. `.env`（存在しない場合は `.env.example` を元にユーザーへ設定案内）から対象コマンド・URL・キーを読み込む。
2. **OpenClaw（ローカル）の場合**: まずは LM Studio API 直叩きは行わず、`OPENCLAW_LOCAL_CLI`（実機確認後に設定）経由で同期実行する。Windows 端末へ到達できない場合は VPN 接続や実機側の起動・到達経路を確認するよう案内する。
3. **Featherless AI の場合**: 送信プロンプトに `local_only` / `private_cloud` 情報が含まれていないことを再確認し、`public` 相当の抜粋のみを渡す。
4. **AWS 個人専用クラウド API の場合（構築後）**: `AGENT_HUB_API_BASE_URL` と `AGENT_HUB_API_TOKEN`（ロール権限付き）が設定されていることを確認し、`/agent/memories`・`/agent/artifacts` を利用する（未構築時および `local_only` 時は `local-private/` を使用）。

---

## 4. Artifact / Memory 作成・更新手順

- **独立 PWA Artifact（`artifact_kind: pwa`）**: `/apps/<app_slug>/`（Android / PC Chrome 等向け・**iOS 対象外**）として構築し、管理画面 PWA（`/apps/hub/`、Artifacts / Memory の 2タブ構成）から一覧・起動できるようにする。アイデアメモ（`/apps/ideas/` 等）も独立 PWA として扱う。
- **AWS 個人専用クラウドが構築済みの場合**: `private_cloud` / `public` な Memory や Artifact メタデータは API 経由で DynamoDB へ登録・更新する（Memory 更新時は `role_scopes`, `tier`, `version` を指定し、履歴退避が行われる前提で扱う）。
- **AWS 構築前、または `local_only` の場合**: `local-private/artifacts/` または `local-private/memory/` へ保存する。
- **GitHub へ公開してよい設計・汎用資料（`public`）のみ**: `artifacts/YYYYMMDD_<slug>.md` としてリポジトリへ保存する。

---

## 5. 検証チェックリスト（完了前）

- [ ] `git status` で `.env` や `local-private/` が追跡対象に入っていないこと。
- [ ] `git diff` に個人情報・キー・IP アドレス・`private_cloud` データが含まれていないこと。
- [ ] Artifact / Memory の必須メタデータ項目（`id`, `type`, `title`, `author_agent`, `status`, `sensitivity`, `role_scopes`〔memory 時〕等）が埋まっていること。
- [ ] CLI / API 呼び出しを行った場合、終了コード・HTTP ステータスおよび応答内容が正常であること。
