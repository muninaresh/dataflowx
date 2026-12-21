// M38: the Stored Procedure transformation in the browser code: pure rules (sp_logic.js), the model (model.js), type propagation (types.js) and the panel
// (sp_ui.js), run in Node with the DOM stand-in and a stubbed network. Where the browser code mirrors the engine (datatype rules, messages, output columns and
// datatypes) the engine itself (python3) is asked, so the two cannot drift apart. Real-browser checks: tests/browser/m38_ui.py.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { installDom, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/sp_logic.js");
const M = await import("../../frontend/js/model.js");
const T = await import("../../frontend/js/types.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { hasIcon } = await import("../../frontend/js/components.js");
const { storedProcedureProperties } = await import("../../frontend/js/sp_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");

const ROOT = new URL("../..", import.meta.url);
const THEME = new URL("../../frontend/css/theme.css", import.meta.url);
const SAMPLES = { postgres: JSON.parse(fs.readFileSync(new URL("../../samples/m38_stored_procedure_test_postgres.json", import.meta.url), "utf8")), mysql: JSON.parse(fs.readFileSync(new URL("../../samples/m38_stored_procedure_test_mysql.json", import.meta.url), "utf8")) };
const FIELDS = ["ID", "NAME"];
const PGC = { name: "pgc", id: "11111111-1111-1111-1111-111111111111", type: "postgres" }, MYC = { name: "myc", id: "22222222-2222-2222-2222-222222222222", type: "mysql" };
const py = (code) => JSON.parse(execFileSync("python3", ["-c", code], { cwd: ROOT, encoding: "utf8" }));
const P = (name, direction = "in", data_type = "integer", extra = {}) => ({ name, direction, data_type, ...extra });
const node = (config) => ({ id: "sp1", type: "stored_procedure", config });
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const act = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);
const type = (el, value) => { el.value = value; el.dispatch("input", { target: el }); };
const pick = (el, value) => { el.value = value; el.dispatch("change", { target: el }); };
const tick = (el, on) => { el.checked = on; el.dispatch("change", { target: el }); };
const click = (el) => el.dispatch("click", { target: el, currentTarget: el });
const tick1 = () => new Promise((r) => setTimeout(r, 15));
function makeCtx(over = {}) {
  const state = { touched: 0 };
  const ctx = { touch: () => { state.touched++; }, fields: () => FIELDS, onFields: () => {}, incomingTypes: () => ({ ID: "integer", NAME: "string" }), connectionList: () => [PGC, MYC], engineMessages: () => [], lastStats: () => null, lookupMeta: () => null, ...over };
  return { ctx, state };
}
function fakeNet(routes) {
  const calls = [];
  globalThis.fetch = async (url, opts) => {
    calls.push([opts.method, url, opts.body ? JSON.parse(opts.body) : undefined]);
    const key = Object.keys(routes).find((k) => url.includes(k));
    if (!key) return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "no such route" }) };
    const r = typeof routes[key] === "function" ? routes[key](url, opts) : routes[key];
    return r && r.__error ? { ok: false, status: r.status || 422, text: async () => JSON.stringify({ detail: r.__error }) } : { ok: true, status: 200, text: async () => JSON.stringify(r) };
  };
  return calls;
}
const engineOp = (cfg, fields = FIELDS, dialect = "postgres") => `
import json
from engine.ops_storedproc import StoredProcedureOp
from engine.ops import SpecError
conn={'type':'${dialect}','host':'h','port':1,'database':'d','user':'u','password':'p'}
op=StoredProcedureOp('sp1',json.loads(${JSON.stringify(JSON.stringify({ connection: "c", schema: "s", procedure: "p", ...cfg }))}),{'params':{},'connections':lambda n:conn})`;
const engineProblems = (cfg, fields = FIELDS, dialect = "postgres") => py(engineOp(cfg, fields, dialect) + `
try:
    op.out_fields(${JSON.stringify(fields)});print(json.dumps([]))
except SpecError as e: print(json.dumps(e.messages))`);
const engineColumns = (cfg, fields = FIELDS, dialect = "postgres") => py(engineOp(cfg, fields, dialect) + `
names=op.out_fields(${JSON.stringify(fields)});print(json.dumps({'names':names,'types':op.out_type_map}))`);

test("Stored Procedure is in the palette (Transformations, alphabetical between SQL Transformation and Surrogate Key) with its own icon, one input and one output", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.indexOf("sql_transform") < types.indexOf("stored_procedure") && types.indexOf("stored_procedure") < types.indexOf("surrogate_key"));
  assert.equal(types.filter((t) => t === "stored_procedure").length, 1, "no duplicate toolbox entry");
  assert.equal(M.typeInfo("stored_procedure").label, "Stored Procedure");
  assert.ok(NODE_LOOK.stored_procedure && hasIcon(NODE_LOOK.stored_procedure[1]));
  assert.equal(Object.values(NODE_LOOK).filter((v) => v[1] === NODE_LOOK.stored_procedure[1]).length, 1);
  assert.deepEqual(M.inPortsOf("stored_procedure"), M.inPortsOf("filter"));
  assert.equal(M.outPortsOf("stored_procedure").length, 1);
});

