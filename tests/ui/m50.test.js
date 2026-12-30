import test from "node:test";
import assert from "node:assert/strict";
import { summarize, copyName } from "../../frontend/js/mapplets_logic.js";

test("counts and duplicate names", () => {
  const m = { definition: { nodes: [{}, {}], inputs: [{ ports: [1, 2] }], outputs: [{ ports: [1] }] } };
  assert.deepEqual(summarize(m), { transformations: 2, inputs: 2, outputs: 1 });
  assert.equal(copyName("MP", ["MP", "MP_copy"]), "MP_copy2");
});

test("a dropped Mapplet is saved with its definition and mapped ports", async () => {
  const M = await import("../../frontend/js/model.js");
  const D = await import("../../frontend/js/mapplets_designer.js");
  const model = M.fromSpec({ spec_version: "1.0", nodes: [], edges: [] });
  const def = { inputs: [{ id: "in", ports: [{ name: "IN_EMAIL" }] }], outputs: [{ id: "out", ports: [] }] };
  const node = M.addNode(model, "mapplet");
  D.fillInstance(model, node, { name: "MP", version: 2, definition: def });
  D.matchByName(def.inputs[0].ports, ["email"], node.config.inputs.in);
  const spec = M.toSpec(model);
  assert.deepEqual(spec.nodes[0].config.inputs, { in: { IN_EMAIL: "email" } });
  assert.equal(spec.nodes[0].config.ref, "MP@2");
  assert.ok(spec.mapplets["MP@2"]);
});

test("a Mapplet with two groups has one canvas port per group", async () => {
  const M = await import("../../frontend/js/model.js");
  const D = await import("../../frontend/js/mapplets_designer.js");
  const model = M.fromSpec({ spec_version: "1.0", nodes: [], edges: [] });
  const g = (id) => ({ id, ports: [] });
  const node = M.addNode(model, "mapplet");
  D.fillInstance(model, node, { name: "T", version: 1, definition: { inputs: [g("cust"), g("orders")], outputs: [g("ok"), g("bad")] } });
  assert.deepEqual(M.inPortsOf(node).map((p) => p.name), ["cust", "orders"]);
  assert.deepEqual(M.outPortsOf(node), ["ok", "bad"]);
});
