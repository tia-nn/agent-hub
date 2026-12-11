# agent-hub

複数の AI エージェント（**Antigravity** / **Meta Muse** / **OpenClaw（ローカル）**）を **3つのロール（`secretary` / `coding` / `uncensored`）** に分け、**同期ファースト**の連携と **2軸（Artifacts / Memory）** の管理を行う基盤リポジトリです。

共通 MCP サーバーの新設は行わず、**AWS 上の個人専用 REST API（API Gateway + Lambda Python + DynamoDB：構築予定）** と各環境で利用可能な既存 CLI（`git`, `gh`, `curl`, `cdk`, OpenClaw CLI 等）・OpenAI 互換 API・既存コネクター/MCP を組み合わせて運用します。

> [!CAUTION]
> **パブリックリポジトリ運用の絶対ルール（2層分離とクレデンシャル非管理）**
> 本リポジトリ（GitHub）は **設計・ルール・テンプレート・IaC/API/PWA コードを管理するパブリックリポジトリ（`public`）** として維持します。
> - **個人情報・個人の共通メモリ・非公開 Artifacts・無検閲／極秘相談（クレデンシャル除く：`private_cloud`）** は GitHub に置かず、**AWS 個人専用クラウド（DynamoDB + 個人認証付き独立 PWA 群）** で管理してください。
> - **クレデンシャル・接続秘匿情報（API キー・パスワード・秘密鍵・VPN 設定詳細・LAN 内 IP 等）** は各エージェント環境独自の仕組みで管理し、`agent-hub`（GitHub / AWS / エージェント間通信）には保存・送信しないでください。

---

## 設計ハイライト（詳細は正本ドキュメントを参照）

- **エージェント区分（常駐 / ステートレス）と 3ロール**:
  - **常駐エージェント**: Meta Muse（`secretary`・スマホ窓口 / クラウド常駐 VM）、OpenClaw ローカル（`secretary` / `uncensored`・ローカル常駐 VM）
  - **ステートレスエージェント**: Antigravity（`coding`・常駐エージェントの VM 内で同期 CLI 実行。※ローカルの Antigravity IDE からも秘書エージェントへ依頼可能）
  - 秘書・無検閲ロールのペルソナ／システムプロンプトは **各エージェント側（Meta Muse / OpenClaw ローカル）の Identity / Soul** に委譲します。
  - **OpenClaw（ローカル）** は同じ Identity / Soul のまま、外部クラウドへ一切出さない通常モード（**LM Studio**）と大規模推論向けのパワーアップモード（**Featherless AI** バックエンド、クレデンシャル送信禁止・極秘相談等の `private_cloud` は送信可）を使い分けます（Antigravity から Featherless AI を直接呼び出しません）。
- **2軸（Artifacts / Memory）**:
  - **Artifacts**: **1 Artifact = 1 軽量独立 PWA**（`index.html` + `app.js` 分離構成・厳格 CSP 対応、Android/PC 向け・**iOS 対象外**）。管理画面 `/apps/hub/`（2タブ構成）をはじめとする独立 PWA を配信し、`role_scopes` で可視性を制御します。
  - **Memory**: `role_scopes` で可視性を分離し、`POST`/`PUT` 分離・`expected_version` 楽観ロック・履歴退避（`VER#000001`、**TTL 約 3 ヶ月**）・非破壊ロールバックで保護します（個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲）。
  - **アプリ汎用データ API**: ブラウザ向け `/web/apps/{slug}/records` に加え、エージェント向け `/agent/apps/{slug}/records`（`allowed_apps` 制御）を提供します。

設計全体の正本・共通ルール・個別概念ガイドは以下のドキュメントを参照してください。
- **共通憲法**: [AGENTS.md](./AGENTS.md)
- **全体設計書（正本）**: [docs/architecture.md](./docs/architecture.md)
- **エージェント間タスク移譲の仕組みと基準**: [docs/agent-delegation.md](./docs/agent-delegation.md)
- **Artifacts の仕組み**: [docs/artifacts.md](./docs/artifacts.md)
- **Memory の仕組み**: [docs/memory.md](./docs/memory.md)

---

## ディレクトリ構成

