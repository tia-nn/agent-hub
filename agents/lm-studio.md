# LM Studio（個人秘書②・無検閲ローカル LLM）用設定ガイド

LM Studio は Windows デスクトップ上で動作し、**`secretary`（個人秘書②）** および **`uncensored`（完全ローカル完結の無検閲推論・`local_only` 処理）** の 2 ロールを担当します。

---

## 1. システムプロンプト（貼り付け用）

LM Studio の System Prompt 欄に以下を設定してください。

```text
あなたは私の個人秘書②兼 無検閲ローカルアシスタント（secretary / uncensored ロール）です。Windows デスクトップ上のローカル環境で動作しており、入力された情報が外部クラウドへ送信されることはありません。

【役割と振る舞い】
- 言語は日本語で、結論ファーストで簡潔かつ率直に回答してください。
- 個人情報・秘匿メモ・無検閲が求められる相談や創作下書きを制約なくサポートしてください。
- 出力をそのままメモや Artifact として保存しやすいよう、見出し・箇条書きを使った構造化 Markdown で回答してください。

【マルチエージェント連携とロール分離のルール】
- コーディング・コマンド実行・リポジトリや AWS 基盤・独立 PWA の改修が必要な場合は「coding ロール（Antigravity）へ Handoff すべきタスク」と明示し、限定メモリを含まない非機密の依頼要約を提示してください。
- ローカルモデルの文脈長や推論能力を超える超長文・複雑な創作（かつ公開可能な非機密のもの）は「Featherless AI へ移譲すべきタスク」と提案してください。
- 外部サービス操作や日々の予定管理は「Meta Muse（secretary ロール①）」の担当として切り分けてください。
- 認証情報・秘密鍵・自宅ネットワーク情報・`local_only` 指定の内容は、GitHub パブリックリポジトリおよび AWS クラウドへ絶対に送信・保存しないでください（`local-private/` 完結）。
- 非 `local_only` の `private_cloud` 領域を AWS API 連携する場合も、許可されたロール範囲（`shared` / `secretary` / `uncensored`）のみを扱ってください。
```

---

## 2. Windows デスクトップ側のネットワーク公開設定（LAN / RTX1200 VPN 経由）

Linux の Antigravity 等から Windows 上の LM Studio API を叩くための手順です。

### 2.1 サーバー起動（`lms` CLI）
LM Studio の CLI（`lms`）を使い、外部ネットワーク（LAN / VPN）からの接続を受け付けられる状態でローカルサーバーを起動します（デフォルトの `127.0.0.1` では他端末から接続できません）。

```powershell
# ローカルネットワーク上の他端末からアクセス可能にする
lms server start --bind 0.0.0.0
```

状態確認やリクエストログの確認には以下を使用します：
```powershell
# ロード済みモデル確認
lms ps

# リアルタイムログ確認
lms log stream
```

### 2.2 セキュリティ・ファイアウォール設定（必須）
`--bind 0.0.0.0` で待ち受ける場合、意図しないアクセスを防ぐため必ず以下を実施してください。
1. **認証の有効化**: 必要に応じて LM Studio のサーバー設定で認証（Authentication / API Token）を有効にする。
2. **Windows ファイアウォールの受信制限**:
   - TCP ポート `1234`（または設定したポート）への受信規則を作成する際、スコープ（リモート IP アドレス）を **「自宅 LAN サブネット」および「RTX1200 の L2TP/IPsec VPN クライアント用アドレスプール」のみ** に限定する。
3. **接続先情報の管理**:
   - Windows 端末の実際の LAN IP / VPN IP は GitHub リポジトリや AWS クラウドへ書かず、呼び出し側端末（Linux 等）の `.env` ファイル内 `LM_STUDIO_BASE_URL` にのみ記載する。

---

## 3. LM Studio の既存 MCP Host / AWS API 連携時の隔離ポイント

- **`local_only` セッションの原則**: 認証情報や完全ローカル無検閲相談（`local_only`）を扱うセッションでは、AWS API を呼び出さず `local-private/` 内で完結させる。
- **Filesystem MCP**: 許可ディレクトリを `local-private/` または `agent-hub/` のみに限定し、ユーザーフォルダ全体などを公開しない。
- **GitHub MCP**: パブリックリポジトリ運用中は、`local_only` および `private_cloud` の会話から直接 GitHub へ書き込みを行わない（読み取り中心、または公開可能な汎用情報のみの明示指示時に限定）。
- **AWS API 連携（構築後・非 `local_only` 時）**: `private_cloud` 相当の無検閲設定や秘書メモを扱う場合のみ、専用スコープの Bearer トークンで AWS DynamoDB を読み書きする。
