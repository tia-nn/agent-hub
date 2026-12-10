/* Cognito PKCE ログインコールバック処理 */
(function () {
  "use strict";

  async function run() {
    const statusEl = document.getElementById("callback-status");
    const errorEl = document.getElementById("callback-error");
    const retryEl = document.getElementById("callback-retry");

    try {
      const returnPath = await window.AgentHubAuth.completeLogin();
      statusEl.textContent = "ログインが完了しました。リダイレクトしています...";
      window.location.replace(returnPath);
    } catch (err) {
      statusEl.textContent = "ログインを完了できませんでした。";
      errorEl.textContent = err && err.message ? err.message : String(err);
      errorEl.hidden = false;
      retryEl.hidden = false;
    }
  }

  document.addEventListener("DOMContentLoaded", run);
})();
