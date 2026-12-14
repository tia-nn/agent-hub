# AGENTS.md — マルチエージェント共通憲法

本リポジトリに関わるすべての AI エージェントは、作業開始前に本ファイルを遵守してください。詳細設計の正本は [docs/architecture.md](./docs/architecture.md) です。

## 1. 基本ルール
- **言語**: 思考メモ・成果物・コミットメッセージは原則 **日本語** で記述する（エージェント間の申し送り・コード識別子・標準技術用語は英語可）。
- **推測で断定しない**: 未確認の環境仕様・実機の権限・未実行の結果を事実として記載しない。未確認事項は「未確認」と明記する。
- **既存手段＋軽量クラウド API の活用**: 共通 MCP サーバーの新設は前提とせず、AWS 上の軽量 REST API（API Gateway + Lambda + DynamoDB：構築・デプロイ済み、実運用中）と既存の CLI・OpenAI 互換 API・既存 MCP / コネクターを組み合わせて運用する。
- **秘書・無検閲ロールのシステムプロンプト委譲**: 秘書・無検閲ロール（Meta Muse / OpenClaw ローカル）はそれぞれ独自の **Identity / Soul**（ペルソナ・システムプロンプト）を保持しているため、`agent-hub` 側ではシステムプロンプトを定義せず、接続経路・ロール権限・機密境界のみを定める。

## 2. データ分類（保存・公開境界 4区分 × ロール可視性 3区分）

すべてのデータ（Memory / Artifact / タスク移譲のプロンプト・添付資料・会話コンテキスト / アプリデータ）は、**「保存・公開境界」** と **「ロール可視性（`role_scopes`）」** の 2 軸で管理します。

### 2.1 保存・公開境界（どこに置いてよいか）

| 区分 | 扱い | 保存先・許容経路 | AWS API `sensitivity` |
| :--- | :--- | :--- | :---: |
| **`public`** | 公開可能・一般技術情報・匿名化済み知識 | GitHub パブリックリポジトリ（設計・ルール・コード・テンプレート）または AWS DynamoDB | 受理可 |
| **`private_cloud`** | 個人専用の共通メモリ・進行中プロジェクト・非公開 Artifacts・**無検閲／極秘相談（`local` / `credential` 除く）** | **AWS 個人専用クラウド**（認証付き DynamoDB + 独立 PWA 群）。OpenClaw パワーアップモード（Featherless AI）への送信可。GitHub 公開禁止 | 受理可 |
| **`local`** | 外部クラウド（AWS・Featherless AI・Google・Muse メール等）へ一切出したくないデータ・完全ローカル推論用 | **ローカル環境のみ**（OpenClaw ローカル / LM Studio 等）。GitHub・AWS・外部クラウド送信禁止 | 拒否（保存禁止） |
| **`credential`** | API キー・パスワード・秘密鍵・AWS トークン・VPN 詳細・実 LAN IP・機器型番等のクレデンシャル／接続秘匿情報 | **各常駐環境のネイティブ機構で個別管理（`agent-hub` 非管理）**。GitHub・AWS・Featherless AI・Muse メール・Google ドライブ等への保存・送信・エージェント間受け渡し禁止（オンデマンド実行時の自 VM 内参照のみ可） | 拒否（保存禁止） |

### 2.2 ロール可視性（`role_scopes`：どのロールに見せて・渡してよいか）

| 可視性区分 | 参照・受け渡しを許可するロール | 扱う内容の例 |
| :--- | :--- | :--- |
| **`shared`** | 全ロール共通（`coding` は隠すべきデータを持たないため **`shared` 扱い** とする） | 汎用方針、技術・開発メモ、横断目標、タスク移譲用に抽象化した要件 |
| **`secretary`** | `secretary`（Meta Muse / OpenClaw ローカル）※`task`（Gemini Tasks）へはタスクに必要な範囲のみ可 | 日常の予定傾向、生活習慣、人間関係メモ、外部サービス連携の前提 |
| **`uncensored`** | `uncensored`（OpenClaw ローカル〔LM Studio / Featherless AI〕）のみ。**他ロール・他エージェントへの持ち出し・移譲は一切禁止** | 創作の世界観・キャラ設定、表現制約緩和が必要な思考実験、極秘相談の文脈 |

