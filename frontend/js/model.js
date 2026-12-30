// Mapping model: the pure logic behind the canvas (no DOM). The spec JSON is the single source of
// truth that the Python engine runs; the canvas only edits it. Layout is stored separately from logic.

import { isGeneric, concreteTypeFor, endpointSummary } from "./endpoint.js";
import { cleanSqlConfig } from "./sql_logic.js";
import { cleanRank, rankDefaults, rankSummary } from "./rank_logic.js";
import { cleanMasking, maskingDefaults, maskingSummary } from "./masking_logic.js";
import { cleanNormalizer, normalizerDefaults, normalizerSummary } from "./normalizer_logic.js";
import { cleanSequence, sequenceDefaults, sequenceSummary } from "./sequence_logic.js";
import { cleanSP, spDefaults, spSummary } from "./sp_logic.js";
import { cleanTxn, txnDefaults, txnSummary } from "./txn_logic.js";
import { cleanWs, wsDefaults, wsSummary } from "./ws_logic.js";

export const ID_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
export const COLUMN_TYPES = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
const clone = (x) => JSON.parse(JSON.stringify(x));

// ---- Data Validation (mirrors engine/ops_quality.py and engine/validation_rules.py)
/** The validation columns an invalid record carries, in the fixed order the engine uses: key, label, default field name, datatype. */
export const VALIDATION_COLUMNS = [
  { key: "status", label: "Validation status (VALID / WARNING / INVALID)", name: "VALIDATION_STATUS", type: "string" },
  { key: "error_count", label: "Number of failed rules", name: "VALIDATION_ERROR_COUNT", type: "integer" },
  { key: "failed_rules", label: "Failed rule names", name: "VALIDATION_FAILED_RULES", type: "string" },
  { key: "failed_columns", label: "Failed column names", name: "VALIDATION_FAILED_COLUMNS", type: "string" },
  { key: "expected", label: "Expected condition or format", name: "VALIDATION_EXPECTED", type: "string" },
  { key: "actual_values", label: "Actual values (needs “Show values”)", name: "VALIDATION_ACTUAL_VALUES", type: "string" },
  { key: "messages", label: "Error messages", name: "VALIDATION_MESSAGES", type: "string" },
  { key: "details", label: "All details as JSON", name: "VALIDATION_DETAILS", type: "string" },
];
export const DEFAULT_VALIDATION_COLUMNS = { status: "VALIDATION_STATUS", error_count: "VALIDATION_ERROR_COUNT", failed_rules: "VALIDATION_FAILED_RULES", failed_columns: "VALIDATION_FAILED_COLUMNS", messages: "VALIDATION_MESSAGES" };
/** The validation columns a Data Validation config adds: [{key, name, type}] in the engine's fixed order. */
export const validationColumns = (config) => {
  const meta = (config && config.metadata) || {};
  return VALIDATION_COLUMNS.filter((c) => typeof meta[c.key] === "string" && meta[c.key].trim()).map((c) => ({ key: c.key, name: meta[c.key].trim(), type: c.type }));
};
/** True when the VALID output carries the validation columns too (flag mode, or valid_metadata). */
export const validOutputHasColumns = (config) => !!config && (config.invalid_rows === "flag" || config.valid_metadata === true);
export const RULE_TYPES = [
  { type: "data_type", label: "Data type", category: "Data type" },
  { type: "null_check", label: "Null / empty / blank", category: "Null and empty" },
  { type: "range", label: "Range (min and max)", category: "Range and numeric" },
  { type: "comparison", label: "Comparison (> >= < <= = <>)", category: "Range and numeric" },
  { type: "numeric_precision", label: "Precision and scale", category: "Range and numeric" },
  { type: "length", label: "Text length", category: "Format and pattern" },
  { type: "format", label: "Standard format (email, phone, postal code ...)", category: "Format and pattern" },
  { type: "regex", label: "Regular expression", category: "Format and pattern" },
  { type: "allowed_values", label: "List of allowed values", category: "Format and pattern" },
  { type: "expression", label: "Business rule (expression)", category: "Business rule" },
];
const RULE_KEYS = {
  data_type: ["expected", "check", "format", "on_null"], null_check: ["expect", "missing"], range: ["min", "max", "min_inclusive", "max_inclusive", "value_type", "date_format", "on_null"],
  comparison: ["operator", "value", "value_type", "date_format", "on_null"], numeric_precision: ["precision", "scale", "ignore_trailing_zeros", "on_null"],
  length: ["min_length", "max_length", "trim", "on_null"], format: ["format", "country", "date_format", "on_null"], regex: ["pattern", "case_sensitive", "match", "negate", "on_null"],
  allowed_values: ["values", "case_sensitive", "negate", "on_null"], expression: ["expression", "on_null"],
};
const RULE_DEFAULTS = { check: "convertible", min_inclusive: true, max_inclusive: true, value_type: "number", ignore_trailing_zeros: true, trim: false, country: "any", case_sensitive: true, match: "full", negate: false, expect: "present" };
const INTEGER_KEYS = ["precision", "scale", "min_length", "max_length"];
/** One rule as the engine receives it: only the settings of its type, empty ones and the engine's own defaults left out. */
export function cleanRule(rule) {
  const r = { name: String(rule.name || "").trim(), type: rule.type };
  if (rule.description && String(rule.description).trim()) r.description = String(rule.description).trim();
  if (rule.enabled === false) r.enabled = false;
  if (rule.mandatory === false) r.mandatory = false;
  if (rule.sensitive === true) r.sensitive = true;
  if (rule.message && String(rule.message).trim()) r.message = String(rule.message);
  if (rule.type !== "expression" || (rule.column && String(rule.column).trim())) r.column = rule.column || "";
  for (const k of RULE_KEYS[rule.type] || []) {
    let v = rule[k];
    if (v === undefined || v === null || v === "") continue;
    if (INTEGER_KEYS.includes(k) && typeof v === "string" && v.trim() !== "" && !Number.isNaN(Number(v))) v = Number(v);
    if (k === "on_null" && v === (rule.type === "expression" ? "fail" : "pass")) continue;
    if (k === "missing" && Array.isArray(v) && v.length === 3) continue;
    if (k === "values" && Array.isArray(v)) v = v.filter((x) => x !== "" && x !== null && x !== undefined);
    if (Array.isArray(v) && !v.length) continue;
    if (k in RULE_DEFAULTS && v === RULE_DEFAULTS[k]) continue;
    r[k] = v;
  }
  return r;
}

