// M37: the Sequence Generator transformation's pure rules (no DOM): the choices, what a new node starts with, what is saved, the one-line summary,
// the output columns and the checks that can be made without the engine. The engine (engine/ops_sequence.py, engine/sequence_state.py) is the
// authority; these only give early, readable feedback and say the same things (tests/ui/m37.test.js compares the lists and the messages with the engine's).
// Imported by model.js (defaults, cleaning, summary), types.js (datatypes) and sequence_ui.js (the panel). It must not import any of them.
//
// Whole numbers in the designer: a browser holds integers exactly up to 9,007,199,254,740,991 (2^53 - 1). The engine handles the whole range of
// BIGINT (up to 9,223,372,036,854,775,807) and DECIMAL up to 38 digits; a mapping sent to the API can use all of it. The designer refuses values
// beyond the browser's exact range instead of silently rounding them.

export const DATA_TYPES = [
  ["smallint", "SMALLINT — 16 bit (−32,768 to 32,767)"],
  ["integer", "INTEGER — 32 bit (−2,147,483,648 to 2,147,483,647)"],
  ["bigint", "BIGINT — 64 bit (default)"],
  ["decimal", "DECIMAL — whole numbers with a chosen number of digits"],
];
export const SCOPES = [
  ["execution", "Each execution — starts again at the Start Value in every run"],
  ["persistent", "Persistent — a named sequence that continues between runs"],
];
export const NAME_RE = /^[A-Za-z][A-Za-z0-9_.-]{0,63}$/;       // the Sequence Name (same as the engine)
export const FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;             // output column names
export const DEFAULT_BLOCK = 1000;
export const MAX_BLOCK = 1000000;
export const DECIMAL_MAX_PRECISION = 38;
export const SAFE = Number.MAX_SAFE_INTEGER;
const RANGES = { smallint: [-(2n ** 15n), 2n ** 15n - 1n], integer: [-(2n ** 31n), 2n ** 31n - 1n], bigint: [-(2n ** 63n), 2n ** 63n - 1n] };

/** What a new Sequence Generator node starts with (the engine's defaults, written out so the panel shows them). */
export const sequenceDefaults = () => ({ start_value: 1, increment_by: 1, cycle: false, data_type: "bigint", scope: "execution", nextval_field: "NEXTVAL", currval_field: "CURRVAL" });

const isBlank = (v) => v === "" || v === undefined || v === null;
const num = (v) => (typeof v === "string" && /^[+-]?\d+$/.test(v.trim()) ? Number(v.trim()) : v);
const isWhole = (v) => typeof v === "number" && Number.isInteger(v);

/** [smallest, largest, label] of a datatype as BigInt, or null when the datatype / precision is not valid. */
export function rangeOf(type, precision) {
  const t = String(type || "bigint").toLowerCase();
  if (RANGES[t]) return [...RANGES[t], t.toUpperCase()];
  if (t === "decimal") {
    const p = isBlank(precision) ? 18 : num(precision);
    if (!isWhole(p) || p < 1 || p > DECIMAL_MAX_PRECISION) return null;
    const m = 10n ** BigInt(p) - 1n;
    return [-m, m, `DECIMAL(${p},0)`];
  }
  return null;
}

/** The datatype of the generated columns as the engine reports it: integer for SMALLINT / INTEGER / BIGINT, decimal for DECIMAL. */
export const outputType = (c) => (String((c && c.data_type) || "bigint").toLowerCase() === "decimal" ? "decimal" : "integer");

/** The names of the generated columns: NEXTVAL always, CURRVAL unless its name is empty. */
export function outputNames(c) {
  const nv = isBlank(c.nextval_field) ? "NEXTVAL" : String(c.nextval_field).trim();
  const cv = c.currval_field === undefined || c.currval_field === null ? "CURRVAL" : String(c.currval_field).trim();
  return { nextval: nv, currval: cv };
}

/** The output columns in the engine's order: [{ name, type, kind: kept | nextval | currval }]. */
export function outputColumns(incoming, types, c) {
  const out = (incoming || []).map((f) => ({ name: f, type: (types && types[f]) || null, kind: "kept" }));
  const { nextval, currval } = outputNames(c);
  const t = outputType(c);
  out.push({ name: nextval, type: t, kind: "nextval" });
  if (currval) out.push({ name: currval, type: t, kind: "currval" });
  return out;
}

