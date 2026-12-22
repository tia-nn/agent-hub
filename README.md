# agent-hub

複数の AI エージェント（**Antigravity** / **Meta Muse** / **OpenClaw（ローカル）** / **Gemini Tasks**）を **4つのロール（`secretary` / `coding` / `uncensored` / `task`）** に分け、**同期ファースト**の連携と **2軸（Artifacts / Memory）** の管理を行う基盤リポジトリです。

共通 MCP サーバーの新設は行わず、**AWS 上の個人専用 REST API（API Gateway + Lambda Python + DynamoDB：構築・デプロイ済み、実運用中）** と各環境で利用可能な既存 CLI（`git`, `gh`, `curl`, `cdk`, OpenClaw CLI 等）・OpenAI 互換 API・既存コネクター/MCP を組み合わせて運用します。

> [!CAUTION]
> **パブリックリポジトリ運用の絶対ルール（保存・公開境界 4 区分）**
> 本リポジトリ（GitHub）は **設計・ルール・テンプレート・IaC/API/PWA コードを管理するパブリックリポジトリ（`public`）** として維持します。
> - **`private_cloud`**（個人の共通メモリ・非公開 Artifacts・無検閲／極秘相談）は GitHub に置かず、**AWS 個人専用クラウド（DynamoDB + 個人認証付き独立 PWA 群）** で管理してください。
> - **`local`**（外部クラウド送信禁止データ）はローカル環境（OpenClaw / LM Studio）のみで扱い、**`credential`**（API キー・パスワード・秘密鍵・VPN 詳細・LAN 内 IP 等）は各常駐環境独自の仕組みで管理して `agent-hub` へ保存・送信しないでください。

---

## 設計ハイライト（詳細は正本ドキュメントを参照）

- **エージェント区分（常駐 / オンデマンド）と 4ロール**:
  - **常駐エージェント（独自 VM あり）**: Meta Muse（`secretary`・スマホ窓口 / クラウド常駐 VM）、OpenClaw ローカル（`secretary` / `uncensored`・ローカル常駐 VM）
  - **オンデマンドエージェント（独自 VM なし）**:
    - Antigravity（`coding`・常駐エージェントの VM 内 CLI やユーザー環境〔IDE〕上で動作し、セッション継続も可能）
    - Gemini Tasks（`task`・他エージェントへ移譲しない自己完結型・Google Workspace 作業・重い調査／データ解析・クレデンシャル不要なコード／パッチ生成。常駐エージェント〔Meta Muse / OpenClaw〕内のブラウザから直接開いて指示・回収、Antigravity IDE からは移譲しない）
  - 秘書・無検閲ロールのペルソナ／システムプロンプトは **各エージェント側（Meta Muse / OpenClaw ローカル）の Identity / Soul** に委譲します。
  - **OpenClaw（ローカル）** は同じ Identity / Soul のまま、外部クラウドへ一切出さない通常モード（**LM Studio**）と大規模推論向けのパワーアップモード（**Featherless AI** バックエンド、クレデンシャル送信禁止・極秘相談等の `private_cloud` は送信可）を使い分けます（Antigravity から Featherless AI を直接呼び出しません）。
- **2軸（Artifacts / Memory）**:
  - **Artifacts**: **1 Artifact = 1 軽量独立 PWA**（`index.html` + `app.js` 分離構成・厳格 CSP 対応、Android/PC 向け・**iOS 対象外**）。管理画面 `/apps/hub/`（3タブ構成）をはじめとする独立 PWA を配信し、`role_scopes` で可視性を制御します。
  - **Memory**: `role_scopes` で可視性を分離し、`POST`/`PUT` 分離・`expected_version` 楽観ロック・履歴退避（`VER#000001`、**TTL 約 3 ヶ月**）・非破壊ロールバックで保護します（個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲）。
  - **アプリ汎用データ API**: ブラウザ向け `/web/apps/{slug}/records` に加え、エージェント向け `/agent/apps/{slug}/records`（`allowed_apps` 制御）を提供します。

