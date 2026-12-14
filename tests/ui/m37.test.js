// M37: the Sequence Generator in the browser code: pure rules (sequence_logic.js), the model (model.js), type propagation (types.js) and the panel
// (sequence_ui.js). Runs in Node with the DOM stand-in. Where the browser code mirrors the engine (datatype ranges, messages, output columns, datatypes) the
// engine itself (python3) is asked, so the two cannot drift apart. Real-browser checks: tests/browser/m37_ui.mjs.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { installDom, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/sequence_logic.js");
const M = await import("../../frontend/js/model.js");
const T = await import("../../frontend/js/types.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { hasIcon } = await import("../../frontend/js/components.js");
const { sequenceProperties } = await import("../../frontend/js/sequence_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");

const ROOT = new URL("../..", import.meta.url);
const SAMPLE = new URL("../../samples/m37_sequence_generator_test.json", import.meta.url);
const THEME = new URL("../../frontend/css/theme.css", import.meta.url);
const SPEC = JSON.parse(fs.readFileSync(SAMPLE, "utf8"));
const FIELDS = ["ORDER_ID", "CUSTOMER"];
const TYPES = { ORDER_ID: "integer", CUSTOMER: "string" };
const py = (code) => JSON.parse(execFileSync("python3", ["-c", code], { cwd: ROOT, encoding: "utf8" }));
function makeCtx(over = {}) {
  const state = { touched: 0 };
  const ctx = { touch: () => { state.touched++; }, fields: () => FIELDS, onFields: () => {}, incomingTypes: () => TYPES, engineMessages: () => [], lastStats: () => null, lookupMeta: () => null, ...over };
  return { ctx, state };
}
const node = (config) => ({ id: "seq1", type: "sequence_generator", config });
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const type = (el, value) => { el.value = value; el.dispatch("input", { target: el }); };
const pick = (el, value) => { el.value = value; el.dispatch("change", { target: el }); };
const tick = (el, on) => { el.checked = on; el.dispatch("change", { target: el }); };
const engineProblems = (cfg, fields = FIELDS) => py(`import json;from engine.ops_sequence import SequenceGeneratorOp as S;from engine.ops import SpecError
op=S('seq1',json.loads(${JSON.stringify(JSON.stringify(cfg))}),{'params':{},'data_root':'.'})
try:
    op.out_fields(${JSON.stringify(fields)});print(json.dumps([]))
except SpecError as e: print(json.dumps(e.messages))`);

test("Sequence Generator is in the palette (alphabetical, Transformations) with its own icon, one input and one output", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.indexOf("row_existence") < types.indexOf("sequence_generator") && types.indexOf("sequence_generator") < types.indexOf("sorter"));
  assert.equal(M.typeInfo("sequence_generator").label, "Sequence Generator");
  assert.ok(NODE_LOOK.sequence_generator && hasIcon(NODE_LOOK.sequence_generator[1]));
  assert.deepEqual(M.inPortsOf("sequence_generator"), M.inPortsOf("filter"));
  assert.equal(M.outPortsOf("sequence_generator").length, 1);
  assert.notEqual(NODE_LOOK.sequence_generator[1], NODE_LOOK.surrogate_key[1]);
});

test("a new node starts with the defaults of the brief (1, 1, no end, no cycle, BIGINT) and they equal the engine's", () => {
  const d = M.typeInfo("sequence_generator").defaults();
  assert.deepEqual(d, { start_value: 1, increment_by: 1, cycle: false, data_type: "bigint", scope: "execution", nextval_field: "NEXTVAL", currval_field: "CURRVAL" });
  assert.deepEqual(engineProblems({}), []);
  const e = py("import json;from engine.ops_sequence import SequenceGeneratorOp as S;op=S('q',{},{});op.out_fields(['A']);s=op.spec;print(json.dumps([s.start,s.increment,s.end,s.cycle,s.data_type,op.scope,op.nv,op.cv]))");
  assert.deepEqual(e, [1, 1, null, false, "bigint", "execution", "NEXTVAL", "CURRVAL"]);
});

