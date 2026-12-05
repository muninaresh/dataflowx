// M28 Data Lineage page: the left-to-right SVG graph (mapping style). Pan (drag), zoom (wheel / buttons), fit, expand / collapse a card,
// port-level highlighting. It only draws what lineage_logic computed; it never changes the lineage.
import { s } from "./ui.js";
import { lookOf } from "./node_icons.js";
import { iconPath } from "./components.js";
import { GEO, layout, anchor, edgePath, fitView, zoomAt, clampZoom, indexLineage, highlightFor, highlightNode, portKey, kindLabel } from "./lineage_logic.js";

const STATUS_COLOR = { resolved: "#16A34A", partial: "#B45309", unresolved: "#DC2626" };
const trunc = (t, n) => { const v = String(t == null ? "" : t); return v.length > n ? `${v.slice(0, n - 1)}…` : v; };

/**
 * createGraph(host, lin, { onSelect(sel), onOpenDesigner(nodeId) }) → controller.
 * sel is { kind: "node", node } or { kind: "port", node, port } or null.
 */
export function createGraph(host, lin, { onSelect = () => {}, onOpenDesigner = () => {}, showContext = true } = {}) {
  const ix = indexLineage(lin);
  const state = { view: { k: 1, tx: 0, ty: 0 }, expanded: new Set(), showContext, sel: null, hl: null, lay: null, drag: null, fitted: false };
  const svg = s("svg", { class: "lg-canvas", tabindex: "0", role: "img", "aria-label": "Column lineage graph" });
  const defs = s("defs", {}, s("marker", { id: "lg-arrow", viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto" }, s("path", { d: "M0 0L8 4L0 8z", class: "lg-arrowhead" })));
  const gView = s("g", {}), gEdges = s("g", {}), gNodes = s("g", {});
  gView.appendChild(gEdges); gView.appendChild(gNodes); svg.appendChild(defs); svg.appendChild(gView);
  host.appendChild(svg);

  const size = () => { const r = svg.getBoundingClientRect(); return { w: r.width || 900, h: r.height || 520 }; };
  const applyView = () => gView.setAttribute("transform", `translate(${state.view.tx} ${state.view.ty}) scale(${state.view.k})`);

  function draw() {
    state.lay = layout(lin, { expanded: state.expanded, showContext: state.showContext });
    gEdges.replaceChildren(); gNodes.replaceChildren();
    const hl = state.hl;
    for (const e of lin.edges || []) {
      if (!state.showContext && e.context) continue;
      const a = state.lay.nodes.get(e.from_node), b = state.lay.nodes.get(e.to_node);
      if (!a || !b) continue;
      const on = hl ? hl.edges.has(e.id) : false;
      const cls = `lg-edge${e.context ? " context" : ""}${on ? " hl" : hl ? " dim" : ""}`;
      gEdges.appendChild(s("path", { class: cls, d: edgePath(anchor(a, e.from_port, "out"), anchor(b, e.to_port, "in")), "marker-end": "url(#lg-arrow)", "data-edge": e.id, "data-role": e.role }, s("title", {}, e.context ? `context: ${e.label || e.role}` : e.label || "value")));
    }
    for (const g of state.lay.nodes.values()) gNodes.appendChild(drawNode(g, hl));
    applyView();
  }

  function drawNode(g, hl) {
    const n = g.node, [color, ic] = lookOf(n.type === "unresolved" ? "flow" : n.kind === "target" ? "target" : n.kind === "source" || n.kind === "sql" || n.kind === "table" || n.kind === "lookup_source" ? "source" : n.type, {});
    const dim = hl && !hl.nodes.has(n.id);
    const isSel = state.sel && state.sel.node === n.id;
    const grp = s("g", { class: `lg-node st-${n.status || "resolved"} k-${n.kind}${n.context_only ? " context" : ""}${isSel ? " selected" : ""}${dim ? " dim" : ""}`, transform: `translate(${g.x} ${g.y})`, "data-node": n.id, "data-kind": n.kind, "data-type": n.type });
    grp.appendChild(s("rect", { class: "lg-card", width: g.w, height: g.h, rx: 8 }));
    grp.appendChild(s("rect", { class: "lg-head", width: g.w, height: GEO.HEAD, rx: 8, fill: color }));
    grp.appendChild(s("rect", { class: "lg-headfill", y: GEO.HEAD - 8, width: g.w, height: 8, fill: color }));
    grp.appendChild(s("g", { transform: "translate(8 8) scale(.75)", class: "lg-icon" }, s("path", { d: iconPath(ic), fill: "none", stroke: "#fff", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round" })));
    grp.appendChild(s("text", { class: "lg-title", x: 32, y: 15 }, trunc(n.name, 24)));
    grp.appendChild(s("text", { class: "lg-sub", x: 32, y: 28 }, trunc(n.type_label || n.type, 30)));
    grp.appendChild(s("circle", { class: "lg-status", cx: g.w - 14, cy: 17, r: 5, fill: STATUS_COLOR[n.status] || STATUS_COLOR.resolved }, s("title", {}, n.status || "resolved")));
    for (const r of g.rows) {
      const p = r.port, key = portKey(n.id, p.id);
      const pOn = hl && hl.ports.has(key);
      const row = s("g", { class: `lg-port d-${p.dir} st-${p.status || "resolved"}${p.selected ? " target" : ""}${pOn ? " hl" : hl ? " dim" : ""}${p.on_value_path ? " onpath" : ""}`, "data-port": p.id, "data-node": n.id, transform: `translate(0 ${r.y - GEO.ROW / 2})` });
      row.appendChild(s("rect", { class: "lg-rowbg", width: g.w - 2, x: 1, height: GEO.ROW }));
      row.appendChild(s("circle", { class: "lg-dot", cx: p.dir === "out" ? g.w : 0, cy: GEO.ROW / 2, r: 4 }));
      row.appendChild(s("text", { class: "lg-pname", x: 12, y: 15 }, `${p.dir === "in" ? "← " : ""}${trunc(p.name, 22)}`));
      const dt = p.dir === "out" ? [p.datatype, p.kind && p.kind !== "source" ? kindLabel(p.kind) : null].filter(Boolean).join(" · ") : p.datatype || "";
      if (dt) row.appendChild(s("text", { class: "lg-ptype", x: g.w - 10, y: 15, "text-anchor": "end" }, trunc(dt, 22)));
      grp.appendChild(row);
    }
    if (g.hidden > 0 || g.expanded) {
      const t = s("g", { class: "lg-toggle", "data-toggle": n.id, transform: `translate(0 ${g.h - GEO.ROW})` }, s("rect", { width: g.w, height: GEO.ROW, class: "lg-togglebg" }),
        s("text", { x: g.w / 2, y: 15, "text-anchor": "middle" }, g.expanded ? "Collapse" : `+ ${g.hidden} more column${g.hidden === 1 ? "" : "s"} (expand)`));
      grp.appendChild(t);
    }
    return grp;
  }

  function setSelection(sel, notify = true) {
    state.sel = sel;
    state.hl = !sel ? null : sel.kind === "port" ? highlightFor(ix, lin, sel.node, sel.port) : highlightNode(lin, sel.node);
    draw();
    if (notify) onSelect(sel);
  }

  const fit = () => { const { w, h } = size(); state.view = fitView(state.lay || layout(lin, { showContext: state.showContext }), w, h); applyView(); };
  const zoomBy = (f) => { const { w, h } = size(); state.view = zoomAt(state.view, f, w / 2, h / 2); applyView(); };

  // ---- interaction ----
  const up = (el, test) => { for (let e = el; e && e !== svg; e = e.parentNode) if (e.getAttribute && test(e)) return e; return null; };
  const attr = (e, k) => (e && e.getAttribute ? e.getAttribute(k) : null);
  svg.addEventListener("click", (ev) => {
    if (state.drag && state.drag.moved) return;
    const tog = up(ev.target, (e) => e.getAttribute("data-toggle"));
    if (tog) { const id = tog.getAttribute("data-toggle"); if (state.expanded.has(id)) state.expanded.delete(id); else state.expanded.add(id); draw(); return; }
    const port = up(ev.target, (e) => e.getAttribute("data-port") && e.getAttribute("data-node"));
    if (port) { setSelection({ kind: "port", node: port.getAttribute("data-node"), port: port.getAttribute("data-port") }); return; }
    const node = up(ev.target, (e) => e.getAttribute("data-node") && !e.getAttribute("data-port"));
    if (node) { setSelection({ kind: "node", node: node.getAttribute("data-node") }); return; }
    if (state.sel) setSelection(null);
  });
  svg.addEventListener("dblclick", (ev) => {
    const node = up(ev.target, (e) => e.getAttribute("data-node") && !e.getAttribute("data-port"));
    if (node) onOpenDesigner(node.getAttribute("data-node"));
  });
  svg.addEventListener("mousedown", (ev) => {
    if (up(ev.target, (e) => e.getAttribute("data-node"))) return;       // dragging starts on the background only
    state.drag = { x: ev.clientX, y: ev.clientY, tx: state.view.tx, ty: state.view.ty, moved: false };
  });
  const onMove = (ev) => {
    const d = state.drag; if (!d) return;
    const dx = ev.clientX - d.x, dy = ev.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
    state.view = { ...state.view, tx: d.tx + dx, ty: d.ty + dy }; applyView();
  };
  const onUp = () => { if (state.drag) { const moved = state.drag.moved; state.drag = moved ? { moved: true } : null; if (moved) setTimeout(() => { state.drag = null; }, 0); } };
  document.addEventListener("mousemove", onMove); document.addEventListener("mouseup", onUp);
  svg.addEventListener("wheel", (ev) => {
    if (ev.preventDefault) ev.preventDefault();
    const r = svg.getBoundingClientRect();
    state.view = zoomAt(state.view, ev.deltaY < 0 ? 1.12 : 1 / 1.12, ev.clientX - r.left, ev.clientY - r.top); applyView();
  });
  svg.addEventListener("keydown", (ev) => {
    if (ev.key === "+" || ev.key === "=") zoomBy(1.15); else if (ev.key === "-") zoomBy(1 / 1.15); else if (ev.key === "0") fit(); else if (ev.key === "Escape") setSelection(null);
  });

  draw(); fit();
  return {
    svg, fit, zoomIn: () => zoomBy(1.2), zoomOut: () => zoomBy(1 / 1.2), reset: () => { state.view = { k: 1, tx: GEO.MARGIN, ty: GEO.MARGIN }; applyView(); },
    select: (sel, notify = false) => setSelection(sel, notify), selection: () => state.sel,
    setContext: (on) => { state.showContext = !!on; draw(); fit(); },
    expandAll: () => { for (const n of lin.nodes) state.expanded.add(n.id); draw(); fit(); },
    collapseAll: () => { state.expanded.clear(); draw(); fit(); },
    zoom: () => state.view.k, view: () => ({ ...state.view }), state,
    destroy: () => { document.removeEventListener("mousemove", onMove); document.removeEventListener("mouseup", onUp); svg.remove(); },
    clampZoom,
  };
}
