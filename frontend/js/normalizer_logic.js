// M36: the Normalizer transformation's pure rules (no DOM): the choices, what a new node starts with, what is saved, the one-line summary, the output
// columns and the checks that can be made without the engine. The engine (engine/ops_normalizer.py) is the authority; these only give early,
// readable feedback and must say the same things (tests/ui/m36.test.js compares the lists with the engine's).
// Imported by model.js (defaults, cleaning, summary), types.js (datatypes) and normalizer_ui.js (the panel). It must not import any of them.

export const MULTI_GROUP = [
  ["sequential", "Sequential — each group is expanded on its own (rows of one group have NULL in the other groups' fields)"],
  ["align", "Aligned — row k holds the k-th value of every group (a shorter group gives NULL)"],
];
export const NULL_MODES = [["skip", "Skip NULL values (no row)"], ["emit", "Write a row with a NULL value"]];
export const EMPTY_MODES = [["skip", "Skip empty text (no row)"], ["keep", "Keep empty text as a value"], ["null", "Write a row with a NULL value"]];
export const BLANK_MODES = [["as_empty", "Treat text of spaces only like empty text"], ["as_value", "Treat it as a value"]];
export const EMPTY_RECORD = [["drop", "Drop the input record"], ["keep_one", "Keep one row (fields kept, values NULL)"]];
export const MISSING_MODES = [["error", "Report a design error"], ["ignore", "Ignore the column"]];
export const ERROR_MODES = [["reject", "Reject the input record"], ["null", "Write NULL for that value"]];
export const NUMBERING = [["position", "Position — the occurrence number configured for the column"], ["sequence", "Sequence — 1, 2, 3 … over the values actually written"]];
export const TYPES = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
export const OUTPUT_TYPES = [["auto", "Auto (common type of the columns)"], ...TYPES.map((t) => [t, t[0].toUpperCase() + t.slice(1)])];
export const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
const NUMERIC_ORDER = ["integer", "decimal", "float"];

/** What a new Normalizer node starts with: no group yet (the panel asks for one), the generated OCCURRENCE field, NULL and empty values skipped. */
export const normalizerDefaults = () => ({
  groups: [], multi_group: "sequential", occurrence_field: "OCCURRENCE", occurrence_numbering: "position",
  null_handling: "skip", empty_handling: "skip", blank_handling: "as_empty", empty_record: "drop", missing_columns: "error", on_error: "reject",
});

/** A group the user adds: the name is the next free GROUP_n, the output field starts with the same name. */
export function newGroup(c) {
  const used = new Set((c.groups || []).map((g) => g && g.name));
  let i = (c.groups || []).length + 1;
  while (used.has(`GROUP_${i}`)) i += 1;
  return { name: `GROUP_${i}`, output: "", type: "auto", enabled: true, columns: [] };
}

const isBlank = (v) => v === "" || v === undefined || v === null;
const whole = (v) => (typeof v === "string" && /^\d+$/.test(v.trim()) ? Number(v.trim()) : v);
const colOf = (x) => (typeof x === "string" ? { column: x } : x);

/** Groups that count (enabled), with their enabled, named columns. */
export const activeGroups = (c) => (c.groups || []).filter((g) => g && g.enabled !== false)
  .map((g) => ({ ...g, cols: (g.columns || []).map(colOf).filter((x) => x && x.enabled !== false && x.column) }));

/** True when aligned groups apply (align only means something with two or more groups). */
export const isAligned = (c) => c.multi_group === "align" && activeGroups(c).length > 1;

