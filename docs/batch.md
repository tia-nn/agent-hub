# バッチ Lambda PoC 設計・運用ガイド（Batch Probe）

本ドキュメントは、`agent-hub` の AWS 個人専用クラウド基盤上に追加する **汎用 HTTP プローブ用バッチ Lambda（`BatchConstruct` / `batch_probe.py`）** の設計・PoC 判断基準・コスト試算・セキュリティ・運用手順をまとめたものです。

インフラ全体の構成は [docs/infrastructure.md](./infrastructure.md) を参照してください。

---

## 1. 目的と全体像

AWS Lambda（Python 3.13 / ARM64）から外部 Web サイト（EC 系プラットフォーム等の代表先）へ軽量な HTTPS GET プローブを実行し、**AWS データセンター IP からの到達性・ブロック率（WAF / CAPTCHA / 403 等）・所要時間** を低コストで実測することを目的とします。

```mermaid
flowchart LR
    Sched["EventBridge Scheduler\n(既定 DISABLED / Asia/Tokyo)"]
    Manual["運用者 / 手動実行\n(aws lambda invoke)"]
    BatchFn["BatchFunction\n(Python 3.13 ARM64 / 512MB / 5分)"]
    Targets["外部対象サイト群\n(HTTPS GET / 最大50件 / 並列上限8)"]
    Logs["CloudWatch Logs\n(構造化JSON / 14日保持)"]
    DDB["DynamoDB agent-hub-items\n(任意: APP#&lt;slug&gt; / TTL 90日)"]

    Sched -->|"定期起動(有効化時のみ)"| BatchFn
    Manual -->|"イベントJSON指定"| BatchFn
    BatchFn -->|"SSRF検証済みHTTPS GET"| Targets
    BatchFn -.->|"1行構造化ログ"| Logs
    BatchFn -.->|"RESULT_APP_SLUG指定時のみ PutItem"| DDB
```

- **実行結果の出力先**:
  1. **Lambda 戻り値**: 集計（`summary`）と対象ごとの判定結果（`results`、本文は含めない）を JSON で返却。
  2. **CloudWatch Logs**: 集計・所要時間・各ターゲットの `name` + `classification` 程度を 1 行の構造化 JSON で出力（URL 全量はログへ出力しない）。
  3. **DynamoDB アプリ汎用レコード（任意）**: CDK デプロイ時に `-c batchResultAppSlug=<slug>` を指定した場合のみ、`PK=APP#<slug>` / `SK=DATA#batch-run:<job_id>:<timestamp>:<8文字hex>`（TTL 90 日・同一秒衝突回避のため 8 文字ランダム hex を付与）で実行結果を保存。

---

## 2. Public 基盤と Private ジョブの境界

本リポジトリ（`agent-hub`）はパブリックリポジトリ（`public`）として維持するため、以下のように責務を明確に分離します。

| 層 | 管理場所 | 含むもの | 含めないもの |
| :--- | :--- | :--- | :--- |
| **汎用バッチ基盤（本 PoC）** | `agent-hub`（Public） | `BatchConstruct`（CDK）、汎用 HTTP プローブ Lambda（`batch_probe.py`）、SSRF 検証、結果分類・集計・任意保存の仕組み | 実運用で巡回する具体的な URL 一覧、特定サイト固有のパーサー／スクレイパ、認証情報・Cookie |
| **固有ジョブ・対象マスタ** | Private リポジトリまたは運用時の手動／Scheduler 入力 | 巡回対象リスト（`targets`）、サイト固有の取得・解析・通知ロジック（別リポジトリ・別 PR で実装） | — |

- 巡回対象（`targets: [{name, url}, ...]`）はコードやテンプレートへ埋め込まず、**起動時のイベント入力（JSON ペイロード）** として外部から注入します。

---

## 3. PoC 成功・判断基準（フォールバック閾値案）

PoC 実行時は、Lambda 戻り値および CloudWatch Logs の以下 3 指標をもとに Lambda 継続採用か別実行基盤へのフォールバックかを判断します。

