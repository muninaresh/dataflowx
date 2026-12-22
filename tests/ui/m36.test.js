// M36: the Normalizer transformation in the browser code: pure rules (normalizer_logic.js), the model (model.js), type propagation (types.js) and the
// panel (normalizer_ui.js). Runs in Node with the DOM stand-in; no server, no network. Where the browser code mirrors the engine (lists of choices,
// output columns, messages) the engine itself (python3) is asked, so the two cannot drift apart. Real-browser checks: tests/browser/m36_ui.mjs.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { installDom, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/normalizer_logic.js");
const M = await import("../../frontend/js/model.js");
const T = await import("../../frontend/js/types.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { normalizerProperties } = await import("../../frontend/js/normalizer_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");

const ROOT = new URL("../..", import.meta.url);
const SAMPLE = new URL("../../samples/m36_normalizer_test_mapping.json", import.meta.url);
const THEME = new URL("../../frontend/css/theme.css", import.meta.url);
const FIELDS = ["EMP_ID", "EMP_NAME", "SKILL_1", "SKILL_2", "SKILL_3"];
const TYPES = { EMP_ID: "integer", EMP_NAME: "string", SKILL_1: "string", SKILL_2: "string", SKILL_3: "string" };
const py = (code) => JSON.parse(execFileSync("python3", ["-c", code], { cwd: ROOT, encoding: "utf8" }));
function makeCtx(fields = FIELDS, messages = [], types = TYPES) {
  const state = { touched: 0, hooks: [] };
  const ctx = { touch: () => { state.touched++; }, fields: () => fields, onFields: (fn) => state.hooks.push(fn), incomingTypes: () => types, engineMessages: () => messages };
  return { ctx, state };
}
const node = (config) => ({ id: "nrm1", type: "normalizer", config });
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);
const type = (el, value) => { el.value = value; el.dispatch("input", { target: el }); };
const pick = (el, value) => { el.value = value; el.dispatch("change", { target: el }); };
const tick = (el, on) => { el.checked = on; el.dispatch("change", { target: el }); };
const click = (el) => el.dispatch("click");
const skillGroup = () => ({ name: "SKILL", output: "SKILL", type: "auto", enabled: true, columns: [1, 2, 3].map((i) => ({ column: `SKILL_${i}`, occurrence: i, enabled: true })) });

test("Normalizer is in the palette (alphabetical, Transformations) with its own icon, one input and one output", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.indexOf("masking") < types.indexOf("normalizer") && types.indexOf("normalizer") < types.indexOf("pivot"));
  assert.ok(NODE_LOOK.normalizer);
  assert.equal(M.typeInfo("normalizer").label, "Normalizer");
  assert.deepEqual(M.inPortsOf("normalizer"), M.inPortsOf("filter"));
  assert.equal(M.outPortsOf("normalizer").length, 1);
  assert.notEqual(NODE_LOOK.normalizer[1], NODE_LOOK.unpivot[1], "its own glyph");
});

test("the lists of choices are the engine's (engine/ops_normalizer.py)", () => {
  const e = py("import json;from engine import ops_normalizer as n;print(json.dumps([n.MULTI_GROUP,n.NULL_MODES,n.EMPTY_MODES,n.BLANK_MODES,n.EMPTY_RECORD,n.MISSING,n.ON_ERROR,n.NUMBERING]))");
  const keys = (l) => l.map(([k]) => k);
  assert.deepEqual([keys(L.MULTI_GROUP), keys(L.NULL_MODES), keys(L.EMPTY_MODES), keys(L.BLANK_MODES), keys(L.EMPTY_RECORD), keys(L.MISSING_MODES), keys(L.ERROR_MODES), keys(L.NUMBERING)], e);
  assert.deepEqual(py("import json;from engine.ops import TYPES;print(json.dumps(list(TYPES)))"), L.TYPES);
});

test("a new node starts with no group (the panel asks for one), an OCCURRENCE field and NULL / empty values skipped", () => {
  assert.deepEqual(M.typeInfo("normalizer").defaults(), { groups: [], multi_group: "sequential", occurrence_field: "OCCURRENCE", occurrence_numbering: "position",
    null_handling: "skip", empty_handling: "skip", blank_handling: "as_empty", empty_record: "drop", missing_columns: "error", on_error: "reject" });
});

