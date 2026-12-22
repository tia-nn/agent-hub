/* 全独立 PWA 共通 Service Worker 用 Web Push 受信・クリック処理（importScripts で読込） */
(function (globalScope) {
  "use strict";

  const APP_SCOPE_RE = /^\/apps\/([a-z0-9][a-z0-9-]{0,63})\//;
  const CONTROL_CHAR_RE = /[\x00-\x1f\x7f]/;
  const DEFAULT_SLUG = "hub";
  const FALLBACK_ORIGIN = "https://agent-hub.invalid";

  /**
   * Service Worker の registration.scope からアプリスラッグ・オリジン・既定 URL・既定アイコンを導出する。
   */
  function deriveAppContext(scopeUrl) {
    let slug = DEFAULT_SLUG;
    let origin =
      globalScope.location && globalScope.location.origin
        ? globalScope.location.origin
        : FALLBACK_ORIGIN;
    try {
      const parsed = new URL(scopeUrl);
      if (parsed.origin && parsed.origin !== "null") {
        origin = parsed.origin;
      }
      const match = parsed.pathname.match(APP_SCOPE_RE);
      if (match && match[1]) {
        slug = match[1];
      }
    } catch (_) {
      slug = DEFAULT_SLUG;
    }
    return {
      slug: slug,
      origin: origin,
      defaultUrl: "/apps/" + slug + "/",
      defaultIcon: "/apps/" + slug + "/icons/icon-192.png",
    };
  }

  /**
   * 通知クリック時の遷移先 URL（およびアイコン URL）を自アプリ配下（/apps/{slug}/ 始まり）
   * かつ同一オリジン相対パスのみ許可して正規化する。
   */
  function sanitizeNotificationUrl(rawUrl, fallbackUrl, appPrefix, baseOrigin) {
    const resolvedPrefix =
      typeof appPrefix === "string" && appPrefix
        ? appPrefix
        : (function () {
            if (typeof fallbackUrl === "string") {
              const m = fallbackUrl.match(APP_SCOPE_RE);
              if (m && m[1]) {
                return "/apps/" + m[1] + "/";
              }
            }
            return "/apps/" + DEFAULT_SLUG + "/";
          })();
    const origin =
      typeof baseOrigin === "string" && baseOrigin
        ? baseOrigin
        : globalScope.location && globalScope.location.origin
          ? globalScope.location.origin
          : FALLBACK_ORIGIN;

    if (typeof rawUrl !== "string") {
      return fallbackUrl;
    }
    if (CONTROL_CHAR_RE.test(rawUrl)) {
      return fallbackUrl;
    }
    const trimmed = rawUrl.trim();
    if (
      !trimmed ||
      !trimmed.startsWith("/") ||
      trimmed.startsWith("//") ||
      trimmed.includes("\\")
    ) {
      return fallbackUrl;
    }

    const rawPathOnly = trimmed.split(/[?#]/)[0];
    if (rawPathOnly.split("/").includes("..")) {
      return fallbackUrl;
    }

    let decodedPath;
    try {
      decodedPath = decodeURIComponent(rawPathOnly);
    } catch (_) {
      return fallbackUrl;
    }
    if (
      CONTROL_CHAR_RE.test(decodedPath) ||
      decodedPath.includes("\\") ||
      decodedPath.split("/").includes("..") ||
      !decodedPath.startsWith(resolvedPrefix)
    ) {
      return fallbackUrl;
    }

    let resolved;
    try {
      resolved = new URL(trimmed, origin);
    } catch (_) {
      return fallbackUrl;
    }
    if (
      resolved.origin !== origin ||
      !resolved.pathname.startsWith(resolvedPrefix)
    ) {
      return fallbackUrl;
    }
    return resolved.pathname + resolved.search + resolved.hash;
  }

  /**
   * push イベントデータから showNotification 用の { title, options } を組み立てる。
   * サイレントプッシュは行わず、常にタイトル・本文付きの通知を表示する。
   */
  function buildNotificationPayload(rawData, scopeUrl) {
    const ctx = deriveAppContext(scopeUrl);
    let parsed = {};
    if (rawData && typeof rawData === "object") {
      parsed = rawData;
    } else if (typeof rawData === "string" && rawData.trim()) {
      try {
        const obj = JSON.parse(rawData);
        parsed = obj && typeof obj === "object" ? obj : { body: rawData };
      } catch (_) {
        parsed = { body: rawData };
      }
    }

    const title =
      typeof parsed.title === "string" && parsed.title.trim()
        ? parsed.title.trim()
        : ctx.slug;
    const body =
      typeof parsed.body === "string" && parsed.body.trim()
        ? parsed.body.trim()
        : "新しい通知があります";
    const icon = sanitizeNotificationUrl(
      parsed.icon,
      ctx.defaultIcon,
      ctx.defaultUrl,
      ctx.origin
    );
    const badge = sanitizeNotificationUrl(
      parsed.badge,
      icon,
      ctx.defaultUrl,
      ctx.origin
    );
    const url = sanitizeNotificationUrl(
      parsed.url,
      ctx.defaultUrl,
      ctx.defaultUrl,
      ctx.origin
    );

    const options = {
      body: body,
      icon: icon,
      badge: badge,
      data: { url: url },
    };
    if (typeof parsed.tag === "string" && parsed.tag.trim()) {
      options.tag = parsed.tag.trim();
    }

    return { title: title, options: options };
  }

  /**
   * Service Worker グローバルスコープへ push / notificationclick リスナーを登録する。
   */
  function registerPushSwListeners(scope) {
    scope.addEventListener("push", (event) => {
      const scopeUrl =
        scope.registration && scope.registration.scope
          ? scope.registration.scope
          : scope.location.origin + "/apps/hub/";

      let rawData = {};
      if (event.data) {
        try {
          rawData = event.data.json();
        } catch (_) {
          try {
            rawData = event.data.text();
          } catch (__) {
            rawData = {};
          }
        }
      }

      const notif = buildNotificationPayload(rawData, scopeUrl);
      event.waitUntil(
        scope.registration.showNotification(notif.title, notif.options)
      );
    });

    scope.addEventListener("notificationclick", (event) => {
      event.notification.close();

      const origin = scope.location.origin;
      const scopeUrl =
        scope.registration && scope.registration.scope
          ? scope.registration.scope
          : origin + "/apps/hub/";
      const ctx = deriveAppContext(scopeUrl);
      const rawTarget =
        event.notification &&
        event.notification.data &&
        event.notification.data.url;
      const targetPath = sanitizeNotificationUrl(
        rawTarget,
        ctx.defaultUrl,
        ctx.defaultUrl,
        origin
      );

      // クリック時にも最終 URL の同一オリジン・自アプリ配下を二重検証する
      let targetUrlObj;
      try {
        targetUrlObj = new URL(targetPath, origin);
      } catch (_) {
        targetUrlObj = new URL(ctx.defaultUrl, origin);
      }
      if (
        targetUrlObj.origin !== origin ||
        !targetUrlObj.pathname.startsWith(ctx.defaultUrl)
      ) {
        targetUrlObj = new URL(ctx.defaultUrl, origin);
      }
      const targetUrl = targetUrlObj.href;
      const scopePrefix = new URL(ctx.defaultUrl, origin).href;

      event.waitUntil(
        scope.clients
          .matchAll({ type: "window", includeUncontrolled: true })
          .then((clientList) => {
            let fallbackClient = null;
            for (let i = 0; i < clientList.length; i += 1) {
              const client = clientList[i];
              if (client.url === targetUrl) {
                return client.focus();
              }
              if (!fallbackClient && client.url.startsWith(scopePrefix)) {
                fallbackClient = client;
              }
            }
            if (fallbackClient) {
              return fallbackClient.focus().then((focused) => {
                if (
                  focused &&
                  typeof focused.navigate === "function" &&
                  focused.url !== targetUrl
                ) {
                  return focused.navigate(targetUrl).catch(() => focused);
                }
                return focused;
              });
            }
            return scope.clients.openWindow(targetUrl);
          })
      );
    });
  }

  if (
    typeof globalScope.addEventListener === "function" &&
    typeof globalScope.clients !== "undefined"
  ) {
    registerPushSwListeners(globalScope);
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      deriveAppContext: deriveAppContext,
      sanitizeNotificationUrl: sanitizeNotificationUrl,
      buildNotificationPayload: buildNotificationPayload,
      registerPushSwListeners: registerPushSwListeners,
    };
  }
})(typeof self !== "undefined" ? self : globalThis);