test("datatype ranges are the engine's", () => {
  const e = py("import json;from engine.sequence_state import type_range;print(json.dumps({t:[str(type_range(t)[0]),str(type_range(t)[1]),type_range(t)[2]] for t in ('smallint','integer','bigint','decimal')}))");
  for (const t of ["smallint", "integer", "bigint", "decimal"]) {
    const r = L.rangeOf(t);
    assert.deepEqual([String(r[0]), String(r[1])], [e[t][0], e[t][1]], t);
    assert.equal(L.outputType({ data_type: t }), e[t][2]);
  }
  assert.deepEqual(L.DATA_TYPES.map(([k]) => k), py("import json;from engine.ops_sequence import DATA_TYPE_NAMES as D;print(json.dumps(list(D)))"));
  assert.deepEqual(L.SCOPES.map(([k]) => k), py("import json;from engine.sequence_state import SCOPES;print(json.dumps(list(SCOPES)))"));
  assert.equal(L.rangeOf("decimal", 3)[2], "DECIMAL(3,0)");
  assert.equal(L.rangeOf("decimal", 39), null);
});

test("cleaning: numbers typed as text become numbers, defaults are not noise, the empty CURRVAL name is kept, unused settings are dropped", () => {
  const c = M.cleanConfig("sequence_generator", { ...L.sequenceDefaults(), start_value: " 1000 ", increment_by: "10", end_value: "", precision: 5, block_size: 50, cycle: false, description: " ", sequence_name: " keys " });
  assert.equal(c.start_value, 1000); assert.equal(c.increment_by, 10);
  for (const gone of ["end_value", "precision", "block_size", "cycle", "description"]) assert.ok(!(gone in c), gone);
  assert.equal(c.sequence_name, "keys");
  const none = M.cleanConfig("sequence_generator", { ...L.sequenceDefaults(), currval_field: "" });
  assert.equal(none.currval_field, "", "empty = no CURRVAL column");
  const per = M.cleanConfig("sequence_generator", { ...L.sequenceDefaults(), scope: "persistent", block_size: "250", sequence_name: "k" });
  assert.equal(per.block_size, 250);
  const dec = M.cleanConfig("sequence_generator", { ...L.sequenceDefaults(), data_type: "decimal", precision: "12", end_value: "99", cycle: true });
  assert.deepEqual([dec.precision, dec.end_value, dec.cycle], [12, 99, true]);
});

test("zero is a real value: Start Value 0 and End Value 0 are saved", () => {
  const c = M.cleanConfig("sequence_generator", { ...L.sequenceDefaults(), start_value: 0, increment_by: -1, end_value: 0 });
  assert.deepEqual([c.start_value, c.end_value], [0, 0]);
});

test("one-line summary on the canvas", () => {
  assert.equal(M.summary(node({ start_value: 1000, increment_by: 10 })), "from 1,000 · step +10");
  assert.equal(M.summary(node({ start_value: 100, increment_by: -10, end_value: 0, cycle: true })), "from 100 · step -10 · to 0 cycle");
  assert.match(M.summary(node({ start_value: 1, increment_by: 1, scope: "persistent" })), /persistent/);
});

test("output columns and datatypes: names, order and datatypes equal the engine's", () => {
  const cfgs = [{}, { data_type: "decimal" }, { data_type: "integer", nextval_field: "KEY", currval_field: "" }, { nextval_field: "A1", currval_field: "A2", data_type: "smallint" }];
  for (const cfg of cfgs) {
    const e = py(`import json;from engine.spec import build_plan
spec={'spec_version':'1.0','nodes':[{'id':'s','type':'csv_source','config':{'path':'source_files/m37_sequence_orders.csv','schema':{'ORDER_ID':'integer'}}},{'id':'q','type':'sequence_generator','config':${JSON.stringify(cfg)}},{'id':'t','type':'csv_target','config':{'path':'target_files/x.csv','strategy':'truncate_load','confirm_truncate':True}}],'edges':[{'from':'s.out','to':'q.in'},{'from':'q.out','to':'t.in'}]}
p=build_plan(spec,'samples');print(json.dumps({'f':p.fields['q'],'t':p.types['q'],'in':p.fields['s'],'it':p.types['s']}))`);
    const cols = L.outputColumns(e.in, e.it, { ...L.sequenceDefaults(), ...cfg });
    assert.deepEqual(cols.map((c) => c.name), e.f, JSON.stringify(cfg));
    assert.deepEqual(Object.fromEntries(cols.filter((c) => c.type).map((c) => [c.name, c.type])), e.t, JSON.stringify(cfg));
    const model = { nodes: [{ id: "s", type: "csv_source", config: {} }, { id: "q", type: "sequence_generator", config: { ...L.sequenceDefaults(), ...cfg } }], edges: [{ from: "s", to: "q", port: "in" }] };
    const got = T.nodeOutputTypes(model, "q", { s: e.in, q: e.f }, {});
    for (const n of cols.filter((x) => x.kind !== "kept").map((x) => x.name)) assert.equal(got[n], e.t[n], `types.js ${n} ${JSON.stringify(cfg)}`);
  }
});

