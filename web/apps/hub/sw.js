/* /apps/hub/ 専用 Service Worker（アプリシェルのみ Network-First・API レスポンスは一切キャッシュしない） */
"use strict";

importScripts("/shared/push-sw.js");

const CACHE_NAME = "agent-hub-shell-v4";
const SHELL_PATHS = [
  "/apps/hub/",
  "/apps/hub/index.html",
  "/apps/hub/app.js",
  "/apps/hub/style.css",
  "/apps/hub/manifest.webmanifest",
  "/shared/auth.js",
  "/shared/push.js",
  "/shared/push-sw.js",
  "/shared/vendor/marked.min.js",
  "/shared/vendor/purify.min.js",
];

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_PATHS)).catch(() => undefined)
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k !== CACHE_NAME)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") {
    return;
  }

  const url = new URL(req.url);
  // 外部オリジン（API Gateway / Cognito）や設定ファイル・認証付きリクエストはキャッシュ対象外
  if (url.origin !== self.location.origin) {
    return;
  }
  if (
    url.pathname.startsWith("/auth/") ||
    url.pathname === "/shared/config.json" ||
    req.headers.has("Authorization")
  ) {
    return;
  }
  if (!SHELL_PATHS.includes(url.pathname) && !url.pathname.startsWith("/apps/hub/icons/")) {
    return;
  }

  // Network-First: オンライン時は最新シェルを取得し、オフライン時のみキャッシュへフォールバック
  event.respondWith(
    fetch(req)
      .then((networkRes) => {
        if (networkRes && networkRes.ok) {
          const cloned = networkRes.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, cloned)).catch(() => undefined);
        }
        return networkRes;
      })
      .catch(() => caches.match(req))
  );
});
