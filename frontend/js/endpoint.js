// Source and Target transformations: the rules they share. Pure functions (no DOM) so they are tested on their own.
//
// A generic node is { type: "source" | "target", config: { connection, ...object } } where the object is
//   a file connection     -> config.path   (relative to the connection's folder)
//   a database connection -> config.object ("schema.table") or, for a Source only, config.query (a SELECT)
// The same code serves Sources and Targets: the only differences are written down in `ROLE`.
import { categoryOf, typeLabel, isFileType } from "./connections.js";

/** The concrete operator a generic node becomes for each connection type (mirrors engine/connection_types.py). */
export const OPERATORS = {
  postgres: { source: "pg_source", target: "pg_target" },
  mysql: { source: "mysql_source", target: "mysql_target" },
  file: { source: "csv_source", target: "csv_target" },
};

export const GENERIC_TYPES = ["source", "target"];
export const isGeneric = (type) => GENERIC_TYPES.includes(type);
/** "lookup_source" is the Lookup's own source, edited through the same window as a Source (see forms.js). */
export const roleOf = (type) => (type === "target" ? "target" : type === "lookup_source" ? "lookup" : "source");

/** What differs between the two roles. A SQL query can be read, but not written to. */
export const ROLE = {
  source: { label: "Source", allowsQuery: true, objectNoun: "table or query" },
  target: { label: "Target", allowsQuery: false, objectNoun: "table" },
  lookup: { label: "Lookup source", allowsQuery: false, objectNoun: "table" },   // a database lookup uses the Lookup override for its own SELECT
};

// ---------- M29: how a file Source finds its data ----------
/** "direct": one data file (config.path). "indirect": a LIST FILE naming the data files (config.list_file), read from config.source_directory.
 *  A Source saved before M29 has no load_method and is direct. */
export const LOAD_METHODS = [["direct", "Direct"], ["indirect", "Indirect (File List)"]];
export const FILE_ERROR_POLICIES = [["fail", "Stop the run (recommended)"], ["skip", "Skip that file and report it"]];
export const loadMethodOf = (config) => (config && config.load_method === "indirect" ? "indirect" : "direct");
export const isIndirect = (node) => node && node.type === "source" && loadMethodOf(node.config) === "indirect";

/** Switch a Source between Direct and Indirect. The settings of the method that is left are removed (a Direct file is not a list file),
 *  so a saved node never carries both. Direct is written as "no load_method", exactly the shape of every mapping saved before M29. Returns true when something changed. */
export function setLoadMethod(node, method) {
  const c = node.config || (node.config = {});
  const next = method === "indirect" ? "indirect" : "direct";
  if (loadMethodOf(c) === next) return false;
  if (next === "indirect") { delete c.path; c.load_method = "indirect"; c.on_file_error = c.on_file_error || "fail"; }
  else { for (const k of ["load_method", "list_file", "source_directory", "on_file_error"]) delete c[k]; }
  return true;
}

/** A path typed or chosen for the list file / source directory: relative to the connection's folder. Returns an error text or "". */
export function relativePathProblem(value, { allowEmpty = false } = {}) {
  const t = String(value || "").trim().replaceAll("\\", "/");
  if (!t) return allowEmpty ? "" : "Select a list file.";
  if (t.startsWith("/") || /^[A-Za-z]:/.test(t)) return "Use a path relative to the connection's folder (no leading / or drive letter).";
  if (t.split("/").includes("..")) return "The path may not contain '..'.";
  if (t.includes("\0")) return "The path contains an invalid character.";
  return "";
}

/** The legacy node type that runs a generic node for a connection type, or null while no (known) connection is chosen. */
export const concreteTypeFor = (genericType, connType) => (OPERATORS[connType] ? OPERATORS[connType][roleOf(genericType)] : null);

/** Keys that belong to the chosen object, never to the connection or the load settings. */
const OBJECT_KEYS = ["path", "object", "query", "list_file", "source_directory"];
/** Settings that only make sense for one kind of connection: they are reset when the kind changes. */
const KIND_KEYS = ["path", "object", "query", "delimiter", "schema", "strategy", "keys", "confirm_truncate", "operation", "fields", "load_method", "list_file", "source_directory", "on_file_error"];

