# マルチエージェント連携基盤 設計書（Architecture）

本ドキュメントは、**Antigravity**・**Meta Muse**・**OpenClaw（ローカル）**・**Gemini Tasks** の4エージェント（OpenClaw ローカルは通常：**LM Studio** / パワーアップ：**Featherless AI** の2バックエンド構成）を **4つのロール（`secretary` / `coding` / `uncensored` / `task`）** と **2つの軸（Artifacts / Memory）** に沿って、**同期ファースト**で安全かつ効率的に連携させるための正本設計書です。

> [!TIP]
> **トピック別の詳細ガイド・仕様書**
> 本設計書から主要概念・詳細仕様を切り出して整理したドキュメントも参照できます。
> - **エージェント間タスク移譲の仕組みと基準**: [docs/agent-delegation.md](./agent-delegation.md)
> - **Artifacts の仕組み**: [docs/artifacts.md](./artifacts.md)
> - **Memory の仕組み**: [docs/memory.md](./memory.md)
> - **AWS インフラ構成図・運用ガイド**: [docs/infrastructure.md](./infrastructure.md)
> - **REST API 仕様書**: [docs/api-spec.md](./api-spec.md)（呼び出し例は [docs/api-patterns.md](./api-patterns.md)）

---

## 1. システム全体アーキテクチャ

本基盤は **「共通 MCP サーバーを新設せず、AWS 上の軽量 REST API と各環境にある既存 CLI・API・コネクター／MCP を組み合わせる」** 方針で設計されています。

- **4つのエージェントロール**:
  - `secretary`（秘書）: Meta Muse（スマホ窓口・日常管理）、OpenClaw ローカル（個人秘書②）
  - `coding`（コーディング・技術タスク）: Antigravity
  - `uncensored`（無検閲）: OpenClaw ローカル（通常モード：**LM Studio** 等ローカル LLM バックエンド / パワーアップモード：**Featherless AI** クラウド大規模バックエンド）
  - `task`（タスク実行者）: Gemini Tasks（他エージェントへ移譲しない自己完結型・Google Workspace〔Drive / Docs / Sheets〕作業・Deep Research 的な調査／資料整理・データ解析・クレデンシャル不要な範囲のコード／パッチ生成。常駐エージェント〔Meta Muse / OpenClaw〕内のブラウザから直接指示・回収）
  - ※秘書・無検閲ロールのシステムプロンプト／ペルソナは **各エージェント側（Meta Muse / OpenClaw ローカル）の Identity / Soul** に委譲し、`agent-hub` 側では定義しません。通常モードのローカル LLM への **LM Studio API 直叩きはまずは行わず、すべて OpenClaw CLI 経由** で呼び出します。
  - ※**Featherless AI は独立エージェントではなく OpenClaw（ローカル）のパワーアップ用バックエンド（同一 Identity / Soul）** として位置づけ、Antigravity（`coding`）からは直接呼び出しません（`uncensored` ロールの窓口を OpenClaw に一本化）。
- **2つの軸（同期ファースト前提のシンプル構成）**:
  - **Artifacts**: **1 Artifact = 1 軽量独立 PWA**（`index.html` + `app.js` 分離構成。`agent-hub` 管理画面自体も 1 つの Artifact PWA `/apps/hub/`〔Artifacts / Memory / 権限の **3タブ構成**〕として提供）＋ 必要に応じて Markdown 成果物
  - **Memory**: ロール可視性（`shared` / `secretary` / `uncensored`。※`coding` は `shared` 扱い、現行 `task` は AWS 非接続のため対象外）で分離された共通メモリ（※個別プロジェクトの記憶は Antigravity ネイティブ機能へ委譲）

### 1.1 データ分類モデル（保存・公開境界 4区分 × ロール可視性 3区分）

すべてのデータ（Memory / Artifact / タスク移譲のプロンプト・添付資料・会話コンテキスト / アプリデータ）は、以下の **2 軸** で分類・保護します。

#### 軸①：保存・公開境界（どこに置いてよいか）
| 区分 | 対象データ | 保存先・許容経路 | AWS API `sensitivity` |
| :--- | :--- | :--- | :---: |
| **`public`** | 設計書・ルール・テンプレート・汎用コード・匿名化済み知識 | GitHub パブリックリポジトリ（`agent-hub`）または AWS DynamoDB | 受理可 |
| **`private_cloud`** | 個人専用の共通メモリ・進行中プロジェクト・非公開 Artifacts・無検閲／極秘相談（`local` / `credential` 除く） | **AWS 個人専用クラウド**（DynamoDB + 個人認証付き独立 PWA 群）。OpenClaw パワーアップモード（Featherless AI）送信可。GitHub 公開禁止 | 受理可 |
| **`local`** | 外部クラウド（AWS・Featherless AI・Google・Muse メール等）へ一切出したくないデータ・完全ローカル推論用 | **ローカル環境のみ**（OpenClaw ローカル / LM Studio 等）。GitHub・AWS・外部クラウド送信禁止 | 拒否（保存禁止） |
| **`credential`** | API キー・パスワード・秘密鍵・AWS トークン・VPN 詳細・実 LAN IP・機器型番等 | **各常駐環境のネイティブ機構で個別管理（`agent-hub` 非管理）**。GitHub・AWS・外部送信・エージェント間受け渡し禁止（オンデマンド実行時の自 VM 内参照のみ可） | 拒否（保存禁止） |

#### 軸②：ロール可視性（`role_scopes`：どのロールに見せて・渡してよいか）
| 可視性区分 | 参照・受け渡しを許可するロール | 扱う内容の例・運用方針 |
| :--- | :--- | :--- |
| **`shared`** | 全ロール共通（`coding` は隠すべきデータがないため **`shared` 扱い** とする） | 回答スタイル、言語方針、横断技術方針、タスク移譲用に抽象化した要件 |
| **`secretary`** | `secretary`（Meta Muse / OpenClaw ローカル）※`task`（Gemini Tasks）へはタスクに必要な範囲のみ可 | 日常の予定傾向、生活習慣、人間関係メモ、外部サービス連携の前提 |
| **`uncensored`** | `uncensored`（OpenClaw ローカル〔LM Studio / Featherless AI〕）のみ。**他ロール・他エージェントへの持ち出し・移譲は一切禁止** | 創作の世界観・キャラ設定、表現制約緩和が要る思考実験、極秘相談の文脈 |

