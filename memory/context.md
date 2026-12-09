---
id: mem-context-001
type: memory
title: 全エージェント共通コンテキスト（公開・基本方針）
author_agent: user
status: active
sensitivity: public
role_scopes: [shared]
tier: core
version: 1
tags: [memory, context, policy]
created_at: 2026-12-09T15:50:00+09:00
updated_at: 2026-12-09T19:54:00+09:00
---

# 全エージェント共通コンテキスト（公開・基本方針）

> [!CAUTION]
> 本ファイルは GitHub パブリックリポジトリに置く「公開・汎用の基本方針」です。
> 個人の共通メモリ・実データ（予定・連絡先・進行中の個別案件・ロール別記憶等）は **AWS 個人専用クラウド（DynamoDB：構築予定）** で管理し、AWS 構築前は `local-private/` へ退避してください。
> 実名・認証情報・自宅IP・VPN設定詳細・機器型番・`local_only` 相談は絶対に GitHub や外部クラウドへ書かず、`local-private/` のみに隔離してください。

## 現在の運用体制（3ロール × 3エージェント）
- **`secretary`（秘書ロール）**: **Meta Muse**（個人秘書①・外部サービス連携・Muse メール窓口） / **OpenClaw（ローカル）**（個人秘書②・LM Studio バックエンド・同期 CLI）。※秘書・無検閲ロールのシステムプロンプトは OpenClaw の Identity / Soul に委譲。
- **`coding`（コーディングロール）**: **Antigravity**（ステートレス作業は同期 CLI、ローカルプロジェクト改修は `/apps/ideas/` 経由で人間・ローカルが実行。個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲）
- **`uncensored`（無検閲ロール）**: **OpenClaw（ローカル）**（統合窓口・`local_only` 担当・同期 CLI）。通常は **LM Studio**（直叩きなし）、大規模非機密推論時は同一 Identity / Soul のパワーアップモード（**Featherless AI** バックエンド、`public` 抜粋のみ・新規セッション必須）で処理

## 進行中の共通目標
- AWS 完結の個人専用基盤（AWS CDK Python + Lambda Python + API Gateway + DynamoDB + S3/CloudFront 独立 PWA 群 + Cognito）の構築
- 2軸構成の定着：
  - **Artifacts**: 1 Artifact = 1 軽量独立 PWA（`index.html` + `app.js` 分離構成・厳格 CSP 対応、管理画面 `/apps/hub/` 2タブ、アイデアメモ `/apps/ideas/` 等、Android/PC 向け・iOS 対象外）＋ `role_scopes` 制御
  - **Memory**: ロール別 `role_scopes`＋承認なし自動保存（`POST`/`PUT` 分離・`expected_version` 楽観ロック・履歴 TTL 約 3 ヶ月退避・非破壊ロールバック）
  - **アプリ汎用データ API**: `/web/apps/{slug}/records` および `/agent/apps/{slug}/records`（`allowed_apps` 制御）
- 同期ファーストの連携（API / CLI 同期実行を基本とし、Meta Muse へは Muse メール、ローカル依存改修は `/apps/ideas/` を使用）

## 共通の好み・スタイル
- 言語はすべて日本語を基本とする（コード識別子・技術用語は英語可）
- 結論ファーストで簡潔にまとめ、推測と事実を明確に分ける
- 共通 MCP サーバーを自前開発せず、AWS 上の軽量 REST API と既存 CLI・OpenAI 互換 API・既存コネクターを活用する
