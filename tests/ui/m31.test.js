// M31: the SQL Transformation in the browser code: pure rules (sql_logic.js), the model (model.js), the editor (sql_code_editor.js) and the panel (sql_ui.js).
// Runs in Node with the DOM stand-in; no server, no network.
import test from "node:test";
import assert from "node:assert/strict";
import { installDom, byAttr, find, findAll, text, El } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/sql_logic.js");
const M = await import("../../frontend/js/model.js");
const { NODE_LOOK, nodeIcon } = await import("../../frontend/js/node_icons.js");
const { sqlCodeEditor } = await import("../../frontend/js/sql_code_editor.js");
const { sqlProperties, problemList } = await import("../../frontend/js/sql_ui.js");

const EXAMPLE = `SELECT CUSTOMER_ID, UPPER(FIRST_NAME) AS FIRST_NAME, SALARY * 1.10 AS REVISED_SALARY,
  CASE WHEN SALARY >= 70000 THEN 'HIGH' ELSE 'LOW' END AS CAT
FROM CUSTOMERS WHERE SALARY >= :min_salary`;
const flush = () => new Promise((r) => setTimeout(r, 0));
const significant = (sql) => L.tokenize(sql).filter((t) => t.type !== "space").map((t) => (t.type === "keyword" ? t.word : t.text)).join(" ");

// ------------------------------------------------------------------------------------------------ highlighting and tokens
test("tokens cover every character exactly once and classify keywords, strings, numbers, parameters and comments", () => {
  const sql = "select 'it''s' as a, 1.5e3, :p, x::int /* c */ -- tail";
  const toks = L.tokenize(sql);
  assert.equal(toks.map((t) => t.text).join(""), sql);
  const kinds = Object.fromEntries(toks.filter((t) => t.type !== "space").map((t) => [t.text, t.type]));
  assert.equal(kinds.select, "keyword"); assert.equal(kinds["'it''s'"], "string"); assert.equal(kinds["1.5e3"], "number"); assert.equal(kinds[":p"], "param"); assert.equal(kinds["::"], "operator"); assert.equal(kinds["-- tail"], "comment");
});

test("multi-character operators are one token", () => {
  assert.deepEqual(L.tokenize("a >= b <> c || d").filter((t) => t.type === "operator").map((t) => t.text), [">=", "<>", "||"]);
});

test("highlighting escapes the text (nothing in the SQL can become markup) and keeps its length", () => {
  const html = L.highlightHtml("SELECT '<img src=x onerror=alert(1)>' -- <b>");
  assert.ok(!html.includes("<img") && !html.includes("<b>"));
  assert.ok(html.includes("&lt;img"));
  assert.equal(L.highlightSegments("a\n").map((g) => g.text).join(""), "a\n ");
  assert.match(L.highlightHtml("SELECT 1"), /<span class="sqk-kw">SELECT<\/span> <span class="sqk-num">1<\/span>/);
});

test("a function name that is also a keyword is a function when called (REPLACE(...))", () => {
  assert.equal(L.tokenize("REPLACE(a, 'x', 'y')")[0].type, "function");
  assert.equal(L.tokenize("COUNT(*)")[0].type, "function");
});

// ------------------------------------------------------------------------------------------------ local problems (basic syntax error indication)
test("a clean statement has no problems; an empty one is left to the panel", () => {
  assert.deepEqual(L.localProblems(EXAMPLE), []);
  assert.deepEqual(L.localProblems("WITH a AS (SELECT 1) SELECT * FROM a;"), []);
  assert.deepEqual(L.localProblems("   "), []);
});

test("problems are found with line and column", () => {
  const p = L.localProblems("SELECT 1\nFROM t WHERE (a = 1");
  assert.equal(p[0].line, 2); assert.match(p[0].message, /bracket '\(' is never closed/);
  assert.match(L.localProblems("SELECT 'abc")[0].message, /quote \(.\) is never closed/);
  assert.match(L.localProblems("SELECT 1 /* open")[0].message, /comment is never closed/);
  assert.match(L.localProblems("SELECT 1)")[0].message, /closing bracket/);
});