- **タスク移譲への適用（越境ルール）**: 異なるロールへタスクを移譲する際は、移譲先ロールに許可されないスコープのデータは原則渡さず、必要な要件だけを抽象化（`shared` 相当）して渡します。`task`（Gemini Tasks）へは `uncensored`（および `local` / `credential`）を厳格に禁止し、`shared`・`secretary` のうちタスクに必要な範囲のみ渡してよいものとします。

```mermaid
flowchart TB
    User["ユーザー（Android / PC ブラウザ・各独立 PWA）"]

    subgraph Mobile["モバイル・クラウド常駐環境（Meta Muse）"]
        Muse["Meta Muse（常駐 / secretary・クラウド側常駐 VM 保有）"]
        MuseAGY["Antigravity CLI（オンデマンド / Meta Muse VM 内で同期実行・セッション継続可）"]
        MuseMail["Muse メール（Meta Muse への非同期依頼窓口）"]
    end

    subgraph LocalIDE["ローカル開発環境（発信元）"]
        AGY["Antigravity IDE（ローカル作業から秘書エージェントへ依頼可）"]
    end

    subgraph Windows["Windows デスクトップ常駐環境（OpenClaw）"]
        OCLocal["OpenClaw ローカル（常駐 / secretary・uncensored・LM Studio / Featherless AI）"]
        OCAGY["Antigravity CLI（オンデマンド / OpenClaw VM 内で同期実行・セッション継続可）"]
    end

    subgraph GitHubRepo["GitHub パブリックリポジトリ agent-hub（public）"]
        Repo["設計・憲法・SKILL・テンプレート・IaC/API/PWA コード（実データなし）"]
    end

    subgraph AWS["AWS 個人専用クラウド（private_cloud）"]
        CF["CloudFront + S3（OAC・厳格CSP・/apps/hub/ 3タブ管理PWA 等）"]
        Cognito["Cognito User Pool（セルフサインアップ無効・MFA・/auth/callback 共通）"]
        APIGW["API Gateway HTTP API（Cognito JWT / ロール・アプリ別 Bearer 認証）"]
        Lambda["Lambda Python（CRUD API / Authorizer〔allowed_roles, allowed_apps, deployable_apps〕）"]
        DDB["DynamoDB agent-hub-items（Artifacts・Memory履歴・PWAデータ正本）"]
    end

    subgraph ExternalAI["外部推論 API（OpenClaw パワーアップバックエンド）"]
        Featherless["Featherless AI（OpenClaw パワーアップ用バックエンド API）"]
    end

    subgraph GoogleTask["外部 Web タスク実行環境（Gemini Tasks / 個人 Google アカウント）"]
        GeminiTasks["Gemini Tasks（オンデマンド・ブラウザ / task・常駐 VM ブラウザから直接指示・回収）"]
        GDrive["Google ドライブ（任意・長文やファイル成果物出力時のみ・非公開固定）"]
    end

    User -->|"各独立 PWA 取得・閲覧"| CF
    User -->|"PKCE ログイン"| Cognito
    User -->|"JWT 付き API 呼出"| APIGW
    User --> Muse
    User -->|"ローカル開発・秘書依頼"| AGY
    User --> OCLocal

    CF -.->|"HTML/JS/CSS（実データなし）"| User
    APIGW --> Lambda
    Lambda --> DDB

    Muse -->|"自 VM 内で同期 CLI 実行"| MuseAGY
    OCLocal -->|"自 VM 内で同期 CLI 実行"| OCAGY

    AGY -->|"git / gh CLI（コード・設計のみ）※Meta Muse VM 内では gh 認証不可のため公式 GitHub コネクター経由"| Repo
    AGY -->|"HTTPS + Bearer（shared / allowed_apps / deployable_apps）"| APIGW
    AGY -->|"同期 CLI 呼出（LM Studio 直叩きなし・経路未確認）"| OCLocal
    AGY -->|"Muse メール経由で非同期依頼（認証情報禁止）"| MuseMail
    MuseMail --> Muse

    OCLocal -->|"パワーアップモード（クレデンシャル送信禁止）"| Featherless
    OCLocal <-->|"HTTPS + Bearer（secretary / uncensored / shared / allowed_apps）"| APIGW
    OCAGY -->|"HTTPS + Bearer（shared / allowed_apps / deployable_apps）"| APIGW

    Muse <-->|"AWS HTTP API（Bearer トークン・実機確認済み）"| APIGW
    MuseAGY -->|"HTTPS + Bearer（shared / allowed_apps / deployable_apps）"| APIGW

    OCLocal <-->|"自 VM 内ブラウザから直接指示・回収（クレデンシャル・local・uncensored 禁止）"| GeminiTasks
    Muse <-->|"自 VM 内ブラウザから直接指示・回収（クレデンシャル・local・uncensored 禁止）"| GeminiTasks
    GeminiTasks -.->|"長文・ファイル成果物出力時のみ（非公開固定）"| GDrive
```

---

## 2. 各エージェントの役割と責務境界（常駐 / オンデマンド区分）

本基盤では、エージェントを **常駐エージェント**（独自の常駐 VM・対話窓口を持つ）と **オンデマンドエージェント**（独自 VM を持たず、常駐エージェント VM やユーザー環境から CLI またはブラウザ経由で呼び出す）に区分します。

