import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { afterEach, describe, it } from "node:test";

const require = createRequire(import.meta.url);
const pushClient = require("./push.js");

function b64url(bytes) {
  return Buffer.from(bytes)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

const KEY_A_BYTES = new Uint8Array([0x04, ...Array(64).fill(0x11)]);
const KEY_B_BYTES = new Uint8Array([0x04, ...Array(64).fill(0x22)]);
const KEY_A_B64 = b64url(KEY_A_BYTES);
const KEY_B_B64 = b64url(KEY_B_BYTES);
const AUTH_B64 = b64url(Buffer.from("0123456789abcdef"));

function makeFakeSubscription({ endpoint, appServerKeyBytes, p256dh = KEY_A_B64 }) {
  const state = { unsubscribed: false };
  return {
    state,
    endpoint,
    options: {
      applicationServerKey: appServerKeyBytes.buffer.slice(
        appServerKeyBytes.byteOffset,
        appServerKeyBytes.byteOffset + appServerKeyBytes.byteLength
      ),
    },
    toJSON() {
      return {
        endpoint,
        keys: { p256dh, auth: AUTH_B64 },
      };
    },
    async unsubscribe() {
      state.unsubscribed = true;
      return true;
    },
  };
}

const originalDescriptors = {
  navigator: Object.getOwnPropertyDescriptor(globalThis, "navigator"),
  Notification: Object.getOwnPropertyDescriptor(globalThis, "Notification"),
  PushManager: Object.getOwnPropertyDescriptor(globalThis, "PushManager"),
  AgentHubAuth: Object.getOwnPropertyDescriptor(globalThis, "AgentHubAuth"),
};

function installEnv({ registration, permission = "granted", requestPermission, apiFetch }) {
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: {
      serviceWorker: {
        // ready が永遠に解決しない環境でもハングしないことを検証する
        ready: new Promise(() => {}),
        async getRegistration(scopePath) {
          return typeof registration === "function"
            ? registration(scopePath)
            : registration;
        },
      },
    },
  });
  Object.defineProperty(globalThis, "PushManager", {
    configurable: true,
    value: function PushManager() {},
  });
  Object.defineProperty(globalThis, "Notification", {
    configurable: true,
    value: {
      permission,
      async requestPermission() {
        return requestPermission ? requestPermission() : permission;
      },
    },
  });
  Object.defineProperty(globalThis, "AgentHubAuth", {
    configurable: true,
    value: { apiFetch },
  });
}

afterEach(() => {
  for (const [key, desc] of Object.entries(originalDescriptors)) {
    if (desc) {
      Object.defineProperty(globalThis, key, desc);
    } else {
      delete globalThis[key];
    }
  }
});

