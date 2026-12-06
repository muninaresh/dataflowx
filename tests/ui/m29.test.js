// M29: Direct / Indirect (file list) loading - the browser-side rules (pure functions of endpoint.js) and the list-check view.
import test from "node:test";
import assert from "node:assert/strict";
import { installDom, find, findAll, text } from "./dom_stub.js";

installDom();
const E = await import("../../frontend/js/endpoint.js");
const { listCheckView } = await import("../../frontend/js/endpoint_ui.js");
const { statLabel } = await import("../../frontend/js/forms.js");

const fileConn = { id: "c3", name: "ff_In", type: "file", config: { directory: "in", delimiter: "," } };
const src = (config = {}) => ({ id: "s1", type: "source", config: { connection: "ff_In", ...config } });

test("M29 load method: a Source saved before M29 is Direct; only load_method 'indirect' makes it Indirect", () => {
  assert.equal(E.loadMethodOf({ connection: "ff_In", path: "a.csv" }), "direct");
  assert.equal(E.loadMethodOf({ load_method: "direct" }), "direct");
  assert.equal(E.loadMethodOf({ load_method: "indirect" }), "indirect");
  assert.equal(E.loadMethodOf({ load_method: "weird" }), "direct");
  assert.equal(E.loadMethodOf(undefined), "direct");
  assert.deepEqual(E.LOAD_METHODS.map(([v]) => v), ["direct", "indirect"]);
  assert.deepEqual(E.LOAD_METHODS.map(([, l]) => l), ["Direct", "Indirect (File List)"]);
});

test("M29 switching: Direct -> Indirect drops the file; Indirect -> Direct restores the exact M28 shape", () => {
  const n = src({ path: "a.csv", delimiter: ",", schema: { id: "integer" } });
  assert.equal(E.setLoadMethod(n, "indirect"), true);
  assert.deepEqual(n.config, { connection: "ff_In", delimiter: ",", schema: { id: "integer" }, load_method: "indirect", on_file_error: "fail" });
  assert.equal(E.setLoadMethod(n, "indirect"), false, "no change, no edit");
  n.config.list_file = "l.txt"; n.config.source_directory = "batch"; n.config.on_file_error = "skip";
  assert.equal(E.setLoadMethod(n, "direct"), true);
  assert.deepEqual(n.config, { connection: "ff_In", delimiter: ",", schema: { id: "integer" } }, "nothing of the Indirect settings is left behind");
  assert.equal(E.setLoadMethod(n, "direct"), false);
});

test("M29 selection: the list file switches the node to Indirect; the source directory is optional and relative", () => {
  const n = src({ path: "a.csv" });
  assert.deepEqual(E.applySelection(n, { list_file: "lists\\files.txt" }, "file"), { ok: true });
  assert.equal(n.config.list_file, "lists/files.txt");
  assert.equal(n.config.load_method, "indirect"); assert.equal(n.config.path, undefined); assert.equal(n.config.on_file_error, "fail");
  assert.deepEqual(E.applySelection(n, { source_directory: "/batch/" }, "file"), { ok: true });
  assert.equal(n.config.source_directory, "batch");
  assert.deepEqual(E.applySelection(n, { source_directory: "" }, "file"), { ok: true });
  assert.equal("source_directory" in n.config, false, "an empty directory means the connection's folder and is not stored");
});

test("M29 selection: unsafe or empty paths are refused and change nothing", () => {
  const n = src({ load_method: "indirect", list_file: "l.txt", source_directory: "d" });
  const before = JSON.stringify(n.config);
  for (const sel of [{ list_file: "" }, { list_file: "../x.txt" }, { list_file: "a/../../x" }, { list_file: "C:\\x.txt" }, { list_file: "/etc/passwd" }, { source_directory: "../up" }, { source_directory: "D:/x" }]) {
    const r = E.applySelection(n, sel, "file");
    assert.equal(r.ok, false, JSON.stringify(sel));
    assert.ok(r.reason);
  }
  assert.equal(JSON.stringify(n.config), before);
  const target = { id: "t", type: "target", config: { connection: "ff_In" } };
  assert.equal(E.applySelection(target, { list_file: "l.txt" }, "file").ok, false, "only a Source can read a list file");
});

test("M29 selection: choosing a data file still works exactly as before", () => {
  const n = src();
  assert.deepEqual(E.applySelection(n, { path: "customers.csv" }, "file"), { ok: true });
  assert.deepEqual(n.config, { connection: "ff_In", path: "customers.csv" });
});

test("M29 problems: an Indirect Source needs a list file; a Direct one still needs a file", () => {
  assert.deepEqual(E.endpointProblems(src({ load_method: "indirect" }), fileConn), ["Select a list file."]);
  assert.deepEqual(E.endpointProblems(src({ load_method: "indirect", list_file: "l.txt" }), fileConn), []);
  assert.deepEqual(E.endpointProblems(src({}), fileConn), ["Select a file."]);
  assert.deepEqual(E.endpointProblems(src({ path: "a.csv" }), fileConn), []);
  assert.deepEqual(E.endpointProblems(src({ load_method: "indirect", list_file: "../l.txt" }), fileConn).length, 1);
  assert.deepEqual(E.endpointProblems(src({ load_method: "indirect", list_file: "l.txt", source_directory: "/abs" }), fileConn).length, 1);
});