- **タスク移譲時の越境ルール**: 異なるロールへタスクを移譲する際は、**移譲先ロールに許可されていないスコープのデータは原則渡さず、必要な要件だけを抽象化（`shared` 相当）して渡す**。`task`（Gemini Tasks）へは `uncensored`（および `local` / `credential`）を厳格に禁止し、`shared`・`secretary` のうちタスクに必要な範囲のみ渡してよい。

> [!WARNING]
> **書き込み・送信前の必須確認**
> 本リポジトリは設計・ルール・コード管理用のパブリックリポジトリ（`public`）として維持するため、`private_cloud`・`local`・`credential` のデータを Git 追跡対象へ書き込んではならない。
> また、`local`・`credential` の情報は AWS DynamoDB・Featherless AI・Muse メール・Google スプレッドシート／ドライブへ送信せず、`credential` はエージェント間のプロンプトや引数でも受け渡してはならない。

## 3. エージェント区分（常駐 / オンデマンド / 非同期定期）と 4ロール早見表

エージェントは **`secretary`（秘書）**・**`coding`（コーディング・技術タスク）**・**`uncensored`（無検閲）**・**`task`（タスク実行者）** の4つのロールに分かれ、実行環境の持ち方によって **常駐エージェント（独自 VM あり）**・**オンデマンドエージェント（独自 VM なし）**・**非同期（定期）エージェント** に区分します。

| エージェント             | 区分         | 担当ロール                      | 主担当・ポジション                                                                             | 実行環境・バックエンド                                                                                                                  |
| :----------------- | :--------- | :------------------------- | :------------------------------------------------------------------------------------ | :--------------------------------------------------------------------------------------------------------------------------- |
| **Meta Muse**      | **常駐**     | `secretary`                | 個人秘書①・スマホ窓口・日常管理・外部サービス操作（外部からは Muse メール経由）                                           | スマホアプリ ＋ **クラウド側常駐 VM**（自 VM 内で Antigravity を同期実行可）                                                                          |
| **OpenClaw（ローカル）** | **常駐**     | `secretary` / `uncensored` | 個人秘書②・無検閲の統合窓口・完全ローカル推論（同一 Identity/Soul で 2 モード切替）                                   | Windows デスクトップ **ローカル常駐 VM**（OpenClaw CLI）<br>・通常：**LM Studio**（外部クラウド送信なし・直叩きなし）<br>・パワーアップ：**Featherless AI**（クレデンシャル送信禁止） |
| **Antigravity**    | **オンデマンド** | `coding`                   | コーディング・AWS 基盤（CDK TypeScript / Lambda Python）開発・独立 PWA 開発・API 経由の Artifacts/Memory 管理 | **独自 VM を持たず、常駐エージェント（Meta Muse / OpenClaw）の VM 内またはユーザー環境（IDE）上で動作**（実行先環境上でセッション継続可）                                       |
| **Gemini Tasks**   | **非同期（定期）** | `task`                     | タスク実行者（他エージェントへ移譲しない自己完結型）・1日4回巡回の非同期バッチ・Google Workspace 作業・調査／データ解析・クレデンシャル不要なコード／パッチ生成 | Gemini アプリ（Task モード・個人 Google アカウント専用）＋ Google ドライブ／スプレッドシート（外部からの直接 API/CLI 起動不可） |

## 4. タスク移譲とエージェント連携マップ（同期ファースト）

タスクの移譲は **「その場で同期的に処理してもらう（同期ファースト）」** ことを基本とし、同期呼び出しできない境界（外部からの Meta Muse 宛て、および Gemini Tasks 宛て）のみ非同期手段（Muse メール／Google スプレッドシート＋ドライブキュー）を使用します。

