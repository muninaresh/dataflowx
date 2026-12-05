// M28 Data Lineage page: the pure logic (no DOM). Everything here works on the lineage object the server returns
// (POST /mappings/{id}/lineage): nodes with ports, edges between ports, steps, source_columns, problems.

export const STATUS_LABEL = { resolved: "Resolved", partial: "Partially resolved", unresolved: "Unresolved" };
export const KIND_LABEL = {
  direct: "Direct", renamed: "Renamed", derived: "Derived", calculated: "Calculated", conditional: "Conditional", aggregated: "Aggregated",
  lookup: "Lookup-derived", joined: "Joined", constant: "Constant", system: "System value", parameter: "Parameter", source: "Source column",
  generated: "Generated", window: "Window", filter: "Filtered", unresolved: "Unresolved",
};
export const kindLabel = (k) => KIND_LABEL[k] || (k ? k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, " ") : "");

export const ROLE_TEXT = { value: "value", condition: "filter condition", group: "group by", join: "join condition", lookup_condition: "lookup condition", partition: "partition by", order: "order by", key: "key", exists: "existence condition", validation: "validation rule", pivot_key: "pivot key", route: "routing condition" };

export const portKey = (node, port) => `${node}|${port}`;

/** Look-ups used by every other function. */
export function indexLineage(lin) {
  const nodes = new Map(), ports = new Map(), into = new Map(), outof = new Map();
  for (const n of lin.nodes || []) {
    nodes.set(n.id, n);
    for (const p of n.ports || []) ports.set(portKey(n.id, p.id), { node: n, port: p });
  }
  for (const e of lin.edges || []) {
    const to = portKey(e.to_node, e.to_port), from = portKey(e.from_node, e.from_port);
    if (!into.has(to)) into.set(to, []);
    into.get(to).push(e);
    if (!outof.has(from)) outof.set(from, []);
    outof.get(from).push(e);
  }
  return { nodes, ports, into, outof };
}

/** Everything a port is computed from (value and context dependencies), as a Set of port keys, the start included. */
export function upstreamOf(ix, node, port) {
  const seen = new Set(), stack = [portKey(node, port)];
  while (stack.length) {
    const key = stack.pop();
    if (seen.has(key)) continue;
    seen.add(key);
    const hit = ix.ports.get(key);
    if (!hit) continue;
    if (hit.port.dir === "out") {
      for (const d of hit.port.deps || []) stack.push(portKey(hit.node.id, d.port));
    } else {
      for (const e of ix.into.get(key) || []) stack.push(portKey(e.from_node, e.from_port));
    }
  }
  return seen;
}

/** Everything that is computed from a port, as a Set of port keys, the start included. */
export function downstreamOf(ix, node, port) {
  const seen = new Set(), stack = [portKey(node, port)];
  while (stack.length) {
    const key = stack.pop();
    if (seen.has(key)) continue;
    seen.add(key);
    const hit = ix.ports.get(key);
    if (!hit) continue;
    if (hit.port.dir === "out") {
      for (const e of ix.outof.get(key) || []) stack.push(portKey(e.to_node, e.to_port));
    } else {
      for (const p of hit.node.ports || []) if (p.dir === "out" && (p.deps || []).some((d) => d.port === hit.port.id)) stack.push(portKey(hit.node.id, p.id));
    }
  }
  return seen;
}

/** The highlight for a selected port: its whole path (up and down), plus the edges that connect those ports. */
export function highlightFor(ix, lin, node, port) {
  if (!node) return { ports: new Set(), nodes: new Set(), edges: new Set() };
  const ports = new Set([...upstreamOf(ix, node, port), ...downstreamOf(ix, node, port)]);
  const nodes = new Set([...ports].map((k) => k.split("|")[0]));
  const edges = new Set();
  for (const e of lin.edges || []) if (ports.has(portKey(e.from_node, e.from_port)) && ports.has(portKey(e.to_node, e.to_port))) edges.add(e.id);
  return { ports, nodes, edges };
}

