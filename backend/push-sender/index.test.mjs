import assert from "node:assert/strict";
import crypto from "node:crypto";
import { describe, it } from "node:test";

import {
  MAX_PLAINTEXT_BYTES,
  base64UrlDecode,
  base64UrlEncode,
  buildPushRequest,
  buildTopicHeader,
  clearVapidCache,
  createVapidJwt,
  encryptPayload,
  handler,
  loadVapidKeysFromSsm,
  sendToSubscription,
  sha256Hex,
  validatePushEndpoint,
} from "./index.mjs";

/**
 * テスト側で独立に RFC 8291 (aes128gcm) 暗号文を復号して往復一致を検証するヘルパー。
 */
function decryptAes128Gcm(encryptedBody, uaEcdh, authSecretBuf) {
  assert.ok(encryptedBody.length > 86, "暗号化ボディ長がヘッダ長を超えていること");

  const salt = encryptedBody.subarray(0, 16);
  const rs = encryptedBody.readUInt32BE(16);
  const idLen = encryptedBody[20];
  assert.equal(idLen, 65);
  assert.ok(rs >= 18);

  const asPublicKey = encryptedBody.subarray(21, 21 + idLen);
  const record = encryptedBody.subarray(21 + idLen);
  const ciphertext = record.subarray(0, record.length - 16);
  const authTag = record.subarray(record.length - 16);

  const uaPublicKey = uaEcdh.getPublicKey();
  const ecdhSecret = uaEcdh.computeSecret(asPublicKey);

  const keyInfo = Buffer.concat([
    Buffer.from("WebPush: info\0", "utf8"),
    uaPublicKey,
    asPublicKey,
  ]);
  const ikm = Buffer.from(
    crypto.hkdfSync("sha256", ecdhSecret, authSecretBuf, keyInfo, 32)
  );

  const cek = Buffer.from(
    crypto.hkdfSync(
      "sha256",
      ikm,
      salt,
      Buffer.from("Content-Encoding: aes128gcm\0", "utf8"),
      16
    )
  );
  const nonce = Buffer.from(
    crypto.hkdfSync(
      "sha256",
      ikm,
      salt,
      Buffer.from("Content-Encoding: nonce\0", "utf8"),
      12
    )
  );

  const decipher = crypto.createDecipheriv("aes-128-gcm", cek, nonce);
  decipher.setAuthTag(authTag);
  const padded = Buffer.concat([decipher.update(ciphertext), decipher.final()]);

  // 末尾のゼロパディングを取り除き、デリミタ 0x02 を検証する
  let end = padded.length - 1;
  while (end >= 0 && padded[end] === 0x00) {
    end -= 1;
  }
  assert.equal(padded[end], 0x02, "RFC 8188 最終レコードデリミタ 0x02 であること");
  return padded.subarray(0, end);
}

function generateTestVapidKeyPair() {
  const ecdh = crypto.createECDH("prime256v1");
  ecdh.generateKeys();
  return {
    publicKey: base64UrlEncode(ecdh.getPublicKey()),
    privateKey: base64UrlEncode(ecdh.getPrivateKey()),
    subject: "mailto:test@example.com",
  };
}

function generateTestSubscription(endpoint = "https://fcm.googleapis.com/fcm/send/sub-1") {
  const ua = crypto.createECDH("prime256v1");
  ua.generateKeys();
  const auth = crypto.randomBytes(16);
  return {
    endpoint,
    keys: {
      p256dh: base64UrlEncode(ua.getPublicKey()),
      auth: base64UrlEncode(auth),
    },
  };
}

describe("base64url 変換", () => {
  it("任意バイト列の往復変換が一致しパディングや + / を含まないこと", () => {
    const raw = Buffer.from([0x00, 0xfb, 0xff, 0x3e, 0x3f, 0x80, 0x01, 0xfe]);
    const encoded = base64UrlEncode(raw);
    assert.doesNotMatch(encoded, /[+/=]/);
    assert.deepEqual(base64UrlDecode(encoded), raw);
  });

  it("不正文字列は例外となること", () => {
    assert.throws(() => base64UrlDecode(""));
    assert.throws(() => base64UrlDecode("abc+def/"));
  });
});

