# マルチエージェント連携基盤 設計書（Architecture）

本ドキュメントは、**Antigravity**・**Meta Muse**・**LM Studio**・**Featherless AI** の4エージェントを **3つのロール（`secretary` / `coding` / `uncensored`）** と **3つの軸（Artifacts / Memory / Handoffs）** に沿って安全かつ効率的に連携させるための設計書です。

---

## 1. システム全体アーキテクチャ

本基盤は **「共通 MCP サーバーを新設せず、AWS 上の軽量 REST API と各環境にある既存 CLI・API・コネクター／MCP を組み合わせる」** 方針で設計されています。

- **3つのエージェントロール**:
  - `secretary`（秘書）: Meta Muse（スマホ窓口・日常管理）、LM Studio（個人秘書②）
  - `coding`（コーディング・技術タスク）: Antigravity
  - `uncensored`（無検閲）: LM Studio（ローカル無検閲）、Featherless AI（クラウド大規模無検閲）
- **3つの軸**:
  - **Artifacts**: **1 Artifact = 1 独立 PWA**（`agent-hub` 管理画面自体も 1 つの Artifact PWA `/apps/hub/` として提供）＋ 必要に応じて Markdown 成果物
  - **Memory**: ロール可視性（`shared` / `secretary` / `coding` / `uncensored`）で分離された共通メモリ（※個別プロジェクトの記憶は Antigravity ネイティブ機能へ委譲）
  - **Handoffs**: ロールをまたぐ依頼および管理画面 PWA からの人間起点起票キュー

実データの扱いと公開範囲を分離するため、以下の **3層構造** を採用しています。

1. **GitHub パブリックリポジトリ（`agent-hub`）**: 設計書・憲法（`AGENTS.md`）・SKILL・テンプレート・AWS インフラ/アプリコード（`infra/`・`backend/`・`web/`：構築予定）の置き場。個人の実データは置かない。
2. **AWS 個人専用クラウド（構築予定）**: `memory` / `artifacts` / `handoffs` および各 PWA データの正本（**DynamoDB**）と、個人認証付き **独立 PWA 群（S3 + CloudFront + Cognito）**、および **API Gateway + Lambda（Python）**。
3. **ローカル秘匿層（`local-private/`、`.gitignore` 除外）**: API キー・認証情報・VPN 実設定・外部クラウドへも上げない完全ローカル相談（`local_only`）の隔離先。

```mermaid
flowchart TB
    User["ユーザー（Android / PC ブラウザ・各独立 PWA）"]

    subgraph Mobile["モバイル環境"]
        Muse["Meta Muse（秘書ロール①・スマホアプリ）"]
    end

    subgraph Linux["Linux ワークスペース"]
        AGY["Antigravity（コーディングロール・CDK/CLI/Git ハブ）"]
        LocalPriv["ローカル秘匿層 local-private/（Git 追跡外・local_only）"]
    end

    subgraph Windows["Windows デスクトップ"]
        LMS["LM Studio（秘書ロール② / 無検閲ロール・ローカル LLM）"]
    end

    subgraph GitHubRepo["GitHub パブリックリポジトリ agent-hub"]
        Repo["設計・憲法・SKILL・テンプレート・IaC/API/PWA コード（実データなし）"]
    end

    subgraph AWS["AWS 個人専用クラウド（構築予定）"]
        CF["CloudFront + S3（OAC・/apps/hub/ 管理PWA ＋ /apps/app-slug/ 個別Artifact PWA群）"]
        Cognito["Cognito User Pool（セルフサインアップ無効・MFA・/auth/callback 共通）"]
        APIGW["API Gateway HTTP API（Cognito JWT / ロール別 Bearer 認証）"]
        Lambda["Lambda Python（CRUD API / Authorizer / 汎用PWAデータAPI）"]
        DDB["DynamoDB agent-hub-items（Artifacts・Memory履歴・Handoffs・PWAデータ正本）"]
    end

    subgraph ExternalAI["外部推論 API"]
        Featherless["Featherless AI（無検閲大規模モデル API）"]
    end

    User -->|"各独立 PWA 取得・閲覧"| CF
    User -->|"PKCE ログイン"| Cognito
    User -->|"JWT 付き API 呼出"| APIGW
    User --> Muse
    User --> AGY
    User --> LMS

    CF -.->|"HTML/JS/CSS（実データなし）"| User
    APIGW --> Lambda
    Lambda --> DDB

    AGY -->|"git / gh CLI（コード・設計のみ）"| Repo
    AGY -->|"HTTPS + Bearer（coding / shared）"| APIGW
    AGY -->|"curl OpenAI 互換 API（LAN / RTX1200 VPN）"| LMS
    AGY -->|"curl OpenAI 互換 API（public 抜粋のみ）"| Featherless
    AGY <-->|"local_only / 構築前一時退避"| LocalPriv

    Muse <-->|"AWS HTTP API（目標・仕様未確認）または 非機密 GitHub Issue"| APIGW
    Muse -.->|"暫定フォールバック（非機密のみ）"| Repo
    LMS <-->|"任意: 既存 MCP / curl で参照（local_only 送信禁止）"| APIGW
    LMS <-->|"ローカル完結データ参照"| LocalPriv
```