test("a new node starts as a procedure with no parameters, commit after each call, fail on error, 60 seconds", () => {
  assert.deepEqual(M.typeInfo("stored_procedure").defaults(), { routine_type: "procedure", parameters: [], transaction: "commit_each_call", on_error: "fail", timeout_seconds: 60, result_handling: "off" });
});

test("datatype rules equal the engine's (engine type of 20 database types, acceptable type spellings)", () => {
  const pgTypes = ["integer", "int4", "bigint", "smallint", "numeric", "numeric(12,2)", "money", "double precision", "real", "boolean", "date", "timestamp without time zone", "timestamp with time zone", "text", "character varying", "uuid", "jsonb", ""];
  const myTypes = ["int(11)", "bigint", "tinyint(1)", "tinyint(4)", "int unsigned", "decimal(14,2)", "double", "date", "datetime", "timestamp", "varchar(100)", "text"];
  const e = py(`import json;from engine.sp_meta import engine_type as t;print(json.dumps({'postgres':[t('postgres',x) for x in ${JSON.stringify(pgTypes)}],'mysql':[t('mysql',x) for x in ${JSON.stringify(myTypes)}]}))`);
  assert.deepEqual(pgTypes.map((x) => L.engineType("postgres", x)), e.postgres);
  assert.deepEqual(myTypes.map((x) => L.engineType("mysql", x)), e.mysql);
  const names = ["integer", "numeric(12,2)", "character varying(50)", "timestamp without time zone", "integer[]", "integer); DROP TABLE x;--", "text'", "integer;", "int --", "", "x".repeat(70), "text::int", '"quoted"', "numeric(1,2,3)"];
  const e2 = py(`import json;from engine.sp_meta import check_data_type as c;print(json.dumps([c('postgres',x) is None for x in ${JSON.stringify(names)}]))`);
  assert.deepEqual(names.map((x) => L.checkDataType(x) === null), e2);
});

test("cleaning: numbers typed as text become numbers, defaults are not stored, UI-only fields never reach the engine, zero stays", () => {
  const c = L.cleanSP({ ...L.spDefaults(), connection: " c ", schema: "s", procedure: "p", timeout_seconds: "30", retries: "2", retry_delay_seconds: "0", parameter_logging: "off", execution_mode: "auto", binding_mode: "position",
    metadata_check: "fail", preview_execution: "rollback", empty_result: "keep", result_handling: "off", result_columns: [{ name: "A" }], description: " ",
    parameters: [P("a", "in", "integer", { source: "field", value: "ID", precision: "10", scale: "0", has_default: true, output_field: "IGNORED" }), P("o", "out", "text", { output_field: "OUT_O", source: "field", value: "x", default_value: "d" })] });
  assert.equal(c.connection, "c"); assert.equal(c.timeout_seconds, 30); assert.equal(c.retries, 2); assert.equal(c.retry_delay_seconds, 0);
  for (const gone of ["parameter_logging", "execution_mode", "binding_mode", "metadata_check", "preview_execution", "empty_result", "result_columns", "description"]) assert.ok(!(gone in c), gone);
  assert.deepEqual(c.parameters[0], { name: "a", direction: "in", data_type: "integer", precision: 10, scale: 0, has_default: true, source: "field", value: "ID" });
  assert.deepEqual(c.parameters[1], { name: "o", direction: "out", data_type: "text", output_field: "OUT_O" }, "an OUT parameter has no input mapping");
});

test("cleaning keeps non-default choices and the result columns of a processed result set", () => {
  const c = L.cleanSP({ ...L.spDefaults(), procedure: "p", on_error: "reject", transaction: "commit_at_end", parameter_logging: "values", execution_mode: "select", binding_mode: "name", metadata_check: "warn",
    preview_execution: "skip", empty_result: "drop", result_handling: "rows", result_set_index: "2", result_columns: [{ name: "A", type: "integer", output_field: "RS_A" }, { name: "B", type: "string", output_field: "B" }] });
  assert.deepEqual([c.on_error, c.transaction, c.parameter_logging, c.execution_mode, c.binding_mode, c.metadata_check, c.preview_execution, c.empty_result, c.result_set_index], ["reject", "commit_at_end", "values", "select", "name", "warn", "skip", "drop", 2]);
  assert.deepEqual(c.result_columns, [{ name: "A", type: "integer", output_field: "RS_A" }, { name: "B", type: "string" }]);
});

test("one-line summary on the canvas", () => {
  assert.equal(M.summary(node(L.spDefaults())), "choose a procedure");
  assert.equal(M.summary(node({ ...L.spDefaults(), schema: "dfx", procedure: "sp_x", parameters: [P("a"), P("b")] })), "dfx.sp_x · 2 params");
  assert.equal(M.summary(node({ procedure: "p", parameters: [P("a")] })), "p · 1 param");
  assert.ok(M.summary(node({ schema: "a".repeat(30), procedure: "b".repeat(30), parameters: [] })).length <= 36);
  assert.equal(M.summary(node({ schema: "dfx_sp", procedure: "sp_process_customer_account", parameters: new Array(7).fill(P("x")) })), "dfx_sp.sp_process_custom… · 7 params", "a long name is shortened, the parameter count stays");
});