test("only a read-only statement is accepted, with the engine's rules", () => {
  assert.match(L.localProblems("DELETE FROM t")[0].message, /Only a SELECT statement is allowed/);
  assert.match(L.localProblems("SELECT 1; SELECT 2")[0].message, /Only one statement/);
  assert.match(L.localProblems("WITH x AS (SELECT 1) DELETE FROM t").map((p) => p.message).join("|"), /DELETE is not allowed/);
  assert.match(L.localProblems("SELECT a INTO b FROM t")[0].message, /INTO is not allowed/);
  assert.match(L.localProblems("SELECT * FROM t FOR UPDATE")[0].message, /locking clause/);
  assert.deepEqual(L.localProblems("SELECT comment, begin, replace(a, 'x', 'y') FROM t -- delete me"), []);     // words in names, calls and comments are fine
  assert.deepEqual(L.localProblems("SELECT 'DROP TABLE t' AS s FROM t"), []);
  assert.match(L.localProblems("-- only a comment")[0].message, /only comments/);
});

// ------------------------------------------------------------------------------------------------ formatting
test("the formatter puts clauses on their own lines and upper-cases keywords", () => {
  const out = L.formatSql("select a, b as c from t join u on t.id = u.id and t.x = 1 where a >= 1 and b = 'x' group by a order by 2");
  assert.equal(out, "SELECT\n  a,\n  b AS c\nFROM t\nJOIN u ON t.id = u.id\n  AND t.x = 1\nWHERE a >= 1\n  AND b = 'x'\nGROUP BY a\nORDER BY 2");
});

test("formatting never changes the meaning: same tokens, strings and comments untouched, and it is idempotent", () => {
  for (const sql of [EXAMPLE, "with a as (select 1 as x), b as (select x from a) select * from b union all select 2", "select 'it''s  spaced', \"Mixed Case\", x::int, :p from t -- keep me\nwhere a<=1",
    "select count(*) over (partition by c order by d) as r, coalesce(a, 0) from t"]) {
    const f = L.formatSql(sql);
    assert.equal(significant(f), significant(sql), sql);
    assert.equal(L.formatSql(f), f, "idempotent");
  }
  assert.ok(L.formatSql("select 'a   b' from t").includes("'a   b'"));
});

test("common table expressions and sub-queries are indented by depth", () => {
  const f = L.formatSql("with a as (select 1 as x), b as (select x from a) select * from b");
  assert.equal(f, "WITH a AS (\n  SELECT\n    1 AS x\n),\nb AS (\n  SELECT\n    x\n  FROM a\n)\nSELECT\n  *\nFROM b");
});

// ------------------------------------------------------------------------------------------------ parameters
test("placeholders: not in strings, comments or casts; once each", () => {
  assert.deepEqual(L.placeholders("select a::int, :id, ':no', :n /* :c */ from t where :id = 1 -- :d"), ["id", "n"]);
  assert.deepEqual(L.placeholders("select 1"), []);
});

test("the parameter table gets a row for every placeholder not declared yet", () => {
  assert.deepEqual(L.syncParameters([{ name: "a", type: "integer", value: "1" }], "select :a, :b"), [{ name: "a", type: "integer", value: "1" }, { name: "b", type: "string", value: "" }]);
});

test("parameter problems: missing value, wrong type, undeclared, unknown mapping parameter, duplicates, bad names", () => {
  const sql = "select :a, :b, :c";
  const p = L.parameterProblems([{ name: "a", type: "integer", value: "x" }, { name: "b", type: "date" }, { name: "a", type: "string", value: "1" }, { name: "d", type: "string", mapping_parameter: "nope" }, { name: "1x", type: "string", value: "" }], sql, "postgres", ["p1"]);
  const all = p.join("|");
  assert.match(all, /Parameter a: cannot convert “x” to integer/); assert.match(all, /Parameter b has no value/); assert.match(all, /declared twice/);
  assert.match(all, /mapping parameter “nope” does not exist/); assert.match(all, /“1x” must be letters/); assert.match(all, /uses :c but no parameter c is declared/);
  assert.deepEqual(L.parameterProblems([{ name: "m", type: "integer", mapping_parameter: "p1" }, { name: "s", type: "string", value: "" }], "select :m, :s", "postgres", ["p1"]), []);
});

test("value rules match the engine's casts", () => {
  assert.equal(L.valueProblem("12", "integer"), ""); assert.notEqual(L.valueProblem("1.5", "integer"), "");
  assert.equal(L.valueProblem("2024-02-29", "date"), ""); assert.notEqual(L.valueProblem("2024-13-40", "date"), "");
  assert.equal(L.valueProblem("true", "boolean"), ""); assert.notEqual(L.valueProblem("maybe", "boolean"), "");
  assert.equal(L.valueProblem("1.5e3", "decimal"), ""); assert.equal(L.valueProblem("anything", "string"), "");
  assert.equal(L.valueProblem("2024-01-05 10:30:00", "timestamp"), "");
});

