# agent-hub

複数の AI エージェント（**Antigravity** / **Meta Muse** / **OpenClaw（ローカル）**）を **3つのロール（`secretary` / `coding` / `uncensored`）** に分け、**同期ファースト**の連携と **2軸（Artifacts / Memory）** の管理を行う基盤リポジトリです。

共通 MCP サーバーの新設は行わず、**AWS 上の個人専用 REST API（API Gateway + Lambda Python + DynamoDB：構築予定）** と各環境で利用可能な既存 CLI（`git`, `gh`, `curl`, `cdk`, OpenClaw CLI 等）・OpenAI 互換 API・既存コネクター/MCP を組み合わせて運用します。

> [!CAUTION]
> **パブリックリポジトリ運用の絶対ルール（3層分離）**
> 本リポジトリ（GitHub）は **設計・ルール・テンプレート・IaC/API/PWA コードを管理するパブリックリポジトリ** として維持します。
> - **個人情報・個人の共通メモリ・非公開 Artifacts・無検閲／極秘相談（クレデンシャル除く：`private_cloud`）** は GitHub に置かず、**AWS 個人専用クラウド（DynamoDB + 個人認証付き独立 PWA 群：構築予定）** で管理してください（構築前は `local-private/` へ一時退避）。
> - **クレデンシャル・接続秘匿情報（API キー・パスワード・秘密鍵・VPN 設定詳細・LAN 内 IP 等：`local_only`）** は、必ず `.gitignore` 除外の **`.env` / `local-private/`** のみに保存し、外部へ送信しないでください。

---

## 設計ハイライト（詳細は正本ドキュメントを参照）

- **3エージェント・3ロールとバックエンド境界**:
  - `secretary`（Meta Muse / OpenClaw ローカル）、`coding`（Antigravity）、`uncensored`（OpenClaw ローカル）
  - 秘書・無検閲ロールのペルソナ／システムプロンプトは **OpenClaw 側の Identity / Soul** に委譲します。
  - **OpenClaw（ローカル）** は同じ Identity / Soul のまま、通常モード（**LM Studio**）と大規模推論向けのパワーアップモード（**Featherless AI** バックエンド、クレデンシャル〔`local_only`〕送信禁止・極秘相談等の `private_cloud` は送信可）を使い分けます（Antigravity から Featherless AI を直接呼び出しません）。
- **2軸（Artifacts / Memory）**:
  - **Artifacts**: **1 Artifact = 1 軽量独立 PWA**（`index.html` + `app.js` 分離構成・厳格 CSP 対応、Android/PC 向け・**iOS 対象外**）。管理画面 `/apps/hub/`（2タブ構成）やアイデアメモ `/apps/ideas/` も独立 PWA として配信し、`role_scopes` で可視性を制御します。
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
├── AGENTS.md                         # 全エージェント共通の憲法（3ロール・機密3層・基本規約）
├── README.md                         # 本ファイル（概要・ディレクトリ・セットアップ案内）
├── .gitignore                        # local-private/ や .env、.venv/ 等を除外
├── .env.example                      # 環境変数テンプレート（実値・実IP・実トークンは記載禁止）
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
│   └── memory.md                     # Memory テンプレート（local-private/・DynamoDB 共通スキーマ）
├── memory/
│   └── context.md                    # 公開・汎用の基本方針コンテキスト（実データは AWS 管理）
├── artifacts/                        # 公開可能な汎用成果物
├── infra/                            # （構築予定）AWS CDK（TypeScript）によるインフラ定義
├── backend/                          # （構築予定）AWS Lambda（Python）API・Authorizer
└── web/                              # （構築予定）S3 + CloudFront 配信用独立 PWA 群（/apps/hub/ 等）
```

---

## 初回セットアップ手順

### 1. 環境変数ファイルの作成
`.env.example` をコピーして `.env` を作成し、各自の環境に合わせた値を設定してください（`.env` は `.gitignore` により Git 管理から除外されます）。

```bash
cp .env.example .env
```

### 2. ローカル秘匿領域の準備
クレデンシャル・認証メモ（`local_only`）および AWS 構築前の一時退避データを扱う場合は、`local-private/` ディレクトリを作成して利用します（Git 追跡対象外）。

```bash
mkdir -p local-private/artifacts local-private/memory
```

### 3. 各エージェントの連携ルール確認
各エージェントの環境に合わせて、以下のガイドを適用してください。

- **Antigravity**: [agents/antigravity.md](./agents/antigravity.md) および SKILL [.agents/skills/multi-agent-hub/SKILL.md](./.agents/skills/multi-agent-hub/SKILL.md)
- **Meta Muse（スマホアプリ）**: [agents/meta-muse.md](./agents/meta-muse.md)
- **OpenClaw（ローカル / Windows デスクトップ）**: [agents/openclaw-local.md](./agents/openclaw-local.md)（LM Studio 通常モード / Featherless AI パワーアップモード含む）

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
`infra/`（AWS CDK TypeScript）・`backend/`（Lambda Python）・`web/`（独立 PWA 群・管理画面 `/apps/hub/`）を順次実装・デプロイし、Cognito 認証付き PWA およびロール・アプリ権限分離されたエージェント用 HTTP API（`.env` の `AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN`）を有効化します。設計詳細は [docs/architecture.md](./docs/architecture.md) を参照してください。
