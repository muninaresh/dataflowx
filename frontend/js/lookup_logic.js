// M30: the Lookup properties' rules, without any DOM (lookup_ui.js draws them). Pure functions over the node's config, so they can be tested directly.
// Nothing here is a second implementation of the engine: it only decides what the panel shows (counts, problems, defaults). The engine validates and runs.

export const COLUMN_TYPE_LIST = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** [stored value, label]. A "<>" saved by an older version is shown as !=. */
export const CONDITION_OPERATORS = [["=", "="], ["<>", "!="], [">", ">"], [">=", ">="], ["<", "<"], ["<=", "<="], ["IN", "IN"], ["NOT IN", "NOT IN"], ["IS NULL", "IS NULL"], ["IS NOT NULL", "IS NOT NULL"]];
export const OPERATOR_HELP = {
  "=": "Equal. Fast: uses a hash index when the conditions are joined by AND.",
  "<>": "Not equal.", ">": "Greater than.", ">=": "Greater than or equal.", "<": "Less than.", "<=": "Less than or equal.",
  IN: "The lookup value is a comma separated list (N,S,E) and the incoming value is one of its items.",
  "NOT IN": "The incoming value is not one of the items of the lookup value's comma separated list.",
  "IS NULL": "True when the incoming field is empty (NULL). The lookup field is not used.",
  "IS NOT NULL": "True when the incoming field has a value. The lookup field is not used.",
};
export const BOOLEANS = ["AND", "OR"];
export const isUnary = (op) => op === "IS NULL" || op === "IS NOT NULL";
/** The operator the engine will read for what is stored (words in any case, != as <>). */
export const operatorOf = (op) => { const t = String(op || "=").trim().split(/\s+/).join(" "); const u = /^[A-Za-z]/.test(t) ? t.toUpperCase() : t; return u === "!=" ? "<>" : u; };

export const MULTIPLE_MATCH = [
  ["first", "Return First Row", "The first matching lookup row, in the order of the lookup source."],
  ["last", "Return Last Row", "The last matching lookup row, in the order of the lookup source."],
  ["any", "Return Any Row", "Takes the first matching row it finds and stops looking: the fastest choice when it does not matter which one."],
  ["all", "Return All Rows", "One output row for every matching lookup row. The number of rows can grow."],
  ["error", "Report Error", "The incoming row is rejected as LOOKUP_MULTIPLE_MATCH; the mapping's error policy decides whether the run goes on."],
];
export const NO_MATCH = [
  ["null", "Return Empty Values / Defaults", "The added fields are empty, or take their Default Value."],
  ["ignore", "Ignore Row", "The incoming row is dropped silently (it is counted as filtered)."],
  ["reject", "Reject Row", "The incoming row is rejected as LOOKUP_NO_MATCH and the run goes on (subject to the error policy)."],
  ["error", "Report Error", "The run stops with an error at the first incoming row that has no match, and every target is rolled back."],
];
export const matchHint = (list, value) => (list.find((o) => o[0] === value) || [])[2] || "";
/** Settings that came from a hand-edited mapping and that this version does not know: said out loud instead of silently shown as something else. */
export function behaviourProblems(c) {
  const out = [];
  if (c.multiple_match && !MULTIPLE_MATCH.some((o) => o[0] === c.multiple_match)) out.push(`“${c.multiple_match}” is not a known choice for several matching rows.`);
  if (c.no_match && !NO_MATCH.some((o) => o[0] === c.no_match)) out.push(`“${c.no_match}” is not a known choice for no matching row.`);
  return out;
}

// ------------------------------------------------------------------------------------------------- return fields
export const includedOf = (rf) => !!rf && rf.include !== false;
export const outputNameOf = (rf) => (rf && (rf.output || rf.field)) || "";
/** A column name that is a legal output name (spaces and symbols become _; a leading digit gets a _ in front). */
export const safeName = (name) => { const s = String(name).replace(/[^A-Za-z0-9_]/g, "_"); return /^[0-9]/.test(s) ? `_${s}` : s; };

/** The fields that leave the node, in order: every incoming field, then the included return fields under their output names. kind: "in" | "lookup". */
export function outputFields(c, incoming) {
  const inc = incoming || [];
  const out = inc.map((name) => ({ name, kind: "in" })), seen = new Set(inc);
  for (const rf of c.return_fields || []) {
    if (!rf || !rf.field || !includedOf(rf)) continue;
    const name = outputNameOf(rf);
    if (!name || seen.has(name)) continue;                       // a duplicate is a problem (returnProblems), not a second field
    seen.add(name); out.push({ name, kind: "lookup" });
  }
  return out;
}

