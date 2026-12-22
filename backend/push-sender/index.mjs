/**
 * Web Push（RFC 8291 aes128gcm / RFC 8292 VAPID）送信専用 Node.js Lambda。
 * 外部パッケージ依存なし（Node.js 標準 node:crypto / fetch のみ）。
 * 注意: endpoint・購読鍵・VAPID 秘密鍵はログおよびレスポンスへ一切出力しない。
 */

import crypto from "node:crypto";

const DEFAULT_VAPID_PARAM_NAME = "/agent-hub/vapid-keys";
const DEFAULT_VAPID_CACHE_TTL_SECONDS = 300;
const DEFAULT_TTL_SECONDS = 86400;
const DEFAULT_URGENCY = "normal";
const DEFAULT_VAPID_EXPIRATION_SECONDS = 12 * 60 * 60; // 12 時間
const DEFAULT_REQUEST_TIMEOUT_MS = 10_000;
const DEFAULT_CONCURRENCY = 10;
const DEFAULT_RECORD_SIZE = 4096;
const MIN_RECORD_SIZE = 18;
const MAX_RECORD_SIZE = 0xffffffff;
const MAX_ENCRYPTED_PAYLOAD_BYTES = 4096;
// ヘッダ 86B（salt 16 + rs 4 + idlen 1 + keyid 65）+ デリミタ 1B + GCM タグ 16B = 103B
export const MAX_PLAINTEXT_BYTES = MAX_ENCRYPTED_PAYLOAD_BYTES - 86 - 1 - 16; // 3993
const MAX_ENDPOINT_LEN = 2048;
const REMAINING_TIME_SAFETY_MARGIN_MS = 2500;

const VALID_URGENCIES = new Set(["very-low", "low", "normal", "high"]);
const BASE64URL_RE = /^[A-Za-z0-9_-]+={0,2}$/;
const TOPIC_RE = /^[A-Za-z0-9_-]{1,32}$/;
const HOST_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const CONTROL_CHAR_RE = /[\x00-\x1f\x7f]/;
const WHITESPACE_RE = /\s/;

const EXACT_PUSH_HOSTS = new Set([
  "fcm.googleapis.com",
  "web.push.apple.com",
  "updates.push.services.mozilla.com",
]);
const SUFFIX_PUSH_HOSTS = [".push.apple.com", ".notify.windows.com"];

let cachedVapidParamName = null;
let cachedVapidKeys = null;
let cachedVapidExpiresAt = 0;

/**
 * テスト用に VAPID 鍵キャッシュを初期化する。
 */
export function clearVapidCache() {
  cachedVapidParamName = null;
  cachedVapidKeys = null;
  cachedVapidExpiresAt = 0;
}

/**
 * VAPID キャッシュ TTL（秒）を環境変数から解決する。
 */
export function resolveVapidCacheTtlSeconds() {
  const raw = process.env.VAPID_CACHE_TTL_SECONDS;
  if (typeof raw !== "string" || !raw.trim()) {
    return DEFAULT_VAPID_CACHE_TTL_SECONDS;
  }
  const parsed = Number(raw.trim());
  if (!Number.isInteger(parsed) || parsed < 0) {
    return DEFAULT_VAPID_CACHE_TTL_SECONDS;
  }
  return parsed;
}

/**
 * Buffer / Uint8Array をパディングなし base64url 文字列へ変換する。
 */