/** The column delimiter a file connection is set to (a comma when it says nothing): new file nodes start with it. */
const connDelimiter = (conn) => ((conn && conn.config && conn.config.delimiter) || ",");

/** The starting settings for a node whose connection kind is now `connType`. */
export function kindDefaults(genericType, connType, delimiter = ",") {
  const role = roleOf(genericType);
  if (isFileType(connType)) return role !== "target" ? { delimiter, schema: {} } : { delimiter, strategy: "truncate_load", confirm_truncate: true, fields: [] };
  return role !== "target" ? {} : { strategy: "upsert", keys: [], fields: [] };
}

/** "file" | "database" | null: what a node already carries before any connection is chosen (a template pre-fills the file or table). */
const pendingKind = (c) => (c.path || c.list_file ? "file" : c.object || c.query ? "database" : null);

/**
 * Choose a connection for a node (mutates node.config). `previous` is the connection the node had (or null).
 * Changing the connection clears the chosen file / table / query, because they belong to the old connection.
 * Changing between kinds (database <-> files) also resets the load settings of the old kind.
 * Returns { changed, kindChanged }.
 */
export function selectConnection(node, conn, previous = null) {
  const c = node.config || (node.config = {});
  const name = conn ? conn.name : "";
  if ((c.connection || "") === name) return { changed: false, kindChanged: false };
  const was = previous ? categoryOf(previous.type) : null, kind = conn ? categoryOf(conn.type) : null;
  if (!c.connection && conn && pendingKind(c) === kind) {          // a pre-filled file / table that fits the chosen connection is kept
    c.connection = name;
    for (const [k, v] of Object.entries(kindDefaults(node.type, conn.type, connDelimiter(conn)))) if (!(k in c)) c[k] = v;
    return { changed: true, kindChanged: false };
  }
  const sameKind = was !== null && was === kind;
  for (const k of OBJECT_KEYS) delete c[k];
  if (!sameKind) for (const k of KIND_KEYS) delete c[k];         // first choice, or database <-> files: start from the new kind's defaults
  c.connection = name;
  if (conn && !sameKind) Object.assign(c, kindDefaults(node.type, conn.type, connDelimiter(conn)));
  return { changed: true, kindChanged: was !== null && kind !== null && was !== kind };
}

/** The kind ("database" | "file") of a node's connection as far as the saved settings tell, given the connection list. */
export function kindOfNode(node, conns) {
  const conn = (conns || []).find((x) => x.name === (node.config || {}).connection);
  return conn ? categoryOf(conn.type) : null;
}

/** Apply the user's choice from the selection window. { path } | { object } | { query }. Returns { ok, reason }. */
export function applySelection(node, selection, connType) {
  const c = node.config || (node.config = {}), role = roleOf(node.type);
  if (isFileType(connType)) {
    if (selection.list_file !== undefined) {                       // M29: the list file of an Indirect Source
      const list = String(selection.list_file || "").trim().replaceAll("\\", "/");
      const bad = role === "source" ? relativePathProblem(list) : "A list file can only be used by a Source.";
      if (bad) return { ok: false, reason: bad };
      c.load_method = "indirect"; c.on_file_error = c.on_file_error || "fail";
      delete c.path; c.list_file = list;
      return { ok: true };
    }
    if (selection.source_directory !== undefined) {                // M29: the folder the listed file names are resolved against ("" = the connection's folder)
      const dir = String(selection.source_directory || "").trim().replaceAll("\\", "/").replace(/^\/+|\/+$/g, "");
      const bad = role === "source" ? relativePathProblem(dir, { allowEmpty: true }) : "A source directory can only be used by a Source.";
      if (bad) return { ok: false, reason: bad };
      if (dir) c.source_directory = dir; else delete c.source_directory;
      return { ok: true };
    }
    const path = String(selection.path || "").trim();
    if (!path) return { ok: false, reason: "Select a file." };
    for (const k of OBJECT_KEYS) delete c[k];
    c.path = path;
    return { ok: true };
  }
  if (selection.query !== undefined) {
    if (!ROLE[role].allowsQuery) return { ok: false, reason: "A SQL query can only be used for a Source. Select a table for a Target." };
    const q = String(selection.query || "").trim();
    if (!q) return { ok: false, reason: "Enter a SQL query." };
    for (const k of OBJECT_KEYS) delete c[k];
    c.query = q;
    return { ok: true };
  }
  const object = String(selection.object || "").trim();
  if (!/^[^.\s]+\.[^.\s]+$/.test(object)) return { ok: false, reason: "Select a table (schema.table)." };
  for (const k of OBJECT_KEYS) delete c[k];
  c.object = object;
  return { ok: true };
}

