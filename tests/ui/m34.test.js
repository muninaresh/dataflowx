// M34: the Transaction Control transformation in the browser code: pure rules (txn_logic.js), the model (model.js) and the panel (txn_ui.js).
// Runs in Node with the DOM stand-in; no server, no network.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { installDom, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/txn_logic.js");
const M = await import("../../frontend/js/model.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { transactionControlProperties } = await import("../../frontend/js/txn_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");

const SAMPLE = new URL("../../samples/m34_tc_transaction_control_test.json", import.meta.url);
const THEME = new URL("../../frontend/css/theme.css", import.meta.url);
const FIELDS = ["ID", "DEPARTMENT", "STATUS", "AMOUNT", "VALIDATION_STATUS"];
const TYPES = { ID: "integer", DEPARTMENT: "string", STATUS: "string", AMOUNT: "decimal", VALIDATION_STATUS: "string" };
function makeCtx(fields = FIELDS, messages = []) {
  const state = { touched: 0, hooks: [] };
  const ctx = { touch: () => { state.touched++; }, fields: () => fields, onFields: (fn) => state.hooks.push(fn), incomingTypes: () => TYPES, engineMessages: () => messages,
    functions: { functions: [], operators: [] } };
  return { ctx, state };
}
const node = (config) => ({ id: "tc1", type: "transaction_control", config });
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);
const GOOD = "IIF(STATUS = 'COMPLETED', TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)";

test("Transaction Control is in the palette between Surrogate Key and Union, with its own icon", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.indexOf("surrogate_key") < types.indexOf("transaction_control") && types.indexOf("transaction_control") < types.indexOf("union"));
  assert.ok(NODE_LOOK.transaction_control);
  assert.equal(M.typeInfo("transaction_control").label, "Transaction Control");
});

test("ports: one input, one output, like Filter", () => {
  assert.deepEqual(M.inPortsOf("transaction_control"), M.inPortsOf("filter"));
  assert.equal(M.outPortsOf("transaction_control").length, M.outPortsOf("filter").length);
});

test("a new node starts empty; what is saved keeps the expression and drops an empty description", () => {
  assert.deepEqual(M.typeInfo("transaction_control").defaults(), { expression: "", description: "" });
  assert.deepEqual(M.cleanConfig("transaction_control", { expression: GOOD, description: "  " }), { expression: GOOD });
  assert.deepEqual(M.cleanConfig("transaction_control", { expression: GOOD, description: "Commit completed rows" }), { expression: GOOD, description: "Commit completed rows" });
});

test("the node summary shows the expression, shortened", () => {
  assert.equal(L.txnSummary({ expression: "" }), "add an expression");
  assert.ok(L.txnSummary({ expression: GOOD + GOOD }).length <= 34);
  assert.equal(L.txnSummary({ expression: "TC_COMMIT_AFTER" }), "TC_COMMIT_AFTER");
});

test("save and reload through the spec keeps the whole configuration and the connections", () => {
  const spec = JSON.parse(fs.readFileSync(SAMPLE, "utf8"));
  const model = M.fromSpec(spec);
  const back = JSON.parse(JSON.stringify(M.toSpec(model)));
  const before = spec.nodes.filter((n) => n.type === "transaction_control"), after = back.nodes.filter((n) => n.type === "transaction_control");
  assert.equal(after.length, 6);
  for (const n of before) assert.deepEqual(after.find((a) => a.id === n.id).config, n.config);
  assert.deepEqual(back.edges.slice().sort((a, b) => (a.from + a.to).localeCompare(b.from + b.to)), spec.edges.slice().sort((a, b) => (a.from + a.to).localeCompare(b.from + b.to)));
});

test("the shipped template is exactly the shipped sample mapping", () => {
  assert.deepEqual(TEMPLATES.transaction_control_sample.spec, JSON.parse(fs.readFileSync(SAMPLE, "utf8")));
});

