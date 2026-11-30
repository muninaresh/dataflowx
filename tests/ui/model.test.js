import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import * as M from "../../frontend/js/model.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sample = (name) => JSON.parse(readFileSync(path.join(here, "..", "..", "samples", name), "utf8"));

test("sample specs survive a round trip unchanged", () => {
  for (const f of ["customer_load.json", "pg_customer_load.json", "orders_report.json", "orders_pivot.json", "customer_validation.json"]) {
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
  assert.ok(M.summary({ type: "filter", config: { condition: "x".repeat(100) } }).length <= 26);
  assert.ok(M.summary({ type: "csv_target", config: { path: "out/a_very_long_file_name.csv", strategy: "truncate_load" } }).length <= 34);
  assert.equal(M.summary({ type: "expression", config: { outputs: [{ name: "a" }, { name: "b" }] } }), "2 output fields");
});

test("links remember which input port they arrive at, and the spec carries it", () => {
  const m = M.fromSpec(sample("orders_report.json"));
  assert.deepEqual(m.edges.filter((e) => e.to === "join_customers").map((e) => [e.from, e.toPort]).sort(), [["flt_paid", "left"], ["src_customers", "right"]]);
  const spec = M.toSpec(m);
  assert.ok(spec.edges.some((e) => e.from === "src_customers.out" && e.to === "join_customers.right"));
  assert.deepEqual(M.upstreamsOf(m, "join_customers").map((u) => u.port).sort(), ["left", "right"]);
  assert.equal(M.renameNode(m, "join_customers", "j").ok, true);
  assert.ok(m.edges.some((e) => e.to === "j" && e.toPort === "right"));
});

test("a joiner takes one link per port; a union takes many", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const a = M.addNode(m, "csv_source"), b = M.addNode(m, "csv_source"), c = M.addNode(m, "csv_source");
  const j = M.addNode(m, "joiner"), u = M.addNode(m, "union");
  assert.equal(M.connect(m, a.id, j.id, "left").ok, true);
  assert.match(M.connect(m, b.id, j.id, "left").reason, /already has an input on left/);
  assert.equal(M.connect(m, b.id, j.id, "right").ok, true);
  assert.match(M.connect(m, c.id, j.id, "middle").reason, /no input called middle/);
  assert.match(M.connect(m, a.id, j.id, "left").reason, /already connected/);
  assert.equal(M.connect(m, c.id, j.id).reason.includes("already has an input"), true);   // default port is the first: left, which is taken
  for (const n of [a, b, c]) assert.equal(M.connect(m, n.id, u.id).ok, true);
  assert.match(M.connect(m, a.id, u.id).reason, /already connected/);
  assert.equal(m.edges.filter((e) => e.to === u.id).length, 3);
  assert.match(M.connect(m, u.id, a.id).reason, /no input/);                               // sources take no input
});

test("a link from a joiner's output back into one of its own inputs is a cycle", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const a = M.addNode(m, "csv_source"), j = M.addNode(m, "joiner"), f = M.addNode(m, "filter");
  M.connect(m, a.id, j.id, "left"); M.connect(m, j.id, f.id);
  assert.match(M.connect(m, f.id, j.id, "right").reason, /cycle/);
});

test("removing a link removes only the one at that port", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const a = M.addNode(m, "csv_source"), j = M.addNode(m, "joiner");
  M.connect(m, a.id, j.id, "left");
  const b = M.addNode(m, "csv_source"); M.connect(m, b.id, j.id, "right");
  M.removeEdge(m, a.id, j.id, "left");
  assert.deepEqual(m.edges.map((e) => [e.from, e.toPort]), [[b.id, "right"]]);
});

test("cleanConfig drops what the engine would reject for the new nodes", () => {
  assert.deepEqual(M.cleanConfig("joiner", { join_type: "left", conditions: [{ left: "a", right: "b" }, { left: "", right: "" }], right_prefix: "" }),
    { join_type: "left", conditions: [{ left: "a", right: "b" }] });
  assert.deepEqual(M.cleanConfig("aggregator", { group_by: ["x", ""], aggregates: [{ name: "n", function: "count_all", field: "leftover" }, { name: "", function: "sum", field: "" }, { name: "t", function: "sum", field: "v" }] }),
    { group_by: ["x"], aggregates: [{ name: "n", function: "count_all" }, { name: "t", function: "sum", field: "v" }] });
  assert.deepEqual(M.cleanConfig("sorter", { keys: [{ field: "a", order: "desc", nulls: "first" }, { field: "", order: "asc", nulls: "last" }] }),
    { keys: [{ field: "a", order: "desc", nulls: "first" }] });
  assert.deepEqual(M.cleanConfig("union", {}), {});
});

