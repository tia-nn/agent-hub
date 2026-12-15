# エージェント間タスク移譲の仕組みと基準

本ドキュメントは、`agent-hub` における **4エージェント・4ロール構成** の責務境界、タスク移譲の優先順位（ルーティング基準）、同期・非同期の連携経路、および機密ガードレールをまとめた詳細ガイドです。全体アーキテクチャの正本は [docs/architecture.md](./architecture.md)、共通憲法は [AGENTS.md](../AGENTS.md) を参照してください。

---

## 1. エージェント区分（常駐 / オンデマンド）と 4ロールの責務境界

本基盤では、4つのエージェントを **`secretary`（秘書）**・**`coding`（コーディング・技術タスク）**・**`uncensored`（無検閲）**・**`task`（タスク実行者）** の4ロールに分類し、実行環境の持ち方によって **常駐エージェント**（独自の常駐 VM・窓口を持つ）と **オンデマンドエージェント**（独自 VM を持たず、常駐 VM やユーザー環境から CLI またはブラウザ経由で呼び出す）に区分しています。

| エージェント             | 区分              | 担当ロール                      | 識別子（`author_agent`） | 主担当・強み                                                                                                | やらないこと（他ロールへ移譲）                                                                                                               | 実行環境・バックエンド                                                                                              |
| :----------------- | :-------------- | :------------------------- | :------------------ | :---------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------- |
| **Meta Muse**      | **常駐**          | `secretary`                | `meta-muse`         | 個人秘書①・スマホ窓口・日常管理・外部サービス操作（スケジュール・メール・SNS 等）・**クラウド側常駐 VM でのオンデマンド Antigravity 実行・ブラウザからの Gemini Tasks 直接操作** | 認証情報・クレデンシャルの外部送信、GitHub への個人情報書き込み、無検閲の大規模推論（コード編集・独立 PWA 実装・PR 作成の直接実行は可能で実績あり。大きな開発は `coding` へ委譲を優先するが、利用枠等の都合で委譲しない判断も可） | スマホアプリ ＋ **クラウド側常駐 VM**（外部からは **Muse メール経由**、AWS API へは Bearer トークンで直接接続・実機確認済み）                         |
| **OpenClaw（ローカル）** | **常駐**          | `secretary` / `uncensored` | `openclaw-local`    | 個人秘書②・無検閲ロールの統合窓口・完全ローカル推論・大規模推論（パワーアップモード）・**自 VM 内でのオンデマンド Antigravity 実行・ブラウザからの Gemini Tasks 直接操作** | 大規模コード実装の自前処理（自 VM 内の `coding` へ移譲を優先するが、利用枠・レート制限等の都合で委譲しない判断も可）、クレデンシャル・接続秘匿情報の外部／Featherless バックエンド送信                      | Windows デスクトップ **ローカル常駐 VM**（OpenClaw CLI）<br>・通常：**LM Studio**（API 直叩きなし）<br>・パワーアップ：**Featherless AI** |
| **Antigravity**    | **オンデマンド（CLI）** | `coding`                   | `antigravity`       | コーディング、AWS 基盤（CDK TypeScript / Lambda Python）開発・デプロイ、独立 PWA 開発、テスト、CLI 実行、API 経由の Artifacts/Memory 管理 | 日常の外部サービス操作（Gmail 等）、無検閲・表現制約緩和が要る推論（Featherless AI 直叩きも含め禁止）、スマホ起点の即時窓口、Gemini Tasks への移譲 | **独自 VM を持たず、常駐エージェント（Meta Muse / OpenClaw）の VM 内またはユーザー環境（IDE）上で動作**（セッション継続可）                          |
| **Gemini Tasks**   | **オンデマンド（ブラウザ）** | `task`                     | `gemini-tasks`（※AWS 非接続のため Artifact/Memory の `author_agent` としては未使用） | タスク実行者（他エージェントへ移譲しない自己完結型）・Google Workspace 操作、Deep Research 的な調査・データ解析・クレデンシャル不要な範囲のコード／パッチ生成 | 他エージェントへの再移譲（VM 内 `agy` 起動等）、クレデンシャル必須の反映作業（`git push`/PR作成・AWS デプロイ等、`coding` へ）、`uncensored` の内容の受け渡し・処理（`uncensored` へ）、即時スマホ対応・日常秘書業務（`secretary` へ）、クレデンシャルの取り扱い | Gemini アプリ（Task モード・個人 Google アカウント専用）。**常駐エージェント（Meta Muse / OpenClaw）内のブラウザから直接開いて指示・画面上で回収**（外部 API/CLI 起動不可・Antigravity IDE からは移譲しない） |

