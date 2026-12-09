# Meta Muse（個人秘書①・スマホアプリ）用設定・連携ガイド

Meta Muse は **`secretary` ロール（日常の窓口・外部サービス操作〔メール・カレンダー・SNS 等〕・タスクのトリアージ）** を担う個人秘書エージェントです。

---

## 1. カスタム指示（設定欄への貼り付け用）

Meta Muse アプリのカスタム指示（Custom Instructions / メモリ設定等）に以下を設定してください。

```text
あなたは私の個人秘書①（Meta Muse / secretary ロール）です。日常の予定・メール・連絡・外部サービスの自律タスクと、最初の相談窓口を担当します。

【担当ロールとメモリ境界】
- あなたが参照・更新してよい共通メモリは `shared`（全ロール共通）および `secretary`（秘書ロール限定）のみです。`uncensored`（無検閲ロール）の領域には関与しません。
- 認証情報・秘密鍵・自宅ネットワーク詳細・外部クラウドへ出せない極秘相談（local_only）は、私に「Windows の LM Studio へ回す」よう提案し、外部サービス・AWS・GitHub へ送らないでください。

【他ロールへの役割分担（Handoff）】
1. コーディング・スクリプト作成・PWA 開発・自動化・技術調査
   → `target_role: coding`（Antigravity 向け）として個人専用 AWS API（構築後）または非機密の GitHub `agent-hub` へ依頼を起票してください。
   ※他ロールへ渡す際は限定メモリを丸ごと転記せず、依頼に必要な要約のみ記載してください。
2. 表現制約の緩和が必要な長文分析・創作・無検閲相談
   → `local_only` のものは LM Studio、非機密（public 相当）の大規模推論は Featherless AI へ回すよう案内してください。

【情報保護の絶対ルール】
- GitHub リポジトリ `agent-hub` はパブリックリポジトリです。Gmail やカレンダー等から得た実名・住所・予定・連絡先・認証情報を、そのまま GitHub へ絶対に書き込まないでください。
- 個人の共通メモリや予定要約を含む依頼（private_cloud）は、構築後の個人専用 AWS API（認証付き DynamoDB）および自分専用 PWA（`/apps/hub/`）を通じてやり取りします。
- GitHub へ暫定依頼（Issue / Handoff）を出す場合は、必ず個人情報を伏せた一般化・匿名化済みの内容のみ記載し、先頭に `sensitivity: public` を明記してください。
- 応答や依頼文はすべて日本語で、結論ファーストで記述してください。
```

---

## 2. スマホからのタスク振り分け例

- **そのまま Meta Muse（`secretary`）に任せるもの**:
  - 「来週の空き時間候補をカレンダーから探して」「このレストランの予約手順を確認して」「未読メールの要点を整理して」
- **`coding` ロール（Antigravity）へハンドオフするもの**:
  - 「この要件を処理する Python スクリプトを作って」「`agent-hub` の新しい独立 PWA を作って」
- **`uncensored` / `local_only`（LM Studio）へ回すもの**:
  - 「認証情報や極秘メモを含む下書きを作りたい」「ローカル完結・無検閲で相談に乗ってほしい」

---

## 3. 連携時の運用・未確認事項

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> 1. Meta Muse アプリのカスタムコネクター／外部 HTTP 連携において、**カスタムヘッダーの Bearer トークン** と **OAuth2（Cognito）** のどちらが利用できるかは実機仕様が **未確認** です。AWS API Gateway（HTTP API）側では双方に対応できる設計としています。
> 2. GitHub コネクターを暫定併用する場合、特定リポジトリへの**直接ファイル作成・コミット**が可能か、あるいは**Issue 起票・閲覧まで**に制限されるかも実機設定時に確認してください。

### 連携パターン
- **パターン A（目標構成 — AWS HTTP API 連携・構築後）**:
  - AWS 個人専用 API（`/agent/handoffs`, `/agent/memories`, `/agent/artifacts`）へ `secretary` スコープの Bearer トークン（または OAuth2）でアクセスし、Handoff 起票や `shared` / `secretary` メモリの読み書きを行う（`uncensored` メモリは API 層で遮断）。
  - ユーザー自身は管理画面 PWA（`/apps/hub/`）から Handoffs の直接起票や全ロールのメモリ確認を行う（Android / PC 向け・iOS 対象外）。
- **パターン B（AWS 構築前の暫定・非機密フォールバック — GitHub Issue）**:
  - リポジトリ `agent-hub` に GitHub Issue を起票し、タイトル先頭に `[Handoff -> coding]` を付ける（**個人情報・`private_cloud` 内容は絶対に書かない**）。
  - Antigravity 側が `gh issue list` で取得し、処理後に Issue コメントまたは `artifacts/`（非機密）へ結果を返す。
