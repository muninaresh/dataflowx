// Source / Target properties: the connection choice, the selected object shown clearly, and the separate selection window
// (file browser, or table browser + SQL query). ONE implementation serves both Source and Target (see endpoint.js).
// Imported by forms.js; it must not import forms.js.
import { h, mount, toast } from "./ui.js";
import { get } from "./api.js";
import { openModal, closeModal } from "./modal.js";
import { errorsByNode } from "./model.js";
import { typeLabel, isFileType } from "./connections.js";
import { selectConnection, applySelection, describeEndpoint, endpointProblems, roleOf, ROLE, isIndirect } from "./endpoint.js";

const fld = (label, input, help) => h("label", { class: "field" }, h("span", { class: "flabel" }, label), input, help ? h("small", { class: "help" }, help) : null);
const enc = encodeURIComponent;
const pretty = (e) => (e && e.message) || String(e);
const sizeText = (n) => (n === undefined ? "" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

/**
 * The selection window. `conn` is the chosen connection row ({id, name, type, config}); `node` is the Source or Target.
 * onPick(selection) is called with { path } | { object } | { query } (M29, file connections: { list_file } | { source_directory }); the window closes when it returns { ok: true }.
 * mode (file connections only): "file" (a data file, the default), "list" (the list file of an Indirect Source) or "folder" (its source directory).
 * checkQuery(sql) -> Promise<{ok, messages, columns?}> validates a Source's query with the engine.
 */
export function openObjectPicker({ node, conn, onPick, checkQuery, mode = "file" }) {
  const role = roleOf(node.type), info = ROLE[role];
  const c = node.config || {};
  return isFileType(conn.type) ? filePicker({ node, conn, role, info, c, onPick, mode }) : dbPicker({ node, conn, role, info, c, onPick, checkQuery });
}

function shell({ title, body, onSelect, selectLabel = "Select", extra = [] }) {
  const selectBtn = h("button", { class: "btn primary", type: "button", "data-action": "picker-select", disabled: true, on: { click: () => onSelect() } }, selectLabel);
  const modal = openModal({ title, wide: true, label: title, body,
    footer: [selectBtn, h("button", { class: "btn", type: "button", "data-action": "picker-cancel", on: { click: () => modal.close(true) } }, "Cancel"), ...extra] });
  const enable = (on) => { if (on) selectBtn.removeAttribute("disabled"); else selectBtn.setAttribute("disabled", ""); };
  return { modal, enable };
}

// ---------- files ----------
function filePicker({ node, conn, role, info, c, onPick, mode = "file" }) {
  const listMode = mode === "list", folderMode = mode === "folder";
  const state = { dir: "", chosen: listMode ? c.list_file || "" : folderMode ? "" : c.path || "", entries: [], error: "", busy: false, preview: null };
  if (folderMode) state.dir = String(c.source_directory || "");
  else if (state.chosen.includes("/")) state.dir = state.chosen.slice(0, state.chosen.lastIndexOf("/"));
  const crumbs = h("div", { class: "crumbs", "data-role": "picker-path" });
  const list = h("ul", { class: "plist", "data-role": "picker-list" });
  const err = h("p", { class: "bad", "data-role": "picker-error" });
  const prev = h("div", { "data-role": "picker-preview" });
  const nameInput = role === "target"
    ? h("input", { type: "text", "data-role": "picker-filename", placeholder: "customers_out.csv", value: state.chosen ? state.chosen.split("/").pop() : "",
      on: { input: (e) => { const n = e.target.value.trim().replaceAll("\\", "/"); state.chosen = n ? (state.dir ? `${state.dir}/${n}` : n) : ""; refreshButtons(); } } })
    : null;
  const title = listMode ? `${info.label}: select the list file from ${conn.name}` : folderMode ? `${info.label}: select the source directory in ${conn.name}` : `${info.label}: select a file from ${conn.name}`;
  const helpText = listMode ? "Pick the list file: a text file with one data file name per line. The names are looked up in the source directory."
    : folderMode ? "Open the folder that holds the data files named in the list file, then choose Use this folder. The folder is part of the connection."
      : role === "target" ? "Pick an existing file to replace or append to, or type a new file name. The folder is part of the connection; you can browse sub-folders." : "Pick the file to read. The folder is part of the connection; you can browse sub-folders.";
  const { modal, enable } = shell({ title, selectLabel: listMode ? "Select list file" : folderMode ? "Use this folder" : role === "target" ? "Use this file" : "Select file",
    onSelect: () => {
      const r = onPick(listMode ? { list_file: state.chosen } : folderMode ? { source_directory: state.dir } : { path: state.chosen });
      if (r.ok) modal.close(true); else toast(r.reason, "error");
    },
    body: h("div", { class: "filepicker", "data-mode": mode },
      h("p", { class: "help" }, helpText),
      crumbs, err, list, nameInput ? fld("File name", nameInput, "A new name creates the file when the mapping runs.") : null, prev) });
  const refreshButtons = () => enable(folderMode ? true : !!state.chosen && !state.chosen.endsWith("/"));

  async function load(dir) {
    state.busy = true; err.textContent = "";
    try {
      const r = await get(`/connections/${conn.id}/files?path=${enc(dir)}`);
      state.dir = r.path; state.entries = r.entries;
    } catch (e) { state.entries = []; err.textContent = pretty(e); }
    state.busy = false; paint();
  }
  async function showListCheck(path) {                                   // M29: what the list file names, and whether each file can be used
    mount(prev, h("small", { class: "help" }, "Reading the list file…"));
    try {
      const q = `path=${enc(path)}&source_directory=${enc(c.source_directory || "")}&encoding=${enc(c.encoding || "utf-8-sig")}`;
      const r = await get(`/connections/${conn.id}/list-file-check?${q}`);
      if (state.chosen === path) mount(prev, listCheckView(r));
    } catch (e) { if (state.chosen === path) mount(prev, h("small", { class: "bad", "data-role": "picker-list-problem" }, `This list file cannot be used: ${pretty(e)}`)); }
  }
  async function showPreview(path) {
    mount(prev, h("small", { class: "help" }, "Reading the first rows…"));
    try {
      const r = await get(`/connections/${conn.id}/file-preview?path=${enc(path)}&limit=5`);
      if (state.chosen !== path) return;
      mount(prev, h("p", { class: "help" }, `${r.columns.length} column(s): `), h("div", { class: "pcols", "data-role": "picker-columns" }, r.columns.map((x) => h("span", { class: "chip static" }, x))));
    } catch (e) { if (state.chosen === path) mount(prev, h("small", { class: "help" }, `No preview: ${pretty(e)}`)); }
  }
  function paint() {
    const up = state.dir.includes("/") ? state.dir.slice(0, state.dir.lastIndexOf("/")) : "";
    mount(crumbs, h("span", {}, `${conn.name} / ${state.dir || "(folder root)"}`), " ",
      state.dir ? h("button", { class: "btn small", type: "button", "data-action": "picker-up", on: { click: () => load(up) } }, "↑ Up") : null);
    const shown = folderMode ? state.entries.filter((e) => e.kind === "folder") : state.entries;
    if (folderMode) mount(prev, h("p", { class: "help", "data-role": "picker-folder" }, `Selected folder: ${state.dir || "(the connection's folder)"}`));
    mount(list, shown.length ? shown.map((e) => h("li", {}, h("button", { type: "button", class: e.path === state.chosen ? "on" : "", "data-entry": e.path, "data-kind": e.kind,
      on: { click: () => {
        if (e.kind === "folder") { state.chosen = ""; if (nameInput) nameInput.value = ""; load(e.path); return; }
        state.chosen = e.path; if (nameInput) nameInput.value = e.name; paint(); refreshButtons(); if (listMode) showListCheck(e.path); else showPreview(e.path);
      } } }, e.kind === "folder" ? "📁" : "📄", e.name, h("span", { class: "meta" }, e.kind === "folder" ? "" : sizeText(e.size)))))
      : [h("li", {}, h("small", { class: "help", "data-role": "picker-empty" }, state.busy ? "Loading…" : folderMode ? "No sub-folders here." : "No folders or CSV files here."))]);
    refreshButtons();
  }
  paint(); load(state.dir);
  if (state.chosen && !folderMode) { if (listMode) showListCheck(state.chosen); else showPreview(state.chosen); }
  return modal;
}

/**
 * M29: the answer of GET /connections/{id}/list-file-check as a compact block: one summary line, then the listed names in order
 * (a name that cannot be used says why). Shared by the list-file window and the Source panel's Check button.
 */
export function listCheckView(r) {
  const bad = r.entries.filter((e) => !e.ok), allOk = r.usable === r.total;
  const shown = r.entries.filter((e) => !e.ok).concat(r.entries.filter((e) => e.ok)).slice(0, 12).sort((a, b) => a.line - b.line);
  return h("div", { class: "listcheck", "data-role": "list-check" },
    h("p", { class: allOk ? "good" : "bad", "data-role": "list-check-summary" },
      `${allOk ? "✓" : "✗"} ${r.total} file name(s) listed, ${r.usable} can be used${bad.length ? `, ${r.total - r.usable} cannot` : ""}${r.blank_lines ? ` · ${r.blank_lines} blank line(s) ignored` : ""}`),
    h("ul", { class: "plist listcheck-items" }, shown.map((e) => h("li", { class: e.ok ? "" : "bad", "data-role": "list-check-entry", "data-ok": String(e.ok) },
      `${e.ok ? "✓" : "✗"} line ${e.line}: ${e.name}${e.ok ? "" : ` — ${e.message}`}`))),
    r.total > shown.length ? h("small", { class: "help" }, `Showing ${shown.length} of ${r.total}; names with a problem are shown first.`) : null);
}

// ---------- databases ----------
function dbPicker({ node, conn, role, info, c, onPick, checkQuery }) {
  const state = { tab: c.query && info.allowsQuery ? "query" : "tables", schema: "", schemas: [], objects: [], filter: "", chosen: c.object || "", cols: null, error: "", sql: c.query || "", check: null, busy: false };
  if (state.chosen.includes(".")) state.schema = state.chosen.split(".")[0];
  const body = h("div", { class: "filepicker" });
  const { modal, enable } = shell({ title: `${info.label}: select a ${info.objectNoun} from ${conn.name}`, selectLabel: "Select",
    onSelect: () => {
      const r = state.tab === "query" ? onPick({ query: state.sql }) : onPick({ object: state.chosen });
      if (r.ok) modal.close(true); else toast(r.reason, "error");
    }, body });
  const ns = conn.type === "mysql" ? "Database" : "Schema";
  const ready = () => (state.tab === "query" ? !!(state.check && state.check.ok && state.check.sql === state.sql.trim()) : /^[^.\s]+\.[^.\s]+$/.test(state.chosen));

  async function loadSchemas() {
    try {
      state.schemas = await get(`/connections/${conn.id}/schemas`);
      if (!state.schema) state.schema = state.schemas.includes("public") ? "public" : (conn.type === "mysql" && state.schemas.includes((conn.config || {}).database) ? conn.config.database : state.schemas[0] || "");
    } catch (e) { state.error = pretty(e); }
    await loadObjects();
  }
  async function loadObjects() {
    state.objects = []; state.error = state.error && !state.schemas.length ? state.error : "";
    if (state.schema) {
      try { state.objects = await get(`/connections/${conn.id}/objects?schema=${enc(state.schema)}`); } catch (e) { state.error = pretty(e); }
    }
    paint();
  }
  async function loadColumns() {
    state.cols = null; paint();
    const [schema, table] = state.chosen.split(".");
    try { const r = await get(`/connections/${conn.id}/columns?schema=${enc(schema)}&table=${enc(table)}`); if (state.chosen === `${schema}.${table}`) { state.cols = r; paint(); } } catch (e) { state.cols = []; paint(); }
  }
  async function runCheck() {
    const sql = state.sql.trim();
    if (!sql || !checkQuery) return;
    state.busy = true; paint();
    let res;
    try { res = await checkQuery(sql); } catch (e) { res = { ok: false, messages: [`The query could not be checked: ${pretty(e)}`] }; }
    state.busy = false; state.check = { ...res, messages: res.messages || [], sql }; paint();
  }

  // the filter box and the list are created once, so typing in the filter never loses the cursor
  const listEl = h("ul", { class: "plist", "data-role": "picker-list" });
  const filterEl = h("input", { type: "text", placeholder: "Filter tables", "data-role": "picker-filter", value: state.filter, on: { input: (e) => { state.filter = e.target.value; paintList(); } } });
  function paintList() {
    const q = state.filter.trim().toLowerCase();
    const shown = state.objects.filter((o) => !q || o.name.toLowerCase().includes(q));
    mount(listEl, shown.length ? shown.map((o) => {
      const full = `${state.schema}.${o.name}`;
      return h("li", {}, h("button", { type: "button", class: full === state.chosen ? "on" : "", "data-entry": full, on: { click: () => { state.chosen = full; loadColumns(); } } },
        o.type === "view" ? "👁" : "▦", o.name, h("span", { class: "meta" }, o.type)));
    }) : [h("li", {}, h("small", { class: "help", "data-role": "picker-empty" }, state.schema ? "No tables found." : `Choose a ${ns.toLowerCase()}.`))]);
  }

  function tabs() {
    return h("div", { class: "tabs", role: "tablist" },
      h("button", { type: "button", class: state.tab === "tables" ? "btn small active" : "btn small", "data-tab": "tables", on: { click: () => { state.tab = "tables"; paint(); } } }, "Tables"),
      info.allowsQuery ? h("button", { type: "button", class: state.tab === "query" ? "btn small active" : "btn small", "data-tab": "query", on: { click: () => { state.tab = "query"; paint(); } } }, "SQL query") : null);
  }
  function paint() {
    const parts = [h("p", { class: "help" }, role === "target" ? "Pick the table to load. A target is always a table that already exists." : "Pick a table or view, or write your own SELECT."), tabs()];
    if (state.tab === "tables") {
      const schemaSel = h("select", { "data-role": "picker-schema", on: { change: (e) => { state.schema = e.target.value; state.chosen = ""; state.cols = null; loadObjects(); } } },
        (state.schemas.length ? state.schemas : state.schema ? [state.schema] : []).map((s) => h("option", { value: s }, s)));
      schemaSel.value = state.schema;
      parts.push(h("div", { class: "row" }, fld(ns, schemaSel), fld("Filter", filterEl)));
      if (state.error) parts.push(h("p", { class: "bad", "data-role": "picker-error" }, state.error));
      parts.push(listEl); paintList();
      if (state.chosen) parts.push(h("div", { "data-role": "picker-preview" }, h("p", { class: "help" }, `Selected: ${state.chosen}`),
        state.cols ? h("div", { class: "pcols", "data-role": "picker-columns" }, state.cols.map((x) => h("span", { class: "chip static", title: x.data_type }, x.name))) : h("small", { class: "help" }, "Reading columns…")));
    } else {
      const area = h("textarea", { class: "sqlarea", rows: 10, spellcheck: "false", "data-role": "picker-sql", "aria-label": "SQL query", value: state.sql, placeholder: "SELECT customer_id, customer_name\nFROM public.customers\nWHERE active = true",
        on: { input: (e) => { state.sql = e.target.value; enableNow(); } } });
      const r = state.check && state.check.sql === state.sql.trim() ? state.check : null;
      parts.push(area, h("div", { class: "row" }, h("button", { class: "btn", type: "button", "data-action": "picker-validate", disabled: state.busy || !checkQuery, on: { click: runCheck } }, state.busy ? "Checking…" : "Validate")),
        r ? (r.ok ? h("div", { "data-role": "picker-valid" }, h("p", { class: "good" }, `✓ The query is valid and returns ${r.columns ? r.columns.length : "some"} column(s).`),
          r.columns && r.columns.length ? h("div", { class: "pcols" }, r.columns.map((x) => h("span", { class: "chip static" }, x))) : null)
          : h("ul", { class: "errors", "data-role": "picker-errors" }, r.messages.map((m) => h("li", {}, m)))) : h("small", { class: "help" }, "Validate the query before using it: it runs read-only, as a sub-select."));
    }
    mount(body, ...parts);
    enableNow();
  }
  const enableNow = () => { enable(ready()); };
  paint(); loadSchemas();
  return modal;
}

// ---------- the properties block of a Source / Target ----------
/**
 * The pieces every Source / Target / Lookup-source properties block is made of: the connection list and the chosen connection, the connection
 * drop-down (choosing one opens the selection window), the function that opens that window, the rows describing what is selected and the
 * problems still open. Shared so the standard layout (endpointSection) and the Source layout (source_ui.js) behave identically.
 * ctx: touch, refreshPanel, connectionList() -> [{id, name, type, config}], checkNode (to validate a Source query).
 */
export function endpointControls(node, ctx, opts = {}) {
  const c = node.config, role = roleOf(node.type), info = ROLE[role];
  const conns = (ctx.connectionList && ctx.connectionList()) || [];
  const conn = conns.find((x) => x.name === c.connection) || null;
  const options = [["", "— select a connection —"], ...conns.map((x) => [x.name, `${x.name} (${typeLabel(x.type)})`])];
  if (c.connection && !conn) options.push([c.connection, `${c.connection} (not found)`]);

  const check = (sql) => ctx.checkNode(node, (cfg) => { delete cfg.object; delete cfg.path; cfg.query = sql; })
    .then((r) => { const mine = errorsByNode(r.errors || [])[node.id] || []; const cols = (r.fields || {})[node.id]; return { ok: mine.length === 0, messages: mine, columns: cols || undefined }; });
  const pick = (target = conn, mode) => openObjectPicker({ node, conn: target, checkQuery: role === "source" ? check : null,
    mode: mode || (isIndirect(node) && isFileType(target.type) ? "list" : "file"),          // an Indirect Source first asks for its list file
    onPick: (sel) => { const r = applySelection(node, sel, target.type); if (r.ok) { ctx.touch(); ctx.refreshPanel(); } return r; } });

  const select = h("select", { "data-role": "endpoint-connection", on: { change: (e) => {
    const next = conns.find((x) => x.name === e.target.value) || null;
    const r = selectConnection(node, next, conn);
    if (!r.changed) return;
    ctx.touch(); ctx.refreshPanel();
    if (next) pick(next);                                    // choosing a connection leads straight to choosing the file / table / query
  } } }, options.map(([v, l]) => h("option", { value: v }, l)));
  select.value = c.connection || "";

  const rows = describeEndpoint(node, conn), problems = endpointProblems(node, conn, opts);
  const verb = !conn ? null : isFileType(conn.type) ? (isIndirect(node) ? (c.list_file ? "Change list file…" : "Select list file…") : c.path ? "Change file…" : "Select file…") : (c.object || c.query ? `Change ${info.objectNoun}…` : `Select ${info.objectNoun}…`);
  return { c, role, info, conns, conn, select, pick, rows, problems, verb };
}

/**
 * The nodes the Source / Target form starts with: the connection choice and the selected-object block.
 * (The standard Source has its own layout, source_ui.js; Target and the Lookup source use this one.)
 */
export function endpointSection(node, ctx, opts = {}) {
  const { info, conns, conn, select, pick, rows, problems, verb } = endpointControls(node, ctx, opts);
  const block = h("div", { class: "endpoint", "data-role": "endpoint" },
    h("h4", {}, `${info.label} properties`),
    h("dl", {}, rows.flatMap((r) => [h("dt", {}, r.label), h("dd", { class: r.empty ? "empty" : "", "data-field": r.label }, r.value)])),
    verb ? h("button", { class: "btn small", type: "button", "data-action": "select-object", on: { click: () => pick() } }, verb) : null);
  return [
    fld("Connection", select, conns.length ? "Choose where this " + info.label.toLowerCase() + " reads from or writes to. Connections are created on the Connections page (db_… for databases, ff_… for files)."
      : "There are no connections yet. Create one on the Connections page first."),
    block,
    conn && problems.length ? h("ul", { class: "errors", "data-role": "endpoint-problems" }, problems.map((m) => h("li", {}, m))) : null,
  ].filter(Boolean);
}

export { closeModal };