/** What the engine receives: blank rows removed, numbers as numbers, only the settings that apply. Mutates and returns `c`. */
export function cleanNormalizer(c) {
  c.groups = (c.groups || []).filter((g) => g && typeof g === "object").map((g) => {
    const out = { name: typeof g.name === "string" ? g.name.trim() : g.name, output: typeof g.output === "string" ? g.output.trim() : g.output, type: g.type || "auto", enabled: g.enabled !== false };
    if (isBlank(out.output)) out.output = out.name;
    if (!isBlank(g.group_id) && g.group_id !== g.name) out.group_id = g.group_id;
    out.columns = (g.columns || []).map(colOf).filter((x) => x && !isBlank(x.column)).map((x, i) => {
      const o = { column: x.column, occurrence: isBlank(x.occurrence) ? i + 1 : whole(x.occurrence), enabled: x.enabled !== false };
      return o;
    });
    return out;
  });
  c.multi_group = c.multi_group || "sequential";
  for (const k of ["group_field", "source_field"]) {
    if (typeof c[k] === "string") c[k] = c[k].trim();
    if (isBlank(c[k]) || isAligned(c)) delete c[k];        // one aligned row belongs to several groups: no group / source field
  }
  if (typeof c.occurrence_field === "string") c.occurrence_field = c.occurrence_field.trim();
  if (c.occurrence_field === undefined || c.occurrence_field === null) c.occurrence_field = "OCCURRENCE";   // "" is kept: it means "no occurrence field"
  c.occurrence_numbering = isAligned(c) ? "sequence" : (c.occurrence_numbering || "position");
  c.null_handling = c.null_handling || "skip";
  c.empty_handling = c.empty_handling || "skip";
  c.blank_handling = c.blank_handling || "as_empty";
  c.empty_record = c.empty_record || "drop";
  c.missing_columns = c.missing_columns || "error";
  c.on_error = c.on_error || "reject";
  if (Array.isArray(c.keep)) c.keep = c.keep.filter(Boolean);
  if (c.keep && c.keep.length === 0 && c.keep_all === true) delete c.keep;
  delete c.keep_all;
  if (typeof c.description === "string" && c.description.trim() === "") delete c.description;
  return c;
}

/** The datatype that holds every value of `types`, or [null, problem]. Same rule as the engine's common_type(). */
export function commonType(types) {
  const kinds = [...new Set(types.filter(Boolean))].sort();
  if (!kinds.length) return [null, null];
  if (kinds.length === 1) return [kinds[0], null];
  if (kinds.every((k) => NUMERIC_ORDER.includes(k))) return [kinds.reduce((a, b) => (NUMERIC_ORDER.indexOf(b) > NUMERIC_ORDER.indexOf(a) ? b : a)), null];
  return [null, `its columns have datatypes that do not fit together (${kinds.join(", ")})`];
}

/** The fields that are carried over unchanged: `keep` when chosen, otherwise every incoming field that is not a repeating column. */
export function keptFields(c, incoming) {
  const used = new Set(activeGroups(c).flatMap((g) => g.cols.map((x) => x.column)));
  return Array.isArray(c.keep) ? c.keep.filter((f) => incoming.includes(f) && !used.has(f)) : incoming.filter((f) => !used.has(f));
}

/** The output columns in the engine's order: [{ name, type (or null), kind: kept | value | group | source | occurrence }]. */
export function outputColumns(incoming, types, c) {
  const out = [];
  for (const f of keptFields(c, incoming)) out.push({ name: f, type: types[f] || null, kind: "kept" });
  const seen = new Set();
  for (const g of activeGroups(c)) {
    const name = g.output || g.name;
    if (!name || seen.has(name)) continue;
    seen.add(name);
    const t = g.type && g.type !== "auto" ? g.type : commonType(g.cols.map((x) => types[x.column]))[0];
    out.push({ name, type: t || null, kind: "value", group: g.name });
  }
  const aligned = isAligned(c);
  if (c.group_field && !aligned) out.push({ name: c.group_field, type: "string", kind: "group" });
  if (c.source_field && !aligned) out.push({ name: c.source_field, type: "string", kind: "source" });
  if (c.occurrence_field) out.push({ name: c.occurrence_field, type: "integer", kind: "occurrence" });
  return out;
}

/** The one-line text under the node on the canvas. */
export function normalizerSummary(c) {
  const gs = activeGroups(c);
  if (!gs.length) return "add a repeating group";
  const n = gs.reduce((a, g) => a + g.cols.length, 0);
  if (!n) return "choose the repeating columns";
  if (gs.length === 1) return `${n} column${n === 1 ? "" : "s"} → ${gs[0].output || gs[0].name}`;
  return `${gs.length} groups · ${n} columns · ${c.multi_group === "align" ? "aligned" : "sequential"}`;
}

/** What the settings mean for the rows, in words (the same rules as the engine). */
export function semanticsText(c) {
  const parts = [];
  parts.push(c.null_handling === "emit" ? "A NULL value gives a row with NULL." : "A NULL value gives no row.");
  parts.push(c.empty_handling === "keep" ? "Empty text is kept as a value." : c.empty_handling === "null" ? "Empty text gives a row with NULL." : "Empty text gives no row.");
  if (c.empty_record === "keep_one") parts.push("An input record without any row still gives one row.");
  if (activeGroups(c).length > 1) {
    parts.push(isAligned(c) ? "Groups are aligned: row k takes the k-th value of each group (rows = the longest group)." : "Groups are expanded one after the other (rows = sum of the groups); there is never a Cartesian product.");
  }
  return parts.join(" ");
}

