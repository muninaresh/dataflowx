// M35: the Masking transformation in the browser code: pure rules (masking_logic.js), the model (model.js), type propagation (types.js) and the panel (masking_ui.js).
// Runs in Node with the DOM stand-in; no server, no network. Real-browser checks are in tests/browser/m35_ui.mjs (needs the running stack).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { installDom, findAll, text } from "./dom_stub.js";

installDom();
const L = await import("../../frontend/js/masking_logic.js");
const M = await import("../../frontend/js/model.js");
const T = await import("../../frontend/js/types.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { maskingProperties } = await import("../../frontend/js/masking_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");

const SAMPLE = new URL("../../samples/m35_masking_transformation_test.json", import.meta.url);
const THEME = new URL("../../frontend/css/theme.css", import.meta.url);
const FIELDS = ["ID", "NAME", "EMAIL", "SALARY", "DOB", "COUNTRY"];
const TYPES = { ID: "integer", NAME: "string", EMAIL: "string", SALARY: "decimal", DOB: "date", COUNTRY: "string" };
function makeCtx(fields = FIELDS, messages = [], types = TYPES) {
  const state = { touched: 0, hooks: [] };
  const ctx = { touch: () => { state.touched++; }, fields: () => fields, onFields: (fn) => state.hooks.push(fn), incomingTypes: () => types, engineMessages: () => messages };
  return { ctx, state };
}
const node = (config) => ({ id: "msk1", type: "masking", config });
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);
const type = (el, value) => { el.value = value; el.dispatch("input", { target: el }); };
const pick = (el, value) => { el.value = value; el.dispatch("change", { target: el }); };
const tick = (el, on) => { el.checked = on; el.dispatch("change", { target: el }); };
const click = (el) => el.dispatch("click");

test("Masking is in the palette (alphabetical, Transformations) with its own icon and one input / one output", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.indexOf("lookup") < types.indexOf("masking") && types.indexOf("masking") < types.indexOf("pivot"));
  assert.ok(NODE_LOOK.masking);
  assert.equal(M.typeInfo("masking").label, "Masking");
  assert.deepEqual(M.inPortsOf("masking"), M.inPortsOf("filter"));
  assert.equal(M.outPortsOf("masking").length, 1);
});

test("the technique list matches the engine's (engine/masking.py TECHNIQUES) and every technique has help text and settings", () => {
  const py = execFileSync("python3", ["-c", "import json;from engine import masking as m;print(json.dumps([m.TECHNIQUES,m.FORMATS,list(m.CHARSETS)+['custom'],m.TARGETS,m.LENGTH_MODES,m.ON_ERROR]))"], { cwd: new URL("../..", import.meta.url).pathname }).toString();
  const [tech, formats, charsets, targets, lengths, onError] = JSON.parse(py);
  assert.deepEqual(L.TECHNIQUES.map(([k]) => k), tech);
  assert.deepEqual(L.FORMATS.map(([k]) => k), formats);
  assert.deepEqual(L.CHARSETS.map(([k]) => k), charsets);
  assert.deepEqual(L.TARGETS.map(([k]) => k), targets);
  assert.deepEqual(L.LENGTH_MODES.map(([k]) => k), lengths);
  assert.deepEqual(L.ERROR_MODES.map(([k]) => k), onError);
  for (const [k] of L.TECHNIQUES) assert.ok(L.TECHNIQUE_HELP[k].length > 20, k);
  for (const [k] of L.BASE_TECHNIQUES) assert.ok(Array.isArray(L.SETTINGS[k]), k);
});

test("a new node starts with no rules and the safe defaults", () => {
  assert.deepEqual(M.typeInfo("masking").defaults(), { rules: [], keep_original: false, mode: "random", null_handling: "keep", empty_handling: "keep", unknown_condition: "mask", on_error: "reject" });
});

