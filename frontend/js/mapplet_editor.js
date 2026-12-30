// M50: visual Mapplet designer. Same graph rules (model.js) and transformation property forms (forms.js) as the mapping designer.
import { h, s, mount, toast } from "./ui.js";
import { get, post, put, can, loadPermissions } from "./api.js";
import { loadingState, iconPath } from "./components.js";
import * as M from "./model.js";
import { currentWorkspace } from "./pages.js";
import { lookOf, nodeIcon } from "./node_icons.js";
import { nodeForm } from "./forms.js";
import { newEditorState, interpretCheck } from "./expr_editor.js";
import { incomingTypes, portTypes, matchProblems } from "./types.js";

const W = 190, DRAG = "application/x-dataflowx-mapplet-node";

export async function mappletEditorPage(root, id) {
  mount(root, loadingState());
  await loadPermissions();
  const item = await get(`/mapplets/${id}`), def = item.versions[0].definition;
  const boundary = (type) => (g) => ({ id: g.id, type, config: { ports: g.ports } });
  const model = M.fromSpec({ spec_version: "1.0", layout: def.layout || {}, edges: def.edges,
    nodes: [...def.inputs.map(boundary("mapplet_input")), ...def.nodes, ...def.outputs.map(boundary("mapplet_output"))] });
  model.base.parameters = def.parameters || [];
  if (!def.layout) model.nodes.forEach((n, i) => { n.x = 20 + 240 * (i % 4); n.y = 30 + 130 * Math.floor(i / 4); });   // wraps, so Outputs stays in view
  let functions = { functions: [], operators: [] };
  try { const got = await get("/functions"); if (Array.isArray(got.functions)) functions = got; } catch { /* the function list is a convenience */ }
  let conns = [];
  try { const { current } = await currentWorkspace(); conns = await get(`/connections?workspace_id=${current.id}`); } catch { /* viewers may not list connections */ }
  const byName = Object.fromEntries(conns.map((c) => [c.name, c])), columns = {}, samples = {};
  model.connTypes = Object.fromEntries(conns.map((c) => [c.name, c.type]));
  const lookupKey = (n) => `${n.config.source?.connection || ""}|${n.config.source?.object || ""}`;
  async function loadLookup(n, force) {
    const sc = n.config.source || {}, c = byName[sc.connection], key = lookupKey(n);
    if (!c || c.type === "file" || !/^[^.]+\.[^.]+$/.test(sc.object || "") || (key in columns && !force)) return;
    columns[key] = null;
    const [schema, table] = sc.object.split(".");
    try { columns[key] = await get(`/connections/${c.id}/columns?schema=${encodeURIComponent(schema)}&table=${encodeURIComponent(table)}`); hooks.forEach((fn) => fn()); } catch { /* the type column stays empty */ }
  }
  let zoom = 1;
  const setZoom = (z) => { zoom = Math.min(2, Math.max(0.4, Math.round(z * 10) / 10)); draw(); };
  let selected = def.inputs[0].id, linkFrom = null, live = { fields: {}, errors: [] }, timer = null, hooks = [], dirty = false;
  const canvas = s("svg", { class: "canvas", tabindex: "0", "data-role": "mapplet-canvas" });
  const panel = h("section", { class: "panel", "data-role": "properties-panel", "aria-label": "Transformation properties", style: "flex:0 0 42%;overflow:auto;min-height:0" });
  const messages = h("ul", { role: "status" });

  const definition = (from = model) => {
    const spec = M.toSpec(from), groups = (type) => from.nodes.filter((n) => n.type === type).map((n) => ({ id: n.id, ports: n.config.ports }));
    return { ...def, parameters: from.base.parameters.filter((p) => p.name), layout: spec.layout, edges: spec.edges,
      nodes: spec.nodes.filter((n) => !["mapplet_input", "mapplet_output"].includes(n.type)), inputs: groups("mapplet_input"), outputs: groups("mapplet_output") };
  };
  // Check a draft of one node without saving, as the mapping designer does. Messages name the node as the forms expect.
  async function checkDraft(node, mutate) {
    const copy = JSON.parse(JSON.stringify(model)), draft = M.getNode(copy, node.id);
    mutate(draft.config, draft);
    const r = await post(`/projects/${item.project_id}/mapplets-analyze`, { definition: definition(copy) });
    return { ...r, errors: r.errors.map((m) => m.replace("[m__", "[")) };
  }
  const editors = new WeakMap();
  const editorState = (n) => { if (!editors.has(n)) editors.set(n, newEditorState()); return editors.get(n); };

  async function analyze() {
    try { live = await post(`/projects/${item.project_id}/mapplets-analyze`, { definition: definition() }); } catch (e) { live = { fields: {}, errors: [e.message] }; }
    mount(messages, ...(live.errors.length ? live.errors : ["No problems found."]).map((m) => h("li", {}, m)));
    hooks.forEach((fn) => fn());
  }
  const touch = () => { dirty = true; clearTimeout(timer); timer = setTimeout(analyze, 400); };
  const changed = () => { touch(); draw(); props(); };
  const incoming = (nodeId, port) => M.upstreamsOf(model, nodeId).filter((e) => !port || e.port === port).flatMap((e) => live.fields[e.from] || []);

  function add(type, x, y) { selected = M.addNode(model, type, x, y).id; changed(); }
  function remove() {
    model.nodes = model.nodes.filter((n) => n.id !== selected);
    model.edges = model.edges.filter((e) => e.from !== selected && e.to !== selected);
    selected = model.nodes[0].id; changed();
  }
  function link(to, toPort) {
    if (!linkFrom) return;
    const res = M.connect(model, linkFrom.from, to, toPort, linkFrom.port);
    linkFrom = null;
    if (!res.ok) toast(res.reason, "error");
    changed();
  }

  const at = (n, i, count) => n.y + (M.nodeHeight(n) * (i + 1)) / (count + 1);
  const inY = (n, port) => at(n, Math.max(0, M.inPortsOf(n).findIndex((p) => p.name === port)), M.inPortsOf(n).length);
  const outY = (n, port) => at(n, Math.max(0, M.outPortsOf(n).indexOf(port)), M.outPortsOf(n).length);
  function draw() {
    const lines = model.edges.flatMap((e, i) => {
      const a = M.getNode(model, e.from), b = M.getNode(model, e.to), x1 = a.x + W, y1 = outY(a, M.fromPortOf(e)), x2 = b.x, y2 = inY(b, e.toPort);
      const dx = Math.max(40, Math.abs(x2 - x1) / 2), d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      return [s("path", { class: "edge", d }), s("path", { class: "edge-hit", d, "data-edge": `${e.from}-${e.to}`, on: { click: () => { model.edges.splice(i, 1); changed(); } } }, s("title", {}, "Click to delete this link"))];
    });
    const boxes = model.nodes.map((n) => {
      const info = M.typeInfo(n.type), [color, ic] = lookOf(n.type, info), ins = M.inPortsOf(n), outs = M.outPortsOf(n), height = M.nodeHeight(n);
      const bad = live.errors.filter((m) => m.includes(`__${n.id}]`));
      const port = (cls, x, y, key, name, handlers) => s("circle", { class: `port ${cls}`, cx: x, cy: y, r: 7, [key]: `${n.id}:${name}`, on: handlers }, s("title", {}, name));
      return s("g", { class: `node${n.id === selected ? " selected" : ""}${bad.length ? " err" : ""}`, transform: `translate(${n.x} ${n.y})`, "data-node": n.id, on: { pointerdown: (ev) => press(ev, n) } },
        s("rect", { class: "box", width: W, height, rx: 10 }),
        s("rect", { class: "stripe", width: 5, height: height - 16, x: 0, y: 8, rx: 2.5, fill: color }),
        s("circle", { class: "nicon-bg", cx: 28, cy: 22, r: 13, fill: color }),
        s("g", { transform: "translate(19.5 13.5) scale(.72)" }, s("path", { class: "nicon", d: iconPath(ic), stroke: color })),
        s("text", { class: "t1", x: 48, y: 20 }, n.id.slice(0, 20)),
        s("text", { class: "t2", x: 48, y: 36 }, info.label),
        bad.length ? s("title", {}, bad.join("\n")) : null,
        ins.map((p, i) => port("port-in", 0, at(n, i, ins.length) - n.y, "data-in", p.name, {
          pointerdown: (ev) => ev.stopPropagation(), pointerup: () => link(n.id, p.name), click: () => link(n.id, p.name) })),
        outs.map((p, i) => port("port-out", W, at(n, i, outs.length) - n.y, "data-out", p, {
          pointerdown: (ev) => { ev.stopPropagation(); linkFrom = { from: n.id, port: p }; } })));
    });
    canvas.style.width = `max(100%, ${Math.max(...model.nodes.map((n) => n.x + W + 40)) * zoom}px)`;
    canvas.style.height = `max(100%, ${Math.max(...model.nodes.map((n) => n.y + 130)) * zoom}px)`;
    mount(canvas, s("g", { transform: `scale(${zoom})`, "data-zoom": String(zoom) }, ...lines, ...boxes));
  }
  function press(ev, n) {
    const sx = ev.clientX / zoom - n.x, sy = ev.clientY / zoom - n.y;
    selected = n.id; draw(); props(); canvas.focus();
    const move = (e) => { n.x = Math.max(0, e.clientX / zoom - sx); n.y = Math.max(0, e.clientY / zoom - sy); dirty = true; draw(); };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  }
  canvas.addEventListener("wheel", (ev) => { if (ev.ctrlKey) { ev.preventDefault(); setZoom(zoom + (ev.deltaY < 0 ? 0.1 : -0.1)); } });
  canvas.addEventListener("keydown", (ev) => {
    const n = M.getNode(model, selected);
    if (ev.key === "Delete" && n && !n.type.startsWith("mapplet_")) remove();
  });

  function portTable(n) {
    const out = n.type === "mapplet_output", ports = n.config.ports;
    const input = (p, key, label) => h("input", { value: p[key] ?? "", placeholder: label, "aria-label": label, on: { input: (e) => { if (e.target.value) p[key] = e.target.value; else delete p[key]; touch(); } } });
    const choose = (p, key, options, label) => h("select", { value: p[key] || "", "aria-label": label, on: { change: (e) => { p[key] = e.target.value; touch(); } } }, options.map((o) => h("option", { value: o }, o || "Choose field")));
    const btn = (label, fn) => h("button", { class: "btn small", type: "button", on: { click: () => { fn(); changed(); } } }, label);
    return [h("h3", {}, out ? "Output ports" : "Input ports"), h("table", { class: "table" }, h("thead", {}, h("tr", {}, ["Name", "Datatype", out ? "Fed by field" : "Default", "Nullable", "Description", ""].map((t) => h("th", {}, t)))),
      h("tbody", {}, ports.map((p, i) => h("tr", {}, [
      input(p, "name", "Port name"), choose(p, "type", M.COLUMN_TYPES, "Datatype"),
      out ? choose(p, "from", [...new Set(["", ...incoming(n.id), p.from || ""])], "Fed by field") : input(p, "default", "Default value"),
      h("input", { type: "checkbox", "aria-label": "Nullable", checked: p.nullable !== false, on: { change: (e) => { p.nullable = e.target.checked; touch(); } } }),
      input(p, "description", "Description"),
      h("span", {}, btn("Up", () => { if (i) ports.splice(i - 1, 2, p, ports[i - 1]); }), btn("Delete port", () => ports.splice(i, 1)))].map((c) => h("td", {}, c)))))),
    btn("Add port", () => ports.push({ name: `${out ? "OUT" : "IN"}_${ports.length + 1}`, type: "string" }))];
  }

  function paramTable() {
    const list = model.base.parameters;
    const input = (p, key, label) => h("input", { value: p[key] ?? "", placeholder: label, "aria-label": label, on: { input: (e) => { if (e.target.value) p[key] = e.target.value; else delete p[key]; touch(); } } });
    return [h("h3", {}, "Parameters"), ...list.map((p, i) => h("div", { "data-role": "parameter" }, input(p, "name", "Parameter name"),
      h("select", { "aria-label": "Parameter datatype", value: p.type || "string", on: { change: (e) => { p.type = e.target.value; touch(); } } }, M.COLUMN_TYPES.map((t) => h("option", { value: t }, t))),
      input(p, "default", "Parameter default"), h("button", { class: "btn small", type: "button", on: { click: () => { list.splice(i, 1); changed(); } } }, "Delete parameter"))),
    h("button", { class: "btn small", type: "button", "data-action": "add-parameter", on: { click: () => { list.push({ name: `p_${list.length + 1}`, type: "string", default: "" }); changed(); } } }, "Add parameter")];
  }

  const upTypes = (nodeId, port) => Object.assign({}, ...M.upstreamsOf(model, nodeId).filter((e) => !port || e.port === port).map((e) => live.types?.[e.from] || {}));

  // Data Preview: type a few sample input rows, see what leaves the selected transformation. Nothing is saved.
  function previewBox(n) {
    const out = h("div", { "data-role": "preview-result", style: "overflow-x:auto" });
    const table = (cols, rows) => h("table", { class: "table" }, h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))), h("tbody", {}, rows.map((r) => h("tr", {}, r.map((v) => h("td", {}, v === null ? "NULL" : String(v)))))));
    const grids = model.nodes.filter((x) => x.type === "mapplet_input").map((g) => {
      const rows = (samples[g.id] ||= [{}]), names = g.config.ports.map((p) => p.name);
      return h("div", { style: "overflow-x:auto" }, h("h4", {}, `Sample rows: ${g.id}`), table(names, rows.map((row) => names.map(() => ""))), 
        h("button", { class: "btn small", type: "button", on: { click: () => { rows.push({}); props(); } } }, "Add row"));
    });
    grids.forEach((grid, gi) => {
      const g = model.nodes.filter((x) => x.type === "mapplet_input")[gi];
      grid.querySelectorAll("tbody tr").forEach((tr, ri) => tr.querySelectorAll("td").forEach((td, ci) => {
        const name = g.config.ports[ci].name;
        mount(td, h("input", { "aria-label": `${name} row ${ri + 1}`, value: samples[g.id][ri][name] || "", on: { input: (e) => { samples[g.id][ri][name] = e.target.value; } } }));
      }));
    });
    const run = async () => {
      try {
        const res = await post(`/projects/${item.project_id}/mapplets-preview`, { definition: definition(), node_id: n.id, rows: samples });
        mount(out, ...(res.ok ? res.outputs.map((o) => table(o.columns.map((c) => c.name ?? c), o.rows.map((r) => (Array.isArray(r) ? r : o.columns.map((c) => r[c.name ?? c])))))
          : (res.validation_errors?.length ? res.validation_errors : [res.error || "Preview failed"]).map((m) => h("p", { role: "alert" }, m))));
      } catch (e) { mount(out, h("p", { role: "alert" }, e.message)); }
    };
    return h("details", { "data-role": "preview" }, h("summary", {}, "Data preview"), ...grids, h("button", { class: "btn primary", type: "button", "data-action": "preview", on: { click: run } }, "Run preview"), out);
  }

  function props() {
    const n = M.getNode(model, selected);
    hooks = [];
    if (n.type === "mapplet_input" || n.type === "mapplet_output") return mount(panel, messages, model.nodes.filter((x) => x.type === n.type).length > 1
      && h("button", { class: "btn small", type: "button", on: { click: remove } }, "Delete group"), ...portTable(n), ...(n.type === "mapplet_input" ? paramTable() : []));
    const ctx = { touch, refreshPanel: props, connections: conns.map((c) => c.name), connectionsByType: (kind) => conns.filter((c) => c.type === kind).map((c) => c.name), connectionList: () => conns, functions,
      fields: (port) => incoming(n.id, port), onFields: (fn) => hooks.push(fn), targetColumns: () => null, loadTargetColumns: async () => {},
      model, editorState, checkNode: checkDraft,
      checkExpression: async (x, port, text) => {
        if (!port.name) return { ok: false, messages: ["Give the port a name first (on the Ports tab)."] };
        const at = x.config.ports.indexOf(port);
        return interpretCheck(await checkDraft(x, (c) => { c.ports[at].expr = text; }), x.id, port.name);
      },
      checkJoinCondition: async (x, text) => {
        const r = await checkDraft(x, (c) => { c.condition_mode = "advanced"; c.condition = text; }), mine = M.errorsByNode(r.errors)[x.id] || [];
        return { ok: mine.length === 0, messages: mine };
      },
      incomingTypes: (x, port = "in") => ({ ...incomingTypes(model, x.id, live.fields, {}, port), ...upTypes(x.id, port) }),
      portTypes: (port) => ({ ...portTypes(model, n.id, port, live.fields, {}), ...upTypes(n.id, port) }), matchProblems: () => matchProblems(model, n.id, live.fields, {}),
      lookupFields: () => live.meta?.[n.id]?.lookup_fields || null, lookupColumns: () => columns[lookupKey(n)] || null,
      refreshLookupSchema: async () => { await loadLookup(n, true); await analyze(); },
      parameters: () => model.base.parameters.filter((p) => p.name), outLinks: (port) => model.edges.filter((e) => e.from === n.id && M.fromPortOf(e) === port).length,
      analyzeNow: analyze, ensurePanelShare: () => {}, lastStats: () => null, idInput: null,
      lookupMeta: () => live.meta?.[n.id] || null, engineMessages: () => live.errors.filter((m) => m.includes(`__${n.id}]`)), nameProblem: () => null };
    mount(panel, messages, h("h3", {}, `${M.typeInfo(n.type).label} (${n.id})`), h("button", { class: "btn small", type: "button", on: { click: remove } }, "Delete transformation"), nodeForm(n, ctx), previewBox(n));
    if (n.type === "lookup") loadLookup(n);
  }

  const pal = (attrs, type, label) => h("button", { class: "pal", type: "button", ...attrs }, nodeIcon(type, { info: M.typeInfo(type), size: 16 }), h("span", { class: "pal-label" }, label));
  const palette = h("section", { class: "palette", "data-role": "palette" }, h("h3", {}, "Add to canvas"), h("div", { class: "palgroup" }, h("h4", {}, "Transformations"),
    M.paletteTypes("Transformations").filter(([type]) => type !== "transaction_control").map(([type, info]) => pal({ "data-add": type, draggable: "true",
      on: { click: () => add(type, 260 + 20 * (model.nodes.length % 8), 80 + 40 * (model.nodes.length % 8)), dragstart: (ev) => ev.dataTransfer.setData(DRAG, type) } }, type, info.label))));
  const groupBox = h("div", { class: "palgroup" }, h("h4", {}, "Ports"));
  palette.appendChild(groupBox);
  for (const [type, label] of [["mapplet_input", "Add input group"], ["mapplet_output", "Add output group"]])
    groupBox.appendChild(pal({ "data-group": type, on: { click: () => add(type, 20, 40 + 70 * (model.nodes.length % 5)) } }, type, label));
  canvas.addEventListener("dragover", (ev) => ev.preventDefault());
  canvas.addEventListener("drop", (ev) => {
    const type = ev.dataTransfer.getData(DRAG), r = canvas.getBoundingClientRect();
    if (type) { ev.preventDefault(); add(type, (ev.clientX - r.left) / zoom, (ev.clientY - r.top) / zoom); }
  });
  const save = async () => {
    try {
      const res = await put(`/mapplets/${id}`, { name: item.name, description: item.description, definition: definition() });
      dirty = false; toast(`Saved version ${res.version}. Mappings keep their current version.`);
    } catch (e) { toast(e.message, "error"); }
  };

  const toolbar = h("div", { class: "toolbar" }, h("a", { class: "btn", href: "#/mapplets" }, "Back to Mapplets"), h("strong", {}, item.name),
    h("button", { class: "btn", type: "button", on: { click: analyze } }, "Validate"),
    h("button", { class: "btn small", type: "button", title: "Zoom out", "data-action": "zoom-out", on: { click: () => setZoom(zoom - 0.1) } }, "−"),
    h("button", { class: "btn small", type: "button", title: "Actual size", on: { click: () => setZoom(1) } }, "100%"),
    h("button", { class: "btn small", type: "button", title: "Zoom in", "data-action": "zoom-in", on: { click: () => setZoom(zoom + 0.1) } }, "+"),
    can("asset.write") && h("button", { class: "btn primary", type: "button", "data-action": "save", on: { click: save } }, "Save new version"));
  const splitter = h("div", { class: "splitter", role: "separator", "aria-orientation": "horizontal", title: "Drag to resize" });
  const workspace = h("div", { class: "dworkspace" },
    h("section", { class: "dcanvas", "data-role": "canvas-section", style: "flex:1;display:flex;min-height:0" }, h("div", { class: "canvas-wrap", style: "overflow:auto" }, canvas)),
    splitter, panel);
  splitter.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    const move = (e) => { const r = workspace.getBoundingClientRect(); panel.style.flexBasis = `${Math.min(75, Math.max(15, (100 * (r.bottom - e.clientY)) / r.height))}%`; };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  });
  mount(root, h("div", { class: "designer" }, toolbar, h("div", { class: "dbody" }, h("aside", { class: "sidebar", style: "overflow:auto" }, palette), workspace)));
  draw(); props(); await analyze();
  const warn = (e) => { if (dirty) e.preventDefault(); };
  window.addEventListener("beforeunload", warn);
  return { cleanup: () => { clearTimeout(timer); window.removeEventListener("beforeunload", warn); } };
}
