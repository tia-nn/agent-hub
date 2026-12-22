/* 全独立 PWA 共通の Web Push（VAPID）購読管理クライアント */
(function (globalScope) {
  "use strict";

  const SLUG_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
  const WORKER_ACTIVATE_TIMEOUT_MS = 5000;

  function validateAppSlug(appSlug) {
    if (typeof appSlug !== "string" || !SLUG_RE.test(appSlug)) {
      throw new Error("不正な appSlug です");
    }
    return appSlug;
  }

  function isSupported() {
    const nav = globalScope.navigator;
    return (
      typeof nav !== "undefined" &&
      nav !== null &&
      "serviceWorker" in nav &&
      Boolean(nav.serviceWorker) &&
      typeof globalScope.PushManager !== "undefined" &&
      typeof globalScope.Notification !== "undefined"
    );
  }

  function urlBase64ToUint8Array(base64String) {
    if (typeof base64String !== "string" || !base64String) {
      throw new Error("VAPID 公開鍵が空です");
    }
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding)
      .replace(/-/g, "+")
      .replace(/_/g, "/");
    const decodeBase64 =
      typeof globalScope.atob === "function" ? globalScope.atob : atob;
    const rawData = decodeBase64(base64);
    const output = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; i += 1) {
      output[i] = rawData.charCodeAt(i);
    }
    return output;
  }

  function uint8ArraysEqual(a, b) {
    if (!a || !b || a.length !== b.length) {
      return false;
    }
    for (let i = 0; i < a.length; i += 1) {
      if (a[i] !== b[i]) {
        return false;
      }
    }
    return true;
  }

  function getAuthClient() {
    const auth = globalScope.AgentHubAuth;
    if (!auth || typeof auth.apiFetch !== "function") {
      throw new Error("AgentHubAuth が読み込まれていません");
    }
    return auth;
  }

  function waitForActiveWorker(registration, timeoutMs) {
    if (registration.active) {
      return Promise.resolve(registration);
    }
    const worker = registration.installing || registration.waiting;
    if (
      !worker ||
      worker.state === "activated" ||
      worker.state === "redundant" ||
      typeof worker.addEventListener !== "function"
    ) {
      return Promise.resolve(registration);
    }
    const resolvedTimeout =
      typeof timeoutMs === "number" && timeoutMs > 0
        ? timeoutMs
        : WORKER_ACTIVATE_TIMEOUT_MS;
    return new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) {
          return;
        }
        settled = true;
        clearTimeout(timerId);
        if (typeof worker.removeEventListener === "function") {
          worker.removeEventListener("statechange", onStateChange);
        }
        resolve(registration);
      };
      const onStateChange = () => {
        if (worker.state === "activated" || worker.state === "redundant") {
          finish();
        }
      };
      const timerId = setTimeout(finish, resolvedTimeout);
      worker.addEventListener("statechange", onStateChange);
    });
  }

  /**
   * 対象アプリスコープの ServiceWorkerRegistration を取得する。
   * getRegistration が未登録（undefined）の場合は serviceWorker.ready での永久ハングを避け即 null を返す。
   */
  async function getAppRegistration(appSlug, timeoutMs) {
    const slug = validateAppSlug(appSlug);
    const scopePath = "/apps/" + slug + "/";
    const sw = globalScope.navigator && globalScope.navigator.serviceWorker;
    if (!sw || typeof sw.getRegistration !== "function") {
      return null;
    }
    const reg = await sw.getRegistration(scopePath);
    if (!reg) {
      return null;
    }
    try {
      const regScopePath = new URL(reg.scope).pathname;
      if (regScopePath !== scopePath) {
        return null;
      }
    } catch (_) {
      return null;
    }
    return waitForActiveWorker(reg, timeoutMs);
  }

  function extractSubscriptionPayload(subscription) {
    if (!subscription || typeof subscription.toJSON !== "function") {
      return null;
    }
    const json = subscription.toJSON();
    if (
      !json ||
      typeof json.endpoint !== "string" ||
      !json.keys ||
      typeof json.keys.p256dh !== "string" ||
      typeof json.keys.auth !== "string"
    ) {
      return null;
    }
    return {
      endpoint: json.endpoint,
      keys: {
        p256dh: json.keys.p256dh,
        auth: json.keys.auth,
      },
    };
  }

  function isApplicationServerKeyMatched(subscription, applicationServerKey) {
    if (
      !subscription ||
      !subscription.options ||
      !subscription.options.applicationServerKey
    ) {
      return true;
    }
    const existingKey = new Uint8Array(
      subscription.options.applicationServerKey
    );
    return uint8ArraysEqual(existingKey, applicationServerKey);
  }

  async function fetchVapidApplicationServerKey(auth) {
    const keyRes = await auth.apiFetch("/web/push/vapid-public-key");
    if (!keyRes || typeof keyRes.publicKey !== "string" || !keyRes.publicKey) {
      throw new Error("VAPID 公開鍵を取得できませんでした");
    }
    return urlBase64ToUint8Array(keyRes.publicKey);
  }

  async function deleteServerSubscription(auth, slug, endpoint) {
    if (!endpoint) {
      return;
    }
    await auth.apiFetch(
      "/web/apps/" + encodeURIComponent(slug) + "/push/subscriptions",
      {
        method: "DELETE",
        body: { endpoint: endpoint },
      }
    );
  }

  async function postServerSubscription(auth, slug, payload) {
    await auth.apiFetch(
      "/web/apps/" + encodeURIComponent(slug) + "/push/subscriptions",
      {
        method: "POST",
        body: payload,
      }
    );
  }

  /**
   * 現在のプッシュ通知対応状況・許可状態・購読状態を返す（権限プロンプトは出さない）。
   */
  async function getStatus(appSlug) {
    const slug = validateAppSlug(appSlug);
    if (!isSupported()) {
      return {
        supported: false,
        permission: "unsupported",
        subscribed: false,
      };
    }

    const permission = globalScope.Notification.permission;
    const reg = await getAppRegistration(slug).catch(() => null);
    if (!reg || !reg.pushManager) {
      return {
        supported: true,
        permission: permission,
        subscribed: false,
      };
    }

    const existing = await reg.pushManager.getSubscription().catch(() => null);
    return {
      supported: true,
      permission: permission,
      subscribed: Boolean(existing),
    };
  }

  /**
   * ユーザー操作起点で通知許可を取得し、VAPID 公開鍵で購読して API へ登録する。
   */
  async function subscribe(appSlug) {
    const slug = validateAppSlug(appSlug);
    if (!isSupported()) {
      throw new Error("このブラウザ環境ではプッシュ通知を利用できません");
    }

    const Notif = globalScope.Notification;
    if (Notif.permission === "denied") {
      throw new Error(
        "ブラウザで通知が拒否されています。サイト設定から通知を許可してください"
      );
    }

    let permission = Notif.permission;
    if (permission !== "granted") {
      permission = await Notif.requestPermission();
    }
    if (permission !== "granted") {
      throw new Error("通知の許可が得られませんでした");
    }

    const reg = await getAppRegistration(slug);
    if (!reg || !reg.pushManager) {
      throw new Error(
        "Service Worker が未登録のため通知を有効化できません。ページを再読込してください"
      );
    }

    const auth = getAuthClient();
    const applicationServerKey = await fetchVapidApplicationServerKey(auth);
    let subscription = await reg.pushManager.getSubscription();

    // VAPID 鍵ローテーション等で既存の applicationServerKey が異なる場合は旧 endpoint を DELETE して再購読する
    if (
      subscription &&
      !isApplicationServerKeyMatched(subscription, applicationServerKey)
    ) {
      const oldEndpoint = subscription.endpoint;
      if (oldEndpoint) {
        await deleteServerSubscription(auth, slug, oldEndpoint).catch(
          () => undefined
        );
      }
      await subscription.unsubscribe();
      subscription = null;
    }

    let newlySubscribed = false;
    if (!subscription) {
      subscription = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: applicationServerKey,
      });
      newlySubscribed = true;
    }

    const payload = extractSubscriptionPayload(subscription);
    if (!payload) {
      if (newlySubscribed) {
        await subscription.unsubscribe().catch(() => undefined);
      }
      throw new Error(
        "ブラウザから有効な PushSubscription を取得できませんでした"
      );
    }

    try {
      await postServerSubscription(auth, slug, payload);
    } catch (err) {
      if (newlySubscribed) {
        await subscription.unsubscribe().catch(() => undefined);
      }
      throw err;
    }

    return {
      supported: true,
      permission: Notif.permission,
      subscribed: true,
    };
  }

  /**
   * ブラウザ側の購読を確実に解除し、サーバー側 DELETE はベストエフォートで実行する。
   */
  async function unsubscribe(appSlug) {
    const slug = validateAppSlug(appSlug);
    if (!isSupported()) {
      return {
        supported: false,
        permission: "unsupported",
        subscribed: false,
        serverSyncFailed: false,
        warning: null,
      };
    }

    const reg = await getAppRegistration(slug).catch(() => null);
    const subscription =
      reg && reg.pushManager
        ? await reg.pushManager.getSubscription().catch(() => null)
        : null;

    let serverDeleteError = null;
    if (subscription) {
      const endpoint = subscription.endpoint;
      // オフラインや API エラー時でも端末側の通知解除を確実に実行する
      await subscription.unsubscribe();
      if (endpoint) {
        try {
          const auth = getAuthClient();
          await deleteServerSubscription(auth, slug, endpoint);
        } catch (err) {
          serverDeleteError = err;
        }
      }
    }

    return {
      supported: true,
      permission: globalScope.Notification.permission,
      subscribed: false,
      serverSyncFailed: Boolean(serverDeleteError),
      warning: serverDeleteError
        ? "端末の通知は OFF にしましたが、サーバー側の購読削除に失敗しました（次回送信時に自動整理されます）"
        : null,
    };
  }

  /**
   * アプリ起動時に VAPID 公開鍵を確認し、鍵不一致時は旧購読 DELETE → 再購読 → POST、
   * 鍵一致時は既存購読を API へ再同期する。通知許可プロンプトは表示しない。
   */
  async function syncSubscription(appSlug) {
    const slug = validateAppSlug(appSlug);
    if (!isSupported() || globalScope.Notification.permission !== "granted") {
      return { synced: false, subscribed: false };
    }

    const reg = await getAppRegistration(slug).catch(() => null);
    if (!reg || !reg.pushManager) {
      return { synced: false, subscribed: false };
    }

    let subscription = await reg.pushManager.getSubscription().catch(() => null);
    if (!subscription) {
      return { synced: false, subscribed: false };
    }

    const auth = getAuthClient();
    const applicationServerKey = await fetchVapidApplicationServerKey(auth);

    let newlySubscribed = false;
    if (!isApplicationServerKeyMatched(subscription, applicationServerKey)) {
      const oldEndpoint = subscription.endpoint;
      if (oldEndpoint) {
        await deleteServerSubscription(auth, slug, oldEndpoint).catch(
          () => undefined
        );
      }
      await subscription.unsubscribe();
      subscription = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: applicationServerKey,
      });
      newlySubscribed = true;
    }

    const payload = extractSubscriptionPayload(subscription);
    if (!payload) {
      if (newlySubscribed) {
        await subscription.unsubscribe().catch(() => undefined);
      }
      return { synced: false, subscribed: false };
    }

    try {
      await postServerSubscription(auth, slug, payload);
    } catch (err) {
      if (newlySubscribed) {
        await subscription.unsubscribe().catch(() => undefined);
      }
      throw err;
    }

    return { synced: true, subscribed: true };
  }

  const exported = {
    isSupported: isSupported,
    urlBase64ToUint8Array: urlBase64ToUint8Array,
    getAppRegistration: getAppRegistration,
    getStatus: getStatus,
    subscribe: subscribe,
    unsubscribe: unsubscribe,
    syncSubscription: syncSubscription,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = exported;
  } else {
    globalScope.AgentHubPush = exported;
  }
})(typeof window !== "undefined" ? window : globalThis);
