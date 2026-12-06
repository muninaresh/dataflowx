// M30: the Lookup properties' pure rules (lookup_logic.js) and how the model cleans / defaults a Lookup (model.js). No DOM.
import test from "node:test";
import assert from "node:assert/strict";
import * as L from "../../frontend/js/lookup_logic.js";
import { cleanConfig, typeInfo } from "../../frontend/js/model.js";

const IN = ["ORDER_ID", "CUSTOMER_ID", "AMOUNT"];

test("operators: the ten the engine runs; != is stored as <>; words ignore case; IS NULL needs no lookup field", () => {
  assert.deepEqual(L.CONDITION_OPERATORS.map((o) => o[0]), ["=", "<>", ">", ">=", "<", "<=", "IN", "NOT IN", "IS NULL", "IS NOT NULL"]);
  assert.equal(L.CONDITION_OPERATORS.find((o) => o[0] === "<>")[1], "!=");
  assert.equal(L.operatorOf("!="), "<>"); assert.equal(L.operatorOf(" is   not null"), "IS NOT NULL"); assert.equal(L.operatorOf(undefined), "=");
  assert.ok(L.isUnary("IS NULL") && L.isUnary("IS NOT NULL") && !L.isUnary("IN"));
});

test("match behaviour lists are the engine's", () => {
  assert.deepEqual(L.MULTIPLE_MATCH.map((o) => o[0]), ["first", "last", "any", "all", "error"]);
  assert.deepEqual(L.NO_MATCH.map((o) => o[0]), ["null", "ignore", "reject", "error"]);
  assert.match(L.matchHint(L.MULTIPLE_MATCH, "all"), /number of rows can grow/);
  assert.deepEqual(L.behaviourProblems({ multiple_match: "first", no_match: "null" }), []);
  assert.match(L.behaviourProblems({ multiple_match: "some" })[0], /“some” is not a known choice/);
});

test("output fields: incoming first, then included return fields under their output names; excluded and blank rows never appear", () => {
  const c = { return_fields: [{ field: "NAME", output: "CUST_NAME" }, { field: "TIER", include: false }, { field: "" }, { field: "REGION" }, { field: "X", output: "REGION" }] };
  assert.deepEqual(L.outputFields(c, IN).map((f) => f.name), [...IN, "CUST_NAME", "REGION"]);
  assert.deepEqual(L.outputFields(c, IN).map((f) => f.kind), ["in", "in", "in", "lookup", "lookup"]);
  assert.deepEqual(L.counts(c, IN, ["A", "B", "C", "D"]), { incoming: 3, lookup: 4, selected: 3, total: 4, output: 5 });
  assert.equal(L.counts(c, IN, null).lookup, null);
});

test("return field problems: duplicates (any case), clashes with incoming fields, bad names, missing columns", () => {
  const c = { return_fields: [{ field: "A", output: "dup" }, { field: "B", output: "DUP" }, { field: "C", output: "amount" }, { field: "D", output: "1bad" }, { field: "GONE" }, { field: "E", output: "dup", include: false }] };
  const p = L.returnProblems(c, IN, ["A", "B", "C", "D", "E"]);
  assert.match(p[0][0], /Duplicate output name/); assert.match(p[1][0], /Duplicate output name/);
  assert.match(p[2][0], /already an incoming field/); assert.match(p[3][0], /letters, digits and underscore/); assert.match(p[4][0], /no column “GONE”/);
  assert.equal(p[5], undefined, "an excluded field takes no name");
  assert.equal(L.problemCount(p), 5);
});

test("Add All Lookup Columns: no duplicates, existing rows (also excluded ones) untouched, clashes get lkp_, odd names are made legal", () => {
  const c = { return_fields: [{ field: "NAME", output: "CUST_NAME" }, { field: "TIER", include: false }] };
  const n = L.addAllColumns(c, ["ID", "NAME", "TIER", "AMOUNT", "Full Name", "2nd"], IN);
  assert.equal(n, 4);
  assert.deepEqual(c.return_fields.slice(0, 2), [{ field: "NAME", output: "CUST_NAME" }, { field: "TIER", include: false }]);
  assert.deepEqual(c.return_fields.slice(2).map((r) => [r.field, r.output]), [["ID", ""], ["AMOUNT", "lkp_AMOUNT"], ["Full Name", "Full_Name"], ["2nd", "_2nd"]]);
  assert.equal(L.addAllColumns(c, ["ID", "NAME", "TIER", "AMOUNT", "Full Name", "2nd"], IN), 0, "a second press adds nothing");
});

test("search matches the lookup field or the output name in any case and copes with thousands of rows", () => {
  const rows = Array.from({ length: 20000 }, (_, i) => ({ field: `COL_${i}`, output: i % 1000 === 0 ? `Key_${i}` : "" }));
  assert.equal(L.matchingRows(rows, "").length, 20000);
  assert.equal(L.matchingRows(rows, "col_1999").length, 11);
  assert.deepEqual(L.matchingRows(rows, "key_5000"), [5000]);
  const t0 = Date.now(); L.matchingRows(rows, "99"); assert.ok(Date.now() - t0 < 200);
});

