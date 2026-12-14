---
id: art-YYYYMMDD-guide-001
type: artifact
title: 〇〇の更新手順
author_agent: antigravity
status: active
sensitivity: private_cloud
role_scopes: [secretary]
artifact_kind: doc
related_ids: []
tags: [update-guide]
created_at: YYYY-MM-DDTHH:MM:SS+09:00
updated_at: YYYY-MM-DDTHH:MM:SS+09:00
---

<!--
  Artifact の「更新手順書」用テンプレート（docs/artifacts.md §6.5）。
  - 手順書は独立した doc Artifact として登録し、更新される側の Artifact の update_guide_id にこの ID を入れて紐づける。
    1 つの手順書を複数の Artifact で共有してよい（その場合、本文は特定の 1 件に依存しない書き方にする）。
  - role_scopes は、紐づける Artifact の role_scopes をすべて含めること（含まないと紐づけ・取得が拒否される）。
    手順書を書き換えられるのは、紐づく Artifact も更新できるエージェントだけになる。
  - 更新を任されたエージェントは、会話の文脈も前回の作業の記憶も持たずに、
    「対象 Artifact の現在の内容」「この手順書」「下の入力」だけで更新を終えられる必要がある。
    次回の更新に必要な状態（どこまで反映したか等）は、対象 Artifact 自身に書いておく。
  - クレデンシャル（API キー・パスワード・トークン等）は書かない。必要なら「実行環境に設定済みの環境変数名」だけを書く。
-->

# 〇〇の更新手順

## 対象と目的
- **対象**: この手順書を `update_guide_id` に持つ Artifact（更新の依頼で渡された ID）。想定する対象の例: `art-...`（〇〇レポート）
- **目的**: 何を最新の状態にするか（例: 先週 1 週間分の予定と実績を反映する）
- **頻度の目安**: 例: 毎週月曜の朝。決まっていなければ「依頼があったとき」

## 入力（読むもの）
- データ源と読む範囲（例: Google カレンダーの「仕事」カレンダー、直近 7 日分）
- 参照する Memory / Artifact の ID（本文を貼らず ID で書く）
- 必要なクレデンシャル: 実行環境に設定済みの `環境変数名` を使う（値は書かない）

## 書き換える範囲
更新してよいのは、対象 Artifact の次の部分だけです。該当しないものは消してください。
- [ ] `body_md`（例: 「## 今週」節を作り直す。それ以外の節は変えない）
- [ ] ファイルの `path`（`put_files` / `delete_files` で書き換える。例: `weekly/YYYY-WW.md` を追加する）
- [ ] PWA バンドル `/apps/<app_slug>/` のファイル（例: `data.json` だけ）
- [ ] App Records `/agent/apps/<app_slug>/records/<key>`（例: `summary-latest`）

変えないもの: `title` / `role_scopes` / `sensitivity` / `update_guide_id` / 上に挙げていない本文・ファイル

## 手順
1. `GET /agent/artifacts/{対象 ID}/update-guide` で対象と手順書を取得する。`404` / `403` / `422` なら更新せずに依頼元へ報告する。
2. 「入力」を集める。
3. 新しい内容を組み立てる。前回の結果を覚えている前提にせず、対象の現在の内容と入力から毎回作り直す。
4. 対象の `version` を `expected_version` にして書き込む。`409` が返ったら手順 1 からやり直す。
5. 「完了条件」を確かめ、依頼元へ新しい `version` と変更の要約を返す。

## 完了条件・確認
- 例: 「## 今週」節に 7 日分の行がある
- 例: 対象の `body_md` 末尾の「最終反映日」が今日になっている（次回はこの日付の翌日から反映する）

## やってはいけないこと
- 「書き換える範囲」以外への書き込み（他の Artifact・Memory を含む）
- メール送信・SNS 投稿など外部への送信（必要な場合は実行前にユーザーへ確認する）
- クレデンシャルや `private_cloud` の内容を、対象 Artifact 以外（GitHub・ログ・依頼元への返信本文など）へ書き写すこと

## 失敗したとき
- 入力が取得できない、または完了条件を満たせない場合は書き込まず、理由を依頼元へ報告する。
- `409` が数回続く場合は、やり直しを止めて報告する。
