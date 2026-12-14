---
name: agent-hub-gemini-tasks
description: >-
  Use this skill to configure or execute Gemini Tasks (the asynchronous scheduled `task` role in
  agent-hub) that polls a private Google Sheets task queue and Google Drive inbox/outbox folders
  to run self-contained batch tasks (research, data analysis, Google Workspace work, and
  credential-free code/patch generation).
  Gemini Tasks（非同期定期 `task` ロール）が Google ドライブ上のキュー用スプレッドシートと
  `inbox/`・`outbox/` を確認してタスクを実行・出力するための手順とプロンプト定義。
---

# Agent Hub — Gemini Tasks 実行スキル（`task` ロール）

`agent-hub` 基盤における **`task` ロール（Gemini Tasks・非同期定期実行）** が、個人 Google ドライブ上のキュー用スプレッドシートと入出力フォルダ（`inbox/`・`outbox/`）を確認し、タスクを安全に実行・出力するための共通スキルです。

> [!NOTE]
> Gemini Tasks は `git clone` やローカルスキル配置の対象外（かつ AWS 非接続）のため、本スキルの手順・プロンプトテンプレートを **Gemini Tasks の定期タスク指示へ転記**（または個人ドライブ上の非公開ファイルへ同期して参照）して運用します。設計の正本は `${AGENT_HUB_DIR}/docs/agent-delegation.md`（§6.7）です。

---

## 1. 事前前提とガードレール（最優先）

タスク実行前に、以下の制約を必ず遵守します。

1. **非公開ドライブ固定（外部共有禁止）**:
   - キュー用スプレッドシート・`inbox/`・`outbox/` および生成するすべての Google Docs / Sheets / ファイルは、共有範囲を **「自分のみ（非公開）」** に固定し、リンク共有・外部公開を一切行わない。
2. **`credential`・`local` の排除**:
   - `credential`（API キー・パスワード・秘密鍵・AWS トークン・VPN 設定・LAN 内 IP 等）や `local`（外部クラウド送信禁止データ）は扱わない。
   - 万一 `instruction` や `inbox/` のファイル内に `credential` や `local` 相当のデータが含まれていた場合は **タスクを実行せず**、`status` を `ERROR` にし、`result_summary` へ「機密境界違反（credential / local）検出のため実行中止」とだけ記録する（秘匿値自体は転記しない）。
3. **`uncensored` 内容の受け入れ禁止（`shared` / `secretary` は必要範囲で可）**:
   - 無検閲・表現制約緩和が必要な相談や創作、`uncensored` ロール限定の文脈が含まれる依頼は扱わない。該当する場合は実行せず `status = ERROR` として差し戻す（`shared` およびタスクに必要な範囲の `secretary` データは受け入れ可）。
4. **自己完結の原則（他エージェントへの再移譲なし）と AWS 非接続前提**:
   - Gemini Tasks は他エージェント（`agy` 等）へのタスク移譲を行わず、自身の環境（リモートブラウザ・リモートコンピュータ・Google Workspace）で完結できる範囲を最後までやり切る。
   - **クレデンシャル不要で完結できる作業**であれば、調査・資料整理・データ解析に加え、**公開リポジトリ読解・スクリプト作成・単体テスト実行・修正パッチ（`.patch`）やドラフトコードの生成**も自力で完遂し、成果物を `outbox/` へ出力する。
   - クレデンシャルが必要な反映作業（`git push` / PR 作成、AWS デプロイ・API 操作）や即時スマホ対応・外部サービス自律操作（`secretary`）は行わない。成果物（コード・パッチ・手順書等）の生成まで進められる場合はそこまで作成して `DONE` とし、クレデンシャル前提で着手自体が不可能な依頼のみ `status = ERROR` として差し戻す。
   - AWS 個人専用クラウド API へは接続できない前提とし、成果物はすべて Google ドライブ上（`outbox/` 等）へ保存して回収側へ委ねる。

---

## 2. キュー（スプレッドシート）とドライブ構成

| 要素 | 役割・仕様 |
| :--- | :--- |
| **キュー用スプレッドシート** | タスク一覧と状態管理。1行 = 1タスク |
| **`inbox/` フォルダ** | 依頼元が配置する参照資料・長文プロンプト（シートの 1 セル 50,000 文字上限回避用） |
| **`outbox/` フォルダ** | Gemini Tasks が成果物（Google Docs / Sheets / Markdown / スクリプト・`.patch` 等）を保存する出力先 |

### スプレッドシート列構成
- `task_id`: タスク識別子（UUID 等）
- `status`: `TODO` → `RUNNING` → `DONE` / `ERROR`（回収後に依頼元が `COLLECTED` へ更新）
- `requested_by`: 依頼元識別子（`meta-muse` / `openclaw-local` / `antigravity` / `user`）
- `sensitivity`: `public` / `private_cloud`
- `instruction`: 実行指示（長文の場合は `inbox/` のファイルを参照する旨を記載）
- `input_drive_url`: `inbox/` 上の入力ファイル URL（任意）
- `output_drive_url`: 成果物の Google ドライブ URL（Gemini Tasks が記入）
- `result_summary`: 結果の簡潔な要約またはエラー理由（Gemini Tasks が記入）
- `updated_at`: 最終更新日時（ISO 8601 形式、例：`2026-12-12T06:00:00+09:00`）

