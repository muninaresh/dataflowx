// Standard Source / Target / Connections: the pure rules (no DOM).
import test from "node:test";
import assert from "node:assert/strict";
import * as C from "../../frontend/js/connections.js";
import * as E from "../../frontend/js/endpoint.js";
import * as M from "../../frontend/js/model.js";

const PG = { id: "c1", name: "db_PG", type: "postgres", config: { host: "h", port: 5432, database: "d", user: "u" } };
const MY = { id: "c2", name: "db_My", type: "mysql", config: {} };
const FF = { id: "c3", name: "ff_In", type: "file", config: { directory: "customers", delimiter: "," } };
const ROOT = { id: "c4", name: "ff_Root", type: "file", config: { directory: "" } };

test("categories, types and prefixes", () => {
  assert.deepEqual(C.CATEGORIES.map((c) => [c.value, c.prefix]), [["database", "db_"], ["file", "ff_"]]);
  assert.equal(C.prefixOf("postgres"), "db_"); assert.equal(C.prefixOf("mysql"), "db_"); assert.equal(C.prefixOf("file"), "ff_");
  assert.deepEqual(C.typesOf("database").map(([v]) => v), ["postgres", "mysql"]);
  assert.deepEqual(C.typesOf("file").map(([v]) => v), ["file"]);
  assert.equal(C.categoryOf("file"), "file");
  assert.equal(C.categoryOf("oracle"), null);
});

test("the prefix is applied once and cannot be duplicated", () => {
  assert.equal(C.fullName("postgres", "PostgreSQL_Prod"), "db_PostgreSQL_Prod");
  assert.equal(C.fullName("file", "Customer_Data"), "ff_Customer_Data");
  for (const typed of ["db_Prod", "DB_Prod", "db_db_Prod", "  db_Prod "]) assert.equal(C.fullName("postgres", typed), "db_Prod", typed);
  assert.equal(C.fullName("file", "ff_ff_Orders_Input"), "ff_Orders_Input");
  assert.equal(C.fullName("postgres", "ff_Prod"), "db_ff_Prod", "another type's prefix is just part of the name");
  assert.equal(C.fullName("postgres", ""), ""); assert.equal(C.fullName("postgres", "db_"), "");
  assert.equal(C.stripTypedPrefix("file", "ff_"), "");
});

test("name problems are explained", () => {
  assert.match(C.nameProblem("postgres", ""), /Enter a name after the db_ prefix/);
  assert.match(C.nameProblem("file", "ff_"), /ff_/);
  assert.match(C.nameProblem("postgres", "bad name"), /may only contain/);
  assert.match(C.nameProblem("postgres", "-x"), /must start with a letter or digit/);
  assert.equal(C.nameProblem("postgres", "PostgreSQL_Dev"), null);
  assert.equal(C.bodyOfName("postgres", "db_Prod"), "Prod");
  assert.equal(C.bodyOfName("postgres", "demo_pg"), "demo_pg", "a legacy name without the prefix is kept whole");
});

test("switching between Database and Files keeps the typed name, follows the type's prefix and drops the other type's fields", () => {
  const db = { ...C.blankConnection("postgres"), name: "Prod", host: "h", password: "pw" };
  const file = C.switchType(db, "file");
  assert.deepEqual(file, { type: "file", category: "file", name: "Prod", directory: "", delimiter: "," });
  assert.ok(!("password" in file) && !("host" in file), "no password or host is carried into a file connection");
  const back = C.switchType(file, "mysql");
  assert.equal(back.name, "Prod"); assert.equal(back.port, "3306"); assert.equal(back.password, "");
});

