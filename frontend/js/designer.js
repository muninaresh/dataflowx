// The mapping designer: left pane (mapping explorer + sources, transformations and targets), free canvas (top), properties panel (bottom, resizable), toolbar, (pan, zoom, drag, link), properties, validate, save, publish, run.
import { fillInstance } from "./mapplets_designer.js";
import { h, s, mount, toast } from "./ui.js";
import { get, post, put, ApiError, loadPermissions, can } from "./api.js";
import { confirmDelete } from "./delete_ui.js";
import { confirmRemove } from "./normalizer_ui.js";
import * as M from "./model.js";
import { nodeForm, mappingForm } from "./forms.js";
import { renderResults } from "./results.js";
import { mappingExplorer } from "./explorer.js";
import { newEditorState, interpretCheck } from "./expr_editor.js";
import { incomingTypes, portTypes, matchProblems, upstreamPgSources, columnEngineType, sourceKey } from "./types.js";
import { closeModal } from "./modal.js";
import { icon, iconPath, statusBadge, breadcrumbs } from "./components.js";
import { lookOf, nodeIcon } from "./node_icons.js";
import { SPLIT, clampRatio, ratioFromPointer, loadRatio, saveRatio } from "./layout.js";
import { dataPreviewTab, noNodeSelected, DEFAULT_SAMPLE, SHOWN_ROWS } from "./preview.js";
const DRAG_TYPE = "application/x-dataflowx-node";   // M33: what a dragged palette entry carries

const W = 190, H = 62;

const clip = (t, n) => (String(t).length > n ? String(t).slice(0, n - 1) + "…" : String(t));
const closest = (el, cls) => {
  for (let e = el; e; e = e.parentNode) if (e.classList && e.classList.contains(cls)) return e;
  return null;
};

