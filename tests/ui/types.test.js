import { test } from "node:test";
import assert from "node:assert/strict";
import { pgToEngineType, nodeOutputTypes, incomingTypes, upstreamPgSources, sourceKey, matchProblems, portTypes, sameFamily, joinerRightNames } from "../../frontend/js/types.js";

const N = (id, type, config = {}) => ({ id, type, config });
const E = (from, to, toPort = "in") => ({ from, to, toPort });
const M = (nodes, edges) => ({ nodes, edges });

test("pgToEngineType maps PostgreSQL names to engine datatypes", () => {
  assert.equal(pgToEngineType("bigint"), "integer");
  assert.equal(pgToEngineType("NUMERIC"), "decimal");
  assert.equal(pgToEngineType("double precision"), "float");
  assert.equal(pgToEngineType("boolean"), "boolean");
  assert.equal(pgToEngineType("date"), "date");
  assert.equal(pgToEngineType("timestamp with time zone"), "timestamp");
  assert.equal(pgToEngineType("character varying"), "string");
  assert.equal(pgToEngineType(""), null);
  assert.equal(pgToEngineType(undefined), null);
});

test("csv source: declared types, unlisted columns are string", () => {
  const m = M([N("s", "csv_source", { schema: { A: "integer" } })], []);
  assert.deepEqual(nodeOutputTypes(m, "s", { s: ["A", "B"] }), { A: "integer", B: "string" });
  assert.deepEqual(nodeOutputTypes(m, "s", null), { A: "integer" });
});

test("pg table source uses loaded column types; a SQL override is unknown", () => {
  const cfg = { connection: "c1", object: "public.t" };
  const m = M([N("s", "pg_source", cfg)], []);
  const cols = { [sourceKey(cfg)]: { id: "integer", name: "string" } };
  assert.deepEqual(nodeOutputTypes(m, "s", { s: ["id", "name"] }, cols), { id: "integer", name: "string" });
  assert.deepEqual(nodeOutputTypes(m, "s", { s: ["id"] }, {}), {});
  const q = M([N("s", "pg_source", { ...cfg, query: "select 1" })], []);
  assert.deepEqual(nodeOutputTypes(q, "s", { s: ["id"] }, cols), {});
});

test("filter, sorter and union pass types through", () => {
  const m = M([N("s", "csv_source", { schema: { A: "date" } }), N("f", "filter"), N("o", "sorter"), N("u", "union")],
    [E("s", "f"), E("f", "o"), E("o", "u")]);
  for (const id of ["f", "o", "u"]) assert.deepEqual(nodeOutputTypes(m, id, {}), { A: "date" });
});

test("joiner keeps left types and right types, also under the prefix", () => {
  const m = M([N("l", "csv_source", { schema: { K: "integer" } }), N("r", "csv_source", { schema: { K: "string", V: "decimal" } }), N("j", "joiner")],
    [E("l", "j", "left"), E("r", "j", "right")]);
  const t = nodeOutputTypes(m, "j", { j: ["K", "right_K", "V"], l: ["K"], r: ["K", "V"] });
  assert.deepEqual(t, { K: "integer", right_K: "string", V: "decimal" });
});

test("aggregator types", () => {
  const m = M([N("s", "csv_source", { schema: { G: "string", X: "float", Y: "integer" } }),
    N("a", "aggregator", { group_by: ["G"], aggregates: [
      { name: "n", function: "count", field: "X" }, { name: "avgX", function: "avg", field: "X" },
      { name: "avgY", function: "avg", field: "Y" }, { name: "sumY", function: "sum", field: "Y" }, { name: "mx", function: "max", field: "X" }] })],
    [E("s", "a")]);
  assert.deepEqual(nodeOutputTypes(m, "a", {}), { G: "string", n: "integer", avgX: "float", avgY: "decimal", sumY: "integer", mx: "float" });
});