test("cleaning drops blank rules and settings that do not belong to the technique, converts numbers, keeps disabled rules", () => {
  const c = M.cleanConfig("masking", { rules: [
    { column: "", technique: "full" },
    { column: "NAME", technique: "full", char: "X", keep_suffix: 4, fixed_length: 9, enabled: true, output: "NAME", output_type: "auto", condition: "  " },
    { column: "ID", technique: "partial", char: "*", keep_prefix: "0", keep_suffix: "4", enabled: false, output: " ID_M " },
    { column: "EMAIL", technique: "format_preserving", format: "email", email_domain: "example.com", keep_suffix: 3, date_format: "%Y" },
  ], mode: "random", key_ref: "env:DFX_SECRET_X", description: " " });
  assert.deepEqual(c.rules[0], { column: "NAME", technique: "full", char: "X" });
  assert.deepEqual(c.rules[1], { column: "ID", enabled: false, technique: "partial", output: "ID_M", char: "*", keep_prefix: 0, keep_suffix: 4 });
  assert.deepEqual(c.rules[2], { column: "EMAIL", technique: "format_preserving", format: "email", email_domain: "example.com" });
  assert.equal(c.key_ref, undefined, "a key only exists in deterministic mode"); assert.equal(c.description, undefined);
});

test("cleaning a conditional rule keeps its branches and its otherwise rule", () => {
  const c = M.cleanConfig("masking", { rules: [{ column: "ID", technique: "conditional", condition: "ignored", char: "X",
    branches: [{ condition: " COUNTRY = 'IN' ", technique: "partial", char: "X", keep_suffix: "2", value: "stray" }, null],
    otherwise: { technique: "constant", value: "N/A" } }] });
  assert.deepEqual(c.rules[0], { column: "ID", technique: "conditional", branches: [{ condition: "COUNTRY = 'IN'", technique: "partial", char: "X", keep_suffix: 2 }], otherwise: { technique: "constant", value: "N/A" } });
  assert.equal(M.cleanConfig("masking", { rules: [{ column: "ID", technique: "conditional", branches: [], otherwise: { technique: "keep" } }] }).rules[0].otherwise, undefined, "keep is the absence of an otherwise rule");
});

test("the node summary", () => {
  assert.equal(L.maskingSummary({ rules: [] }), "add masking rules");
  assert.equal(L.maskingSummary({ rules: [{ column: "A", technique: "full" }] }), "1 column · Full masking");
  assert.equal(L.maskingSummary({ rules: [{ column: "A", technique: "full" }, { column: "B", technique: "null" }], mode: "deterministic" }), "2 columns · 2 techniques · deterministic");
  assert.equal(L.maskingSummary({ rules: [{ column: "A", technique: "full", enabled: false }] }), "add masking rules");
});

test("output columns: replaced in place, new names, keep original, order preserved", () => {
  const rules = [{ column: "NAME", technique: "full" }, { column: "SALARY", technique: "random", output: "SALARY_M" }, { column: "ID", technique: "null", enabled: false }];
  const out = L.outputColumns(FIELDS, TYPES, { rules, keep_original: false });
  assert.deepEqual(out.map((o) => o.name), ["ID", "NAME", "EMAIL", "SALARY_M", "DOB", "COUNTRY"]);
  assert.deepEqual(out.map((o) => o.status), ["passed", "masked", "passed", "new", "passed", "passed"]);
  assert.equal(out[3].type, "decimal"); assert.equal(out[1].type, "string");
  const kept = L.outputColumns(FIELDS, TYPES, { rules, keep_original: true });
  assert.deepEqual(kept.map((o) => o.name), ["ID", "NAME", "EMAIL", "SALARY", "SALARY_M", "DOB", "COUNTRY"]);
  assert.equal(kept[3].status, "kept");
});

test("datatypes: text techniques give string; other techniques keep the column's type; an explicit type wins", () => {
  assert.equal(L.effectiveType({ technique: "partial" }, "integer"), "string");
  assert.equal(L.effectiveType({ technique: "random" }, "date"), "date");
  assert.equal(L.effectiveType({ technique: "constant", output_type: "string" }, "decimal"), "string");
  assert.equal(L.effectiveType({ technique: "conditional", branches: [{ technique: "full" }] }, "integer"), "string");
  assert.equal(L.effectiveType({ technique: "random" }, null), null);
});

test("datatype propagation to the nodes after the masking node (types.js)", () => {
  const spec = { spec_version: "1.0", nodes: [{ id: "s", type: "csv_source", config: { path: "a.csv", schema: { ID: "integer", SALARY: "decimal", NAME: "string" } } },
    { id: "m", type: "masking", config: { rules: [{ column: "NAME", technique: "full", output: "NAME_M" }, { column: "SALARY", technique: "constant", value: "0" }, { column: "ID", technique: "partial", keep_suffix: 2 }] } }],
    edges: [{ from: "s.out", to: "m.in" }] };
  const model = M.fromSpec(spec);
  const types = T.nodeOutputTypes(model, "m", { s: ["ID", "SALARY", "NAME"], m: ["ID", "SALARY", "NAME_M"] }, {});
  assert.deepEqual(types, { ID: "string", SALARY: "decimal", NAME_M: "string" });
});

