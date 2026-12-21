// M27: dedicated transformation icons and the alphabetical palette (pure logic; the designer-level checks are in render.test.js).
import test from "node:test";
import assert from "node:assert/strict";
import { installDom, find, text } from "./dom_stub.js";

installDom();
const M = await import("../../frontend/js/model.js");
const { NODE_LOOK, lookOf, nodeIcon } = await import("../../frontend/js/node_icons.js");
const { hasIcon, iconPath } = await import("../../frontend/js/components.js");

const offered = Object.entries(M.NODE_TYPES).filter(([, i]) => !i.legacy);
const GROUPS = ["Sources", "Transformations", "Targets"];

test("M27 icons: every offered transformation has its own look, and every glyph it names is drawn", () => {
  for (const [type] of offered) {
    assert.ok(NODE_LOOK[type], `${type} has an entry in NODE_LOOK`);
    const [color, name] = NODE_LOOK[type];
    assert.match(color, /^#[0-9A-Fa-f]{6}$/, `${type}: colour`);
    assert.ok(hasIcon(name), `${type}: icon "${name}" is drawn`);
    assert.notEqual(iconPath(name), iconPath("flow"), `${type}: not the generic fallback glyph`);
  }
});

test("M27 icons: no two transformations share an icon unless they are the same kind of step", () => {
  const byIcon = {};
  for (const [type] of offered) (byIcon[NODE_LOOK[type][1]] ||= []).push(type);
  // Pivot / Unpivot, Hash Key / Surrogate Key and the rest each have a glyph of their own.
  for (const [name, types] of Object.entries(byIcon)) assert.equal(types.length, 1, `icon "${name}" is used by ${types.join(", ")}`);
});

test("M27 icons: legacy nodes that still open look like the standard Source / Target; unknown types fall back to the group look", () => {
  for (const t of ["csv_source", "pg_source", "mysql_source"]) assert.deepEqual(lookOf(t), NODE_LOOK.source);
  for (const t of ["csv_target", "pg_target", "mysql_target"]) assert.deepEqual(lookOf(t), NODE_LOOK.target);
  assert.deepEqual(lookOf("brand_new", { group: "Transformations" }), ["#3B82F6", "flow"]);
  assert.deepEqual(lookOf("brand_new", { group: "Sources" }), ["#0891B2", "database"]);
});

test("M27 icons: nodeIcon draws one small tinted tile with the glyph, carrying the type for tests and scripts", () => {
  const el = nodeIcon("filter", { info: M.NODE_TYPES.filter, size: 16 });
  assert.ok(el.classList.contains("nodeicon"));
  assert.equal(el.attrs["data-node-type"], "filter"); assert.equal(el.attrs["data-icon"], "filter");
  assert.match(el.attrs.style, /--nc:#7C3AED/);
  const svg = find(el, (e) => e.tagName === "svg");
  assert.equal(svg.attrs.width, "16"); assert.equal(svg.attrs["aria-hidden"], "true");
  assert.equal(text(el), "", "the icon carries no text of its own, so it cannot change a name");
  assert.ok(nodeIcon("filter", { size: 18, className: "lg" }).classList.contains("lg"));
});

test("M27 order: every group is listed A-Z by name, computed from NODE_TYPES", () => {
  for (const g of GROUPS) {
    const labels = M.paletteTypes(g).map(([, i]) => i.label);
    assert.deepEqual(labels, [...labels].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" })), g);
    assert.ok(labels.length > 0, g);
  }
  assert.deepEqual(M.paletteTypes("Transformations").map(([t]) => t), ["aggregator", "data_validation", "deduplicate", "expression", "filter", "flatten", "hash_key", "joiner", "lookup", "masking", "normalizer", "pivot", "rank", "remove_null_rows", "router", "row_existence", "sequence_generator", "sorter", "sql_transform", "stored_procedure", "surrogate_key", "transaction_control", "union", "unpivot", "web_service", "window"]);
});

test("M27 order: nothing but the order changes - same types, names, groups; legacy nodes stay hidden", () => {
  const shown = GROUPS.flatMap((g) => M.paletteTypes(g).map(([t]) => t)).sort();
  assert.deepEqual(shown, offered.map(([t]) => t).sort(), "every offered node type is listed exactly once");
  for (const [type, info] of GROUPS.flatMap((g) => M.paletteTypes(g))) assert.equal(info, M.NODE_TYPES[type], "the very same definition, not a copy");
  assert.ok(!GROUPS.flatMap((g) => M.paletteTypes(g)).some(([, i]) => i.legacy));
});

test("M27 order: a transformation added later sorts itself in, ignoring case", () => {
  M.NODE_TYPES.zz_test = { label: "bucket Maker", group: "Transformations", inPorts: [], outputs: 1, defaults: () => ({}) };
  M.NODE_TYPES.zz_test2 = { label: "Zebra", group: "Transformations", inPorts: [], outputs: 1, defaults: () => ({}) };
  try {
    const labels = M.paletteTypes("Transformations").map(([, i]) => i.label);
    assert.equal(labels[labels.indexOf("bucket Maker") - 1], "Aggregator", "'bucket Maker' goes after Aggregator and before Data Validation");
    assert.equal(labels[labels.length - 1], "Zebra");
  } finally { delete M.NODE_TYPES.zz_test; delete M.NODE_TYPES.zz_test2; }
});