設計全体の正本・共通ルール・個別概念ガイド・仕様書は以下のドキュメントを参照してください。
- **共通憲法**: [AGENTS.md](./AGENTS.md)
- **全体設計書（正本）**: [docs/architecture.md](./docs/architecture.md)
- **AWS インフラ構成図・運用ガイド**: [docs/infrastructure.md](./docs/infrastructure.md)
- **REST API 仕様書**: [docs/api-spec.md](./docs/api-spec.md)（実行例・CLI 集: [docs/api-patterns.md](./docs/api-patterns.md)）
- **エージェント間タスク移譲の仕組みと基準**: [docs/agent-delegation.md](./docs/agent-delegation.md)
- **Artifacts の仕組み**: [docs/artifacts.md](./docs/artifacts.md)
- **Memory の仕組み**: [docs/memory.md](./docs/memory.md)
- **共通スキルの管理・同期規約**: [docs/skills.md](./docs/skills.md)

---

## ディレクトリ構成

```text
agent-hub/
├── AGENTS.md                         # 全エージェント共通の憲法（4ロール・データ分類・基本規約）
├── README.md                         # 本ファイル（概要・ディレクトリ・セットアップ案内）
├── .gitignore                        # 秘密鍵・一時環境変数ファイル・.venv/ 等を除外
├── docs/
│   ├── architecture.md               # 全体設計書（正本：データ分類・連携マトリクス・AWS・PWA・セキュリティ）
│   ├── infrastructure.md             # AWS インフラ詳細構成図・セキュリティ設定・デプロイ／トークン運用手順
│   ├── api-spec.md                   # REST API 仕様書（認証・認可・全エンドポイント・エラー・制約）
│   ├── api-patterns.md               # API・CLI 呼び出し・同期コマンドリファレンス（クックブック）
│   ├── agent-delegation.md           # エージェント間タスク移譲の仕組みと基準
│   ├── artifacts.md                  # Artifacts（軽量独立 PWA / doc・汎用データ API）の仕組み
│   ├── memory.md                     # Memory（ロール可視性・楽観ロック・履歴/ロールバック）の仕組み
│   ├── skills.md                     # 共通スキルの管理・同期規約（正本管理・配布・skill.yaml 自動生成）
│   └── implementation-plan.md        # AWS 個人専用クラウド 実装プラン（構築完了記録）
├── .agents/skills/                   # 全エージェント共通スキル
│   ├── agent-hub-artifacts/          # Artifacts（独立 PWA / doc・バンドル API・汎用データ API）スキル
│   │   └── SKILL.md
│   ├── agent-hub-delegation/         # タスク移譲（4ロール判定・連携実行）スキル
│   │   └── SKILL.md
│   └── agent-hub-gemini-tasks/       # Gemini Tasks（常駐 VM ブラウザ直接操作・回収）スキル
│       └── SKILL.md
├── templates/
│   ├── artifact.md                   # Artifact テンプレート（GitHub / DynamoDB 共通スキーマ）
│   └── memory.md                     # Memory テンプレート（DynamoDB 共通スキーマ）
├── scripts/                          # 共通スキル同期・検証スクリプト
│   ├── sync_skills.py                # 正本スキルをランタイム向けディレクトリへ symlink 同期・検証する CLI
│   └── test_sync_skills.py           # sync_skills.py の単体・回帰テスト
├── memory/
│   └── context.md                    # 公開・汎用の基本方針コンテキスト（実データは AWS 管理）
├── artifacts/                        # 公開可能な汎用成果物
├── infra/                            # AWS CDK（TypeScript）によるインフラ定義
├── backend/                          # AWS Lambda（Python）API・Authorizer
└── web/                              # S3 + CloudFront 配信用独立 PWA 群（/apps/hub/ 等）
```

---

## 初回セットアップ手順

### 1. 各エージェント環境へのリポジトリ clone と共通スキルの配置
各エージェント（**Meta Muse** / **OpenClaw ローカル** / **Antigravity**）は、共通スキル経由で本リポジトリの `docs/` を参照して動作します（※**Gemini Tasks** 自体は `git clone`・スキル配置の対象外で、常駐エージェント内のブラウザから直接操作します）。各エージェントの実行環境で以下を行ってください。