test("file connection validation and body", () => {
  const ok = { ...C.blankConnection("file"), name: "Customer_Data", directory: "customers" };
  assert.deepEqual(C.connectionProblems(ok), []);
  assert.deepEqual(C.connectionProblems({ ...ok, directory: "" }), [], "the data folder itself is allowed");
  for (const directory of ["/abs", "C:\\x", "a/../b", "x".repeat(201)]) assert.ok(C.connectionProblems({ ...ok, directory }).length, directory);
  assert.ok(C.connectionProblems({ ...ok, delimiter: ";;" }).length);
  assert.deepEqual(C.connectionBody({ ...ok, directory: "/customers/ " }, { workspaceId: "w" }), { type: "file", directory: "customers", delimiter: ",", workspace_id: "w", name: "ff_Customer_Data" });
  assert.deepEqual(C.connectionBody({ ...ok, directory: "a\\b" }, { creating: false }), { type: "file", directory: "a/b", delimiter: "," });
});

test("passwords: sent only when typed, never read from a row", () => {
  const f = { ...C.blankConnection("postgres"), name: "Prod", host: "h", database: "d", user: "u" };
  assert.ok(!("password" in C.connectionBody(f, { workspaceId: "w" })), "blank = nothing sent");
  assert.equal(C.connectionBody({ ...f, password: "s3cret" }, { workspaceId: "w" }).password, "s3cret");
  const edit = C.fromRow({ type: "postgres", name: "db_Prod", config: { host: "h", port: 5432, database: "d", user: "u" }, secret_ref: null, has_password: true, password: "LEAK", secret_enc: "LEAK" });
  assert.equal(edit.password, "", "an existing connection's form never holds a password");
  assert.equal(edit.has_password, true);
  assert.ok(!JSON.stringify(edit).includes("LEAK"));
  assert.ok(!("password" in C.connectionBody(edit, { creating: false })), "saving without typing keeps the stored password");
  assert.equal(C.connectionBody({ ...edit, clear_password: true }, { creating: false }).clear_password, true);
  assert.ok(!("clear_password" in C.connectionBody({ ...edit, clear_password: true, password: "new" }, { creating: false })), "a new password wins over removal");
  assert.ok(C.connectionProblems({ ...f, password: "x", secret_ref: "env:DFX_SECRET_X" }).some((m) => /either a password or a password reference/.test(m)));
  assert.ok(C.connectionProblems({ ...f, password: "x", clear_password: true }).some((m) => /not both/.test(m)));
  assert.equal(C.passwordLabel({ type: "postgres", has_password: true }), "•••••••• (stored)");
  assert.equal(C.passwordLabel({ type: "postgres", has_password: false, secret_ref: "env:DFX_SECRET_A" }), "env:DFX_SECRET_A");
  assert.equal(C.passwordLabel({ type: "file" }), "—");
});

test("where and test messages for file connections", () => {
  assert.equal(C.whereOf(FF), "data/customers"); assert.equal(C.whereOf(ROOT), "data folder"); assert.equal(C.whereOf(PG), "h:5432");
  assert.equal(C.testMessage({ ok: true, directory: "customers", files: 2 }, "ff_In"), "✓ ff_In: folder customers found (2 files)");
  assert.equal(C.testMessage({ ok: true, directory: ".", files: 1 }), "✓ folder . found (1 file)");
});

test("Source and Target are standard node types; legacy ones are flagged and stay known", () => {
  assert.equal(M.NODE_TYPES.source.group, "Sources"); assert.equal(M.NODE_TYPES.target.group, "Targets");
  assert.deepEqual(M.NODE_TYPES.source.defaults(), { connection: "" });
  const palette = Object.entries(M.NODE_TYPES).filter(([, i]) => !i.legacy);
  assert.deepEqual(palette.filter(([, i]) => i.group === "Sources").map(([k]) => k), ["source"], "Sources shows only Source");
  assert.deepEqual(palette.filter(([, i]) => i.group === "Targets").map(([k]) => k), ["target"], "Targets shows only Target");
  for (const t of ["csv_source", "pg_source", "mysql_source", "csv_target", "pg_target", "mysql_target"]) {
    assert.ok(M.NODE_TYPES[t], `${t} still exists so saved mappings open`); assert.equal(M.isLegacyEndpoint(t), true);
  }
  assert.equal(M.isLegacyEndpoint("source"), false);
});

