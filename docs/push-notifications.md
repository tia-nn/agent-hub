# PWA プッシュ通知基盤（Web Push / VAPID）

本ドキュメントは、`agent-hub` 上の各独立 PWA（`/apps/<slug>/`、管理画面 `/apps/hub/` を含む）に対して、エージェントからアプリ単位で Web Push 通知を送信するための構成・セットアップ手順・PWA 組み込み手順・API 仕様・ローテーション手順・制約および未確認事項をまとめたガイドです。

---

## 1. アーキテクチャ概要

- **アプリ別購読（Service Worker スコープ単位）**: 各独立 PWA（`/apps/<slug>/`）が個別の Service Worker スコープで `PushSubscription` を購読し、通知の差出人はそのアプリ自身となります。管理画面（`slug = "hub"`）も同じ仕組みを利用します。
- **Web Push 標準規格**: VAPID（RFC 8292・ES256）およびペイロード暗号化（RFC 8291 `aes128gcm` / RFC 8188）を採用しています。サイレントプッシュは行わず、常にユーザーに可視の通知を表示します（`userVisibleOnly: true`）。
- **依存ゼロの 2 関数構成**:
  - **`ApiFunction`（Python 3.13・外部依存ゼロ）**: [backend/src/handlers/push.py](../backend/src/handlers/push.py) が公開鍵返却・購読 CRUD・認可（`allowed_apps` / Artifact `role_scopes` 全件検証）・入力およびペイロード長検証・失効購読（404/410）の削除を担当します。
  - **`PushSenderFunction`（Node.js 24 LTS・ARM64・外部依存ゼロ）**: [backend/push-sender/index.mjs](../backend/push-sender/index.mjs) が `node:crypto` 標準のみで RFC 8291 暗号化・VAPID JWT 署名・SSRF 防御付き並行 HTTPS POST を行います。`ApiFunction` から同期 Invoke されます。
- **データ保存（既存シングルテーブル `agent-hub-items`）**:
  - `PK = PUSH#<slug>`, `SK = SUB#<sha256(endpoint)>`
  - 属性: `app_slug`, `endpoint`, `keys`（`{p256dh, auth}`）, `principal`, `created_at`, `updated_at`
  - アプリ当たり購読上限: **最大 100 件**（既存 `endpoint` の更新 upsert は上限到達時も許可）。
  - `endpoint`・購読鍵・VAPID 秘密鍵は API レスポンス・Lambda 応答・ログへ一切出力しません。
- **VAPID 鍵管理（最小権限 2 パラメータ分離・TTL キャッシュ）**:
  - **公開鍵専用パラメータ（`String`、既定 `/agent-hub/vapid-public-key`）**: base64url 形式の公開鍵文字列のみを格納。`ApiFunction` はこのパラメータのみ `ssm:GetParameter` 可能で、秘密鍵にはアクセスできません。
  - **秘密鍵入りパラメータ（`SecureString`、既定 `/agent-hub/vapid-keys`）**: JSON `{"publicKey":"...","privateKey":"...","subject":"mailto:..."}` を格納。`PushSenderFunction` のみが `ssm:GetParameter` / `kms:Decrypt` 権限を持ちます。
  - 両 Lambda とも SSM 取得結果をメモリキャッシュします（既定 TTL **300 秒**、環境変数 `VAPID_CACHE_TTL_SECONDS` で変更可能）。

```mermaid
flowchart LR
    PWA["独立 PWA (/apps/<slug>/)"] -->|"1. GET /web/push/vapid-public-key<br/>2. POST/DELETE /web/apps/{slug}/push/subscriptions"| ApiFn["ApiFunction (Python)"]
    Agent["エージェント"] -->|"3. POST /agent/apps/{slug}/push/send"| ApiFn
    ApiFn -->|"購読保存・取得・404/410削除<br/>Artifact role_scopes 全件検証"| DDB["DynamoDB (agent-hub-items)"]
    ApiFn -->|"公開鍵のみ取得 (TTL 300s)"| SsmPub["SSM String<br/>(/agent-hub/vapid-public-key)"]
    ApiFn -->|"4. Lambda Invoke"| SenderFn["PushSenderFunction (Node.js)"]
    SenderFn -->|"秘密鍵入り JSON 取得 (TTL 300s)"| SsmSec["SSM SecureString<br/>(/agent-hub/vapid-keys)"]
    SenderFn -->|"5. RFC 8291 aes128gcm + VAPID"| PushSvc["Web Push サービス<br/>(FCM / APNs / Mozilla / WNS)"]
    PushSvc -->|"6. push イベント"| SW["各 PWA の Service Worker<br/>(/shared/push-sw.js)"]
```

