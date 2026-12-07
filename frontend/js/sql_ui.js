// M31: the SQL Transformation's properties panel.
// Six cards in the order of the milestone brief: General, Connection, SQL (editor, options, Test SQL), Parameters, Output Columns, Execution Information.
// It uses the same card look as the Lookup panel (lkp-card) and the same hooks the designer gives every panel: ctx.touch (marks the mapping changed and
// asks the engine to re-check), ctx.onFields (called when the engine's answer arrives), ctx.engineMessages (what the engine said about this node),
// ctx.connectionList, ctx.parameters (the mapping's parameters), ctx.lastStats (the last run), ctx.analyzeNow, ctx.testSql (a Data Preview of this node).
// Imported by forms.js; it must not import forms.js.
import { h, toast } from "./ui.js";
import { post } from "./api.js";
import { icon } from "./components.js";
import { typeLabel, testMessage } from "./connections.js";
import { rowsTable } from "./preview.js";
import { sqlCodeEditor } from "./sql_code_editor.js";
import * as L from "./sql_logic.js";

const tests = new WeakMap();            // node -> {state, result, error}: the last Test SQL, kept while the panel is redrawn
const stale = new WeakSet();            // nodes whose SQL changed after their output columns were saved
const sized = new WeakSet();
const MAX_SHOWN = 20;

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body, extra = null) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title), extra), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));   // replaceChildren(null) would insert the text "null"
const KIND_LABEL = { validation: "SQL validation", check: "Database check", execution: "Execution", other: "Message" };

/** Where the preview says a problem is: [{kind, text}] from a Test SQL answer and from the engine's live messages. */
export function problemList(messages, test) {
  const raw = [...(messages || [])];
  if (test && test.result) { raw.push(...(test.result.validation_errors || [])); if (test.result.error && test.result.error.message) raw.push(test.result.error.message); }
  if (test && test.error) raw.push(test.error);
  return [...new Set(raw)].map((text) => ({ kind: L.messageKind(text), text: String(text).replace(/^\[[^\]]+\]\s*/, "") }));
}

