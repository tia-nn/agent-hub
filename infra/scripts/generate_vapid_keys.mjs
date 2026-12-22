#!/usr/bin/env node
/**
 * Web Push（VAPID / P-256）用鍵ペアを生成し、SSM Parameter Store への
 * 登録手順（秘密鍵入り SecureString と公開鍵専用 String の 2 パラメータ）を表示するヘルパースクリプト。
 *
 * 前提: Node.js 20 以降（標準 node:crypto のみ使用、外部パッケージ不要）。
 * 秘密鍵はファイルへ書き出さず、標準出力にのみ表示します。
 * 出力内容をリポジトリ・ログ・チャット等へ転記しないでください。
 */

import crypto from "node:crypto";

const DEFAULT_PARAM_NAME = "/agent-hub/vapid-keys";
const DEFAULT_PUBLIC_KEY_PARAM_NAME = "/agent-hub/vapid-public-key";
const DEFAULT_REGION = "ap-northeast-1";
const CONTROL_OR_SPACE_RE = /[\x00-\x1f\x7f\s]/;

function base64UrlEncode(buf) {
  return Buffer.from(buf)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function validateParamName(name, flagName) {
  const trimmed = String(name || "").trim();
  if (
    !trimmed ||
    !trimmed.startsWith("/") ||
    trimmed === "/" ||
    trimmed.includes("//") ||
    trimmed.split("/").includes("..") ||
    CONTROL_OR_SPACE_RE.test(trimmed)
  ) {
    throw new Error(
      `${flagName} は先頭 '/' 始まりの有効な SSM パラメータ名で指定してください`
    );
  }
  return trimmed;
}

function validateSubject(subject) {
  if (
    typeof subject !== "string" ||
    !subject.trim() ||
    CONTROL_OR_SPACE_RE.test(subject)
  ) {
    throw new Error(
      "--subject は必須です（mailto:<address> または https://<origin> 形式で指定してください）"
    );
  }
  if (subject.startsWith("mailto:")) {
    const addr = subject.slice("mailto:".length);
    if (
      addr.length < 3 ||
      !addr.includes("@") ||
      addr.startsWith("@") ||
      addr.endsWith("@")
    ) {
      throw new Error("--subject の mailto: 形式が不正です");
    }
    return subject;
  }
  if (subject.startsWith("https://")) {
    let parsed;
    try {
      parsed = new URL(subject);
    } catch {
      throw new Error("--subject の https:// URL 形式が不正です");
    }
    if (parsed.protocol !== "https:" || !parsed.hostname) {
      throw new Error("--subject の https:// URL 形式が不正です");
    }
    return subject;
  }
  throw new Error("--subject は mailto: または https:// 形式で指定してください");
}

function parseArgs(argv) {
  const opts = {
    paramName: DEFAULT_PARAM_NAME,
    publicKeyParamName: DEFAULT_PUBLIC_KEY_PARAM_NAME,
    subject: null,
    region:
      process.env.AWS_REGION ||
      process.env.AWS_DEFAULT_REGION ||
      DEFAULT_REGION,
    help: false,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "-h" || arg === "--help") {
      opts.help = true;
    } else if (arg === "--param-name" && argv[i + 1] !== undefined) {
      opts.paramName = argv[++i];
    } else if (arg === "--public-key-param-name" && argv[i + 1] !== undefined) {
      opts.publicKeyParamName = argv[++i];
    } else if (arg === "--subject" && argv[i + 1] !== undefined) {
      opts.subject = argv[++i];
    } else if (arg === "--region" && argv[i + 1] !== undefined) {
      opts.region = argv[++i];
    } else {
      throw new Error(`不明または値不足の引数です: ${arg}`);
    }
  }

  if (opts.help) {
    return opts;
  }

  opts.subject = validateSubject(opts.subject);
  opts.paramName = validateParamName(opts.paramName, "--param-name");
  opts.publicKeyParamName = validateParamName(
    opts.publicKeyParamName,
    "--public-key-param-name"
  );
  if (opts.paramName === opts.publicKeyParamName) {
    throw new Error(
      "--param-name と --public-key-param-name には別々の SSM パラメータ名を指定してください"
    );
  }
  return opts;
}