const P1 = [{ name: "in", max: 1 }];
export const NODE_TYPES = {
  // Standard transformations: choose a connection, then the file / table / query. The connection's type decides what runs (engine/endpoints.py).
  source: { label: "Source", group: "Sources", inPorts: [], outputs: 1, color: "#2b7a78", prefix: "src",
    defaults: () => ({ connection: "" }) },
  target: { label: "Target", group: "Targets", inPorts: P1, outputs: 0, color: "#a5573a", prefix: "tgt",
    defaults: () => ({ connection: "", fields: [] }) },
  // Legacy per-technology nodes: still opened, edited and run so existing mappings keep working, but no longer offered in the palette.
  csv_source: { label: "CSV file (legacy)", legacy: true, group: "Sources", inPorts: [], outputs: 1, color: "#2b7a78", prefix: "src",
    defaults: () => ({ path: "", delimiter: ",", schema: {} }) },
  pg_source: { label: "PostgreSQL table or query (legacy)", legacy: true, group: "Sources", inPorts: [], outputs: 1, color: "#2b7a78", prefix: "src",
    defaults: () => ({ connection: "", object: "" }) },
  mysql_source: { label: "MySQL table or query (legacy)", legacy: true, group: "Sources", inPorts: [], outputs: 1, color: "#2b7a78", prefix: "src",
    defaults: () => ({ connection: "", object: "" }) },
  filter: { label: "Filter", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "flt",
    defaults: () => ({ condition: "" }) },
  expression: { label: "Expression", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "exp",
    defaults: () => ({ ports: [] }) },
  joiner: { label: "Joiner", group: "Transformations", inPorts: [{ name: "left", max: 1 }, { name: "right", max: 1 }], outputs: 1, color: "#3a6ea5", prefix: "join",
    defaults: () => ({ join_type: "inner", conditions: [{ left: "", right: "" }], right_prefix: "right_" }) },
  aggregator: { label: "Aggregator", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "agg",
    defaults: () => ({ group_by: [], aggregates: [{ name: "", function: "sum", field: "" }] }) },
  sorter: { label: "Sorter", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "srt",
    defaults: () => ({ keys: [{ field: "", order: "asc", nulls: "last" }] }) },
  hash_key: { label: "Hash Key", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "hash",
    defaults: () => ({ output: "HASH_KEY", type: "string", scope: "columns", columns: [], algorithm: "sha256", null_handling: "marker" }) },
  surrogate_key: { label: "Surrogate Key", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "sk",
    defaults: () => ({ output: "SURROGATE_KEY", type: "integer", start: 1, step: 1 }) },
  remove_null_rows: { label: "Remove Null Rows", group: "Transformations", inPorts: P1, outputs: 2, outPorts: ["out", "rejected"], color: "#3a6ea5", prefix: "rmnull",
    route: { port: "rejected", key: "rejected_rows", what: "the removed rows", unlinked: "The rejected output is no longer linked: set “Removed rows” to Discard or Count as rejected, or link it again." },
    defaults: () => ({ columns: [], remove_when: "any", rejected_rows: "discard" }) },
  deduplicate: { label: "Deduplicate", group: "Transformations", inPorts: P1, outputs: 2, outPorts: ["out", "duplicates"], color: "#3a6ea5", prefix: "dedup",
    route: { port: "duplicates", key: "duplicate_rows", what: "the duplicate rows", unlinked: "The duplicates output is no longer linked: set “Duplicate rows” to Discard, or link it again." },
    defaults: () => ({ scope: "columns", columns: [], keep: "first", null_handling: "equal", duplicate_rows: "discard" }) },
  row_existence: { label: "Row Existence", group: "Transformations", inPorts: [{ name: "primary", max: 1 }, { name: "reference", max: 1 }], outputs: 1, color: "#3a6ea5", prefix: "exists",
    defaults: () => ({ mode: "exists", conditions: [{ primary: "", reference: "", operator: "=" }], logic: "and", null_handling: "no_match" }) },
  data_validation: { label: "Data Validation", group: "Transformations", inPorts: P1, outputs: 2, outPorts: ["out", "invalid"], color: "#3a6ea5", prefix: "dv",
    route: { port: "invalid", key: "invalid_rows", what: "the invalid records", unlinked: "The invalid output is no longer linked: set “Invalid records” to Discard, Reject or Flag, or link it again." },
    defaults: () => ({ config_version: 1, rules: [], invalid_rows: "route", invalid_when: "any_mandatory", metadata: { ...DEFAULT_VALIDATION_COLUMNS }, actual_value: "none" }) },
  pivot: { label: "Pivot", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "pivot",
    defaults: () => ({ group_by: [], pivot_key: "", value: "", function: "sum", pivot_values: [], unexpected: "reject", missing: "null" }) },
  unpivot: { label: "Unpivot", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "unpiv",
    defaults: () => ({ columns: [], name_column: "ATTRIBUTE", value_column: "VALUE", value_type: "auto", convert_errors: "reject", include_nulls: false }) },
  flatten: { label: "Flatten / Explode", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "flat",
    defaults: () => ({ source: "", root: "", delimiter: "_", columns: [], explode: [], null_elements: "keep", on_error: "reject" }) },
  lookup: { label: "Lookup", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "lkp",
    defaults: () => ({ source: { connection: "" }, conditions: [{ input: "", operator: "=", lookup: "" }], advanced_conditions: [], return_fields: [], multiple_match: "first", no_match: "null", cache: { enabled: true, type: "memory", memory_mb: 100 } }) },
  router: { label: "Router", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "rtr",
    outPorts: (config) => routerPorts(config), defaults: () => ({ mode: "all_matches", groups: [] }) },
  window: { label: "Window", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "win",
    defaults: () => ({ partition_by: [], order_by: [], functions: [{ name: "", function: "row_number" }] }) },
  rank: { label: "Rank", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "rank",
    defaults: () => rankDefaults() },                                          // M32
  sql_transform: { label: "SQL Transformation", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "sqlt",
    defaults: () => ({ execution_mode: "database", connection: "", sql: "", parameters: [] }) },
  web_service: { label: "Web Service", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "ws",
    defaults: () => wsDefaults() },                                            // M33
  transaction_control: { label: "Transaction Control", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "tc",
    defaults: () => txnDefaults() },                                           // M34
  masking: { label: "Masking", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "msk",
    defaults: () => maskingDefaults() },                                       // M35
  normalizer: { label: "Normalizer", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "nrm",
    defaults: () => normalizerDefaults() },                                    // M36
  stored_procedure: { label: "Stored Procedure", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "sp",
    defaults: () => spDefaults() },                                            // M38
  sequence_generator: { label: "Sequence Generator", group: "Transformations", inPorts: P1, outputs: 1, color: "#3a6ea5", prefix: "seq",
    defaults: () => sequenceDefaults() },                                      // M37
  union: { label: "Union", group: "Transformations", inPorts: [{ name: "in", max: 50 }], outputs: 1, color: "#3a6ea5", prefix: "union", defaults: () => ({}) },
  csv_target: { label: "CSV file target (legacy)", legacy: true, group: "Targets", inPorts: P1, outputs: 0, color: "#a5573a", prefix: "tgt",
    defaults: () => ({ path: "", strategy: "truncate_load", confirm_truncate: true, fields: [] }) },
  pg_target: { label: "PostgreSQL target (legacy)", legacy: true, group: "Targets", inPorts: P1, outputs: 0, color: "#a5573a", prefix: "tgt",
    defaults: () => ({ connection: "", object: "", strategy: "upsert", keys: [], fields: [] }) },
  mysql_target: { label: "MySQL target (legacy)", legacy: true, group: "Targets", inPorts: P1, outputs: 0, color: "#a5573a", prefix: "tgt",
    defaults: () => ({ connection: "", object: "", strategy: "upsert", keys: [], fields: [] }) },
};
/**
 * The transformations offered in the left pane for one group, in alphabetical order (A-Z by the name shown, ignoring case).
 * Computed from NODE_TYPES every time, so a transformation added later is placed correctly without touching a list.
 * Legacy nodes are not offered. Only the ORDER is decided here: names, groups and types are never changed.
 */
