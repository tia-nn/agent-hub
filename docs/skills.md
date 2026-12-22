# 共通スキルの管理・同期規約

本ドキュメントは、`agent-hub` における **エージェント向けスキルの Git 正本管理、データ分類ごとの配置場所、ディレクトリ・命名規約、および各ランタイムへの配布・同期方法** をまとめたガイドです。データ分類とロール可視性の定義は [AGENTS.md](../AGENTS.md) を正本とします。

---

## 1. 基本方針（決定事項）

- **Git 正本**: スキルの正本は Git リポジトリで管理する。
- **スキル別ディレクトリ構成**: 1 スキル = 1 ディレクトリ（`<skills-root>/<name>/SKILL.md`）とし、必要に応じて `scripts/`・`references/`・`assets/` を同居させる。
- **正本メタデータは `SKILL.md` 先頭 frontmatter に一本化**: AgentSkills 標準の YAML frontmatter（`name` / `description`）を正本とする。
- **`skill.yaml` は派生物として自動生成**: Meta Muse 向けの `skill.yaml` は正本リポジトリに置かず、取り込み時に `SKILL.md` の frontmatter から生成する（説明文の二重管理によるドリフトを防ぐため）。
- **明示指定による取り込み**: ランタイムや実行環境ごとに利用するロール・機能が異なるため、同期スクリプトでは取り込むスキル名を `--skill` で明示指定して環境ごとに選択する。

---

## 2. データ分類ごとの置き場

