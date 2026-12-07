// M32: the Rank transformation in the browser code: pure rules (rank_logic.js), the model (model.js) and the panel (rank_ui.js).
// Runs in Node with the DOM stand-in; no server, no network.
import test from "node:test";
import assert from "node:assert/strict";
import { installDom, byAttr, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/rank_logic.js");
const M = await import("../../frontend/js/model.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { rankProperties } = await import("../../frontend/js/rank_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");

const FIELDS = ["EMP_ID", "DEPARTMENT", "SALARY", "EXPERIENCE"];
function makeCtx(fields = FIELDS, messages = []) {
  const state = { touched: 0, hooks: [] };
  const ctx = { touch: () => { state.touched++; }, fields: () => fields, onFields: (fn) => state.hooks.push(fn), incomingTypes: () => ({ SALARY: "decimal", DEPARTMENT: "string" }), engineMessages: () => messages };
  return { ctx, state };
}
const node = (config) => ({ id: "rk1", type: "rank", config });
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const off = (e) => e.attrs.disabled !== undefined && e.attrs.disabled !== false && e.attrs.disabled !== "false";
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);

test("Rank is in the palette between Pivot and Remove Null Rows, with its own icon", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.indexOf("pivot") < types.indexOf("rank") && types.indexOf("rank") < types.indexOf("remove_null_rows"));
  assert.ok(NODE_LOOK.rank);
  assert.equal(M.typeInfo("rank").label, "Rank");
});

test("a new Rank node starts with usable defaults and what is saved drops empty rows", () => {
  const d = M.typeInfo("rank").defaults();
  assert.equal(d.function, "rank"); assert.equal(d.output, "RANK"); assert.equal(d.type, "integer"); assert.equal(d.selection, "all");
  const c = M.cleanConfig("rank", { partition_by: ["DEPARTMENT", ""], order_by: [{ field: "SALARY", order: "desc" }, { field: "" }], function: "dense_rank", output: " R ", type: "integer", selection: "top", n: "3", ties: "keep" });
  assert.deepEqual(c, { partition_by: ["DEPARTMENT"], order_by: [{ field: "SALARY", order: "desc", nulls: "last" }], function: "dense_rank", output: "R", type: "integer", selection: "top", n: 3 });
  const all = M.cleanConfig("rank", { order_by: [{ field: "SALARY" }], selection: "all", n: 5, ties: "exact" });
  assert.equal(all.n, undefined); assert.equal(all.ties, undefined);
  assert.equal(M.cleanConfig("rank", { order_by: [{ field: "S" }], selection: "bottom", n: 2, ties: "exact" }).ties, "exact");
});

test("saving and reopening keeps every setting", () => {
  const cfg = { partition_by: ["DEPARTMENT"], order_by: [{ field: "SALARY", order: "desc", nulls: "first" }, { field: "EXPERIENCE", order: "asc", nulls: "last" }], function: "row_number", output: "POS", type: "decimal", selection: "bottom", n: 5, ties: "exact", description: "x" };
  assert.deepEqual(M.cleanConfig("rank", JSON.parse(JSON.stringify(cfg))), cfg);
});

test("the canvas summary says what the node does", () => {
  assert.equal(L.rankSummary({ order_by: [] }), "choose ranking columns");
  assert.equal(L.rankSummary({ function: "rank", order_by: [{ field: "SALARY", order: "desc" }], partition_by: ["DEPARTMENT"], selection: "top", n: 3 }), "Rank by SALARY ↓ per DEPARTMENT · top 3");
  assert.match(L.rankSummary({ function: "dense_rank", order_by: [{ field: "A", order: "asc" }, { field: "B" }] }), /Dense Rank by A ↑ \+1/);
});