| エージェント             | 区分              | 担当ロール                      | 位置づけ                 | 強み・担当領域                                                                                                                                                                                                    | やらないこと（移譲すべき作業）                                                                                                               | 実行環境・接続手段                                                                                                            |
| :----------------- | :-------------- | :------------------------- | :------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------- |
| **Meta Muse**      | **常駐**          | `secretary`                | 個人秘書①（日常・外部窓口）       | スマホからの自律タスク実行、外部アプリ連携（スケジュール・メール・SNS 等）、情報収集、**クラウド側常駐 VM でのオンデマンド Antigravity 実行・ブラウザからの Gemini Tasks 直接操作**（※Identity/Soul は Meta Muse 側で管理）                                                     | 認証情報・クレデンシャルの外部送信、GitHub への個人情報書き込み、無検閲の大規模推論（コード編集・独立 PWA 実装・PR 作成の直接実行は可能で実績あり。大きな開発は `coding` へ委譲を優先するが、利用枠等の都合で委譲しない判断も可） | スマホアプリ ＋ **クラウド側常駐 VM**（外部からは **Muse メール経由**、AWS API へは Bearer トークンで直接接続・実機確認済み）                                     |
| **OpenClaw（ローカル）** | **常駐**          | `secretary` / `uncensored` | 個人秘書②（ローカル・無検閲の統合窓口） | 外部クラウド送信ゼロの完全ローカル推論、無検閲対応、個人秘書の機密相談、**通常モード（LM Studio）** と **パワーアップモード（Featherless AI・同一 Identity/Soul・`private_cloud` の極秘相談含む送信可）** の使い分け、**自 VM 内でのオンデマンド Antigravity 実行・ブラウザからの Gemini Tasks 直接操作**（※Identity/Soul は OpenClaw 管理） | 大規模コード実装の自前処理（自 VM 内の `coding` ロールへ委譲を優先するが、利用枠・レート制限等の都合で委譲しない判断も可）、クレデンシャル・接続秘匿情報の外部／Featherless バックエンド送信                   | Windows デスクトップ **ローカル常駐 VM**（**OpenClaw CLI** 経由、LM Studio 直叩きなし ※具体コマンド・切替仕様・到達経路は未確認）                              |
| **Antigravity**    | **オンデマンド（CLI）** | `coding`                   | コーディング担当（独自 VM なし）   | コーディング、AWS 基盤（CDK TypeScript / Lambda Python）開発・デプロイ、独立 PWA 作成、テスト、CLI 実行、API 経由の Artifacts/Memory 管理                                                                                                      | 外部サービス（Gmail 等）の日常代行、無検閲・表現制約緩和が必要な推論・創作（Featherless AI への直接呼出も含め OpenClaw ローカルへ委譲）、スマホからの即時窓口、Gemini Tasks への移譲                                | **独自 VM を持たず、常駐エージェント（Meta Muse / OpenClaw）の VM 内またはユーザー環境（IDE）上で動作**（セッション継続可。個別プロジェクト記憶はローカル IDE 機能へ委譲）            |
| **Gemini Tasks**   | **オンデマンド（ブラウザ）** | `task`                     | タスク実行者（自己完結・ブラウザ直接起動） | Google Workspace 操作、Deep Research 的な重い調査・長文資料整理・データ解析・クレデンシャル不要な範囲のコード／パッチ生成（他エージェントへ移譲せず自力で完結）                                                               | 他エージェントへの再移譲（VM 内 `agy` 起動等）、クレデンシャル必須の反映作業（`git push`/PR作成・AWS デプロイ等、`coding` へ）、`uncensored` の内容の受け渡し・処理（`uncensored` へ）、即時スマホ対応・日常秘書業務（`secretary` へ）、クレデンシャルの取り扱い | Gemini アプリ（Task モード・個人 Google アカウント専用）。**常駐エージェント（Meta Muse / OpenClaw）内のブラウザから直接開いて指示・画面上で回収**（長文・ファイル成果物のみ必要に応じ非公開 Google ドライブ出力可。外部 API/CLI 起動不可・Antigravity IDE からは移譲しない ※ブラウザ操作手順は実機確認中） |

---

## 3. エージェント連携マップ・ルーティング

タスクの移譲は **「その場で直接処理してもらう（同期ファースト）」** ことを基本とし、構造上外部から直接起動できない境界（外部からの Meta Muse 宛て）のみ非同期手段（Muse メール）を用います。Gemini Tasks へは常駐エージェント内のブラウザから直接指示を出し、ブラウザ画面上で結果を回収します（長時間タスクは後から同じ画面を再確認して回収可）。

### 3.1 発信元 × 宛先 連携マトリクス

発信元によって同期呼び出しできる経路が異なるため、以下の到達性を前提にルーティングします。

| 発信元 ＼ 宛先 | OpenClaw（ローカル・常駐）<br>（通常：LM Studio / パワーアップ：Featherless AI） | Antigravity（オンデマンド）<br>（`coding` CLI） | Meta Muse（常駐）<br>（`secretary`①） | Gemini Tasks（オンデマンド・ブラウザ）<br>（`task`） | AWS 個人専用クラウド API |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Antigravity（IDE / CLI）**<br>（`coding`） | **同期 CLI**（自宅 VPN 経由 SSH 等 ※到達経路未確認。Featherless へは直接呼ばず OpenClaw へ委譲） | —（自己実行） | **非同期**<br>（Muse メール経由・認証情報禁止） | **移譲しない**<br>（常駐エージェントのブラウザ経由のみ） | **同期 HTTP**（`shared` + `allowed_apps` / `deployable_apps`） |
| **OpenClaw（ローカル・常駐）**<br>（Windows / `secretary`②・`uncensored`） | —（自己実行・大規模推論時はパワーアップモードで Featherless AI API 使用、クレデンシャル送信禁止） | **自 VM 内で同期 CLI 実行**<br>（VM 内クレデンシャル参照可。Meta Muse VM で確認済みの `agy` 仕様を前提） | **非同期**<br>（Muse メール経由・認証情報禁止） | **自 VM 内ブラウザ直接操作**<br>（直接指示・画面上で回収、`credential`/`local`/`uncensored` 禁止） | **同期 HTTP**（`secretary` / `uncensored` / `shared` + `allowed_apps` / `deployable_apps`） |
| **Meta Muse（常駐）**<br>（スマホ ＋ クラウド常駐 VM / `secretary`①） | **直接 CLI 不可**<br>（PC 稼働・VPN 前提のため人間または将来ゲートウェイ経由） | **クラウド常駐 VM 内で同期 CLI 実行**<br>（VM 内クレデンシャル参照可、実機確認済み） | —（自己実行） | **自 VM 内ブラウザ直接操作**<br>（直接指示・画面上で回収、`credential`/`local`/`uncensored` 禁止） | **同期 HTTP**（`secretary` / `shared` + `allowed_apps` / `deployable_apps`、Bearer トークン・実機確認済み） |

### 3.2 オンデマンド実行モデル（常駐 VM・ユーザー環境での Antigravity 実行）