---

## 2. 各エージェントの役割と責務境界

| エージェント | 担当ロール | 位置づけ | 強み・担当領域 | やらないこと（移譲すべき作業） | 実行環境・接続手段 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Antigravity** | `coding` | 開発・自動化・ハブ役 | コーディング、AWS 基盤（CDK/Python）開発・デプロイ、独立 PWA 作成、テスト、CLI 実行、API 経由の Artifacts/Memory 管理（個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲） | 外部サービス（Gmail 等）の日常代行、無検閲・表現制約緩和が必要な創作、スマホからの即時窓口 | Linux 等ワークスペース（`git`, `gh`, `cdk`, `curl`, SKILL） |
| **Meta Muse** | `secretary` | 個人秘書①（日常・外部窓口） | スマホからの自律タスク実行、外部アプリ連携（スケジュール・メール・SNS 等）、情報収集とタスク起票 | ローカルコード編集、認証情報や `local_only` 情報の外部送信、GitHub への個人情報書き込み、無検閲の大規模推論 | スマホアプリ（コネクター / カスタムコネクター ※API 連携仕様は未確認） |
| **LM Studio** | `secretary` / `uncensored` | 個人秘書②（ローカル・無検閲） | 外部送信ゼロのプライバシー保護、無検閲対応、個人秘書の機密相談、オフライン・低コスト推論 | リポジトリ全体の大規模コード変更、クラウド並みの超長文・超大規模モデル推論 | Windows デスクトップ（`lms` CLI、OpenAI 互換 API、MCP Host） |
| **Featherless AI** | `uncensored` | 無検閲大規模推論エンジン | ローカル GPU で動かない大規模オープンウェイトモデルを使った深い推論・長文分析・高品質な創作 | ファイル操作やコマンド実行、`local_only` / `private_cloud` 情報を含む処理（外部クラウド API のため） | クラウド（`https://api.featherless.ai/v1`） |

---

## 3. タスク移譲基準とルーティングフロー

どのエージェントにタスクを渡すかは、以下の優先順位（ガードレール順）で決定します。

### 判断基準テーブル

| 優先度 | 判断軸 | 条件 | 移譲先・保存先 |
| :---: | :--- | :--- | :--- |
| **1** | **機密性・外部送信可否** | 認証情報・秘密鍵・外部クラウドへ出せない相談（`local_only`） | **LM Studio**（`local-private/` 完結） |
| **1'** | **個人共通記憶・非公開作業** | 実名・予定・個人メモリ・非公開設計（`private_cloud`） | **AWS 個人専用クラウド**（Featherless AI・GitHub 送信禁止） |
| **2** | **コード・システム実行** | コード変更、CDK/Python 実装、PWA 開発、テスト、CLI/Git 操作が必要 | **Antigravity**（`coding` ロール） |
| **3** | **無検閲・大規模推論** | 表現制約の緩和が必要で、軽量〜中規模・対話的秘書業務 | **LM Studio**（`uncensored` / `secretary` ロール） |
| **3'** | **無検閲・大規模推論** | 表現制約の緩和が必要で、大規模モデルの深い推論・創作・長文分析（`public` 相当の非機密抜粋のみ） | **Featherless AI**（`uncensored` ロール） |
| **4** | **日常秘書・外部操作** | モバイル起点、予定・メール・外部 Web 操作、最初のトリアージ | **Meta Muse**（`secretary` ロール） |

### ルーティング決定木

```mermaid
flowchart TD
    Start["タスク発生"] --> Q1{"認証情報・外部クラウド送信不可（local_only）か？"}
    Q1 -->|"はい（local_only）"| LMS1["LM Studio へ移譲（local-private/ 完結）"]
    Q1 -->|"いいえ"| Q2{"コード編集・CDK/CLI 実行・PWA 開発・Git 操作が必要か？"}
    Q2 -->|"はい"| AGY["Antigravity（coding）へ移譲"]
    Q2 -->|"いいえ"| Q3{"無検閲・表現制約緩和が必要か？"}
    Q3 -->|"はい"| Q4{"ローカルモデル性能を超える大規模推論・長文か？"}
    Q4 -->|"はい（public 抜粋のみ）"| Feather["Featherless AI へ移譲（結果は AWS private_cloud 等へ保存）"]
    Q4 -->|"いいえ"| LMS2["LM Studio へ移譲"]
    Q3 -->|"いいえ"| Q5{"スマホ窓口・外部アプリ操作・日常秘書か？"}
    Q5 -->|"はい"| Muse["Meta Muse（secretary）へ移譲"]
    Q5 -->|"いいえ（調査・文章整理・記憶更新）"| Any["現在開いているロールで処理し AWS DynamoDB へ保存（構築前は local-private/）"]
```

---

## 4. AWS 個人専用クラウド基盤設計（構築予定）

> [!NOTE]
> 本セクションに記載する AWS リソースおよびディレクトリ（`infra/`・`backend/`・`web/`）は **これから構築予定の設計仕様** です。現時点ではリポジトリ内にコード未配置・AWS 未デプロイです。

### 4.1 技術スタックと予定ディレクトリ構成
- **IaC**: **AWS CDK（Python）** → `infra/`（構築予定）
- **バックエンド API**: **AWS Lambda（Python）** + **Amazon API Gateway（HTTP API）** → `backend/`（構築予定）
- **データ正本**: **Amazon DynamoDB**（シングルテーブル設計）
- **PWA 配信**: **Amazon CloudFront + Amazon S3**（OAC・パブリックアクセスブロック ON） → `web/`（構築予定）
- **対象クライアント**: **Android / PC（Chrome 等）**（※**iOS 端末はサポート対象外**）
- **コスト方針**: 個人利用の従量課金最小構成とし、NAT Gateway や常時起動の RDS/Aurora は配置しない。

### 4.2 認証設計（2系統・API 認証一本化）

ブラウザ PWA 閲覧とエージェント API 呼び出しの 2 系統を、**すべて API Gateway（HTTP API）側で検証** する構成とします。

1. **ブラウザ PWA 用認証（自分専用）**
   - **Amazon Cognito User Pool**:
     - **セルフサインアップ（自己登録）を無効化** し、管理者コマンドで作成した自分用の 1 アカウントのみを許可する。
     - **MFA（TOTP）を有効化** する。
     - OAuth 2.0 **Authorization Code + PKCE** フローでログインし、JWT（ID / Access Token）を取得する。
     - **コールバック URL の集約**: Cognito のコールバック先を `/auth/callback` の 1 箇所に集約し、個別 Artifact PWA（`/apps/<app-slug>/`）を増やしても Cognito や CORS の設定変更を不要にする。
   - **API Gateway Cognito JWT Authorizer**: `/web/*`（管理画面 PWA 用 API および個別 Artifact PWA 用汎用データ API）を保護する。
   - **CloudFront 側で認証しない理由**: Basic 認証や Cookie ベースの強制リダイレクトを CloudFront に置くと、Android / PC（Chrome 等）における `manifest.webmanifest`・アイコン・Service Worker の取得やバックグラウンド更新が不安定になりやすいため。代わりに S3 には実データを一切置かず（空のアプリシェルのみ）、全データを API 認証で保護する。

2. **エージェント API 用認証（ロール権限強制）**
   - **API Gateway Lambda Authorizer**: `/agent/*` エンドポイントに対し、`Authorization: Bearer <token>` を検証する。
   - トークンごとに **`allowed_roles`（読込・書込可能なロールスコープ）** および操作権限を紐づけ、**許可外のロール限定メモリ（例：`coding` トークンからの `secretary` / `uncensored` メモリ取得・書込）を API 層で物理的に遮断** する。
   - トークンのハッシュ値およびスコープ定義は **AWS Systems Manager Parameter Store（SecureString）** に保持し、平文トークンをコードや Git に残さない。
   - ※**Meta Muse の外部 HTTP 連携仕様は未確認**（カスタムヘッダーの Bearer トークン対応か OAuth2 対応かは実機設定時に確認）。API Gateway HTTP API であれば Cognito JWT と Lambda Authorizer の双方を並存できる。

### 4.3 DynamoDB シングルテーブル設計

DynamoDB は **1 アイテム最大 400KB**（日本語 Markdown でおおよそ 10 万文字弱）の容量があるため、初期構成ではメタデータと Markdown 本文（`body_md`）および各 PWA の構造化レコードを 1 テーブルに格納し、運用をシンプルに保ちます。

- **テーブル名（予定）**: `agent-hub-items`
- **キー設計**:
  - **最新アイテム（Artifacts / Memory / Handoffs）**: `PK = ITEM#<id>`, `SK = META`
  - **Memory 更新履歴スナップショット（ロールバック用）**: `PK = ITEM#<id>`, `SK = VER#<version>`
  - **個別 Artifact PWA 汎用データ領域**: `PK = APP#<app_slug>`, `SK = DATA#<key>`
  - **GSI1（種別・更新日時順一覧用）**: `GSI1PK = TYPE#<artifact|memory|handoff>`, `GSI1SK = <updated_at>#<id>`
- **主要属性（`ITEM#<id>` / `META`）**:
  - `id`（例：`art-20261209-001`, `mem-profile-001`, `ho-20261209-001`）
  - `type`（`artifact` / `memory` / `handoff`）
  - `title`, `body_md`, `status`, `sensitivity`（`public` / `private_cloud`）
  - `author_agent`, `tags`（List/Set）, `created_at`, `updated_at`（ISO 8601）
  - **Memory 用属性**: `role_scopes`（`["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]`）, `tier`（`core` / `on_demand`）, `version`（楽観ロック用整数）
  - **Handoff 用属性**: `target_role`（`secretary` / `coding` / `uncensored` / `user`）, `target_agent`（任意）, `related_ids`（関連 Artifact/Memory ID 配列）
  - **Artifact 用属性**: `artifact_kind`（`pwa` / `doc`）, `app_slug`（`pwa` 時の `/apps/<app_slug>/` 識別子）
- **将来の拡張方針**: 本文が 400KB に近づくケースや画像添付が必要になった場合は、S3 の非公開プレフィックスへ本文/ファイルを退避し、DynamoDB 属性に `s3_key` 参照を追加する。

### 4.4 「1 Artifact = 1 独立 PWA」配信設計とセキュリティ

本基盤では、**Artifact を「1つずつ独立インストールできる HTML ペライチ PWA」** として運用し、`agent-hub` の管理画面自体もその 1 つ（`/apps/hub/`）として位置づけます。

#### 同一 CloudFront + S3（OAC）配下の URL / パス構造
```text
https://<cloudfront-domain>/
├── auth/
│   └── callback/               # 全 PWA 共通の Cognito ログインコールバック（1箇所集約）
├── shared/
│   └── auth.js                 # 全 PWA 共通の PKCE 認証・API クライアント（任意）
└── apps/
    ├── hub/                    # agent-hub 管理画面 Artifact（3タブ PWA）
    │   ├── index.html
    │   ├── app.js / style.css
    │   ├── manifest.webmanifest  (id / start_url / scope = "/apps/hub/")
    │   ├── sw.js               (scope = "/apps/hub/")
    │   └── icons/
    └── <app-slug>/             # 個別の Artifact PWA（アプリ単位で独立インストール）
        ├── index.html
        ├── manifest.webmanifest  (id / start_url / scope = "/apps/<app-slug>/")
        ├── sw.js               (scope = "/apps/<app-slug>/")
        └── icons/
```

#### 独立インストールと DB 連携の仕組み
- **独立マニフェスト＆ Service Worker**: 各 `/apps/<app-slug>/manifest.webmanifest` で `id`・`start_url`・`scope` を自身のパスに限定し、`sw.js` も各サブパス配下で独立登録することで、Android / PC（Chrome 等）上でそれぞれ別のアプリとしてホーム画面・デスクトップへインストールできます（※**iOS 端末はサポート対象外**）。
- **汎用 DynamoDB データ API**: 個別 Artifact PWA が専用 Lambda を毎回書かなくても DB 連携できるよう、共通 API（例：`/web/apps/{slug}/records/{key}` → DynamoDB `PK = APP#<slug>, SK = DATA#<key>`）を提供します。独自計算や外部連携が必要なアプリのみ専用ルートを追加します。
- **管理画面 Artifact（`/apps/hub/`）の 3タブ構成**:
  1. **Artifacts タブ**: 登録済み Artifact 一覧、各独立 PWA（`/apps/<app-slug>/`）へのランチャーリンク、Markdown Artifact 閲覧
  2. **Memory タブ**: ロール別フィルタ（`shared` / `secretary` / `coding` / `uncensored`）、作成・編集、**直近更新の履歴閲覧と 1 クリックロールバック**
  3. **Handoffs タブ**: ステータス別一覧（`pending` / `in_progress` / `done` / `blocked` / `cancelled`）、**人間起点の新規依頼起票フォーム（外出先スマホから自分→各ロールへ起票）**

#### PWA セキュリティ要件
- **XSS 対策**: Markdown → HTML 変換（`marked` 等）の描画時は、必ず **`DOMPurify` によるサニタイズ** を通してから DOM へ挿入する（JWT 保護のため必須）。
- **Service Worker キャッシュ方針**: 各アプリ自身のアプリシェル（HTML/JS/CSS/アイコン）のみをキャッシュ対象とし、**認証済み API レスポンスは絶対にキャッシュしない**。
- **CORS 制限**: API Gateway の CORS 設定は CloudFront 配信オリジンのみに限定する（`*` 許可はしない）。

---

## 5. エージェント間連携方式

### 5.1 非同期ハンドオフ・共通メモリ共有（AWS HTTP API）
- **基本方式（構築後の目標）**: 各エージェントが API Gateway 経由で `agent-hub-items` の `memory` / `artifact` / `handoff` を読み書きする。API 仕様案は [.agents/skills/multi-agent-hub/references/api-patterns.md](../.agents/skills/multi-agent-hub/references/api-patterns.md) を参照。
- **AWS 構築前の暫定運用・Meta Muse フォールバック**:
  - 個人情報・非公開文脈を含まない汎用依頼に限り、GitHub Issue（ラベル例：`handoff:to-antigravity`）または `handoffs/inbox/` を利用可能。
  - **個人情報や非公開メモを含む処理は、AWS 構築完了まで `local-private/` へ退避し、GitHub には一切書かない。**

### 5.2 同期推論呼び出し（Antigravity 等 → LM Studio / Featherless AI）
Antigravity（またはローカルスクリプト）から `curl` を用いて OpenAI 互換 API（`/v1/chat/completions`）を直接呼び出します。

#### LM Studio 接続構成（Windows デスクトップ ⇔ 他端末）
- **同一 LAN 内**: Windows 上で `lms server start --bind 0.0.0.0` を実行し、LAN 内の他端末（Linux 等）からポート `1234` へ接続します。
- **外部ネットワークから**: **RTX1200 の L2TP/IPsec VPN** で自宅 LAN へ接続したうえで、同様に Windows 端末の API エンドポイントへ到達します。
- **セキュリティ対策**:
  - `--bind 0.0.0.0` で待ち受ける場合、LM Studio 側で必要に応じて認証（Authentication）を有効化し、Windows ファイアウォールで **許可する送信元を LAN サブネットおよび RTX1200 VPN プールのみに制限** してください。
  - 接続先の実際の IP アドレス・VPN 接続情報・認証情報は **絶対にリポジトリや AWS へ記載せず**、ローカルの `.env` のみに保持します。

#### Featherless AI 接続構成
- エンドポイント `https://api.featherless.ai/v1` に対し、`FEATHERLESS_API_KEY` を Bearer トークンとして渡します。
- **ステートレス・非機密原則**: `local_only` および `private_cloud` のデータは送らず、API トークンも渡しません。呼び出し元が「`public` 相当に匿名化・抜粋したプロンプト」のみを送信します。

### 5.3 LM Studio の既存 MCP Host 機能について
LM Studio（v0.3.17 以降）は `mcp.json` を通じて MCP Host として動作できます。既存の GitHub MCP や Filesystem MCP を併用する場合も、以下を徹底してください。
- Filesystem MCP を繋ぐ場合は、参照許可パスを明示的に絞る（無関係なシステム領域を渡さない）。
- GitHub MCP を繋ぐ場合、`local_only` および `private_cloud` の会話コンテキストを誤って GitHub パブリックリポジトリの Issue/ファイルへ書き込ませないようシステムプロンプトで禁止する。

---

## 6. Artifacts / Memory / Handoffs 仕様

### 6.1 3軸の役割境界と詳細ルール

| 軸 | 主な役割 | 更新パターン | 特徴・設計上の取り決め |
| :--- | :--- | :--- | :--- |
| **Artifacts** | 調査結果・設計書・**独立 PWA アプリ** 等の永続成果物 | 作成・追記・アプリ更新 | **1 Artifact = 1 独立 PWA**（`/apps/hub/` 管理画面含む）＋ 必要に応じて Markdown ドキュメント |
| **Memory** | エージェントが前提として読む「今の状態・好み・進行中方針」 | **上書き更新**（トピック別短文を維持） | `role_scopes` で可視性分離。**承認なし自動保存 ＋ 履歴・ロール制限・楽観ロック** で保護。個別プロジェクト記憶は Antigravity ネイティブに委譲 |
| **Handoffs** | **ロールをまたぐ依頼** ＋ **PWA からの人間起点起票** | 状態遷移 ＋ 結果追記 | `target_role`（必須）＋ `target_agent`（任意）。プル型キュー（初期通知なし）。限定メモリは丸ごと見せず必要要約のみ記載 |

#### Memory ロール可視性（`role_scopes`）× 機密レベル（`sensitivity`）マトリクス

| メモリ区分 | `role_scopes` | `sensitivity` / 保存先 | 扱う内容の例・運用方針 |
| :--- | :--- | :--- | :--- |
| **全ロール共通** | `["shared"]` | `private_cloud`（AWS DynamoDB）<br>※公開基本方針のみ GitHub（`public`） | 回答スタイル、言語方針、自分の大枠プロファイル、横断目標 |
| **秘書ロール限定** | `["secretary"]` | `private_cloud`（AWS DynamoDB）<br>※認証・極秘は `local-private/`（`local_only`） | 日常の予定傾向、生活習慣、人間関係メモ、外部サービス連携の前提 |
| **無検閲ロール限定** | `["uncensored"]` | `private_cloud`（AWS DynamoDB）<br>※クラウド不可は `local-private/`（`local_only`） | 創作の世界観・キャラ設定、表現制約緩和が要る思考実験や個人相談の文脈 |
| **コーディング横断** | `["coding"]` | `private_cloud`（AWS DynamoDB、最小限） | 複数プロジェクト横断の技術方針・共通環境メモのみ<br>**※個別プロジェクトの記憶は Antigravity ネイティブの仕組みへ委譲し、ここには重複登録しない** |

#### Memory の「承認なし自動保存 ＋ 事後ロールバック型」ガードレール
普段の運用摩擦を減らすためエージェントによる承認なし更新を許可する一方、API 層で以下を強制します。
1. **トークン単位のロール権限分離**: Authorizer で `allowed_roles` を検証し、他ロール領域の読込・書込や未許可の `shared` 改変を防ぐ。
2. **更新履歴の自動退避**: 上書き保存時に旧版を `SK = VER#<version>` として自動保存し、管理画面 PWA（`/apps/hub/`）からいつでもロールバック可能にする。
3. **楽観ロック（`version`）とサイズ上限**: 同時更新による先書き消失と、冗長ログ蓄積による肥大化を防ぐ。
4. **`local_only` セッションの分離**: 認証情報や完全ローカル相談を扱うセッションでは AWS API を呼び出さない。

