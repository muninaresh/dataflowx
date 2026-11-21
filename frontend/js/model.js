// Mapping model: the pure logic behind the canvas (no DOM). The spec JSON is the single source of
// truth that the Python engine runs; the canvas only edits it. Layout is stored separately from logic.

export const ID_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
export const COLUMN_TYPES = ["string", "integer", "decimal", "float", "boolean", "date", "timestamp"];
const clone = (x) => JSON.parse(JSON.stringify(x));

export const NODE_TYPES = {
  csv_source: { label: "CSV file", group: "Sources", inputs: 0, outputs: 1, color: "#2b7a78", prefix: "src",
    defaults: () => ({ path: "", delimiter: ",", schema: {} }) },
  pg_source: { label: "PostgreSQL table or query", group: "Sources", inputs: 0, outputs: 1, color: "#2b7a78", prefix: "src",
    defaults: () => ({ connection: "", object: "" }) },
  filter: { label: "Filter", group: "Transformations", inputs: 1, outputs: 1, color: "#3a6ea5", prefix: "flt",
    defaults: () => ({ condition: "" }) },
  expression: { label: "Expression", group: "Transformations", inputs: 1, outputs: 1, color: "#3a6ea5", prefix: "exp",
    defaults: () => ({ outputs: [{ name: "", expr: "", type: "" }] }) },
  csv_target: { label: "CSV file target", group: "Targets", inputs: 1, outputs: 0, color: "#a5573a", prefix: "tgt",
    defaults: () => ({ path: "", strategy: "truncate_load", confirm_truncate: true, fields: [] }) },
  pg_target: { label: "PostgreSQL target", group: "Targets", inputs: 1, outputs: 0, color: "#a5573a", prefix: "tgt",
    defaults: () => ({ connection: "", object: "", strategy: "upsert", keys: [], fields: [] }) },
};
const UNKNOWN = { label: "Unknown node", group: "Other", inputs: 1, outputs: 1, color: "#777", prefix: "node", defaults: () => ({}) };
export const typeInfo = (type) => NODE_TYPES[type] || UNKNOWN;

const endpointNode = (s) => String(s).split(".")[0];

function dropEmpty(obj) {
  const out = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v === "" || v === null || v === undefined) continue;
    if (Array.isArray(v) && v.length === 0) continue;
    if (v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 0) continue;
    out[k] = v;
  }
  return out;
}

/** What the engine receives for a node: empty optional values are removed. */
export function cleanConfig(type, config) {
  const c = clone(config || {});
  if (Array.isArray(c.outputs)) c.outputs = c.outputs.filter((o) => o && (o.name || o.expr)).map((o) => dropEmpty(o));
  if (Array.isArray(c.fields)) c.fields = c.fields.filter((f) => f && (f.target || f.source)).map((f) => ({ target: f.target || "", source: f.source || "" }));
  if (c.strategy !== "truncate_load") delete c.confirm_truncate;
  return dropEmpty(c);
}

export function fromSpec(spec) {
  const { nodes = [], edges = [], layout = {}, ...base } = clone(spec || {});
  const model = { base, nodes: [], edges: [] };
  for (const n of nodes) {
    const pos = layout[n.id] || {};
    model.nodes.push({ id: n.id, type: n.type, config: n.config || {}, x: pos.x, y: pos.y });
  }
  for (const e of edges) model.edges.push({ from: endpointNode(e.from), to: endpointNode(e.to) });
  autoLayout(model, false);
  return model;
}

export function toSpec(model) {
  const spec = clone(model.base);
  spec.spec_version = spec.spec_version || "1.0";
  if (Array.isArray(spec.parameters)) {
    spec.parameters = spec.parameters.filter((p) => p && p.name).map((p) => dropEmpty({ ...p, default: p.default === undefined ? "" : String(p.default) }));
    if (!spec.parameters.length) delete spec.parameters;
  }
  if (spec.settings) {
    spec.settings = dropEmpty(spec.settings);
    if (!Object.keys(spec.settings).length) delete spec.settings;
  }
  spec.nodes = model.nodes.map((n) => ({ id: n.id, type: n.type, config: cleanConfig(n.type, n.config) }));
  spec.edges = model.edges.map((e) => ({ from: `${e.from}.out`, to: `${e.to}.in` }));
  spec.layout = Object.fromEntries(model.nodes.map((n) => [n.id, { x: Math.round(n.x), y: Math.round(n.y) }]));
  return spec;
}

export const getNode = (model, id) => model.nodes.find((n) => n.id === id);
export const upstreamOf = (model, id) => (model.edges.find((e) => e.to === id) || {}).from || null;
export const downstreamOf = (model, id) => model.edges.filter((e) => e.from === id).map((e) => e.to);

export function newId(model, type) {
  const prefix = typeInfo(type).prefix;
  for (let n = 1; ; n++) {
    const id = `${prefix}_${n}`;
    if (!getNode(model, id)) return id;
  }
}

