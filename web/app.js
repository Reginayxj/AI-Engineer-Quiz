/* Keepstack single-page client. Vanilla JS, no build step. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const state = { token: localStorage.getItem("keepstack_token"), user: null,
  media: "", collection: "", include: new Set(), exclude: new Set() };

// ---------- API helper ----------
async function api(path, opts = {}) {
  const headers = opts.headers || {};
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  if (opts.json) { opts.method ??= "POST"; headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const token = state.token;
  const res = await fetch(path, { ...opts, headers });
  if (token !== state.token || opts.signal?.aborted) throw new Error("Stale response");
  if (res.status === 401) { logout(); throw new Error("unauthorised"); }
  if (!res.ok) { const t = await res.text(); throw new Error(t || res.statusText); }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res;
}

let toastTimer;
function toast(msg, kind = "ok") {
  const t = $("#toast"); t.textContent = msg; t.className = "toast " + kind;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 2600);
}
const fmtBytes = (b) => { if (!b) return "0 B"; const u = ["B","KB","MB","GB","TB"]; const i = Math.floor(Math.log(b)/Math.log(1024)); return (b/Math.pow(1024,i)).toFixed(i?1:0)+" "+u[i]; };
const esc = (s) => (s ?? "").toString().replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

// ---------- auth ----------
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/api/auth/login", { json: { username: $("#login-user").value, password: $("#login-pass").value } });
    state.token = r.token; localStorage.setItem("keepstack_token", r.token);
    state.user = r.user; enterApp();
  } catch { $("#login-error").textContent = "Invalid credentials"; $("#login-error").classList.remove("hidden"); }
});
$("#btn-logout").addEventListener("click", logout);
function logout() { localStorage.removeItem("keepstack_token"); state.token = null; state.user = null;
  clearTimeout(searchTimer); pending?.abort(); closeDrawer();
  $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

function enterApp() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#user-label").textContent = `${state.user.username} (${state.user.role})`;
  const isAdmin = state.user.role === "admin";
  $$(".admin-only").forEach(el => el.classList.toggle("hidden", !isAdmin));
  $('.nav-item[data-view="library"]').click();
}

// ---------- navigation ----------
$$(".nav-item").forEach(btn => btn.addEventListener("click", () => {
  $$(".nav-item").forEach(b => b.classList.remove("active")); btn.classList.add("active");
  const view = btn.dataset.view;
  $("#facets").classList.toggle("hidden", view !== "library");
  $$(".view").forEach(v => v.classList.add("hidden"));
  $("#view-" + (view === "library" ? "library" : view)).classList.remove("hidden");
  if (view === "library") loadLibrary();
  if (view === "collections") loadCollections();
  if (view === "dashboard") loadDashboard();
  if (view === "users") loadUsers();
  if (view === "audit") loadAudit();
}));

// ---------- library / search ----------
const PAGE_SIZE = 12;
let searchTimer, pending;
let refreshOptions = true;
let offset = 0;
let exporting = false, resultsReady = false;

function searchParams() {
  const params = new URLSearchParams({ q: $("#search").value, sort: $("#sort").value });
  if (state.media) params.set("media_type", state.media);
  if (state.collection) params.set("collection_id", state.collection);
  for (const tag of state.include) params.append("tag", tag);
  for (const tag of state.exclude) params.append("exclude_tag", tag);
  return params;
}

function setOptions(select, values, selected = "") {
  // Keep a selected value visible even if the last matching asset was edited.
  if (selected && !values.some(([value]) => value === selected)) values.push([selected, selected]);
  select.replaceChildren(select.options[0], ...values.map(([value, text]) => new Option(text, value)));
  select.value = selected;
}

function renderTags() {
  const chips = $("#chips");
  chips.replaceChildren();
  for (const kind of ["include", "exclude"]) {
    for (const tag of state[kind]) {
      const chip = document.createElement("button");
      chip.className = "chip " + kind;
      chip.textContent = (kind === "include" ? "Include " : "Exclude ") + tag;
      chip.title = "Remove filter";
      chip.onclick = () => { state[kind].delete(tag); requestPage(); };
      chips.append(chip);
    }
  }
}

$("#search").oninput = () => {
  if ($("#view-library").classList.contains("hidden")) {
    $('.nav-item[data-view="library"]').click();
  } else {
    requestPage(0, 250);
  }
};
$("#sort").onchange = () => requestPage();
for (const key of ["collection", "media", "include", "exclude"]) {
  $("#" + key).onchange = (e) => {
    const value = e.target.value;
    if (key === "include" || key === "exclude") {
      if (value) state[key].add(value);
      e.target.value = "";
    } else {
      state[key] = value;
    }
    requestPage();
  };
}
$("#clear").onclick = () => {
  $("#search").value = state.collection = state.media = "";
  state.include.clear();
  state.exclude.clear();
  requestPage();
};
$("#prev").onclick = () => requestPage(offset - PAGE_SIZE);
$("#next").onclick = () => requestPage(offset + PAGE_SIZE);
$("#retry").onclick = () => requestPage(offset);

function loadLibrary() {
  refreshOptions = true;
  requestPage();
}

async function filterOptions(signal) {
  const [{ collections }, { tags }] = await Promise.all([
    api("/api/collections", { signal }),
    api("/api/tags", { signal }),
  ]);
  return { collections, tags };
}

function requestPage(start = 0, delay = 0) {
  // Invalidate old responses immediately, including during the debounce window.
  clearTimeout(searchTimer);
  pending?.abort();
  pending = new AbortController();
  offset = start;
  $("#collection").value = state.collection;
  $("#media").value = state.media;
  renderTags();
  resultsReady = false;
  $("#summary").textContent = "Loading…";
  $("#page").textContent = "";
  $("#grid").replaceChildren();
  $("#retry").classList.add("hidden");
  $("#empty").classList.add("hidden");
  $("#prev").disabled = $("#next").disabled = $("#export").disabled = true;
  searchTimer = setTimeout(fetchPage, delay, pending.signal);
}

async function fetchPage(signal) {
  const params = searchParams();
  params.set("limit", PAGE_SIZE);
  params.set("offset", offset);
  try {
    const deadline = AbortSignal.any([signal, AbortSignal.timeout(15000)]);
    const [data, options] = await Promise.all([
      api("/api/assets?" + params, { signal: deadline }),
      refreshOptions ? filterOptions(deadline) : null,
    ]);
    if (signal.aborted) return;
    if (offset > 0 && offset >= data.total) {
      return requestPage(Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1) * PAGE_SIZE);
    }
    if (options) {
      const tags = options.tags.map(t => [t.name, t.name]);
      setOptions($("#collection"), options.collections.map(c => [String(c.id), c.name]), state.collection);
      setOptions($("#include"), tags);
      setOptions($("#exclude"), tags);
      refreshOptions = false;
    }
    setOptions($("#media"), data.facets.media_types.map(m => [m.value, m.value]), state.media);
    renderFacets(data.facets);
    renderGrid(data.items);
    const total = data.total;
    $("#summary").textContent = total ? `${offset + 1}–${offset + data.items.length} of ${total} matches` : "0 matches";
    $("#page").textContent = total ? `Page ${offset / PAGE_SIZE + 1} of ${Math.ceil(total / PAGE_SIZE)}` : "";
    $("#prev").disabled = offset === 0;
    $("#next").disabled = offset + PAGE_SIZE >= total;
    resultsReady = true;
    $("#export").disabled = exporting;
  } catch {
    if (signal.aborted) return;
    $("#summary").textContent = "Could not load assets.";
    $("#retry").classList.remove("hidden");
  }
}

$("#export").onclick = async (event) => {
  const button = event.currentTarget;
  const label = button.textContent;
  // A later page change should not cancel a download already requested.
  const token = state.token;
  exporting = true;
  button.disabled = true;
  button.textContent = "Exporting…";
  try {
    const response = await api("/api/assets/export.csv?" + searchParams(), {
      signal: AbortSignal.timeout(120000),
    });
    const blob = await response.blob();
    if (token !== state.token) return;
    if (!blob.size || blob.type.split(";")[0] !== "text/csv") throw new Error("Invalid CSV response");
    const link = document.createElement("a");
    // Add a UTF-8 signature for Excel while keeping the API plain UTF-8.
    link.href = URL.createObjectURL(new Blob(["\uFEFF", blob], { type: blob.type }));
    link.download = "assets.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  } catch {
    toast("CSV download failed. Please try again.", "err");
  } finally {
    exporting = false;
    button.textContent = label;
    button.disabled = !resultsReady;
  }
};

function renderGrid(items) {
  $("#empty").classList.toggle("hidden", items.length > 0);
  $("#grid").innerHTML = items.map(a => `
    <button type="button" class="card" data-uuid="${a.uuid}">
      <img class="thumb" loading="lazy" src="/api/assets/${a.uuid}/thumb" alt="${esc(a.alt_text || a.title)}">
      <span class="meta">
        <span class="title" title="${esc(a.title)}">${esc(a.title)}</span>
        <span class="sub"><span class="badge">${a.media_type}</span><span>${fmtBytes(a.size)}</span></span>
        <time class="muted" datetime="${esc(a.created_at)}">${esc(a.created_at.slice(0, 10))} UTC</time>
      </span>
    </button>`).join("");
  $$("#grid .card").forEach(c => c.addEventListener("click", () => openAsset(c.dataset.uuid)));
}

function renderFacets(facets) {
  $("#facet-media").innerHTML = (facets.media_types || []).map(m =>
    `<li class="${state.media===m.value?'active':''}" data-media="${m.value}"><span>${m.value}</span><span class="count">${m.count}</span></li>`).join("");
  $("#facet-tags").innerHTML = (facets.tags || []).slice(0, 18).map(t =>
    `<li class="${state.include.has(t.value)?'active':''}" data-tag="${esc(t.value)}"><span>${esc(t.value)}</span><span class="count">${t.count}</span></li>`).join("");
  $$("#facet-media li").forEach(li => li.addEventListener("click", () => { state.media = state.media === li.dataset.media ? "" : li.dataset.media; requestPage(); }));
  $$("#facet-tags li").forEach(li => li.addEventListener("click", () => {
    const tag = li.dataset.tag;
    if (state.include.has(tag)) state.include.delete(tag);
    else state.include.add(tag);
    requestPage();
  }));
}

// ---------- asset detail drawer ----------
const drawer = $("#drawer");
$("#drawer-close").addEventListener("click", closeDrawer);
$(".drawer-backdrop").addEventListener("click", closeDrawer);
let drawerRequest;
function closeDrawer() {
  drawerRequest?.abort();
  drawerRequest = null;
  drawer.classList.add("hidden");
  document.body.classList.remove("modal-open");
}

// Optional requests only update their own panel. A late response must never
// replace the editor or its draft, even when the user has changed assets.
async function loadPanel(uuid, name, signal, render) {
  const panel = $("#panel-" + name);
  try {
    const data = await api(`/api/assets/${uuid}/${name}`, { signal });
    if (!signal.aborted && panel.isConnected) render(panel, data);
  } catch {
    if (!panel.isConnected || signal.reason?.name === "AbortError") return;
    panel.className = "muted";
    panel.textContent = name === "similar" ? "Similar assets unavailable." : "Embedded metadata unavailable.";
  }
}

function renderSimilar(panel, { items }) {
  if (!items.length) return;
  panel.className = "detail-section";
  panel.innerHTML = `<h4>Similar assets</h4><div class="similar-strip">${items.slice(0, 8).map(s =>
    `<img src="/api/assets/${esc(s.uuid)}/thumb" data-uuid="${esc(s.uuid)}" title="${esc(s.title)}">`
  ).join("")}</div>`;
  for (const img of $$("img", panel)) img.onclick = () => openAsset(img.dataset.uuid);
}

function renderMetadata(panel, { iptc, exif }) {
  const entries = [...Object.entries(iptc || {}), ...Object.entries(exif || {})];
  if (!entries.length) return;
  panel.className = "detail-section";
  panel.innerHTML = `<h4>Embedded metadata (EXIF / IPTC)</h4>
    <div class="kv-scroll">${entries.slice(0, 40).map(([k, v]) =>
      `<div class="field-row"><span class="k">${esc(k)}</span><span class="v">${esc(typeof v === "object" ? JSON.stringify(v) : v)}</span></div>`
    ).join("")}</div>`;
}

async function openAsset(uuid, draft = {}) {
  drawer.classList.remove("hidden");
  document.body.classList.add("modal-open");
  $("#drawer-body").innerHTML = '<p class="muted">Loading...</p>';
  drawerRequest?.abort();
  const current = new AbortController();
  drawerRequest = current;
  const signal = AbortSignal.any([current.signal, AbortSignal.timeout(15000)]);
  let d;
  try {
    d = await api("/api/assets/" + uuid, { signal });
  } catch {
    if (current === drawerRequest) $("#drawer-body").textContent = "Could not load details. Reopen to retry.";
    return;
  }
  if (current !== drawerRequest) return;
  const a = d.asset;
  const canEdit = ["admin","editor","contributor"].includes(state.user.role);
  const preview = a.media_type === "image"
    ? `<img class="detail-preview" src="/api/assets/${uuid}/preview" alt="${esc(a.alt_text||a.title)}">`
    : `<img class="detail-preview" src="/api/assets/${uuid}/thumb" alt="${esc(a.title)}">`;
  const dc = a.dublin_core || {};
  $("#drawer-body").innerHTML = `
    ${preview}
    <h2 class="detail-title">${esc(a.title)}</h2>
    <p class="muted">${a.media_type} &middot; ${a.ext?.toUpperCase()} &middot; ${fmtBytes(a.size)} ${a.width?`&middot; ${a.width}&times;${a.height}`:""}</p>
    <div class="btn-row">
      <a class="btn" href="/api/assets/${uuid}/file" download>Download</a>
      ${canEdit?`<button class="btn" id="d-share">Create share link</button>`:""}
      ${["admin","editor"].includes(state.user.role)?`<button class="btn btn-danger" id="d-delete">Delete</button>`:""}
    </div>

    ${canEdit ? `<div class="detail-section"><h4>Edit metadata</h4>
      <div class="edit-grid">
        <label>Title<input id="e-title" value="${esc(a.title)}"></label>
        <label>Description<textarea id="e-description" rows="2"></textarea></label>
        <label>Alt text (accessibility)<input id="e-alt_text" value="${esc(a.alt_text)}"></label>
        <label>Creator<input id="e-dc_creator" value="${esc(a.dc_creator)}"></label>
        <label>Rights / license<input id="e-rights_statement" value="${esc(a.rights_statement)}"></label>
        <label>Retention until<input id="e-retention_until" type="date" value="${esc((a.retention_until||'').slice(0,10))}"></label>
      </div>
      <div class="btn-row"><button class="btn btn-primary" id="d-save">Save changes</button></div></div>` : ""}

    <div class="detail-section"><h4>Tags</h4>
      <div class="tag-row" id="tag-row">
        ${d.tags.map(t => `<span class="tag ${t.source==='ai'?'ai':''}">${esc(t.name)}${canEdit?`<button type="button" class="rm" aria-label="Remove ${esc(t.name)}" data-tag="${esc(t.name)}">&times;</button>`:""}</span>`).join("")}
        ${canEdit?`<input class="tag-add" id="tag-add" placeholder="+ add tag">`:""}
      </div></div>

    <div id="panel-similar"></div>

    <div class="detail-section"><h4>Dublin Core</h4>
      ${Object.entries(dc).filter(([,v])=>v).map(([k,v])=>`<div class="field-row"><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join("")}
      <div class="btn-row"><a class="btn btn-ghost" href="/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai::${a.uuid}" target="_blank">View OAI-PMH XML</a></div>
    </div>

    <div id="panel-metadata"></div>

    ${d.versions.length?`<div class="detail-section"><h4>Versions</h4>${d.versions.map(v=>`<div class="field-row"><span class="k">v${v.version_no}</span><span class="v">${esc(v.note||'')} &middot; ${fmtBytes(v.size)} &middot; ${(v.created_at||'').slice(0,10)}</span></div>`).join("")}</div>`:""}
  `;

  loadPanel(uuid, "similar", signal, renderSimilar);
  loadPanel(uuid, "metadata", signal, renderMetadata);
  if (canEdit) {
    // HTML parsing strips the first newline inside a textarea.
    $("#e-description").value = a.description ?? "";
    // Compare rendered values, not database strings. Browsers normalize
    // line endings, nulls and dates before the user edits anything.
    const fields = $$(".edit-grid input, .edit-grid textarea");
    const initial = new Map(fields.map(field => [field, field.value]));
    for (const field of fields) {
      const key = field.id.slice(2);
      if (key in draft) field.value = draft[key];
    }

    function changedMetadata() {
      const changes = {};
      for (const field of fields) {
        if (field.value !== initial.get(field)) changes[field.id.slice(2)] = field.value;
      }
      return changes;
    }

    async function saveEdit(path, opts) {
      const unsaved = path ? changedMetadata() : {};
      const controls = $$("#drawer-body input, #drawer-body textarea, #d-save, #tag-row .rm");
      controls.forEach(el => el.disabled = true);
      try {
        await api("/api/assets/" + uuid + path, { ...opts, signal: AbortSignal.timeout(30000) });
        if (current === drawerRequest) {
          toast(path ? "Tag updated" : "Saved");
          openAsset(uuid, unsaved);
        }
        loadLibrary();
      } catch {
        if (current === drawerRequest) {
          controls.forEach(el => el.disabled = false);
          toast("Could not confirm changes. Check and retry.", "err");
        }
      }
    }

    $("#d-save").onclick = () => {
      const body = changedMetadata();
      if (!Object.keys(body).length) return toast("No changes to save");
      saveEdit("", { method: "PATCH", json: body });
    };
    $("#tag-add").onkeydown = (e) => {
      const name = e.target.value.trim();
      if (e.key === "Enter" && !e.isComposing && name) saveEdit("/tags", { json: { name } });
    };
    for (const rm of $$("#tag-row .rm")) {
      rm.onclick = () => saveEdit("/tags?" + new URLSearchParams({ name: rm.dataset.tag }), { method: "DELETE" });
    }
    $("#d-share")?.addEventListener("click", async () => {
      const r = await api("/api/shares", { json: { target_type: "asset", target_id: a.id, permission: "download" } });
      await navigator.clipboard?.writeText(r.url).catch(()=>{});
      toast("Share link copied: " + r.url);
    });
  }
  $("#d-delete")?.addEventListener("click", async () => {
    if (!confirm("Delete this asset?")) return;
    await api("/api/assets/"+uuid, { method: "DELETE" });
    toast("Deleted"); closeDrawer(); loadLibrary();
  });
}

// ---------- upload ----------
const uploadModal = $("#upload-modal");
$("#btn-upload").addEventListener("click", () => { uploadModal.classList.remove("hidden"); document.body.classList.add("modal-open"); });
let uploadsChanged = false;

// Refresh once on close, or on completion if the dialog was closed early.
function refreshAfterUploads() {
  if (!uploadsChanged || !uploadModal.classList.contains("hidden")) return;
  uploadsChanged = false;
  if (state.user) loadLibrary();
}

function closeUpload() {
  uploadModal.classList.add("hidden");
  document.body.classList.remove("modal-open");
  refreshAfterUploads();
}

$("#upload-cancel").addEventListener("click", closeUpload);
$(".modal-backdrop").addEventListener("click", closeUpload);
const dz = $("#dropzone"), fileInput = $("#file-input");
dz.addEventListener("click", () => fileInput.click());
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("drag"); });
dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
dz.addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("drag"); uploadFiles(e.dataTransfer.files); });
fileInput.addEventListener("change", () => {
  uploadFiles(fileInput.files);
  fileInput.value = "";
});

async function uploadFiles(files) {
  const list = $("#upload-list");
  for (const file of [...files]) {
    const row = document.createElement("div");
    row.className = "upload-item"; row.innerHTML = `<span>${esc(file.name)}</span><span>uploading...</span>`;
    list.prepend(row);
    const fd = new FormData(); fd.append("files", file); fd.append("run_ai", $("#ai-toggle").checked);
    try {
      const r = await api("/api/assets", { method: "POST", body: fd });
      const created = r.created[0];
      if (!created.duplicate) uploadsChanged = true;
      row.classList.add(created.duplicate ? "dup" : "ok");
      row.lastChild.textContent = created.duplicate ? "duplicate (deduped)" : "done";
    } catch (err) { row.classList.add("err"); row.lastChild.textContent = "failed"; }
  }
  refreshAfterUploads();
}

// ---------- collections ----------
async function loadCollections() {
  const data = await api("/api/collections");
  $("#collection-list").innerHTML = data.collections.map(c =>
    `<div class="collection-card" data-id="${c.id}"><span class="n">${esc(c.name)}</span><span class="muted">${c.asset_count} assets</span><span class="muted">${esc(c.description||"")}</span></div>`).join("")
    || '<p class="muted">No collections yet.</p>';
  $$("#collection-list .collection-card").forEach(card => card.addEventListener("click", () => {
    state.collection = card.dataset.id;
    $('.nav-item[data-view="library"]').click();
  }));
}
$("#btn-new-collection").addEventListener("click", async () => {
  const name = prompt("Collection name"); if (!name) return;
  await api("/api/collections", { json: { name } }); loadCollections();
});

// ---------- dashboard ----------
async function loadDashboard() {
  const s = await api("/api/stats");
  const cards = [
    ["Total assets", s.total_assets], ["Storage used", fmtBytes(s.total_bytes)],
    ["Saved by dedup", fmtBytes(s.dedup_saved_bytes)], ["Tags", s.tags], ["Collections", s.collections],
    ...Object.entries(s.by_type).map(([k,v]) => [k.charAt(0).toUpperCase()+k.slice(1), v]),
  ];
  $("#stat-cards").innerHTML = cards.map(([l,n]) => `<div class="stat-card"><div class="n">${n}</div><div class="l">${l}</div></div>`).join("");
}
$("#btn-fixity").addEventListener("click", async () => {
  $("#fixity-result").textContent = "Checking...";
  const r = await api("/api/admin/fixity", { method: "POST" });
  $("#fixity-result").textContent = r.ok ? `All ${r.checked} blobs verified. Integrity intact.` : `${r.failures.length} of ${r.checked} failed fixity.`;
});

// ---------- users ----------
async function loadUsers() {
  const data = await api("/api/users");
  $("#user-rows").innerHTML = data.users.map(u =>
    `<tr><td>${esc(u.username)}</td><td>${esc(u.email||"")}</td><td>${u.role}</td><td>${u.is_active?"Yes":"No"}</td><td>${(u.last_login||"").slice(0,16).replace("T"," ")}</td></tr>`).join("");
}
$("#btn-new-user").addEventListener("click", async () => {
  const username = prompt("Username"); if (!username) return;
  const password = prompt("Temporary password"); if (!password) return;
  const role = prompt("Role (admin/editor/contributor/viewer)", "contributor") || "viewer";
  await api("/api/users", { json: { username, password, role } }); loadUsers();
});

// ---------- audit ----------
async function loadAudit() {
  const data = await api("/api/audit");
  $("#audit-rows").innerHTML = data.entries.map(e =>
    `<tr><td>${(e.ts||"").slice(0,19).replace("T"," ")}</td><td>${esc(e.username||"-")}</td><td>${esc(e.action)}</td>
     <td>${esc(e.target_type||"")} ${esc((e.target_id||"").slice(0,8))}</td><td>${esc(e.detail||"")}</td><td>${esc(e.ip||"")}</td></tr>`).join("");
}

// ---------- boot ----------
(async function boot() {
  if (state.token) {
    try { state.user = await api("/api/auth/me"); enterApp(); return; } catch {}
  }
  $("#login").classList.remove("hidden");
})();
