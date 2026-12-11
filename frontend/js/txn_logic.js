// M34: the Transaction Control transformation's pure rules (no DOM): the constants, what is saved, the one-line summary and the checks that can be
// made without the engine. The engine (engine/ops_txn.py + engine/txn.py) is the authority; these only give early, readable feedback.
// The table below must equal engine/txn.py TC_CONSTANTS (a test compares the names and the descriptions' first words).
// Imported by model.js (cleaning, summary) and txn_ui.js (the panel). It must not import either of them.

export const TC_CONSTANTS = [
  { name: "TC_CONTINUE_TRANSACTION", short: "Continue", description: "Continue the current transaction: the row joins the open transaction." },
  { name: "TC_COMMIT_BEFORE", short: "Commit before", description: "Commit the open transaction before the current row is written. The current row starts a new transaction." },
  { name: "TC_COMMIT_AFTER", short: "Commit after", description: "Write the current row, then commit. The current row is part of the committed transaction." },
  { name: "TC_ROLLBACK_BEFORE", short: "Rollback before", description: "Roll back the open transaction before the current row is written. The current row starts a new transaction." },
  { name: "TC_ROLLBACK_AFTER", short: "Rollback after", description: "Write the current row, then roll back. The current row is rolled back with the transaction." },
];
export const TC_NAMES = TC_CONSTANTS.map((c) => c.name);
export const EXAMPLES = [
  { title: "Commit after a completed record", expr: "IIF(STATUS = 'COMPLETED', TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)" },
  { title: "Roll back when validation fails", expr: "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION)" },
  { title: "Commit, roll back or continue", expr: "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_AFTER, IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))" },
];
export const txnDefaults = () => ({ expression: "", description: "" });

export function cleanTxn(c) {
  c.expression = typeof c.expression === "string" ? c.expression : "";
  if (typeof c.description === "string" && !c.description.trim()) delete c.description;
}

const cut = (s, n = 34) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
export const txnSummary = (c) => (c && typeof c.expression === "string" && c.expression.trim() ? cut(c.expression.trim().replace(/\s+/g, " ")) : "add an expression");

/** The identifiers an expression uses that are neither inside quotes, function names, keywords nor parameters. */
export function identifiersOf(text) {
  const bare = String(text || "").replace(/'(?:[^']|'')*'/g, " ");
  const out = [];
  const re = /\$?[A-Za-z_][A-Za-z0-9_]*/g;
  let m;
  while ((m = re.exec(bare))) {
    const after = bare.slice(m.index + m[0].length).trimStart();
    if (m[0].startsWith("$") || after.startsWith("(")) continue;
    if (/^(AND|OR|NOT|IS|NULL|TRUE|FALSE)$/i.test(m[0])) continue;
    out.push(m[0]);
  }
  return [...new Set(out)];
}

/** Quick checks that need no engine. `incoming` is the list of field names arriving (may be empty while nothing is connected). */
export function localProblems(c, incoming = []) {
  const text = c && typeof c.expression === "string" ? c.expression : "";
  if (!text.trim()) return ["Enter a transaction control expression, for example IIF(STATUS = 'COMPLETED', TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)."];
  const out = [], names = new Set(incoming);
  let depth = 0;
  for (const ch of text.replace(/'(?:[^']|'')*'/g, "''")) { if (ch === "(") depth++; if (ch === ")") depth--; if (depth < 0) break; }
  if (depth !== 0) out.push("The brackets do not match.");
  const quotes = (text.match(/'/g) || []).length;
  if (quotes % 2) out.push("A text value is not closed: a quote ' is missing.");
  for (const id of identifiersOf(text)) {
    if (TC_NAMES.includes(id)) { if (names.has(id)) out.push(`The incoming field ${id} has the name of a transaction control constant: rename it first.`); continue; }
    if (/^TC_/i.test(id) && !names.has(id)) { out.push(`${id} is not a supported transaction control constant. Use one of: ${TC_NAMES.join(", ")}.`); continue; }
    if (names.size && !names.has(id)) out.push(`Unknown field ${id}: it is not among the incoming fields.`);
  }
  if (!TC_NAMES.some((n) => text.includes(n)) && !/\bABORT\s*\(/i.test(text)) out.push("The expression must return a transaction control constant (TC_COMMIT_BEFORE, TC_COMMIT_AFTER, TC_ROLLBACK_BEFORE, TC_ROLLBACK_AFTER or TC_CONTINUE_TRANSACTION).");
  return out;
}
