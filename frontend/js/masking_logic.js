// M35: the Masking transformation's pure rules (no DOM): the choices, what a new rule starts with, what is saved, the one-line summary, the output
// columns and the checks that can be made without the engine. The engine (engine/ops_masking.py + engine/masking.py) is the authority; these only
// give early, readable feedback and must say the same things (tests/ui/m35.test.js compares the lists with the engine's).
// Imported by model.js (cleaning, summary), types.js (datatypes) and masking_ui.js (the panel). It must not import any of them.
//
// Masking here is IRREVERSIBLE MASKING, not encryption: nothing in this file or the panel may suggest otherwise.

export const TECHNIQUES = [
  ["full", "Full masking"], ["partial", "Partial masking"], ["char_replace", "Character replacement"], ["random", "Random masking"],
  ["null", "Null masking"], ["constant", "Constant replacement"], ["format_preserving", "Format-preserving masking"], ["conditional", "Conditional masking"],
];
export const BASE_TECHNIQUES = TECHNIQUES.filter(([k]) => k !== "conditional");
export const TECHNIQUE_NAMES = Object.fromEntries(TECHNIQUES);
export const TEXT_TECHNIQUES = ["full", "partial", "char_replace"];
export const TECHNIQUE_HELP = {
  full: "Replaces the whole value with the masking character, as long as the original (John Smith → XXXXXXXXXX), or with a fixed length.",
  partial: "Keeps some characters at the beginning and/or the end and masks the rest (9876543210 → XXXXXX3210). A value too short to hide anything is masked completely.",
  char_replace: "Replaces only the selected kind of characters (letters, digits, listed characters …) and leaves the others, for example separators.",
  random: "Replaces the value with a random one. Text uses a character set and length; numbers and dates use a range. Never the same as the original.",
  null: "Replaces the value with NULL.",
  constant: "Replaces every value with the one you type. It must fit the output datatype.",
  format_preserving: "Keeps the shape of the value (length, separators, valid email / date / phone form) but changes the information.",
  conditional: "Different rules for different conditions: the first branch whose condition is true is applied; rows that match no branch use the 'otherwise' rule (or keep their value).",
};
export const OUTPUT_TYPES = [["auto", "Auto"], ["string", "String"], ["integer", "Integer"], ["decimal", "Decimal"], ["float", "Float"], ["boolean", "Boolean"], ["date", "Date"], ["timestamp", "Timestamp"]];
export const CHARSETS = [["digits", "Digits 0-9"], ["letters", "Letters a-z A-Z"], ["uppercase", "Uppercase A-Z"], ["lowercase", "Lowercase a-z"], ["alphanumeric", "Letters and digits"], ["custom", "Custom characters"]];
export const LENGTH_MODES = [["same", "Same as the original"], ["fixed", "Fixed length"], ["range", "Random length between …"]];
export const FULL_LENGTH_MODES = LENGTH_MODES.filter(([k]) => k !== "range");
export const TARGETS = [["letters", "Letters"], ["digits", "Digits"], ["alphanumeric", "Letters and digits"], ["listed", "Only the listed characters"], ["except_listed", "Everything except the listed characters"]];
export const FORMATS = [["auto", "Automatic (by datatype)"], ["phone", "Phone number"], ["email", "Email address"], ["date", "Date"], ["numeric", "Numeric identifier"], ["alphanumeric", "Alphanumeric identifier"]];
export const DATE_FORMATS = [["%Y-%m-%d", "2024-03-31 (%Y-%m-%d)"], ["%d/%m/%Y", "31/03/2024 (%d/%m/%Y)"], ["%m/%d/%Y", "03/31/2024 (%m/%d/%Y)"], ["%d-%m-%Y", "31-03-2024 (%d-%m-%Y)"], ["%Y/%m/%d", "2024/03/31 (%Y/%m/%d)"], ["%d.%m.%Y", "31.03.2024 (%d.%m.%Y)"], ["%Y%m%d", "20240331 (%Y%m%d)"]];
export const MODES = [["random", "Non-deterministic (secure random, different every run)"], ["deterministic", "Deterministic (keyed pseudonymization: same value → same result)"]];
export const NULL_MODES = [["keep", "Keep NULL as NULL"], ["mask", "Mask NULL too"]];
export const EMPTY_MODES = [["keep", "Keep empty text as it is"], ["mask", "Mask empty text too"]];
export const UNKNOWN_MODES = [["mask", "Treat as true: mask the value (safe)"], ["keep", "Treat as false: keep the value"]];
export const ERROR_MODES = [["reject", "Reject the row (the value is never passed on)"], ["null", "Write NULL for that value"]];
export const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
export const KEY_REF_RE = /^env:DFX_SECRET_[A-Z0-9_]{1,64}$/;
export const DEFAULT_CHAR = "X";
export const MAX_LENGTH = 1000;

