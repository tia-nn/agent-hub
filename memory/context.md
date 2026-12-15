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
updated_at: 2026-12-15T12:35:00+09:00
---

# 全エージェント共通コンテキスト（公開・基本方針）

> [!CAUTION]
> 本ファイルは GitHub パブリックリポジトリに置く「公開・汎用の基本方針（`public`）」です。
> `private_cloud` の実データ（予定・連絡先・進行中の個別案件・ロール別記憶等）は **AWS 個人専用クラウド（DynamoDB）** で管理し、`local`（外部クラウド禁止）や `credential`（実名・認証情報・自宅IP・VPN設定詳細・機器型番）は絶対に GitHub や AWS へ書かないでください。

## 現在の運用体制（常駐 / オンデマンド区分・4ロール × 4エージェント）
- **`secretary`（秘書ロール / 常駐）**: **Meta Muse**（個人秘書①・クラウド常駐 VM・外部サービス連携・Muse メール窓口） / **OpenClaw（ローカル）**（個人秘書②・ローカル常駐 VM・LM Studio バックエンド・同期 CLI）。※秘書・無検閲ロールのシステムプロンプトは各エージェント側（Meta Muse / OpenClaw ローカル）の Identity / Soul に委譲。
- **`coding`（コーディングロール / オンデマンド・CLI）**: **Antigravity**（独自 VM を持たず、常駐エージェントの VM 内またはユーザー環境〔IDE〕上で動作・セッション継続可。※個別プロジェクト記憶はローカル IDE 機能へ委譲）
- **`uncensored`（無検閲ロール / 常駐）**: **OpenClaw（ローカル）**（統合窓口・同期 CLI）。通常は **LM Studio**（外部クラウド送信なし・直叩きなし）、大規模推論時は同一 Identity / Soul のパワーアップモード（**Featherless AI** バックエンド、クレデンシャル送信禁止）で処理
- **`task`（タスク実行者ロール / オンデマンド・ブラウザ）**: **Gemini Tasks**（他エージェントへ移譲しない自己完結型・Google Workspace 作業・Deep Research 的な重い調査／データ解析・クレデンシャル不要な範囲のコード／パッチ生成。常駐エージェント〔Meta Muse / OpenClaw〕内のブラウザから直接開いて指示・回収、必要に応じ非公開 Google ドライブ出力可。Antigravity IDE からは移譲しない・クレデンシャル／`local`／`uncensored` 内容の入力禁止）

## 進行中の共通目標
- AWS 完結の個人専用基盤（構築・デプロイ済み、実運用中）の安定運用と継続改善
- データ分類モデル（保存・公開境界 4 区分〔`public` / `private_cloud` / `local` / `credential`〕× ロール可視性 3 区分〔`shared` / `secretary` / `uncensored`〕）の定着と、2軸構成（Artifacts / Memory）の運用
- 同期ファーストの連携（API / CLI 同期実行・常駐 VM 内での Antigravity 同期実行・常駐 VM ブラウザからの Gemini Tasks 直接操作を基本とし、外部からの Meta Muse 宛ては Muse メールを使用）

## 共通の好み・スタイル
- 言語は日本語を基本とする（エージェント間の申し送り・コード識別子・技術用語は英語可）
- 結論ファーストで簡潔にまとめ、推測と事実を明確に分ける
- 共通 MCP サーバーを自前開発せず、AWS 上の軽量 REST API と既存 CLI・OpenAI 互換 API・既存コネクターを活用する