export function base64UrlEncode(input) {
  const buf = Buffer.isBuffer(input) ? input : Buffer.from(input);
  return buf
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

/**
 * base64url 文字列を Buffer へデコードする。
 */
export function base64UrlDecode(str) {
  if (typeof str !== "string" || str.length === 0 || !BASE64URL_RE.test(str)) {
    throw new Error("不正な base64url 文字列です");
  }
  const normalized = str.replace(/-/g, "+").replace(/_/g, "/");
  const padLen = (4 - (normalized.length % 4)) % 4;
  return Buffer.from(normalized + "=".repeat(padLen), "base64");
}

/**
 * 文字列の SHA-256（小文字 hex）を返す。
 */
export function sha256Hex(value) {
  return crypto.createHash("sha256").update(String(value), "utf8").digest("hex");
}

/**
 * 既知の主要 Web Push サービスホストのみ許可する（SSRF 多層防御）。
 */
function isAllowedPushHost(hostname) {
  if (typeof hostname !== "string" || !hostname) {
    return false;
  }
  const host = hostname.toLowerCase();
  if (EXACT_PUSH_HOSTS.has(host)) {
    return true;
  }
  for (const suffix of SUFFIX_PUSH_HOSTS) {
    if (host.endsWith(suffix)) {
      const prefix = host.slice(0, -suffix.length);
      if (!prefix) {
        return false;
      }
      const labels = prefix.split(".");
      if (labels.every((label) => HOST_LABEL_RE.test(label))) {
        return true;
      }
    }
  }
  return false;
}

/**
 * PushSubscription の endpoint を push.py と同等の基準で検証する（SSRF 多層防御）。
 * @returns {URL} 検証済み URL オブジェクト
 */
export function validatePushEndpoint(endpoint) {
  if (typeof endpoint !== "string") {
    throw new Error("購読 endpoint が不正です");
  }
  if (CONTROL_CHAR_RE.test(endpoint)) {
    throw new Error("購読 endpoint に制御文字は含められません");
  }
  const trimmed = endpoint.trim();
  if (!trimmed || trimmed.length > MAX_ENDPOINT_LEN) {
    throw new Error("購読 endpoint の長さが不正です");
  }
  if (WHITESPACE_RE.test(trimmed)) {
    throw new Error("購読 endpoint に空白文字は含められません");
  }
  if (trimmed.includes("#")) {
    throw new Error("購読 endpoint にフラグメントは含められません");
  }

  let parsedUrl;
  try {
    parsedUrl = new URL(trimmed);
  } catch {
    throw new Error("購読 endpoint の URL 形式が不正です");
  }

  if (parsedUrl.protocol !== "https:") {
    throw new Error("購読 endpoint は https である必要があります");
  }
  if (parsedUrl.hash !== "") {
    throw new Error("購読 endpoint にフラグメントは含められません");
  }
  if (parsedUrl.username !== "" || parsedUrl.password !== "") {
    throw new Error("購読 endpoint に認証情報は含められません");
  }
  if (parsedUrl.port !== "" && parsedUrl.port !== "443") {
    throw new Error("購読 endpoint に非標準ポートは指定できません");
  }
  if (!isAllowedPushHost(parsedUrl.hostname)) {
    throw new Error("購読 endpoint のホストは許可されたプッシュサービスではありません");
  }
  if (!parsedUrl.pathname || parsedUrl.pathname === "/") {
    throw new Error("購読 endpoint のパスが不正です");
  }

  return parsedUrl;
}

/**
 * RFC 8291（aes128gcm）＋ RFC 8188 に準拠して Web Push ペイロードを暗号化する。
 *
 * @param {string | Buffer | Uint8Array} plaintext - 送信ペイロード（UTF-8 文字列またはバイト列）
 * @param {string} uaPublicKeyBase64Url - 購読側 p256dh 公開鍵（65 バイト非圧縮点・base64url）
 * @param {string} authSecretBase64Url - 購読側 auth シークレット（16 バイト・base64url）
 * @param {object} [options] - テスト用の任意決定論パラメータ（salt, serverPrivateKey, recordSize）
 * @returns {Buffer} Content-Encoding: aes128gcm のリクエストボディ全体
 */
export function encryptPayload(
  plaintext,
  uaPublicKeyBase64Url,
  authSecretBase64Url,
  options = {}
) {
  const plaintextBuf = Buffer.isBuffer(plaintext)
    ? plaintext
    : typeof plaintext === "string"
      ? Buffer.from(plaintext, "utf8")
      : Buffer.from(plaintext);

  const uaPublicKey = base64UrlDecode(uaPublicKeyBase64Url);
  if (uaPublicKey.length !== 65 || uaPublicKey[0] !== 0x04) {
    throw new Error("uaPublicKey は 65 バイトの非圧縮 P-256 公開鍵である必要があります");
  }

  const authSecret = base64UrlDecode(authSecretBase64Url);
  if (authSecret.length !== 16) {
    throw new Error("authSecret は 16 バイトである必要があります");
  }

  const recordSize = options.recordSize ?? DEFAULT_RECORD_SIZE;
  if (
    !Number.isInteger(recordSize) ||
    recordSize < MIN_RECORD_SIZE ||
    recordSize > MAX_RECORD_SIZE
  ) {
    throw new Error(
      `recordSize は ${MIN_RECORD_SIZE}〜${MAX_RECORD_SIZE} の整数である必要があります`
    );
  }

  // RFC 8188 Section 2: 最終レコードのデリミタ 0x02 を付与する
  const paddedPlaintext = Buffer.concat([plaintextBuf, Buffer.from([0x02])]);
  const minRecordSize = paddedPlaintext.length + 16;
  if (recordSize < minRecordSize) {
    throw new Error("ペイロードがレコードサイズ上限を超えています");
  }

  const asEcdh = crypto.createECDH("prime256v1");
  if (options.serverPrivateKey) {
    asEcdh.setPrivateKey(
      Buffer.isBuffer(options.serverPrivateKey)
        ? options.serverPrivateKey
        : Buffer.from(options.serverPrivateKey)
    );
  } else {
    asEcdh.generateKeys();
  }
  const asPublicKey = asEcdh.getPublicKey();
  const ecdhSecret = asEcdh.computeSecret(uaPublicKey);

  const salt = options.salt
    ? Buffer.from(options.salt)
    : crypto.randomBytes(16);
  if (salt.length !== 16) {
    throw new Error("salt は 16 バイトである必要があります");
  }

  // RFC 8291 Section 3.3 / 3.4:
  // key_info = "WebPush: info" || 0x00 || ua_public || as_public
  const keyInfo = Buffer.concat([
    Buffer.from("WebPush: info\0", "utf8"),
    uaPublicKey,
    asPublicKey,
  ]);
  const ikm = Buffer.from(
    crypto.hkdfSync("sha256", ecdhSecret, authSecret, keyInfo, 32)
  );

  // RFC 8291 Section 3.4 & RFC 8188 Section 2.2:
  const cekInfo = Buffer.from("Content-Encoding: aes128gcm\0", "utf8");
  const nonceInfo = Buffer.from("Content-Encoding: nonce\0", "utf8");
  const cek = Buffer.from(crypto.hkdfSync("sha256", ikm, salt, cekInfo, 16));
  const nonce = Buffer.from(
    crypto.hkdfSync("sha256", ikm, salt, nonceInfo, 12)
  );

  const cipher = crypto.createCipheriv("aes-128-gcm", cek, nonce);
  const encrypted = Buffer.concat([
    cipher.update(paddedPlaintext),
    cipher.final(),
  ]);
  const authTag = cipher.getAuthTag();

  // RFC 8188 Section 2.1 ヘッダ: salt(16) || rs(4, BE) || idlen(1) || keyid(65)
  const rsBuf = Buffer.alloc(4);
  rsBuf.writeUInt32BE(recordSize, 0);
  const idLenBuf = Buffer.from([asPublicKey.length]);

  const body = Buffer.concat([
    salt,
    rsBuf,
    idLenBuf,
    asPublicKey,
    encrypted,
    authTag,
  ]);

  if (body.length > MAX_ENCRYPTED_PAYLOAD_BYTES) {
    throw new Error(
      `暗号化後ペイロードが上限（${MAX_ENCRYPTED_PAYLOAD_BYTES} bytes）を超えています`
    );
  }
  return body;
}

/**
 * 生 P-256 鍵（base64url）から Node.js KeyObject（JWK 経由）を構築する。
 */
function createVapidPrivateKeyObject(publicKeyBase64Url, privateKeyBase64Url) {
  const pubBytes = base64UrlDecode(publicKeyBase64Url);
  if (pubBytes.length !== 65 || pubBytes[0] !== 0x04) {
    throw new Error("VAPID publicKey は 65 バイトの非圧縮 P-256 公開鍵である必要があります");
  }
  const privBytes = base64UrlDecode(privateKeyBase64Url);
  if (privBytes.length !== 32) {
    throw new Error("VAPID privateKey は 32 バイトである必要があります");
  }

  const jwk = {
    kty: "EC",
    crv: "P-256",
    x: base64UrlEncode(pubBytes.subarray(1, 33)),
    y: base64UrlEncode(pubBytes.subarray(33, 65)),
    d: base64UrlEncode(privBytes),
  };
  return crypto.createPrivateKey({ key: jwk, format: "jwk" });
}

/**
 * VAPID subject（mailto: または https://）の妥当性を検証する。
 */
function isValidVapidSubject(subject) {
  if (
    typeof subject !== "string" ||
    !subject.trim() ||
    CONTROL_CHAR_RE.test(subject) ||
    WHITESPACE_RE.test(subject)
  ) {
    return false;
  }
  if (subject.startsWith("mailto:")) {
    const addr = subject.slice("mailto:".length);
    return addr.length >= 3 && addr.includes("@") && !addr.startsWith("@") && !addr.endsWith("@");
  }
  if (subject.startsWith("https://")) {
    try {
      const parsed = new URL(subject);
      return parsed.protocol === "https:" && Boolean(parsed.hostname);
    } catch {
      return false;
    }
  }
  return false;
}

/**
 * VAPID 設定オブジェクト（鍵形式・鍵ペア一致・subject 形式）を検証し、正規化済みオブジェクトを返す。
 * 失敗時は鍵値を含めない固定メッセージ＋code="InvalidVapidConfig" の例外を投げる。
 */
function validateVapidConfig(parsed) {
  try {
    if (
      !parsed ||
      typeof parsed !== "object" ||
      typeof parsed.publicKey !== "string" ||
      typeof parsed.privateKey !== "string" ||
      typeof parsed.subject !== "string"
    ) {
      throw new Error("missing");
    }

    if (!isValidVapidSubject(parsed.subject)) {
      throw new Error("subject");
    }

    const pubBytes = base64UrlDecode(parsed.publicKey);
    if (pubBytes.length !== 65 || pubBytes[0] !== 0x04) {
      throw new Error("publicKey");
    }
    const privBytes = base64UrlDecode(parsed.privateKey);
    if (privBytes.length !== 32) {
      throw new Error("privateKey");
    }

    // 秘密鍵から導出した公開鍵と publicKey が一致することを検証する
    const ecdh = crypto.createECDH("prime256v1");
    ecdh.setPrivateKey(privBytes);
    const derivedPub = ecdh.getPublicKey();
    if (
      derivedPub.length !== pubBytes.length ||
      !crypto.timingSafeEqual(derivedPub, pubBytes)
    ) {
      throw new Error("keypair_mismatch");
    }

    // JWK KeyObject 構築可否も事前検証する
    createVapidPrivateKeyObject(parsed.publicKey, parsed.privateKey);

    return {
      publicKey: base64UrlEncode(pubBytes),
      privateKey: base64UrlEncode(privBytes),
      subject: parsed.subject,
    };
  } catch {
    const invalid = new Error("VAPID 鍵設定の形式が不正です");
    invalid.code = "InvalidVapidConfig";
    throw invalid;
  }
}

/**
 * RFC 8292 に準拠した VAPID JWT（ES256 / IEEE P1363 署名）を生成する。
 */
export function createVapidJwt({
  audience,
  subject,
  publicKey,
  privateKey,
  nowEpoch = Math.floor(Date.now() / 1000),
  expirationSeconds = DEFAULT_VAPID_EXPIRATION_SECONDS,
}) {
  if (typeof audience !== "string" || !audience.startsWith("https://")) {
    throw new Error("VAPID audience は https オリジンである必要があります");
  }
  if (!isValidVapidSubject(subject)) {
    throw new Error("VAPID subject は mailto: または https:// である必要があります");
  }

  const header = base64UrlEncode(
    Buffer.from(JSON.stringify({ typ: "JWT", alg: "ES256" }), "utf8")
  );
  const claims = base64UrlEncode(
    Buffer.from(
      JSON.stringify({
        aud: audience,
        exp: nowEpoch + expirationSeconds,
        sub: subject,
      }),
      "utf8"
    )
  );

  const signingInput = `${header}.${claims}`;
  const keyObject = createVapidPrivateKeyObject(publicKey, privateKey);
  const signature = crypto.sign("sha256", Buffer.from(signingInput, "utf8"), {
    key: keyObject,
    dsaEncoding: "ieee-p1363",
  });
  return `${signingInput}.${base64UrlEncode(signature)}`;
}

/**
 * RFC 8030 Section 5.4 に準拠した Topic ヘッダ値を生成する（最大 32 文字 base64url）。
 */
export function buildTopicHeader(tag) {
  if (typeof tag !== "string") {
    return null;
  }
  const trimmed = tag.trim();
  if (!trimmed) {
    return null;
  }
  if (TOPIC_RE.test(trimmed)) {
    return trimmed;
  }
  const digest = crypto.createHash("sha256").update(trimmed, "utf8").digest();
  return base64UrlEncode(digest).slice(0, 32);
}

/**
 * 1 件の購読に対する Web Push HTTP リクエスト（headers と暗号化 body）を組み立てる。
 */
export function buildPushRequest({
  subscription,
  payload,
  vapid,
  ttl = DEFAULT_TTL_SECONDS,
  urgency = DEFAULT_URGENCY,
  nowEpoch = Math.floor(Date.now() / 1000),
}) {
  const parsedUrl = validatePushEndpoint(subscription?.endpoint);

  const keys = subscription.keys || {};
  const payloadJson =
    typeof payload === "string" ? payload : JSON.stringify(payload);
  const encryptedBody = encryptPayload(payloadJson, keys.p256dh, keys.auth);

  const publicKeyNorm = base64UrlEncode(base64UrlDecode(vapid.publicKey));
  const jwt = createVapidJwt({
    audience: parsedUrl.origin,
    subject: vapid.subject,
    publicKey: publicKeyNorm,
    privateKey: vapid.privateKey,
    nowEpoch,
  });

  const resolvedTtl =
    Number.isInteger(ttl) && ttl >= 0 ? ttl : DEFAULT_TTL_SECONDS;
  const resolvedUrgency = VALID_URGENCIES.has(urgency)
    ? urgency
    : DEFAULT_URGENCY;

  const headers = {
    "Content-Type": "application/octet-stream",
    "Content-Encoding": "aes128gcm",
    "Content-Length": String(encryptedBody.length),
    TTL: String(resolvedTtl),
    Urgency: resolvedUrgency,
    Authorization: `vapid t=${jwt}, k=${publicKeyNorm}`,
  };

  const topic =
    payload && typeof payload === "object"
      ? buildTopicHeader(payload.tag)
      : null;
  if (topic) {
    headers.Topic = topic;
  }

  return {
    url: parsedUrl.href,
    headers,
    body: encryptedBody,
  };
}

/**
 * AWS SigV4 署名付き HTTPS リクエストで SSM GetParameter を呼び出す（フォールバック用・依存ゼロ）。
 */
async function fetchSsmParameterViaSigV4(paramName, fetchFn = fetch) {
  const region = process.env.AWS_REGION || process.env.AWS_DEFAULT_REGION;
  const accessKeyId = process.env.AWS_ACCESS_KEY_ID;
  const secretAccessKey = process.env.AWS_SECRET_ACCESS_KEY;
  const sessionToken = process.env.AWS_SESSION_TOKEN;

  if (!region || !accessKeyId || !secretAccessKey) {
    throw new Error("AWS 認証情報またはリージョンが設定されていません");
  }

  const host = `ssm.${region}.amazonaws.com`;
  const endpoint = `https://${host}/`;
  const body = JSON.stringify({ Name: paramName, WithDecryption: true });

  const now = new Date();
  const amzDate = now.toISOString().replace(/[:-]|\.\d{3}/g, "");
  const dateStamp = amzDate.slice(0, 8);
  const service = "ssm";
  const payloadHash = crypto
    .createHash("sha256")
    .update(body, "utf8")
    .digest("hex");

  const canonicalHeadersMap = {
    "content-type": "application/x-amz-json-1.1",
    host,
    "x-amz-date": amzDate,
    "x-amz-target": "AmazonSSM.GetParameter",
  };
  if (sessionToken) {
    canonicalHeadersMap["x-amz-security-token"] = sessionToken;
  }

  const sortedKeys = Object.keys(canonicalHeadersMap).sort();
  const canonicalHeaders = sortedKeys
    .map((k) => `${k}:${canonicalHeadersMap[k]}\n`)
    .join("");
  const signedHeaders = sortedKeys.join(";");
  const canonicalRequest = [
    "POST",
    "/",
    "",
    canonicalHeaders,
    signedHeaders,
    payloadHash,
  ].join("\n");

  const credentialScope = `${dateStamp}/${region}/${service}/aws4_request`;
  const stringToSign = [
    "AWS4-HMAC-SHA256",
    amzDate,
    credentialScope,
    crypto.createHash("sha256").update(canonicalRequest, "utf8").digest("hex"),
  ].join("\n");

  const hmac = (key, data) =>
    crypto.createHmac("sha256", key).update(data, "utf8").digest();
  const kDate = hmac(`AWS4${secretAccessKey}`, dateStamp);
  const kRegion = hmac(kDate, region);
  const kService = hmac(kRegion, service);
  const kSigning = hmac(kService, "aws4_request");
  const signature = crypto
    .createHmac("sha256", kSigning)
    .update(stringToSign, "utf8")
    .digest("hex");

  const headers = {
    "Content-Type": "application/x-amz-json-1.1",
    "X-Amz-Date": amzDate,
    "X-Amz-Target": "AmazonSSM.GetParameter",
    Authorization: `AWS4-HMAC-SHA256 Credential=${accessKeyId}/${credentialScope}, SignedHeaders=${signedHeaders}, Signature=${signature}`,
  };
  if (sessionToken) {
    headers["X-Amz-Security-Token"] = sessionToken;
  }

  const res = await fetchFn(endpoint, {
    method: "POST",
    headers,
    body,
    redirect: "error",
    signal: AbortSignal.timeout(5000),
  });

  if (!res.ok) {
    const errText = await res.text().catch(() => "");
    if (errText.includes("ParameterNotFound")) {
      const notFound = new Error("VAPID パラメータが見つかりません");
      notFound.code = "ParameterNotFound";
      throw notFound;
    }
    throw new Error(`SSM GetParameter 失敗 (HTTP ${res.status})`);
  }

  const data = await res.json();
  return data?.Parameter?.Value;
}

/**
 * SSM Parameter Store から VAPID 鍵 JSON（{publicKey, privateKey, subject}）を取得して TTL 付きキャッシュする。
 * AWS Lambda ランタイム同梱の @aws-sdk/client-ssm が利用可能なら優先し、未導入時は SigV4 fetch を使用する。
 */
export async function loadVapidKeysFromSsm(paramName, options = {}) {
  const resolvedName =
    paramName || process.env.VAPID_PARAM_NAME || DEFAULT_VAPID_PARAM_NAME;
  const nowEpoch = options.nowEpoch ?? Math.floor(Date.now() / 1000);
  const ttlSeconds = options.cacheTtlSeconds ?? resolveVapidCacheTtlSeconds();

  if (
    ttlSeconds > 0 &&
    cachedVapidKeys &&
    cachedVapidParamName === resolvedName &&
    nowEpoch < cachedVapidExpiresAt
  ) {
    return cachedVapidKeys;
  }

  let rawValue;
  if (typeof options.readRawParameter === "function") {
    rawValue = await options.readRawParameter(resolvedName);
  } else if (options.useSigV4Only) {
    rawValue = await fetchSsmParameterViaSigV4(
      resolvedName,
      options.fetchFn || fetch
    );
  } else {
    try {
      const ssmMod = await import("@aws-sdk/client-ssm");
      const client = new ssmMod.SSMClient({});
      const res = await client.send(
        new ssmMod.GetParameterCommand({
          Name: resolvedName,
          WithDecryption: true,
        })
      );
      rawValue = res?.Parameter?.Value;
    } catch (err) {
      if (
        err?.code === "ERR_MODULE_NOT_FOUND" ||
        err?.code === "MODULE_NOT_FOUND"
      ) {
        rawValue = await fetchSsmParameterViaSigV4(
          resolvedName,
          options.fetchFn || fetch
        );
      } else if (err?.name === "ParameterNotFound") {
        const notFound = new Error("VAPID パラメータが見つかりません");
        notFound.code = "ParameterNotFound";
        throw notFound;
      } else {
        throw err;
      }
    }
  }

  if (typeof rawValue !== "string" || !rawValue.trim()) {
    const invalid = new Error("VAPID 鍵設定の形式が不正です");
    invalid.code = "InvalidVapidConfig";
    throw invalid;
  }

  let parsed;
  try {
    parsed = JSON.parse(rawValue);
  } catch {
    const invalid = new Error("VAPID 鍵設定の形式が不正です");
    invalid.code = "InvalidVapidConfig";
    throw invalid;
  }

  const validated = validateVapidConfig(parsed);

  if (ttlSeconds > 0) {
    cachedVapidParamName = resolvedName;
    cachedVapidKeys = validated;
    cachedVapidExpiresAt = nowEpoch + ttlSeconds;
  } else {
    clearVapidCache();
  }
  return validated;
}

/**
 * 応答ボディを確実に破棄してソケットリソースリークを防ぐ。
 */
async function discardResponseBody(res) {
  try {
    if (res && res.body && typeof res.body.cancel === "function") {
      await res.body.cancel().catch(() => {});
    } else if (res && typeof res.arrayBuffer === "function") {
      await res.arrayBuffer().catch(() => {});
    }
  } catch {
    // 応答ボディ破棄失敗は無視
  }
}

/**
 * 1 件の購読へプッシュ通知を送信し、{ endpointHash, status } のみを返す。
 */
export async function sendToSubscription({
  subscription,
  payload,
  vapid,
  ttl = DEFAULT_TTL_SECONDS,
  urgency = DEFAULT_URGENCY,
  fetchFn = fetch,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
  nowEpoch = Math.floor(Date.now() / 1000),
}) {
  const endpointHash = sha256Hex(subscription?.endpoint || "");
  let req;
  try {
    req = buildPushRequest({
      subscription,
      payload,
      vapid,
      ttl,
      urgency,
      nowEpoch,
    });
  } catch {
    return { endpointHash, status: 400 };
  }

  try {
    const res = await fetchFn(req.url, {
      method: "POST",
      headers: req.headers,
      body: req.body,
      redirect: "error",
      signal: AbortSignal.timeout(timeoutMs),
    });
    await discardResponseBody(res);
    return { endpointHash, status: res.status };
  } catch (err) {
    const isTimeout =
      err?.name === "TimeoutError" || err?.name === "AbortError";
    return { endpointHash, status: isTimeout ? 504 : 0 };
  }
}

/**
 * 上限 concurrency で配列を並行処理する。
 */
async function mapWithConcurrency(items, concurrency, worker) {
  const results = new Array(items.length);
  let nextIndex = 0;

  async function runWorker() {
    while (nextIndex < items.length) {
      const idx = nextIndex;
      nextIndex += 1;
      results[idx] = await worker(items[idx], idx);
    }
  }

  const workerCount = Math.min(Math.max(concurrency, 1), items.length);
  await Promise.all(Array.from({ length: workerCount }, () => runWorker()));
  return results;
}

/**
 * Lambda エントリーポイント。
 * 入力: { subscriptions: [{endpoint, keys}], payload: {title, body, url, tag?, icon?}, ttl, urgency }
 * 出力: { results: [{ endpointHash, status }] }（endpoint / 鍵は含めない）
 */
export async function handler(event, context, deps = {}) {
  const payload = event?.payload || {};
  const payloadJson =
    typeof payload === "string" ? payload : JSON.stringify(payload);
  if (Buffer.byteLength(payloadJson, "utf8") > MAX_PLAINTEXT_BYTES) {
    return { errorCode: "PAYLOAD_TOO_LARGE", results: [] };
  }

  const subscriptions = Array.isArray(event?.subscriptions)
    ? event.subscriptions
    : [];
  if (subscriptions.length === 0) {
    return { results: [] };
  }

  const getVapidKeys = deps.getVapidKeys || loadVapidKeysFromSsm;
  const fetchFn = deps.fetchFn || fetch;
  const timeoutMs = deps.timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
  const concurrency = deps.concurrency ?? DEFAULT_CONCURRENCY;
  const nowEpoch = deps.nowEpoch ?? Math.floor(Date.now() / 1000);
  const safetyMarginMs =
    deps.remainingTimeSafetyMarginMs ?? REMAINING_TIME_SAFETY_MARGIN_MS;

  let vapid;
  try {
    vapid = await getVapidKeys();
  } catch (err) {
    if (
      err?.code === "ParameterNotFound" ||
      err?.code === "InvalidVapidConfig"
    ) {
      return { errorCode: "VAPID_NOT_CONFIGURED", results: [] };
    }
    throw err;
  }

  const ttl = event?.ttl ?? DEFAULT_TTL_SECONDS;
  const urgency = event?.urgency ?? DEFAULT_URGENCY;

  const results = await mapWithConcurrency(
    subscriptions,
    concurrency,
    (subscription) => {
      let effectiveTimeoutMs = timeoutMs;
      if (context && typeof context.getRemainingTimeInMillis === "function") {
        const remaining = context.getRemainingTimeInMillis();
        if (remaining <= safetyMarginMs) {
          return {
            endpointHash: sha256Hex(subscription?.endpoint || ""),
            status: 504,
          };
        }
        effectiveTimeoutMs = Math.min(
          timeoutMs,
          Math.max(100, remaining - safetyMarginMs)
        );
      }
      return sendToSubscription({
        subscription,
        payload,
        vapid,
        ttl,
        urgency,
        fetchFn,
        timeoutMs: effectiveTimeoutMs,
        nowEpoch,
      });
    }
  );

  return { results };
}