// M49: not enumerable, because the palette lists saved Mapplets by name instead of one generic entry.
Object.defineProperty(NODE_TYPES, "mapplet", { value: { label: "Mapplet", group: "Mapplets", inPorts: P1, outputs: 1, color: "#7b4fa3", prefix: "mplt",
  defaults: () => ({ ref: "", inputs: {}, params: {} }) } });

for (const [type, label, inPorts, outputs] of [["mapplet_input", "Inputs", [], 1], ["mapplet_output", "Outputs", P1, 0]])
  Object.defineProperty(NODE_TYPES, type, { value: { label, group: "Mapplets", inPorts, outputs, color: "#7b4fa3", prefix: type, defaults: () => ({ ports: [] }) } });

export const paletteTypes = (group) => Object.entries(NODE_TYPES)
  .filter(([, info]) => info.group === group && !info.legacy)
  .sort(([ta, a], [tb, b]) => a.label.localeCompare(b.label, "en", { sensitivity: "base", numeric: true }) || (ta < tb ? -1 : ta > tb ? 1 : 0));
const UNKNOWN = { label: "Unknown node", group: "Other", inPorts: P1, outputs: 1, color: "#777", prefix: "node", defaults: () => ({}) };
export const typeInfo = (type) => NODE_TYPES[type] || UNKNOWN;

/** The kind of connection a database node uses ("postgres" or "mysql"); null for every other node type. */
export const connectionTypeOf = (nodeType) => ({ pg_source: "postgres", pg_target: "postgres", mysql_source: "mysql", mysql_target: "mysql" })[nodeType] || null;
export const isDbSource = (nodeType) => nodeType === "pg_source" || nodeType === "mysql_source";
export const isDbTarget = (nodeType) => nodeType === "pg_target" || nodeType === "mysql_target";
export const isGenericEndpoint = isGeneric;
export const isLegacyEndpoint = (nodeType) => !!(NODE_TYPES[nodeType] && NODE_TYPES[nodeType].legacy);

/**
 * The node type that actually runs a node. A standard Source / Target runs as the operator of its connection's type
 * (the designer keeps `model.connTypes = {connection name: type}`); every other node is its own type. null: the connection is not chosen / unknown yet.
 */
export function concreteType(model, node) {
  if (!node) return null;
  if (!isGeneric(node.type)) return node.type;
  const connType = ((model && model.connTypes) || {})[(node.config || {}).connection];
  return concreteTypeFor(node.type, connType);
}
/** A copy of the node that carries its concrete type and shares its config, so the existing type-specific code can serve it unchanged. */
export const effectiveNode = (model, node) => { const t = concreteType(model, node); return t && t !== node.type ? { ...node, type: t } : node; };

const endpointNode = (s) => String(s).split(".")[0];
const endpointPort = (s) => { const parts = String(s).split("."); return parts.length > 1 && parts[1] ? parts[1] : null; };
// Takes a type, or a node so that a Mapplet with several groups shows one port per group.
export const inPortsOf = (t) => typeof t !== "object" ? typeInfo(t).inPorts
  : (t.type === "mapplet" && t.config.groups?.in.length > 1 ? t.config.groups.in.map((name) => ({ name, max: 1 })) : typeInfo(t.type).inPorts);
/** Names of the output ports of a node type: ["out"] for most, ["out", "rejected"] for Remove Null Rows, none for targets. */
export const outPortsOf = (typeOrNode) => {
  const node = typeof typeOrNode === "object" && typeOrNode ? typeOrNode : null;
  const i = typeInfo(node ? node.type : typeOrNode);
  if (node?.type === "mapplet" && node.config?.groups?.out.length > 1) return node.config.groups.out;
  if (typeof i.outPorts === "function") return i.outPorts(node ? node.config || {} : {});      // the Router: one output per group
  return i.outPorts || (i.outputs > 0 ? ["out"] : []);
};
/** A node type whose second output carries rows that were set aside (Remove Null Rows: "rejected", Deduplicate: "duplicates", Data Validation: "invalid"):
 *  {port, key, what, unlinked}. `key` is the setting that must be "route" for rows to arrive there; `unlinked` is what the designer says when that
 *  link is deleted. null for every other type. */
export const routePortOf = (type) => typeInfo(type).route || null;
/** The output port an edge leaves from (stored on the edge only when it is not the usual "out"). */
export const fromPortOf = (edge) => edge.fromPort || "out";

export const DEFAULT_GROUP = "default";
const RESERVED_GROUPS = [DEFAULT_GROUP, "out"];
/** Output names of a router as the designer shows them (M39): every group with a usable, unique name in the order they were created, and the
 *  default group always LAST. The same names the engine uses (only the display order differs; links are stored by name, so nothing saved changes). */