test("local checks use the engine's words", () => {
  const cases = [
    [{ start_value: "abc" }, "Start Value must be a whole number"], [{ start_value: 1.5 }, "Start Value must be a whole number"],
    [{ increment_by: 0 }, "Increment By cannot be 0"], [{ increment_by: 0.5 }, "Increment By must be a whole number"],
    [{ start_value: 10, end_value: 5 }, "End Value 5 is below Start Value 10"], [{ start_value: 5, increment_by: -1, end_value: 10 }, "End Value 10 is above Start Value 5"],
    [{ data_type: "smallint", start_value: 40000 }, "outside the range of SMALLINT"], [{ data_type: "integer", end_value: 2 ** 31 }, "End Value 2147483648 is outside the range of INTEGER"],
    [{ data_type: "integer", increment_by: 2 ** 40 }, "larger than the whole range of INTEGER"],
    [{ data_type: "float" }, "Data Type 'float' is not supported"], [{ data_type: "decimal", precision: 0 }, "Precision must be a whole number from 1 to 38"],
    [{ precision: 10 }, "Precision only applies to the DECIMAL data type"], [{ cycle: true }, "Cycle needs an End Value"],
    [{ scope: "global" }, "Sequence Scope 'global' is not supported"], [{ scope: "persistent", block_size: 0, sequence_name: "k" }, "Block Size must be a whole number from 1"],
    [{ sequence_name: "1bad" }, "Sequence Name '1bad' is not valid"], [{ nextval_field: "1X" }, "NEXTVAL output name '1X' is not valid"],
    [{ currval_field: "A B" }, "CURRVAL output name 'A B' is not valid"], [{ nextval_field: "K", currval_field: "k" }, "cannot both be called"],
    [{ nextval_field: "order_id" }, "same name as an incoming field"],
  ];
  for (const [cfg, wanted] of cases) {
    const full = { ...L.sequenceDefaults(), ...cfg };
    assert.ok(L.localProblems(full, FIELDS).some((m) => m.includes(wanted)), `browser: ${wanted} / ${JSON.stringify(L.localProblems(full, FIELDS))}`);
    assert.ok(engineProblems(cfg).some((m) => m.includes(wanted)), `engine: ${wanted}`);
  }
  assert.deepEqual(L.localProblems(L.sequenceDefaults(), FIELDS), []);
  assert.deepEqual(L.localProblems({ ...L.sequenceDefaults(), start_value: 5, end_value: 5 }, FIELDS), []);
});

test("a persistent sequence needs a name; numbers beyond what a browser holds exactly are refused, not rounded", () => {
  assert.ok(L.localProblems({ ...L.sequenceDefaults(), scope: "persistent" }, FIELDS).some((m) => m.includes("needs a Sequence Name")));
  assert.ok(L.localProblems({ ...L.sequenceDefaults(), start_value: 9007199254740993 * 2 }, FIELDS).some((m) => m.includes("larger than the designer can hold exactly")));
});

test("the shipped template is exactly the shipped sample mapping", () => {
  assert.deepEqual(TEMPLATES.sequence_sample.spec, SPEC);
});

