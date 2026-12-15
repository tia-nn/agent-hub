---
name: agent-hub-delegation
description: >-
  Use this skill when deciding which agent in agent-hub should handle a task or delegating work
  across the 4 roles — secretary (Meta Muse / OpenClaw local), coding (Antigravity on-demand in
  resident VM or IDE), uncensored / fully local inference (OpenClaw local with LM Studio or
  Featherless AI power-up mode), and task (Gemini Tasks opened directly from a resident agent's
  browser for self-contained research, data analysis, Google Workspace work, and credential-free
  code/patch generation).
  マルチエージェント間のタスク移譲判定や実行（常駐 VM 内での Antigravity CLI 実行・OpenClaw CLI・Muse メール・常駐 VM ブラウザからの Gemini Tasks 直接操作）を行う際に使用する。
---

# Agent Hub — タスク移譲スキル

`agent-hub` 基盤における **4ロール（`secretary` / `coding` / `uncensored` / `task`）× 常駐／オンデマンド構成** で、タスクの担当判定と移譲（同期ファースト）を行うための共通スキルです。

## 1. リポジトリと正本ドキュメントの参照（必須）

本スキル自体はポインタと最小限の判断軸のみを持ち、詳細なマトリクス・ガードレール・コマンド仕様は **各環境に clone した `agent-hub` リポジトリ** を参照します。

- **リポジトリの場所**: 環境変数 `AGENT_HUB_DIR` のパスを参照する（未設定の場合はワークスペース内の `agent-hub` ディレクトリを使用。見つからない場合はユーザーへ clone 先を確認する）。
- **実行前に読むドキュメント**:
  1. `${AGENT_HUB_DIR}/AGENTS.md` — 共通憲法・データ分類（保存・公開境界 4 区分 × ロール可視性 3 区分）・エージェント区分（常駐 / オンデマンド）
  2. `${AGENT_HUB_DIR}/docs/agent-delegation.md` — 発信元 × 宛先連携マトリクス、ルーティング決定木、越境ルール、OpenClaw パワーアップモードのガードレール、ユースケース別の連携手順（§6）、未確認事項
  3. `${AGENT_HUB_DIR}/docs/api-patterns.md` — OpenClaw CLI や関連ツールの呼び出しパターン

## 2. 移譲の全体像（クイック判断軸）

詳細は `${AGENT_HUB_DIR}/docs/agent-delegation.md` を正本とし、以下の優先順位で判定する。

1. **データ分類（保存・公開境界 × ロール可視性）の遵守（最優先）**:
   - `credential` は各常駐環境のネイティブ管理に委譲し、エージェント間で受け渡さない（オンデマンド実行時の自 VM 内参照のみ可。GitHub・AWS・Featherless AI・Muse メール・Gemini Tasks／Google ドライブへの転記・送信は禁止）。
   - `local`（外部クラウドへ一切出さないデータ） → **OpenClaw（ローカル / LM Studio）**。
   - 異なるロールへ移譲する際は、移譲先ロールに許可されないスコープ（`secretary` / `uncensored`）のデータをそのまま渡さず、必要な要件だけを `shared` 相当へ抽象化して渡す（`uncensored` は OpenClaw ローカル以外へ一切持ち出し禁止）。
2. **コーディング・開発・CLI 操作（`coding`）**:
   - 常駐エージェント（Meta Muse / OpenClaw）の **自 VM 内で Antigravity（CLI）をオンデマンドで同期実行**（セッション継続可）。
   - ローカルの Antigravity IDE は発信元として OpenClaw（同期 CLI）や Meta Muse（Muse メール）へ依頼可能（Gemini Tasks へは移譲しない）。
3. **無検閲・表現制約緩和（`uncensored`）**:
   - 窓口は **OpenClaw（ローカル・同期 CLI）** に一本化（他エージェントから Featherless AI を直接呼び出さない）。
   - ローカル LLM の性能を超える大規模推論は OpenClaw 側のパワーアップモード（Featherless AI バックエンド・クレデンシャル送信禁止・クレデンシャル扱いセッションからの途中切替禁止）で処理する。
4. **日常秘書・外部サービス操作（`secretary`）**:
   - スケジュール・メール・SNS 等の自律操作 → **Meta Muse**（他エージェントからは **Muse メール経由**・非同期・認証情報禁止）。
5. **自己完結の調査・データ解析・Google Workspace 作業等（`task`）**:
   - 重い調査・データ解析・Google Workspace（Drive / Docs / Sheets）資料整理・クレデンシャル不要な範囲のコード／パッチ生成 → **Gemini Tasks**（他エージェントへ移譲しない自己完結型・**常駐エージェント〔Meta Muse / OpenClaw〕内のブラウザから直接開いて指示・ブラウザ上で回収**〔長文・ファイル成果物のみ必要に応じ非公開 Google ドライブ出力可〕・Antigravity IDE からは移譲しない・クレデンシャルおよび **`uncensored` の内容は渡さない**）。

## 3. 実行手順

1. `${AGENT_HUB_DIR}/docs/agent-delegation.md` を読み、発信元と宛先の到達性・制約およびガードレールを確認する。
   - 実際に渡すときは同ドキュメント §6（ユースケース別 連携手順）に従い、§6.1 の受け渡し前チェックを必ず行う。
   - Gemini Tasks をブラウザから直接操作する場合は、あわせて `${AGENT_HUB_DIR}/.agents/skills/agent-hub-gemini-tasks/SKILL.md` を参照する。
2. 同期呼び出し可能な経路（自 VM 内 Antigravity CLI / OpenClaw CLI / 常駐 VM ブラウザからの Gemini Tasks 直接操作）を優先し、外部からの Meta Muse 宛ては非同期（Muse メール）を使用する。
3. コマンド仕様や環境変数（`OPENCLAW_LOCAL_CLI` 等）は `${AGENT_HUB_DIR}/docs/api-patterns.md` を参照し、未確認事項や未到達エラーがある場合は推測で断定せずユーザーへ確認・案内する。