---

## 2. セットアップ手順

### 2.1 生成スクリプトの前提と VAPID 鍵ペア生成
- **前提**: Node.js 20 以降（標準 `node:crypto` のみ使用、追加パッケージ不要）および AWS CLI v2。
- `--subject`（ご自身の連絡先 `mailto:` または `https://` URL）は **必須** です。秘密鍵はファイルへ保存せず標準出力にのみ表示されます。

```bash
node infra/scripts/generate_vapid_keys.mjs \
  --subject "mailto:your-address@example.com" \
  --param-name /agent-hub/vapid-keys \
  --public-key-param-name /agent-hub/vapid-public-key \
  --region ap-northeast-1
```

### 2.2 SSM Parameter Store への登録（2 パラメータ）
1. **公開鍵専用パラメータ（`String`・`ApiFunction` 参照用）** を登録します。
   ```bash
   aws ssm put-parameter \
     --name "/agent-hub/vapid-public-key" \
     --type String \
     --overwrite \
     --region ap-northeast-1 \
     --value "<publicKey-base64url>"
   ```
2. **秘密鍵入りパラメータ（`SecureString`・`PushSenderFunction` 参照用）** は、`ps` 等のプロセス引数へ秘密鍵を露出させないよう、**権限 `600` の一時ファイル経由（`--cli-input-json file://...`）＋即削除** で登録することを推奨します（生成スクリプトが出力する手順に従ってください）。
   ```bash
   TMP_JSON=$(mktemp) && chmod 600 "$TMP_JSON" && trap 'rm -f "$TMP_JSON"' EXIT
   cat <<'EOF' > "$TMP_JSON"
   {
     "Name": "/agent-hub/vapid-keys",
     "Type": "SecureString",
     "Overwrite": true,
     "Value": "{\"publicKey\":\"<base64url>\",\"privateKey\":\"<base64url>\",\"subject\":\"mailto:your-address@example.com\"}"
   }
   EOF
   aws ssm put-parameter --region ap-northeast-1 --cli-input-json "file://$TMP_JSON"
   rm -f "$TMP_JSON" && trap - EXIT
   ```

> [!CAUTION]
> `privateKey`（`credential` 区分）を Git リポジトリ・ログ・チャット・エージェント間プロンプトへ記載しないでください。

### 2.3 CDK デプロイ
通常のデプロイ手順で `PushSenderFunction` および IAM 最小権限・環境変数（`VAPID_PUBLIC_KEY_PARAM_NAME` / `VAPID_PARAM_NAME` / `VAPID_CACHE_TTL_SECONDS` / `PUSH_SENDER_FUNCTION_NAME`）が反映されます。パラメータ名を変更する場合は `-c vapidParamName=/custom/keys -c vapidPublicKeyParamName=/custom/pub` を指定します（空文字・先頭 `/` なし・両者同一名は CDK 合成時にエラーとなります）。

```bash
cd infra
npx cdk deploy \
  -c cognitoDomainPrefix=<unique-prefix> \
  -c cloudfrontPublicKeyPath=.local/cloudfront-public-key.pem
```

スタック出力に `VapidKeysParamName` と `VapidPublicKeyParamName` が表示されます。

---

## 3. 各独立 PWA への組み込み手順

管理画面 `/apps/hub/`（[web/apps/hub/](../web/apps/hub/)）が参照実装です。厳格 CSP（インライン `<script>` 禁止）を遵守して以下を追加します。

### 3.1 Service Worker（`sw.js`）
1. 先頭で共通プッシュ受信スクリプトを読み込みます。
   ```javascript
   "use strict";
   importScripts("/shared/push-sw.js");
   ```
2. キャッシュ対象（`SHELL_PATHS`）へ `"/shared/push.js"` と `"/shared/push-sw.js"` を追加し、`CACHE_NAME` のバージョンを上げます。
3. アイコンの既定パスは Service Worker のスコープ（`/apps/<slug>/`）から `/apps/<slug>/icons/icon-192.png` が自動導出されます。アイコン未配置の場合は配置してください。