/** "file" | "table" | "query" | null: what the node currently reads or writes. */
export function objectKind(config) {
  const c = config || {};
  if (c.path) return "file";
  if (c.list_file) return "list";
  if (c.query) return "query";
  if (c.object) return "table";
  return null;
}

/** The rows of the properties block: the selected connection and object, clearly. [{label, value, empty?}] */
export function describeEndpoint(node, conn) {
  const c = node.config || {}, rows = [];
  if (!c.connection) return [{ label: "Connection", value: "none selected", empty: true }];
  rows.push({ label: "Connection", value: c.connection });
  if (!conn) { rows.push({ label: "Type", value: "connection not found in this workspace", empty: true }); return rows; }
  rows.push({ label: "Connection type", value: typeLabel(conn.type) });
  const kind = objectKind(c);
  if (isFileType(conn.type) && loadMethodOf(c) === "indirect" && node.type === "source") {
    rows.push({ label: "Load method", value: "Indirect (File List)" });
    rows.push({ label: "List file", value: c.list_file || "none selected", empty: !c.list_file });
    rows.push({ label: "Source directory", value: c.source_directory || "(connection folder)" });
  } else if (isFileType(conn.type)) rows.push({ label: "File", value: c.path || "none selected", empty: !c.path });
  else if (kind === "query") rows.push({ label: "SQL query", value: c.query });
  else rows.push({ label: "Table", value: c.object || "none selected", empty: !c.object });
  return rows;
}

/** Short text under the node on the canvas. */
export function endpointSummary(node) {
  const c = node.config || {}, cut = (s, n = 26) => (String(s).length > n ? String(s).slice(0, n - 1) + "…" : String(s));
  if (!c.connection) return "select a connection";
  const what = c.path || (c.list_file ? `list: ${c.list_file}` : null) || c.object || (c.query ? "SQL query" : null);
  if (!what) return cut(c.connection);
  const tail = node.type === "target" && c.strategy ? ` · ${c.operation && c.operation.enabled !== false && c.operation.mode ? c.operation.mode.replace("_", " ") : c.strategy}` : "";
  return cut(`${c.connection} · ${what}${tail}`, 34);
}

/** Problems the browser can see before the engine is asked (the engine checks again at validate and run time). */
export function endpointProblems(node, conn, opts = {}) {
  const c = node.config || {}, out = [], role = roleOf(node.type);
  if (!c.connection) return [`Select a connection for this ${ROLE[role].label}.`];
  if (!conn) return [`Connection ${c.connection} was not found in this workspace.`];
  if (isFileType(conn.type)) {
    if (role === "source" && loadMethodOf(c) === "indirect") {
      if (!c.list_file) out.push("Select a list file.");
      else { const bad = relativePathProblem(c.list_file) || relativePathProblem(c.source_directory, { allowEmpty: true }); if (bad) out.push(bad); }
    } else if (!c.path) out.push("Select a file.");
  }
  else if (role === "source" && !c.object && !c.query) out.push("Select a table or enter a SQL query.");
  else if (role === "lookup" && !c.object && !opts.hasOverride) out.push("Select a table, or write a Lookup override.");
  else if (role === "target" && !c.object) out.push("Select a table.");
  if (role === "target" && c.query) out.push("A SQL query cannot be a target.");
  return out;
}

/**
 * Convert a legacy node (csv_source, pg_target ...) into the standard Source / Target. Returns { ok, type?, config?, reason? } and leaves the node alone.
 * Database nodes keep their connection. A CSV node needs a file connection whose folder contains the file: its path becomes relative to that folder.
 */
