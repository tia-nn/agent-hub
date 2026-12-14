/* 公開ログイン入口ページ（未認証または Signed Cookie 期限切れ時の自動復帰・ログイン誘導） */
(function () {
  "use strict";

  const RESTORE_ATTEMPT_KEY = "agent_hub_session_restore_attempt_v1";
  const RESTORE_COOLDOWN_MS = 15000;

  function resolveReturnPath() {
    const params = new URLSearchParams(window.location.search);
    const queryReturn = params.get("return_to");
    if (queryReturn) {
      return window.AgentHubAuth.sanitizeReturnPath(queryReturn);
    }
    // CloudFront の 403 Custom Error Response で /apps/<slug>/ の URL のまま描画された場合、
    // 現在のパス自体を戻り先として扱う
    const currentPath =
      window.location.pathname + window.location.search + window.location.hash;
    if (window.location.pathname.startsWith("/apps/")) {
      return window.AgentHubAuth.sanitizeReturnPath(currentPath);
    }
    return "/apps/hub/";
  }

  /**
   * 存在しない S3 パス（S3 OAC が 403 を返す）や Cookie 拒否環境で
   * 自動復元リロードが無限ループしないよう、直近 15 秒以内の同一パス再試行を検知する。
   */
  function hasRecentRestoreAttempt(returnPath) {
    try {
      const raw = sessionStorage.getItem(RESTORE_ATTEMPT_KEY);
      if (!raw) {
        return false;
      }
      const parsed = JSON.parse(raw);
      return (
        parsed &&
        parsed.path === returnPath &&
        Date.now() - Number(parsed.at || 0) < RESTORE_COOLDOWN_MS
      );
    } catch (_) {
      return false;
    }
  }

  function recordRestoreAttempt(returnPath) {
    try {
      sessionStorage.setItem(
        RESTORE_ATTEMPT_KEY,
        JSON.stringify({ path: returnPath, at: Date.now() })
      );
    } catch (_) {
      // sessionStorage 利用不可環境では記録をスキップする
    }
  }

  function clearRestoreAttempt() {
    try {
      sessionStorage.removeItem(RESTORE_ATTEMPT_KEY);
    } catch (_) {
      // 無視
    }
  }

  async function run() {
    const statusEl = document.getElementById("login-status");
    const targetEl = document.getElementById("login-target");
    const errorEl = document.getElementById("login-error");
    const loginBtn = document.getElementById("btn-login-start");
    const hubFallbackLink = document.getElementById("link-hub-fallback");

    const returnPath = resolveReturnPath();
    targetEl.textContent = returnPath;
    targetEl.hidden = false;

    loginBtn.addEventListener("click", () => {
      clearRestoreAttempt();
      loginBtn.disabled = true;
      errorEl.hidden = true;
      statusEl.textContent = "Cognito ログイン画面へ移動しています...";
      window.AgentHubAuth.login(returnPath).catch((err) => {
        loginBtn.disabled = false;
        statusEl.textContent = "ログイン画面への遷移に失敗しました。";
        errorEl.textContent = err && err.message ? err.message : String(err);
        errorEl.hidden = false;
      });
    });

    if (hasRecentRestoreAttempt(returnPath)) {
      statusEl.textContent =
        "指定されたページを表示できませんでした。";
      errorEl.textContent =
        "ページが存在しないか、ブラウザで Cookie が拒否されている可能性があります。URL を確認するか、再度ログインしてください。";
      errorEl.hidden = false;
      loginBtn.hidden = false;
      if (returnPath !== "/apps/hub/") {
        hubFallbackLink.hidden = false;
      }
      return;
    }

    // localStorage に有効なトークン（またはリフレッシュトークン）が残っている場合は、
    // Signed Cookie を自動再発行して元の PWA へシームレスに復帰する
    try {
      const config = await window.AgentHubAuth.loadConfig();
      const token = await window.AgentHubAuth.getValidAccessToken({
        skipCloudFrontRefresh: true,
      });
      if (token) {
        if (config.cloudfrontAuthEnabled) {
          statusEl.textContent = "セッションを復元しています...";
          await window.AgentHubAuth.ensureCloudFrontSession(token);
        }
        recordRestoreAttempt(returnPath);
        const currentFull =
          window.location.pathname + window.location.search + window.location.hash;
        if (currentFull === returnPath) {
          window.location.reload();
        } else {
          window.location.replace(returnPath);
        }
        return;
      }
    } catch (err) {
      errorEl.textContent =
        "セッションの自動復元に失敗しました。再度ログインしてください。（" +
        (err && err.message ? err.message : String(err)) +
        "）";
      errorEl.hidden = false;
    }

    statusEl.textContent =
      "個人専用 agent-hub（Cognito + TOTP MFA）で認証してください。";
    loginBtn.hidden = false;
  }

  document.addEventListener("DOMContentLoaded", run);
})();