test("save / load: a mapping with Sequence Generators survives toSpec(fromSpec()) unchanged", () => {
  const again = M.toSpec(M.fromSpec(structuredClone(SPEC)));
  assert.deepEqual(again.nodes.filter((n) => n.type === "sequence_generator"), SPEC.nodes.filter((n) => n.type === "sequence_generator"));
  assert.deepEqual(again.edges, SPEC.edges);
});

test("save / load keeps every setting, the port names and the empty CURRVAL name", () => {
  const cfg = { sequence_name: "order_key", description: "x", start_value: -5, increment_by: -2, end_value: -99, cycle: true, data_type: "decimal", precision: 12, scope: "persistent", block_size: 20, nextval_field: "KEY", currval_field: "" };
  const spec = { spec_version: "1.0", nodes: [{ id: "s", type: "csv_source", config: { path: "a.csv" } }, { id: "q", type: "sequence_generator", config: cfg }], edges: [{ from: "s.out", to: "q.in" }] };
  const again = M.toSpec(M.fromSpec(structuredClone(spec)));
  assert.deepEqual(again.nodes.find((n) => n.id === "q").config, cfg);
});

// ---- the panel
test("the panel has the sections of the brief; the type is read-only; NEXTVAL and CURRVAL are shown with the sequence datatype", () => {
  const { ctx } = makeCtx();
  const root = sequenceProperties(node(L.sequenceDefaults()), ctx);
  for (const r of ["sequence-general-card", "sequence-config-card", "sequence-ports-card", "sequence-info-card"]) assert.equal(role(root, r).length, 1, r);
  assert.ok("disabled" in role(root, "sequence-type")[0].attrs);
  assert.deepEqual(role(root, "sequence-input-row").map((e) => e.attrs["data-column"]), FIELDS);
  assert.deepEqual(role(root, "sequence-output-row").map((e) => e.attrs["data-port"]), ["NEXTVAL", "CURRVAL"]);
  assert.match(text(role(root, "sequence-nextval-type")[0]), /integer · BIGINT/);
  assert.equal(role(root, "sequence-problems")[0].hidden, true);
});

test("panel: every control writes to the config, touches the node and validates", () => {
  const { ctx, state } = makeCtx();
  const c = L.sequenceDefaults();
  const root = sequenceProperties(node(c), ctx);
  type(role(root, "sequence-start")[0], "1000"); type(role(root, "sequence-increment")[0], "10"); type(role(root, "sequence-end")[0], "2000");
  assert.deepEqual([c.start_value, c.increment_by, c.end_value], ["1000", "10", "2000"]);
  assert.ok(state.touched >= 3);
  tick(role(root, "sequence-cycle")[0], true); assert.equal(c.cycle, true);
  pick(role(root, "sequence-datatype")[0], "decimal");
  assert.equal(c.data_type, "decimal"); assert.equal(role(root, "sequence-precision").length, 1, "precision appears for DECIMAL");
  assert.match(text(role(root, "sequence-nextval-type")[0]), /decimal/);
  pick(role(root, "sequence-datatype")[0], "integer");
  assert.equal(role(root, "sequence-precision").length, 0); assert.equal(c.precision, undefined);
  pick(role(root, "sequence-scope")[0], "persistent");
  assert.equal(role(root, "sequence-block").length, 1, "block size appears for a persistent sequence");
  assert.match(text(role(root, "sequence-problems")[0]), /needs a Sequence Name/);
  type(role(root, "sequence-sequence-name")[0], "order_key");
  assert.equal(role(root, "sequence-problems")[0].hidden, true);
  type(role(root, "sequence-increment")[0], "0");
  assert.match(text(role(root, "sequence-problems")[0]), /Increment By cannot be 0/);
  assert.equal(role(root, "sequence-problems")[0].hidden, false);
});