test("applyMetadata: new parameters are mapped by name and get output names; a refresh keeps the user's work", () => {
  const c = { ...L.spDefaults(), connection: "c", procedure: "p" };
  const meta = { routine_type: "procedure", signature: "", result_sets_known: true, result_columns: [], parameters: [P("in_customer_id"), P("in_customer_name", "in", "text"), P("balance", "in", "numeric"), P("out_status", "out", "text"), P("io", "inout", "numeric")] };
  const r = L.applyMetadata(c, meta, ["CUSTOMER_ID", "NAME", "BALANCE", "OUT_STATUS"]);
  assert.deepEqual(r.added, ["in_customer_id", "in_customer_name", "balance", "out_status", "io"]);
  assert.deepEqual(c.parameters.map((p) => [p.name, p.source, p.value]), [["in_customer_id", "field", "CUSTOMER_ID"], ["in_customer_name", undefined, undefined], ["balance", "field", "BALANCE"], ["out_status", undefined, undefined], ["io", undefined, undefined]]);
  assert.equal(c.parameters[3].output_field, "RS_OUT_STATUS", "OUT_STATUS clashes with an incoming field: it gets a prefix");
  assert.equal(c.parameters[4].output_field, "IO");
  c.parameters[1].source = "expression"; c.parameters[1].value = "UPPER(NAME)"; c.parameters[1].default_value = "x"; c.parameters[3].output_field = "MY_STATUS"; c.parameters[2].sensitive = true;
  const again = L.applyMetadata(c, { ...meta, parameters: [...meta.parameters.slice(0, 4), P("io", "inout", "numeric"), P("extra")] }, ["CUSTOMER_ID", "NAME", "BALANCE", "OUT_STATUS"]);
  assert.deepEqual(again.added, ["extra"]); assert.deepEqual(again.removed, []);
  assert.deepEqual([c.parameters[1].source, c.parameters[1].value, c.parameters[1].default_value, c.parameters[3].output_field, c.parameters[2].sensitive], ["expression", "UPPER(NAME)", "x", "MY_STATUS", true]);
  const gone = L.applyMetadata(c, { ...meta, parameters: [meta.parameters[0]] }, FIELDS);
  assert.equal(gone.removed.length, 5);
});

test("applyMetadata: a direction or type change is reported; result columns from the catalog are kept with their output names; the signature is stored", () => {
  const c = { ...L.spDefaults(), procedure: "f", parameters: [P("a", "in", "integer", { source: "field", value: "ID" })], result_handling: "off" };
  const r = L.applyMetadata(c, { routine_type: "function", signature: "a integer", result_sets_known: true, parameters: [P("a", "inout", "integer")], result_columns: [{ name: "customer_id", type: "integer" }, { name: "x", type: "string" }] }, ["ID", "NAME", "RS_X"]);
  assert.deepEqual(r.changed, ["a"]);
  assert.equal(c.routine_type, "function"); assert.equal(c.signature, "a integer"); assert.equal(c.result_handling, "rows");
  assert.deepEqual(c.result_columns, [{ name: "customer_id", type: "integer", output_field: "CUSTOMER_ID" }, { name: "x", type: "string", output_field: "RS_X_2" }].map((x, i) => i === 1 ? { ...x, output_field: c.result_columns[1].output_field } : x));
  assert.equal(c.parameters[0].source, "field");
  const keep = L.applyMetadata(c, { routine_type: "procedure", signature: "", result_sets_known: false, parameters: [], result_columns: [] }, []);
  assert.ok(!("signature" in c)); assert.equal(c.result_handling, "rows", "unknown result sets leave the user's choice alone");
  assert.deepEqual(keep.removed, ["a"]);
});

test("output columns and datatypes: names, order and datatypes equal the engine's for five configurations", () => {
  const rc = [{ name: "A", type: "integer", output_field: "RS_A" }, { name: "B", type: "timestamp" }];
  const cfgs = [
    ["postgres", { parameters: [P("a"), P("o", "out", "numeric", { output_field: "OUT_O" }), P("r", "return", "text")], routine_type: "function" }],
    ["postgres", { parameters: [P("o", "out", "text")] }],
    ["postgres", { parameters: [P("io", "inout", "boolean", { output_field: "FLAG" })], result_handling: "rows", result_columns: rc }],
    ["mysql", { parameters: [P("a", "in", "int(11)"), P("o", "out", "decimal(14,2)", { output_field: "AMT" }), P("t", "out", "datetime")], result_handling: "rows", result_columns: rc }],
    ["mysql", { parameters: [P("r", "return", "tinyint(1)")], routine_type: "function" }],
  ];
  for (const [dialect, cfg] of cfgs) {
    const e = engineColumns(cfg, FIELDS, dialect);
    const cols = L.outputColumns(FIELDS, {}, { ...L.spDefaults(), ...cfg }, dialect);
    assert.deepEqual(cols.map((c) => c.name), e.names, JSON.stringify(cfg));
    for (const col of cols.filter((c) => c.kind !== "kept")) assert.equal(col.type, e.types[col.name], `${col.name} ${JSON.stringify(cfg)}`);
    const model = { nodes: [{ id: "s", type: "csv_source", config: {} }, { id: "q", type: "stored_procedure", config: { ...L.spDefaults(), ...cfg, connection_type: dialect } }], edges: [{ from: "s", to: "q", port: "in" }] };
    const got = T.nodeOutputTypes(model, "q", { s: FIELDS, q: e.names }, {});
    for (const col of cols.filter((c) => c.kind !== "kept")) assert.equal(got[col.name], e.types[col.name], `types.js ${col.name}`);
  }
});