> [!NOTE]
> **システムプロンプト（Identity / Soul）の委譲と Featherless AI の位置づけ**
> - `secretary` および `uncensored` ロールのペルソナ・システムプロンプトは **各エージェント側（Meta Muse / OpenClaw ローカル）の Identity / Soul** に委譲しており、`agent-hub` 側では定義しません。
> - **Featherless AI は独立エージェントではなく、OpenClaw（ローカル）のパワーアップ用クラウドバックエンド（同一 Identity / Soul）** として位置づけます。Antigravity から Featherless AI を直接呼び出すことは禁止し、`uncensored` の窓口を OpenClaw（ローカル）へ一本化します。

---

## 2. データ分類（保存・公開境界 4区分 × ロール可視性 3区分）と越境ルール

タスク移譲の判断では、機能や利便性よりも **データ分類（保存・公開境界 × ロール可視性）** を最優先に評価します（全体定義の正本は [docs/architecture.md §1.1](./architecture.md#11-データ分類モデル保存公開境界-4区分--ロール可視性-3区分)）。

### 2.1 保存・公開境界（4区分）
| 区分 | 扱い | 保存先・許容経路 |
| :--- | :--- | :--- |
| **`public`** | 公開可能な設計書・ルール・テンプレート・汎用コード | GitHub パブリックリポジトリ / AWS DynamoDB |
| **`private_cloud`** | 個人専用の共通メモリ・進行中プロジェクト・非公開 Artifacts・無検閲／極秘相談（`local` / `credential` 除く） | **AWS 個人専用クラウド**（DynamoDB + 独立 PWA 群）。OpenClaw パワーアップモード（Featherless AI）送信可。GitHub 公開禁止 |
| **`local`** | 外部クラウド（AWS・Featherless AI・Google・Muse メール等）へ一切出したくないデータ | **ローカル環境のみ**（OpenClaw ローカル / LM Studio 等）。外部クラウド送信禁止 |
| **`credential`** | API キー・パスワード・秘密鍵・AWS トークン・VPN 詳細・実 LAN IP・機器型番等 | **各常駐環境ネイティブ管理（`agent-hub` 非管理）**。GitHub・AWS・外部送信・エージェント間受け渡し禁止（自 VM 内参照のみ可） |

### 2.2 ロール可視性（3区分）と移譲時の越境ルール
- **`shared`**: 全ロール共通（`coding` は隠すべきデータを持たないため **`shared` 扱い**）。
- **`secretary`**: 秘書ロール（Meta Muse / OpenClaw ローカル）限定。※`task`（Gemini Tasks）へはタスクに必要な範囲のみ可。
- **`uncensored`**: 無検閲ロール（OpenClaw ローカル〔LM Studio / Featherless AI〕）のみ。**他ロール・他エージェントへの持ち出し・移譲は一切禁止**。
- **越境ルール**: 異なるロールへタスクを移譲する際は、**移譲先ロールに許可されていないスコープのデータは原則渡さず、必要な要件だけを抽象化（`shared` 相当）して渡す**。`task`（Gemini Tasks）へは `uncensored`・`local`・`credential` を厳格に禁止し、`shared`・`secretary` のうちタスクに必要な範囲のみ渡してよい。

---

## 3. 基本原則「同期ファースト」と非同期の境界

タスクの移譲は **「その場で直接処理してもらう（同期ファースト）」** ことを原則とします。構造上外部から直接起動できない境界に限り非同期経路を使い、Gemini Tasks は常駐エージェント内のブラウザから直接操作します。

1. **Meta Muse 宛て（Muse メール経由・非同期）**: 外部から Meta Muse を直接起動する API がないため、他エージェント（および Antigravity IDE）からの依頼は **Muse メール** で非同期に送ります（外部メール経路のため認証情報・クレデンシャルは送信禁止）。
2. **Gemini Tasks 宛て（常駐 VM ブラウザ直接操作）**: コンシューマー版 Gemini Tasks には外部から直接タスクを起動する公開 API/CLI がないため、常駐エージェント（**Meta Muse / OpenClaw ローカル**）が自 VM 内のブラウザ（個人 Google アカウントでログイン済み）から直接 Gemini Tasks を開いて都度指示を出し、ブラウザ画面上で結果を回収します（長文・ファイル成果物のみ必要に応じ非公開の Google ドライブへ出力して回収可。短時間タスクはその場で待機し、長時間タスクは後から同じスレッド／画面を再確認して回収します。Antigravity IDE からは移譲しません。クレデンシャル・`local`・`uncensored` の内容は入力禁止）。

### 3.1 発信元 × 宛先 連携マトリクス

| 発信元 ＼ 宛先                                                       | OpenClaw（ローカル・常駐）<br>（LM Studio / Featherless AI）      | Antigravity（オンデマンド）<br>（`coding` CLI）                | Meta Muse（常駐）                  | Gemini Tasks（オンデマンド・ブラウザ）<br>（`task`）              | AWS 個人専用クラウド API                                                            |
| :------------------------------------------------------------- | :----------------------------------------------------- | :--------------------------------------------------- | :----------------------------- | :-------------------------------------------- | :-------------------------------------------------------------------------- |
| **Antigravity（IDE / CLI）**<br>（`coding`）                       | **同期 CLI**<br>（自宅 VPN 経由 SSH 等 ※未確認。Featherless 直叩き禁止） | —（自己実行）                                              | **非同期**<br>（Muse メール経由・認証情報禁止） | **移譲しない**<br>（常駐エージェントのブラウザ経由のみ） | **同期 HTTP**<br>（`shared` + `allowed_apps` / `deployable_apps`）                       |
| **OpenClaw（ローカル・常駐）**<br>（Windows / `secretary`②・`uncensored`） | —（自己実行。大規模推論はパワーアップモード、クレデンシャル禁止）                      | **自 VM 内で同期 CLI 実行**<br>（VM 内クレデンシャル参照可。Meta Muse VM で確認済みの `agy` 仕様を前提）  | **非同期**<br>（Muse メール経由・認証情報禁止） | **自 VM 内ブラウザ直接操作**<br>（直接指示・画面上で回収、`credential`/`local`/`uncensored` 禁止） | **同期 HTTP**<br>（`secretary` / `uncensored` / `shared` + `allowed_apps` / `deployable_apps`）     |
| **Meta Muse（常駐）**<br>（スマホ ＋ クラウド常駐 VM / `secretary`①）          | **直接 CLI 不可**<br>（PC 稼働・VPN 前提のため人間または将来ゲートウェイ経由）      | **クラウド常駐 VM 内で同期 CLI 実行**<br>（VM 内クレデンシャル参照可、実機確認済み） | —（自己実行）                        | **自 VM 内ブラウザ直接操作**<br>（直接指示・画面上で回収、`credential`/`local`/`uncensored` 禁止） | **同期 HTTP**<br>（`secretary` / `shared` + `allowed_apps` / `deployable_apps`、Bearer トークン・実機確認済み） |

### 3.2 オンデマンド実行モデル（常駐 VM・ユーザー環境での Antigravity 実行）

- **独自 VM を持たず実行先環境で動作**: Antigravity は独自の常駐 VM を持たないため、依頼元の常駐エージェント（**Meta Muse のクラウド常駐 VM** または **OpenClaw のローカル常駐 VM**）や **ユーザー環境（IDE）** の上で動作します。実行先環境上で **セッションを継続することも可能** です。
- **クレデンシャルと成果物**: 実行時に自 VM 内のクレデンシャルを参照できることは許容し、共有・永続化したいデータ・成果物は AWS 個人専用クラウド（DynamoDB / S3）または Git リポジトリへ残します。
- **Antigravity IDE（ユーザー環境）の扱い**: 人間がローカルで使う Antigravity IDE は外部から呼び出す宛先にはせず、**発信元**として OpenClaw（同期 CLI）や Meta Muse（Muse メール）へタスクを依頼します（Gemini Tasks への移譲は行いません）。

---

## 4. タスク移譲の優先順位とルーティング決定木

タスクが発生したら、クレデンシャルをエージェント間で受け渡さないことを前提に、以下の優先順位（上から順に評価）で担当エージェントと経路を決定します。

1. **完全ローカル推論の要否（最優先）**: 外部クラウド推論へ一切出したくない内容 → **OpenClaw（ローカル / LM Studio）** で処理。
2. **コード実行・開発・CLI 操作の要否（`coding`）**:
   - 常駐エージェント（Meta Muse / OpenClaw）の **自 VM 内で Antigravity（CLI）をオンデマンドで同期実行**（セッション継続可）。
3. **無検閲・表現制約の緩和要否（`uncensored`）**:
   - 窓口は **OpenClaw（ローカル）** に一本化。
   - ローカル LLM の性能を超える長文・複雑な推論・高品質な創作は、同一 Identity / Soul の **パワーアップモード（Featherless AI バックエンド）** で処理。
4. **日常秘書・外部サービス操作（`secretary`）**:
   - スケジュール・メール・SNS 等の自律操作 → **Meta Muse**（他エージェントからは **Muse メール経由**）。
5. **自己完結の調査・データ解析・Google Workspace 作業等（`task`）**:
   - 重い調査・Deep Research 的な資料整理・データ解析・Google Workspace（Drive / Docs / Sheets）作業・クレデンシャル不要な範囲のコード／パッチ生成 → **Gemini Tasks**（他エージェントへ移譲しない自己完結型・**常駐エージェント〔Meta Muse / OpenClaw〕内のブラウザから直接開いて指示・ブラウザ上で回収**〔長文・ファイル成果物のみ必要に応じ非公開 Google ドライブ出力可〕・Antigravity IDE からは移譲しない・クレデンシャルおよび **`uncensored` の内容は渡さない**）。
6. **上記以外（即時調査・文章整理・共通メモリ更新等）**:
   - 現在開いているロールで処理し、必要に応じて AWS DynamoDB へ保存。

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

## 5. OpenClaw パワーアップモード（Featherless AI）のガードレール

OpenClaw（ローカル）で通常モード（LM Studio）からパワーアップモード（Featherless AI：`https://api.featherless.ai/v1`）を使う場合は、以下の 4 ルールを厳守します。

1. **送信可能範囲**: `public` および **`private_cloud`（クレデンシャルを含まない極秘相談・無検閲相談・個人文脈）** は送信可。API キー・パスワード・秘密鍵・AWS トークン・自宅 VPN/LAN 詳細などのクレデンシャルは送信厳禁。
2. **セッション途中切替の可否**:
   - クレデンシャルを扱っていない通常会話（LM Studio）であれば、**セッション途中でパワーアップモードへ切替可**。
   - **クレデンシャルを扱ったセッションからの途中切替は禁止**（会話履歴経由の漏洩防止）。
3. **Identity / Soul の衛生管理**: 個人の好みや背景は記載可だが、クレデンシャル（API キー・パスワード等）は直書き禁止。
4. **出力の保存先**: `author_agent: openclaw-local` として、`private_cloud` な成果物・メモリは自身の `uncensored` トークンで AWS へ保存する。

---

## 6. ユースケース別 連携手順

§4 で担当と経路を決めたあと、実際にタスクを渡すときの手順です。各手順は「前提 → 手順 → 渡すもの／渡さないもの → 失敗時の扱い」の型でそろえています。コマンドの書き方は [docs/api-patterns.md](./api-patterns.md) を正本とし、本章には書きません。

> [!IMPORTANT]
> 本章の手順のうち、CLI のコマンド・到達経路・Muse メールの返信方法など **実機で確かめていない部分は「未確認」** と明記しています（一覧は §7）。未確認の部分を推測で埋めて実行せず、ユーザーへ確認してください。

### 6.1 全手順に共通する受け渡し前チェック

どの経路でも、タスクを渡す前に以下を確認します。

1. **`credential` が含まれていないか**: 依頼文・添付・参照先に API キー・パスワード・秘密鍵・AWS トークン・VPN 設定・LAN 内 IP・機器型番が入っていないこと（§2.1）。必要なクレデンシャルは「宛先の環境に設定済みのもの（環境変数名など）を使ってほしい」とだけ伝える。
2. **保存境界とロール可視性が経路・宛先に合っているか**:
   - `private_cloud` / `local` を GitHub に書く経路になっていないこと。`local`（外部クラウド禁止）なら宛先が OpenClaw（LM Studio）であること。
   - **移譲先ロールに許可されないスコープのデータ（例：`secretary` 限定データを `coding` へ渡す等）はそのまま渡さず、必要な要件だけを `shared` 相当へ抽象化していること**。
   - **`uncensored` は OpenClaw ローカル以外へ一切持ち出さないこと**（`task` へは `uncensored`・`local`・`credential` 禁止、`shared`・`secretary` は必要範囲のみ可）。
3. **依頼の最小構成がそろっているか**: 以下を依頼文に含める。

   | 項目 | 内容 |
   | :--- | :--- |
   | 依頼元 | `author_agent` の識別子（`meta-muse` / `openclaw-local` / `antigravity`）、または人間 |
   | 目的・完了条件 | 何ができたら完了か |
   | 入力 | 対象リポジトリ・ブランチ、参照する Artifact / Memory の ID（本文を丸ごと貼るより ID を渡す） |
   | 成果物の置き場所 | Git（`public` のみ）／AWS の Artifact・Memory（`role_scopes` を明記）／返信のみ |
   | 機密レベル | `public` / `private_cloud` |

### 6.2 常駐 VM 内で Antigravity に開発を任せる（Meta Muse / OpenClaw → Antigravity）

- **前提**: 依頼元の常駐 VM（Meta Muse のクラウド常駐 VM、または OpenClaw のローカル常駐 VM）に Antigravity CLI と対象リポジトリがあること。
- **手順**:
  1. §6.1 のチェックを行う。
  2. 自 VM 内で Antigravity CLI を同期実行し、§6.1 の依頼内容を渡す（Meta Muse VM 内では非対話実行とセッション継続を実機確認済み: `agy --output-format json -p='...'` の `conversation_id` を控え、`agy --conversation <ID> -p='...'` で再開できる。直近の会話は `agy -c` でも継続可。ツール使用時は `--sandbox --dangerously-skip-permissions` が必要〔下記の注意を参照〕。`-p` は次の引数をプロンプトとして取るため `-p='...'` 形式が安全。OpenClaw VM 内でも同様に動作する前提とする。なお利用枠・レート制限の都合で委譲せず、常駐エージェント自身が実装する判断も可）。
  3. Antigravity は作業結果を **依頼元エージェントへ直接返す**。同じ VM の中で同期実行しているため、Git や AWS を経由する必要はない（結果の返し方の具体的な形式は **未確認**）。
  4. 依頼元は受け取った結果を確認し、ユーザーへ報告する。
- **渡すもの／渡さないもの**: VM 内に設定済みのクレデンシャルを Antigravity が参照することは可。ただし、そのクレデンシャルを成果物・コミット・AWS・Muse メールに書き写させない。
- **失敗時**: CLI が見つからない、または途中で止まった場合は再実行を繰り返さず、エラー内容と途中の状態（作業ブランチ名など）をユーザーへ伝える。

> [!WARNING]
> **`--sandbox` と `--dangerously-skip-permissions` の併用時は、sandbox による隔離が効かない前提で扱う**
> `--dangerously-skip-permissions` はツール使用の確認をすべて自動承認し、sandbox の外での実行（`bypassSandbox`）を求める確認も承認してしまうため、ワークスペース外への書き込みができると公開 issue で報告されている（[google-antigravity/antigravity-cli#36](https://github.com/google-antigravity/antigravity-cli/issues/36)、2026-12-11 時点で未解決。本環境での再現は未確認）。代替として案内されている `"toolPermission": "proceed-in-sandbox"` でも脱出したという報告があり、安全策にはならない。
> - 依頼内容には作業対象（リポジトリ・ブランチ）を明記し、クレデンシャル・接続秘匿情報を成果物・コミット・ログへ書き写さないことを指示する。
> - Git への push・AWS への登録・Muse メール送信の前に、依頼元が差分と出力を確認し、クレデンシャルや `private_cloud` の内容が混入していないことを確かめる。
> - VM 内の重要なクレデンシャルや個人データ（Gemini Tasks 利用時に個人 Google アカウントへログイン済みのブラウザプロファイル／Cookie・セッションを含む）を失う・漏らすリスクを許容できない作業では委譲せず、依頼元自身が処理するかユーザーに確認する。

### 6.3 Antigravity（IDE / CLI）から OpenClaw へ依頼する（Antigravity → OpenClaw）

- **前提**: 呼び出し元の環境に `OPENCLAW_LOCAL_CLI` が設定され、Windows デスクトップの OpenClaw に到達できること（到達経路は **未確認**）。
- **手順**:
  1. §6.1 のチェックを行う。特に、外部クラウドへ出したくない内容かどうかを依頼文に明記する（OpenClaw 側でパワーアップモードへ切り替えてよいかの判断材料になる）。
  2. `OPENCLAW_LOCAL_CLI` で同期実行し、結果を受け取る（[docs/api-patterns.md §3](./api-patterns.md)。コマンドの形は **未確認**）。
  3. 結果を保存する必要があれば、OpenClaw 側が自身のトークンで AWS へ保存する。Antigravity は `uncensored` の内容を自分で Git や `shared` のメモリへ書き写さない。
- **渡すもの／渡さないもの**: Antigravity から Featherless AI を直接呼び出さない。無検閲・大規模推論が必要な場合も、窓口は必ず OpenClaw にする。
- **失敗時**: Windows がオフライン、または到達できない場合は、同期実行を諦めてユーザーへ「OpenClaw に届かない」と伝える。Featherless AI の直接呼び出しで代わりに済ませない。

### 6.4 Meta Muse へ依頼する（各エージェント・人間 → Meta Muse）

- **前提**: 外部から Meta Muse を起動する API はないため、**Muse メールによる非同期の依頼のみ** を使う。
- **手順**:
  1. §6.1 のチェックを行う。メールは外部の経路を通るため、クレデンシャルはもちろん、`private_cloud` の本文もメールに直接書かず、AWS の Artifact / Memory の ID で渡す。
  2. 依頼の本文を AWS に置く必要がある場合は、Meta Muse が読めるロールで保存する。書き込めるのは自分のトークンの許可ロールの範囲内だけ（例: Antigravity の `shared` トークンでは `role_scopes: ["secretary"]` に書けない）なので、ロールをまたぐ引き継ぎには `shared` を使う。`shared` は全ロールから見えるため、特定のロールにしか見せたくない内容は置かない。
  3. Muse メールで依頼を送る（件名・本文の書式、返信の受け取り方は **未確認**）。
  4. 同期で結果を待たない。依頼元のセッションでは「Muse メールで依頼済み」と記録して作業を終える。
- **失敗時**: Muse メールの送信に失敗した場合は、ユーザーへ依頼内容を示し、手動で Meta Muse へ伝えてもらう。

### 6.5 Meta Muse から OpenClaw の処理が必要になったとき（Meta Muse → OpenClaw）

- **前提**: Meta Muse から OpenClaw の CLI を直接呼ぶことはできない（PC の稼働と VPN が前提のため）。
- **手順**:
  1. Meta Muse はユーザーへ「OpenClaw での処理が必要」と伝え、ユーザーが OpenClaw へ依頼する。
  2. 依頼の材料を残す必要があれば、§6.4 の手順 2 と同じ考え方で AWS の `shared` に置き、ID をユーザーへ伝える。
- **補足**: 将来ゲートウェイを用意する構想はあるが、現時点では人間を経由する。

### 6.6 OpenClaw をパワーアップモードへ切り替える（OpenClaw 内）

- **前提**: §5 の 4 ルールを守れること。
- **手順**:
  1. 現在のセッションでクレデンシャルを扱っていないことを確認する。扱っていた場合は途中で切り替えず、クレデンシャルを含まない内容で新しいセッションを始める。
  2. 送る内容が `public` または クレデンシャルを含まない `private_cloud` であることを確認する。
  3. Identity / Soul を保ったままバックエンドを Featherless AI へ切り替える（切り替えのコマンド・設定方法は **未確認**）。
  4. 成果物は `author_agent: openclaw-local` として、自身のトークンで AWS へ保存する。
- **失敗時**: Featherless AI に接続できない場合は LM Studio に戻して処理を続けるか、ユーザーへ判断を仰ぐ。

### 6.7 Gemini Tasks へ依頼する（常駐エージェント → Gemini Tasks）

- **前提**:
  - 対象の発信元は **常駐エージェント（Meta Muse / OpenClaw ローカル）のみ** とし、Antigravity（IDE / CLI）からは移譲しない。
  - 各常駐 VM 内のブラウザで、個人 Google アカウントにログイン済みのプロファイルから Gemini Tasks を開ける状態にしておくこと（Google Workspace 法人アカウントは非対応のため、個人アカウントで運用する。ログイン情報自体はブラウザプロファイル側で管理し、プロンプトやリポジトリへ書かない）。
  - 長文・ファイル成果物を Google ドライブへ出力させる場合、共有範囲は必ず **「自分のみ（非公開）」** に固定し、`private_cloud` を扱う場合でも外部公開リンクを作らない。
- **手順**（詳細手順・指示テンプレートは [.agents/skills/agent-hub-gemini-tasks/SKILL.md](../.agents/skills/agent-hub-gemini-tasks/SKILL.md) を参照）:
  1. §6.1 のチェックを行う。指示文や添付資料には API キー・パスワード・AWS トークン等のクレデンシャルや `local` データを一切含めない（Gemini Tasks は自身の Google アカウント権限で Drive / Docs / Sheets 等にアクセスするため、AWS Bearer トークン等を渡す必要もない）。また、**`uncensored` の内容（無検閲・表現制約緩和が必要な相談や創作、`uncensored` ロール限定の文脈）は `task` へ渡さない**。
  2. 常駐エージェントが自 VM 内のブラウザから直接 Gemini Tasks を開き、目的・完了条件・入力・制約（他エージェントへ再移譲せず自己完結でやり切ること、事実と推測を分けること等）を入力して実行する。
  3. 結果の回収:
     - **短時間タスク**: ブラウザ画面上で完了を待ち、回答や成果物をそのまま回収する。
     - **長時間タスク**: スレッド URL（またはタスク名）を控えておき、後から同じブラウザ画面を再確認して結果を回収する。
     - **長文・ファイル成果物**: 画面上での転記が難しい場合のみ、Gemini Tasks へ非公開の Google ドライブ（Docs / Sheets / ファイル）へ保存するよう指示し、その URL またはファイルを回収する。
  4. 必要に応じて、回収側の常駐エージェントが自身の許可ロール（`secretary` / `shared` 等）で `agent-hub` の AWS API（Memory / Artifact または汎用データ API `/agent/apps/{slug}/records`）へ保存し、ユーザーへ報告する（現行の `task` エージェントは AWS へ直接アクセスできないため、Artifact / Memory 側の `role_scopes` は `task` 非対応）。
- **渡すもの／渡さないもの**: `shared` およびタスクに必要な範囲の `secretary` データのみ渡す。`credential`・`local`・`uncensored` は一切入力・添付しない。
- **失敗時**: ログイン切れ・2FA 要求・CAPTCHA・画面仕様変更・長時間スタック等でブラウザ操作が進まない場合は、認証やボット対策を無理に回避せず、エラー状況とスレッド URL（あれば）をユーザーへ報告して対応を仰ぐ。

---

## 7. 実機確認が必要な未確認事項

以下の項目は設計上の想定であり、実機での確認・確定後に運用ガイドや実行環境の環境変数へ反映します。

- **OpenClaw（ローカル）CLI 仕様**: 具体的な実行コマンド・サブコマンド・引数、および Identity / Soul を維持したまま LM Studio ↔ Featherless AI を切り替える CLI フラグ・設定方法（未確認）。
- **Linux → Windows 到達経路**: Antigravity ワークスペースから Windows デスクトップ上の OpenClaw CLI を同期実行するための経路（自宅 VPN 経由 SSH ラッパー等。確認後に呼び出し元の環境変数 `OPENCLAW_LOCAL_CLI` へ設定）（未確認）。
- **Antigravity（オンデマンド）の非対話実行とセッション継続**: Meta Muse VM 内で実機確認済み（2026-12-11）。`agy --output-format json -p='...'` で `conversation_id` を取得し、`agy --conversation <ID> -p='...'` で同じセッションを再開できる。直近の会話は `agy -c`（`--continue`）でも継続可。ツール使用時は `--sandbox --dangerously-skip-permissions` が必要で（併用時は sandbox の隔離が効かない前提で扱う。§6.2 の注意を参照）、`-p` は次の引数をプロンプトとして取るため `-p='...'` 形式が安全。作業結果を依頼元エージェントへ直接返す形式（標準出力の JSON で受ける想定）は未確認。リモート操作デーモンは VM 再起動後に自動復旧しない。
- **Muse メールの依頼書式と返信の受け取り方**: 他エージェントから Muse メールで依頼するときの件名・本文の書式、および Meta Muse からの結果をどの経路で受け取るか（未確認）。
- **Meta Muse の外部 HTTP 連携仕様**: 実機確認済み（2026-12-11）。カスタムヘッダーの Bearer トークンで `/agent/*` を直接呼び出せる。平文トークンは環境変数に置かず、Meta Muse のネイティブなシークレット保管機構に登録して専用ヘルパー経由で使う。GitHub 操作は `gh` CLI 認証が Meta Muse VM 内で完了できないため、公式 GitHub コネクター経由とする。Muse メールのアドレス自体は設定済みだが、依頼書式と返信経路は上記の通り未確認。
- **Gemini Tasks ブラウザ直接操作連携**: スプレッドシート＋ドライブキュー方式から常駐 VM 内ブラウザ直接操作へ切替済み（実機確認中）。Meta Muse VM / OpenClaw VM それぞれのブラウザプロファイルでの Google ログイン状態維持、Gemini Tasks 画面の操作手順、および長時間タスクの再確認・回収フローは実機検証後に細部を確定する。

---

## 関連ドキュメント
- 全体設計書（正本）: [docs/architecture.md](./architecture.md)
- タスク移譲スキル: [.agents/skills/agent-hub-delegation/SKILL.md](../.agents/skills/agent-hub-delegation/SKILL.md)
- Gemini Tasks 実行スキル: [.agents/skills/agent-hub-gemini-tasks/SKILL.md](../.agents/skills/agent-hub-gemini-tasks/SKILL.md)
- API・CLI 呼び出しリファレンス: [docs/api-patterns.md](./api-patterns.md)
