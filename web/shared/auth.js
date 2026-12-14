/* 全独立 PWA 共通の Cognito PKCE 認証・API クライアント */
(function (globalScope) {
  "use strict";

  const TOKEN_STORAGE_KEY = "agent_hub_tokens_v1";
  const PKCE_VERIFIER_KEY = "agent_hub_pkce_verifier";
  const OAUTH_STATE_KEY = "agent_hub_oauth_state";
  const RETURN_TO_KEY = "agent_hub_return_to";
  const DEFAULT_RETURN_PATH = "/apps/hub/";

  let cachedConfig = null;
  let pendingSessionPromise = null;

  class AuthRequiredError extends Error {
    constructor(message) {
      super(message || "ログインが必要です");
      this.name = "AuthRequiredError";
    }
  }

  class ApiError extends Error {
    constructor(status, code, message, details) {
      super(message || "API エラーが発生しました");
      this.name = "ApiError";
      this.status = status;
      this.code = code || "API_ERROR";
      this.details = details || null;
    }
  }

  /**
   * オープンリダイレクト防止のため /apps/ 始まりの同一オリジン相対パスのみ許可する。
   */
  function sanitizeReturnPath(rawPath) {
    if (typeof rawPath !== "string" || rawPath.length === 0) {
      return DEFAULT_RETURN_PATH;
    }
    if (
      !rawPath.startsWith("/apps/") ||
      rawPath.startsWith("//") ||
      rawPath.includes("\\") ||
      /[\r\n\t\0]/.test(rawPath)
    ) {
      return DEFAULT_RETURN_PATH;
    }
    try {
      const dummyBase = "https://agent-hub.invalid";
      const parsed = new URL(rawPath, dummyBase);
      if (parsed.origin !== dummyBase) {
        return DEFAULT_RETURN_PATH;
      }
      if (
        !parsed.pathname.startsWith("/apps/") ||
        parsed.pathname.includes("..")
      ) {
        return DEFAULT_RETURN_PATH;
      }
      return parsed.pathname + parsed.search + parsed.hash;
    } catch (_) {
      return DEFAULT_RETURN_PATH;
    }
  }

  function base64UrlEncode(bytes) {
    let binary = "";
    for (let i = 0; i < bytes.length; i += 1) {
      binary += String.fromCharCode(bytes[i]);
    }
    return btoa(binary)
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/g, "");
  }

  function randomBase64Url(byteLength) {
    const arr = new Uint8Array(byteLength);
    crypto.getRandomValues(arr);
    return base64UrlEncode(arr);
  }

  async function sha256Base64Url(input) {
    const data = new TextEncoder().encode(input);
    const digest = await crypto.subtle.digest("SHA-256", data);
    return base64UrlEncode(new Uint8Array(digest));
  }

  async function loadConfig() {
    if (cachedConfig) {
      return cachedConfig;
    }
    const res = await fetch("/shared/config.json", { cache: "no-store" });
    if (!res.ok) {
      throw new Error("設定ファイル (/shared/config.json) の読み込みに失敗しました");
    }
    cachedConfig = await res.json();
    return cachedConfig;
  }

  function readTokens() {
    try {
      const raw = localStorage.getItem(TOKEN_STORAGE_KEY);
      if (!raw) {
        return null;
      }
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed.access_token !== "string") {
        return null;
      }
      return parsed;
    } catch (_) {
      return null;
    }
  }

  function saveTokens(tokenResponse, prevRefreshToken) {
    const expiresInSec = Number(tokenResponse.expires_in || 3600);
    const record = {
      access_token: tokenResponse.access_token,
      id_token: tokenResponse.id_token || null,
      refresh_token: tokenResponse.refresh_token || prevRefreshToken || null,
      expires_at: Date.now() + expiresInSec * 1000,
    };
    localStorage.setItem(TOKEN_STORAGE_KEY, JSON.stringify(record));
    return record;
  }

  function clearTokens() {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }

  function getCallbackUrl() {
    return window.location.origin + "/auth/callback";
  }

  /**
   * 同一オリジン (/web/auth/session) 経由で /apps/* 保護用 CloudFront Signed Cookies を発行する。
   */
  async function ensureCloudFrontSession(accessToken) {
    const config = await loadConfig();
    if (!config.cloudfrontAuthEnabled) {
      return null;
    }
    if (pendingSessionPromise) {
      return pendingSessionPromise;
    }
    const token = accessToken || (await getValidAccessToken());
    if (!token) {
      throw new AuthRequiredError("ログインが必要です");
    }

    pendingSessionPromise = (async () => {
      const res = await fetch("/web/auth/session", {
        method: "POST",
        headers: {
          Authorization: "Bearer " + token,
        },
        credentials: "same-origin",
        cache: "no-store",
      });

      if (!res.ok) {
        throw new Error(
          "保護セッション (Signed Cookies) の確立に失敗しました (HTTP " + res.status + ")"
        );
      }
      return res.json();
    })();

    try {
      return await pendingSessionPromise;
    } finally {
      pendingSessionPromise = null;
    }
  }

  /**
   * 同一オリジン (/web/auth/session) 経由で CloudFront Signed Cookies を即時失効させる。
   */
  async function clearCloudFrontSession(accessToken) {
    const config = await loadConfig();
    if (!config.cloudfrontAuthEnabled || !accessToken) {
      return;
    }
    try {
      await fetch("/web/auth/session", {
        method: "DELETE",
        headers: {
          Authorization: "Bearer " + accessToken,
        },
        credentials: "same-origin",
        cache: "no-store",
      });
    } catch (_) {
      // ログアウト時は Cognito セッション破棄を優先し、通信失敗は握りつぶす
    }
  }

  async function login(returnPath) {
    const config = await loadConfig();
    const verifier = randomBase64Url(48);
    const challenge = await sha256Base64Url(verifier);
    const state = randomBase64Url(24);
    const safeReturn = sanitizeReturnPath(
      returnPath || window.location.pathname + window.location.search
    );

    sessionStorage.setItem(PKCE_VERIFIER_KEY, verifier);
    sessionStorage.setItem(OAUTH_STATE_KEY, state);
    sessionStorage.setItem(RETURN_TO_KEY, safeReturn);

    const params = new URLSearchParams({
      response_type: "code",
      client_id: config.cognitoClientId,
      redirect_uri: getCallbackUrl(),
      scope: "openid email profile",
      state: state,
      code_challenge: challenge,
      code_challenge_method: "S256",
    });

    window.location.assign(
      config.cognitoDomain + "/oauth2/authorize?" + params.toString()
    );
  }

  async function completeLogin() {
    const params = new URLSearchParams(window.location.search);
    const oauthError = params.get("error");
    if (oauthError) {
      const desc = params.get("error_description") || oauthError;
      throw new Error("Cognito 認証エラー: " + desc);
    }

    const code = params.get("code");
    const state = params.get("state");
    const expectedState = sessionStorage.getItem(OAUTH_STATE_KEY);
    const verifier = sessionStorage.getItem(PKCE_VERIFIER_KEY);
    const rawReturnTo = sessionStorage.getItem(RETURN_TO_KEY);

    sessionStorage.removeItem(OAUTH_STATE_KEY);
    sessionStorage.removeItem(PKCE_VERIFIER_KEY);
    sessionStorage.removeItem(RETURN_TO_KEY);

    if (!code || !state || !expectedState || state !== expectedState || !verifier) {
      throw new Error("認証状態が一致しません。最初からログインし直してください。");
    }

    const config = await loadConfig();
    const form = new URLSearchParams({
      grant_type: "authorization_code",
      client_id: config.cognitoClientId,
      code: code,
      redirect_uri: getCallbackUrl(),
      code_verifier: verifier,
    });

    const tokenRes = await fetch(config.cognitoDomain + "/oauth2/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: form.toString(),
      cache: "no-store",
    });

    if (!tokenRes.ok) {
      throw new Error("トークン交換に失敗しました (HTTP " + tokenRes.status + ")");
    }

    const tokenData = await tokenRes.json();
    const saved = saveTokens(tokenData, null);
    if (config.cloudfrontAuthEnabled) {
      await ensureCloudFrontSession(saved.access_token);
    }
    return sanitizeReturnPath(rawReturnTo);
  }

  async function refreshAccessToken(options) {
    const opts = options || {};
    const current = readTokens();
    if (!current || !current.refresh_token) {
      clearTokens();
      return null;
    }

    const config = await loadConfig();
    const form = new URLSearchParams({
      grant_type: "refresh_token",
      client_id: config.cognitoClientId,
      refresh_token: current.refresh_token,
    });

    const res = await fetch(config.cognitoDomain + "/oauth2/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: form.toString(),
      cache: "no-store",
    });

    if (!res.ok) {
      clearTokens();
      return null;
    }

    const tokenData = await res.json();
    const saved = saveTokens(tokenData, current.refresh_token);
    if (config.cloudfrontAuthEnabled && !opts.skipCloudFrontRefresh) {
      // リフレッシュ成功時に Signed Cookies の有効期限もバックグラウンドで延長する
      ensureCloudFrontSession(saved.access_token).catch((err) => {
        console.warn("CloudFront Signed Cookies の自動延長に失敗しました:", err);
      });
    }
    return saved.access_token;
  }

  async function getValidAccessToken(options) {
    const current = readTokens();
    if (!current) {
      return null;
    }
    // 有効期限 60 秒前を切っていればリフレッシュを試みる
    if (Date.now() + 60000 >= Number(current.expires_at || 0)) {
      return refreshAccessToken(options);
    }
    return current.access_token;
  }

  function isLoggedIn() {
    return readTokens() !== null;
  }

  async function apiFetch(path, options) {
    const config = await loadConfig();
    const opts = options || {};
    let token = await getValidAccessToken();
    if (!token) {
      throw new AuthRequiredError("ログインが必要です");
    }

    const execute = async (bearer) => {
      const headers = Object.assign({}, opts.headers || {}, {
        Authorization: "Bearer " + bearer,
      });
      if (opts.body !== undefined && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
      }
      return fetch(config.apiBaseUrl + path, {
        method: opts.method || "GET",
        headers: headers,
        body:
          opts.body !== undefined && typeof opts.body !== "string"
            ? JSON.stringify(opts.body)
            : opts.body,
        cache: "no-store",
      });
    };

    let res = await execute(token);
    if (res.status === 401) {
      const refreshed = await refreshAccessToken();
      if (!refreshed) {
        clearTokens();
        throw new AuthRequiredError("セッションの有効期限が切れました");
      }
      res = await execute(refreshed);
    }

    const text = await res.text();
    let payload = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch (_) {
        payload = null;
      }
    }

    if (!res.ok) {
      if (res.status === 401) {
        clearTokens();
        throw new AuthRequiredError("再ログインが必要です");
      }
      const errObj = payload && payload.error ? payload.error : {};
      throw new ApiError(
        res.status,
        errObj.code || "HTTP_" + res.status,
        errObj.message || "リクエストに失敗しました (HTTP " + res.status + ")",
        errObj.details || null
      );
    }

    return payload;
  }

  async function logout() {
    const config = await loadConfig();
    // アクセストークンが期限切れの場合はリフレッシュしてから DELETE /web/auth/session を呼ぶ
    const validToken = await getValidAccessToken({
      skipCloudFrontRefresh: true,
    }).catch(() => null);
    await clearCloudFrontSession(validToken);
    clearTokens();
    const logoutPath = config.cloudfrontAuthEnabled
      ? "/auth/login/"
      : DEFAULT_RETURN_PATH;
    const params = new URLSearchParams({
      client_id: config.cognitoClientId,
      logout_uri: window.location.origin + logoutPath,
    });
    window.location.assign(
      config.cognitoDomain + "/logout?" + params.toString()
    );
  }

  const exported = {
    AuthRequiredError: AuthRequiredError,
    ApiError: ApiError,
    sanitizeReturnPath: sanitizeReturnPath,
    loadConfig: loadConfig,
    login: login,
    completeLogin: completeLogin,
    ensureCloudFrontSession: ensureCloudFrontSession,
    clearCloudFrontSession: clearCloudFrontSession,
    logout: logout,
    isLoggedIn: isLoggedIn,
    getValidAccessToken: getValidAccessToken,
    apiFetch: apiFetch,
    clearTokens: clearTokens,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = exported;
  } else {
    globalScope.AgentHubAuth = exported;
  }
})(typeof window !== "undefined" ? window : globalThis);
