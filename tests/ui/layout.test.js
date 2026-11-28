import test from "node:test";
import assert from "node:assert/strict";
import { clampRatio, ratioFromPointer, loadRatio, saveRatio, SPLIT } from "../../frontend/js/layout.js";
import { installDom } from "./dom_stub.js";
installDom();                                    // explorer.js imports the DOM helpers
const { buildTree, folderChain } = await import("../../frontend/js/explorer.js");

test("clampRatio keeps the panel between its limits and repairs junk", () => {
  assert.equal(clampRatio(0.5), 0.5); assert.equal(clampRatio(0), SPLIT.min); assert.equal(clampRatio(5), SPLIT.max);
  assert.equal(clampRatio("0.3"), 0.3); assert.equal(clampRatio("x"), SPLIT.fallback); assert.equal(clampRatio(undefined), SPLIT.fallback);
});

test("ratioFromPointer measures the panel as the share below the pointer", () => {
  const rect = { top: 100, height: 400 };
  assert.equal(ratioFromPointer(300, rect), 0.5);
  assert.equal(ratioFromPointer(100, rect), SPLIT.max); assert.equal(ratioFromPointer(500, rect), SPLIT.min);
  assert.equal(ratioFromPointer(300, { top: 0, height: 0 }), SPLIT.fallback);
});

test("saved ratio survives a round trip, and broken storage never throws", () => {
  const store = {};
  globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
  assert.equal(loadRatio(), SPLIT.fallback); saveRatio(0.55); assert.equal(loadRatio(), 0.55); saveRatio(9); assert.equal(loadRatio(), SPLIT.max);
  globalThis.localStorage = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
  assert.equal(loadRatio(), SPLIT.fallback); saveRatio(0.5);
  delete globalThis.localStorage;
});

const folders = [{ id: "a", parent_id: null, name: "Zeta" }, { id: "b", parent_id: "a", name: "Inner" }, { id: "c", parent_id: "gone", name: "Orphan" }];
const maps = [{ id: "1", folder_id: null, name: "root map" }, { id: "2", folder_id: "b", name: "deep" }, { id: "3", folder_id: "nope", name: "lost" }, { id: "4", folder_id: "a", name: "Alpha" }];

test("buildTree nests mappings under folders and surfaces orphans at the top", () => {
  const t = buildTree(folders, maps);
  assert.deepEqual(t.folders.map((f) => f.id), ["c", "a"], "sorted by name; the orphan folder is top-level");
  assert.deepEqual(t.mappings.map((m) => m.id), ["3", "1"]);
  const a = t.folders.find((f) => f.id === "a");
  assert.deepEqual(a.folders.map((f) => f.id), ["b"]); assert.deepEqual(a.mappings.map((m) => m.id), ["4"]);
  assert.deepEqual(a.folders[0].mappings.map((m) => m.id), ["2"]);
});

test("folderChain lists the folders above a mapping, outermost first", () => {
  assert.deepEqual(folderChain(folders, maps, "2"), ["a", "b"]);
  assert.deepEqual(folderChain(folders, maps, "1"), []); assert.deepEqual(folderChain(folders, maps, "missing"), []);
  assert.deepEqual(folderChain([{ id: "x", parent_id: "y", name: "x" }, { id: "y", parent_id: "x", name: "y" }], [{ id: "m", folder_id: "x" }], "m").length, 2, "a cycle cannot loop forever");
});