/** Highlight for a selected node: it, its direct neighbours and the edges between. */
export function highlightNode(lin, nodeId) {
  const nodes = new Set([nodeId]), edges = new Set();
  for (const e of lin.edges || []) if (e.from_node === nodeId || e.to_node === nodeId) { edges.add(e.id); nodes.add(e.from_node); nodes.add(e.to_node); }
  return { ports: new Set(), nodes, edges };
}

// ---------- layout ----------
export const GEO = { W: 224, HEAD: 34, ROW: 22, PAD: 8, GAPX: 60, GAPY: 28, MARGIN: 24, MAXROWS: 14 };

/** Ports shown on a card: collapsed → only what is on the value path (and context when shown); expanded → all. */
export function visiblePorts(node, { expanded = false, used = null } = {}) {
  const all = node.ports || [];
  if (expanded) return all;
  const keep = all.filter((p) => p.on_value_path || (used && used.has(p.id)));
  return keep.length ? keep : all.filter((p) => p.selected).concat(all.slice(0, 1)).slice(0, 2);
}

/** Left-to-right layout: one column per layer, cards stacked in a column. Returns {nodes: Map(id → {x,y,w,h,rows:[{port,y}]}), width, height}. */
export function layout(lin, { expanded = new Set(), showContext = true } = {}) {
  const G = GEO;
  const nodes = (lin.nodes || []).filter((n) => showContext || !n.context_only);
  const byLayer = new Map();
  for (const n of nodes) { const l = n.layer || 0; if (!byLayer.has(l)) byLayer.set(l, []); byLayer.get(l).push(n); }
  const layers = [...byLayer.keys()].sort((a, b) => a - b);
  const out = new Map();
  const usedBy = new Map();                         // node id → ids of its ports that a visible edge touches
  const touch = (n, p) => { if (!usedBy.has(n)) usedBy.set(n, new Set()); usedBy.get(n).add(p); };
  for (const e of lin.edges || []) if (showContext || !e.context) { touch(e.from_node, e.from_port); touch(e.to_node, e.to_port); }
  let height = 0;
  const colH = [];
  const geo = (n) => {
    const isExp = expanded.has(n.id);
    let ports = visiblePorts(n, { expanded: isExp, used: usedBy.get(n.id) });
    const hidden = Math.max(0, (n.ports || []).length - ports.length);
    const cap = isExp ? ports.length : Math.min(ports.length, G.MAXROWS);
    const more = ports.length - cap;
    ports = ports.slice(0, cap);
    const rows = ports.map((p, i) => ({ port: p, y: G.HEAD + G.PAD / 2 + i * G.ROW + G.ROW / 2 }));
    const h = G.HEAD + G.PAD + Math.max(1, rows.length) * G.ROW + (hidden + more > 0 ? G.ROW : 0);
    return { id: n.id, node: n, w: G.W, h, rows, hidden: hidden + more, expanded: isExp };
  };
  layers.forEach((l) => {
    const col = byLayer.get(l).map(geo);
    let y = G.MARGIN;
    for (const c of col) { c.x = G.MARGIN + layers.indexOf(l) * (G.W + G.GAPX); c.y = y; y += c.h + G.GAPY; out.set(c.id, c); }
    colH.push(y - G.GAPY + G.MARGIN);
  });
  // centre every column against the tallest one so edges stay readable
  height = Math.max(0, ...colH);
  layers.forEach((l, i) => {
    const cards = byLayer.get(l).map((n) => out.get(n.id));
    const used = cards.length ? cards[cards.length - 1].y + cards[cards.length - 1].h + G.MARGIN : 0;
    const shift = Math.max(0, Math.round((height - used) / 2));
    for (const c of cards) c.y += shift;
  });
  return { nodes: out, width: G.MARGIN * 2 + layers.length * G.W + Math.max(0, layers.length - 1) * G.GAPX, height };
}