### 4.1 移譲優先順位（ルーティング基準）
1. **データ分類（保存・公開境界 × ロール可視性）の確認（最優先）**
   - `credential` は各常駐環境のネイティブ管理に委譲し、エージェント間で受け渡さない（オンデマンド実行時の自 VM 内参照のみ可）。
   - `local`（外部クラウド推論へ一切出したくないデータ）は **OpenClaw（ローカル / LM Studio）** で処理する。
   - 異なるロールへ移譲する際は §2.2 の越境ルールに従い、移譲先ロールに許可されないスコープのデータは渡さず `shared` 相当へ抽象化して渡す（`uncensored` は OpenClaw ローカル以外へ持ち出し禁止）。
2. **コード実行・開発・ファイル/CLI 操作の要否（`coding`）**
   - 常駐エージェント（Meta Muse / OpenClaw）の VM 内で **Antigravity（CLI）** をオンデマンドで同期実行し、必要に応じて成果物を Git / AWS へ反映する（実行先 VM 上でセッション継続も可）。
3. **無検閲・表現制約の緩和要否（`uncensored`）**
   - 窓口は **OpenClaw（ローカル・同期 CLI）**
   - ローカルモデルの性能を超える長文・複雑な推論・高品質な創作は、同一 Identity / Soul の **パワーアップモード（Featherless AI バックエンド）** で処理（クレデンシャル送信禁止・クレデンシャルを扱ったセッションからの途中切替禁止。クレデンシャルを含まない通常会話なら途中切替可）
4. **日常の窓口・外部サービス操作（`secretary`）**
   - スケジュール・メール・SNS 等と連携した自律タスクや最初の相談窓口 → **Meta Muse**（他エージェントからの依頼は **Muse メール経由**）
5. **非同期バッチ作業（調査・データ解析・Google Workspace・自己完結コード等）（`task`）**
   - 数時間以内の非同期バッチで足りる重い調査・Deep Research 的な資料整理・データ解析・Google Workspace（Drive / Docs / Sheets）作業・クレデンシャル不要な範囲のコード／パッチ生成 → **Gemini Tasks**（他エージェントへ移譲しない自己完結型・**Google スプレッドシート＋ドライブキュー経由**・1日4回巡回・クレデンシャルおよび **`uncensored` の内容は渡さない**）

### 4.2 エージェント連携概要（発信元 × 宛先の詳細は [docs/architecture.md](./docs/architecture.md#31-発信元--宛先-連携マトリクス) 参照）

| 宛先（ロール）                                            | 呼び出し方式                                                | 同期不可の境界・制約                                             | 受け渡し経路                                                  |
| :------------------------------------------------- | :---------------------------------------------------- | :----------------------------------------------------- | :------------------------------------------------------ |
| **OpenClaw（ローカル）**（常駐 / `secretary`②・`uncensored`） | 同期 CLI 呼出（通常：LM Studio・直叩きなし / パワーアップ：Featherless AI） | Windows オフライン / 到達経路未確立時 / スマホ起点時（※コマンド・切替仕様・到達経路は未確認） | OpenClaw CLI 経由でその場実行（クレデンシャル受け渡し・パワーアップ送信禁止）           |
| **Antigravity**（オンデマンド / `coding`）                 | 同期 CLI 呼出（常駐 VM 内実行・非対話実行とセッション継続は Meta Muse VM で実機確認済み、OpenClaw VM でも同様に動作する前提） | 利用枠・レート制限時は委譲せず常駐エージェント自身が処理することも可                                                   | **Meta Muse / OpenClaw の自 VM 内で直接同期実行**（VM 内クレデンシャル参照可） |
| **Meta Muse**（常駐 / `secretary`①）                   | **非同期のみ**                                             | **外部からの API 起動手段なし**                                   | **Muse メール経由**（認証情報・クレデンシャル記載禁止）                        |
| **Gemini Tasks**（非同期・定期 / `task`） | **非同期のみ**                                             | **外部からの API/CLI 起動不可・個人アカウント専用・1日4回（6時間おき）巡回** | **Google スプレッドシート（キュー）＋ ドライブ（`inbox/`・`outbox/`）経由**（クレデンシャル・`uncensored` 内容の記載/受け渡し禁止・ドライブ非公開固定） |

