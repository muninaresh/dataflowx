// M41: pure model of a workflow being edited (no DOM, no network), so it can be tested on its own.
// Mirrors engine/workflow/model.py for ports and regions; the server's validation is the authority.
import { isTask, taskSummary } from "./task_ui.js";
import { isFileStep, fileSummary } from "./file_ui.js";
export const LOOP_TYPES = ["for_each", "while", "until"];
export const NODE_W = 190, NODE_H = 62;
// M44: a component with several outputs shows them down its right side, each with its name inside the box.
export const BRANCH_W = 256, ROW_H = 28;

const copy = (v) => JSON.parse(JSON.stringify(v === undefined ? null : v));
export const byType = (catalogue) => Object.fromEntries(catalogue.components.map((c) => [c.type, c]));

export function fromSpec(spec) {
  const layout = spec.layout || {};
  const nodes = (spec.nodes || []).map((n, i) => ({ id: n.id, type: n.type, name: n.name || n.id, config: copy(n.config || {}),
    x: layout[n.id] ? layout[n.id].x : 40 + (i % 6) * 230, y: layout[n.id] ? layout[n.id].y : 60 + Math.floor(i / 6) * 140 }));
  const edges = (spec.edges || []).map((e) => ({ from: e.from, port: e.port || "out", to: e.to }));
  const base = copy(spec);
  return { base, nodes, edges, parameters: copy(spec.parameters || []), variables: copy(spec.variables || []) };
}

export function toSpec(model) {
  return { ...model.base, workflow_version: "1.0",
    parameters: copy(model.parameters), variables: copy(model.variables),
    nodes: model.nodes.map((n) => ({ id: n.id, type: n.type, name: n.name, config: copy(n.config) })),
    edges: model.edges.map((e) => ({ from: e.from, port: e.port, to: e.to })),
    layout: Object.fromEntries(model.nodes.map((n) => [n.id, { x: Math.round(n.x), y: Math.round(n.y) }])) };
}

export const getNode = (model, id) => model.nodes.find((n) => n.id === id);

export function portsOf(node, types) {
  const info = types[node.type];
  if (!info) return [];
  if (info.outputs === "cases") return [...(node.config.cases || []).map((c) => c.id), "default"];
  if (info.outputs === "branches") {
    const n = Math.max(2, Math.min(10, parseInt(node.config.branches, 10) || 2));
    return Array.from({ length: n }, (_, i) => `b${i + 1}`);
  }
  if (node.type === "wait_for_file" && node.config.on_timeout === "failure_path") return ["out", "timeout"];
  return info.outputs;
}
const manyOutputs = (node, types) => !!types && portsOf(node, types).length > 1;
export function nodeSize(node, types) {
  if (!manyOutputs(node, types)) return { w: NODE_W, h: NODE_H };
  return { w: BRANCH_W, h: Math.max(NODE_H, portsOf(node, types).length * ROW_H + 12) };
}
/** Where an output sits, relative to the top left corner of its step: always on the right edge. */
export function portOffset(node, types, port) {
  const ports = portsOf(node, types), { w, h } = nodeSize(node, types);
  const i = Math.max(0, ports.indexOf(port));
  return { x: w, y: h / 2 + (i - (Math.max(1, ports.length) - 1) / 2) * ROW_H };
}

/**
 * Steps saved before M44 (or a step that has just gained branches) can now cover a neighbour. Push the other step right
 * or down until they are apart. Only pairs involving a step with several outputs are touched; returns how many moved.
 */
export function separate(model, types, gapX = 24, gapY = 10) {
  const placed = [], moved = new Set();
  for (const n of [...model.nodes].sort((a, b) => a.x - b.x || a.y - b.y)) {
    const size = nodeSize(n, types);
    for (let again = true; again;) {
      again = false;
      for (const p of placed) {
        const other = nodeSize(p.node, types);
        if (!manyOutputs(n, types) && !manyOutputs(p.node, types)) continue;
        if (!(n.x < p.node.x + other.w + gapX && p.node.x < n.x + size.w + gapX && n.y < p.node.y + other.h + gapY && p.node.y < n.y + size.h + gapY)) continue;
        if (n.x - p.node.x >= other.w / 2) n.x = p.node.x + other.w + gapX; else n.y = p.node.y + other.h + gapY;
        moved.add(n.id); again = true;
      }
    }
    placed.push({ node: n });
  }
  return moved.size;
}

