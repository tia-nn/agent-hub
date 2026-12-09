---
id: ho-YYYYMMDD-001
type: handoff
title: 依頼タイトルをここに記述
author_agent: meta-muse
target_role: coding
target_agent: antigravity
status: pending
sensitivity: private_cloud
related_ids: []
tags: [handoff]
created_at: YYYY-MM-DDTHH:MM:SS+09:00
updated_at: YYYY-MM-DDTHH:MM:SS+09:00
---

<!--
  本テンプレートの frontmatter 項目（および本文 Markdown）は、
  AWS DynamoDB 登録時のメタデータ属性・body_md としても共通利用します。
  - target_role（必須）: secretary / coding / uncensored / user
  - target_agent（任意）: antigravity / meta-muse / lm-studio / featherless-ai / user
  - status: pending / in_progress / done / blocked（ユーザー確認待ち）/ cancelled（取消）
  - related_ids: 成果物 Artifact や関連 Memory の ID 配列
  - sensitivity: public（GitHub 公開可）/ private_cloud（AWS 個人クラウド限定）/ local_only（local-private/ のみ）
  - GitHub パブリックリポジトリの handoffs/ にコミットする場合は、必ず sensitivity: public にすること。
-->

# 依頼タイトル

## 依頼内容
対象ロール・エージェントに実施してほしいタスクを具体的に記述します。
※ロール限定メモリを丸ごと転記せず、依頼に必要な要約のみ記載してください。

## 期待する出力
- 作成・更新してほしい Artifact（または独立 PWA）の ID・`/apps/<app_slug>/`・形式
- 完了条件（テスト通過、比較表の作成など）

## 参照 Artifacts / Memory
- 関連する ID またはファイルパス（例：`docs/architecture.md`）

## 制約・機密レベル・ロール間境界
- 機密レベル（`public` / `private_cloud` / `local_only`）に応じた保存先・送信先ルールを確認済みか
- 他ロールに見せてはいけない限定メモリ情報が本文に混入していないか

## 完了報告欄（受け手エージェントが記入）
- **対応日時**:
- **対応エージェント**:
- **実施結果・成果物パス / ID（`related_ids` にも追記）**:
- **残課題・申し送り**:
