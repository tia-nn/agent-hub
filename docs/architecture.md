# マルチエージェント連携基盤 設計書（Architecture）

本ドキュメントは、**Antigravity**・**Meta Muse**・**OpenClaw（ローカル）**・**Featherless AI** の4エージェントを **3つのロール（`secretary` / `coding` / `uncensored`）** と **2つの軸（Artifacts / Memory）** に沿って、**同期ファースト**で安全かつ効率的に連携させるための設計書です。

---

## 1. システム全体アーキテクチャ

本基盤は **「共通 MCP サーバーを新設せず、AWS 上の軽量 REST API と各環境にある既存 CLI・API・コネクター／MCP を組み合わせる」** 方針で設計されています。

- **3つのエージェントロール**:
  - `secretary`（秘書）: Meta Muse（スマホ窓口・日常管理）、OpenClaw ローカル（個人秘書②）
  - `coding`（コーディング・技術タスク）: Antigravity
  - `uncensored`（無検閲）: OpenClaw ローカル（LM Studio 等ローカル LLM バックエンド）、Featherless AI（クラウド大規模無検閲）
  - ※秘書ロールのシステムプロンプト／ペルソナは **OpenClaw 側の Identity / Soul** に委譲し、`agent-hub` 側では定義しません。またローカル LLM への **LM Studio API 直叩きはまずは行わず、すべて OpenClaw CLI 経由** で呼び出します。
- **2つの軸（同期ファースト前提のシンプル構成）**:
  - **Artifacts**: **1 Artifact = 1 独立 PWA**（`agent-hub` 管理画面自体も 1 つの Artifact PWA `/apps/hub/`〔Artifacts / Memory の **2タブ構成**〕として提供、外出先思いつきやローカル作業依頼を溜める **アイデアメモ用 Artifact PWA〔例：`/apps/ideas/`〕** も独立 PWA として運用）＋ 必要に応じて Markdown 成果物
  - **Memory**: ロール可視性（`shared` / `secretary` / `coding` / `uncensored`）で分離された共通メモリ（※個別プロジェクトの記憶は Antigravity ネイティブ機能へ委譲）

実データの扱いと公開範囲を分離するため、以下の **3層構造** を採用しています。

1. **GitHub パブリックリポジトリ（`agent-hub`）**: 設計書・憲法（`AGENTS.md`）・SKILL・テンプレート・AWS インフラ/アプリコード（`infra/`・`backend/`・`web/`：構築予定）の置き場。個人の実データは置かない。
2. **AWS 個人専用クラウド（構築予定）**: `memory` / `artifacts` および各 PWA データの正本（**DynamoDB**）と、個人認証付き **独立 PWA 群（S3 + CloudFront + Cognito）**、および **API Gateway + Lambda（Python）**。
3. **ローカル秘匿層（`local-private/`、`.gitignore` 除外）**: API キー・認証情報・VPN 実設定・外部クラウドへも上げない完全ローカル相談（`local_only`）の隔離先。

```mermaid
flowchart TB
    User["ユーザー（Android / PC ブラウザ・各独立 PWA）"]

    subgraph Mobile["モバイル環境"]
        Muse["Meta Muse（OpenClaw・秘書ロール①・スマホアプリ）"]
        MuseMail["Muse メール（Meta Muse への非同期依頼窓口）"]
    end

    subgraph Linux["Linux ワークスペース"]
        AGY["Antigravity（コーディングロール・ステートレス同期 CLI / ローカル開発）"]
        LocalPriv["ローカル秘匿層 local-private/（Git 追跡外・local_only）"]
    end

    subgraph Windows["Windows デスクトップ"]
        OCLocal["OpenClaw ローカル（秘書ロール② / 無検閲ロール・LM Studio バックエンド）"]
    end

    subgraph GitHubRepo["GitHub パブリックリポジトリ agent-hub"]
        Repo["設計・憲法・SKILL・テンプレート・IaC/API/PWA コード（実データなし）"]
    end

    subgraph AWS["AWS 個人専用クラウド（構築予定）"]
        CF["CloudFront + S3（OAC・/apps/hub/ 2タブ管理PWA ＋ /apps/ideas/ 等 個別Artifact PWA群）"]
        Cognito["Cognito User Pool（セルフサインアップ無効・MFA・/auth/callback 共通）"]
        APIGW["API Gateway HTTP API（Cognito JWT / ロール別 Bearer 認証）"]
        Lambda["Lambda Python（CRUD API / Authorizer / 汎用PWAデータAPI）"]
        DDB["DynamoDB agent-hub-items（Artifacts・Memory履歴・PWAデータ正本）"]
    end

    subgraph ExternalAI["外部推論 API"]
        Featherless["Featherless AI（無検閲大規模モデル API）"]
    end

    User -->|"各独立 PWA 取得・閲覧（アイデアメモ /apps/ideas/ 含む）"| CF
    User -->|"PKCE ログイン"| Cognito
    User -->|"JWT 付き API 呼出"| APIGW
    User --> Muse
    User -->|"ローカルプロジェクト作業指示（アイデアメモ確認後）"| AGY
    User --> OCLocal

    CF -.->|"HTML/JS/CSS（実データなし）"| User
    APIGW --> Lambda
    Lambda --> DDB

    AGY -->|"git / gh CLI（コード・設計のみ）"| Repo
    AGY -->|"HTTPS + Bearer（coding / shared）"| APIGW
    AGY -->|"同期 CLI 呼出（LM Studio 直叩きなし・経路未確認）"| OCLocal
    AGY -->|"同期 API（public 抜粋のみ）"| Featherless
    AGY -->|"Muse メール経由で非同期依頼（local_only 禁止）"| MuseMail
    MuseMail --> Muse
    AGY <-->|"local_only / 構築前一時退避"| LocalPriv

    Muse <-->|"AWS HTTP API（目標・仕様未確認）"| APIGW
    OCLocal <-->|"任意: AWS API 参照（local_only 送信禁止）"| APIGW
    OCLocal <-->|"ローカル完結データ参照"| LocalPriv
```

---

## 2. 各エージェントの役割と責務境界

| エージェント | 担当ロール | 位置づけ | 強み・担当領域 | やらないこと（移譲すべき作業） | 実行環境・接続手段 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Antigravity** | `coding` | 開発・自動化・ハブ役 | コーディング、AWS 基盤（CDK/Python）開発・デプロイ、独立 PWA 作成、テスト、CLI 実行、API 経由の Artifacts/Memory 管理（個別プロジェクト記憶は Antigravity ネイティブ機能へ委譲） | 外部サービス（Gmail 等）の日常代行、無検閲・表現制約緩和が必要な創作、スマホからの即時窓口 | Linux 等ワークスペース（`git`, `gh`, `cdk`, `curl`, SKILL）<br>・ステートレス作業は同期 CLI 呼出<br>・ローカル開発は端末上で対話実行 |
| **Meta Muse** | `secretary` | 個人秘書①（日常・外部窓口） | スマホからの自律タスク実行、外部アプリ連携（スケジュール・メール・SNS 等）、情報収集と Muse メール窓口での受付（※Identity/Soul は OpenClaw 管理） | ローカルコード編集、認証情報や `local_only` 情報の外部送信、GitHub への個人情報書き込み、無検閲の大規模推論 | スマホアプリ（OpenClaw・コネクター ※API 連携仕様は未確認）＋ **Muse メール経由** |
| **OpenClaw（ローカル）** | `secretary` / `uncensored` | 個人秘書②（ローカル・無検閲） | 外部送信ゼロのプライバシー保護、無検閲対応、個人秘書の機密相談、LM Studio バックエンドのオフライン・低コスト推論（※Identity/Soul は OpenClaw 管理） | リポジトリ全体の大規模コード変更、クラウド並みの超長文・超大規模モデル推論 | Windows デスクトップ（**OpenClaw CLI** 経由、LM Studio 直叩きなし ※具体コマンド・到達経路は未確認） |
| **Featherless AI** | `uncensored` | 無検閲大規模推論エンジン | ローカル GPU で動かない大規模オープンウェイトモデルを使った深い推論・長文分析・高品質な創作 | ファイル操作やコマンド実行、`local_only` / `private_cloud` 情報を含む処理（外部クラウド API のため） | クラウド（`https://api.featherless.ai/v1`） |

