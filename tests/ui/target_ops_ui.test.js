import test from "node:test";
import assert from "node:assert/strict";
import { installDom, byAttr, find, findAll, text } from "./dom_stub.js";
installDom();
const { nodeForm } = await import("../../frontend/js/forms.js");
const T = await import("../../frontend/js/target_ops_ui.js");
const M = await import("../../frontend/js/model.js");

function make(type = "pg_target", config = {}) {
  const node = { id: "tgt", type, config: { connection: "demo", object: "public.dim", strategy: "upsert", keys: [], fields: [{ target: "customer_id", source: "id" }, { target: "customer_name", source: "name" }, { target: "tier", source: "tier" }], ...config } };
  let touched = 0, refreshed = 0, hooks = [], messages = [], analyzed = 0;
  const ctx = { touch: () => { touched++; }, refreshPanel: () => { refreshed++; }, connections: [], functions: { functions: [], operators: [] },
    fields: () => ["id", "name", "tier", "status"], onFields: (fn) => hooks.push(fn), targetColumns: () => ["customer_id", "customer_name", "tier"], loadTargetColumns: async () => {},
    engineMessages: () => messages, analyzeNow: () => { analyzed++; }, parameters: () => [] };
  const draw = () => nodeForm(node, ctx);
  return { node, ctx, draw, counts: () => ({ touched, refreshed, analyzed }), setMessages: (m) => { messages = m; hooks.forEach((f) => f()); } };
}
const pick = (root, attr, value) => find(root, (e) => e.attrs[attr] === value);
const modeSelect = (root) => findAll(root, (e) => e.tagName === "select").find((s) => s.childNodes.some((o) => o.value === "data_driven"));
const choose = (select, value) => { select.value = value; select.dispatch("change"); };

test("existing targets are unchanged: no operation means the load strategy and its keys are shown", () => {
  const f = make("pg_target", { strategy: "upsert", keys: ["customer_id"] });
  const root = f.draw();
  assert.equal(modeSelect(root).value, "");
  assert.match(text(root), /Load strategy/);
  assert.match(text(root), /Key columns/);
  assert.equal(f.node.config.operation, undefined);
});

