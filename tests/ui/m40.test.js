// M40: the redesigned Normalizer panel. Behaviour that M36 did not have, and the faults of the old panel that M40 fixes.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { installDom, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/normalizer_logic.js");
const M = await import("../../frontend/js/model.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");
const { normalizerProperties } = await import("../../frontend/js/normalizer_ui.js");

const FIELDS = ["ID", "NAME", "SCORE_1", "SCORE_2", "SCORE_3"];
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);
const fire = (el, type) => el.dispatch(type, { target: el });
const type = (el, v) => { el.value = v; fire(el, "input"); };
const tick = (el, on) => { el.checked = on; fire(el, "change"); };
const click = (el) => el.dispatch("click");
const group = () => ({ name: "SCORE", output: "SCORE", type: "auto", enabled: true, columns: [1, 2, 3].map((i) => ({ column: `SCORE_${i}`, occurrence: i, enabled: true })) });
const make = (config, extra = {}) => {
  const state = { fields: FIELDS, hooks: [], messages: [] };
  const n = { id: "nrm1", type: "normalizer", config: { ...L.normalizerDefaults(), ...config } };
  const ctx = { touch() {}, fields: () => state.fields, onFields: (f) => state.hooks.push(f), incomingTypes: () => ({}), engineMessages: () => state.messages, ...extra };
  return { n, ctx, state, root: normalizerProperties(n, ctx) };
};

test("sections collapse and expand, and stay closed when the panel is drawn again", () => {
  const { n, ctx, root } = make({ groups: [group()] });
  const toggle = action(root, "normalizer-toggle").find((b) => b.attrs["data-section"] === "output");
  const body = () => toggle.parentNode.children[1];
  assert.equal(toggle.attrs["aria-expanded"], "true");
  click(toggle);
  assert.equal(toggle.attrs["aria-expanded"], "false");
  assert.equal(body().hidden, true);
  const again = normalizerProperties(n, ctx);
  assert.equal(action(again, "normalizer-toggle").find((b) => b.attrs["data-section"] === "output").attrs["aria-expanded"], "false");
});

test("the name boxes of the generated fields are not rebuilt while typing (M39 lost the focus after one letter)", () => {
  const { n, root } = make({ groups: [group()] });
  for (const r of ["normalizer-occurrence-field", "normalizer-group-field", "normalizer-source-field"]) {
    const box = role(root, r)[0];
    type(box, "X_" + r.length);
    assert.equal(role(root, r)[0], box, r);
  }
  assert.ok(role(root, "normalizer-output-row").some((x) => x.attrs["data-column"] === n.config.occurrence_field));
});

test("an engine answer with the same upstream fields does not rebuild the group boxes; changed fields do", () => {
  const { root, state } = make({ groups: [group()] });
  const box = role(root, "normalizer-group-name")[0];
  state.hooks.forEach((f) => f());
  assert.equal(role(root, "normalizer-group-name")[0], box);
  state.fields = [...FIELDS, "EXTRA"];
  state.hooks.forEach((f) => f());
  assert.notEqual(role(root, "normalizer-group-name")[0], box);
  assert.equal(role(root, "normalizer-input-row").length, 6);
});

test("a new column takes a free occurrence number after one was removed", () => {
  const { n, root } = make({ groups: [group()] });
  click(action(root, "normalizer-column-remove")[0]);
  click(action(root, "normalizer-column-add")[0]);
  assert.deepEqual(n.config.groups[0].columns.map((c) => c.occurrence), [2, 3, 4]);
  assert.equal(L.nextOccurrence([]), 1);
  assert.equal(L.nextOccurrence([{ column: "a" }, { column: "b", occurrence: "9" }]), 10);
});

test("moving a row keeps its occurrence number; the panel says so and can number by row order", () => {
  const { n, root } = make({ groups: [group()] });
  assert.equal(role(root, "normalizer-order-hint")[0].hidden, true);
  click(action(root, "normalizer-column-down")[0]);
  assert.deepEqual(n.config.groups[0].columns.map((c) => `${c.column}:${c.occurrence}`), ["SCORE_2:2", "SCORE_1:1", "SCORE_3:3"]);
  assert.equal(role(root, "normalizer-order-hint")[0].hidden, false);
  click(action(root, "normalizer-renumber")[0]);
  assert.deepEqual(n.config.groups[0].columns.map((c) => `${c.column}:${c.occurrence}`), ["SCORE_2:1", "SCORE_1:2", "SCORE_3:3"]);
});