```text
agent-hub/
├── AGENTS.md                         # 全エージェント共通の憲法（3ロール・機密2層・基本規約）
├── README.md                         # 本ファイル（概要・ディレクトリ・セットアップ案内）
├── .gitignore                        # 秘密鍵・一時環境変数ファイル・.venv/ 等を除外
├── docs/
│   ├── architecture.md               # 全体設計書（正本：連携マトリクス・AWS・PWA・セキュリティ）
│   ├── agent-delegation.md           # エージェント間タスク移譲の仕組みと基準
│   ├── artifacts.md                  # Artifacts（軽量独立 PWA / doc・汎用データ API）の仕組み
│   ├── memory.md                     # Memory（ロール可視性・楽観ロック・履歴/ロールバック）の仕組み
│   └── implementation-plan.md        # AWS 個人専用クラウド 実装プラン
├── agents/
│   ├── antigravity.md                # Antigravity（coding）用運用ガイド
│   ├── meta-muse.md                  # Meta Muse（secretary）用連携ガイド（Identity/Soul 委譲）
│   └── openclaw-local.md             # OpenClaw ローカル（通常：LM Studio / パワーアップ：Featherless AI）用ガイド
├── .agents/skills/multi-agent-hub/   # Antigravity 用 SKILL
│   ├── SKILL.md
│   └── references/
│       └── api-patterns.md
├── templates/
│   ├── artifact.md                   # Artifact テンプレート（GitHub / DynamoDB 共通スキーマ）
│   └── memory.md                     # Memory テンプレート（DynamoDB 共通スキーマ）
├── memory/
│   └── context.md                    # 公開・汎用の基本方針コンテキスト（実データは AWS 管理）
├── artifacts/                        # 公開可能な汎用成果物
├── infra/                            # AWS CDK（TypeScript）によるインフラ定義
├── backend/                          # AWS Lambda（Python）API・Authorizer
└── web/                              # S3 + CloudFront 配信用独立 PWA 群（/apps/hub/ 等）
```

---

## 初回セットアップ手順

### 1. 各エージェントの連携ルール確認とクレデンシャル管理
クレデンシャルは各エージェント環境独自の仕組みで管理し、本リポジトリ内には配置しません。各環境に合わせて以下のガイドを適用してください。

- **Antigravity**: [agents/antigravity.md](./agents/antigravity.md) および SKILL [.agents/skills/multi-agent-hub/SKILL.md](./.agents/skills/multi-agent-hub/SKILL.md)
- **Meta Muse（スマホアプリ）**: [agents/meta-muse.md](./agents/meta-muse.md)
- **OpenClaw（ローカル / Windows デスクトップ）**: [agents/openclaw-local.md](./agents/openclaw-local.md)（LM Studio 通常モード / Featherless AI パワーアップモード含む）

CLI から AWS API や他ツールを呼び出す際は、実行環境の環境変数（`AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN` / `OPENCLAW_LOCAL_CLI` / `AGENT_HUB_REPO` 等）を設定して利用します（詳細は [.agents/skills/multi-agent-hub/references/api-patterns.md](./.agents/skills/multi-agent-hub/references/api-patterns.md) 参照）。

### 2. Antigravity で他ワークスペースからも SKILL を使う場合（任意）
本リポジトリをワークスペースとして開いている間は `.agents/skills/multi-agent-hub/` が自動認識されます。
他のワークスペース作業時にもこの SKILL を利用したい場合は、グローバル設定ディレクトリへ配置してください。

```bash
mkdir -p ~/.gemini/config/skills
# シンボリックリンクで共有する場合（<path-to-agent-hub> はローカルの実パスに置換）
ln -s <path-to-agent-hub>/.agents/skills/multi-agent-hub ~/.gemini/config/skills/multi-agent-hub
# またはコピーする場合
# cp -r .agents/skills/multi-agent-hub ~/.gemini/config/skills/
```

### 3. AWS 個人専用クラウドのデプロイ・設定
`infra/`（AWS CDK TypeScript）・`backend/`（Lambda Python）・`web/`（独立 PWA 群・管理画面 `/apps/hub/`）をデプロイし、Cognito 認証付き PWA およびロール・アプリ権限分離されたエージェント用 HTTP API（`AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN`）を有効化します。設計詳細は [docs/architecture.md](./docs/architecture.md) を参照してください。