- **独自 VM を持たない実行形態**: Antigravity は独自の常駐 VM を持たず、依頼元の常駐エージェント（**Meta Muse のクラウド常駐 VM** または **OpenClaw のローカル常駐 VM**）や **ユーザー環境（IDE）** を借りて動作します。実行先環境上で **セッションを継続することも可能** です。
- **クレデンシャルと成果物の扱い**:
  - 常駐 VM 内でオンデマンド実行する際に、その VM が保持するクレデンシャルや環境変数が見えること自体は許容します（ただし GitHub・AWS DynamoDB・Featherless AI・Muse メール・Gemini Tasks／Google ドライブへの転記・送信は禁止）。
  - 実行後に共有・永続化したいデータや成果物は、AWS 個人専用クラウド（DynamoDB / S3）または Git リポジトリへ保存します。
- **Antigravity IDE（ユーザー環境）からの連携**: ローカル端末のユーザー環境で人間が Antigravity IDE を開いて作業している場合は、IDE を外部から呼び出す対象（宛先）にはせず、**発信元**として OpenClaw（同期 CLI）や Meta Muse（Muse メール）へタスクを依頼します（Gemini Tasks への移譲は行いません）。

### 3.3 タスク移譲優先順位（ガードレール順）とルーティング決定木

1. **機密・プライバシー境界の確認（最優先）**: クレデンシャル・接続秘匿情報は各常駐環境のネイティブ管理に委譲し、エージェント間で受け渡さない（オンデマンド実行時の自 VM 内参照は可、外部・DB・メール転記は禁止）。個人データ・極秘相談（`private_cloud`）は **AWS 個人専用クラウド** を正本とし（GitHub 公開禁止、クレデンシャル以外は Featherless AI 送信可）、外部クラウド推論へ一切出したくない完全ローカル処理が必要な場合は **OpenClaw（ローカル / LM Studio）** で処理する
2. **コーディング・システム実行（`coding`）**: 常駐エージェント（Meta Muse / OpenClaw）の **自 VM 内で Antigravity（CLI）をオンデマンドで同期実行**（セッション継続可）
3. **無検閲・表現制約緩和（`uncensored`）**: まず **OpenClaw（ローカル）** へ集約。ローカル LLM 性能を超える大規模・長文推論は **OpenClaw（ローカル）のパワーアップモード（Featherless AI バックエンド・クレデンシャル送信禁止）** で処理
4. **日常秘書・外部サービス操作（`secretary`）**: **Meta Muse**（他エージェントからの依頼は **Muse メール経由**）
5. **自己完結の調査・データ解析・Google Workspace 作業等（`task`）**: **Gemini Tasks**（重い調査・データ解析・Google Workspace 作業・クレデンシャル不要な範囲のコード／パッチ生成。他エージェントへ移譲しない自己完結型・**常駐エージェント〔Meta Muse / OpenClaw〕内のブラウザから直接開いて指示・画面上で回収**〔必要に応じ非公開 Google ドライブ出力可〕・Antigravity IDE からは移譲しない・クレデンシャルおよび **`uncensored` の内容は渡さない**）

```mermaid
flowchart TD
    Start["タスク発生（前提：クレデンシャルは各常駐環境で管理し受け渡さない）"] --> Q1{"外部クラウド推論へ一切出さない完全ローカル推論が必要か？"}
    Q1 -->|"はい"| OC1["OpenClaw（ローカル / LM Studio）で処理"]
    Q1 -->|"いいえ"| Q2{"コード編集・CDK/CLI・PWA 開発が必要か？"}
    Q2 -->|"はい"| AGY1["常駐エージェント（Meta Muse / OpenClaw）の VM 内で Antigravity を同期 CLI 実行"]
    Q2 -->|"いいえ"| Q3{"無検閲・表現制約緩和が必要か？"}
    Q3 -->|"はい"| Q4{"ローカル LLM 性能を超える大規模推論・長文か？"}
    Q4 -->|"いいえ"| OC2["OpenClaw（ローカル / LM Studio）で処理（AWS uncensored へ保存）"]
    Q4 -->|"はい"| Feather["OpenClaw（ローカル）パワーアップモード（Featherless AI バックエンド・クレデンシャル禁止）"]
    Q3 -->|"いいえ"| Q5{"外部アプリ操作・日常秘書タスクか？"}
    Q5 -->|"はい"| Muse["Meta Muse へ依頼（外部からは Muse メール経由・認証情報禁止）"]
    Q5 -->|"いいえ"| Q6{"自己完結の重い調査・データ解析・Google Workspace・クレデンシャル不要なコード／パッチ生成か？（常駐エージェント起点）"}
    Q6 -->|"はい"| GeminiTasks["常駐エージェント内ブラウザから Gemini Tasks を直接開いて指示・回収"]
    Q6 -->|"いいえ（即時調査・文章整理・記憶更新）"| Any["現在開いているロールで処理し AWS DynamoDB へ保存"]
```

---

## 4. AWS 個人専用クラウド基盤設計（構築・デプロイ済み）

> [!NOTE]
> 本セクションに記載する AWS リソースおよびディレクトリ（`infra/`・`backend/`・`web/`）は **実装・デプロイ済みで実運用中** です（2026-12-11 時点で Meta Muse からの一覧・登録・レコード・バンドル API 呼び出しと、独立 PWA の実データ運用を確認済み）。
> 詳細な AWS リソース構成図・セキュリティ設定・デプロイ／トークン運用手順は [docs/infrastructure.md](./infrastructure.md)、全エンドポイントの API 仕様は [docs/api-spec.md](./api-spec.md) を参照してください。

### 4.1 技術スタックとディレクトリ構成
- **IaC**: **AWS CDK（TypeScript）** → `infra/`
- **バックエンド API**: **AWS Lambda（Python）** + **Amazon API Gateway（HTTP API）** → `backend/`
- **データ正本**: **Amazon DynamoDB**（シングルテーブル設計）
- **PWA 配信**: **Amazon CloudFront + Amazon S3**（OAC・パブリックアクセスブロック ON） → `web/`
- **対象クライアント**: **Android / PC（Chrome 等）**（※**iOS 端末はサポート対象外**）
- **コスト方針**: 個人利用の従量課金最小構成とし、NAT Gateway や常時起動の RDS/Aurora は配置しない。

### 4.2 認証・認可設計（2系統・API 認証一本化）

ブラウザ PWA 閲覧とエージェント API 呼び出しの 2 系統を、**すべて API Gateway（HTTP API）側で検証** する構成とします。