test("the wording of Top N / Bottom N names the exact behaviour", () => {
  const base = { order_by: [{ field: "SALARY", order: "desc" }], partition_by: ["DEPARTMENT"], function: "rank", selection: "top", n: 3 };
  assert.match(L.selectionText(base), /highest rows of SALARY, inside every partition/);
  assert.match(L.selectionText(base), /tie that crosses the boundary keeps all of its rows/);
  assert.match(L.selectionText({ ...base, ties: "exact" }), /Never more than 3 rows/);
  assert.match(L.selectionText({ ...base, function: "row_number" }), /exactly 3 rows/);
  assert.match(L.selectionText({ ...base, function: "dense_rank" }), /3 distinct values/);
  assert.match(L.selectionText({ ...base, order_by: [{ field: "SALARY", order: "asc" }] }), /not numbered 1\.\.3 \(use Descending/);
  assert.equal(L.selectionText({ selection: "all" }), "Every row leaves, with its rank.");
});

test("local checks: missing columns, duplicates, name clashes and a bad N", () => {
  const c = { partition_by: ["X", "X"], order_by: [{ field: "SALARY" }, { field: "SALARY" }, { field: "GONE" }], output: "SALARY", selection: "top", n: 0 };
  const p = L.localProblems(c, FIELDS).join(" | ");
  for (const part of ["Partition column X is listed twice", "Ranking column SALARY is listed twice", "Ranking column GONE is not available", "already used by an incoming column", "whole number of at least 1", "Partition column X is not available"]) assert.ok(p.includes(part), part);
  assert.deepEqual(L.localProblems({ order_by: [{ field: "SALARY" }], output: "R" }, FIELDS), []);
  assert.deepEqual(L.localProblems({ order_by: [] , output: "R" }, FIELDS), ["Add at least one ranking column."]);
});

test("the panel has the five sections of the brief in order", () => {
  const { ctx } = makeCtx();
  const panel = rankProperties(node(M.typeInfo("rank").defaults()), ctx);
  assert.deepEqual(findAll(panel, (e) => e.tagName === "h4").map(text), ["General", "Partition by (group)", "Ranking columns", "Rank output", "Top N / Bottom N"]);
});

test("General: the ranking function is saved", () => {
  const n = node(M.typeInfo("rank").defaults()), { ctx, state } = makeCtx();
  const panel = rankProperties(n, ctx);
  const sel = byAttr(panel, "data-role", "rank-function");
  sel.value = "dense_rank"; sel.dispatch("change");
  assert.equal(n.config.function, "dense_rank"); assert.ok(state.touched > 0);
});

test("Partition: add, order and remove columns; a column that disappeared upstream is flagged", () => {
  const n = node({ ...M.typeInfo("rank").defaults(), partition_by: ["GONE"] }), { ctx } = makeCtx();
  const panel = rankProperties(n, ctx);
  assert.match(text(byAttr(panel, "data-role", "partition-selected")), /GONE\s*not available/);
  action(panel, "partition-remove")[0].dispatch("click");
  assert.deepEqual(n.config.partition_by, []);
  action(panel, "partition-add")[0].dispatch("click"); action(panel, "partition-add")[0].dispatch("click");
  assert.deepEqual(n.config.partition_by, ["EMP_ID", "DEPARTMENT"]);
  assert.ok(!text(byAttr(panel, "data-role", "partition-available")).includes("DEPARTMENT"));
  action(panel, "partition-down")[0].dispatch("click");
  assert.deepEqual(n.config.partition_by, ["DEPARTMENT", "EMP_ID"]);
});

test("Ranking columns: add, choose column, direction and nulls, reorder, remove; the datatype is shown", () => {
  const n = node({ ...M.typeInfo("rank").defaults(), order_by: [{ field: "SALARY", order: "desc", nulls: "last" }] }), { ctx } = makeCtx();
  const panel = rankProperties(n, ctx);
  assert.equal(text(role(panel, "rank-datatype")[0]), "decimal");
  action(panel, "rank-add")[0].dispatch("click");
  assert.equal(n.config.order_by.length, 2);
  const col = role(panel, "rank-column")[1]; col.value = "EXPERIENCE"; col.dispatch("change");
  const dir = role(panel, "rank-direction")[1]; dir.value = "asc"; dir.dispatch("change");
  const nulls = role(panel, "rank-nulls")[1]; nulls.value = "first"; nulls.dispatch("change");
  assert.deepEqual(n.config.order_by[1], { field: "EXPERIENCE", order: "asc", nulls: "first" });
  action(panel, "rank-up")[1].dispatch("click");
  assert.deepEqual(n.config.order_by.map((k) => k.field), ["EXPERIENCE", "SALARY"]);
  action(panel, "rank-remove")[0].dispatch("click");
  assert.deepEqual(n.config.order_by.map((k) => k.field), ["SALARY"]);
});

test("Rank output: name and datatype are saved", () => {
  const n = node(M.typeInfo("rank").defaults()), { ctx } = makeCtx();
  const panel = rankProperties(n, ctx);
  const name = byAttr(panel, "data-role", "rank-output"); name.value = "POSITION"; name.dispatch("input");
  const typ = byAttr(panel, "data-role", "rank-type"); typ.value = "decimal"; typ.dispatch("change");
  assert.equal(n.config.output, "POSITION"); assert.equal(n.config.type, "decimal");
  assert.match(text(byAttr(panel, "data-role", "rank-output-info")), /POSITION \(decimal\) after the 4 incoming columns/);
});

test("Top N / Bottom N: N and tie handling are only open when a selection is chosen; the meaning is shown", () => {
  const n = node({ ...M.typeInfo("rank").defaults(), order_by: [{ field: "SALARY", order: "desc", nulls: "last" }] }), { ctx } = makeCtx();
  const panel = rankProperties(n, ctx);
  assert.ok(off(byAttr(panel, "data-role", "rank-n")));
  const sel = byAttr(panel, "data-role", "rank-selection"); sel.value = "top"; sel.dispatch("change");
  const nbox = byAttr(panel, "data-role", "rank-n");
  assert.ok(!off(nbox));
  nbox.value = "3"; nbox.dispatch("input");
  assert.equal(n.config.selection, "top");
  assert.match(text(byAttr(panel, "data-role", "rank-semantics")), /Top 3 keeps the highest rows of SALARY/);
  const ties = byAttr(panel, "data-role", "rank-ties"); ties.value = "exact"; ties.dispatch("change");
  assert.match(text(byAttr(panel, "data-role", "rank-semantics")), /Never more than 3 rows/);
  sel.value = "all"; sel.dispatch("change");
  assert.equal(n.config.n, undefined); assert.equal(n.config.ties, undefined);
});

test("problems from the engine and from the quick checks are listed", () => {
  const { ctx } = makeCtx(FIELDS, ["[rk1] ranking column 'Q' does not exist upstream"]);
  const panel = rankProperties(node({ ...M.typeInfo("rank").defaults(), order_by: [] }), ctx);
  const list = text(byAttr(panel, "data-role", "rank-problems"));
  assert.match(list, /Add at least one ranking column/); assert.match(list, /ranking column 'Q' does not exist upstream/);
});

test("the sample test mapping is offered as a template and its Rank nodes are valid for the designer", () => {
  const spec = TEMPLATES.rank_sample.spec;
  assert.equal(spec.mapping_id, "m_m32_rank_transformation_test");
  const ranks = spec.nodes.filter((n) => n.type === "rank");
  assert.equal(ranks.length, 10);
  for (const r of ranks) { const once = M.cleanConfig("rank", r.config); assert.deepEqual(M.cleanConfig("rank", once), once, r.id); assert.deepEqual(once.order_by, r.config.order_by, r.id); }        // saving changes nothing
});
