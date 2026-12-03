import test from "node:test";
import assert from "node:assert/strict";
import { installDom, byAttr, find, findAll, text } from "./dom_stub.js";

installDom();
const D = await import("../../frontend/js/delimiters.js");
const C = await import("../../frontend/js/connections.js");
const E = await import("../../frontend/js/endpoint.js");

test("the dropdown offers comma, pipe, tab, semicolon, colon, caret, tilde and custom, in that order", () => {
  assert.deepEqual(D.DELIMITER_PRESETS.map((p) => p[0]), ["comma", "pipe", "tab", "semicolon", "colon", "caret", "tilde"]);
  assert.deepEqual(D.DELIMITER_PRESETS.map((p) => p[2]), [",", "|", "\t", ";", ":", "^", "~"]);
  const box = D.delimiterInput(",", () => {});
  const opts = findAll(box, (e) => e.tagName === "option").map((o) => o.value);
  assert.deepEqual(opts, ["comma", "pipe", "tab", "semicolon", "colon", "caret", "tilde", "custom"]);
});

test("delimiterKey: presets by character, anything else is custom, empty is the comma", () => {
  assert.equal(D.delimiterKey("|"), "pipe"); assert.equal(D.delimiterKey("\t"), "tab"); assert.equal(D.delimiterKey(undefined), "comma");
  assert.equal(D.delimiterKey(""), "comma"); assert.equal(D.delimiterKey("#"), "custom");
});

test("delimiterProblem mirrors the server rules", () => {
  for (const ok of [",", "|", "\t", ";", ":", "^", "~", "#", " ", "§", undefined, ""]) assert.equal(D.delimiterProblem(ok), null, JSON.stringify(ok));
  for (const bad of ['"', "\n", "\r", "a", "Z", "7", "||", "ab"]) assert.ok(D.delimiterProblem(bad), JSON.stringify(bad));
});

test("choosing a preset passes its character on; the custom box appears only for Custom", () => {
  const got = [];
  const box = D.delimiterInput(",", (v) => got.push(v));
  const select = byAttr(box, "data-role", "delimiter-select"), custom = byAttr(box, "data-role", "delimiter-custom");
  assert.ok(custom.hasAttribute("hidden"));
  for (const [key, ch] of [["pipe", "|"], ["tab", "\t"], ["semicolon", ";"], ["colon", ":"], ["caret", "^"], ["tilde", "~"], ["comma", ","]]) {
    select.value = key; select.dispatch("change");
    assert.equal(got[got.length - 1], ch, key);
    assert.ok(custom.hasAttribute("hidden"), key);
  }
  select.value = "custom"; select.dispatch("change");
  assert.ok(!custom.hasAttribute("hidden"));
});

test("custom: a valid character is passed on, an invalid one shows a message and changes nothing", () => {
  const got = [];
  const box = D.delimiterInput("|", (v) => got.push(v));
  const select = byAttr(box, "data-role", "delimiter-select"), custom = byAttr(box, "data-role", "delimiter-custom"), note = byAttr(box, "data-role", "delimiter-problem");
  select.value = "custom"; select.dispatch("change");
  custom.value = "#"; custom.dispatch("input");
  assert.deepEqual(got, ["#"]); assert.equal(text(note), "");
  for (const bad of ['"', "a", ""]) { custom.value = bad; custom.dispatch("input"); assert.ok(text(note).length > 0, JSON.stringify(bad)); }
  assert.deepEqual(got, ["#"], "invalid input is never passed on");
});

test("a stored custom delimiter opens as Custom with its character; a stored preset opens as that preset", () => {
  const a = D.delimiterInput("#", () => {});
  assert.equal(byAttr(a, "data-role", "delimiter-select").value, "custom"); assert.equal(byAttr(a, "data-role", "delimiter-custom").value, "#");
  const b = D.delimiterInput("\t", () => {});
  assert.equal(byAttr(b, "data-role", "delimiter-select").value, "tab"); assert.ok(byAttr(b, "data-role", "delimiter-custom").hasAttribute("hidden"));
});

test("connection form rules: every option is accepted, a bad one is explained", () => {
  const base = { type: "file", category: "file", name: "Prod", directory: "" };
  for (const d of [",", "|", "\t", ";", ":", "^", "~", "#"]) assert.deepEqual(C.connectionProblems({ ...base, delimiter: d }), [], JSON.stringify(d));
  assert.ok(C.connectionProblems({ ...base, delimiter: "||" }).length);
  assert.ok(C.connectionProblems({ ...base, delimiter: '"' }).some((m) => /quot/i.test(m)));
  assert.equal(C.connectionBody({ ...base, delimiter: "|" }, { workspaceId: "w" }).delimiter, "|");
  assert.equal(C.connectionBody({ ...base, delimiter: "\t" }, { workspaceId: "w" }).delimiter, "\t");
});

test("a new file Source or Target starts with the delimiter of its connection", () => {
  const PIPE = { name: "ff_Pipe", type: "file", config: { directory: "", delimiter: "|" } };
  const src = { type: "source", config: {} }; E.selectConnection(src, PIPE);
  assert.equal(src.config.delimiter, "|");
  const tgt = { type: "target", config: {} }; E.selectConnection(tgt, PIPE);
  assert.equal(tgt.config.delimiter, "|");
  const plain = { type: "target", config: {} }; E.selectConnection(plain, { name: "ff_A", type: "file", config: { directory: "" } });
  assert.equal(plain.config.delimiter, ",");
  const kept = { type: "source", config: { path: "a.csv", delimiter: ";" } }; E.selectConnection(kept, PIPE);
  assert.equal(kept.config.delimiter, ";", "a delimiter the mapping already chose is not overwritten");
});