export function sqlProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  if (!c.execution_mode) c.execution_mode = "database";
  if (typeof c.sql !== "string") c.sql = "";
  if (!Array.isArray(c.parameters)) c.parameters = [];
  if (ctx.ensurePanelShare && !sized.has(node)) { sized.add(node); ctx.ensurePanelShare(0.6); }     // the canvas stays reachable above (drag the divider for more room)

  const meta = () => (ctx.lookupMeta && ctx.lookupMeta()) || {};
  const conns = (ctx.connectionList ? ctx.connectionList() : []) || [];
  const connTypes = Object.fromEntries(conns.map((x) => [x.name, x.type]));
  const dialect = () => L.dialectOf(c, connTypes);
  const mappingParams = () => [...(ctx.parameters ? ctx.parameters() : []).map((p) => p.name), "RUN_START", "RUN_DATE"];
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const changed = () => { t(); refresh(); };

  // ================================================================ 1 General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("sqt-general", "sql-general", "General", "sqlTerminal", [
    labelled("Transformation name", idControl, { role: "sql-name", hint: "Appears in logs and run results." }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "sql-description", placeholder: "What this SQL does (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
  ]);

  // ================================================================ 2 Connection
  const connBody = h("div", { class: "sqt-conn" });
  const connResult = h("small", { class: "help", "data-role": "sql-conn-result", role: "status" });
  const drawConnection = () => {
    const managed = c.execution_mode === "managed";
    const usable = conns.filter((x) => L.SQL_CONNECTION_TYPES.includes(x.type));
    const current = conns.find((x) => x.name === c.connection);
    const options = [["", usable.length ? "— select a database connection —" : "— no PostgreSQL or MySQL connection exists —"], ...usable.map((x) => [x.name, `${x.name}  ·  ${typeLabel(x.type)}`])];
    if (c.connection && !usable.some((x) => x.name === c.connection)) options.push([c.connection, `${c.connection}  ·  ${current ? `${typeLabel(current.type)} (no SQL support)` : "not found"}`]);
    const d = dialect();
    fill(connBody, 
      labelled("Execution mode", selectEl(c.execution_mode, L.EXECUTION_MODES, (v) => { c.execution_mode = v; if (v === "managed") delete c.connection; t(); drawConnection(); refresh(); }), { role: "sql-mode",
        hint: managed ? "The built-in SQLite engine runs the SQL over the incoming rows. Nothing leaves DataFlowX." : "The database runs the SQL; only the result comes back. Preferred when the data is in the database." }),
      managed ? null : labelled("Database connection", selectEl(c.connection || "", options, (v) => { c.connection = v; connResult.textContent = ""; t(); drawConnection(); refresh(); }), { role: "sql-connection" }),
      labelled("Database type / SQL dialect", h("input", { type: "text", value: d ? L.DIALECT_LABELS[d] : (managed ? L.MANAGED_LABEL : "Choose a connection"), disabled: true, "data-role": "sql-dialect" }), { hint: "The SQL is written in this dialect. It is never translated between databases." }),
      managed || !current ? null : h("div", { class: "sqt-row" }, h("button", { class: "btn small", type: "button", "data-action": "sql-test-connection", on: { click: testConnection } }, icon("plug", 14), "Test connection"), connResult));
  };
  async function testConnection() {
    const cn = conns.find((x) => x.name === c.connection);
    if (!cn) return;
    connResult.textContent = "Testing…";
    try { const r = await post(`/connections/${cn.id}/test`); connResult.textContent = testMessage(r); connResult.className = `help ${r.ok ? "ok" : "bad"}`; }
    catch (e) { connResult.textContent = `✗ ${(e && e.message) || "The connection could not be tested."}`; connResult.className = "help bad"; }
  }
  drawConnection();
  const connection = card("sqt-connection", "sql-connection-card", "Connection", "plug", connBody);

  // ================================================================ 3 SQL
  const messagesEl = h("ul", { class: "sqt-messages", "data-role": "sql-messages" });
  const drawMessages = () => {
    const list = problemList(ctx.engineMessages ? ctx.engineMessages(node) : [], null);
    fill(messagesEl, ...list.map((p) => h("li", { class: `sqt-msg ${p.kind}` }, h("span", { class: "sqt-kind" }, KIND_LABEL[p.kind]), p.text)));
    messagesEl.hidden = !list.length;
  };
  refreshers.push(drawMessages);
  const editor = sqlCodeEditor({
    value: c.sql, dialect, placeholder: "SELECT …  (use :name for parameters)", label: "SQL statement of the SQL Transformation",
    onInput: (text) => { c.sql = text; if ((c.output_columns || []).length) stale.add(node); t(); drawParams(); },
    onRun: () => runTest(),
  });
  const testBox = h("div", { class: "sqt-test", "data-role": "sql-test" });
  const testBtn = h("button", { class: "btn primary small", type: "button", "data-action": "sql-test", title: "Run the SQL on a sample (Ctrl+Enter): nothing is written", on: { click: () => runTest() } }, icon("play", 14), "Test SQL / Preview results");
  async function runTest() {
    const state = { state: "running" };
    tests.set(node, state); drawTest();
    try {
      if (!ctx.testSql) throw new Error("Testing is not available here.");
      state.result = await ctx.testSql(node);
      state.state = "done";
    } catch (e) { state.state = "done"; state.error = (e && e.message) || "The test could not run."; }
    tests.set(node, state); drawTest(); refresh();
  }
  function drawTest() {
    const test = tests.get(node);
    const sum = L.testSummary(test && test.state === "done" ? (test.error ? { error: { message: test.error } } : test.result) : null);
    testBtn.disabled = !!(test && test.state === "running");
    if (!test) { fill(testBox, h("p", { class: "help" }, "Test SQL runs the statement on a sample of the incoming rows (or on the database) and shows the columns, data types, rows, count and time. Nothing is written.")); return; }
    if (test.state === "running") { fill(testBox, h("p", { class: "help", role: "status" }, "Running the SQL…")); return; }
    const problems = problemList([], test);
    const out = test.result && (test.result.outputs || [])[0];
    fill(testBox, 
      h("p", { class: `sqt-summary ${sum.state}`, "data-role": "sql-test-summary", "data-state": sum.state, role: "status" }, sum.text),
      problems.length ? h("ul", { class: "sqt-messages" }, problems.map((p) => h("li", { class: `sqt-msg ${p.kind}` }, h("span", { class: "sqt-kind" }, KIND_LABEL[p.kind]), p.text))) : null,
      out && (out.columns || []).length ? rowsTable({ ...out, rows: (out.rows || []).slice(0, MAX_SHOWN) }) : null,
      out && (out.rows || []).length > MAX_SHOWN ? h("small", { class: "help" }, `Showing the first ${MAX_SHOWN} of ${out.row_count} row(s).`) : null);
  }
  drawTest();

  const numberInput = (key, def, min, max, label, hint) => labelled(label, h("input", { type: "number", min, max, value: c[key] ?? "", placeholder: String(def), "data-role": `sql-${key}`, on: { input: (e) => { c[key] = e.target.value; t(); } } }), { hint });
  const options = h("details", { class: "sqt-options", "data-role": "sql-options" }, h("summary", {}, "Input handling and limits"),
    h("div", { class: "sqt-optgrid" },
      labelled("Incoming rows", selectEl(c.input_mode || "auto", L.INPUT_MODES, (v) => { c.input_mode = v; changed(); }), { role: "sql-input-mode" }),
      labelled("Input table name", textEl(c.input_table || "", (v) => { c.input_table = v; t(); refresh(); }, { placeholder: L.DEFAULT_INPUT_TABLE, "data-role": "sql-input-table", spellcheck: "false" }), { hint: "How the SQL refers to the incoming rows." }),
      numberInput("timeout_seconds", L.DEFAULT_TIMEOUT, 1, 3600, "Query timeout (seconds)", "The query is stopped after this long."),
      numberInput("preview_limit", L.DEFAULT_PREVIEW_LIMIT, 1, 1000, "Preview row limit", "Test SQL and Data Preview keep at most this many rows.")));
  const inputNoteEl = h("p", { class: "help sqt-inputnote", "data-role": "sql-input-note" });
  refreshers.push(() => { inputNoteEl.textContent = L.inputNote(meta(), c); });
  const sqlCard = card("sqt-sql", "sql-editor-card", "SQL", "sqlTerminal", [editor.el, messagesEl, inputNoteEl, options, h("div", { class: "sqt-row" }, testBtn), testBox]);

  // ================================================================ 4 Parameters
  const paramBody = h("div", { class: "sqt-params", "data-role": "sql-params" });
  const paramProblems = h("ul", { class: "sqt-messages", "data-role": "sql-param-problems" });
  function drawParams() {
    const rows = c.parameters.map((p, i) => {
      const viaMapping = p.mapping_parameter !== undefined && p.mapping_parameter !== null && p.mapping_parameter !== "" || p.__mapping;
      const src = selectEl(viaMapping ? "mapping" : "value", [["value", "Value"], ["mapping", "Mapping parameter"]], (v) => {
        if (v === "mapping") { p.mapping_parameter = mappingParams()[0] || ""; p.__mapping = true; delete p.value; } else { delete p.mapping_parameter; delete p.__mapping; p.value = p.value ?? ""; }
        changed(); drawParams();
      }, { "aria-label": `Source of ${p.name}` });
      const val = viaMapping
        ? selectEl(p.mapping_parameter || "", [["", "— choose —"], ...mappingParams().map((n) => [n, n])], (v) => { p.mapping_parameter = v; changed(); }, { "aria-label": `Mapping parameter for ${p.name}` })
        : textEl(p.value ?? "", (v) => { p.value = v; t(); drawParamProblems(); }, { "aria-label": `Value of ${p.name}`, placeholder: "value" });
      return h("tr", { "data-role": "sql-param-row" },
        h("td", {}, textEl(p.name || "", (v) => { p.name = v; t(); drawParamProblems(); }, { "aria-label": "Parameter name", placeholder: "name", spellcheck: "false" })),
        h("td", {}, selectEl(p.type || "string", L.PARAM_TYPES.map((x) => [x, x]), (v) => { p.type = v; changed(); drawParamProblems(); }, { "aria-label": `Type of ${p.name}` })),
        h("td", {}, src), h("td", {}, val),
        h("td", {}, h("button", { class: "iconbtn danger", type: "button", title: "Remove parameter", "aria-label": `Remove parameter ${p.name}`, "data-action": "sql-param-remove", on: { click: () => { c.parameters.splice(i, 1); changed(); drawParams(); } } }, icon("trash", 14))));
    });
    fill(paramBody, 
      rows.length ? h("table", { class: "grid sqt-table" }, h("thead", {}, h("tr", {}, ["Parameter", "Data type", "Source", "Value or mapping parameter", ""].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, rows))
        : h("p", { class: "help" }, "No parameters. Write :name in the SQL where a value belongs; it is passed to the database separately from the SQL text, never pasted into it."),
      h("div", { class: "sqt-row" },
        h("button", { class: "btn small", type: "button", "data-action": "sql-param-add", on: { click: () => { c.parameters.push({ name: "", type: "string", value: "" }); t(); drawParams(); } } }, icon("plus", 14), "Add parameter"),
        h("button", { class: "btn small", type: "button", "data-action": "sql-param-detect", title: "Add a row for every :name used in the SQL", on: { click: () => { c.parameters = L.syncParameters(c.parameters, c.sql, L.scanDialect(dialect())); changed(); drawParams(); } } }, icon("search", 14), "Detect from SQL")));
    drawParamProblems();
  }
  function drawParamProblems() {
    const list = L.parameterProblems(c.parameters.map(({ __mapping, ...p }) => p), c.sql, L.scanDialect(dialect()), mappingParams());
    fill(paramProblems, ...list.map((x) => h("li", { class: "sqt-msg validation" }, h("span", { class: "sqt-kind" }, "SQL validation"), x)));
    paramProblems.hidden = !list.length;
  }
  drawParams();
  const params = card("sqt-params-card", "sql-params-card", "Parameters", "sliders", [paramBody, paramProblems]);

  // ================================================================ 5 Output columns
  const outBody = h("div", { class: "sqt-out", "data-role": "sql-output" });
  const saveColumns = (rows) => { c.output_columns = rows; t(); };
  const columnsNow = () => L.outputRows(meta(), c);
  function drawOutput() {
    const rows = columnsNow();
    const edit = (row, patch) => { saveColumns(L.mergeSavedColumns(c.output_columns, columnsNow()).map((o) => (o.name === row.name ? { ...o, ...patch } : o))); };
    const table = rows.length
      ? h("table", { class: "grid sqt-table" }, h("thead", {}, h("tr", {}, ["#", "Column name", "Data type", "Precision", "Scale", "Nullable", "Source"].map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, rows.map((r, i) => h("tr", { "data-role": "sql-out-row", "data-col": r.name },
          h("td", { class: "pv-rownum" }, String(i + 1)), h("td", {}, r.name),
          h("td", {}, selectEl(r.type || "", [["", r.type ? r.type : "unknown"], ...L.COLUMN_TYPES.filter((x) => x !== r.type).map((x) => [x, x])], (v) => { edit(r, v ? { type: v } : { type: undefined }); refresh(); }, { "aria-label": `Data type of ${r.name}` })),
          h("td", {}, h("input", { type: "number", min: 0, value: r.precision ?? "", "aria-label": `Precision of ${r.name}`, on: { change: (e) => edit(r, { precision: e.target.value === "" ? undefined : Number(e.target.value) }) } })),
          h("td", {}, h("input", { type: "number", min: 0, value: r.scale ?? "", "aria-label": `Scale of ${r.name}`, on: { change: (e) => edit(r, { scale: e.target.value === "" ? undefined : Number(e.target.value) }) } })),
          h("td", {}, r.nullable === null ? "—" : r.nullable ? "Yes" : "No"),
          h("td", { class: "help" }, r.source)))))
      : h("p", { class: "help", "data-role": "sql-out-empty" }, "The output columns appear when the SQL is valid and the incoming columns and the connection are known. They are exactly what the SQL returns.");
    fill(outBody, table,
      h("p", { class: "help" }, "Column names are what the database returns (PostgreSQL turns unquoted names into lower case: write AS \"NAME\" to keep upper case). A data type shows “unknown” until the database reports it or you save it."),
      h("div", { class: "sqt-row" },
        h("button", { class: "btn small", type: "button", "data-action": "sql-refresh-meta", on: { click: refreshMetadata } }, icon("refresh", 14), "Refresh metadata"),
        h("button", { class: "btn small", type: "button", "data-action": "sql-save-types", title: "Save the data types the last Test SQL detected", on: { click: saveDetected } }, icon("check", 14), "Save detected data types"),
        (c.output_columns || []).length ? h("button", { class: "btn small", type: "button", "data-action": "sql-clear-types", on: { click: () => { delete c.output_columns; changed(); } } }, "Clear saved columns") : null));
  }
  async function refreshMetadata() {
    try { if (ctx.analyzeNow) await ctx.analyzeNow(); toast("Output metadata refreshed.", "info"); } catch { toast("The metadata could not be refreshed.", "error"); }
    refresh();
  }
  function saveDetected() {
    const test = tests.get(node), out = test && test.result && (test.result.outputs || [])[0];
    if (!out || !(out.columns || []).length) { toast("Run Test SQL first: the data types are detected from the rows it returns.", "error"); return; }
    saveColumns(L.pinDetectedTypes(c.output_columns, out.columns)); refresh();
  }
  refreshers.push(drawOutput);
  const output = card("sqt-output", "sql-output-card", "Output Columns", "list", outBody);

  // ================================================================ 6 Execution information
  const infoBody = h("dl", { class: "sqt-info", "data-role": "sql-info" });
  function drawInfo() {
    const m = meta(), test = tests.get(node), d = dialect(), last = ctx.lastStats ? ctx.lastStats(node) : null;
    const ld = (last && last.details) || {};
    const preview = L.testSummary(test && test.state === "done" ? (test.error ? { error: { message: test.error } } : test.result) : null);
    const lastText = !last ? "Not run yet." : `${last.status || (last.rows_out !== undefined ? "finished" : "")}${last.rows_out !== undefined ? `: ${last.rows_in ?? 0} row(s) in, ${last.rows_out} returned${ld.duration_ms !== undefined ? `, SQL ${ld.duration_ms} ms` : ""}` : ""}`.trim();
    const row = (k, v, role) => [h("dt", {}, k), h("dd", { "data-role": role }, v)];
    fill(infoBody, 
      ...row("Execution mode", c.execution_mode === "managed" ? "DataFlowX-managed (built-in SQLite engine)" : "Database-side", "sql-info-mode"),
      ...row("SQL dialect", d ? L.DIALECT_LABELS[d] : "not chosen yet", "sql-info-dialect"),
      ...row("Preview status", preview.text, "sql-info-preview"),
      ...row("Last execution", lastText, "sql-info-last"),
      h("dt", {}, "Good to know"), h("dd", {}, h("ul", { class: "sqt-limits" }, ((m.limitations && m.limitations.length ? m.limitations : []).map((x) => h("li", {}, x))))));
  }
  refreshers.push(drawInfo);
  const info = card("sqt-info-card", "sql-info-card", "Execution Information", "info", infoBody);

  // the engine's answer arrived: redraw what depends on it. If the SQL changed after columns were saved, carry their data types over to the new column names.
  ctx.onFields && ctx.onFields(() => {
    const m = meta();
    if (stale.has(node) && Array.isArray(m.discovered_columns || m.output_columns)) {
      stale.delete(node);
      const merged = L.mergeSavedColumns(c.output_columns, m.discovered_columns || m.output_columns);
      if (merged && JSON.stringify(merged) !== JSON.stringify(c.output_columns)) { c.output_columns = merged; t(); }
    }
    refresh();
  });
  refresh();
  drawOutput(); drawInfo(); drawMessages();
  return h("div", { class: "sqt-grid", "data-role": "sql-panel" }, general, connection, sqlCard, params, output, info);
}
