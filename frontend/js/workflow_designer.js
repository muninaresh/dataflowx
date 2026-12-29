// M41: the Workflow Designer: component palette (left), canvas (top), properties / workflow / validation / run panel (bottom).
import { h, s, mount, toast, fmtTime, fmtDuration } from "./ui.js";
import { get, post, put, ApiError, loadPermissions, can } from "./api.js";
import { confirmDelete } from "./delete_ui.js";
import { icon, tabBar } from "./components.js";
import { SPLIT, clampRatio, ratioFromPointer, loadRatio, saveRatio } from "./layout.js";
import * as W from "./workflow_model.js";
import { workflowIcon, workflowLook } from "./workflow_icons.js";
import { runBadge, runState, isOpen } from "./run_status.js";
import { nodeProperties, workflowSettings } from "./workflow_props.js";
import { openWorkflowPicker, openSessionPicker } from "./workflow_picker.js";
import { isTask, presetTask } from "./task_ui.js";
import { taskTable } from "./task_monitor.js";

const DRAG_TYPE = "application/x-dataflowx-workflow";
const Wd = W.NODE_W, Ht = W.NODE_H;
const clip = (t, n) => (String(t).length > n ? `${String(t).slice(0, n - 1)}…` : String(t));
const closest = (el, cls) => { for (let e = el; e; e = e.parentNode) if (e.classList && e.classList.contains(cls)) return e; return null; };

