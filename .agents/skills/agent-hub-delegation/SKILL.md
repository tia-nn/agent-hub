---
name: agent-hub-delegation
description: >-
  Use this skill when deciding which agent in agent-hub should handle a task or delegating work
  across the 4 roles — secretary (Meta Muse / OpenClaw local), coding (Antigravity on-demand in
  resident VM or IDE), uncensored / fully local inference (OpenClaw local with LM Studio or
  Featherless AI power-up mode), and task (Gemini Tasks asynchronous batch execution via Google
  Sheets + Drive queue).
  マルチエージェント間のタスク移譲判定や実行（常駐 VM 内での Antigravity 実行・OpenClaw CLI・Muse メール・Gemini Tasks キュー）を行う際に使用する。
---

# Agent Hub — タスク移譲スキル

`agent-hub` 基盤における **4ロール（`secretary` / `coding` / `uncensored` / `task`）× 常駐／オンデマンド／非同期定期構成** で、タスクの担当判定と移譲（同期ファースト）を行うための共通スキルです。

## 1. リポジトリと正本ドキュメントの参照（必須）

本スキル自体はポインタと最小限の判断軸のみを持ち、詳細なマトリクス・ガードレール・コマンド仕様は **各環境に clone した `agent-hub` リポジトリ** を参照します。

- **リポジトリの場所**: 環境変数 `AGENT_HUB_DIR` のパスを参照する（未設定の場合はワークスペース内の `agent-hub` ディレクトリを使用。見つからない場合はユーザーへ clone 先を確認する）。
- **実行前に読むドキュメント**:
  1. `${AGENT_HUB_DIR}/AGENTS.md` — 共通憲法・機密 2 層・エージェント区分（常駐 / オンデマンド / 非同期定期）
  2. `${AGENT_HUB_DIR}/docs/agent-delegation.md` — 発信元 × 宛先連携マトリクス、ルーティング決定木、OpenClaw パワーアップモードのガードレール、ユースケース別の連携手順（§6）、未確認事項
  3. `${AGENT_HUB_DIR}/docs/api-patterns.md` — OpenClaw CLI や関連ツールの呼び出しパターン

## 2. 移譲の全体像（クイック判断軸）

詳細は `${AGENT_HUB_DIR}/docs/agent-delegation.md` を正本とし、以下の優先順位で判定する。

1. **機密・クレデンシャル保護（最優先）**:
   - クレデンシャル・接続秘匿情報は各常駐環境のネイティブ管理に委譲し、エージェント間で受け渡さない（オンデマンド実行時の自 VM 内参照は可。GitHub・AWS・Featherless AI・Muse メール・Google スプレッドシート／ドライブへの転記・送信は禁止）。
   - 外部クラウドへ一切出さない完全ローカル推論が必要 → **OpenClaw（ローカル / LM Studio）**。
2. **コーディング・開発・CLI 操作（`coding`）**:
   - 常駐エージェント（Meta Muse / OpenClaw）の **自 VM 内で Antigravity（CLI）をオンデマンドで同期実行**（セッション継続可）。
   - ローカルの Antigravity IDE は発信元として OpenClaw（同期 CLI）や Meta Muse（Muse メール）へ依頼可能。
3. **無検閲・表現制約緩和（`uncensored`）**:
   - 窓口は **OpenClaw（ローカル・同期 CLI）** に一本化（他エージェントから Featherless AI を直接呼び出さない）。
   - ローカル LLM の性能を超える大規模推論は OpenClaw 側のパワーアップモード（Featherless AI バックエンド・クレデンシャル送信禁止・クレデンシャル扱いセッションからの途中切替禁止）で処理する。
4. **日常秘書・外部サービス操作（`secretary`）**:
   - スケジュール・メール・SNS 等の自律操作 → **Meta Muse**（他エージェントからは **Muse メール経由**・非同期・認証情報禁止）。
5. **非同期バッチ作業（調査・データ解析・Google Workspace・自己完結コード等）（`task`）**:
   - 数時間以内の非同期バッチで足りる重い調査・データ解析・Google Workspace（Drive / Docs / Sheets）資料整理・クレデンシャル不要な範囲のコード／パッチ生成 → **Gemini Tasks**（他エージェントへ移譲しない自己完結型・**Google スプレッドシート＋ドライブキュー経由**・1日4回巡回・クレデンシャルおよび **`uncensored` の内容は渡さない**）。

**補足: Artifact の更新（更新手順書つき）**: `update_guide_id` が紐づいた Artifact の更新は、Artifact の ID だけを渡して、対象の `role_scopes` すべてに書き込めるエージェントへ任せられる（手順書の本文を依頼文に貼らない）。手順とガードレールは `${AGENT_HUB_DIR}/docs/agent-delegation.md` §6.8。

## 3. 実行手順

1. `${AGENT_HUB_DIR}/docs/agent-delegation.md` を読み、発信元と宛先の到達性・制約およびガードレールを確認する。
   - 実際に渡すときは同ドキュメント §6（ユースケース別 連携手順）に従い、§6.1 の受け渡し前チェックを必ず行う。
2. 同期呼び出し可能な経路（自 VM 内 Antigravity CLI / OpenClaw CLI）を優先し、外部からの Meta Muse 宛ては非同期（Muse メール）、Gemini Tasks 宛ての定期バッチ依頼は非同期（Google スプレッドシート＋ドライブキュー）を使用する。
3. コマンド仕様や環境変数（`OPENCLAW_LOCAL_CLI` 等）は `${AGENT_HUB_DIR}/docs/api-patterns.md` を参照し、未確認事項や未到達エラーがある場合は推測で断定せずユーザーへ確認・案内する。