test("summaries for the new nodes", () => {
  assert.equal(M.summary({ type: "joiner", config: {} }), "add join conditions");
  assert.match(M.summary({ type: "joiner", config: { join_type: "left", conditions: [{ left: "ID", right: "CUST" }] } }), /^left on ID=CUST/);
  assert.equal(M.summary({ type: "aggregator", config: { group_by: ["a"], aggregates: [{ name: "x" }, { name: "y" }] } }), "group by 1 · 2 values");
  assert.equal(M.summary({ type: "sorter", config: { keys: [{ field: "TOTAL" }] } }), "by TOTAL");
  assert.equal(M.summary({ type: "union", config: {} }), "stacks its inputs");
  assert.ok(M.summary({ type: "joiner", config: { conditions: [{ left: "VERY_LONG_LEFT_FIELD", right: "VERY_LONG_RIGHT_FIELD" }] } }).length <= 34);
});

test("every node type has input ports that match the engine", () => {
  assert.deepEqual(M.inPortsOf("joiner").map((p) => p.name), ["left", "right"]);
  assert.deepEqual(M.inPortsOf("csv_source"), []);
  assert.equal(M.inPortsOf("union")[0].max > 2, true);
  for (const t of ["filter", "expression", "aggregator", "sorter", "csv_target", "pg_target"]) assert.deepEqual(M.inPortsOf(t).map((p) => p.name), ["in"]);
});

test("a new Expression node uses ports, and an empty port list is kept so the engine can explain what is missing", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const e = M.addNode(m, "expression");
  assert.deepEqual(e.config, { ports: [] });
  assert.deepEqual(M.toSpec(m).nodes[0].config, { ports: [] });
  assert.equal(M.summary(e), "add ports");
});

test("cleanConfig keeps the port rules: a variable is never input or output, an input has no expression", () => {
  const c = M.cleanConfig("expression", { ports: [
    { name: "a", input: true, output: true, expr: "left over", type: "string" },        // pass-through: expression and type are dropped
    { name: "b", input: true, output: false },
    { name: "v", variable: true, input: true, output: true, expr: "a + 1", type: "" },  // variable wins over stale flags
    { name: "o", output: true, input: false, expr: "v * 2", type: "integer" },
    { name: "", output: true, expr: "nameless" }] });
  assert.deepEqual(c.ports, [
    { name: "a", input: true, output: true }, { name: "b", input: true },
    { name: "v", variable: true, expr: "a + 1" }, { name: "o", output: true, expr: "v * 2", type: "integer" }]);
});

test("summary counts outputs and variables", () => {
  assert.equal(M.summary({ type: "expression", config: { ports: [{ name: "a", input: true, output: true }, { name: "v", variable: true }, { name: "o", output: true }] } }), "2 OUT · 1 VAR");
  assert.equal(M.summary({ type: "expression", config: { ports: [{ name: "a", input: true }] } }), "add ports");
  assert.equal(M.summary({ type: "expression", config: { outputs: [{ name: "x" }] } }), "1 output field");     // older style still reads well
});

test("converting an older expression node makes every incoming field a pass-through and keeps the calculated fields", () => {
  const r = M.legacyToPorts({ outputs: [{ name: "NAME_UP", expr: "UPPER(NAME)", type: "string" }, { name: "TIER", expr: "IIF(B > 1, 'a', 'b')", type: "" }, { name: "", expr: "ignored" }] }, ["ID", "NAME", "B"]);
  assert.equal(r.ok, true);
  assert.deepEqual(r.ports, [
    { name: "ID", input: true, output: true }, { name: "NAME", input: true, output: true }, { name: "B", input: true, output: true },
    { name: "NAME_UP", output: true, expr: "UPPER(NAME)", type: "string" }, { name: "TIER", output: true, expr: "IIF(B > 1, 'a', 'b')" }]);
});

test("converting is refused, with a reason, when fields are unknown or an output replaces an incoming field", () => {
  assert.match(M.legacyToPorts({ outputs: [] }, []).reason, /not known yet/);
  const clash = M.legacyToPorts({ outputs: [{ name: "NAME", expr: "UPPER(NAME)" }] }, ["ID", "NAME"]);
  assert.equal(clash.ok, false);
  assert.match(clash.reason, /replace an incoming field of the same name: NAME/);
});