export async function workflowPage(root, routeParams) {
  const id = Array.isArray(routeParams) ? routeParams[0] : routeParams;
  const linkedRun = Array.isArray(routeParams) ? routeParams[1] : undefined;      // M43: opened from Run history
  await loadPermissions();
  const [data, catalogue] = await Promise.all([get(`/workflows/${id}`), get("/workflow-components")]);
  const types = W.byType(catalogue);
  let sessions = [], connections = [], workflows = null, versions = [];      // workflows stays null if the list cannot be read
  let environments = null;                                                    // script task environments (M47)
  try { environments = (await get("/task-environments")).environments || []; } catch { /* an older server, or no right to read them */ }
  try { workflows = (await get(`/projects/${data.project_id}/workflows`)).filter((w) => w.id !== data.id && w.published_version); } catch { /* none to call */ }
  try { versions = await get(`/workflows/${id}/versions`); } catch { versions = []; }
  try { sessions = await get(`/projects/${data.project_id}/sessions`); } catch { sessions = null; }
  let fileConnections = [];                                                    // M48: locations the file components may name
  try {
    const all = await get(`/connections?workspace_id=${data.workspace_id}`);
    connections = all.filter((c) => c.type !== "file").map((c) => c.name);
    fileConnections = all.filter((c) => c.type === "file").map((c) => c.name);
  } catch { /* viewers may not list connections */ }

  const st = { model: W.fromSpec(data.spec), rev: data.revision, dirty: false, sel: null, tab: "node", check: null, busy: false, drag: null,
    search: "", collapsed: new Set(), run: null, events: [], tasks: [], runs: null, runParams: {}, runVersion: "", published: data.published_version || null, viewing: null, ratio: loadRatio() };
  const view = { tx: 20, ty: 20, k: 1 };
  W.separate(st.model, types);       // M44: steps grew; open older layouts without overlaps (saved only if the workflow is saved)
  let disposed = false, pollTimer = null;
  const listHref = `#/project/${data.project_id}/workflows${data.folder_id ? `/${data.folder_id}` : ""}`;

  // ---------- canvas ----------
  const svg = s("svg", { class: "canvas wf-canvas", tabindex: "0", "data-role": "workflow-canvas" });
  const gView = s("g", {}), gRegions = s("g", {}), gEdges = s("g", {}), gNodes = s("g", {}), gTemp = s("g", {});
  for (const g of [gRegions, gEdges, gNodes, gTemp]) gView.appendChild(g);
  svg.appendChild(gView);
  svg.appendChild(s("defs", {}, s("marker", { id: "wf-goto-arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
    s("path", { class: "wf-arrow", d: "M0 0L10 5L0 10z" }))));

  const applyView = () => gView.setAttribute("transform", `translate(${view.tx} ${view.ty}) scale(${view.k})`);
  const toCanvas = (cx, cy) => { const r = svg.getBoundingClientRect(); return { x: (cx - r.left - view.tx) / view.k, y: (cy - r.top - view.ty) / view.k }; };
  const widthOf = (n) => W.nodeSize(n, types).w, heightOf = (n) => W.nodeSize(n, types).h;
  // The flow reads left to right: the input is on the left and every output is on the right (M44).
  const portOut = (n, port) => { const at = W.portOffset(n, types, port); return { x: n.x + at.x, y: n.y + at.y }; };
  const portIn = (n) => ({ x: n.x, y: n.y + heightOf(n) / 2 });
  const curve = (p, q) => {
    const d = Math.max(36, Math.min(160, Math.hypot(q.x - p.x, q.y - p.y) / 2.5));
    return `M ${p.x} ${p.y} C ${p.x + d} ${p.y}, ${q.x - d} ${q.y}, ${q.x} ${q.y}`;
  };
  // M44: a Go To is drawn as a connection to its target. It is derived from config.target (what the engine follows), so it cannot be duplicated or go stale.
  const gotoPath = (a, b) => {
    const p = { x: a.x + widthOf(a), y: a.y + heightOf(a) / 2 }, q = portIn(b);
    if (q.x > p.x + 20) return curve(p, q);
    const top = Math.min(a.y, b.y) - 70;                        // going back: arc over the steps in between
    return `M ${p.x} ${p.y} C ${p.x + 90} ${top}, ${q.x - 90} ${top}, ${q.x} ${q.y}`;
  };

  const statusOf = (nodeId) => st.run && st.run.result && st.run.result.nodes && st.run.result.nodes[nodeId];

  function renderCanvas() {
    gRegions.replaceChildren(); gEdges.replaceChildren(); gNodes.replaceChildren();
    for (const box of W.regionBoxes(st.model, types)) {
      gRegions.appendChild(s("g", { class: `wf-region ${box.kind}`, "data-region": box.owner },
        s("rect", { x: box.x, y: box.y, width: box.w, height: box.h, rx: 14 }),
        s("text", { x: box.x + 10, y: box.y + 15 }, box.label)));
    }
    for (const e of st.model.edges) {
      const a = W.getNode(st.model, e.from), b = W.getNode(st.model, e.to);
      if (!a || !b) continue;
      const d = curve(portOut(a, e.port), portIn(b));
      const selected = st.sel && st.sel.kind === "edge" && st.sel.from === e.from && st.sel.port === e.port && st.sel.to === e.to;
      gEdges.appendChild(s("path", { class: `wf-edge ${W.edgeKind(st.model, e)}${selected ? " selected" : ""}`, d }));
      gEdges.appendChild(s("path", { class: "edge-hit", d, "data-from": e.from, "data-from-port": e.port, "data-to": e.to }));
    }
    for (const n of st.model.nodes) {
      if (n.type === "jump") {
        const to = W.getNode(st.model, n.config.target);
        if (to && to.id !== n.id) gEdges.appendChild(s("path", { class: "wf-edge goto", "data-ref": `${n.id}>${to.id}`, d: gotoPath(n, to), "marker-end": "url(#wf-goto-arrow)" }));
      }
      if (n.type !== "catch" || n.config.scope !== "nodes") continue;       // dashed guides: what a Catch protects
      for (const ref of n.config.nodes || []) {
        const to = W.getNode(st.model, ref);
        if (to) gEdges.appendChild(s("path", { class: "wf-ref catch", "data-ref": `${n.id}>${to.id}`, d: `M ${n.x + widthOf(n) / 2} ${n.y} Q ${(n.x + to.x + widthOf(to)) / 2} ${Math.min(n.y, to.y) - 60} ${to.x + widthOf(to) / 2} ${to.y}` }));
      }
    }
    const issues = W.issuesByNode(st.check);
    for (const n of st.model.nodes) {
      const info = types[n.type] || { label: n.type, icon: "info", category: "activities" };
      const [color, glyph] = workflowLook(n.type, info.category), width = widthOf(n), Ht = heightOf(n);
      const many = W.portsOf(n, types).length > 1, textWidth = many ? width - 72 : width;
      const bad = issues[n.id], stat = statusOf(n.id);
      const selected = st.sel && st.sel.kind === "node" && st.sel.id === n.id;
      const worst = bad ? (bad.some((i) => i.level === "error") ? "err" : "warn") : "";
      const note = stat && stat.disabled ? "disabled: not run" : stat && stat.ignored_error ? "failed · continued"
        : stat && stat.status === "completed" && n.type === "file_exists" && stat.chosen ? `completed · ${stat.chosen.toUpperCase()}`
          : stat && stat.status === "completed" && n.type === "wait_for_file" && stat.output ? `completed · ${stat.output.wait_status}` : null;
      const g = s("g", { class: `node wf-node type-${n.type}${selected ? " selected" : ""} ${worst}${stat ? ` st-${stat.status}` : ""}`, transform: `translate(${n.x} ${n.y})`, "data-node": n.id },
        s("rect", { class: "box", width, height: Ht, rx: n.type === "start" || n.type === "end" ? 28 : 10 }),
        s("circle", { class: "nicon-bg", cx: 27, cy: Ht / 2, r: 20, fill: color }),
        s("g", { transform: `translate(11 ${Ht / 2 - 16}) scale(1.3333)`, "data-wf-icon": n.type }, s("path", { class: "nicon", d: glyph, stroke: color })),
        s("text", { class: "t1", x: 54, y: 26 }, clip(n.name, Math.floor((textWidth - 66) / 7))),
        s("text", { class: "t2", x: 54, y: 45 }, clip(note || (stat ? `${stat.status}${stat.iterations !== undefined ? ` · ${stat.iterations} iteration(s)` : ""}` : W.summary(n, st.model, types)), Math.floor((textWidth - 62) / 6))),
        bad ? s("circle", { class: "vmark bad", cx: width - 12, cy: 12, r: 6 }) : null,
        s("title", {}, [info.label, ...(bad || []).map((i) => i.message), stat && stat.error ? `${stat.error.code}: ${stat.error.message}` : ""].filter(Boolean).join("\n")));
      if (W.hasInput(n)) g.appendChild(s("circle", { class: "port port-in", cx: 0, cy: Ht / 2, r: 6, "data-node": n.id }));
      if (n.type === "jump") g.appendChild(s("circle", { class: "port port-goto", cx: width, cy: Ht / 2, r: 5 }));
      for (const port of W.portsOf(n, types)) {
        const at = W.portOffset(n, types, port);
        g.appendChild(s("circle", { class: `port port-out port-${port}`, cx: at.x, cy: at.y, r: 7, "data-node": n.id, "data-out-port": port }));
        const label = W.portLabel(n, port);
        if (label && many) g.appendChild(s("text", { class: "plabel", x: width - 13, y: at.y + 4, "text-anchor": "end" }, clip(label, 10)));
      }
      gNodes.appendChild(g);
    }
  }

  function zoom(f, mx, my) {
    const r = svg.getBoundingClientRect();
    if (mx === undefined) { mx = r.width / 2; my = r.height / 2; }
    const k = Math.min(2, Math.max(0.2, view.k * f)), real = k / view.k;
    view.tx = mx - (mx - view.tx) * real; view.ty = my - (my - view.ty) * real; view.k = k; applyView();
  }
  function fit() {
    const r = svg.getBoundingClientRect();
    if (!st.model.nodes.length || !r.width || !r.height) return;
    const minx = Math.min(...st.model.nodes.map((n) => n.x)) - 30, maxx = Math.max(...st.model.nodes.map((n) => n.x + widthOf(n))) + 30;
    const miny = Math.min(...st.model.nodes.map((n) => n.y)) - 60, maxy = Math.max(...st.model.nodes.map((n) => n.y + heightOf(n))) + 50;
    view.k = Math.max(0.2, Math.min(1, r.width / (maxx - minx), r.height / (maxy - miny)));
    view.tx = (r.width - (maxx - minx) * view.k) / 2 - minx * view.k;
    view.ty = (r.height - (maxy - miny) * view.k) / 2 - miny * view.k;
    applyView();
  }
  function centreOn(nodeId) {
    const n = W.getNode(st.model, nodeId), r = svg.getBoundingClientRect();
    if (!n) return;
    view.tx = (r.width || 800) / 2 - (n.x + widthOf(n) / 2) * view.k; view.ty = (r.height || 400) / 2 - (n.y + heightOf(n) / 2) * view.k; applyView();
  }

  function select(sel) { st.sel = sel; if (sel) st.tab = "node"; renderCanvas(); renderPanel(); }
  function changed() { st.dirty = true; st.check = null; W.separate(st.model, types); renderToolbar(); renderCanvas(); }
  function deleteSelection() {
    const sel = st.sel;
    if (!sel || !can("asset.write")) return;
    if (sel.kind === "node") {
      const lost = st.model.nodes.filter((n) => n.type === "jump" && n.config.target === sel.id);
      if (lost.length) toast(`${lost.map((n) => n.name).join(", ")}: the Go To target was deleted. Choose another one.`, "info");
      W.removeNode(st.model, sel.id);
    } else W.removeEdge(st.model, sel.from, sel.port, sel.to);
    st.sel = null; changed(); renderPanel();
  }

  svg.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    if (svg.focus) svg.focus();
    const out = closest(ev.target, "port-out"), nodeG = closest(ev.target, "wf-node"), hit = closest(ev.target, "edge-hit");
    if (out) st.drag = { kind: "connect", from: out.getAttribute("data-node"), port: out.getAttribute("data-out-port") };
    else if (nodeG) {
      const nid = nodeG.getAttribute("data-node"), n = W.getNode(st.model, nid), p = toCanvas(ev.clientX, ev.clientY);
      st.drag = { kind: "move", id: nid, dx: p.x - n.x, dy: p.y - n.y, moved: false };
      if (!(st.sel && st.sel.kind === "node" && st.sel.id === nid)) select({ kind: "node", id: nid });
    } else if (hit) select({ kind: "edge", from: hit.getAttribute("data-from"), port: hit.getAttribute("data-from-port"), to: hit.getAttribute("data-to") });
    else {
      st.drag = { kind: "pan", sx: ev.clientX, sy: ev.clientY, tx: view.tx, ty: view.ty };
      if (st.sel) select(null);
    }
  });
  const onMove = (ev) => {
    const d = st.drag;
    if (!d) return;
    if (d.kind === "pan") { view.tx = d.tx + ev.clientX - d.sx; view.ty = d.ty + ev.clientY - d.sy; applyView(); }
    else if (d.kind === "move") {
      const n = W.getNode(st.model, d.id), p = toCanvas(ev.clientX, ev.clientY);
      const x = Math.round(p.x - d.dx), y = Math.round(p.y - d.dy);
      if (x === n.x && y === n.y) return;
      n.x = x; n.y = y; d.moved = true; renderCanvas();
    } else if (d.kind === "connect") {
      const a = W.getNode(st.model, d.from), p = toCanvas(ev.clientX, ev.clientY);
      gTemp.replaceChildren(s("path", { class: "wf-edge temp", d: curve(portOut(a, d.port), p) }));
    } else if (d.kind === "split") setRatio(ratioFromPointer(ev.clientY, workspace.getBoundingClientRect()));
  };
  const onUp = (ev) => {
    const d = st.drag;
    st.drag = null;
    if (!d) return;
    if (d.kind === "move" && d.moved) { st.dirty = true; renderToolbar(); }
    if (d.kind === "split") { workspace.classList.remove("resizing"); saveRatio(st.ratio); }
    if (d.kind === "connect") {
      gTemp.replaceChildren();
      const at = document.elementFromPoint ? document.elementFromPoint(ev.clientX, ev.clientY) : null;
      const target = closest(at, "wf-node") || closest(at, "port-in");         // dropping anywhere on a step connects to it
      if (!target || !can("asset.write")) return;
      const r = W.connect(st.model, types, d.from, d.port, target.getAttribute("data-node"));
      if (!r.ok) toast(r.reason, "error");
      else { if (r.replaced) toast("The connection from that output was moved", "info"); changed(); renderPanel(); }
    }
  };
  const onWheel = (ev) => { ev.preventDefault(); const r = svg.getBoundingClientRect(); zoom(ev.deltaY < 0 ? 1.1 : 1 / 1.1, ev.clientX - r.left, ev.clientY - r.top); };
  const onKey = (ev) => {
    if (ev.key !== "Delete" && ev.key !== "Backspace") return;
    const from = (ev.composedPath && ev.composedPath()[0]) || ev.target;        // inside the code editor's shadow root
    const tag = ((from && from.tagName) || "").toLowerCase();
    if (ev.defaultPrevented || (from && from.isContentEditable) || ["input", "textarea", "select"].includes(tag) || !st.sel) return;
    ev.preventDefault();
    deleteSelection();
  };
  const onBeforeUnload = (ev) => { if (st.dirty) { ev.preventDefault(); ev.returnValue = ""; } };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  document.addEventListener("keydown", onKey);
  window.addEventListener("beforeunload", onBeforeUnload);
  svg.addEventListener("wheel", onWheel, { passive: false });

  // ---------- palette ----------
  function addComponent(type, x, y) {
    if (!can("asset.write")) return;
    if (x === undefined) {
      const r = svg.getBoundingClientRect(), c = toCanvas(r.left + r.width / 2, r.top + r.height / 2), jitter = (st.model.nodes.length % 5) * 26;
      x = c.x - Wd / 2 + jitter; y = c.y - Ht / 2 + jitter;
    }
    const r = W.addNode(st.model, types, type, x, y);
    if (!r.ok) { toast(r.reason, "error"); return; }
    presetTask(r.node, environments);
    st.dirty = true; st.check = null; renderToolbar(); select({ kind: "node", id: r.node.id });
  }
  const paletteList = h("div", { class: "wf-pal-list" });
  function renderPalette() {
    const q = st.search.trim().toLowerCase();
    const groups = catalogue.categories.map((cat) => {
      const items = catalogue.components.filter((c) => c.category === cat.key && (!q || `${c.label} ${c.description} ${cat.label}`.toLowerCase().includes(q)));
      if (!items.length) return null;
      const open = !!q || !st.collapsed.has(cat.key);
      return h("div", { class: "palgroup", "data-category": cat.key },
        h("button", { class: "wf-cat", type: "button", "aria-expanded": String(open), "data-action": "toggle-category", on: { click: () => { if (st.collapsed.has(cat.key)) st.collapsed.delete(cat.key); else st.collapsed.add(cat.key); renderPalette(); } } },
          icon(open ? "chevronDown" : "chevronRight", 12), h("span", {}, cat.label)),
        open ? items.map((c) => h("button", { class: "pal wf-pal", type: "button", "data-add": c.type, draggable: "true", title: c.description, on: {
          click: () => addComponent(c.type),
          dragstart: (ev) => { if (ev.dataTransfer) { ev.dataTransfer.setData(DRAG_TYPE, c.type); ev.dataTransfer.setData("text/plain", c.type); ev.dataTransfer.effectAllowed = "copy"; } } } },
          h("span", { class: "wf-picon" }, workflowIcon(c.type, { size: 30, category: c.category })),
          h("span", { class: "wf-ptext" }, h("strong", {}, c.label), h("small", {}, c.description)))) : null);
    }).filter(Boolean);
    mount(paletteList, groups.length ? groups : h("p", { class: "help", "data-role": "no-components" }, "No component matches."));
  }
  const searchBox = h("input", { type: "text", placeholder: "Search components…", "aria-label": "Search components", "data-role": "component-search", on: { input: (e) => { st.search = e.target.value; renderPalette(); } } });
  const palette = h("aside", { class: "sidebar wf-palette", "data-role": "palette" }, h("div", { class: "wf-pal-head" }, h("h3", {}, "Components"), searchBox), paletteList);
  const dragType = (ev) => { const dt = ev.dataTransfer; const v = dt && dt.getData ? dt.getData(DRAG_TYPE) : ""; return v && types[v] ? v : null; };
  svg.addEventListener("dragover", (ev) => { if (ev.dataTransfer && ev.dataTransfer.types && Array.from(ev.dataTransfer.types).includes(DRAG_TYPE)) { ev.preventDefault(); ev.dataTransfer.dropEffect = "copy"; } });
  svg.addEventListener("drop", (ev) => {
    const type = dragType(ev);
    if (!type) return;
    ev.preventDefault();
    const p = toCanvas(ev.clientX, ev.clientY);
    addComponent(type, p.x - Wd / 2, p.y - Ht / 2);
  });

  // ---------- panel ----------
  const toolbar = h("div", { class: "toolbar" });
  const panel = h("section", { class: "panel", "data-role": "properties-panel", "aria-label": "Workflow properties" });
  const body = h("div", { class: "pbody" });
  let tabsEl = null;
  function renderPanel() {
    const count = st.check ? st.check.errors.length + st.check.warnings.length : 0;
    tabsEl = tabBar([["node", "Properties"], ["workflow", "Workflow"], ["validation", count ? `Validation (${count})` : "Validation"], ["run", "Run"]], st.tab, (k) => { st.tab = k; if (k === "run") loadRuns(); renderPanel(); });
    const content = st.tab === "workflow" ? workflowSettings({ model: st.model, changed, redraw: renderPanel, error: (m) => toast(m, "error") })
      : st.tab === "validation" ? validationBody() : st.tab === "run" ? runBody() : propertiesBody();
    const top = panel.scrollTop;
    mount(body, content);
    mount(panel, tabsEl, body);
    panel.scrollTop = top || 0;
  }
  function propertiesBody() {
    const sel = st.sel;
    if (!sel) return h("p", { class: "help" }, "Drag a component onto the canvas, or click it. Drag from a dot on the right of a step to another step to connect them. Click a step to configure it; Delete removes the selection.");
    if (sel.kind === "edge") {
      const a = W.getNode(st.model, sel.from), b = W.getNode(st.model, sel.to);
      return h("div", {}, h("p", { "data-role": "edge-info" }, `Connection: ${a ? a.name : sel.from}${a && W.portLabel(a, sel.port) ? ` (${W.portLabel(a, sel.port)})` : ""} → ${b ? b.name : sel.to}`),
        h("button", { class: "btn danger", type: "button", "data-action": "delete", on: { click: deleteSelection } }, "Delete connection"));
    }
    const node = W.getNode(st.model, sel.id);
    if (!node) return h("p", {}, "That step no longer exists.");
    return nodeProperties({ model: st.model, types, node, changed, redraw: renderPanel, sessions, connections, workflows, environments, remove: deleteSelection, issues: W.issuesByNode(st.check)[node.id],
      fileConnections,
      duplicate: can("asset.write") ? () => { const r = W.duplicateNode(st.model, types, node.id); if (!r.ok) { toast(r.reason, "error"); return; } changed(); select({ kind: "node", id: r.node.id }); } : null,
      watcher: node.type === "file_watcher" ? { canRun: can("run.execute"),
        load: () => get(`/workflows/${id}/file-watcher`),
        start: () => guard(async () => { await post(`/workflows/${id}/file-watcher/start`); toast("Monitoring started", "ok"); }),
        stop: () => guard(async () => { await post(`/workflows/${id}/file-watcher/stop`); toast("Monitoring stopped", "ok"); }),
        openRun: (runId) => { st.tab = "run"; loadRuns(); renderPanel(); guard(() => openRun(runId)); } } : null,
      checkJump: () => guard(async () => { st.check = await post(`/workflows/${id}/validate`, { spec: W.toSpec(st.model) }); renderCanvas(); renderPanel(); }),
      chooseSession: () => openSessionPicker({ projectId: data.project_id, value: node.config.session_id,
        onSelect: (ref, listed) => { sessions = listed; Object.assign(node.config, ref); changed(); renderPanel(); } }),
      chooseWorkflow: () => openWorkflowPicker({ projectId: data.project_id, excludeId: data.id, value: node.config.workflow_id, version: node.config.version,
        onSelect: (ref, published) => { workflows = published; Object.assign(node.config, ref); changed(); renderPanel(); } }) });
  }
  function validationBody() {
    if (!st.check) return h("p", { class: "help" }, "Press Validate to check the workflow. Validation also runs before every run.");
    const item = (i, level) => h("li", { class: `${level}${i.node ? " clickable" : ""}`, "data-issue": i.code, "data-issue-node": i.node || "", tabindex: i.node ? "0" : null,
      on: i.node ? { click: () => { select({ kind: "node", id: i.node }); centreOn(i.node); }, keydown: (e) => { if (e.key === "Enter") { select({ kind: "node", id: i.node }); centreOn(i.node); } } } : {} }, i.message);
    if (!st.check.errors.length && !st.check.warnings.length) return h("p", { class: "good", "data-role": "valid" }, "The workflow is valid.");
    return h("div", {},
      st.check.errors.length ? [h("h4", {}, `${st.check.errors.length} error(s): these stop a run`), h("ul", { class: "errors", "data-role": "errors" }, st.check.errors.map((i) => item(i, "error")))] : h("p", { class: "good" }, "No errors."),
      st.check.warnings.length ? [h("h4", {}, "Warnings"), h("ul", { class: "warnings", "data-role": "warnings" }, st.check.warnings.map((i) => item(i, "warning")))] : null);
  }

  // ---------- run tab ----------
  const active = () => st.run && isOpen(st.run.status);
  function runBody() {
    const params = st.model.parameters;
    const result = st.run && st.run.result;
    return h("div", { class: "wf-run" },
      h("div", { class: "wf-run-start" },
        params.length ? h("div", { class: "wf-params" }, params.map((p) => h("label", { class: "field" }, h("span", { class: "flabel" }, `${p.name} (${p.type || "string"})`),
          h("input", { type: "text", value: st.runParams[p.name] || "", placeholder: `default: ${typeof p.default === "object" ? JSON.stringify(p.default) : p.default ?? ""}`, "data-param": p.name, on: { input: (e) => { st.runParams[p.name] = e.target.value; } } })))) : null,
        h("label", { class: "field" }, h("span", { class: "flabel" }, "Version to run"),
          h("select", { "data-role": "run-version", on: { change: (e) => { st.runVersion = e.target.value; } } },
            [["", "Latest saved draft"], ...(versions.length ? [["latest", "Latest published"]] : []), ...versions.map((v) => [String(v.version), `Published v${v.version}`])]
              .map(([value, label]) => h("option", { value, selected: value === st.runVersion }, label)))),
        h("div", { class: "row" },
          can("run.execute") ? h("button", { class: "btn go", type: "button", "data-action": "start-run", disabled: st.busy || active(), on: { click: () => guard(startRun) } }, "Run workflow") : null,
          runActions())),
      st.run ? h("div", { "data-role": "run-detail" },
        h("p", { class: "wf-run-head" }, runBadge(st.run), ` ${st.run.version_no ? `v${st.run.version_no} · ` : ""}revision ${st.run.revision} · started ${fmtTime(st.run.started_at)}${st.run.finished_at ? ` · took ${fmtDuration(st.run.started_at, st.run.finished_at)}` : ""}`,
          st.run.status === "waiting" && st.run.wake_at ? ` · resumes ${fmtTime(st.run.wake_at)}` : ""),
        runFacts(),
        result && result.reason ? h("p", { "data-role": "run-reason" }, result.reason) : null,
        result && result.errors && result.errors.length ? [h("h4", {}, "Errors"), h("table", { class: "grid", "data-role": "run-errors" },
          h("thead", {}, h("tr", {}, ["Code", "Step", "Where", "Handled", "Message"].map((x) => h("th", {}, x)))),
          h("tbody", {}, result.errors.map((e) => h("tr", {}, [e.code, e.node, e.frame, e.handled ? "handled" : "unhandled", e.message].map((x) => h("td", {}, x))))))] : null,
        result && result.outputs && Object.keys(result.outputs).length ? [h("h4", {}, "Outputs"), h("table", { class: "grid", "data-role": "run-outputs" },
          h("tbody", {}, Object.entries(result.outputs).map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", {}, typeof v === "object" ? JSON.stringify(v) : String(v))))))] : null,
        st.tasks.length ? [h("h4", {}, "Script tasks"), h("div", { "data-role": "run-tasks" }, taskTable(st.tasks))] : null,
        h("h4", {}, "Execution log"),
        h("table", { class: "grid wf-log", "data-role": "run-log" }, h("thead", {}, h("tr", {}, ["#", "Time", "Branch / iteration", "Step", "Message"].map((x) => h("th", {}, x)))),
          h("tbody", {}, st.events.map((e) => h("tr", { class: e.level }, [e.seq, fmtTime(e.at).slice(11), e.frame || "", e.node || "", e.message].map((x) => h("td", {}, x))))))) : null,
      st.runs && st.runs.length ? [h("h4", {}, "Recent runs"), h("table", { class: "grid", "data-role": "recent-runs" }, h("tbody", {}, st.runs.map((r) => h("tr", {},
        h("td", {}, h("button", { class: "linkbtn", type: "button", "data-run": r.id, on: { click: () => guard(() => openRun(r.id)) } }, fmtTime(r.started_at))),
        h("td", {}, runBadge(r)), h("td", {}, `revision ${r.revision}${r.restart_type ? ` · restart (${r.restart_type})` : ""}${r.parent_run_id ? " · child run" : ""}`)))))] : null,
      versionHistory());
  }
  function runActions() {
    if (!st.run || !can("run.execute")) return null;
    // an older server sends no "actions": fall back to Cancel for an open run
    const a = st.run.actions || { cancel: active() };
    const stopping = runState(st.run) === "stopping" ? h("button", { class: "btn danger", type: "button", "data-action": "stopping-run", disabled: true }, "Stopping…") : null;
    const buttons = [["cancel", "cancel-run", "Stop", "danger", stopRun, "Start nothing new; a mapping already running finishes first"],
      ["terminate", "terminate-run", "Terminate", "danger", terminateRun, "Like Stop, and recorded as terminated"],
      ["restart_failed", "restart-failed", "Restart from failed step", "primary", () => restart("failed")],
      ["restart_start", "restart-start", "Restart from start", "", () => restart("start")], ["recover", "recover-run", "Recover workflow", "primary", () => restart("recover")]]
      .filter(([key]) => a[key]).map(([, action, label, cls, fn, tip]) => h("button", { class: `btn ${cls}`, type: "button", "data-action": action, title: tip || null, disabled: st.busy, on: { click: () => guard(fn) } }, label));
    return [stopping, ...buttons];
  }
  function runFacts() {
    const r = st.run;
    const link = (runId, label) => h("button", { class: "linkbtn", type: "button", "data-open-run": runId, on: { click: () => guard(() => openRun(runId)) } }, label);
    return h("div", { "data-role": "run-facts" },
      h("p", { class: "help" }, `Execution ID ${r.id}`),
      r.phase ? h("p", { "data-role": "run-phase" }, `${r.phase === "terminating" ? "Terminating" : "Stopping"}: waiting for running work to stop. A mapping that has started cannot be interrupted.`) : null,
      r.parent_run_id ? h("p", {}, "Called by run ", link(r.parent_run_id, r.parent_run_id), ` (step ${r.parent_node})`) : null,
      r.restart_of ? h("p", {}, `Restart (${r.restart_type}) of `, link(r.restart_of, r.restart_of), r.restart_reason ? ` · ${r.restart_reason}` : "") : null,
      r.recovery_count ? h("p", {}, `Recovered ${r.recovery_count} time(s) after a worker stopped`) : null,
      r.failed_steps && r.failed_steps.length ? h("p", { "data-role": "failed-steps" }, `Failed step: ${r.failed_steps.map((n) => (W.getNode(st.model, n) || { name: n }).name).join(", ")}`) : null,
      r.children && r.children.length ? [h("h4", {}, "Child workflows"), h("table", { class: "grid", "data-role": "child-runs" }, h("tbody", {}, r.children.map((c) => h("tr", {},
        h("td", {}, link(c.id, c.workflow_name)), h("td", {}, c.version_no ? `v${c.version_no}` : ""), h("td", {}, runBadge(c))))))] : null);
  }
  function versionHistory() {
    if (!versions.length) return h("p", { class: "help", "data-role": "no-versions" }, "Not published yet.");
    return [h("h4", {}, "Published versions"), h("table", { class: "grid", "data-role": "versions" },
      h("thead", {}, h("tr", {}, ["Version", "Revision", "Published", "By", ""].map((x) => h("th", {}, x)))),
      h("tbody", {}, versions.map((v) => h("tr", {}, [`v${v.version}`, v.revision, fmtTime(v.published_at), v.published_by].map((x) => h("td", {}, x)),
        h("td", {}, h("button", { class: "linkbtn", type: "button", "data-view-version": v.version, on: { click: () => guard(async () => { st.viewing = await get(`/workflows/${id}/versions/${v.version}`); }) } }, "View")))))),
      st.viewing ? h("div", { "data-role": "version-detail" }, h("h4", {}, `Version ${st.viewing.version} (read only)`),
        h("table", { class: "grid" }, h("tbody", {}, st.viewing.spec.nodes.map((n) => h("tr", {}, h("td", {}, workflowIcon(n.type, { size: 20 })), h("td", {}, n.name || n.id), h("td", {}, n.type), h("td", {}, JSON.stringify(n.config || {}))))))) : null];
  }
  async function loadRuns() {
    if (!can("run.view")) return;
    try { st.runs = await get(`/workflow-runs?workflow_id=${id}&limit=10`); } catch { st.runs = []; }
    if (!disposed && st.tab === "run") renderPanel();
  }
  // the server sends at most 1000 log entries per request: fetch the rest of a long log
  async function fetchRun(runId, after) {
    let run = await get(`/workflow-runs/${runId}${after ? `?after=${after}` : ""}`);
    let events = run.events || [];
    while ((run.events || []).length === 1000) {
      run = await get(`/workflow-runs/${runId}?after=${events[events.length - 1].seq}`);
      events = events.concat(run.events || []);
    }
    return { ...run, events };
  }
  // M47: every attempt of every script task of the run (without output, which is read in the details window)
  async function loadTasks(runId) {
    if (!st.model.nodes.some((n) => isTask(n.type))) return [];
    try { return [...(await get(`/task-executions?run_id=${runId}&limit=500`))].reverse(); } catch { return []; }
  }
  async function openRun(runId) {
    clearTimeout(pollTimer);
    st.events = []; st.run = await fetchRun(runId, 0);
    st.events = st.run.events || [];
    st.tasks = await loadTasks(runId);
    renderCanvas(); renderPanel(); schedulePoll();
  }
  function schedulePoll() {
    clearTimeout(pollTimer);
    if (disposed || !active()) return;
    pollTimer = setTimeout(poll, 800);
    if (pollTimer && pollTimer.unref) pollTimer.unref();
  }
  async function poll() {
    if (disposed || !st.run) return;
    const runId = st.run.id, after = st.events.length ? st.events[st.events.length - 1].seq : 0;
    try {
      const r = await fetchRun(runId, after);
      if (disposed || !st.run || st.run.id !== runId) return;
      const tasks = await loadTasks(runId);
      if (disposed || !st.run || st.run.id !== runId) return;
      const same = r.status === st.run.status && r.cancel_requested === st.run.cancel_requested && !(r.events || []).length
        && JSON.stringify(tasks) === JSON.stringify(st.tasks);
      st.tasks = tasks;
      st.run = r; st.events = st.events.concat(r.events || []);
      if (!same) { renderCanvas(); if (st.tab === "run") renderPanel(); }
      if (!isOpen(r.status)) { toast(`Run ${runState(r).replace(/_/g, " ")}`, r.status.startsWith("succeeded") ? "ok" : "error"); loadRuns(); }
    } catch { /* try again */ }
    schedulePoll();
  }
  async function startRun() {
    if (st.dirty) await save();
    st.check = await post(`/workflows/${id}/validate`, { spec: W.toSpec(st.model) });
    if (st.check.errors.length) { st.tab = "validation"; renderCanvas(); renderPanel(); toast("Fix the validation errors first", "error"); return; }
    const params = Object.fromEntries(Object.entries(st.runParams).filter(([k, v]) => v !== "" && st.model.parameters.some((p) => p.name === k)));
    const version = st.runVersion === "" ? undefined : st.runVersion === "latest" ? "latest" : Number(st.runVersion);
    const r = await post(`/workflows/${id}/run`, { params, version });
    st.tab = "run";
    await openRun(r.run_id);
    loadRuns();
  }
  // Stop is the existing cancel request: POST /workflow-runs/{id}/cancel
  async function stopRun() {
    if (!window.confirm("Stop this run? Nothing new starts; a mapping already running finishes first.")) return;
    try { await post(`/workflow-runs/${st.run.id}/cancel`); }
    catch (e) { await openRun(st.run.id); throw e; }             // e.g. it finished meanwhile: show how
    toast("Stopping…", "info"); await openRun(st.run.id); loadRuns();
  }
  async function terminateRun() {
    if (!window.confirm("Terminate this run? A mapping already running cannot be interrupted; the run ends after it stops.")) return;
    await post(`/workflow-runs/${st.run.id}/terminate`); toast("Terminating…", "info"); await openRun(st.run.id);
  }
  async function restart(mode, confirmed) {
    const what = { failed: "Restart from the failed step? Completed steps are not run again. Check that the data they wrote is still there.",
      start: "Restart from the start? Every step runs again.", recover: "Recover this run? Completed steps are not run again." };
    if (!confirmed && !window.confirm(what[mode])) return;
    let r;
    try { r = await post(`/workflow-runs/${st.run.id}/restart`, { mode, confirm: !!confirmed }); }
    catch (e) {
      const d = e.data && e.data.detail;
      if (!confirmed && d && d.confirm_required && window.confirm(`${d.errors.join("\n")}\n\nContinue?`)) return restart(mode, true);
      if (d && d.confirm_required) return;
      throw e;
    }
    await openRun(r.run_id); loadRuns();
  }
  async function publish() {
    if (!window.confirm("Publish the current workflow as a new version?")) return;
    if (st.dirty) await save();
    const r = await post(`/workflows/${id}/publish`, { revision: st.rev });
    st.published = r.version; versions = await get(`/workflows/${id}/versions`);
    toast(`Published version ${r.version}`, "ok");
  }

  // ---------- toolbar and actions ----------
  async function guard(fn) {
    if (st.busy) return;
    st.busy = true; renderToolbar();
    try { await fn(); }
    catch (e) {
      if (!(e instanceof ApiError)) { toast(`Unexpected error: ${e.message}`, "error"); throw e; }
      toast(e.message, "error");
      const issues = e.data && e.data.detail && e.data.detail.issues;
      if (issues) { st.check = { errors: issues, warnings: [] }; st.tab = "validation"; renderCanvas(); renderPanel(); }
    } finally { st.busy = false; renderToolbar(); if (!disposed && st.tab === "run") renderPanel(); }
  }
  async function save() {
    const r = await put(`/workflows/${id}`, { spec: W.toSpec(st.model), base_revision: st.rev, note: "saved in designer" });
    st.rev = r.revision; st.dirty = false; renderToolbar();
    toast(`Saved as revision ${r.revision}`, "ok");
  }
  async function validate() {
    st.check = await post(`/workflows/${id}/validate`, { spec: W.toSpec(st.model) });
    st.tab = "validation"; renderCanvas(); renderPanel();
    toast(st.check.errors.length ? `${st.check.errors.length} problem(s) found` : "The workflow is valid", st.check.errors.length ? "error" : "ok");
  }
  const button = (label, action, handler, cls, ic) => h("button", { class: `btn ${cls || ""}`, type: "button", "data-action": action, disabled: st.busy, on: { click: handler } }, ic ? icon(ic, 15) : null, label);
  function renderToolbar() {
    mount(toolbar,
      h("div", { class: "dhead" },
        h("div", { class: "breadcrumbs" }, h("a", { class: "back", href: listHref, on: { click: (e) => { if (st.dirty && !window.confirm("You have unsaved changes. Leave anyway?")) e.preventDefault(); } } }, icon("chevronLeft", 14), "Workflows")),
        h("div", { class: "dtitle" }, h("span", { class: "micon" }, icon("branch", 18)), h("strong", { class: "mname" }, data.name),
          h("span", { class: "status", "data-role": "status" }, `revision ${st.rev} · ${st.published ? `published v${st.published}` : "not published"}${st.dirty ? " · unsaved changes" : ""}`))),
      h("span", { class: "spacer" }),
      can("asset.write") ? button("Save", "save", () => guard(save), st.dirty ? "primary" : "", "save") : null,
      can("asset.write") ? button("Publish", "publish", () => guard(publish), "", "rocket") : null,
      button("Validate", "validate", () => guard(validate), "", "checkCircle"),
      can("run.execute") ? button("Run", "run", () => { st.tab = "run"; renderPanel(); guard(startRun); }, "go", "play") : null,
      can("asset.delete") ? button("Delete…", "delete-workflow", () => confirmDelete({ noun: "workflow", name: data.name, deletePath: `/workflows/${id}`, onDeleted: () => { st.dirty = false; window.location.hash = listHref; } }), "danger") : null);
  }

  // ---------- assemble ----------
  const ctl = (ic, label, action, handler) => h("button", { class: "btn small", type: "button", "data-action": action, title: label, "aria-label": label, on: { click: handler } }, icon(ic, 16));
  const controls = h("div", { class: "zoomctl", role: "toolbar", "aria-label": "Canvas controls" },
    ctl("zoomIn", "Zoom in", "zoom-in", () => zoom(1.2)), ctl("zoomOut", "Zoom out", "zoom-out", () => zoom(1 / 1.2)), h("span", { class: "sep" }),
    ctl("fit", "Fit to screen", "fit", fit), ctl("layout", "Tidy layout", "tidy", () => { W.autoLayout(st.model, types); changed(); fit(); }));
  const splitter = h("div", { class: "splitter", role: "separator", "aria-orientation": "horizontal", tabindex: "0", "data-role": "splitter", title: "Drag to resize. Double-click to reset.", "aria-label": "Resize the properties panel" });
  const workspace = h("div", { class: "dworkspace", "data-role": "workspace" }, h("section", { class: "dcanvas" }, h("div", { class: "canvas-wrap" }, svg, controls)), splitter, panel);
  function setRatio(r) { st.ratio = clampRatio(r); panel.style.flexBasis = `${(st.ratio * 100).toFixed(1)}%`; }
  splitter.addEventListener("pointerdown", (ev) => { ev.preventDefault(); st.drag = { kind: "split" }; workspace.classList.add("resizing"); });
  splitter.addEventListener("dblclick", () => { setRatio(SPLIT.fallback); saveRatio(st.ratio); });
  splitter.addEventListener("keydown", (ev) => { if (ev.key === "ArrowUp" || ev.key === "ArrowDown") { ev.preventDefault(); setRatio(st.ratio + (ev.key === "ArrowUp" ? 0.05 : -0.05)); saveRatio(st.ratio); } });

  mount(root, h("div", { class: "designer wf-designer" }, toolbar, h("div", { class: "dbody" }, palette, workspace)));
  setRatio(st.ratio);
  applyView(); renderPalette(); renderToolbar(); renderCanvas(); renderPanel();
  if (linkedRun) { st.tab = "run"; loadRuns(); renderPanel(); guard(() => openRun(linkedRun)); }
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(() => { if (!disposed) fit(); });

  return { cleanup() {
    disposed = true; clearTimeout(pollTimer);
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("beforeunload", onBeforeUnload);
  } };
}