test("cleaning removes blank columns, numbers occurrences, names the output, drops unused settings and keeps an empty occurrence field", () => {
  const c = M.cleanConfig("normalizer", { ...L.normalizerDefaults(), description: "  ", group_field: "", source_field: " SRC ", keep_all: false, occurrence_field: "",
    groups: [{ name: " SKILL ", output: "", enabled: true, columns: [{ column: "SKILL_1", occurrence: "1" }, { column: "" }, { column: "SKILL_2" }, "SKILL_3"] }] });
  assert.deepEqual(c.groups, [{ name: "SKILL", output: "SKILL", type: "auto", enabled: true,
    columns: [{ column: "SKILL_1", occurrence: 1, enabled: true }, { column: "SKILL_2", occurrence: 2, enabled: true }, { column: "SKILL_3", occurrence: 3, enabled: true }] }]);
  assert.equal(c.occurrence_field, "", "empty means: no occurrence field (not the default)");
  assert.equal(c.source_field, "SRC");
  for (const gone of ["group_field", "description", "keep_all"]) assert.ok(!(gone in c), gone);
});

test("aligned groups: no group / source field is saved and the numbering is the row number", () => {
  const g2 = { name: "B", output: "B", enabled: true, columns: [{ column: "B_1", occurrence: 1 }] };
  const c = M.cleanConfig("normalizer", { ...L.normalizerDefaults(), multi_group: "align", group_field: "G", source_field: "S", occurrence_numbering: "position", groups: [skillGroup(), g2] });
  assert.ok(!("group_field" in c) && !("source_field" in c));
  assert.equal(c.occurrence_numbering, "sequence");
  const one = M.cleanConfig("normalizer", { ...L.normalizerDefaults(), multi_group: "align", group_field: "G", groups: [skillGroup()] });
  assert.equal(one.group_field, "G", "align means nothing with a single group");
  assert.equal(one.occurrence_numbering, "position");
});

test("the one-line summary", () => {
  assert.equal(L.normalizerSummary({ groups: [] }), "add a repeating group");
  assert.equal(L.normalizerSummary({ groups: [{ name: "A", columns: [] }] }), "choose the repeating columns");
  assert.equal(L.normalizerSummary({ groups: [skillGroup()] }), "3 columns \u2192 SKILL");
  assert.equal(L.normalizerSummary({ multi_group: "align", groups: [skillGroup(), { name: "B", columns: [{ column: "B_1" }] }] }), "2 groups \u00b7 4 columns \u00b7 aligned");
  assert.equal(M.summary({ type: "normalizer", config: { groups: [skillGroup()] } }), "3 columns \u2192 SKILL");
});

// ---- the browser code must say what the engine says (the shipped sample mapping has six differently configured Normalizer nodes)
const SPEC = JSON.parse(fs.readFileSync(SAMPLE, "utf8"));
const ENGINE = py(`import json;from engine.spec import build_plan;from engine.analysis import analyze_spec
spec=json.load(open('samples/m36_normalizer_test_mapping.json'))
plan=build_plan(spec,'samples')
print(json.dumps({n:{'fields':plan.fields[n],'types':plan.types[n],'in':plan.fields[plan.parents[n][0]],'in_types':plan.types[plan.parents[n][0]]} for n in plan.ops if plan.ops[n].kind=='normalizer'}))`);

test("output columns (names, order, datatypes) are the engine's for every Normalizer node of the sample mapping", () => {
  const ids = Object.keys(ENGINE);
  assert.equal(ids.length, 6);
  for (const id of ids) {
    const cfg = M.cleanConfig("normalizer", structuredClone(SPEC.nodes.find((n) => n.id === id).config));
    const cols = L.outputColumns(ENGINE[id].in, ENGINE[id].in_types, cfg);
    assert.deepEqual(cols.map((c) => c.name), ENGINE[id].fields, id);
    assert.deepEqual(Object.fromEntries(cols.filter((c) => c.type).map((c) => [c.name, c.type])), ENGINE[id].types, id);
  }
});