---

## 3. エージェント連携マップ・Antigravity 2パターン・ルーティング

タスクの移譲は **「その場で同期的に処理してもらう（同期ファースト）」** ことを基本とし、構造上同期呼び出しできない境界のみ非同期手段（Muse メール／アイデアメモ用 Artifact PWA）を用います。

### 3.1 全エージェント連携マップ

| 宛先エージェント（ロール） | 呼び出し・受け渡し方式 | 到達できない／非同期になる境界 | 補足・ガードレール |
| :--- | :--- | :--- | :--- |
| **OpenClaw（ローカル）**<br>（`secretary`② / `uncensored`） | **同期 CLI 呼び出し**（LM Studio バックエンド・直叩きなし） | Windows PC オフライン時・到達経路未確立時 | `local_only` 処理の唯一の推論先。具体 CLI コマンド・Linux 等からの到達経路は **実機未確認** |
| **Featherless AI**（`uncensored` 大規模） | **同期 API**（クラウド OpenAI 互換 API） | なし（クラウド常時稼働） | ステートレス。`public` 相当の非機密抜粋のみ送信（AWS トークン非付与） |
| **Antigravity**（`coding`）<br>パターン①（ステートレス） | **同期 CLI 呼び出し**（到達可能時） | 呼び出し元端末から CLI 到達不可時 | 具体的な非対話 CLI コマンド・外部端末からの到達経路は **実機未確認** |
| **Antigravity**（`coding`）<br>パターン②（ローカル依存） | **非同期（人間起点）**：**アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）** に記録 | **端末ローカルの作業ツリー・IDE 状態に依存するため同期不可** | ローカル端末で対象プロジェクトを開いた際に人間が Antigravity へ指示 |
| **Meta Muse**（`secretary`①） | **非同期：Muse メール経由** | **外部から API 起動する方法がないため常時メール経由** | 外部メール経路のため `local_only`・認証情報は送信禁止 |

### 3.2 Antigravity 呼び出しの 2 パターン整理

Antigravity への依頼は、**「端末ローカルに開いているプロジェクトの作業状態に依存するか」** で明確に 2 分されます。

| 区分 | 対象タスクの例 | 同期呼び出し | 理由・制約 | 推奨する依頼・実行経路 |
| :--- | :--- | :---: | :--- | :--- |
| **パターン ①<br>ステートレス／自己完結タスク** | ・新規の独立 Artifact PWA（HTML ペライチ）の実装<br>・単発スクリプト作成、データ変換、技術調査<br>・リモート repo / AWS API だけで完結する独立タスク | **可能**<br>（CLI 経由） | 特定端末の未コミット差分や IDE セッション状態に依存せず、プロンプト（＋必要な公開 / AWS 情報）だけで自己完結して実行できるため | **その場で同期実行**（CLI 経由で呼び出し、生成した Artifact を AWS へ反映）<br>※実際の非対話 CLI コマンド・外部端末からの到達経路は**実機未確認** |
| **パターン ②<br>ローカルワークスペース依存タスク** | ・端末ローカルに開いている進行中プロジェクトのコード修正<br>・未コミット変更・ローカル DB/Docker・秘匿 `.env` 前提の改修<br>・Antigravity ネイティブのプロジェクト記憶に依存する継続作業 | **不可**<br>（外部・別ロールから直接実行不可） | 対象ファイル・作業ツリー・ローカル環境・ネイティブ記憶が特定ローカル端末のワークスペースに閉じており、別ロールやスマホから安全に割り込めないため | **アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）** に修正案やメモを残し、ローカル端末で該当プロジェクトを開いた際に人間が Antigravity へ指示する |

