# agent-hub

複数の AI エージェント（**Antigravity** / **Meta Muse** / **OpenClaw（ローカル）** / **Featherless AI**）を **3つのロール（`secretary` / `coding` / `uncensored`）** に分け、**同期ファースト**の連携と **2軸（Artifacts / Memory）** の管理を行う基盤リポジトリです。

共通 MCP サーバーの新設は行わず、**AWS 上の個人専用 REST API（API Gateway + Lambda Python + DynamoDB：構築予定）** と各環境で利用可能な既存 CLI（`git`, `gh`, `curl`, `cdk`, OpenClaw CLI 等）・OpenAI 互換 API・既存コネクター/MCP を組み合わせて運用します。

> [!CAUTION]
> **パブリックリポジトリ運用の絶対ルール（3層分離）**
> 本リポジトリ（GitHub）は **設計・ルール・テンプレート・IaC/API/PWA コードを管理するパブリックリポジトリ** として維持します。
> - **個人情報・個人の共通メモリ・非公開 Artifacts（`private_cloud`）** は GitHub に置かず、**AWS 個人専用クラウド（DynamoDB + 個人認証付き独立 PWA 群：構築予定）** で管理してください（構築前は `local-private/` へ一時退避）。
> - **認証情報・API キー・VPN 設定詳細・LAN 内 IP・外部クラウドにも上げない無検閲相談（`local_only`）** は、必ず `.gitignore` 除外の **`local-private/`** 配下のみに保存してください。

---

## 3つのロールと 2軸・連携マップ概要

- **3ロール**: `secretary`（Meta Muse / OpenClaw ローカル）、`coding`（Antigravity）、`uncensored`（OpenClaw ローカル / Featherless AI）
  - ※秘書ロールのシステムプロンプト／ペルソナは **OpenClaw 側の Identity / Soul** に委譲します。
- **Artifacts（1 Artifact = 1 独立 PWA）**: 1つずつ独立インストールできる HTML ペライチ PWA（`/apps/<app-slug>/`）として配信。`agent-hub` 管理画面（Artifacts 一覧 / Memory 管理・履歴ロールバックの **2タブ構成**）自体も 1 つの Artifact PWA（`/apps/hub/`）として提供し、外出先メモやローカル改修依頼にはアイデアメモ用 PWA（例：`/apps/ideas/`）などを併用します（Android / PC 向け・**iOS 端末はサポート対象外**）。
- **Memory**: `role_scopes`（`shared` / `secretary` / `coding` / `uncensored`）で可視性を分離し、承認なし自動保存＋更新履歴スナップショットで保護。なお、コーディングの個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲します。

### エージェント連携マップ（同期ファースト）

| 宛先（ロール） | 連携方式 | 備考・制約 |
| :--- | :--- | :--- |
| **OpenClaw（ローカル）**（`secretary`② / `uncensored`） | **同期 CLI**（LM Studio バックエンド・直叩きなし） | `local_only` の唯一の推論先（※具体 CLI コマンド・到達経路は未確認） |
| **Featherless AI**（`uncensored` 大規模） | **同期 API**（クラウド OpenAI 互換 API） | ステートレス。`public` 相当の抜粋のみ送信 |
| **Antigravity**（`coding`・ステートレス作業） | **同期 CLI**（到達可能時 ※実機未確認） | 新規 PWA 実装・単発スクリプト・調査等の自己完結タスク |
| **Antigravity**（`coding`・ローカル依存作業） | **非同期（アイデアメモ用 Artifact PWA）** | 開いているローカルプロジェクトの修正は同期不可のため、メモを残して人間がローカル実行 |
| **Meta Muse**（`secretary`①） | **非同期（Muse メール経由）** | 外部 API 起動手段がないためメール窓口を使用（`local_only` 送信禁止） |

---

## ディレクトリ構成