test("datatype propagation to the nodes after the Normalizer (types.js) equals the engine's", () => {
  const model = M.fromSpec(SPEC);
  for (const id of Object.keys(ENGINE)) {
    const src = SPEC.edges.find((e) => e.to === `${id}.in`).from.split(".")[0];
    const types = T.nodeOutputTypes(model, id, { [src]: ENGINE[id].in, [id]: ENGINE[id].fields }, {});
    assert.deepEqual(types, ENGINE[id].types, id);
  }
});

test("local checks use the engine's words", () => {
  const cases = [
    [{ groups: [] }, "no repeating group is configured"],
    [{ groups: [{ name: "A", output: "A", columns: [] }] }, "has no input columns"],
    [{ groups: [{ name: "A", columns: [{ column: "NOPE" }] }] }, "input column 'NOPE' does not exist upstream"],
    [{ groups: [{ name: "A", columns: [{ column: "SKILL_1" }] }, { name: "B", columns: [{ column: "SKILL_1" }] }] }, "assigned to both group 'A' and group 'B'"],
    [{ groups: [{ name: "A", columns: [{ column: "SKILL_1" }, { column: "SKILL_1", occurrence: 2 }] }] }, "listed more than once"],
    [{ groups: [{ name: "A", columns: [{ column: "SKILL_1", occurrence: 2 }, { column: "SKILL_2", occurrence: 2 }] }] }, "occurrence numbers must be unique"],
    [{ groups: [{ name: "A", columns: [{ column: "SKILL_1", occurrence: 0 }] }] }, "must be a whole number of 1 or more"],
    [{ groups: [{ name: "1A", columns: [{ column: "SKILL_1" }] }] }, "the group name must be a valid name"],
    [{ groups: [{ name: "A", output: "bad name", columns: [{ column: "SKILL_1" }] }] }, "output field 'bad name' is not a valid name"],
    [{ groups: [{ name: "A", output: "EMP_ID", columns: [{ column: "SKILL_1" }] }] }, "used twice in the output"],
    [{ groups: [{ name: "A", columns: [{ column: "SKILL_1" }] }, { name: "A", columns: [{ column: "SKILL_2" }] }] }, "configured more than once"],
    [{ groups: [{ name: "A", enabled: false, columns: [{ column: "SKILL_1" }] }] }, "every repeating group is disabled"],
    [{ groups: [skillGroup()], occurrence_field: "x y" }, "config.occurrence_field 'x y' is not a valid name"],
    [{ multi_group: "align", group_field: "G", groups: [{ name: "A", columns: [{ column: "SKILL_1" }] }, { name: "B", columns: [{ column: "SKILL_2" }] }] }, "group_field cannot be used when several groups are aligned"],
    [{ multi_group: "align", groups: [{ name: "A", output: "X", columns: [{ column: "SKILL_1" }] }, { name: "B", output: "X", columns: [{ column: "SKILL_2" }] }] }, "aligned groups need different output fields"],
  ];
  const script = `import json,sys
from engine.ops_normalizer import NormalizerOp
from engine.ops import SpecError
req=json.load(sys.stdin); out=[]
for cfg in req['cases']:
    op=NormalizerOp('n',cfg,{'params':{}}); op.upstream_types=req['types']
    try: op.out_fields(req['fields']); out.append([])
    except SpecError as e: out.append(e.messages)
print(json.dumps(out))`;
  const engine = JSON.parse(execFileSync("python3", ["-c", script], { cwd: ROOT, encoding: "utf8", input: JSON.stringify({ cases: cases.map((c) => c[0]), types: TYPES, fields: FIELDS }) }));
  cases.forEach(([cfg, want], i) => {
    assert.ok(engine[i].some((m) => m.includes(want)), `engine: ${want} in ${JSON.stringify(engine[i])}`);
    assert.ok(L.localProblems(cfg, FIELDS, TYPES).some((m) => m.includes(want)), `browser: ${want} in ${JSON.stringify(L.localProblems(cfg, FIELDS, TYPES))}`);
  });
  assert.deepEqual(L.localProblems({ groups: [skillGroup()] }, FIELDS, TYPES), []);
});