test("a column that starts repeating again leaves the kept list (M39 left an error nothing could clear)", () => {
  const { n, root } = make({ groups: [group()] });
  tick(role(root, "normalizer-column-enabled")[2], false);
  tick(role(root, "normalizer-keep")[1], false);
  assert.deepEqual(n.config.keep, ["ID", "SCORE_3"]);
  tick(role(root, "normalizer-column-enabled")[2], true);
  assert.deepEqual(n.config.keep, ["ID"]);
});

test("a saved mapping with a bad kept list shows it and lets the user remove the entry", () => {
  const { n, root } = make({ groups: [group()], keep: ["ID", "GONE", "SCORE_1"] });
  assert.equal(role(root, "normalizer-input-row").length, 6, "the vanished field gets its own row");
  assert.equal(action(root, "normalizer-unkeep").length, 2);
  assert.deepEqual(n.config.keep, ["ID", "GONE", "SCORE_1"], "opening the panel changes nothing");
  click(action(root, "normalizer-unkeep")[0]);
  click(action(root, "normalizer-unkeep")[0]);
  assert.deepEqual(n.config.keep, ["ID"]);
});

test("removing a group asks first; cancelling keeps it; an empty group goes at once", () => {
  const { n, root } = make({ groups: [group()] });
  click(action(root, "normalizer-group-remove")[0]);
  click(action(document.body, "cancel-remove")[0]);
  assert.equal(n.config.groups.length, 1);
  click(action(root, "normalizer-group-add")[0]);
  click(action(root, "normalizer-group-remove")[1]);
  assert.equal(n.config.groups.length, 1);
  assert.equal(action(document.body, "confirm-remove").length, 0);
});

test("output fields say which group and source columns feed them", () => {
  const cfg = { ...L.normalizerDefaults(), groups: [group()], source_field: "SRC" };
  const d = L.outputDetails(FIELDS, {}, cfg);
  assert.deepEqual(d.map((o) => [o.name, o.kind, o.groups.join(), o.sources.join()]), [
    ["ID", "kept", "", "ID"], ["NAME", "kept", "", "NAME"], ["SCORE", "value", "SCORE", "SCORE_1,SCORE_2,SCORE_3"], ["SRC", "source", "", ""], ["OCCURRENCE", "occurrence", "", ""]]);
});

test("each problem is shown in its own section, with a count on the section header", () => {
  const { root } = make({ groups: [{ name: "SCORE", output: "ID", type: "auto", enabled: true, columns: [{ column: "NOPE" }] }] });
  const where = (s) => text(role(root, "normalizer-problems").find((u) => u.attrs["data-section"] === s));
  assert.match(where("group:0"), /NOPE/);
  assert.match(where("output"), /used twice/);
  assert.equal(where("general"), "");
  assert.match(text(role(root, "normalizer-groups-card")[0]), /1 problem/);
});

test("a name the model would refuse is said while it is typed", () => {
  const model = M.fromSpec({ nodes: [{ id: "nrm1", type: "normalizer", config: {} }, { id: "other", type: "filter", config: {} }], edges: [] });
  const idInput = document.createElement("input"); idInput.value = "nrm1";
  const { root } = make({ groups: [group()] }, { idInput, nameProblem: (v) => M.renameProblem(model, "nrm1", v) });
  const err = role(root, "normalizer-name-error")[0];
  type(idInput, "other");
  assert.match(text(err), /already used/);
  type(idInput, "1bad");
  assert.equal(err.hidden, false);
  type(idInput, "NRM_SCORE");
  assert.equal(err.hidden, true);
});

test("the shipped M40 template is exactly the shipped M40 sample mapping, and saving keeps every Normalizer setting", () => {
  const spec = JSON.parse(fs.readFileSync(new URL("../../samples/m40_normalizer_test_mapping.json", import.meta.url), "utf8"));
  assert.deepEqual(TEMPLATES.normalizer_m40_sample.spec, spec);
  const again = M.toSpec(M.fromSpec(structuredClone(spec)));
  assert.deepEqual(again.nodes.filter((n) => n.type === "normalizer"), spec.nodes.filter((n) => n.type === "normalizer"));
});
