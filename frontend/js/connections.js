// Connection form rules shared by the Connections page: categories, types, name prefixes, defaults, validation and the request body.
// Pure functions (no DOM) so they can be tested on their own. The server validates again: this only saves a round trip.
//
// Extending: a new connection type is one entry in CONNECTION_TYPES (and, if it has its own fields, a branch in the form and in
// connectionProblems / connectionBody). A new CATEGORY adds an entry in CATEGORIES with its name prefix.
// These tables mirror engine/connection_types.py; tests/ui/connections.test.js and tests/test_connection_types.py check the shared rows.

import { delimiterProblem } from "./delimiters.js";

/** What the user picks first. `prefix` is applied to every NEW connection name automatically. */
export const CATEGORIES = [
  { value: "database", label: "Database", prefix: "db_" },
  { value: "file", label: "Files", prefix: "ff_" },
];

/** [value, label, category]: the concrete connection types. */
export const CONNECTION_TYPES = [
  ["postgres", "PostgreSQL", "database"],
  ["mysql", "MySQL", "database"],
  ["file", "Flat file (CSV)", "file"],
];

export const DB_TYPES = CONNECTION_TYPES.filter(([, , c]) => c === "database").map(([v, l]) => [v, l]);
export const SSL_MODES = {
  postgres: ["disable", "allow", "prefer", "require", "verify-ca", "verify-full"],
  mysql: ["disable", "require", "verify-ca", "verify-full"],
};
export const DEFAULT_PORT = { postgres: "5432", mysql: "3306" };
export const DEFAULT_SSL = { postgres: "prefer", mysql: "disable" };
export const HOST_EXAMPLE = { postgres: "postgres", mysql: "mysql" };
export const NAME_EXAMPLE = { postgres: "PostgreSQL_Prod", mysql: "MySQL_Prod", file: "Customer_Data" };
export const MAX_NAME = 64;

export const typeLabel = (type) => (CONNECTION_TYPES.find(([v]) => v === type) || [type, type])[1];
export const categoryOf = (type) => (CONNECTION_TYPES.find(([v]) => v === type) || [])[2] || null;
export const categoryInfo = (category) => CATEGORIES.find((c) => c.value === category) || null;
export const categoryLabel = (category) => (categoryInfo(category) || { label: category }).label;
export const typesOf = (category) => CONNECTION_TYPES.filter(([, , c]) => c === category).map(([v, l]) => [v, l]);
export const isDatabase = (type) => categoryOf(type) === "database";
export const isFileType = (type) => categoryOf(type) === "file";
export const prefixOf = (type) => (categoryInfo(categoryOf(type)) || { prefix: "" }).prefix;

const NAME_BODY = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,60}$/;

/** What the user typed -> the part after the prefix: the prefix is removed however many times (and in whatever case) it was typed. */
export function stripTypedPrefix(type, typed) {
  const p = prefixOf(type).toLowerCase();
  let rest = String(typed ?? "").trim();
  while (p && rest.toLowerCase().startsWith(p)) rest = rest.slice(p.length);
  return rest;
}
/** The stored name for what was typed: the prefix is added exactly once. Empty text gives just ""; use nameProblem() to explain. */
export const fullName = (type, typed) => { const rest = stripTypedPrefix(type, typed); return rest ? prefixOf(type) + rest : ""; };
/** The message for an unusable name body, or null. */
export function nameProblem(type, typed) {
  const p = prefixOf(type), rest = stripTypedPrefix(type, typed);
  if (!rest) return `Enter a name after the ${p} prefix.`;
  if (!NAME_BODY.test(rest)) return `The name may only contain letters, digits, . _ - and must start with a letter or digit (${MAX_NAME - p.length} characters at most after ${p}).`;
  return null;
}
/** The part of an existing name after its prefix (legacy connections carry no prefix: they keep their whole name). */
export const bodyOfName = (type, name) => { const p = prefixOf(type); return p && String(name).startsWith(p) ? String(name).slice(p.length) : String(name); };

export const blankConnection = (type = "postgres") => (isFileType(type)
  ? { type, category: "file", name: "", directory: "", delimiter: "," }
  : { type, category: "database", name: "", host: "", port: DEFAULT_PORT[type], database: "", user: "", sslmode: DEFAULT_SSL[type], secret_ref: "",
    password: "", clear_password: false, has_password: false });

/** The form's values for an existing connection row (as returned by GET /connections). The password is never part of a row. */
export const fromRow = (row) => (isFileType(row.type)
  ? { type: row.type, category: "file", name: row.name, directory: row.config.directory || "", delimiter: row.config.delimiter || "," }
  : { type: row.type, category: "database", name: row.name, host: row.config.host, port: String(row.config.port ?? DEFAULT_PORT[row.type]),
    database: row.config.database, user: row.config.user, sslmode: row.config.sslmode || DEFAULT_SSL[row.type], secret_ref: row.secret_ref || "",
    password: "", clear_password: false, has_password: !!row.has_password });