test("incompatible datatypes are reported (auto) and fine with an explicit type", () => {
  const types = { ...TYPES, SKILL_1: "integer" };
  assert.ok(L.localProblems({ groups: [skillGroup()] }, FIELDS, types).some((m) => /do not fit together.*choose an output datatype/.test(m)));
  assert.deepEqual(L.localProblems({ groups: [{ ...skillGroup(), type: "string" }] }, FIELDS, types), []);
  assert.deepEqual(L.commonType(["integer", "float"]), ["float", null]);
});

test("automatic discovery finds repeating columns without any fixed names and leaves used columns alone", () => {
  const f = ["ID", "PHONE_1", "PHONE_2", "PHONE3", "Q1", "Q2", "NAME", "LONE_1"];
  const found = L.suggestGroups(f, { groups: [] });
  assert.deepEqual(found.map((g) => [g.name, g.columns.map((x) => x.column + ":" + x.occurrence).join(",")]), [["PHONE", "PHONE_1:1,PHONE_2:2,PHONE3:3"], ["Q", "Q1:1,Q2:2"]]);
  assert.deepEqual(L.suggestGroups(f, { groups: [{ name: "X", columns: [{ column: "Q1" }, { column: "Q2" }] }] }).map((g) => g.name), ["PHONE"]);
});

test("the shipped template is exactly the shipped sample mapping", () => {
  assert.deepEqual(TEMPLATES.normalizer_sample.spec, SPEC);
});

test("save / load: a mapping with a Normalizer survives toSpec(fromSpec()) unchanged", () => {
  const again = M.toSpec(M.fromSpec(structuredClone(SPEC)));
  assert.deepEqual(again.nodes.filter((n) => n.type === "normalizer"), SPEC.nodes.filter((n) => n.type === "normalizer"));
  assert.deepEqual(again.edges, SPEC.edges);
});

// ---- the panel
test("the panel has the sections of the brief (M40: no repeated transformation-type field)", () => {
  const root = normalizerProperties(node({ groups: [skillGroup()] }), makeCtx().ctx);
  for (const r of ["normalizer-general-card", "normalizer-input-card", "normalizer-groups-card", "normalizer-output-card", "normalizer-options-card"]) assert.equal(role(root, r).length, 1, r);
  assert.equal(role(root, "normalizer-type").length, 0);
  assert.equal(role(root, "normalizer-description").length, 1);
});

test("input fields are listed with datatypes; repeating columns are marked, the others are carried over", () => {
  const root = normalizerProperties(node({ groups: [skillGroup()] }), makeCtx().ctx);
  assert.deepEqual(role(root, "normalizer-input-row").map((r) => r.attrs["data-column"]), FIELDS);
  assert.equal(role(root, "normalizer-keep").length, 2, "only EMP_ID and EMP_NAME can be ticked");
  assert.match(text(role(root, "normalizer-input-row")[2]), /repeating \(SKILL\)/);
  assert.match(text(role(root, "normalizer-input-row")[0]), /carried over/);
});

test("unticking a field leaves it out (keep list); ticking everything again removes the list", () => {
  const n = node({ groups: [skillGroup()] });
  const root = normalizerProperties(n, makeCtx().ctx);
  tick(role(root, "normalizer-keep")[1], false);
  assert.deepEqual(n.config.keep, ["EMP_ID"]);
  tick(role(root, "normalizer-keep")[1], true);
  assert.ok(!("keep" in n.config));
});