/** Which settings belong to which technique (the same table as engine/masking.py check_params). */
export const SETTINGS = {
  full: ["char", "length_mode", "fixed_length"],
  partial: ["char", "keep_prefix", "keep_suffix"],
  char_replace: ["char", "target", "chars"],
  random: ["charset", "custom_chars", "length_mode", "fixed_length", "min_length", "max_length", "min", "max", "scale", "min_date", "max_date"],
  null: [],
  constant: ["value"],
  format_preserving: ["format", "keep_prefix", "keep_suffix", "email_domain", "keep_domain", "date_format", "max_shift_days"],
};
const NUMERIC_SETTINGS = ["keep_prefix", "keep_suffix", "fixed_length", "min_length", "max_length", "scale", "max_shift_days"];
export const ALL_SETTINGS = [...new Set(Object.values(SETTINGS).flat())];

const isBlank = (v) => v === "" || v === undefined || v === null;
const num = (v) => (typeof v === "string" && /^-?\d+$/.test(v.trim()) ? Number(v.trim()) : v);

/** Settings a technique starts with when it is chosen (the column's datatype decides what is useful for 'random'). */
export function defaultsFor(technique, type) {
  switch (technique) {
    case "full": return { char: DEFAULT_CHAR, length_mode: "same" };
    case "partial": return { char: DEFAULT_CHAR, keep_prefix: 0, keep_suffix: 4 };
    case "char_replace": return { char: "*", target: "letters" };
    case "random":
      if (type === "date" || type === "timestamp") return { min_date: "1950-01-01", max_date: "2005-12-31" };
      if (type === "integer" || type === "decimal" || type === "float" || type === "boolean") return {};
      return { charset: "alphanumeric", length_mode: "same" };
    case "constant": return { value: "" };
    case "format_preserving": return { format: "auto" };
    default: return {};
  }
}

/** A rule for `column` (the datatype only picks sensible starting settings). */
export const newRule = (column = "", type = null, technique = "full") => ({ column, enabled: true, technique, ...defaultsFor(technique, type) });
export const newBranch = (type = null, technique = "partial") => ({ condition: "", technique, ...defaultsFor(technique, type) });

/** What a new Masking node starts with. */
export const maskingDefaults = () => ({ rules: [], keep_original: false, mode: "random", null_handling: "keep", empty_handling: "keep", unknown_condition: "mask", on_error: "reject" });

function cleanSettings(src, technique) {
  const out = {};
  for (const k of SETTINGS[technique] || []) {
    let v = src[k];
    if (k === "keep_domain") { if (v === true) out[k] = true; continue; }
    if (isBlank(v)) continue;
    if (k === "custom_chars" && src.charset !== "custom") continue;
    if (k === "fixed_length" && src.length_mode !== "fixed") continue;
    if ((k === "min_length" || k === "max_length") && src.length_mode !== "range") continue;
    if (k === "chars" && !["listed", "except_listed"].includes(src.target)) continue;
    if (k === "email_domain" && (src.format !== "email" || src.keep_domain === true)) continue;
    if (k === "keep_domain" && src.format !== "email") continue;
    if (k === "date_format" && src.format !== "date" && src.format !== "auto") continue;
    if (k === "max_shift_days" && src.format !== "date" && src.format !== "auto") continue;
    if ((k === "keep_prefix" || k === "keep_suffix") && !["phone", "numeric", "alphanumeric", "auto"].includes(src.format || "auto") && technique === "format_preserving") continue;
    if (NUMERIC_SETTINGS.includes(k)) v = num(v);
    out[k] = typeof v === "string" && !["char", "value", "chars", "custom_chars"].includes(k) ? v.trim() : v;
  }
  return out;
}

