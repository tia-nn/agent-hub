# マルチエージェント連携基盤 設計書（Architecture）

本ドキュメントは、**Antigravity**・**Meta Muse**・**LM Studio**・**Featherless AI** の4エージェントを安全かつ効率的に連携させるための設計書です。

---

## 1. システム全体アーキテクチャ

本基盤は **「共通 MCP サーバーを新設せず、各環境にある既存 CLI・API・コネクター／MCP を叩き分ける」** 方針で設計されています。
成果物・引き継ぎの唯一の正本（Single Source of Truth）を **GitHub パブリックリポジトリ（`agent-hub`）** に置きつつ、外部送信不可のデータは `.gitignore` された **`local-private/`** に完全隔離する二層構造を採用しています。

```mermaid
flowchart TB
    User["ユーザー（スマホ / Linux / Windows）"]

    subgraph Mobile["モバイル環境"]
        Muse["Meta Muse（個人秘書①・スマホアプリ）"]
    end

    subgraph Linux["Linux ワークスペース"]
        AGY["Antigravity（コーディングエージェント・CLI/Git/Skill）"]
        LocalPriv["ローカル秘匿層 local-private/（Git 追跡外）"]
    end

    subgraph Windows["Windows デスクトップ"]
        LMS["LM Studio（個人秘書②・ローカル無検閲 LLM）"]
    end

    subgraph Cloud["クラウド推論 / リポジトリ"]
        GitHub["GitHub パブリックリポジトリ agent-hub（共有 Artifacts・Handoffs）"]
        Featherless["Featherless AI（無検閲大規模モデル API）"]
    end

    User --> Muse
    User --> AGY
    User --> LMS

    AGY -->|"git / gh CLI で読み書き"| GitHub
    AGY -->|"curl OpenAI 互換 API（LAN または RTX1200 VPN 経由）"| LMS
    AGY -->|"curl OpenAI 互換 API（非機密抜粋のみ）"| Featherless
    AGY <-->|"local_only / private_repo の一時退避"| LocalPriv

    Muse <-->|"GitHub コネクターまたは Issue 経由（実機確認対象）"| GitHub
    LMS <-->|"任意: 既存 MCP Host 経由でローカル / GitHub 参照"| GitHub
    LMS <-->|"ローカル完結データ参照"| LocalPriv
```

---

## 2. 各エージェントの役割と責務境界

| エージェント | 位置づけ | 強み・担当領域 | やらないこと（移譲すべき作業） | 実行環境・接続手段 |
| :--- | :--- | :--- | :--- | :--- |
| **Antigravity** | 開発・自動化・ハブ役 | コーディング、テスト、CLI 実行、環境構築、`git`/`gh` による Artifacts 管理、他 API 呼び出し | 外部サービス（Gmail 等）の日常代行、無検閲・表現制約緩和が必要な創作、スマホからの即時窓口 | Linux 等ワークスペース（`git`, `gh`, `curl`, SKILL） |
| **Meta Muse** | 個人秘書①（日常・外部窓口） | スマホからの自律タスク実行、外部アプリ連携（スケジュール・メール・SNS 等）、情報収集とタスク起票 | ローカルコード編集、認証情報や秘匿情報のパブリックリポジトリ転記、無検閲の大規模推論 | スマホアプリ（コネクター / カスタムコネクター） |
| **LM Studio** | 個人秘書②（ローカル・無検閲） | 外部送信ゼロのプライバシー保護、無検閲対応、個人秘書の機密相談、オフライン・低コスト推論 | リポジトリ全体の大規模コード変更、クラウド並みの超長文・超大規模モデル推論 | Windows デスクトップ（`lms` CLI、OpenAI 互換 API、MCP Host） |
| **Featherless AI** | 無検閲大規模推論エンジン | ローカル GPU で動かない大規模オープンウェイトモデルを使った深い推論・長文分析・高品質な創作 | ファイル操作やコマンド実行、機密情報・個人情報を含む処理（クラウド API のため） | クラウド（`https://api.featherless.ai/v1`） |

---

## 3. タスク移譲基準とルーティングフロー

どのエージェントにタスクを渡すかは、以下の優先順位（ガードレール順）で決定します。

### 判断基準テーブル

| 優先度 | 判断軸 | 条件 | 移譲先 |
| :---: | :--- | :--- | :--- |
| **1** | **機密性・外部送信可否** | 個人情報・認証情報・外部クラウドへ送れない相談（`local_only`） | **LM Studio** |
| **2** | **コード・システム実行** | コード変更、ビルド、テスト、ファイル一括処理、Git/CLI 操作が必要 | **Antigravity** |
| **3** | **無検閲・大規模推論** | 表現制約の緩和が必要で、軽量〜中規模・対話的秘書業務 | **LM Studio** |
| **3'** | **無検閲・大規模推論** | 表現制約の緩和が必要で、大規模モデルの深い推論・創作・長文分析（非機密） | **Featherless AI** |
| **4** | **日常秘書・外部操作** | モバイル起点、予定・メール・外部 Web 操作、最初のトリアージ | **Meta Muse** |