- **`ok_rate`**: `ok` 件数 ÷ `total`（正常に HTTP 2xx〜3xx 応答を得られ、ブロック疑いキーワードも未検出の割合）
- **`blocked_suspected` 率**: `counts.blocked_suspected` ÷ `total`（HTTP 403 / 429 / 503、またはタイトル・本文可視テキスト・ヘッダーに CAPTCHA / WAF / ボット検知系キーワードを検出した割合）
- **所要時間（`elapsed_ms`）**: 対象件数に対する合計実行時間とタイムアウト（5 分 = 300,000 ms）への余裕度

| 判定区分 | 目安となる閾値案 | 次アクション |
| :--- | :--- | :--- |
| **Lambda 継続採用（合格）** | `ok_rate >= 80%` かつ `blocked_suspected` 率 `< 15%` かつ 50 件実行で `elapsed_ms < 60,000`（60 秒未満） | 本実装へ進行（対象マスタ連携・ingest・履歴・通知を追加） |
| **要チューニング（条件付き）** | `blocked_suspected` 率 `15%〜30%`、または `timeout` が散発する | 並列度・タイムアウト・User-Agent・リクエスト間隔を調整して再計測。ブロックされやすい一部対象のみ別経路へ分離検討 |
| **Fargate / ローカル実行へフォールバック** | `blocked_suspected` 率 `>= 30%`（AWS データセンター IP 帯のブロックや JS チャレンジが支配的）、ヘッドレスブラウザ必須、または 1 回の巡回が 5〜15 分を超える | 静的 HTTP 取得で通る対象のみ Lambda に残し、JS レンダリングが必要な対象は **ECS Fargate（ヘッドレスブラウザ）**、AWS IP 帯自体が拒否される対象は **ローカル常駐 VM** 側へフォールバック |

> [!NOTE]
> `blocked_suspected` はステータスコードおよびキーワードによるヒューリスティック判定のため、PoC 評価時は `title`・`http_status`・`error` 欄も併せて確認し、誤検知（偽陽性）や見逃し（偽陰性）の有無を精査してください。

---

## 4. コスト試算

AWS 無料利用枠（常時無料枠）を前提に、**毎日 1 回・メモリ 512MB（0.5 GB）・1 回あたり 1〜3 分（60〜180 秒）** 実行した場合の月額試算です。

| リソース | 常時無料枠 | 毎日 1 回（月 30 回・最大 3 分/回）の使用量 | 無料枠に対する比率・見込み |
| :--- | :--- | :--- | :--- |
| **AWS Lambda（リクエスト）** | 月 100 万リクエスト | 約 30 リクエスト / 月 | 約 0.003%（無料枠内） |
| **AWS Lambda（コンピューティング）** | 月 40 万 GB 秒 | `0.5 GB × 180 秒 × 30 回 = 2,700 GB 秒 / 月` | 約 0.68%（無料枠内） |
| **EventBridge Scheduler** | 月 1,400 万回実行 | 約 30 回 / 月 | 約 0.0002%（無料枠内） |
| **CloudWatch Logs** | 月 5 GB 取込・5 GB 保存 | 1 回あたり数 KB 程度（14 日保持） | 無視できる水準（無料枠内） |
| **DynamoDB（任意保存有効時）** | オンデマンド課金（既存テーブル共有） | 月 30 回 `PutItem`（各数十 KB・TTL 90 日） | 月額 1 円未満 |

- 既定ではスケジュールが `DISABLED` のため、手動検証のみ実施している期間は実行した回数分のみ消費されます。

---

## 5. セキュリティ設計と既知の限界

### 5.1 IAM 最小権限・リトライ抑止
- **`BatchSchedulerRole`**:
  - 信頼ポリシーは `scheduler.amazonaws.com` に加え、`aws:SourceAccount`（自アカウント）および `aws:SourceArn`（`arn:<partition>:scheduler:<region>:<account>:schedule/default/<scheduleName>`）条件を付与し、Confused Deputy を防止します。
  - 許可アクションは対象 `BatchFunction` ARN への `lambda:InvokeFunction` のみ。