/** What the engine receives: blank rows removed, settings that do not belong to the technique dropped, numbers as numbers. Mutates and returns `c`. */
export function cleanMasking(c) {
  const d = maskingDefaults();
  const rules = Array.isArray(c.rules) ? c.rules : [];
  c.rules = rules.filter((r) => r && typeof r === "object" && !isBlank(r.column)).map((r) => {
    const technique = r.technique || "full", q = { column: r.column };
    if (r.enabled === false) q.enabled = false;
    q.technique = technique;
    if (!isBlank(r.output) && r.output !== r.column) q.output = typeof r.output === "string" ? r.output.trim() : r.output;
    if (!isBlank(r.output_type) && r.output_type !== "auto") q.output_type = r.output_type;
    if (technique === "conditional") {
      q.branches = (Array.isArray(r.branches) ? r.branches : []).filter((b) => b && typeof b === "object").map((b) => ({ condition: typeof b.condition === "string" ? b.condition.trim() : "", technique: b.technique || "partial", ...cleanSettings(b, b.technique || "partial") }));
      const o = r.otherwise;
      if (o && typeof o === "object" && o.technique && o.technique !== "keep") q.otherwise = { technique: o.technique, ...cleanSettings(o, o.technique) };
    } else {
      if (typeof r.condition === "string" && r.condition.trim()) q.condition = r.condition.trim();
      Object.assign(q, cleanSettings(r, technique));
    }
    return q;
  });
  for (const k of ["null_handling", "empty_handling", "unknown_condition", "on_error", "mode"]) if (!c[k]) c[k] = d[k];
  c.keep_original = c.keep_original === true;
  if (c.mode !== "deterministic") delete c.key_ref;
  else if (typeof c.key_ref === "string") c.key_ref = c.key_ref.trim();
  if (c.case_sensitive !== false) delete c.case_sensitive;
  if (typeof c.description === "string" && c.description.trim() === "") delete c.description;
  return c;
}

const cut = (s, n = 46) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
/** The text under the node on the canvas. */
export function maskingSummary(c) {
  const on = (c.rules || []).filter((r) => r && r.column && r.enabled !== false);
  if (!on.length) return "add masking rules";
  const kinds = [...new Set(on.map((r) => TECHNIQUE_NAMES[r.technique] || r.technique))];
  const first = kinds.length === 1 ? kinds[0] : `${kinds.length} techniques`;
  return cut(`${on.length} column${on.length === 1 ? "" : "s"} · ${first}${c.mode === "deterministic" ? " · deterministic" : ""}`);
}

const TYPE_OK = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
/** The datatype a rule produces, or null when it cannot be known without data (the same rules as the engine). */
export function effectiveType(rule, inType) {
  if (rule.output_type && rule.output_type !== "auto" && TYPE_OK.includes(rule.output_type)) return rule.output_type;
  const parts = rule.technique === "conditional" ? [...(rule.branches || []), ...(rule.otherwise && rule.otherwise.technique ? [rule.otherwise] : [])] : [rule];
  if (parts.some((p) => TEXT_TECHNIQUES.includes(p.technique))) return "string";
  return inType || null;
}

/**
 * The columns that leave the node, in order: [{name, type, source, status}] where status is "masked" (replaces its column), "new" (a new masked column),
 * "kept" (an original that stays next to its masked copy) or "passed" (no rule). Same naming rules as the engine.
 */
export function outputColumns(incoming, types, c) {
  const rules = new Map();
  for (const r of c.rules || []) if (r && r.column && r.enabled !== false && !rules.has(r.column)) rules.set(r.column, r);
  const out = [];
  for (const f of incoming || []) {
    const r = rules.get(f);
    if (!r) { out.push({ name: f, type: (types || {})[f] || null, source: f, status: "passed" }); continue; }
    const name = isBlank(r.output) ? f : String(r.output).trim();
    if (name === f) { out.push({ name: f, type: effectiveType(r, (types || {})[f]), source: f, status: "masked" }); continue; }
    if (c.keep_original === true) out.push({ name: f, type: (types || {})[f] || null, source: f, status: "kept" });
    out.push({ name, type: effectiveType(r, (types || {})[f]), source: f, status: "new" });
  }
  return out;
}

const whole = (v, lo = 0, hi = MAX_LENGTH) => typeof v === "number" && Number.isInteger(v) && v >= lo && v <= hi;
const isNumber = (v) => (typeof v === "number" && Number.isFinite(v)) || (typeof v === "string" && /^\s*-?\d+(\.\d+)?\s*$/.test(v));
const isoDate = (v) => typeof v === "string" && /^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$/.test(v.trim()) && !Number.isNaN(Date.parse(v.trim().replace(" ", "T")));
const label = (technique) => String(technique).replace(/_/g, " ");

