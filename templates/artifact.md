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
version: 1
related_ids: []
tags: [topic]
created_at: YYYY-MM-DDTHH:MM:SSZ
updated_at: YYYY-MM-DDTHH:MM:SSZ
---

<!--
  本テンプレートの frontmatter 項目（および本文 Markdown）は、
  AWS DynamoDB 登録時のメタデータ属性・body_md としても共通利用します。
  - role_scopes: 必須。["shared"] / ["secretary"] / ["uncensored"] のいずれか（coding は shared 扱い）。うっかり全ロール共有を防ぐため明示指定する
  - artifact_kind: pwa（1 Artifact = 1 軽量独立 PWA、index.html + app.js 分離構成・インライン <script> 禁止・厳格 CSP 対応、Android/PC 向け・iOS 対象外）/ doc（Markdown 成果物）
  - app_slug: artifact_kind が pwa のときに指定（例: hub -> /apps/hub/, my-tool -> /apps/my-tool/）
  - version: 楽観ロック用整数（新規作成は 1。更新時は expected_version を指定）
  - sensitivity: public（GitHub 公開可）/ private_cloud（AWS 個人クラウド限定）※local（外部クラウド禁止）・credential（クレデンシャル・接続秘匿情報）は Artifact には記載・保存しない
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
