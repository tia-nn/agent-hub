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
updated_at: 2026-12-09T21:05:00+09:00
---

# 全エージェント共通コンテキスト（公開・基本方針）

> [!CAUTION]
> 本ファイルは GitHub パブリックリポジトリに置く「公開・汎用の基本方針」です。
> 個人の共通メモリ・実データ（予定・連絡先・進行中の個別案件・ロール別記憶等）は **AWS 個人専用クラウド（DynamoDB）** で管理してください。
> 実名・認証情報・自宅IP・VPN設定詳細・機器型番は絶対に GitHub へ書かず、クレデンシャル等は各エージェント環境独自の仕組みに委譲して `agent-hub` には保存しないでください。

## 現在の運用体制（常駐 / オンデマンド / 非同期定期区分・4ロール × 4エージェント）
- **`secretary`（秘書ロール / 常駐）**: **Meta Muse**（個人秘書①・クラウド常駐 VM・外部サービス連携・Muse メール窓口） / **OpenClaw（ローカル）**（個人秘書②・ローカル常駐 VM・LM Studio バックエンド・同期 CLI）。※秘書・無検閲ロールのシステムプロンプトは各エージェント側（Meta Muse / OpenClaw ローカル）の Identity / Soul に委譲。
- **`coding`（コーディングロール / オンデマンド）**: **Antigravity**（独自 VM を持たず、常駐エージェントの VM 内またはユーザー環境〔IDE〕上で動作・セッション継続可。※個別プロジェクト記憶はローカル IDE 機能へ委譲）
- **`uncensored`（無検閲ロール / 常駐）**: **OpenClaw（ローカル）**（統合窓口・同期 CLI）。通常は **LM Studio**（外部クラウド送信なし・直叩きなし）、大規模推論時は同一 Identity / Soul のパワーアップモード（**Featherless AI** バックエンド、クレデンシャル送信禁止）で処理
- **`task`（タスク実行者ロール / 非同期・定期）**: **Gemini Tasks**（他エージェントへ移譲しない自己完結型・1日4回巡回の非同期バッチ・Google Workspace 作業・Deep Research 的な重い調査／データ解析・クレデンシャル不要な範囲のコード／パッチ生成。個人 Google ドライブ非公開固定のスプレッドシート＋ドライブキュー経由、クレデンシャル・`uncensored` 内容の受け渡し禁止）

## 進行中の共通目標
- AWS 完結の個人専用基盤（AWS CDK TypeScript + Lambda Python + API Gateway + DynamoDB + S3/CloudFront 独立 PWA 群 + Cognito）の構築
- 2軸構成の定着：
  - **Artifacts**: 1 Artifact = 1 軽量独立 PWA（`index.html` + `app.js` 分離構成・厳格 CSP 対応、管理画面 `/apps/hub/` 2タブ等、Android/PC 向け・iOS 対象外）＋ `role_scopes` 制御
  - **Memory**: ロール別 `role_scopes`＋承認なし自動保存（`POST`/`PUT` 分離・`expected_version` 楽観ロック・履歴 TTL 約 3 ヶ月退避・非破壊ロールバック）
  - **アプリ汎用データ API**: `/web/apps/{slug}/records` および `/agent/apps/{slug}/records`（`allowed_apps` 制御）
- 同期ファーストの連携（API / CLI 同期実行・常駐 VM 内での Antigravity 同期実行を基本とし、外部からの Meta Muse 宛ては Muse メール、Gemini Tasks 宛ては Google スプレッドシート＋ドライブキューを使用）

## 共通の好み・スタイル
- 言語は日本語を基本とする（エージェント間の申し送り・コード識別子・技術用語は英語可）
- 結論ファーストで簡潔にまとめ、推測と事実を明確に分ける
- 共通 MCP サーバーを自前開発せず、AWS 上の軽量 REST API と既存 CLI・OpenAI 互換 API・既存コネクターを活用する
