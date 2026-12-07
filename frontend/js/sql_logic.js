// M31: the SQL Transformation's pure rules. No DOM, no network: everything here can be tested with `node --test`.
//   * tokenizer + syntax highlighting (HTML text, escaped)        * a basic formatter (keywords upper case, one clause per line)
//   * "basic syntax error indication": the same cheap checks the engine does first (engine/sql_exec.py, engine/sql_check.py)
//   * :name parameter detection                                    * auto-indent for the editor
//   * the settings of the node: defaults, choices, cleaning what is saved, the saved output columns
// The engine stays the judge: it checks the SQL again, against the real database or the managed engine. These checks only give an early, local hint.

export const EXECUTION_MODES = [
  ["database", "Database-side (the database runs the SQL)"],
  ["managed", "DataFlowX-managed (built-in SQLite engine)"],
];
export const INPUT_MODES = [
  ["auto", "Automatic: only when the SQL names the input table"],
  ["staged", "Always make the incoming rows available"],
  ["none", "Never (the SQL does not see the incoming rows)"],
];
export const PARAM_TYPES = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
export const COLUMN_TYPES = PARAM_TYPES;
export const DEFAULT_INPUT_TABLE = "INPUT";
export const DEFAULT_TIMEOUT = 60;
export const DEFAULT_PREVIEW_LIMIT = 100;
export const MANAGED_LABEL = "SQLite SQL (DataFlowX-managed engine)";
export const DIALECT_LABELS = { postgres: "PostgreSQL", mysql: "MySQL", sqlite: MANAGED_LABEL };
/** Database connection types the engine can run SQL on (engine/sql_exec.py DATABASE_SESSIONS). */
export const SQL_CONNECTION_TYPES = ["postgres", "mysql"];

const KEYWORDS = new Set(`ALL AND ANY AS ASC BETWEEN BY CASE CAST COLLATE CROSS CURRENT DESC DISTINCT ELSE END ESCAPE EXCEPT EXISTS FALSE FETCH FILTER FIRST FOLLOWING FOR FROM FULL GROUP HAVING ILIKE IN INNER INTERSECT IS JOIN LAST LATERAL LEFT LIKE LIMIT MINUS NATURAL NOT NULL NULLS OFFSET ON OR ORDER OUTER OVER PARTITION PRECEDING RANGE RECURSIVE RIGHT ROW ROWS SELECT SOME TABLE THEN TRUE UNBOUNDED UNION USING VALUES WHEN WHERE WINDOW WITH`.split(/\s+/));
const FUNCTIONS = new Set(`ABS AVG CEIL CEILING COALESCE CONCAT COUNT DATE_TRUNC DENSE_RANK EXTRACT FIRST_VALUE FLOOR GREATEST IFNULL LAG LAST_VALUE LEAD LEAST LENGTH LOWER LTRIM MAX MIN NTILE NULLIF NVL RANK REPLACE ROUND ROW_NUMBER RTRIM SUBSTR SUBSTRING SUM TRIM UPPER`.split(/\s+/));
/** Words that write data or change the schema: refused by the engine anywhere in the code part of the text (unless used as a function call). */
export const FORBIDDEN_WORDS = new Set("INSERT UPDATE DELETE MERGE REPLACE UPSERT TRUNCATE DROP ALTER CREATE GRANT REVOKE CALL EXEC EXECUTE COPY VACUUM ATTACH DETACH PRAGMA INTO".split(" "));
const ALLOWED_START = new Set(["SELECT", "WITH", "VALUES", "TABLE"]);

// ------------------------------------------------------------------------------------------------ tokens
const isIdStart = (c) => /[A-Za-z_]/.test(c);
const isIdChar = (c) => /[A-Za-z0-9_$]/.test(c);