/** Where an edge attaches: the row of the port when that row is visible, otherwise the header of its card. */
export function anchor(geoNode, portId, side) {
  const row = geoNode.rows.find((r) => r.port.id === portId);
  const y = geoNode.y + (row ? row.y : GEO.HEAD / 2);
  return { x: geoNode.x + (side === "out" ? geoNode.w : 0), y };
}

export function edgePath(a, b) {
  const dx = Math.max(30, (b.x - a.x) / 2);
  return `M${a.x} ${a.y}C${a.x + dx} ${a.y} ${b.x - dx} ${b.y} ${b.x} ${b.y}`;
}

export function fitView(layoutResult, viewW, viewH, maxK = 1) {
  const w = Math.max(1, layoutResult.width), h = Math.max(1, layoutResult.height);
  const k = Math.min(maxK, Math.max(0.15, Math.min((viewW - 20) / w, (viewH - 20) / h)));
  return { k, tx: Math.round((viewW - w * k) / 2), ty: Math.max(10, Math.round((viewH - h * k) / 2)) };
}

export const clampZoom = (k) => Math.min(2.5, Math.max(0.15, k));

/** Zoom about a point of the viewport (px) keeping the point under the cursor fixed. */
export function zoomAt(view, factor, cx, cy) {
  const k = clampZoom(view.k * factor), r = k / view.k;
  return { k, tx: cx - (cx - view.tx) * r, ty: cy - (cy - view.ty) * r };
}

// ---------- expressions ----------
const WORD = /^\$?[A-Za-z_][A-Za-z0-9_]*/;
const KW = new Set(["AND", "OR", "NOT", "IS", "NULL", "TRUE", "FALSE", "CASE", "WHEN", "THEN", "ELSE", "END", "IN", "LIKE", "BETWEEN"]);

/** Display tokens for an expression, as the server's expr_deps.tokens (kinds: ws field param func str num kw op). Never fails. */
export function tokenize(text) {
  const src = String(text == null ? "" : text), res = [];
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    if (/\s/.test(c)) { let j = i; while (j < src.length && /\s/.test(src[j])) j++; res.push({ t: "ws", v: src.slice(i, j) }); i = j; }
    else if (c === "'") {
      let j = i + 1;
      while (j < src.length) { if (src[j] === "'") { if (src[j + 1] === "'") { j += 2; continue; } j++; break; } j++; }
      res.push({ t: "str", v: src.slice(i, j) }); i = j;
    } else if (/[0-9]/.test(c)) { let j = i; while (j < src.length && /[0-9.]/.test(src[j])) j++; res.push({ t: "num", v: src.slice(i, j) }); i = j; }
    else if (/[A-Za-z_$]/.test(c)) {
      const w = WORD.exec(src.slice(i)); const word = w ? w[0] : c; const j = i + word.length;
      const rest = src.slice(j).trimStart();
      const t = word[0] === "$" ? "param" : rest[0] === "(" ? "func" : KW.has(word.toUpperCase()) ? "kw" : "field";
      res.push({ t, v: word }); i = j;
    } else { const two = src.slice(i, i + 2); const n = ["||", "<=", ">=", "<>", "!="].includes(two) ? 2 : 1; res.push({ t: "op", v: src.slice(i, i + n) }); i += n; }
  }
  return res;
}

/** Tokens plus a flag on the ones that are inputs of the selected port (so the page can highlight dependencies). */
export function highlightExpression(text, depNames = []) {
  const names = new Set(depNames.map((d) => String(d).toLowerCase()));
  return tokenize(text).map((tk) => ({ ...tk, dep: (tk.t === "field" || tk.t === "param") && names.has(tk.v.replace(/^\$/, "").toLowerCase()) }));
}

/** The column names (the part after the last ":" of "i:port:COL") of the value and context dependencies of an output port. */
export function depColumns(port) {
  const col = (id) => String(id).split(":").slice(2).join(":");
  const value = [], context = [];
  for (const d of port.deps || []) (d.role === "value" ? value : context).push({ column: col(d.port), port: d.port, role: d.role });
  return { value, context };
}

