// MySQL connector: browser-side pieces (node types, datatype mapping, connection form rules).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import * as M from "../../frontend/js/model.js";
import { mysqlToEngineType, pgToEngineType, columnEngineType, nodeOutputTypes, upstreamPgSources, sourceKey } from "../../frontend/js/types.js";
import * as C from "../../frontend/js/connections.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sample = (name) => JSON.parse(readFileSync(path.join(here, "..", "..", "samples", name), "utf8"));
const N = (id, type, config = {}) => ({ id, type, config });
const E = (from, to, toPort = "in") => ({ from, to, toPort });
const Mo = (nodes, edges) => ({ nodes, edges });

// The same rows as TYPE_CASES in tests/test_mysql_connector.py: the Python and browser mappings must agree.
const TYPE_CASES = [
  [["tinyint", "tinyint(1)"], "boolean"], [["tinyint", "tinyint(4)"], "integer"], [["tinyint", "tinyint(1) unsigned"], "boolean"],
  [["smallint", "smallint"], "integer"], [["mediumint", null], "integer"], [["int", "int(11)"], "integer"], [["INT", null], "integer"],
  [["bigint", "bigint unsigned"], "integer"], [["year", "year"], "integer"],
  [["decimal", "decimal(12,2)"], "decimal"], [["numeric", null], "decimal"],
  [["float", null], "float"], [["double", null], "float"], [["real", null], "float"],
  [["date", "date"], "date"], [["datetime", "datetime(6)"], "timestamp"], [["timestamp", "timestamp"], "timestamp"],
  [["time", "time"], "string"], [["char", "char(3)"], "string"], [["varchar", "varchar(20)"], "string"], [["text", null], "string"],
  [["longtext", null], "string"], [["enum", "enum('a','b')"], "string"], [["set", null], "string"], [["json", null], "string"],
  [["blob", null], "string"], [["varbinary", null], "string"], [["bit", "bit(1)"], "string"], [["geometry", null], "string"],
];

test("mysqlToEngineType agrees with the Python mapping on every shared case", () => {
  for (const [args, want] of TYPE_CASES) assert.equal(mysqlToEngineType(...args), want, JSON.stringify(args));
  assert.equal(mysqlToEngineType(null), null);
  assert.equal(mysqlToEngineType(""), null);
});

test("columnEngineType picks the mapping by connection type", () => {
  const col = { data_type: "tinyint", column_type: "tinyint(1)" };
  assert.equal(columnEngineType("mysql", col), "boolean");
  assert.equal(columnEngineType("postgres", { data_type: "bigint" }), "integer");
  assert.equal(columnEngineType("postgres", { data_type: "bigint" }), pgToEngineType("bigint"));
});

test("MySQL node types exist, have defaults and a readable summary", () => {
  assert.equal(M.typeInfo("mysql_source").group, "Sources");
  assert.equal(M.typeInfo("mysql_target").group, "Targets");
  assert.deepEqual(M.NODE_TYPES.mysql_source.defaults(), { connection: "", object: "" });
  assert.deepEqual(M.NODE_TYPES.mysql_target.defaults(), { connection: "", object: "", strategy: "upsert", keys: [], fields: [] });
  assert.equal(M.summary(N("s", "mysql_source", {})), "choose a table");
  assert.equal(M.summary(N("s", "mysql_source", { object: "db.t" })), "db.t");
  assert.equal(M.summary(N("s", "mysql_source", { query: "select 1" })), "SQL query");
  assert.equal(M.summary(N("t", "mysql_target", { object: "db.dim", strategy: "append" })), "db.dim · append");
  assert.equal(M.summary(N("t", "mysql_target", {})), "choose a table");
});

test("connection kind helpers", () => {
  assert.equal(M.connectionTypeOf("mysql_source"), "mysql");
  assert.equal(M.connectionTypeOf("mysql_target"), "mysql");
  assert.equal(M.connectionTypeOf("pg_source"), "postgres");
  assert.equal(M.connectionTypeOf("csv_source"), null);
  assert.ok(M.isDbTarget("mysql_target") && M.isDbTarget("pg_target") && !M.isDbTarget("csv_target") && !M.isDbTarget("mysql_source"));
  assert.ok(M.isDbSource("mysql_source") && M.isDbSource("pg_source") && !M.isDbSource("mysql_target"));
});

test("MySQL sample mappings survive a round trip unchanged", () => {
  for (const f of ["mysql_customer_load.json", "mysql_to_csv.json"]) {
    const spec = sample(f);
    assert.deepEqual(M.toSpec(M.fromSpec(spec)), spec, f);
  }
});

test("cleanConfig drops empty mapping rows and the truncate flag for MySQL targets", () => {
  const c = M.cleanConfig("mysql_target", { connection: "c", object: "d.t", strategy: "upsert", confirm_truncate: true, keys: ["id"], fields: [{ target: "id", source: "id" }, { target: "", source: "x" }] });
  assert.deepEqual(c, { connection: "c", object: "d.t", strategy: "upsert", keys: ["id"], fields: [{ target: "id", source: "id" }] });
});