test("a Source or Target runs as the operator of its connection's type", () => {
  const model = { connTypes: { db_PG: "postgres", db_My: "mysql", ff_In: "file" } };
  const at = (type, connection) => M.concreteType(model, { type, config: { connection } });
  assert.equal(at("source", "db_PG"), "pg_source"); assert.equal(at("target", "db_PG"), "pg_target");
  assert.equal(at("source", "db_My"), "mysql_source"); assert.equal(at("target", "db_My"), "mysql_target");
  assert.equal(at("source", "ff_In"), "csv_source"); assert.equal(at("target", "ff_In"), "csv_target");
  assert.equal(at("source", ""), null); assert.equal(at("source", "gone"), null);
  assert.equal(M.concreteType(model, { type: "filter", config: {} }), "filter");
  const n = { type: "target", config: { connection: "db_PG" } };
  const eff = M.effectiveNode(model, n);
  assert.equal(eff.type, "pg_target"); assert.strictEqual(eff.config, n.config, "the effective node shares the config, so edits reach the real node");
  assert.strictEqual(M.effectiveNode(model, { type: "filter", config: {} }).type, "filter");
});

test("choosing a connection clears the old object and resets settings only when the kind changes", () => {
  const n = { type: "target", config: {} };
  assert.deepEqual(E.selectConnection(n, FF), { changed: true, kindChanged: false });
  assert.deepEqual(n.config, { connection: "ff_In", delimiter: ",", strategy: "truncate_load", confirm_truncate: true, fields: [] });
  E.applySelection(n, { path: "out.csv" }, "file");
  assert.equal(n.config.path, "out.csv");
  assert.deepEqual(E.selectConnection(n, PG, FF), { changed: true, kindChanged: true });
  assert.deepEqual(n.config, { connection: "db_PG", strategy: "upsert", keys: [], fields: [] }, "file settings and the file are gone");
  E.applySelection(n, { object: "public.dim" }, "postgres");
  n.config.keys = ["id"];
  E.selectConnection(n, MY, PG);
  assert.equal(n.config.object, undefined, "the table belongs to the old connection");
  assert.deepEqual(n.config.keys, ["id"], "load settings of the same kind are kept");
  assert.deepEqual(E.selectConnection(n, MY, PG), { changed: false, kindChanged: false });
  E.selectConnection(n, null, MY);
  assert.equal(n.config.connection, "");
});

test("a Source reads a file, a table or a query; a Target never a query", () => {
  const src = { type: "source", config: { connection: "db_PG" } };
  assert.deepEqual(E.applySelection(src, { object: "public.customers" }, "postgres"), { ok: true });
  assert.deepEqual(src.config, { connection: "db_PG", object: "public.customers" });
  assert.deepEqual(E.applySelection(src, { query: " select 1 " }, "postgres"), { ok: true });
  assert.deepEqual(src.config, { connection: "db_PG", query: "select 1" }, "a query replaces the table");
  E.applySelection(src, { object: "public.t" }, "postgres");
  assert.equal(src.config.query, undefined, "and a table replaces the query");
  assert.equal(E.applySelection(src, { object: "customers" }, "postgres").ok, false, "schema.table is required");
  assert.equal(E.applySelection(src, { query: "  " }, "postgres").ok, false);
  const tgt = { type: "target", config: { connection: "db_PG" } };
  const r = E.applySelection(tgt, { query: "select 1" }, "postgres");
  assert.equal(r.ok, false); assert.match(r.reason, /only be used for a Source/); assert.equal(tgt.config.query, undefined);
  const file = { type: "source", config: { connection: "ff_In" } };
  assert.deepEqual(E.applySelection(file, { path: "sub/a.csv" }, "file"), { ok: true });
  assert.equal(file.config.path, "sub/a.csv");
  assert.equal(E.applySelection(file, { path: "" }, "file").ok, false);
});