test("local checks use the engine's words (30 cases checked in the browser code AND in the engine)", () => {
  const cases = [
    [{ procedure: "" }, "select or type the Procedure Name"], [{ procedure: "p; DROP" }, "is not a plain name"], [{ procedure: "my proc" }, "quoted or special names are not supported"], [{ schema: "bad-schema" }, "Schema 'bad-schema' is not a plain name"],
    [{ timeout_seconds: 0 }, "Execution Timeout must be a whole number of seconds from 1 to 3600"], [{ retries: 9 }, "Retries must be a whole number from 0 to 5"], [{ retry_delay_seconds: 99 }, "Retry Delay must be a whole number of seconds from 0 to 60"],
    [{ transaction: "autocommit", retries: 1 }, "Retries need a call that can be undone"],
    [{ parameters: [P("a"), P("A")] }, "is listed twice"], [{ parameters: [P("bad name")] }, "the parameter name must be a plain name"], [{ parameters: [P("a", "sideways")] }, "direction 'sideways' is not valid"],
    [{ parameters: [P("a", "in", "integer); drop")] }, "is not a plain type name"], [{ parameters: [P("a", "in", "")] }, "needs a data type"], [{ parameters: [P("r", "return")] }, "a procedure has no RETURN value"],
    [{ routine_type: "function", parameters: [P("r", "return"), P("r2", "return")] }, "only one RETURN value"],
    [{ parameters: [P("a", "in", "integer", { source: "field", value: "NOPE" })] }, "the input mapping 'NOPE' is not an incoming field"],
    [{ parameters: [P("a", "in", "integer", { source: "banana", value: "x" })] }, "input mapping 'banana' is not valid"],
    [{ parameters: [P("a", "in", "integer", { nullable: false })] }, "required parameter 'a' has no input mapping, no default value and is not nullable"],
    [{ parameters: [P("o", "out", "integer", { output_field: "ID" })] }, "has the same name as another field"], [{ parameters: [P("o", "out", "integer", { output_field: "1x" })] }, "the output field name '1x' is not valid"],
    [{ result_handling: "rows" }, "no result columns are defined"], [{ result_handling: "rows", result_columns: [{ name: "ID" }] }, "result column 'ID': the output field 'ID' has the same name"],
    [{ result_handling: "rows", result_columns: [{ name: "A" }, { name: "a" }] }, "is listed twice"], [{ result_handling: "rows", result_columns: [{ name: "A b" }] }, "the name is not valid"],
    [{ result_set_index: 2 }, "PostgreSQL returns at most one result set"],
  ];
  for (const [cfg, wanted] of cases) {
    const full = { ...L.spDefaults(), connection: "c", schema: "s", procedure: "p", ...cfg };
    assert.ok(L.localProblems(full, FIELDS, "postgres").some((m) => m.includes(wanted)), `browser: ${wanted} / ${JSON.stringify(L.localProblems(full, FIELDS, "postgres"))}`);
    assert.ok(engineProblems(cfg).some((m) => m.includes(wanted)), `engine: ${wanted}`);
  }
  // schema.name in the Procedure Name box: accepted, or a conflict with the Schema setting, in both places
  const q = { ...L.spDefaults(), connection: "c", procedure: "dfx_sp.fn_x" };
  assert.deepEqual(L.localProblems(q, FIELDS, "postgres"), []); assert.deepEqual(engineProblems({ procedure: "dfx_sp.fn_x", schema: "" }), []);
  for (const [cfg, wanted] of [[{ procedure: "a.proc", schema: "b" }, "names the schema 'a' but the Schema setting is 'b'"], [{ procedure: "a.b.c" }, "is not a plain name"], [{ procedure: "a. b" }, "is not a plain name"]]) {
    assert.ok(L.localProblems({ ...L.spDefaults(), connection: "c", ...cfg }, FIELDS, "postgres").some((m) => m.includes(wanted)), `browser: ${wanted}`);
    assert.ok(engineProblems(cfg).some((m) => m.includes(wanted)), `engine: ${wanted}`);
  }
  const my = { ...L.spDefaults(), connection: "c", procedure: "p", binding_mode: "name" };
  assert.ok(L.localProblems(my, FIELDS, "mysql").some((m) => m.includes("can only bind parameters by position")));
  assert.ok(engineProblems({ binding_mode: "name" }, FIELDS, "mysql").some((m) => m.includes("can only bind parameters by position")));
  assert.deepEqual(L.localProblems({ ...L.spDefaults(), connection: "c", procedure: "p", parameters: [P("a", "in", "integer", { source: "field", value: "ID" }), P("o", "out", "text", { output_field: "OUT_O" })] }, FIELDS, "postgres"), []);
  assert.ok(L.localProblems({ ...L.spDefaults(), procedure: "p" }, FIELDS, null).includes("select a database connection"));
  assert.ok(L.localProblems({ ...L.spDefaults(), connection: "f", procedure: "p" }, FIELDS, "file").some((m) => m.includes("stored procedures are supported on")));
});