export function convertLegacy(node, conns, chosenConnection) {
  const t = node.type, c = node.config || {};
  const role = t.endsWith("_source") ? "source" : t.endsWith("_target") ? "target" : null;
  if (!role) return { ok: false, reason: "This node is already a standard node or cannot be converted." };
  if (t === "csv_source" || t === "csv_target") {
    const conn = (conns || []).find((x) => x.name === chosenConnection && isFileType(x.type));
    if (!conn) return { ok: false, reason: "Choose a file connection first." };
    const dir = String((conn.config || {}).directory || "").replace(/^\/+|\/+$/g, "");
    const path = String(c.path || "").replace(/^\/+/, "");
    let rel = path;
    if (dir) {
      if (!path.startsWith(dir + "/")) return { ok: false, reason: `The file ${path || "(none)"} is not inside the folder ${dir} of ${conn.name}.` };
      rel = path.slice(dir.length + 1);
    }
    if (!rel) return { ok: false, reason: "The node has no file to carry over." };
    const { path: _p, ...rest } = c;
    return { ok: true, type: role, config: { ...rest, connection: conn.name, path: rel } };
  }
  return { ok: true, type: role, config: { ...c } };
}

// ---------- the same standard for the Lookup source and for starter templates ----------

/** Path relative to a file connection's folder: { rel } or { reason }. */
function relativeTo(conn, path) {
  const dir = String((conn.config || {}).directory || "").replace(/^\/+|\/+$/g, "");
  const p = String(path || "").replace(/^\/+/, "");
  if (!p) return { reason: "There is no file to carry over." };
  if (!dir) return { rel: p };
  if (!p.startsWith(dir + "/")) return { reason: `The file ${p} is not inside the folder ${dir} of ${conn.name}.` };
  return { rel: p.slice(dir.length + 1) };
}

/**
 * The Lookup's source in the standard shape { connection, path | object, ... }. A source already in that shape is returned as is.
 * A CSV source (saved earlier) needs a file connection whose folder contains the file; a database source keeps its connection and table.
 */
export function convertLookupSource(src, conns, chosenConnection) {
  const s = src || {};
  if (!s.type) return { ok: true, source: s };
  const { type, ...rest } = s;
  if (type === "csv") {
    const conn = (conns || []).find((x) => x.name === chosenConnection && isFileType(x.type));
    if (!conn) return { ok: false, reason: "Choose a file connection first." };
    const r = relativeTo(conn, s.path);
    if (r.reason) return { ok: false, reason: r.reason };
    const { path: _p, ...others } = rest;
    return { ok: true, source: { ...others, connection: conn.name, path: r.rel } };
  }
  return { ok: true, source: rest };
}

/**
 * A starter template (written with the per-technology nodes) as the standard Source / Target / Lookup for this workspace's connections.
 * A file node is attached to the first file connection whose folder contains its file (the data folder itself first). When there is none,
 * the node keeps its file and waits for a connection ("select a connection"); `pending` counts those nodes.
 * Database nodes keep the connection name the template names. The input is not modified.
 */
export function standardizeSpec(spec, conns) {
  const out = JSON.parse(JSON.stringify(spec || {}));
  const files = (conns || []).filter((x) => isFileType(x.type)).sort((a, b) => String((a.config || {}).directory || "").length - String((b.config || {}).directory || "").length);
  let pending = 0;
  const attach = (path) => files.find((f) => !relativeTo(f, path).reason) || null;
  for (const n of out.nodes || []) {
    const c = n.config || (n.config = {});
    if (/^(csv|pg|mysql)_(source|target)$/.test(n.type)) {
      const role = n.type.endsWith("_source") ? "source" : "target";
      if (n.type.startsWith("csv_")) {
        const f = attach(c.path);
        if (f) { const r = convertLegacy(n, conns, f.name); n.type = r.type; n.config = r.config; }
        else { n.type = role; n.config = { ...c, connection: "" }; pending++; }
      } else { n.type = role; }
    } else if (n.type === "lookup" && c.source && c.source.type) {
      if (c.source.type === "csv") {
        const f = attach(c.source.path);
        if (f) c.source = convertLookupSource(c.source, conns, f.name).source;
        else { const { type: _t, ...rest } = c.source; c.source = { ...rest, connection: "" }; pending++; }
      } else c.source = convertLookupSource(c.source, conns).source;
    }
  }
  return { spec: out, pending };
}