### 3.3 タスク移譲優先順位（ガードレール順）とルーティング決定木

1. **機密性・外部送信可否（最優先）**: `local_only` → **OpenClaw（ローカル）**（`local-private/` 完結）／ `private_cloud` → **AWS 個人専用クラウド**（Featherless AI・GitHub 送信禁止）
2. **コーディング・システム実行（`coding`）**: ステートレスなら **Antigravity 同期 CLI**、ローカルプロジェクト改修なら **アイデアメモ Artifact PWA → ローカル Antigravity**
3. **無検閲・表現制約緩和（`uncensored`）**: 軽量〜中規模 → **OpenClaw（ローカル）同期 CLI** ／ 大規模・長文（`public` 抜粋のみ） → **Featherless AI 同期 API**
4. **日常秘書・外部サービス操作（`secretary`）**: **Meta Muse**（他エージェントからの依頼は **Muse メール経由**）

```mermaid
flowchart TD
    Start["タスク発生"] --> Q1{"認証情報・外部クラウド送信不可（local_only）か？"}
    Q1 -->|"はい（local_only）"| OC1["OpenClaw（ローカル）へ同期 CLI 呼出（local-private/ 完結）"]
    Q1 -->|"いいえ"| Q2{"コード編集・CDK/CLI・PWA 開発が必要か？"}
    Q2 -->|"はい"| Q2a{"ローカル端末の進行中プロジェクト状態に依存するか？"}
    Q2a -->|"いいえ（ステートレス／自己完結）"| AGY1["Antigravity パターン①：同期 CLI で実行"]
    Q2a -->|"はい（ローカルワークスペース依存）"| AGY2["Antigravity パターン②：アイデアメモ Artifact PWA に記録し人間がローカルで指示"]
    Q2 -->|"いいえ"| Q3{"無検閲・表現制約緩和が必要か？"}
    Q3 -->|"はい"| Q4{"ローカル LLM 性能を超える大規模推論・長文か？"}
    Q4 -->|"はい（public 抜粋のみ）"| Feather["Featherless AI へ同期 API 呼出（結果は AWS private_cloud 等へ保存）"]
    Q4 -->|"いいえ"| OC2["OpenClaw（ローカル）へ同期 CLI 呼出"]
    Q3 -->|"いいえ"| Q5{"外部アプリ操作・日常秘書タスクか？"}
    Q5 -->|"はい"| Muse["Meta Muse へ依頼（外部からは Muse メール経由・local_only 禁止）"]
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
  - **最新アイテム（Artifacts / Memory）**: `PK = ITEM#<id>`, `SK = META`
  - **Memory 更新履歴スナップショット（ロールバック用）**: `PK = ITEM#<id>`, `SK = VER#<version>`
  - **個別 Artifact PWA 汎用データ領域**: `PK = APP#<app_slug>`, `SK = DATA#<key>`
  - **GSI1（種別・更新日時順一覧用）**: `GSI1PK = TYPE#<artifact|memory>`, `GSI1SK = <updated_at>#<id>`
- **主要属性（`ITEM#<id>` / `META`）**:
  - `id`（例：`art-20261209-001`, `mem-profile-001`）
  - `type`（`artifact` / `memory`）
  - `title`, `body_md`, `status`, `sensitivity`（`public` / `private_cloud`）
  - `author_agent`, `tags`（List/Set）, `created_at`, `updated_at`（ISO 8601）
  - **Memory 用属性**: `role_scopes`（`["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]`）, `tier`（`core` / `on_demand`）, `version`（楽観ロック用整数）
  - **Artifact 用属性**: `artifact_kind`（`pwa` / `doc`）, `app_slug`（`pwa` 時の `/apps/<app_slug>/` 識別子）, `related_ids`（関連 Artifact/Memory ID 配列）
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
    ├── hub/                    # agent-hub 管理画面 Artifact（2タブ PWA）
    │   ├── index.html
    │   ├── app.js / style.css
    │   ├── manifest.webmanifest  (id / start_url / scope = "/apps/hub/")
    │   ├── sw.js               (scope = "/apps/hub/")
    │   └── icons/
    ├── ideas/                  # （例）アイデアメモ用 Artifact PWA（外出先メモ・ローカル改修依頼メモ）
    │   ├── index.html
    │   ├── manifest.webmanifest  (id / start_url / scope = "/apps/ideas/")
    │   └── sw.js               (scope = "/apps/ideas/")
    └── <app-slug>/             # その他の個別 Artifact PWA（アプリ単位で独立インストール）
        ├── index.html
        ├── manifest.webmanifest  (id / start_url / scope = "/apps/<app-slug>/")
        ├── sw.js               (scope = "/apps/<app-slug>/")
        └── icons/
