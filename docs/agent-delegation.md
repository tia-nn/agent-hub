# エージェント間タスク移譲の仕組みと基準

本ドキュメントは、`agent-hub` における **3エージェント・3ロール構成** の責務境界、タスク移譲の優先順位（ルーティング基準）、同期・非同期の連携経路、および機密ガードレールをまとめた詳細ガイドです。全体アーキテクチャの正本は [docs/architecture.md](./architecture.md)、共通憲法は [AGENTS.md](../AGENTS.md) を参照してください。

---

## 1. 3エージェントと 3ロールの責務境界

本基盤では、3つのエージェントを **`secretary`（秘書）**・**`coding`（コーディング・技術タスク）**・**`uncensored`（無検閲）** の3ロールに分類し、ロール単位で責務とデータ可視性を分離しています。

| エージェント | 担当ロール | 識別子（`author_agent`） | 主担当・強み | やらないこと（他ロールへ移譲） | 実行環境・バックエンド |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Antigravity** | `coding` | `antigravity` | コーディング、AWS 基盤（CDK TypeScript / Lambda Python）開発・デプロイ、独立 PWA 開発、テスト、CLI 実行、API 経由の Artifacts/Memory 管理 | 日常の外部サービス操作（Gmail 等）、無検閲・表現制約緩和が要る推論（Featherless AI 直叩きも含め禁止）、スマホ起点の即時窓口 | Linux 等ワークスペース（`git`, `gh`, `cdk`, `curl`, SKILL） |
| **Meta Muse** | `secretary` | `meta-muse` | 個人秘書①・スマホ窓口・日常管理・外部サービス操作（スケジュール・メール・SNS 等）・情報収集 | ローカルコード編集、認証情報や `local_only` の外部送信、GitHub への個人情報書き込み、無検閲の大規模推論 | スマホアプリ（OpenClaw）＋ 外部からは **Muse メール経由** |
| **OpenClaw（ローカル）** | `secretary` / `uncensored` | `openclaw-local` | 個人秘書②・無検閲ロールの統合窓口・`local_only` の完全ローカル処理・大規模推論（パワーアップモード） | リポジトリ全体の大規模コード変更（`coding` へ移譲）、`local_only` 情報の外部／Featherless バックエンド送信 | Windows デスクトップ（OpenClaw CLI）<br>・通常：**LM Studio**（API 直叩きなし）<br>・パワーアップ：**Featherless AI** |

> [!NOTE]
> **システムプロンプト（Identity / Soul）の委譲と Featherless AI の位置づけ**
> - `secretary` および `uncensored` ロールのペルソナ・システムプロンプトは **OpenClaw 側の Identity / Soul** に委譲しており、`agent-hub` 側では定義しません。
> - **Featherless AI は独立エージェントではなく、OpenClaw（ローカル）のパワーアップ用クラウドバックエンド（同一 Identity / Soul）** として位置づけます。Antigravity から Featherless AI を直接呼び出すことは禁止し、`uncensored` の窓口を OpenClaw（ローカル）へ一本化します。

---

## 2. 機密レベル 3層による最優先ガードレール

タスク移譲の判断では、機能や利便性よりも **機密レベル（`sensitivity`）** を最優先に評価します。

| 機密レベル | 対象データの例 | 保存先 | 渡してよいエージェント・経路 |
| :--- | :--- | :--- | :--- |
| **`public`** | 公開可能な設計書・ルール・テンプレート・汎用コード | GitHub パブリックリポジトリ / AWS DynamoDB | 全エージェント |
| **`private_cloud`** | 個人専用の共通メモリ、進行中プロジェクト方針、非公開 Artifacts、**クレデンシャルを含まない無検閲／極秘相談** | **AWS 個人専用クラウド**（DynamoDB + 認証付き独立 PWA 群。構築前は `local-private/` へ一時退避） | 認証済みエージェント（`allowed_roles` / `allowed_apps` の範囲のみ）。**OpenClaw パワーアップモード（Featherless AI）への送信可**。GitHub 公開は禁止 |
| **`local_only`** | **クレデンシャル・接続秘匿情報専用**（API キー、パスワード、秘密鍵、AWS トークン、VPN 設定詳細、自宅 LAN IP・機器型番等） | `.env` / `local-private/`（`.gitignore` 除外）のみ | **OpenClaw（ローカル / LM Studio 通常モード）のみ**。GitHub・AWS・Featherless AI・Muse メールへの送信・転記は厳禁 |

---

## 3. 基本原則「同期ファースト」と非同期の境界

タスクの移譲は **「その場で同期的に処理してもらう（同期ファースト）」** ことを原則とします。構造上同期呼び出しできない境界に限り、以下の 2 つの非同期経路を使います。