// ------------------------------------------------------------------------------------------------ editor helpers
test("Enter keeps the indentation and goes two deeper after an opening bracket", () => {
  assert.equal(L.indentAfterEnter("  SELECT a,", 11), "\n  ");
  assert.equal(L.indentAfterEnter("WITH a AS (", 11), "\n  ");
  assert.equal(L.indentAfterEnter("SELECT 1", 8), "\n");
  assert.equal(L.indentAfterEnter("x\n    y(", 8), "\n      ");
});

test("find and replace over the text", () => {
  assert.deepEqual(L.replaceAll("a B b", "b", "X"), { text: "a X X", count: 2 });
  assert.deepEqual(L.replaceAll("a B b", "b", "X", { matchCase: true }), { text: "a B X", count: 1 });
  assert.deepEqual(L.replaceAll("abc", "", "X"), { text: "abc", count: 0 });
  assert.equal(L.findNext("one two one", "one", 1), 8);
  assert.equal(L.findNext("one two one", "one", 9), 0);                       // wraps
  assert.equal(L.findNext("one", "zzz", 0), -1);
  assert.equal(L.lineCount("a\nb\nc"), 3);
});

// ------------------------------------------------------------------------------------------------ settings
test("what is saved: defaults are not stored, empty rows go, numbers become numbers", () => {
  const c = L.cleanSqlConfig({ execution_mode: "managed", connection: "db_x", sql: "SELECT 1", description: "  ", input_mode: "auto", input_table: "INPUT", timeout_seconds: "60", preview_limit: "250",
    parameters: [{ name: "a", type: "integer", value: 5 }, { name: "", type: "string" }, { name: "m", mapping_parameter: "p", value: "ignored", __mapping: true }], output_columns: [{ name: "A", type: "integer", precision: "10" }, { name: "" }] });
  assert.deepEqual(c, { execution_mode: "managed", sql: "SELECT 1", preview_limit: 250, parameters: [{ name: "a", type: "integer", value: "5" }, { name: "m", type: "string", mapping_parameter: "p" }], output_columns: [{ name: "A", type: "integer", precision: 10 }] });
  assert.deepEqual(L.cleanSqlConfig({ execution_mode: "database", connection: "db_x", sql: "SELECT 1", input_mode: "staged", input_table: "DATA", timeout_seconds: 5 }),
    { execution_mode: "database", connection: "db_x", sql: "SELECT 1", input_mode: "staged", input_table: "DATA", timeout_seconds: 5 });
  assert.deepEqual(L.cleanSqlConfig(L.defaultConfig()), { execution_mode: "database", sql: "" });
});

test("the dialect follows the mode and the connection's type; unsupported connection types have none", () => {
  const types = { pg1: "postgres", my1: "mysql", f1: "file" };
  assert.equal(L.dialectOf({ execution_mode: "managed" }, types), "sqlite");
  assert.equal(L.dialectOf({ connection: "pg1" }, types), "postgres"); assert.equal(L.dialectOf({ execution_mode: "database", connection: "my1" }, types), "mysql");
  assert.equal(L.dialectOf({ connection: "f1" }, types), null); assert.equal(L.dialectOf({ connection: "" }, types), null);
  assert.equal(L.scanDialect("mysql"), "mysql"); assert.equal(L.scanDialect("sqlite"), "postgres");
});

test("output rows: what the engine reports, the saved types on top; merging after an SQL change keeps types by name", () => {
  const meta = { output_columns: [{ name: "A", type: null, precision: null, scale: null, nullable: null }, { name: "B", type: "integer", precision: null, scale: null, nullable: false }] };
  const rows = L.outputRows(meta, { output_columns: [{ name: "A", type: "decimal", precision: 12, scale: 2 }] });
  assert.deepEqual(rows.map((r) => [r.name, r.type, r.precision, r.scale, r.nullable, r.source]), [["A", "decimal", 12, 2, null, "saved"], ["B", "integer", null, null, false, "database"]]);
  assert.equal(L.outputRows({ output_columns: [{ name: "Z" }] }, {})[0].source, "unknown");
  assert.deepEqual(L.mergeSavedColumns([{ name: "A", type: "date" }, { name: "OLD", type: "integer" }], [{ name: "A" }, { name: "NEW" }]), [{ name: "A", type: "date" }, { name: "NEW" }]);
  assert.equal(L.mergeSavedColumns([], []), null);
  assert.deepEqual(L.pinDetectedTypes([{ name: "A", type: "decimal" }], [{ name: "A", type: "integer" }, { name: "B", type: "string" }]), [{ name: "A", type: "decimal" }, { name: "B", type: "string" }]);
});