describe("RFC 8291 aes128gcm 暗号化", () => {
  it("暗号化した JSON ペイロード（日本語含む）を復号して往復一致すること", () => {
    const uaEcdh = crypto.createECDH("prime256v1");
    uaEcdh.generateKeys();
    const authSecret = crypto.randomBytes(16);

    const payload = JSON.stringify({
      title: "新着通知テスト",
      body: "日本語と emoji 🔔 を含むメッセージ本文です。",
      url: "/apps/hub/",
      tag: "sync-1",
    });

    const encrypted = encryptPayload(
      payload,
      base64UrlEncode(uaEcdh.getPublicKey()),
      base64UrlEncode(authSecret)
    );

    const decrypted = decryptAes128Gcm(encrypted, uaEcdh, authSecret);
    assert.equal(decrypted.toString("utf8"), payload);
  });

  it("RFC 8291 Appendix A の公式テストベクタ（uaPrivate と公式期待暗号文）に厳密一致すること", () => {
    // RFC 8291 Appendix A: Official Test Vector
    const uaPrivate = base64UrlDecode(
      "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
    );
    const uaEcdh = crypto.createECDH("prime256v1");
    uaEcdh.setPrivateKey(uaPrivate);
    assert.equal(
      base64UrlEncode(uaEcdh.getPublicKey()),
      "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
    );

    const asPrivate = base64UrlDecode(
      "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
    );
    const authSecret = base64UrlDecode("BTBZMqHH6r4Tts7J_aSIgg");
    const salt = base64UrlDecode("DGv6ra1nlYgDCS1FRnbzlw");
    const plaintext = "When I grow up, I want to be a watermelon";

    const expectedCiphertext =
      "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN";

    const encrypted = encryptPayload(
      plaintext,
      base64UrlEncode(uaEcdh.getPublicKey()),
      base64UrlEncode(authSecret),
      {
        salt,
        serverPrivateKey: asPrivate,
        recordSize: 4096,
      }
    );

    assert.equal(base64UrlEncode(encrypted), expectedCiphertext);

    const decrypted = decryptAes128Gcm(encrypted, uaEcdh, authSecret);
    assert.equal(decrypted.toString("utf8"), plaintext);
  });

  it("recordSize の最小 18・32bit 上限・非整数・ペイロード長不足を検証すること", () => {
    const sub = generateTestSubscription();

    // 18 未満・32bit 超・非整数は拒否
    for (const invalidRs of [0, -1, 17, 0x100000000, 18.5, Number.NaN]) {
      assert.throws(
        () =>
          encryptPayload("a", sub.keys.p256dh, sub.keys.auth, {
            recordSize: invalidRs,
          }),
        /recordSize/
      );
    }

    // 最小 18（1B 平文 + 1B デリミタ + 16B タグ = 18）は成功
    const okMin = encryptPayload("a", sub.keys.p256dh, sub.keys.auth, {
      recordSize: 18,
    });
    assert.equal(okMin.readUInt32BE(16), 18);

    // 32bit 最大値 0xffffffff も受け入れられる
    const okMax = encryptPayload("a", sub.keys.p256dh, sub.keys.auth, {
      recordSize: 0xffffffff,
    });
    assert.equal(okMax.readUInt32BE(16), 0xffffffff);

    // ペイロード長 > recordSize - 17 は拒否
    assert.throws(
      () =>
        encryptPayload("ab", sub.keys.p256dh, sub.keys.auth, {
          recordSize: 18,
        }),
      /レコードサイズ上限/
    );
  });
});