test("local checks, in the engine's words", () => {
  const P = (rules, extra = {}) => L.localProblems({ rules, ...extra }, FIELDS, TYPES);
  assert.match(P([])[0], /Add at least one masking rule/);
  assert.match(P([{ column: "NAME", technique: "full", enabled: false }])[0], /switched off/);
  assert.deepEqual(P([{ column: "NAME", technique: "full" }, { column: "ID", technique: "partial", keep_suffix: 2 }]), []);
  assert.ok(P([{ column: "NOPE", technique: "full" }]).some((m) => /not among the incoming fields/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full" }, { column: "NAME", technique: "null" }]).some((m) => /already has a rule/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "constant", value: "" }]).some((m) => /replacement value is required/.test(m)));
  assert.ok(P([{ column: "ID", technique: "constant", value: "abc" }]).some((m) => /not a valid integer/.test(m)));
  assert.deepEqual(P([{ column: "SALARY", technique: "constant", value: "0.00" }]), []);
  assert.ok(P([{ column: "NAME", technique: "partial" }]).some((m) => /at least one character to retain/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full", char: "XY" }]).some((m) => /exactly one printable character/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "char_replace", target: "listed" }]).some((m) => /List the characters/.test(m)));
  assert.ok(P([{ column: "ID", technique: "random", min: "9", max: "1" }]).some((m) => /minimum is greater/.test(m)));
  assert.ok(P([{ column: "DOB", technique: "random", min_date: "2001-01-01", max_date: "2000-01-01" }]).some((m) => /earliest date is after/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "random", charset: "custom" }]).some((m) => /custom character set/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full", output: "EMAIL" }]).some((m) => /already exists upstream/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full", output: "1x" }]).some((m) => /output column name/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full", output: "X" }, { column: "EMAIL", technique: "full", output: "X" }]).some((m) => /also used by another rule/.test(m)));
  assert.ok(P([{ column: "ID", technique: "full", output_type: "integer" }]).some((m) => /writes text/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "conditional", branches: [] }]).some((m) => /at least one branch/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "conditional", branches: [{ condition: "", technique: "full" }] }]).some((m) => /condition is required/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full" }], { mode: "deterministic" }).some((m) => /needs a key reference/.test(m)));
  assert.ok(P([{ column: "NAME", technique: "full" }], { mode: "deterministic", key_ref: "plain-secret" }).some((m) => /Never type the secret/.test(m)));
  assert.deepEqual(P([{ column: "NAME", technique: "full" }], { mode: "deterministic", key_ref: "env:DFX_SECRET_MASKING_KEY" }), []);
});

test("save and reload through the spec keeps every masking node and the connections", () => {
  const spec = JSON.parse(fs.readFileSync(SAMPLE, "utf8"));
  const back = JSON.parse(JSON.stringify(M.toSpec(M.fromSpec(spec))));
  const before = spec.nodes.filter((n) => n.type === "masking"), after = back.nodes.filter((n) => n.type === "masking");
  assert.equal(after.length, 5);
  for (const n of before) assert.deepEqual(after.find((a) => a.id === n.id).config, M.cleanConfig("masking", structuredClone(n.config)), n.id);
  assert.equal(back.edges.length, spec.edges.length);
});

test("the shipped template is exactly the shipped sample mapping", () => {
  assert.deepEqual(TEMPLATES.masking_sample.spec, JSON.parse(fs.readFileSync(SAMPLE, "utf8")));
});

test("the panel has the five sections of the brief; the type is read-only; the security note is there", () => {
  const root = maskingProperties(node({ rules: [] }), makeCtx().ctx);
  for (const r of ["masking-general-card", "masking-inputs-card", "masking-rules-card", "masking-outputs-card", "masking-advanced-card", "masking-security-note"]) assert.equal(role(root, r).length, 1, r);
  const t = role(root, "masking-type")[0];
  assert.ok(t.attrs.disabled !== undefined && t.attrs.disabled !== false);
  assert.match(text(role(root, "masking-security-note")[0]), /irreversible masking, not encryption/);
  assert.doesNotMatch(text(root), /encrypt(ed|ion) (is|your|the data)/i);
});