### 3.2 HTML（`index.html`）
`/shared/auth.js` の直後に `/shared/push.js` を読み込み、初期状態 `disabled` の通知ボタンを配置します（インラインイベントハンドラ禁止）。

```html
<button id="btn-push-toggle" type="button" disabled>通知: 確認中...</button>
...
<script src="/shared/auth.js" defer></script>
<script src="/shared/push.js" defer></script>
<script src="/apps/<slug>/app.js" defer></script>
```

### 3.3 アプリスクリプト（`app.js`）
- **起動時**: Service Worker 登録・ログイン確認後に、`loadAllData()` 等と並行して `AgentHubPush.syncSubscription("<slug>")` と `AgentHubPush.getStatus("<slug>")` を実行します。`syncSubscription` は VAPID 公開鍵を取得して既存購読の `applicationServerKey` と比較し、不一致（鍵ローテーション後など）であれば旧購読をサーバーから `DELETE` → ローカル解除 → 再購読 → `POST` で自動追従します（許可プロンプトは表示されません）。
- **ユーザー操作（ボタンクリック）時のみ**: `AgentHubPush.subscribe("<slug>")` / `AgentHubPush.unsubscribe("<slug>")` を呼び出します（`Notification.requestPermission()` は必ずユーザー操作起点で実行）。
- `unsubscribe` はオフライン時等でも端末側の購読解除を確実に完了させ、サーバー `DELETE` はベストエフォートで実行します（失敗時は `result.warning` に警告文が返ります）。

```javascript
// 起動時の同期と状態反映（データ読込と並行実行推奨）
await navigator.serviceWorker.register("/apps/my-app/sw.js", { scope: "/apps/my-app/" });
await window.AgentHubPush.syncSubscription("my-app").catch(() => undefined);
const status = await window.AgentHubPush.getStatus("my-app");

// ボタンクリック時の ON / OFF 切替
btn.addEventListener("click", async () => {
  const current = await window.AgentHubPush.getStatus("my-app");
  if (current.subscribed) {
    const res = await window.AgentHubPush.unsubscribe("my-app");
    if (res.warning) {
      showToast(res.warning, true);
    }
  } else {
    await window.AgentHubPush.subscribe("my-app");
  }
});
```

---

## 4. API 仕様サマリ

詳細仕様は [docs/api-spec.md](./api-spec.md)、`curl` 例は [docs/api-patterns.md](./api-patterns.md) を参照してください。

| メソッド | パス | チャネル | 概要 |
| :--- | :--- | :--- | :--- |
| `GET` | `/web/push/vapid-public-key` | `web` のみ | SSM（`/agent-hub/vapid-public-key`）から公開鍵を返却（未設定・形式不正時は `503`） |
| `POST` | `/web/apps/{slug}/push/subscriptions` | `web` のみ | `PushSubscription`（`endpoint`, `keys.p256dh`, `keys.auth`）を upsert（`hub` 以外は有効な PWA Artifact 存在確認、アプリ当たり上限 100 件） |
| `DELETE` | `/web/apps/{slug}/push/subscriptions` | `web` のみ | `endpoint` 指定で購読を削除（未存在でも `200`） |
| `POST` | `/agent/apps/{slug}/push/send` | `agent` のみ | 指定アプリの購読者へ通知送信（`{app_slug, sent, failed, removed}` のみ返却） |

### 送信リクエストボディ（`POST /agent/apps/{slug}/push/send`）
- `title`（必須）: 空でない文字列（最大 200 文字）
- `body`（必須）: 空でない文字列（最大 1000 文字）
- `url`（任意・既定 `/apps/{slug}/`）: **自アプリ配下（`/apps/{slug}/` 始まり）** の同一オリジン相対パスのみ許可（他アプリ・外部 URL・`//`・`..`・制御文字は `400` 拒否。`push-sw.js` の受信時・`notificationclick` 時にも再検証）
- `tag`（任意）: 最大 128 文字（Web Push `Topic` ヘッダおよびブラウザ通知のまとめ表示に使用）
- `ttl`（任意・既定 `86400`）: `0`〜`2419200`（28 日）の整数（秒）
- `urgency`（任意・既定 `"normal"`）: `"very-low"` / `"low"` / `"normal"` / `"high"`
- **ペイロード上限**: 通知 JSON（`title`, `body`, `url`, `icon`, 任意 `tag`）の UTF-8 バイト長が **3,993 バイト**（RFC 8291 暗号化後上限 4,096 バイトからヘッダ 86B・デリミタ 1B・GCM タグ 16B を差し引いた上限）を超える場合は `400 VALIDATION_ERROR` を返します（購読 0 件でも事前検証）。

