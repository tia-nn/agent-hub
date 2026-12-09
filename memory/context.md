---
id: mem-context-001
type: artifact
title: 全エージェント共通コンテキスト（公開版）
author_agent: user
status: active
sensitivity: public
tags: [memory, context]
created_at: 2026-12-09T15:50:00+09:00
updated_at: 2026-12-09T15:50:00+09:00
---

# 全エージェント共通コンテキスト（公開版）

> [!CAUTION]
> 本ファイルは GitHub パブリックリポジトリに公開される前提です。
> 実名・連絡先・予定・自宅IP・VPN設定詳細・認証情報は絶対にここへ書かず、`local-private/` へ分離してください。

## 現在の運用体制
- **Antigravity**: コーディング・基盤管理・CLI/API 実行ハブ（Linux ワークスペース）
- **Meta Muse**: 日常の個人秘書①・外部サービス連携・スマホからの窓口
- **LM Studio**: 個人秘書②・ローカル完結・無検閲・`local_only` 相談担当（Windows デスクトップ）
- **Featherless AI**: 無検閲大規模モデルによる深い推論・長文分析・創作担当（非機密抜粋のみ）

## 進行中の共通目標
- 4エージェント間のタスク移譲基準の定着と、Markdown ベースの Artifacts / Handoffs 運用
- 個人情報を含む運用が必要になったタイミングでのリポジトリ Private 化判断

## 共通の好み・スタイル
- 言語はすべて日本語を基本とする（コード識別子・技術用語は英語可）
- 結論ファーストで簡潔にまとめ、推測と事実を明確に分ける
- 共通 MCP サーバーを自前開発せず、既存 CLI・OpenAI 互換 API・既存コネクターを活用する