test("expression ports: pass-through keeps incoming, calculated uses declared type, variables excluded", () => {
  const m = M([N("s", "csv_source", { schema: { A: "integer" } }),
    N("e", "expression", { ports: [
      { name: "A", input: true, output: true }, { name: "B", input: true, output: false },
      { name: "C", output: true, expr: "A+1", type: "decimal" }, { name: "D", output: true, expr: "1" },
      { name: "v", variable: true, expr: "1", type: "string" }] })],
    [E("s", "e")]);
  assert.deepEqual(nodeOutputTypes(m, "e", { s: ["A", "B"] }), { A: "integer", C: "decimal" });
  assert.deepEqual(incomingTypes(m, "e", { s: ["A"] }), { A: "integer" });
});

test("legacy outputs layout passes everything through plus typed outputs", () => {
  const m = M([N("s", "csv_source", { schema: { A: "date" } }), N("e", "expression", { outputs: [{ name: "Z", type: "integer", expr: "1" }] })], [E("s", "e")]);
  assert.deepEqual(nodeOutputTypes(m, "e", { s: ["A"] }), { A: "date", Z: "integer" });
});

test("a cycle never loops and no upstream gives no types", () => {
  const m = M([N("a", "filter"), N("b", "filter")], [E("a", "b"), E("b", "a")]);
  assert.deepEqual(nodeOutputTypes(m, "a", {}), {});
  assert.deepEqual(incomingTypes(M([N("e", "expression")], []), "e", {}), {});
});

test("upstreamPgSources finds table sources above a node, not SQL overrides, once each", () => {
  const m = M([N("p1", "pg_source", { connection: "c", object: "x.y" }), N("p2", "pg_source", { query: "select 1" }),
    N("j", "joiner"), N("f", "filter")], [E("p1", "j", "left"), E("p2", "j", "right"), E("j", "f")]);
  assert.deepEqual(upstreamPgSources(m, "f").map((n) => n.id), ["p1"]);
});

test("Hash Key, Surrogate Key and Remove Null Rows pass types through and add their own field", () => {
  const model = M([N("s", "csv_source", { schema: { ID: "integer", AMT: "decimal" } }), N("n", "remove_null_rows", { columns: ["ID"] }),
    N("h", "hash_key", { output: "K", type: "string" }), N("hi", "hash_key", { output: "KI", type: "integer" }), N("k", "surrogate_key", { output: "SK" }),
    N("ks", "surrogate_key", { output: "SKS", type: "string" })],
  [E("s", "n"), { from: "n", to: "h", toPort: "in" }, E("h", "hi"), E("hi", "k"), E("k", "ks")]);
  const fields = { s: ["ID", "AMT", "NAME"], n: ["ID", "AMT", "NAME"], h: ["ID", "AMT", "NAME", "K"], hi: ["ID", "AMT", "NAME", "K", "KI"], k: ["ID", "AMT", "NAME", "K", "KI", "SK"], ks: [] };
  assert.deepEqual(nodeOutputTypes(model, "n", fields, {}), { ID: "integer", AMT: "decimal", NAME: "string" });
  assert.equal(nodeOutputTypes(model, "h", fields, {}).K, "string");
  assert.equal(nodeOutputTypes(model, "hi", fields, {}).KI, "integer");
  assert.equal(nodeOutputTypes(model, "k", fields, {}).SK, "integer");
  assert.equal(nodeOutputTypes(model, "ks", fields, {}).SKS, "string");
  assert.equal(nodeOutputTypes(model, "ks", fields, {}).AMT, "decimal", "types from the source survive the whole chain");
});

