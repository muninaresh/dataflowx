// Data Validation: the pure logic behind the node (config cleaning, rule summaries, local hints, validation columns and datatypes).
import test from "node:test";
import assert from "node:assert/strict";
import * as M from "../../frontend/js/model.js";
import { blankRule, changeRuleType, ruleSummary, localProblems } from "../../frontend/js/validation_form.js";
import { nodeOutputTypes, linkTypes, incomingTypes } from "../../frontend/js/types.js";
import { statLabel } from "../../frontend/js/forms.js";

const clean = (config) => M.cleanConfig("data_validation", config);

test("a new Data Validation node has two outputs, safe defaults and is saved without UI-only settings", () => {
  const model = { base: {}, nodes: [], edges: [] };
  const n = M.addNode(model, "data_validation");
  assert.equal(n.id, "dv_1");
  assert.deepEqual(M.outPortsOf("data_validation"), ["out", "invalid"]);
  assert.equal(M.typeInfo("data_validation").group, "Transformations");
  const cfg = clean(n.config);
  assert.equal(cfg.config_version, 1);
  assert.equal(cfg.invalid_rows, "route");
  assert.equal(cfg.actual_value, "none", "values stay out of messages unless asked");
  assert.deepEqual(Object.keys(cfg.metadata), ["status", "error_count", "failed_rules", "failed_columns", "messages"]);
  assert.deepEqual(cfg.rules, []);
  assert.equal(M.summary(n), "add validation rules");
});

test("rules are saved with only the settings of their type and without the engine's own defaults", () => {
  const rules = clean({ rules: [
    { name: " age_range ", type: "range", column: "age", min: "0", max: "120", min_inclusive: true, max_inclusive: false, mandatory: false, on_null: "pass", junk: 1, expected: "x" },
    { name: "email", type: "format", column: "email", format: "email", enabled: true, mandatory: true, sensitive: true, message: "bad {column}", description: "  d  " },
    { name: "dates", type: "expression", column: "", expression: "start <= end", on_null: "fail" },
    { name: "dates2", type: "expression", expression: "a > 1", on_null: "pass" },
    { name: "prec", type: "numeric_precision", column: "p", precision: "10", scale: "2", ignore_trailing_zeros: true },
    { name: "ln", type: "length", column: "t", min_length: "", max_length: "5", trim: false },
    { name: "must", type: "null_check", column: "n", expect: "present", missing: ["null", "empty", "blank"] },
    { name: "only_null", type: "null_check", column: "n", missing: ["null"] },
    { name: "re", type: "regex", column: "c", pattern: "[A-Z]+", match: "full", case_sensitive: true, negate: false },
    { name: "list", type: "allowed_values", column: "s", values: ["A", "", "B"], case_sensitive: false },
    { name: "off", type: "data_type", column: "x", expected: "integer", check: "convertible", enabled: false },
    null, { },
  ] }).rules;
  assert.deepEqual(rules, [
    { name: "age_range", type: "range", column: "age", min: "0", max: "120", max_inclusive: false, mandatory: false },
    { name: "email", type: "format", column: "email", format: "email", sensitive: true, message: "bad {column}", description: "d" },
    { name: "dates", type: "expression", expression: "start <= end" },
    { name: "dates2", type: "expression", expression: "a > 1", on_null: "pass" },
    { name: "prec", type: "numeric_precision", column: "p", precision: 10, scale: 2 },
    { name: "ln", type: "length", column: "t", max_length: 5 },
    { name: "must", type: "null_check", column: "n" },
    { name: "only_null", type: "null_check", column: "n", missing: ["null"] },
    { name: "re", type: "regex", column: "c", pattern: "[A-Z]+" },
    { name: "list", type: "allowed_values", column: "s", values: ["A", "B"], case_sensitive: false },
    { name: "off", type: "data_type", column: "x", expected: "integer", enabled: false },
  ]);
});

test("a number that is not a number is left for the engine to explain", () => {
  const [r] = clean({ rules: [{ name: "p", type: "numeric_precision", column: "p", precision: "ten" }] }).rules;
  assert.equal(r.precision, "ten");
});

test("validation columns keep a fixed order whatever the order they were saved in, and can be switched off completely", () => {
  assert.deepEqual(M.validationColumns({ metadata: { details: "D", status: "S", messages: "" } }).map((c) => [c.key, c.name, c.type]), [["status", "S", "string"], ["details", "D", "string"]]);
  assert.equal(M.validationColumns({ metadata: { error_count: " N " } })[0].name, "N");
  assert.equal(M.validationColumns({ metadata: { error_count: "N" } })[0].type, "integer");
  const none = clean({ rules: [], metadata: { status: "" } });
  assert.deepEqual(none.metadata, {}, "an empty object is kept: it means no validation columns");
  assert.equal(M.validOutputHasColumns({ invalid_rows: "flag" }), true);
  assert.equal(M.validOutputHasColumns({ valid_metadata: true }), true);
  assert.equal(M.validOutputHasColumns({ invalid_rows: "route" }), false);
});

