// M46: the SQL Editor. Database Explorer (left), query tabs and results (centre), object properties (right).
import { h, mount, toast, fmtTime } from "./ui.js";
import { api, get, post, del } from "./api.js";
import { icon, emptyState, loadingState } from "./components.js";
import { currentWorkspace } from "./pages.js";
import { openModal } from "./modal.js";
import { formatSql, scanDialect } from "./sql_logic.js";
import * as L from "./workbench_logic.js";
import * as W from "./workbench.js";

let store = null;      // tabs, results and sessions survive moving to another page; SQL drafts also survive a reload

function loadStore() {
  const key = W.storage.key("sql");
  if (store && store.key === key) return store;
  const saved = W.storage.load("sql");
  const tabs = (saved?.tabs || []).map((t) => ({ ...t, run: null }));
  store = { key, tabs, active: saved?.active || tabs[0]?.id || null, closed: [], bottom: "results" };
  if (!tabs.length) addTab();
  return store;
}
function persist() {
  W.storage.save("sql", { active: store.active, tabs: store.tabs.map(({ id, name, connectionId, database, text, saved, scriptId }) => ({ id, name, connectionId, database, text, saved, scriptId })) });
}
function addTab(patch = {}) {
  const t = { id: crypto.randomUUID(), name: L.nextName(store.tabs), text: "", saved: "", connectionId: store.tabs.find((x) => x.id === store.active)?.connectionId || null, database: null, scriptId: null, run: null, ...patch };
  store.tabs.push(t);
  store.active = t.id;
  return t;
}