/** What the engine receives: numbers as numbers, only the settings that differ from the defaults. Mutates and returns `c`. */
export function cleanSequence(c) {
  for (const k of ["start_value", "increment_by", "end_value", "precision", "block_size"]) if (typeof c[k] === "string") c[k] = c[k].trim() === "" ? undefined : num(c[k]);
  for (const k of ["sequence_name", "nextval_field", "currval_field"]) if (typeof c[k] === "string") c[k] = c[k].trim();
  c.data_type = String(c.data_type || "bigint").toLowerCase();
  if (c.data_type !== "decimal") delete c.precision;
  if (c.data_type === "bigint") delete c.data_type;                                              // the defaults are not stored
  c.scope = c.scope || "execution";
  if (c.scope !== "persistent") delete c.block_size;
  else if (c.block_size === DEFAULT_BLOCK) delete c.block_size;
  if (c.cycle !== true) delete c.cycle;
  if (c.scope === "execution") delete c.scope;
  if (c.start_value === undefined) c.start_value = 1;
  if (c.increment_by === undefined) c.increment_by = 1;
  if (isBlank(c.nextval_field) || c.nextval_field === "NEXTVAL") delete c.nextval_field;          // the default names are not stored
  if (c.currval_field === undefined || c.currval_field === null || c.currval_field === "CURRVAL") delete c.currval_field;   // "" is kept: it means "no CURRVAL column"
  if (isBlank(c.sequence_name)) delete c.sequence_name;
  if (typeof c.description === "string" && c.description.trim() === "") delete c.description;
  return c;
}

const fmt = (n) => {                                       // typed text such as "1000" is shown like the number it will become
  if (typeof n === "string" && /^[+-]?\d+$/.test(n.trim())) n = Number(n.trim());
  return typeof n === "number" ? n.toLocaleString("en-US") : String(n);
};

/** The one-line text under the node on the canvas. */
export function sequenceSummary(c) {
  const s = isBlank(c.start_value) ? 1 : num(c.start_value), i = isBlank(c.increment_by) ? 1 : num(c.increment_by);
  const bits = [`from ${fmt(s)}`, `step ${typeof i === "number" && i > 0 ? "+" : ""}${fmt(i)}`];
  if (!isBlank(c.end_value)) bits.push(`to ${fmt(c.end_value)}${c.cycle === true ? " cycle" : ""}`);
  if (c.scope === "persistent") bits.push("persistent");
  const text = bits.join(" · ");
  return text.length > 34 ? text.slice(0, 33) + "…" : text;
}

/** What the settings mean, in words (the same rules as the engine). */
export function semanticsText(c) {
  const s = isBlank(c.start_value) ? 1 : c.start_value, i = isBlank(c.increment_by) ? 1 : c.increment_by;
  const parts = [`Every incoming row gets the next value: ${fmt(s)}, ${fmt(s + i)}, ${fmt(s + 2 * i)} …`];
  if (!isBlank(c.end_value)) {
    parts.push(c.cycle === true ? `After ${fmt(c.end_value)} the sequence goes back to ${fmt(s)}: values then repeat.` : `After ${fmt(c.end_value)} the run stops with a SEQUENCE_EXHAUSTED error: no value is ever repeated.`);
  } else parts.push("There is no End Value: the sequence ends at the limit of its datatype with an error.");
  parts.push(c.scope === "persistent"
    ? "Persistent: the position is stored under the Sequence Name and the next run continues behind the last value used."
    : "Each execution: every run (and every preview) starts again at the Start Value. Batches inside one run continue, they do not restart.");
  return parts.join(" ");
}