/** [{type, text, start, end, problem?}]. types: space comment string quoted number param keyword function ident operator punct. Every character of the text is in exactly one token. */
export function tokenize(sql, dialect = "postgres") {
  const s = String(sql ?? ""), n = s.length, out = [];
  const mysql = dialect === "mysql";
  let i = 0;
  const push = (type, end, extra = {}) => { out.push({ type, text: s.slice(i, end), start: i, end, ...extra }); i = end; };
  while (i < n) {
    const c = s[i];
    if (/\s/.test(c)) { let j = i; while (j < n && /\s/.test(s[j])) j++; push("space", j); continue; }
    if ((c === "-" && s[i + 1] === "-") || (mysql && c === "#")) { let j = s.indexOf("\n", i); if (j < 0) j = n; push("comment", j); continue; }
    if (c === "/" && s[i + 1] === "*") {
      let depth = 1, j = i + 2;
      while (j < n && depth) { if (s.startsWith("/*", j) && !mysql) { depth++; j += 2; } else if (s.startsWith("*/", j)) { depth--; j += 2; } else j++; }
      push("comment", j, depth ? { problem: "a /* comment is never closed" } : {}); continue;
    }
    if (c === "'" || c === '"' || (mysql && c === "`")) {
      let j = i + 1, closed = false;
      while (j < n) {
        if (mysql && s[j] === "\\" && c !== "`") { j += 2; continue; }
        if (s[j] === c) { if (s[j + 1] === c) { j += 2; continue; } closed = true; j++; break; }
        j++;
      }
      push(c === "'" ? "string" : "quoted", Math.min(j, n), closed ? {} : { problem: `a quote (${c}) is never closed` }); continue;
    }
    if (c === "$" && !mysql) {
      const m = /^\$([A-Za-z_][A-Za-z0-9_]*)?\$/.exec(s.slice(i));
      if (m) { const end = s.indexOf(m[0], i + m[0].length); push("string", end < 0 ? n : end + m[0].length, end < 0 ? { problem: `a dollar-quoted string (${m[0]}) is never closed` } : {}); continue; }
    }
    if (c === ":" && s[i + 1] === ":") { push("operator", i + 2); continue; }
    if (c === ":" && i + 1 < n && isIdStart(s[i + 1])) { let j = i + 1; while (j < n && /[A-Za-z0-9_]/.test(s[j])) j++; push("param", j, { name: s.slice(i + 1, j) }); continue; }
    if (/[0-9]/.test(c) || (c === "." && /[0-9]/.test(s[i + 1] || ""))) { const m = /^(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?/.exec(s.slice(i)); push("number", i + m[0].length); continue; }
    if (isIdStart(c)) {
      let j = i; while (j < n && isIdChar(s[j])) j++;
      const word = s.slice(i, j).toUpperCase();
      let k = j; while (k < n && /\s/.test(s[k])) k++;
      const call = s[k] === "(";
      push(KEYWORDS.has(word) && !(call && FUNCTIONS.has(word)) ? "keyword" : call || FUNCTIONS.has(word) && call ? "function" : "ident", j, { word });
      continue;
    }
    if ("(),;.".includes(c)) { push("punct", i + 1); continue; }
    const op = ["<=>", "->>", "<=", ">=", "<>", "!=", "||", "->", "=>", ":=", "<<", ">>"].find((o) => s.startsWith(o, i));
    push("operator", i + (op ? op.length : 1));
  }
  return out;
}

const esc = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const CLASS = { comment: "sqk-com", string: "sqk-str", quoted: "sqk-id", number: "sqk-num", param: "sqk-par", keyword: "sqk-kw", function: "sqk-fn" };

/** [{cls, text}] for the editor's highlight layer: cls is "" for plain text. The editor builds text nodes from these (never HTML), so nothing in the SQL can run as markup. */
export function highlightSegments(sql, dialect = "postgres") {
  const segs = tokenize(sql, dialect).map((t) => ({ cls: CLASS[t.type] ? `${CLASS[t.type]}${t.problem ? " sqk-bad" : ""}` : "", text: t.text }));
  if (/\n$/.test(String(sql ?? ""))) segs.push({ cls: "", text: " " });          // a trailing newline needs a character so the layer is as tall as the text
  return segs;
}

/** The same as HTML text (escaped), for tests and anywhere markup is wanted: one <span class="sqk-…"> per coloured token. */
export function highlightHtml(sql, dialect = "postgres") {
  return highlightSegments(sql, dialect).map((g) => (g.cls ? `<span class="${g.cls}">${esc(g.text)}</span>` : esc(g.text))).join("");
}

// ------------------------------------------------------------------------------------------------ local checks
const lineCol = (text, index) => { const before = text.slice(0, index); const line = before.split("\n").length; return { line, col: index - before.lastIndexOf("\n") }; };

/** The code tokens only (no space / comment), each with its word. */
const code = (toks) => toks.filter((t) => t.type !== "space" && t.type !== "comment");

/**
 * Problems a reader of the text can see without a database: [{line, col, message}] (line / col are 1-based; the first problem of a kind only).
 * The same rules the engine applies first (engine/sql_exec.check_statement): one statement, SELECT / WITH / VALUES / TABLE, no word that writes, no locking clause, closed quotes, comments and brackets.
 * An empty text gives no problem here (the panel says "write a SELECT" itself).
 */
export function localProblems(sql, dialect = "postgres") {
  const text = String(sql ?? "");
  if (!text.trim()) return [];
  const toks = tokenize(text, dialect), problems = [];
  const at = (t, message) => problems.push({ ...lineCol(text, t.start), message });
  for (const t of toks) if (t.problem) at(t, t.problem[0].toUpperCase() + t.problem.slice(1));
  const c = code(toks);
  if (!c.length) return [{ line: 1, col: 1, message: "The SQL has only comments: write a SELECT statement" }];
  const first = c[0];
  if (!(first.type === "keyword" || first.type === "ident" || first.type === "function") || !ALLOWED_START.has(first.word)) {
    at(first, `Only a SELECT statement is allowed (it may start with WITH): this starts with ${first.word ? first.word : first.text}`);
  }
  let depth = 0;
  c.forEach((t, i) => {
    if (t.text === "(") depth++;
    else if (t.text === ")") { depth--; if (depth < 0) { at(t, "There is a closing bracket ')' without an opening one"); depth = 0; } }
    else if (t.text === ";") {
      const rest = c.slice(i + 1).filter((x) => x.text !== ";");
      if (rest.length) at(rest[0], "Only one statement is allowed: remove everything after the first semicolon");
    } else if (t.word) {
      const next = c[i + 1] && c[i + 1].word;
      if ((t.word === "FOR" && ["UPDATE", "SHARE", "NO", "KEY"].includes(next)) || (t.word === "LOCK" && next === "IN")) at(t, "A locking clause (FOR UPDATE / FOR SHARE) is not allowed: the SQL runs read-only");
      else if (FORBIDDEN_WORDS.has(t.word) && t.type !== "function" && !(i && c[i - 1].word === "FOR")) at(t, `The word ${t.word} is not allowed: a SQL Transformation only reads data`);
    }
  });
  if (depth > 0) at(c[c.length - 1], "A bracket '(' is never closed");
  const seen = new Set();
  return problems.filter((p) => { const k = p.message; if (seen.has(k)) return false; seen.add(k); return true; });
}

/** The statement without trailing semicolons, as the engine receives it (comments kept). */
export const trimStatement = (sql) => String(sql ?? "").trim().replace(/[;\s]+$/, "");

// ------------------------------------------------------------------------------------------------ parameters
/** Names of the `:name` placeholders of the SQL, once each, in order of appearance (not inside quotes or comments; `::` casts are not placeholders). */
export function placeholders(sql, dialect = "postgres") {
  return [...new Set(tokenize(sql, dialect).filter((t) => t.type === "param").map((t) => t.name))];
}

/** Rows for the parameter table: the declared ones, then one new row (type string, no value) for every placeholder not declared yet. */
export function syncParameters(declared, sql, dialect) {
  const rows = (Array.isArray(declared) ? declared : []).map((p) => ({ ...p }));
  for (const name of placeholders(sql, dialect)) if (!rows.some((p) => p.name === name)) rows.push({ name, type: "string", value: "" });
  return rows;
}

/** Problems with the parameter table, as the engine will word them: [text]. `mappingParams` are the names of the mapping's parameters (plus RUN_START / RUN_DATE). */
export function parameterProblems(params, sql, dialect, mappingParams = []) {
  const out = [], rows = Array.isArray(params) ? params : [], seen = new Set();
  const declared = new Set(rows.map((p) => p && p.name));
  for (const p of rows) {
    if (!p) continue;
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(p.name || "")) { out.push(`Parameter name “${p.name || ""}” must be letters, digits and underscore.`); continue; }
    if (seen.has(p.name)) out.push(`Parameter ${p.name} is declared twice.`);
    seen.add(p.name);
    if (p.mapping_parameter) { if (!mappingParams.includes(p.mapping_parameter)) out.push(`Parameter ${p.name}: the mapping parameter “${p.mapping_parameter}” does not exist.`); }
    else if ((p.value === undefined || p.value === null || p.value === "") && (p.type || "string") !== "string") out.push(`Parameter ${p.name} has no value.`);
    else if (p.value === undefined || p.value === null) out.push(`Parameter ${p.name} has no value.`);
    else { const bad = valueProblem(p.value, p.type || "string"); if (bad) out.push(`Parameter ${p.name}: ${bad}`); }
  }
  for (const n of placeholders(sql, dialect)) if (!declared.has(n)) out.push(`The SQL uses :${n} but no parameter ${n} is declared.`);
  return out;
}

