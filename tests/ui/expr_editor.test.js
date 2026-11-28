import test from "node:test";
import assert from "node:assert/strict";
import { installDom } from "./dom_stub.js";
installDom();                                    // expr_editor.js imports the DOM helpers
const { portRegex, portProblem, interpretCheck, kindOf, isCalculated, hasDraft, newEditorState, insertAtCursor } = await import("../../frontend/js/expr_editor.js");

test("portRegex matches the engine's wording for one port, and only that port", () => {
  const re = portRegex("AMOUNT");
  for (const m of ["port AMOUNT: Unexpected end of expression", "output port 'AMOUNT' needs an expression", "port 'AMOUNT' is defined twice",
    "port AMOUNT uses unknown field 'X': add it as an input port", "port name 'AMOUNT' is not valid (letters)", "input port 'AMOUNT' is not an incoming field"]) assert.ok(re.test(m), m);
  for (const m of ["port AMOUNT2: bad", "port TOTAL_AMOUNT: bad", "port X uses 'AMOUNT' before it is defined: move 'AMOUNT' above it", "no output ports: tick Output"]) assert.ok(!re.test(m), m);
  assert.ok(portRegex("a.b").test("port a.b: x") && !portRegex("a.b").test("port aXb: x"), "names are matched literally");
});

test("interpretCheck: errors about the port fail; other ports' errors are only a note; an unready node cannot be checked", () => {
  const bad = interpretCheck({ errors: ["[n1] port V: Unexpected token ')'", "[n2] port V: elsewhere"], fields: { n1: null } }, "n1", "V");
  assert.deepEqual(bad, { ok: false, messages: ["port V: Unexpected token ')'"] });
  const note = interpretCheck({ errors: ["[n1] port W needs an expression"], fields: { n1: null } }, "n1", "V");
  assert.equal(note.ok, true); assert.match(note.notes[0], /\(1\)/);
  const clean = interpretCheck({ errors: [], fields: { n1: ["A"] } }, "n1", "V");
  assert.deepEqual(clean, { ok: true, messages: [], notes: [] });
  const unready = interpretCheck({ errors: ["[j1] needs an input on port 'left'"], fields: { j1: null, n1: null } }, "n1", "V");
  assert.equal(unready.ok, false); assert.equal(unready.pending, true); assert.match(unready.messages.join(" "), /needs an input on port 'left'/);
  assert.equal(interpretCheck({ errors: ["[n1] no output ports: tick Output on at least one port"], fields: { n1: null } }, "n1", "V").ok, true, "the node was analysed, this port is fine");
  assert.equal(interpretCheck(undefined, "n1", "V").ok, false);
});

test("portProblem keeps the M8 rules", () => {
  const ports = [{ name: "A", input: true, output: true }, { name: "A", output: true, expr: "1" }, { name: "", output: true, expr: "1" }, { name: "B", output: true }, { name: "C" }, { name: "Z", input: true }];
  const msg = (i, inc = ["A"]) => portProblem(ports, i, inc);
  assert.equal(msg(0), "Another port has this name."); assert.equal(msg(2), "Give the port a name."); assert.equal(msg(3), "This port needs an expression.");
  assert.equal(msg(4), "Tick Input, Output or Variable."); assert.equal(msg(5), "This is not an incoming field."); assert.equal(msg(5, []), "", "unknown incoming fields are not blamed");
});

test("kinds, drafts and the editor state", () => {
  assert.deepEqual(["x", { input: true }, { output: true }, { input: true, output: true }, { variable: true }, {}].slice(1).map(kindOf), ["input", "output", "pass-through", "variable", "unset"]);
  assert.equal(isCalculated({ output: true }), true); assert.equal(isCalculated({ input: true, output: true }), false); assert.equal(isCalculated({ variable: true }), true);
  const ed = newEditorState(), p = { name: "A", output: true, expr: "1" };
  assert.equal(hasDraft(ed, p), false); ed.drafts.set(p, "1"); assert.equal(hasDraft(ed, p), false, "an unchanged draft is not an edit"); ed.drafts.set(p, "2"); assert.equal(hasDraft(ed, p), true);
});

test("insertAtCursor inserts at the selection, keeps the rest, and moves the cursor inside the parentheses", () => {
  const el = { value: "A + B", selectionStart: 2, selectionEnd: 2, setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }, dispatchEvent() {}, focus() {} };
  insertAtCursor(el, "F()", 1); assert.equal(el.value, "A F()+ B"); assert.equal(el.selectionStart, 4);
  el.selectionStart = 0; el.selectionEnd = 1; insertAtCursor(el, "X"); assert.equal(el.value, "X F()+ B", "a selection is replaced, nothing else");
  assert.equal(insertAtCursor(null, "x"), false);
});