// ---------------------------------------------------------------- Hash Key, Surrogate Key, Remove Null Rows
test("new node types: defaults, input and output ports", () => {
  assert.deepEqual(M.inPortsOf("hash_key").map((p) => p.name), ["in"]);
  assert.deepEqual(M.outPortsOf("remove_null_rows"), ["out", "rejected"]);
  assert.deepEqual(M.outPortsOf("hash_key"), ["out"]);
  assert.deepEqual(M.outPortsOf("csv_target"), []);
  assert.deepEqual(M.outPortsOf("csv_source"), ["out"]);
  const m = { base: {}, nodes: [], edges: [] };
  assert.deepEqual(M.addNode(m, "hash_key").config, { output: "HASH_KEY", type: "string", scope: "columns", columns: [], algorithm: "sha256", null_handling: "marker" });
  assert.deepEqual(M.addNode(m, "surrogate_key").config, { output: "SURROGATE_KEY", type: "integer", start: 1, step: 1 });
  assert.deepEqual(M.addNode(m, "remove_null_rows").config, { columns: [], remove_when: "any", rejected_rows: "discard" });
  assert.deepEqual(m.nodes.map((n) => n.id), ["hash_1", "sk_1", "rmnull_1"]);
});

test("cleanConfig keeps each key node to the settings the engine accepts", () => {
  assert.deepEqual(M.cleanConfig("hash_key", { output: "K", type: "string", scope: "columns", columns: ["a", "", "b"], exclude: ["x"], salt: "", length: "", algorithm: "sha256", trim: false }),
    { output: "K", type: "string", scope: "columns", columns: ["a", "b"], algorithm: "sha256", trim: false });
  assert.deepEqual(M.cleanConfig("hash_key", { output: "K", scope: "row", columns: ["a"], exclude: ["x", ""], type: "integer", length: 16 }), { output: "K", scope: "row", exclude: ["x"], type: "integer" });
  assert.deepEqual(M.cleanConfig("hash_key", { output: "K", type: "string", scope: "columns", columns: ["a"], length: "32" }).length, 32);
  assert.deepEqual(M.cleanConfig("surrogate_key", { output: "S", type: "integer", start: "10", step: "-2", prefix: "X", width: 5 }), { output: "S", type: "integer", start: 10, step: -2 });
  assert.deepEqual(M.cleanConfig("surrogate_key", { output: "S", type: "string", start: 1, step: 1, prefix: "C-", width: "4" }), { output: "S", type: "string", start: 1, step: 1, prefix: "C-", width: 4 });
  assert.deepEqual(M.cleanConfig("remove_null_rows", { columns: ["a", ""], remove_when: "all", rejected_rows: "route", blank_as_null: false }), { columns: ["a"], remove_when: "all", rejected_rows: "route", blank_as_null: false });
});

test("node summaries say what the key and null-row nodes do", () => {
  const sum = (type, config) => M.summary({ type, config });
  assert.equal(sum("hash_key", { output: "K", scope: "row" }), "K ← entire row");
  assert.equal(sum("hash_key", { output: "K", scope: "columns", columns: ["a", "b"] }), "K ← 2 fields");
  assert.equal(sum("hash_key", { output: "K", scope: "columns", columns: ["a"] }), "K ← 1 field");
  assert.equal(sum("hash_key", { output: "K", scope: "columns", columns: [] }), "choose fields to hash");
  assert.equal(sum("hash_key", { output: "" }), "name the hash field");
  assert.equal(sum("surrogate_key", { output: "SK", start: 100 }), "SK from 100");
  assert.equal(sum("remove_null_rows", { columns: [] }), "choose fields to check");
  assert.equal(sum("remove_null_rows", { columns: ["a", "b"], remove_when: "all" }), "all of 2 null");
  assert.equal(sum("remove_null_rows", { columns: ["a"], rejected_rows: "route" }), "any of 1 null · routed");
});