/** M44: steps a Go To can name. The server's validation stays the authority (parallel branches, loop protection). */
export function jumpTargets(model, jumpId) {
  const owners = regions(model);
  const region = (id) => Object.keys(owners).filter((o) => owners[o].has(id)).sort((a, b) => owners[a].size - owners[b].size)[0] || "";
  return model.nodes.filter((n) => n.id !== jumpId && !["start", "catch"].includes(n.type))
    .map((n) => ({ node: n, allowed: region(n.id) === region(jumpId) }));
}

export const hasInput = (node) => node.type !== "start" && node.type !== "catch";

export function portLabel(node, port) {
  if (port === "out") return node.type === "wait_for_file" && node.config.on_timeout === "failure_path" ? "Found" : "";
  if (node.type === "switch") {
    if (port === "default") return "Default";
    const i = (node.config.cases || []).findIndex((x) => x.id === port);
    if (i < 0) return port;
    const value = node.config.cases[i].value;
    return value === "" || value === undefined ? `Case ${i + 1}` : String(value);
  }
  if (node.type === "parallel") return `Branch ${port.slice(1)}`;
  return { true: "True", false: "False", body: "Loop", done: "Done", timeout: "Timeout" }[port] || port;
}

export function uniqueId(model, prefix) {
  let i = 1;
  const used = new Set(model.nodes.map((n) => n.id));
  while (used.has(`${prefix}_${i}`)) i += 1;
  return `${prefix}_${i}`;
}

export function addNode(model, types, type, x, y) {
  const info = types[type];
  if (!info) return { ok: false, reason: "Unknown component" };
  if (type === "file_watcher" && model.nodes.some((n) => n.type === "file_watcher")) return { ok: false, reason: "A workflow has at most one File Watcher" };
  if (type === "start" && model.nodes.some((n) => n.type === "start")) return { ok: false, reason: "A workflow has exactly one Start component" };
  const id = uniqueId(model, type);
  const nth = model.nodes.filter((n) => n.type === type).length + 1;
  const node = { id, type, name: nth > 1 ? `${info.label} ${nth}` : info.label, config: copy(info.defaults), x: Math.round(x), y: Math.round(y) };
  model.nodes.push(node);
  return { ok: true, node };
}

/** M48: a copy of one step (settings, not connections), placed next to the original. Used by the file components. */
export function duplicateNode(model, types, id) {
  const from = getNode(model, id);
  if (!from) return { ok: false, reason: "That step no longer exists" };
  if (from.type === "file_watcher") return { ok: false, reason: "A workflow has at most one File Watcher" };
  const names = new Set(model.nodes.map((n) => n.name));
  let name = `${from.name} copy`;
  for (let i = 2; names.has(name); i += 1) name = `${from.name} copy ${i}`;
  const node = { id: uniqueId(model, from.type), type: from.type, name, config: copy(from.config), x: from.x + 40, y: from.y + nodeSize(from, types).h + 30 };
  model.nodes.push(node);
  return { ok: true, node };
}

export function removeNode(model, id) {
  model.nodes = model.nodes.filter((n) => n.id !== id);
  model.edges = model.edges.filter((e) => e.from !== id && e.to !== id);
  for (const n of model.nodes) {
    if (n.type === "jump" && n.config.target === id) n.config.target = "";
    if (n.type === "catch" && Array.isArray(n.config.nodes)) n.config.nodes = n.config.nodes.filter((x) => x !== id);
  }
}

function reaches(model, from, to) {
  const seen = new Set(), todo = [from];
  while (todo.length) {
    const n = todo.pop();
    if (n === to) return true;
    if (seen.has(n)) continue;
    seen.add(n);
    for (const e of model.edges) if (e.from === n) todo.push(e.to);
  }
  return false;
}

