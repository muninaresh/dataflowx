// M38: the Stored Procedure transformation's pure rules (no DOM): the choices, what a new node starts with, what is saved, the canvas summary, how discovered
// metadata is merged into the parameter grid, the output columns and the checks that can be made without the engine. The engine (engine/ops_storedproc.py,
// sp_meta.py, sp_exec.py) is the authority; these give early, readable feedback with the same words (tests/ui/m38.test.js compares lists, datatype rules,
// output columns and messages with the engine's). Imported by model.js, types.js and sp_ui.js. It must not import any of them.

export const DIALECTS = { postgres: "PostgreSQL", mysql: "MySQL / MariaDB" };
export const DIRECTIONS = [["in", "IN"], ["out", "OUT"], ["inout", "INOUT"], ["return", "RETURN"]];
export const SOURCES = [["", "— not mapped —"], ["field", "Incoming field"], ["expression", "Expression"], ["constant", "Constant"]];
export const TX_MODES = [
  ["commit_each_call", "Commit after each call — a failed call is undone alone (default)"],
  ["commit_at_end", "Commit at the end — one transaction for the run; rolled back if the run fails"],
  ["rollback_at_end", "Always roll back — dry run: the calls run, their effects are discarded"],
  ["autocommit", "Procedure manages its own transactions — DataFlowX never commits or rolls back"],
];
export const ON_ERROR = [["fail", "Fail the run (default)"], ["reject", "Reject the record and continue"]];
export const PARAM_LOGGING = [["off", "Off — no parameter information in the log (default)"], ["metadata", "Metadata — names, directions, types, NULL / value present"], ["values", "Values — short values; sensitive parameters always shown as ***"]];
export const EXEC_MODES = [["auto", "Automatic (procedure: CALL, function: SELECT)"], ["call", "CALL"], ["select", "SELECT"]];
export const BINDING_MODES = [["position", "By position"], ["name", "By name (PostgreSQL only)"]];
export const META_CHECKS = [["fail", "Compare with the database before the first call — fail on a difference (default)"], ["warn", "Compare — warn on a difference"], ["off", "Do not compare"]];
export const PREVIEW_EXEC = [["rollback", "Run the procedure and roll the effects back (default)"], ["skip", "Do not run it in Data Preview"]];
export const RESULT_HANDLING = [["off", "Ignore result sets"], ["rows", "Expose one result set as output columns"]];
export const EMPTY_RESULT = [["keep", "Keep the record (result columns NULL)"], ["drop", "Drop the record"]];
export const ENGINE_TYPES = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
export const IDENT_RE = /^[A-Za-z_][A-Za-z0-9_$]{0,62}$/;
export const FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]{0,127}$/;
const TYPE_RE = /^[A-Za-z][A-Za-z0-9_]*(?: [A-Za-z][A-Za-z0-9_]*){0,3}(?:\(\d{1,3}(?:,\s?\d{1,3})?\))?(?: [A-Za-z]+(?: [A-Za-z]+)*)?(?:\[\])?$/;
export const DEFAULT_TIMEOUT = 60, MAX_TIMEOUT = 3600, MAX_RETRIES = 5, MAX_RETRY_DELAY = 60, MAX_PARAMS = 100;
const SENSITIVE = /pass|pwd|secret|token|credential|api[_-]?key|private|ssn|card|cvv|pin$/i;

export const isDb = (type) => type === "postgres" || type === "mysql";
const isBlank = (v) => v === "" || v === undefined || v === null;
const num = (v) => (typeof v === "string" && /^[+-]?\d+$/.test(v.trim()) ? Number(v.trim()) : v);
const whole = (v) => typeof v === "number" && Number.isInteger(v);

/** What a new Stored Procedure node starts with. */
export const spDefaults = () => ({ routine_type: "procedure", parameters: [], transaction: "commit_each_call", on_error: "fail", timeout_seconds: DEFAULT_TIMEOUT, result_handling: "off" });