test("add a group, add columns, set names, occurrence and type, remove a column and the group", () => {
  const n = node({});
  const { ctx, state } = makeCtx();
  const root = normalizerProperties(n, ctx);
  assert.equal(role(root, "normalizer-no-groups").length, 1);
  click(action(root, "normalizer-group-add")[0]);
  assert.equal(n.config.groups.length, 1);
  assert.equal(n.config.groups[0].name, "GROUP_1");
  click(action(root, "normalizer-column-add")[0]);
  click(action(root, "normalizer-column-add")[0]);
  assert.deepEqual(n.config.groups[0].columns.map((c) => c.column), ["EMP_ID", "EMP_NAME"], "the first free fields");
  pick(role(root, "normalizer-column")[0], "SKILL_1");
  pick(role(root, "normalizer-column")[1], "SKILL_2");
  type(role(root, "normalizer-group-name")[0], "SKILL");
  type(role(root, "normalizer-group-output")[0], "SKILL_NAME");
  pick(role(root, "normalizer-group-type")[0], "string");
  type(role(root, "normalizer-occurrence")[1], "7");
  assert.deepEqual(n.config.groups[0], { name: "SKILL", output: "SKILL_NAME", type: "string", enabled: true, columns: [{ column: "SKILL_1", occurrence: 1, enabled: true }, { column: "SKILL_2", occurrence: "7", enabled: true }] });
  assert.deepEqual(role(root, "normalizer-output-row").map((r) => r.attrs["data-column"]), ["EMP_ID", "EMP_NAME", "SKILL_3", "SKILL_NAME", "OCCURRENCE"]);
  click(action(root, "normalizer-column-remove")[1]);
  assert.equal(n.config.groups[0].columns.length, 1);
  tick(role(root, "normalizer-column-enabled")[0], false);
  assert.equal(n.config.groups[0].columns[0].enabled, false);
  click(action(root, "normalizer-group-remove")[0]);
  assert.equal(n.config.groups.length, 1, "a group with columns is not removed without asking");
  click(action(document.body, "confirm-remove")[0]);
  assert.equal(n.config.groups.length, 0);
  assert.ok(state.touched >= 8, "every edit marks the mapping changed");
});

test("a column used by one group cannot be picked by another", () => {
  const n = node({ groups: [skillGroup(), { name: "B", output: "B", enabled: true, columns: [{ column: "EMP_ID", occurrence: 1 }] }] });
  const root = normalizerProperties(n, makeCtx().ctx);
  const sel = role(root, "normalizer-column")[3];
  const offered = findAll(sel, (e) => e.tagName === "option").map((o) => o.value);
  assert.ok(!offered.includes("SKILL_1") && offered.includes("EMP_ID") && offered.includes("EMP_NAME"));
});

test("Find repeating columns adds the groups it discovered", () => {
  const n = node({});
  const root = normalizerProperties(n, makeCtx(["ID", "PHONE_1", "PHONE_2", "PHONE_3"], [], {}).ctx);
  click(action(root, "normalizer-suggest")[0]);
  assert.deepEqual(n.config.groups.map((g) => [g.name, g.columns.length]), [["PHONE", 3]]);
});

test("processing options write the engine's values; the semantics sentence follows them", () => {
  const n = node({ groups: [skillGroup()], ...L.normalizerDefaults() });
  const root = normalizerProperties(n, makeCtx().ctx);
  pick(role(root, "normalizer-null-handling")[0], "emit");
  pick(role(root, "normalizer-empty-handling")[0], "keep");
  pick(role(root, "normalizer-blank-handling")[0], "as_value");
  pick(role(root, "normalizer-empty-record")[0], "keep_one");
  pick(role(root, "normalizer-numbering")[0], "sequence");
  pick(role(root, "normalizer-missing")[0], "ignore");
  pick(role(root, "normalizer-on-error")[0], "null");
  assert.deepEqual([n.config.null_handling, n.config.empty_handling, n.config.blank_handling, n.config.empty_record, n.config.occurrence_numbering, n.config.missing_columns, n.config.on_error],
    ["emit", "keep", "as_value", "keep_one", "sequence", "ignore", "null"]);
  assert.match(text(role(root, "normalizer-semantics")[0]), /NULL value gives a row with NULL.*Empty text is kept.*still gives one row/);
});