- **`BatchFunction`**:
  - `resultAppSlug` 未指定時は **DynamoDB 権限を一切付与せず**、環境変数 `TABLE_NAME` / `RESULT_APP_SLUG` も設定しません（CloudWatch Logs 出力のみ）。
  - `resultAppSlug` 指定時は `dynamodb:PutItem` のみを対象テーブルに許可し、IAM 条件 `"ForAllValues:StringEquals": { "dynamodb:LeadingKeys": ["APP#<slug>"] }` により指定アプリのパーティションキー配下以外への書き込みを禁止します。
  - Construct 側および Lambda 側双方で `resultAppSlug` の形式（先頭小文字英数字・以降小文字英数字とハイフンの 1〜64 文字）を検証し、予約スラッグ `"hub"` を拒否します。
  - DynamoDB 保存前にレコードのシリアライズサイズを検証（上限 350 KB）し、超過時は `PutItem` を実行せず `result_saved: false` / `result_save_error` として明示返却します。

### 5.2 SSRF 対策・タイムアウト制御と既知の限界
`batch_probe.py` は各ターゲットおよびリダイレクト先 URL ごとに以下を検証します。

- スキームは `https` のみ許可（`http` 等を拒否）。
- URL 最大長を 4,096 文字以内に制限（リダイレクト先 URL も同様）。
- `userinfo`（`user:pass@host`）を禁止。
- ポートは未指定または `443` のみ許可。
- ホスト名必須。`localhost` / `*.localhost` / `*.local` / `*.internal`、および非標準の数値形式ホスト名（`2130706433` / `0x7f000001` / `0177.0.0.1` / `127.1` 等、全ラベルが数字または `0x` 16 進数となるもの）を拒否。
- IP リテラルおよび DNS 解決後の全 IP について、`private` / `loopback` / `link_local` / `reserved` / `multicast` / `unspecified` / 非グローバル（IPv4 射影 IPv6 含む）を拒否。
- 既定 Opener で `urllib.request.ProxyHandler({})` を明示し、環境変数（`HTTP_PROXY` / `HTTPS_PROXY` 等）経由の意図しないプロキシ参照を無効化。
- リダイレクトは自動追随を無効化し、最大 5 回まで手動追随しつつホップごとに上記 SSRF 検証・URL 長検証を再実施。
- 入力の `user_agent` は印字可能 ASCII 文字のみ（最大 256 文字）、`target.name` は制御文字を含まない文字列に制限。
- レスポンス本文の読み取り上限を 256 KB、`Accept-Encoding: identity` に制限し、本文はログにも結果にも保存しない。
- **タイムアウト・全体実行バジェット**:
  - `per_target_timeout_seconds` はホップごとではなく**ターゲット全体の期限**として扱い、リダイレクトおよび本文チャンク読み取りのたびに残り時間を減算します。
  - `lambda_handler` は `context.get_remaining_time_in_millis()` から保存・ログ出力用の余白（15 秒）を差し引いた**全体実行バジェット**を設定します。バジェット切れで未実行・未完了となったターゲットは `classification: "timeout"` の部分結果として返し、完了済みの結果・集計・構造化ログ・DynamoDB 保存を失わない設計としています。

> [!WARNING]
> **SSRF 対策・タイムアウトの既知の限界（TOCTOU / DNS 解決タイムアウト）**
> 1. **DNS リバインディング / TOCTOU**: 標準ライブラリの `urllib.request` はソケット接続時にホスト名を再解決するため、**初期ターゲットおよび各ホップのリダイレクト先 URL の双方について**、検証時の DNS 解決と接続時の DNS 解決の間に **TOCTOU（DNS リバインディング）** が理論上残存します。本 Lambda は運用者自身の信頼済みイベント入力のみを受け付ける前提とし、不特定多数の外部ユーザー入力をそのまま `targets` へ渡さないでください。
> 2. **DNS 解決のタイムアウト**: Python 標準ライブラリの `socket.getaddrinfo()` 自体にはソケットタイムアウトが効かないため、名前解決が長時間応答しない環境では個別ターゲットの期限を超過する可能性があります（全体バジェット切れ時は未完了スレッドの終了を待たずに部分結果を返却・保存します）。

