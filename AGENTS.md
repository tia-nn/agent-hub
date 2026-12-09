# AGENTS.md — マルチエージェント共通憲法

本リポジトリに関わるすべての AI エージェントは、作業開始前に本ファイルを遵守してください。

## 1. 基本ルール
- **言語**: 思考メモ・成果物・コミットメッセージ・エージェント間の申し送りは原則 **日本語** で記述する（コード識別子・標準技術用語は英語可）。
- **推測で断定しない**: 未確認の環境仕様・実機の権限・未実行の結果を事実として記載しない。未確認事項は「未確認」と明記する。
- **既存手段の活用**: 共通 MCP サーバーの新設は前提とせず、各環境に用意された CLI・OpenAI 互換 API・既存 MCP / コネクターを利用する。

## 2. 機密レベル定義とパブリックリポジトリ保護ガードレール

| レベル | 扱い | 保存先 | 渡してよいエージェント |
| :--- | :--- | :--- | :--- |
| **`public`** | 公開可能・一般技術情報・匿名化済み知識 | GitHub 共有領域（`artifacts/`, `handoffs/`, `memory/`） | 全エージェント |
| **`private_repo`** | プライベートリポジトリ移行後のみ保存可（※現時点は退避） | 現時点は `local-private/` に退避 | Antigravity（ローカル作業時）・LM Studio |
| **`local_only`** | **外部送信厳禁**（個人情報・認証情報・無検閲機密相談） | `local-private/`（`.gitignore` 除外）のみ | **LM Studio のみ** |

> [!WARNING]
> **書き込み前の必須確認**
> 本リポジトリがパブリック運用である間、個人情報・認証情報・VPN 設定詳細・LAN 内プライベート IP・`private_repo` 以上の情報を Git 追跡対象へ書き込んではならない。
> それらを記録する必要が生じた場合は、書き込む前に必ずユーザーへ **「GitHub リポジトリを Private に切り替えるか、`local-private/` へ隔離するか」** を確認すること。

## 3. 4エージェントの役割早見表

| エージェント | 主担当・ポジション | 実行環境 |
| :--- | :--- | :--- |
| **LM Studio** | 個人秘書②・ローカル無検閲相談・`local_only` 処理 | Windows デスクトップ |
| **Antigravity** | コーディング・自動化・環境構築・Git/Artifacts 管理ハブ | Linux 等ワークスペース |
| **Featherless AI** | 無検閲大規模モデルによる深い推論・長文処理・創作 | クラウド OpenAI 互換 API |
| **Meta Muse** | 個人秘書①・スマホ窓口・日常管理・外部サービス操作 | スマホアプリ |

## 4. タスク移譲の優先順位（ルーティング基準）

1. **機密性・外部送信可否（最優先）**
   - 個人情報・認証情報・外部クラウドへ出せない相談 → **LM Studio に固定**
2. **コード実行・開発・ファイル/CLI 操作の要否**
   - コード生成/編集・スクリプト実行・テスト・Git 操作 → **Antigravity**
3. **無検閲・表現制約の緩和要否**
   - 軽〜中規模の壁打ち・下書き・個人秘書業務 → **LM Studio**
   - ローカルモデルの性能を超える長文・複雑な推論・高品質な創作 → **Featherless AI**（非機密抜粋のみ送信）
4. **日常の窓口・外部サービス操作・モバイル起点のタスク**
   - スケジュール・メール・SNS 等と連携した自律タスクや最初の相談窓口 → **Meta Muse**

## 5. Artifacts / Handoffs 共通規約
- テンプレートは [templates/artifact.md](./templates/artifact.md) および [templates/handoff.md](./templates/handoff.md) を使用する。
- **ファイル命名規則**:
  - Artifact: `artifacts/YYYYMMDD_<slug>.md`
  - Handoff: `handoffs/inbox/YYYYMMDD_<from>-to-<to>_<slug>.md`（完了後は `handoffs/archive/` へ移動）
- **必須 YAML frontmatter**:
  - `id`, `type` (`artifact` / `handoff`), `title`, `author_agent`, `target_agent` (handoff 時), `status`, `sensitivity` (`public` / `private_repo` / `local_only`), `tags`, `created_at`, `updated_at`
- **削除禁止**: `local_only` の内容を公開用ディレクトリに転記しない。