/** The engine datatype (string, integer, decimal, float, boolean, date, timestamp) of a database type name: the same rules as sp_meta.engine_type. */
export function engineType(dialect, dataType) {
  let t = String(dataType || "").replace(/\(.*?\)/g, "").trim().toLowerCase();
  t = t.replace(/\s+unsigned$|\s+zerofill$/, "");
  if (!t) return "string";
  if (dialect === "mysql") {
    if (t === "tinyint" && String(dataType).toLowerCase().replace(/ /g, "").startsWith("tinyint(1)")) return "boolean";
    if (["tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year"].includes(t)) return "integer";
    if (["decimal", "numeric", "dec", "fixed"].includes(t)) return "decimal";
    if (["float", "double", "real", "double precision"].includes(t)) return "float";
    if (t === "date") return "date";
    if (["datetime", "timestamp"].includes(t)) return "timestamp";
    return "string";
  }
  if (["smallint", "integer", "bigint", "int", "int2", "int4", "int8", "smallserial", "serial", "bigserial", "oid"].includes(t)) return "integer";
  if (["numeric", "decimal", "money"].includes(t)) return "decimal";
  if (["real", "double precision", "float", "float4", "float8"].includes(t)) return "float";
  if (["boolean", "bool"].includes(t)) return "boolean";
  if (t === "date") return "date";
  if (t.startsWith("timestamp")) return "timestamp";
  return "string";
}

/** null when the type name is acceptable, else a message (sp_meta.check_data_type). */
export function checkDataType(dataType) {
  if (typeof dataType !== "string" || !dataType.trim()) return "needs a data type";
  const t = dataType.trim();
  if (t.length > 64 || !TYPE_RE.test(t)) return `data type '${dataType}' is not a plain type name (letters, digits, underscore, spaces; optional (precision, scale))`;
  return null;
}

export const isSensitive = (p) => !!p.sensitive || SENSITIVE.test(String(p.name || ""));
export const dirLabel = (d) => String(d || "in").toUpperCase();
export const isOutput = (p) => ["out", "inout", "return"].includes(String(p.direction || "in").toLowerCase());
export const isInput = (p) => ["in", "inout"].includes(String(p.direction || "in").toLowerCase());

/** What the engine receives: numbers as numbers, only the settings that differ from the defaults, no UI-only fields. Mutates and returns `c`. */
export function cleanSP(c) {
  for (const k of ["timeout_seconds", "retries", "retry_delay_seconds", "result_set_index"]) if (typeof c[k] === "string") c[k] = c[k].trim() === "" ? undefined : num(c[k]);
  for (const k of ["connection", "schema", "procedure", "signature", "description"]) {
    if (typeof c[k] === "string") c[k] = c[k].trim();
    if (isBlank(c[k])) delete c[k];
  }
  c.routine_type = c.routine_type === "function" ? "function" : "procedure";
  const dflt = { transaction: "commit_each_call", on_error: "fail", parameter_logging: "off", execution_mode: "auto", binding_mode: "position", metadata_check: "fail", preview_execution: "rollback", result_handling: "off", empty_result: "keep" };
  for (const [k, v] of Object.entries(dflt)) if (c[k] === v || isBlank(c[k])) { if (k === "transaction" || k === "on_error" || k === "result_handling") c[k] = v; else delete c[k]; }
  if (c.timeout_seconds === undefined) c.timeout_seconds = DEFAULT_TIMEOUT;
  if (c.retries === 0 || c.retries === undefined) { delete c.retries; delete c.retry_delay_seconds; } else if (c.retry_delay_seconds === 1 || c.retry_delay_seconds === undefined) delete c.retry_delay_seconds;
  if (c.result_set_index === 1 || c.result_set_index === undefined) delete c.result_set_index;
  if (c.result_handling !== "rows") { delete c.result_columns; delete c.result_set_index; delete c.empty_result; }
  c.parameters = (Array.isArray(c.parameters) ? c.parameters : []).map(cleanParam);
  if (Array.isArray(c.result_columns)) c.result_columns = c.result_columns.map((r) => {
    const o = { name: String(r.name || "").trim(), type: r.type || "string" };
    if (!isBlank(r.output_field) && String(r.output_field).trim() !== o.name) o.output_field = String(r.output_field).trim();
    return o;
  });
  return c;
}