test("panel: output names are editable, CURRVAL can be switched off and on again with its name restored", () => {
  const { ctx } = makeCtx();
  const c = L.sequenceDefaults();
  const root = sequenceProperties(node(c), ctx);
  type(role(root, "sequence-nextval-name")[0], "ROW_KEY"); assert.equal(c.nextval_field, "ROW_KEY");
  assert.equal(role(root, "sequence-nextval-name")[0], role(root, "sequence-nextval-name")[0], "the box is not replaced while typing");
  type(role(root, "sequence-currval-name")[0], "LAST_KEY");
  tick(role(root, "sequence-currval-enabled")[0], false); assert.equal(c.currval_field, "");
  assert.ok("disabled" in role(root, "sequence-currval-name")[0].attrs);
  tick(role(root, "sequence-currval-enabled")[0], true); assert.equal(c.currval_field, "LAST_KEY");
  assert.ok(!("_currval_keep" in c));
  type(role(root, "sequence-nextval-name")[0], "ORDER_ID");
  assert.match(text(role(root, "sequence-problems")[0]), /same name as an incoming field/);
});

test("panel: runtime values are not shown before a run, and are labelled as the last run afterwards", () => {
  const c = L.sequenceDefaults();
  let root = sequenceProperties(node(c), makeCtx().ctx);
  assert.equal(role(root, "sequence-info-none").length, 1);
  assert.equal(role(root, "sequence-info-current").length, 0, "no current / next value without a run");
  assert.match(text(role(root, "sequence-info-saved")[0]), /Configured \(saved settings\)/);
  assert.equal(text(role(root, "sequence-info-end")[0]).includes("Unlimited"), true);
  const details = { sequence_name: "seq1", scope: "execution", values_generated: 12, first_value: 1000, last_value: 1110, next_value: 1120, status: "completed", cycles_completed: 0 };
  root = sequenceProperties(node(c), makeCtx({ lastStats: () => ({ details }) }).ctx);
  assert.match(text(role(root, "sequence-info-run")[0]), /Last run \(runtime, not a setting\)/);
  assert.match(text(role(root, "sequence-info-current")[0]), /1,110/);
  assert.match(text(role(root, "sequence-info-next")[0]), /1,120/);
  assert.match(text(role(root, "sequence-info-status")[0]), /Completed/);
  root = sequenceProperties(node(c), makeCtx({ lastStats: () => ({ details: { ...details, values_generated: 5, last_value: 5, next_value: null, status: "end_value_reached" } }) }).ctx);
  assert.match(text(role(root, "sequence-info-next")[0]), /sequence spent/);
});

test("panel: the stored position of a persistent sequence is its own block, read-only", () => {
  const c = { ...L.sequenceDefaults(), scope: "persistent", sequence_name: "k" };
  const show = (meta) => sequenceProperties(node(c), makeCtx({ lookupMeta: () => meta }).ctx);
  assert.match(text(role(show({ stored: false }), "sequence-info-not-stored")[0]), /not been used yet/);
  const r = show({ stored: true, stored_next: 1120, stored_cycles: 2, stored_updated: "2026-01-01T00:00:00Z", definition_matches: true });
  assert.match(text(role(r, "sequence-info-stored-next")[0]), /1,120/);
  assert.equal(role(r, "sequence-info-mismatch").length, 0);
  assert.equal(role(show({ stored: true, stored_next: 1, stored_cycles: 0, definition_matches: false }), "sequence-info-mismatch").length, 1);
  assert.match(text(role(show({ state_error: "cannot be read" }), "sequence-info-state-error")[0]), /cannot be read/);
  assert.equal(role(sequenceProperties(node(L.sequenceDefaults()), makeCtx().ctx), "sequence-info-stored").length, 0, "execution scope has no stored block");
});

test("panel: the engine's own messages are shown", () => {
  const root = sequenceProperties(node(L.sequenceDefaults()), makeCtx({ engineMessages: () => ["[seq1] persistent sequence 'k' already exists with a different definition (increment_by: stored 10, configured 5)."] }).ctx);
  assert.match(text(role(root, "sequence-problems")[0]), /already exists with a different definition/);
});

test("CSS: every class of the panel is scoped with seq-", () => {
  const css = fs.readFileSync(THEME, "utf8");
  const block = css.slice(css.indexOf("M37: Sequence Generator properties"), css.indexOf("M36: Normalizer properties"));
  const classes = [...block.matchAll(/^\.([a-z][\w-]*)/gm)].map((m) => m[1]);
  assert.ok(classes.length > 10);
  assert.ok(classes.every((k) => k === "seq" || k.startsWith("seq-")), classes.filter((k) => !k.startsWith("seq")).join(","));
});