### 6.2 ファイル命名規則（ローカル・テンプレート参照時）
- **Artifact**: `artifacts/YYYYMMDD_<slug>.md`（PWA の場合は `/apps/<app-slug>/`）
- **Handoff**: `handoffs/inbox/YYYYMMDD_<from>-to-<to>_<slug>.md`
  - `<from>`, `<to>` は `antigravity` / `meta-muse` / `lm-studio` / `featherless-ai` / `user`（またはロール名）を使用

### 6.3 共通メタデータスキーマ（YAML frontmatter / DynamoDB 属性対応）

| キー | 必須 | 値の例・制約 |
| :--- | :---: | :--- |
| `id` | 必須 | `art-YYYYMMDD-001` / `mem-<slug>-001` / `ho-YYYYMMDD-001` |
| `type` | 必須 | `artifact` / `memory` / `handoff` |
| `title` | 必須 | 日本語の簡潔なタイトル |
| `author_agent` | 必須 | `antigravity` / `meta-muse` / `lm-studio` / `featherless-ai` / `user` |
| `status` | 必須 | Artifact・Memory: `draft` / `active` / `archived`<br>Handoff: `pending` / `in_progress` / `done` / `blocked` / `cancelled` |
| `sensitivity` | 必須 | `public` / `private_cloud` / `local_only` |
| `role_scopes` | memory 必須 | `["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]` |
| `tier` | memory 任意 | `core`（常時読込） / `on_demand`（必要時のみ読込） |
| `version` | memory 推奨 | 整数（`1, 2, 3...` 楽観ロック・履歴管理用） |
| `target_role` | handoff 必須 | `secretary` / `coding` / `uncensored` / `user` |
| `target_agent` | handoff 任意 | 特定エージェント指定時のみ（例：`antigravity`, `lm-studio`） |
| `related_ids` | 任意 | 関連 Artifact / Memory ID の配列 |
| `artifact_kind` | artifact 推奨 | `pwa`（独立 PWA） / `doc`（Markdown 成果物） |
| `app_slug` | pwa 時必須 | `/apps/<app_slug>/` に対応するスラッグ（例：`hub`） |
| `tags` | 任意 | 配列（例：`[architecture, aws]`） |
| `created_at` | 必須 | ISO 8601 形式（例：`2026-12-09T17:10:00+09:00`） |
| `updated_at` | 必須 | ISO 8601 形式 |

### 6.4 ライフサイクル
- **Artifact / Memory**: `draft`（作成中・下書き） → `active`（合意済み・参照・稼働対象） → `archived`（陳腐化・統合済み）
- **Handoff**: `pending`（待機中） → `in_progress`（作業中） → `done`（結果・`related_ids` 追記後完了）／ 例外系：`blocked`（ユーザー確認待ち）、`cancelled`（取消）

---

## 7. セキュリティ・運用ルール

### 7.1 GitHub コミット前チェックリスト（Public リポジトリ保護）
`agent-hub` はパブリックリポジトリとして維持するため、`git commit` / `git push` の前に Antigravity（およびユーザー）は必ず以下を確認します。
1. `git status` で `.env` や `local-private/` がステージされていないこと。
2. `git diff --cached` に以下が含まれていないこと：
   - 実名・メールアドレス・電話番号・住所・家族/知人情報
   - API キー、トークン、パスワード、L2TP 事前共有鍵（PSK）、Cognito 実設定値
   - 自宅 LAN のプライベート IP、グローバル IP、DDNS ホスト名、VPN の詳細経路
   - 個人の予定・家計・医療・無検閲創作などの実メモリデータ
3. `sensitivity` が `public` 以外（`private_cloud` または `local_only`）のデータが追跡対象に含まれていないこと。

### 7.2 AWS 運用上のセキュリティ・コストガードレール
- **Cognito セルフサインアップ無効化の維持**: デプロイ後も一般ユーザーが新規登録できない設定を常に確認する。
- **トークンローテーションとロール別最小権限**: エージェント別 Bearer トークンは `allowed_roles` を絞ったうえで SSM Parameter Store で管理し、万一漏洩時は即座に差し替える。
- **サーバーレス・従量課金構成の維持**: NAT Gateway や常時稼働インスタンスを増設せず、低コストを保つ。
- **`local_only` 境界の厳守**: AWS 個人専用クラウドは強力だが外部クラウドであるため、API キー・認証情報・絶対に出したくない完全ローカル相談（`local_only`）は引き続き LM Studio + `local-private/` のみに留める。