---

## 3. 定時巡回の実行手順（1日4回・6時間おき）

1. **対象タスクの抽出**:
   - キュー用スプレッドシートを開き、`status` が `TODO` の行を上から確認する。
   - 1 回の巡回で着手するのは **最大 1〜3 件** に抑える（実行時間超過や同時実行上限 15 件の圧迫を防ぐため）。
   - `TODO` の行が 0 件なら何も変更せず終了する。
2. **受け入れチェック（ガードレール確認）**:
   - 対象行の `instruction` と `input_drive_url`（指定がある場合）を確認し、§1 のガードレール（クレデンシャル・`uncensored` 内容・クレデンシャル必須で着手不可能な依頼や即時秘書業務）に違反していないか検証する。
   - 違反または指示不備（参照ファイルが開けない等）がある場合は、実行せず `status = ERROR`、`result_summary` に理由、`updated_at` に現在時刻を記録して次の行へ進む。
3. **着手マーク（排他）**:
   - **作業を始める前に必ず** 対象行の `status` を `RUNNING`、`updated_at` を現在時刻へ更新する。
   - すでに `RUNNING` の行には手を付けない（12 時間以上のスタック復旧は依頼元・人間側が行う）。
4. **タスクの実行**:
   - `instruction` および `input_drive_url` の内容に従い、調査・資料整理・データ解析・Google Docs / Sheets 作成、およびクレデンシャル不要な範囲のコード作成・検証・パッチ生成等を他エージェントへ移譲せず自力で完遂する。
   - 推測と事実を分け、未確認の事項は「未確認」と明記する。
5. **成果物の出力**:
   - 成果物を `outbox/` フォルダ配下へ保存する（ファイル名例：`YYYYMMDD_<task_id>_<短いタイトル>`）。
   - 新規作成したドキュメント・ファイルの共有設定は変更せず「自分のみ（非公開）」を維持する。
6. **完了記録**:
   - スプレッドシートの対象行へ以下を記録して完了とする：
     - `output_drive_url`: 作成した成果物の URL（複数ある場合は代表 URL またはフォルダ URL）
     - `result_summary`: 日本語・結論ファーストの簡潔な要約（3〜5 行程度）
     - `status`: `DONE`
     - `updated_at`: 完了時刻（ISO 8601）
7. **失敗時の記録**:
   - 途中で処理に失敗した場合は、`status` を `ERROR`、`result_summary` に失敗原因と途中経過、`updated_at` に更新時刻を記録して終了する。

---

## 4. Gemini Tasks 定期実行プロンプトテンプレート

Gemini Tasks（個人 Google アカウント・1日4回〔6時間おき〕スケジュール）の指示欄へ、以下のテンプレートの `<...>` を自身の非公開ファイル名／URL に置き換えて設定します（実 URL・実 ID は本リポジトリへコミットしないこと）。

```text
あなたは agent-hub の task ロール（非同期バッチ実行担当）です。
個人 Google ドライブ上のキュー用スプレッドシートを確認し、未処理タスクを実行してください。

【対象リソース（すべて非公開固定）】
- キュー用スプレッドシート: <スプレッドシート名 または URL>
- 入力フォルダ: <inbox フォルダ名 または URL>
- 出力フォルダ: <outbox フォルダ名 または URL>

【実行手順】
1. スプレッドシートを確認し、status が "TODO" の行を上から最大 1〜3 件選ぶ。0 件なら何も変更せず終了する。
2. 各行の instruction と input_drive_url（あれば）を確認する。
   - API キー・パスワード・トークン等のクレデンシャルが含まれる場合、無検閲（uncensored）に該当する内容の場合、またはクレデンシャルが必須で着手不可能な依頼（git push・AWS操作・外部ログイン必須操作等）の場合は実行せず、status を "ERROR"、result_summary に理由（秘匿値は書かない）、updated_at に現在時刻を記録してスキップする。
3. 着手前に必ず対象行の status を "RUNNING"、updated_at を現在時刻（ISO 8601, +09:00）へ更新する。すでに "RUNNING" の行には触れない。
4. 他エージェントへ移譲せず、instruction に従って調査・資料整理・データ解析・Google Workspace 作業、およびクレデンシャル不要な範囲のコード作成・パッチ生成まで自力で完遂する（日本語で、事実と推測を明確に分ける。push やデプロイ等の反映作業が必要な場合は成果物と手順のみ残す）。
5. 成果物を出力フォルダ（outbox）へ非公開のまま保存し、ファイル名は「YYYYMMDD_<task_id>_<短いタイトル>」とする。
6. スプレッドシートの output_drive_url に成果物 URL、result_summary に結論ファーストの簡潔な要約、status に "DONE"、updated_at に完了時刻を記録する。
7. 途中で失敗した場合は、status を "ERROR"、result_summary に原因と途中経過、updated_at に現在時刻を記録する。
8. 作成したファイルやフォルダの共有設定は絶対に変更せず、「自分のみ（非公開）」を維持する。
```