test("messages are told apart: validation, database check, execution", () => {
  assert.equal(L.messageKind("[q] SQL validation: the SQL is empty"), "validation");
  assert.equal(L.messageKind("[q] database error during SQL check (object): no such table"), "check");
  assert.equal(L.messageKind("SqlExecutionError: [q] SQL execution failed (timeout): stopped"), "execution");
  assert.equal(L.messageKind("[q] has no input connected"), "other");
  const list = problemList(["[q] SQL validation: bad"], { result: { validation_errors: ["[q] database error during SQL check (syntax): x"], error: { message: "[q] SQL execution failed (execution): y" } } });
  assert.deepEqual(list.map((p) => p.kind), ["validation", "check", "execution"]);
  assert.ok(!list[0].text.startsWith("["));
});

test("test summary and input notes", () => {
  assert.equal(L.testSummary(null).state, "idle");
  assert.equal(L.testSummary({ validation_errors: ["x"] }).state, "invalid");
  assert.match(L.testSummary({ error: { message: "boom" } }).text, /Failed: boom/);
  assert.match(L.testSummary({ details: { rows_returned: 5, duration_ms: 7, truncated: true }, outputs: [{ columns: [{}, {}], row_count: 5 }] }).text, /5 row\(s\) \(cut at the preview limit\) in 7 ms, 2 column\(s\)/);
  assert.match(L.inputNote({ input_handling: "not_used" }, { input_table: "T" }), /NOT available.*write T/);
  assert.match(L.inputNote({ input_handling: "staged" }, { execution_mode: "managed" }), /table INPUT inside the managed engine/);
  assert.match(L.inputNote({ input_handling: "staged" }, { execution_mode: "database" }), /temporary table/);
});

// ------------------------------------------------------------------------------------------------ the model
test("the SQL Transformation is a palette transformation with one input and one output, its own icon and a default configuration", () => {
  const info = M.NODE_TYPES.sql_transform;
  assert.equal(info.label, "SQL Transformation"); assert.equal(info.group, "Transformations"); assert.equal(info.outputs, 1);
  assert.deepEqual(info.inPorts, M.NODE_TYPES.filter.inPorts);
  assert.ok(M.paletteTypes("Transformations").some(([t]) => t === "sql_transform"));
  assert.deepEqual(info.defaults(), { execution_mode: "database", connection: "", sql: "", parameters: [] });
  assert.ok(NODE_LOOK.sql_transform);
  assert.ok(nodeIcon("sql_transform", { info, size: 18 }));
});