test("choosing Data Driven shows the expression, constants, example and advanced settings; strategy is hidden", () => {
  const f = make();
  choose(modeSelect(f.draw()), "data_driven");
  assert.equal(f.node.config.operation.mode, "data_driven");
  assert.equal(f.node.config.strategy, "append", "the old upsert strategy cannot stay");
  const root = f.draw();
  assert.ok(pick(root, "data-role", "operation-expression"));
  for (const n of T.OPERATION_CONSTANTS) assert.ok(find(root, (e) => e.attrs["data-insert"] === n), n);
  assert.match(text(pick(root, "data-role", "operation-example")), /DF_REJECT/);
  assert.match(text(pick(root, "data-role", "operation-return")), /never treated as Insert/);
  assert.ok(pick(root, "data-role", "operation-advanced"));
  assert.doesNotMatch(text(root), /Load strategy(?! \()/);
  assert.equal(f.node.config.operation.expression, undefined, "the example is help text, never stored as logic");
});

test("typing the expression stores it and marks the mapping changed", () => {
  const f = make("pg_target", { operation: { mode: "data_driven" } });
  const area = pick(f.draw(), "data-role", "operation-expression");
  area.value = "IIF(STATUS = 'NEW', DF_INSERT, DF_REJECT)";
  area.dispatch("input");
  assert.equal(f.node.config.operation.expression, "IIF(STATUS = 'NEW', DF_INSERT, DF_REJECT)");
  assert.ok(f.counts().touched > 0);
});

test("validate shows the engine's messages inline and asks the designer to re-check", () => {
  const f = make("pg_target", { operation: { mode: "data_driven", expression: "X" } });
  const root = f.draw();
  f.setMessages(["operation expression uses unknown field 'X'"]);
  assert.match(text(pick(root, "data-role", "operation-messages")), /unknown field 'X'/);
  pick(root, "data-action", "validate-operation").dispatch("click");
  assert.equal(f.counts().analyzed, 1);
});

test("only the relevant settings appear for each mode", () => {
  const roles = (mode) => { const root = make("pg_target", { operation: { mode } }).draw(); return { keys: !!pick(root, "data-role", "keys"), cols: !!pick(root, "data-role", "update-columns"), expr: !!pick(root, "data-role", "operation-expression"), txt: text(root) }; };
  const ins = roles("insert"); assert.deepEqual([ins.keys, ins.cols, ins.expr], [false, false, false]); assert.match(ins.txt, /Load strategy/);
  const upd = roles("update"); assert.deepEqual([upd.keys, upd.cols], [true, true]); assert.match(upd.txt, /Update finds no matching row/); assert.doesNotMatch(upd.txt, /Delete finds no/);
  const del = roles("delete"); assert.deepEqual([del.keys, del.cols], [true, false]); assert.match(del.txt, /Delete finds no matching row/);
  const ups = roles("upsert"); assert.doesNotMatch(ups.txt, /finds no matching row/);
  const dd = roles("data_driven"); assert.match(dd.txt, /Update finds no/); assert.match(dd.txt, /Delete finds no/); assert.match(dd.txt, /Invalid operation/);
});

test("composite keys: chips toggle columns and the list is saved in order of selection", () => {
  const f = make("pg_target", { operation: { mode: "update" } });
  const root = f.draw();
  const chip = (n) => find(pick(root, "data-role", "shared-keys"), (e) => e.attrs["data-col"] === n);
  chip("customer_id").dispatch("click");
  chip("tier").dispatch("click");
  assert.deepEqual(f.node.config.operation.keys, ["customer_id", "tier"]);
  chip("customer_id").dispatch("click");
  assert.deepEqual(f.node.config.operation.keys, ["tier"]);
});

test("data driven: separate key lists per operation, and back to shared keeps one list", () => {
  const f = make("pg_target", { operation: { mode: "data_driven", keys: ["customer_id"] } });
  let root = f.draw();
  const box = pick(root, "data-role", "keys");
  const sep = findAll(box, (e) => e.tagName === "input" && e.attrs.type === "checkbox")[0];
  sep.checked = true; sep.dispatch("change");
  for (const o of ["update", "upsert", "delete"]) assert.ok(pick(box, "data-role", `${o}-keys`), o);
  find(pick(box, "data-role", "delete-keys"), (e) => e.attrs["data-col"] === "tier").dispatch("click");
  assert.deepEqual(f.node.config.operation.delete_keys, ["tier"]);
  const sep2 = findAll(box, (e) => e.tagName === "input" && e.attrs.type === "checkbox")[0];
  sep2.checked = false; sep2.dispatch("change");
  assert.equal(f.node.config.operation.delete_keys, undefined);
  assert.deepEqual(f.node.config.operation.keys, ["customer_id"]);
});

test("update columns and null handling are configurable", () => {
  const f = make("pg_target", { operation: { mode: "upsert", keys: ["customer_id"] } });
  const root = f.draw();
  const sel = findAll(pick(root, "data-role", "update-columns"), (e) => e.tagName === "select")[0];
  choose(sel, "selected");
  assert.deepEqual(f.node.config.operation.update_columns, ["customer_name", "tier"], "keys are excluded by default");
  choose(sel, "all");
  assert.equal(f.node.config.operation.update_columns, undefined);
  const nulls = findAll(root, (e) => e.tagName === "select").find((s) => s.childNodes.some((o) => o.value === "yes"));
  assert.equal(nulls.value, "no");
  choose(nulls, "yes");
  assert.equal(f.node.config.operation.update_null_values, true);
  choose(nulls, "no");
  assert.equal(f.node.config.operation.update_null_values, undefined);
});

test("policies are saved only when they differ from the safe default", () => {
  const f = make("pg_target", { operation: { mode: "update", keys: ["customer_id"] } });
  const root = f.draw();
  const unmatched = findAll(root, (e) => e.tagName === "select").find((s) => s.childNodes.some((o) => o.value === "ignore_warn"));
  choose(unmatched, "count");
  assert.equal(f.node.config.operation.unmatched_update, "count");
  choose(unmatched, "reject");
  assert.equal(f.node.config.operation.unmatched_update, undefined);
  const commit = pick(root, "data-role", "commit_interval");
  commit.value = "500"; commit.dispatch("input");
  assert.equal(f.node.config.operation.commit_interval, 500);
  commit.value = "abc"; commit.dispatch("input");
  assert.equal(f.node.config.operation.commit_interval, 500, "not a number: ignored");
});

test("switching modes keeps the expression, keys and policies; going back to the strategy only switches it off", () => {
  const f = make("pg_target", { operation: { mode: "data_driven", expression: "IIF(a=1, DF_INSERT, DF_REJECT)", keys: ["customer_id"], unmatched_update: "count" } });
  choose(modeSelect(f.draw()), "update");
  choose(modeSelect(f.draw()), "");
  assert.equal(f.node.config.operation.enabled, false);
  assert.match(text(f.draw()), /Load strategy/);
  choose(modeSelect(f.draw()), "data_driven");
  const op = f.node.config.operation;
  assert.deepEqual([op.expression, op.keys, op.unmatched_update, op.enabled], ["IIF(a=1, DF_INSERT, DF_REJECT)", ["customer_id"], "count", undefined]);
});

test("moving from the old upsert strategy carries its keys over; truncate cannot follow a non-insert mode", () => {
  const c = { strategy: "upsert", keys: ["customer_id"] };
  T.setMode(c, "upsert");
  assert.deepEqual([c.strategy, c.operation.keys], ["append", ["customer_id"]]);
  const d = { strategy: "truncate_load" };
  T.setMode(d, "delete");
  assert.equal(d.strategy, "append");
  const e = { strategy: "truncate_load" };
  T.setMode(e, "insert");
  assert.equal(e.strategy, "truncate_load");
});

test("file targets say they only support Insert and get no operation selector", () => {
  const f = make("csv_target", { path: "o.csv", strategy: "append" });
  const root = f.draw();
  assert.match(text(pick(root, "data-role", "file-operation-note")), /Insert only/);
  assert.equal(modeSelect(root), undefined);
});

test("serialization: empty optional values are dropped, numbers become numbers, the old strategy key stays valid, and it round-trips", () => {
  const cfg = { connection: "d", object: "public.dim", strategy: "append", fields: [], operation: { mode: "data_driven", expression: "IIF(a=1, DF_INSERT, DF_REJECT)", keys: ["id"], update_keys: [], batch_size: "250", unmatched_update: "", enabled: true } };
  const clean = M.cleanConfig("pg_target", cfg);
  assert.deepEqual(clean.operation, { mode: "data_driven", expression: "IIF(a=1, DF_INSERT, DF_REJECT)", keys: ["id"], batch_size: 250 });
  assert.deepEqual(M.cleanConfig("pg_target", clean), clean);
  const off = M.cleanConfig("pg_target", { object: "a.b", operation: { mode: "update", keys: ["id"], enabled: false } });
  assert.equal(off.operation.enabled, false, "the switched-off settings are kept");
});

test("the canvas summary names the operation", () => {
  const n = { type: "pg_target", config: { object: "public.dim", strategy: "append", operation: { mode: "data_driven" } } };
  assert.match(M.summary(n), /data driven/);
  assert.match(M.summary({ type: "pg_target", config: { object: "public.dim", strategy: "upsert" } }), /upsert/);
});

test("MySQL targets get the same operation panel", () => {
  const f = make("mysql_target", { object: "testdb.dim", strategy: "append" });
  const root = f.draw();
  assert.ok(modeSelect(root));
  choose(modeSelect(root), "delete");
  assert.equal(f.node.config.operation.mode, "delete");
  assert.match(text(f.draw()), /MySQL \(InnoDB\)/);
  assert.match(M.summary({ type: "mysql_target", config: { object: "testdb.dim", operation: { mode: "upsert" } } }), /upsert/);
});