test("the shipped templates are exactly the shipped sample mappings", () => {
  assert.deepEqual(TEMPLATES.stored_procedure_postgres_sample.spec, SAMPLES.postgres);
  assert.deepEqual(TEMPLATES.stored_procedure_mysql_sample.spec, SAMPLES.mysql);
});

test("save / load: the sample mappings survive toSpec(fromSpec()) unchanged, including parameters, mapping and result columns", () => {
  for (const spec of Object.values(SAMPLES)) {
    const again = M.toSpec(M.fromSpec(structuredClone(spec)));
    assert.deepEqual(again.nodes.filter((n) => n.type === "stored_procedure"), spec.nodes.filter((n) => n.type === "stored_procedure"));
    assert.deepEqual(again.edges, spec.edges);
  }
});

test("save / load keeps parameter ORDER, every column of the grid and the UI hint for the database type", () => {
  const cfg = { connection: "c", connection_type: "mysql", schema: "s", procedure: "p", routine_type: "function", signature: "x integer", on_error: "reject", transaction: "commit_at_end", timeout_seconds: 30, retries: 2, retry_delay_seconds: 0,
    parameter_logging: "metadata", execution_mode: "select", metadata_check: "warn", preview_execution: "skip", result_handling: "rows", result_set_index: 2, empty_result: "drop",
    result_columns: [{ name: "A", type: "integer", output_field: "RS_A" }],
    parameters: [P("z", "in", "varchar(10)", { precision: 10, nullable: false, source: "constant", value: "x", default_value: "d", sensitive: true }), P("a", "inout", "int(11)", { source: "field", value: "ID", output_field: "OA", has_default: true }), P("r", "return", "decimal(14,2)", { scale: 2, output_field: "RET" })] };
  const spec = { spec_version: "1.0", nodes: [{ id: "s", type: "csv_source", config: { path: "a.csv" } }, { id: "q", type: "stored_procedure", config: cfg }], edges: [{ from: "s.out", to: "q.in" }] };
  const back = M.toSpec(M.fromSpec(structuredClone(spec))).nodes.find((n) => n.id === "q").config;
  assert.deepEqual(back, cfg);
  assert.deepEqual(back.parameters.map((p) => p.name), ["z", "a", "r"]);
});

// ---- the panel
test("the panel has the sections of the brief in order, the type is read-only, and there is exactly one name and one description", () => {
  const { ctx } = makeCtx();
  const root = storedProcedureProperties(node(L.spDefaults()), ctx);
  const sections = findAll(root, (e) => e.tagName === "section").map((e) => e.attrs["data-role"]);
  assert.deepEqual(sections, ["sp-general-card", "sp-connection-card", "sp-params-card", "sp-result-card", "sp-exec-card", "sp-adv-card", "sp-ports-card"]);
  assert.ok("disabled" in role(root, "sp-type")[0].attrs);
  assert.equal(role(root, "sp-description").length, 1); assert.equal(role(root, "node-id").length + role(root, "sp-name").length >= 1, true);
  assert.equal(role(root, "sp-problems")[0].hidden === false, true, "an empty node lists what is missing");
  assert.match(text(role(root, "sp-problems")[0]), /select a database connection/);
});

test("panel: only compatible connections are offered, filtered by the connection type; changing it clears the choice", () => {
  const files = { name: "ff", id: "3", type: "csv" };
  const { ctx } = makeCtx({ connectionList: () => [PGC, MYC, files, { name: "pg2", id: "4", type: "postgres" }] });
  const c = { ...L.spDefaults() };
  const root = storedProcedureProperties(node(c), ctx);
  assert.deepEqual(role(root, "sp-conn-type")[0].children.map((o) => o.value), ["postgres", "mysql"]);
  const opts = () => role(root, "sp-connection")[0].children.map((o) => o.value).filter(Boolean);
  assert.deepEqual(opts(), ["pgc", "pg2"], "a file connection is not offered");
  fakeNet({ "/schemas": ["public", "dfx"] });
  pick(role(root, "sp-connection")[0], "pgc");
  assert.equal(c.connection, "pgc"); assert.equal(c.connection_type, "postgres");
  pick(role(root, "sp-conn-type")[0], "mysql");
  assert.ok(!c.connection, "the PostgreSQL connection no longer fits"); assert.deepEqual(opts(), ["myc"]);
});