/** Checks that need no engine. Same wording as the engine where the check is the same. */
export function localProblems(c, incoming = []) {
  const msgs = [];
  const whole = (key, label) => {
    const v = num(c[key]);
    if (isBlank(c[key])) return null;
    if (!isWhole(v)) { msgs.push(`${label} must be a whole number (got ${JSON.stringify(c[key])})`); return undefined; }
    if (Math.abs(v) > SAFE) { msgs.push(`${label} ${c[key]} is larger than the designer can hold exactly (±${SAFE.toLocaleString("en-US")}): a larger value can be set through the API`); return undefined; }
    return v;
  };
  const name = isBlank(c.sequence_name) ? null : String(c.sequence_name).trim();
  if (name !== null && !NAME_RE.test(name)) msgs.push(`Sequence Name '${name}' is not valid: start with a letter, then letters, digits, _ . - (at most 64 characters)`);
  if (c.scope === "persistent" && name === null) msgs.push("a persistent sequence needs a Sequence Name: the stored position is kept under that name");
  const type = String(c.data_type || "bigint").toLowerCase();
  const known = ["smallint", "integer", "bigint", "decimal"].includes(type);
  if (!known) msgs.push(`Data Type '${c.data_type}' is not supported: choose one of SMALLINT, INTEGER, BIGINT, DECIMAL`);
  let range = null;
  if (known) {
    range = rangeOf(type, c.precision);
    if (type === "decimal" && !range) msgs.push(`Precision must be a whole number from 1 to ${DECIMAL_MAX_PRECISION} for DECIMAL (got ${JSON.stringify(c.precision)})`);
    if (type !== "decimal" && !isBlank(c.precision)) msgs.push(`Precision only applies to the DECIMAL data type, not ${type.toUpperCase()}: remove it or choose DECIMAL`);
  }
  const scope = c.scope || "execution";
  if (!["execution", "persistent"].includes(scope)) msgs.push(`Sequence Scope '${scope}' is not supported: choose 'execution' (restart in every run) or 'persistent' (continue between runs)`);
  if (scope === "persistent" && !isBlank(c.block_size)) {
    const b = num(c.block_size);
    if (!isWhole(b) || b < 1 || b > MAX_BLOCK) msgs.push(`Block Size must be a whole number from 1 to ${MAX_BLOCK.toLocaleString("en-US")} (got ${JSON.stringify(c.block_size)})`);
  }
  const start = whole("start_value", "Start Value"), inc = whole("increment_by", "Increment By"), end = whole("end_value", "End Value");
  if (isBlank(c.start_value)) msgs.push("Start Value is required");
  if (isBlank(c.increment_by)) msgs.push("Increment By is required");
  if (inc === 0) msgs.push("Increment By cannot be 0: every record needs a different value");
  if (range) {
    const [lo, hi, label] = range;
    for (const [lab, v] of [["Start Value", start], ["End Value", end]]) {
      if (typeof v === "number" && (BigInt(v) < lo || BigInt(v) > hi)) msgs.push(`${lab} ${v} is outside the range of ${label} (${lo} to ${hi}): choose a larger datatype or a smaller value`);
    }
    if (typeof inc === "number" && inc !== 0 && BigInt(Math.abs(inc)) > hi - lo) msgs.push(`Increment By ${inc} is larger than the whole range of ${label}`);
  }
  if (typeof start === "number" && typeof inc === "number" && inc !== 0 && typeof end === "number") {
    if (inc > 0 && end < start) msgs.push(`End Value ${end} is below Start Value ${start} but Increment By is positive (${inc}): the sequence could not produce even its first value. Raise the End Value, or use a negative Increment By to count down`);
    else if (inc < 0 && end > start) msgs.push(`End Value ${end} is above Start Value ${start} but Increment By is negative (${inc}): the sequence could not produce even its first value. Lower the End Value, or use a positive Increment By to count up`);
  }
  if (c.cycle === true && isBlank(c.end_value)) msgs.push("Cycle needs an End Value: without one the sequence only ends at the limit of its datatype, so there is no boundary to restart from");
  const { nextval, currval } = outputNames(c);
  if (!FIELD_RE.test(nextval)) msgs.push(`the NEXTVAL output name '${nextval}' is not valid: letters, digits and _, not starting with a digit`);
  if (currval !== "" && !FIELD_RE.test(currval)) msgs.push(`the CURRVAL output name '${currval}' is not valid: letters, digits and _, not starting with a digit (empty = no CURRVAL output)`);
  const taken = new Set((incoming || []).map((f) => String(f).toLowerCase()));
  if (nextval && taken.has(nextval.toLowerCase())) msgs.push(`the NEXTVAL output '${nextval}' has the same name as an incoming field: rename the output (the sequence value would replace the incoming column)`);
  if (currval && taken.has(currval.toLowerCase())) msgs.push(`the CURRVAL output '${currval}' has the same name as an incoming field: rename the output (the sequence value would replace the incoming column)`);
  if (currval && nextval.toLowerCase() === currval.toLowerCase()) msgs.push(`NEXTVAL and CURRVAL cannot both be called '${nextval}': give them different names`);
  return [...new Set(msgs)];
}

/** The status the panel shows for a run's details (`details` of the node in the run result): clearly the LAST RUN, never the saved settings. */
export const STATUS_TEXT = {
  not_started: "No value was generated (no records arrived)",
  completed: "Completed — every record received a value",
  end_value_reached: "Completed — the last value up to the End Value was used; the next record would fail",
  failed_exhausted: "Stopped — the sequence was exhausted",
  in_progress: "Running",
};
