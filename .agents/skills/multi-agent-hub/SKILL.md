---
name: multi-agent-hub
description: >-
  Use this skill when deciding which agent (Antigravity, Meta Muse, LM Studio, or Featherless AI)
  should handle a task, calling LM Studio or Featherless AI via OpenAI-compatible APIs,
  or reading, creating, and handing off shared Markdown artifacts and handoffs in agent-hub.
---

# Multi-Agent Hub Skill

4エージェント・**3ロール（`secretary` / `coding` / `uncensored`）** 間でタスクを移譲し、AWS 個人専用クラウド（構築予定）およびローカル構成を使って **Artifacts（独立 PWA 含む）/ Memory（ロール別可視性）/ Handoffs（ロールまたぎ）** を安全に運用するための手順書です。

---

## 1. 事前ガードレール（最優先）

タスクの移譲やファイル・API への書き込みを行う前に、必ず以下を確認する。

1. **機密レベル (`sensitivity`) の判定**:
   - `local_only`: 認証情報、API キー、VPN/LAN 実設定、外部クラウド送信不可の無検閲相談 → **GitHub 追跡・AWS 送信・外部 AI 送信すべて禁止**。必ず `local-private/` のみで扱い、推論先は **LM Studio** に固定する。
   - `private_cloud`: 個人専用のロール別共通メモリ、進行中プロジェクト、非公開 Artifacts / Handoffs → **AWS 個人専用クラウド（認証付き DynamoDB + 独立 PWA 群：構築予定）** に保存する（AWS 構築前は `local-private/` へ一時退避）。**GitHub パブリックリポジトリおよび Featherless AI への保存・送信は禁止**。
   - `public`: 公開リポジトリ（`agent-hub`）保存可・Featherless AI へ抜粋送信可。
2. **ロール境界 (`role_scopes`) とネイティブ委譲の確認**:
   - メモリは `shared` / `secretary` / `coding` / `uncensored` の可視性で分離される。許可外ロールの限定メモリを参照・転記しない。
   - **個別プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` の `coding` メモリには複数プロジェクト横断の最小限の方針・環境概要のみを置く。
   - 承認なし自動保存を行う場合でも、DynamoDB の履歴スナップショット（`version` 楽観ロック）で事後ロールバックできる構造を維持し、不用意な上書きを避ける。
3. **禁止情報の混入チェック**:
   - 実名、連絡先、API キー、パスワード、L2TP PSK、LAN 内プライベート IP、VPN 経路情報を GitHub の追跡対象ファイルに絶対に含めない。

---

## 2. 移譲先ロール・エージェント判定手順

以下の優先順位で上から判定し、最初に当てはまったロール・エージェントへ移譲する。

1. **外部クラウド送信不可・認証情報あり (`local_only`)** → **LM Studio**（同期 API 呼び出し、結果は `local-private/` へ）
2. **コード変更・CDK/Python 実装・独立 PWA 開発・CLI 実行・テスト・Git 操作が必要** → **Antigravity（`coding` ロール）**
3. **無検閲・表現制約緩和が必要（`uncensored` ロール）**
   - 軽〜中規模・対話的処理 → **LM Studio**
   - 大規模モデル・長文分析・高品質創作（`public` 相当の非機密のみ） → **Featherless AI**（非機密抜粋のみ送信、API トークンは渡さない）
4. **スマホ起点・スケジュール/メール/外部サービス操作** → **Meta Muse（`secretary` ロール）**（AWS `/agent/handoffs` または非機密時は GitHub Issue で引き継ぎ）

---

## 3. 同期 API 呼び出し手順（LM Studio / Featherless AI / AWS Hub）

共通 MCP サーバーは使わず、`curl` と `.env` の環境変数を使って各 API を直接呼び出す。
具体的なリクエスト例・疎通確認コマンドは [API 呼び出しリファレンス](./references/api-patterns.md) を参照する。

### 実行フロー
1. `.env`（存在しない場合は `.env.example` を元にユーザーへ設定案内）から対象 URL とキーを読み込む。
2. **LM Studio の場合**: 到達性確認（`/v1/models`）を行い、ロード済みモデル ID を確認してから `/v1/chat/completions` を呼ぶ。接続できない場合は Windows 側で `lms server start --bind 0.0.0.0` が起動しているか、または RTX1200 VPN 接続状態・ファイアウォールを確認するよう案内する。
3. **Featherless AI の場合**: 送信プロンプトに `local_only` / `private_cloud` 情報が含まれていないことを再確認し、`public` 相当の抜粋のみを渡す。
4. **AWS 個人専用クラウド API の場合（構築後）**: `AGENT_HUB_API_BASE_URL` と `AGENT_HUB_API_TOKEN`（ロール権限付き）が設定されていることを確認し、`/agent/memories`・`/agent/artifacts`・`/agent/handoffs` を利用する（未構築時および `local_only` 時は `local-private/` を使用）。

---

## 4. 非同期ハンドオフ・Artifact / Memory 作成・更新手順

### 4.1 運用データ（Memory / Artifact）の保存先振り分け
- **独立 PWA Artifact（`artifact_kind: pwa`）**: `/apps/<app_slug>/`（Android / PC Chrome 等向け・**iOS 対象外**）として構築し、管理画面 PWA（`/apps/hub/`）から一覧・起動できるようにする。
- **AWS 個人専用クラウドが構築済みの場合**: `private_cloud` / `public` な Memory や Artifact メタデータは API 経由で DynamoDB へ登録・更新する（Memory 更新時は `role_scopes`, `tier`, `version` を指定し、履歴退避が行われる前提で扱う）。
- **AWS 構築前、または `local_only` の場合**: `local-private/artifacts/` または `local-private/memory/` へ保存する。
- **GitHub へ公開してよい設計・汎用資料（`public`）のみ**: `artifacts/YYYYMMDD_<slug>.md` としてリポジトリへ保存する。

### 4.2 Handoff の起票と完了処理
- **目標運用（AWS 構築後）**: `/agent/handoffs` へ `target_role`（必須）＋ `target_agent`（任意）を指定して登録する。限定メモリは丸ごと見せず、依頼に必要な要約のみ本文へ記載する。受け手は処理後に結果を追記し、関連 Artifact/Memory を `related_ids` に紐づけて `status: done`（確認待ちなら `blocked`、取消なら `cancelled`）へ更新する。
- **AWS 構築前・Meta Muse 向け暫定フォールバック（非機密のみ）**: GitHub Issue（`gh issue list` 等）や `handoffs/inbox/YYYYMMDD_<from>-to-<to>_<slug>.md`（[templates/handoff.md](../../../templates/handoff.md) 形式）で受け取り、完了後は結果追記して `handoffs/archive/` へ移動または Issue クローズする。

---

## 5. 検証チェックリスト（完了前）

- [ ] `git status` で `.env` や `local-private/` が追跡対象に入っていないこと。
- [ ] `git diff` に個人情報・キー・IP アドレス・`private_cloud` データが含まれていないこと。
- [ ] Artifact / Memory / Handoff の必須メタデータ項目（`id`, `type`, `title`, `author_agent`, `status`, `sensitivity`, `role_scopes` / `target_role` 等）が埋まっていること。
- [ ] API 呼び出しを行った場合、HTTP ステータスおよび応答内容が正常であること。