### ルーティング決定木

```mermaid
flowchart TD
    Start["タスク発生"] --> Q1{"個人情報・認証情報・外部送信不可か？"}
    Q1 -->|"はい（local_only）"| LMS1["LM Studio へ移譲（local-private/ 完結）"]
    Q1 -->|"いいえ（送信可・匿名化可）"| Q2{"コード編集・CLI 実行・Git 操作が必要か？"}
    Q2 -->|"はい"| AGY["Antigravity へ移譲"]
    Q2 -->|"いいえ"| Q3{"無検閲・表現制約緩和が必要か？"}
    Q3 -->|"はい"| Q4{"ローカルモデル性能を超える大規模推論・長文か？"}
    Q4 -->|"はい（非機密抜粋のみ）"| Feather["Featherless AI へ移譲"]
    Q4 -->|"いいえ"| LMS2["LM Studio へ移譲"]
    Q3 -->|"いいえ"| Q5{"スマホ窓口・外部アプリ操作・日常秘書か？"}
    Q5 -->|"はい"| Muse["Meta Muse へ移譲"]
    Q5 -->|"いいえ（調査・文章整理）"| Any["現在開いているエージェントで処理し Artifact 化"]
```

---

## 4. エージェント間連携方式（共通 MCP なし・既存手段の叩き分け）

### 4.1 非同期ハンドオフ（Agent ⇔ GitHub ⇔ Agent）
- **基本方式**: `handoffs/inbox/YYYYMMDD_<from>-to-<to>_<slug>.md` にテンプレート（[templates/handoff.md](../templates/handoff.md)）形式で依頼書を作成し、GitHub へプッシュする。受け手は処理後に結果欄を追記し、`handoffs/archive/` へ移動する。
- **Meta Muse 向けのフォールバック（GitHub Issue 併用）**:
  - ※Meta Muse アプリの GitHub コネクターにおいて、特定リポジトリへの直接ファイル作成・コミット権限がどこまで許可されるかは **実機設定時に確認が必要（未確認）** です。
  - 直接ファイルコミットが困難な場合は、Meta Muse から **GitHub Issue（ラベル例：`handoff:to-antigravity`）** を起票し、Antigravity 側が `gh issue list` / `gh issue view` で拾って `handoffs/` または `artifacts/` へ取り込む運用を標準フォールバックとします。

### 4.2 同期推論呼び出し（Antigravity 等 → LM Studio / Featherless AI）
Antigravity（または Windows / Linux のローカルスクリプト）から `curl` を用いて OpenAI 互換 API（`/v1/chat/completions`）を直接呼び出します。具体的なコマンド例は [.agents/skills/multi-agent-hub/references/api-patterns.md](../.agents/skills/multi-agent-hub/references/api-patterns.md) を参照してください。

#### LM Studio 接続構成（Windows デスクトップ ⇔ 他端末）
- **同一 LAN 内**: Windows 上で `lms server start --bind 0.0.0.0` を実行し、LAN 内の他端末（Linux 等）からポート `1234` へ接続します。
- **外部ネットワークから**: **RTX1200 の L2TP/IPsec VPN** で自宅 LAN へ接続したうえで、同様に Windows 端末の API エンドポイントへ到達します。
- **セキュリティ対策**:
  - `--bind 0.0.0.0` で待ち受ける場合、LM Studio 側で必要に応じて認証（Authentication）を有効化し、Windows ファイアウォールで **許可する送信元を LAN サブネットおよび RTX1200 VPN プールのみに制限** してください。
  - 接続先の実際の IP アドレス・VPN 接続情報・認証情報は **絶対にリポジトリへ記載せず**、ローカルの `.env` のみに保持します。

#### Featherless AI 接続構成
- エンドポイント `https://api.featherless.ai/v1` に対し、`FEATHERLESS_API_KEY` を Bearer トークンとして渡します。
- **ステートレス利用の原則**: リポジトリ全体をそのまま送らず、呼び出し元が「非機密に整形・抜粋したプロンプト」のみを送信し、返却結果を `artifacts/` へ保存します。

