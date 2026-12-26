// M45 AI Agent: conversation state.
import test from "node:test";
import assert from "node:assert/strict";
import * as L from "../../frontend/js/agent_logic.js";

test("only Builder is active", () => assert.deepEqual(L.MODULES.filter((m) => m.ready).map((m) => m.key), ["builder"]));
test("input validation", () => { assert.ok(L.inputProblem("  ")); assert.ok(L.inputProblem("x".repeat(L.MAX_INPUT + 1))); assert.equal(L.inputProblem("load"), null); });
test("damaged stored state starts fresh", () => { assert.deepEqual(L.restore("{oops"), L.newState()); assert.deepEqual(L.restore('{"messages":1}'), L.newState()); });
test("cancel keeps what was built and drops the proposal", () => {
  const s = L.newState();
  const plan = { mappings: [{ name: "a" }], sessions: [], workflows: [] };
  L.applyResult(s, { reply: "ok", plan, preview: [{ action: "create" }], ready: true });
  assert.ok(s.proposal.ready);
  L.applyBuild(s, { ok: true, plan, results: [] });
  L.applyResult(s, { reply: "more", plan: { ...plan, mappings: [...plan.mappings, { name: "b" }] }, preview: [{ action: "create" }] });
  L.discardProposal(s);
  assert.deepEqual(s.plan.mappings.map((m) => m.name), ["a"]);
  assert.equal(s.proposal, null);
});
test("a failed build keeps the proposal and reports the error", () => {
  const s = L.newState();
  L.applyResult(s, { reply: "ok", preview: [{ action: "create" }], ready: true });
  L.applyBuild(s, { ok: false, error: "Stopped at mapping a: no", results: [] });
  assert.ok(s.proposal);
  assert.equal(s.messages.at(-1).role, "error");
});
test("messages sent start with the user and leave errors out", () => {
  const s = L.newState();
  s.messages = [{ role: "assistant", text: "a" }, { role: "user", text: "u" }, { role: "error", text: "e" }];
  assert.deepEqual(L.wireMessages(s), [{ role: "user", content: "u" }]);
});
