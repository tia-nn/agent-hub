/* agent-hub 管理画面 Artifact PWA（Artifacts / Memory / 権限 3タブ構成） */
(function () {
  "use strict";

  const ALL_ROLES = ["shared", "secretary", "uncensored"];
  const ALL_APP_PERMS = [
    { key: "allowed_apps", label: "allowed_apps（データ API）" },
    { key: "deployable_apps", label: "deployable_apps（PWA デプロイ）" },
  ];

  const state = {
    activeTab: "artifacts",
    artifacts: [],
    memories: [],
    permissionRequests: [],
    agents: [],
    permissionsError: null,
    cacheTtlSeconds: 360,
    selectedArtifactId: null,
    selectedMemoryId: null,
    artifactRoleFilter: "",
    artifactKindFilter: "",
    artifactSearch: "",
    memoryRoleFilter: "",
    memoryStatusFilter: "",
    memorySearch: "",
    permStatusFilter: "pending",
    editorContext: null,
    // 一覧 API は本文（body_md）を返さないため、詳細表示・編集用の単体取得結果を ID ごとに保持する
    details: { artifact: {}, memory: {} },
    // 単体取得に失敗した ID ごとのエラーメッセージ（「読み込み中」のまま止めず、再試行を出すため）
    detailErrors: { artifact: {}, memory: {} },
    // doc バンドル閲覧用の状態（Artifact ごとの選択ファイル・本文キャッシュ・エラー・リンク警告）
    selectedDocFiles: {},
    docFileContents: {},
    docFileErrors: {},
    docLinkNotices: {},
  };

  const LIST_PAGE_LIMIT = 100;
  const inflightDetails = new Set();
  const inflightDocFiles = new Set();
  // 再読込のたびに増やし、再読込前に始まった詳細取得の結果を捨てる
  let detailsGeneration = 0;

  let toastTimer = null;

  function showToast(message, isError) {
    const el = document.getElementById("toast-banner");
    el.textContent = message;
    el.classList.toggle("error", Boolean(isError));
    el.hidden = false;
    if (toastTimer) {
      clearTimeout(toastTimer);
    }
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 4500);
  }

  function renderMarkdownSafely(markdownText) {
    const source = typeof markdownText === "string" ? markdownText : "";
    const parsed =
      window.marked && typeof window.marked.parse === "function"
        ? window.marked.parse(source)
        : source;
    if (window.DOMPurify && typeof window.DOMPurify.sanitize === "function") {
      return window.DOMPurify.sanitize(parsed, { USE_PROFILES: { html: true } });
    }
    // 万一 DOMPurify が未読込の場合は HTML 解釈を避けてプレーンテキストへ退避する
    const pre = document.createElement("pre");
    pre.textContent = source;
    return pre.outerHTML;
  }

  function formatDate(iso) {
    if (!iso) {
      return "-";
    }
    try {
      return new Date(iso).toLocaleString("ja-JP");
    } catch (_) {
      return iso;
    }
  }

  function createRoleBadges(roles) {
    const frag = document.createDocumentFragment();
    (roles || []).forEach((role) => {
      const span = document.createElement("span");
      span.className = "badge badge-role-" + role;
      span.textContent = role;
      frag.appendChild(span);
    });
    return frag;
  }

  function setAuthView(loggedIn) {
    document.getElementById("auth-gate").hidden = loggedIn;
    document.getElementById("app-main").hidden = !loggedIn;
    document.getElementById("btn-login").hidden = loggedIn;
    document.getElementById("btn-logout").hidden = !loggedIn;
    document.getElementById("btn-refresh").hidden = !loggedIn;
    const pushBtn = document.getElementById("btn-push-toggle");
    if (pushBtn) {
      pushBtn.hidden = !loggedIn;
      if (!loggedIn) {
        pushBtn.disabled = true;
        pushBtn.textContent = "通知: 確認中...";
        pushBtn.classList.remove("btn-push-on");
        pushBtn.setAttribute("aria-pressed", "false");
      }
    }
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    const tabs = [
      { key: "artifacts", panel: "panel-artifacts", btn: "tab-btn-artifacts" },
      { key: "memories", panel: "panel-memories", btn: "tab-btn-memories" },
      { key: "permissions", panel: "panel-permissions", btn: "tab-btn-permissions" },
    ];
    tabs.forEach((tab) => {
      const active = tab.key === tabName;
      document.getElementById(tab.panel).hidden = !active;
      const btnEl = document.getElementById(tab.btn);
      btnEl.classList.toggle("active", active);
      btnEl.setAttribute("aria-selected", String(active));
    });
  }

  async function handleAuthError(err) {
    if (err && err.name === "AuthRequiredError") {
      setAuthView(false);
      showToast(err.message, true);
      return true;
    }
    return false;
  }

  async function fetchAllPages(path) {
    const items = [];
    let cursor = null;
    do {
      const params = new URLSearchParams({ limit: String(LIST_PAGE_LIMIT) });
      if (cursor) {
        params.set("cursor", cursor);
      }
      const res = await window.AgentHubAuth.apiFetch(path + "?" + params.toString());
      items.push(...((res && res.items) || []));
      cursor = (res && res.next_cursor) || null;
    } while (cursor);
    return items;
  }

  function detailPath(kind, id) {
    return (kind === "artifact" ? "/web/artifacts/" : "/web/memories/") + encodeURIComponent(id);
  }

  function rerenderDetailIfSelected(kind, id) {
    // 取得中に別のアイテムへ切り替えられていたら再描画しない
    if (kind === "artifact" && state.selectedArtifactId === id) {
      renderArtifactDetail();
    } else if (kind === "memory" && state.selectedMemoryId === id) {
      renderMemoryDetail();
    }
  }

  async function loadDetail(kind, id) {
    const inflightKey = kind + ":" + id;
    if (
      state.details[kind][id] ||
      state.detailErrors[kind][id] ||
      inflightDetails.has(inflightKey)
    ) {
      return;
    }
    const generation = detailsGeneration;
    inflightDetails.add(inflightKey);
    try {
      const res = await window.AgentHubAuth.apiFetch(detailPath(kind, id));
      if (generation !== detailsGeneration) {
        return;
      }
      state.details[kind][id] = res.item;
    } catch (err) {
      if (await handleAuthError(err)) {
        return;
      }
      if (generation !== detailsGeneration) {
        return;
      }
      state.detailErrors[kind][id] = err.message || "本文の読み込みに失敗しました";
    } finally {
      inflightDetails.delete(inflightKey);
    }
    rerenderDetailIfSelected(kind, id);
  }

  function appendBodyOrLoading(pane, kind, id) {
    const detail = state.details[kind][id];
    const mdDiv = document.createElement("div");
    mdDiv.className = "markdown-body";
    const errorMessage = state.detailErrors[kind][id];
    if (detail) {
      mdDiv.innerHTML = renderMarkdownSafely(detail.body_md || "");
    } else if (errorMessage) {
      const p = document.createElement("p");
      p.className = "error-text";
      p.textContent = "本文を読み込めませんでした: " + errorMessage;
      mdDiv.appendChild(p);
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn";
      retryBtn.textContent = "再試行";
      retryBtn.addEventListener("click", () => {
        delete state.detailErrors[kind][id];
        rerenderDetailIfSelected(kind, id);
      });
      mdDiv.appendChild(retryBtn);
    } else {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent = "本文を読み込み中...";
      mdDiv.appendChild(p);
      loadDetail(kind, id);
    }
    pane.appendChild(mdDiv);
  }

  async function loadPermissionsData() {
    try {
      const [permRequests, agentsRes] = await Promise.all([
        fetchAllPages("/web/permission-requests"),
        window.AgentHubAuth.apiFetch("/web/agents"),
      ]);
      state.permissionRequests = permRequests;
      state.agents = (agentsRes && agentsRes.agents) || [];
      state.permissionsError = null;
      if (agentsRes && typeof agentsRes.cache_ttl_seconds === "number") {
        state.cacheTtlSeconds = agentsRes.cache_ttl_seconds;
      }
      updatePendingBadge();
      renderPermissionsTab();
      return true;
    } catch (err) {
      if (await handleAuthError(err)) {
        return false;
      }
      state.permissionsError = err.message || "権限データの読み込みに失敗しました";
      updatePendingBadge();
      renderPermissionsTab();
      return false;
    }
  }

  async function loadAllData() {
    const coreTask = (async () => {
      try {
        const [artifacts, memories] = await Promise.all([
          fetchAllPages("/web/artifacts"),
          fetchAllPages("/web/memories"),
        ]);
        state.artifacts = artifacts;
        state.memories = memories;
        state.details = { artifact: {}, memory: {} };
        state.detailErrors = { artifact: {}, memory: {} };
        state.docFileContents = {};
        state.docFileErrors = {};
        state.docLinkNotices = {};
        detailsGeneration += 1;
        inflightDetails.clear();
        inflightDocFiles.clear();
        renderArtifactList();
        renderArtifactDetail();
        renderMemoryList();
        renderMemoryDetail();
      } catch (err) {
        if (!(await handleAuthError(err))) {
          showToast(err.message || "データの読み込みに失敗しました", true);
        }
      }
    })();

    const permTask = loadPermissionsData().then((ok) => {
      if (!ok && state.permissionsError) {
        showToast("権限データの読み込みに失敗しました: " + state.permissionsError, true);
      }
    });

    await Promise.all([coreTask, permTask]);
  }

  /* ---------------- Artifacts タブ ---------------- */

  function getFilteredArtifacts() {
    const q = state.artifactSearch.trim().toLowerCase();
    return state.artifacts.filter((item) => {
      const scopes = item.role_scopes || ["shared"];
      if (state.artifactRoleFilter && !scopes.includes(state.artifactRoleFilter)) {
        return false;
      }
      if (state.artifactKindFilter && item.artifact_kind !== state.artifactKindFilter) {
        return false;
      }
      if (q) {
        const haystack = [
          item.id,
          item.title,
          item.app_slug || "",
          (item.tags || []).join(" "),
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) {
          return false;
        }
      }
      return true;
    });
  }

  function renderArtifactList() {
    const container = document.getElementById("artifact-list");
    container.textContent = "";
    const filtered = getFilteredArtifacts();
    if (filtered.length === 0) {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent = "条件に一致する Artifact がありません。";
      container.appendChild(p);
      return;
    }

    filtered.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className =
        "item-card" + (item.id === state.selectedArtifactId ? " selected" : "");
      btn.addEventListener("click", () => {
        state.selectedArtifactId = item.id;
        renderArtifactList();
        renderArtifactDetail();
      });

      const header = document.createElement("div");
      header.className = "item-card-header";
      const title = document.createElement("p");
      title.className = "item-title";
      title.textContent = item.title;
      header.appendChild(title);

      if (item.artifact_kind === "pwa") {
        const badge = document.createElement("span");
        badge.className = "badge badge-pwa";
        badge.textContent = "PWA";
        header.appendChild(badge);
      } else if (item.bundle_file_count > 0) {
        const badge = document.createElement("span");
        badge.className = "badge badge-files";
        badge.textContent = item.bundle_file_count + " files";
        header.appendChild(badge);
      }

      const meta = document.createElement("div");
      meta.className = "item-meta";
      meta.appendChild(createRoleBadges(item.role_scopes || ["shared"]));
      const idSpan = document.createElement("span");
      idSpan.textContent = item.id;
      meta.appendChild(idSpan);

      btn.appendChild(header);
      btn.appendChild(meta);
      container.appendChild(btn);
    });
  }

  function renderArtifactDetail() {
    const pane = document.getElementById("artifact-detail");
    pane.textContent = "";
    const item = state.artifacts.find((x) => x.id === state.selectedArtifactId);
    if (!item) {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent =
        "左の一覧から Artifact を選択するか、「新規 Artifact」から登録してください。";
      pane.appendChild(p);
      return;
    }

    const header = document.createElement("div");
    header.className = "detail-header";

    const info = document.createElement("div");
    const h2 = document.createElement("h2");
    h2.textContent = item.title;
    info.appendChild(h2);

    const meta = document.createElement("div");
    meta.className = "item-meta";
    meta.appendChild(createRoleBadges(item.role_scopes || ["shared"]));
    const metaText = document.createElement("span");
    metaText.textContent =
      "ID: " +
      item.id +
      " / 種別: " +
      (item.artifact_kind || "doc") +
      " / 状態: " +
      item.status +
      " / 更新: " +
      formatDate(item.updated_at);
    meta.appendChild(metaText);
    info.appendChild(meta);

    const actions = document.createElement("div");
    actions.className = "detail-actions";
    if (item.artifact_kind === "pwa" && item.app_slug) {
      const launch = document.createElement("a");
      launch.className = "btn btn-primary";
      launch.href = "/apps/" + encodeURIComponent(item.app_slug) + "/";
      launch.textContent = "PWA を開く (/apps/" + item.app_slug + "/)";
      actions.appendChild(launch);
    }

    const detail = state.details.artifact[item.id];
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn";
    editBtn.textContent = "編集";
    // 本文と最新 version は単体取得結果にしかないため、読み込み完了まで編集させない
    editBtn.disabled = !detail;
    editBtn.addEventListener("click", () => openArtifactEditor(detail));
    actions.appendChild(editBtn);

    header.appendChild(info);
    header.appendChild(actions);
    pane.appendChild(header);

    if (
      detail &&
      item.artifact_kind !== "pwa" &&
      Array.isArray(detail.bundle_files) &&
      detail.bundle_files.length > 0
    ) {
      renderDocBundleViewer(pane, detail);
      return;
    }

    appendBodyOrLoading(pane, "artifact", item.id);
  }

  /* ---------------- doc バンドル閲覧（目次ツリー・Markdown・相対画像） ---------------- */

  function encodePathSegments(relPath) {
    return String(relPath)
      .split("/")
      .map((seg) => encodeURIComponent(seg))
      .join("/");
  }

  function docBundleAssetUrl(artifactId, relPath) {
    return "/apps/_docs/" + encodeURIComponent(artifactId) + "/" + encodePathSegments(relPath);
  }

  function splitFrontmatter(markdownText) {
    const src = typeof markdownText === "string" ? markdownText : "";
    const match = src.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
    if (!match) {
      return { frontmatter: null, body: src };
    }
    return {
      frontmatter: match[1],
      body: src.slice(match[0].length),
    };
  }

  function resolveRelativePath(currentFilePath, rawTarget) {
    const cleaned = String(rawTarget || "").split("#")[0].split("?")[0].trim();
    if (!cleaned) {
      return null;
    }
    let decoded = cleaned;
    try {
      decoded = decodeURIComponent(cleaned);
    } catch (_) {
      decoded = cleaned;
    }
    if (decoded.startsWith("/")) {
      return null;
    }
    const baseParts = String(currentFilePath || "").split("/");
    baseParts.pop();
    const stack = baseParts.filter(Boolean);
    const segments = decoded.split("/");
    for (let i = 0; i < segments.length; i += 1) {
      const seg = segments[i];
      if (!seg || seg === ".") {
        continue;
      }
      if (seg === "..") {
        if (stack.length === 0) {
          return null;
        }
        stack.pop();
      } else {
        stack.push(seg);
      }
    }
    return stack.join("/").normalize("NFC");
  }

  function resolveDocLinkTarget(currentFilePath, rawHref, mdPathSet) {
    const resolved = resolveRelativePath(currentFilePath, rawHref);
    if (resolved === null) {
      return null;
    }
    if (resolved && mdPathSet.has(resolved)) {
      return resolved;
    }
    // ディレクトリへの相対リンクは README.md / index.md を順に探す
    const prefix = resolved ? resolved + "/" : "";
    const candidates = [prefix + "README.md", prefix + "index.md"];
    for (let i = 0; i < candidates.length; i += 1) {
      if (mdPathSet.has(candidates[i])) {
        return candidates[i];
      }
    }
    return null;
  }

  function pickInitialDocFile(mdFiles) {
    const paths = mdFiles.map((f) => f.path);
    if (paths.includes("README.md")) {
      return "README.md";
    }
    if (paths.includes("index.md")) {
      return "index.md";
    }
    return paths[0] || null;
  }

  function buildDocFileTree(mdFiles) {
    const root = { name: "", dirs: {}, files: [] };
    mdFiles.forEach((file) => {
      const parts = file.path.split("/");
      let node = root;
      for (let i = 0; i < parts.length - 1; i += 1) {
        const dirName = parts[i];
        if (!node.dirs[dirName]) {
          node.dirs[dirName] = { name: dirName, dirs: {}, files: [] };
        }
        node = node.dirs[dirName];
      }
      node.files.push({ name: parts[parts.length - 1], path: file.path });
    });
    return root;
  }

  function renderDocTreeNode(node, selectedPath, onSelect, depth) {
    const list = document.createElement("ul");
    list.className = depth === 0 ? "doc-tree-list doc-tree-root" : "doc-tree-list";

    const dirNames = Object.keys(node.dirs).sort((a, b) => a.localeCompare(b, "ja"));
    dirNames.forEach((dirName) => {
      const li = document.createElement("li");
      li.className = "doc-tree-dir";
      const details = document.createElement("details");
      details.open = true;
      const summary = document.createElement("summary");
      summary.className = "doc-tree-dir-label";
      summary.textContent = dirName + "/";
      details.appendChild(summary);
      details.appendChild(
        renderDocTreeNode(node.dirs[dirName], selectedPath, onSelect, depth + 1)
      );
      li.appendChild(details);
      list.appendChild(li);
    });

    const sortedFiles = node.files
      .slice()
      .sort((a, b) => a.name.localeCompare(b.name, "ja"));
    sortedFiles.forEach((file) => {
      const li = document.createElement("li");
      li.className = "doc-tree-file";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className =
        "doc-tree-file-btn" + (file.path === selectedPath ? " selected" : "");
      btn.textContent = file.name;
      btn.title = file.path;
      btn.addEventListener("click", () => onSelect(file.path));
      li.appendChild(btn);
      list.appendChild(li);
    });

    return list;
  }

  async function loadDocBundleFile(artifactId, filePath) {
    const cacheKey = artifactId + "::" + filePath;
    if (
      Object.prototype.hasOwnProperty.call(state.docFileContents, cacheKey) ||
      state.docFileErrors[cacheKey] ||
      inflightDocFiles.has(cacheKey)
    ) {
      return;
    }
    const generation = detailsGeneration;
    inflightDocFiles.add(cacheKey);
    try {
      // CloudFront Signed Cookies 保護下の S3 から直接取得する
      const directRes = await fetch(docBundleAssetUrl(artifactId, filePath), {
        credentials: "same-origin",
        cache: "no-cache",
      });
      if (generation !== detailsGeneration) {
        return;
      }
      if (directRes.ok) {
        const text = await directRes.text();
        if (generation !== detailsGeneration) {
          return;
        }
        state.docFileContents[cacheKey] = text;
      } else if (directRes.status === 403 || directRes.status === 401) {
        // Signed Cookie 期限切れやローカル検証環境では API 経由取得へフォールバックする
        const apiRes = await window.AgentHubAuth.apiFetch(
          "/web/artifacts/" +
            encodeURIComponent(artifactId) +
            "/bundle/" +
            encodePathSegments(filePath)
        );
        if (generation !== detailsGeneration) {
          return;
        }
        state.docFileContents[cacheKey] = (apiRes && apiRes.content) || "";
      } else {
        throw new Error("HTTP " + directRes.status);
      }
    } catch (err) {
      if (await handleAuthError(err)) {
        return;
      }
      if (generation !== detailsGeneration) {
        return;
      }
      state.docFileErrors[cacheKey] =
        (err && err.message) || "ファイルの読み込みに失敗しました";
    } finally {
      if (generation === detailsGeneration) {
        inflightDocFiles.delete(cacheKey);
      }
    }
    if (state.selectedArtifactId === artifactId) {
      renderArtifactDetail();
    }
  }

  function renderDocMarkdownContent(container, markdownText, artifactId, currentPath, mdPathSet, onNavigate) {
    const parts = splitFrontmatter(markdownText);
    if (parts.frontmatter !== null) {
      const details = document.createElement("details");
      details.className = "doc-frontmatter";
      const summary = document.createElement("summary");
      summary.textContent = "Frontmatter";
      const pre = document.createElement("pre");
      pre.textContent = parts.frontmatter;
      details.appendChild(summary);
      details.appendChild(pre);
      container.appendChild(details);
    }

    // ブラウザが書き換え前の相対パス画像へ不要な 404 プリフェッチを行わないよう、
    // 不活性な template 内で src / href を解決してから DOM へ挿入する
    const tpl = document.createElement("template");
    tpl.innerHTML = renderMarkdownSafely(parts.body);
    const frag = tpl.content;

    // 相対パス画像を S3 (/apps/_docs/<id>/...) へ解決し、Signed Cookies 付きで表示する
    frag.querySelectorAll("img[src]").forEach((img) => {
      const rawSrc = (img.getAttribute("src") || "").trim();
      const lowerSrc = rawSrc.toLowerCase();
      if (
        !rawSrc ||
        lowerSrc.startsWith("http://") ||
        lowerSrc.startsWith("https://") ||
        lowerSrc.startsWith("data:") ||
        rawSrc.startsWith("/")
      ) {
        return;
      }
      const resolved = resolveRelativePath(currentPath, rawSrc);
      if (resolved) {
        img.setAttribute("src", docBundleAssetUrl(artifactId, resolved));
      } else {
        img.removeAttribute("src");
      }
    });

    // 外部リンクは新しいタブで開き、相対リンクは同一 Artifact 内のファイル移動にする
    frag.querySelectorAll("a[href]").forEach((anchor) => {
      const rawHref = (anchor.getAttribute("href") || "").trim();
      if (!rawHref || rawHref.startsWith("#")) {
        return;
      }
      const lowerHref = rawHref.toLowerCase();
      if (
        lowerHref.startsWith("http://") ||
        lowerHref.startsWith("https://") ||
        lowerHref.startsWith("mailto:")
      ) {
        anchor.setAttribute("target", "_blank");
        anchor.setAttribute("rel", "noopener noreferrer");
        return;
      }
      // 中クリック等で /apps/hub/<relpath> の 404 ページへ飛ばないよう href を "#" に置き換える
      anchor.setAttribute("href", "#");
      anchor.addEventListener("click", (ev) => {
        ev.preventDefault();
        const target = resolveDocLinkTarget(currentPath, rawHref, mdPathSet);
        if (target) {
          delete state.docLinkNotices[artifactId];
          onNavigate(target);
        } else {
          state.docLinkNotices[artifactId] =
            "リンク先のファイルが見つかりません: " + rawHref;
          renderArtifactDetail();
        }
      });
    });

    const mdDiv = document.createElement("div");
    mdDiv.className = "markdown-body";
    mdDiv.appendChild(frag);
    container.appendChild(mdDiv);
  }

  function renderDocBundleViewer(pane, detail) {
    const artifactId = detail.id;
    const allFiles = detail.bundle_files || [];
    const mdFiles = allFiles.filter((f) =>
      String(f.path || "").toLowerCase().endsWith(".md")
    );
    const assetCount = allFiles.length - mdFiles.length;

    if (detail.body_md && detail.body_md.trim()) {
      const overview = document.createElement("details");
      overview.className = "doc-overview";
      const summary = document.createElement("summary");
      summary.textContent = "Artifact 概要";
      overview.appendChild(summary);
      const overviewBody = document.createElement("div");
      overviewBody.className = "markdown-body";
      overviewBody.innerHTML = renderMarkdownSafely(detail.body_md);
      overview.appendChild(overviewBody);
      pane.appendChild(overview);
    }

    if (mdFiles.length === 0) {
      appendBodyOrLoading(pane, "artifact", artifactId);
      return;
    }

    const mdPathSet = new Set(mdFiles.map((f) => f.path));
    let selectedPath = state.selectedDocFiles[artifactId];
    if (!selectedPath || !mdPathSet.has(selectedPath)) {
      selectedPath = pickInitialDocFile(mdFiles);
      state.selectedDocFiles[artifactId] = selectedPath;
    }

    const viewer = document.createElement("div");
    viewer.className = "doc-bundle-viewer";

    const treePane = document.createElement("nav");
    treePane.className = "doc-tree-pane";
    treePane.setAttribute("aria-label", "ドキュメント目次");

    const treeHeader = document.createElement("div");
    treeHeader.className = "doc-tree-header";
    treeHeader.textContent =
      "目次 (" +
      mdFiles.length +
      " md" +
      (assetCount > 0 ? " / " + assetCount + " 画像" : "") +
      ")";
    treePane.appendChild(treeHeader);

    const contentPane = document.createElement("div");
    contentPane.className = "doc-content-pane";

    const selectFile = (nextPath) => {
      state.selectedDocFiles[artifactId] = nextPath;
      delete state.docLinkNotices[artifactId];
      renderArtifactDetail();
      // 狭い画面で縦並びのときはファイル選択後に本文先頭へ移動する
      const targetPane = document.querySelector("#artifact-detail .doc-content-pane");
      if (targetPane && window.innerWidth <= 820) {
        targetPane.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    };

    const tree = buildDocFileTree(mdFiles);
    treePane.appendChild(renderDocTreeNode(tree, selectedPath, selectFile, 0));

    const pathBar = document.createElement("div");
    pathBar.className = "doc-file-pathbar";
    pathBar.textContent = selectedPath;
    contentPane.appendChild(pathBar);

    const linkNotice = state.docLinkNotices[artifactId];
    if (linkNotice) {
      const notice = document.createElement("p");
      notice.className = "error-text doc-link-notice";
      notice.textContent = linkNotice;
      contentPane.appendChild(notice);
    }

    const cacheKey = artifactId + "::" + selectedPath;
    if (Object.prototype.hasOwnProperty.call(state.docFileContents, cacheKey)) {
      renderDocMarkdownContent(
        contentPane,
        state.docFileContents[cacheKey],
        artifactId,
        selectedPath,
        mdPathSet,
        selectFile
      );
    } else if (state.docFileErrors[cacheKey]) {
      const p = document.createElement("p");
      p.className = "error-text";
      p.textContent = "ファイルを読み込めませんでした: " + state.docFileErrors[cacheKey];
      contentPane.appendChild(p);
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn";
      retryBtn.textContent = "再試行";
      retryBtn.addEventListener("click", () => {
        delete state.docFileErrors[cacheKey];
        renderArtifactDetail();
      });
      contentPane.appendChild(retryBtn);
    } else {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent = "ファイルを読み込み中...";
      contentPane.appendChild(p);
      loadDocBundleFile(artifactId, selectedPath);
    }

    viewer.appendChild(treePane);
    viewer.appendChild(contentPane);
    pane.appendChild(viewer);
  }

  /* ---------------- Memory タブ ---------------- */

  function getFilteredMemories() {
    const q = state.memorySearch.trim().toLowerCase();
    return state.memories.filter((item) => {
      const scopes = item.role_scopes || [];
      if (state.memoryRoleFilter && !scopes.includes(state.memoryRoleFilter)) {
        return false;
      }
      if (state.memoryStatusFilter && item.status !== state.memoryStatusFilter) {
        return false;
      }
      if (q) {
        const haystack = [item.id, item.title, (item.tags || []).join(" ")]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) {
          return false;
        }
      }
      return true;
    });
  }

  function renderMemoryList() {
    const container = document.getElementById("memory-list");
    container.textContent = "";
    const filtered = getFilteredMemories();
    if (filtered.length === 0) {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent = "条件に一致する Memory がありません。";
      container.appendChild(p);
      return;
    }

    filtered.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className =
        "item-card" + (item.id === state.selectedMemoryId ? " selected" : "");
      btn.addEventListener("click", () => {
        state.selectedMemoryId = item.id;
        renderMemoryList();
        renderMemoryDetail();
      });

      const header = document.createElement("div");
      header.className = "item-card-header";
      const title = document.createElement("p");
      title.className = "item-title";
      title.textContent = item.title;
      header.appendChild(title);

      const ver = document.createElement("span");
      ver.className = "badge";
      ver.textContent = "v" + item.version;
      header.appendChild(ver);

      const meta = document.createElement("div");
      meta.className = "item-meta";
      meta.appendChild(createRoleBadges(item.role_scopes || []));
      const sub = document.createElement("span");
      sub.textContent = (item.tier || "on_demand") + " / " + item.status;
      meta.appendChild(sub);

      btn.appendChild(header);
      btn.appendChild(meta);
      container.appendChild(btn);
    });
  }

  function renderMemoryDetail() {
    const pane = document.getElementById("memory-detail");
    pane.textContent = "";
    const item = state.memories.find((x) => x.id === state.selectedMemoryId);
    if (!item) {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent =
        "左の一覧から Memory を選択するか、「新規 Memory」から作成してください。";
      pane.appendChild(p);
      return;
    }

    const header = document.createElement("div");
    header.className = "detail-header";

    const info = document.createElement("div");
    const h2 = document.createElement("h2");
    h2.textContent = item.title;
    info.appendChild(h2);

    const meta = document.createElement("div");
    meta.className = "item-meta";
    meta.appendChild(createRoleBadges(item.role_scopes || []));
    const metaText = document.createElement("span");
    metaText.textContent =
      "ID: " +
      item.id +
      " / v" +
      item.version +
      " / tier: " +
      (item.tier || "on_demand") +
      " / 更新: " +
      formatDate(item.updated_at);
    meta.appendChild(metaText);
    info.appendChild(meta);

    const actions = document.createElement("div");
    actions.className = "detail-actions";

    const historyBtn = document.createElement("button");
    historyBtn.type = "button";
    historyBtn.className = "btn";
    historyBtn.textContent = "履歴・ロールバック";
    historyBtn.addEventListener("click", () => openMemoryVersions(item));
    actions.appendChild(historyBtn);

    const detail = state.details.memory[item.id];
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-primary";
    editBtn.textContent = "編集";
    editBtn.disabled = !detail;
    editBtn.addEventListener("click", () => openMemoryEditor(detail));
    actions.appendChild(editBtn);

    header.appendChild(info);
    header.appendChild(actions);
    pane.appendChild(header);

    appendBodyOrLoading(pane, "memory", item.id);
  }

  /* ---------------- エディタモーダル ---------------- */

  function makeFieldGroup(labelText, inputEl) {
    const div = document.createElement("div");
    div.className = "field-group";
    const label = document.createElement("label");
    label.textContent = labelText;
    div.appendChild(label);
    div.appendChild(inputEl);
    return div;
  }

  function makeSelect(name, options, selectedValue) {
    const sel = document.createElement("select");
    sel.name = name;
    options.forEach((opt) => {
      const o = document.createElement("option");
      o.value = opt;
      o.textContent = opt;
      if (opt === selectedValue) {
        o.selected = true;
      }
      sel.appendChild(o);
    });
    return sel;
  }

  function makeRoleCheckboxes(selectedRoles) {
    const wrap = document.createElement("div");
    wrap.className = "checkbox-row";
    ALL_ROLES.forEach((role) => {
      const label = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.name = "role_scopes";
      cb.value = role;
      cb.checked = selectedRoles.includes(role);
      label.appendChild(cb);
      label.appendChild(document.createTextNode(role));
      wrap.appendChild(label);
    });
    return wrap;
  }

  function openArtifactEditor(existing) {
    const isEdit = Boolean(existing);
    state.editorContext = { kind: "artifact", isEdit: isEdit, existing: existing };

    document.getElementById("editor-title").textContent = isEdit
      ? "Artifact を編集"
      : "新規 Artifact を登録";
    const errEl = document.getElementById("editor-error");
    errEl.hidden = true;

    const fields = document.getElementById("editor-fields");
    fields.textContent = "";

    const idInput = document.createElement("input");
    idInput.type = "text";
    idInput.name = "id";
    idInput.required = true;
    idInput.placeholder = "例: art-20261211-001";
    idInput.value = isEdit ? existing.id : "";
    idInput.disabled = isEdit;
    fields.appendChild(makeFieldGroup("ID", idInput));

    const titleInput = document.createElement("input");
    titleInput.type = "text";
    titleInput.name = "title";
    titleInput.required = true;
    titleInput.value = isEdit ? existing.title : "";
    fields.appendChild(makeFieldGroup("タイトル", titleInput));

    const row = document.createElement("div");
    row.className = "field-row";
    row.appendChild(
      makeFieldGroup(
        "種別",
        makeSelect("artifact_kind", ["pwa", "doc"], isEdit ? existing.artifact_kind : "doc")
      )
    );
    row.appendChild(
      makeFieldGroup(
        "ステータス",
        makeSelect("status", ["active", "draft", "archived"], isEdit ? existing.status : "active")
      )
    );
    row.appendChild(
      makeFieldGroup(
        "機密レベル",
        makeSelect(
          "sensitivity",
          ["private_cloud", "public"],
          isEdit ? existing.sensitivity : "private_cloud"
        )
      )
    );
    fields.appendChild(row);

    const slugInput = document.createElement("input");
    slugInput.type = "text";
    slugInput.name = "app_slug";
    slugInput.placeholder = "pwa 時は必須（例: hub, my-tool）";
    slugInput.value = isEdit && existing.app_slug ? existing.app_slug : "";
    fields.appendChild(makeFieldGroup("app_slug（PWA 時）", slugInput));

    fields.appendChild(
      makeFieldGroup(
        "ロール可視性（role_scopes）",
        makeRoleCheckboxes(isEdit ? existing.role_scopes || ["shared"] : ["shared"])
      )
    );

    const tagsInput = document.createElement("input");
    tagsInput.type = "text";
    tagsInput.name = "tags";
    tagsInput.placeholder = "カンマ区切り（例: pwa, hub）";
    tagsInput.value = isEdit ? (existing.tags || []).join(", ") : "";
    fields.appendChild(makeFieldGroup("タグ", tagsInput));

    const bodyArea = document.createElement("textarea");
    bodyArea.name = "body_md";
    bodyArea.value = isEdit ? existing.body_md || "" : "";
    fields.appendChild(makeFieldGroup("本文（Markdown）", bodyArea));

    document.getElementById("editor-dialog").showModal();
  }

  function openMemoryEditor(existing) {
    const isEdit = Boolean(existing);
    state.editorContext = { kind: "memory", isEdit: isEdit, existing: existing };

    document.getElementById("editor-title").textContent = isEdit
      ? "Memory を編集 (v" + existing.version + ")"
      : "新規 Memory を作成";
    const errEl = document.getElementById("editor-error");
    errEl.hidden = true;

    const fields = document.getElementById("editor-fields");
    fields.textContent = "";

    const idInput = document.createElement("input");
    idInput.type = "text";
    idInput.name = "id";
    idInput.required = true;
    idInput.placeholder = "例: mem-profile-001";
    idInput.value = isEdit ? existing.id : "";
    idInput.disabled = isEdit;
    fields.appendChild(makeFieldGroup("ID", idInput));

    const titleInput = document.createElement("input");
    titleInput.type = "text";
    titleInput.name = "title";
    titleInput.required = true;
    titleInput.value = isEdit ? existing.title : "";
    fields.appendChild(makeFieldGroup("タイトル", titleInput));

    const row = document.createElement("div");
    row.className = "field-row";
    row.appendChild(
      makeFieldGroup(
        "tier",
        makeSelect("tier", ["core", "on_demand"], isEdit ? existing.tier : "on_demand")
      )
    );
    row.appendChild(
      makeFieldGroup(
        "ステータス",
        makeSelect("status", ["active", "draft", "archived"], isEdit ? existing.status : "active")
      )
    );
    row.appendChild(
      makeFieldGroup(
        "機密レベル",
        makeSelect(
          "sensitivity",
          ["private_cloud", "public"],
          isEdit ? existing.sensitivity : "private_cloud"
        )
      )
    );
    fields.appendChild(row);

    fields.appendChild(
      makeFieldGroup(
        "ロール可視性（role_scopes）",
        makeRoleCheckboxes(isEdit ? existing.role_scopes || ["shared"] : ["shared"])
      )
    );

    const tagsInput = document.createElement("input");
    tagsInput.type = "text";
    tagsInput.name = "tags";
    tagsInput.placeholder = "カンマ区切り（例: memory, policy）";
    tagsInput.value = isEdit ? (existing.tags || []).join(", ") : "";
    fields.appendChild(makeFieldGroup("タグ", tagsInput));

    const bodyArea = document.createElement("textarea");
    bodyArea.name = "body_md";
    bodyArea.value = isEdit ? existing.body_md || "" : "";
    fields.appendChild(makeFieldGroup("本文（Markdown）", bodyArea));

    document.getElementById("editor-dialog").showModal();
  }

  async function submitEditor(event) {
    event.preventDefault();
    const ctx = state.editorContext;
    if (!ctx) {
      return;
    }

    const form = document.getElementById("editor-form");
    const errEl = document.getElementById("editor-error");
    errEl.hidden = true;

    const fd = new FormData(form);
    const roleScopes = fd.getAll("role_scopes");
    if (roleScopes.length === 0) {
      errEl.textContent = "role_scopes を 1 つ以上選択してください。";
      errEl.hidden = false;
      return;
    }

    const tags = String(fd.get("tags") || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    try {
      if (ctx.kind === "artifact") {
        const payload = {
          title: String(fd.get("title") || "").trim(),
          author_agent: "user",
          status: String(fd.get("status")),
          sensitivity: String(fd.get("sensitivity")),
          role_scopes: roleScopes,
          artifact_kind: String(fd.get("artifact_kind")),
          tags: tags,
          body_md: String(fd.get("body_md") || ""),
        };
        const slug = String(fd.get("app_slug") || "").trim();
        if (slug) {
          payload.app_slug = slug;
        } else if (ctx.isEdit) {
          // 編集時に空欄にされた場合は既存の app_slug を明示的に解除する
          payload.app_slug = null;
        }
        if (ctx.isEdit) {
          // version 導入前の Artifact は version を持たないため、API と同じく 1 とみなす
          payload.expected_version = ctx.existing.version || 1;
          const res = await window.AgentHubAuth.apiFetch(
            "/web/artifacts/" + encodeURIComponent(ctx.existing.id),
            { method: "PUT", body: payload }
          );
          state.selectedArtifactId = res.item.id;
          showToast("Artifact を更新しました");
        } else {
          payload.id = String(fd.get("id") || "").trim();
          const res = await window.AgentHubAuth.apiFetch("/web/artifacts", {
            method: "POST",
            body: payload,
          });
          state.selectedArtifactId = res.item.id;
          showToast("Artifact を登録しました");
        }
      } else {
        const payload = {
          title: String(fd.get("title") || "").trim(),
          author_agent: "user",
          status: String(fd.get("status")),
          sensitivity: String(fd.get("sensitivity")),
          role_scopes: roleScopes,
          tier: String(fd.get("tier")),
          tags: tags,
          body_md: String(fd.get("body_md") || ""),
        };
        if (ctx.isEdit) {
          payload.expected_version = ctx.existing.version;
          const res = await window.AgentHubAuth.apiFetch(
            "/web/memories/" + encodeURIComponent(ctx.existing.id),
            { method: "PUT", body: payload }
          );
          state.selectedMemoryId = res.item.id;
          showToast("Memory を v" + res.item.version + " へ更新しました");
        } else {
          payload.id = String(fd.get("id") || "").trim();
          const res = await window.AgentHubAuth.apiFetch("/web/memories", {
            method: "POST",
            body: payload,
          });
          state.selectedMemoryId = res.item.id;
          showToast("Memory を作成しました");
        }
      }

      document.getElementById("editor-dialog").close();
      await loadAllData();
    } catch (err) {
      if (await handleAuthError(err)) {
        document.getElementById("editor-dialog").close();
        return;
      }
      errEl.textContent =
        err.status === 409
          ? "他の更新と競合しました（409）。一度閉じて「再読込」後に再編集してください。"
          : err.message || "保存に失敗しました";
      errEl.hidden = false;
    }
  }

  /* ---------------- 更新履歴・非破壊ロールバック ---------------- */

  async function openMemoryVersions(memoryItem) {
    const dialog = document.getElementById("versions-dialog");
    const body = document.getElementById("versions-body");
    document.getElementById("versions-title").textContent =
      "更新履歴: " + memoryItem.title + "（現在 v" + memoryItem.version + "）";
    body.textContent = "読み込み中...";
    dialog.showModal();

    try {
      const res = await window.AgentHubAuth.apiFetch(
        "/web/memories/" + encodeURIComponent(memoryItem.id) + "/versions"
      );
      const versions = (res && res.items) || [];
      body.textContent = "";

      if (versions.length === 0) {
        const p = document.createElement("p");
        p.className = "empty-hint";
        p.textContent = "退避された過去バージョンはまだありません。";
        body.appendChild(p);
        return;
      }

      versions.forEach((ver) => {
        const card = document.createElement("div");
        card.className = "version-card";

        const head = document.createElement("div");
        head.className = "version-card-header";

        const label = document.createElement("strong");
        label.textContent =
          "v" + ver.version + " — 退避日時: " + formatDate(ver.archived_at || ver.updated_at);
        head.appendChild(label);

        const rbBtn = document.createElement("button");
        rbBtn.type = "button";
        rbBtn.className = "btn btn-primary";
        rbBtn.textContent = "v" + ver.version + " を新版として復元";
        rbBtn.addEventListener("click", async () => {
          try {
            const restored = await window.AgentHubAuth.apiFetch(
              "/web/memories/" + encodeURIComponent(memoryItem.id) + "/rollback",
              {
                method: "POST",
                body: {
                  target_version: ver.version,
                  expected_version: memoryItem.version,
                },
              }
            );
            dialog.close();
            showToast(
              "v" +
                ver.version +
                " を v" +
                restored.item.version +
                " として非破壊ロールバックしました"
            );
            await loadAllData();
          } catch (err) {
            if (!(await handleAuthError(err))) {
              showToast(err.message || "ロールバックに失敗しました", true);
            }
          }
        });
        head.appendChild(rbBtn);

        const preview = document.createElement("div");
        preview.className = "markdown-body";
        preview.innerHTML = renderMarkdownSafely(ver.body_md || "");

        card.appendChild(head);
        card.appendChild(preview);
        body.appendChild(card);
      });
    } catch (err) {
      if (await handleAuthError(err)) {
        dialog.close();
        return;
      }
      body.textContent = err.message || "履歴の読み込みに失敗しました";
    }
  }

  /* ---------------- 権限タブ ---------------- */

  function updatePendingBadge() {
    const count = state.permissionRequests.filter((r) => r.status === "pending").length;
    const badge = document.getElementById("pending-perm-badge");
    badge.textContent = String(count);
    badge.hidden = count === 0;
  }

  function formatStatusLabel(status) {
    if (status === "pending") {
      return "承認待ち";
    }
    if (status === "approved") {
      return "承認済み";
    }
    if (status === "rejected") {
      return "却下済み";
    }
    return status || "-";
  }

  function renderPermissionsTab() {
    const hintEl = document.getElementById("perm-cache-hint");
    const mins = Math.max(1, Math.ceil((state.cacheTtlSeconds || 360) / 60));
    hintEl.textContent =
      "承認・変更は SSM へ即時反映され、エージェントには最大約 " +
      mins +
      " 分以内に反映されます。";
    renderPermissionRequests();
    renderAgentPermissions();
  }

  function renderPermissionRequests() {
    const container = document.getElementById("perm-request-list");
    container.innerHTML = "";

    if (state.permissionsError && state.permissionRequests.length === 0) {
      const p = document.createElement("p");
      p.className = "error-text";
      p.textContent = "権限リクエストを読み込めませんでした: " + state.permissionsError;
      container.appendChild(p);
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn";
      retryBtn.textContent = "再試行";
      retryBtn.addEventListener("click", () => {
        loadPermissionsData();
      });
      container.appendChild(retryBtn);
      return;
    }

    const filtered = state.permissionRequests.filter((req) => {
      if (!state.permStatusFilter) {
        return true;
      }
      return req.status === state.permStatusFilter;
    });

    if (filtered.length === 0) {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent =
        state.permStatusFilter === "pending"
          ? "現在、承認待ちの権限リクエストはありません。"
          : "条件に一致する権限リクエストがありません。";
      container.appendChild(p);
      return;
    }

    filtered.forEach((req) => {
      const card = document.createElement("article");
      card.className = "perm-card";

      const head = document.createElement("div");
      head.className = "perm-card-head";

      const titleDiv = document.createElement("div");
      titleDiv.className = "perm-card-title";
      const agentSpan = document.createElement("span");
      agentSpan.textContent = req.agent_name;
      const arrowSpan = document.createElement("span");
      arrowSpan.className = "muted-hint";
      arrowSpan.textContent = "→";
      const slugCode = document.createElement("code");
      slugCode.textContent = req.app_slug;
      titleDiv.appendChild(agentSpan);
      titleDiv.appendChild(arrowSpan);
      titleDiv.appendChild(slugCode);
      head.appendChild(titleDiv);

      const statusBadge = document.createElement("span");
      statusBadge.className = "badge badge-status-" + (req.status || "pending");
      statusBadge.textContent = formatStatusLabel(req.status);
      head.appendChild(statusBadge);
      card.appendChild(head);

      const permRow = document.createElement("div");
      permRow.className = "chip-list";
      const displayPerms =
        req.status === "approved" && Array.isArray(req.approved_permissions)
          ? req.approved_permissions
          : req.permissions || [];
      displayPerms.forEach((perm) => {
        const b = document.createElement("span");
        b.className = "badge";
        b.textContent = perm;
        permRow.appendChild(b);
      });
      card.appendChild(permRow);

      if (req.reason) {
        const reasonEl = document.createElement("p");
        reasonEl.className = "perm-reason";
        reasonEl.textContent = req.reason;
        card.appendChild(reasonEl);
      }

      const meta = document.createElement("div");
      meta.className = "perm-meta";
      meta.textContent =
        "ID: " +
        req.id +
        " / 申請: " +
        formatDate(req.created_at) +
        (req.reviewed_at ? " / 処理: " + formatDate(req.reviewed_at) : "");
      card.appendChild(meta);

      if (req.review_note) {
        const noteP = document.createElement("p");
        noteP.className = "muted-hint";
        noteP.textContent = "メモ: " + req.review_note;
        card.appendChild(noteP);
      }

      if (req.status === "pending") {
        const actions = document.createElement("div");
        actions.className = "perm-actions";

        const cbRow = document.createElement("div");
        cbRow.className = "checkbox-row";
        const requestedSet = new Set(req.permissions || ["allowed_apps"]);
        const checkboxes = [];
        ALL_APP_PERMS.forEach((permDef) => {
          const label = document.createElement("label");
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.value = permDef.key;
          cb.checked = requestedSet.has(permDef.key);
          checkboxes.push(cb);
          label.appendChild(cb);
          label.appendChild(document.createTextNode(permDef.label));
          cbRow.appendChild(label);
        });
        actions.appendChild(cbRow);

        const actionRow = document.createElement("div");
        actionRow.className = "perm-action-row";

        const noteInput = document.createElement("input");
        noteInput.type = "text";
        noteInput.className = "perm-note-input";
        noteInput.placeholder = "承認・却下メモ（任意）";
        noteInput.setAttribute("aria-label", "承認・却下メモ");

        const approveBtn = document.createElement("button");
        approveBtn.type = "button";
        approveBtn.className = "btn btn-primary";
        approveBtn.textContent = "承認して SSM 更新";

        const rejectBtn = document.createElement("button");
        rejectBtn.type = "button";
        rejectBtn.className = "btn btn-danger";
        rejectBtn.textContent = "却下";

        approveBtn.addEventListener("click", async () => {
          const selected = checkboxes.filter((c) => c.checked).map((c) => c.value);
          if (selected.length === 0) {
            showToast("承認する権限を 1 つ以上選択してください", true);
            return;
          }
          approveBtn.disabled = true;
          rejectBtn.disabled = true;
          let approvedRes = null;
          try {
            approvedRes = await window.AgentHubAuth.apiFetch(
              "/web/permission-requests/" + encodeURIComponent(req.id) + "/approve",
              {
                method: "POST",
                body: JSON.stringify({
                  permissions: selected,
                  review_note: noteInput.value.trim(),
                }),
              }
            );
          } catch (err) {
            if (!(await handleAuthError(err))) {
              showToast(err.message || "承認に失敗しました", true);
            }
            approveBtn.disabled = false;
            rejectBtn.disabled = false;
            return;
          }

          const ttl =
            (approvedRes && approvedRes.cache_ttl_seconds) || state.cacheTtlSeconds || 360;
          const reloaded = await loadPermissionsData();
          if (reloaded) {
            showToast(
              req.agent_name +
                " へ " +
                req.app_slug +
                " を承認しました（最大約 " +
                Math.max(1, Math.ceil(ttl / 60)) +
                " 分で反映）",
              false
            );
          } else {
            showToast(
              "承認は完了しましたが、画面の再読込に失敗しました。再読込ボタンを押してください。",
              true
            );
            approveBtn.disabled = false;
            rejectBtn.disabled = false;
          }
        });

        rejectBtn.addEventListener("click", async () => {
          approveBtn.disabled = true;
          rejectBtn.disabled = true;
          try {
            await window.AgentHubAuth.apiFetch(
              "/web/permission-requests/" + encodeURIComponent(req.id) + "/reject",
              {
                method: "POST",
                body: JSON.stringify({
                  review_note: noteInput.value.trim(),
                }),
              }
            );
          } catch (err) {
            if (!(await handleAuthError(err))) {
              showToast(err.message || "却下に失敗しました", true);
            }
            approveBtn.disabled = false;
            rejectBtn.disabled = false;
            return;
          }

          const reloaded = await loadPermissionsData();
          if (reloaded) {
            showToast("リクエストを却下しました", false);
          } else {
            showToast(
              "却下は完了しましたが、画面の再読込に失敗しました。再読込ボタンを押してください。",
              true
            );
            approveBtn.disabled = false;
            rejectBtn.disabled = false;
          }
        });

        actionRow.appendChild(noteInput);
        actionRow.appendChild(approveBtn);
        actionRow.appendChild(rejectBtn);
        actions.appendChild(actionRow);
        card.appendChild(actions);
      }

      container.appendChild(card);
    });
  }

  async function saveAgentApps(agentName, payload, successMessage) {
    try {
      await window.AgentHubAuth.apiFetch(
        "/web/agents/" + encodeURIComponent(agentName) + "/apps",
        {
          method: "PUT",
          body: JSON.stringify(payload),
        }
      );
    } catch (err) {
      if (!(await handleAuthError(err))) {
        showToast(err.message || "エージェント権限の更新に失敗しました", true);
      }
      return false;
    }

    const reloaded = await loadPermissionsData();
    if (reloaded) {
      showToast(successMessage, false);
    } else {
      showToast(
        "権限は更新しましたが、画面の再読込に失敗しました。再読込ボタンを押してください。",
        true
      );
    }
    return true;
  }

  function setCardControlsDisabled(card, disabled) {
    card.querySelectorAll("button, input, select").forEach((el) => {
      el.disabled = disabled;
    });
  }

  function renderAgentPermissions() {
    const container = document.getElementById("agent-perms-list");
    container.innerHTML = "";

    if (state.permissionsError && state.agents.length === 0) {
      const p = document.createElement("p");
      p.className = "error-text";
      p.textContent = "エージェント権限を読み込めませんでした: " + state.permissionsError;
      container.appendChild(p);
      return;
    }

    if (state.agents.length === 0) {
      const p = document.createElement("p");
      p.className = "empty-hint";
      p.textContent = "SSM に登録されたエージェントがありません。";
      container.appendChild(p);
      return;
    }

    state.agents.forEach((agent) => {
      const card = document.createElement("article");
      card.className = "agent-card";

      const head = document.createElement("div");
      head.className = "agent-card-head";
      const nameEl = document.createElement("strong");
      nameEl.textContent = agent.name;
      const rolesDiv = document.createElement("div");
      rolesDiv.className = "chip-list";
      rolesDiv.appendChild(createRoleBadges(agent.allowed_roles || []));
      head.appendChild(nameEl);
      head.appendChild(rolesDiv);
      card.appendChild(head);

      ALL_APP_PERMS.forEach((permDef) => {
        const group = document.createElement("div");
        group.className = "agent-perm-group";
        const label = document.createElement("span");
        label.className = "agent-perm-label";
        label.textContent = permDef.label;
        group.appendChild(label);

        const list = Array.isArray(agent[permDef.key]) ? agent[permDef.key] : [];
        const chips = document.createElement("div");
        chips.className = "chip-list";
        if (list.length === 0) {
          const none = document.createElement("span");
          none.className = "muted-hint";
          none.textContent = "なし";
          chips.appendChild(none);
        } else {
          list.forEach((slug) => {
            const chip = document.createElement("span");
            chip.className = "app-chip";
            chip.appendChild(document.createTextNode(slug));

            const rmBtn = document.createElement("button");
            rmBtn.type = "button";
            rmBtn.className = "app-chip-remove";
            rmBtn.textContent = "×";
            rmBtn.setAttribute("aria-label", slug + " を取消");
            rmBtn.addEventListener("click", async () => {
              const ok = window.confirm(
                agent.name +
                  " の " +
                  permDef.key +
                  " から '" +
                  slug +
                  "' を取り消しますか？"
              );
              if (!ok) {
                return;
              }
              // 通信中に別チップが連打されて古い配列で上書きされるのを防ぐ
              setCardControlsDisabled(card, true);
              const nextList = list.filter((s) => s !== slug);
              const payload = {};
              payload[permDef.key] = nextList;
              const saved = await saveAgentApps(
                agent.name,
                payload,
                agent.name + " の " + permDef.key + " から " + slug + " を取り消しました"
              );
              if (!saved) {
                setCardControlsDisabled(card, false);
              }
            });
            chip.appendChild(rmBtn);
            chips.appendChild(chip);
          });
        }
        group.appendChild(chips);
        card.appendChild(group);
      });

      const addForm = document.createElement("form");
      addForm.className = "agent-add-form";
      const permSelect = document.createElement("select");
      permSelect.setAttribute("aria-label", "追加する権限種別");
      ALL_APP_PERMS.forEach((permDef) => {
        const opt = document.createElement("option");
        opt.value = permDef.key;
        opt.textContent = permDef.key;
        permSelect.appendChild(opt);
      });
      const slugInput = document.createElement("input");
      slugInput.type = "text";
      slugInput.placeholder = "app-slug または *";
      slugInput.setAttribute("aria-label", "追加するアプリスラッグ");
      const addBtn = document.createElement("button");
      addBtn.type = "submit";
      addBtn.className = "btn";
      addBtn.textContent = "追加";
      addForm.appendChild(permSelect);
      addForm.appendChild(slugInput);
      addForm.appendChild(addBtn);

      addForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const slug = slugInput.value.trim();
        if (!slug) {
          return;
        }
        const permKey = permSelect.value;
        const currentList = Array.isArray(agent[permKey]) ? agent[permKey] : [];
        if (currentList.includes(slug)) {
          showToast("すでに付与されています", true);
          return;
        }
        setCardControlsDisabled(card, true);
        const payload = {};
        payload[permKey] = [...currentList, slug];
        const saved = await saveAgentApps(
          agent.name,
          payload,
          agent.name + " の " + permKey + " に " + slug + " を追加しました"
        );
        if (saved) {
          slugInput.value = "";
        } else {
          setCardControlsDisabled(card, false);
        }
      });

      card.appendChild(addForm);
      container.appendChild(card);
    });
  }

  /* ---------------- 初期化・イベント登録 ---------------- */

  function bindEvents() {
    document
      .getElementById("tab-btn-artifacts")
      .addEventListener("click", () => switchTab("artifacts"));
    document
      .getElementById("tab-btn-memories")
      .addEventListener("click", () => switchTab("memories"));
    document
      .getElementById("tab-btn-permissions")
      .addEventListener("click", () => switchTab("permissions"));

    document.getElementById("perm-status-pills").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-status]");
      if (!btn) {
        return;
      }
      state.permStatusFilter = btn.getAttribute("data-status") || "";
      document
        .querySelectorAll("#perm-status-pills .pill")
        .forEach((p) => p.classList.toggle("active", p === btn));
      renderPermissionRequests();
    });

    const triggerLogin = () =>
      window.AgentHubAuth.login("/apps/hub/").catch((err) =>
        showToast(err.message || "ログイン開始に失敗しました", true)
      );
    document.getElementById("btn-login").addEventListener("click", triggerLogin);
    document.getElementById("btn-gate-login").addEventListener("click", triggerLogin);
    document.getElementById("btn-logout").addEventListener("click", () =>
      window.AgentHubAuth.logout().catch((err) =>
        showToast(err.message || "ログアウトに失敗しました", true)
      )
    );
    document.getElementById("btn-refresh").addEventListener("click", loadAllData);
    const pushBtn = document.getElementById("btn-push-toggle");
    if (pushBtn) {
      pushBtn.addEventListener("click", togglePushSubscription);
    }

    document.getElementById("artifact-role-filter").addEventListener("change", (e) => {
      state.artifactRoleFilter = e.target.value;
      renderArtifactList();
    });
    document.getElementById("artifact-kind-filter").addEventListener("change", (e) => {
      state.artifactKindFilter = e.target.value;
      renderArtifactList();
    });
    document.getElementById("artifact-search").addEventListener("input", (e) => {
      state.artifactSearch = e.target.value;
      renderArtifactList();
    });
    document
      .getElementById("btn-new-artifact")
      .addEventListener("click", () => openArtifactEditor(null));

    document.getElementById("memory-role-pills").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-role]");
      if (!btn) {
        return;
      }
      state.memoryRoleFilter = btn.getAttribute("data-role") || "";
      document
        .querySelectorAll("#memory-role-pills .pill")
        .forEach((p) => p.classList.toggle("active", p === btn));
      renderMemoryList();
    });
    document.getElementById("memory-status-filter").addEventListener("change", (e) => {
      state.memoryStatusFilter = e.target.value;
      renderMemoryList();
    });
    document.getElementById("memory-search").addEventListener("input", (e) => {
      state.memorySearch = e.target.value;
      renderMemoryList();
    });
    document
      .getElementById("btn-new-memory")
      .addEventListener("click", () => openMemoryEditor(null));

    document.getElementById("editor-form").addEventListener("submit", submitEditor);
    const closeEditor = () => document.getElementById("editor-dialog").close();
    document.getElementById("btn-editor-close").addEventListener("click", closeEditor);
    document.getElementById("btn-editor-cancel").addEventListener("click", closeEditor);

    const closeVersions = () => document.getElementById("versions-dialog").close();
    document.getElementById("btn-versions-close").addEventListener("click", closeVersions);
    document.getElementById("btn-versions-done").addEventListener("click", closeVersions);
  }

  let pushSubscribed = false;

  function updatePushButtonUi(status) {
    const btn = document.getElementById("btn-push-toggle");
    if (!btn) {
      return;
    }
    if (!status || !status.supported) {
      pushSubscribed = false;
      btn.textContent = "通知: 非対応";
      btn.disabled = true;
      btn.classList.remove("btn-push-on");
      btn.setAttribute("aria-pressed", "false");
      btn.title = "このブラウザ環境ではプッシュ通知を利用できません";
      return;
    }
    if (status.permission === "denied") {
      pushSubscribed = false;
      btn.textContent = "通知: 拒否";
      btn.disabled = false;
      btn.classList.remove("btn-push-on");
      btn.setAttribute("aria-pressed", "false");
      btn.title = "ブラウザのサイト設定で通知が拒否されています";
      return;
    }
    pushSubscribed = Boolean(status.subscribed);
    btn.disabled = false;
    btn.textContent = pushSubscribed ? "通知: ON" : "通知: OFF";
    btn.classList.toggle("btn-push-on", pushSubscribed);
    btn.setAttribute("aria-pressed", String(pushSubscribed));
    btn.title = pushSubscribed
      ? "クリックして agent-hub のプッシュ通知を OFF にします"
      : "クリックして agent-hub のプッシュ通知を ON にします";
  }

  async function refreshPushStatus() {
    if (!window.AgentHubPush) {
      updatePushButtonUi({ supported: false });
      return;
    }
    try {
      const status = await window.AgentHubPush.getStatus("hub");
      updatePushButtonUi(status);
    } catch (_) {
      updatePushButtonUi({ supported: false });
    }
  }

  async function togglePushSubscription() {
    const btn = document.getElementById("btn-push-toggle");
    if (!btn || !window.AgentHubPush) {
      return;
    }
    btn.disabled = true;
    try {
      if (pushSubscribed) {
        const nextStatus = await window.AgentHubPush.unsubscribe("hub");
        updatePushButtonUi(nextStatus);
        if (nextStatus && nextStatus.warning) {
          showToast(nextStatus.warning, true);
        } else {
          showToast("プッシュ通知を OFF にしました", false);
        }
      } else {
        const nextStatus = await window.AgentHubPush.subscribe("hub");
        updatePushButtonUi(nextStatus);
        showToast("プッシュ通知を ON にしました", false);
      }
    } catch (err) {
      if (await handleAuthError(err)) {
        return;
      }
      showToast((err && err.message) || "通知設定の変更に失敗しました", true);
      await refreshPushStatus();
    }
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      return navigator.serviceWorker
        .register("/apps/hub/sw.js", { scope: "/apps/hub/" })
        .catch(() => undefined);
    }
    return Promise.resolve();
  }

  async function init() {
    bindEvents();
    const swPromise = registerServiceWorker();

    const token = await window.AgentHubAuth.getValidAccessToken().catch(() => null);
    if (!token) {
      setAuthView(false);
      return;
    }
    setAuthView(true);
    const pushInitPromise = (async () => {
      await swPromise;
      if (window.AgentHubPush) {
        await window.AgentHubPush.syncSubscription("hub").catch(() => undefined);
      }
      await refreshPushStatus();
    })();
    await Promise.all([loadAllData(), pushInitPromise]);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