1. **ブラウザ PWA 用認証（自分専用）**
   - **Amazon Cognito User Pool**:
     - **セルフサインアップ（自己登録）を無効化** し、管理者コマンドで作成した自分用の 1 アカウントのみを許可する。
     - **MFA（TOTP）を有効化** する。
     - OAuth 2.0 **Authorization Code + PKCE** フローでログインし、JWT（ID / Access Token）を取得する。
     - **コールバック URL の集約と戻り先復元**: Cognito のコールバック先を `/auth/callback` の 1 箇所に集約し、個別 Artifact PWA を増やしても Cognito や CORS の設定変更を不要にする。ログイン前の元 URL は `sessionStorage`（または `state`）に保持し、コールバック時は **`/apps/` 始まりの同一オリジン相対パスのみ許可** してリダイレクトする（オープンリダイレクト防止）。
   - **API Gateway Cognito JWT Authorizer**: `/web/*`（管理画面 PWA 用 API および個別 Artifact PWA 用汎用データ API）を保護する。
   - **CloudFront 側で認証しない理由**: Basic 認証や Cookie ベースの強制リダイレクトを CloudFront に置くと、Android / PC（Chrome 等）における `manifest.webmanifest`・アイコン・Service Worker の取得やバックグラウンド更新が不安定になりやすいため。代わりに S3 には実データを一切置かず（空のアプリシェルのみ）、全データを API 認証で保護する。

2. **エージェント API 用認証（ロール権限・アプリ権限強制）**
   - **API Gateway Lambda Authorizer**: `/agent/*` エンドポイントに対し、`Authorization: Bearer <token>` を検証する。
   - **ロール可視性制御（`allowed_roles`）**: トークンごとに `allowed_roles`（読込・書込可能なロールスコープ）を紐づけ、**Memory と Artifact の双方で許可外のロール限定アイテム（例：`coding` トークンからの `secretary` / `uncensored` アイテム取得・書込）を API 層で物理的に遮断** する。
   - **アプリ別アクセス制御（`allowed_apps` / `deployable_apps`）**: トークンごとに `allowed_apps`（例：`["my-tool"]`、汎用データ API 用）と `deployable_apps`（例：`["*"]` や特定 slug、PWA バンドル API 用・未指定時は `[]`）を設定し、最小権限アクセスを制御する。
   - トークンのハッシュ値およびスコープ定義は **AWS Systems Manager Parameter Store（SecureString）** に保持し、平文トークンをコードや Git に残さない。
   - **Meta Muse の外部 HTTP 連携は実機確認済み**（2026-12-11）: カスタムヘッダーの Bearer トークンで `/agent/*` を直接呼び出せる。ただし Meta Muse 環境では平文トークンを環境変数に置かず、ネイティブのシークレット保管機構（Secure Vault）に登録し、専用ヘルパー経由で呼び出す運用とする（[docs/api-patterns.md](./api-patterns.md) 参照）。

### 4.3 DynamoDB シングルテーブル設計

DynamoDB は **1 アイテム最大 400KB**（日本語 Markdown でおおよそ 10 万文字弱）の容量があるため、初期構成ではメタデータと Markdown 本文（`body_md`）および各 PWA の構造化レコードを 1 テーブルに格納し、運用をシンプルに保ちます。

- **テーブル名**: `agent-hub-items`
- **キー設計**:
  - **最新アイテム（Artifacts / Memory）**: `PK = ITEM#<id>`, `SK = META`
  - **Memory 更新履歴スナップショット（ロールバック用）**: `PK = ITEM#<id>`, `SK = VER#<6桁ゼロ埋め>`（例：`VER#000001`、辞書順ソート保証のためゼロ埋め必須）。**`ttl` 属性を付与し、退避から約 3 ヶ月（90 日）後に DynamoDB TTL で自動削除** する。
  - **個別 Artifact PWA 汎用データ領域**: `PK = APP#<app_slug>`, `SK = DATA#<key>`
  - **GSI1（疎インデックス・最新アイテム一覧用）**: `GSI1PK = TYPE#<artifact|memory>`, `GSI1SK = <updated_at>#<id>`
    - ※`GSI1PK` / `GSI1SK` は **`SK = META` のアイテムにのみ付与** し、過去履歴（`VER#`）やアプリデータ（`APP#`）を一覧クエリに混入させない。
- **更新トランザクションと API エンドポイント分離**:
  - **Memory 新規作成**: `POST /agent/memories`（サーバ側で `version = 1` を採番し、`attribute_not_exists(PK)` 条件付きで誤上書きを防止）
  - **Memory 更新**: `PUT /agent/memories/{id}`（リクエストに `expected_version` 必須。`TransactWriteItems` を用いて「`SK = META` の条件付き楽観ロック更新（`version = :expected` → `:expected + 1`、競合時は `409 Conflict`）」と「旧版の `SK = VER#<6桁>`（`ttl = now + 90日`）退避」をアトミック実行）
  - **Memory 非破壊ロールバック**: `POST /web/memories/{id}/rollback`（指定バージョンの内容を取り出し、現在版を `VER#` へ退避したうえで `version + 1` の新版として復元）
  - **Artifact 新規作成 / 更新**: `POST /agent/artifacts`（新規作成、`version = 1`、`attribute_not_exists(PK)`）と `PUT /agent/artifacts/{id}`（`expected_version` 必須の条件付き楽観ロック更新、競合時は `409 Conflict`。履歴退避なし）に分離。
  - **一覧取得**: `GET /{channel}/memories`・`GET /{channel}/artifacts` は Lambda のレスポンス上限（6MB）を超えないよう本文（`body_md`）を省いたメタデータのみを返し、`limit`（既定 50・最大 100）と不透明な `cursor`（最後に返したアイテムのキー）でページングする。
- **主要属性（`ITEM#<id>` / `META`）**:
  - `id`（例：`art-20261209-001`, `mem-profile-001`）
  - `type`（`artifact` / `memory`）
  - `title`, `body_md`, `status`, `sensitivity`（`public` / `private_cloud`）
  - `role_scopes`（**Memory・Artifact とも必須**〔うっかり全ロール共有を防止〕: `["shared"]` / `["secretary"]` / `["uncensored"]`。※`coding` は `shared` 扱い、`task` は AWS 非接続のため対象外）
  - `author_agent`, `tags`（List/Set）, `created_at`, `updated_at`（ISO 8601）
  - **Memory 用属性**: `tier`（`core` / `on_demand`）, `version`（楽観ロック用整数）
  - **Artifact 用属性**: `version`（楽観ロック用整数）, `artifact_kind`（`pwa` / `doc`）, `app_slug`（`pwa` 時の `/apps/<app_slug>/` 識別子）, `related_ids`（関連 Artifact/Memory ID 配列）