test("save and reload: the spec keeps the settings and the links", () => {
  const model = M.fromSpec({ spec_version: "1.0", nodes: [{ id: "s", type: "source", config: { connection: "c", object: "a.csv" } },
    { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT * FROM INPUT", parameters: [{ name: "a", type: "integer", value: "1" }], input_table: "DATA", output_columns: [{ name: "A", type: "integer" }] } },
    { id: "t", type: "target", config: { connection: "c", object: "o.csv" } }], edges: [{ from: "s.out", to: "q.in" }, { from: "q.out", to: "t.in" }] });
  const spec = M.toSpec(model);
  const q = spec.nodes.find((n) => n.id === "q");
  assert.deepEqual(q.config, { execution_mode: "managed", sql: "SELECT * FROM INPUT", parameters: [{ name: "a", type: "integer", value: "1" }], input_table: "DATA", output_columns: [{ name: "A", type: "integer" }] });
  assert.deepEqual(spec.edges, [{ from: "s.out", to: "q.in" }, { from: "q.out", to: "t.in" }]);
  assert.deepEqual(M.toSpec(M.fromSpec(spec)).nodes.find((n) => n.id === "q").config, q.config);
});

// ------------------------------------------------------------------------------------------------ the editor component
const area = (ed) => byAttr(ed.el, "data-role", "sql-text");
const type = (el, value) => { el.value = value; el.dispatch("input"); };

test("the editor shows line numbers and highlighting, and reports typing", () => {
  const seen = [];
  const ed = sqlCodeEditor({ value: "SELECT 1\nFROM t", onInput: (v) => seen.push(v) });
  const gutter = byAttr(ed.el, "data-role", "sql-gutter"), layer = byAttr(ed.el, "data-role", "sql-layer");
  assert.equal(gutter.children.length, 2);
  assert.ok(findAll(layer, (e) => e.classList.contains("sqk-kw")).length >= 2);
  type(area(ed), "SELECT 1\nFROM t\nWHERE 1=1");
  assert.deepEqual(seen, ["SELECT 1\nFROM t\nWHERE 1=1"]);
  assert.equal(gutter.children.length, 3);
  assert.equal(ed.getValue(), "SELECT 1\nFROM t\nWHERE 1=1");
  assert.match(text(byAttr(ed.el, "data-role", "sql-status")), /3 lines · no syntax problems found/);
});

test("a syntax problem is marked in the gutter and listed", () => {
  const ed = sqlCodeEditor({ value: "SELECT 1\nFROM (t" });
  const bad = findAll(byAttr(ed.el, "data-role", "sql-gutter"), (e) => e.classList.contains("sqe-err"));
  assert.equal(bad.length, 1); assert.match(bad[0].attrs.title, /never closed/);
  assert.match(text(byAttr(ed.el, "data-role", "sql-problems")), /Line 2: A bracket/);
  assert.equal(area(ed).attrs["aria-invalid"], "true");
});

test("Format, Tab, Enter (auto-indent) and Ctrl+Enter", () => {
  let ran = 0, last = "";
  const ed = sqlCodeEditor({ value: "select a from t", onInput: (v) => { last = v; }, onRun: () => { ran++; } });
  byAttr(ed.el, "data-action", "sql-format").dispatch("click");
  assert.equal(ed.getValue(), "SELECT\n  a\nFROM t"); assert.equal(last, "SELECT\n  a\nFROM t");
  const a = area(ed); a.selectionStart = a.selectionEnd = 6;
  a.dispatch("keydown", { key: "Tab" }); assert.equal(ed.getValue().slice(0, 8), "SELECT  ");
  a.dispatch("keydown", { key: "Enter", ctrlKey: true }); assert.equal(ran, 1);
  ed.setValue("  (", true); a.selectionStart = a.selectionEnd = 3; a.dispatch("keydown", { key: "Enter" });
  assert.equal(ed.getValue(), "  (\n    ");
});

test("find and replace; maximize and restore", () => {
  const ed = sqlCodeEditor({ value: "select 1 from t where t.a = 1" });
  byAttr(ed.el, "data-action", "sql-find").dispatch("click");
  assert.equal(byAttr(ed.el, "data-role", "sql-findbar").attrs.hidden, undefined);
  byAttr(ed.el, "data-role", "sql-find").value = "t.a"; byAttr(ed.el, "data-role", "sql-replace").value = "t.b";
  byAttr(ed.el, "data-action", "sql-replace-all").dispatch("click");
  assert.equal(ed.getValue(), "select 1 from t where t.b = 1");
  assert.match(text(byAttr(ed.el, "data-role", "sql-find-count")), /1 replaced/);
  const max = byAttr(ed.el, "data-action", "sql-maximize");
  max.dispatch("click"); assert.ok(ed.el.classList.contains("sqe-max")); assert.equal(max.attrs["aria-pressed"], "true");
  area(ed).dispatch("keydown", { key: "Escape" }); assert.ok(!ed.el.classList.contains("sqe-max"));
});

// ------------------------------------------------------------------------------------------------ the panel
function makeCtx(over = {}) {
  const state = { touched: 0, hooks: [], meta: {}, messages: [], stats: null };
  const ctx = {
    touch: () => { state.touched++; },
    ensurePanelShare: () => {}, idInput: null,
    connectionList: () => [{ id: 1, name: "pg_main", type: "postgres" }, { id: 2, name: "my_main", type: "mysql" }, { id: 3, name: "files", type: "file" }],
    parameters: () => [{ name: "p_min" }], lookupMeta: () => state.meta, engineMessages: () => state.messages, onFields: (fn) => state.hooks.push(fn),
    lastStats: () => state.stats, analyzeNow: async () => { state.analyzed = (state.analyzed || 0) + 1; },
    testSql: async () => ({ ok: true, validation_errors: [], error: null, outputs: [{ columns: [{ name: "A", type: "integer" }, { name: "B", type: "string" }], rows: [{ A: 1, B: "x" }], row_count: 1 }], details: { rows_returned: 1, duration_ms: 4 } }),
    ...over,
  };
  return { ctx, state, announce: () => state.hooks.forEach((fn) => fn()) };
}
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);

test("the panel has the six sections of the brief in order", () => {
  const { ctx } = makeCtx();
  const panel = sqlProperties({ id: "q", type: "sql_transform", config: { execution_mode: "database", connection: "", sql: "", parameters: [] } }, ctx);
  assert.deepEqual(findAll(panel, (e) => e.tagName === "h4").map(text), ["General", "Connection", "SQL", "Parameters", "Output Columns", "Execution Information"]);
});