### 購読 0 件時および未設定時の挙動
- `POST /agent/apps/{slug}/push/send` は、認可・Artifact 存在/ロール検証・入力およびペイロード長検証・`PUSH_SENDER_FUNCTION_NAME` 設定確認の後に購読一覧を取得します。
- 購読が 0 件の場合、`PushSenderFunction` は呼び出さず `200 {"app_slug": "<slug>", "sent": 0, "failed": 0, "removed": 0}` を返します。
- VAPID 秘密鍵パラメータ（`/agent-hub/vapid-keys`）の未設定・形式不正による `503 PUSH_NOT_CONFIGURED` は、購読が 1 件以上存在し `PushSenderFunction` が実行されたときに返されます（公開鍵パラメータ未設定時は `GET /web/push/vapid-public-key` が即座に `503 PUSH_NOT_CONFIGURED` を返します）。

---

## 5. データ分類・認可・セキュリティ

- **送信内容のデータ分類ルール**:
  - プッシュ通知本文は外部のプッシュ配信基盤（FCM / APNs / Mozilla / WNS）および OS のロック画面を経由するため、**`credential`・`local` の情報は絶対に含めないでください**。
  - `private_cloud`（特に `uncensored` 等）の機密性の高い内容も、通知本文には直接書かず「更新あり」等の抽象的な要約にとどめ、詳細は認証済み PWA を開いて確認する運用を推奨します。
- **送信時の二重認可（`POST /agent/apps/{slug}/push/send`）**:
  1. エージェントトークンの `allowed_apps` に `{slug}`（または `"*"`）が含まれること（未許可は `403`）。
  2. `slug != "hub"` の場合、GSI1（`TYPE#artifact`）から `app_slug == slug` かつ `artifact_kind == "pwa"` かつ `status != "archived"` の Artifact を **全件** 収集し、0 件なら `404`、**すべての** 一致 Artifact の `role_scopes` をエージェントが読める（`can_read_roles`）ことでなければ `403`（フェイルクローズ。同一 `app_slug` の別 Artifact 追加による認可バイパスを防止）。
- **`hub` 送信権限の制約**:
  - `hub` は予約スラッグのため、管理画面や権限リクエスト（`PUT /web/agents/{name}/apps` 等）で `allowed_apps` に `"hub"` を個別付与できません。`POST /agent/apps/hub/push/send` を実行できるのは `allowed_apps` に **`"*"`** を持つエージェントのみです。
- **チャネル分離**: `/web/*` 専用 API を `/agent/*` で呼び出した場合や、`/agent/.../push/send` を `/web/*` で呼び出した場合は `403 FORBIDDEN` で拒否します。
- **SSRF 多層防御**: `endpoint` は `push.py` 登録時および `PushSenderFunction` 送信時の双方で、`https://`・標準ポート 443・認証情報なし・`#fragment` / 制御文字なし・空パス `/` 禁止・既知プッシュサービスホスト（`fcm.googleapis.com`, `web.push.apple.com`, `*.push.apple.com`, `updates.push.services.mozilla.com`, `*.notify.windows.com`）を検証します。送信時の `fetch` には `redirect: "error"` を指定し、リダイレクト追従を禁止して応答ボディを破棄します。

---

## 6. VAPID 鍵ローテーション手順

両 Lambda（`ApiFunction` / `PushSenderFunction`）は SSM から取得した VAPID 鍵を既定 **300 秒**（`VAPID_CACHE_TTL_SECONDS`）キャッシュします。

1. **新鍵ペアの生成**: `node infra/scripts/generate_vapid_keys.mjs --subject "mailto:..."` で新しい鍵ペアを生成します。
2. **SSM パラメータの更新**:
   - 先に公開鍵専用パラメータ（`/agent-hub/vapid-public-key`, `String`）を更新し、続けて秘密鍵入りパラメータ（`/agent-hub/vapid-keys`, `SecureString`）を `--cli-input-json file://...` 方式で更新します。