1. **Meta Muse 宛て（Muse メール経由）**: 外部から Meta Muse を直接起動する API がないため、他エージェントからの依頼は **Muse メール** で非同期に送ります（外部メール経路のため `local_only`・認証情報は送信禁止）。
2. **Antigravity パターン②宛て（アイデアメモ PWA `/apps/ideas/` 経由）**: 端末ローカルに開いている進行中プロジェクトの改修など、外部から割り込めないタスクは `/agent/apps/ideas/records`（またはブラウザ `/apps/ideas/`）に記録し、人間がローカル端末でプロジェクトを開いた際に Antigravity へ指示して消化します。

### 3.1 発信元 × 宛先 連携マトリクス

| 発信元 ＼ 宛先 | OpenClaw（ローカル）<br>（LM Studio / Featherless AI） | Antigravity パターン①<br>（ステートレス） | Antigravity パターン②<br>（ローカル依存） | Meta Muse | AWS 個人専用クラウド API |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Antigravity**<br>（Linux / `coding`） | **同期 CLI**<br>（自宅 VPN 経由 SSH 等 ※未確認。Featherless 直叩き禁止） | —（自己実行） | —（ローカル端末で直接対話） | **非同期**<br>（Muse メール経由・`local_only` 禁止） | **同期 HTTP**<br>（`coding` / `shared` + `allowed_apps`） |
| **OpenClaw（ローカル）**<br>（Windows / `secretary`②・`uncensored`） | —（自己実行。大規模推論はパワーアップモード、クレデンシャル禁止） | **同期 CLI**<br>（到達可能時 ※未確認） | **非同期**<br>（`/agent/apps/ideas/records` 経由） | **非同期**<br>（Muse メール経由・`local_only` 禁止） | **同期 HTTP**<br>（`secretary` / `uncensored` / `shared` + `allowed_apps`） |
| **Meta Muse**<br>（スマホ / `secretary`①） | **直接 CLI 不可**<br>（PC 稼働・VPN 前提のため人間または将来ゲートウェイ経由） | **直接 CLI 不可**<br>（原則 AWS API または人間経由） | **非同期**<br>（`/agent/apps/ideas/records` 経由 ※API 仕様未確認） | —（自己実行） | **同期 HTTP**（目標）<br>（`secretary` / `shared` + `allowed_apps` ※認証仕様未確認） |

### 3.2 Antigravity 呼び出しの 2 パターン

Antigravity（`coding` ロール）への依頼は、**「特定ローカル端末のプロジェクト状態に依存するか」** で 2 分されます。

| 区分 | 対象タスクの例 | 同期呼び出し | 理由・制約 | 推奨する依頼・実行経路 |
| :--- | :--- | :---: | :--- | :--- |
| **パターン ①**<br>ステートレス／自己完結タスク | ・新規の独立 Artifact PWA 実装<br>・単発スクリプト作成、データ変換、技術調査<br>・リモート repo / AWS API のみで完結する作業 | **可能**<br>（CLI 経由） | 未コミット差分やローカル IDE 状態に依存せず、プロンプトと公開 / AWS 情報だけで完結できるため | **その場で同期実行**（CLI 経由で呼び出し、成果物を AWS へ反映）※実機コマンド・到達経路は未確認 |
| **パターン ②**<br>ローカルワークスペース依存タスク | ・ローカル端末で進行中のプロジェクトの改修<br>・未コミット変更、ローカル DB/Docker、秘匿 `.env` 前提の作業<br>・Antigravity ネイティブのプロジェクト記憶に依存する継続作業 | **不可** | ファイル・作業ツリー・環境・ネイティブ記憶が特定端末に閉じており、外部から安全に割り込めないため | **`/apps/ideas/`**（`/agent/apps/ideas/records` またはブラウザ入力）にメモを残し、ローカル端末でプロジェクトを開いた際に Antigravity へ指示 |

---

## 4. タスク移譲の優先順位とルーティング決定木

タスクが発生したら、以下の優先順位（上から順に評価）で担当エージェントと経路を決定します。

1. **機密性・外部送信可否（最優先）**: `local_only`（クレデンシャル・自宅ネットワーク設定等）→ **OpenClaw（ローカル / LM Studio）** へ固定（`local-private/` 完結）。
2. **コード実行・開発・CLI 操作の要否（`coding`）**:
   - ステートレス／自己完結 → **Antigravity パターン①（同期 CLI）**
   - ローカルワークスペース依存 → **アイデアメモ PWA（`/apps/ideas/`）→ ローカル Antigravity**
3. **無検閲・表現制約の緩和要否（`uncensored`）**:
   - 窓口は **OpenClaw（ローカル）** に一本化。
   - ローカル LLM の性能を超える長文・複雑な推論・高品質な創作は、同一 Identity / Soul の **パワーアップモード（Featherless AI バックエンド）** で処理。
4. **日常秘書・外部サービス操作（`secretary`）**:
   - スケジュール・メール・SNS 等の自律操作 → **Meta Muse**（他エージェントからは **Muse メール経由**）。