export function routerPorts(config) {
  const names = [], seen = new Set([DEFAULT_GROUP]);
  for (const g of (config && Array.isArray(config.groups) ? config.groups : [])) {
    const n = g && g.name;
    if (typeof n === "string" && ID_RE.test(n) && !seen.has(n.toLowerCase()) && !RESERVED_GROUPS.includes(n.toLowerCase())) { names.push(n); seen.add(n.toLowerCase()); }
  }
  names.push(DEFAULT_GROUP);
  return names;
}
/** Taller nodes when there are several outputs to show. */
export const NODE_H = 62;
export const nodeHeight = (node) => Math.max(NODE_H, 16 + 22 * outPortsOf(node).length);
/** A router group is renamed: links that start at its output follow it. */
export function renameGroupPort(model, nodeId, oldName, newName) {
  for (const e of model.edges) if (e.from === nodeId && e.fromPort === oldName) e.fromPort = newName;
}
/** A router group is removed: links that start at its output are removed with it. Returns how many were removed. */
export function removeGroupPort(model, nodeId, name) {
  const before = model.edges.length;
  model.edges = model.edges.filter((e) => !(e.from === nodeId && e.fromPort === name));
  return before - model.edges.length;
}

/** A pivot value row without an empty column name (the value itself may be null: that matches NULL keys). */
function dropNullless(v) {
  const out = { value: v.value };
  if (v.column !== undefined && String(v.column).trim() !== "") out.column = String(v.column).trim();
  return out;
}

export const FLATTEN_ROOT = "$";
/** The output name of a Flatten column: the name given, else the path (without a leading $) joined by the delimiter, after the prefix. */
export function flattenColumnName(config, col) {
  if (col && col.name) return col.name;
  const c = config || {};
  const segs = String((col && col.path) || "").split(".").filter((x) => x && x !== FLATTEN_ROOT);
  return [...(c.prefix ? [c.prefix] : []), ...segs].join(c.delimiter ?? "_");
}

function dropEmpty(obj) {
  const out = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v === "" || v === null || v === undefined) continue;
    if (Array.isArray(v) && v.length === 0) continue;
    if (v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 0) continue;
    out[k] = v;
  }
  return out;
}

const whole = (v) => (typeof v === "string" && /^-?\d+$/.test(v.trim()) ? Number(v.trim()) : v);
const hasText = (x) => x && String(x.expr || "").trim() !== "";

function cleanWindow(c) {
  c.partition_by = (c.partition_by || []).filter(Boolean);
  c.order_by = (c.order_by || []).filter((k) => k && k.field).map((k) => ({ field: k.field, order: k.order || "asc", nulls: k.nulls || "last" }));
  c.functions = (c.functions || []).filter((f) => f && (f.name || f.field)).map((f) => {
    const out = { name: f.name || "", function: f.function || "row_number" };
    if (["lag", "lead", "first_value", "last_value", "running_sum", "moving_avg"].includes(out.function) && f.field) out.field = f.field;
    if (out.function === "lag" || out.function === "lead") {
      const offset = whole(f.offset);
      if (offset !== "" && offset !== undefined && offset !== null) out.offset = offset;
      if (f.default !== "" && f.default !== undefined && f.default !== null) out.default = f.default;
    }
    if (out.function === "moving_avg") {
      const pre = whole(f.preceding), fol = whole(f.following);
      if (pre !== "" && pre !== undefined && pre !== null) out.preceding = pre;
      if (fol !== "" && fol !== undefined && fol !== null) out.following = fol;
    }
    return out;
  });
}

function cleanRouter(c) {
  c.mode = c.mode || "all_matches";
  c.groups = (c.groups || []).filter((g) => g && (g.name || (g.conditions || []).some(hasText))).map((g) => ({
    name: g.name || "", match: g.match || "all", conditions: (g.conditions || []).filter(hasText).map((x) => ({ expr: x.expr })) }));
}

function cleanLookup(c) {
  const src = dropEmpty(c.source || {});
  if (src.type === "csv" || (!src.type && src.path)) delete c.override;         // an override is SQL: only a database source has one
  if ((src.type === "csv" || src.path) && src.schema) src.schema = Object.fromEntries(Object.entries(src.schema).filter(([k]) => k));
  c.source = dropEmpty(src);
  c.conditions = (c.conditions || []).filter((x) => x && (x.input || x.lookup)).map((x) => {
    const q = { input: x.input || "", operator: x.operator || "=", lookup: /^\s*IS\s+(NOT\s+)?NULL\s*$/i.test(x.operator || "") ? "" : x.lookup || "" };
    if (String(x.boolean || "").toUpperCase() === "OR") q.boolean = "OR";                 // AND is the default and is not stored (M29 shape)
    return q;
  });
  c.advanced_conditions = (c.advanced_conditions || []).filter(hasText).map((x) => ({ expr: x.expr }));
  c.return_fields = (c.return_fields || []).filter((f) => f && f.field).map((f) => dropEmpty({ field: f.field, output: f.output, default: f.default, include: f.include === false ? false : undefined, type: f.type }));
  if (typeof c.override === "string" && c.override.trim() === "") delete c.override;
  if (c.cache && typeof c.cache === "object") { c.cache = dropEmpty(c.cache); if (!Object.keys(c.cache).length) delete c.cache; } else delete c.cache;
}