test("the properties block names the connection and the object clearly", () => {
  const row = (rows, label) => (rows.find((r) => r.label === label) || {}).value;
  assert.deepEqual(E.describeEndpoint({ type: "source", config: {} }, null), [{ label: "Connection", value: "none selected", empty: true }]);
  const file = E.describeEndpoint({ type: "source", config: { connection: "ff_In", path: "a.csv" } }, FF);
  assert.deepEqual([row(file, "Connection"), row(file, "Connection type"), row(file, "File")], ["ff_In", "Flat file (CSV)", "a.csv"]);
  const tbl = E.describeEndpoint({ type: "target", config: { connection: "db_PG", object: "public.t" } }, PG);
  assert.deepEqual([row(tbl, "Connection type"), row(tbl, "Table")], ["PostgreSQL", "public.t"]);
  const q = E.describeEndpoint({ type: "source", config: { connection: "db_PG", query: "select 1" } }, PG);
  assert.equal(row(q, "SQL query"), "select 1");
  assert.equal(row(E.describeEndpoint({ type: "source", config: { connection: "db_PG" } }, PG), "Table"), "none selected");
  assert.match(row(E.describeEndpoint({ type: "source", config: { connection: "x" } }, null), "Type"), /not found/);
});

test("problems and summaries", () => {
  assert.deepEqual(E.endpointProblems({ type: "source", config: {} }, null), ["Select a connection for this Source."]);
  assert.deepEqual(E.endpointProblems({ type: "target", config: { connection: "db_PG" } }, PG), ["Select a table."]);
  assert.deepEqual(E.endpointProblems({ type: "source", config: { connection: "ff_In" } }, FF), ["Select a file."]);
  assert.deepEqual(E.endpointProblems({ type: "source", config: { connection: "db_PG", query: "select 1" } }, PG), []);
  assert.match(E.endpointProblems({ type: "source", config: { connection: "x" } }, null)[0], /not found/);
  assert.equal(E.endpointSummary({ type: "source", config: {} }), "select a connection");
  assert.equal(E.endpointSummary({ type: "source", config: { connection: "ff_In" } }), "ff_In");
  assert.equal(E.endpointSummary({ type: "source", config: { connection: "ff_In", path: "a.csv" } }), "ff_In · a.csv");
  assert.equal(E.endpointSummary({ type: "target", config: { connection: "db_PG", object: "p.t", strategy: "upsert" } }), "db_PG · p.t · upsert");
  assert.equal(M.summary({ type: "source", config: { connection: "db_PG", query: "x" } }), "db_PG · SQL query");
});

test("legacy nodes convert to the standard ones", () => {
  const pg = E.convertLegacy({ type: "pg_source", config: { connection: "demo_pg", object: "public.c" } }, [PG]);
  assert.deepEqual(pg, { ok: true, type: "source", config: { connection: "demo_pg", object: "public.c" } });
  const tgt = E.convertLegacy({ type: "mysql_target", config: { connection: "m", object: "d.t", strategy: "upsert", keys: ["id"] } }, []);
  assert.equal(tgt.type, "target"); assert.deepEqual(tgt.config.keys, ["id"]);
  const csv = E.convertLegacy({ type: "csv_source", config: { path: "customers/sub/a.csv", delimiter: ";" } }, [FF], "ff_In");
  assert.deepEqual(csv, { ok: true, type: "source", config: { delimiter: ";", connection: "ff_In", path: "sub/a.csv" } });
  assert.deepEqual(E.convertLegacy({ type: "csv_target", config: { path: "out.csv" } }, [ROOT], "ff_Root").config.path, "out.csv");
  assert.match(E.convertLegacy({ type: "csv_source", config: { path: "other/a.csv" } }, [FF], "ff_In").reason, /not inside the folder customers/);
  assert.match(E.convertLegacy({ type: "csv_source", config: { path: "a.csv" } }, [FF], "").reason, /Choose a file connection/);
  assert.equal(E.convertLegacy({ type: "filter", config: {} }, []).ok, false);
});