test("input columns are listed with datatypes; ticking one creates an enabled rule, unticking disables it (the rule stays)", () => {
  const n = node({ rules: [] });
  const { ctx, state } = makeCtx();
  const root = maskingProperties(n, ctx);
  assert.deepEqual(role(root, "masking-input-row").map((r) => r.attrs["data-column"]), FIELDS);
  assert.deepEqual(role(root, "masking-input-type").map(text), FIELDS.map((f) => TYPES[f]));
  tick(role(root, "masking-input-toggle")[1], true);
  assert.equal(n.config.rules.length, 1); assert.equal(n.config.rules[0].column, "NAME"); assert.equal(n.config.rules[0].technique, "full");
  assert.equal(role(root, "masking-rule").length, 1);
  assert.match(text(role(root, "masking-input-status")[1]), /Enabled · Full masking/);
  tick(role(root, "masking-input-toggle")[1], false);
  assert.equal(n.config.rules[0].enabled, false); assert.match(text(role(root, "masking-input-status")[1]), /Disabled/);
  assert.ok(state.touched >= 2);
});

test("nothing connected: the panel says so", () => {
  const root = maskingProperties(node({ rules: [] }), makeCtx([], []).ctx);
  assert.equal(role(root, "masking-no-fields").length, 1);
});

test("add and remove rules; changing the technique shows only that technique's fields", () => {
  const n = node({ rules: [] });
  const root = maskingProperties(n, makeCtx().ctx);
  click(action(root, "masking-add")[0]);
  assert.equal(n.config.rules.length, 1); assert.equal(n.config.rules[0].column, "ID", "the first column that has no rule yet");
  pick(role(root, "masking-column")[0], "NAME");
  const has = (r) => role(root, r).length > 0;
  const choose = (technique) => pick(role(root, "masking-technique")[0], technique);
  choose("partial");
  assert.ok(has("masking-rule-keep_prefix") && has("masking-rule-keep_suffix") && has("masking-rule-char") && !has("masking-rule-value") && !has("masking-rule-charset"));
  choose("constant");
  assert.ok(has("masking-rule-value") && !has("masking-rule-keep_prefix") && !has("masking-rule-char"));
  choose("random");                                      // NAME is a string: character set and length
  assert.ok(has("masking-rule-charset") && has("masking-rule-length_mode") && !has("masking-rule-min"));
  choose("null"); assert.ok(!has("masking-rule-char") && !has("masking-rule-value"));
  choose("char_replace"); assert.ok(has("masking-rule-target") && !has("masking-rule-chars"));
  pick(role(root, "masking-rule-target")[0], "listed"); assert.ok(has("masking-rule-chars"));
  choose("format_preserving"); assert.ok(has("masking-rule-format"));
  pick(role(root, "masking-rule-format")[0], "email"); assert.ok(has("masking-rule-email_domain") && !has("masking-rule-keep_prefix"));
  pick(role(root, "masking-rule-format")[0], "phone"); assert.ok(has("masking-rule-keep_prefix") && !has("masking-rule-email_domain"));
  choose("conditional"); assert.equal(role(root, "masking-branch").length, 1); assert.ok(has("masking-otherwise") && !has("masking-condition"));
  choose("full"); assert.ok(has("masking-condition") && role(root, "masking-branch").length === 0);
  click(action(root, "masking-remove")[0]);
  assert.equal(n.config.rules.length, 0); assert.equal(role(root, "masking-no-rules").length, 1);
});

test("random masking asks for what suits the column's datatype", () => {
  const n = node({ rules: [{ column: "ID", technique: "random" }, { column: "SALARY", technique: "random" }, { column: "DOB", technique: "random", min_date: "1950-01-01", max_date: "2005-12-31" }] });
  const root = maskingProperties(n, makeCtx().ctx);
  const rows = role(root, "masking-rule");
  const inside = (row, r) => findAll(row, (e) => e.attrs["data-role"] === r).length;
  assert.ok(inside(rows[0], "masking-rule-min") && inside(rows[0], "masking-rule-max") && !inside(rows[0], "masking-rule-scale") && !inside(rows[0], "masking-rule-charset"));
  assert.ok(inside(rows[1], "masking-rule-scale"));
  assert.ok(inside(rows[2], "masking-rule-min_date") && inside(rows[2], "masking-rule-max_date") && !inside(rows[2], "masking-rule-min"));
});