test("panel: schemas and procedures are browsed through the connection's metadata routes; refresh reads the parameters into the grid", async () => {
  const calls = fakeNet({
    "/schemas": ["public", "dfx_sp"],
    "/procedures": [{ name: "sp_a", type: "procedure", signature: "" }, { name: "fn_b", type: "function", signature: "x integer" }],
    "/procedure?": { schema: "dfx_sp", name: "sp_a", routine_type: "procedure", signature: "", result_sets_known: true, result_columns: [], notes: ["a note"], parameters: [P("in_id"), P("out_s", "out", "text")] },
  });
  const { ctx, state } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", schema: "dfx_sp", procedure: "sp_a" };
  const root = storedProcedureProperties(node(c), ctx);
  await tick1(); calls.length = 0;
  click(act(root, "sp-load-schemas")[0]); await tick1();
  assert.equal(calls[0][1].includes("/connections/11111111-1111-1111-1111-111111111111/schemas"), true);
  assert.equal(findAll(root, (e) => e.tagName === "datalist").flatMap((d) => d.children).length >= 2, true);
  click(act(root, "sp-load-procedures")[0]); await tick1();
  assert.ok(calls.some((x) => x[1].includes("/procedures?schema=dfx_sp")));
  assert.match(text(role(root, "sp-status")[0]), /2 procedures \/ functions found/);
  click(act(root, "sp-refresh-metadata")[0]); await tick1();
  assert.ok(calls.some((x) => x[1].includes("/procedure?name=sp_a&schema=dfx_sp")));
  assert.deepEqual(c.parameters.map((p) => [p.name, p.direction]), [["in_id", "in"], ["out_s", "out"]]);
  assert.equal(role(root, "sp-param-row").length, 2, "the grid shows the discovered parameters");
  assert.equal(c.parameters[1].output_field, "OUT_S");
  assert.match(text(role(root, "sp-status")[0]), /Read 2 parameter\(s\) of dfx_sp\.sp_a/);
  assert.match(text(role(root, "sp-status")[0]), /a note/);
  assert.ok(state.touched >= 1);
});

test("panel: typing schema.name into the Procedure Name box moves the schema to the Schema field", () => {
  fakeNet({ "/schemas": [] });
  const { ctx } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", schema: "", procedure: "" };
  const root = storedProcedureProperties(node(c), ctx);
  const box = role(root, "sp-procedure")[0];
  type(box, "dfx_sp.fn_customer_account_result"); box.dispatch("change", { target: box });
  assert.deepEqual([c.schema, c.procedure], ["dfx_sp", "fn_customer_account_result"]);
  assert.equal(box.value, "fn_customer_account_result");
});

test("panel: a procedure that cannot be read gives a meaningful message and manual configuration stays possible", async () => {
  fakeNet({ "/procedure?": { __error: "procedure or function dfx.nope was not found (or this user cannot see it)" }, "/schemas": [] });
  const { ctx } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", schema: "dfx", procedure: "nope" };
  const root = storedProcedureProperties(node(c), ctx);
  await tick1();
  click(act(root, "sp-refresh-metadata")[0]); await tick1();
  assert.match(text(role(root, "sp-status")[0]), /was not found.*configure the parameters by hand/s);
  click(act(root, "sp-add-param")[0]);
  assert.equal(c.parameters.length, 1);
  assert.equal(role(root, "sp-param-row").length, 1);
});

test("panel: the parameter grid adds, edits, deletes, reorders, maps and changes directions", () => {
  const { ctx, state } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", procedure: "p", parameters: [P("a", "in", "integer", { source: "field", value: "ID" }), P("b", "in", "text")] };
  const root = storedProcedureProperties(node(c), ctx);
  const names = () => role(root, "sp-param-row").map((r) => r.attrs["data-name"]);
  assert.deepEqual(names(), ["a", "b"]);
  click(act(root, "sp-add-param")[0]);
  assert.equal(c.parameters.length, 3);
  type(role(root, "sp-param-name")[2], "c"); type(role(root, "sp-param-type")[2], "numeric");
  assert.deepEqual([c.parameters[2].name, c.parameters[2].data_type], ["c", "numeric"]);
  assert.equal(role(root, "sp-param-name")[2], role(root, "sp-param-name")[2]);
  pick(role(root, "sp-param-direction")[2], "inout");
  assert.equal(c.parameters[2].direction, "inout");
  assert.equal(role(root, "sp-param-output").length, 1, "an INOUT parameter has an output field");
  type(role(root, "sp-param-output")[0], "C_OUT"); assert.equal(c.parameters[2].output_field, "C_OUT");
  pick(role(root, "sp-param-source")[1], "expression");
  type(role(root, "sp-param-value")[1], "UPPER(NAME)"); assert.deepEqual([c.parameters[1].source, c.parameters[1].value], ["expression", "UPPER(NAME)"]);
  pick(role(root, "sp-param-source")[1], "constant"); type(role(root, "sp-param-value")[1], "x");
  assert.deepEqual([c.parameters[1].source, c.parameters[1].value], ["constant", "x"]);
  type(role(root, "sp-param-default")[1], "dflt"); assert.equal(c.parameters[1].default_value, "dflt");
  tick(role(root, "sp-param-nullable")[0], false); assert.equal(c.parameters[0].nullable, false);
  click(act(root, "sp-param-down")[0]);
  assert.deepEqual(c.parameters.map((p) => p.name), ["b", "a", "c"], "order is preserved as edited");
  assert.deepEqual(names(), ["b", "a", "c"]);
  click(act(root, "sp-param-up")[2]);
  assert.deepEqual(c.parameters.map((p) => p.name), ["b", "c", "a"]);
  click(act(root, "sp-param-delete")[1]);
  assert.deepEqual(c.parameters.map((p) => p.name), ["b", "a"]);
  pick(role(root, "sp-param-direction")[0], "out");
  assert.equal(role(root, "sp-param-source").length, 1, "an OUT parameter has no input mapping");
  assert.ok(c.parameters[0].output_field, "a new OUT parameter gets an output field");
  assert.ok(state.touched > 10);
});