/** Checks that need no engine. Same wording as the engine where the check is the same. */
export function localProblems(c, incoming, types = {}) {
  const msgs = [];
  const groups = c.groups || [];
  if (!groups.length) return ["no repeating group is configured: add a group and choose its input columns"];
  const names = [], claimed = {};
  let enabled = 0;
  groups.forEach((g, i) => {
    if (!g) return;
    const tag = g.name ? `group '${g.name}'` : `group ${i + 1}`;
    if (!NAME_RE.test(g.name || "")) msgs.push(`${tag}: the group name must be a valid name (letters, digits and underscore, not starting with a digit)`);
    else if (names.includes(g.name)) msgs.push(`${tag} is configured more than once: group names must be unique`);
    else names.push(g.name);
    if (g.enabled === false) return;
    enabled += 1;
    const out = g.output || g.name;
    if (out && !NAME_RE.test(out)) msgs.push(`${tag}: the output field '${out}' is not a valid name (letters, digits and underscore, not starting with a digit)`);
    const cols = (g.columns || []).map(colOf).filter((x) => x && x.enabled !== false);
    if (!cols.length) { msgs.push(`${tag} has no input columns: choose the columns that repeat`); return; }
    const occ = {};
    const known = [];
    cols.forEach((x, j) => {
      if (isBlank(x.column)) { msgs.push(`${tag}: column ${j + 1} has no input column chosen`); return; }
      if (incoming.length && !incoming.includes(x.column) && c.missing_columns !== "ignore") msgs.push(`${tag}: input column '${x.column}' does not exist upstream`);
      const o = isBlank(x.occurrence) ? j + 1 : whole(x.occurrence);
      if (!Number.isInteger(o) || o < 1) msgs.push(`${tag}: the occurrence of '${x.column}' must be a whole number of 1 or more (got ${JSON.stringify(x.occurrence)})`);
      else if (occ[o]) msgs.push(`${tag}: occurrence ${o} is used by both '${occ[o]}' and '${x.column}': occurrence numbers must be unique inside a group`);
      else occ[o] = x.column;
      if (claimed[x.column]) msgs.push(claimed[x.column] === g.name ? `${tag}: input column '${x.column}' is listed more than once` : `input column '${x.column}' is assigned to both group '${claimed[x.column]}' and ${tag}: a column can repeat in only one group`);
      else claimed[x.column] = g.name;
      if (types[x.column]) known.push(types[x.column]);
    });
    if ((g.type || "auto") === "auto") { const p = commonType(known)[1]; if (p) msgs.push(`${tag}: ${p}: choose an output datatype to convert them to`); }
  });
  if (!enabled) msgs.push("every repeating group is disabled: enable at least one group");
  const multi = activeGroups(c).length > 1, aligned = c.multi_group === "align" && multi;
  if (aligned) {
    if (c.group_field) msgs.push("group_field cannot be used when several groups are aligned (one output row belongs to several groups): use multi_group 'sequential' or remove the field");
    if (c.source_field) msgs.push("source_field cannot be used when several groups are aligned (one output row takes values from several columns): use multi_group 'sequential' or remove the field");
  }
  for (const [label, n] of [["occurrence_field", c.occurrence_field], ["group_field", c.group_field], ["source_field", c.source_field]]) {
    if (!isBlank(n) && !NAME_RE.test(n)) msgs.push(`config.${label} '${n}' is not a valid name (letters, digits and underscore, not starting with a digit)`);
  }
  // names used twice in the output
  const kept = keptFields(c, incoming);
  const seen = new Map();
  const outs = [];
  for (const g of activeGroups(c)) {
    const o = g.output || g.name;
    if (!o || !NAME_RE.test(o)) continue;
    if (outs.includes(o)) {
      if (aligned) msgs.push(`group '${g.name}': output field '${o}' is already used by another group: aligned groups need different output fields`);
    } else outs.push(o);
  }
  for (const [label, list] of [["a kept field", kept], ["an output field", outs], ["a generated field", [c.group_field, c.source_field, c.occurrence_field].filter((x) => !isBlank(x) && !(aligned && (x === c.group_field || x === c.source_field)))]]) {
    for (const n of list) {
      const key = String(n).toLowerCase();
      if (seen.has(key)) msgs.push(`the name '${n}' is used twice in the output (${seen.get(key)} and ${label}): rename one of them`);
      else seen.set(key, label);
    }
  }
  return [...new Set(msgs)];
}

/** Automatic discovery of repeating columns: incoming fields that share a name stem and end in a number (PHONE_1, PHONE_2, PHONE3 ...).
 *  Only columns not used by a group yet count; a stem needs at least two columns. Returns groups ready to add (the user can change everything). */