```

#### 独立インストールと DB 連携の仕組み
- **独立マニフェスト＆ Service Worker**: 各 `/apps/<app-slug>/manifest.webmanifest` で `id`・`start_url`・`scope` を自身のパスに限定し、`sw.js` も各サブパス配下で独立登録することで、Android / PC（Chrome 等）上でそれぞれ別のアプリとしてホーム画面・デスクトップへインストールできます（※**iOS 端末はサポート対象外**）。
- **汎用 DynamoDB データ API**: 個別 Artifact PWA（`/apps/ideas/` 等）が専用 Lambda を毎回書かなくても DB 連携できるよう、共通 API（例：`/web/apps/{slug}/records/{key}` → DynamoDB `PK = APP#<slug>, SK = DATA#<key>`）を提供します。独自計算や外部連携が必要なアプリのみ専用ルートを追加します。
- **管理画面 Artifact（`/apps/hub/`）の 2タブ構成**:
  1. **Artifacts タブ**: 登録済み Artifact 一覧、各独立 PWA（`/apps/ideas/` 等 `/apps/<app-slug>/`）へのランチャーリンク、Markdown Artifact 閲覧
  2. **Memory タブ**: ロール別フィルタ（`shared` / `secretary` / `coding` / `uncensored`）、作成・編集、**直近更新の履歴閲覧と 1 クリックロールバック**

#### PWA セキュリティ要件
- **XSS 対策**: Markdown → HTML 変換（`marked` 等）の描画時は、必ず **`DOMPurify` によるサニタイズ** を通してから DOM へ挿入する（JWT 保護のため必須）。
- **Service Worker キャッシュ方針**: 各アプリ自身のアプリシェル（HTML/JS/CSS/アイコン）のみをキャッシュ対象とし、**認証済み API レスポンスは絶対にキャッシュしない**。
- **CORS 制限**: API Gateway の CORS 設定は CloudFront 配信オリジンのみに限定する（`*` 許可はしない）。

---

## 5. エージェント間連携方式

### 5.1 同期呼び出し（基本・ファースト）
1. **OpenClaw（ローカル / LM Studio バックエンド・同期 CLI）**
   - Windows デスクトップ上の OpenClaw を **CLI 経由で同期呼び出し** する。**まずは LM Studio API への直叩きは行わない。**
   - 具体的な CLI コマンドおよび Linux 等からの到達経路（RTX1200 VPN 経由の SSH 実行等）は **実機未確認** のため、確認後に `.env`（`OPENCLAW_LOCAL_CLI` 等）へ設定する。実 IP や接続認証情報は GitHub や AWS に置かない。
2. **Featherless AI（クラウド OpenAI 互換 API）**
   - エンドポイント `https://api.featherless.ai/v1` に対し、`FEATHERLESS_API_KEY` を Bearer トークンとして渡す。
   - **ステートレス・非機密原則**: `local_only` および `private_cloud` のデータは送らず、AWS API トークンも渡さない。呼び出し元が「`public` 相当に匿名化・抜粋したプロンプト」のみを送信する。
3. **Antigravity（ステートレス同期 CLI — パターン①）**
   - 新規 Artifact PWA の生成や単発スクリプト・技術調査など自己完結タスクを CLI 経由で同期実行する（具体的な非対話コマンド・外部端末からの到達経路は実機未確認）。