export async function sqlPage(root) {
  mount(root, loadingState());
  const { current } = await currentWorkspace();
  if (!current) { mount(root, emptyState({ title: "No workspace" })); return {}; }
  const connections = (await get(`/connections?workspace_id=${current.id}`)).filter((c) => c.type === "postgres" || c.type === "mysql");
  loadStore();
  const tab = () => store.tabs.find((t) => t.id === store.active);
  const connOf = (t) => connections.find((c) => c.id === t?.connectionId);
  let editor = null, alive = true, groups = [];

  const tabsEl = h("div", { class: "wb-tabs", role: "tablist", "data-role": "sql-tabs" });
  const toolbar = h("div", { class: "wb-toolbar", "data-role": "sql-toolbar" });
  const statusEl = h("div", { class: "wb-status", "data-role": "sql-conn-status", role: "status" });
  const editorHost = h("div", { class: "wb-editor", "data-role": "sql-editor-host" });
  const treeEl = h("div", { class: "wb-tree", "data-role": "db-tree" });
  const resultsHead = h("div", { class: "wb-subtabs" });
  const resultsBody = h("div", { class: "wb-results-body", "data-role": "results-body" });
  const propsBody = h("div", { class: "wb-props-body", "data-role": "object-props" }, h("p", { class: "help" }, "Select an object in the explorer."));

  // ---------------------------------------------------------------- connection
  async function connect(t) {
    if (!t.connectionId) throw new Error("Choose a connection for this tab first.");
    if (t.session) return t.session;
    t.session = await post("/sql/sessions", { connection_id: t.connectionId, database: t.database || null });
    t.database = t.session.database;
    persist(); if (alive) { drawToolbar(); loadCompletions(t); }
    return t.session;
  }
  async function disconnect(t) {
    if (t.session?.in_transaction && !(await W.confirmBox("Open transaction", "Disconnecting rolls back the open transaction.", "Roll back and disconnect"))) return false;
    if (t.session) await del(`/sql/sessions/${t.session.session_id}`).catch(() => {});
    t.session = null; t.run = null; drawToolbar(); drawResults();
    return true;
  }
  async function loadCompletions(t) {
    const c = connOf(t);
    if (!c || !t.database || store.active !== t.id || !editor) return;
    try {
      const schema = c.type === "mysql" ? t.database : "public";
      const out = await get(`/sql/connections/${c.id}/completions?database=${encodeURIComponent(t.database)}&schema=${encodeURIComponent(schema)}`);
      if (alive && store.active === t.id) editor.setSchema(c.type, out.tables);
    } catch { /* autocomplete then offers keywords only */ }
  }
  async function changeConnection(id) {
    const t = tab();
    if (!(await disconnect(t))) return drawToolbar();
    t.connectionId = id || null; t.database = null;
    editor?.forget(t.id); persist(); show(); drawTree();
  }

  // ---------------------------------------------------------------- execution
  async function run(mode, confirm = false, fixed = null) {
    const t = tab();
    if (t.busy) return;
    const selected = fixed ? "" : editor.selection();
    const sql = fixed?.sql ?? (selected.trim() && mode !== "script" ? selected : editor.text());
    const effective = fixed?.mode ?? (selected.trim() && mode !== "script" ? "script" : mode);
    const cursor = fixed?.cursor ?? L.codePointOffset(sql, editor.cursor());
    if (!sql.trim()) { toast("There is no SQL to run", "error"); return; }
    t.busy = true; drawToolbar();
    try {
      await connect(t);
      store.bottom = "results"; t.run = { running: true }; drawResults();
      const out = await api("POST", `/sql/sessions/${t.session.session_id}/execute`, { connection_id: t.connectionId, sql, mode: effective, cursor, confirm, max_rows: Number(t.maxRows || 1000) });
      t.session.in_transaction = out.in_transaction;
      t.run = { ...out, shown: Math.max(0, out.results.map((r) => !!r.columns).lastIndexOf(true)), view: { offset: 0, sort: null, desc: false } };
      if (out.results.some((r) => r.status !== "ok" || !r.columns)) store.bottom = out.results.some((r) => r.columns) && out.results.every((r) => r.status === "ok") ? "results" : "messages";
    } catch (e) {
      const needs = e.status === 409 && e.data?.detail?.confirm;
      t.run = null;
      if (needs) {
        t.busy = false; drawToolbar(); drawResults();
        const d = e.data.detail;
        if (await W.confirmBox("Confirm destructive SQL", [`This will run on ${d.connection} (database ${d.database}):`, ...d.confirm.map((c) => `${c.reason}: ${c.statement}`)], "Run anyway")) return run(mode, true, { sql, mode: effective, cursor });
        return;
      }
      if (e.status === 404) t.session = null;
      t.run = { error: e.message }; store.bottom = "messages";
    } finally {
      t.busy = false;
    }
    if (alive) { drawToolbar(); drawResults(); }
  }
  async function cancel() {
    const t = tab();
    if (t.session) { const r = await post(`/sql/sessions/${t.session.session_id}/cancel`); if (!r.cancelled) toast("Nothing is running"); }
  }

  // ---------------------------------------------------------------- scripts and history
  async function save(asNew = false) {
    const t = tab();
    let name = t.name;
    if (!t.scriptId || asNew) {
      name = await W.promptBox("Save SQL script", "Script name", t.scriptId ? `${t.name} copy` : t.name, (v) => (v.trim() ? null : "Enter a name."));
      if (!name) return;
    }
    const sent = t.text;
    const body = { name, content: sent, connection_id: t.connectionId, overwrite: !!t.scriptId && !asNew };
    let out;
    try { out = await post("/sql/scripts", body); }
    catch (e) {
      if (e.status !== 409 || !(await W.confirmBox("Replace script?", `A script named "${name}" already exists.`, "Replace"))) throw e;
      out = await post("/sql/scripts", { ...body, overwrite: true });
    }
    Object.assign(t, { name: out.name, scriptId: out.id, saved: sent });
    toast(out.redacted ? "Saved. Passwords in the SQL were masked in the saved copy." : "Script saved", "ok");
    persist(); drawTabs();
  }
  async function scripts() {
    const list = await get("/sql/scripts");
    const body = h("div", {}, list.length ? h("table", { class: "wb-table" }, h("tbody", {}, list.map((s) => h("tr", {},
      h("td", {}, h("button", { class: "btn ghost small", type: "button", on: { click: () => { m.close(true); const old = store.tabs.find((t) => t.scriptId === s.id); if (old) store.active = old.id; else addTab({ name: s.name, text: s.content, saved: s.content, scriptId: s.id, connectionId: connections.some((c) => c.id === s.connection_id) ? s.connection_id : tab()?.connectionId }); persist(); show(); } } }, s.name)),
      h("td", { class: "help" }, fmtTime(s.updated_at)),
      h("td", {}, h("button", { class: "btn small danger", type: "button", on: { click: W.safely(async () => { if (await W.confirmBox("Delete script", `Delete "${s.name}"?`, "Delete")) { await del(`/sql/scripts/${s.id}`); store.tabs.filter((t) => t.scriptId === s.id).forEach((t) => { t.scriptId = null; t.saved = ""; }); drawTabs(); } }) } }, "Delete"))))))
      : h("p", { class: "help" }, "No saved scripts yet. Press Ctrl+S to save the current tab."));
    const m = openModal({ title: "Saved scripts", body });
  }

  async function drawHistory() {
    const q = h("input", { type: "text", placeholder: "Search history", value: store.hq || "", "data-role": "history-search" });
    const conn = h("select", { value: store.hc || "", "aria-label": "Connection" }, h("option", { value: "" }, "All connections"), connections.map((c) => h("option", { value: c.id }, c.name)));
    const state = h("select", { value: store.hs || "", "aria-label": "Status" }, ["", "ok", "error", "cancelled"].map((s) => h("option", { value: s }, s || "Any status")));
    const list = h("div", { class: "wb-scroll", "data-role": "history-list" });
    const load = W.safely(async () => {
      Object.assign(store, { hq: q.value, hc: conn.value, hs: state.value });
      const rows = await get(`/sql/history?${new URLSearchParams(Object.entries({ q: q.value, connection_id: conn.value, status: state.value }).filter(([, v]) => v))}`);
      const reopen = (r) => { const t = addTab({ text: r.statement, connectionId: connections.some((c) => c.id === r.connection_id) ? r.connection_id : null, database: r.database_name }); persist(); show(); return t; };
      mount(list, h("table", { class: "wb-table" }, h("thead", {}, h("tr", {}, ["Executed", "Connection", "Status", "Time", "Rows", "SQL", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, fmtTime(r.executed_at)), h("td", {}, r.connection_name), h("td", { class: r.status === "ok" ? "" : "wb-error" }, r.status),
          h("td", {}, `${r.duration_ms} ms`), h("td", {}, r.affected_rows ?? r.row_count ?? ""), h("td", { class: "wb-sqlcell", title: r.error || r.statement }, r.statement, r.error ? h("div", { class: "wb-error" }, r.error) : null),
          h("td", {}, h("button", { class: "btn small", type: "button", "data-action": "history-open", on: { click: () => reopen(r) } }, "Open"),
            h("button", { class: "btn small", type: "button", on: { click: W.safely(async () => { const t = reopen(r); if (t.connectionId) await run("script"); }) } }, "Run again")))))));
    });
    [q, conn, state].forEach((el) => el.addEventListener("change", load));
    mount(resultsBody, h("div", { class: "wb-filterbar" }, q, conn, state), list);
    await load();
  }

  // ---------------------------------------------------------------- results grid
  async function drawGrid(t, r) {
    const v = t.run.view;
    const page = await get(`/sql/sessions/${t.session.session_id}/results/${r.result}?offset=${v.offset}&limit=200${v.sort === null ? "" : `&sort=${v.sort}&desc=${v.desc}`}`);
    if (!alive || store.active !== t.id || store.bottom !== "results") return;
    let anchor = null, end = null;
    const cells = page.rows.map(() => []);
    const paint = () => cells.forEach((row, i) => row.forEach((td, j) => td.classList.toggle("sel", !!anchor && i >= Math.min(anchor[0], end[0]) && i <= Math.max(anchor[0], end[0]) && j >= Math.min(anchor[1], end[1]) && j <= Math.max(anchor[1], end[1]))));
    const pick = (e, i, from, to) => { if (e.shiftKey && anchor) end = [i, to]; else { anchor = [i, from]; end = [i, to]; } paint(); grid.focus(); };
    const copy = () => anchor && W.copyText(L.cellsToText(page.rows, anchor[0], end[0], anchor[1], end[1]));
    const header = (c, j) => {
      const th = h("th", { title: c.type }, h("button", { type: "button", class: "wb-sort", on: { click: () => { v.desc = v.sort === j ? !v.desc : false; v.sort = j; v.offset = 0; drawResults(); } } },
        c.name, v.sort === j ? (v.desc ? " ▼" : " ▲") : ""), h("small", {}, c.type));
      const grip = h("span", { class: "wb-grip", "aria-hidden": "true" });
      grip.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        const x = e.clientX, w = th.getBoundingClientRect().width;
        const move = (ev) => { th.style.minWidth = th.style.maxWidth = `${Math.max(48, w + ev.clientX - x)}px`; };
        const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
        window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
      });
      th.appendChild(grip);
      return th;
    };
    const grid = h("div", { class: "wb-scroll", tabindex: "0", "data-role": "result-grid" }, h("table", { class: "wb-table wb-grid" },
      h("thead", {}, h("tr", {}, h("th", {}, "#"), page.columns.map(header))),
      h("tbody", {}, page.rows.map((row, i) => h("tr", {}, h("th", { on: { click: (e) => pick(e, i, 0, row.length - 1) } }, String(v.offset + i + 1)),
        row.map((value, j) => { const td = h("td", { class: value === null ? "null" : "", title: value === null ? "NULL" : String(value).slice(0, 2000), on: { click: (e) => pick(e, i, j, j) } }, value === null ? "NULL" : String(value)); cells[i][j] = td; return td; }))))));
    grid.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "c") { e.preventDefault(); copy(); } });
    const exportAs = (format) => W.safely(() => W.download(`/sql/sessions/${t.session.session_id}/results/${r.result}/export?format=${format}${v.sort === null ? "" : `&sort=${v.sort}&desc=${v.desc}`}`, `${t.name}.${format}`));
    const button = (label, onClick, disabled, action) => h("button", { class: "btn small", type: "button", disabled, "data-action": action, on: { click: onClick } }, label);
    mount(resultsBody, h("div", { class: "wb-filterbar", "data-role": "result-summary" },
      h("span", {}, `${page.total} row${page.total === 1 ? "" : "s"} fetched · ${r.duration_ms} ms`, r.affected !== null && r.affected !== undefined ? ` · ${r.affected} affected` : ""),
      r.truncated ? h("strong", { class: "wb-warn" }, `Limited to ${r.row_count} rows: raise "Max rows" to fetch more`) : null, h("span", { class: "spacer" }),
      button("Copy", copy, false, "copy-cells"), button("Export CSV", exportAs("csv"), false, "export-csv"), button("Export JSON", exportAs("json"), false, "export-json"),
      button("‹ Prev", () => { v.offset = Math.max(0, v.offset - 200); drawResults(); }, v.offset === 0, "page-prev"),
      h("span", { class: "help" }, `${page.total ? v.offset + 1 : 0}–${v.offset + page.rows.length}`),
      button("Next ›", () => { v.offset += 200; drawResults(); }, v.offset + 200 >= page.total, "page-next")), grid);
  }
  function drawResults() {
    const t = tab(), out = t?.run, list = out?.results || [];
    const head = (key, label) => h("button", { type: "button", class: `wb-subtab${store.bottom === key ? " on" : ""}`, "data-action": `bottom-${key}`, on: { click: () => { store.bottom = key; drawResults(); } } }, label);
    const sets = list.filter((r) => r.columns);
    mount(resultsHead, head("results", "Results"), head("messages", "Messages"), head("history", "History"),
      store.bottom === "results" && sets.length > 1 ? h("select", { value: String(out.shown), "aria-label": "Result set", on: { change: (e) => { out.shown = Number(e.target.value); out.view = { offset: 0, sort: null, desc: false }; drawResults(); } } },
        list.map((r, i) => (r.columns ? h("option", { value: String(i) }, `Result of statement ${r.index + 1}`) : null))) : null);
    if (store.bottom === "history") return void drawHistory().catch(W.fail);
    if (out?.running) return void mount(resultsBody, loadingState("Running… (Cancel stops it)"));
    if (store.bottom === "messages") {
      if (out?.error) return void mount(resultsBody, h("div", { class: "wb-scroll" }, h("p", { class: "wb-error", role: "alert", "data-role": "run-error" }, out.error)));
      if (!list.length) return void mount(resultsBody, h("p", { class: "help wb-pad" }, "Messages appear here after a run."));
      const skipped = out.total_statements - new Set(list.map((r) => r.index)).size;
      return void mount(resultsBody, h("div", { class: "wb-scroll", "data-role": "messages" }, list.map((r) => h("div", { class: `wb-msg ${r.status}` },
        h("strong", {}, r.status === "ok" ? "Query executed successfully." : r.status === "cancelled" ? "Query cancelled." : "Query failed."),
        h("code", {}, r.sql.slice(0, 300)), r.error ? h("div", { class: "wb-error", role: "alert" }, r.error) : null,
        h("div", {}, r.affected !== null && r.affected !== undefined ? `Rows affected: ${r.affected} · ` : r.columns ? `Rows fetched: ${r.row_count} · ` : "", `Execution time: ${(r.duration_ms / 1000).toFixed(3)} s`),
        r.messages.map((m) => h("div", { class: "help" }, m)))), skipped > 0 ? h("p", { class: "wb-warn" }, `${skipped} later statement${skipped === 1 ? " was" : "s were"} not run.`) : null));
    }
    const shown = list[out?.shown];
    if (!shown?.columns || !t.session) return void mount(resultsBody, h("p", { class: "help wb-pad" }, "Run a query (Ctrl+Enter) to see rows here."));
    drawGrid(t, shown).catch((e) => mount(resultsBody, h("p", { class: "wb-error wb-pad" }, e.message)));
  }

  // ---------------------------------------------------------------- database explorer
  const enc = encodeURIComponent;
  function node(label, { kind = "folder", load, menu, open, select } = {}) {
    const children = h("ul", { hidden: true });
    let loaded = false;
    const toggle = W.safely(async (force) => {
      if (!load) return;
      const opening = force === true || children.hasAttribute("hidden");
      if (!opening) { children.setAttribute("hidden", ""); li.classList.remove("open"); return; }
      children.removeAttribute("hidden"); li.classList.add("open");
      if (!loaded || force === true) {
        mount(children, h("li", { class: "help" }, "Loading…"));
        try { const items = await load(); mount(children, items.length ? items : h("li", { class: "help" }, "(empty)")); loaded = true; }
        catch (e) { mount(children, h("li", { class: "wb-error" }, e.message)); }
      }
    });
    const items = [...(menu ? menu() : []), load ? ["Refresh", () => toggle(true)] : null];
    const row = h("div", { class: "wb-node", role: "treeitem", tabindex: "0", "data-node": label, title: label,
      on: { click: () => { select?.(); toggle(); }, dblclick: () => open?.(), contextmenu: (e) => items.length && W.contextMenu(e, items), keydown: (e) => { if (e.key === "Enter") { select?.(); toggle(); } } } },
      h("span", { class: "wb-twisty" }, load ? "▸" : ""), icon(kind, 14), h("span", { class: "wb-label" }, label),
      items.length ? h("button", { type: "button", class: "wb-more", "aria-label": `Actions for ${label}`, on: { click: (e) => { e.stopPropagation(); W.contextMenu(e, items); } } }, "⋯") : null);
    const li = h("li", {}, row, children);
    li.expand = () => toggle(true);
    return li;
  }
  const insertSql = (c, database, sql) => { addTab({ connectionId: c.id, database, text: sql }); persist(); show(); };
  const script = (c, database, schema, name, action, group = "tables") => W.safely(async () => insertSql(c, database, (await get(`/sql/connections/${c.id}/template?${new URLSearchParams({ database, schema, name, action, group })}`)).sql));
  const quote = (c, n) => (c.type === "mysql" ? `\`${n.replaceAll("`", "``")}\`` : `"${n.replaceAll('"', '""')}"`);
  const properties = (c, database, schema, o, group, show_ = "columns") => W.safely(async () => {
    mount(propsBody, loadingState());
    const d = await get(`/sql/connections/${c.id}/object?${new URLSearchParams({ database, schema, name: o.name, group, ...(o.extra ? { extra: o.extra } : {}) })}`);
    mount(propsBody, h("h4", {}, `${schema}.${o.name}`), h("p", { class: "help" }, `${c.name} · ${group.replace("_", " ")}`, o.extra ? ` · ${o.extra}` : ""),
      d.columns.length ? [h("h5", {}, "Columns"), h("table", { class: "wb-table" }, h("tbody", {}, d.columns.map((col) => h("tr", { title: `${col.nullable ? "NULL allowed" : "NOT NULL"}${col.default ? `, default ${col.default}` : ""}` }, h("td", {}, col.primary_key ? "🔑 " : "", col.name), h("td", { class: "help" }, col.type, col.nullable ? "" : " *")))))] : null,
      d.indexes.length ? [h("h5", {}, "Indexes"), d.indexes.map((i) => h("p", { class: "wb-code" }, `${i.name}: ${i.definition}`))] : null,
      d.definition ? [h("h5", {}, "Definition"), h("pre", { class: "wb-code", "data-role": "definition" }, d.definition), h("button", { class: "btn small", type: "button", on: { click: () => insertSql(c, database, d.definition) } }, "Open in editor")] : null);
    if (show_ === "show") propsEl.classList.remove("collapsed");
  });
  function objectNode(c, database, schema, group, o) {
    const table = group === "tables", view = group === "views" || group === "materialized_views";
    const full = `${quote(c, schema)}.${quote(c, o.name)}`;
    const openData = W.safely(async () => { insertSql(c, database, `SELECT * FROM ${full}\nLIMIT 200;`); await run("script"); });
    const drop = { tables: "TABLE", views: "VIEW", materialized_views: "MATERIALIZED VIEW" }[group];
    return node(o.name, { kind: table || view ? "list" : "file", select: group === "sequences" || group === "types" ? null : properties(c, database, schema, o, group), open: table || view ? openData : null,
      menu: () => [
        table || view ? ["View data", openData] : null,
        table ? ["Edit data (UPDATE script)", script(c, database, schema, o.name, "update")] : null,
        table ? ["Open structure", properties(c, database, schema, o, group, "show")] : ["View definition", properties(c, database, schema, o, group, "show")],
        table || view ? ["Generate SELECT", script(c, database, schema, o.name, "select", group)] : null,
        ...(table ? ["insert", "update", "delete", "create"].map((a) => [`Generate ${a === "create" ? "CREATE TABLE" : a.toUpperCase()}`, script(c, database, schema, o.name, a)]) : []),
        table ? ["Truncate table…", () => insertSql(c, database, `TRUNCATE TABLE ${full};`), true] : null,
        drop ? [`Drop ${drop.toLowerCase()}…`, () => insertSql(c, database, `DROP ${drop} ${full};`), true] : null,
      ].filter(Boolean) });
  }
  const groupNodes = (c, database, schema) => groups.map((g) => node(g.replace("_", " ").replace(/^./, (x) => x.toUpperCase()), { load: async () => {
    const out = await get(`/sql/connections/${c.id}/tree?database=${enc(database)}&schema=${enc(schema)}&group=${g}`);
    return out.objects.map((o) => objectNode(c, database, schema, g, o));
  } }));
  function drawTree() {
    const c = connOf(tab());
    if (!c) return void mount(treeEl, h("p", { class: "help wb-pad" }, connections.length ? "Choose a connection to browse it." : "No PostgreSQL or MySQL connection yet. Create one on the Connections page."));
    const rootNode = node(c.name, { kind: "database", menu: () => [["Create database (script)", () => insertSql(c, null, `CREATE DATABASE ${quote(c, "new_database")};`)]], load: async () => {
      const out = await get(`/sql/connections/${c.id}/tree`);
      groups = out.groups;
      return out.databases.map((database) => node(database, { kind: "database",
        menu: () => [["Drop database…", () => insertSql(c, c.config.database, `DROP DATABASE ${quote(c, database)};`), true], c.type === "postgres" ? ["Create schema (script)", () => insertSql(c, database, "CREATE SCHEMA new_schema;")] : null].filter(Boolean),
        load: async () => {
          if (c.type === "mysql") return groupNodes(c, database, database);
          const s = await get(`/sql/connections/${c.id}/tree?database=${enc(database)}`);
          return s.schemas.map((schema) => node(schema, { menu: () => [["Drop schema…", () => insertSql(c, database, `DROP SCHEMA ${quote(c, schema)};`), true]], load: async () => groupNodes(c, database, schema) }));
        } }));
    } });
    mount(treeEl, h("ul", { role: "tree" }, rootNode));
    rootNode.expand();
  }

  // ---------------------------------------------------------------- toolbar, tabs
  function drawToolbar() {
    const t = tab(), c = connOf(t);
    const select = h("select", { value: t.connectionId || "", "data-role": "sql-connection", "aria-label": "Connection", disabled: t.busy, on: { change: W.safely((e) => changeConnection(e.target.value)) } },
      h("option", { value: "" }, "Choose a connection…"), connections.map((x) => h("option", { value: x.id }, `${x.name} (${x.type === "mysql" ? "MySQL" : "PostgreSQL"})`)));
    const b = (action, label, onClick, { disabled = false, title, primary } = {}) => h("button", { class: `btn small${primary ? " primary" : ""}`, type: "button", "data-action": action, disabled, title: title || label, on: { click: W.safely(onClick) } }, label);
    mount(toolbar, select,
      t.session ? b("disconnect", "Disconnect", () => disconnect(t), { disabled: t.busy }) : b("connect", "Connect", () => connect(t), { disabled: !c }),
      b("test-connection", "Test", async () => { const r = await post(`/connections/${c.id}/test`); toast(r.ok ? `Connection works: ${r.server_version}` : r.error, r.ok ? "ok" : "error"); }, { disabled: !c }),
      h("a", { class: "btn small ghost", href: "#/connections", title: "Create and manage connections" }, "Manage"),
      h("span", { class: "wb-sep" }),
      b("run", "▶ Run", () => run("current"), { disabled: !c || t.busy, primary: true, title: "Run the selection, or the statement at the cursor (Ctrl+Enter)" }),
      b("run-selected", "Run selected", () => (editor.selection().trim() ? run("current") : toast("Select some SQL first")), { disabled: !c || t.busy }),
      b("run-script", "Run script", () => run("script"), { disabled: !c || t.busy, title: "Run the entire script (Ctrl+Shift+Enter)" }),
      b("cancel", "Cancel", cancel, { disabled: !t.busy }),
      h("span", { class: "wb-sep" }),
      b("format", "Format", () => { const sel = c?.type === "mysql" ? "mysql" : "postgres"; editor.setText(formatSql(editor.text(), scanDialect(sel))); }),
      b("comment", "Comment", () => editor.comment(), { title: "Comment or uncomment lines (Ctrl+/)" }),
      b("find", "Find", () => editor.find(), { title: "Find and replace (Ctrl+F)" }),
      b("clear", "Clear", () => { editor.setText(""); editor.focus(); }, { title: "Clear the editor (undo brings it back)" }),
      b("save-script", "Save", () => save(), { title: "Save script (Ctrl+S)" }),
      b("save-script-as", "Save as", () => save(true)),
      b("scripts", "Scripts", scripts),
      store.closed.length ? b("reopen-tab", "Reopen tab", () => { const old = store.closed.pop(); store.tabs.push(old); store.active = old.id; persist(); show(); }) : null,
      h("label", { class: "wb-inline" }, "Max rows", h("select", { value: String(t.maxRows || 1000), on: { change: (e) => { t.maxRows = e.target.value; } } }, ["100", "1000", "10000", "50000"].map((n) => h("option", { value: n }, n)))));
    mount(statusEl, h("span", { class: `wb-dot${t.session ? " on" : ""}` }), t.session ? `Connected: ${c?.name} · database ${t.session.database}` : c ? `Not connected: ${c.name} (connects on first run)` : "No connection selected",
      t.session?.read_only ? h("strong", { class: "wb-warn" }, " · read-only") : null,
      t.session?.in_transaction ? [h("strong", { class: "wb-warn" }, " · transaction open "), b("commit", "Commit", () => run("script", false, { sql: "COMMIT", mode: "script", cursor: 0 })), b("rollback", "Rollback", () => run("script", false, { sql: "ROLLBACK", mode: "script", cursor: 0 }))] : null);
  }
  function drawTabs() {
    W.tabStrip(tabsEl, store.tabs, store.active, { dirty: L.isDirty, onSelect: (id) => { store.active = id; persist(); show(); drawTree(); },
      onNew: () => { addTab(); persist(); show(); },
      onRename: W.safely(async (t) => { const name = await W.promptBox("Rename tab", "Name", t.name, (v) => (v.trim() ? null : "Enter a name.")); if (name) { t.name = name; t.scriptId = null; t.saved = ""; persist(); drawTabs(); } }),
      onClose: W.safely(async (t) => {
        if (t.busy) return toast("Cancel the running query first");
        if (L.isDirty(t) && !(await W.confirmBox("Close unsaved tab?", `"${t.name}" has SQL that is not saved. You can bring it back with Reopen tab until you reload the page.`, "Close tab"))) return;
        if (!(await disconnect(t))) return;
        store.tabs = store.tabs.filter((x) => x !== t); store.closed.push(t); editor.forget(t.id);
        if (store.active === t.id) store.active = store.tabs.at(-1)?.id || null;
        if (!store.tabs.length) addTab();
        persist(); show();
      }) });
  }
  function show() {
    const t = tab(), c = connOf(t);
    drawTabs(); drawToolbar(); drawResults();
    editor.open(t.id, { value: t.text, lang: "sql", dialect: c?.type });
    loadCompletions(t);
  }

  // ---------------------------------------------------------------- layout
  const collapse = (el, label) => h("button", { class: "iconbtn", type: "button", title: `Show or hide ${label}`, "aria-label": `Show or hide ${label}`, "data-action": `toggle-${label}`, on: { click: () => el.classList.toggle("collapsed") } }, icon("menu", 14));
  const explorerEl = h("section", { class: "wb-side left", "aria-label": "Database Explorer" });
  mount(explorerEl, h("header", {}, h("strong", {}, "Database Explorer"), h("button", { class: "iconbtn", type: "button", title: "Refresh", "aria-label": "Refresh explorer", on: { click: drawTree } }, icon("refresh", 14))), treeEl);
  const propsEl = h("section", { class: `wb-side right${window.innerWidth < 1500 ? " collapsed" : ""}`, "aria-label": "Properties" }, h("header", {}, h("strong", {}, "Properties")), propsBody);
  const bottom = h("section", { class: "wb-bottom", "aria-label": "Query results" }, resultsHead, resultsBody);
  mount(root, h("div", { class: "wb", "data-page": "sql" }, explorerEl, W.splitter(explorerEl, "x"),
    h("div", { class: "wb-center" }, h("div", { class: "wb-tabrow" }, collapse(explorerEl, "explorer"), tabsEl, collapse(bottom, "results"), collapse(propsEl, "properties")), toolbar, statusEl, editorHost, W.splitter(bottom, "y", -1), bottom),
    W.splitter(propsEl, "x", -1), propsEl));

  const guard = (fn) => () => { W.safely(fn)(); return true; };
  editor = await W.codeView(editorHost, {
    onChange: (id, text) => { const t = store.tabs.find((x) => x.id === id); if (t) { const was = L.isDirty(t); t.text = text; if (was !== L.isDirty(t)) drawTabs(); persist(); } },
    keys: [{ key: "Mod-Enter", run: guard(() => run("current")) }, { key: "Mod-Shift-Enter", run: guard(() => run("script")) }, { key: "Mod-s", preventDefault: true, run: guard(() => save()) }],
  });
  const unload = (e) => { if (store.tabs.some((t) => t.busy || t.session?.in_transaction)) e.preventDefault(); };
  window.addEventListener("beforeunload", unload);
  show(); drawTree();
  return { cleanup: () => { alive = false; editor.destroy(); W.closeContextMenu(); window.removeEventListener("beforeunload", unload); } };
}