describe("web/shared/push.js", () => {
  it("getAppRegistration / getStatus は getRegistration が undefined でも serviceWorker.ready で永久ハングせず即返却すること", async () => {
    installEnv({
      registration: undefined,
      permission: "default",
      apiFetch: async () => {
        throw new Error("should not call apiFetch");
      },
    });

    const reg = await pushClient.getAppRegistration("hub");
    assert.equal(reg, null);

    const status = await pushClient.getStatus("hub");
    assert.deepEqual(status, {
      supported: true,
      permission: "default",
      subscribed: false,
    });
  });

  it("getAppRegistration: worker.state が既に activated / redundant ならタイムアウト待ちせず即 resolve すること", async () => {
    for (const terminalState of ["activated", "redundant"]) {
      let listenerAdded = false;
      const reg = {
        scope: "https://example.cloudfront.net/apps/hub/",
        active: null,
        installing: {
          state: terminalState,
          addEventListener() {
            listenerAdded = true;
          },
          removeEventListener() {},
        },
      };
      installEnv({
        registration: reg,
        permission: "granted",
        apiFetch: async () => {
          throw new Error("should not call apiFetch");
        },
      });

      const startedAt = Date.now();
      const resolved = await pushClient.getAppRegistration("hub", 5000);
      const elapsedMs = Date.now() - startedAt;

      assert.equal(resolved, reg);
      assert.equal(listenerAdded, false);
      assert.ok(elapsedMs < 1000, `expected immediate resolve, took ${elapsedMs}ms`);
    }
  });

  it("subscribe: 鍵不一致時は旧 endpoint を DELETE してから旧購読を解除・再購読し POST すること", async () => {
    const oldSub = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/old",
      appServerKeyBytes: KEY_A_BYTES,
    });
    const newSub = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/new",
      appServerKeyBytes: KEY_B_BYTES,
    });

    const calls = [];
    const reg = {
      scope: "https://example.cloudfront.net/apps/todo/",
      active: { state: "activated" },
      pushManager: {
        async getSubscription() {
          return oldSub;
        },
        async subscribe(opts) {
          calls.push({ type: "pushManager.subscribe", opts });
          return newSub;
        },
      },
    };

    installEnv({
      registration: reg,
      permission: "granted",
      apiFetch: async (path, opts) => {
        calls.push({ type: "apiFetch", path, opts });
        if (path === "/web/push/vapid-public-key") {
          return { publicKey: KEY_B_B64 };
        }
        return { ok: true };
      },
    });

    const res = await pushClient.subscribe("todo");
    assert.equal(res.subscribed, true);
    assert.equal(oldSub.state.unsubscribed, true);
    assert.equal(newSub.state.unsubscribed, false);

    assert.equal(calls[0].path, "/web/push/vapid-public-key");
    assert.equal(calls[1].path, "/web/apps/todo/push/subscriptions");
    assert.equal(calls[1].opts.method, "DELETE");
    assert.equal(calls[1].opts.body.endpoint, oldSub.endpoint);
    assert.equal(calls[2].type, "pushManager.subscribe");
    assert.equal(calls[3].path, "/web/apps/todo/push/subscriptions");
    assert.equal(calls[3].opts.method, "POST");
    assert.equal(calls[3].opts.body.endpoint, newSub.endpoint);
  });

  it("subscribe: 新規購読後の POST 失敗時はローカル購読を unsubscribe でロールバックすること", async () => {
    const newSub = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/new-fail",
      appServerKeyBytes: KEY_A_BYTES,
    });
    const reg = {
      scope: "https://example.cloudfront.net/apps/todo/",
      active: { state: "activated" },
      pushManager: {
        async getSubscription() {
          return null;
        },
        async subscribe() {
          return newSub;
        },
      },
    };

    installEnv({
      registration: reg,
      permission: "granted",
      apiFetch: async (path, opts) => {
        if (path === "/web/push/vapid-public-key") {
          return { publicKey: KEY_A_B64 };
        }
        if (opts && opts.method === "POST") {
          throw new Error("server error");
        }
        return {};
      },
    });

    await assert.rejects(() => pushClient.subscribe("todo"), /server error/);
    assert.equal(newSub.state.unsubscribed, true);
  });

  it("unsubscribe: サーバー DELETE が失敗してもローカル unsubscribe を確実に実行し警告付きで完了すること", async () => {
    const existing = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/off",
      appServerKeyBytes: KEY_A_BYTES,
    });
    const reg = {
      scope: "https://example.cloudfront.net/apps/hub/",
      active: { state: "activated" },
      pushManager: {
        async getSubscription() {
          return existing;
        },
      },
    };

    installEnv({
      registration: reg,
      permission: "granted",
      apiFetch: async () => {
        throw new Error("offline");
      },
    });

    const res = await pushClient.unsubscribe("hub");
    assert.equal(existing.state.unsubscribed, true);
    assert.equal(res.subscribed, false);
    assert.equal(res.serverSyncFailed, true);
    assert.equal(typeof res.warning, "string");
    assert.ok(res.warning.length > 0);
  });

  it("syncSubscription: VAPID 公開鍵を比較し、不一致なら旧購読 DELETE → 再購読 → POST（POST 失敗時はロールバック）", async () => {
    const oldSub = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/sync-old",
      appServerKeyBytes: KEY_A_BYTES,
    });
    const rotatedSub = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/sync-new",
      appServerKeyBytes: KEY_B_BYTES,
    });

    const apiCalls = [];
    const reg = {
      scope: "https://example.cloudfront.net/apps/notes/",
      active: { state: "activated" },
      pushManager: {
        async getSubscription() {
          return oldSub;
        },
        async subscribe() {
          return rotatedSub;
        },
      },
    };

    installEnv({
      registration: reg,
      permission: "granted",
      apiFetch: async (path, opts) => {
        apiCalls.push({ path, method: opts?.method || "GET", body: opts?.body });
        if (path === "/web/push/vapid-public-key") {
          return { publicKey: KEY_B_B64 };
        }
        return { ok: true };
      },
    });

    const res = await pushClient.syncSubscription("notes");
    assert.deepEqual(res, { synced: true, subscribed: true });
    assert.equal(oldSub.state.unsubscribed, true);
    assert.equal(rotatedSub.state.unsubscribed, false);
    assert.deepEqual(
      apiCalls.map((c) => `${c.method} ${c.path}`),
      [
        "GET /web/push/vapid-public-key",
        "DELETE /web/apps/notes/push/subscriptions",
        "POST /web/apps/notes/push/subscriptions",
      ]
    );
    assert.equal(apiCalls[1].body.endpoint, oldSub.endpoint);
    assert.equal(apiCalls[2].body.endpoint, rotatedSub.endpoint);

    // 再購読後 POST 失敗時のロールバック検証
    const oldSub2 = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/sync-old-2",
      appServerKeyBytes: KEY_A_BYTES,
    });
    const rotatedSub2 = makeFakeSubscription({
      endpoint: "https://fcm.googleapis.com/fcm/send/sync-new-2",
      appServerKeyBytes: KEY_B_BYTES,
    });
    installEnv({
      registration: {
        scope: "https://example.cloudfront.net/apps/notes/",
        active: { state: "activated" },
        pushManager: {
          async getSubscription() {
            return oldSub2;
          },
          async subscribe() {
            return rotatedSub2;
          },
        },
      },
      permission: "granted",
      apiFetch: async (path, opts) => {
        if (path === "/web/push/vapid-public-key") {
          return { publicKey: KEY_B_B64 };
        }
        if (opts && opts.method === "POST") {
          throw new Error("post failed");
        }
        return {};
      },
    });
    await assert.rejects(() => pushClient.syncSubscription("notes"), /post failed/);
    assert.equal(rotatedSub2.state.unsubscribed, true);
  });
});
