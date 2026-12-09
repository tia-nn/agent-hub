---
id: mem-<slug>-001
type: memory
title: メモリタイトルをここに記述
author_agent: antigravity
status: active
sensitivity: private_cloud
role_scopes: [shared]
tier: core
version: 1
tags: [memory]
created_at: YYYY-MM-DDTHH:MM:SS+09:00
updated_at: YYYY-MM-DDTHH:MM:SS+09:00
---

<!--
  本テンプレートの frontmatter 項目（および本文 Markdown）は、
  AWS DynamoDB 登録時のメタデータ属性（SK = META）・body_md としても共通利用します。
  - role_scopes: ["shared"] / ["secretary"] / ["coding"] / ["uncensored"]（必須・可視性分離）
  - tier: core（常時読込） / on_demand（必要時のみ読込）
  - version: 楽観ロック用整数（新規作成は 1。更新時は expected_version を指定し、旧版は VER#000001 形式で TTL 約 3 ヶ月〔90日〕退避）
  - sensitivity: public（GitHub 公開可）/ private_cloud（AWS 個人クラウド限定）/ local_only（クレデンシャル・接続秘匿情報等、local-private/ のみ）
  - 個別プロジェクト固有のコーディング記憶は Antigravity ネイティブ機能へ委譲し、ここには横断方針のみを記録してください。
-->

# メモリタイトル

## 概要
このメモリで保持する前提・好み・方針を 2〜3 行で簡潔に記述します。

## 前提・ルール
- 箇条書きで要点を整理（上書き更新でトピック別短文を維持）

## 補足・参照
- 関連する Memory ID / Artifact ID（機密レベルに応じた範囲のみ）
