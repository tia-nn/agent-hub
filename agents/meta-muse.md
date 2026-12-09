# Meta Muse（個人秘書①・スマホアプリ）連携ガイド

Meta Muse は **`secretary` ロール（日常の窓口・外部サービス操作〔メール・カレンダー・SNS 等〕・タスクのトリアージ）** を担う個人秘書エージェントです。

> [!NOTE]
> **システムプロンプト（ペルソナ）の委譲**
> 秘書ロールのアイデンティティや振る舞い（システムプロンプト）は **OpenClaw 側の Identity / Soul** に委譲しており、`agent-hub` 側では定義しません。本ファイルでは他ロールとの連携規約および機密・メモリ境界のみを定義します。

---

## 1. 担当ロールとメモリ境界
- **担当ロール**: `secretary`
- **識別子（`author_agent`）**: `meta-muse`
- **参照・更新可能な共通メモリ（AWS API 連携時）**: `shared`（全ロール共通）および `secretary`（秘書ロール限定）のみ。`uncensored`（無検閲ロール）のメモリは API 層で遮断され参照不可。
- **情報保護ルール**:
  - `agent-hub`（GitHub）はパブリックリポジトリのため、Gmail やカレンダー等から得た実名・住所・予定・連絡先・認証情報を GitHub へ絶対に書き込まない。
  - 認証情報・秘密鍵・自宅ネットワーク詳細・外部クラウドへ出せない極秘相談（`local_only`）は外部サービス・AWS・GitHub へ送らず、Windows の **OpenClaw（ローカル）** へ回す。

---

## 2. 他ロールへの役割分担基準
- **コーディング・開発タスク（`coding` ロール / Antigravity）**:
  - 新規の独立 PWA や単発スクリプトなどステートレスな作業は、可能なら CLI 経由で同期実行できる対象。
  - 端末ローカルに開いている進行中プロジェクトの修正依頼は外部から直接同期実行できないため、**アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）** に記録してローカル端末で人間が Antigravity へ渡す。
- **無検閲・極秘処理（`uncensored` / `local_only`）**:
  - `local_only` または軽〜中規模の無検閲相談 → **OpenClaw（ローカル / LM Studio バックエンド）**
  - 非機密（`public` 相当）の大規模推論・創作 → **Featherless AI**

---

## 3. 連携ルートと未確認事項

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> Meta Muse アプリのカスタムコネクター／外部 HTTP 連携において、**カスタムヘッダーの Bearer トークン** と **OAuth2（Cognito）** のどちらが利用できるかは実機仕様が **未確認** です。AWS API Gateway（HTTP API）側では双方に対応できる設計としています。

- **他エージェント → Meta Muse**: 外部から API 起動する手段がないため、**Muse メール経由**（非同期。※`local_only`・認証情報はメールへ記載禁止）。
- **Meta Muse → AWS 個人専用クラウド（構築後）**: `/agent/memories`（`shared` / `secretary` のみ）・`/agent/artifacts` へアクセス。
- **ユーザー自身**: 管理画面 PWA（`/apps/hub/`、2タブ構成）およびアイデアメモ用 PWA（`/apps/ideas/`）から閲覧・記録を行う（Android / PC 向け・**iOS 対象外**）。