test("saving keeps standard nodes as they are and the engine receives no browser-only data", () => {
  const model = M.fromSpec({ spec_version: "1.0", nodes: [{ id: "s", type: "source", config: { connection: "ff_In", path: "a.csv" } }, { id: "t", type: "target", config: { connection: "db_PG", object: "public.t", strategy: "upsert", keys: ["id"], fields: [] } }], edges: [{ from: "s.out", to: "t.in" }] }, {});
  model.connTypes = { ff_In: "file", db_PG: "postgres" };
  const spec = M.toSpec(model);
  assert.deepEqual(spec.nodes.map((n) => n.type), ["source", "target"]);
  assert.ok(!JSON.stringify(spec).includes("connTypes"));
  assert.deepEqual(spec.nodes[0].config, { connection: "ff_In", path: "a.csv" });
});

// ---------- Lookup source and starter templates follow the same standard ----------
import { TEMPLATES } from "../../frontend/js/templates.js";
const LEGACY_RE = /^(csv|pg|mysql)_(source|target)$/;

test("Lookup source: older shapes convert to {connection, path | object}", () => {
  assert.deepEqual(E.convertLookupSource({ connection: "ff_In", path: "a.csv" }, [FF]), { ok: true, source: { connection: "ff_In", path: "a.csv" } }, "standard shape is left alone");
  const csv = E.convertLookupSource({ type: "csv", path: "customers/ref/a.csv", schema: { id: "integer" }, delimiter: ";" }, [FF], "ff_In");
  assert.deepEqual(csv, { ok: true, source: { schema: { id: "integer" }, delimiter: ";", connection: "ff_In", path: "ref/a.csv" } });
  assert.deepEqual(E.convertLookupSource({ type: "csv", path: "a.csv" }, [ROOT], "ff_Root").source, { connection: "ff_Root", path: "a.csv" });
  assert.match(E.convertLookupSource({ type: "csv", path: "other/a.csv" }, [FF], "ff_In").reason, /not inside the folder customers/);
  assert.match(E.convertLookupSource({ type: "csv", path: "a.csv" }, [FF], "").reason, /Choose a file connection/);
  assert.deepEqual(E.convertLookupSource({ type: "postgres", connection: "demo_pg", object: "public.c" }, [PG]).source, { connection: "demo_pg", object: "public.c" });
});

test("Lookup source: choosing a connection works like a Source, but never offers a query", () => {
  const n = { type: "lookup_source", config: {} };
  E.selectConnection(n, FF);
  assert.deepEqual(n.config, { connection: "ff_In", delimiter: ",", schema: {} });
  assert.equal(E.applySelection(n, { path: "a.csv" }, "file").ok, true);
  E.selectConnection(n, PG, FF);
  assert.deepEqual(n.config, { connection: "db_PG" }, "file settings are dropped");
  assert.match(E.applySelection(n, { query: "select 1" }, "postgres").reason, /only be used for a Source/);
  assert.equal(E.applySelection(n, { object: "public.c" }, "postgres").ok, true);
  assert.deepEqual(E.endpointProblems({ type: "lookup_source", config: { connection: "db_PG" } }, PG), ["Select a table, or write a Lookup override."]);
  assert.deepEqual(E.endpointProblems({ type: "lookup_source", config: { connection: "db_PG" } }, PG, { hasOverride: true }), []);
});

test("a pre-filled file or table (from a template) is kept when its connection is chosen", () => {
  const n = { type: "source", config: { connection: "", path: "customers.csv", delimiter: ";", schema: { id: "integer" } } };
  E.selectConnection(n, ROOT);
  assert.deepEqual(n.config, { connection: "ff_Root", path: "customers.csv", delimiter: ";", schema: { id: "integer" } });
  const t = { type: "target", config: { connection: "", path: "out/x.csv", strategy: "append", fields: [{ target: "a", source: "a" }] } };
  E.selectConnection(t, ROOT);
  assert.deepEqual([t.config.path, t.config.strategy, t.config.fields.length], ["out/x.csv", "append", 1]);
  const wrongKind = { type: "source", config: { connection: "", path: "customers.csv", delimiter: ";" } };
  E.selectConnection(wrongKind, PG);
  assert.deepEqual(wrongKind.config, { connection: "db_PG" }, "a file does not carry over to a database connection");
});