describe("RFC 8292 VAPID JWT（ES256）", () => {
  it("JWT の header / claims と ES256 署名が公開鍵で検証成功すること", () => {
    const vapid = generateTestVapidKeyPair();
    const nowEpoch = 1700000000;
    const jwt = createVapidJwt({
      audience: "https://fcm.googleapis.com",
      subject: vapid.subject,
      publicKey: vapid.publicKey,
      privateKey: vapid.privateKey,
      nowEpoch,
      expirationSeconds: 3600,
    });

    const parts = jwt.split(".");
    assert.equal(parts.length, 3);

    const header = JSON.parse(base64UrlDecode(parts[0]).toString("utf8"));
    const claims = JSON.parse(base64UrlDecode(parts[1]).toString("utf8"));
    const signature = base64UrlDecode(parts[2]);

    assert.deepEqual(header, { typ: "JWT", alg: "ES256" });
    assert.deepEqual(claims, {
      aud: "https://fcm.googleapis.com",
      exp: nowEpoch + 3600,
      sub: "mailto:test@example.com",
    });
    assert.equal(signature.length, 64);

    const pubBytes = base64UrlDecode(vapid.publicKey);
    const publicKeyObj = crypto.createPublicKey({
      key: {
        kty: "EC",
        crv: "P-256",
        x: base64UrlEncode(pubBytes.subarray(1, 33)),
        y: base64UrlEncode(pubBytes.subarray(33, 65)),
      },
      format: "jwk",
    });

    const verified = crypto.verify(
      "sha256",
      Buffer.from(`${parts[0]}.${parts[1]}`, "utf8"),
      { key: publicKeyObj, dsaEncoding: "ieee-p1363" },
      signature
    );
    assert.equal(verified, true);
  });
});

describe("SSRF 防御（validatePushEndpoint / buildPushRequest / sendToSubscription）", () => {
  it("許可ホストのみ通過し、不正ホスト・非標準ポート・認証情報・制御文字・#fragment・空パスを拒否すること", () => {
    const allowed = [
      "https://fcm.googleapis.com/fcm/send/tok1",
      "https://fcm.googleapis.com:443/fcm/send/tok1",
      "https://web.push.apple.com/tok2",
      "https://sjc1.push.apple.com/tok3",
      "https://updates.push.services.mozilla.com/wpush/v2/tok4",
      "https://wns2-bn3p.notify.windows.com/w/?token=abc",
    ];
    for (const ep of allowed) {
      assert.ok(validatePushEndpoint(ep) instanceof URL, `should allow ${ep}`);
    }

    const rejected = [
      "http://fcm.googleapis.com/fcm/send/tok",
      "https://169.254.169.254/latest/meta-data/",
      "https://evil.example/push",
      "https://fcm.googleapis.com.evil.example/fcm/send/tok",
      "https://sub.fcm.googleapis.com/fcm/send/tok",
      "https://push.apple.com/tok",
      "https://notify.windows.com/tok",
      "https://fcm.googleapis.com:8443/fcm/send/tok",
      "https://user:pass@fcm.googleapis.com/fcm/send/tok",
      "https://fcm.googleapis.com/",
      "https://fcm.googleapis.com/fcm/send/tok#frag",
      "https://fcm.googleapis.com/fcm/send/tok\r\nX-Test: 1",
      "https://fcm.googleapis.com/fcm/send/tok\x7f",
    ];
    const vapid = generateTestVapidKeyPair();
    for (const ep of rejected) {
      assert.throws(() => validatePushEndpoint(ep), `should reject ${ep}`);
      const sub = generateTestSubscription(ep);
      assert.throws(
        () =>
          buildPushRequest({
            subscription: sub,
            payload: { title: "t", body: "b" },
            vapid,
          }),
        `buildPushRequest should reject ${ep}`
      );
    }
  });

  it("fetch へ redirect:'error' を渡し、応答 body を破棄し、リダイレクトエラー時は status:0 となること", async () => {
    const vapid = generateTestVapidKeyPair();
    const sub = generateTestSubscription();

    let cancelled = false;
    let capturedInit = null;
    const resOk = await sendToSubscription({
      subscription: sub,
      payload: { title: "t", body: "b" },
      vapid,
      fetchFn: async (_url, init) => {
        capturedInit = init;
        return {
          status: 201,
          body: {
            cancel: async () => {
              cancelled = true;
            },
          },
        };
      },
    });
    assert.equal(capturedInit.redirect, "error");
    assert.equal(cancelled, true);
    assert.equal(resOk.status, 201);

    // リダイレクト拒否（fetch が redirect:'error' で TypeError を投げるケース）
    const resRedirect = await sendToSubscription({
      subscription: sub,
      payload: { title: "t", body: "b" },
      vapid,
      fetchFn: async (_url, init) => {
        assert.equal(init.redirect, "error");
        throw new TypeError("unexpected redirect");
      },
    });
    assert.equal(resRedirect.status, 0);
  });

  it("fetch タイムアウト（TimeoutError / AbortError）時は status:504 を返すこと", async () => {
    const vapid = generateTestVapidKeyPair();
    const sub = generateTestSubscription();

    const resTimeout = await sendToSubscription({
      subscription: sub,
      payload: { title: "t", body: "b" },
      vapid,
      fetchFn: async () => {
        const err = new Error("timed out");
        err.name = "TimeoutError";
        throw err;
      },
    });
    assert.equal(resTimeout.status, 504);

    const resAbort = await sendToSubscription({
      subscription: sub,
      payload: { title: "t", body: "b" },
      vapid,
      fetchFn: async () => {
        const err = new Error("aborted");
        err.name = "AbortError";
        throw err;
      },
    });
    assert.equal(resAbort.status, 504);
  });
});