test("Pivot and Unpivot propagate datatypes", () => {
  const model = M([N("s", "csv_source", { schema: { REGION: "string", Q: "string", AMT: "decimal", N: "integer" } }),
    N("p", "pivot", { group_by: ["REGION"], pivot_key: "Q", value: "AMT", function: "sum" }),
    N("c", "pivot", { group_by: ["REGION"], pivot_key: "Q", value: "AMT", function: "count" }),
    N("u", "unpivot", { columns: ["AMT", "N"], name_column: "K", value_column: "V", value_type: "float" }),
    N("u2", "unpivot", { columns: ["AMT"], name_column: "K", value_column: "V" })],
  [E("s", "p"), E("s", "c"), E("s", "u"), E("s", "u2")]);
  const fields = { s: ["REGION", "Q", "AMT", "N"], p: ["REGION", "Q1", "Q2"], c: ["REGION", "Q1"], u: ["REGION", "Q", "K", "V"], u2: ["REGION", "Q", "N", "K", "V"] };
  assert.deepEqual(nodeOutputTypes(model, "p", fields, {}), { REGION: "string", Q1: "decimal", Q2: "decimal" });
  assert.equal(nodeOutputTypes(model, "c", fields, {}).Q1, "integer");
  const u = nodeOutputTypes(model, "u", fields, {});
  assert.equal(u.K, "string"); assert.equal(u.V, "float"); assert.equal(u.Q, "string");
  assert.equal(nodeOutputTypes(model, "u2", fields, {}).V, "decimal");
});


test("Deduplicate and Row Existence pass the types of the fields that leave them", () => {
  const model = M([N("s", "csv_source", { schema: { ID: "integer", AMT: "decimal" } }), N("r", "csv_source", { schema: { CID: "string", LIM: "integer" } }),
    N("d", "deduplicate", { columns: ["ID"] }), N("d2", "deduplicate", { columns: ["ID"], output_columns: ["NAME", "ID"] }),
    N("x", "row_existence", { conditions: [{ primary: "ID", reference: "CID", operator: "=" }] })],
  [E("s", "d"), E("s", "d2"), E("d", "x", "primary"), E("r", "x", "reference")]);
  const fields = { s: ["ID", "AMT", "NAME"], r: ["CID", "LIM"], d: ["ID", "AMT", "NAME"], d2: ["NAME", "ID"], x: ["ID", "AMT", "NAME"] };
  assert.deepEqual(nodeOutputTypes(model, "d", fields, {}), { ID: "integer", AMT: "decimal", NAME: "string" });
  assert.deepEqual(nodeOutputTypes(model, "d2", fields, {}), { NAME: "string", ID: "integer" });
  assert.deepEqual(nodeOutputTypes(model, "x", fields, {}), { ID: "integer", AMT: "decimal", NAME: "string" }, "reference fields never leave Row Existence");
  assert.deepEqual(portTypes(model, "x", "reference", fields, {}), { CID: "string", LIM: "integer" });
  assert.deepEqual(portTypes(model, "x", "nothing", fields, {}), {});
});

test("matchProblems flags match conditions between datatypes that can never match, and nothing else", () => {
  const model = (conds) => M([N("s", "csv_source", { schema: { ID: "integer", AMT: "decimal", D: "date", T: "timestamp" } }), N("r", "csv_source", { schema: { CID: "string", RAMT: "float", RD: "date", RT: "date", FLAG: "boolean" } }),
    N("x", "row_existence", { conditions: conds })], [E("s", "x", "primary"), E("r", "x", "reference")]);
  const fields = { s: ["ID", "AMT", "D", "T", "NAME"], r: ["CID", "RAMT", "RD", "RT", "FLAG"], x: [] };
  const problems = (conds) => matchProblems(model(conds), "x", fields, {});
  assert.deepEqual(problems([{ primary: "ID", reference: "RAMT" }, { primary: "D", reference: "RD" }]), [], "integer with float, date with date: compatible");
  const bad = problems([{ primary: "ID", reference: "CID" }]);
  assert.equal(bad.length, 1);
  assert.match(bad[0], /ID is a number \(integer\) but CID is text \(string\): they can never match/);
  assert.equal(problems([{ primary: "T", reference: "RT" }]).length, 1, "a timestamp does not match a date");
  assert.equal(problems([{ primary: "AMT", reference: "FLAG" }]).length, 1);
  assert.deepEqual(problems([{ primary: "", reference: "CID" }, { primary: "ID", reference: "" }]), [], "incomplete rows are ignored");
  assert.deepEqual(problems([{ primary: "NAME", reference: "CID" }]), [], "NAME is read as text (unlisted CSV column), CID is text");
  const unknown = M([N("s", "pg_source", { connection: "c", object: "a.b" }), N("r", "csv_source", { schema: { CID: "string" } }), N("x", "row_existence", { conditions: [{ primary: "ID", reference: "CID" }] })], [E("s", "x", "primary"), E("r", "x", "reference")]);
  assert.deepEqual(matchProblems(unknown, "x", { s: ["ID"], r: ["CID"] }, {}), [], "an unknown type is never judged");
  assert.deepEqual(matchProblems(model([]), "s", fields, {}), [], "other node types have no match problems");
});