/** What the engine receives for a node: empty optional values are removed. */
export function cleanConfig(type, config) {
  const c = clone(config || {});
  if (Array.isArray(c.outputs)) c.outputs = c.outputs.filter((o) => o && (o.name || o.expr)).map((o) => dropEmpty(o));
  if (Array.isArray(c.fields)) c.fields = c.fields.filter((f) => f && f.target && f.source).map((f) => ({ target: f.target, source: f.source }));
  if (c.strategy !== "truncate_load") delete c.confirm_truncate;
  if (c.operation && typeof c.operation === "object") {          // the target operation: drop empty optional values, numbers typed as text become numbers
    const op = dropEmpty(c.operation);
    for (const key of ["batch_size", "commit_interval", "max_retries"]) if (typeof op[key] === "string") op[key] = op[key].trim() === "" ? undefined : Number(op[key]);
    if (op.enabled === true) delete op.enabled;
    c.operation = dropEmpty(op);
  }
  if (Array.isArray(c.conditions) && type === "row_existence") c.conditions = c.conditions.filter((x) => x && (x.primary || x.reference)).map((x) => ({ primary: x.primary || "", reference: x.reference || "", operator: x.operator || "=" }));
  else if (type === "joiner" && Array.isArray(c.conditions)) c.conditions = c.conditions.filter((x) => x && (x.left || x.right)).map((x) => ({ left: x.left || "", right: x.right || "" }));
  if (type === "joiner") {
    if (c.condition_mode !== "advanced") delete c.condition_mode;                  // simple is the default and is not stored
    if (Array.isArray(c.output_columns)) {
      c.output_columns = c.output_columns.filter((o) => o && o.name && (o.side === "left" || o.side === "right")).map((o) => {
        const q = { side: o.side, name: o.name };
        if (o.output && o.output !== o.name) q.output = o.output;
        if (o.include === false) q.include = false;
        return q;
      });
    } else delete c.output_columns;
  }
  if (type === "window") cleanWindow(c);
  if (type === "rank") cleanRank(c);                                          // M32
  if (type === "transaction_control") cleanTxn(c);                            // M34
  if (type === "masking") cleanMasking(c);                                    // M35
  if (type === "normalizer") cleanNormalizer(c);                              // M36
  if (type === "stored_procedure") cleanSP(c);                                // M38
  if (type === "sequence_generator") cleanSequence(c);                        // M37
  if (type === "web_service") return cleanWs(c);                              // M33: credentials are kept only as secret references
  if (type === "router") cleanRouter(c);
  if (type === "lookup") cleanLookup(c);
  if (type === "sql_transform") return cleanSqlConfig(c);                     // M31: its own settings are cleaned in sql_logic.js
  if (Array.isArray(c.keys) && type === "sorter") c.keys = c.keys.filter((k) => k && k.field).map((k) => ({ field: k.field, order: k.order || "asc", nulls: k.nulls || "last" }));
  if (Array.isArray(c.ports)) {
    c.ports = c.ports.filter((p) => p && p.name).map((p) => {
      const q = { name: p.name };
      if (p.variable) q.variable = true;                     // a variable is never input or output
      else { if (p.input) q.input = true; if (p.output) q.output = true; }
      const calculated = p.variable || !p.input;              // a variable always calculates, whatever stale flags it carries
      if (calculated && p.expr) q.expr = p.expr;             // an input port has no expression of its own
      if (calculated && p.type) q.type = p.type;
      return q;
    });
  }
  if (Array.isArray(c.group_by)) c.group_by = c.group_by.filter(Boolean);
  if (type === "hash_key" || type === "remove_null_rows") {
    if (Array.isArray(c.columns)) c.columns = c.columns.filter(Boolean);
    if (Array.isArray(c.exclude)) c.exclude = c.exclude.filter(Boolean);
    if (type === "hash_key") {
      if (c.scope === "row") delete c.columns; else delete c.exclude;       // each scope has its own list; the other would be refused
      if (c.type !== "string") delete c.length;
      if (c.salt === "" ) delete c.salt;
      for (const key of ["length", "start", "step", "width"]) if (typeof c[key] === "string") c[key] = c[key].trim() === "" ? undefined : Number(c[key]);
    }
  }
  if (type === "data_validation") {
    c.rules = (Array.isArray(c.rules) ? c.rules : []).filter((r) => r && (r.name || r.type)).map(cleanRule);
    const meta = {};
    for (const col of validationColumns(c)) meta[col.key] = col.name;
    c.metadata = meta;                                   // an empty object is kept: it means "no validation columns"
    if (c.invalid_when !== "combination") delete c.invalid_groups;
    else c.invalid_groups = (Array.isArray(c.invalid_groups) ? c.invalid_groups : []).map((g) => (Array.isArray(g) ? g.filter(Boolean) : [])).filter((g) => g.length);
    if (c.valid_metadata !== true || c.invalid_rows === "flag") delete c.valid_metadata;
    if (c.actual_value === "none") c.actual_value = "none";
  }
  if (type === "pivot") {
    if (Array.isArray(c.pivot_values)) c.pivot_values = c.pivot_values.filter((v) => v && (v.value === null || (v.value !== undefined && String(v.value).trim() !== ""))).map((v) => dropNullless(v));
    if (c.function === "count_all") delete c.value;
    if (c.unexpected !== "other") delete c.other_column;
  }
  if (type === "unpivot") {
    if (Array.isArray(c.columns)) c.columns = c.columns.filter(Boolean);
    if (Array.isArray(c.id_columns)) c.id_columns = c.id_columns.filter(Boolean);
    if (c.id_columns && !c.id_columns.length) delete c.id_columns;
    if (c.labels && typeof c.labels === "object") {
      const keep = {};
      for (const [k, v] of Object.entries(c.labels)) if (c.columns && c.columns.includes(k) && v !== "" && v != null) keep[k] = v;
      c.labels = keep;
    }
    if (c.value_type === "auto") delete c.convert_errors;
    if (c.include_nulls !== true) delete c.include_nulls;
  }
  if (type === "deduplicate") {
    for (const key of ["columns", "exclude", "output_columns"]) if (Array.isArray(c[key])) c[key] = c[key].filter(Boolean);
    if (c.scope === "all") delete c.columns; else delete c.exclude;                    // each scope has its own list; the other would be refused
    if (Array.isArray(c.sort)) c.sort = c.sort.filter((k) => k && k.field).map((k) => ({ field: k.field, order: k.order || "asc", nulls: k.nulls || "last" }));
    if (c.keep !== "sorted_first" && c.keep !== "sorted_last") delete c.sort;           // a retention rule has only the settings it uses
    if (c.keep !== "min" && c.keep !== "max") delete c.value_column;
  }
  if (type === "row_existence") {
    if (Array.isArray(c.output_columns)) c.output_columns = c.output_columns.filter(Boolean);
    if (typeof c.expression === "string" && c.expression.trim() === "") delete c.expression;
  }
  if (type === "flatten") {
    c.columns = (Array.isArray(c.columns) ? c.columns : []).filter((x) => x && typeof x.path === "string" && x.path !== "").map((x) => {
      const q = { path: x.path.trim() };
      if (x.name) q.name = x.name;
      if (x.type && x.type !== "auto") q.type = x.type;
      if (x.include === false) q.include = false;
      return q;
    });
    c.explode = (Array.isArray(c.explode) ? c.explode : []).filter((x) => x && typeof x.path === "string" && x.path.trim() !== "").map((x) => {
      const q = { path: x.path.trim() };
      if (x.on_empty && x.on_empty !== "drop") q.on_empty = x.on_empty;
      if (x.on_null && x.on_null !== "drop") q.on_null = x.on_null;
      if (x.on_null === "drop" && x.on_empty && x.on_empty !== "drop") q.on_null = "drop";   // the engine's default for on_null follows on_empty: say it when they differ
      if (x.index_field) q.index_field = x.index_field;
      return q;
    });
    if (c.explode.length < 2) delete c.combine;
    if (typeof c.max_rows_per_record === "string") c.max_rows_per_record = c.max_rows_per_record.trim() === "" ? undefined : Number(c.max_rows_per_record);
    if (c.delimiter === "_") delete c.delimiter;
    if (c.root === "") delete c.root;
    if (c.null_elements === "keep") delete c.null_elements;
    if (c.on_error === "reject") delete c.on_error;
  }
  if (type === "surrogate_key") {
    for (const key of ["start", "step", "width"]) if (typeof c[key] === "string") c[key] = c[key].trim() === "" ? undefined : Number(c[key]);
    if (c.type !== "string") { delete c.prefix; delete c.width; }
  }
  if (Array.isArray(c.aggregates)) c.aggregates = c.aggregates.filter((a) => a && (a.name || a.field)).map((a) => dropEmpty(a.function === "count_all" ? { name: a.name, function: a.function } : a));
  const cleaned = dropEmpty(c);
  if (type === "data_validation") { cleaned.metadata = c.metadata; if (!cleaned.rules) cleaned.rules = []; }
  if (type === "flatten") {
    if (Array.isArray(config.keep_fields)) cleaned.keep_fields = config.keep_fields.filter(Boolean);   // an empty list means "keep no incoming field": it must not be dropped
    else delete cleaned.keep_fields;
  }
  if (type === "normalizer") {                                                   // M36: "" (no occurrence field) and [] (no group yet / keep nothing) mean something: dropEmpty must not remove them
    cleaned.occurrence_field = c.occurrence_field;
    cleaned.groups = c.groups || [];
    if (Array.isArray(c.keep)) cleaned.keep = c.keep; else delete cleaned.keep;
  }
  if (type === "sequence_generator") if (c.currval_field === "") cleaned.currval_field = "";     // M37: "" (no CURRVAL column) means something: dropEmpty must not remove it
  if (Array.isArray(config && config.ports) && !cleaned.ports) cleaned.ports = [];   // an empty port list is still the port style
  return cleaned;
}