```text
agent-hub/
├── AGENTS.md                         # 全エージェント共通の憲法（3ロール・連携マップ・機密ルール）
├── README.md                         # 本ファイル（セットアップ・運用ガイド）
├── .gitignore                        # local-private/ や .env 等を除外
├── .env.example                      # 環境変数テンプレート（実値・実IP・実トークンは記載禁止）
├── docs/
│   └── architecture.md               # 全体設計書（AWS 基盤・認証・独立 PWA・2軸詳細・セキュリティ）
├── agents/
│   ├── antigravity.md                # Antigravity（coding）用運用ガイド
│   ├── meta-muse.md                  # Meta Muse（secretary）用連携ガイド（Identity/Soul 委譲）
│   ├── openclaw-local.md             # OpenClaw ローカル（secretary / uncensored）用連携ガイド
│   └── featherless-ai.md             # Featherless AI（uncensored）用プロンプトテンプレート・規約
├── .agents/skills/multi-agent-hub/   # Antigravity 用 SKILL
│   ├── SKILL.md
│   └── references/
│       └── api-patterns.md
├── templates/
│   └── artifact.md                   # Artifact テンプレート（GitHub / DynamoDB 共通スキーマ）
├── memory/
│   └── context.md                    # 公開・汎用の基本方針コンテキスト（実データは AWS 管理）
├── artifacts/                        # 公開可能な汎用成果物
├── infra/                            # （構築予定）AWS CDK（Python）によるインフラ定義
├── backend/                          # （構築予定）AWS Lambda（Python）API・Authorizer
└── web/                              # （構築予定）S3 + CloudFront 配信用独立 PWA 群（/apps/hub/ 含む・Android/PC 向け・iOS 対象外）
```

---

## 初回セットアップ手順

### 1. 環境変数ファイルの作成
`.env.example` をコピーして `.env` を作成し、各自の環境に合わせた値を設定してください（`.env` は `.gitignore` により Git 管理から除外されます）。

```bash
cp .env.example .env
```

### 2. ローカル秘匿領域の準備
外部送信不可の個人秘書データ・認証関連メモ・無検閲相談ログ（および AWS 構築前の一時退避データ）を扱う場合は、`local-private/` ディレクトリを作成して利用します（Git 追跡対象外）。

```bash
mkdir -p local-private/artifacts local-private/memory
```

### 3. 各エージェントの連携ルール確認
各エージェントの環境に合わせて、以下のガイドの接続経路・機密境界を適用してください（秘書ロールのペルソナ／システムプロンプトは OpenClaw 側の Identity / Soul に委譲します）。

- **Antigravity**: [agents/antigravity.md](./agents/antigravity.md) および SKILL [.agents/skills/multi-agent-hub/SKILL.md](./.agents/skills/multi-agent-hub/SKILL.md)
- **Meta Muse（スマホアプリ）**: [agents/meta-muse.md](./agents/meta-muse.md)
- **OpenClaw（ローカル / Windows デスクトップ）**: [agents/openclaw-local.md](./agents/openclaw-local.md)
- **Featherless AI**: [agents/featherless-ai.md](./agents/featherless-ai.md)

### 4. Antigravity で他ワークスペースからも SKILL を使う場合（任意）
本リポジトリをワークスペースとして開いている間は `.agents/skills/multi-agent-hub/` が自動認識されます。
他のワークスペース作業時にもこの SKILL を利用したい場合は、グローバル設定ディレクトリへ配置してください。

```bash
mkdir -p ~/.gemini/config/skills
# シンボリックリンクで共有する場合（<path-to-agent-hub> はローカルの実パスに置換）
ln -s <path-to-agent-hub>/.agents/skills/multi-agent-hub ~/.gemini/config/skills/multi-agent-hub
# またはコピーする場合
# cp -r .agents/skills/multi-agent-hub ~/.gemini/config/skills/
```

### 5. AWS 個人専用クラウドの構築（予定）
`infra/`（AWS CDK Python）・`backend/`（Lambda Python）・`web/`（独立 PWA 群・管理画面 `/apps/hub/`）を順次実装・デプロイし、Cognito 認証付き PWA およびロール権限分離されたエージェント用 HTTP API（`.env` の `AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN`）を有効化します。設計詳細は [docs/architecture.md](./docs/architecture.md) を参照してください。

---

## データ保存先の使い分け（GitHub Public / AWS 個人クラウド / `local-private/`）

| 機密レベル | 内容の例 | 保存先 |
| :--- | :--- | :--- |
| **`public`** | 設計書、汎用テンプレート、CDK/Lambda/PWA コード、匿名化済み技術メモ | **GitHub パブリックリポジトリ**（または AWS DynamoDB） |
| **`private_cloud`** | 個人のロール別共通メモリ、独立 PWA Artifacts / アイデアメモ / アプリデータ | **AWS 個人専用クラウド（DynamoDB + 認証付き独立 PWA 群）**<br>※AWS 構築前は `local-private/` に退避 |
| **`local_only`** | API キー、秘密鍵、VPN/LAN 実 IP、クラウドへも出したくない無検閲機密相談 | **`local-private/` のみ**（OpenClaw ローカル完結・外部送信厳禁） |
