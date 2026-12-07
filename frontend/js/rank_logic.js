// M32: the Rank transformation's pure rules (no DOM): the choices, what is saved, the one-line summary, the wording of Top N / Bottom N and the
// checks that can be made without the engine. The engine (engine/ops_rank.py) is the authority; these only give early, readable feedback.
// Imported by model.js (cleaning, summary) and rank_ui.js (the panel). It must not import either of them.

export const RANK_FUNCTIONS = [
  ["rank", "Rank — ties share a rank, the next rank is skipped (1, 2, 2, 4)"],
  ["dense_rank", "Dense Rank — ties share a rank, no gaps (1, 2, 2, 3)"],
  ["row_number", "Row Number — every row gets its own number (1, 2, 3, 4)"],
];
export const FUNCTION_NAMES = { rank: "Rank", dense_rank: "Dense Rank", row_number: "Row Number" };
export const RANK_TYPES = [["integer", "Integer"], ["decimal", "Decimal"], ["float", "Float"], ["string", "String"]];
export const SELECTIONS = [["all", "All records"], ["top", "Top N"], ["bottom", "Bottom N"]];
export const TIE_MODES = [["keep", "Keep tied rows (follow the ranking function)"], ["exact", "Exactly N rows (the first to arrive win a tie)"]];
export const DIRECTIONS = [["asc", "Ascending"], ["desc", "Descending"]];
export const NULL_POSITIONS = [["last", "Nulls last"], ["first", "Nulls first"]];
export const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** What a new Rank node starts with. */
export const rankDefaults = () => ({
  partition_by: [], order_by: [{ field: "", order: "desc", nulls: "last" }], function: "rank", output: "RANK", type: "integer", selection: "all",
});

const isBlank = (v) => v === "" || v === undefined || v === null;
const whole = (v) => (typeof v === "string" && /^-?\d+$/.test(v.trim()) ? Number(v.trim()) : v);

/** What the engine receives: empty rows removed, N only for Top / Bottom, ties only when not the default. Mutates and returns `c`. */
export function cleanRank(c) {
  c.partition_by = (c.partition_by || []).filter(Boolean);
  c.order_by = (c.order_by || []).filter((k) => k && k.field).map((k) => ({ field: k.field, order: k.order || "asc", nulls: k.nulls || "last" }));
  c.function = c.function || "rank";
  c.output = typeof c.output === "string" ? c.output.trim() : c.output;
  if (isBlank(c.output)) delete c.output;
  c.type = c.type || "integer";
  c.selection = c.selection || "all";
  if (c.selection === "all") { delete c.n; delete c.ties; } else {
    const n = whole(c.n);
    if (isBlank(n)) delete c.n; else c.n = n;
    if (c.ties !== "exact") delete c.ties;
  }
  if (typeof c.description === "string" && c.description.trim() === "") delete c.description;
  return c;
}

/** The text under the node on the canvas. */
export function rankSummary(c) {
  const order = (c.order_by || []).filter((k) => k && k.field);
  if (!order.length) return "choose ranking columns";
  const first = `${order[0].field} ${order[0].order === "desc" ? "↓" : "↑"}${order.length > 1 ? ` +${order.length - 1}` : ""}`;
  const part = (c.partition_by || []).filter(Boolean);
  const sel = c.selection === "top" || c.selection === "bottom" ? ` · ${c.selection === "top" ? "top" : "bottom"} ${c.n ?? "?"}` : "";
  return `${FUNCTION_NAMES[c.function || "rank"] || c.function} by ${first}${part.length ? ` per ${part.length === 1 ? part[0] : `${part.length} fields`}` : ""}${sel}`.slice(0, 46);
}

/** True when the rows kept by Top / Bottom are the ones ranked 1..N (Descending + Top, Ascending + Bottom). */
export function keepsFromRankOne(c) {
  const first = (c.order_by || []).find((k) => k && k.field);
  if (!first || (c.selection !== "top" && c.selection !== "bottom")) return true;
  return (c.selection === "top") === (first.order === "desc");
}

/** The exact meaning of the chosen selection, in words (shown in the panel; NOTES.md says the same). */
export function selectionText(c) {
  const sel = c.selection || "all", fn = c.function || "rank", n = c.n ?? "N";
  const where = (c.partition_by || []).filter(Boolean).length ? "inside every partition" : "over all rows";
  if (sel === "all") return "Every row leaves, with its rank.";
  const first = (c.order_by || []).find((k) => k && k.field);
  const end = sel === "top" ? "highest" : "lowest";
  let text = `${sel === "top" ? "Top" : "Bottom"} ${n} keeps the ${end} rows of ${first ? first.field : "the first ranking column"}, ${where}.`;
  if (fn === "row_number") text += ` A row number has no ties: exactly ${n} rows are kept.`;
  else if (c.ties === "exact") text += ` Never more than ${n} rows; of rows that tie at the boundary, the ones that arrived first stay.`;
  else if (fn === "rank") text += ` Every row with a rank of ${n} or better stays, so a tie that crosses the boundary keeps all of its rows (more than ${n} rows can leave).`;
  else text += ` Every row with a dense rank of ${n} or better stays: ${n} distinct values.`;
  if (!keepsFromRankOne(c)) text += ` Rank numbers follow the order above, so the kept rows are not numbered 1..${n} (use ${sel === "top" ? "Descending" : "Ascending"} for that).`;
  return text;
}

/** Problems that can be seen without the engine. `incoming` is the list of field names arriving at the node (empty when unknown). */
export function localProblems(c, incoming = []) {
  const out = [], known = incoming.length > 0, have = new Set(incoming);
  const part = (c.partition_by || []).filter(Boolean), order = (c.order_by || []).filter((k) => k && k.field);
  const dup = (list) => list.filter((x, i) => list.indexOf(x) !== i);
  if (!order.length) out.push("Add at least one ranking column.");
  for (const f of new Set(dup(order.map((k) => k.field)))) out.push(`Ranking column ${f} is listed twice.`);
  for (const f of new Set(dup(part))) out.push(`Partition column ${f} is listed twice.`);
  if (known) {
    for (const f of part) if (!have.has(f)) out.push(`Partition column ${f} is not available from the previous step.`);
    for (const k of order) if (!have.has(k.field)) out.push(`Ranking column ${k.field} is not available from the previous step.`);
  }
  if (isBlank(c.output) || !NAME_RE.test(String(c.output))) out.push("Give the rank output column a name: letters, digits and underscore, not starting with a digit.");
  else if (known && have.has(c.output)) out.push(`The name ${c.output} is already used by an incoming column: choose another name.`);
  if (c.selection === "top" || c.selection === "bottom") {
    const n = whole(c.n);
    if (!(Number.isInteger(n) && n >= 1)) out.push(`${c.selection === "top" ? "Top" : "Bottom"} N needs N as a whole number of at least 1.`);
  }
  return out;
}