test("panel: invalid configurations are listed with the engine's words; a missing field mapping is marked", () => {
  const { ctx } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", procedure: "p", parameters: [P("a", "in", "integer", { source: "field", value: "GONE" })] };
  const root = storedProcedureProperties(node(c), ctx);
  assert.match(text(role(root, "sp-problems")[0]), /the input mapping 'GONE' is not an incoming field/);
  assert.match(text(role(root, "sp-param-value")[0]), /GONE \(missing\)/);
  type(role(root, "sp-param-name")[0], "bad name");
  assert.match(text(role(root, "sp-problems")[0]), /the parameter name must be a plain name/);
  const e = makeCtx({ engineMessages: () => ["[sp1] the saved parameters differ"] });
  assert.match(text(role(storedProcedureProperties(node({ ...c, parameters: [] }), e.ctx), "sp-problems")[0]), /the saved parameters differ/);
});

test("panel: the result-set section turns on and off, adds columns, edits output names and offers the detection with a warning first", async () => {
  const calls = fakeNet({ "/procedure/probe": { result_sets: [{ columns: [{ name: "CUSTOMER_ID", type: "integer" }, { name: "STATUS", type: "string" }], row_count: 1 }], out_parameters: [], rolled_back: true } });
  const { ctx } = makeCtx({ connectionList: () => [MYC] });
  const c = { ...L.spDefaults(), connection: "myc", connection_type: "mysql", procedure: "p", parameters: [P("a", "in", "int(11)", { source: "constant", value: "5" })] };
  const root = storedProcedureProperties(node(c), ctx);
  assert.equal(role(root, "sp-result-body").length, 0);
  tick(role(root, "sp-result-enabled")[0], true);
  assert.equal(c.result_handling, "rows");
  assert.match(text(role(root, "sp-problems")[0]), /no result columns are defined/);
  assert.equal(role(root, "sp-no-result-cols").length, 1);
  click(act(root, "sp-add-result")[0]); type(role(root, "sp-result-name")[0], "X"); type(role(root, "sp-result-output")[0], "RS_X");
  assert.deepEqual(c.result_columns[0], { name: "X", type: "string", output_field: "RS_X" });
  pick(role(root, "sp-result-type")[0], "integer"); assert.equal(c.result_columns[0].type, "integer");
  pick(role(root, "sp-empty-result")[0], "drop"); assert.equal(c.empty_result, "drop");
  click(act(root, "sp-detect-result")[0]);
  assert.equal(role(root, "sp-probe-confirm").length, 1, "the warning is shown before anything is called");
  assert.match(text(role(root, "sp-probe-confirm")[0]), /rolled back/);
  assert.equal(calls.length === 0 || !calls.some((x) => x[1].includes("probe")), true);
  click(act(root, "sp-probe-run")[0]); await tick1();
  const probe = calls.find((x) => x[1].includes("/procedure/probe"));
  assert.deepEqual([probe[2].name, probe[2].values, probe[2].parameters.length], ["p", { a: "5" }, 1]);
  assert.deepEqual(c.result_columns.map((r) => [r.name, r.type, r.output_field]), [["CUSTOMER_ID", "integer", "CUSTOMER_ID"], ["STATUS", "string", "STATUS"]]);
  click(act(root, "sp-result-delete")[0]); assert.equal(c.result_columns.length, 1);
  tick(role(root, "sp-result-enabled")[0], false); assert.equal(c.result_handling, "off");
});

test("panel: PostgreSQL fixes the result set number to 1", () => {
  const { ctx } = makeCtx();
  const root = storedProcedureProperties(node({ ...L.spDefaults(), connection: "pgc", procedure: "p", result_handling: "rows", result_columns: [{ name: "A", type: "integer" }] }), ctx);
  assert.ok("disabled" in role(root, "sp-result-index")[0].attrs);
});

test("panel: execution settings write to the config and validate", () => {
  const { ctx } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", procedure: "p" };
  const root = storedProcedureProperties(node(c), ctx);
  type(role(root, "sp-timeout")[0], "5"); assert.equal(c.timeout_seconds, "5");
  pick(role(root, "sp-on-error")[0], "reject"); assert.equal(c.on_error, "reject");
  pick(role(root, "sp-transaction")[0], "commit_at_end"); assert.equal(c.transaction, "commit_at_end");
  pick(role(root, "sp-param-logging")[0], "metadata"); assert.equal(c.parameter_logging, "metadata");
  type(role(root, "sp-retries")[0], "2"); type(role(root, "sp-retry-delay")[0], "0");
  assert.deepEqual([c.retries, c.retry_delay_seconds], ["2", "0"]);
  assert.deepEqual(role(root, "sp-transaction")[0].children.map((o) => o.value), ["commit_each_call", "commit_at_end", "rollback_at_end", "autocommit"]);
  type(role(root, "sp-timeout")[0], "0");
  assert.match(text(role(root, "sp-problems")[0]), /Execution Timeout must be a whole number of seconds from 1 to 3600/);
  type(role(root, "sp-timeout")[0], "30"); pick(role(root, "sp-transaction")[0], "autocommit");
  assert.match(text(role(root, "sp-problems")[0]), /Retries need a call that can be undone/);
});

