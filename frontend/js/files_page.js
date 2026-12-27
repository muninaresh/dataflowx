// M46: the File Explorer and File Editor. Folder tree (left), file list or open files (centre), properties (right).
import { h, mount, toast } from "./ui.js";
import { get, post, put } from "./api.js";
import { icon, emptyState, loadingState } from "./components.js";
import { renderMarkdown } from "./markdown.js";
import * as L from "./workbench_logic.js";
import * as W from "./workbench.js";

let store = null;      // open files survive moving to another page
const qs = (o) => new URLSearchParams(o).toString();
const unsaved = (e) => { if (store?.tabs.some(L.isDirty)) { e.preventDefault(); e.returnValue = ""; } };

export async function filesPage(root) {
  mount(root, loadingState());
  const info = await get("/files/roots");
  if (!info.roots.length) { mount(root, emptyState({ title: "No workspace folder", text: "No workspace folder is configured on this server (DFX_WORKSPACE_ROOTS)." })); return {}; }
  const key = W.storage.key("files");
  if (!store || store.key !== key) store = { key, tabs: [], active: null, root: info.roots[0], folder: "", sort: "name", desc: false, type: "" };
  if (!info.roots.includes(store.root)) store.root = info.roots[0];
  window.addEventListener("beforeunload", unsaved);          // stays on after leaving the page, while unsaved files are held
  const canWrite = info.can_write;
  const tab = () => store.tabs.find((t) => t.id === store.active);
  let editor = null, selected = null, entries = [], searching = "", mode = "edit";

  const treeEl = h("div", { class: "wb-tree", "data-role": "folder-tree" });
  const tabsEl = h("div", { class: "wb-tabs", "data-role": "file-tabs" });
  const toolbar = h("div", { class: "wb-toolbar", "data-role": "file-toolbar" });
  const crumbs = h("nav", { class: "wb-status", "aria-label": "Breadcrumb", "data-role": "crumbs" });
  const listEl = h("div", { class: "wb-scroll", "data-role": "file-list" });
  const editorHost = h("div", { class: "wb-editor", "data-role": "file-editor-host" });
  const previewEl = h("div", { class: "wb-scroll wb-pad", "data-role": "file-preview" });
  const propsBody = h("div", { class: "wb-props-body", "data-role": "file-props" });

  const button = (action, label, onClick, disabled = false, primary = false) => h("button", { class: `btn small${primary ? " primary" : ""}`, type: "button", "data-action": action, disabled, on: { click: W.safely(onClick) } }, label);

  // ---------------------------------------------------------------- browsing
  async function open(folder) {
    store.folder = folder; store.active = null; searching = ""; selected = null;
    await refresh(); buildTree();
  }
  async function refresh() {
    mount(listEl, loadingState());
    try {
      const out = searching ? await get(`/files/search?${qs({ root: store.root, q: searching })}`) : await get(`/files/list?${qs({ root: store.root, path: store.folder })}`);
      entries = out.entries;
      if (out.truncated) toast("Only the first results are shown");
      draw();
    } catch (e) {
      if (e.status === 404 && store.folder) return open(L.parentOf(store.folder));
      mount(listEl, h("p", { class: "wb-error wb-pad", role: "alert" }, e.message));
    }
  }
  function treeNode(path, name, opened) {
    const children = h("ul", {});
    let expanded = false;
    const expand = W.safely(async () => {
      expanded = true; li.classList.add("open");
      const out = await get(`/files/list?${qs({ root: store.root, path })}`);
      mount(children, out.entries.filter((e) => e.type === "folder").map((e) => treeNode(e.path, e.name, store.folder === e.path || store.folder.startsWith(`${e.path}/`))));
    });
    const toggle = (e) => { e.stopPropagation(); if (expanded) { expanded = false; li.classList.remove("open"); mount(children); } else expand(); };
    const li = h("li", {}, h("div", { class: `wb-node${store.folder === path ? " on" : ""}`, role: "treeitem", tabindex: "0", "data-node": name, title: name,
      on: { click: W.safely(() => open(path)), keydown: (e) => { if (e.key === "Enter") W.safely(open)(path); }, contextmenu: (e) => path && W.contextMenu(e, actions({ path, name, type: "folder" })) } },
      h("span", { class: "wb-twisty", on: { click: toggle } }, "▸"), icon("folder", 14), h("span", { class: "wb-label" }, name)), children);
    if (opened) expand();
    return li;
  }
  const buildTree = () => mount(treeEl, h("ul", { role: "tree" }, treeNode("", store.root, true)));

  // ---------------------------------------------------------------- operations
  const ask = async (title, label, value = "") => W.promptBox(title, label, value, L.nameProblem);
  const askPath = (title, value) => W.promptBox(title, "Path inside the workspace (folder/name)", value, (v) => (v.trim() ? null : "Enter a path."));
  async function changed() { await refresh(); buildTree(); }
  async function newFolder() { const n = await ask("New folder", "Folder name"); if (n) { await post("/files/folder", { root: store.root, path: L.joinPath(store.folder, n) }); await changed(); } }
  async function newFile() {
    const n = await ask("New file", "File name", "untitled.sql");
    if (!n) return;
    const path = L.joinPath(store.folder, n);
    await put("/files/content", { root: store.root, path, content: "", create: true });
    await changed(); await openFile(path);
  }
  // open tabs follow a rename or move; a delete closes clean tabs and keeps unsaved text
  const inside = (t, path) => t.root === store.root && (t.path === path || t.path.startsWith(`${path}/`));
  async function relocate(entry, to) {
    await post("/files/move", { root: store.root, path: entry.path, to });
    store.tabs.filter((t) => inside(t, entry.path)).forEach((t) => { t.path = to + t.path.slice(entry.path.length); t.name = t.path.split("/").pop(); });
    selected = null; await changed();
  }
  async function rename(entry) { const n = await ask("Rename", "New name", entry.name); if (n && n !== entry.name) await relocate(entry, L.joinPath(L.parentOf(entry.path), n)); }
  async function move(entry) { const to = await askPath(`Move ${entry.name}`, entry.path); if (to && to !== entry.path) await relocate(entry, to); }
  async function copy(entry) {
    const to = await askPath(`Copy ${entry.name}`, L.joinPath(L.parentOf(entry.path), `copy_of_${entry.name}`));
    if (to) { await post("/files/copy", { root: store.root, path: entry.path, to }); await changed(); }
  }
  async function remove(entry) {
    const folder = entry.type === "folder";
    if (!(await W.confirmBox(`Delete ${folder ? "folder" : "file"}`, [`Delete "${entry.path}"${folder ? " and everything inside it" : ""}?`, "This cannot be undone."], "Delete"))) return;
    await post("/files/delete", { root: store.root, path: entry.path, recursive: folder });
    store.tabs.filter((t) => inside(t, entry.path)).forEach((t) => { if (L.isDirty(t)) t.etag = null; else close(t); });
    selected = null; await changed();
  }
  const get_ = (entry) => W.download(`/files/download?${qs({ root: store.root, path: entry.path })}`, entry.name);
  function upload() {
    const input = h("input", { type: "file", multiple: true, "data-role": "upload-input", hidden: true });
    input.addEventListener("change", W.safely(async () => {
      for (const file of input.files) {
        if (file.size > info.limits.upload) { toast(`${file.name}: uploads are limited to ${L.fmtSize(info.limits.upload)}`, "error"); continue; }
        const send = (overwrite) => W.authFetch(`/files/upload?${qs({ root: store.root, path: L.joinPath(store.folder, file.name), overwrite })}`, { method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" } });
        try { await send(false); }
        catch (e) { if (!/already exists/.test(e.message) || !(await W.confirmBox("Replace file?", `"${file.name}" already exists.`, "Replace"))) throw e; await send(true); }
        toast(`Uploaded ${file.name}`, "ok");
      }
      input.remove(); await changed();
    }));
    document.body.appendChild(input);
    input.click();
  }
  const actions = (entry) => [
    entry.type === "file" ? ["Open", () => W.safely(openFile)(entry.path)] : ["Open", () => W.safely(open)(entry.path)],
    entry.type === "file" ? ["Download", W.safely(() => get_(entry))] : null,
    ["Copy path", () => W.copyText(`${store.root}/${entry.path}`)],
    canWrite ? ["Rename", W.safely(() => rename(entry))] : null,
    canWrite ? ["Copy to…", W.safely(() => copy(entry))] : null,
    canWrite ? ["Move to…", W.safely(() => move(entry))] : null,
    canWrite ? ["Delete", W.safely(() => remove(entry)), true] : null,
  ].filter(Boolean);

  // ---------------------------------------------------------------- files
  async function openFile(path) {
    let t = store.tabs.find((x) => x.root === store.root && x.path === path);
    if (!t) {
      const doc = await get(`/files/content?${qs({ root: store.root, path })}`);
      if (doc.binary) return toast("This is not a text file. Use Download.", "error");
      const text = L.toEditor(doc.content);
      t = { id: crypto.randomUUID(), root: store.root, path, name: doc.name, etag: doc.etag, eol: L.lineEnding(doc.content), readOnly: doc.read_only || !canWrite, partial: doc.partial, size: doc.size, text, saved: text };
      store.tabs.push(t);
    }
    store.active = t.id; mode = t.partial && L.languageFor(t.name) === "text" && /\.csv$/i.test(t.name) ? "preview" : "edit";
    draw();
  }
  async function save(asNew = false) {
    const t = tab();
    if (!t) return;
    let path = t.path, create = false;
    if (asNew || t.etag === null) {
      path = await askPath("Save as", asNew ? L.joinPath(L.parentOf(t.path), `copy_of_${t.name}`) : t.path);
      if (!path) return;
      create = true;
    } else if (t.readOnly) return toast("This file is read-only", "error");
    const sent = t.text, content = L.fromEditor(sent, t.eol);
    const out = await put("/files/content", { root: t.root, path, content, etag: create ? null : t.etag, create });
    if (t.readOnly) editor.forget(t.id);                 // saved as a new, editable file
    Object.assign(t, { path, name: path.split("/").pop(), etag: out.etag, size: out.size, saved: sent, readOnly: false, partial: false });
    toast("Saved", "ok");
    await changed();
  }
  async function close(t) {
    if (L.isDirty(t) && !(await W.confirmBox("Discard changes?", `"${t.name}" has unsaved changes.`, "Discard"))) return;
    store.tabs = store.tabs.filter((x) => x !== t);
    editor.forget(t.id);
    if (store.active === t.id) store.active = store.tabs.at(-1)?.id || null;
    draw();
  }
  async function reload() {
    const t = tab();
    if (L.isDirty(t) && !(await W.confirmBox("Reload from server?", "Your unsaved changes will be lost.", "Reload"))) return;
    store.tabs = store.tabs.filter((x) => x !== t); editor.forget(t.id);
    store.root = t.root; await openFile(t.path);
  }
  function validate(t, quiet = false) {
    const lang = L.languageFor(t.name);
    let problem = null;
    if (lang === "json") { try { JSON.parse(t.text); } catch (e) { problem = e.message; } }
    if (lang === "xml") { const bad = new DOMParser().parseFromString(t.text, "application/xml").getElementsByTagName("parsererror")[0]; if (bad) problem = bad.textContent.slice(0, 300); }
    if (!quiet) toast(problem ? `Not valid ${lang.toUpperCase()}: ${problem}` : `Valid ${lang.toUpperCase()}`, problem ? "error" : "ok");
    return problem;
  }
  function preview(t) {
    if (/\.md$/i.test(t.name)) return mount(previewEl, h("div", { class: "docview" }, renderMarkdown(t.text)));
    const rows = L.parseCsv(t.text, ",", 501);
    const [head = [], ...body] = rows;
    mount(previewEl, h("p", { class: "help" }, `${Math.min(body.length, 500)} data rows shown${rows.length > 500 || t.partial ? " (the file has more)" : ""}`),
      h("table", { class: "wb-table wb-grid", "data-role": "csv-table" }, h("thead", {}, h("tr", {}, head.map((c) => h("th", {}, c)))), h("tbody", {}, body.slice(0, 500).map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
  }

  // ---------------------------------------------------------------- drawing
  function drawProps() {
    const t = tab();
    const e = t ? { name: t.name, path: t.path, type: "file", size: t.size, extension: t.name.split(".").pop(), read_only: t.readOnly } : selected;
    if (!e) return mount(propsBody, h("p", { class: "help" }, "Select a file or folder."));
    const row = (k, v) => h("tr", {}, h("td", { class: "help" }, k), h("td", {}, v));
    mount(propsBody, h("h4", {}, e.name), h("table", { class: "wb-table" }, h("tbody", {}, row("Path", `${t ? t.root : store.root}/${e.path}`), row("Type", e.type), row("Extension", e.extension || "—"),
      row("Size", L.fmtSize(e.size) || "—"), e.modified ? row("Modified", new Date(e.modified * 1000).toLocaleString()) : null, row("Access", e.restricted ? "no access (secrets)" : e.read_only || !canWrite ? "read-only" : "read and write"))));
  }
  function drawList() {
    const types = [...new Set(entries.filter((e) => e.extension).map((e) => e.extension))].sort();
    const shown = L.sortEntries(entries.filter((e) => !store.type || e.type === "folder" || e.extension === store.type), store.sort, store.desc);
    const head = (k, label) => h("th", {}, k ? h("button", { type: "button", class: "wb-sort", "data-action": `sort-${k}`, on: { click: () => { store.desc = store.sort === k ? !store.desc : false; store.sort = k; drawList(); } } }, label, store.sort === k ? (store.desc ? " ▼" : " ▲") : "") : label);
    const filter = h("select", { value: store.type, "aria-label": "File type", "data-role": "type-filter", on: { change: (ev) => { store.type = ev.target.value; drawList(); } } }, h("option", { value: "" }, "All types"), types.map((x) => h("option", { value: x }, `.${x}`)));
    mount(listEl, h("div", { class: "wb-filterbar" }, filter, h("span", { class: "help" }, `${shown.length} item${shown.length === 1 ? "" : "s"}${searching ? ` matching "${searching}"` : ""}`)),
      shown.length ? h("table", { class: "wb-table wb-files" }, h("thead", {}, h("tr", {}, head("name", "Name"), head("extension", "Extension"), head(null, "Type"), head("size", "Size"), head("modified", "Last modified"), head(null, ""))),
        h("tbody", {}, shown.map((e) => {
          const activate = () => (e.restricted ? toast("Secrets and credential files cannot be opened", "error") : W.safely(e.type === "folder" ? open : openFile)(e.path));
          const tr = h("tr", { tabindex: "0", "data-file": e.name, on: { click: () => { selected = e; drawProps(); }, dblclick: activate, keydown: (ev) => { if (ev.key === "Enter") activate(); }, contextmenu: (ev) => !e.restricted && W.contextMenu(ev, actions(e)) } },
            h("td", {}, h("button", { type: "button", class: "wb-name", on: { click: (ev) => { ev.stopPropagation(); activate(); } } }, icon(e.type === "folder" ? "folder" : "file", 14), " ", searching ? e.path : e.name), e.restricted ? h("small", { class: "wb-warn" }, " protected") : e.read_only ? h("small", { class: "help" }, " read-only") : null),
            h("td", {}, e.extension), h("td", {}, e.type), h("td", {}, L.fmtSize(e.size)), h("td", {}, new Date(e.modified * 1000).toLocaleString()),
            h("td", {}, e.restricted ? null : h("button", { type: "button", class: "wb-more", "aria-label": `Actions for ${e.name}`, on: { click: (ev) => { ev.stopPropagation(); W.contextMenu(ev, actions(e)); } } }, "⋯")));
          return tr;
        }))) : h("p", { class: "help wb-pad" }, searching ? "Nothing matches." : "This folder is empty."));
  }
  function draw() {
    const t = tab();
    W.tabStrip(tabsEl, store.tabs, store.active, { fixed: "Files", dirty: L.isDirty, onSelect: (id) => { store.active = id; mode = "edit"; if (id === null) refresh(); else draw(); }, onClose: W.safely(close) });
    const show = (el, on) => { if (on) el.removeAttribute("hidden"); else el.setAttribute("hidden", ""); };
    show(listEl, !t); show(editorHost, t && mode === "edit"); show(previewEl, t && mode === "preview");
    if (!t) {
      const search = h("input", { type: "text", placeholder: "Search files and folders", value: searching, "data-role": "file-search" });
      search.addEventListener("keydown", (e) => { if (e.key === "Enter") { searching = search.value.trim(); refresh(); } });
      const roots = info.roots.length > 1 ? h("select", { value: store.root, "aria-label": "Workspace folder", on: { change: W.safely((e) => { store.root = e.target.value; return open(""); }) } }, info.roots.map((r) => h("option", { value: r }, r))) : null;
      mount(toolbar, roots, button("back", "‹ Up", () => open(L.parentOf(store.folder)), !store.folder), button("refresh", "Refresh", changed),
        canWrite ? [button("new-file", "New file", newFile, false, true), button("new-folder", "New folder", newFolder), button("upload", "Upload", upload)] : h("span", { class: "help" }, "Read-only access"), h("span", { class: "spacer" }), search);
      const parts = store.folder ? store.folder.split("/") : [];
      mount(crumbs, h("button", { type: "button", class: "wb-crumb", on: { click: W.safely(() => open("")) } }, store.root), parts.map((p, i) => [" / ", h("button", { type: "button", class: "wb-crumb", on: { click: W.safely(() => open(parts.slice(0, i + 1).join("/"))) } }, p)]));
      drawList();
    } else {
      const lang = L.languageFor(t.name), previewable = /\.(md|csv)$/i.test(t.name);
      mount(toolbar, button("save", "Save", () => save(), t.readOnly || !canWrite || !L.isDirty(t), true), canWrite ? button("save-as", "Save as", () => save(true), t.partial) : null,
        button("undo", "Undo", () => editor.undo()), button("redo", "Redo", () => editor.redo()), button("find", "Find", () => { editor.find(); }),
        lang === "json" ? button("format-json", "Format", () => { try { editor.setText(L.formatJson(t.text)); } catch (e) { toast(`Not valid JSON: ${e.message}`, "error"); } }, t.readOnly) : null,
        lang === "json" || lang === "xml" ? button("validate", "Validate", () => validate(t)) : null,
        previewable ? button("toggle-preview", mode === "preview" ? "Edit" : "Preview", () => { mode = mode === "preview" ? "edit" : "preview"; draw(); }) : null,
        button("reload", "Reload", reload), button("download", "Download", () => W.download(`/files/download?${qs({ root: t.root, path: t.path })}`, t.name)));
      mount(crumbs, `${t.root}/${t.path}`, t.partial ? h("strong", { class: "wb-warn" }, ` · large file (${L.fmtSize(t.size)}): read-only preview of the first 256 KB`) : t.readOnly ? h("strong", { class: "wb-warn" }, " · read-only") : null);
      editor.open(t.id, { value: t.text, lang: lang, readOnly: t.readOnly });
      if (mode === "preview") preview(t);
    }
    drawProps();
  }

  const treeSide = h("section", { class: "wb-side left", "aria-label": "Folders" }, h("header", {}, h("strong", {}, "Folders")), treeEl);
  const propsSide = h("section", { class: `wb-side right${window.innerWidth < 1500 ? " collapsed" : ""}`, "aria-label": "Properties" }, h("header", {}, h("strong", {}, "Properties")), propsBody);
  const toggle = (el, label) => h("button", { class: "iconbtn", type: "button", "aria-label": `Show or hide ${label}`, title: `Show or hide ${label}`, "data-action": `toggle-${label}`, on: { click: () => el.classList.toggle("collapsed") } }, icon("menu", 14));
  mount(root, h("div", { class: "wb", "data-page": "files" }, treeSide, W.splitter(treeSide, "x"),
    h("div", { class: "wb-center" }, h("div", { class: "wb-tabrow" }, toggle(treeSide, "folders"), tabsEl, toggle(propsSide, "properties")), toolbar, crumbs, listEl, editorHost, previewEl),
    W.splitter(propsSide, "x", -1), propsSide));

  editor = await W.codeView(editorHost, {
    onChange: (id, text) => { const t = store.tabs.find((x) => x.id === id); if (!t) return; const was = L.isDirty(t); t.text = text; if (was !== L.isDirty(t)) queueMicrotask(() => { draw(); editor.focus(); }); },
    keys: [{ key: "Mod-s", preventDefault: true, run: () => { W.safely(save)(); return true; } }],
  });
  buildTree(); draw();
  if (store.active === null) await refresh();
  return { cleanup: () => { editor.destroy(); W.closeContextMenu(); } };
}
