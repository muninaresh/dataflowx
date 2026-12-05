// M28: the Data Lineage page (#/lineage). Pick folder → mapping → target instance → target column, press Submit and the server traces that
// column back to its sources from the saved mapping (static: nothing is run). Results: a graph or a Detailed Lineage table (switchable, the
// selection is kept), a details panel for the selected node or port, the lineage steps and a plain-language explanation.
import { h } from "./ui.js";
import { toast } from "./ui.js";
import { get, post, session, loadPermissions } from "./api.js";
import { icon, pageHeader, card, button, iconButton, statusBadge, emptyState, loadingState, errorState, tabBar } from "./components.js";
import { nodeIcon } from "./node_icons.js";
import { createGraph } from "./lineage_graph.js";
import * as L from "./lineage_logic.js";

const STATUS_TONE = { resolved: "ok", partial: "warn", unresolved: "bad" };
const pill = (status) => h("span", { class: `lin-status ${status}`, "data-role": "lineage-status", "data-status": status }, icon(status === "resolved" ? "checkCircle" : status === "partial" ? "alert" : "xCircle", 14), L.STATUS_LABEL[status] || status);

const kv = (rows) => h("dl", { class: "lin-kv" }, rows.filter(([, v]) => v !== null && v !== undefined && v !== "").flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));

/** An expression drawn with syntax colours; the fields the selected port reads are marked. */
export function expressionView(text, depNames = []) {
  if (!text) return h("div", { class: "help" }, "This step has no expression.");
  return h("pre", { class: "lin-expr", "data-role": "lineage-expression" }, L.highlightExpression(text, depNames).map((t) => (t.t === "ws" ? t.v : h("span", { class: `tok tok-${t.t}${t.dep ? " dep" : ""}`, title: t.dep ? "an input of this column" : null }, t.v))));
}