/** Problems with the settings of ONE technique (a rule or a branch), in the engine's wording where possible. */
export function settingProblems(s, technique, outType) {
  const out = [];
  const raw = (k) => (isBlank(s[k]) ? undefined : num(s[k]));
  const ch = isBlank(s.char) ? DEFAULT_CHAR : s.char;
  if (SETTINGS[technique] && SETTINGS[technique].includes("char") && ([...String(ch)].length !== 1 || /[\u0000-\u001f]/.test(String(ch)) || (/\s/.test(ch) && ch !== " "))) out.push("The masking character must be exactly one printable character, for example X, * or #.");
  if (technique === "full") {
    if (s.length_mode === "fixed" && !whole(raw("fixed_length"), 1)) out.push(`The fixed length must be a whole number from 1 to ${MAX_LENGTH}.`);
  } else if (technique === "partial") {
    for (const k of ["keep_prefix", "keep_suffix"]) if (raw(k) !== undefined && !whole(raw(k), 0)) out.push(`${k === "keep_prefix" ? "Retain prefix" : "Retain suffix"} must be a whole number from 0 to ${MAX_LENGTH}.`);
    if (!(raw("keep_prefix") > 0) && !(raw("keep_suffix") > 0)) out.push("Partial masking needs at least one character to retain at the beginning or at the end (use full masking to hide everything).");
  } else if (technique === "char_replace") {
    if ((s.target === "listed" || s.target === "except_listed") && isBlank(s.chars)) out.push("List the characters to replace (or to keep).");
  } else if (technique === "random") {
    if (s.charset === "custom" && (isBlank(s.custom_chars) || String(s.custom_chars).length > 256)) out.push("A custom character set needs 1 to 256 characters.");
    if (s.length_mode === "fixed" && !whole(raw("fixed_length"), 1)) out.push(`The fixed length must be a whole number from 1 to ${MAX_LENGTH}.`);
    if (s.length_mode === "range") {
      const lo = raw("min_length"), hi = raw("max_length");
      if (!whole(lo, 1) || !whole(hi, 1)) out.push(`The minimum and maximum length must be whole numbers from 1 to ${MAX_LENGTH}.`);
      else if (lo > hi) out.push("The minimum length is greater than the maximum length.");
    }
    for (const k of ["min", "max"]) if (!isBlank(s[k]) && !isNumber(s[k])) out.push(`${k === "min" ? "Minimum" : "Maximum"} must be a number.`);
    if (!isBlank(s.min) && !isBlank(s.max) && isNumber(s.min) && isNumber(s.max) && Number(s.min) > Number(s.max)) out.push("The minimum is greater than the maximum.");
    if (!isBlank(s.scale) && !whole(raw("scale"), 0, 12)) out.push("Decimals must be a whole number from 0 to 12.");
    for (const k of ["min_date", "max_date"]) if (!isBlank(s[k]) && !isoDate(s[k])) out.push(`${k === "min_date" ? "Earliest" : "Latest"} date must look like 1950-01-31.`);
    if (!isBlank(s.min_date) && !isBlank(s.max_date) && isoDate(s.min_date) && isoDate(s.max_date) && s.min_date > s.max_date) out.push("The earliest date is after the latest date.");
  } else if (technique === "constant") {
    if (typeof s.value !== "string" || s.value === "") out.push("A replacement value is required for constant replacement.");
    else if (outType && outType !== "string") {
      const v = s.value.trim();
      const ok = { integer: /^-?\d+$/, decimal: /^-?\d+(\.\d+)?$/, float: /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/, boolean: /^(true|false|1|0|yes|no|y|n)$/i, date: /^\d{4}-\d{2}-\d{2}$/, timestamp: /^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$/ }[outType];
      if (ok && !ok.test(v)) out.push(`The replacement value is not a valid ${outType} (the column's output datatype).`);
    }
  } else if (technique === "format_preserving") {
    for (const k of ["keep_prefix", "keep_suffix"]) if (raw(k) !== undefined && !whole(raw(k), 0)) out.push(`${k === "keep_prefix" ? "Retain prefix" : "Retain suffix"} must be a whole number from 0 to ${MAX_LENGTH}.`);
    if (!isBlank(s.max_shift_days) && !whole(raw("max_shift_days"), 1, 36500)) out.push("The maximum shift must be a whole number of days from 1 to 36500.");
    if (!isBlank(s.email_domain) && !/^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(s.email_domain)) out.push("The email domain must look like example.com.");
  }
  return out;
}