- **将来の拡張方針**: 本文が 400KB に近づくケースや画像添付が必要になった場合は、S3 の非公開プレフィックスへ本文/ファイルを退避し、DynamoDB 属性に `s3_key` 参照を追加する。

### 4.4 「1 Artifact = 1 独立 PWA」配信設計とセキュリティ

本基盤では、**Artifact を「1つずつ独立インストールできる軽量独立 PWA」** として運用し、`agent-hub` の管理画面自体もその 1 つ（`/apps/hub/`）として位置づけます。各 PWA は厳格な CSP を適用するため **`index.html` + `app.js` 分離構成（インライン `<script>` 禁止）** とします。

#### 同一 CloudFront + S3（OAC）配下の URL / パス構造
```text
https://<cloudfront-domain>/
├── auth/
│   └── callback/               # 全 PWA 共通の Cognito ログインコールバック（1箇所集約）
├── shared/
│   └── auth.js                 # 全 PWA 共通の PKCE 認証・API クライアント
└── apps/
    ├── hub/                    # agent-hub 管理画面 Artifact（3タブ PWA）
    │   ├── index.html
    │   ├── app.js
    │   ├── style.css
    │   ├── manifest.webmanifest  (id / start_url / scope = "/apps/hub/")
    │   ├── sw.js               (scope = "/apps/hub/")
    │   └── icons/
    └── <app-slug>/             # その他の個別 Artifact PWA（アプリ単位で独立インストール）
        ├── index.html
        ├── app.js
        ├── manifest.webmanifest  (id / start_url / scope = "/apps/<app-slug>/")
        ├── sw.js               (scope = "/apps/<app-slug>/")
        └── icons/
```

#### 独立インストールと DB 連携の仕組み
- **CloudFront Function によるサブディレクトリ `index.html` 補完**: S3 OAC（REST エンドポイント）構成では `/apps/<slug>/` へのアクセス時に S3 が自動で `index.html` を補完しないため、**CloudFront Function（Viewer Request）で `/apps/<slug>`・`/apps/<slug>/`・`/auth/callback` 等を `.../index.html` へリライト** して配信する。
- **独立マニフェスト＆ Service Worker**: 各 `/apps/<app-slug>/manifest.webmanifest` で `id`・`start_url`・`scope` を自身のパスに限定し、`sw.js` も各サブパス配下で独立登録することで、Android / PC（Chrome 等）上でそれぞれ別のアプリとしてホーム画面・デスクトップへインストールできます（※**iOS 端末はサポート対象外**）。
- **Artifact PWA のソース分離と API 経由デプロイ運用**: Public リポジトリ（`agent-hub`）には基盤コードと標準 PWA（`/apps/hub/` 等）のみを置き、`public` だが `agent-hub` に置かない個人ツールや `private_cloud` の非公開 PWA は **個人用 Private リポジトリ** または **Git なし（S3 正本）** で管理します。CDK の `BucketDeployment` は `prune: false` とし、各エージェント環境からは AWS ログイン不要の **PWA バンドル API（`PUT/POST/GET/DELETE /agent/apps/{slug}/bundle`、JSON / ZIP 両対応、`deployable_apps` 制御・予約 slug `hub` 保護）** または `infra/scripts/deploy_pwa_api.py` で個別デプロイします（コーディングを Antigravity へ委譲し、デプロイを依頼元エージェント環境で実行する運用にも対応。必要に応じて推測困難な `app_slug` を採用し、HTML/JS 内に機密文言を書かない）。
- **汎用 DynamoDB データ API（ブラウザ・エージェント共通バックエンド）**: 個別 Artifact PWA（`/apps/<app-slug>/`）が専用 Lambda を毎回書かなくても DB 連携できるよう、共通 DynamoDB 処理（`PK = APP#<slug>, SK = DATA#<key>`）へアクセスする 2 系統のエンドポイントを提供します。
  - ブラウザ向け（Cognito JWT 保護）: `/web/apps/{slug}/records`・`/web/apps/{slug}/records/{key}`
  - エージェント向け（Bearer トークン + `allowed_apps` 検証）: `/agent/apps/{slug}/records`・`/agent/apps/{slug}/records/{key}`
- **管理画面 Artifact（`/apps/hub/`）の 3タブ構成**:
  1. **Artifacts タブ**: 登録済み Artifact 一覧、各独立 PWA（`/apps/<app-slug>/`）へのランチャーリンク、Markdown Artifact 閲覧
  2. **Memory タブ**: ロール別フィルタ（`shared` / `secretary` / `uncensored`）、作成・編集、**直近更新（TTL 90日以内）の履歴閲覧と 1 クリック非破壊ロールバック**
  3. **権限タブ**: エージェントからの新規アプリ権限リクエスト（`allowed_apps` / `deployable_apps`）の承認待ちバッジ表示・承認（SSM 直接更新）／却下、およびエージェント別現在権限の確認・取消・手動追加

#### PWA セキュリティ・キャッシュ要件
全独立 PWA が同一 CloudFront オリジンを共有するため、1 つの PWA の脆弱性が他 PWA（管理画面含む）へ波及しないよう以下を必須とします。
- **厳格な CSP（CloudFront Response Headers Policy）**: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self' https://*.execute-api.<region>.amazonaws.com https://*.auth.<region>.amazoncognito.com; object-src 'none'; frame-ancestors 'none'; base-uri 'self'` を強制し、**インライン `<script>` および未許可外部スクリプトを禁止** する（`app.js` 分離構成を徹底。HSTS 等を含む詳細は [docs/infrastructure.md](./infrastructure.md) 参照）。
- **XSS 対策**: Markdown → HTML 変換（`marked` 等）の描画時は、必ず **`DOMPurify` によるサニタイズ** を通してから DOM へ挿入する。
- **Cognito トークンの保持方針**: 上記の厳格な CSP + `DOMPurify` を前提として **`localStorage` に保持** し、`/apps/hub/` や各 `/apps/<app-slug>/` など同一オリジン上の独立 PWA 間でログイン状態を共有する（再起動ごとの再 MFA ログインを回避）。
- **キャッシュ制御と Service Worker 更新戦略**:
  - `index.html` / `sw.js` / `manifest.webmanifest` は CloudFront（および S3 メタデータ）で `Cache-Control: no-cache`（または極短 TTL）に設定し、デプロイ直後に古いシェルが残るのを防ぐ。
  - Service Worker はアプリシェル（HTML/JS/CSS/アイコン）のみを対象に **Network-First（オフライン時のみキャッシュフォールバック）** とし、**認証済み API レスポンスは絶対にキャッシュしない**。