describe("SSM 読込・キャッシュ TTL・VAPID 形式検証（loadVapidKeysFromSsm）", () => {
  it("SigV4 経由で正常取得・TTL キャッシュヒット・TTL 失効後の再取得ができること", async () => {
    clearVapidCache();
    const prevEnv = {
      AWS_REGION: process.env.AWS_REGION,
      AWS_ACCESS_KEY_ID: process.env.AWS_ACCESS_KEY_ID,
      AWS_SECRET_ACCESS_KEY: process.env.AWS_SECRET_ACCESS_KEY,
      AWS_SESSION_TOKEN: process.env.AWS_SESSION_TOKEN,
    };
    process.env.AWS_REGION = "ap-northeast-1";
    process.env.AWS_ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE";
    process.env.AWS_SECRET_ACCESS_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY";
    delete process.env.AWS_SESSION_TOKEN;

    try {
      const vapid1 = generateTestVapidKeyPair();
      const vapid2 = generateTestVapidKeyPair();
      let callCount = 0;
      const fakeFetch = async (url, init) => {
        callCount += 1;
        assert.equal(url, "https://ssm.ap-northeast-1.amazonaws.com/");
        assert.equal(init.redirect, "error");
        assert.equal(init.headers["X-Amz-Target"], "AmazonSSM.GetParameter");
        const val = callCount === 1 ? vapid1 : vapid2;
        return {
          ok: true,
          status: 200,
          json: async () => ({ Parameter: { Value: JSON.stringify(val) } }),
        };
      };

      const first = await loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
        useSigV4Only: true,
        fetchFn: fakeFetch,
        nowEpoch: 1000,
        cacheTtlSeconds: 300,
      });
      assert.equal(first.publicKey, vapid1.publicKey);
      assert.equal(callCount, 1);

      // TTL 内はキャッシュヒット（fetch 呼ばれない）
      const second = await loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
        useSigV4Only: true,
        fetchFn: fakeFetch,
        nowEpoch: 1299,
        cacheTtlSeconds: 300,
      });
      assert.equal(second.publicKey, vapid1.publicKey);
      assert.equal(callCount, 1);

      // TTL 超過後は再取得される
      const third = await loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
        useSigV4Only: true,
        fetchFn: fakeFetch,
        nowEpoch: 1300,
        cacheTtlSeconds: 300,
      });
      assert.equal(third.publicKey, vapid2.publicKey);
      assert.equal(callCount, 2);
    } finally {
      for (const [k, v] of Object.entries(prevEnv)) {
        if (v === undefined) delete process.env[k];
        else process.env[k] = v;
      }
      clearVapidCache();
    }
  });

  it("ParameterNotFound / 鍵ペア不一致 / 不正 subject / JSON 破損は鍵値を含めない固定エラーに分類されること", async () => {
    clearVapidCache();
    const pairA = generateTestVapidKeyPair();
    const pairB = generateTestVapidKeyPair();

    // 鍵ペア不一致
    await assert.rejects(
      () =>
        loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
          readRawParameter: async () =>
            JSON.stringify({
              publicKey: pairA.publicKey,
              privateKey: pairB.privateKey,
              subject: "mailto:test@example.com",
            }),
        }),
      (err) => {
        assert.equal(err.code, "InvalidVapidConfig");
        assert.equal(err.message, "VAPID 鍵設定の形式が不正です");
        assert.equal(err.message.includes(pairA.publicKey), false);
        assert.equal(err.message.includes(pairB.privateKey), false);
        return true;
      }
    );

    // 不正 subject
    await assert.rejects(
      () =>
        loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
          readRawParameter: async () =>
            JSON.stringify({
              publicKey: pairA.publicKey,
              privateKey: pairA.privateKey,
              subject: "http://insecure.example.com",
            }),
        }),
      (err) => err.code === "InvalidVapidConfig"
    );

    // JSON 破損
    await assert.rejects(
      () =>
        loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
          readRawParameter: async () => "{broken",
        }),
      (err) => err.code === "InvalidVapidConfig"
    );

    // handler 経由で InvalidVapidConfig が VAPID_NOT_CONFIGURED に変換されること
    const res = await handler(
      {
        subscriptions: [generateTestSubscription()],
        payload: { title: "a", body: "b" },
      },
      null,
      {
        getVapidKeys: () =>
          loadVapidKeysFromSsm("/agent-hub/vapid-keys", {
            readRawParameter: async () =>
              JSON.stringify({
                publicKey: pairA.publicKey,
                privateKey: pairB.privateKey,
                subject: "mailto:test@example.com",
              }),
          }),
      }
    );
    assert.deepEqual(res, { errorCode: "VAPID_NOT_CONFIGURED", results: [] });
  });
});