### 5.3 スケジュール既定 `DISABLED`・リトライ抑止・CDK 入力検証
- EventBridge Scheduler（既定名 `agent-hub-batch-probe`、`scheduleName` props / `-c batchScheduleName=...` で変更可）は既定 `state: "DISABLED"`、`flexibleTimeWindow: OFF`、`Asia/Tokyo` タイムゾーン、`cron(30 5 * * ? *)` で作成されます。
- ターゲットの `retryPolicy` に `maximumRetryAttempts: 0`・`maximumEventAgeInSeconds: 300` を明示し、Lambda エラー時の不要な再実行スパイクを防ぎます。
- デプロイ直後に意図せず外部サイトへ定期アクセスが走ることを防ぐため、CDK Construct 側で以下を検証します。
  - `scheduleExpression` が `cron(...)` / `rate(...)` / `at(...)` 形式であること。
  - `scheduleInput` の JSON サイズが 16 KB 以下であること。
  - `scheduleEnabled: true` の場合は `scheduleInput.targets` が 1 件以上であること（`targets` 以外のキーを持つ将来ペイロード形式は妨げない）。

---

## 6. デプロイ手順と手動実行手順

> [!IMPORTANT]
> **デプロイは運用者が手動で実施する前提**です。また、既存スタックの `/apps/*` 認証保護（CloudFront Signed Cookies）を維持するため、**`-c cloudfrontPublicKeyPath=...`（および既存運用で使用している `-c cognitoDomainPrefix=...` 等）を絶対に落とさないでください**。`cloudfrontPublicKeyPath` を省略すると `infra/bin/agent-hub.ts` が安全のためエラーで停止します。

### 6.1 デプロイ（既定: スケジュール DISABLED・DynamoDB 保存なし）

```bash
cd infra
npm ci
npm test
npm run build

# 既存デプロイ必須 context（cloudfrontPublicKeyPath / cognitoDomainPrefix 等）を必ず引き継ぐ
npx cdk deploy \
  -c cognitoDomainPrefix=<your-existing-prefix> \
  -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem
```

実行結果を DynamoDB アプリレコードへ保存したい場合は、上記に加えて `-c batchResultAppSlug=<app-slug>` を渡します。

```bash
npx cdk deploy \
  -c cognitoDomainPrefix=<your-existing-prefix> \
  -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem \
  -c batchResultAppSlug=batch-probe-poc
```

デプロイ後、CfnOutputs から `BatchFunctionName` / `BatchScheduleName` / `BatchScheduleState` を確認できます。

### 6.2 手動 `aws lambda invoke` 実行例

ペイロードはプレースホルダ URL（`example.com` 等）の例です。実測時は運用者が手元で対象 URL を指定してください。AWS CLI の既定読み取りタイムアウト（60 秒）は Lambda タイムアウト（300 秒）より短いため、`--cli-read-timeout 360 --cli-connect-timeout 30` を明示します。

```bash
aws lambda invoke \
  --region ap-northeast-1 \
  --function-name <BatchFunctionName> \
  --cli-binary-format raw-in-base64-out \
  --cli-read-timeout 360 \
  --cli-connect-timeout 30 \
  --payload '{
    "job_id": "manual-poc-01",
    "per_target_timeout_seconds": 10,
    "targets": [
      {"name": "sample-a", "url": "https://example.com/"},
      {"name": "sample-b", "url": "https://example.org/"}
    ]
  }' \
  /tmp/batch-probe-out.json

cat /tmp/batch-probe-out.json | python3 -m json.tool
```

### 6.3 結果の読み方

```json
{
  "status": "ok",
  "job_id": "manual-poc-01",
  "started_at": "2026-12-17T14:20:00Z",
  "finished_at": "2026-12-17T14:20:01Z",
  "elapsed_ms": 842,
  "summary": {
    "total": 2,
    "counts": {
      "ok": 2,
      "http_error": 0,
      "blocked_suspected": 0,
      "timeout": 0,
      "network_error": 0,
      "invalid_target": 0
    },
    "ok_rate": 1.0,
    "http_response_rate": 1.0
  },
  "results": [
    {
      "name": "sample-a",
      "url": "https://example.com/",
      "classification": "ok",
      "http_status": 200,
      "final_url": "https://example.com/",
      "elapsed_ms": 412,
      "bytes_read": 1256,
      "title": "Example Domain"
    },
    {
      "name": "sample-b",
      "url": "https://example.org/",
      "classification": "ok",
      "http_status": 200,
      "final_url": "https://example.org/",
      "elapsed_ms": 430,
      "bytes_read": 1256,
      "title": "Example Domain"
    }
  ],
  "result_saved": false
}
```

