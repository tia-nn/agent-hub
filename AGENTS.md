# AGENTS.md — マルチエージェント共通憲法

本リポジトリに関わるすべての AI エージェントは、作業開始前に本ファイルを遵守してください。

## 1. 基本ルール
- **言語**: 思考メモ・成果物・コミットメッセージ・エージェント間の申し送りは原則 **日本語** で記述する（コード識別子・標準技術用語は英語可）。
- **推測で断定しない**: 未確認の環境仕様・実機の権限・未実行の結果を事実として記載しない。未確認事項は「未確認」と明記する。
- **既存手段＋軽量クラウド API の活用**: 共通 MCP サーバーの新設は前提とせず、AWS 上の軽量 REST API（API Gateway + Lambda + DynamoDB：構築予定）と既存の CLI・OpenAI 互換 API・既存 MCP / コネクターを組み合わせて運用する。

## 2. 機密レベル定義とパブリックリポジトリ保護ガードレール

| レベル | 扱い | 保存先 | 渡してよいエージェント |
| :--- | :--- | :--- | :--- |
| **`public`** | 公開可能・一般技術情報・匿名化済み知識 | GitHub パブリックリポジトリ（設計・ルール・コード・テンプレート）または AWS DynamoDB | 全エージェント |
| **`private_cloud`** | 個人専用の共通メモリ・進行中プロジェクト・非公開 Artifacts / Handoffs | **AWS 個人専用クラウド**（認証付き DynamoDB + 独立 PWA 群。構築前の移行期は `local-private/` へ一時退避） | 認証済みエージェント（ロール権限に応じた範囲のみ）<br>※Featherless AI には送信禁止 |
| **`local_only`** | **外部クラウド送信厳禁**（API キー・認証情報・VPN 詳細・実 LAN IP・クラウドにも上げたくない無検閲機密相談） | `local-private/`（`.gitignore` 除外）のみ | **LM Studio のみ** |

> [!WARNING]
> **書き込み前の必須確認**
> 本リポジトリは設計・ルール・コード管理用のパブリックリポジトリとして維持するため、個人情報・認証情報・VPN 設定詳細・LAN 内 IP・`private_cloud` / `local_only` データを Git 追跡対象へ書き込んではならない。
> 個人データや共通メモリは **AWS 個人専用クラウド**（構築前は `local-private/` へ一時退避）、外部クラウド送信不可の機密は **`local-private/`** へ隔離すること。

## 3. 4エージェントと3ロールの役割早見表

エージェントは **`secretary`（秘書）**・**`coding`（コーディング・技術タスク）**・**`uncensored`（無検閲）** の3つのロールに分かれ、ロール単位でメモリの可視性を分離します。

| エージェント | 担当ロール | 主担当・ポジション | 実行環境 |
| :--- | :--- | :--- | :--- |
| **Meta Muse** | `secretary` | 個人秘書①・スマホ窓口・日常管理・外部サービス操作 | スマホアプリ |
| **LM Studio** | `secretary` / `uncensored` | 個人秘書②・ローカル無検閲相談・`local_only` 処理 | Windows デスクトップ |
| **Antigravity** | `coding` | コーディング・AWS 基盤（CDK/Python）開発・独立 PWA 開発・API 経由の Artifacts/Memory 管理ハブ | Linux 等ワークスペース |
| **Featherless AI** | `uncensored` | 無検閲大規模モデルによる深い推論・長文処理・創作 | クラウド OpenAI 互換 API |

## 4. タスク移譲の優先順位（ルーティング基準）

1. **機密性・外部送信可否（最優先）**
   - 個人情報・認証情報・外部クラウドへ出せない相談（`local_only`） → **LM Studio に固定**
   - 個人専用の共通メモリ・非公開プロジェクト相談（`private_cloud`） → **AWS クラウド正本**で管理（ロール権限分離・Featherless AI には送信禁止）
2. **コード実行・開発・ファイル/CLI 操作の要否**
   - コード生成/編集・CDK/Python 実装・独立 PWA 開発・スクリプト実行・テスト・Git 操作 → **Antigravity（`coding`）**
3. **無検閲・表現制約の緩和要否**
   - 軽〜中規模の壁打ち・下書き・個人秘書業務 → **LM Studio（`uncensored` / `secretary`）**
   - ローカルモデルの性能を超える長文・複雑な推論・高品質な創作 → **Featherless AI（`uncensored`）**（`public` 相当の非機密抜粋のみ送信）
4. **日常の窓口・外部サービス操作・モバイル起点のタスク**
   - スケジュール・メール・SNS 等と連携した自律タスクや最初の相談窓口 → **Meta Muse（`secretary`）**

## 5. Artifacts / Memory / Handoffs 共通規約

- **正本（Single Source of Truth）**: 運用データ（`artifact` / `memory` / `handoff`）の実データ正本は **AWS DynamoDB（Markdown 本文 + メタデータ属性、構築予定）** とし、`templates/` はフォーマット定義として使用する。
- **Artifacts（1 Artifact = 1 独立 PWA）**:
  - Artifact は原則 **1つずつ独立インストールできる HTML ペライチ PWA（`/apps/<app-slug>/`、Android/PC 向け・iOS 対象外）** として提供し、`agent-hub` 管理画面（3タブ構成）自体も 1 つの Artifact PWA（`/apps/hub/`）とする（Markdown 成果物も併用可）。
- **Memory（ロール別可視性・ネイティブ委譲・履歴保護）**:
  - `role_scopes`（`shared` / `secretary` / `coding` / `uncensored`）で可視性を分離し、許可外ロールのメモリは API 層で遮断する。
  - **プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` の `coding` メモリにはプロジェクト横断の最小限の方針のみを置く。
  - 運用時は **承認なし自動保存 ＋ 履歴スナップショット自動退避（`version` 楽観ロック・ロール制限）** により事後ロールバック可能とする。
- **Handoffs（ロールまたぎ＋人間起点起票）**:
  - ロールをまたぐ依頼および管理画面 PWA（`/apps/hub/`）からの人間起点起票に使用する。
  - 宛先は `target_role`（必須：`secretary` / `coding` / `uncensored` / `user`）＋ `target_agent`（任意）で指定し、限定メモリを丸ごと見せず依頼に必要な要約のみ本文へ記載する。
  - プル型キュー（初期通知なし）とし、ステータスは `pending` / `in_progress` / `done` / `blocked` / `cancelled` を用いる。
- **必須メタデータ（YAML frontmatter / DynamoDB 属性共通）**:
  - `id`, `type` (`artifact` / `memory` / `handoff`), `title`, `author_agent`, `status`, `sensitivity` (`public` / `private_cloud` / `local_only`), `role_scopes` (`memory` 時), `target_role` (`handoff` 時), `target_agent` (`handoff` 任意), `related_ids`, `version` (`memory` 時), `tags`, `created_at`, `updated_at`
- **転記禁止**: `local_only` の内容を GitHub や AWS クラウドへ転記しない。また `private_cloud` の内容を GitHub パブリックリポジトリや Featherless AI へ転記・送信しない。