test("Flatten / Explode keeps the kept fields' types, gives each column its chosen datatype and the index field is integer", () => {
  const model = M([N("s", "csv_source", { schema: { ID: "integer", AMT: "decimal" } }),
    N("f", "flatten", { source: "DOC", keep_fields: ["ID", "AMT"], delimiter: "_", columns: [{ path: "a.b", type: "integer" }, { path: "c" }, { path: "d", name: "dd", type: "date" }, { path: "e", type: "string", include: false }], explode: [{ path: "items", index_field: "POS" }] }),
    N("g", "flatten", { source: "DOC", columns: [{ path: "x", type: "boolean" }] })], [E("s", "f"), E("f", "g")]);
  const fields = { s: ["ID", "AMT", "DOC"], f: ["ID", "AMT", "a_b", "c", "dd", "POS"], g: [] };
  assert.deepEqual(nodeOutputTypes(model, "f", fields, {}), { ID: "integer", AMT: "decimal", a_b: "integer", dd: "date", POS: "integer" }, "auto has no known type; excluded columns are not listed");
  assert.deepEqual(nodeOutputTypes(model, "g", fields, {}), { ID: "integer", AMT: "decimal", a_b: "integer", dd: "date", POS: "integer", x: "boolean" }, "without keep_fields every incoming field passes through (here: what the first node produced)");
});

test("M15: number types are one family, other types stand alone, an unknown type is never a mismatch", () => {
  assert.ok(sameFamily("integer", "decimal")); assert.ok(sameFamily("float", "integer")); assert.ok(sameFamily("string", "string"));
  assert.ok(!sameFamily("string", "integer")); assert.ok(!sameFamily("date", "timestamp")); assert.ok(!sameFamily("boolean", "string"));
  assert.ok(sameFamily(undefined, "string")); assert.ok(sameFamily("date", null));
});

test("M15: right fields whose name is already used get the prefix, ignoring upper/lower case", () => {
  assert.deepEqual(joinerRightNames(["CustomerID", "v"], ["customerid", "w", "V"], "r_"), [["customerid", "r_customerid"], ["w", "w"], ["V", "r_V"]]);
  assert.deepEqual(joinerRightNames(["a"], ["b"], ""), [["b", "b"]]);
});

test("M15: a joiner with chosen output columns passes on only those, under their output names", () => {
  const m = M([N("l", "csv_source", { schema: { K: "integer", V: "date" } }), N("r", "csv_source", { schema: { K: "string", W: "decimal" } }),
    N("j", "joiner", { output_columns: [{ side: "left", name: "K", output: "ID" }, { side: "left", name: "V", include: false }, { side: "right", name: "W" }, { side: "right", name: "K", output: "R_K" }] })],
    [E("l", "j", "left"), E("r", "j", "right")]);
  assert.deepEqual(nodeOutputTypes(m, "j", {}), { ID: "integer", W: "decimal", R_K: "string" });
  const plain = M([...m.nodes.slice(0, 2), N("j", "joiner", {})], m.edges);
  assert.deepEqual(nodeOutputTypes(plain, "j", {}), { K: "integer", V: "date", right_K: "string", W: "decimal" });
  assert.deepEqual(incomingTypes(m, "j", {}, {}, "right"), { K: "string", W: "decimal" });
  assert.deepEqual(incomingTypes(m, "j", {}, {}, "left"), { K: "integer", V: "date" });
});