/** The counts the compact header shows: fields coming in, columns in the lookup source, return fields included, fields going out. */
export function counts(c, incoming, lookupNames) {
  const rows = (c.return_fields || []).filter((r) => r && r.field);
  return { incoming: (incoming || []).length, lookup: lookupNames ? lookupNames.length : null, selected: rows.filter(includedOf).length, total: rows.length, output: outputFields(c, incoming).length };
}

/** Problems per return field: { [index]: [messages] }. Names are compared ignoring case, as the engine does. */
export function returnProblems(c, incoming, lookupNames) {
  const rows = c.return_fields || [], out = {}, add = (i, m) => { (out[i] = out[i] || []).push(m); };
  const inc = new Map((incoming || []).map((f) => [f.toLowerCase(), f]));
  const taken = new Map();
  rows.forEach((rf, i) => {
    if (!rf) return;
    if (!rf.field) { if (rf.output || rf.default) add(i, "Choose the lookup field."); return; }
    if (lookupNames && !lookupNames.includes(rf.field)) add(i, `The lookup source has no column “${rf.field}”.`);
    if (!includedOf(rf)) return;
    const name = outputNameOf(rf);
    if (!NAME.test(name)) { add(i, "The output name must be letters, digits and underscore, not starting with a digit."); return; }
    const key = name.toLowerCase();
    if (inc.has(key)) add(i, `“${name}” is already an incoming field: give this return field another output name.`);
    else if (taken.has(key)) { add(i, `Duplicate output name “${name}”.`); add(taken.get(key), `Duplicate output name “${name}”.`); }
    else taken.set(key, i);
  });
  return out;
}
export const problemCount = (p) => Object.values(p).reduce((n, m) => n + m.length, 0);

/** Add every lookup column that is not a return field yet. Existing rows (also excluded ones) are left exactly as they are; a name that would clash gets lkp_ in front. Returns how many were added. */
export function addAllColumns(c, lookupNames, incoming) {
  if (!Array.isArray(c.return_fields)) c.return_fields = [];
  const have = new Set(c.return_fields.map((r) => r && r.field).filter(Boolean));
  const used = new Set([...(incoming || []), ...c.return_fields.map(outputNameOf).filter(Boolean)].map((n) => n.toLowerCase()));
  let added = 0;
  for (const f of lookupNames || []) {
    if (have.has(f)) continue;
    let name = safeName(f), n = 1;
    if (used.has(name.toLowerCase())) name = `lkp_${safeName(f)}`;
    while (used.has(name.toLowerCase())) name = `lkp_${safeName(f)}_${++n}`;
    used.add(name.toLowerCase()); have.add(f);
    c.return_fields.push(name === f ? { field: f, output: "", default: "" } : { field: f, output: name, default: "" });
    added++;
  }
  return added;
}

/** The indexes of the return fields that match a search text (lookup field or output name, any case). */
export function matchingRows(rows, query) {
  const q = String(query || "").trim().toLowerCase();
  const all = rows.map((_, i) => i);
  return q ? all.filter((i) => rows[i] && (String(rows[i].field || "").toLowerCase().includes(q) || String(rows[i].output || "").toLowerCase().includes(q))) : all;
}

// ------------------------------------------------------------------------------------------------- conditions
/** The designer sends the engine only conditions that have an incoming or a lookup field (model.js cleanConfig). Maps the engine's condition number back to a row of the table. */
export function engineConditionIndex(conditions) {
  const map = [];
  (conditions || []).forEach((x, i) => { if (x && (x.input || x.lookup)) map.push(i); });
  return map;
}
/** Problems per condition row: { [row]: [messages] } from what the panel knows (available fields) and the engine's datatype warnings (meta.condition_warnings). */
export function conditionProblems(c, incoming, lookupNames, warnings = []) {
  const out = {}, add = (i, m) => { (out[i] = out[i] || []).push(m); };
  (c.conditions || []).forEach((x, i) => {
    if (!x) return;
    if (x.input && incoming && incoming.length && !incoming.includes(x.input)) add(i, `The incoming field “${x.input}” does not arrive at this node.`);
    if (!isUnary(operatorOf(x.operator)) && x.lookup && lookupNames && !lookupNames.includes(x.lookup)) add(i, `The lookup source has no column “${x.lookup}”.`);
  });
  const map = engineConditionIndex(c.conditions);
  for (const w of warnings || []) if (map[w.index] !== undefined) add(map[w.index], w.message);
  return out;
}