4. **AWS 個人専用クラウド API（共通 Memory / Artifact 読み書き）**
   - 各エージェント（構築後）が API Gateway 経由で `agent-hub-items` の `memory` / `artifact` を読み書きする。API 仕様案は [.agents/skills/multi-agent-hub/references/api-patterns.md](../.agents/skills/multi-agent-hub/references/api-patterns.md) を参照。

### 5.2 非同期受け渡し（同期できない境界のみ）
- **Meta Muse 宛て（Muse メール経由）**:
  - 外部から Meta Muse を直接起動する API がないため、他エージェントや人間からの非同期依頼は **Muse メール経由** で送る（※外部メール経路を通るため、`local_only`・認証情報は送信禁止）。
- **Antigravity パターン②宛て（アイデアメモ用 Artifact PWA 経由）**:
  - ローカル端末で開いているプロジェクトの改修など、外部から同期実行できないタスクは **アイデアメモ用 Artifact PWA（例：`/apps/ideas/`）** に記録しておき、ローカル端末で対象プロジェクトを開いた際に人間が Antigravity へ指示する。

### 5.3 OpenClaw（ローカル）の外部ツール連携時の隔離ポイント
- ローカルの参照許可パスは `local-private/` 等必要な範囲に限定する。
- GitHub 連携を利用する場合でも、`local_only` および `private_cloud` の会話コンテキストを誤って GitHub パブリックリポジトリへ書き込ませないよう徹底する。

---

## 6. Artifacts / Memory 仕様

### 6.1 2軸の役割境界と詳細ルール

| 軸 | 主な役割 | 更新パターン | 特徴・設計上の取り決め |
| :--- | :--- | :--- | :--- |
| **Artifacts** | 調査結果・設計書・**独立 PWA アプリ** 等の永続成果物 | 作成・追記・アプリ更新 | **1 Artifact = 1 独立 PWA**（`/apps/hub/` 2タブ管理画面、`/apps/ideas/` アイデアメモ含む）＋ 必要に応じて Markdown ドキュメント |
| **Memory** | エージェントが前提として読む「今の状態・好み・進行中方針」 | **上書き更新**（トピック別短文を維持） | `role_scopes` で可視性分離。**承認なし自動保存 ＋ 履歴・ロール制限・楽観ロック** で保護。個別プロジェクト記憶は Antigravity ネイティブに委譲 |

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

### 6.3 共通メタデータスキーマ（YAML frontmatter / DynamoDB 属性対応）

| キー | 必須 | 値の例・制約 |
| :--- | :---: | :--- |
| `id` | 必須 | `art-YYYYMMDD-001` / `mem-<slug>-001` |
| `type` | 必須 | `artifact` / `memory` |
| `title` | 必須 | 日本語の簡潔なタイトル |
| `author_agent` | 必須 | `antigravity` / `meta-muse` / `openclaw-local` / `featherless-ai` / `user` |
| `status` | 必須 | `draft` / `active` / `archived` |
| `sensitivity` | 必須 | `public` / `private_cloud` / `local_only` |
| `role_scopes` | memory 必須 | `["shared"]` / `["secretary"]` / `["coding"]` / `["uncensored"]` |
| `tier` | memory 任意 | `core`（常時読込） / `on_demand`（必要時のみ読込） |
| `version` | memory 推奨 | 整数（`1, 2, 3...` 楽観ロック・履歴管理用） |
| `artifact_kind` | artifact 推奨 | `pwa`（独立 PWA） / `doc`（Markdown 成果物） |
| `app_slug` | pwa 時必須 | `/apps/<app_slug>/` に対応するスラッグ（例：`hub`, `ideas`） |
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
- **`local_only` 境界の厳守**: AWS 個人専用クラウドは強力だが外部クラウドであるため、API キー・認証情報・絶対に出したくない完全ローカル相談（`local_only`）は引き続き OpenClaw（ローカル）+ `local-private/` のみに留める。