export function addNode(model, type, x = 80, y = 80) {
  if (!NODE_TYPES[type]) throw new Error(`unknown node type ${type}`);
  const node = { id: newId(model, type), type, config: NODE_TYPES[type].defaults(), x, y };
  model.nodes.push(node);
  return node;
}

function reaches(model, from, to) {
  const seen = new Set();
  const stack = [from];
  while (stack.length) {
    const cur = stack.pop();
    if (cur === to) return true;
    if (seen.has(cur)) continue;
    seen.add(cur);
    stack.push(...downstreamOf(model, cur));
  }
  return false;
}

/** Try to link two nodes. Returns {ok:true} or {ok:false, reason}. Mirrors the engine's graph rules. */
export function connect(model, from, to) {
  const a = getNode(model, from), b = getNode(model, to);
  if (!a || !b) return { ok: false, reason: "unknown node" };
  if (from === to) return { ok: false, reason: "a node cannot connect to itself" };
  if (typeInfo(a.type).outputs < 1) return { ok: false, reason: `${typeInfo(a.type).label} has no output` };
  if (typeInfo(b.type).inputs < 1) return { ok: false, reason: `${typeInfo(b.type).label} has no input` };
  if (model.edges.some((e) => e.from === from && e.to === to)) return { ok: false, reason: "these nodes are already connected" };
  if (model.edges.some((e) => e.to === to)) return { ok: false, reason: `${to} already has an input: remove the existing link first` };
  if (reaches(model, to, from)) return { ok: false, reason: "this link would create a cycle" };
  model.edges.push({ from, to });
  return { ok: true };
}

export function removeEdge(model, from, to) {
  model.edges = model.edges.filter((e) => !(e.from === from && e.to === to));
}

export function removeNode(model, id) {
  model.nodes = model.nodes.filter((n) => n.id !== id);
  model.edges = model.edges.filter((e) => e.from !== id && e.to !== id);
}

export function renameNode(model, oldId, newIdValue) {
  const node = getNode(model, oldId);
  if (!node) return { ok: false, reason: "unknown node" };
  if (newIdValue === oldId) return { ok: true };
  if (!ID_RE.test(newIdValue)) return { ok: false, reason: "ids use letters, digits and underscore, and start with a letter or underscore" };
  if (getNode(model, newIdValue)) return { ok: false, reason: `${newIdValue} is already used` };
  node.id = newIdValue;
  for (const e of model.edges) {
    if (e.from === oldId) e.from = newIdValue;
    if (e.to === oldId) e.to = newIdValue;
  }
  return { ok: true };
}

function depthOf(model, id, memo, visiting) {
  if (memo.has(id)) return memo.get(id);
  if (visiting.has(id)) return 0;
  visiting.add(id);
  const parents = model.edges.filter((e) => e.to === id).map((e) => e.from);
  const d = parents.length ? 1 + Math.max(...parents.map((p) => depthOf(model, p, memo, visiting))) : 0;
  visiting.delete(id);
  memo.set(id, d);
  return d;
}

/** Left-to-right layout by depth. Only nodes without a saved position move, unless force is true. */
export function autoLayout(model, force = false) {
  const memo = new Map();
  const columns = new Map();
  for (const n of model.nodes) {
    const d = depthOf(model, n.id, memo, new Set());
    if (!columns.has(d)) columns.set(d, []);
    columns.get(d).push(n);
  }
  for (const [d, nodes] of columns) {
    nodes.forEach((n, i) => {
      if (force || !Number.isFinite(n.x) || !Number.isFinite(n.y)) {
        n.x = 60 + d * 260;
        n.y = 60 + i * 110;
      }
    });
  }
}

/** Short text under the node title. */
export function summary(node) {
  const c = node.config || {};
  const cut = (s, n = 34) => (String(s).length > n ? String(s).slice(0, n - 1) + "…" : String(s));
  switch (node.type) {
    case "csv_source": return c.path ? cut(c.path) : "choose a file";
    case "pg_source": return c.object ? cut(c.object) : c.query ? "SQL query" : "choose a table";
    case "filter": return c.condition ? cut(c.condition) : "add a condition";
    case "expression": { const n = (c.outputs || []).filter((o) => o.name).length; return n ? `${n} output field${n > 1 ? "s" : ""}` : "add output fields"; }
    case "csv_target": return c.path ? `${cut(c.path, 24)} · ${c.strategy || ""}` : "choose a file";
    case "pg_target": return c.object ? `${cut(c.object, 24)} · ${c.strategy || ""}` : "choose a table";
    default: return node.type;
  }
}

/** Validation messages from the engine look like "[node_id] message". Group them by node. */
export function errorsByNode(errors) {
  const out = {};
  for (const e of errors || []) {
    const m = /^\[([A-Za-z0-9_]+)\]\s*(.*)$/.exec(e);
    const key = m ? m[1] : "_general";
    (out[key] = out[key] || []).push(m ? m[2] : e);
  }
  return out;
}