### 4.3 LM Studio の既存 MCP Host 機能について
LM Studio（v0.3.17 以降）は `mcp.json` を通じて MCP Host として動作できます。既存の GitHub MCP や Filesystem MCP を併用する場合も、以下を徹底してください。
- Filesystem MCP を繋ぐ場合は、参照許可パスを明示的に絞る（無関係なシステム領域を渡さない）。
- GitHub MCP を繋ぐ場合、`local_only` の会話コンテキストを誤ってパブリックリポジトリの Issue/ファイルへ書き込ませないようシステムプロンプトで禁止する。

---

## 5. Artifacts 基盤仕様

### 5.1 二層構造（公開共有層 vs ローカル秘匿層）
- **公開共有層（GitHub 追跡対象）**:
  - `artifacts/`: 設計書、調査レポート、汎用スクリプト案、匿名化済みナレッジ
  - `handoffs/inbox/`, `handoffs/archive/`: エージェント間の非機密タスク引き継ぎ
  - `memory/context.md`: 非機密の共通前提（技術方針、よく使うモデル、公開ルール）
- **ローカル秘匿層（`local-private/`、`.gitignore` 除外）**:
  - `local-private/artifacts/`: 個人情報・内部IP・認証に絡むドキュメントや無検閲個人相談の成果物
  - `local-private/memory/`: 実名・予定・連絡先・健康・家計などを含む個人プロファイル

### 5.2 ファイル命名規則
- **Artifact**: `artifacts/YYYYMMDD_<slug>.md`
  - 例：`artifacts/20261209_rtx1200-vpn-notes.md`（※実設定値・実IPは含めないこと）
- **Handoff**: `handoffs/inbox/YYYYMMDD_<from>-to-<to>_<slug>.md`
  - `<from>`, `<to>` は `antigravity` / `meta-muse` / `lm-studio` / `featherless-ai` / `user` のいずれかを使用
  - 例：`handoffs/inbox/20261209_meta-muse-to-antigravity_cli-wrapper.md`

### 5.3 YAML frontmatter スキーマ

| キー | 必須 | 値の例・制約 |
| :--- | :---: | :--- |
| `id` | 必須 | `art-YYYYMMDD-001` または `ho-YYYYMMDD-001` |
| `type` | 必須 | `artifact` / `handoff` |
| `title` | 必須 | 日本語の簡潔なタイトル |
| `author_agent` | 必須 | `antigravity` / `meta-muse` / `lm-studio` / `featherless-ai` / `user` |
| `target_agent` | handoff 必須 | 移譲先エージェント名（artifact では省略または `all`） |
| `status` | 必須 | Artifact: `draft` / `active` / `archived`<br>Handoff: `pending` / `in_progress` / `done` |
| `sensitivity` | 必須 | `public` / `private_repo` / `local_only` |
| `tags` | 任意 | YAML 配列（例：`[architecture, api]`） |
| `created_at` | 必須 | ISO 8601 形式（例：`2026-12-09T15:30:00+09:00`） |
| `updated_at` | 必須 | ISO 8601 形式 |

### 5.4 ライフサイクル
- **Artifact**: `draft`（作成中・下書き） → `active`（合意済み・参照対象） → `archived`（陳腐化・統合済み）
- **Handoff**: `pending`（`inbox/` で待機中） → `in_progress`（作業中） → `done`（結果追記後、`handoffs/archive/` へ移動）

---

## 6. セキュリティ・運用ルールとプライベート移行基準

### 6.1 コミット前チェックリスト
パブリックリポジトリへ `git commit` / `git push` する前に、Antigravity（およびユーザー）は必ず以下を確認します。
1. `git status` で `.env` や `local-private/` がステージされていないこと。
2. `git diff --cached` に以下が含まれていないこと：
   - 実名・メールアドレス・電話番号・住所・家族/知人情報
   - API キー、トークン、パスワード、L2TP 事前共有鍵（PSK）
   - 自宅 LAN のプライベート IP、グローバル IP、DDNS ホスト名、VPN の詳細経路
3. `sensitivity` が `public` 以外（`private_repo` または `local_only`）のファイルが追跡対象に含まれていないこと。

### 6.2 パブリック → プライベートリポジトリへの移行トリガー
以下に該当する情報をエージェント間の共通 `memory/` や `artifacts/`・`handoffs/` で継続的に共有したくなった時点で、GitHub リポジトリ設定を **Private** へ変更してください。
- 実名入りの予定表・タスク・メール要約を GitHub 経由でやり取りする運用を始めるとき
- 自宅ネットワーク構成や端末固有のホスト名・IP を含む運用手順書を保存したくなったとき
- 家計・医療・契約・仕事上の非公開情報を共通記憶に載せたいとき

> [!NOTE]
> リポジトリを Private に切り替えた後も、**「GitHub（クラウド）へ置く `private_repo`」** と **「一切外部クラウドへ出さない `local_only`（LM Studio + `local-private/` 専用）」** の境界は維持することを推奨します。