/** Turns an older expression node (every incoming field passes through, outputs are added) into the port table. */
export function legacyToPorts(config, incoming) {
  const outputs = ((config && config.outputs) || []).filter((o) => o && o.name);
  if (!incoming || !incoming.length) return { ok: false, reason: "The incoming fields are not known yet: connect this node's input and wait a moment." };
  const clash = outputs.map((o) => o.name).filter((n) => incoming.includes(n));
  if (clash.length) return { ok: false, reason: `These outputs replace an incoming field of the same name: ${clash.join(", ")}. Rename them first, then convert.` };
  const ports = incoming.map((f) => ({ name: f, input: true, output: true }));
  for (const o of outputs) {
    const p = { name: o.name, output: true, expr: o.expr || "" };
    if (o.type) p.type = o.type;
    ports.push(p);
  }
  return { ok: true, ports };
}

export function fromSpec(spec) {
  const { nodes = [], edges = [], layout = {}, ...base } = clone(spec || {});
  const model = { base, nodes: [], edges: [] };
  for (const n of nodes) {
    const pos = layout[n.id] || {};
    model.nodes.push({ id: n.id, type: n.type, config: n.config || {}, x: pos.x, y: pos.y });
  }
  for (const e of edges) {
    const target = model.nodes.find((n) => n.id === endpointNode(e.to));
    const ports = target ? inPortsOf(target) : P1;
    const edge = { from: endpointNode(e.from), to: endpointNode(e.to), toPort: endpointPort(e.to) || (ports[0] ? ports[0].name : "in") };
    const fromPort = endpointPort(e.from);
    if (fromPort && fromPort !== "out") edge.fromPort = fromPort;
    model.edges.push(edge);
  }
  autoLayout(model, false);
  return model;
}

export function toSpec(model) {
  const spec = clone(model.base);
  spec.spec_version = spec.spec_version || "1.0";
  if (Array.isArray(spec.parameters)) {
    spec.parameters = spec.parameters.filter((p) => p && p.name).map((p) => dropEmpty({ ...p, default: p.default === undefined ? "" : String(p.default) }));
    if (!spec.parameters.length) delete spec.parameters;
  }
  if (spec.settings) {
    spec.settings = dropEmpty(spec.settings);
    if (!Object.keys(spec.settings).length) delete spec.settings;
  }
  spec.nodes = model.nodes.map((n) => ({ id: n.id, type: n.type, config: cleanConfig(n.type, n.config) }));
  spec.edges = model.edges.map((e) => ({ from: `${e.from}.${fromPortOf(e)}`, to: `${e.to}.${e.toPort || "in"}` }));
  spec.layout = Object.fromEntries(model.nodes.map((n) => [n.id, { x: Math.round(n.x), y: Math.round(n.y) }]));
  return spec;
}

// Problems that stop a mapping from being saved or run (the engine words them with these phrases): a datatype mismatch or a column name conflict.
export const SAVE_BLOCKERS = ["data type mismatch", "column name conflict"];
export const saveBlockers = (messages) => (messages || []).filter((m) => SAVE_BLOCKERS.some((p) => String(m).includes(p)));

export const getNode = (model, id) => model.nodes.find((n) => n.id === id);
export const upstreamOf = (model, id) => (model.edges.find((e) => e.to === id) || {}).from || null;
/** [{port, from}] for every link arriving at the node. */
export const upstreamsOf = (model, id) => model.edges.filter((e) => e.to === id).map((e) => ({ port: e.toPort, from: e.from, fromPort: fromPortOf(e) }));
export const downstreamOf = (model, id) => model.edges.filter((e) => e.from === id).map((e) => e.to);

export function newId(model, type) {
  const prefix = typeInfo(type).prefix;
  for (let n = 1; ; n++) {
    const id = `${prefix}_${n}`;
    if (!getNode(model, id)) return id;
  }
}