/** Connect an output to a step. An output holds one connection: connecting it again moves the link. */
export function connect(model, types, from, port, to) {
  const a = getNode(model, from), b = getNode(model, to);
  if (!a || !b) return { ok: false, reason: "That step no longer exists" };
  if (from === to) return { ok: false, reason: "A step cannot connect to itself. Use a loop component to repeat steps." };
  if (!portsOf(a, types).includes(port)) return { ok: false, reason: "That step has no such output" };
  if (!hasInput(b)) return { ok: false, reason: `${types[b.type].label} cannot have an incoming connection` };
  if (reaches(model, to, from)) return { ok: false, reason: "That would make a cycle. Use a loop component, or a Jump to go back." };
  const replaced = model.edges.some((e) => e.from === from && e.port === port);
  model.edges = model.edges.filter((e) => !(e.from === from && e.port === port));
  model.edges.push({ from, port, to });
  return { ok: true, replaced };
}

export function removeEdge(model, from, port, to) {
  model.edges = model.edges.filter((e) => !(e.from === from && e.port === port && e.to === to));
}

/** Drop links whose output no longer exists (a removed switch case, fewer branches). */
export function pruneEdges(model, types) {
  model.edges = model.edges.filter((e) => { const a = getNode(model, e.from); return a && portsOf(a, types).includes(e.port); });
}

export const bodyPort = (node) => (LOOP_TYPES.includes(node.type) ? "body" : node.type === "catch" ? "out" : null);

/** {ownerId: Set(member ids)} for every loop and error handler. */
export function regions(model) {
  const out = {};
  for (const owner of model.nodes) {
    const port = bodyPort(owner);
    if (!port) continue;
    const seen = new Set(), todo = model.edges.filter((e) => e.from === owner.id && e.port === port).map((e) => e.to);
    while (todo.length) {
      const n = todo.pop();
      if (seen.has(n) || n === owner.id) continue;
      seen.add(n);
      for (const e of model.edges) if (e.from === n) todo.push(e.to);
    }
    out[owner.id] = seen;
  }
  return out;
}

/** The boundary drawn around each loop body / handler path: rectangles, outer ones first. */
export function regionBoxes(model, types) {
  const all = regions(model);
  const boxes = [];
  for (const [owner, members] of Object.entries(all)) {
    const nodes = model.nodes.filter((n) => members.has(n.id));
    if (!nodes.length) continue;
    const inner = Object.entries(all).filter(([o, m]) => o !== owner && members.has(o) && m.size).length;
    const pad = 18 + inner * 14;
    const minx = Math.min(...nodes.map((n) => n.x)) - pad, miny = Math.min(...nodes.map((n) => n.y)) - pad - 14;
    const maxx = Math.max(...nodes.map((n) => n.x + nodeSize(n, types).w)) + pad, maxy = Math.max(...nodes.map((n) => n.y + nodeSize(n, types).h + 24)) + pad - 18;
    const node = getNode(model, owner);
    boxes.push({ owner, kind: node.type === "catch" ? "handler" : "loop", x: minx, y: miny, w: maxx - minx, h: maxy - miny, depth: inner,
      label: node.type === "catch" ? `Error handler: ${node.name}` : `Loop body: ${node.name}` });
  }
  return boxes.sort((a, b) => b.depth - a.depth);
}

export function edgeKind(model, edge) {
  const a = getNode(model, edge.from), b = getNode(model, edge.to);
  if (b && b.type === "terminate") return "terminate";
  if (!a) return "normal";
  if (a.type === "decision" || a.type === "file_exists") return edge.port === "true" ? "true" : "false";
  if (a.type === "wait_for_file" && edge.port === "timeout") return "error";
  if (a.type === "switch") return edge.port === "default" ? "default" : "case";
  if (a.type === "parallel") return "parallel";
  if (a.type === "catch" || a.type === "throw_error") return "error";
  if (edge.port === "body") return "body";
  if (edge.port === "done") return "done";
  return "normal";
}

