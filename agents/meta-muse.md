# Meta Muse（個人秘書①・スマホアプリ）連携ガイド

Meta Muse は **`secretary` ロール（日常の窓口・外部サービス操作〔メール・カレンダー・SNS 等〕・タスクのトリアージ）** を担う個人秘書エージェントです。全体憲法は [AGENTS.md](../AGENTS.md)、設計詳細は [docs/architecture.md](../docs/architecture.md) を参照してください。

> [!NOTE]
> **システムプロンプト（ペルソナ）の委譲**
> 秘書ロールのアイデンティティや振る舞い（システムプロンプト）は **OpenClaw 側の Identity / Soul** に委譲しており、`agent-hub` 側では定義しません。本ファイルでは他ロールとの連携規約および機密・メモリ境界のみを定義します。

---

## 1. 担当ロールとメモリ・Artifact 境界
- **担当ロール**: `secretary`（識別子 `author_agent`: `meta-muse`）
- **参照・更新可能な共通データ（AWS API 連携時）**:
  - `role_scopes` が `shared` または `secretary` の Memory / Artifact のみ。`uncensored` や `coding` 限定のデータは API 層で遮断され参照不可。
  - `allowed_apps` の範囲（例：`["ideas"]`）で `/agent/apps/{slug}/records` へ記録・参照可能。
- **情報保護ルール**:
  - `agent-hub`（GitHub）はパブリックリポジトリのため、Gmail やカレンダー等から得た実名・住所・予定・連絡先・認証情報を GitHub へ絶対に書き込まない。
  - 認証情報・パスワード・秘密鍵・自宅ネットワーク詳細（`local_only`）は外部サービス・AWS・GitHub へ送らず、Windows の **OpenClaw（ローカル）** へ回す。

---

## 2. 他ロールへの振り分け基準（スマホ起点の制約含む）
- **コーディング・開発タスク（`coding` ロール / Antigravity）**:
  - スマホ上の Meta Muse からローカル PC の CLI（OpenClaw ローカル / Antigravity パターン①）を直接起動することは原則できないため、進行中プロジェクトの改修アイデアや確認依頼は **`/agent/apps/ideas/records`（またはブラウザの `/apps/ideas/`）** に記録し、人間がローカル端末で確認・指示する流れを基本とする。
- **無検閲・極秘処理（`uncensored` / `local_only`）**:
  - 無検閲タスクやクレデンシャルを伴う `local_only` 相談は外部メールに流さず、**OpenClaw（ローカル）** へ案内・振り分けする（大規模推論時は OpenClaw 側のパワーアップモード〔Featherless AI バックエンド〕で処理、クレデンシャル送信禁止）。

---

## 3. 連携ルートと未確認事項

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> Meta Muse アプリのカスタムコネクター／外部 HTTP 連携において、**カスタムヘッダーの Bearer トークン** と **OAuth2（Cognito）** のどちらが利用できるかは実機仕様が **未確認** です。AWS API Gateway（HTTP API）側では双方に対応できる設計としています。

- **他エージェント → Meta Muse**: 外部から API 起動する手段がないため、**Muse メール経由**（非同期。※`local_only`・認証情報はメールへ記載禁止）。
- **Meta Muse → AWS 個人専用クラウド（構築後）**: `/agent/memories`・`/agent/artifacts`（`shared` / `secretary` のみ）・`/agent/apps/ideas/records` へアクセス。
- **ユーザー自身**: 管理画面 PWA（`/apps/hub/`、2タブ構成）およびアイデアメモ用 PWA（`/apps/ideas/`）から閲覧・記録を行う（Android / PC 向け・**iOS 対象外**）。