5. **上記以外（一般的な調査・文章整理・共通メモリ更新等）**:
   - 現在開いているロールで処理し、必要に応じて AWS DynamoDB へ保存（構築前は `local-private/`）。

```mermaid
flowchart TD
    Start["タスク発生"] --> Q1{"クレデンシャル・自宅ネットワーク設定等（local_only）か？"}
    Q1 -->|"はい（local_only）"| OC1["OpenClaw（ローカル / LM Studio）へ同期 CLI 呼出（local-private/ 完結）"]
    Q1 -->|"いいえ"| Q2{"コード編集・CDK/CLI・PWA 開発が必要か？"}
    Q2 -->|"はい"| Q2a{"ローカル端末の進行中プロジェクト状態に依存するか？"}
    Q2a -->|"いいえ（ステートレス／自己完結）"| AGY1["Antigravity パターン①：同期 CLI で実行"]
    Q2a -->|"はい（ローカルワークスペース依存）"| AGY2["Antigravity パターン②：/apps/ideas/ に記録し人間がローカルで指示"]
    Q2 -->|"いいえ"| Q3{"無検閲・表現制約緩和が必要か？"}
    Q3 -->|"はい"| Q4{"ローカル LLM 性能を超える大規模推論・長文か？"}
    Q4 -->|"いいえ"| OC2["OpenClaw（ローカル / LM Studio）で処理（AWS uncensored へ保存）"]
    Q4 -->|"はい"| Feather["OpenClaw（ローカル）パワーアップモード（Featherless AI バックエンド・クレデンシャル禁止）"]
    Q3 -->|"いいえ"| Q5{"外部アプリ操作・日常秘書タスクか？"}
    Q5 -->|"はい"| Muse["Meta Muse へ依頼（外部からは Muse メール経由・local_only 禁止）"]
    Q5 -->|"いいえ（調査・文章整理・記憶更新）"| Any["現在開いているロールで処理し AWS DynamoDB へ保存"]
```

---

## 5. OpenClaw パワーアップモード（Featherless AI）のガードレール

OpenClaw（ローカル）で通常モード（LM Studio）からパワーアップモード（Featherless AI：`https://api.featherless.ai/v1`）を使う場合は、以下の 4 ルールを厳守します。

1. **送信可能範囲**: `public` および **`private_cloud`（クレデンシャルを含まない極秘相談・無検閲相談・個人文脈）** は送信可。API キー・パスワード・秘密鍵・AWS トークン・自宅 VPN/LAN 詳細（`local_only`）は送信厳禁。
2. **セッション途中切替の可否**:
   - クレデンシャルを扱っていない通常会話（LM Studio）であれば、**セッション途中でパワーアップモードへ切替可**。
   - **クレデンシャル（`local_only`）を扱ったセッションからの途中切替は禁止**（会話履歴経由の漏洩防止）。
3. **Identity / Soul の衛生管理**: 個人の好みや背景は記載可だが、クレデンシャル（API キー・パスワード等）は直書き禁止。
4. **出力の保存先**: `author_agent: openclaw-local` として、`private_cloud` な成果物・メモリは自身の `uncensored` トークンで AWS へ保存する（`local_only` は `local-private/` のみ）。

---

## 6. 実機確認が必要な未確認事項

以下の項目は設計上の想定であり、実機での確認・確定後に `.env` や運用ガイドへ反映します。

- **OpenClaw（ローカル）CLI 仕様**: 具体的な実行コマンド・サブコマンド・引数、および Identity / Soul を維持したまま LM Studio ↔ Featherless AI を切り替える CLI フラグ・設定方法（未確認）。
- **Linux → Windows 到達経路**: Antigravity ワークスペースから Windows デスクトップ上の OpenClaw CLI を同期実行するための経路（自宅 VPN 経由 SSH ラッパー等。確認後に `.env` の `OPENCLAW_LOCAL_CLI` へ設定）（未確認）。
- **Antigravity パターン①の非対話 CLI 仕様**: 外部端末（Windows 等）から Antigravity を同期呼び出しする際のコマンド仕様・到達経路（未確認）。
- **Meta Muse の外部 HTTP 連携仕様**: カスタムヘッダーの Bearer トークン対応か OAuth2（Cognito）対応か（未確認。AWS API Gateway HTTP API 側では双方の並存に対応可能）。

---

## 関連ドキュメント
- 全体設計書（正本）: [docs/architecture.md](./architecture.md)
- 各エージェント別ガイド: [agents/antigravity.md](../agents/antigravity.md) / [agents/meta-muse.md](../agents/meta-muse.md) / [agents/openclaw-local.md](../agents/openclaw-local.md)
- API・CLI 呼び出しリファレンス: [.agents/skills/multi-agent-hub/references/api-patterns.md](../.agents/skills/multi-agent-hub/references/api-patterns.md)