/** Left-to-right layers following the links; loop bodies and handlers sit below. */
export function autoLayout(model, types) {
  const members = regions(model);
  const depthOf = (id) => Object.values(members).filter((m) => m.has(id)).length;
  const column = {};
  const visit = (id, col, guard) => {
    if (guard.has(id) || (column[id] !== undefined && column[id] >= col)) return;
    column[id] = col;
    guard.add(id);
    for (const e of model.edges) if (e.from === id) visit(e.to, col + 1, guard);
    guard.delete(id);
  };
  const targets = new Set(model.edges.map((e) => e.to));
  for (const n of model.nodes) if (!targets.has(n.id)) visit(n.id, 0, new Set());
  // column by column, each cell filled from top to bottom in the order of the outputs that lead to it
  const columns = [];
  for (const n of model.nodes) (columns[column[n.id] || 0] = columns[column[n.id] || 0] || []).push(n);
  const done = new Set();
  const from = (n) => {
    const e = model.edges.find((x) => x.to === n.id && done.has(x.from));
    if (!e) return [Infinity, 0];
    const a = getNode(model, e.from);
    return [a.y, types ? portsOf(a, types).indexOf(e.port) : 0];
  };
  let x = 40;
  for (const list of columns) {
    if (!list) continue;
    const keyed = list.map((n, i) => [from(n), i, n]).sort((a, b) => (a[0][0] - b[0][0]) || (a[0][1] - b[0][1]) || a[1] - b[1]);
    const next = {};
    let widest = NODE_W;
    for (const [, , n] of keyed) {
      const row = depthOf(n.id) + (n.type === "catch" ? 2 : 0), size = nodeSize(n, types);
      n.x = x;
      n.y = next[row] === undefined ? 60 + row * 220 : next[row];
      next[row] = n.y + size.h + 48;
      widest = Math.max(widest, size.w);
    }
    for (const n of list) done.add(n.id);
    x += widest + 56;
  }
  if (types) separate(model, types);
}

export function summary(node, model, types) {
  const c = node.config || {};
  const name = (id) => (getNode(model, id) || {}).name || "?";
  switch (node.type) {
    case "decision": return c.condition || "no condition";
    case "switch": return c.expression || "no expression";
    case "parallel": return `${portsOf(node, types).length} branches · ${c.failure_policy === "wait_all" ? "wait all" : "fail fast"}`;
    case "merge": return c.policy === "any" ? "continue on first branch" : "wait for all branches";
    case "wait": return `${c.duration || "?"} ${c.unit || "seconds"}`;
    case "jump": return c.target ? `to ${name(c.target)}` : "no target";
    case "terminate": return `status: ${c.status}`;
    case "for_each": return `${c.source === "files" ? c.pattern || "files" : c.source === "records" ? c.path || "records" : c.source === "tables" ? "tables" : c.source === "list" ? `${(c.items || []).length} items` : c.collection || "no collection"} · ${c.mode}`;
    case "while": case "until": return c.condition || "no condition";
    case "throw_error": return c.code || "no code";
    case "catch": return c.scope === "nodes" ? `${(c.nodes || []).length} step(s)` : "whole workflow";
    case "set_variable": return (c.assignments || []).map((a) => a.name).filter(Boolean).join(", ") || "nothing set";
    case "call_workflow": return c.workflow_id ? `${c.wait === false ? "starts" : "calls"} ${c.workflow_name || "a workflow"}` : "no workflow";
    case "run_session": return c.session_id ? c.session_name || "session selected" : "no session";
    default: return isFileStep(node.type) ? fileSummary(node) : isTask(node.type) ? taskSummary(node) : (types[node.type] || {}).label || node.type;
  }
}

export function issuesByNode(check) {
  const out = {};
  for (const [level, list] of [["error", (check || {}).errors], ["warning", (check || {}).warnings]]) {
    for (const i of list || []) if (i.node) (out[i.node] = out[i.node] || []).push({ ...i, level });
  }
  return out;
}

/** Renaming a variable or parameter in the workflow settings keeps names unique and valid. */
export function declarationProblem(model, list, index, name) {
  if (!/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(name)) return "Use letters, digits and underscores, not starting with a digit";
  const all = [...model.parameters.map((p, i) => ["parameters", i, p.name]), ...model.variables.map((v, i) => ["variables", i, v.name])];
  if (all.some(([l, i, n]) => n === name && !(l === list && i === index))) return "That name is already used";
  if (["execution_id", "RUN_START", "RUN_DATE", "error_code", "error_message", "error_node", "error_details"].includes(name)) return "That name is reserved";
  return null;
}