test("links remember which output they leave from, and only non-default outputs are stored on the edge", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const s = M.addNode(m, "csv_source"), n = M.addNode(m, "remove_null_rows"), a = M.addNode(m, "csv_target"), b = M.addNode(m, "csv_target");
  assert.ok(M.connect(m, s.id, n.id).ok);
  assert.ok(M.connect(m, n.id, a.id).ok);
  assert.ok(M.connect(m, n.id, b.id, undefined, "rejected").ok);
  assert.deepEqual(m.edges, [{ from: s.id, to: n.id, toPort: "in" }, { from: n.id, to: a.id, toPort: "in" }, { from: n.id, to: b.id, toPort: "in", fromPort: "rejected" }]);
  assert.deepEqual(M.toSpec(m).edges, [{ from: "src_1.out", to: "rmnull_1.in" }, { from: "rmnull_1.out", to: "tgt_1.in" }, { from: "rmnull_1.rejected", to: "tgt_2.in" }]);
  const back = M.fromSpec(M.toSpec(m));
  assert.deepEqual(back.edges, m.edges);                                         // a round trip keeps both outputs
  assert.equal(M.connect(m, n.id, b.id, undefined, "rejected").ok, false);         // the same link twice
  assert.match(M.connect(m, s.id, a.id, undefined, "rejected").reason, /no output called rejected/);
  assert.match(M.connect(m, a.id, n.id).reason, /has no output/);
  M.removeEdge(m, n.id, b.id, "in", "out");                                       // wrong output: nothing removed
  assert.equal(m.edges.length, 3);
  M.removeEdge(m, n.id, b.id, "in", "rejected");
  assert.equal(m.edges.length, 2);
  assert.equal(M.fromPortOf(m.edges[1]), "out");
});

test("the same node can feed one target from both outputs of Remove Null Rows only once per output", () => {
  const m = { base: {}, nodes: [], edges: [] };
  const s = M.addNode(m, "csv_source"), n = M.addNode(m, "remove_null_rows"), u = M.addNode(m, "union");
  M.connect(m, s.id, n.id);
  assert.ok(M.connect(m, n.id, u.id).ok);
  assert.ok(M.connect(m, n.id, u.id, undefined, "rejected").ok);                   // out and rejected are different links
  assert.equal(m.edges.filter((e) => e.to === u.id).length, 2);
  assert.equal(M.upstreamsOf(m, u.id).length, 2);
});

test("existing sample specs still round trip with no output port stored on any edge", () => {
  for (const f of ["customer_load.json", "pg_customer_load.json", "orders_report.json", "orders_pivot.json"]) {
    const m = M.fromSpec(sample(f));
    assert.ok(m.edges.every((e) => e.fromPort === undefined), f);
  }
});

test("the keys sample survives a round trip with its rejected link", () => {
  const spec = sample("customer_keys.json");
  assert.deepEqual(M.toSpec(M.fromSpec(spec)), spec);
});

test("Pivot and Unpivot: defaults, cleaned config and summaries", () => {
  const sum = (type, config) => M.summary({ type, config });
  assert.deepEqual(M.outPortsOf("pivot"), ["out"]);
  assert.deepEqual(M.outPortsOf("unpivot"), ["out"]);
  assert.equal(M.addNode({ nodes: [], edges: [] }, "pivot").config.function, "sum");
  assert.equal(M.addNode({ nodes: [], edges: [] }, "unpivot").config.name_column, "ATTRIBUTE");
  const pv = M.cleanConfig("pivot", { group_by: ["A", ""], pivot_key: "Q", value: "V", function: "count_all", unexpected: "reject", other_column: "X",
    pivot_values: [{ value: "Q1", column: "" }, { value: "" }, { value: null, column: "NOKEY" }, { value: "Q2", column: " Two " }] });
  assert.deepEqual(pv.group_by, ["A"]);
  assert.equal(pv.value, undefined, "count rows needs no value field");
  assert.equal(pv.other_column, undefined, "the extra column only applies to unexpected = other");
  assert.deepEqual(pv.pivot_values, [{ value: "Q1" }, { value: null, column: "NOKEY" }, { value: "Q2", column: "Two" }]);
  const up = M.cleanConfig("unpivot", { columns: ["a", "b", ""], value_type: "auto", convert_errors: "null", include_nulls: false, labels: { a: "Alpha", b: "", z: "gone" }, id_columns: [] });
  assert.deepEqual(up, { columns: ["a", "b"], value_type: "auto", labels: { a: "Alpha" } });
  assert.equal(sum("pivot", { pivot_key: "" }), "choose the pivot key");
  assert.equal(sum("pivot", { pivot_key: "Q", pivot_values: [] }), "add pivot values");
  assert.equal(sum("pivot", { pivot_key: "Q", function: "sum", pivot_values: [{ value: "Q1" }, { value: "Q2" }] }), "sum · 2 columns by Q");
  assert.equal(sum("unpivot", { columns: [] }), "choose columns to unpivot");
  assert.equal(sum("unpivot", { columns: ["a", "b"], name_column: "K", value_column: "V" }), "2 columns → K, V");
});
