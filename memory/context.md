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
updated_at: 2026-12-09T17:10:00+09:00
---

# 全エージェント共通コンテキスト（公開・基本方針）

> [!CAUTION]
> 本ファイルは GitHub パブリックリポジトリに置く「公開・汎用の基本方針」です。
> 個人の共通メモリ・実データ（予定・連絡先・進行中の個別案件・ロール別記憶等）は **AWS 個人専用クラウド（DynamoDB：構築予定）** で管理し、AWS 構築前は `local-private/` へ退避してください。
> 実名・認証情報・自宅IP・VPN設定詳細・`local_only` 相談は絶対に GitHub や外部クラウドへ書かず、`local-private/` のみに隔離してください。

## 現在の運用体制（3ロール × 4エージェント）
- **`secretary`（秘書ロール）**: **Meta Muse**（日常の個人秘書①・外部サービス連携・スマホ窓口） / **LM Studio**（個人秘書②・ローカル完結）
- **`coding`（コーディングロール）**: **Antigravity**（コーディング・AWS 基盤 CDK/Python 開発・独立 PWA 開発・API/CLI ハブ。個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲）
- **`uncensored`（無検閲ロール）**: **LM Studio**（ローカル無検閲・`local_only` 担当） / **Featherless AI**（大規模モデル推論・`public` 相当の非機密抜粋のみ）

## 進行中の共通目標
- AWS 完結の個人専用基盤（AWS CDK Python + Lambda Python + API Gateway + DynamoDB + S3/CloudFront 独立 PWA 群 + Cognito）の構築
- 1 Artifact = 1 独立 PWA（管理画面 `/apps/hub/` 含む、Android/PC 向け・iOS 対象外）の運用確立
- ロール別 Memory（`shared` / `secretary` / `coding` / `uncensored`、承認なし自動保存＋履歴ロールバック）とロールまたぎ Handoffs の定着

## 共通の好み・スタイル
- 言語はすべて日本語を基本とする（コード識別子・技術用語は英語可）
- 結論ファーストで簡潔にまとめ、推測と事実を明確に分ける
- 共通 MCP サーバーを自前開発せず、AWS 上の軽量 REST API と既存 CLI・OpenAI 互換 API・既存コネクターを活用する