test("the constants table matches the engine's constants", () => {
  assert.deepEqual(L.TC_NAMES, ["TC_CONTINUE_TRANSACTION", "TC_COMMIT_BEFORE", "TC_COMMIT_AFTER", "TC_ROLLBACK_BEFORE", "TC_ROLLBACK_AFTER"]);
  for (const k of L.TC_CONSTANTS) assert.ok(k.description.length > 20);
});

test("local checks: empty, brackets, quotes, unsupported constant, unknown field, no constant, field named like a constant", () => {
  assert.match(L.localProblems({ expression: "" }, FIELDS)[0], /Enter a transaction control expression/);
  assert.deepEqual(L.localProblems({ expression: GOOD }, FIELDS), []);
  assert.ok(L.localProblems({ expression: "IIF(ID = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION" }, FIELDS).some((m) => /brackets/.test(m)));
  assert.ok(L.localProblems({ expression: "IIF(STATUS = 'A, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)" }, FIELDS).some((m) => /quote/.test(m)));
  assert.ok(L.localProblems({ expression: "IIF(ID = 1, TC_COMMIT_NOW, TC_CONTINUE_TRANSACTION)" }, FIELDS).some((m) => /not a supported transaction control constant/.test(m)));
  assert.ok(L.localProblems({ expression: "IIF(NOPE = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)" }, FIELDS).some((m) => /Unknown field NOPE/.test(m)));
  assert.ok(L.localProblems({ expression: "STATUS" }, FIELDS).some((m) => /must return a transaction control constant/.test(m)));
  assert.ok(L.localProblems({ expression: "TC_COMMIT_AFTER" }, [...FIELDS, "TC_COMMIT_AFTER"]).some((m) => /has the name of a transaction control constant/.test(m)));
  assert.deepEqual(L.localProblems({ expression: "IIF(ID = 8, ABORT('x'), TC_CONTINUE_TRANSACTION)" }, FIELDS), []);
});

test("text inside quotes is never taken for a field, and function names are not fields", () => {
  assert.deepEqual(L.identifiersOf("IIF(STATUS = 'ID NOPE', TC_COMMIT_AFTER, UPPER(DEPARTMENT) = 'X')"), ["STATUS", "TC_COMMIT_AFTER", "DEPARTMENT"]);
});

test("the panel has General, configuration and behaviour sections; the type is read-only", () => {
  const { ctx } = makeCtx();
  const root = transactionControlProperties(node({ expression: GOOD }), ctx);
  for (const r of ["txn-general-card", "txn-config-card", "txn-behaviour-card", "txn-expression", "txn-constants", "txn-fields"]) assert.equal(role(root, r).length, 1, r);
  const type = role(root, "txn-type")[0];
  assert.equal(type.value ?? type.attrs.value, "Transaction Control");
  assert.ok(type.attrs.disabled !== undefined && type.attrs.disabled !== false);
});

test("all five constants are listed and each Insert button puts its constant into the expression", () => {
  const { ctx, state } = makeCtx();
  const n = node({ expression: "" });
  const root = transactionControlProperties(n, ctx);
  assert.equal(role(root, "txn-constant-row").length, 5);
  const box = role(root, "txn-expression")[0];
  for (const b of action(root, "txn-insert-constant")) { box.value = ""; b.attrs.on ? b.attrs.on.click() : b.listeners.click[0]({}); assert.equal(box.value, b.attrs["data-insert"]); }
  assert.ok(state.touched >= 5);
  assert.match(n.config.expression, /^TC_/);
});

test("incoming fields are listed with their datatypes and can be inserted", () => {
  const { ctx } = makeCtx();
  const root = transactionControlProperties(node({ expression: "" }), ctx);
  const rows = role(root, "txn-field-row");
  assert.deepEqual(rows.map((r) => r.attrs["data-field"]), FIELDS);
  assert.deepEqual(role(root, "txn-field-type").map(text), FIELDS.map((f) => TYPES[f]));
  assert.equal(action(root, "txn-insert-field").length, FIELDS.length);
});

