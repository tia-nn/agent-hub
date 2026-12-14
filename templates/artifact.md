---
id: art-YYYYMMDD-001
type: artifact
title: 成果物タイトルをここに記述
author_agent: antigravity
status: draft
sensitivity: private_cloud
role_scopes: [shared]
artifact_kind: doc
# app_slug: my-app-slug  # artifact_kind: pwa の場合は /apps/<app_slug>/ に対応するスラッグを指定
# update_guide_id: art-YYYYMMDD-guide-001  # 更新手順書（別の doc Artifact）の ID。更新を他エージェントへ任せる場合に指定
related_ids: []
tags: [topic]
created_at: YYYY-MM-DDTHH:MM:SS+09:00
updated_at: YYYY-MM-DDTHH:MM:SS+09:00
---

<!--
  本テンプレートの frontmatter 項目（および本文 Markdown）は、
  AWS DynamoDB 登録時のメタデータ属性・body_md としても共通利用します。
  - role_scopes: 必須。全ロール共有時のみ ["shared"] を明示指定し、通常は ["secretary"] / ["coding"] / ["uncensored"] 等で限定する
  - artifact_kind: pwa（1 Artifact = 1 軽量独立 PWA、index.html + app.js 分離構成・インライン <script> 禁止・厳格 CSP 対応、Android/PC 向け・iOS 対象外）/ doc（Markdown 成果物）
  - doc は複数の .md ファイルを 1 セットとして持てる。その場合、本テンプレートの本文は概要（README）として使い、
    各ファイルは infra/scripts/upload_doc_files.py（または API の put_files / delete_files）で登録する（docs/artifacts.md §6.4）。
    files の目次は自動付与のため frontmatter には書かない
  - app_slug: artifact_kind が pwa のときに指定（例: hub -> /apps/hub/, my-tool -> /apps/my-tool/）
  - update_guide_id: 定期的な更新が必要な Artifact に、更新手順書（templates/artifact-update-guide.md で作る doc Artifact）を紐づける。
    手順書の role_scopes は、この Artifact の role_scopes をすべて含むこと（docs/artifacts.md §6.5）
  - sensitivity: public（GitHub 公開可）/ private_cloud（AWS 個人クラウド限定）※クレデンシャル・接続秘匿情報は各環境で独自管理し、Artifact には記載しない
  - GitHub パブリックリポジトリの artifacts/ にコミットする場合は、必ず sensitivity: public にすること。
-->

# 成果物タイトル

## 概要
この Artifact が何であるか（独立 PWA の場合は画面・機能概要）を 2〜3 行で要約します。

## 背景・目的
作成の経緯や解決したい課題を記述します。

## 内容
具体的な設計、調査結果、手順、PWA の URL・データキー設計などを記述します。

## 次のアクション
- [ ] 未決事項や今後の作業メモがあれば記載

## 参照元
- 関連する Memory ID、関連 Artifact ID、参考リンク（機密レベルに応じた情報のみ）
