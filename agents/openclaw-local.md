# OpenClaw（ローカル）連携ガイド（通常：LM Studio / パワーアップ：Featherless AI）

OpenClaw（ローカル）は Windows デスクトップ上で動作し、**`secretary`（個人秘書②）** および **`uncensored`（無検閲ロールの統合窓口・`local_only` 処理）** の 2 ロールを担当します。全体憲法は [AGENTS.md](../AGENTS.md)、設計詳細は [docs/architecture.md](../docs/architecture.md) を参照してください。

> [!NOTE]
> **システムプロンプト（ペルソナ）の委譲と 2 つの推論バックエンド**
> - 秘書ロールおよび無検閲ロールのアイデンティティ・振る舞い（システムプロンプト）は **OpenClaw 側の Identity / Soul** に委譲しており、`agent-hub` 側では別人格のシステムプロンプトを定義しません。
> - 推論バックエンドとして以下の 2 モードを使い分けます（いずれも **OpenClaw CLI / OpenClaw 経由** で利用し、LM Studio API への直叩きはまず行いません）：
>   1. **通常モード（LM Studio バックエンド）**: ローカル LLM によるオフライン／プライバシー完全保護・`local_only` 対応。
>   2. **パワーアップモード（Featherless AI バックエンド）**: 同じ Identity / Soul を持ったまま、ローカル GPU で動かない大規模モデル・長文処理・高品質な創作を行うクラウド推論モード（`public` 相当の非機密のみ）。

---

## 1. 担当ロールとメモリ・Artifact 境界
- **担当ロール**: `secretary`（個人秘書②） / `uncensored`（無検閲統合窓口）
- **識別子（`author_agent`）**: `openclaw-local`
- **参照・更新可能な共通データ（AWS API 連携時）**:
  - `role_scopes` が `shared` / `secretary` / `uncensored` の Memory / Artifact（`private_cloud` 範囲のみ）。
  - `allowed_apps` の範囲（例：`["ideas"]`）で `/agent/apps/{slug}/records` へ記録・参照可能。
- **`local_only` セッションの絶対原則**:
  - 認証情報・秘密鍵・自宅ネットワーク詳細・外部クラウドへ出さない無検閲相談（`local_only`）を扱う際は、AWS クラウドや GitHub・パワーアップモード（Featherless AI）・外部サービスへ一切送信せず、`local-private/` 内で完結させます。

---

## 2. 同期呼び出し方式（OpenClaw CLI）

Antigravity 等の他端末（Linux 等）から呼び出す場合は、**OpenClaw CLI による同期呼び出し** を使用します。

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> - OpenClaw CLI の具体的な実行コマンド名・サブコマンド・引数仕様、および OpenClaw 側で **Identity / Soul を維持したまま LM Studio ↔ Featherless AI バックエンドを切り替える設定・CLI フラグ** は **実機未確認** です。
> - Linux 等ワークスペースから Windows デスクトップ上の OpenClaw CLI を実行するための到達経路（自宅 VPN 経由の SSH 実行やラッパースクリプト等）も **実機未確認** です。
> - 確認後、接続用コマンド／ラッパー指定をローカルの `.env`（`OPENCLAW_LOCAL_CLI` 等）に設定し、実 IP や接続認証情報は Git 管理外に保ってください。

---

## 3. パワーアップモード（Featherless AI バックエンド）の運用・機密ガードレール

ローカル LLM（LM Studio）の文脈長や推論能力を超える長文分析・複雑な思考実験・高品質な創作を行う場合、OpenClaw（ローカル）を **パワーアップモード（Featherless AI バックエンド：`https://api.featherless.ai/v1`）** で動作させます（Antigravity 等から Featherless AI を直接呼び出すことはしません）。

### 必ず守るべき 4 つのガードレール
1. **送信可能範囲は `public` 相当のみ**:
   - 外部クラウド API であるため、**`local_only` および `private_cloud` に該当する個人情報・共通メモリ・認証情報・自宅ネットワーク情報は絶対に送信しない**。
   - AWS `agent-hub` API のトークンは渡さず、`public` 相当に匿名化・抜粋した内容のみを入力とする。
2. **セッション分離（途中切替の禁止）**:
   - `local_only` や `private_cloud` を扱った通常セッション（LM Studio）の**途中からバックエンドを Featherless AI へ切り替えない**（過去の会話履歴ごと外部クラウドへ送信されるのを防ぐため）。
   - パワーアップモードは必ず **新規セッション** として起動する。
3. **Identity / Soul の衛生管理**:
   - 通常モードとパワーアップモードで同じ Identity / Soul を共有するため、**Identity / Soul ファイルには性格・口調・振る舞い（非機密）のみを記述**し、実名・住所・連絡先・認証情報・個人データ本体は絶対に直書きせず `local-private/` や AWS DynamoDB へ分離する。
4. **出力の保存先（`author_agent: openclaw-local`）**:
   - 個人専用の再利用成果物・無検閲メモリ（`private_cloud`）として保存する場合は、OpenClaw（ローカル）自身の `uncensored` 権限トークンを用いて AWS 個人専用クラウド（`/agent/artifacts` または `role_scopes: ["uncensored"]` の `/agent/memories`）へ保存する（構築前は `local-private/artifacts/` へ退避）。
   - 公開可能な汎用ナレッジ（`public`）なら [templates/artifact.md](../templates/artifact.md) に沿って `artifacts/YYYYMMDD_<slug>.md` または DynamoDB へ保存する。

---

## 4. 他ロールへの振り分けルール

- **コーディング・技術タスク（`coding` ロール / Antigravity）**:
  - 新規 Artifact PWA や単発スクリプト等のステートレス開発は Antigravity へ同期 CLI 依頼（※到達経路未確認）。
  - 端末ローカルに開いている進行中プロジェクトの改修は、`/agent/apps/ideas/records`（またはブラウザ `/apps/ideas/`）へ記録し、ローカル端末で人間／Antigravity が確認して実行する。
- **日常窓口・外部サービス操作（`secretary` ロール① / Meta Muse）**:
  - 外部サービス連携やスケジュール等の実操作を依頼する場合は **Muse メール経由** で送る（`local_only`・認証情報は送信禁止）。

---

## 5. 既存 MCP Host / ローカルファイル連携時の隔離ポイント
- **ローカルファイル参照**: 許可ディレクトリを `local-private/` 等必要な範囲に限定する。
- **GitHub 連携**: パブリックリポジトリ運用中は、`local_only` および `private_cloud` の会話から直接 GitHub へ書き込みを行わない。
- **AWS API 連携（構築後・非 `local_only` 時）**: `private_cloud` 相当の無検閲設定や秘書メモを扱う場合のみ、専用スコープの Bearer トークンで AWS DynamoDB を読み書きする（Memory 更新は `POST`/`PUT` 分離・`expected_version` 指定）。
