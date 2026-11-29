// Connection form rules shared by the Connections page: types, defaults, validation and the request body.
// Pure functions (no DOM) so they can be tested on their own. The server validates again: this only saves a round trip.
export const DB_TYPES = [["postgres", "PostgreSQL"], ["mysql", "MySQL"]];
export const SSL_MODES = {
  postgres: ["disable", "allow", "prefer", "require", "verify-ca", "verify-full"],
  mysql: ["disable", "require", "verify-ca", "verify-full"],
};
export const DEFAULT_PORT = { postgres: "5432", mysql: "3306" };
export const DEFAULT_SSL = { postgres: "prefer", mysql: "disable" };
export const HOST_EXAMPLE = { postgres: "postgres", mysql: "mysql" };
export const NAME_EXAMPLE = { postgres: "demo_pg", mysql: "demo_mysql" };
export const typeLabel = (type) => (DB_TYPES.find(([v]) => v === type) || [type, type])[1];

export const blankConnection = (type = "postgres") => ({ type, name: "", host: "", port: DEFAULT_PORT[type], database: "", user: "", sslmode: DEFAULT_SSL[type], secret_ref: "" });

/** The form's values for an existing connection row (as returned by GET /connections). */
export const fromRow = (row) => ({ type: row.type, name: row.name, host: row.config.host, port: String(row.config.port ?? DEFAULT_PORT[row.type]),
  database: row.config.database, user: row.config.user, sslmode: row.config.sslmode || DEFAULT_SSL[row.type], secret_ref: row.secret_ref || "" });

/** Switching type keeps what was typed but moves the port and SSL mode to the new type's defaults when they were still the old defaults. */
export function switchType(f, type) {
  const next = { ...f, type };
  if (!f.port || f.port === DEFAULT_PORT[f.type]) next.port = DEFAULT_PORT[type];
  if (!SSL_MODES[type].includes(f.sslmode) || f.sslmode === DEFAULT_SSL[f.type]) next.sslmode = DEFAULT_SSL[type];
  return next;
}

/** Every problem with the form, as messages (empty = ready to send). */
export function connectionProblems(f, { creating = true } = {}) {
  const out = [], t = f.type, v = (x) => String(x ?? "").trim();
  if (creating && !/^[A-Za-z0-9_.-]{1,64}$/.test(v(f.name))) out.push("Name is required: letters, digits, . _ - (64 characters at most).");
  if (!v(f.host)) out.push("Host is required.");
  else if (!/^[A-Za-z0-9._-]{1,253}$/.test(v(f.host))) out.push("Host may only contain letters, digits, . _ - (no spaces, ports or paths).");
  if (v(f.port) !== "") {
    const n = Number(v(f.port));
    if (!Number.isInteger(n) || n < 1 || n > 65535) out.push("Port must be a whole number between 1 and 65535.");
  }
  if (!v(f.database)) out.push("Database name is required.");
  else if (v(f.database).length > (t === "postgres" ? 63 : 64)) out.push(`Database name is too long (${t === "postgres" ? 63 : 64} characters at most).`);
  if (!v(f.user)) out.push("User is required.");
  if (v(f.secret_ref) !== "" && !/^env:DFX_SECRET_[A-Z0-9_]{1,64}$/.test(v(f.secret_ref))) out.push("Password reference must look like env:DFX_SECRET_NAME. The password itself is never entered here.");
  if (!(SSL_MODES[t] || []).includes(f.sslmode)) out.push(`SSL mode must be one of: ${(SSL_MODES[t] || []).join(", ")}.`);
  return out;
}

/** The request body for create, edit and test. */
export function connectionBody(f, { workspaceId = null, creating = true } = {}) {
  const body = { type: f.type, host: String(f.host).trim(), database: String(f.database).trim(), user: String(f.user).trim(), sslmode: f.sslmode, secret_ref: String(f.secret_ref || "").trim() || null };
  if (String(f.port ?? "").trim() !== "") body.port = Number(f.port);
  if (creating) { body.workspace_id = workspaceId; body.name = String(f.name).trim(); }
  return body;
}

/** One line for the result of a Test: what worked or what failed (the server's message is already free of secrets). */
export function testMessage(r, label = "") {
  const who = label ? `${label}: ` : "";
  return r.ok ? `✓ ${who}connected to ${r.database} as ${r.current_user} (server ${r.server_version})` : `✗ ${who}${r.error}`;
}