3. **キャッシュ反映待ち（最大 300 秒）**:
   - 最大 `VAPID_CACHE_TTL_SECONDS`（既定 300 秒）で両 Lambda のウォームインスタンスに新鍵が反映されます。即時反映させたい場合は Lambda の環境変数更新等でコールドスタートさせてください。
4. **ブラウザ購読の自動追従**:
   - 各ブラウザで対象 PWA を開くと、起動時の `AgentHubPush.syncSubscription("<slug>")` が新しい VAPID 公開鍵を取得し、既存購読の `applicationServerKey` 不一致を検知して「旧購読 `DELETE` → ローカル解除 → 新鍵で再購読 → `POST`」を自動実行します。
   - **切り替え中の注意**: ブラウザが再購読を完了するまでの間、旧鍵で作成された購読への通知送信はプッシュサービスから `401` / `403` / `410` 等で失敗することがあります（`410` の旧購読は自動削除されます）。

---

## 7. 制約・運用上の注意点

- **ログアウト後も通知は届き続ける仕様**:
  - Cognito からログアウトしても、ブラウザの `PushSubscription` および DynamoDB 上の購読レコードは自動削除されません（端末のプッシュ受信はバックグラウンドの Service Worker で動作するため）。
  - 通知を停止したい場合は、該当 PWA の通知ボタンから明示的に OFF（`unsubscribe`）へ切り替えてください。
  - ログアウト状態または CloudFront Signed Cookies 失効状態で通知をクリックした場合は、`/auth/login/` 経由で再ログインした後に該当アプリが開きます。
- **Android / PC Chrome**: ホーム画面へのインストールを行わなくてもブラウザタブから通知購読できます（独立インストール済み PWA でも同様に動作）。
- **iOS（Safari）**: 本基盤は Android / PC 向けを主対象としていますが、iOS Safari で Web Push を利用する場合は **ホーム画面への追加（スタンドアロン PWA 化）** が必須です。
- **サイレントプッシュ不可**: ブラウザ仕様および運用方針上、`userVisibleOnly: true` 固定とし、`push` イベント受信時は必ず通知を表示します。
- **購読の失効と自動掃除**: ブラウザのサイトデータ消去やエンドポイント失効によりプッシュサービスが `404` / `410` を返した購読は、送信時に DynamoDB から個別に削除されます（削除失敗時も他購読の整理を継続）。
- **通知許可はオリジン単位、購読はアプリ（SW スコープ）単位**: ブラウザの `Notification.permission`（許可／拒否）は CloudFront オリジン全体で共有されますが、どのアプリから通知を受け取るかは各 PWA（`/apps/<slug>/`）の購読 ON/OFF で個別に制御されます。

---

## 8. 未確認事項

以下の項目は単体テスト（モック／テストベクタ）による検証のみ完了しており、実環境での動作確認は **未確認** です。

- **実 AWS 環境への CDK デプロイおよび疎通確認**: 実 AWS アカウント上での `cdk deploy`、API Gateway / Lambda / DynamoDB / SSM Parameter Store 間の実疎通は未確認。
- **AWS Lambda `nodejs24.x` ランタイムでの SDK 動作**: `PushSenderFunction`（`nodejs24.x` / ARM64）におけるランタイム同梱 `@aws-sdk/client-ssm` の利用可否、および未同梱時の SigV4 `fetch` フォールバックの実機動作は未確認。
- **実機ブラウザでの動作**: Android Chrome・PC Chrome・iOS Safari 等での Service Worker 登録、通知許可取得、`syncSubscription` による鍵ローテーション追従、通知表示、クリック時のウィンドウフォーカス／`navigate`／`openWindow` 挙動は未確認。
- **実プッシュサービスへの実配信**: FCM / APNs / Mozilla / WNS の実エンドポイントに対する暗号化ペイロード配信、VAPID 署名受理、および失効エンドポイントの `404` / `410` 応答と自動削除は未確認。
- **CloudFront Signed Cookies 下での通知アイコン取得**: `/apps/*` が CloudFront Signed Cookies で保護されている環境において、OS の通知表示時に `/apps/<slug>/icons/icon-192.png` が Service Worker キャッシュまたは Cookie 付きリクエストで正常取得できるか、および Cookie 失効・ログアウト状態でのアイコン表示フォールバック挙動は未確認。
