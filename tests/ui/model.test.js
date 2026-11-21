import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import * as M from "../../frontend/js/model.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sample = (name) => JSON.parse(readFileSync(path.join(here, "..", "..", "samples", name), "utf8"));

test("sample specs survive a round trip unchanged", () => {
  for (const f of ["customer_load.json", "pg_customer_load.json"]) {
    const spec = sample(f);
    assert.deepEqual(M.toSpec(M.fromSpec(spec)), spec, f);
  }
});

test("layout never changes logic", () => {
  const spec = sample("customer_load.json");
  const m = M.fromSpec(spec);
  m.nodes.forEach((n) => { n.x += 400; n.y -= 30; });
  const out = M.toSpec(m);
  const { layout: l1, ...rest1 } = out, { layout: l2, ...rest2 } = spec;
  assert.deepEqual(rest1, rest2);
  assert.notDeepEqual(l1, l2);
});

test("unknown node types are kept, not lost", () => {
  const spec = { spec_version: "1.0", nodes: [{ id: "x1", type: "future_thing", config: { a: 1 } }], edges: [], layout: { x1: { x: 5, y: 6 } } };
  assert.deepEqual(M.toSpec(M.fromSpec(spec)), spec);
});

test("connect enforces the engine's graph rules", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const s = M.addNode(m, "csv_source"), f = M.addNode(m, "filter"), e = M.addNode(m, "expression"), t = M.addNode(m, "csv_target"), s2 = M.addNode(m, "pg_source");
  assert.equal(M.connect(m, s.id, f.id).ok, true);
  assert.match(M.connect(m, s.id, f.id).reason, /already connected/);
  assert.match(M.connect(m, s2.id, f.id).reason, /already has an input/);
  assert.match(M.connect(m, f.id, f.id).reason, /itself/);
  assert.match(M.connect(m, t.id, e.id).reason, /no output/);
  assert.match(M.connect(m, f.id, s2.id).reason, /no input/);
  assert.equal(M.connect(m, f.id, e.id).ok, true);
  assert.match(M.connect(m, e.id, f.id).reason, /cycle|already has an input/);
  assert.equal(M.connect(m, e.id, t.id).ok, true);
  assert.match(M.connect(m, "nope", t.id).reason, /unknown/);
});

test("cycles are refused even when inputs are free", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const a = M.addNode(m, "filter"), b = M.addNode(m, "filter"), c = M.addNode(m, "filter");
  assert.equal(M.connect(m, a.id, b.id).ok, true);
  assert.equal(M.connect(m, b.id, c.id).ok, true);
  assert.match(M.connect(m, c.id, a.id).reason, /cycle/);
});

test("rename updates links and refuses bad or duplicate ids", () => {
  const m = M.fromSpec(sample("customer_load.json"));
  assert.equal(M.renameNode(m, "flt_active", "only_active").ok, true);
  assert.ok(m.edges.some((e) => e.from === "src_customers" && e.to === "only_active"));
  assert.ok(m.edges.some((e) => e.from === "only_active" && e.to === "exp_derive"));
  assert.equal(M.renameNode(m, "only_active", "9bad").ok, false);
  assert.equal(M.renameNode(m, "only_active", "src_customers").ok, false);
  assert.equal(M.renameNode(m, "only_active", "has space").ok, false);
});

test("removing a node removes its links", () => {
  const m = M.fromSpec(sample("customer_load.json"));
  M.removeNode(m, "flt_active");
  assert.equal(m.nodes.length, 3);
  assert.equal(m.edges.length, 1);
  M.removeEdge(m, "exp_derive", "tgt_customers");
  assert.equal(m.edges.length, 0);
});

test("cleanConfig removes empty values the engine would reject", () => {
  const c = M.cleanConfig("expression", { outputs: [{ name: "A", expr: "1", type: "" }, { name: "", expr: "", type: "" }] });
  assert.deepEqual(c, { outputs: [{ name: "A", expr: "1" }] });
  assert.deepEqual(M.cleanConfig("csv_target", { path: "o.csv", strategy: "append", confirm_truncate: true, fields: [] }), { path: "o.csv", strategy: "append" });
  assert.deepEqual(M.cleanConfig("csv_target", { path: "o.csv", strategy: "truncate_load", confirm_truncate: true }), { path: "o.csv", strategy: "truncate_load", confirm_truncate: true });
  assert.deepEqual(M.cleanConfig("pg_target", { connection: "c", object: "s.t", strategy: "upsert", keys: ["id"], fields: [{ target: "id", source: "id" }, { target: "", source: "" }] }),
    { connection: "c", object: "s.t", strategy: "upsert", keys: ["id"], fields: [{ target: "id", source: "id" }] });
});

test("parameters and settings are cleaned on save", () => {
  const m = M.fromSpec({ spec_version: "1.0", parameters: [{ name: "p", type: "string", default: "A" }, { name: "", type: "string" }], settings: { error_policy: "reject", max_errors: "", rejects_path: "" }, nodes: [], edges: [] });
  const s = M.toSpec(m);
  assert.deepEqual(s.parameters, [{ name: "p", type: "string", default: "A" }]);
  assert.deepEqual(s.settings, { error_policy: "reject" });
});

test("ids are unique and meaningful", () => {
  const m = { base: {}, nodes: [], edges: [] };
  assert.equal(M.addNode(m, "filter").id, "flt_1");
  assert.equal(M.addNode(m, "filter").id, "flt_2");
  assert.equal(M.addNode(m, "pg_target").id, "tgt_1");
  assert.throws(() => M.addNode(m, "nope"));
});

test("auto layout flows left to right and keeps saved positions", () => {
  const m = M.fromSpec({ spec_version: "1.0", nodes: [
    { id: "a", type: "csv_source", config: {} }, { id: "b", type: "filter", config: {} }, { id: "c", type: "csv_target", config: {} }],
    edges: [{ from: "a.out", to: "b.in" }, { from: "b.out", to: "c.in" }], layout: { c: { x: 999, y: 1 } } });
  assert.ok(M.getNode(m, "a").x < M.getNode(m, "b").x);
  assert.equal(M.getNode(m, "c").x, 999);
  M.autoLayout(m, true);
  assert.ok(M.getNode(m, "b").x < M.getNode(m, "c").x);
});

test("engine messages are grouped by node", () => {
  const g = M.errorsByNode(["[flt_1] condition uses unknown field 'X'", "[flt_1] second", "the mapping needs at least one target"]);
  assert.deepEqual(g.flt_1, ["condition uses unknown field 'X'", "second"]);
  assert.deepEqual(g._general, ["the mapping needs at least one target"]);
});

test("summary text is short and helpful", () => {
  assert.equal(M.summary({ type: "filter", config: {} }), "add a condition");
  assert.ok(M.summary({ type: "filter", config: { condition: "x".repeat(100) } }).length <= 34);
  assert.equal(M.summary({ type: "expression", config: { outputs: [{ name: "a" }, { name: "b" }] } }), "2 output fields");
});