test("groups of rules are only saved for the combination mode, and valid_metadata not in flag mode", () => {
  assert.equal(clean({ rules: [], invalid_when: "any", invalid_groups: [["a"]] }).invalid_groups, undefined);
  assert.deepEqual(clean({ rules: [], invalid_when: "combination", invalid_groups: [["a", "", "b"], [], ["c"]] }).invalid_groups, [["a", "b"], ["c"]]);
  assert.equal(clean({ rules: [], valid_metadata: true, invalid_rows: "flag" }).valid_metadata, undefined);
  assert.equal(clean({ rules: [], valid_metadata: true, invalid_rows: "route" }).valid_metadata, true);
  assert.equal(clean({ rules: [], valid_metadata: false }).valid_metadata, undefined);
});

test("a saved Data Validation node survives load and save unchanged", () => {
  const spec = { spec_version: "1.0", nodes: [{ id: "src", type: "csv_source", config: { path: "a.csv" } },
    { id: "dv", type: "data_validation", config: { config_version: 1, invalid_rows: "route", invalid_when: "combination", invalid_groups: [["a", "b"]], actual_value: "masked",
      metadata: { status: "S", actual_values: "A" }, valid_metadata: true,
      rules: [{ name: "a", type: "null_check", column: "x" }, { name: "b", type: "range", column: "y", min: "1", min_inclusive: false }] } },
    { id: "ok", type: "csv_target", config: { path: "ok.csv", strategy: "truncate_load", confirm_truncate: true } },
    { id: "bad", type: "csv_target", config: { path: "bad.csv", strategy: "truncate_load", confirm_truncate: true } }],
  edges: [{ from: "src.out", to: "dv.in" }, { from: "dv.out", to: "ok.in" }, { from: "dv.invalid", to: "bad.in" }], layout: { src: { x: 1, y: 2 }, dv: { x: 3, y: 4 }, ok: { x: 5, y: 6 }, bad: { x: 7, y: 8 } } };
  assert.deepEqual(M.toSpec(M.fromSpec(spec)), spec);
  const model = M.fromSpec(spec);
  assert.equal(M.fromPortOf(model.edges[2]), "invalid");
  assert.deepEqual(M.upstreamsOf(model, "bad"), [{ port: "in", from: "dv", fromPort: "invalid" }]);
});

test("the canvas summary says how many rules there are and what happens to invalid records", () => {
  const s = (config) => M.summary({ type: "data_validation", config });
  assert.equal(s({ rules: [{ name: "a" }], invalid_rows: "route" }), "1 rule · routed");
  assert.equal(s({ rules: [{ name: "a" }, { name: "b" }, { name: "c", enabled: false }], invalid_rows: "reject" }), "2 rules · rejected");
  assert.equal(s({ rules: [{ name: "a" }], invalid_rows: "discard" }), "1 rule · discarded");
  assert.equal(s({ rules: [{ name: "a" }], invalid_rows: "flag" }), "1 rule · flagged");
  assert.equal(s({ rules: [{ name: "a", enabled: false }] }), "add validation rules");
});

test("a link may start at the invalid output and cannot start at a made-up output", () => {
  const model = { base: {}, nodes: [], edges: [] };
  const dv = M.addNode(model, "data_validation"), t = M.addNode(model, "csv_target");
  assert.equal(M.connect(model, dv.id, t.id, "in", "invalid").ok, true);
  assert.equal(M.connect(model, dv.id, t.id, "in", "nope").ok, false);
});

// ---- rule editor helpers
test("new rules get unique names and the defaults of their type", () => {
  const rules = [];
  for (const type of M.RULE_TYPES.map((r) => r.type)) rules.push(blankRule(type, rules));
  assert.equal(new Set(rules.map((r) => r.name)).size, rules.length);
  assert.equal(blankRule("data_type", rules).name, "data_type_2");
  assert.deepEqual(blankRule("null_check", []).missing, ["null", "empty", "blank"]);
  assert.equal(blankRule("regex", []).match, "full");
  assert.equal(blankRule("expression", []).column, "", "an expression rule keeps an empty column");
});

test("changing the type keeps the common settings and drops the old type's settings", () => {
  const r = { name: "x", type: "range", column: "age", min: "1", max: "2", mandatory: false, message: "m", sensitive: true, enabled: false, description: "d" };
  changeRuleType(r, "format");
  assert.deepEqual(r, { name: "x", type: "format", column: "age", mandatory: false, message: "m", sensitive: true, enabled: false, description: "d", format: "email" });
});