export async function designerPage(root, routeParams) {
  const mappingId = Array.isArray(routeParams) ? routeParams[0] : routeParams;   // the router passes the captured parts as a list
  await loadPermissions();
  const data = await get(`/mappings/${mappingId}`);
  let conns = [];
  try { conns = await get(`/connections?workspace_id=${data.workspace_id}`); } catch { /* viewers may not list connections */ }
  const connNames = conns.map((c) => c.name), connIds = Object.fromEntries(conns.map((c) => [c.name, c.id])), connTypes = Object.fromEntries(conns.map((c) => [c.name, c.type]));
  const connectionsByType = (kind) => conns.filter((c) => c.type === kind).map((c) => c.name);
  let functions = { functions: [], operators: [] };
  try { functions = await get("/functions"); } catch { /* the function list is a convenience */ }

  const st = { model: M.fromSpec(data.spec), rev: data.revision, dirty: false, sel: null, tab: "node", validation: null, run: null, versions: data.versions || [], busy: false, drag: null,
    live: { fields: {}, errors: [], meta: {} }, lkpCols: {}, lkpTried: {}, hooks: [], targetCols: {}, colsTried: {}, srcCols: {}, srcColsTried: {}, refreshLeaving: null };
  st.model.connTypes = connTypes;      // lets a standard Source / Target be treated as the operator of its connection's type (not part of the saved spec)
  let analyzeTimer = null, analyzeSeq = 0, disposed = false;
  const pv = { entries: new Map(), ports: new Map(), sample: DEFAULT_SAMPLE };   // Data Preview: one answer per node (kept while you look at other nodes), the sub-tab chosen on each side, rows read per source
  const editors = new WeakMap();   // per Expression node: open sub-tab, selected port and unconfirmed drafts (kept while you look at other nodes)
  const editorState = (node) => { if (!editors.has(node)) editors.set(node, newEditorState()); return editors.get(node); };
  const view = { tx: 20, ty: 20, k: 1 };

  // ---------- canvas ----------
  const svg = s("svg", { class: "canvas", tabindex: "0" });
  const gView = s("g", {}), gEdges = s("g", {}), gNodes = s("g", {}), gTemp = s("g", {});
  gView.appendChild(gEdges); gView.appendChild(gNodes); gView.appendChild(gTemp); svg.appendChild(gView);
  let nodeEls = new Map(), edgeEls = [];

  const applyView = () => gView.setAttribute("transform", `translate(${view.tx} ${view.ty}) scale(${view.k})`);
  const toCanvas = (cx, cy) => { const r = svg.getBoundingClientRect(); return { x: (cx - r.left - view.tx) / view.k, y: (cy - r.top - view.ty) / view.k }; };
  const hOf = (n) => M.nodeHeight(n);                                   // taller when a node has several outputs
  const outY = (n, port = "out") => {
    const ports = M.outPortsOf(n);
    const i = Math.max(0, ports.indexOf(port));
    return n.y + (hOf(n) * (i + 1)) / (ports.length + 1);
  };
  const portOut = (n, port = "out") => ({ x: n.x + W, y: outY(n, port) });
  const inY = (n, port) => {
    const ports = M.inPortsOf(n);
    const i = Math.max(0, ports.findIndex((p) => p.name === port));
    return n.y + (hOf(n) * (i + 1)) / (ports.length + 1);
  };
  const portIn = (n, port) => ({ x: n.x, y: inY(n, port) });
  const curve = (a, b) => { const dx = Math.max(40, Math.abs(b.x - a.x) / 2); return `M ${a.x} ${a.y} C ${a.x + dx} ${a.y}, ${b.x - dx} ${b.y}, ${b.x} ${b.y}`; };

  function updateEdges() {
    for (const e of edgeEls) {
      const a = M.getNode(st.model, e.from), b = M.getNode(st.model, e.to);
      if (!a || !b) continue;
      const d = curve(portOut(a, e.fromPort), portIn(b, e.toPort));
      e.path.setAttribute("d", d); e.hit.setAttribute("d", d);
    }
  }

  // What the canvas and the panel mark: the last Validate result, plus datatype and name problems the engine reported while you edit.
  function blockingAndValidation() {
    const all = [...((st.validation && st.validation.errors) || []), ...M.saveBlockers(st.live.errors)];
    return [...new Set(all)];
  }

  function renderCanvas() {
    gEdges.replaceChildren(); gNodes.replaceChildren();
    nodeEls = new Map(); edgeEls = [];
    const errs = M.errorsByNode(blockingAndValidation());
    const stats = st.run && st.run.result && st.run.result.nodes || {};
    for (const e of st.model.edges) {
      const fromPort = M.fromPortOf(e);
      const sel = st.sel && st.sel.kind === "edge" && st.sel.from === e.from && st.sel.to === e.to && st.sel.port === e.toPort && (st.sel.fromPort || "out") === fromPort;
      const path = s("path", { class: `edge${sel ? " selected" : ""}${fromPort !== "out" && (M.getNode(st.model, e.from) || {}).type !== "router" ? " rejected" : ""}` });
      const hit = s("path", { class: "edge-hit", "data-from": e.from, "data-to": e.to, "data-port": e.toPort, "data-from-port": fromPort });
      gEdges.appendChild(path); gEdges.appendChild(hit);
      edgeEls.push({ from: e.from, to: e.to, toPort: e.toPort, fromPort, path, hit });
    }
    for (const n of st.model.nodes) {
      const info = M.typeInfo(n.type);
      const bad = errs[n.id];
      const sel = st.sel && st.sel.kind === "node" && st.sel.id === n.id;
      const stat = stats[n.id];
      const line3 = stat ? M.statLine(stat, n.type) : info.label;
      const [color, ic] = lookOf(n.type, info);
      const done = stat && !bad;
      const g = s("g", { class: `node${sel ? " selected" : ""}${bad ? " err" : ""}`, transform: `translate(${n.x} ${n.y})`, "data-node": n.id },
        s("rect", { class: "box", width: W, height: hOf(n), rx: 10 }),
        s("rect", { class: "stripe", width: 5, height: hOf(n) - 16, x: 0, y: 8, rx: 2.5, fill: color }),
        s("circle", { class: "nicon-bg", cx: 28, cy: 22, r: 13, fill: color }),
        s("g", { transform: "translate(19.5 13.5) scale(.72)" }, s("path", { class: "nicon", d: iconPath(ic), stroke: color })),
        s("svg", { x: 48, y: 6, width: W - 74, height: 18, overflow: "hidden" }, s("text", { class: "t1", x: 0, y: 14 }, clip(n.id, 20))),
        s("svg", { x: 48, y: 24, width: W - 74, height: 16, overflow: "hidden" }, s("text", { class: "t2", x: 0, y: 12 }, M.summary(n))),   // clipped by the box, text kept whole
        
        s("text", { class: "t3", x: 16, y: 55 }, clip(line3, 30)),
        bad ? s("circle", { class: "vmark bad", cx: W - 14, cy: 14, r: 7 }) : null,
        done ? s("circle", { class: "vmark ok", cx: W - 14, cy: 14, r: 7 }) : null,
        done ? s("path", { class: "vglyph", d: "M-3 0l2 2 4-4", transform: `translate(${W - 14} 14)` }) : null,
        bad ? s("path", { class: "vglyph", d: "M0 -3.5v3.5M0 2.6h.01", transform: `translate(${W - 14} 14)` }) : null,
        bad ? s("title", {}, bad.join("\n")) : null);
      const ports = info.inPorts;
      ports.forEach((p) => {
        const py = inY(n, p.name) - n.y;
        g.appendChild(s("circle", { class: "port port-in", cx: 0, cy: py, r: 7, "data-node": n.id, "data-port": p.name }));
        if (ports.length > 1) g.appendChild(s("text", { class: "plabel", x: -11, y: py - 8, "text-anchor": "end" }, p.name));
      });
      const outs = M.outPortsOf(n);
      outs.forEach((p) => {
        const py = outY(n, p) - n.y;
        g.appendChild(s("circle", { class: `port port-out${p !== "out" && n.type !== "router" ? " port-rejected" : ""}`, cx: W, cy: py, r: 7, "data-node": n.id, "data-out-port": p }));
        if (outs.length > 1) g.appendChild(s("text", { class: "plabel", x: W + 11, y: py - 8, "text-anchor": "start" }, p));
      });
      gNodes.appendChild(g);
      nodeEls.set(n.id, g);
    }
    updateEdges();
  }

  function select(sel) { st.sel = sel; if (sel && st.tab !== "preview") st.tab = "node"; renderCanvas(); renderPanel(); }   // the Data Preview tab stays open while you click through the nodes

  svg.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    if (svg.focus) svg.focus();
    const out = closest(ev.target, "port-out"), nodeG = closest(ev.target, "node"), hit = closest(ev.target, "edge-hit");
    if (out) {
      st.drag = { kind: "connect", from: out.getAttribute("data-node"), fromPort: out.getAttribute("data-out-port") || "out" };
    } else if (nodeG) {
      const id = nodeG.getAttribute("data-node"), n = M.getNode(st.model, id), p = toCanvas(ev.clientX, ev.clientY);
      st.drag = { kind: "move", id, dx: p.x - n.x, dy: p.y - n.y, moved: false };
      if (!(st.sel && st.sel.kind === "node" && st.sel.id === id)) select({ kind: "node", id });
    } else if (hit) {
      select({ kind: "edge", from: hit.getAttribute("data-from"), to: hit.getAttribute("data-to"), port: hit.getAttribute("data-port"), fromPort: hit.getAttribute("data-from-port") || "out" });
    } else {
      st.drag = { kind: "pan", sx: ev.clientX, sy: ev.clientY, tx: view.tx, ty: view.ty };
      if (st.sel) select(null);
    }
  });

  const onMove = (ev) => {
    const d = st.drag;
    if (!d) return;
    if (d.kind === "pan") { view.tx = d.tx + ev.clientX - d.sx; view.ty = d.ty + ev.clientY - d.sy; applyView(); }
    else if (d.kind === "move") {
      const n = M.getNode(st.model, d.id), p = toCanvas(ev.clientX, ev.clientY);
      n.x = p.x - d.dx; n.y = p.y - d.dy; d.moved = true;
      const g = nodeEls.get(d.id);
      if (g) g.setAttribute("transform", `translate(${n.x} ${n.y})`);
      updateEdges();
    } else if (d.kind === "connect") {
      const a = M.getNode(st.model, d.from), p = toCanvas(ev.clientX, ev.clientY);
      gTemp.replaceChildren(s("path", { class: "edge temp", d: curve(portOut(a, d.fromPort), p) }));
    } else if (d.kind === "split") {
      setRatio(ratioFromPointer(ev.clientY, workspace.getBoundingClientRect()));
    }
  };
  const onUp = (ev) => {
    const d = st.drag;
    st.drag = null;
    if (!d) return;
    if (d.kind === "move" && d.moved) touch();
    if (d.kind === "split") { workspace.classList.remove("resizing"); saveRatio(st.ratio); }
    if (d.kind === "connect") {
      gTemp.replaceChildren();
      const target = closest(document.elementFromPoint ? document.elementFromPoint(ev.clientX, ev.clientY) : null, "port-in");
      if (target) {
        const r = M.connect(st.model, d.from, target.getAttribute("data-node"), target.getAttribute("data-port"), d.fromPort || "out");
        if (r.ok) {
          const from = M.getNode(st.model, d.from), route = from && M.routePortOf(from.type);
          if (route && d.fromPort === route.port && from.config[route.key] !== "route") {
            from.config[route.key] = "route";    // a linked second output only makes sense when rows are routed
            toast(`${M.typeInfo(from.type).label} now routes ${route.what} to this link`, "info");
            renderPanel();
          }
          touch();
        } else toast(r.reason, "error");
      }
    }
  };
  const onWheel = (ev) => {
    ev.preventDefault();
    const r = svg.getBoundingClientRect(), f = ev.deltaY < 0 ? 1.1 : 1 / 1.1;
    zoom(f, ev.clientX - r.left, ev.clientY - r.top);
  };
  function zoom(f, mx, my) {
    const r = svg.getBoundingClientRect();
    if (mx === undefined) { mx = r.width / 2; my = r.height / 2; }
    const k = Math.min(2, Math.max(0.3, view.k * f)), real = k / view.k;
    view.tx = mx - (mx - view.tx) * real; view.ty = my - (my - view.ty) * real; view.k = k; applyView();
  }
  function fit() {
    const r = svg.getBoundingClientRect();
    if (!st.model.nodes.length || !r.width || !r.height) return;
    const xs = st.model.nodes.map((n) => n.x), ys = st.model.nodes.map((n) => n.y);
    const minx = Math.min(...xs), maxx = Math.max(...xs) + W, miny = Math.min(...ys), maxy = Math.max(...st.model.nodes.map((n) => n.y + hOf(n)));
    const k = Math.max(0.3, Math.min(1, (r.width - 60) / (maxx - minx), (r.height - 60) / (maxy - miny)));
    view.k = k;
    view.tx = (r.width - (maxx - minx) * k) / 2 - minx * k;
    view.ty = Math.max(20, (r.height - (maxy - miny) * k) / 2 - miny * k);
    applyView();
  }
  const onKey = (ev) => {
    if (ev.key !== "Delete" && ev.key !== "Backspace") return;
    const tag = (ev.target && ev.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || !st.sel) return;
    ev.preventDefault();
    deleteSelection();
  };
  const onBeforeUnload = (ev) => { if (st.dirty) { ev.preventDefault(); ev.returnValue = ""; } };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  document.addEventListener("keydown", onKey);
  window.addEventListener("beforeunload", onBeforeUnload);
  svg.addEventListener("wheel", onWheel, { passive: false });

  function deleteSelection() {
    const sel = st.sel;
    if (!sel) return;
    if (sel.kind === "node") M.removeNode(st.model, sel.id);
    else {
      M.removeEdge(st.model, sel.from, sel.to, sel.port, sel.fromPort || "out");
      const from = M.getNode(st.model, sel.from), route = from && M.routePortOf(from.type);
      if (route && (sel.fromPort || "out") === route.port && from.config[route.key] === "route" && !st.model.edges.some((e) => e.from === from.id && M.fromPortOf(e) === route.port)) {
        toast(route.unlinked, "info");
      }
    }
    st.sel = null; touch(); renderPanel();
  }

  // ---------- toolbar and palette ----------
  const toolbar = h("div", { class: "toolbar" });
  const panel = h("section", { class: "panel", "data-role": "properties-panel", "aria-label": "Transformation properties" });

  function touch() { st.dirty = true; renderToolbar(); renderCanvas(); scheduleAnalyze(); if (st.refreshLeaving) st.refreshLeaving(); }

  // Field names at every node, worked out by the server from the UNSAVED mapping, so pickers always have current lists.
  function scheduleAnalyze(delay = 500) {
    clearTimeout(analyzeTimer);
    analyzeTimer = setTimeout(runAnalyze, delay);
    if (analyzeTimer && analyzeTimer.unref) analyzeTimer.unref();
  }
  async function runAnalyze() {
    const seq = ++analyzeSeq;
    try {
      const r = await post(`/mappings/${mappingId}/analyze`, { spec: M.toSpec(st.model) });
      if (disposed || seq !== analyzeSeq) return;
      st.live = { fields: r.fields || {}, portFields: r.port_fields || {}, errors: r.errors || [], meta: r.meta || {} };
      const blockKey = JSON.stringify(M.saveBlockers(st.live.errors));
      st.hooks.forEach((fn) => fn());
      if (blockKey !== st.blockKey) { st.blockKey = blockKey; renderToolbar(); renderCanvas(); }     // Save and the canvas follow datatype / name problems as they appear and go
    } catch { /* keep the last known fields; Validate reports real problems */ }
  }
  const fieldsAt = (nodeId, port) => {
    const link = M.upstreamsOf(st.model, nodeId).find((l) => l.port === port);
    if (!link) return [];
    const side = link.fromPort && link.fromPort !== "out" ? (st.live.portFields || {})[`${link.from}.${link.fromPort}`] : null;   // an output port can have its own columns (Data Validation's invalid output)
    return side || st.live.fields[link.from] || [];
  };
  // Datatypes of PostgreSQL table sources, loaded once per table, so Expression ports can show the original incoming datatype.
  async function loadSourceColumns(node) {
    const c = node.config, key = sourceKey(c), id = connIds[c.connection];
    if (st.srcColsTried[key] || !id || !/^[^.]+\.[^.]+$/.test(c.object || "")) return;
    st.srcColsTried[key] = true;
    const [schema, table] = c.object.split(".");
    try {
      const cols = await get(`/connections/${id}/columns?schema=${encodeURIComponent(schema)}&table=${encodeURIComponent(table)}`);
      st.srcCols[key] = Object.fromEntries(cols.map((x) => [x.name, columnEngineType(connTypes[c.connection], x)]).filter(([, t]) => t));
    } catch { /* the datatype is a convenience: without it the port shows "unknown" */ }
  }
  // M30: the database column rows (name, type, nullable) of a Lookup's table, loaded once per table; a file's columns come from the engine and the schema setting.
  const lookupKey = (node) => { const sc = node.config.source || {}; return `${sc.connection || ""}|${sc.object || ""}|${node.config.override ? "q" : ""}`; };
  async function loadLookupColumns(node, force = false) {
    const sc = node.config.source || {}, id = connIds[sc.connection], key = lookupKey(node);
    if (!id || sc.type || node.config.override || !/^[^.]+\.[^.]+$/.test(sc.object || "") || connTypes[sc.connection] === "file" || (st.lkpTried[key] && !force)) return;
    st.lkpTried[key] = true;
    const [schema, table] = sc.object.split(".");
    try { st.lkpCols[key] = await get(`/connections/${id}/columns?schema=${encodeURIComponent(schema)}&table=${encodeURIComponent(table)}`); } catch { /* the type column stays empty */ }
    if (!disposed) st.hooks.forEach((fn) => fn());
  }
  function ensureSourceTypes(node) {
    const todo = upstreamPgSources(st.model, node.id).filter((n) => !st.srcColsTried[sourceKey(n.config)]);
    if (todo.length) Promise.all(todo.map(loadSourceColumns)).then(() => { if (!disposed) st.hooks.forEach((fn) => fn()); });
  }

  // Asks the engine to check the whole DRAFT mapping (nothing is saved) with one node's settings changed by `mutate(config)`.
  // Used by the condition editor and the SQL editor: the engine's own messages are shown, there is no second parser in the browser.
  async function checkNode(node, mutate) {
    const copy = JSON.parse(JSON.stringify(st.model));
    mutate(M.getNode(copy, node.id).config);
    return post(`/mappings/${mappingId}/analyze`, { spec: M.toSpec(copy) });
  }

  // Validate in the Expression tab: the engine checks the whole DRAFT mapping (nothing is saved) with only this port's expression replaced,
  // and the answer is narrowed to this port. No second parser lives in the browser.
  async function checkExpression(node, port, text) {
    if (!port.name) return { ok: false, messages: ["Give the port a name first (on the Ports tab)."] };
    const copy = JSON.parse(JSON.stringify(st.model));
    const draft = M.getNode(copy, node.id).config.ports[node.config.ports.indexOf(port)];
    draft.expr = text;
    const r = await post(`/mappings/${mappingId}/analyze`, { spec: M.toSpec(copy) });
    return interpretCheck(r, node.id, port.name);
  }
  // Validate in the Joiner's Advanced Condition tab: the engine checks the whole DRAFT mapping with this text as the advanced condition. Nothing is saved.
  async function checkJoinCondition(node, text) {
    const copy = JSON.parse(JSON.stringify(st.model));
    const draft = M.getNode(copy, node.id);
    draft.config.condition_mode = "advanced"; draft.config.condition = text;
    const r = await post(`/mappings/${mappingId}/analyze`, { spec: M.toSpec(copy) });
    const mine = M.errorsByNode(r.errors || [])[node.id] || [];
    return { ok: mine.length === 0, messages: mine };
  }
  const colKey = (node) => `${node.config.connection || ""}|${node.config.object || ""}`;
  async function loadTargetColumns(node, quiet = false) {
    const c = node.config, id = connIds[c.connection];
    if (!id || !/^[^.]+\.[^.]+$/.test(c.object || "")) { if (!quiet) toast("Choose a connection and a table (schema.table) first", "error"); return; }
    const [schema, table] = c.object.split(".");
    st.colsTried[colKey(node)] = true;
    try {
      const cols = await get(`/connections/${id}/columns?schema=${encodeURIComponent(schema)}&table=${encodeURIComponent(table)}`);
      if (cols.length) st.targetCols[colKey(node)] = cols.map((x) => x.name);
      else if (!quiet) toast("No columns found: check the table name and your access", "error");
    } catch (e) { if (!quiet) toast(e.message, "error"); }
  }

  const BTN_ICON = { validate: "checkCircle", "run-draft": "play", publish: "rocket", "run-published": "play" };
  const btn = (label, action, handler, cls = "") => h("button", { class: `btn ${cls}`, type: "button", "data-action": action, disabled: st.busy, on: { click: handler } }, BTN_ICON[action] ? icon(BTN_ICON[action], 15) : null, label);

  function renderToolbar() {
    const blocked = M.saveBlockers(st.live.errors).length > 0;
    const published = st.versions.length ? `published: ${st.versions.map((v) => v.label).join(", ")}` : "not published yet";
    const status = st.versions.length ? statusBadge("published") : statusBadge("draft");
    mount(toolbar,
      h("div", { class: "dhead" },
        h("div", { class: "breadcrumbs", "aria-label": "Breadcrumb" },
          h("a", { class: "back", title: "Return to Mappings", href: `#/project/${data.project_id}/mappings${data.folder_id ? "/" + data.folder_id : ""}`, on: { click: (e) => { if (st.dirty && !window.confirm("You have unsaved changes. Leave anyway?")) e.preventDefault(); } } }, icon("chevronLeft", 15), "Mappings")),
        h("div", { class: "dtitle" }, h("span", { class: "micon" }, icon("flow", 18)), h("strong", { class: "mname" }, data.name), status,
          h("span", { class: "status", "data-role": "status" }, `revision ${st.rev}${st.dirty ? " · unsaved changes" : ""} · ${published}`))),
      h("span", { class: "spacer" }),
      h("button", { class: `btn ${st.dirty ? "primary" : ""}`, type: "button", "data-action": "save", disabled: st.busy || blocked, on: { click: () => guard(save) },
        title: blocked ? "Resolve the datatype or column name problems first (see the nodes marked in red)" : null }, icon("save", 15), "Save"),
      btn("Validate", "validate", () => guard(validate)),
      btn("Run draft", "run-draft", () => guard(() => run(true))),
      btn("Publish…", "publish", () => guard(publish)),
      btn("Run published", "run-published", () => guard(() => run(false)), "go"),
      can("asset.delete") ? btn("Delete…", "delete-mapping", () => deleteThisMapping(), "danger") : null);
  }

  // Deleting leaves the designer: unsaved changes go with the mapping, which the confirmation window says.
  function deleteThisMapping() {
    confirmDelete({ noun: "mapping", name: data.name, dependenciesPath: `/mappings/${mappingId}/dependencies`, deletePath: `/mappings/${mappingId}`,
      onDeleted: () => { st.dirty = false; window.location.hash = `#/project/${data.project_id}/mappings${data.folder_id ? "/" + data.folder_id : ""}`; } });
  }

  const palette = h("section", { class: "palette", "data-role": "palette" }, h("h3", {}, "Add to canvas"));
  for (const group of ["Sources", "Transformations", "Targets"]) {
    const box = h("div", { class: "palgroup" }, h("h4", {}, group));
    for (const [type, info] of M.paletteTypes(group)) {                      // A-Z by name; computed, so new transformations sort themselves
      box.appendChild(h("button", { class: "pal", type: "button", "data-add": type, draggable: "true", on: { click: () => addFromPalette(type),
        dragstart: (ev) => { if (ev.dataTransfer) { ev.dataTransfer.setData(DRAG_TYPE, type); ev.dataTransfer.setData("text/plain", type); ev.dataTransfer.effectAllowed = "copy"; } } } },
        nodeIcon(type, { info, size: 16 }), h("span", { class: "pal-label" }, info.label)));
    }
    palette.appendChild(box);
  }
  // M49: saved Mapplets of this project; picking one sets which definition the next "mapplet" node gets.
  let picked = null;
  const fill = (n) => { if (n.type === "mapplet" && picked) fillInstance(st.model, n, picked); };
  get(`/projects/${data.project_id}/mapplets`).then((list) => {
    const usable = (Array.isArray(list) ? list : []).filter((m) => m.definition);
    if (!usable.length) return;
    palette.appendChild(h("div", { class: "palgroup" }, h("h4", {}, "Mapplets"), usable.map((m) => h("button", { class: "pal", type: "button", "data-mapplet": m.name, draggable: "true",
      on: { click: () => { picked = m; addFromPalette("mapplet"); },
        dragstart: (ev) => { picked = m; if (ev.dataTransfer) { ev.dataTransfer.setData(DRAG_TYPE, "mapplet"); ev.dataTransfer.effectAllowed = "copy"; } } } },
      nodeIcon("mapplet", { info: M.typeInfo("mapplet"), size: 16 }), h("span", { class: "pal-label" }, m.name)))));
  }).catch(() => {});
  function addFromPalette(type) {
    const r = svg.getBoundingClientRect();
    const c = toCanvas(r.left + r.width / 2, r.top + r.height / 2);
    const jitter = (st.model.nodes.length % 5) * 24;
    const n = M.addNode(st.model, type, Math.round(c.x - W / 2 + jitter), Math.round(c.y - H / 2 + jitter));
    fill(n);
    st.dirty = true; renderToolbar(); scheduleAnalyze(); select({ kind: "node", id: n.id });
  }
  // M33: a palette entry can also be dragged onto the canvas; the node lands where it is dropped (clicking an entry still adds it in the middle).
  const dragType = (ev) => { const dt = ev.dataTransfer; if (!dt) return null; const v = dt.getData ? dt.getData(DRAG_TYPE) : ""; return v && M.NODE_TYPES[v] ? v : null; };
  const hasPaletteDrag = (ev) => !!(ev.dataTransfer && ev.dataTransfer.types && Array.from(ev.dataTransfer.types).includes(DRAG_TYPE));
  svg.addEventListener("dragover", (ev) => { if (hasPaletteDrag(ev)) { ev.preventDefault(); if (ev.dataTransfer) ev.dataTransfer.dropEffect = "copy"; } });
  svg.addEventListener("drop", (ev) => {
    const type = dragType(ev);
    if (!type) return;
    ev.preventDefault();
    const p = toCanvas(ev.clientX, ev.clientY);
    const n = M.addNode(st.model, type, Math.round(p.x - W / 2), Math.round(p.y - H / 2));
    fill(n);
    st.dirty = true; renderToolbar(); scheduleAnalyze(); select({ kind: "node", id: n.id });
  });

  // ---------- properties panel (below the canvas) ----------
  function renderPanel() {
    st.hooks = []; st.refreshLeaving = null;
    const tabs = h("div", { class: "tabs" }, [["node", "Properties"], ["preview", "Data Preview"], ["mapping", "Mapping"], ["results", "Results"]].map(([k, label]) =>
      h("button", { class: `tab${st.tab === k ? " active" : ""}`, type: "button", "data-tab": k, on: { click: () => { st.tab = k; renderPanel(); } } }, label)));
    let body;
    if (st.tab === "preview") body = previewBody();
    else if (st.tab === "mapping") body = mappingForm(st.model, touch);
    else if (st.tab === "results") body = renderResults(st.validation, st.run, (id) => { if (M.getNode(st.model, id)) select({ kind: "node", id }); });
    else body = propertiesBody();
    const bar = normalizerBar(tabs);                                     // M40: the Normalizer has its title and Delete above the tabs
    mount(panel, bar || tabs, h("div", { class: "pbody" }, body));
  }

  // M40: the Normalizer's header. It stays on every tab while the node is selected; its Delete asks first (the Delete key works as before).
  function normalizerBar(tabs) {
    const sel = st.sel, node = sel && sel.kind === "node" ? M.getNode(st.model, sel.id) : null;
    if (!node || node.type !== "normalizer") return null;
    const info = M.typeInfo(node.type);
    const ask = () => confirmRemove({ title: `Delete transformation “${node.id}”?`, message: "The node and its links are removed from the mapping.", action: "Delete transformation",
      onConfirm: () => { if (st.sel && st.sel.kind === "node" && st.sel.id === node.id) deleteSelection(); } });
    return h("div", { class: "nrm-bar", "data-role": "normalizer-bar" },
      h("div", { class: "nrm-title" },
        h("h3", { "data-role": "node-title" }, nodeIcon(node.type, { info, size: 18, className: "lg" }), h("span", {}, info.label)),
        h("button", { class: "btn danger", type: "button", "data-action": "delete", on: { click: ask } }, icon("trash", 15), "Delete")),
      tabs);
  }

  // The ONE "Fields leaving this node" section. An Expression node with ports lists its Output ports (kept current as you edit);
  // every other node lists the fields the engine worked out.
  function leavingSection(node, fields) {
    if (node.type === "expression" && Array.isArray(node.config.ports)) {
      const names = () => node.config.ports.filter((p) => p.output && p.name).map((p) => p.name);
      const box = h("div", { class: "chips" });
      const fill = () => { const now = names(); box.replaceChildren(...(now.length ? now.map((n) => h("span", { class: "chip static", "data-leaving": n }, n)) : [h("small", { class: "help" }, "none yet: tick Output on a port")])); };
      fill(); st.refreshLeaving = fill;
      return h("div", { class: "fieldlist", "data-role": "leaving" }, h("h4", {}, "Fields leaving this node"), box);
    }
    // Other nodes: the list the engine last worked out. It follows your edits (a Joiner's output columns, for example) and is absent while the engine cannot tell.
    const holder = h("div", { class: "leaving-slot" });
    const fill = () => {
      const now = st.live.fields[node.id];
      holder.replaceChildren(...(now ? [h("div", { class: "fieldlist", "data-role": "leaving" }, h("h4", {}, "Fields leaving this node"), h("p", {}, now.join(", ")))] : []));
    };
    fill(); st.hooks.push(fill);
    return holder;
  }

  // ---------- Data Preview (the tab next to Properties) ----------
  // The server runs the real operators on a sample of the sources, read-only, using the DRAFT you see (nothing needs saving).
  const previewKey = () => JSON.stringify({ spec: { ...M.toSpec(st.model), layout: undefined }, sample: pv.sample });   // moving a node changes nothing the data depends on
  function loadPreview(nodeId) {
    const key = previewKey(), seq = (pv.entries.get(nodeId) || {}).seq + 1 || 1;
    pv.entries.set(nodeId, { status: "loading", key, seq });
    const current = () => !disposed && (pv.entries.get(nodeId) || {}).seq === seq;       // a newer request (or leaving the page) makes this answer irrelevant
    const show = () => { if (current() && st.tab === "preview" && st.sel && st.sel.kind === "node" && st.sel.id === nodeId) renderPanel(); };
    post(`/mappings/${mappingId}/preview`, { spec: M.toSpec(st.model), node_id: nodeId, rows: SHOWN_ROWS, sample_rows: pv.sample })
      .then((data) => { if (current()) { pv.entries.set(nodeId, { status: "ready", key, seq, data }); show(); } })
      .catch((e) => {
        if (!current()) return;
        const denied = e instanceof ApiError && e.status === 403;
        pv.entries.set(nodeId, { status: denied ? "denied" : "error", key, seq, error: e && e.message ? e.message : "The preview could not be loaded." });
        show();
      });
  }
  function previewBody() {
    const sel = st.sel;
    if (!sel || sel.kind !== "node") return noNodeSelected();
    const node = M.getNode(st.model, sel.id);
    if (!node) return h("p", {}, "That node no longer exists.");
    if (can("asset.write")) {
      const have = pv.entries.get(node.id);
      if (!have || have.key !== previewKey()) loadPreview(node.id);                     // first visit, or the mapping / sample size changed since
    } else pv.entries.set(node.id, { status: "denied", key: previewKey(), seq: 1 });   // the server would refuse (asset.write): say so instead of asking
    const e = pv.entries.get(node.id), ports = pv.ports.get(node.id) || { in: 0, out: 0 };
    return dataPreviewTab({
      node, label: M.typeInfo(node.type).label, status: e.status, data: e.data, error: e.error, stale: e.key !== previewKey(), sample: pv.sample, ports,
      onRefresh: () => { loadPreview(node.id); renderPanel(); },
      onSample: (n) => { pv.sample = n; loadPreview(node.id); renderPanel(); },
      onPort: (kind, i) => { pv.ports.set(node.id, { ...ports, [kind]: i }); renderPanel(); },
    });
  }

  function propertiesBody() {
    const sel = st.sel;
    if (!sel) return h("p", { class: "help" }, "Click a node to edit it. Drag from a node's right dot to another node's left dot to link them. Drag the background to pan, scroll to zoom. Delete removes the selection.");
    if (sel.kind === "edge") {
      return h("div", {}, h("p", {}, `Link: ${sel.from}${sel.fromPort && sel.fromPort !== "out" ? ` (${sel.fromPort})` : ""} → ${sel.to}${M.inPortsOf((M.getNode(st.model, sel.to) || {}).type || "").length > 1 ? ` (${sel.port})` : ""}`), h("button", { class: "btn", type: "button", "data-action": "delete", on: { click: deleteSelection } }, "Delete link"));
    }
    const node = M.getNode(st.model, sel.id);
    if (!node) return h("p", {}, "That node no longer exists.");
    const info = M.typeInfo(node.type);
    const fields = st.live.fields;
    const idInput = h("input", { type: "text", value: node.id, "data-role": "node-id" });
    idInput.addEventListener("change", (e) => {
      const r = M.renameNode(st.model, node.id, e.target.value.trim());
      if (!r.ok) { toast(r.reason, "error"); e.target.value = node.id; return; }
      st.sel = { kind: "node", id: e.target.value.trim() }; touch(); renderPanel();
    });
    const ctx = {
      touch, refreshPanel: renderPanel, connections: connNames, connectionsByType, connectionList: () => conns, functions,
      fields: (port) => fieldsAt(node.id, port), onFields: (fn) => st.hooks.push(fn),
      targetColumns: () => st.targetCols[colKey(node)] || null,
      loadTargetColumns: async () => { await loadTargetColumns(node); },
      model: () => st.model,
      mappletVersions: async (name) => {
        const m = (await get(`/projects/${data.project_id}/mapplets`)).find((x) => x.name === name);
        return m ? (await get(`/mapplets/${m.id}`)).versions : [];
      },
      mapplet: (ref) => (st.model.base.mapplets || {})[ref] || null,
      lookupMeta: () => (st.live.meta || {})[node.id] || null,
      lookupColumns: () => st.lkpCols[lookupKey(node)] || null,
      refreshLookupSchema: async () => { await loadLookupColumns(node, true); await runAnalyze(); },
      idInput: node.type === "lookup" || node.type === "sql_transform" || node.type === "rank" || node.type === "web_service" || node.type === "transaction_control" || node.type === "masking" || node.type === "normalizer" || node.type === "sequence_generator" || node.type === "stored_procedure" ? idInput : null,
      model: st.model, checkNode, lookupFields: () => ((st.live.meta || {})[node.id] || {}).lookup_fields || null,
      analyzeNow: runAnalyze, editorState, checkExpression, incomingTypes: (n, port = "in") => incomingTypes(st.model, n.id, st.live.fields, st.srcCols, port), checkJoinCondition, ensurePanelShare: (r) => { if (st.ratio < r) setRatio(r); },   // not saved: your own divider position is kept for next time
      portTypes: (port) => portTypes(st.model, node.id, port, st.live.fields, st.srcCols),                  // datatypes arriving at one named input
      matchProblems: () => matchProblems(st.model, node.id, st.live.fields, st.srcCols),                    // Row Existence conditions between incompatible datatypes
      inferFlatten: (body) => post("/transformations/flatten/infer", body),          // describes sample JSON documents: structure, arrays, suggested columns
      parameters: () => (Array.isArray(st.model.base.parameters) ? st.model.base.parameters.filter((p) => p && p.name) : []),
      outLinks: (port) => st.model.edges.filter((e) => e.from === node.id && M.fromPortOf(e) === port).length,   // links leaving this node's output port
      lastStats: (n) => (st.run && st.run.result && st.run.result.nodes && st.run.result.nodes[n.id]) || null,   // what the last run reported for this node
      webServiceTest: (body) => post("/transformations/web_service/test", body),   // M33: Test API (one real request; nothing is saved)
      testSql: (n) => post(`/mappings/${mappingId}/preview`, { spec: M.toSpec(st.model), node_id: n.id, rows: SHOWN_ROWS, sample_rows: pv.sample }),   // M31: Test SQL = the Data Preview of this node
      engineMessages: (n) => (M.errorsByNode(st.live.errors)[n.id] || []),    // what the engine last said about this node (refreshed as you edit)
      nameProblem: (value) => M.renameProblem(st.model, node.id, value),
    };
    if (M.isDbTarget(M.concreteType(st.model, node)) && node.config.connection && node.config.object && !st.targetCols[colKey(node)] && !st.colsTried[colKey(node)]) {
      loadTargetColumns(node, true).then(() => st.hooks.forEach((fn) => fn()));
    }
    if (node.type === "expression" || node.type === "row_existence" || node.type === "joiner") ensureSourceTypes(node);
    if (node.type === "lookup") loadLookupColumns(node);
    const mine = node.type === "joiner" ? null : (M.errorsByNode(blockingAndValidation()))[node.id];   // the Joiner lists the engine's live messages itself
    const editing = node.type === "expression" && editorState(node).view === "expression";   // the Expression tab gets a compact header and more height
    return h("div", { class: `pnode${editing ? " editing" : ""}` },
      node.type === "normalizer" ? null : h("div", { class: "phead" },      // M40: the Normalizer's header is normalizerBar()
        h("h3", { "data-role": "node-title" }, nodeIcon(node.type, { info, size: 18, className: "lg" }), h("span", {}, info.label)),
        node.type === "lookup" || node.type === "sql_transform" || node.type === "rank" || node.type === "web_service" || node.type === "transaction_control" || node.type === "masking" || node.type === "normalizer" || node.type === "sequence_generator" || node.type === "stored_procedure" ? null : h("label", { class: "field idfield" }, h("span", { class: "flabel" }, "Node id"), idInput, h("small", { class: "help" }, "Appears in logs and run results.")),   // the Lookup shows it in its General card
        h("span", { class: "spacer" }),
        h("button", { class: "btn danger", type: "button", "data-action": "delete", on: { click: deleteSelection } }, "Delete node")),
      mine ? h("ul", { class: "errors" }, mine.map((m) => h("li", {}, m))) : null,
      nodeForm(node, ctx),
      node.type === "lookup" || node.type === "sql_transform" || node.type === "normalizer" ? null : leavingSection(node, fields));      // the Lookup's sticky Output Fields summary replaces the list
  }

  // ---------- actions ----------
  async function guard(fn) {
    if (st.busy) return;
    st.busy = true; renderToolbar();
    try { await fn(); }
    catch (e) {
      if (e instanceof ApiError) {
        toast(e.message, "error");
        const d = e.data && e.data.detail;
        if (d && typeof d === "object" && Array.isArray(d.errors)) { st.validation = { valid: false, errors: d.errors, revision: st.rev }; st.tab = "results"; renderCanvas(); renderPanel(); }
      } else { toast(`Unexpected error: ${e.message}`, "error"); throw e; }
    } finally { st.busy = false; renderToolbar(); }
  }
  async function save() {
    // A fresh check first: a datatype mismatch or a column name conflict stops the save (the server refuses it as well).
    await runAnalyze();
    const blockers = M.saveBlockers(st.live.errors);
    if (blockers.length) throw new ApiError(422, `The mapping cannot be saved until these are resolved: ${blockers.join("; ")}`, { detail: { message: "the mapping cannot be saved until these are resolved", errors: blockers } });
    const r = await put(`/mappings/${mappingId}/spec`, { spec: M.toSpec(st.model), note: "saved in designer", base_revision: st.rev });
    st.rev = r.revision; st.dirty = false; renderToolbar();
    toast(`Saved as revision ${r.revision}`, "ok");
  }
  async function ensureSaved() { if (st.dirty) await save(); }
  async function validate() {
    await ensureSaved();
    st.validation = await post(`/mappings/${mappingId}/validate`);
    if (st.validation.fields && Object.keys(st.validation.fields).length) st.live = { fields: st.validation.fields, portFields: st.validation.port_fields || {}, errors: st.validation.errors || [], meta: st.validation.meta || {} };
    st.tab = "results"; renderCanvas(); renderPanel();
    toast(st.validation.valid ? "The mapping is valid" : `${st.validation.errors.length} problem(s) found`, st.validation.valid ? "ok" : "error");
  }
  async function publish() {
    await ensureSaved();
    const label = window.prompt("Version label (letters, digits, . _ -), for example v1");
    if (!label) return;
    const p = await post(`/mappings/${mappingId}/publish`, { label: label.trim() });
    st.versions = (await get(`/mappings/${mappingId}`)).versions;
    toast(`Published revision ${p.revision} as ${p.label}`, "ok");
  }
  async function run(draft) {
    if (draft) await ensureSaved();
    st.run = await post(`/mappings/${mappingId}/run`, draft ? { draft: true } : {});
    st.tab = "results"; renderCanvas(); renderPanel();
    toast(`Run finished: ${st.run.status}`, st.run.status === "failed" ? "error" : "ok");
  }

  // ---------- assemble ----------
  const ctl = (ic, label, action, handler) => h("button", { class: "btn small", type: "button", "data-action": action, title: label, "aria-label": label, on: { click: handler } }, icon(ic, 16));
  const controls = h("div", { class: "zoomctl", role: "toolbar", "aria-label": "Canvas controls" },
    ctl("zoomIn", "Zoom in", "zoom-in", () => zoom(1.2)),
    ctl("zoomOut", "Zoom out", "zoom-out", () => zoom(1 / 1.2)),
    h("span", { class: "sep" }),
    ctl("fit", "Fit to screen", "fit", fit),
    ctl("layout", "Tidy layout", "tidy", () => { M.autoLayout(st.model, true); touch(); }));
  // Three sections: Mapping Explorer (left); canvas (top right) above a resizable divider; properties panel (bottom right).
  const explorer = mappingExplorer({ projectId: data.project_id, currentId: mappingId, isDisposed: () => disposed,
    onNavigate: (e) => { if (st.dirty && !window.confirm("You have unsaved changes. Leave anyway?")) e.preventDefault(); } });
  const splitter = h("div", { class: "splitter", role: "separator", "aria-orientation": "horizontal", tabindex: "0", "data-role": "splitter", title: "Drag to resize. Double-click to reset.", "aria-label": "Resize the properties panel" });
  const workspace = h("div", { class: "dworkspace", "data-role": "workspace" },
    h("section", { class: "dcanvas", "data-role": "canvas-section" }, h("div", { class: "canvas-wrap" }, svg, controls)),
    splitter, panel);
  st.ratio = loadRatio();
  function setRatio(r) {
    st.ratio = clampRatio(r);
    panel.style.flexBasis = `${(st.ratio * 100).toFixed(1)}%`;
    splitter.setAttribute("aria-valuenow", String(Math.round(st.ratio * 100)));
    splitter.setAttribute("aria-valuemin", String(Math.round(SPLIT.min * 100)));
    splitter.setAttribute("aria-valuemax", String(Math.round(SPLIT.max * 100)));
  }
  splitter.addEventListener("pointerdown", (ev) => { ev.preventDefault(); st.drag = { kind: "split" }; workspace.classList.add("resizing"); });
  splitter.addEventListener("dblclick", () => { setRatio(SPLIT.fallback); saveRatio(st.ratio); });
  splitter.addEventListener("keydown", (ev) => {
    const to = { ArrowUp: st.ratio + SPLIT.step, ArrowDown: st.ratio - SPLIT.step, Home: SPLIT.max, End: SPLIT.min }[ev.key];
    if (to === undefined) return;
    ev.preventDefault(); setRatio(to); saveRatio(st.ratio);
  });
  setRatio(st.ratio);
  mount(root, h("div", { class: "designer" }, toolbar, h("div", { class: "dbody" }, h("aside", { class: "sidebar", "data-role": "sidebar" }, explorer, palette), workspace)));
  fit(); renderToolbar(); renderCanvas(); renderPanel();
  runAnalyze();
  // M28: "#/mapping/<id>?node=<node>" (from the Data Lineage page) opens the mapping with that node selected.
  const wanted = Array.isArray(routeParams) && routeParams[1] ? decodeURIComponent(routeParams[1]) : null;
  if (wanted && M.getNode(st.model, wanted)) select({ kind: "node", id: wanted });

  return {
    analyzeNow: runAnalyze,
    cleanup() {
      disposed = true;
      closeModal(true);
      clearTimeout(analyzeTimer);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("beforeunload", onBeforeUnload);
    },
    state: st, // exposed for tests
  };
}