test("MySQL table source uses loaded column types; a SQL override is unknown; sources are found upstream", () => {
  const cfg = { connection: "m1", object: "db.t" };
  const m = Mo([N("s", "mysql_source", cfg), N("f", "filter"), N("t", "mysql_target", { connection: "m1", object: "db.d" })], [E("s", "f"), E("f", "t")]);
  const cols = { [sourceKey(cfg)]: { id: "integer", vip: "boolean" } };
  assert.deepEqual(nodeOutputTypes(m, "f", { s: ["id", "vip"], f: ["id", "vip"] }, cols), { id: "integer", vip: "boolean" });
  assert.deepEqual(upstreamPgSources(m, "t").map((n) => n.id), ["s"]);
  const q = Mo([N("s", "mysql_source", { ...cfg, query: "select 1" })], []);
  assert.deepEqual(upstreamPgSources(q, "s"), []);
});

test("connection form: defaults per type and switching type", () => {
  assert.deepEqual(C.blankConnection("mysql"), { type: "mysql", category: "database", name: "", host: "", port: "3306", database: "", user: "", sslmode: "disable", secret_ref: "", password: "", clear_password: false, has_password: false });
  assert.equal(C.blankConnection("postgres").port, "5432");
  const f = { ...C.blankConnection("postgres"), host: "h" };
  const m = C.switchType(f, "mysql");
  assert.deepEqual([m.type, m.port, m.sslmode, m.host], ["mysql", "3306", "disable", "h"]);
  const custom = C.switchType({ ...f, port: "6543", sslmode: "require" }, "mysql");
  assert.deepEqual([custom.port, custom.sslmode], ["6543", "require"], "values the user chose are kept");
  assert.equal(C.switchType({ ...f, sslmode: "prefer" }, "mysql").sslmode, "disable", "an SSL mode MySQL does not have is replaced");
  assert.deepEqual(C.SSL_MODES.mysql, ["disable", "require", "verify-ca", "verify-full"]);
});

test("connection form: validation messages", () => {
  const ok = { ...C.blankConnection("mysql"), name: "demo_mysql", host: "mysql", database: "d", user: "u" };
  assert.deepEqual(C.connectionProblems(ok), []);
  const has = (f, re, opts) => C.connectionProblems(f, opts).some((m) => re.test(m));
  for (const [field, re] of [["name", /Enter a name/], ["host", /Host is required/], ["database", /Database name is required/], ["user", /User is required/]]) {
    assert.ok(has({ ...ok, [field]: "  " }, re), field);
  }
  assert.ok(has({ ...ok, host: "bad host" }, /Host may only/));
  for (const port of ["0", "65536", "abc", "3.5", "-1"]) assert.ok(has({ ...ok, port }, /Port must be/), port);
  assert.deepEqual(C.connectionProblems({ ...ok, port: "" }), [], "a blank port means the default");
  assert.ok(has({ ...ok, secret_ref: "hunter2" }, /Password reference/));
  assert.ok(has({ ...ok, secret_ref: "env:DATABASE_URL" }, /Password reference/));
  assert.deepEqual(C.connectionProblems({ ...ok, secret_ref: "env:DFX_SECRET_DEMO_MYSQL" }), []);
  assert.ok(has({ ...ok, sslmode: "prefer" }, /SSL mode/), "prefer is not offered for MySQL");
  assert.ok(has({ ...ok, database: "d".repeat(65) }, /too long/));
  assert.deepEqual(C.connectionProblems({ ...ok, name: "" }, { creating: false }), [], "an existing connection's name is not re-checked");
});

test("connection form: request bodies", () => {
  const f = { type: "mysql", name: " demo ", host: " mysql ", port: "3306", database: "d", user: "u", sslmode: "disable", secret_ref: "" };
  assert.deepEqual(C.connectionBody(f, { workspaceId: "w1" }), { type: "mysql", host: "mysql", database: "d", user: "u", sslmode: "disable", secret_ref: null, port: 3306, workspace_id: "w1", name: "db_demo" });
  assert.deepEqual(C.connectionBody({ ...f, port: "" }, { creating: false }), { type: "mysql", host: "mysql", database: "d", user: "u", sslmode: "disable", secret_ref: null });
  assert.ok(!JSON.stringify(C.connectionBody({ ...f, secret_ref: "env:DFX_SECRET_X" }, { workspaceId: "w" })).includes("password"));
});

test("connection form: rows and test messages", () => {
  const row = { type: "mysql", name: "m", config: { host: "h", port: 3307, database: "d", user: "u", sslmode: "require" }, secret_ref: "env:DFX_SECRET_M" };
  assert.deepEqual(C.fromRow(row), { type: "mysql", category: "database", name: "m", host: "h", port: "3307", database: "d", user: "u", sslmode: "require", secret_ref: "env:DFX_SECRET_M", password: "", clear_password: false, has_password: false });
  assert.equal(C.fromRow({ ...row, config: { host: "h", database: "d", user: "u" }, secret_ref: null }).port, "3306");
  assert.equal(C.testMessage({ ok: true, database: "d", current_user: "u@%", server_version: "8.4.0" }, "m"), "✓ m: connected to d as u@% (server 8.4.0)");
  assert.equal(C.testMessage({ ok: false, error: "access denied" }), "✗ access denied");
  assert.equal(C.typeLabel("mysql"), "MySQL");
});