test("rule summaries read like a sentence", () => {
  assert.equal(ruleSummary({ type: "data_type", column: "a", expected: "date" }), "a is convertible to date");
  assert.equal(ruleSummary({ type: "data_type", column: "a", expected: "integer", check: "strict" }), "a is stored as integer");
  assert.equal(ruleSummary({ type: "null_check", column: "a" }), "a is required");
  assert.equal(ruleSummary({ type: "null_check", column: "a", expect: "absent" }), "a must be empty");
  assert.equal(ruleSummary({ type: "range", column: "a", min: "0", max: "10", max_inclusive: false }), "a >= 0 and < 10");
  assert.equal(ruleSummary({ type: "comparison", column: "a", operator: ">=", value: "0" }), "a >= 0");
  assert.equal(ruleSummary({ type: "numeric_precision", column: "a", precision: 10, scale: 2 }), "a: precision 10, scale 2");
  assert.equal(ruleSummary({ type: "format", column: "a", format: "postal_code" }), "a is postal code");
  assert.equal(ruleSummary({ type: "regex", column: "a", pattern: "[A-Z]+", negate: true }), "a must not match /[A-Z]+/");
  assert.equal(ruleSummary({ type: "allowed_values", column: "a", values: ["x", "y", ""] }), "a is one of 2 values");
  assert.equal(ruleSummary({ type: "expression", expression: "  start <= end " }), "start <= end");
  assert.equal(ruleSummary({ type: "data_type", expected: "date" }), "(choose a column) is convertible to date");
});

test("local hints name what is missing before the engine is asked", () => {
  const ok = { name: "a", type: "null_check", column: "x" };
  assert.deepEqual(localProblems(ok, [ok]), []);
  assert.deepEqual(localProblems({ name: "", type: "null_check", column: "x" }, []), ["Give the rule a name."]);
  assert.match(localProblems({ name: "a", type: "null_check", column: "" }, [])[0], /Choose the column/);
  const twin = { name: "a", type: "null_check", column: "y" };
  assert.match(localProblems(twin, [ok, twin])[0], /same name/);
  assert.match(localProblems({ name: "a", type: "range", column: "x" }, [])[0], /minimum, a maximum/);
  assert.match(localProblems({ name: "a", type: "regex", column: "x", pattern: "" }, [])[0], /regular expression/);
  assert.match(localProblems({ name: "a", type: "allowed_values", column: "x", values: [""] }, [])[0], /at least one value/);
  assert.deepEqual(localProblems({ name: "a", type: "expression", expression: "a > 1" }, []), [], "an expression rule needs no column");
  assert.match(localProblems({ name: "a", type: "expression", expression: " " }, [])[0], /condition/);
});

test("run statistics have readable labels", () => {
  assert.equal(statLabel("rows_invalid"), "Invalid records");
  assert.equal(statLabel("rows_to_invalid_output"), "Records sent to the invalid output");
  assert.equal(statLabel("rule_failed:age_range"), "Records failing rule age_range");
});

// ---- datatypes
const N = (id, type, config = {}) => ({ id, type, config });
const graph = (dvConfig) => ({ nodes: [N("s", "csv_source", { schema: { id: "integer", name: "string" } }), N("v", "data_validation", dvConfig), N("a", "filter"), N("b", "filter")],
  edges: [{ from: "s", to: "v", toPort: "in" }, { from: "v", to: "a", toPort: "in" }, { from: "v", to: "b", toPort: "in", fromPort: "invalid" }] });

test("datatypes: the invalid output has the validation columns, the valid output only with valid_metadata or flag", () => {
  const cfg = { metadata: { status: "S", error_count: "N" } };
  const g = graph(cfg);
  assert.deepEqual(nodeOutputTypes(g, "a", null, {}), { id: "integer", name: "string" });
  assert.deepEqual(nodeOutputTypes(g, "b", null, {}), { id: "integer", name: "string", S: "string", N: "integer" });
  assert.deepEqual(incomingTypes(g, "b", null, {}), { id: "integer", name: "string", S: "string", N: "integer" });
  assert.deepEqual(incomingTypes(g, "a", null, {}), { id: "integer", name: "string" });
  for (const on of [{ valid_metadata: true }, { invalid_rows: "flag" }]) {
    const g2 = graph({ ...cfg, ...on });
    assert.deepEqual(nodeOutputTypes(g2, "a", null, {}), { id: "integer", name: "string", S: "string", N: "integer" });
    assert.deepEqual(nodeOutputTypes(g2, "b", null, {}), { id: "integer", name: "string", S: "string", N: "integer" });
  }
});

test("linkTypes adds nothing for the ordinary output of other nodes", () => {
  const g = graph({ metadata: { status: "S" } });
  assert.deepEqual(linkTypes(g, { from: "s", fromPort: "out" }, null, {}), { id: "integer", name: "string" });
});
