// M44: branch geometry and labels, Go To targets, and the Markdown used by the Documentation page.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { installDom, find, findAll, text } from "./dom_stub.js";
import * as W from "../../frontend/js/workflow_model.js";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const TYPES = W.byType(JSON.parse(execFileSync("python3", ["-c", "import json; from engine.workflow.catalog import catalogue; print(json.dumps(catalogue()))"], { cwd: root, env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" } })));
const sample = () => W.fromSpec(JSON.parse(readFileSync(path.join(root, "samples/m44_orchestration_test.json"), "utf8")));
const make = (type, config) => ({ id: "n", type, name: "n", x: 0, y: 0, config });
const covers = (m, a, b) => { const s = W.nodeSize(a, TYPES), t = W.nodeSize(b, TYPES); return a.x < b.x + t.w && b.x < a.x + s.w && a.y < b.y + t.h && b.y < a.y + s.h; };
const overlaps = (m) => m.nodes.flatMap((a, i) => m.nodes.slice(i + 1).filter((b) => covers(m, a, b)).map((b) => `${a.id}/${b.id}`));

test("all six components put their outputs on the right edge, inside the box height, never closer than a row", () => {
  for (const [type, config] of [["decision", {}], ["switch", { cases: [{ id: "c1", value: "a" }] }], ["parallel", { branches: 10 }], ["for_each", {}], ["while", {}], ["until", {}]]) {
    const n = make(type, config), size = W.nodeSize(n, TYPES), at = W.portsOf(n, TYPES).map((p) => W.portOffset(n, TYPES, p));
    assert.ok(at.every((p) => p.x === size.w && p.y > 0 && p.y < size.h), type);
    assert.ok(at.slice(1).every((p, i) => p.y - at[i].y === W.ROW_H), type);
  }
  assert.ok(W.nodeSize(make("parallel", { branches: 8 }), TYPES).h > W.nodeSize(make("parallel", { branches: 3 }), TYPES).h);
  assert.deepEqual(W.nodeSize(make("wait", {}), TYPES), { w: W.NODE_W, h: W.NODE_H });
});

test("output names", () => {
  const sw = make("switch", { cases: [{ id: "c1", value: "" }, { id: "c2", value: "high" }] });
  assert.deepEqual(W.portsOf(sw, TYPES).map((p) => W.portLabel(sw, p)), ["Case 1", "high", "Default"]);
  assert.deepEqual(["body", "done"].map((p) => W.portLabel(make("while", {}), p)), ["Loop", "Done"]);
  assert.equal(W.portLabel(make("parallel", {}), "b3"), "Branch 3");
});

test("an older, tighter layout is opened without covered steps, and Tidy keeps them apart", () => {
  const m = W.fromSpec({ nodes: [{ id: "d", type: "parallel", config: { branches: 6 } }, { id: "a", type: "wait" }, { id: "b", type: "wait" }],
    edges: [], layout: { d: { x: 0, y: 0 }, a: { x: 230, y: 0 }, b: { x: 0, y: 100 } } });
  assert.ok(overlaps(m).length);
  assert.equal(W.separate(m, TYPES), 2);
  assert.deepEqual(overlaps(m), []);
  assert.equal(W.separate(m, TYPES), 0);
  const big = sample();
  W.autoLayout(big, TYPES);
  assert.deepEqual(overlaps(big), []);
  assert.equal(W.separate(sample(), TYPES), 0, "the shipped test workflow needs no moving");
});

test("Go To offers every step but itself and Start, and marks steps of a loop body", () => {
  const list = W.jumpTargets(sample(), "goto");
  const ids = list.map((t) => t.node.id);
  assert.ok(ids.includes("load") && !ids.includes("goto") && !ids.includes("start"));
  assert.equal(list.find((t) => t.node.id === "w_step").allowed, false);
});

test("Markdown: headings, tables, lists, code and links become elements, and markup stays text", async () => {
  installDom();
  const { renderMarkdown } = await import("../../frontend/js/markdown.js");
  const box = document.createElement("div");
  for (const n of renderMarkdown("## A title\n\n| a | b |\n|---|---|\n| `x` | **y** |\n\n- one\n  more\n- [w](https://e.org)\n\n<img src=x>\n\n```\ncode\n```")) box.appendChild(n);
  assert.equal(find(box, (e) => e.tagName === "h3").attrs["data-anchor"], "a-title");
  assert.equal(findAll(box, (e) => e.tagName === "li").length, 2);
  assert.ok(find(box, (e) => e.tagName === "table") && find(box, (e) => e.tagName === "pre"));
  assert.ok(!find(box, (e) => e.tagName === "img") && text(box).includes("<img src=x>"));
});
