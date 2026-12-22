import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { describe, it } from "node:test";

const require = createRequire(import.meta.url);
const pushSw = require("./push-sw.js");

describe("web/shared/push-sw.js", () => {
  const origin = "https://d111111abcdef8.cloudfront.net";
  const todoScope = `${origin}/apps/todo/`;

  it("deriveAppContext がスコープからアプリスラッグと既定パスを導出すること", () => {
    const ctx = pushSw.deriveAppContext(todoScope);
    assert.deepEqual(ctx, {
      slug: "todo",
      origin,
      defaultUrl: "/apps/todo/",
      defaultIcon: "/apps/todo/icons/icon-192.png",
    });

    const fallback = pushSw.deriveAppContext("not-a-valid-url");
    assert.equal(fallback.slug, "hub");
    assert.equal(fallback.defaultUrl, "/apps/hub/");
  });

  it("sanitizeNotificationUrl が自アプリ配下のみ許可し、他アプリ・外部 URL・トラバーサル・制御文字を拒否すること", () => {
    const fallback = "/apps/todo/";
    const prefix = "/apps/todo/";

    // 許可ケース
    assert.equal(
      pushSw.sanitizeNotificationUrl("/apps/todo/", fallback, prefix, origin),
      "/apps/todo/"
    );
    assert.equal(
      pushSw.sanitizeNotificationUrl(
        "/apps/todo/item?id=42#section",
        fallback,
        prefix,
        origin
      ),
      "/apps/todo/item?id=42#section"
    );

    // 拒否ケース（すべて fallback へ）
    const rejected = [
      "https://evil.example/apps/todo/",
      "//evil.example/apps/todo/",
      "/apps/other/",
      "/apps/todo-evil/",
      "/",
      "/auth/login/",
      "/apps/todo/../other/",
      "/apps/todo/%2e%2e/other/",
      "/apps/todo\\..\\other/",
      "/apps/todo/\r\nX-Inject: 1",
      "/apps/todo/\x7f",
      "apps/todo/",
      "",
      null,
    ];
    for (const bad of rejected) {
      assert.equal(
        pushSw.sanitizeNotificationUrl(bad, fallback, prefix, origin),
        fallback,
        `should fallback for ${String(bad)}`
      );
    }
  });

  it("buildNotificationPayload が自アプリ境界外の url / icon を既定値へフォールバックすること", () => {
    const built = pushSw.buildNotificationPayload(
      {
        title: "通知タイトル",
        body: "通知本文",
        url: "/apps/other/secret",
        icon: "https://evil.example/icon.png",
        tag: "tag-1",
      },
      todoScope
    );
    assert.equal(built.title, "通知タイトル");
    assert.equal(built.options.body, "通知本文");
    assert.equal(built.options.data.url, "/apps/todo/");
    assert.equal(built.options.icon, "/apps/todo/icons/icon-192.png");
    assert.equal(built.options.tag, "tag-1");
  });

  it("push / notificationclick リスナーが通知表示およびクリック時の自アプリ境界検証を行うこと", async () => {
    const listeners = {};
    const shown = [];
    const opened = [];
    const navigated = [];

    const fakeScope = {
      location: { origin },
      registration: {
        scope: todoScope,
        async showNotification(title, options) {
          shown.push({ title, options });
        },
      },
      clients: {
        async matchAll() {
          return [];
        },
        async openWindow(url) {
          opened.push(url);
          return null;
        },
      },
      addEventListener(type, fn) {
        listeners[type] = fn;
      },
    };

    pushSw.registerPushSwListeners(fakeScope);

    // 1. push イベント
    let waitPromise = null;
    listeners.push({
      data: {
        json: () => ({
          title: "新着",
          body: "タスク完了",
          url: "/apps/todo/tasks?id=1",
        }),
      },
      waitUntil(p) {
        waitPromise = p;
      },
    });
    await waitPromise;
    assert.equal(shown.length, 1);
    assert.equal(shown[0].title, "新着");
    assert.equal(shown[0].options.data.url, "/apps/todo/tasks?id=1");

    // 2. notificationclick（不正 URL が data.url に入っていても自アプリ既定 URL へフォールバック）
    let closed = false;
    listeners.notificationclick({
      notification: {
        close() {
          closed = true;
        },
        data: { url: "/apps/other/escape" },
      },
      waitUntil(p) {
        waitPromise = p;
      },
    });
    await waitPromise;
    assert.equal(closed, true);
    assert.deepEqual(opened, [`${origin}/apps/todo/`]);

    // 3. notificationclick（既存ウィンドウがある場合は focus + navigate）
    const existingClient = {
      url: `${origin}/apps/todo/`,
      async focus() {
        return this;
      },
      async navigate(url) {
        navigated.push(url);
        return this;
      },
    };
    fakeScope.clients.matchAll = async () => [existingClient];
    listeners.notificationclick({
      notification: {
        close() {},
        data: { url: "/apps/todo/detail?id=9" },
      },
      waitUntil(p) {
        waitPromise = p;
      },
    });
    await waitPromise;
    assert.deepEqual(navigated, [`${origin}/apps/todo/detail?id=9`]);
  });
});