function cleanParam(p) {
  const o = { name: String(p.name ?? "").trim(), direction: String(p.direction || "in").toLowerCase(), data_type: String(p.data_type ?? "").trim() };
  for (const k of ["precision", "scale"]) if (!isBlank(p[k])) o[k] = num(p[k]);
  if (p.nullable === false) o.nullable = false;
  if (p.has_default) o.has_default = true;
  if (o.direction === "in" || o.direction === "inout") {
    if (p.source) { o.source = p.source; o.value = typeof p.value === "string" ? p.value : String(p.value ?? ""); }
    if (!isBlank(p.default_value)) o.default_value = String(p.default_value);
  }
  if (o.direction !== "in") {
    const of = isBlank(p.output_field) ? "" : String(p.output_field).trim();
    if (of) o.output_field = of;
  }
  if (p.sensitive) o.sensitive = true;
  return o;
}

/** The one-line text under the node on the canvas. */
export function spSummary(c) {
  if (!c.procedure) return "choose a procedure";
  const n = (c.parameters || []).length, tail = ` · ${n} param${n === 1 ? "" : "s"}`, max = 36;
  let head = `${c.schema ? c.schema + "." : ""}${c.procedure}`;
  if (head.length + tail.length > max) head = head.slice(0, Math.max(4, max - tail.length - 1)) + "…";       // the parameter count always stays visible
  return head + tail;
}

/** Output name proposed for a parameter / result column: the database name in capitals, made unique against `taken` (lower-cased names). */
export function proposeName(base, taken, prefix = "") {
  let n = String(base || "VALUE").toUpperCase().replace(/[^A-Z0-9_]/g, "_");
  if (/^[0-9]/.test(n)) n = "P_" + n;
  if (taken.has(n.toLowerCase())) n = (prefix || "RS_") + n;
  let k = 2, cand = n;
  while (taken.has(cand.toLowerCase())) cand = `${n}_${k++}`;
  taken.add(cand.toLowerCase());
  return cand;
}

/** Merge the metadata the database returned (GET /connections/{id}/procedure) into the node's configuration. Parameters that already exist (same name, any case)
 *  keep their mapping, default value, output name and sensitivity: a refresh must not lose the user's work. Returns { added, removed, changed } for the message. */
export function applyMetadata(c, m, incoming = []) {
  const old = new Map((c.parameters || []).map((p) => [String(p.name).toLowerCase(), p]));
  const taken = new Set((incoming || []).map((f) => String(f).toLowerCase()));
  const inLower = new Map((incoming || []).map((f) => [String(f).toLowerCase(), f]));
  const out = [], seen = new Set();
  const added = [], changed = [];
  for (const p of m.parameters || []) {
    const prev = old.get(String(p.name).toLowerCase());
    seen.add(String(p.name).toLowerCase());
    const row = { name: p.name, direction: p.direction, data_type: p.data_type, precision: p.precision ?? undefined, scale: p.scale ?? undefined, nullable: p.nullable !== false, has_default: !!p.has_default };
    if (prev) {
      if (prev.direction !== p.direction || prev.data_type !== p.data_type) changed.push(p.name);
      for (const k of ["source", "value", "default_value", "sensitive"]) if (prev[k] !== undefined && isInput(row)) row[k] = prev[k];
      if (prev.output_field) row.output_field = prev.output_field;
    } else {
      added.push(p.name);
      if (isInput(row)) {                                  // auto-map: an incoming field with the parameter's name (a leading in_ / p_ ignored)
        const bare = String(p.name).toLowerCase().replace(/^(in_|p_|i_)/, "");
        const hit = inLower.get(String(p.name).toLowerCase()) || inLower.get(bare);
        if (hit) { row.source = "field"; row.value = hit; }
      }
    }
    out.push(row);
  }
  const removed = [...old.values()].filter((p) => !seen.has(String(p.name).toLowerCase())).map((p) => p.name);
  for (const p of out) if (isOutput(p) && p.output_field) taken.add(p.output_field.toLowerCase());
  for (const p of out) if (isOutput(p) && !p.output_field) p.output_field = proposeName(p.direction === "return" ? "RETURN_VALUE" : p.name, taken);
  c.parameters = out;
  c.routine_type = m.routine_type || c.routine_type;
  if (m.signature) c.signature = m.signature; else delete c.signature;
  if (m.result_sets_known && (m.result_columns || []).length) {
    const oldCols = new Map((c.result_columns || []).map((r) => [String(r.name).toLowerCase(), r]));
    c.result_columns = m.result_columns.map((r) => ({ name: r.name, type: r.type || "string", output_field: (oldCols.get(String(r.name).toLowerCase()) || {}).output_field || proposeName(r.name, taken, "RS_") }));
    if (c.result_handling !== "rows") c.result_handling = "rows";
  } else if (m.result_sets_known && !(m.result_columns || []).length && c.result_handling === "rows") {
    /* the routine returns no result set any more: the user decides; the engine's metadata check will say so */
  }
  return { added, removed, changed };
}