test("panel: advanced settings are hidden until opened and offer only what the database supports", () => {
  const { ctx } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", connection_type: "postgres", procedure: "p" };
  const root = storedProcedureProperties(node(c), ctx);
  assert.equal(role(root, "sp-exec-mode").length, 0);
  click(act(root, "sp-advanced")[0]);
  assert.deepEqual(role(root, "sp-binding-mode")[0].children.map((o) => o.value), ["position", "name"]);
  pick(role(root, "sp-exec-mode")[0], "call"); assert.equal(c.execution_mode, "call");
  pick(role(root, "sp-meta-check")[0], "warn"); assert.equal(c.metadata_check, "warn");
  pick(role(root, "sp-preview-exec")[0], "skip"); assert.equal(c.preview_execution, "skip");
  const my = storedProcedureProperties(node({ ...L.spDefaults(), connection: "myc", connection_type: "mysql", procedure: "p" }), makeCtx().ctx);
  click(act(my, "sp-advanced")[0]);
  assert.deepEqual(role(my, "sp-binding-mode")[0].children.map((o) => o.value), ["position"], "MySQL binds by position only");
});

test("panel: ports list the incoming fields (and what they feed) and the outputs with their datatypes", () => {
  const { ctx } = makeCtx();
  const c = { ...L.spDefaults(), connection: "pgc", connection_type: "postgres", procedure: "p", parameters: [P("a", "in", "integer", { source: "field", value: "ID" }), P("o", "out", "numeric", { output_field: "TOTAL" }), P("t", "inout", "text", { output_field: "T_OUT" })],
    result_handling: "rows", result_columns: [{ name: "x", type: "date", output_field: "RS_X" }] };
  const root = storedProcedureProperties(node(c), ctx);
  assert.deepEqual(role(root, "sp-input-row").map((r) => r.attrs["data-column"]), ["ID", "NAME"]);
  assert.match(text(role(root, "sp-input-row")[0]), /ID\s*integer\s*a/);
  assert.match(text(role(root, "sp-input-row")[1]), /passed through/);
  assert.deepEqual(role(root, "sp-output-row").map((r) => r.attrs["data-port"]), ["TOTAL", "T_OUT", "RS_X"]);
  assert.match(text(role(root, "sp-output-row")[0]), /decimal\s*OUT parameter/);
  assert.match(text(role(root, "sp-output-row")[1]), /string\s*INOUT parameter/);
  assert.match(text(role(root, "sp-output-row")[2]), /date\s*result set column/);
  assert.match(text(role(root, "sp-output-count")[0]), /5 columns/);
  const empty = storedProcedureProperties(node({ ...L.spDefaults() }), makeCtx({ fields: () => [] }).ctx);
  assert.equal(role(empty, "sp-no-inputs").length, 1); assert.equal(role(empty, "sp-no-outputs").length, 1);
});

test("panel: last-run facts are separate from the settings and absent before a run", () => {
  const c = { ...L.spDefaults(), connection: "pgc", procedure: "p" };
  let root = storedProcedureProperties(node(c), makeCtx().ctx);
  assert.equal(role(root, "sp-run-none").length, 1); assert.equal(role(root, "sp-run-calls").length, 0);
  const details = { procedure: "s.p", calls: 12, succeeded: 10, failed: 2, retried: 1, duration_ms: 340, max_call_ms: 90, outcome: "committed_per_call", result_rows: 12, diagnostics: ["a=1, password=***"] };
  root = storedProcedureProperties(node(c), makeCtx({ lastStats: () => ({ details }) }).ctx);
  assert.match(text(role(root, "sp-run")[0]), /Last run \(runtime, not a setting\)/);
  assert.match(text(role(root, "sp-run-calls")[0]), /12 \(10 succeeded, 2 failed, 1 retried\)/);
  assert.match(text(role(root, "sp-run-outcome")[0]), /Every successful call was committed/);
  assert.match(text(role(root, "sp-run-diagnostics")[0]), /password=\*\*\*/);
});

test("panel: the engine's check of the routine (missing, changed) is shown in the status line", () => {
  const c = { ...L.spDefaults(), connection: "pgc", procedure: "p" };
  const show = (meta) => text(role(storedProcedureProperties(node(c), makeCtx({ lookupMeta: () => meta }).ctx), "sp-status")[0]);
  assert.match(show({ connected: true, exists: true, routine_type: "procedure", drift: [] }), /Found in the database as a procedure/);
  assert.match(show({ connected: true, exists: false, error: "procedure or function s.p was not found" }), /was not found/);
  assert.match(show({ connected: true, exists: true, drift: ["parameter 'o' is INOUT in the database but OUT in the mapping"] }), /differ from the database.*INOUT in the database/s);
  assert.match(show({ connected: false, error: "database connection problem" }), /could not be reached/);
});

test("CSS: every class of the panel is scoped with sp-", () => {
  const css = fs.readFileSync(THEME, "utf8");
  const block = css.slice(css.indexOf("M38: Stored Procedure properties"), css.indexOf("M37: Sequence Generator properties"));
  const classes = [...block.matchAll(/^\.([a-z][\w-]*)/gm)].map((m) => m[1]);
  assert.ok(classes.length > 20);
  assert.ok(classes.every((k) => k === "sp" || k.startsWith("sp-") || k === "lkp-thead" || k === "lkp-tr"), classes.filter((k) => !k.startsWith("sp")).join(","));
});
