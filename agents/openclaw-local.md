# OpenClaw（ローカル / LM Studio バックエンド）連携ガイド

OpenClaw（ローカル）は Windows デスクトップ上で動作し、**`secretary`（個人秘書②）** および **`uncensored`（無検閲ロールの統合窓口・`local_only` 処理）** の 2 ロールを担当します。全体憲法は [AGENTS.md](../AGENTS.md)、設計詳細は [docs/architecture.md](../docs/architecture.md) を参照してください。

> [!NOTE]
> **システムプロンプト（ペルソナ）の委譲と接続方針**
> - 秘書ロールのアイデンティティや振る舞い（システムプロンプト）は **OpenClaw 側の Identity / Soul** に委譲しており、`agent-hub` 側では定義しません。
> - 推論バックエンドには LM Studio 等のローカル LLM を利用しますが、まずは **LM Studio API への直接呼び出し（直叩き）は行わず、すべて OpenClaw CLI 経由で呼び出す** 方針とします。
> - **Featherless AI への唯一の呼び出し元**: 無検閲大規模モデル（Featherless AI）は OpenClaw（ローカル）のみから同期 API で呼び出し、Antigravity 等からは直接呼び出しません。

---

## 1. 担当ロールとメモリ・Artifact 境界
- **担当ロール**: `secretary`（個人秘書②） / `uncensored`（無検閲統合窓口）
- **識別子（`author_agent`）**: `openclaw-local`
- **参照・更新可能な共通データ（AWS API 連携時）**:
  - `role_scopes` が `shared` / `secretary` / `uncensored` の Memory / Artifact（`private_cloud` 範囲のみ）。
  - `allowed_apps` の範囲（例：`["ideas"]`）で `/agent/apps/{slug}/records` へ記録・参照可能。
- **`local_only` セッションの絶対原則**:
  - 認証情報・秘密鍵・自宅ネットワーク詳細・外部クラウドへ出さない無検閲相談（`local_only`）を扱う際は、AWS クラウドや GitHub・Featherless AI・外部サービスへ一切送信せず、`local-private/` 内で完結させます。

---

## 2. 同期呼び出し方式（OpenClaw CLI）

Antigravity 等の他端末（Linux 等）から呼び出す場合は、**OpenClaw CLI による同期呼び出し** を使用します。

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> - OpenClaw CLI の具体的な実行コマンド名・サブコマンド・引数仕様は **実機未確認** です。
> - Linux 等ワークスペースから Windows デスクトップ上の OpenClaw CLI を実行するための到達経路（自宅 VPN 経由の SSH 実行やラッパースクリプト等）も **実機未確認** です。
> - 確認後、接続用コマンド／ラッパー指定をローカルの `.env`（`OPENCLAW_LOCAL_CLI` 等）に設定し、実 IP や接続認証情報は Git 管理外に保ってください。

---

## 3. 他ロール・Featherless AI への振り分けルール

- **大規模な非機密無検閲推論（Featherless AI・OpenClaw ローカル専用）**:
  - ローカル LLM の文脈長や推論能力を超える長文・複雑な創作で、かつ **`public` 相当に匿名化・非機密化できる場合のみ** OpenClaw（ローカル）から Featherless AI の同期 API（[agents/featherless-ai.md](./featherless-ai.md)）を呼び出す。
  - 取得した応答を個人向けに再利用する場合は、OpenClaw（ローカル）自身の権限で `role_scopes: ["uncensored"]` の Artifact または Memory として AWS DynamoDB へ保存できる（構築前は `local-private/`）。
- **コーディング・技術タスク（`coding` ロール / Antigravity）**:
  - 新規 Artifact PWA や単発スクリプト等のステートレス開発は Antigravity へ同期 CLI 依頼（※到達経路未確認）。
  - 端末ローカルに開いている進行中プロジェクトの改修は、`/agent/apps/ideas/records`（またはブラウザ `/apps/ideas/`）へ記録し、ローカル端末で人間／Antigravity が確認して実行する。
- **日常窓口・外部サービス操作（`secretary` ロール① / Meta Muse）**:
  - 外部サービス連携やスケジュール等の実操作を依頼する場合は **Muse メール経由** で送る（`local_only`・認証情報は送信禁止）。

---

## 4. 既存 MCP Host / ローカルファイル連携時の隔離ポイント
- **ローカルファイル参照**: 許可ディレクトリを `local-private/` 等必要な範囲に限定する。
- **GitHub 連携**: パブリックリポジトリ運用中は、`local_only` および `private_cloud` の会話から直接 GitHub へ書き込みを行わない。
- **AWS API 連携（構築後・非 `local_only` 時）**: `private_cloud` 相当の無検閲設定や秘書メモを扱う場合のみ、専用スコープの Bearer トークンで AWS DynamoDB を読み書きする（Memory 更新は `POST`/`PUT` 分離・`expected_version` 指定）。