// ---------- detailed table ----------
export const DETAIL_COLUMNS = ["Step", "Instance", "Type", "Input", "Output", "Expression / condition", "Upstream", "Source / target"];

/** Rows of the Detailed Lineage view, in the server's step order (target first → source last, or reversed). */
export function detailRows(lin, { context = true, order = "target-first", query = "" } = {}) {
  let rows = (lin.steps || []).filter((s) => context || !s.context).map((s) => ({
    step: s.step, node: s.node, instance: s.node_name || s.node, type: s.type_label || s.type, nodeKind: s.node_kind,
    input: (s.inputs || []).map((i) => (typeof i === "string" ? i : i.column || i.name || i.port || "")).filter(Boolean).join(", "),
    output: s.output, kind: s.kind, expression: s.expression || s.condition || "", upstream: (s.upstream || []).map((u) => (typeof u === "string" ? u : u.node_name || u.node || "")).filter(Boolean).join(", "),
    info: s.info || "", datatype: s.datatype, status: s.status, context: !!s.context, port: s.port, assumed: s.assumed || "", unresolved: s.unresolved || "",
  }));
  if (order === "source-first") rows = rows.slice().reverse();
  const q = String(query || "").trim().toLowerCase();
  if (q) rows = rows.filter((r) => [r.instance, r.type, r.input, r.output, r.expression, r.info, r.kind].join(" ").toLowerCase().includes(q));
  return rows;
}

/** The detailed rows as CSV text (for the export button). */
export function detailCsv(rows) {
  const esc = (v) => { const s = String(v == null ? "" : v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  const head = ["Step", "Instance", "Type", "Input", "Output", "Kind", "Expression / condition", "Upstream", "Source / target", "Status"];
  return [head, ...rows.map((r) => [r.step, r.instance, r.type, r.input, r.output, kindLabel(r.kind), r.expression, r.upstream, r.info, r.status])].map((r) => r.map(esc).join(",")).join("\n");
}

// ---------- selection panel ----------
/** Folders are shown with their hierarchy (indented by depth); `places` come from /lineage/catalog. */
export function folderOptions(places, q = "") {
  const s = String(q || "").trim().toLowerCase();
  return (places || []).filter((p) => !s || (p.path || p.name || "").toLowerCase().includes(s))
    .map((p) => ({ key: p.key, label: `${"  ".repeat(p.depth || 0)}${p.depth ? "↳ " : ""}${p.name}`, title: p.path || p.name, count: (p.mappings || []).length, place: p }));
}

export function columnOptions(target, q = "") {
  const s = String(q || "").trim().toLowerCase();
  return ((target && target.columns) || []).filter((c) => !s || c.name.toLowerCase().includes(s) || String(c.datatype || "").toLowerCase().includes(s));
}

/** Submit validation: the first problem to tell the user about, or null. */
export function validateSelection(sel) {
  if (!sel.folder) return "Choose a folder.";
  if (!sel.mapping) return "Choose a mapping.";
  if (!sel.target) return "Choose a target instance.";
  if (!sel.column) return "Choose a target column.";
  return null;
}

/** Short summary numbers for the Summary panel. */
export function summarize(lin) {
  const st = lin.stats || {};
  const sources = (lin.source_columns || []).filter((c) => !c.context);
  const kinds = {};
  for (const n of lin.nodes || []) for (const p of n.ports || []) if (p.on_value_path && p.dir === "out") kinds[p.kind] = (kinds[p.kind] || 0) + 1;
  return {
    status: lin.status, transformations: (lin.nodes || []).filter((n) => n.kind === "transformation" && !n.context_only).length, sources: sources.length,
    steps: (lin.steps || []).filter((s) => !s.context).length, depth: st.layers || 0, problems: (lin.problems || []).length, assumptions: (lin.assumptions || []).length, kinds,
  };
}