test("Connection: only SQL-capable connections are offered; the dialect follows; Test connection uses the connection test", async () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "database", connection: "", sql: "", parameters: [] } };
  const { ctx, state } = makeCtx();
  let panel = sqlProperties(node, ctx);
  const sel = byAttr(panel, "data-role", "sql-connection").children.find((e) => e.tagName === "select");
  assert.deepEqual(sel.children.map(text).map((s) => s.split("  ·")[0]), ["— select a database connection —", "pg_main", "my_main"]);
  assert.equal(byAttr(panel, "data-role", "sql-dialect").children.length, 0);
  sel.value = "my_main"; sel.dispatch("change");
  assert.equal(node.config.connection, "my_main"); assert.ok(state.touched > 0);
  const calls = [];
  globalThis.fetch = async (url, opts) => { calls.push([url, opts.method]); return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, database: "d", current_user: "u", server_version: "8" }) }; };
  action(panel, "sql-test-connection")[0].dispatch("click"); await flush(); await flush();
  assert.deepEqual(calls, [["/api/v1/connections/2/test", "POST"]]);                 // the existing connection test, by the connection's id
  assert.match(text(byAttr(panel, "data-role", "sql-conn-result")), /connected to d as u/);
  delete globalThis.fetch;
});

test("Connection: managed mode needs no connection and names the built-in engine", () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "database", connection: "pg_main", sql: "", parameters: [] } };
  const { ctx } = makeCtx();
  const panel = sqlProperties(node, ctx);
  const mode = byAttr(panel, "data-role", "sql-mode").children.find((e) => e.tagName === "select");
  mode.value = "managed"; mode.dispatch("change");
  assert.equal(node.config.execution_mode, "managed"); assert.equal(node.config.connection, undefined);
  assert.equal(byAttr(panel, "data-role", "sql-connection"), undefined);
  assert.equal(byAttr(panel, "data-role", "sql-dialect").value, L.MANAGED_LABEL);
});

test("SQL editor typing updates the node's SQL and the parameter problems", () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT 1", parameters: [] } };
  const { ctx, state } = makeCtx();
  const panel = sqlProperties(node, ctx);
  type(byAttr(panel, "data-role", "sql-text"), "SELECT :a AS A");
  assert.equal(node.config.sql, "SELECT :a AS A"); assert.ok(state.touched > 0);
  assert.match(text(byAttr(panel, "data-role", "sql-param-problems")), /uses :a but no parameter a is declared/);
  action(panel, "sql-param-detect")[0].dispatch("click");
  assert.deepEqual(node.config.parameters, [{ name: "a", type: "string", value: "" }]);
  assert.equal(role(panel, "sql-param-row").length, 1);
});

test("Parameters: add, type, value, mapping parameter source, remove", () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT :m", parameters: [{ name: "m", type: "integer", value: "5" }] } };
  const { ctx } = makeCtx();
  const panel = sqlProperties(node, ctx);
  assert.equal(text(byAttr(panel, "data-role", "sql-param-problems")), "");
  const src = find(panel, (e) => e.attrs["aria-label"] === "Source of m"); src.value = "mapping"; src.dispatch("change");
  assert.equal(node.config.parameters[0].mapping_parameter, "p_min"); assert.equal(node.config.parameters[0].value, undefined);
  action(panel, "sql-param-add")[0].dispatch("click"); assert.equal(node.config.parameters.length, 2);
  action(panel, "sql-param-remove")[1].dispatch("click"); assert.equal(node.config.parameters.length, 1);
  assert.deepEqual(M.cleanConfig("sql_transform", node.config).parameters, [{ name: "m", type: "integer", mapping_parameter: "p_min" }]);
});

test("Output Columns: shown from the engine's metadata; refresh asks for a new analysis; a type chosen here is saved with the node", async () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT 1 AS A, 2 AS B", parameters: [] } };
  const { ctx, state, announce } = makeCtx();
  const panel = sqlProperties(node, ctx);
  assert.equal(role(panel, "sql-out-row").length, 0); assert.ok(byAttr(panel, "data-role", "sql-out-empty"));
  state.meta = { output_columns: [{ name: "A", type: null, nullable: null }, { name: "B", type: "integer", nullable: true }], limitations: ["managed note"], input_handling: "staged" };
  announce();
  assert.deepEqual(role(panel, "sql-out-row").map((r) => r.attrs["data-col"]), ["A", "B"]);
  const sel = find(role(panel, "sql-out-row")[0], (e) => e.attrs["aria-label"] === "Data type of A"); sel.value = "decimal"; sel.dispatch("change");
  assert.deepEqual(node.config.output_columns, [{ name: "A", type: "decimal" }, { name: "B" }]);          // only what the user chose is saved; B's type stays the database's
  action(panel, "sql-refresh-meta")[0].dispatch("click"); await flush(); await flush();
  assert.equal(state.analyzed, 1);
  assert.match(text(byAttr(panel, "data-role", "sql-info")), /managed note/);
});