export function addNode(model, type, x = 80, y = 80) {
  if (!NODE_TYPES[type]) throw new Error(`unknown node type ${type}`);
  const node = { id: newId(model, type), type, config: NODE_TYPES[type].defaults(), x, y };
  model.nodes.push(node);
  return node;
}

function reaches(model, from, to) {
  const seen = new Set();
  const stack = [from];
  while (stack.length) {
    const cur = stack.pop();
    if (cur === to) return true;
    if (seen.has(cur)) continue;
    seen.add(cur);
    stack.push(...downstreamOf(model, cur));
  }
  return false;
}

/** Try to link two nodes at a named input port (default: the target's first port). Mirrors the engine's graph rules. */
export function connect(model, from, to, toPort, fromPort = "out") {
  const a = getNode(model, from), b = getNode(model, to);
  if (!a || !b) return { ok: false, reason: "unknown node" };
  if (from === to) return { ok: false, reason: "a node cannot connect to itself" };
  if (typeInfo(a.type).outputs < 1) return { ok: false, reason: `${typeInfo(a.type).label} has no output` };
  if (!outPortsOf(a).includes(fromPort)) return { ok: false, reason: `${typeInfo(a.type).label} has no output called ${fromPort}` };
  const ports = inPortsOf(b);
  if (!ports.length) return { ok: false, reason: `${typeInfo(b.type).label} has no input` };
  const port = toPort || ports[0].name;
  const def = ports.find((p) => p.name === port);
  if (!def) return { ok: false, reason: `${typeInfo(b.type).label} has no input called ${port}` };
  if (model.edges.some((e) => e.from === from && e.to === to && e.toPort === port && fromPortOf(e) === fromPort)) return { ok: false, reason: "these nodes are already connected" };
  const taken = model.edges.filter((e) => e.to === to && e.toPort === port).length;
  if (taken >= def.max) return { ok: false, reason: `${to} already has an input${ports.length > 1 ? ` on ${port}` : ""}: remove the existing link first` };
  if (reaches(model, to, from)) return { ok: false, reason: "this link would create a cycle" };
  const edge = { from, to, toPort: port };
  if (fromPort !== "out") edge.fromPort = fromPort;
  model.edges.push(edge);
  return { ok: true };
}

export function removeEdge(model, from, to, toPort, fromPort) {
  model.edges = model.edges.filter((e) => !(e.from === from && e.to === to && (toPort === undefined || e.toPort === toPort) && (fromPort === undefined || fromPortOf(e) === fromPort)));
}

export function removeNode(model, id) {
  model.nodes = model.nodes.filter((n) => n.id !== id);
  model.edges = model.edges.filter((e) => e.from !== id && e.to !== id);
}

/** Why a node cannot take this id, or null. Used by renameNode and by panels that say so while the name is typed. */
export function renameProblem(model, oldId, newIdValue) {
  if (newIdValue === oldId) return null;
  if (!ID_RE.test(newIdValue)) return "ids use letters, digits and underscore, and start with a letter or underscore";
  if (getNode(model, newIdValue)) return `${newIdValue} is already used`;
  return null;
}

export function renameNode(model, oldId, newIdValue) {
  const node = getNode(model, oldId);
  if (!node) return { ok: false, reason: "unknown node" };
  if (newIdValue === oldId) return { ok: true };
  const reason = renameProblem(model, oldId, newIdValue);
  if (reason) return { ok: false, reason };
  node.id = newIdValue;
  for (const e of model.edges) {
    if (e.from === oldId) e.from = newIdValue;
    if (e.to === oldId) e.to = newIdValue;
  }
  return { ok: true };
}

function depthOf(model, id, memo, visiting) {
  if (memo.has(id)) return memo.get(id);
  if (visiting.has(id)) return 0;
  visiting.add(id);
  const parents = model.edges.filter((e) => e.to === id).map((e) => e.from);
  const d = parents.length ? 1 + Math.max(...parents.map((p) => depthOf(model, p, memo, visiting))) : 0;
  visiting.delete(id);
  memo.set(id, d);
  return d;
}

/** Left-to-right layout by depth. Only nodes without a saved position move, unless force is true. */
export function autoLayout(model, force = false) {
  const memo = new Map();
  const columns = new Map();
  for (const n of model.nodes) {
    const d = depthOf(model, n.id, memo, new Set());
    if (!columns.has(d)) columns.set(d, []);
    columns.get(d).push(n);
  }
  for (const [d, nodes] of columns) {
    nodes.forEach((n, i) => {
      if (force || !Number.isFinite(n.x) || !Number.isFinite(n.y)) {
        n.x = 60 + d * 225;
        n.y = 60 + i * 110;
      }
    });
  }
}

