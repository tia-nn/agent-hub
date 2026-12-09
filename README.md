# agent-hub

複数の AI エージェント（**Antigravity** / **Meta Muse** / **LM Studio** / **Featherless AI**）で役割分担・タスク移譲・Artifacts 共有を行うための連携基盤リポジトリです。

共通 MCP サーバーの新規開発は行わず、各環境で利用可能な既存 CLI（`git`, `gh`, `curl`, `lms` 等）・OpenAI 互換 API・既存コネクター/MCP を叩き分けて運用します。

> [!CAUTION]
> **パブリックリポジトリ運用の絶対ルール**
> 本リポジトリは初期状態で GitHub パブリックリポジトリとして運用する前提です。
> **個人情報・認証情報・VPN 設定詳細・LAN 内プライベート IP** を追跡対象ファイルに絶対に記載しないでください。
> 機密性の高いデータや `local_only` の相談内容は、必ず `.gitignore` で除外されている `local-private/` 配下のみに保存してください。

---

## ディレクトリ構成

```text
agent-hub/
├── AGENTS.md                         # 全エージェント共通の憲法（役割・移譲優先度・機密ルール）
├── README.md                         # 本ファイル（セットアップ・運用ガイド）
├── .gitignore                        # local-private/ や .env 等を除外
├── .env.example                      # 環境変数テンプレート（実値・実IPは記載禁止）
├── docs/
│   └── architecture.md               # 全体設計書（連携方式・Artifacts 仕様・セキュリティ）
├── agents/
│   ├── antigravity.md                # Antigravity 用運用ガイド
│   ├── meta-muse.md                  # Meta Muse 用カスタム指示・連携ガイド
│   ├── lm-studio.md                  # LM Studio 用システムプロンプト・Windows 公開手順
│   └── featherless-ai.md             # Featherless AI 用プロンプトテンプレート・呼び出し規約
├── .agents/skills/multi-agent-hub/   # Antigravity 用 SKILL
│   ├── SKILL.md
│   └── references/
│       └── api-patterns.md
├── templates/
│   ├── artifact.md                   # 永続成果物（Artifact）テンプレート
│   └── handoff.md                    # エージェント間依頼（Handoff）テンプレート
├── memory/
│   └── context.md                    # 非機密の共通コンテキスト
├── handoffs/
│   ├── inbox/                        # 未処理・対応中の依頼
│   └── archive/                      # 完了済み依頼
└── artifacts/                        # 再利用可能な永続成果物
```

---

## 初回セットアップ手順

### 1. 環境変数ファイルの作成
`.env.example` をコピーして `.env` を作成し、各自の環境に合わせた値を設定してください（`.env` は `.gitignore` により Git 管理から除外されます）。

```bash
cp .env.example .env
```

### 2. ローカル秘匿領域の準備
外部送信不可の個人秘書データや無検閲の相談ログを扱う場合は、`local-private/` ディレクトリを作成して利用します（Git 追跡対象外）。

```bash
mkdir -p local-private/artifacts local-private/memory
```

### 3. GitHub パブリックリポジトリの作成と初回プッシュ
リポジトリ内で初回コミットを作成したうえで、GitHub へプッシュします。

#### 案 A: GitHub CLI (`gh`) を使う場合
```bash
git add .
git commit -m "初期構成: マルチエージェント連携基盤を作成"
gh repo create agent-hub --public --source=. --remote=origin --push
```

#### 案 B: GitHub Web UI で空リポジトリを作成済みの場合
```bash
git add .
git commit -m "初期構成: マルチエージェント連携基盤を作成"
git remote add origin https://github.com/<github-owner>/agent-hub.git
git push -u origin main
```

### 4. 各エージェントへの設定導入
各エージェントの環境に合わせて、以下のドキュメント内の設定・プロンプトを適用してください。

- **Antigravity**: [agents/antigravity.md](./agents/antigravity.md) および SKILL [.agents/skills/multi-agent-hub/SKILL.md](./.agents/skills/multi-agent-hub/SKILL.md)
- **Meta Muse（スマホアプリ）**: [agents/meta-muse.md](./agents/meta-muse.md)
- **LM Studio（Windows デスクトップ）**: [agents/lm-studio.md](./agents/lm-studio.md)
- **Featherless AI**: [agents/featherless-ai.md](./agents/featherless-ai.md)

### 5. Antigravity で他ワークスペースからも SKILL を使う場合（任意）
本リポジトリをワークスペースとして開いている間は `.agents/skills/multi-agent-hub/` が自動認識されます。
他のワークスペース作業時にもこの SKILL を利用したい場合は、グローバル設定ディレクトリへ配置してください。

```bash
mkdir -p ~/.gemini/config/skills
# シンボリックリンクで共有する場合
ln -s /home/tia__nn/.gemini/antigravity/scratch/agent-hub/.agents/skills/multi-agent-hub ~/.gemini/config/skills/multi-agent-hub
# またはコピーする場合
# cp -r .agents/skills/multi-agent-hub ~/.gemini/config/skills/
```

---

## パブリック運用からプライベートリポジトリへ切り替えるタイミング

以下のいずれかに該当する情報を `memory/`・`artifacts/`・`handoffs/` に保存したくなった時点で、GitHub リポジトリ設定から **Private** へ切り替えてください（詳細基準は [docs/architecture.md](./docs/architecture.md) を参照）。

- 実名・住所・電話番号・メールアドレス・家族や知人の個人情報
- 実スケジュール、移動予定、業務案件・顧客名などの固有情報
- 家計・資産・医療・健康に関する具体的な記録
- プライベートなプロジェクトの非公開仕様や業務ノウハウ
