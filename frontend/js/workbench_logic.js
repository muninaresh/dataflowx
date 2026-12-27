// M46: pure logic shared by the SQL Editor and the File Explorer (no DOM, so it is unit-tested in node).
const EXT = { py: "python", sql: "sql", json: "json", yaml: "yaml", yml: "yaml", xml: "xml", md: "markdown", js: "javascript", html: "html", css: "css", sh: "shell", toml: "toml", ini: "properties", cfg: "properties", conf: "properties" };
export const languageFor = (name) => {
  const n = String(name || "").toLowerCase();
  if (n === ".env.example") return "properties";
  return EXT[n.slice(n.lastIndexOf(".") + 1)] || "text";
};

export const isDirty = (tab) => tab.text !== tab.saved;

export const nextName = (tabs, base = "Query") => {
  let n = 1;
  while (tabs.some((t) => t.name === `${base} ${n}`)) n += 1;
  return `${base} ${n}`;
};

// Positions sent to the server count characters, not UTF-16 units.
export const codePointOffset = (text, pos) => Array.from(text.slice(0, pos)).length;

export const lineEnding = (text) => (/\r\n/.test(text) ? "\r\n" : "\n");
export const toEditor = (text) => text.replace(/\r\n/g, "\n");
export const fromEditor = (text, eol) => (eol === "\r\n" ? text.replace(/\n/g, "\r\n") : text);

export function parseCsv(text, delimiter = ",", limit = 500) {
  const rows = [];
  let row = [], cell = "", quoted = false, i = text.charCodeAt(0) === 0xfeff ? 1 : 0;
  for (; i < text.length && rows.length < limit; i += 1) {
    const c = text[i];
    if (quoted) {
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') { cell += '"'; i += 1; }
      else quoted = false;
    } else if (c === '"' && cell === "") quoted = true;
    else if (c === delimiter) { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i += 1;
      row.push(cell); cell = ""; rows.push(row); row = [];
    } else cell += c;
  }
  if (rows.length < limit && (cell !== "" || row.length)) { row.push(cell); rows.push(row); }
  return rows;
}

// Re-indents valid JSON without re-writing any value (JSON.stringify would change large numbers).
export function formatJson(text) {
  JSON.parse(text);
  let out = "", depth = 0, inString = false;
  const nl = () => `\n${"  ".repeat(depth)}`;
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (inString) {
      out += c;
      if (c === "\\") { out += text[i + 1]; i += 1; } else if (c === '"') inString = false;
    } else if (c === '"') { inString = true; out += c; }
    else if (c === "{" || c === "[") {
      let j = i + 1;
      while (/\s/.test(text[j])) j += 1;
      if (text[j] === "}" || text[j] === "]") { out += c + text[j]; i = j; } else { depth += 1; out += c + nl(); }
    } else if (c === "}" || c === "]") { depth -= 1; out += nl() + c; }
    else if (c === ",") out += c + nl();
    else if (c === ":") out += ": ";
    else if (!/\s/.test(c)) out += c;
  }
  return `${out}\n`;
}

export const joinPath = (folder, name) => (folder ? `${folder}/${name}` : name);
export const parentOf = (path) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");
export const nameProblem = (name) => (!name || !name.trim() ? "Enter a name." : /[/\\\0]/.test(name) || name === "." || name === ".." ? "A name cannot contain / or \\ and cannot be '.' or '..'." : null);

export function sortEntries(entries, key = "name", desc = false) {
  const value = { name: (e) => e.name.toLowerCase(), modified: (e) => e.modified, size: (e) => e.size || 0, extension: (e) => e.extension }[key];
  return [...entries].sort((a, b) => {
    if (a.type !== b.type) return a.type === "folder" ? -1 : 1;        // folders stay first
    const x = value(a), y = value(b);
    const r = x < y ? -1 : x > y ? 1 : a.name.localeCompare(b.name);
    return desc ? -r : r;
  });
}

export const fmtSize = (n) => (n === null || n === undefined ? "" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

export function cellsToText(rows, fromRow, toRow, fromCol, toCol) {
  const out = [];
  for (let r = Math.min(fromRow, toRow); r <= Math.max(fromRow, toRow); r += 1) {
    out.push(rows[r].slice(Math.min(fromCol, toCol), Math.max(fromCol, toCol) + 1).map((v) => (v === null ? "" : String(v).replace(/[\t\r\n]+/g, " "))).join("\t"));
  }
  return out.join("\n");
}