/** Short text under the node title. */
export function summary(node) {
  const c = node.config || {};
  const cut = (s, n = 26) => (String(s).length > n ? String(s).slice(0, n - 1) + "…" : String(s));
  switch (node.type) {
    case "source": case "target": return endpointSummary(node);
    case "csv_source": return c.path ? cut(c.path) : "choose a file";
    case "pg_source": case "mysql_source": return c.object ? cut(c.object) : c.query ? "SQL query" : "choose a table";
    case "filter": return c.condition ? cut(c.condition) : "add a condition";
    case "expression": {
      if (Array.isArray(c.ports)) {
        const out = c.ports.filter((p) => p.output).length, vars = c.ports.filter((p) => p.variable).length;
        return out || vars ? `${out} OUT${vars ? ` · ${vars} VAR` : ""}` : "add ports";
      }
      const n = (c.outputs || []).filter((o) => o.name).length;
      return n ? `${n} output field${n > 1 ? "s" : ""}` : "add output fields";
    }
    case "joiner": { if (c.condition_mode === "advanced") return `${c.join_type || "inner"} · advanced condition`; const k = (c.conditions || []).filter((x) => x.left && x.right).map((x) => `${x.left}=${x.right}`).join(", "); return k ? `${c.join_type || "inner"} on ${cut(k, 16)}` : "add join conditions"; }
    case "aggregator": { const g = (c.group_by || []).length, n = (c.aggregates || []).filter((a) => a.name).length; return n || g ? `${g ? `group by ${g} · ` : ""}${n} value${n === 1 ? "" : "s"}` : "add aggregates"; }
    case "sorter": { const k = (c.keys || []).filter((x) => x.field).map((x) => x.field).join(", "); return k ? cut(`by ${k}`) : "add sort keys"; }
    case "hash_key": {
      if (!c.output) return "name the hash field";
      const what = c.scope === "row" ? "entire row" : (c.columns || []).filter(Boolean).length ? `${(c.columns || []).filter(Boolean).length} field${(c.columns || []).filter(Boolean).length === 1 ? "" : "s"}` : null;
      return what ? cut(`${c.output} ← ${what}`) : "choose fields to hash";
    }
    case "surrogate_key": return c.output ? cut(`${c.output} from ${c.start ?? 1}`) : "name the key field";
    case "remove_null_rows": {
      const n = (c.columns || []).filter(Boolean).length;
      if (!n) return "choose fields to check";
      const route = c.rejected_rows === "route" ? " · routed" : c.rejected_rows === "reject" ? " · rejected" : "";
      return `${c.remove_when === "all" ? "all" : "any"} of ${n} null${route}`;
    }
    case "data_validation": {
      const rules = (c.rules || []).filter((r) => r && r.enabled !== false), n = rules.length;
      if (!n) return "add validation rules";
      const how = { route: " · routed", discard: " · discarded", reject: " · rejected", flag: " · flagged" }[c.invalid_rows || "route"];
      return cut(`${n} rule${n === 1 ? "" : "s"}${how}`);
    }
    case "pivot": {
      const n = (c.pivot_values || []).filter((v) => v && (v.value === null || String(v.value ?? "").trim() !== "")).length;
      if (!c.pivot_key) return "choose the pivot key";
      return n ? cut(`${c.function || "sum"} · ${n} column${n === 1 ? "" : "s"} by ${c.pivot_key}`) : "add pivot values";
    }
    case "unpivot": {
      const n = (c.columns || []).filter(Boolean).length;
      return n ? cut(`${n} column${n === 1 ? "" : "s"} → ${c.name_column || "ATTRIBUTE"}, ${c.value_column || "VALUE"}`) : "choose columns to unpivot";
    }
    case "deduplicate": {
      const keys = c.scope === "all" ? "all fields" : (c.columns || []).filter(Boolean).length ? ((c.columns || []).filter(Boolean).length === 1 ? c.columns.filter(Boolean)[0] : `${c.columns.filter(Boolean).length} fields`) : null;
      if (!keys) return "choose the key fields";
      const keep = { first: "keep first", last: "keep last", min: `smallest ${c.value_column || "?"}`, max: `largest ${c.value_column || "?"}`, sorted_first: "first by sort", sorted_last: "last by sort" }[c.keep || "first"] || "keep first";
      return cut(`${keys} · ${keep}`);
    }
    case "row_existence": {
      const k = (c.conditions || []).filter((x) => x && x.primary && x.reference).map((x) => `${x.primary}${x.operator && x.operator !== "=" ? x.operator : "="}${x.reference}`).join(c.logic === "or" ? " or " : ", ");
      const what = c.mode === "not_exists" ? "not exists" : "exists";
      if (k) return cut(`${what} · ${k}`);
      return c.expression && String(c.expression).trim() ? cut(`${what} · expression`) : "add match conditions";
    }
    case "flatten": {
      const n = (c.columns || []).filter((x) => x && x.path && x.include !== false).length, a = (c.explode || []).filter((x) => x && x.path).length;
      if (!c.source) return "choose the JSON field";
      if (!n) return "add columns";
      return cut(`${c.source} → ${n} column${n === 1 ? "" : "s"}${a ? ` · ${a} array${a === 1 ? "" : "s"}` : ""}`);
    }
    case "window": { const n = (c.functions || []).filter((f) => f && f.name).length; const p = (c.partition_by || []).filter(Boolean); return n ? `${n} function${n === 1 ? "" : "s"}${p.length ? ` by ${cut(p.join(", "), 14)}` : ""}` : "add functions"; }
    case "rank": return rankSummary(c);                                     // M32
    case "transaction_control": return txnSummary(c);                       // M34
    case "masking": return maskingSummary(c);                               // M35
    case "normalizer": return normalizerSummary(c);                         // M36
    case "stored_procedure": return spSummary(c);                           // M38
    case "sequence_generator": return sequenceSummary(c);                   // M37
    case "web_service": return wsSummary(c);                                // M33
    case "router": { const g = (c.groups || []).filter((x) => x && x.name).length; return `${g} group${g === 1 ? "" : "s"} + default`; }
    case "lookup": {
      const s = c.source || {}, isDbSrc = s.type ? s.type !== "csv" : !s.path, where = isDbSrc ? (c.override ? "SQL override" : s.object) : s.path;
      const k = (c.conditions || []).filter((x) => x && x.input && x.lookup).map((x) => `${x.input}${x.operator && x.operator !== "=" ? x.operator : "="}${x.lookup}`).join(", ");
      return where ? cut(k || (c.advanced_conditions || []).length ? `${where} · ${k || "advanced"}` : where) : "choose a lookup source";
    }
    case "union": return "stacks its inputs";
    case "csv_target": return c.path ? `${cut(c.path, 18)} · ${c.strategy || ""}` : "choose a file";
    case "pg_target": case "mysql_target": {
      if (!c.object) return "choose a table";
      const op = c.operation && c.operation.enabled !== false && c.operation.mode;
      return `${cut(c.object, 18)} · ${op ? op.replace("_", " ") : c.strategy || ""}`;
    }
    default: return node.type;
  }
}

/** The third line of a node on the canvas after a run. */
export function statLine(stat, type) {
  const d = stat.details || {};
  if (type === "row_existence" && d.primary_in !== undefined) return `primary ${d.primary_in} · ref ${d.reference_in} · out ${stat.rows_out}${stat.rejected ? ` · rejected ${stat.rejected}` : ""}`;
  const removed = d.rows_removed || d.duplicates_found;
  const label = d.duplicates_found ? "duplicates" : "removed";
  return `in ${stat.rows_in} · out ${stat.rows_out}${removed ? ` · ${label} ${removed}` : ""}${stat.rejected ? ` · rejected ${stat.rejected}` : ""}${stat.written ? ` · written ${stat.written}` : ""}`;
}

/** Validation messages from the engine look like "[node_id] message". Group them by node. */
export function errorsByNode(errors) {
  const out = {};
  for (const e of errors || []) {
    const m = /^\[([A-Za-z0-9_]+)\]\s*(.*)$/.exec(e);
    const key = m ? m[1] : "_general";
    (out[key] = out[key] || []).push(m ? m[2] : e);
  }
  return out;
}
