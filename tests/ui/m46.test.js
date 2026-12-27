import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import * as L from "../../frontend/js/workbench_logic.js";

test("M46 language by file name", () => {
  assert.equal(L.languageFor("a.PY"), "python");
  assert.equal(L.languageFor("a.yml"), "yaml");
  assert.equal(L.languageFor(".env.example"), "properties");
  assert.equal(L.languageFor("README"), "text");
});
test("M46 tabs: dirty state and names", () => {
  assert.equal(L.isDirty({ text: "a", saved: "a" }), false);
  assert.equal(L.isDirty({ text: "b", saved: "a" }), true);
  assert.equal(L.nextName([{ name: "Query 1" }, { name: "Query 3" }]), "Query 2");
});
test("M46 cursor offsets count characters and line endings survive editing", () => {
  assert.equal(L.codePointOffset("a😀b", 3), 2);
  const src = "a\r\nb\r\n";
  assert.equal(L.fromEditor(L.toEditor(src), L.lineEnding(src)), src);
});
test("M46 CSV preview parsing", () => {
  assert.deepEqual(L.parseCsv('a,b\n"x, y","he said ""hi"""\n\n'), [["a", "b"], ["x, y", 'he said "hi"'], [""]]);
  assert.equal(L.parseCsv("1\n2\n3\n", ",", 2).length, 2);
});
test("M46 JSON format keeps every value as written", () => {
  assert.equal(L.formatJson('{"a":12345678901234567890,"b":[],"c":"{,}"}'), '{\n  "a": 12345678901234567890,\n  "b": [],\n  "c": "{,}"\n}\n');
  assert.throws(() => L.formatJson("{a}"));
});
test("M46 paths, names, sorting and copy", () => {
  assert.equal(L.joinPath("", "a"), "a");
  assert.equal(L.parentOf("a/b/c"), "a/b");
  assert.ok(L.nameProblem("a/b"));
  assert.equal(L.nameProblem("a.txt"), null);
  const e = [{ type: "file", name: "b", size: 1 }, { type: "folder", name: "z" }, { type: "file", name: "a", size: 9 }];
  assert.deepEqual(L.sortEntries(e, "size", true).map((x) => x.name), ["z", "a", "b"]);
  assert.equal(L.cellsToText([[1, null], ["a\tb", 2]], 1, 0, 1, 0), "1\t\na b\t2");
});
test("M46 routes and navigation are added and nothing was removed", () => {
  const app = readFileSync(new URL("../../frontend/js/app.js", import.meta.url), "utf-8");
  for (const key of ["projects", "agent", "connections", "sql", "files", "runs", "lineage", "docs"]) assert.match(app, new RegExp(`key: "${key}"`));
  for (const page of ["sqlPage", "filesPage", "designerPage", "workflowPage", "agentPage"]) assert.ok(app.includes(page));
});