/** Switching category or type keeps what was typed where it still applies, and moves the port and SSL mode to the new type's defaults when they were still the old defaults. */
export function switchType(f, type) {
  if (isFileType(type) || isFileType(f.type)) {
    const next = blankConnection(type);
    return { ...next, name: f.name };                 // the typed name part survives a switch; its prefix follows the type
  }
  const next = { ...f, type, category: "database" };
  if (!f.port || f.port === DEFAULT_PORT[f.type]) next.port = DEFAULT_PORT[type];
  if (!SSL_MODES[type].includes(f.sslmode) || f.sslmode === DEFAULT_SSL[f.type]) next.sslmode = DEFAULT_SSL[type];
  return next;
}

/** Every problem with the form, as messages (empty = ready to send). */
export function connectionProblems(f, { creating = true } = {}) {
  const out = [], t = f.type, v = (x) => String(x ?? "").trim();
  if (creating) { const p = nameProblem(t, f.name); if (p) out.push(p); }
  if (isFileType(t)) {
    const d = v(f.directory).replaceAll("\\", "/");
    if (d.startsWith("/") || /^[A-Za-z]:/.test(d)) out.push("The folder must be relative to the server's data folder (no leading / or drive letter).");
    if (d.split("/").includes("..")) out.push("The folder may not contain '..'.");
    if (d.length > 200) out.push("The folder path is too long (200 characters at most).");
    if (f.delimiter !== undefined) { const bad = delimiterProblem(f.delimiter); if (bad) out.push(bad); }
    return out;
  }
  if (!v(f.host)) out.push("Host is required.");
  else if (!/^[A-Za-z0-9._-]{1,253}$/.test(v(f.host))) out.push("Host may only contain letters, digits, . _ - (no spaces, ports or paths).");
  if (v(f.port) !== "") {
    const n = Number(v(f.port));
    if (!Number.isInteger(n) || n < 1 || n > 65535) out.push("Port must be a whole number between 1 and 65535.");
  }
  if (!v(f.database)) out.push("Database name is required.");
  else if (v(f.database).length > (t === "postgres" ? 63 : 64)) out.push(`Database name is too long (${t === "postgres" ? 63 : 64} characters at most).`);
  if (!v(f.user)) out.push("User is required.");
  if (v(f.secret_ref) !== "" && !/^env:DFX_SECRET_[A-Z0-9_]{1,64}$/.test(v(f.secret_ref))) out.push("Password reference must look like env:DFX_SECRET_NAME. Type a real password in the Password field instead.");
  if (f.password && v(f.secret_ref) !== "") out.push("Give either a password or a password reference, not both.");
  if (f.password && f.clear_password) out.push("Either enter a new password or remove the stored one, not both.");
  if (!(SSL_MODES[t] || []).includes(f.sslmode)) out.push(`SSL mode must be one of: ${(SSL_MODES[t] || []).join(", ")}.`);
  return out;
}

/**
 * The request body for create, edit and test. The password is included ONLY when the user typed one (a blank field means "keep the stored one"),
 * and `clear_password` only when they asked to remove it. Nothing here ever holds a stored password: the server never sends one.
 */
export function connectionBody(f, { workspaceId = null, creating = true } = {}) {
  let body;
  if (isFileType(f.type)) {
    body = { type: f.type, directory: String(f.directory ?? "").trim().replaceAll("\\", "/").replace(/^\/+|\/+$/g, ""), delimiter: f.delimiter || "," };
  } else {
    body = { type: f.type, host: String(f.host).trim(), database: String(f.database).trim(), user: String(f.user).trim(), sslmode: f.sslmode, secret_ref: String(f.secret_ref || "").trim() || null };
    if (String(f.port ?? "").trim() !== "") body.port = Number(f.port);
    if (f.password) body.password = f.password;
    if (f.clear_password && !f.password) body.clear_password = true;
  }
  if (creating) { body.workspace_id = workspaceId; body.name = fullName(f.type, f.name); }
  return body;
}

/** One line for the result of a Test: what worked or what failed (the server's message is already free of secrets). */
export function testMessage(r, label = "") {
  const who = label ? `${label}: ` : "";
  if (!r.ok) return `✗ ${who}${r.error}`;
  if (r.directory !== undefined) return `✓ ${who}folder ${r.directory} found (${r.files} file${r.files === 1 ? "" : "s"})`;
  return `✓ ${who}connected to ${r.database} as ${r.current_user} (server ${r.server_version})`;
}

/** What the connections table shows in the "Server / folder" column and the password column. Never a password. */
export const whereOf = (c) => (isFileType(c.type) ? (c.config.directory ? `data/${c.config.directory}` : "data folder") : `${c.config.host}:${c.config.port}`);
export const passwordLabel = (c) => (isFileType(c.type) ? "—" : c.has_password ? "•••••••• (stored)" : c.secret_ref || "—");
