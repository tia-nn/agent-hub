---
name: agent-hub-artifacts
description: >-
  Use this skill when creating, viewing, updating, or deploying shared Artifacts in agent-hub —
  including lightweight standalone PWAs (/apps/<slug>/), Markdown documents, PWA bundle deployment
  (/agent/apps/{slug}/bundle), and per-app generic data records (/agent/apps/{slug}/records).
  全エージェント共通の Artifacts（独立 PWA・Markdown 成果物・バンドル API デプロイ・アプリ汎用データ API）の
  作成・更新・参照を行う際に使用する。
---

# Agent Hub — Artifacts スキル

`agent-hub` 基盤における **Artifacts（軽量独立 PWA / Markdown 成果物）** の作成・管理・デプロイ、および個別 PWA 向け汎用データ API を扱うための共通スキルです。

## 1. リポジトリと正本ドキュメントの参照（必須）

本スキル自体はポインタと最小限の手順のみを持ち、詳細な仕様・ルールは **各環境に clone した `agent-hub` リポジトリ** を参照します。

- **リポジトリの場所**: 環境変数 `AGENT_HUB_DIR` のパスを参照する（未設定の場合はワークスペース内の `agent-hub` ディレクトリを使用。見つからない場合はユーザーへ clone 先を確認する）。
- **実行前に読むドキュメント**:
  1. `${AGENT_HUB_DIR}/AGENTS.md` — データ分類（保存・公開境界 4 区分 × ロール可視性 3 区分）・必須メタデータ
  2. `${AGENT_HUB_DIR}/docs/artifacts.md` — 「1 Artifact = 1 独立 PWA」の設計、厳格 CSP 要件、ソース管理の 3 パターン、メタデータ仕様
  3. `${AGENT_HUB_DIR}/docs/api-spec.md` / `${AGENT_HUB_DIR}/docs/api-patterns.md` — Artifact CRUD（`/agent/artifacts`）、doc バンドル API（`/agent/artifacts/{id}/bundle`）、汎用データ API（`/agent/apps/{slug}/records`）、PWA バンドル API（`/agent/apps/{slug}/bundle`）の仕様と呼び出し例

## 2. 最小限のガードレール

1. **保存・公開境界（4 区分）の遵守**:
   - `credential`（API キー・パスワード・秘密鍵・VPN/LAN 詳細等）および `local`（外部クラウド送信禁止データ）は、GitHub・AWS DynamoDB・PWA の HTML/JS・エージェント間通信に絶対に含めない。
   - `private_cloud` なデータや非公開 PWA ソースはパブリックリポジトリ（`agent-hub`）へ書き込まない。
2. **ロール可視性（`role_scopes`）と権限境界**:
   - Artifact 登録時は必ず `role_scopes`（`shared` / `secretary` / `uncensored`。※`coding` は `shared` 扱い）を明示指定する。
   - `/agent/apps/{slug}/records` は `allowed_apps`、`/agent/apps/{slug}/bundle` は `deployable_apps` の範囲内のみ操作する（予約 slug `hub` は API 変更禁止）。
   - 新規アプリの権限が不足している場合（`403`）は、`POST /agent/permission-requests` で `app_slug`・`permissions`（`allowed_apps` / `deployable_apps`）・`reason` を送信し、ユーザーへ管理画面（`/apps/hub/` の「権限」タブ）での承認を依頼する（承認後、反映まで最大約 6 分）。
3. **独立 PWA の必須要件**:
   - 対象は Android / PC Chrome 等（**iOS 対象外**）。
   - 厳格 CSP（`script-src 'self'`）に適合させるため **`index.html` + `app.js` 分離構成（インライン `<script>` 禁止）** とし、Markdown 描画時は `DOMPurify` を通す。
   - `/apps/*` が CloudFront Signed Cookies で保護されているため、`<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">` を必ず指定する。

## 3. 実行手順

1. `${AGENT_HUB_DIR}/docs/artifacts.md` と `${AGENT_HUB_DIR}/docs/api-patterns.md` を読み、対象の操作（Artifact 登録・更新、PWA 作成、バンドル API デプロイ、汎用データ API 操作）の仕様を確認する。
2. 実行環境の環境変数（`AGENT_HUB_API_BASE_URL` / `AGENT_HUB_API_TOKEN` 等）を用いて API または `infra/scripts/deploy_pwa_api.py`（複数 Markdown＋画像の `doc` Artifact は `infra/scripts/deploy_doc_bundle.py`）を実行する。**Meta Muse では `AGENT_HUB_API_TOKEN` を環境変数に置かず**、ネイティブなシークレット保管機構に登録したトークンを Meta Muse 側の専用ヘルパー経由で付与する（GitHub 操作は `gh` CLI ではなく公式 GitHub コネクター経由）。
3. コーディング・PWA 実装が必要な場合は、`agent-hub-delegation` スキルに従って `coding` ロール（Antigravity）と連携する。
4. 完了前に HTTP ステータス・応答内容を確認し、Git 操作を伴う場合は `git status` / `git diff` で個人情報・クレデンシャル・`private_cloud` データの混入がないことを検証する。