test("every starter template becomes standard nodes; nothing is lost and the template itself is not changed", () => {
  for (const [key, t] of Object.entries(TEMPLATES)) {
    const before = JSON.stringify(t.spec);
    const r = E.standardizeSpec(t.spec, [ROOT]);
    assert.equal(JSON.stringify(t.spec), before, `${key}: template untouched`);
    assert.equal(r.pending, 0, `${key}: everything attached to the data-folder connection`);
    assert.equal(r.spec.nodes.length, t.spec.nodes.length, key);
    for (const n of r.spec.nodes) {
      assert.ok(!LEGACY_RE.test(n.type), `${key}/${n.id}: no per-technology node left`);
      if (n.type === "lookup") assert.ok(!n.config.source.type, `${key}/${n.id}: standard lookup source`);
    }
    r.spec.nodes.forEach((n, i) => {
      const old = t.spec.nodes[i];
      if (LEGACY_RE.test(old.type)) {
        assert.equal(n.type, old.type.endsWith("_source") ? "source" : "target", `${key}/${n.id}`);
        assert.equal(n.id, old.id);
        if (old.type.startsWith("csv_")) { assert.equal(n.config.connection, "ff_Root"); assert.equal(n.config.path, old.config.path); }
        else assert.equal(n.config.connection, old.config.connection, "database nodes keep the connection the template names");
      }
    });
    assert.deepEqual(r.spec.edges, t.spec.edges, `${key}: links unchanged`);
  }
});

test("templates without a suitable file connection keep their files and wait for a connection", () => {
  const csvTemplate = TEMPLATES.csv_sample;
  const none = E.standardizeSpec(csvTemplate.spec, []);
  assert.equal(none.pending, 2);
  const src = none.spec.nodes.find((n) => n.type === "source");
  assert.deepEqual([src.config.connection, src.config.path], ["", "source_files/customers.csv"]);
  const sub = E.standardizeSpec(csvTemplate.spec, [FF]);
  assert.equal(sub.pending, 2, "a connection whose folder does not contain the file does not count");
  const lookupT = E.standardizeSpec(TEMPLATES.lookup_window_router_sample.spec, []);
  const lk = lookupT.spec.nodes.find((n) => n.type === "lookup");
  assert.equal(lk.config.source.type, undefined); assert.equal(lk.config.source.connection, ""); assert.ok(lk.config.source.path);
  const best = E.standardizeSpec(csvTemplate.spec, [FF, ROOT]);
  assert.equal(best.spec.nodes.find((n) => n.type === "source").config.connection, "ff_Root", "the connection that can reach the file is chosen");
});

test("the Lookup keeps its override only for a database source", () => {
  const model = M.fromSpec({ spec_version: "1.0", nodes: [
    { id: "l", type: "lookup", config: { source: { connection: "ff_In", path: "a.csv" }, override: "SELECT 1", conditions: [], return_fields: [] } },
    { id: "m", type: "lookup", config: { source: { connection: "db_PG", object: "public.c" }, override: "SELECT 1", conditions: [], return_fields: [] } }], edges: [] }, {});
  const spec = M.toSpec(model);
  assert.equal(spec.nodes[0].config.override, undefined); assert.equal(spec.nodes[1].config.override, "SELECT 1");
  assert.equal(M.summary({ type: "lookup", config: { source: { connection: "db_PG", object: "public.c" }, conditions: [] } }), "public.c");
  assert.equal(M.summary({ type: "lookup", config: { source: { connection: "ff_In", path: "a.csv" }, conditions: [] } }), "a.csv");
});