describe("buildPushRequest / handler", () => {
  it("適切な Web Push ヘッダを組み立て、handler が endpoint 非露出で並行送信すること", async () => {
    clearVapidCache();
    const vapid = generateTestVapidKeyPair();
    const sub1 = generateTestSubscription("https://fcm.googleapis.com/fcm/send/sub-1");
    const sub2 = generateTestSubscription(
      "https://updates.push.services.mozilla.com/wpush/v2/sub-2"
    );

    assert.equal(buildTopicHeader("sync-tag_1"), "sync-tag_1");
    const jpTopic = buildTopicHeader("日本語タグ");
    assert.match(jpTopic, /^[A-Za-z0-9_-]{32}$/);

    const req = buildPushRequest({
      subscription: sub1,
      payload: {
        title: "完了",
        body: "処理が終わりました",
        url: "/apps/hub/",
        tag: "job-1",
      },
      vapid,
      ttl: 1200,
      urgency: "high",
      nowEpoch: 1700000000,
    });
    assert.equal(req.headers["Content-Encoding"], "aes128gcm");
    assert.equal(req.headers.TTL, "1200");
    assert.equal(req.headers.Urgency, "high");
    assert.equal(req.headers.Topic, "job-1");
    assert.match(
      req.headers.Authorization,
      new RegExp(`^vapid t=[^,]+, k=${vapid.publicKey}$`)
    );

    const seenUrls = [];
    const fakeFetch = async (url, init) => {
      seenUrls.push({ url, headers: init.headers, body: init.body });
      if (url === sub1.endpoint) {
        return { status: 201 };
      }
      return { status: 410 };
    };

    const res = await handler(
      {
        subscriptions: [sub1, sub2],
        payload: {
          title: "テスト",
          body: "本文",
          url: "/apps/hub/",
        },
        ttl: 3600,
        urgency: "normal",
      },
      null,
      {
        getVapidKeys: async () => vapid,
        fetchFn: fakeFetch,
      }
    );

    assert.equal(seenUrls.length, 2);
    assert.deepEqual(res, {
      results: [
        { endpointHash: sha256Hex(sub1.endpoint), status: 201 },
        { endpointHash: sha256Hex(sub2.endpoint), status: 410 },
      ],
    });
    const serialized = JSON.stringify(res);
    assert.equal(serialized.includes(sub1.endpoint), false);
    assert.equal(serialized.includes(sub2.endpoint), false);
    assert.equal(serialized.includes(vapid.privateKey), false);
  });

  it("ペイロードが MAX_PLAINTEXT_BYTES (3993B) を超える場合は即座に PAYLOAD_TOO_LARGE を返すこと", async () => {
    const vapid = generateTestVapidKeyPair();
    const sub = generateTestSubscription();
    let vapidCalled = false;
    let fetchCalled = false;

    const exactOk = "a".repeat(MAX_PLAINTEXT_BYTES);
    const resOk = await handler(
      {
        subscriptions: [sub],
        payload: exactOk,
      },
      null,
      {
        getVapidKeys: async () => vapid,
        fetchFn: async () => ({ status: 201 }),
      }
    );
    assert.equal(resOk.results[0].status, 201);

    const tooLarge = "a".repeat(MAX_PLAINTEXT_BYTES + 1);
    const resTooLarge = await handler(
      {
        subscriptions: [sub],
        payload: tooLarge,
      },
      null,
      {
        getVapidKeys: async () => {
          vapidCalled = true;
          return vapid;
        },
        fetchFn: async () => {
          fetchCalled = true;
          return { status: 201 };
        },
      }
    );
    assert.deepEqual(resTooLarge, {
      errorCode: "PAYLOAD_TOO_LARGE",
      results: [],
    });
    assert.equal(vapidCalled, false);
    assert.equal(fetchCalled, false);
  });

  it("Lambda 残時間が安全マージン以下の場合は fetch をスキップし status:504 で切り上げること", async () => {
    const vapid = generateTestVapidKeyPair();
    const sub = generateTestSubscription();
    let fetchCalled = false;

    const res = await handler(
      {
        subscriptions: [sub],
        payload: { title: "t", body: "b" },
      },
      { getRemainingTimeInMillis: () => 1000 },
      {
        getVapidKeys: async () => vapid,
        fetchFn: async () => {
          fetchCalled = true;
          return { status: 201 };
        },
        remainingTimeSafetyMarginMs: 2500,
      }
    );
    assert.equal(fetchCalled, false);
    assert.deepEqual(res, {
      results: [{ endpointHash: sha256Hex(sub.endpoint), status: 504 }],
    });
  });

  it("VAPID 未設定時は VAPID_NOT_CONFIGURED を返すこと", async () => {
    const res = await handler(
      {
        subscriptions: [generateTestSubscription()],
        payload: { title: "a", body: "b" },
      },
      null,
      {
        getVapidKeys: async () => {
          const err = new Error("missing");
          err.code = "ParameterNotFound";
          throw err;
        },
      }
    );
    assert.deepEqual(res, { errorCode: "VAPID_NOT_CONFIGURED", results: [] });
  });
});