test("typing into a rule updates the saved configuration, re-validates and does not redraw the rule list", () => {
  const n = node({ rules: [{ column: "NAME", technique: "partial", char: "X", keep_prefix: 0, keep_suffix: 4 }] });
  const { ctx, state } = makeCtx();
  const root = maskingProperties(n, ctx);
  const list = role(root, "masking-rules")[0], before = list.childNodes[0];
  const suffix = role(root, "masking-rule-keep_suffix")[0];
  type(suffix, "6"); assert.equal(n.config.rules[0].keep_suffix, "6");
  type(role(root, "masking-rule-char")[0], "*"); assert.equal(n.config.rules[0].char, "*");
  type(role(root, "masking-output")[0], "NAME_M"); assert.equal(n.config.rules[0].output, "NAME_M");
  type(role(root, "masking-condition")[0], "COUNTRY = 'IN'"); assert.equal(n.config.rules[0].condition, "COUNTRY = 'IN'");
  assert.equal(list.childNodes[0], before, "the list was not rebuilt, so the cursor stays where it is");
  assert.equal(role(root, "masking-status")[0].attrs["data-state"], "valid");
  type(suffix, "x"); assert.equal(role(root, "masking-status")[0].attrs["data-state"], "invalid");
  assert.match(text(role(root, "masking-messages")[0]), /Retain suffix must be a whole number/);
  assert.ok(state.touched >= 5);
});

test("validation status: empty, invalid, valid; engine messages are shown", () => {
  assert.equal(role(maskingProperties(node({ rules: [] }), makeCtx().ctx), "masking-status")[0].attrs["data-state"], "empty");
  assert.equal(role(maskingProperties(node({ rules: [{ column: "NAME", technique: "constant", value: "" }] }), makeCtx().ctx), "masking-status")[0].attrs["data-state"], "invalid");
  const ok = maskingProperties(node({ rules: [{ column: "NAME", technique: "full" }] }), makeCtx().ctx);
  assert.equal(role(ok, "masking-status")[0].attrs["data-state"], "valid");
  const eng = maskingProperties(node({ rules: [{ column: "NAME", technique: "full" }] }), makeCtx(FIELDS, ["[msk1] rule 1 (NAME): condition uses unknown field 'ZZ'"]).ctx);
  assert.equal(role(eng, "masking-status")[0].attrs["data-state"], "invalid"); assert.match(text(role(eng, "masking-messages")[0]), /unknown field 'ZZ'/);
});

test("a conditional rule can add and remove branches and choose the otherwise rule", () => {
  const n = node({ rules: [{ column: "NAME", technique: "conditional", branches: [{ condition: "COUNTRY = 'IN'", technique: "full", char: "X", length_mode: "same" }], otherwise: { technique: "keep" } }] });
  const root = maskingProperties(n, makeCtx().ctx);
  click(action(root, "masking-branch-add")[0]);
  assert.equal(n.config.rules[0].branches.length, 2); assert.equal(role(root, "masking-branch").length, 2);
  type(role(root, "masking-branch-condition")[1], "COUNTRY = 'UK'"); assert.equal(n.config.rules[0].branches[1].condition, "COUNTRY = 'UK'");
  pick(role(root, "masking-otherwise-technique")[0], "constant");
  assert.equal(n.config.rules[0].otherwise.technique, "constant"); assert.ok(role(root, "masking-otherwise-value").length === 1);
  pick(role(root, "masking-otherwise-technique")[0], "keep"); assert.deepEqual(n.config.rules[0].otherwise, { technique: "keep" });
  click(action(root, "masking-branch-remove")[0]); assert.equal(n.config.rules[0].branches.length, 1);
  const saved = M.cleanConfig("masking", structuredClone(n.config));
  assert.equal(saved.rules[0].otherwise, undefined); assert.equal(saved.rules[0].branches[1], undefined);
});

test("output columns: the table follows the rules; keeping the originals warns", () => {
  const n = node({ rules: [{ column: "NAME", technique: "full", output: "NAME_M" }, { column: "ID", technique: "random" }] });
  const root = maskingProperties(n, makeCtx().ctx);
  const rows = () => role(root, "masking-output-row");
  assert.deepEqual(rows().map((r) => r.attrs["data-column"]), ["ID", "NAME_M", "EMAIL", "SALARY", "DOB", "COUNTRY"]);
  assert.deepEqual(rows().map((r) => r.attrs["data-status"]), ["masked", "new", "passed", "passed", "passed", "passed"]);
  assert.ok(role(root, "masking-keep-warning")[0].attrs.hidden !== undefined, "the warning is hidden while the originals are not kept");
  tick(role(root, "masking-keep-original")[0], true);
  assert.equal(n.config.keep_original, true);
  assert.deepEqual(rows().map((r) => r.attrs["data-column"]), ["ID", "NAME", "NAME_M", "EMAIL", "SALARY", "DOB", "COUNTRY"]);
  assert.equal(rows()[1].attrs["data-status"], "kept");
  type(role(root, "masking-output")[0], "NAME_X"); assert.ok(rows().some((r) => r.attrs["data-column"] === "NAME_X"));
});