- `status`: `"ok"`（1件以上プローブ実行）/ `"no_targets"`（`targets` 省略または空配列）/ `"invalid_event"`（入力不正）
- `summary.ok_rate`: 正常取得できた割合
- `summary.http_response_rate`: HTTP 応答自体は返ってきた割合（`ok + http_error + blocked_suspected`）
- `result_saved`: DynamoDB 保存が成功した場合に `true`。保存設定ありで失敗した場合は `false` かつ `result_save_error` が付与され、プローブ結果自体は正常に返却されます。

### 6.4 スケジュール有効化手順

CDK の context でスケジュールを有効化し、定期実行ペイロードを渡します。既存の `cloudfrontPublicKeyPath`・`cognitoDomainPrefix` に加え、**DynamoDB 結果保存を有効にしている場合は `-c batchResultAppSlug=<app-slug>` も必ず併記してください**（省略すると結果保存用の環境変数と IAM ポリシーが外れます）。デプロイ前に `npx cdk diff` で差分を確認することを推奨します。

```bash
cd infra

# 事前に差分を確認（batchResultAppSlug を利用している場合は必ず併記）
npx cdk diff \
  -c cognitoDomainPrefix=<your-existing-prefix> \
  -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem \
  -c batchResultAppSlug=batch-probe-poc \
  -c batchScheduleEnabled=true \
  -c batchScheduleExpression="cron(30 5 * * ? *)" \
  -c batchScheduleInputJson='{"job_id":"daily-poc","targets":[{"name":"sample-a","url":"https://example.com/"}]}'

# 差分に問題がなければデプロイ
npx cdk deploy \
  -c cognitoDomainPrefix=<your-existing-prefix> \
  -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem \
  -c batchResultAppSlug=batch-probe-poc \
  -c batchScheduleEnabled=true \
  -c batchScheduleExpression="cron(30 5 * * ? *)" \
  -c batchScheduleInputJson='{"job_id":"daily-poc","targets":[{"name":"sample-a","url":"https://example.com/"}]}'
```

無効化へ戻す場合は `-c batchScheduleEnabled=false`（またはオプションを外して既定の `DISABLED` に戻す）で、同様に `cdk diff` 確認のうえ再デプロイしてください。

---

## 7. Lambda コード配置先の選定理由

本 PoC の Lambda コードは、既存の `ApiFunction` / `AuthorizerFunction` と同じ `backend/src/` 配下（[backend/src/batch_probe.py](../backend/src/batch_probe.py)）に配置しています。

1. **既存アセット・テスト流儀との一貫性**: CDK の `lambda.Code.fromAsset(backendSrcPath)` と `backend/tests/` の pytest 構成をそのまま再利用でき、ビルド工程やレイヤーを増やさずに済みます。
2. **共通ユーティリティの再利用と低オーバーヘッド**: プローブ本体は Python 標準ライブラリのみで完結し、DynamoDB 保存が有効な場合のみ [backend/src/common/ddb.py](../backend/src/common/ddb.py) の `get_dynamodb_client` / `to_ddb_item` を遅延インポートします。
3. **将来の切り出しやすさ**: 本実装で外部ライブラリ依存や Private 側スクレイパが必要になった段階で、別ディレクトリ／Lambda Layer／コンテナイメージ／別スタックへ無理なく分離できます。

---

## 8. 次のステップ（本実装への拡張方針）

PoC で Lambda 実行の有効性が確認できた後は、Private 側（または別 PR）で以下を段階的に追加します。

1. **対象マスタ読み込み**: イベント直書きから移行し、DynamoDB アプリレコード（`APP#<slug>` 配下）または Private S3 オブジェクトから巡回対象マスタを動的ロード。
2. **取得・パース・ingest**: サイト種別ごとの構造化抽出・差分比較を行い、結果をアプリレコードへ保存（必要に応じて専用独立 PWA から一覧閲覧）。
3. **run 履歴の整備**: `batch-run:<job_id>:<timestamp>:<suffix>` レコードを時系列で参照し、失敗率推移・レイテンシ変化を可視化。
4. **失敗・ブロック率急増時の通知**: `ok_rate` 低下や `blocked_suspected` 率上昇を検知した際に SNS / メール / エージェント通知経路へアラート送信。
