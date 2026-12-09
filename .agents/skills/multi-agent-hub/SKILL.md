---
name: multi-agent-hub
description: >-
  Use this skill when deciding which agent (Antigravity, Meta Muse, LM Studio, or Featherless AI)
  should handle a task, calling LM Studio or Featherless AI via OpenAI-compatible APIs,
  or reading, creating, and handing off shared Markdown artifacts and handoffs in agent-hub.
---

# Multi-Agent Hub Skill

4エージェント（**Antigravity** / **Meta Muse** / **LM Studio** / **Featherless AI**）間でタスクを移譲し、共通の Artifacts / Handoffs を安全に運用するための手順書です。

---

## 1. 事前ガードレール（最優先）

タスクの移譲やファイル書き込みを行う前に、必ず以下を確認する。

1. **機密レベル (`sensitivity`) の判定**:
   - `local_only`: 個人情報、認証情報、VPN/LAN 実設定、外部送信不可の無検閲相談 → **クラウド送信・GitHub 追跡禁止**。必ず `local-private/` のみで扱い、推論先は **LM Studio** に固定する。
   - `private_repo`: パブリックリポジトリ運用中は Git 追跡対象に書かず `local-private/` へ退避する（公開対象に含める必要がある場合はユーザーへ Private 化を確認する）。
   - `public`: 公開リポジトリ保存可・他クラウド API へ抜粋送信可。
2. **禁止情報の混入チェック**:
   - 実名、連絡先、API キー、パスワード、L2TP PSK、LAN 内プライベート IP、VPN 経路情報を `artifacts/`・`handoffs/`・`memory/` に絶対に含めない。

---

## 2. 移譲先エージェント判定手順

以下の優先順位で上から判定し、最初に当てはまったエージェントへ移譲する。

1. **外部送信不可・個人情報あり (`local_only`)** → **LM Studio**（同期 API 呼び出し、結果は `local-private/` へ）
2. **コード変更・CLI 実行・テスト・Git 操作が必要** → **Antigravity**（自身で実行）
3. **無検閲・表現制約緩和が必要**
   - 軽〜中規模・対話的処理 → **LM Studio**
   - 大規模モデル・長文分析・高品質創作（非機密） → **Featherless AI**（非機密抜粋のみ送信）
4. **スマホ起点・スケジュール/メール/外部サービス操作** → **Meta Muse**（`handoffs/inbox/` または Issue で引き継ぎ）

---

## 3. 同期 API 呼び出し手順（LM Studio / Featherless AI）

共通 MCP サーバーは使わず、`curl` と `.env` の環境変数を使って OpenAI 互換 API を直接呼び出す。
具体的なリクエスト例・疎通確認・モデル確認コマンドは [API 呼び出しリファレンス](./references/api-patterns.md) を参照する。

### 実行フロー
1. `.env`（存在しない場合は `.env.example` を元にユーザーへ設定案内）から対象 URL とキーを読み込む。
2. **LM Studio の場合**: 到達性確認（`/v1/models`）を行い、ロード済みモデル ID を確認してから `/v1/chat/completions` を呼ぶ。接続できない場合は Windows 側で `lms server start --bind 0.0.0.0` が起動しているか、または RTX1200 VPN 接続状態・ファイアウォールを確認するよう案内する。
3. **Featherless AI の場合**: 送信プロンプトに個人情報・`local_only` 情報が含まれていないことを再確認し、非機密の抜粋のみを渡す。
4. 取得した応答を検証し、必要に応じて Artifact として保存する。

---

## 4. 非同期ハンドオフ・Artifact 作成/更新手順

### 4.1 Artifact の作成
1. [templates/artifact.md](../../../templates/artifact.md) の構造に従い、`artifacts/YYYYMMDD_<slug>.md` を作成する（`local_only` は `local-private/artifacts/`）。
2. YAML frontmatter の `author_agent` に生成元（`antigravity` / `featherless-ai` 等）、`sensitivity` に適切な値を設定する。

### 4.2 Handoff の起票と完了処理
- **起票時**: [templates/handoff.md](../../../templates/handoff.md) に従い、`handoffs/inbox/YYYYMMDD_<from>-to-<to>_<slug>.md` を作成する。
- **Meta Muse 向けの確認**: Meta Muse から GitHub Issue（`gh issue list` 等）で依頼が来ている場合は、Issue 本文を取り込んで処理し、完了後に Issue コメントで成果物パスを報告する。
- **完了時**: 依頼ファイルの「完了報告欄」を埋め、`status: done` に更新して `handoffs/archive/` へ移動する。

---

## 5. 検証チェックリスト（完了前）

- [ ] `git status` で `.env` や `local-private/` が追跡対象に入っていないこと。
- [ ] `git diff` に個人情報・キー・IP アドレスが含まれていないこと。
- [ ] Artifact / Handoff の YAML frontmatter 必須項目が埋まっていること。
- [ ] API 呼び出しを行った場合、HTTP ステータスおよび応答内容が正常であること。
