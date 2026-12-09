# OpenClaw（ローカル / LM Studio バックエンド）連携ガイド

OpenClaw（ローカル）は Windows デスクトップ上で動作し、**`secretary`（個人秘書②）** および **`uncensored`（完全ローカル完結の無検閲推論・`local_only` 処理）** の 2 ロールを担当します。

> [!NOTE]
> **システムプロンプト（ペルソナ）の委譲と接続方針**
> - 秘書ロールのアイデンティティや振る舞い（システムプロンプト）は **OpenClaw 側の Identity / Soul** に委譲しており、`agent-hub` 側では定義しません。
> - 推論バックエンドには LM Studio 等のローカル LLM を利用しますが、まずは **LM Studio API への直接呼び出し（直叩き）は行わず、すべて OpenClaw CLI 経由で呼び出す** 方針とします。

---

## 1. 担当ロールとメモリ境界
- **担当ロール**: `secretary`（個人秘書②） / `uncensored`（ローカル無検閲）
- **識別子（`author_agent`）**: `openclaw-local`
- **参照・更新可能な共通メモリ（AWS API 連携時）**: `shared` / `secretary` / `uncensored`（`private_cloud` 範囲のみ）
- **`local_only` セッションの絶対原則**:
  - 認証情報・秘密鍵・自宅ネットワーク詳細・外部クラウドへ出さない無検閲相談（`local_only`）を扱う際は、AWS クラウドや GitHub・外部サービスへ一切送信せず、`local-private/` 内で完結させます。

---

## 2. 同期呼び出し方式（OpenClaw CLI）

Antigravity 等の他端末（Linux 等）から呼び出す場合は、**OpenClaw CLI による同期呼び出し** を使用します。

> [!IMPORTANT]
> **実機確認が必要な事項（未確認）**
> - OpenClaw CLI の具体的な実行コマンド名・サブコマンド・引数仕様は **実機未確認** です。
> - Linux 等ワークスペースから Windows デスクトップ上の OpenClaw CLI を実行するための到達経路（RTX1200 L2TP/IPsec VPN 経由の SSH 実行やラッパースクリプト等）も **実機未確認** です。
> - 確認後、接続用コマンド／ラッパー指定をローカルの `.env`（`OPENCLAW_LOCAL_CLI` 等）に設定し、実 IP や接続認証情報は Git 管理外に保ってください。

---

## 3. 他ロールへの振り分け・連携ルール

- **コーディング・技術タスク（`coding` ロール / Antigravity）**:
  - 新規 Artifact PWA や単発スクリプト等のステートレス開発は Antigravity へ同期 CLI 依頼。
  - 端末ローカルに開いている進行中プロジェクトの改修は、アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）等へ記録し、ローカル端末で人間が Antigravity へ指示する。
- **大規模な非機密無検閲推論（`uncensored` ロール / Featherless AI）**:
  - ローカル LLM の文脈長や推論能力を超える長文・複雑な創作で、かつ **`public` 相当に匿名化・非機密化できる場合のみ** Featherless AI へ回す。
- **日常窓口・外部サービス操作（`secretary` ロール① / Meta Muse）**:
  - 外部サービス連携やスケジュール等の実操作を依頼する場合は **Muse メール経由** で送る（`local_only`・認証情報は送信禁止）。

---

## 4. 既存 MCP Host / ローカルファイル連携時の隔離ポイント
- **ローカルファイル参照**: 許可ディレクトリを `local-private/` または必要な範囲のみに限定する。
- **GitHub 連携**: パブリックリポジトリ運用中は、`local_only` および `private_cloud` の会話から直接 GitHub へ書き込みを行わない。
- **AWS API 連携（構築後・非 `local_only` 時）**: `private_cloud` 相当の無検閲設定や秘書メモを扱う場合のみ、専用スコープの Bearer トークンで AWS DynamoDB を読み書きする。