export function suggestGroups(incoming, c) {
  const used = new Set((c.groups || []).flatMap((g) => (g && g.columns ? g.columns.map(colOf).map((x) => x && x.column) : [])));
  const stems = new Map();
  for (const f of incoming) {
    if (used.has(f)) continue;
    const m = /^(.*?[A-Za-z])[_ -]?(\d+)$/.exec(f);
    if (!m) continue;
    const stem = m[1].replace(/[_ -]+$/, "");
    if (!stems.has(stem)) stems.set(stem, []);
    stems.get(stem).push({ column: f, occurrence: Number(m[2]) });
  }
  const taken = new Set((c.groups || []).map((g) => g && g.name));
  const out = [];
  for (const [stem, cols] of stems) {
    if (cols.length < 2) continue;
    cols.sort((a, b) => a.occurrence - b.occurrence);
    const seenOcc = new Set(cols.map((x) => x.occurrence));
    const name = NAME_RE.test(stem) ? stem.toUpperCase() : `GROUP_${out.length + 1}`;
    if (taken.has(name)) continue;
    taken.add(name);
    out.push({ name, output: name, type: "auto", enabled: true, columns: cols.map((x, i) => ({ column: x.column, occurrence: seenOcc.size === cols.length ? x.occurrence : i + 1, enabled: true })) });
  }
  return out;
}

// ---- M40: helpers for the panel. None of them changes what the engine does or what is saved unless the user edits something.

/** The occurrence number of a newly added column: one more than the highest in the list (counting blank numbers as their position), so it never collides. */
export function nextOccurrence(columns) {
  const used = (columns || []).map(colOf).map((x, i) => (x && !isBlank(x.occurrence) ? whole(x.occurrence) : i + 1)).filter((n) => Number.isInteger(n) && n > 0);
  return used.length ? Math.max(...used) + 1 : 1;
}

/** True when the rows of a group are not listed in the order their values leave in (the engine sorts by occurrence number, not by row). */
export function orderDiffers(columns) {
  const occ = (columns || []).map(colOf).map((x, i) => (x && !isBlank(x.occurrence) ? whole(x.occurrence) : i + 1));
  return occ.some((n, i) => i > 0 && Number.isInteger(n) && Number.isInteger(occ[i - 1]) && n < occ[i - 1]);
}

/** Numbers the columns 1, 2, 3 ... in the order they are listed. Mutates the list. */
export function renumber(columns) { columns.forEach((x, i) => { x.occurrence = i + 1; }); }

/** After an edit: a field that now repeats cannot also be in the explicit `keep` list (the engine refuses that). */
export function pruneKeep(c) {
  if (!Array.isArray(c.keep)) return;
  const used = new Set(activeGroups(c).flatMap((g) => g.cols.map((x) => x.column)));
  c.keep = c.keep.filter((f) => !used.has(f));
}

/** Names in `keep` that no longer arrive from upstream. Unknown (not connected) gives nothing. */
export const staleKept = (c, incoming) => (Array.isArray(c.keep) && incoming.length ? c.keep.filter((f) => !incoming.includes(f)) : []);

/** Where each output column comes from: the outputColumns() list plus, per column, the groups that feed it and their input columns. */
export function outputDetails(incoming, types, c) {
  return outputColumns(incoming, types, c).map((o) => {
    if (o.kind === "kept") return { ...o, groups: [], sources: [o.name] };
    if (o.kind !== "value") return { ...o, groups: [], sources: [] };
    const feeding = activeGroups(c).filter((g) => (g.output || g.name) === o.name);
    return { ...o, groups: feeding.map((g) => g.name), sources: feeding.flatMap((g) => g.cols.map((x) => x.column)) };
  });
}

/** The part of the panel a problem belongs to, so it can be shown next to it: "group:<index>", "groups", "input", "output", "options" or "general". */
export function problemPlace(message, c) {
  const m = String(message);
  const i = (c.groups || []).findIndex((g, n) => g && (g.name ? m.startsWith(`group '${g.name}'`) : m.startsWith(`group ${n + 1}`)));
  if (i >= 0) return `group:${i}`;
  if (/^kept field|config\.keep/.test(m)) return "input";
  if (/used twice in the output|config\.(occurrence|group|source)_field|^(group|source)_field cannot/.test(m)) return "output";
  if (/^no repeating group|^every repeating group|^group \d|^group '|assigned to both group|config\.groups/.test(m)) return "groups";
  if (/^config\.|^occurrence_numbering/.test(m)) return "options";
  return "general";
}