export async function lineagePage(root, routeParams) {
  await loadPermissions();
  const st = {
    places: [], sel: { folder: "", mapping: "", target: "", column: "" }, targets: null, targetsLoading: false, colQuery: "", live: false, error: null, formError: null,
    busy: false, lin: null, mappingInfo: null, view: "graph", context: true, tab: "overview", picked: null, order: "target-first", dq: "", disposed: false,
  };
  let graph = null, seq = 0;

  const me = h("div", { class: "page lineage-page", "data-role": "lineage-page" });
  root.appendChild(me);

  // ---------- data ----------
  async function loadCatalog() {
    const list = await get("/workspaces");
    const want = (session.get() || {}).workspaceId;
    const ws = list.find((w) => w.id === want) || list[0];
    if (!ws) { st.places = []; return; }
    const r = await get(`/lineage/catalog?workspace_id=${ws.id}`);
    st.places = r.places || [];
  }
  const place = () => st.places.find((p) => p.key === st.sel.folder);
  const mappingsHere = () => (place() ? place().mappings : []);
  const target = () => (st.targets || []).find((t) => t.node === st.sel.target);

  async function pickMapping(id) {
    const my = ++seq;
    st.sel.mapping = id; st.sel.target = ""; st.sel.column = ""; st.targets = null; st.formError = null; st.colQuery = "";
    if (id) {
      st.targetsLoading = true; renderForm();
      try {
        const r = await get(`/mappings/${id}/lineage/targets${st.live ? "?live=true" : ""}`);
        if (my !== seq || st.disposed) return;
        st.targets = r.targets || [];
        if (st.targets.length === 1) st.sel.target = st.targets[0].node;
      } catch (e) { if (my === seq) { st.targets = []; st.formError = e.message; } }
      st.targetsLoading = false;
    }
    renderForm();
  }

  async function submit() {
    const bad = L.validateSelection(st.sel);
    if (bad) { st.formError = bad; renderForm(); return; }
    st.formError = null; st.busy = true; st.error = null; renderForm(); renderResult();
    try {
      const r = await post(`/mappings/${st.sel.mapping}/lineage`, { target_node: st.sel.target, target_column: st.sel.column, live: st.live });
      if (st.disposed) return;
      st.lin = r; st.mappingInfo = r.mapping || null; st.picked = null; st.tab = "overview"; st.dq = "";
      const t = (r.nodes || []).find((n) => n.id === st.sel.target);
      const p = t && (t.ports || []).find((x) => x.selected);
      if (t && p) st.picked = { kind: "port", node: t.id, port: p.id };
    } catch (e) { st.lin = null; st.error = e.message; }
    st.busy = false; renderForm(); renderResult();
  }

  // ---------- selection panel ----------
  const formHost = h("div", { class: "lin-form", "data-role": "lineage-form" });
  const colHost = h("div", { class: "lin-cols", role: "listbox", "aria-label": "Target columns", "data-role": "lineage-columns" });
  function renderCols() {
    const tg = target(), cols = L.columnOptions(tg, st.colQuery);
    colHost.replaceChildren(...(!tg ? [h("div", { class: "help lin-empty" }, st.targetsLoading ? "Loading targets…" : "Choose a target instance to list its columns.")] :
      cols.length ? cols.map((c) => h("button", { type: "button", role: "option", class: `lin-col${st.sel.column === c.name ? " active" : ""}`, "aria-selected": st.sel.column === c.name ? "true" : "false", "data-column": c.name, on: { click: () => { st.sel.column = c.name; st.formError = null; renderCols(); } } },
        h("span", { class: "n" }, c.name), h("span", { class: "t" }, c.datatype || "unknown type"))) :
        [h("div", { class: "help lin-empty" }, tg.columns.length ? "No column matches the search." : "This target has no mapped columns.")]));
  }
  function renderForm() {
    const folders = L.folderOptions(st.places);
    const tg = target();
    const select = (role, label, value, options, onChange, disabled, placeholder) => h("label", { class: "lin-field" }, h("span", { class: "flabel" }, label),
      h("select", { value, disabled, "data-role": role, "aria-label": label, on: { change: (e) => onChange(e.target.value) } }, h("option", { value: "" }, placeholder), options.map(([v, l, t]) => h("option", { value: v, title: t }, l))));
    const search = h("input", { type: "text", value: st.colQuery, placeholder: "Search column or datatype", "aria-label": "Search target column", "data-role": "lineage-column-search", disabled: !tg,
      on: { input: (e) => { st.colQuery = e.target.value; renderCols(); } } });
    formHost.replaceChildren(...[
      select("lineage-folder", "Folder", st.sel.folder, folders.map((f) => [f.key, f.label, f.title]), (v) => { st.sel = { folder: v, mapping: "", target: "", column: "" }; st.targets = null; st.formError = null; renderForm(); }, false, "Select a folder"),
      select("lineage-mapping", "Mapping", st.sel.mapping, mappingsHere().map((m) => [m.id, m.name]), pickMapping, !place(), place() ? (mappingsHere().length ? "Select a mapping" : "No mappings in this folder") : "Select a folder first"),
      select("lineage-target", "Target instance", st.sel.target, (st.targets || []).map((t) => [t.node, `${t.node} · ${t.type_label || t.type}`]), (v) => { st.sel.target = v; st.sel.column = ""; st.colQuery = ""; st.formError = null; renderForm(); }, !st.targets || !st.targets.length, st.targets && !st.targets.length ? "This mapping has no targets" : "Select a target instance"),
      h("div", { class: "lin-field" }, h("span", { class: "flabel" }, "Target column"), h("label", { class: "searchbox" }, icon("search", 16), search), colHost),
      st.formError ? h("div", { class: "lin-formerror", role: "alert", "data-role": "lineage-form-error" }, icon("alert", 14), st.formError) : null,
      h("div", { class: "lin-submitcol" }, h("label", { class: "lin-check help", title: "Also read the live column lists of the connections (needs the asset.write permission). Off: only the saved mapping is used." },
        h("input", { type: "checkbox", checked: st.live, "data-role": "lineage-live", on: { change: (e) => { st.live = !!e.target.checked; if (st.sel.mapping) pickMapping(st.sel.mapping); } } }), " Use live column lists"), h("div", { class: "lin-actions" }, button(st.busy ? "Tracing…" : "View Lineage", { variant: "primary", icon: "refresh", action: "lineage-submit", disabled: st.busy, onClick: submit })))].filter(Boolean));
    renderCols();
  }

  // ---------- result ----------
  const resultHost = h("div", { class: "lin-result", "data-role": "lineage-result" });
  function pickedInfo() {
    const lin = st.lin;
    if (!lin || !st.picked) return null;
    const node = (lin.nodes || []).find((n) => n.id === st.picked.node);
    if (!node) return null;
    const port = st.picked.kind === "port" ? (node.ports || []).find((p) => p.id === st.picked.port) : null;
    return { node, port };
  }

  function select(sel) { st.picked = sel; if (graph) graph.select(sel, false); renderDetails(); renderSteps(); if (st.view === "table") renderTable(); }

  function openDesigner(nodeId) {
    const n = (st.lin.nodes || []).find((x) => x.id === nodeId);
    const target = n && n.designer_node;
    if (!target) { toast("This step has no node in the mapping (it is derived from an override query or a lookup).", "info"); return; }
    window.location.hash = `#/mapping/${st.sel.mapping}?node=${encodeURIComponent(target)}`;
  }

  const graphHost = h("div", { class: "lin-graph", "data-role": "lineage-graph" });
  const tableHost = h("div", { class: "lin-table", "data-role": "lineage-table" });
  const detailsHost = h("div", { class: "lin-details", "data-role": "lineage-details" });
  const stepsHost = h("div", { class: "lin-steps", "data-role": "lineage-steps" });
  const sideHosts = { steps: h("div", { class: "lin-panelhost" }), details: h("div", { class: "lin-panelhost" }), summary: h("div", { class: "lin-panelhost" }) };

  function renderResult() {
    if (graph) { graph.destroy(); graph = null; }
    const lin = st.lin;
    if (st.busy) { resultHost.replaceChildren(loadingState("Tracing the column through the mapping…")); return; }
    if (st.error) { resultHost.replaceChildren(errorState(st.error)); return; }
    if (!lin) { resultHost.replaceChildren(emptyState({ icon: "flow", title: "Trace a column back to its sources", text: "Choose a folder, mapping, target instance and column, then press Submit. The lineage is read from the saved mapping; nothing is executed." })); return; }
    const sum = L.summarize(lin);
    const head = h("div", { class: "lin-head" },
      h("div", { class: "lin-title" }, icon("lineage", 26), h("div", {}, h("h3", {}, `Column Lineage: ${lin.target.column}`), h("span", { class: "help" }, "Complete journey of this column from source to target")), pill(lin.status),
        lin.cache && lin.cache.hit ? h("span", { class: "lin-cache", title: "Served from the lineage cache (the mapping has not changed)" }, "cached") : null),
      h("div", { class: "lin-tools" },
        h("div", { class: "seg", role: "tablist", "aria-label": "View" },
          ["graph", "table"].map((v) => h("button", { type: "button", role: "tab", class: `segbtn${st.view === v ? " active" : ""}`, "data-view": v, "aria-selected": st.view === v ? "true" : "false", on: { click: () => setView(v) } }, v === "graph" ? "Graph view" : "Detailed lineage"))),
        h("label", { class: "lin-check help" }, h("input", { type: "checkbox", checked: st.context, "data-role": "lineage-context", on: { change: (e) => { st.context = !!e.target.checked; if (graph) graph.setContext(st.context); if (st.view === "table") renderTable(); } } }), " Show context"),
        h("div", { class: "lin-zoomtools" }, iconButton("zoomIn", "Zoom in", { action: "lineage-zoom-in", onClick: () => graph && graph.zoomIn() }), iconButton("zoomOut", "Zoom out", { action: "lineage-zoom-out", onClick: () => graph && graph.zoomOut() }),
          iconButton("fit", "Fit to screen", { action: "lineage-fit-icon", onClick: () => graph && graph.fit() }),
          button("Fit to Screen", { small: true, action: "lineage-fit", onClick: () => graph && graph.fit() }), button("Expand All", { small: true, action: "lineage-expand", onClick: () => graph && graph.expandAll() }), button("Collapse All", { small: true, action: "lineage-collapse", onClick: () => graph && graph.collapseAll() }))));
    const alerts = [];
    if (lin.status !== "resolved") alerts.push(h("div", { class: `lin-alert ${lin.status}`, role: "status", "data-role": "lineage-alert" }, icon("alert", 16),
      h("div", {}, h("strong", {}, lin.status === "partial" ? "Partly resolved." : "Not resolved."), " ",
        [...(lin.problems || []).filter((p) => !p.context).slice(0, 4).map((p) => `${p.node_name || p.node}${p.port ? `.${String(p.port).split(":").pop()}` : ""}: ${p.message}`), ...(lin.warnings || []).slice(0, 2)].map((m) => h("div", { class: "lin-problem" }, m)))));
    const canvas = h("section", { class: "card lin-canvascard" }, head, h("div", { class: "lin-canvaswrap" }, graphHost, tableHost));
    resultHost.replaceChildren(...alerts, canvas, h("div", { class: "lin-below" }, sideHosts.steps, sideHosts.details, sideHosts.summary));
    setView(st.view, true);
    renderDetails(); renderSteps(); renderSide();
  }

  function setView(v, force) {
    if (v === st.view && !force) return;
    st.view = v;
    for (const b of resultHost.querySelectorAll ? resultHost.querySelectorAll("[data-view]") : []) { if (b.getAttribute("data-view") === v) b.classList.add("active"); else b.classList.remove("active"); b.setAttribute("aria-selected", b.getAttribute("data-view") === v ? "true" : "false"); }
    if (v === "graph") {
      graphHost.removeAttribute("hidden"); tableHost.setAttribute("hidden", "");
      if (!graph) {
        graphHost.replaceChildren();
        graph = createGraph(graphHost, st.lin, { onSelect: (sel) => select(sel), onOpenDesigner: openDesigner, showContext: st.context });
        if (st.picked) graph.select(st.picked, false);
      }
    } else { graphHost.setAttribute("hidden", ""); tableHost.removeAttribute("hidden"); renderTable(); }
  }

  const graphControls = () => h("div", { class: "lin-zoom" },
    iconButton("zoomIn", "Zoom in", { action: "lineage-zoom-in", onClick: () => graph && graph.zoomIn() }), iconButton("zoomOut", "Zoom out", { action: "lineage-zoom-out", onClick: () => graph && graph.zoomOut() }),
    iconButton("fit", "Fit to screen", { action: "lineage-fit", onClick: () => graph && graph.fit() }),
    button("Expand all", { small: true, action: "lineage-expand", onClick: () => graph && graph.expandAll() }), button("Collapse all", { small: true, action: "lineage-collapse", onClick: () => graph && graph.collapseAll() }));

  function renderTable() {
    const rows = L.detailRows(st.lin, { context: st.context, order: st.order, query: st.dq });
    const search = h("input", { type: "text", value: st.dq, placeholder: "Filter steps", "aria-label": "Filter steps", "data-role": "lineage-table-search", on: { input: (e) => { st.dq = e.target.value; renderTable(); const again = tableHost.querySelector ? tableHost.querySelector("[data-role=lineage-table-search]") : null; if (again) again.focus(); } } });
    const tbl = h("table", { class: "grid lin-grid" }, h("thead", {}, h("tr", {}, L.DETAIL_COLUMNS.map((c) => h("th", {}, c)))),
      h("tbody", {}, rows.map((r) => h("tr", { class: `${st.picked && st.picked.node === r.node && st.picked.port === r.port ? "active " : ""}${r.context ? "context " : ""}st-${r.status}`, "data-step": r.step, on: { click: () => select({ kind: "port", node: r.node, port: r.port }) } },
        h("td", {}, String(r.step)), h("td", {}, h("strong", {}, r.instance)), h("td", {}, r.type), h("td", {}, r.input || "—"), h("td", {}, h("span", {}, r.output), r.kind ? h("small", { class: "lin-kind" }, L.kindLabel(r.kind)) : null),
        h("td", {}, r.expression ? expressionView(r.expression, r.input.split(", ")) : "—"), h("td", {}, r.upstream || "—"), h("td", {}, r.info || "—")))));
    tableHost.replaceChildren(...[h("div", { class: "lin-tablebar" }, h("label", { class: "searchbox" }, icon("search", 16), search),
      button(st.order === "target-first" ? "Target → source" : "Source → target", { small: true, action: "lineage-order", onClick: () => { st.order = st.order === "target-first" ? "source-first" : "target-first"; renderTable(); } }),
      button("Export CSV", { small: true, icon: "download", action: "lineage-export", onClick: exportCsv })),
      h("div", { class: "tablewrap" }, tbl), rows.length ? null : h("div", { class: "help lin-empty" }, "No step matches.")].filter(Boolean));
  }

  function exportCsv() {
    const rows = L.detailRows(st.lin, { context: st.context, order: st.order });
    try {
      const blob = new Blob([L.detailCsv(rows)], { type: "text/csv" });
      const a = h("a", { href: URL.createObjectURL(blob), download: `lineage_${st.lin.target.node}_${st.lin.target.column}.csv` });
      document.body.appendChild(a); a.click(); a.remove();
    } catch { toast("Could not create the file", "error"); }
  }

  // ---------- details ----------
  function renderDetails() {
    const info = pickedInfo();
    if (!info) { detailsHost.replaceChildren(h("div", { class: "lin-dhead" }, h("strong", {}, "Details")), h("div", { class: "help lin-empty" }, "Click a node or a column in the graph (or a row of the table) to see how it is computed.")); return; }
    const { node, port } = info;
    const tabs = [["overview", "Overview"], ["expression", "Expression"], ["configuration", "Configuration"], ["dependencies", "Dependencies"]];
    const head = h("div", { class: "lin-dhead" }, nodeIcon(node.kind === "target" ? "target" : node.kind === "source" ? "source" : node.type, { size: 16 }),
      h("div", {}, h("strong", {}, port ? `${node.name}.${port.name}` : node.name), h("small", {}, node.type_label || node.type)), pill(port ? port.status : node.status),
      node.designer_node ? button("Open in designer", { small: true, action: "lineage-open-designer", onClick: () => openDesigner(node.id) }) : null);
    detailsHost.replaceChildren(head, tabBar(tabs, st.tab, (k) => { st.tab = k; renderDetails(); }, "tabs lin-tabs"), h("div", { class: "lin-dbody", "data-tab-body": st.tab }, detailBody(node, port)));
  }

  function detailBody(node, port) {
    if (st.tab === "expression") {
      const deps = port ? L.depColumns(port).value.map((d) => d.column) : [];
      return h("div", {}, port ? expressionView(port.expression || (port.props && (port.props.condition || port.props.expression)) || "", deps) : expressionView(node.props && (node.props.condition || node.props.expression), []),
        port && port.description ? h("p", { class: "help" }, port.description) : null,
        deps.length ? h("p", { class: "help" }, "Highlighted names are the inputs this column reads: ", deps.join(", ")) : null);
    }
    if (st.tab === "configuration") {
      const fmt = (v) => (Array.isArray(v) ? v.map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join("; ") : v && typeof v === "object" ? JSON.stringify(v) : v === null || v === undefined ? "" : String(v));
      return kv([...Object.entries({ ...(node.props || {}), ...((port && port.props) || {}) }).map(([k, v]) => [k.replace(/_/g, " "), fmt(v)])]);
    }
    if (st.tab === "dependencies") {
      if (!port) return h("div", { class: "help" }, "Select a column to see what it depends on.");
      const d = L.depColumns(port);
      const row = (x) => h("li", {}, h("button", { type: "button", class: "linkbtn", on: { click: () => { const e = (st.lin.edges || []).find((ed) => ed.to_node === node.id && ed.to_port === x.port); if (e) select({ kind: "port", node: e.from_node, port: e.from_port }); } } }, x.column), h("small", { class: "help" }, ` ${(L.ROLE_TEXT[x.role] || x.role)}`));
      return h("div", {}, h("h4", {}, "Value comes from"), d.value.length ? h("ul", { class: "lin-deps" }, d.value.map(row)) : h("p", { class: "help" }, port.origin ? `Nothing upstream (${port.origin}).` : "No upstream column."),
        h("h4", {}, "Context (changes which rows, not the value)"), d.context.length ? h("ul", { class: "lin-deps" }, d.context.map(row)) : h("p", { class: "help" }, "None."));
    }
    const phys = port && port.physical;
    const inputs = port ? L.depColumns(port).value.map((d) => d.column).join(", ") : "";
    return kv([["Output Field", port && port.name], ["Expression", port && port.expression ? expressionView(port.expression, inputs.split(", ")) : null], ["Input Columns", inputs], ["Kind", port ? L.kindLabel(port.kind) : node.type_label], ["Datatype", port && port.datatype], ["Status", L.STATUS_LABEL[(port || node).status]],
      ["What happens", port && port.description], ["Source", phys && [phys.connection, phys.object || phys.path, phys.column].filter(Boolean).join(" · ")], ["Assumption", port && port.assumed],
      ["Not resolved", port && port.unresolved], ["Notes", port && (port.notes || []).join(" ")]]);
  }

  // ---------- steps / explanation / summary ----------
  function renderSteps() {
    const steps = (st.lin.steps || []).filter((s) => st.context || !s.context);
    stepsHost.replaceChildren(h("ol", { class: "lin-steplist" }, steps.map((s) => h("li", { class: `${st.picked && st.picked.node === s.node && st.picked.port === s.port ? "active " : ""}st-${s.status}${s.context ? " context" : ""}`, "data-step": s.step },
      h("button", { type: "button", on: { click: () => select({ kind: "port", node: s.node, port: s.port }) } }, h("span", { class: "no" }, String(s.step)), h("span", { class: "tx" }, h("strong", {}, s.node_name), h("small", {}, `${s.type_label} · ${s.output}${s.kind ? ` · ${L.kindLabel(s.kind)}` : ""}`)))))));
  }

  function renderSide() {
    const lin = st.lin, sum = L.summarize(lin);
    const src = (lin.source_columns || []).filter((c) => !c.context);
    const t = lin.target;
    const originLabel = { source: "Direct from source", constant: "Constant value", system: "System value", generated: "Generated value" };
    const root = (lin.nodes || []).find((n) => n.id === t.node);
    const tp = root && (root.ports || []).find((p) => p.selected);
    const origin = originLabel[(tp && tp.origin) || ""] || (tp && tp.kind ? `${L.kindLabel(tp.kind)} value` : "");
    sideHosts.steps.replaceChildren(card({ title: "Lineage Steps", body: stepsHost, className: "lin-panel", role: "lineage-steps-card" }));
    sideHosts.details.replaceChildren(card({ title: "Transformation Details", body: detailsHost, className: "lin-panel lin-detailscard", role: "lineage-details-card" }));
    sideHosts.summary.replaceChildren(card({ title: "Selected Column Summary", className: "lin-panel", role: "lineage-summary", body: h("div", {},
      kv([["Target Column", t.column], ["Target Table", t.object || t.path || t.node], ["Data Type", t.datatype], ["Origin", origin], ["Lineage Status", pill(lin.status)]]),
      h("div", { class: "lin-srcbox", "data-role": "lineage-sources" }, h("h4", {}, "Source Columns Involved"),
        src.length ? h("ul", { class: "lin-srclist" }, src.map((c) => h("li", { class: `st-${c.status}` }, icon(c.status === "resolved" ? "checkCircle" : "alert", 15), [c.table || c.path || c.instance, c.column].filter(Boolean).join(".")))) : h("p", { class: "help" }, "No original source column was found.")),
      sum.assumptions ? h("p", { class: "help" }, `Assumptions: ${(lin.assumptions || []).join(" • ")}`) : null,
      h("div", { class: "lin-srcbox" }, h("h4", {}, "Logic Explanation"), h("ol", { class: "lin-explain", "data-role": "lineage-explanation" }, (lin.explanation || []).map((e) => h("li", { class: e.level || "", on: { click: () => e.port && e.node && select({ kind: "port", node: e.node, port: e.port }) } }, e.text)))))}));
  }

  // ---------- go ----------
  me.appendChild(pageHeader({ title: "Data Lineage", description: "Trace a target column back to its original source columns, step by step, from the saved mapping." }));
  me.appendChild(h("div", { class: "lin-layout" }, h("section", { class: "lin-select card" }, formHost), resultHost));
  renderForm(); renderResult();
  try { await loadCatalog(); } catch (e) { st.formError = `Could not load the folders: ${e.message}`; }
  renderForm();
  if (st.places.length === 0 && !st.formError) formHost.appendChild(h("div", { class: "help lin-empty" }, "There are no mappings in this workspace yet."));
  return { cleanup: () => { st.disposed = true; if (graph) graph.destroy(); }, state: st };
}
