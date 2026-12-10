// M33: the Web Service transformation's pure rules (no DOM): choices, defaults, what is saved, the one-line summary, checks that need no engine,
// and how discovered response fields are turned into output columns. The engine (engine/ops_webservice.py) is the authority; these only give
// early, readable feedback. Imported by model.js (cleaning, summary) and ws_ui.js (the panel). It must not import either of them.

export const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
export const BODY_METHODS = ["POST", "PUT", "PATCH"];
export const AUTH_TYPES = [["none", "No authentication"], ["basic", "Basic authentication"], ["bearer", "Bearer token"], ["api_key", "API key"], ["oauth2", "OAuth 2.0 (client credentials)"]];
export const COLUMN_TYPES = ["auto", "string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
export const BODY_TYPES = ["auto", "string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
export const ON_ERROR = [["reject", "Reject the row and continue (the run's error policy applies)"], ["continue", "Keep the row with empty answer fields and continue"], ["fail", "Fail the whole run"]];
export const NO_RECORDS = [["null_row", "Keep the row, answer fields empty"], ["drop", "Drop the row"], ["reject", "Reject the row"]];
export const CONVERT_ERRORS = [["reject", "Reject the row"], ["null", "Set the value to empty (NULL)"]];
export const BACKOFFS = [["exponential", "Exponential (doubles each time)"], ["fixed", "Fixed delay"]];
export const IDEMPOTENT = ["GET", "HEAD", "PUT", "DELETE"];
export const SECRET_REF = /^env:DFX_SECRET_[A-Z0-9_]{1,64}$/;
export const SECRET_REF_INSIDE = /env:DFX_SECRET_[A-Z0-9_]{1,64}/;
export const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
export const SENSITIVE = /(token|secret|passw|pwd|api[-_]?key|apikey|auth|signature|credential|session|cookie|^key$|[-_]key$)/i;
export const FORBIDDEN_HEADERS = ["host", "content-length", "transfer-encoding", "connection", "upgrade", "te", "trailer", "proxy-connection", "keep-alive", "expect"];
export const SECRET_KEYS = ["password", "token", "key_value", "client_secret"];   // auth fields that may only hold a secret reference
export const PROBE_FIELDS = 500;

const isBlank = (v) => v === "" || v === undefined || v === null;
const clone = (x) => JSON.parse(JSON.stringify(x));
const num = (v) => (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : v);

/** What a new Web Service node starts with. */
export const wsDefaults = () => ({
  config_version: 1, method: "GET", url: "", timeout_seconds: 30, headers: [], query: [], auth: { type: "none" }, body: { format: "none" },
  response: { records: "", columns: [], no_records: "null_row", convert_errors: "reject" },
  retry: { max_retries: 0, delay_seconds: 1, backoff: "exponential" }, on_error: "reject",
});

/** True when the text is a secret reference (env:DFX_SECRET_NAME). */
export const isSecretRef = (v) => typeof v === "string" && SECRET_REF.test(v.trim());

/** A value for a credential field: kept only when it is a reference. Anything else is NEVER put into the mapping. */
export const credentialValue = (v) => (isSecretRef(v) ? v.trim() : "");

/** The placeholders {{ ... }} of a template: [expression text]. */
export function placeholders(text) {
  const out = [], s = String(text ?? "");
  for (let i = 0; i < s.length; i++) {
    if (s.startsWith("{{", i)) {
      let j = i + 2, q = false;
      while (j < s.length && !(!q && s.startsWith("}}", j))) { if (s[j] === "'") q = !q; j++; }
      if (j >= s.length) break;
      out.push(s.slice(i + 2, j).trim());
      i = j + 1;
    }
  }
  return out;
}

/** Names of the identifiers (fields and $parameters) that appear in an expression, ignoring text in 'quotes' and function names. */
export function identifiersIn(expr) {
  const out = new Set(), s = String(expr ?? "").replace(/'(?:[^']|'')*'/g, " ");
  for (const m of s.matchAll(/\$?[A-Za-z_][A-Za-z0-9_]*/g)) {
    const after = s.slice(m.index + m[0].length).trimStart();
    if (after.startsWith("(") || ["AND", "OR", "NOT", "IS", "NULL", "TRUE", "FALSE"].includes(m[0].toUpperCase())) continue;
    out.add(m[0]);
  }
  return [...out];
}

const cleanRows = (rows) => (Array.isArray(rows) ? rows : []).filter((r) => r && !isBlank(r.name)).map((r) => {
  const o = { name: String(r.name).trim(), value: r.value ?? "" };
  if (r.enabled === false) o.enabled = false;
  if (r.omit_empty === true) o.omit_empty = true;
  return o;
});

/** What the engine receives. Empty rows are removed, text numbers become numbers, a body only for POST / PUT / PATCH, and NO credential that is not
 *  a secret reference. Mutates and returns `c`. */
export function cleanWs(c) {
  c.config_version = 1;
  c.method = METHODS.includes(c.method) ? c.method : "GET";
  c.url = typeof c.url === "string" ? c.url.trim() : "";
  c.timeout_seconds = num(c.timeout_seconds);
  c.headers = cleanRows(c.headers);
  c.query = cleanRows(c.query);
  if (!c.headers.length) delete c.headers;
  if (!c.query.length) delete c.query;
  // ---- authentication: only the fields of the chosen type, credentials only as references
  const a = c.auth && typeof c.auth === "object" ? c.auth : { type: "none" }, t = a.type || "none", keep = { type: t };
  if (t === "basic") { keep.username = String(a.username ?? "").trim(); keep.password = credentialValue(a.password); }
  else if (t === "bearer") keep.token = credentialValue(a.token);
  else if (t === "api_key") { keep.key_name = String(a.key_name ?? "").trim(); keep.key_in = a.key_in === "query" ? "query" : "header"; keep.key_value = credentialValue(a.key_value); }
  else if (t === "oauth2") {
    keep.token_url = String(a.token_url ?? "").trim(); keep.client_id = String(a.client_id ?? "").trim(); keep.client_secret = credentialValue(a.client_secret);
    if (!isBlank(a.scope)) keep.scope = String(a.scope).trim();
    if (!isBlank(a.audience)) keep.audience = String(a.audience).trim();
    if (a.client_auth === "basic") keep.client_auth = "basic";
  }
  if (t === "none") delete c.auth; else c.auth = keep;
  // ---- body
  const b = c.body && typeof c.body === "object" ? c.body : { format: "none" };
  if (!BODY_METHODS.includes(c.method) || !b.format || b.format === "none") delete c.body;
  else {
    const out = { format: b.format, mode: b.format === "form" ? "mapping" : (b.mode === "template" ? "template" : "mapping") };
    if (out.mode === "template") out.template = typeof b.template === "string" ? b.template : "";
    else out.fields = (b.fields || []).filter((r) => r && !isBlank(r.path)).map((r) => {
      const o = { path: String(r.path).trim(), kind: r.kind || "field" };
      if (o.kind === "field") o.field = r.field || ""; else if (o.kind === "expression") o.expr = r.expr || ""; else o.value = r.value ?? "";
      if (r.type && r.type !== "auto") o.type = r.type;
      if (r.skip_null === true) o.skip_null = true;
      return o;
    });
    c.body = out;
  }
  // ---- response
  const r = c.response && typeof c.response === "object" ? c.response : {};
  const resp = { records: typeof r.records === "string" ? r.records.trim() : "", no_records: r.no_records || "null_row", convert_errors: r.convert_errors || "reject",
    columns: (r.columns || []).filter((x) => x && !isBlank(x.name)).map((x) => {
      const o = { name: String(x.name).trim(), path: String(x.path ?? "").trim(), type: x.type || "auto" };
      if (x.include === false) o.include = false;
      if (x.required === true) o.required = true;
      if (!isBlank(x.default)) o.default = x.default;
      return o;
    }) };
  if (!resp.records) delete resp.records;
  if (resp.no_records === "null_row") delete resp.no_records;
  if (resp.convert_errors === "reject") delete resp.convert_errors;
  const acc = (Array.isArray(r.accept_status) ? r.accept_status : []).map(num).filter((x) => Number.isInteger(x));
  if (acc.length) resp.accept_status = acc;
  c.response = resp;
  // ---- retry and behaviour
  const y = c.retry && typeof c.retry === "object" ? c.retry : {}, retry = { max_retries: num(y.max_retries ?? 0) };
  if (retry.max_retries !== 0) {
    retry.delay_seconds = num(y.delay_seconds ?? 1);
    retry.backoff = y.backoff === "fixed" ? "fixed" : "exponential";
    if (!isBlank(y.max_delay_seconds)) retry.max_delay_seconds = num(y.max_delay_seconds);
    if (Array.isArray(y.statuses) && y.statuses.length) retry.statuses = y.statuses.map(num);
    if (y.on_network === false) retry.on_network = false;
    if (y.respect_retry_after === false) retry.respect_retry_after = false;
    if (y.allow_non_idempotent === true && !IDEMPOTENT.includes(c.method)) retry.allow_non_idempotent = true;
    if (!isBlank(y.idempotency_key) && !IDEMPOTENT.includes(c.method)) retry.idempotency_key = String(y.idempotency_key).trim();
  }
  if (retry.max_retries === 0) delete c.retry; else c.retry = retry;           // the engine's defaults are not written into every mapping
  c.on_error = ["reject", "fail", "continue"].includes(c.on_error) ? c.on_error : "reject";
  if (c.on_error === "reject") delete c.on_error;
  for (const k of ["concurrency", "requests_per_second", "max_response_bytes", "max_records"]) { if (isBlank(c[k])) delete c[k]; else c[k] = num(c[k]); }
  if (c.concurrency === 1) delete c.concurrency;
  for (const k of ["follow_redirects", "cache_identical_requests", "preview_calls"]) { if (c[k] !== true || (k !== "preview_calls" && c.method !== "GET")) delete c[k]; }
  for (const k of ["status_field", "error_field", "description"]) { if (typeof c[k] === "string") { c[k] = c[k].trim(); if (!c[k]) delete c[k]; } else delete c[k]; }
  if (Array.isArray(c.keep_fields)) c.keep_fields = c.keep_fields.filter(Boolean);
  if (c.keep_fields === undefined || c.keep_fields === null) delete c.keep_fields;
  return c;
}

const hostPath = (url) => {
  const m = /^https?:\/\/([^/?#]+)([^?#]*)/i.exec(String(url || ""));
  return m ? `${m[1]}${m[2] === "/" ? "" : m[2]}` : String(url || "");
};

/** The text under the node on the canvas. */
export function wsSummary(c) {
  if (!c.url || !String(c.url).trim()) return "set the service address";
  const n = ((c.response || {}).columns || []).filter((x) => x && x.name && x.include !== false).length;
  const where = hostPath(c.url).replace(/\{\{[^}]*\}\}/g, "{…}");
  const text = `${c.method || "GET"} ${where}`;
  const cut = text.length > 30 ? `${text.slice(0, 29)}…` : text;
  return n ? `${cut} · ${n}↓` : `${cut} · add response fields`;
}

/** What the retry settings mean for this method, in words (shown in the panel). */
export function retryText(c) {
  const r = c.retry || {}, n = Number(r.max_retries || 0), m = c.method || "GET";
  if (!n) return "No retries: a failed request is reported at once.";
  const safe = IDEMPOTENT.includes(m) || r.allow_non_idempotent === true || !isBlank(r.idempotency_key);
  const wait = r.backoff === "fixed" ? `${r.delay_seconds ?? 1} s each time` : `${r.delay_seconds ?? 1} s, doubling each time`;
  let t = `Up to ${n} more attempt${n === 1 ? "" : "s"}, waiting ${wait}${r.respect_retry_after === false ? "" : "; a Retry-After answer (429 / 503) is respected"}.`;
  if (!safe) t += ` ${m} may already have been processed when an attempt fails, so it is only repeated when the request never left the server. Tick “Retry non-idempotent requests”, or send an idempotency key, to retry it.`;
  else if (!IDEMPOTENT.includes(m)) t += ` ${m} is repeated on purpose (${r.allow_non_idempotent ? "you allowed it" : "an idempotency key makes it safe"}).`;
  return t;
}

const dup = (list) => list.filter((x, i) => list.indexOf(x) !== i);

/** Problems visible without the engine. `incoming`: field names arriving (empty when unknown). `params`: names of the mapping's parameters. */
export function localProblems(c, incoming = [], params = []) {
  const out = [], have = new Set(incoming), known = incoming.length > 0, p = new Set(params);
  const url = String(c.url || "").trim();
  if (!url) out.push("Enter the service address, for example https://api.example.com/customers/{{CUSTOMER_ID}}.");
  else if (!/^(https?:\/\/|\{\{)/i.test(url)) out.push("The address must start with http:// or https://.");
  if (/env:DFX_SECRET_/.test(url)) out.push("A secret cannot be part of the address: use Authentication, a header or a query parameter.");
  if (/^https?:\/\/[^/?#]*@/i.test(url)) out.push("The address must not contain a user name or password: use Authentication.");
  const check = (text, label) => {
    for (const expr of placeholders(text)) for (const id of identifiersIn(expr)) {
      if (id.startsWith("$")) { if (!p.has(id.slice(1)) && !["RUN_START", "RUN_DATE"].includes(id.slice(1))) out.push(`${label} uses the parameter ${id}, which the mapping does not declare.`); }
      else if (known && !have.has(id)) out.push(`${label} uses ${id}, which is not an incoming field.`);
    }
  };
  check(url, "The address");
  const authority = /^https?:\/\/([^/?#]*)/i.exec(url);
  if (authority) for (const expr of placeholders(authority[1])) for (const id of identifiersIn(expr)) if (!id.startsWith("$")) out.push("The host part of the address cannot use an incoming field: use a parameter ($NAME) there.");
  const t = Number(c.timeout_seconds);
  if (!(t >= 1 && t <= 300)) out.push("The request timeout must be from 1 to 300 seconds.");
  for (const [key, what] of [["headers", "header"], ["query", "query parameter"]]) {
    const rows = (c[key] || []).filter((r) => r && !isBlank(r.name) && r.enabled !== false);
    for (const n of new Set(dup(rows.map((r) => r.name.trim().toLowerCase())))) out.push(`The ${what} ${n} is listed twice.`);
    for (const r of rows) {
      const name = r.name.trim(), value = String(r.value ?? "");
      if (key === "headers" && !/^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(name)) out.push(`“${name}” is not a valid header name.`);
      if (key === "headers" && FORBIDDEN_HEADERS.includes(name.toLowerCase())) out.push(`The header ${name} is set by the engine and cannot be changed.`);
      check(value, `${what} ${name}`);
      if (SENSITIVE.test(name) && value.trim()) {
        const literal = value.replace(new RegExp(SECRET_REF_INSIDE.source, "g"), "").replace(/\{\{[^}]*\}\}/g, "").replace(/Bearer|Basic/g, "").trim();
        if (literal && !/\{\{/.test(value)) out.push(`${what} ${name} looks like a credential: use a secret reference such as env:DFX_SECRET_NAME instead of the value.`);
      }
    }
  }
  const a = c.auth || { type: "none" };
  const needRef = (key, label) => { if (isBlank(a[key])) out.push(`Authentication: enter ${label} as a secret reference, for example env:DFX_SECRET_API_TOKEN.`); else if (!isSecretRef(a[key])) out.push(`Authentication: ${label} must be a secret reference such as env:DFX_SECRET_NAME.`); };
  if (a.type === "basic") { if (isBlank(a.username)) out.push("Authentication: enter the user name."); needRef("password", "the password"); }
  if (a.type === "bearer") needRef("token", "the token");
  if (a.type === "api_key") { if (isBlank(a.key_name)) out.push("Authentication: enter the name of the header or query parameter that carries the API key."); needRef("key_value", "the API key"); }
  if (a.type === "oauth2") {
    if (!/^https?:\/\//i.test(String(a.token_url || ""))) out.push("Authentication: enter the token URL (http or https).");
    if (isBlank(a.client_id)) out.push("Authentication: enter the client id."); needRef("client_secret", "the client secret");
  }
  const authHeaderTaken = (c.headers || []).some((r) => r && r.enabled !== false && String(r.name || "").toLowerCase() === "authorization");
  if (authHeaderTaken && ["basic", "bearer", "oauth2"].includes(a.type)) out.push("The Authorization header is managed by Authentication: remove the Authorization header row.");
  const b = c.body || { format: "none" };
  if (BODY_METHODS.includes(c.method) && b.format === "json" && b.mode === "template") {
    const txt = String(b.template || "");
    if (!txt.trim()) out.push("The request body template is empty.");
    else {
      check(txt, "The request body");
      try { JSON.parse(txt.replace(/\{\{[^}]*\}\}/g, (m, off) => { const before = txt.slice(0, off); const inStr = (before.match(/(?<!\\)"/g) || []).length % 2 === 1; return inStr ? "x" : "0"; })); }
      catch (e) { out.push(`The request body is not valid JSON (${String(e.message).replace(/^JSON\.parse: /, "").slice(0, 80)}).`); }
    }
  }
  if (BODY_METHODS.includes(c.method) && b.format && b.format !== "none" && b.mode !== "template") {
    const rows = (b.fields || []).filter((r) => r && !isBlank(r.path));
    if (!rows.length) out.push("Add at least one field to the request body, or choose Body: None.");
    for (const n of new Set(dup(rows.map((r) => r.path.trim())))) out.push(`The body field ${n} is listed twice.`);
    for (const r of rows) {
      if ((r.kind || "field") === "field") { if (isBlank(r.field)) out.push(`Body field ${r.path}: choose the incoming field.`); else if (known && !have.has(r.field)) out.push(`Body field ${r.path} uses ${r.field}, which is not an incoming field.`); }
      if (r.kind === "expression") { if (isBlank(r.expr)) out.push(`Body field ${r.path}: enter an expression.`); else check(`{{${r.expr}}}`, `Body field ${r.path}`); }
    }
  }
  const resp = c.response || {}, cols = (resp.columns || []).filter((x) => x && !isBlank(x.name));
  if (!cols.length) out.push("Add at least one response field (use Test API to discover them).");
  const names = cols.filter((x) => x.include !== false).map((x) => x.name);
  for (const n of cols.map((x) => x.name).filter((x) => !NAME_RE.test(x))) out.push(`The output field name “${n}” may only use letters, digits and underscore, and must not start with a digit.`);
  const kept = c.keep_fields === undefined ? incoming : c.keep_fields;
  const taken = new Set(kept.map((x) => x.toLowerCase())), seen = new Set();
  for (const n of [...names, c.status_field, c.error_field].filter(Boolean)) {
    if (taken.has(n.toLowerCase()) || seen.has(n.toLowerCase())) out.push(`The output field ${n} has the same name as another field: rename it.`);
    seen.add(n.toLowerCase());
  }
  const rec = String(resp.records || "").trim();
  if (rec && /[*]/.test(rec.replace(/\[\*\]$/, ""))) out.push("The records path can only end in [*].");
  const rt = c.retry || {};
  if (!(Number.isInteger(Number(rt.max_retries ?? 0)) && Number(rt.max_retries ?? 0) >= 0 && Number(rt.max_retries ?? 0) <= 10)) out.push("Retries must be a whole number from 0 to 10.");
  if (Number(rt.max_retries || 0) > 0 && !(Number(rt.delay_seconds ?? 1) >= 0)) out.push("The retry delay must be 0 or more seconds.");
  return [...new Set(out)];
}

/** Output columns suggested for the discovered fields the user ticked. `records`: the chosen records path ("" for none). Existing names (incoming
 *  fields and columns already defined) are never reused: a number or WS_ prefix makes the name unique. */
export function columnsFromDiscovery(fields, chosen, records, taken = []) {
  const used = new Set(taken.map((x) => x.toLowerCase())), rec = String(records || "").replace(/\[\*\]$/, "").replace(/^\$\.?/, ""), out = [];
  for (const f of fields) {
    if (!chosen.has(f.path)) continue;
    let path;
    if (rec && f.array === rec && f.relative) path = f.relative;
    else if (rec) path = f.path.startsWith("$") ? f.path : `$.${f.path}`;
    else path = f.path;
    let name = f.name, n = 2;
    while (used.has(name.toLowerCase())) name = `${f.name}_${n++}`;
    used.add(name.toLowerCase());
    out.push({ name, path, type: COLUMN_TYPES.includes(f.type) ? f.type : "string" });
  }
  return out;
}

/** What applying discovered columns would change, so the panel can ask before touching anything: {add, same, clash}. A column with the same output
 *  name but another path or type is a clash (it would be replaced). */
export function mergePlan(existing, proposed) {
  const byName = new Map((existing || []).filter((c) => c && c.name).map((c) => [c.name.toLowerCase(), c]));
  const plan = { add: [], same: [], clash: [] };
  for (const p of proposed) {
    const e = byName.get(p.name.toLowerCase());
    if (!e) plan.add.push(p);
    else if (e.path === p.path && (e.type || "auto") === p.type) plan.same.push(p);
    else plan.clash.push({ from: e, to: p });
  }
  return plan;
}

/** The response text laid out for reading when it is JSON (bounded: a very large text is only cut). */
export function prettyJson(text, limit = 60000) {
  const s = String(text ?? "");
  try { const t = JSON.stringify(JSON.parse(s), null, 2); return t.length > limit ? `${t.slice(0, limit)}\n…` : t; }
  catch { return s.length > limit ? `${s.slice(0, limit)}\n…` : s; }
}

/** Body of the Test API request: the unsaved settings, the sample row, and the types of the incoming fields. Credentials in it are references only. */
export function testRequest(config, sample, types, params, declared, confirmUnsafe) {
  return { config: cleanWs(clone(config)), sample, field_types: types || {}, params: params || {}, declared_params: declared || [], confirm_unsafe: !!confirmUnsafe };
}

/** One word for the status of a test answer, for the badge. */
export function statusClass(status) {
  if (status >= 200 && status < 300) return "good";
  if (status >= 300 && status < 400) return "warn";
  return "bad";
}

export const STATUS_HELP = {
  200: "Success", 201: "Created", 204: "Success, no content", 400: "Bad request: the service did not accept what was sent", 401: "Unauthorized: check the authentication settings",
  403: "Forbidden: the credentials are valid but not allowed", 404: "Not found", 408: "Request timeout", 429: "Too many requests: the service is rate limiting",
  500: "Server error at the service", 502: "Bad gateway", 503: "Service unavailable", 504: "Gateway timeout",
};