/** Quick checks that need no engine. `incoming`: field names arriving (may be empty while nothing is connected); `types`: their datatypes. */
export function localProblems(c, incoming = [], types = {}) {
  const out = [], names = new Set(incoming), rules = (c.rules || []).filter((r) => r && typeof r === "object");
  const enabled = rules.filter((r) => r.enabled !== false);
  if (!enabled.length) return [rules.length ? "Every masking rule is switched off: enable at least one." : "Add at least one masking rule: choose a column and a technique."];
  const seen = new Set(), outs = new Map();
  rules.forEach((r, i) => {
    const tag = `Rule ${i + 1}${r.column ? ` (${r.column})` : ""}`;
    if (isBlank(r.column)) { if (r.enabled !== false) out.push(`${tag}: choose the column to mask.`); return; }
    if (names.size && !names.has(r.column)) { out.push(`${tag}: the column ${r.column} is not among the incoming fields.`); return; }
    if (r.enabled === false) return;
    if (seen.has(r.column)) out.push(`${tag}: ${r.column} already has a rule. Use the Conditional technique for different rules on different conditions.`);
    seen.add(r.column);
    const outName = isBlank(r.output) ? r.column : String(r.output).trim();
    if (!NAME_RE.test(outName)) out.push(`${tag}: the output column name must use letters, digits and underscore, and not start with a digit.`);
    else if (outName !== r.column && names.has(outName)) out.push(`${tag}: the output column ${outName} already exists upstream. Choose a new name, or leave it empty to replace ${r.column}.`);
    else if (outs.has(outName)) out.push(`${tag}: the output column ${outName} is also used by another rule.`);
    else outs.set(outName, r.column);
    const outType = effectiveType(r, types[r.column]);
    if (!TECHNIQUE_NAMES[r.technique]) { out.push(`${tag}: choose a masking technique.`); return; }
    if (r.technique === "conditional") {
      const branches = (r.branches || []).filter((b) => b && typeof b === "object");
      if (!branches.length) out.push(`${tag}: add at least one branch (a condition and a technique).`);
      branches.forEach((b, j) => {
        const bt = `${tag}, branch ${j + 1}`;
        if (isBlank(b.condition) || !String(b.condition).trim()) out.push(`${bt}: a condition is required.`);
        if (!BASE_TECHNIQUES.some(([k]) => k === b.technique)) out.push(`${bt}: choose a technique.`);
        else out.push(...settingProblems(b, b.technique, outType).map((m) => `${bt}: ${m}`));
        if (TEXT_TECHNIQUES.includes(b.technique) && outType && outType !== "string" && !/^\d$/.test(isBlank(b.char) ? DEFAULT_CHAR : b.char)) out.push(`${bt}: ${label(b.technique)} masking writes text: use output datatype String.`);
      });
      const o = r.otherwise;
      if (o && o.technique && o.technique !== "keep") {
        if (!BASE_TECHNIQUES.some(([k]) => k === o.technique)) out.push(`${tag}, otherwise: choose a technique.`);
        else out.push(...settingProblems(o, o.technique, outType).map((m) => `${tag}, otherwise: ${m}`));
      }
    } else {
      out.push(...settingProblems(r, r.technique, outType).map((m) => `${tag}: ${m}`));
      if (TEXT_TECHNIQUES.includes(r.technique) && outType && outType !== "string" && !/^\d$/.test(isBlank(r.char) ? DEFAULT_CHAR : r.char)) out.push(`${tag}: ${label(r.technique)} masking writes text: use output datatype String.`);
    }
  });
  if (c.mode === "deterministic") {
    if (isBlank(c.key_ref)) out.push("Deterministic masking needs a key reference such as env:DFX_SECRET_MASKING_KEY (the secret itself is never stored in the mapping).");
    else if (!KEY_REF_RE.test(String(c.key_ref).trim())) out.push("The key reference must look like env:DFX_SECRET_NAME. Never type the secret itself here.");
  }
  return out;
}
