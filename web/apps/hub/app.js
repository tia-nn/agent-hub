/* agent-hub 管理画面 Artifact PWA（Artifacts / Memory 2タブ構成） */
(function () {
  "use strict";

  const ALL_ROLES = ["shared", "secretary", "uncensored"];

  const state = {
    activeTab: "artifacts",
    artifacts: [],
    memories: [],
    selectedArtifactId: null,
    selectedMemoryId: null,
    artifactRoleFilter: "",
    artifactKindFilter: "",
    artifactSearch: "",
    memoryRoleFilter: "",
    memoryStatusFilter: "",
    memorySearch: "",
    editorContext: null,
    // 一覧 API は本文（body_md）を返さないため、詳細表示・編集用の単体取得結果を ID ごとに保持する
    details: { artifact: {}, memory: {} },
    // 単体取得に失敗した ID ごとのエラーメッセージ（「読み込み中」のまま止めず、再試行を出すため）
    detailErrors: { artifact: {}, memory: {} },
  };

  const LIST_PAGE_LIMIT = 100;
  const inflightDetails = new Set();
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
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    const isArt = tabName === "artifacts";
    document.getElementById("panel-artifacts").hidden = !isArt;
    document.getElementById("panel-memories").hidden = isArt;

    const btnArt = document.getElementById("tab-btn-artifacts");
    const btnMem = document.getElementById("tab-btn-memories");
    btnArt.classList.toggle("active", isArt);
    btnArt.setAttribute("aria-selected", String(isArt));
    btnMem.classList.toggle("active", !isArt);
    btnMem.setAttribute("aria-selected", String(!isArt));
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

  async function loadAllData() {
    try {
      const [artifacts, memories] = await Promise.all([
        fetchAllPages("/web/artifacts"),
        fetchAllPages("/web/memories"),
      ]);
      state.artifacts = artifacts;
      state.memories = memories;
      state.details = { artifact: {}, memory: {} };
      state.detailErrors = { artifact: {}, memory: {} };
      detailsGeneration += 1;
      inflightDetails.clear();
      renderArtifactList();
      renderArtifactDetail();
      renderMemoryList();
      renderMemoryDetail();
    } catch (err) {
      if (!(await handleAuthError(err))) {
        showToast(err.message || "データの読み込みに失敗しました", true);
      }
    }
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

    appendBodyOrLoading(pane, "artifact", item.id);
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

  /* ---------------- 初期化・イベント登録 ---------------- */

  function bindEvents() {
    document
      .getElementById("tab-btn-artifacts")
      .addEventListener("click", () => switchTab("artifacts"));
    document
      .getElementById("tab-btn-memories")
      .addEventListener("click", () => switchTab("memories"));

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

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker
        .register("/apps/hub/sw.js", { scope: "/apps/hub/" })
        .catch(() => undefined);
    }
  }

  async function init() {
    bindEvents();
    registerServiceWorker();

    const token = await window.AgentHubAuth.getValidAccessToken().catch(() => null);
    if (!token) {
      setAuthView(false);
      return;
    }
    setAuthView(true);
    await loadAllData();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