test("M29 descriptions: rows, canvas summary and object kind for an Indirect Source", () => {
  const n = src({ load_method: "indirect", list_file: "customer_file_list.txt", source_directory: "batch" });
  const rows = Object.fromEntries(E.describeEndpoint(n, fileConn).map((r) => [r.label, r.value]));
  assert.equal(rows["Load method"], "Indirect (File List)");
  assert.equal(rows["List file"], "customer_file_list.txt");
  assert.equal(rows["Source directory"], "batch");
  assert.equal(E.describeEndpoint(src({ load_method: "indirect" }), fileConn).find((r) => r.label === "Source directory").value, "(connection folder)");
  assert.match(E.endpointSummary(n), /list: customer_file_list/);
  assert.equal(E.objectKind(n.config), "list");
  assert.equal(E.objectKind({ path: "a.csv" }), "file");
  assert.equal(E.endpointSummary(src({ path: "a.csv" })), "ff_In · a.csv", "Direct summary unchanged");
});

test("M29 connection change: the list file and directory belong to the old connection and are cleared; the method is kept", () => {
  const n = src({ load_method: "indirect", list_file: "l.txt", source_directory: "d", on_file_error: "skip", delimiter: ",", schema: {} });
  const other = { id: "c4", name: "ff_Other", type: "file", config: { directory: "x" } };
  E.selectConnection(n, other, fileConn);
  assert.equal(n.config.connection, "ff_Other");
  assert.equal(n.config.list_file, undefined); assert.equal(n.config.source_directory, undefined);
  assert.equal(n.config.load_method, "indirect"); assert.equal(n.config.on_file_error, "skip");
});

test("M29 connection kind change: switching to a database removes every file-list setting", () => {
  const n = src({ load_method: "indirect", list_file: "l.txt", source_directory: "d", on_file_error: "skip", delimiter: ",", schema: {} });
  E.selectConnection(n, { id: "c1", name: "db_Prod", type: "postgres", config: {} }, fileConn);
  for (const k of ["load_method", "list_file", "source_directory", "on_file_error", "delimiter", "schema"]) assert.equal(k in n.config, false, k);
});

test("M29 the browser's list-file rules match the engine's (relativePathProblem)", () => {
  assert.equal(E.relativePathProblem("a/b.txt"), "");
  assert.equal(E.relativePathProblem("a\\b.txt"), "");
  assert.equal(E.relativePathProblem("", { allowEmpty: true }), "");
  assert.ok(E.relativePathProblem(""));
  for (const bad of ["/a", "C:\\a", "c:a", "../a", "a/../b", "a\\..\\b", "a\0b"]) assert.ok(E.relativePathProblem(bad), JSON.stringify(bad));
});

test("M29 run statistics: the new details have readable labels", () => {
  assert.equal(statLabel("files_listed", "source"), "Files listed");
  assert.equal(statLabel("files_processed", "csv_source"), "Files read");
  assert.equal(statLabel("rows_read"), "Records read from all files");
  assert.equal(statLabel("file_3"), "File 3");
  assert.equal(statLabel("list_file"), "List file");
});

test("M29 list check view: summary first, problems listed with their reason, order by line", () => {
  const ok = listCheckView({ total: 2, usable: 2, blank_lines: 1, entries: [{ line: 1, name: "a.csv", ok: true, message: "" }, { line: 3, name: "b.csv", ok: true, message: "" }], truncated: false });
  assert.match(text(find(ok, (e) => e.attrs["data-role"] === "list-check-summary")), /✓ 2 file name\(s\) listed, 2 can be used · 1 blank line\(s\) ignored/);
  const bad = listCheckView({ total: 3, usable: 1, blank_lines: 0, truncated: false, entries: [
    { line: 1, name: "a.csv", ok: true, message: "" }, { line: 2, name: "gone.csv", ok: false, message: "the file does not exist" }, { line: 3, name: "a.csv", ok: false, message: "listed more than once (first on line 1)" }] });
  assert.match(text(find(bad, (e) => e.attrs["data-role"] === "list-check-summary")), /✗ 3 file name\(s\) listed, 1 can be used, 2 cannot/);
  const items = findAll(bad, (e) => e.attrs["data-role"] === "list-check-entry");
  assert.deepEqual(items.map((i) => i.attrs["data-ok"]), ["true", "false", "false"]);
  assert.match(text(items[1]), /line 2: gone\.csv — the file does not exist/);
});

test("M29 list check view: with many names the problems are shown first and the rest is summarised", () => {
  const entries = Array.from({ length: 30 }, (_, i) => ({ line: i + 1, name: `f${i}.csv`, ok: i !== 25, message: i === 25 ? "the file does not exist" : "" }));
  const v = listCheckView({ total: 30, usable: 29, blank_lines: 0, entries, truncated: false });
  const items = findAll(v, (e) => e.attrs["data-role"] === "list-check-entry");
  assert.equal(items.length, 12);
  assert.ok(items.some((i) => /f25\.csv/.test(text(i))), "the problem is among the shown names");
  assert.match(text(v), /Showing 12 of 30/);
});