/** "" when `text` can be a value of the type, else why not (the same rules as the engine's cast). */
export function valueProblem(text, type) {
  const t = String(text).trim();
  switch (type) {
    case "integer": return /^[+-]?\d+$/.test(t) ? "" : `cannot convert “${text}” to integer`;
    case "decimal": case "float": return /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(t) ? "" : `cannot convert “${text}” to ${type}`;
    case "boolean": return /^(true|false|1|0|yes|no|y|n)$/i.test(t) ? "" : `cannot convert “${text}” to boolean`;
    case "date": return /^\d{4}-\d{2}-\d{2}$/.test(t) && !Number.isNaN(Date.parse(t)) ? "" : `cannot convert “${text}” to date (use YYYY-MM-DD)`;
    case "timestamp": return /^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$/.test(t) && !Number.isNaN(Date.parse(t.replace(" ", "T"))) ? "" : `cannot convert “${text}” to timestamp`;
    default: return "";
  }
}

// ------------------------------------------------------------------------------------------------ editor helpers
/** What Enter inserts: a newline plus the indentation of the current line, two spaces deeper after an opening bracket. */
export function indentAfterEnter(text, pos) {
  const lineStart = text.lastIndexOf("\n", pos - 1) + 1;
  const line = text.slice(lineStart, pos);
  const base = /^[ \t]*/.exec(line)[0];
  return "\n" + base + (/\(\s*$/.test(line) ? "  " : "");
}

export const lineCount = (text) => String(text ?? "").split("\n").length;

/** Find and replace over the text. Returns {text, count}. Plain text search (no regular expressions), optionally ignoring case. */
export function replaceAll(text, find, replacement, { matchCase = false } = {}) {
  if (!find) return { text, count: 0 };
  const hay = matchCase ? text : text.toLowerCase(), needle = matchCase ? find : find.toLowerCase();
  let out = "", i = 0, count = 0;
  for (;;) {
    const j = hay.indexOf(needle, i);
    if (j < 0) break;
    out += text.slice(i, j) + replacement; i = j + find.length; count++;
  }
  return { text: out + text.slice(i), count };
}

/** Index of the next match at or after `from` (wraps once); -1 when there is none. */
export function findNext(text, find, from, { matchCase = false } = {}) {
  if (!find) return -1;
  const hay = matchCase ? text : text.toLowerCase(), needle = matchCase ? find : find.toLowerCase();
  const i = hay.indexOf(needle, from);
  return i >= 0 ? i : hay.indexOf(needle, 0);
}

// ------------------------------------------------------------------------------------------------ the formatter
const CLAUSES = new Set(["SELECT", "FROM", "WHERE", "HAVING", "LIMIT", "OFFSET", "UNION", "INTERSECT", "EXCEPT", "MINUS", "WINDOW", "VALUES"]);
const JOIN_START = new Set(["JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "NATURAL"]);

/**
 * A basic formatter: keywords in upper case, one clause per line, the select list one item per line, AND / OR and JOIN on their own lines,
 * sub-queries and common table expressions indented by bracket depth. Strings, quoted names, comments and parameters are never changed,
 * so the statement means exactly the same afterwards (only white space and the case of keywords change). Formatting twice changes nothing more.
 */
export function formatSql(sql, dialect = "postgres") {
  const list = tokenize(sql, dialect).filter((t) => t.type !== "space");
  const st = [{ last: "", multi: false }];                       // one entry per open bracket: the clause being written, and whether it became multi-line
  const cur = () => st[st.length - 1];
  const depth = () => st.length - 1;
  let out = "", atStart = true;
  const nl = (extra = 0) => { out = out.replace(/[ \t]+$/, "") + "\n" + "  ".repeat(depth() + extra); atStart = true; if (depth() > 0) cur().multi = true; };
  const put = (text, space = true) => { out += (atStart || !space || /[\s(]$/.test(out) ? "" : " ") + text; atStart = false; };
  const cte = list.length && list[0].word === "WITH" && list[0].type === "keyword";
  let inCte = cte;
  for (let i = 0; i < list.length; i++) {
    const t = list[i], prev = list[i - 1], next = list[i + 1];
    const w = t.type === "keyword" || t.type === "ident" || t.type === "function" ? t.word : "";
    if (t.type === "comment") { put(t.text); if (t.text.startsWith("--") || t.text.startsWith("#")) nl(); continue; }
    if (t.type === "keyword" && CLAUSES.has(w)) {
      if (out.trim() && !(out.trim().endsWith("(") && false)) nl();
      put(w); cur().last = w;
      if (w === "SELECT") {
        if (depth() === 0) inCte = false;
        if (next && next.word === "DISTINCT") { put("DISTINCT"); i++; }
        nl(1);
      }
      continue;
    }
    if ((w === "GROUP" || w === "ORDER") && t.type === "keyword") { if (out.trim()) nl(); put(w); cur().last = w; continue; }
    if (w === "WITH" && t.type === "keyword" && i === 0) { put("WITH"); continue; }
    if (t.type === "keyword" && JOIN_START.has(w) && !(prev && JOIN_START.has(prev.word) && w !== "JOIN")) { if (out.trim()) nl(); put(w); cur().last = "FROM"; continue; }
    if (t.type === "keyword" && (w === "AND" || w === "OR") && ["WHERE", "ON", "HAVING"].includes(cur().last)) { nl(1); put(w); continue; }
    if (t.type === "keyword" && (w === "ON" || w === "WHERE" || w === "HAVING")) cur().last = w;
    if (t.text === "(") { put("(", !(prev && (prev.type === "function" || prev.type === "ident" || prev.text === "("))); st.push({ last: "", multi: false }); continue; }
    if (t.text === ")") {
      const closed = st.length > 1 ? st.pop() : { multi: false };
      if (closed.multi) nl(); else out = out.replace(/[ \t]+$/, "");
      put(")", false); continue;
    }
    if (t.text === ",") {
      put(",", false);
      if ((cur().last === "SELECT") || (depth() === 0 && inCte)) nl(cur().last === "SELECT" ? 1 : 0);
      continue;
    }
    if (t.text === ";") { put(";", false); continue; }
    if (t.text === ".") { put(".", false); continue; }
    if (prev && prev.text === ".") { put(t.text, false); continue; }
    if (t.type === "operator") { put(t.text, !(t.text === "::" || (prev && prev.text === "::"))); continue; }
    if (t.type === "param" || t.type === "string" || t.type === "quoted" || t.type === "number") { put(t.text, !(prev && prev.text === "::")); continue; }
    put(t.type === "keyword" ? w : t.text, !(prev && prev.text === "::"));
  }
  return out.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}

// ------------------------------------------------------------------------------------------------ the node's settings
export const defaultConfig = () => ({ execution_mode: "database", connection: "", sql: "", parameters: [] });

/** The dialect of a node: "sqlite" for the managed engine, else the type of the chosen connection (null until a SQL-capable connection is chosen). */
export function dialectOf(config, connTypes) {
  const c = config || {};
  if ((c.execution_mode || "database") === "managed") return "sqlite";
  const t = (connTypes || {})[c.connection];
  return SQL_CONNECTION_TYPES.includes(t) ? t : null;
}
/** The scanner rule set for the editor: MySQL has its own comments and quotes, everything else follows PostgreSQL's. */
export const scanDialect = (dialect) => (dialect === "mysql" ? "mysql" : "postgres");

const whole = (v) => (typeof v === "string" && /^\s*\d+\s*$/.test(v) ? Number(v) : v);

/** What the engine receives: empty optional settings are removed and defaults are not stored (the same shape a hand-written mapping has). */
export function cleanSqlConfig(config) {
  const c = JSON.parse(JSON.stringify(config || {}));
  c.execution_mode = c.execution_mode === "managed" ? "managed" : "database";
  if (c.execution_mode === "managed" || !c.connection) delete c.connection;
  if (typeof c.sql !== "string") c.sql = "";
  if (!c.description || !String(c.description).trim()) delete c.description;
  if (!c.input_mode || c.input_mode === "auto") delete c.input_mode;
  if (!c.input_table || c.input_table === DEFAULT_INPUT_TABLE) delete c.input_table;
  for (const [key, def] of [["timeout_seconds", DEFAULT_TIMEOUT], ["preview_limit", DEFAULT_PREVIEW_LIMIT]]) {
    const v = whole(c[key]);
    if (v === "" || v === undefined || v === null || v === def) delete c[key]; else c[key] = v;
  }
  c.parameters = (Array.isArray(c.parameters) ? c.parameters : []).filter((p) => p && String(p.name || "").trim()).map((p) => {
    const q = { name: String(p.name).trim(), type: p.type || "string" };
    if (p.mapping_parameter) q.mapping_parameter = p.mapping_parameter;
    else if (p.value !== undefined && p.value !== null) q.value = String(p.value);
    return q;
  });
  if (!c.parameters.length) delete c.parameters;
  if (Array.isArray(c.output_columns)) {
    c.output_columns = c.output_columns.filter((o) => o && o.name).map((o) => {
      const q = { name: o.name };
      if (o.type) q.type = o.type;
      for (const k of ["precision", "scale"]) { const v = whole(o[k]); if (v !== "" && v !== undefined && v !== null) q[k] = v; }
      if (typeof o.nullable === "boolean") q.nullable = o.nullable;
      return q;
    });
    if (!c.output_columns.length) delete c.output_columns;
  } else delete c.output_columns;
  return c;
}

/** Rows for the Output Columns table: what the engine reports (discovered names and types) with the saved copy's types applied. [{name, type, precision, scale, nullable, source}] */
export function outputRows(meta, config) {
  const cols = (meta && (meta.output_columns || meta.discovered_columns)) || [];
  const saved = new Map(((config && config.output_columns) || []).map((o) => [o.name, o]));
  return cols.map((c) => { const s = saved.get(c.name); return { name: c.name, type: (s && s.type) || c.type || null, precision: s && s.precision != null ? s.precision : c.precision ?? null, scale: s && s.scale != null ? s.scale : c.scale ?? null, nullable: s && typeof s.nullable === "boolean" ? s.nullable : c.nullable ?? null, source: s && s.type ? "saved" : c.type ? "database" : "unknown" }; });
}

/** The saved output columns after the SQL changed: new names, the types the same-named columns had. Returns null when there is nothing to save. */
export function mergeSavedColumns(saved, discovered) {
  if (!Array.isArray(discovered) || !discovered.length) return null;
  const old = new Map((saved || []).map((o) => [o.name, o]));
  return discovered.map((c) => { const o = old.get(c.name) || {}; return { name: c.name, ...(o.type ? { type: o.type } : {}), ...(o.precision != null ? { precision: o.precision } : {}), ...(o.scale != null ? { scale: o.scale } : {}), ...(typeof o.nullable === "boolean" ? { nullable: o.nullable } : {}) }; });
}

/** Saved output columns that carry the datatypes a Test SQL detected (columns: [{name, type}]); a type the user already saved is kept. */
export function pinDetectedTypes(saved, columns) {
  const old = new Map((saved || []).map((o) => [o.name, o]));
  return (columns || []).map((c) => { const o = old.get(c.name) || {}; const type = o.type || c.type; return { name: c.name, ...(type ? { type } : {}), ...(o.precision != null ? { precision: o.precision } : {}), ...(o.scale != null ? { scale: o.scale } : {}), ...(typeof o.nullable === "boolean" ? { nullable: o.nullable } : {}) }; });
}

/** What the panel says about how the incoming rows reach the SQL. */
export function inputNote(meta, config) {
  const c = config || {}, table = c.input_table || DEFAULT_INPUT_TABLE;
  const handling = meta && meta.input_handling;
  if (handling === "staged") return (c.execution_mode === "managed" ? `The incoming rows are the table ${table} inside the managed engine.` : `The incoming rows are staged in a temporary table named ${table} on the database connection (it is dropped when the run ends).`);
  if (handling === "not_used") return `The incoming rows are NOT available to the SQL: write ${table} in the SQL to read them, or ignore them on purpose. They are not sent to the ${c.execution_mode === "managed" ? "engine" : "database"}.`;
  return `The incoming rows are available to the SQL as the table ${table} when the SQL names it.`;
}

/** The text of the preview status line for a Test SQL answer. */
export function testSummary(result) {
  if (!result) return { state: "idle", text: "Not tested yet." };
  if (result.validation_errors && result.validation_errors.length) return { state: "invalid", text: `Not run: ${result.validation_errors.length} problem(s) found by validation.` };
  if (result.error) return { state: "failed", text: `Failed: ${result.error.message}` };
  const d = result.details || {}, out = (result.outputs || [])[0] || {};
  const n = d.rows_returned ?? out.row_count ?? 0;
  return { state: "ok", text: `${n} row(s)${d.truncated ? " (cut at the preview limit)" : ""} in ${d.duration_ms ?? 0} ms, ${(out.columns || []).length} column(s).` };
}

/** Which kind of problem a message is: "validation" (found by reading the text and the settings), "check" (the database or engine refused it when checked) or "execution" (it failed while running). */
export function messageKind(message) {
  const m = String(message || "");
  if (/SQL validation:/.test(m)) return "validation";
  if (/error during SQL check/.test(m)) return "check";
  if (/SQL execution failed/.test(m)) return "execution";
  return "other";
}