## 5. Artifacts / Memory 共通規約（2軸構成）

- **正本（Single Source of Truth）**: 運用データ（`artifact` / `memory`）およびアプリデータの正本は **AWS DynamoDB（構築・デプロイ済み）** とし、`templates/` はフォーマット定義として使用する。
- **Artifacts（1 Artifact = 1 軽量独立 PWA）**:
  - Artifact は原則 **1つずつ独立インストールできる軽量独立 PWA（`/apps/<app-slug>/`、`index.html` + `app.js` 分離・厳格 CSP 対応、Android/PC 向け・iOS 対象外）** として提供し、`agent-hub` 管理画面（Artifacts / Memory / 権限の **3タブ構成**）自体も 1 つの Artifact PWA（`/apps/hub/`）とする。
  - Artifact にも `role_scopes`（**必須**・うっかり `shared` 公開を防止）を適用し、Memory と同じ Authorizer でロール可視性を制御する。`agent-hub`（Public）には基盤と標準 PWA（`/apps/hub/` 等）のみを置き、`public` でも本リポジトリに公開しない個人ツールや非公開 PWA は個人用 Private リポジトリまたは Git なし（S3 正本）で管理し、AWS ログイン不要の **PWA バンドル API（`/agent/apps/{slug}/bundle`、`deployable_apps` 制御・JSON/ZIP 両対応、`infra/scripts/deploy_pwa_api.py`）** で個別デプロイする（CDK `BucketDeployment` は `prune: false`、予約 slug `hub` は API 変更禁止）。
  - 個別 PWA 汎用データ API としてブラウザ向け `/web/apps/{slug}/records` に加え、エージェント向け `/agent/apps/{slug}/records`（`allowed_apps` 制御）を提供する。
- **Memory（ロール別可視性・ネイティブ委譲・履歴保護）**:
  - §2.2 の `role_scopes`（`shared` / `secretary` / `uncensored`。※`coding` は `shared` 扱い、`task` は AWS 非接続のため対象外）で可視性を分離し、許可外ロールのメモリは API 層で遮断する。
  - **プロジェクト固有のコーディング記憶は Antigravity ネイティブの仕組みへ委譲** し、`agent-hub` のメモリにはプロジェクト横断の最小限の方針のみを置く。
  - REST API は `POST`（新規作成）と `PUT`（`expected_version` 指定更新）に分離し、更新時は `TransactWriteItems` で旧版を `VER#<6桁ゼロ埋め>`（**TTL 約 3 ヶ月〔90日〕** で自動整理）へ退避して管理画面 PWA から非破壊ロールバック可能とする。
- **必須メタデータ（YAML frontmatter / DynamoDB 属性共通）**:
  - `id`, `type` (`artifact` / `memory`), `title`, `author_agent`, `status`, `sensitivity` (`public` / `private_cloud`), `role_scopes`（必須）, `tier` (`memory` 任意), `version` (`artifact` / `memory` 楽観ロック用・自動管理), `artifact_kind` (`artifact` 推奨), `app_slug` (`pwa` 時必須), `related_ids`, `tags`, `created_at`, `updated_at`
- **転記禁止**: `credential`・`local` を GitHub・AWS・Featherless AI・Muse メール・Google スプレッドシート／ドライブへ転記・送信しない（`credential` はエージェント間でも受け渡さない）。また `private_cloud` の内容を GitHub パブリックリポジトリへ転記しない。