test("several groups: the choice is offered, aligned hides the group and source fields", () => {
  const n = node({ ...L.normalizerDefaults(), groups: [skillGroup(), { name: "B", output: "B", enabled: true, columns: [{ column: "EMP_ID", occurrence: 1 }] }] });
  const root = normalizerProperties(n, makeCtx().ctx);
  assert.equal(role(root, "normalizer-group-field").length, 1);
  assert.match(text(role(root, "normalizer-semantics")[0]), /never a Cartesian product/);
  pick(role(root, "normalizer-multi-group")[0], "align");
  assert.equal(n.config.multi_group, "align");
  assert.equal(role(root, "normalizer-group-field").length, 0);
  assert.equal(role(root, "normalizer-aligned-note").length, 1);
});

test("validation messages: own checks and the engine's words are listed once, and the list is hidden when all is well", () => {
  const n = node({ ...L.normalizerDefaults(), groups: [] });
  const { ctx } = makeCtx(FIELDS, ["[nrm1] no repeating group is configured: add a group and choose its input columns", "[nrm1] something only the engine knows"]);
  const root = normalizerProperties(n, ctx);
  const listed = (r) => role(r, "normalizer-problems").flatMap((ul) => findAll(ul, (e) => e.tagName === "li").map((li) => [ul.attrs["data-section"], text(li)]));
  assert.deepEqual(listed(root), [["general", "something only the engine knows"], ["groups", "no repeating group is configured: add a group and choose its input columns"]]);
  const ok = normalizerProperties(node({ ...L.normalizerDefaults(), groups: [skillGroup()] }), makeCtx().ctx);
  assert.ok(role(ok, "normalizer-problems").every((ul) => ul.hidden === true));
});

test("last run statistics are shown when the engine reported them", () => {
  const { ctx } = makeCtx();
  ctx.lastStats = () => ({ rows_in: 5, rows_out: 9, rejected: 0, details: { values_skipped: 6, records_without_output: 1 } });
  const root = normalizerProperties(node({ groups: [skillGroup()] }), ctx);
  assert.match(text(role(root, "normalizer-stats")[0]), /5 input records \u2192 9 output rows; 6 values skipped, 1 records without a row, 0 rejected/);
});

test("nothing connected: the panel still renders", () => {
  const root = normalizerProperties(node({ groups: [skillGroup()] }), makeCtx([], [], {}).ctx);
  assert.equal(role(root, "normalizer-panel").length, 1);
  assert.equal(role(root, "normalizer-column").length, 3);
});

test("the stylesheet scopes every new class under nrm- (before the M35 section) and every class the panel uses has a style", () => {
  const css = fs.readFileSync(THEME, "utf8");
  const start = css.indexOf("M36: Normalizer properties"), end = css.indexOf("M35: Masking transformation panel");
  assert.ok(start > 0 && start < end);
  let block = css.slice(start, end);
  block = block.slice(block.indexOf("*/") + 2).replace(/\/\*[\s\S]*?\*\//g, "").replace(/@(media|container)[^{]*\{/g, "");
  const sel = [...block.matchAll(/([^{}]+)\{/g)].flatMap((x) => x[1].split(",")).map((x) => x.trim()).filter(Boolean);
  assert.ok(sel.length > 15);
  for (const x of sel) assert.match(x, /^\.nrm(-|\b)/, x);
  const js = fs.readFileSync(new URL("../../frontend/js/normalizer_ui.js", import.meta.url), "utf8");
  for (const cls of new Set([...js.matchAll(/class: [`"]?(nrm-[a-z0-9-]+)/g)].map((x) => x[1]))) assert.ok(css.includes(`.${cls}`), `${cls} has no style`);
});

test("adding a second group enables the 'several groups' choice without redrawing the whole panel by hand (stale-state bug found in the browser run)", () => {
  const n = node({ ...L.normalizerDefaults(), groups: [skillGroup()] });
  const root = normalizerProperties(n, makeCtx().ctx);
  assert.ok("disabled" in role(root, "normalizer-multi-group")[0].attrs, "one group: nothing to combine");
  click(action(root, "normalizer-group-add")[0]);
  const sel = role(root, "normalizer-multi-group")[0];
  assert.ok(!("disabled" in sel.attrs), "two groups: the choice is enabled");
});