1. **リポジトリの clone**: 各環境へ本リポジトリを `git clone` し、clone 先パスを環境変数 `AGENT_HUB_DIR` に設定する。
2. **共通スキルの配置**: 以下のスキルを、各エージェントのスキル配置先へ配置する（シンボリックリンクまたはコピー。配置・同期手順と `scripts/sync_skills.py` の使い方は [docs/skills.md](./docs/skills.md) を参照）。
   - [.agents/skills/agent-hub-artifacts/](./.agents/skills/agent-hub-artifacts/SKILL.md)（Artifacts・独立 PWA・汎用データ API）
   - [.agents/skills/agent-hub-delegation/](./.agents/skills/agent-hub-delegation/SKILL.md)（4ロール間のタスク移譲）
   - [.agents/skills/agent-hub-gemini-tasks/](./.agents/skills/agent-hub-gemini-tasks/SKILL.md)（常駐エージェント〔Meta Muse / OpenClaw ローカル〕用：ブラウザからの Gemini Tasks 直接操作・回収）
3. **`agent-hub` の一員であることの記録**: 各エージェント自身の設定（Identity / Soul やカスタム指示等）に、**`agent-hub` マルチエージェント基盤の一員であること（自身の担当ロール）** を記録する。
4. **環境変数・クレデンシャルの設定**: クレデンシャルは各エージェント環境独自の仕組みで管理し、本リポジトリ内には配置しません。API や CLI 呼び出しに必要な環境変数（`AGENT_HUB_DIR` / `AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN` / `OPENCLAW_LOCAL_CLI` 等）を各環境へ設定します（詳細は [docs/api-patterns.md](./docs/api-patterns.md) 参照）。

### 2. AWS 個人専用クラウドのデプロイ・設定
`infra/`（AWS CDK TypeScript）・`backend/`（Lambda Python）・`web/`（独立 PWA 群・管理画面 `/apps/hub/`）をデプロイし、Cognito 認証付き PWA およびロール・アプリ権限分離されたエージェント用 HTTP API（`AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN`）を有効化します。インフラ構成図とデプロイ・トークン発行手順は [docs/infrastructure.md](./docs/infrastructure.md) を参照してください。

### 3. 各エージェントへの連携手段の準備・確認
エージェント間でタスクを移譲できるよう、以下の接続先・CLI・入出力先を各環境で準備・確認します（実アドレス・実 ID・接続情報・クレデンシャルは各環境独自の仕組みで管理し、本リポジトリには記載しません）。

- **Meta Muse（Muse メールアドレスの確認）**: 他エージェントや人間から非同期で依頼を送るための **Muse メールアドレス** を確認し、依頼元側へ控えておく（外部経路のため認証情報・クレデンシャルの送信は禁止）。
- **Antigravity CLI の準備**: 常駐エージェント（Meta Muse / OpenClaw）の VM 内でオンデマンド同期実行できるよう **Antigravity CLI（`agy`）** を導入・認証しておく（非対話実行・セッション継続や注意点は [docs/agent-delegation.md §6.2](./docs/agent-delegation.md#62-常駐-vm-内で-antigravity-に開発を任せるmeta-muse--openclaw--antigravity) を参照）。
- **OpenClaw CLI の準備**: Windows デスクトップ上で **OpenClaw CLI**（通常：LM Studio / パワーアップ：Featherless AI）を実行可能にし、他環境から同期呼び出しする場合は到達経路を確認して環境変数 `OPENCLAW_LOCAL_CLI` に設定する（具体コマンド・切替仕様・到達経路は実機確認後に確定）。
- **Gemini Tasks 用ブラウザ環境の準備**: 常駐エージェント（**Meta Muse / OpenClaw ローカル**）の VM 内ブラウザで個人 Google アカウントにログインし、Gemini Tasks を直接開ける状態にしておく（Google Workspace 法人アカウントは非対応。ログイン認証情報はブラウザプロファイル側で管理し、プロンプトやリポジトリへ書かない。クレデンシャル・`local`・`uncensored` の入力は禁止、ドライブへ成果物を出す場合は「自分のみ〔非公開〕」固定。手順・テンプレートは [.agents/skills/agent-hub-gemini-tasks/SKILL.md](./.agents/skills/agent-hub-gemini-tasks/SKILL.md) および [docs/agent-delegation.md §6.7](./docs/agent-delegation.md#67-gemini-tasks-へ依頼する常駐エージェント--gemini-tasks) を参照）。