test("advanced settings: deterministic mode asks for a key reference, never a key; non-deterministic explains why there is no seed", () => {
  const n = node({ rules: [{ column: "NAME", technique: "full" }] });
  const root = maskingProperties(n, makeCtx().ctx);
  assert.equal(role(root, "masking-key-ref").length, 0); assert.match(text(role(root, "masking-deterministic-box")[0]), /seed is deliberately not offered/);
  pick(role(root, "masking-mode")[0], "deterministic");
  assert.equal(n.config.mode, "deterministic"); assert.equal(role(root, "masking-key-ref").length, 1);
  assert.equal(role(root, "masking-status")[0].attrs["data-state"], "invalid");
  type(role(root, "masking-key-ref")[0], "env:DFX_SECRET_MASKING_KEY"); assert.equal(role(root, "masking-status")[0].attrs["data-state"], "valid");
  assert.match(text(role(root, "masking-deterministic-box")[0]), /not encryption/);
  pick(role(root, "masking-mode")[0], "random"); assert.equal(n.config.key_ref, undefined);
  pick(role(root, "masking-null-handling")[0], "mask"); pick(role(root, "masking-empty-handling")[0], "mask"); pick(role(root, "masking-unknown-condition")[0], "keep"); pick(role(root, "masking-on-error")[0], "null");
  assert.deepEqual([n.config.null_handling, n.config.empty_handling, n.config.unknown_condition, n.config.on_error], ["mask", "mask", "keep", "null"]);
  tick(role(root, "masking-case-sensitive")[0], false); assert.equal(n.config.case_sensitive, false);
});

test("when the incoming columns change the lists are redrawn; unchanged columns do not rebuild the rule list", () => {
  const n = node({ rules: [{ column: "NAME", technique: "full" }] });
  let fields = FIELDS;
  const state = { hooks: [] };
  const ctx = { touch() {}, fields: () => fields, onFields: (fn) => state.hooks.push(fn), incomingTypes: () => TYPES, engineMessages: () => [] };
  const root = maskingProperties(n, ctx);
  const list = role(root, "masking-rules")[0], first = list.childNodes[0];
  state.hooks.forEach((f) => f()); assert.equal(list.childNodes[0], first);
  fields = [...FIELDS, "PHONE"]; state.hooks.forEach((f) => f());
  assert.equal(role(root, "masking-input-row").length, 7); assert.notEqual(list.childNodes[0], first);
});

test("last run statistics never contain data, only counts", () => {
  const { ctx } = makeCtx();
  ctx.lastStats = () => ({ rejected: 2, details: { rules: 3, masked_values: 40, kept_values: 5, mask_errors: 2, mode: "non-deterministic (secure random)" } });
  const root = maskingProperties(node({ rules: [{ column: "NAME", technique: "full" }] }), ctx);
  assert.match(text(role(root, "masking-stats")[0]), /40 values masked · 5 kept · 2 could not be masked · 2 rows rejected/);
});

test("the stylesheet scopes every new class under msk- and stays before the M33 section the other guard scans", () => {
  const css = fs.readFileSync(THEME, "utf8");
  const start = css.indexOf("M35: Masking transformation panel"), end = css.indexOf("M33: Web Service transformation panel");
  assert.ok(start > 0 && start < end);
  const sel = [...css.slice(start, end).matchAll(/([^{}]+)\{/g)].flatMap((x) => x[1].split(",")).map((s) => s.trim()).filter((s) => s.startsWith("."));
  assert.ok(sel.length > 15);
  for (const s of sel) assert.match(s, /^\.msk(-|\b)/, s);
  const js = fs.readFileSync(new URL("../../frontend/js/masking_ui.js", import.meta.url), "utf8");
  for (const cls of new Set([...js.matchAll(/class: [`"]?(msk-[a-z0-9-]+)/g)].map((x) => x[1]))) assert.ok(css.includes(`.${cls}`), `${cls} has no style`);
});