[AGENTS.md §2](../AGENTS.md#2-データ分類保存公開境界-4区分--ロール可視性-3区分) の「保存・公開境界 × ロール可視性」に従い、スキルの置き場を分離します。

| データ分類（境界 × 可視性） | 置き場（正本） | 備考 |
| :--- | :--- | :--- |
| **`public` × `shared`** | `agent-hub`（パブリックリポジトリ）の `.agents/skills/<name>/` | 全エージェント共通で公開可能な基盤スキル |
| **`private_cloud` × `shared` / `secretary`** | ロール別 Private リポジトリ（例: `artifacts-shared` / `artifacts-secretary` 等）の `skills/<name>/` | ロール可視性に合う非公開スキルを配置。ロールが異なるスキルはリポジトリを分ける。パブリックリポジトリへ配置禁止 |
| **`uncensored`** | **OpenClaw（ローカル）専用** | 他ロール・他エージェントへの持ち出し・共有禁止 |
| **`local`** | **ローカル環境のみ（GitHub 配置禁止）** | 外部クラウドへ出さないローカル専用運用 |
| **`credential`** | **スキルへ一切記載しない** | API キー・トークン・接続秘匿情報等は各常駐環境のネイティブ機構で個別管理 |

> [!NOTE]
> **テンプレートリポジトリについて**: テンプレートリポジトリはデータ分類ではなく雛形リポジトリのため、実体スキルは配置せず構成規約と同期手順へのポインタのみを置きます（詳細は §7 参照）。

---

## 3. スキル別ディレクトリ構成と命名規則

### 3.1 ディレクトリ構成

```text
<skills-root>/
└── <name>/
    ├── SKILL.md          # 必須: 先頭に YAML frontmatter（name, description）＋本文
    ├── scripts/          # 任意: スキル専用の補助スクリプト
    ├── references/       # 任意: 参照用ドキュメント
    └── assets/           # 任意: テンプレートや静的ファイル
```

### 3.2 命名規則と frontmatter 規約

- **`name`（必須）**:
  - **小文字英数字とハイフン（`-`）のみ** 使用可（正規表現 `^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$`）。先頭・末尾のハイフンは不可。
  - **ディレクトリ名と frontmatter の `name` の完全一致を必須** とする。
- **`description`（必須）**:
  - スキルの用途と発火条件を簡潔に記述する。
  - 単一行（プレーンまたは引用符付き）または YAML 折りたたみ複数行（`description: >-`）を使用する。
  - ※OpenClaw の公開ドキュメントでは `description` は 1 行・160 文字未満が推奨され、`name` はハイフン区切りとされている（**実機未確認**）。新規・汎用スキルではこの制約も意識して簡潔に保つこと。なお、本リポジトリの既存 `agent-hub-*` スキルは日英併記のため 160 文字を超えており、OpenClaw 実機導入時に文字数上限が厳格に適用されるかは **未確認**（必要に応じて実機確認のうえ短縮を検討する）。

```markdown
---
name: example-skill
description: >-
  Use this skill when ...
  〇〇を行う際に使用する。
---

# Example Skill 見出し
```

---

## 4. 各ランタイムへの配布・同期方法

| ランタイム | 担当ロール | 発見・配置先 | 配布方法 | 確認状況・備考 |
| :--- | :--- | :--- | :--- | :--- |
| **Meta Muse** | `secretary` | `~/workspace/custom-skills/<name>/`（`SKILL.md` + `skill.yaml`） | `scripts/sync_skills.py` で `--skill` 明示指定して取り込む | symlink を辿ってスキル発見できることは **実機確認済み**。`sync_skills.py` による実環境取り込みおよび未知キー除外時の挙動は **実機未確認** |
| **Antigravity** | `coding` | `~/.gemini/config/skills/`（およびワークスペース内 `.agents/skills/`） | `~/.gemini/config/skills/` への symlink 方式 | 現行運用で **確認済み**（`SKILL.md` frontmatter をそのまま参照） |
| **OpenClaw（ローカル）** | `secretary` / `uncensored` | `.agents/skills` / `extraDirs` 設定 | 正本ディレクトリを参照または `extraDirs` に指定（frontmatter 形式） | 公開ドキュメント確認済み・**実機未確認**（`description` 1 行 160 文字未満推奨・`name` ハイフン区切り制約あり。既存長文 `description` の扱いは未確認） |
| **Gemini Tasks** | `task` | なし（リポジトリ clone・スキル配置対象外） | 呼び出し元の常駐エージェントから必要な手順・制約をプロンプトへ転記 | **設計方針**（常駐エージェント内ブラウザ操作は実機確認中。`credential`・`local`・`uncensored` の転記禁止） |

> [!NOTE]
> `agent-hub-gemini-tasks` は常駐エージェント（Meta Muse / OpenClaw ローカル）が自 VM 内ブラウザから Gemini Tasks を操作するための共通スキルです（[README.md](../README.md)・[docs/agent-delegation.md](./agent-delegation.md) 参照）。どのランタイム・環境へどのスキルを導入するかは、環境ごとの要件に応じて `--skill` で明示指定して選択します。

---

## 5. `scripts/sync_skills.py` と `skill.yaml` 自動生成方式

Meta Muse 等の `SKILL.md` + `skill.yaml` 形式ランタイムへ正本スキルを取り込むため、Python 標準ライブラリのみで動作する同期スクリプト [scripts/sync_skills.py](../scripts/sync_skills.py) を提供しています。

### 5.1 基本コマンド

```bash
# 変更内容の事前確認（書き込みなし。--force 影響箇所があれば警告表示）
python3 scripts/sync_skills.py import \
  --source .agents/skills \
  --target ~/workspace/custom-skills \
  --skill agent-hub-artifacts \
  --skill agent-hub-delegation \
  --dry-run

# スキルの取り込み（symlink 作成 + skill.yaml 生成・更新）
python3 scripts/sync_skills.py import \
  --source .agents/skills \
  --target ~/workspace/custom-skills \
  --skill agent-hub-artifacts \
  --skill agent-hub-delegation

# ドリフト検証（書き込みなし。差分があれば一覧表示し非ゼロ終了）
python3 scripts/sync_skills.py check \
  --source .agents/skills \
  --target ~/workspace/custom-skills \
  --skill agent-hub-artifacts \
  --skill agent-hub-delegation
```

### 5.2 `import` の動作と保護ルール

1. **事前検証と経路保護（破損防止）**:
   - 指定された全スキルについて、名前規約・frontmatter・経路安全性・既存ファイルとの競合を先に検証し、1 件でもエラーがあれば何も書き込まずに終了します。
   - `--source` と `--target` が同一または包含関係（双方向・未存在パス含む）にある場合、スキル／ファイル単位で正本と同一実体（ハードリンク等）になる場合、および正本側の `SKILL.md` や付随ディレクトリが正本ルート外を指す symlink である場合はエラー停止します。
   - 適用フェーズで I/O エラーが発生した場合は途中失敗である旨と適用済み操作を標準エラーへ出力して非ゼロ終了します。
2. **ディレクトリと symlink 作成**:
   - `<target>/<name>/` を実ディレクトリとして作成（既存なら再利用）。
   - `SKILL.md` および正本側に存在する `scripts/`・`references/`・`assets/` を正本への絶対パス symlink にする。保護ルールは両者共通とする：
     - 既存 symlink が正本と同一実体を指す場合（例: 相対パス symlink）のみ、自動で絶対パス symlink へ正規化する。
     - 異なるリンク先を指す既存 symlink の張り替えはエラー停止（`--force` 必須）。
     - `SKILL.md` が通常ファイルで正本と内容一致の場合は自動で symlink へ置換。内容が異なる場合はエラー停止（`--force` 必須）。
     - 既存の実ディレクトリを symlink へ置換する場合はエラー停止（`--force` 必須。適用時は一時退避 → symlink 作成〔失敗時復元〕→ 退避削除の二段階で置換）。
   - 正本側から削除された付随ディレクトリへの古い symlink（正本ルート配下を指すもの）が取り込み先に残っている場合は自動で削除する。
3. **`skill.yaml` の生成・更新（決定的出力と保護）**:
   - `name`・`description`: 毎回 `SKILL.md` の frontmatter から同期する。
   - `title`・`category`・`include_in_prompt`: 既存の通常ファイル `skill.yaml` がある場合はその値を保持する（`title`・`category` が空または空白のみの場合はデフォルトへ補完）。存在しない場合のデフォルトは以下とする。
     - `title`: `SKILL.md` 本文の最初の見出し（見出しが無ければ `name`）
     - `category`: `Productivity`
     - `include_in_prompt`: `true`
   - **未知トップレベルキーの保護**: 既存 `skill.yaml` に上記 5 キー以外の未知キー（`managed`・`skill_improvement` 等）が含まれる場合は、`--force` なしではエラー停止する。
   - **symlink の保護**: 既存 `skill.yaml` が symlink の場合は、`--force` なしではエラー停止する。
   - 文字列値は JSON 互換の常時ダブルクォートで決定的に出力し（日付・時刻・数値・予約語の型化け防止）、既存ファイルのパーミッションを引き継ぎ（新規は `umask` 反映）、再実行しても冪等に動作します。
4. **`--force` の影響範囲と `--dry-run` での事前確認**:
   - `--force` は以下の破壊的変更をすべて許可します。実行前に必ず `--force --dry-run` で `[警告]` 表示（削除対象キー一覧や置換対象パス）を確認してください。
     1. 内容が異なる既存 `SKILL.md`（通常ファイル）の symlink 置換
     2. 既存の実ディレクトリ（`scripts/` 等）の削除と symlink 置換
     3. 異なるリンク先を指す既存 symlink（`SKILL.md`・付随ディレクトリ）の張り替え
     4. 壊れた、または symlink の既存 `skill.yaml` の初期化（通常ファイルとして再生成）
     5. 既存 `skill.yaml` に含まれる未知トップレベルキーの削除

### 5.3 `check` の動作

- 書き込みを一切行わず、以下を検証します。
  - `SKILL.md` および正本側に存在する `scripts/`・`references/`・`assets/` の symlink 先が正本の絶対パスと一致すること
  - 正本から削除された付随ディレクトリへの古い symlink が残っていないこと
  - `skill.yaml` が symlink ではなく通常ファイルとして存在し、必須 5 フィールド（`name` / `title` / `description` / `category` / `include_in_prompt`）が揃い、文字列フィールドが空でないこと
  - `skill.yaml` に管理外の未知トップレベルキーが存在しないこと
  - `skill.yaml` の `name`・`description` が正本 `SKILL.md` の frontmatter と一致すること
- ドリフトが無ければ終了コード `0`、ドリフトがあれば一覧表示して非ゼロ終了します。

---

## 6. 自動改善ジョブ管理スキル（`managed: true`）を正本移行する際の注意

Meta Muse 側で自動改善ジョブ等により管理されているスキル（`skill.yaml` に `managed: true` や `skill_improvement` 等が付与されているもの）を Git 正本へ移行する場合、以下の競合リスクに注意してください。

- **自動更新との競合**: `SKILL.md` を Git 正本への symlink に切り替えた状態でランタイム側の自動改善ジョブが動き続けると、正本リポジトリ側のファイルが意図せず書き換わったり、逆に `sync_skills.py` の再実行でランタイム側が書き換えた `skill.yaml`（`description` や未知キー等）と競合する可能性があります。
- **未知キーによる安全停止**: `sync_skills.py` は既存 `skill.yaml` に `managed`・`skill_improvement` 等の未知キーがあると、`import` ではデフォルトでエラー停止し、`check` でもドリフトとして報告します。
- **移行時の手順・判断**:
  1. 移行対象スキルが自動改善ジョブの対象（`managed: true` 等）でないか事前確認する。
  2. Git 正本へ移行するスキルは、自動改善ジョブによる直接書き換え対象から外すか、更新フローを Git 正本への変更（PR / コミット → `sync_skills.py import`）に一本化する。
  3. 移行前後の差分および未知キー削除対象は `sync_skills.py import --force --dry-run` および `check` で確認する。

---

## 7. テンプレートリポジトリの方針

新規ロール別リポジトリやプロジェクトの雛形となる **テンプレートリポジトリ** には、スキルの実体（`SKILL.md` や `skill.yaml`）を置かず、以下の **構成規約のみ** を記載します。

- スキル配置ディレクトリ（例: `skills/<name>/SKILL.md`）の規約
- 命名規則とデータ分類（`private_cloud` / `local` / `credential` の禁止事項）
- 本ドキュメントおよび `scripts/sync_skills.py` による同期・検証手順へのポインタ