function generateVapidKeys() {
  const ecdh = crypto.createECDH("prime256v1");
  ecdh.generateKeys();
  const publicKey = base64UrlEncode(ecdh.getPublicKey());
  const privateKey = base64UrlEncode(ecdh.getPrivateKey());
  return { publicKey, privateKey };
}

function shellSingleQuote(str) {
  return `'${str.replace(/'/g, "'\\''")}'`;
}

function printUsage() {
  console.log(
    [
      "使い方: node infra/scripts/generate_vapid_keys.mjs --subject <mailto:...|https://...> [オプション]",
      "",
      "必須オプション:",
      "  --subject <mailto:...|https://...>     VAPID 連絡先 subject（必須）",
      "",
      "任意オプション:",
      `  --param-name <name>                    秘密鍵入り JSON 用 SSM パラメータ名（既定: ${DEFAULT_PARAM_NAME}）`,
      `  --public-key-param-name <name>         公開鍵専用 String 用 SSM パラメータ名（既定: ${DEFAULT_PUBLIC_KEY_PARAM_NAME}）`,
      `  --region <region>                      AWS リージョン（既定: ${DEFAULT_REGION}）`,
      "  -h, --help                             このヘルプを表示",
    ].join("\n")
  );
}

function main() {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(`エラー: ${err.message}`);
    console.error("");
    printUsage();
    process.exit(1);
  }

  if (opts.help) {
    printUsage();
    return;
  }

  const { publicKey, privateKey } = generateVapidKeys();
  const cliInputJson = JSON.stringify(
    {
      Name: opts.paramName,
      Type: "SecureString",
      Overwrite: true,
      Value: JSON.stringify({
        publicKey,
        privateKey,
        subject: opts.subject,
      }),
    },
    null,
    2
  );

  console.log("=== VAPID 鍵ペアを生成しました（ファイルには保存していません）===");
  console.log("");
  console.log("公開鍵（base64url）:");
  console.log(publicKey);
  console.log("");
  console.log(
    "※ 以下には秘密鍵が含まれます。プロセス引数（ps）やシェル履歴・ログに残らないよう取り扱い、リポジトリ・チャット等へ絶対に記載しないでください。"
  );
  console.log("");
  console.log("=== 1. 公開鍵専用パラメータ（String / ApiFunction 参照用）の登録 ===");
  console.log(
    [
      "aws ssm put-parameter \\",
      `  --name ${shellSingleQuote(opts.publicKeyParamName)} \\`,
      "  --type String \\",
      "  --overwrite \\",
      `  --region ${shellSingleQuote(opts.region)} \\`,
      `  --value ${shellSingleQuote(publicKey)}`,
    ].join("\n")
  );
  console.log("");
  console.log(
    "=== 2. 秘密鍵入りパラメータ（SecureString / PushSenderFunction 参照用）の推奨登録手順 ==="
  );
  console.log(
    "※ コマンドライン引数に秘密鍵を露出させないため、権限 600 の一時ファイル経由（--cli-input-json）＋即削除を推奨します。"
  );
  console.log("");
  console.log("TMP_JSON=$(mktemp) && chmod 600 \"$TMP_JSON\" && trap 'rm -f \"$TMP_JSON\"' EXIT");
  console.log("cat <<'EOF' > \"$TMP_JSON\"");
  console.log(cliInputJson);
  console.log("EOF");
  console.log(
    `aws ssm put-parameter --region ${shellSingleQuote(opts.region)} --cli-input-json "file://$TMP_JSON"`
  );
  console.log("rm -f \"$TMP_JSON\" && trap - EXIT");
}

main();