test("condition problems: unavailable fields and the engine's datatype warnings are mapped to the right table row", () => {
  const c = { conditions: [{ input: "", operator: "=", lookup: "" }, { input: "NOPE", operator: "=", lookup: "ID" }, { input: "AMOUNT", operator: "IS NULL", lookup: "GONE" }, { input: "AMOUNT", operator: "=", lookup: "ID" }] };
  const p = L.conditionProblems(c, IN, ["ID"], [{ index: 2, message: "AMOUNT is integer but ID is string" }]);   // the engine counts only the 3 non-blank conditions
  assert.match(p[1][0], /“NOPE” does not arrive/);
  assert.equal(p[2], undefined, "IS NULL does not use the lookup field");
  assert.match(p[3][0], /integer but ID is string/);
  assert.deepEqual(L.engineConditionIndex(c.conditions), [1, 2, 3]);
});

test("cache: a node without cache shows memory, enabled, no limit; saving writes only what applies", () => {
  const v = L.cacheView({});
  assert.deepEqual([v.given, v.enabled, v.type, v.memory_mb, v.disk_overflow, v.persistent, v.cleanup], [false, true, "memory", "", false, false, "after_run"]);
  assert.deepEqual(L.cacheConfig({ ...v, memory_mb: "256", disk_overflow: true, directory: "c/lk", prefix: "p", rebuild: true }), { enabled: true, type: "memory", memory_mb: 256, disk_overflow: true, directory: "c/lk", prefix: "p" }, "rebuild needs persistent");
  assert.deepEqual(L.cacheConfig({ ...v, type: "disk", disk_overflow: true }), { enabled: true, type: "disk" }, "a disk cache has no overflow");
  assert.deepEqual(L.cacheConfig({ ...v, persistent: true, cleanup: "expire_7d", rebuild: true }), { enabled: true, type: "memory", persistent: true, cleanup: "expire_7d", rebuild: true });
  assert.equal(L.cacheView({ cache: { persistent: true } }).cleanup, "keep");
  assert.ok(L.usesDisk({ ...v, type: "disk" }) && L.usesDisk({ ...v, disk_overflow: true }) && L.usesDisk({ ...v, persistent: true }) && !L.usesDisk(v) && !L.usesDisk({ ...v, enabled: false, type: "disk" }));
});

test("cache problems: memory, prefix, directory and persistent-with-caching-off", () => {
  const ok = L.cacheView({});
  assert.deepEqual(L.cacheProblems(ok), []);
  assert.match(L.cacheProblems({ ...ok, memory_mb: "0" })[0], /Memory must be a number/);
  assert.match(L.cacheProblems({ ...ok, memory_mb: "abc" })[0], /Memory must be a number/);
  assert.match(L.cacheProblems({ ...ok, prefix: "a/b" })[0], /prefix/);
  for (const d of ["/tmp/dataflowx/cache", "../x", "a/../../b", "C:\\x"]) assert.match(L.cacheProblems({ ...ok, directory: d })[0], /inside the server's data folder/, d);
  assert.deepEqual(L.cacheProblems({ ...ok, directory: "my/cache" }), []);
  assert.match(L.cacheProblems({ ...ok, enabled: false, persistent: true })[0], /needs caching to be enabled/);
});

test("schema rows: a file's types come from the schema setting (unlisted = text, editable); a database's from its columns (read-only)", () => {
  assert.deepEqual(L.schemaRows(["ID", "N"], { schema: { ID: "integer" }, isFile: true }), [{ name: "ID", type: "integer", editable: true, nullable: null }, { name: "N", type: "string", editable: true, nullable: null }]);
  const db = L.schemaRows(["id", "amt", "x"], { isFile: false, details: [{ name: "id", data_type: "integer", nullable: false }, { name: "amt", data_type: "numeric", precision: 10, scale: 2, nullable: true }] });
  assert.deepEqual(db.map((r) => [r.type, r.nullable, r.editable]), [["INTEGER", false, false], ["NUMERIC(10,2)", true, false], ["", null, false]]);
  assert.deepEqual(L.schemaRows(null, {}), []);
});

test("model: a new Lookup has an explicit cache; saving keeps the M29 shape for what M30 does not use", () => {
  const d = typeInfo("lookup").defaults();
  assert.deepEqual(d.cache, { enabled: true, type: "memory", memory_mb: 100 });
  const c = cleanConfig("lookup", { source: { connection: "ff" }, conditions: [
    { input: "A", operator: "=", lookup: "ID", boolean: "AND" }, { input: "B", operator: "IS NULL", lookup: "STALE", boolean: "OR" }, { input: "", operator: "=", lookup: "" }],
  return_fields: [{ field: "N", output: "", default: "", include: true }, { field: "M", include: false, type: "integer" }, { field: "" }], multiple_match: "all", no_match: "ignore" });
  assert.deepEqual(c.conditions, [{ input: "A", operator: "=", lookup: "ID" }, { input: "B", operator: "IS NULL", lookup: "", boolean: "OR" }]);
  assert.deepEqual(c.return_fields, [{ field: "N" }, { field: "M", include: false, type: "integer" }]);
  assert.equal("cache" in c, false, "no cache object when none was set: a node saved by M29 stays as it was");
  assert.deepEqual(cleanConfig("lookup", { source: { connection: "ff" }, cache: { enabled: true, type: "disk", directory: "" } }).cache, { enabled: true, type: "disk" });
});