- **CORS 制限**: API Gateway の CORS 設定は CloudFront 配信オリジンのみに限定する（`*` 許可はしない）。

---

## 5. エージェント間連携方式

### 5.1 同期呼び出し・直接操作（基本・ファースト）
1. **OpenClaw（ローカル・同期 CLI / 2バックエンド構成）**
   - Windows デスクトップ上の OpenClaw を **CLI 経由で同期呼び出し** する。
   - **通常モード（LM Studio バックエンド）**: **まずは LM Studio API への直叩きは行わない。** 具体的な CLI コマンドおよび Linux 等からの到達経路（自宅 VPN 経由の SSH 実行等）は **実機未確認** のため、確認後に呼び出し元の環境変数（`OPENCLAW_LOCAL_CLI` 等）へ設定する。実 IP や接続認証情報は GitHub や AWS に置かない。
   - **パワーアップモード（Featherless AI バックエンド・`https://api.featherless.ai/v1`）**: 同じ Identity / Soul のまま、ローカル GPU で動かない大規模モデル・長文処理を行うクラウドモード。Antigravity からは直接呼び出さず、OpenClaw（ローカル）側でのみ使用する（Identity / Soul を維持したまま CLI・設定で切り替える具体仕様は **実機未確認**）。
     - **必須ガードレール**: ① **クレデンシャル・AWS トークン・自宅 VPN/LAN 詳細の送信厳禁**（クレデンシャルを含まない `private_cloud` の極秘・無検閲相談は送信可）、② **クレデンシャルを扱ったセッションからの途中切替禁止**（含まない通常会話は途中切替可）、③ **Identity / Soul へのクレデンシャル直書き禁止**（個人の好み・設定等は記載可）。