test("after an SQL change the saved column types follow the new column names", () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT 1 AS A", parameters: [], output_columns: [{ name: "A", type: "date" }] } };
  const { ctx, state, announce } = makeCtx();
  const panel = sqlProperties(node, ctx);
  type(byAttr(panel, "data-role", "sql-text"), "SELECT 1 AS A, 2 AS C");
  state.meta = { discovered_columns: [{ name: "A" }, { name: "C" }] };
  announce();
  assert.deepEqual(node.config.output_columns, [{ name: "A", type: "date" }, { name: "C" }]);
});

test("Test SQL: runs the preview, shows the summary, columns with types, rows; failures show their kind", async () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT 1 AS A", parameters: [] } };
  const { ctx } = makeCtx();
  const panel = sqlProperties(node, ctx);
  action(panel, "sql-test")[0].dispatch("click"); await flush(); await flush();
  const sum = byAttr(panel, "data-role", "sql-test-summary");
  assert.equal(sum.attrs["data-state"], "ok"); assert.match(text(sum), /1 row\(s\) in 4 ms, 2 column\(s\)/);
  assert.deepEqual(findAll(panel, (e) => e.attrs["data-col"] && e.tagName === "th").map((e) => e.attrs["data-col"]), ["A", "B"]);
  assert.match(text(byAttr(panel, "data-role", "sql-info-preview")), /1 row\(s\)/);
  // a validation failure and an execution failure are labelled differently
  const bad = makeCtx({ testSql: async () => ({ validation_errors: ["[q] SQL validation: the SQL is empty"], outputs: [], details: {} }) });
  const p2 = sqlProperties(node, bad.ctx);
  action(p2, "sql-test")[0].dispatch("click"); await flush(); await flush();
  assert.match(text(byAttr(p2, "data-role", "sql-test")), /SQL validation/); assert.equal(byAttr(p2, "data-role", "sql-test-summary").attrs["data-state"], "invalid");
  const boom = makeCtx({ testSql: async () => { throw new Error("The server said no."); } });
  const p3 = sqlProperties(node, boom.ctx);
  action(p3, "sql-test")[0].dispatch("click"); await flush(); await flush();
  assert.match(text(byAttr(p3, "data-role", "sql-test-summary")), /Failed: The server said no/);
  const exe = makeCtx({ testSql: async () => ({ validation_errors: [], error: { node: "q", message: "SqlExecutionError: [q] SQL execution failed (timeout): stopped" }, outputs: [], details: {} }) });
  const p4 = sqlProperties(node, exe.ctx);
  action(p4, "sql-test")[0].dispatch("click"); await flush(); await flush();
  assert.match(text(byAttr(p4, "data-role", "sql-test")), /Execution/);
});

test("Save detected data types needs a Test SQL first, then saves the types it found", async () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT 1 AS A", parameters: [] } };
  const { ctx, state, announce } = makeCtx();
  state.meta = { output_columns: [{ name: "A" }, { name: "B" }] };
  const panel = sqlProperties(node, ctx);
  action(panel, "sql-save-types")[0].dispatch("click"); assert.equal(node.config.output_columns, undefined);
  action(panel, "sql-test")[0].dispatch("click"); await flush(); await flush();
  announce();
  action(panel, "sql-save-types")[0].dispatch("click");
  assert.deepEqual(node.config.output_columns, [{ name: "A", type: "integer" }, { name: "B", type: "string" }]);
});

test("the engine's messages are shown with their kind, the input note and the last run in the info card", () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "database", connection: "pg_main", sql: "SELECT 1", parameters: [] } };
  const { ctx, state, announce } = makeCtx();
  const panel = sqlProperties(node, ctx);
  state.messages = ["[q] database error during SQL check (object): relation \"x\" does not exist"];
  state.meta = { input_handling: "not_used" };
  state.stats = { status: "ok", rows_in: 5, rows_out: 3, details: { duration_ms: 12 } };
  announce();
  assert.match(text(byAttr(panel, "data-role", "sql-messages")), /Database check/);
  assert.match(text(byAttr(panel, "data-role", "sql-input-note")), /NOT available/);
  assert.match(text(byAttr(panel, "data-role", "sql-info-last")), /5 row\(s\) in, 3 returned, SQL 12 ms/);
  assert.match(text(byAttr(panel, "data-role", "sql-info-dialect")), /PostgreSQL/);
});