test("with nothing connected the panel says so instead of showing an empty table", () => {
  const { ctx } = makeCtx([]);
  const root = transactionControlProperties(node({ expression: GOOD }), ctx);
  assert.equal(role(root, "txn-no-fields").length, 1);
});

test("validation status: required, invalid, valid; engine messages are shown", () => {
  const empty = transactionControlProperties(node({ expression: "" }), makeCtx().ctx);
  assert.equal(role(empty, "txn-status")[0].attrs["data-state"], "empty");
  const bad = transactionControlProperties(node({ expression: "IIF(ID = 1, TC_COMMIT_NOW, TC_CONTINUE_TRANSACTION)" }), makeCtx().ctx);
  assert.equal(role(bad, "txn-status")[0].attrs["data-state"], "invalid");
  const ok = transactionControlProperties(node({ expression: GOOD }), makeCtx().ctx);
  assert.equal(role(ok, "txn-status")[0].attrs["data-state"], "valid");
  const eng = transactionControlProperties(node({ expression: GOOD }), makeCtx(FIELDS, ["[tc1] the expression can return the field 'X', which is not a transaction control constant."]).ctx);
  assert.equal(role(eng, "txn-status")[0].attrs["data-state"], "invalid");
  assert.match(text(role(eng, "txn-messages")[0]), /not a transaction control constant/);
});

test("typing updates the saved expression and re-validates; an example can be applied", () => {
  const { ctx, state } = makeCtx();
  const n = node({ expression: "" });
  const root = transactionControlProperties(n, ctx);
  const box = role(root, "txn-expression")[0];
  box.value = GOOD;
  (box.attrs.on ? box.attrs.on.input : box.listeners.input[0])({ target: box });
  assert.equal(n.config.expression, GOOD);
  assert.equal(role(root, "txn-status")[0].attrs["data-state"], "valid");
  const ex = action(root, "txn-example")[0];
  (ex.attrs.on ? ex.attrs.on.click : ex.listeners.click[0])({});
  assert.equal(n.config.expression, L.EXAMPLES[0].expr);
  assert.ok(state.touched >= 2);
});

test("a very long expression renders without error and the box wraps (no horizontal scrolling)", () => {
  const long = "IIF(" + Array.from({ length: 60 }, (_, i) => `STATUS = 'V${i}'`).join(" OR ") + ", TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)";
  const root = transactionControlProperties(node({ expression: long }), makeCtx().ctx);
  assert.equal(text(role(root, "txn-expression")[0]), long);       // a textarea's initial content is its text
  const css = fs.readFileSync(THEME, "utf8");
  assert.match(css, /\.tc-expression\s*\{[^}]*overflow-wrap:\s*anywhere/);
  assert.match(css, /\.tc-expression\s*\{[^}]*box-sizing:\s*border-box/);
});

test("when the incoming fields change the list and the checks are redrawn", () => {
  let current = ["ID"];
  const state = { hooks: [] };
  const ctx = { touch() {}, fields: () => current, onFields: (fn) => state.hooks.push(fn), incomingTypes: () => ({}), engineMessages: () => [], functions: { functions: [], operators: [] } };
  const root = transactionControlProperties(node({ expression: GOOD }), ctx);
  assert.equal(role(root, "txn-field-row").length, 1);
  current = FIELDS;
  state.hooks.forEach((f) => f());
  assert.equal(role(root, "txn-field-row").length, 5);
});

test("the panel's classes all start with tc- or reuse the existing lkp- cards", () => {
  const root = transactionControlProperties(node({ expression: GOOD }), makeCtx().ctx);
  const classes = new Set(findAll(root, (e) => e.classList && e.classList.length).flatMap((e) => [...e.classList]));
  for (const c of classes) assert.ok(/^(tc|lkp|btn|chip|mono|small|fninfo|fnlist|ops)/.test(c) || c === "bad" || c === "ok", c);
});