2. **Antigravity（オンデマンド同期 CLI / 常駐 VM 内実行）**
   - 独自 VM を持たず、常駐エージェント（Meta Muse / OpenClaw）の自 VM 内で新規 Artifact PWA の生成やスクリプト・コード修正・技術調査を CLI 経由で同期実行する（非対話コマンドとセッション継続は Meta Muse VM で実機確認済み〔OpenClaw VM でも同様に動作する前提〕: `agy --output-format json -p='...'` で `conversation_id` を取得し、`agy --conversation <ID> -p='...'` で再開、直近の会話は `agy -c` でも継続可。ツール使用時は `--sandbox --dangerously-skip-permissions` が必要だが、併用時は sandbox の隔離が効かない前提で扱う〔[docs/agent-delegation.md §6.2](./agent-delegation.md#62-常駐-vm-内で-antigravity-に開発を任せるmeta-muse--openclaw--antigravity) の注意を参照〕。`-p` は次の引数をプロンプトとして取るため `-p='...'` 形式が安全。リモート操作デーモンは VM 再起動後に自動復旧しない）。VM 内のクレデンシャル参照は可。
3. **AWS 個人専用クラウド API（共通 Memory / Artifact / アプリデータ読み書き）**
   - 各エージェントが API Gateway 経由で `agent-hub-items` を読み書きする。API 仕様例は [docs/api-patterns.md](./api-patterns.md) を参照。
4. **Gemini Tasks（常駐 VM ブラウザ直接操作）**
   - コンシューマー版 Gemini Tasks には外部から直接起動する API/CLI がないため、常駐エージェント（**Meta Muse / OpenClaw ローカル**）が自 VM 内のブラウザ（個人 Google アカウントでログイン済み）から直接 Gemini Tasks を開いて都度指示を出し、ブラウザ画面上で結果を回収する（長文・ファイル成果物のみ必要に応じ非公開の Google ドライブへ出力して回収可。短時間タスクはその場で待機し、長時間タスクは後から同じスレッド／画面を再確認して回収する。Antigravity IDE からは移譲しない。クレデンシャル・`local`・`uncensored` の内容は入力禁止。手順詳細は [docs/agent-delegation.md §6.7](./agent-delegation.md#67-gemini-tasks-へ依頼する常駐エージェント--gemini-tasks) および [.agents/skills/agent-hub-gemini-tasks/SKILL.md](../.agents/skills/agent-hub-gemini-tasks/SKILL.md) 参照 ※実機確認中）。

### 5.2 非同期受け渡し（同期できない境界のみ）
- **Meta Muse 宛て（Muse メール経由）**:
  - 外部から Meta Muse を直接起動する API がないため、他エージェントや人間からの非同期依頼は **Muse メール経由** で送る（※外部メール経路を通るため、認証情報・クレデンシャルは送信禁止）。

### 5.3 OpenClaw（ローカル）の外部ツール連携時の隔離ポイント
- ローカルの参照許可パスは必要最小限の範囲に限定する。
- GitHub 連携を利用する場合でも、クレデンシャルや `private_cloud` の会話コンテキストを誤って GitHub パブリックリポジトリへ書き込ませないよう徹底する。

---

## 6. Artifacts / Memory 仕様

### 6.1 2軸の役割境界と詳細ルール

| 軸 | 主な役割 | 更新パターン | 特徴・設計上の取り決め |
| :--- | :--- | :--- | :--- |
| **Artifacts** | 調査結果・設計書・**軽量独立 PWA アプリ** 等の永続成果物 | 作成（`POST`）・更新（`PUT`） | **1 Artifact = 1 軽量独立 PWA**（`index.html` + `app.js` 分離・`/apps/hub/` 3タブ管理画面含む）＋ 必要に応じて Markdown ドキュメント。`role_scopes`（必須）で可視性を制御し、非公開 PWA ソースは個人用 Private リポジトリまたは Git なし（S3 正本）から PWA バンドル API で個別デプロイ |
| **Memory** | エージェントが前提として読む「今の状態・好み・進行中方針」 | **上書き更新**（トピック別短文を維持） | `role_scopes` で可視性分離。**承認なし自動保存 ＋ 履歴（6桁ゼロ埋め・TTL 約 3 ヶ月）・`POST`/`PUT` 分離・楽観ロック・非破壊ロールバック** で保護。個別プロジェクト記憶は Antigravity ネイティブに委譲 |

#### Memory のロール可視性とネイティブ委譲
データ全般の分類（保存・公開境界 4 区分 × ロール可視性 3 区分）は **§1.1** を正本とします。Memory における特記事項は以下の通りです。
- **個別プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` 側の `shared` メモリには複数プロジェクト横断の最小限の技術方針・共通環境メモのみを置きます。
- `task` ロール（Gemini Tasks）は AWS API 非接続のため `role_scopes` 対象外とし、成果物を AWS へ残す場合は回収側エージェントが自身の許可ロールまたは `shared` で保存します。

#### Memory の「承認なし自動保存 ＋ 事後ロールバック型」ガードレール
普段の運用摩擦を減らすためエージェントによる承認なし更新を許可する一方、API 層で以下を強制します。
1. **トークン単位のロール権限分離**: Authorizer で `allowed_roles`（および `allowed_apps`）を検証し、他ロール領域の読込・書込や未許可の `shared` 改変を防ぐ。
2. **更新履歴の自動退避（TTL 約 3 ヶ月）**: `PUT /agent/memories/{id}` で上書き保存する際、`TransactWriteItems` により旧版を `SK = VER#<6桁ゼロ埋め>`（90 日 TTL 付き）として自動退避し、管理画面 PWA（`/apps/hub/`）からいつでも非破壊ロールバック可能にする。
3. **楽観ロック（`expected_version`）とサイズ上限**: `POST`（新規）と `PUT`（更新）を分離し、同時更新による先書き消失と冗長ログ蓄積による肥大化を防ぐ。
4. **機密レベルの検証とクレデンシャル排除**: `sensitivity` は `public` / `private_cloud` のみを許可し、クレデンシャルや接続秘匿情報は Memory へ保存しない。

### 6.2 ファイル命名規則（公開資料・テンプレート参照時）
- **Artifact**: `artifacts/YYYYMMDD_<slug>.md`（`templates/artifact.md` 準拠、`public` な汎用資料のみ GitHub 配置可。PWA の場合は `/apps/<app-slug>/`）
- **Memory**: AWS DynamoDB 正本（`templates/memory.md` 準拠。公開可能な基本方針のみ `memory/context.md`）

### 6.3 共通メタデータスキーマ（YAML frontmatter / DynamoDB 属性対応）

| キー | 必須 | 値の例・制約 |
| :--- | :---: | :--- |
| `id` | 必須 | `art-YYYYMMDD-001` / `mem-<slug>-001` |
| `type` | 必須 | `artifact` / `memory` |
| `title` | 必須 | 日本語の簡潔なタイトル |
| `author_agent` | 必須 | `antigravity` / `meta-muse` / `openclaw-local` / `user` |
| `status` | 必須 | `draft` / `active` / `archived` |
| `sensitivity` | 必須 | `public` / `private_cloud` |
| `role_scopes` | 必須 | `["shared"]` / `["secretary"]` / `["uncensored"]`（Memory・Artifact とも明示指定必須。※`coding` は `shared` 扱い、`task` は AWS 非接続のため対象外） |
| `tier` | memory 任意 | `core`（常時読込） / `on_demand`（必要時のみ読込） |
| `version` | 自動管理 | 整数（`1, 2, 3...` Artifact / Memory 双方の楽観ロック用。Memory は履歴管理にも使用） |
| `artifact_kind` | artifact 推奨 | `pwa`（軽量独立 PWA） / `doc`（Markdown 成果物） |
| `app_slug` | pwa 時必須 | `/apps/<app_slug>/` に対応するスラッグ（例：`hub`, `my-tool`） |
| `related_ids` | 任意 | 関連 Artifact / Memory ID の配列 |
| `tags` | 任意 | 配列（例：`[architecture, aws]`） |
| `created_at` | 必須 | ISO 8601 形式（例：`2026-12-09T17:50:00+09:00`） |
| `updated_at` | 必須 | ISO 8601 形式 |

### 6.4 ライフサイクル
- **Artifact / Memory**: `draft`（作成中・下書き） → `active`（合意済み・参照・稼働対象） → `archived`（陳腐化・統合済み）

---

## 7. セキュリティ・運用ルール

### 7.1 GitHub コミット前チェックリスト（Public リポジトリ保護）
`agent-hub` はパブリックリポジトリとして維持するため、`git commit` / `git push` の前に Antigravity（およびユーザー）は必ず以下を確認します。
1. `git status` で一時的な秘密鍵やローカル設定ファイル等がステージされていないこと。
2. `git diff --cached` に以下が含まれていないこと：
   - 実名・メールアドレス・電話番号・住所・家族/知人情報
   - API キー、トークン、パスワード、VPN 事前共有鍵（PSK）、Cognito 実設定値
   - 自宅 LAN のプライベート IP、グローバル IP、DDNS ホスト名、VPN の詳細経路・機器型番
   - 個人の予定・家計・医療・無検閲創作などの実メモリデータ
3. `sensitivity` が `public` 以外（`private_cloud`）のデータが追跡対象に含まれていないこと。

### 7.2 AWS 運用上のセキュリティ・コストガードレール
- **Cognito セルフサインアップ無効化の維持**: デプロイ後も一般ユーザーが新規登録できない設定を常に確認する。
- **トークンローテーションとロール・アプリ別最小権限**: エージェント別 Bearer トークンは `allowed_roles`・`allowed_apps`・`deployable_apps` を絞ったうえで SSM Parameter Store で管理し、万一漏洩時は即座に差し替える（手順は [docs/infrastructure.md](./infrastructure.md) 参照）。
- **サーバーレス・従量課金構成の維持**: NAT Gateway や常時稼働インスタンスを増設せず、低コストを保つ。
- **クレデンシャル非管理の徹底**: API キー・認証情報・自宅ネットワーク設定は各エージェント環境独自の仕組みで管理し、`agent-hub`（GitHub / AWS DynamoDB / エージェント間通信）には保存・送信しない（クレデンシャルを含まない極秘相談等のデータ正本は AWS `private_cloud` で管理）。