test("options: input handling, input table, timeout and preview limit are saved in the node and cleaned for the spec", () => {
  const node = { id: "q", type: "sql_transform", config: { execution_mode: "managed", sql: "SELECT 1", parameters: [] } };
  const { ctx } = makeCtx();
  const panel = sqlProperties(node, ctx);
  const mode = byAttr(panel, "data-role", "sql-input-mode").children.find((e) => e.tagName === "select"); mode.value = "none"; mode.dispatch("change");
  type(byAttr(panel, "data-role", "sql-input-table"), "DATA");
  type(byAttr(panel, "data-role", "sql-timeout_seconds"), "30"); type(byAttr(panel, "data-role", "sql-preview_limit"), "100");
  assert.deepEqual(M.cleanConfig("sql_transform", node.config), { execution_mode: "managed", sql: "SELECT 1", input_mode: "none", input_table: "DATA", timeout_seconds: 30 });
});

test("the panel builds without any engine answer (a brand-new node) and never throws on an empty node", () => {
  const { ctx } = makeCtx({ lookupMeta: () => null, engineMessages: undefined, parameters: undefined, lastStats: undefined, testSql: undefined });
  const node = { id: "q", type: "sql_transform", config: {} };
  const panel = sqlProperties(node, ctx);
  assert.ok(panel instanceof El); assert.equal(node.config.execution_mode, "database");
});

test("run statistics of the SQL Transformation have readable labels", async () => {
  const { statLabel } = await import("../../frontend/js/forms.js");
  assert.equal(statLabel("rows_returned", "sql_transform"), "Rows returned by the SQL");
  assert.equal(statLabel("duration_ms", "sql_transform"), "SQL run time (ms)");
  assert.equal(statLabel("matched", "lookup"), "Rows matched");                  // other types are unchanged
});

test("the starter template is the shipped sample mapping, byte for byte", async () => {
  const { readFileSync } = await import("node:fs");
  const { TEMPLATES } = await import("../../frontend/js/templates.js");
  const sample = JSON.parse(readFileSync(new URL("../../samples/sql_transform_customers.json", import.meta.url), "utf8"));
  assert.deepEqual(TEMPLATES.sql_transform_sample.spec, sample);
  assert.equal(sample.nodes.find((n) => n.type === "sql_transform").config.execution_mode, "managed");
});

// ------------------------------------------------------------------------------------------------ through the designer's own entry point (nodeForm)
// The first M31 build returned a single element where nodeForm spreads a list, so clicking the node threw and the old panel stayed. Tests that called
// sqlProperties() directly could not see that; these go through nodeForm exactly as designer.js does.
test("nodeForm builds the SQL Transformation panel (the path the designer takes when the node is clicked)", async () => {
  const { nodeForm } = await import("../../frontend/js/forms.js");
  const { ctx } = makeCtx({ fields: () => ["A", "B"], incomingTypes: () => ({}), portTypes: () => ({}), checkNode: async () => ({}) });
  const node = { id: "q", type: "sql_transform", config: M.NODE_TYPES.sql_transform.defaults() };
  const form = nodeForm(node, ctx);
  assert.ok(form instanceof El);
  assert.ok(byAttr(form, "data-role", "sql-panel"), "the SQL panel is inside the form");
  assert.deepEqual(findAll(form, (e) => e.tagName === "h4").map(text).slice(0, 3), ["General", "Connection", "SQL"]);
});

test("nodeForm builds a form for every transformation in the palette without throwing", async () => {
  const { nodeForm } = await import("../../frontend/js/forms.js");
  const failures = [];
  for (const [type] of M.paletteTypes("Transformations")) {
    const { ctx } = makeCtx({ fields: () => ["A", "B"], incomingTypes: () => ({}), portTypes: () => ({}), checkNode: async () => ({}), outLinks: () => 0, editorState: () => ({ view: "list" }), functions: { functions: [], categories: [] }, connections: [], connectionsByType: () => [], targetColumns: () => null, lookupColumns: () => null, lookupFields: () => null });
    try { const f = nodeForm({ id: "n1", type, config: M.NODE_TYPES[type].defaults ? M.NODE_TYPES[type].defaults() : {} }, ctx); assert.ok(f instanceof El); }
    catch (e) { failures.push(`${type}: ${e.message}`); }
  }
  assert.deepEqual(failures, []);
});