/** The output columns in the engine's order: [{ name, type, kind: kept | param | result, direction }]. */
export function outputColumns(incoming, types, c, dialect) {
  const out = (incoming || []).map((f) => ({ name: f, type: (types && types[f]) || null, kind: "kept" }));
  for (const p of c.parameters || []) {
    if (!isOutput(p)) continue;
    const name = isBlank(p.output_field) ? p.name : String(p.output_field).trim();
    out.push({ name, type: engineType(dialect, p.data_type), kind: "param", direction: dirLabel(p.direction) });
  }
  if (c.result_handling === "rows") for (const r of c.result_columns || []) out.push({ name: isBlank(r.output_field) ? r.name : String(r.output_field).trim(), type: r.type || "string", kind: "result", direction: "RESULT" });
  return out;
}

/** Checks that need no engine, in the engine's words. `dialect` is the connection's type (null = not chosen / not a database). */
export function localProblems(c, incoming = [], dialect = null) {
  const msgs = [];
  if (!c.connection) msgs.push("select a database connection");
  else if (dialect !== null && !isDb(dialect)) msgs.push(`connection '${c.connection}' is type '${dialect}'; stored procedures are supported on ${Object.values(DIALECTS).join(", ")} connections`);
  let schemaV = c.schema, procV = c.procedure;
  if (!isBlank(procV) && String(procV).split(".").length === 2 && !String(procV).startsWith(".") && !String(procV).endsWith(".")) {   // schema.name typed in the Procedure Name box (the engine accepts it)
    const [qs, qn] = String(procV).split(".");
    if (!isBlank(schemaV) && String(schemaV).toLowerCase() !== qs.toLowerCase()) msgs.push(`the Procedure Name '${procV}' names the schema '${qs}' but the Schema setting is '${schemaV}': make them agree or leave one out`);
    else { schemaV = qs; procV = qn; }
  }
  if (!isBlank(schemaV) && !IDENT_RE.test(String(schemaV))) msgs.push(`Schema '${schemaV}' is not a plain name (letters, digits, underscore, $; at most 63 characters)`);
  if (isBlank(procV)) msgs.push("select or type the Procedure Name");
  else if (!IDENT_RE.test(String(procV))) msgs.push(`Procedure Name '${procV}' is not a plain name (letters, digits, underscore, $; at most 63 characters): quoted or special names are not supported`);
  const t = num(c.timeout_seconds ?? DEFAULT_TIMEOUT);
  if (!whole(t) || t < 1 || t > MAX_TIMEOUT) msgs.push(`Execution Timeout must be a whole number of seconds from 1 to ${MAX_TIMEOUT} (got ${JSON.stringify(c.timeout_seconds)})`);
  const r = num(c.retries ?? 0), d = num(c.retry_delay_seconds ?? 1);
  if (!whole(r) || r < 0 || r > MAX_RETRIES) msgs.push(`Retries must be a whole number from 0 to ${MAX_RETRIES} (got ${JSON.stringify(c.retries)})`);
  if (!whole(d) || d < 0 || d > MAX_RETRY_DELAY) msgs.push(`Retry Delay must be a whole number of seconds from 0 to ${MAX_RETRY_DELAY} (got ${JSON.stringify(c.retry_delay_seconds)})`);
  if (c.transaction === "autocommit" && whole(r) && r > 0) msgs.push("Retries need a call that can be undone: with the 'autocommit' transaction mode the procedure may already have committed part of its work. Set Retries to 0 or choose another transaction mode");
  if (dialect === "mysql" && c.binding_mode === "name") msgs.push("MySQL / MariaDB can only bind parameters by position: set the Parameter Binding Mode to position");
  const si = num(c.result_set_index ?? 1);
  if (dialect === "postgres" && whole(si) && si > 1) msgs.push("PostgreSQL returns at most one result set per call: set the Result Set Number to 1");
  const taken = new Set((incoming || []).map((f) => String(f).toLowerCase())), inSet = new Set(incoming || []);
  const names = new Set();
  let returns = 0;
  (c.parameters || []).forEach((p, i) => {
    const label = p.name ? `parameter '${p.name}'` : `parameter ${i + 1}`;
    if (!p.name || !IDENT_RE.test(String(p.name))) { msgs.push(`${label}: the parameter name must be a plain name (letters, digits, underscore, $)`); return; }
    if (names.has(String(p.name).toLowerCase())) { msgs.push(`${label} is listed twice`); return; }
    names.add(String(p.name).toLowerCase());
    const dir = String(p.direction || "in").toLowerCase();
    if (!DIRECTIONS.some(([k]) => k === dir)) { msgs.push(`${label}: direction '${p.direction}' is not valid: choose IN, OUT, INOUT or RETURN`); return; }
    const dtp = checkDataType(p.data_type);
    if (dtp) { msgs.push(`${label}: ${dtp}`); return; }
    if (dir === "return") { returns += 1; if (returns > 1) msgs.push("a routine has only one RETURN value"); if (c.routine_type !== "function") msgs.push(`${label}: a procedure has no RETURN value (only functions do): change the direction or the routine type`); }
    if (dir === "in" || dir === "inout") {
      if (p.source === "field" && (!p.value || !inSet.has(p.value))) msgs.push(`${label}: the input mapping '${p.value ?? ""}' is not an incoming field` + (inSet.size ? ` (incoming: ${[...inSet].sort().join(", ")})` : " (connect an input)"));
      if (p.source === "expression" && isBlank(p.value)) msgs.push(`${label}: the expression is empty`);
      if (p.source && !SOURCES.some(([k]) => k === p.source)) msgs.push(`${label}: input mapping '${p.source}' is not valid: choose field, expression or constant`);
      if (!p.source && isBlank(p.default_value) && p.nullable === false && !p.has_default) msgs.push(`required ${label} has no input mapping, no default value and is not nullable: map an incoming field, enter a constant or a default value`);
    }
    if (dir === "out" || dir === "inout" || dir === "return") {
      const of = isBlank(p.output_field) ? p.name : String(p.output_field).trim();
      if (!FIELD_RE.test(of)) msgs.push(`${label}: the output field name '${of}' is not valid (letters, digits, _; not starting with a digit)`);
      else if (taken.has(of.toLowerCase())) msgs.push(`${label}: the output field '${of}' has the same name as another field: rename it (an incoming field, another parameter or a result column)`);
      else taken.add(of.toLowerCase());
    }
  });
  if (c.result_handling === "rows") {
    if (!(c.result_columns || []).length) msgs.push("Result Set Processing is on but no result columns are defined: refresh the procedure's metadata, use 'Detect result set', or add the columns by hand");
    const seen = new Set();
    for (const col of c.result_columns || []) {
      const cn = String(col.name || "").trim();
      if (!FIELD_RE.test(cn)) { msgs.push(`result column '${cn}': the name is not valid (letters, digits, _; not starting with a digit)`); continue; }
      if (seen.has(cn.toLowerCase())) { msgs.push(`result column '${cn}' is listed twice`); continue; }
      seen.add(cn.toLowerCase());
      const of = isBlank(col.output_field) ? cn : String(col.output_field).trim();
      if (!FIELD_RE.test(of)) msgs.push(`result column '${cn}': the output field name '${of}' is not valid (letters, digits, _; not starting with a digit)`);
      else if (taken.has(of.toLowerCase())) msgs.push(`result column '${cn}': the output field '${of}' has the same name as an incoming field, an output parameter or another result column: give it another output field name`);
      else taken.add(of.toLowerCase());
    }
  }
  return [...new Set(msgs)];
}

export const OUTCOME_TEXT = {
  committed_per_call: "Every successful call was committed",
  committed_per_call_run_failed: "Successful calls were already committed; the run failed afterwards",
  committed: "Committed at the end of the run",
  rolled_back: "Rolled back: no effect of the procedure was kept",
  autocommit: "The procedure managed its own transactions",
  failed: "Stopped by an error",
  preview_skipped: "Not called in Data Preview",
  commit_failed: "The commit failed",
  rollback_failed: "The rollback failed",
  running: "Running",
  not_started: "No call was made (no records arrived)",
};