// ------------------------------------------------------------------------------------------------- cache
export const CACHE_TYPES = [["memory", "Memory"], ["disk", "Disk"]];
export const CACHE_CLEANUP = [["after_run", "After run (delete)"], ["keep", "Keep"], ["expire_24h", "Expire after 24 hours"], ["expire_7d", "Expire after 7 days"]];
export const MEMORY_PRESETS = [50, 100, 250, 500, 1000, 2048];
export const DEFAULT_CACHE = () => ({ enabled: true, type: "memory", memory_mb: 100, disk_overflow: false });

/** What the controls show. A node saved before M30 has no `cache`: it behaves as memory with no limit, and that is what is shown (Memory empty = no limit). */
export function cacheView(c) {
  const k = c.cache && typeof c.cache === "object" ? c.cache : {};
  const persistent = k.persistent === true;
  return { given: !!c.cache, enabled: k.enabled !== false, type: k.type === "disk" ? "disk" : "memory", memory_mb: k.memory_mb ?? "", disk_overflow: k.disk_overflow === true,
    directory: k.directory || "", persistent, prefix: k.prefix || "", rebuild: k.rebuild === true, cleanup: k.cleanup || (persistent ? "keep" : "after_run") };
}
/** The cache object to save: only what differs from "memory, enabled, no limit" is written, and only for settings that apply. */
export function cacheConfig(v) {
  const out = {};
  out.enabled = v.enabled;
  out.type = v.type;
  const mb = v.memory_mb === "" || v.memory_mb === null || v.memory_mb === undefined ? null : Number(v.memory_mb);
  if (mb !== null && Number.isFinite(mb)) out.memory_mb = mb;
  if (v.disk_overflow && v.type === "memory") out.disk_overflow = true;
  if (v.directory) out.directory = v.directory;
  if (v.persistent) { out.persistent = true; out.cleanup = v.cleanup; if (v.rebuild) out.rebuild = true; }
  if (v.prefix) out.prefix = v.prefix;
  return out;
}
/** The same rules as engine/lookup_cache.py settings_from; the engine stays the judge (the Validate button and Save use it). */
export function cacheProblems(v) {
  const out = [];
  const mb = v.memory_mb === "" ? null : Number(v.memory_mb);
  if (mb !== null && !(Number.isFinite(mb) && mb > 0 && mb <= 1048576)) out.push("Memory must be a number of megabytes greater than 0 (or empty for no limit).");
  if (v.prefix && !/^[A-Za-z0-9_-]{0,40}$/.test(v.prefix)) out.push("The cache file prefix may only contain letters, digits, - and _ (at most 40 characters).");
  const d = String(v.directory || "").replace(/\\/g, "/");
  if (d && (d.startsWith("/") || /^[A-Za-z]:/.test(d) || d.split("/").includes(".."))) out.push("The cache directory must be a folder inside the server's data folder: absolute paths and .. are not allowed.");
  if (v.persistent && !v.enabled) out.push("A persistent cache needs caching to be enabled.");
  return out;
}
/** Does the cache write files? Then the directory matters. */
export const usesDisk = (v) => v.enabled && (v.type === "disk" || v.disk_overflow || v.persistent);

// ------------------------------------------------------------------------------------------------- source columns
/** One row per detected column: name, shown type, nullable (true / false / null = not known). `details` are the database's own column rows when they were loaded. */
export function schemaRows(names, { schema, details, isFile }) {
  if (!names) return [];
  const byName = new Map((details || []).map((d) => [d.name, d]));
  return names.map((name) => {
    const d = byName.get(name);
    if (isFile) return { name, type: (schema && schema[name]) || "string", editable: true, nullable: null };
    return { name, type: d ? displayType(d) : "", editable: false, nullable: d && typeof d.nullable === "boolean" ? d.nullable : null };
  });
}
export function displayType(d) {
  const t = String(d.data_type || d.type || "").toUpperCase();
  if (!t) return "";
  return d.precision ? `${t}(${d.precision}${d.scale ? `,${d.scale}` : ""})` : t;
}
