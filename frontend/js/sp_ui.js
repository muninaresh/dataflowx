// M38: the Stored Procedure transformation's properties panel.
// Cards: A General, B Connection (type, connection, schema, procedure, browse, refresh metadata), C Procedure parameters (the grid), D Result set,
// E Execution settings (with the last run's facts), F Advanced settings, G Ports (what arrives, what leaves), then the list of problems.
// Same card look and hooks as the other panels (lkp-card, lkp-field, lkp-table): ctx.touch, ctx.fields("in"), ctx.onFields, ctx.incomingTypes, ctx.connectionList,
// ctx.engineMessages, ctx.lastStats, ctx.lookupMeta (what the engine reports about this node: does the routine exist, did its signature change), ctx.idInput.
// The only server calls are the connection's own metadata routes (schemas, procedures, procedure, procedure/probe). Imported by forms.js; must not import forms.js.
import { h } from "./ui.js";
import { icon } from "./components.js";
import { get, post } from "./api.js";
import * as L from "./sp_logic.js";

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title)), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const checkEl = (checked, onChange, attrs = {}) => h("input", { type: "checkbox", checked: !!checked, ...attrs, on: { change: (e) => onChange(e.target.checked) } });
const kv = (label, value, role) => h("div", { class: "sp-kv", "data-role": role }, h("span", { class: "sp-k" }, label), h("span", { class: "sp-v mono" }, value));
const btn = (label, ic, onClick, attrs = {}) => h("button", { class: "btn lkp-btn", type: "button", ...attrs, on: { click: onClick } }, ic ? icon(ic, 14) : null, label);
const fmt = (v) => (v === null || v === undefined ? "—" : typeof v === "number" ? v.toLocaleString("en-US") : String(v));

export function storedProcedureProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  const d = L.spDefaults();
  for (const k of Object.keys(d)) if (c[k] === undefined) c[k] = d[k];
  if (!Array.isArray(c.parameters)) c.parameters = [];
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const conns = ctx.connectionList ? ctx.connectionList() : [];
  const connObj = () => conns.find((x) => x.name === c.connection) || null;
  const dialect = () => { const o = connObj(); return o ? o.type : null; };
  const syncType = () => { const dl = dialect(); if (dl && L.isDb(dl)) c.connection_type = dl; else delete c.connection_type; };      // a UI hint for datatype mapping (the engine takes the type from the connection)
  syncType();
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const state = { schemas: [], procs: [], busy: false, status: null, dbType: null, probeAsk: false };
  const changed = () => { t(); refresh(); };
  const dbTypeOptions = () => Object.entries(L.DIALECTS).filter(([k]) => conns.some((x) => x.type === k));
  state.dbType = dialect() && L.isDb(dialect()) ? dialect() : (dbTypeOptions()[0] || ["postgres"])[0];

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("sp-general", "sp-general-card", "General", "database", [
    labelled("Transformation name", idControl, { role: "sp-name", hint: "Appears in logs and run results." }),
    labelled("Transformation type", h("input", { type: "text", value: "Stored Procedure", disabled: true, "data-role": "sp-type" })),
    labelled("Description", h("textarea", { rows: 2, "data-role": "sp-description", placeholder: "What this call does (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
  ]);

  // ================================================================ B Connection
  const statusEl = h("div", { class: "sp-status todo", "data-role": "sp-status", role: "status" });
  const setStatus = (kind, text, extra) => { state.status = { kind, text, extra }; paintStatus(); };
  const paintStatus = () => {
    const s = state.status || engineStatus();
    statusEl.setAttribute("class", `sp-status ${s.kind}`);
    fill(statusEl, icon(s.kind === "ok" ? "checkCircle" : s.kind === "bad" ? "xCircle" : s.kind === "wait" ? "clock" : "alert", 14), h("span", { class: "sp-status-text" }, s.text), s.extra ? h("ul", { class: "sp-status-list" }, s.extra.map((x) => h("li", {}, x))) : null);
  };
  const engineStatus = () => {
    const m = ctx.lookupMeta ? ctx.lookupMeta() : null;
    if (!c.connection) return { kind: "todo", text: "Choose a database connection, then a schema and a procedure." };
    if (!c.procedure) return { kind: "todo", text: "Choose or type the procedure name, then read its parameters." };
    if (m && m.error && m.connected === false) return { kind: "bad", text: "The database could not be reached: " + m.error };
    if (m && m.exists === false) return { kind: "bad", text: m.error || "The procedure was not found in the database." };
    if (m && m.exists && m.drift && m.drift.length) return { kind: "bad", text: "The saved parameters differ from the database: refresh the metadata.", extra: m.drift };
    if (m && m.exists) return { kind: "ok", text: `Found in the database as a ${m.routine_type}. The saved parameters match.` };
    return { kind: "wait", text: "Checking the procedure in the database…" };
  };
  const connBox = h("div", { class: "sp-conn" });
  const procList = h("datalist", { id: `sp-procs-${node.id}` });
  const schemaList = h("datalist", { id: `sp-schemas-${node.id}` });
  const overloadBox = h("div", { class: "sp-overload", "data-role": "sp-overload-box" });
  const drawLists = () => {
    fill(schemaList, state.schemas.map((s) => h("option", { value: s })));
    fill(procList, [...new Map(state.procs.map((p) => [p.name, p])).values()].map((p) => h("option", { value: p.name }, `${p.type}`)));
    const same = state.procs.filter((p) => p.name === c.procedure);
    if (same.length > 1) {
      fill(overloadBox, labelled("Overload (signature)", selectEl(c.signature ?? "", [["", "— choose one —"], ...same.map((p) => [p.signature, `(${p.signature || ""})`])], (v) => { if (v) c.signature = v; else delete c.signature; changed(); }, { "data-role": "sp-signature" }),
        { hint: `${c.procedure} exists ${same.length} times with different arguments.` }));
      overloadBox.hidden = false;
    } else { fill(overloadBox); overloadBox.hidden = true; }
  };
  const apiGuard = async (label, fn) => {
    const o = connObj();
    if (!o) { setStatus("bad", "Choose a database connection first."); return; }
    if (state.busy) return;
    state.busy = true; setStatus("wait", label); drawActions();
    try { await fn(o); } catch (e) { setStatus("bad", e && e.message ? e.message : String(e)); } finally { state.busy = false; drawActions(); }
  };
  const loadSchemas = () => apiGuard("Reading the schemas…", async (o) => {
    state.schemas = await get(`/connections/${o.id}/schemas`);
    if (!c.schema && o.type === "postgres" && state.schemas.includes("public")) c.schema = "public";
    drawLists(); drawConnection(); setStatus("ok", `${state.schemas.length} schema${state.schemas.length === 1 ? "" : "s"} available.`);
  });
  const loadProcedures = () => apiGuard("Reading the procedures…", async (o) => {
    state.procs = await get(`/connections/${o.id}/procedures?schema=${encodeURIComponent(c.schema || "")}`);
    drawLists();
    setStatus(state.procs.length ? "ok" : "todo", state.procs.length ? `${state.procs.length} procedure${state.procs.length === 1 ? "" : "s"} / function${state.procs.length === 1 ? "" : "s"} found. Type to filter or pick one.` : "No procedures or functions in this schema (or this user cannot see them). You can still type a name.");
  });
  const readMetadata = () => apiGuard("Reading the procedure's parameters…", async (o) => {
    if (!c.procedure) { setStatus("bad", "Choose or type the procedure name first."); return; }
    const q = `/connections/${o.id}/procedure?name=${encodeURIComponent(c.procedure)}&schema=${encodeURIComponent(c.schema || "")}` + (c.signature ? `&signature=${encodeURIComponent(c.signature)}` : "");
    let m;
    try { m = await get(q); } catch (e) { setStatus("bad", `The procedure could not be read: ${e.message}. You can still configure the parameters by hand.`); return; }
    const r = L.applyMetadata(c, m, incoming());
    t(); drawParams(); drawResult(); drawConnection(); refresh();
    const notes = [...(m.notes || [])];
    if (r.added.length || r.removed.length || r.changed.length) notes.unshift([r.added.length ? `new: ${r.added.join(", ")}` : "", r.removed.length ? `no longer in the database: ${r.removed.join(", ")}` : "", r.changed.length ? `changed: ${r.changed.join(", ")}` : ""].filter(Boolean).join("; "));
    setStatus("ok", `Read ${m.parameters.filter((p) => p.direction !== "return").length} parameter(s) of ${m.schema}.${m.name} (${m.routine_type})` + (m.result_columns.length ? ` and ${m.result_columns.length} result column(s).` : "."), notes);
  });
  const drawActions = () => {
    for (const b of connBox.querySelectorAll ? connBox.querySelectorAll("button") : []) b.disabled = state.busy;
  };
  const drawConnection = () => {
    const opts = conns.filter((x) => x.type === state.dbType);
    const typeOptions = dbTypeOptions();
    fill(connBox,
      h("div", { class: "sp-row3" },
        labelled("Connection type", h("select", { "data-role": "sp-conn-type", value: state.dbType, on: { change: (e) => { state.dbType = e.target.value; if (connObj() && connObj().type !== state.dbType) { delete c.connection; delete c.connection_type; state.schemas = []; state.procs = []; } t(); drawConnection(); refresh(); } } },
          (typeOptions.length ? typeOptions : Object.entries(L.DIALECTS)).map(([k, l]) => h("option", { value: k }, l))), { hint: "Only databases DataFlowX can call procedures on." }),
        labelled("Database connection", h("select", { "data-role": "sp-connection", value: c.connection || "", on: { change: (e) => { c.connection = e.target.value; if (!c.connection) delete c.connection; syncType(); state.schemas = []; state.procs = []; state.status = null; changed(); drawConnection(); if (c.connection) loadSchemas(); } } },
          [h("option", { value: "" }, opts.length ? "— select a connection —" : "— none available —"), ...opts.map((x) => h("option", { value: x.name }, x.name))]),
          { hint: opts.length ? undefined : `No ${L.DIALECTS[state.dbType] || "database"} connection exists in this workspace: create one under Connections.` }),
        labelled("Schema", h("input", { type: "text", "data-role": "sp-schema", list: schemaList.id, value: c.schema ?? "", placeholder: state.dbType === "mysql" ? "database name" : "public", autocomplete: "off", on: { input: (e) => { c.schema = e.target.value; changed(); }, change: () => { state.procs = []; drawLists(); } } }),
          { hint: state.dbType === "mysql" ? "In MySQL the schema is the database." : "Pick one or type it. Empty = public." })),
      h("div", { class: "sp-row2" },
        labelled("Procedure name", h("input", { type: "text", "data-role": "sp-procedure", list: procList.id, value: c.procedure ?? "", placeholder: "e.g. sp_process_customer_account", autocomplete: "off", on: { input: (e) => { c.procedure = e.target.value; if (state.procs.filter((p) => p.name === c.procedure).length < 2) delete c.signature; changed(); drawLists(); },
          change: (e) => { const m = /^([A-Za-z_][A-Za-z0-9_$]*)\.([A-Za-z_][A-Za-z0-9_$]*)$/.exec(String(e.target.value).trim()); if (m) { c.schema = m[1]; c.procedure = m[2]; e.target.value = m[2]; const sc = connBox.querySelector ? connBox.querySelector("[data-role=sp-schema]") : null; if (sc) sc.value = m[1]; changed(); } } } }),
          { hint: "Pick from the list or type the name when browsing is not possible: it is checked when the mapping runs." }),
        h("div", { class: "sp-actions" },
          btn("Browse schemas", "database", loadSchemas, { "data-action": "sp-load-schemas", title: "Read the schemas of the connection" }),
          btn("Browse procedures", "layers", loadProcedures, { "data-action": "sp-load-procedures", title: "Read the procedures and functions of the schema" }),
          btn("Refresh procedure metadata", "refresh", readMetadata, { "data-action": "sp-refresh-metadata", title: "Read the parameters (and result columns where the database publishes them) and merge them into the grid" }))),
      overloadBox, schemaList, procList, statusEl);
    drawLists(); drawActions(); paintStatus();
  };
  drawConnection();
  refreshers.push(() => { if (!state.status || state.status.kind === "todo") paintStatus(); });
  const connection = card("sp-connection-card", "sp-connection-card", "Connection configuration", "plug", connBox);
  if (c.connection && connObj() && state.schemas.length === 0 && !c.schema) setTimeout(() => { if (c.connection) loadSchemas(); }, 0);

  // ================================================================ C Procedure parameters
  const gridBody = h("div", { class: "sp-grid", "data-role": "sp-grid" });
  const sample = () => ({ name: "", direction: "in", data_type: "", nullable: true });
  const move = (i, dir) => { const j = i + dir; if (j < 0 || j >= c.parameters.length) return; [c.parameters[i], c.parameters[j]] = [c.parameters[j], c.parameters[i]]; t(); drawParams(); refresh(); };
  const paramRow = (p, i) => {
    const dir = String(p.direction || "in").toLowerCase(), inn = L.isInput({ direction: dir }), out = L.isOutput({ direction: dir });
    const row = h("div", { class: `lkp-tr sp-ptr sp-dir-${dir}`, "data-role": "sp-param-row", "data-name": p.name, "data-index": String(i) });
    const mapCell = inn
      ? h("div", { class: "lkp-td sp-map" },
        selectEl(p.source || "", L.SOURCES, (v) => { if (v) p.source = v; else { delete p.source; delete p.value; } t(); drawParams(); refresh(); }, { "data-role": "sp-param-source", "aria-label": "Input mapping type" }),
        p.source === "field"
          ? h("select", { "data-role": "sp-param-value", value: p.value || "", "aria-label": "Incoming field", on: { change: (e) => { p.value = e.target.value; changed(); } } }, [h("option", { value: "" }, "— field —"), ...incoming().map((f) => h("option", { value: f }, f)), ...(p.value && !incoming().includes(p.value) ? [h("option", { value: p.value }, `${p.value} (missing)`)] : [])])
          : p.source ? textEl(p.value ?? "", (v) => { p.value = v; changed(); }, { "data-role": "sp-param-value", placeholder: p.source === "expression" ? "e.g. UPPER(NAME)" : "constant value", "aria-label": p.source === "expression" ? "Expression" : "Constant" }) : null)
      : h("div", { class: "lkp-td sp-muted" }, "—");
    fill(row,
      h("div", { class: "lkp-td sp-num mono" }, String(i + 1)),
      h("div", { class: "lkp-td" }, textEl(p.name ?? "", (v) => { p.name = v; row.setAttribute("data-name", v); changed(); }, { "data-role": "sp-param-name", "aria-label": "Parameter name" })),
      h("div", { class: "lkp-td" }, selectEl(dir, L.DIRECTIONS, (v) => { p.direction = v; if (v === "in") delete p.output_field; else if (!p.output_field) p.output_field = L.proposeName(p.name || "VALUE", new Set(incoming().map((f) => f.toLowerCase()))); if (!L.isInput({ direction: v })) { delete p.source; delete p.value; delete p.default_value; } t(); drawParams(); refresh(); }, { "data-role": "sp-param-direction", "aria-label": "Direction" })),
      h("div", { class: "lkp-td" }, textEl(p.data_type ?? "", (v) => { p.data_type = v; changed(); }, { "data-role": "sp-param-type", "aria-label": "Data type", placeholder: "e.g. integer" })),
      h("div", { class: "lkp-td sp-narrow" }, textEl(p.precision ?? "", (v) => { if (v === "") delete p.precision; else p.precision = v; t(); }, { "data-role": "sp-param-precision", "aria-label": "Precision", inputmode: "numeric" })),
      h("div", { class: "lkp-td sp-narrow" }, textEl(p.scale ?? "", (v) => { if (v === "") delete p.scale; else p.scale = v; t(); }, { "data-role": "sp-param-scale", "aria-label": "Scale", inputmode: "numeric" })),
      h("div", { class: "lkp-td sp-check" }, checkEl(p.nullable !== false, (v) => { p.nullable = v; changed(); }, { "data-role": "sp-param-nullable", title: "Null is permitted", "aria-label": "Nullable" })),
      mapCell,
      inn ? h("div", { class: "lkp-td" }, textEl(p.default_value ?? "", (v) => { if (v === "") delete p.default_value; else p.default_value = v; changed(); }, { "data-role": "sp-param-default", "aria-label": "Default value", placeholder: p.has_default ? "database default" : "" })) : h("div", { class: "lkp-td sp-muted" }, "—"),
      out ? h("div", { class: "lkp-td" }, textEl(p.output_field ?? "", (v) => { p.output_field = v; changed(); }, { "data-role": "sp-param-output", "aria-label": "Output field", placeholder: p.name })) : h("div", { class: "lkp-td sp-muted" }, "—"),
      h("div", { class: "lkp-td sp-rowactions" },
        h("button", { class: "icon-btn", type: "button", title: "Move up", "data-action": "sp-param-up", "aria-label": "Move parameter up", disabled: i === 0, on: { click: () => move(i, -1) } }, icon("chevronUp", 14)),
        h("button", { class: "icon-btn", type: "button", title: "Move down", "data-action": "sp-param-down", "aria-label": "Move parameter down", disabled: i === c.parameters.length - 1, on: { click: () => move(i, 1) } }, icon("chevronDown", 14)),
        h("button", { class: "icon-btn", type: "button", title: "Delete parameter", "data-action": "sp-param-delete", "aria-label": "Delete parameter", on: { click: () => { c.parameters.splice(i, 1); t(); drawParams(); refresh(); } } }, icon("trash", 14))));
    return row;
  };
  const drawParams = () => {
    const rows = c.parameters.map(paramRow);
    fill(gridBody,
      h("div", { class: "lkp-table sp-table" },
        h("div", { class: "lkp-thead sp-ptr" }, ["#", "Parameter name", "Direction", "Data type", "Precision", "Scale", "Null", "Input mapping", "Default value", "Output field", ""].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody", "data-role": "sp-param-body" }, rows.length ? rows : h("div", { class: "lkp-none", "data-role": "sp-no-params" }, "No parameters. Choose a procedure and click “Refresh procedure metadata”, or add the parameters by hand (a procedure without parameters needs none)."))),
      h("div", { class: "sp-gridfoot" },
        btn("Add parameter", "plus", () => { c.parameters.push(sample()); t(); drawParams(); refresh(); const last = gridBody.querySelectorAll ? [...gridBody.querySelectorAll("[data-role=sp-param-name]")].pop() : null; if (last && last.focus) last.focus(); }, { "data-action": "sp-add-param" }),
        h("small", { class: "lkp-hint" }, "Order matters: parameters are passed in this order. IN and INOUT take a value from an incoming field, an expression or a constant; a NULL falls back to the default value. OUT, INOUT and RETURN values leave through their output field.")));
  };
  drawParams();
  const params = card("sp-params-card", "sp-params-card", "Procedure parameters", "sliders", gridBody);

  // ================================================================ D Result set
  const resBody = h("div", { class: "sp-result", "data-role": "sp-result" });
  const probe = () => apiGuard("Calling the procedure once (rolled back) to find the result columns…", async (o) => {
    const values = {};
    for (const p of c.parameters) if (L.isInput(p)) values[p.name] = p.default_value ?? (p.source === "constant" ? p.value : null);
    const res = await post(`/connections/${o.id}/procedure/probe`, { name: c.procedure, schema: c.schema || null, routine_type: c.routine_type || "procedure", parameters: c.parameters.map((p) => ({ name: p.name, direction: p.direction, data_type: p.data_type })), values, execution_mode: c.execution_mode || "auto" });
    const idx = Number(c.result_set_index || 1), set = (res.result_sets || [])[idx - 1];
    state.probeAsk = false;
    if (!set) { setStatus("todo", `The test call returned ${res.result_sets.length} result set(s); none is number ${idx}. Nothing was changed.`); drawResult(); return; }
    const taken = new Set([...incoming(), ...c.parameters.filter(L.isOutput).map((p) => p.output_field || p.name)].map((x) => String(x).toLowerCase()));
    const old = new Map((c.result_columns || []).map((r) => [String(r.name).toLowerCase(), r]));
    c.result_columns = set.columns.map((col) => ({ name: col.name, type: col.type, output_field: (old.get(col.name.toLowerCase()) || {}).output_field || L.proposeName(col.name, taken, "RS_") }));
    c.result_handling = "rows"; t(); drawResult(); refresh();
    setStatus("ok", `The test call returned ${res.result_sets.length} result set(s); set ${idx} has ${set.columns.length} column(s). The call was rolled back.`);
  });
  const drawResult = () => {
    const on = c.result_handling === "rows", mysql = dialect() === "mysql";
    const cols = c.result_columns || (c.result_columns = []);
    fill(resBody,
      h("label", { class: "sp-checkrow", "data-role": "sp-result-enabled-field" }, checkEl(on, (v) => { c.result_handling = v ? "rows" : "off"; t(); drawResult(); refresh(); }, { "data-role": "sp-result-enabled" }), h("span", {}, "Process a result set: expose its columns as output columns")),
      h("small", { class: "lkp-hint" }, mysql ? "MySQL / MariaDB procedures can return any number of result sets, in order. One of them is read; the others are ignored. The catalog does not publish result columns: use “Detect result set” or add them by hand."
        : dialect() === "postgres" ? "A PostgreSQL function can return one result set (RETURNS TABLE / SETOF); a procedure cannot return rows. The columns come from the catalog." : "Choose a connection to see what the database supports."),
      on ? h("div", { class: "sp-resultcfg" },
        h("div", { class: "sp-row3" },
          labelled("Result set number", textEl(c.result_set_index ?? 1, (v) => { if (v === "" || v === "1") delete c.result_set_index; else c.result_set_index = v; changed(); }, { "data-role": "sp-result-index", inputmode: "numeric", disabled: dialect() === "postgres" }), { hint: dialect() === "postgres" ? "PostgreSQL: always 1." : "1 = the first result set." }),
          labelled("When the result set is empty", selectEl(c.empty_result || "keep", L.EMPTY_RESULT, (v) => { if (v === "keep") delete c.empty_result; else c.empty_result = v; t(); }, { "data-role": "sp-empty-result" }), { hint: "A record can produce several output records (one per result row)." }),
          h("div", { class: "sp-actions sp-actions-bottom" },
            btn("Refresh result set metadata", "refresh", readMetadata, { "data-action": "sp-refresh-result", title: "Read the result columns from the catalog (PostgreSQL functions)" }),
            btn("Detect result set (test call)", "play", () => { state.probeAsk = !state.probeAsk; drawResult(); }, { "data-action": "sp-detect-result", title: "Run the procedure once with the default / constant values inside a transaction that is rolled back" }))),
        state.probeAsk ? h("div", { class: "sp-warn", "data-role": "sp-probe-confirm" }, h("p", {}, "The procedure will be called ONCE with the constants / default values of the grid (NULL where there are none), inside a transaction that is rolled back. Only the shape of the result is read, never a value. Do not use this for a procedure that commits by itself or changes things a rollback cannot undo (DDL, files, sequences, other systems)."),
          h("div", { class: "sp-actions" }, btn("Call once and detect", "play", probe, { "data-action": "sp-probe-run" }), btn("Cancel", null, () => { state.probeAsk = false; drawResult(); }, { "data-action": "sp-probe-cancel" }))) : null,
        h("div", { class: "lkp-table sp-table sp-restable" },
          h("div", { class: "lkp-thead sp-rtr" }, ["Column returned", "Datatype", "Output field", ""].map((x) => h("div", { class: "lkp-th" }, x))),
          h("div", { class: "lkp-tbody", "data-role": "sp-result-body" }, cols.length ? cols.map((r, i) => h("div", { class: "lkp-tr sp-rtr", "data-role": "sp-result-row", "data-name": r.name },
            h("div", { class: "lkp-td" }, textEl(r.name ?? "", (v) => { r.name = v; changed(); }, { "data-role": "sp-result-name", "aria-label": "Result column" })),
            h("div", { class: "lkp-td" }, selectEl(r.type || "string", L.ENGINE_TYPES.map((x) => [x, x]), (v) => { r.type = v; changed(); }, { "data-role": "sp-result-type", "aria-label": "Datatype" })),
            h("div", { class: "lkp-td" }, textEl(r.output_field ?? "", (v) => { r.output_field = v; changed(); }, { "data-role": "sp-result-output", "aria-label": "Output field", placeholder: r.name })),
            h("div", { class: "lkp-td sp-rowactions" }, h("button", { class: "icon-btn", type: "button", title: "Delete column", "data-action": "sp-result-delete", "aria-label": "Delete result column", on: { click: () => { cols.splice(i, 1); t(); drawResult(); refresh(); } } }, icon("trash", 14)))))
            : h("div", { class: "lkp-none", "data-role": "sp-no-result-cols" }, "No result columns yet."))),
        btn("Add column", "plus", () => { cols.push({ name: "", type: "string" }); t(); drawResult(); refresh(); }, { "data-action": "sp-add-result" })) : null);
  };
  drawResult();
  const result = card("sp-result-card", "sp-result-card", "Result set configuration", "layers", resBody);

  // ================================================================ E Execution settings
  const numField = (label, key, role, opts = {}) => labelled(label, textEl(c[key] ?? opts.dflt ?? "", (v) => { c[key] = v; changed(); }, { "data-role": role, inputmode: "numeric", autocomplete: "off" }), { hint: opts.hint });
  const runBox = h("div", { class: "sp-run", "data-role": "sp-run" });
  const drawRun = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, dd = st && st.details;
    if (dd && dd.procedure !== undefined) {
      fill(runBox, h("div", { class: "sp-block sp-runtime" }, h("div", { class: "sp-block-title" }, "Last run (runtime, not a setting)"),
        kv("Procedure", dd.procedure || "—", "sp-run-procedure"), kv("Calls", `${fmt(dd.calls)} (${fmt(dd.succeeded)} succeeded, ${fmt(dd.failed)} failed${dd.retried ? `, ${fmt(dd.retried)} retried` : ""})`, "sp-run-calls"),
        kv("Time", `${fmt(dd.duration_ms)} ms (slowest call ${fmt(dd.max_call_ms)} ms)`, "sp-run-time"), kv("Transaction", L.OUTCOME_TEXT[dd.outcome] || String(dd.outcome), "sp-run-outcome"),
        dd.result_rows ? kv("Result rows returned", fmt(dd.result_rows), "sp-run-rows") : null,
        dd.diagnostics && dd.diagnostics.length ? h("div", { class: "sp-diag", "data-role": "sp-run-diagnostics" }, h("div", { class: "sp-k" }, "Parameter diagnostics (first calls)"), h("ul", {}, dd.diagnostics.map((x) => h("li", { class: "mono" }, x)))) : null));
    } else fill(runBox, h("div", { class: "sp-block sp-runtime sp-idle" }, h("div", { class: "sp-block-title" }, "Last run (runtime, not a setting)"), h("p", { class: "sp-none", "data-role": "sp-run-none" }, "No run yet. The call statistics exist only after the mapping has run.")));
  };
  drawRun();
  refreshers.push(drawRun);
  const execution = card("sp-exec-card", "sp-exec-card", "Execution settings", "settings", [
    h("div", { class: "sp-row3" },
      numField("Execution timeout (seconds)", "timeout_seconds", "sp-timeout", { dflt: L.DEFAULT_TIMEOUT, hint: `1 to ${L.MAX_TIMEOUT}. A call that takes longer is stopped.` }),
      labelled("Error handling", selectEl(c.on_error || "fail", L.ON_ERROR, (v) => { c.on_error = v; changed(); }, { "data-role": "sp-on-error" }), { hint: "A missing procedure, a permission problem or a lost connection always stops the run." }),
      labelled("Parameter logging", selectEl(c.parameter_logging || "off", L.PARAM_LOGGING, (v) => { if (v === "off") delete c.parameter_logging; else c.parameter_logging = v; changed(); }, { "data-role": "sp-param-logging" }), { hint: "Passwords and sensitive parameters are never logged." })),
    h("div", { class: "sp-row2" },
      labelled("Transaction handling (commit / rollback)", selectEl(c.transaction || "commit_each_call", L.TX_MODES, (v) => { c.transaction = v; changed(); }, { "data-role": "sp-transaction" }),
        { hint: "The procedure runs on its own connection: it does not share a transaction with the targets and does not use Transaction Control." }),
      h("div", { class: "sp-row2 sp-retry" },
        numField("Retries", "retries", "sp-retries", { dflt: 0, hint: `0 to ${L.MAX_RETRIES}, for deadlocks / serialization failures.` }),
        numField("Retry delay (seconds)", "retry_delay_seconds", "sp-retry-delay", { dflt: 1, hint: `0 to ${L.MAX_RETRY_DELAY}.` }))),
    runBox,
  ]);

  // ================================================================ F Advanced settings
  const advOpen = { v: false };
  const advBody = h("div", { class: "sp-adv-body", "data-role": "sp-advanced-body" });
  const drawAdv = () => {
    const my = dialect() === "mysql";
    fill(advBody, advOpen.v ? [
      h("div", { class: "sp-row2" },
        labelled("Procedure execution mode", selectEl(c.execution_mode || "auto", L.EXEC_MODES, (v) => { if (v === "auto") delete c.execution_mode; else c.execution_mode = v; changed(); }, { "data-role": "sp-exec-mode" }), { hint: "Automatic is right unless the database offers both forms." }),
        labelled("Parameter binding mode", selectEl(c.binding_mode || "position", L.BINDING_MODES.filter(([k]) => !(my && k === "name")), (v) => { if (v === "position") delete c.binding_mode; else c.binding_mode = v; changed(); }, { "data-role": "sp-binding-mode" }), { hint: "Values are always bound as parameters, never pasted into the statement." })),
      h("div", { class: "sp-row2" },
        labelled("Metadata check at run time", selectEl(c.metadata_check || "fail", L.META_CHECKS, (v) => { if (v === "fail") delete c.metadata_check; else c.metadata_check = v; changed(); }, { "data-role": "sp-meta-check" }), { hint: "Catches a procedure that was changed or removed since the parameters were saved." }),
        labelled("Data Preview", selectEl(c.preview_execution || "rollback", L.PREVIEW_EXEC, (v) => { if (v === "rollback") delete c.preview_execution; else c.preview_execution = v; changed(); }, { "data-role": "sp-preview-exec" }), { hint: "A preview never keeps what a procedure changed." })),
      h("div", { class: "sp-row2" },
        h("div", {}, h("div", { class: "lkp-label" }, "Result set processing"), h("p", { class: "sp-none" }, c.result_handling === "rows" ? "On (see Result set configuration)." : "Off (see Result set configuration).")),
        h("div", {}, h("div", { class: "lkp-label" }, "Database-specific option"), h("p", { class: "sp-none" }, my ? "MySQL / MariaDB: OUT / INOUT values travel in session variables; a timeout closes the connection." : dialect() === "postgres" ? "PostgreSQL: every call runs inside a savepoint; the timeout is a statement timeout." : "Choose a connection.")))] : null);
  };
  drawAdv();
  refreshers.push(drawAdv);
  const advanced = card("sp-adv-card", "sp-adv-card", "Advanced settings", "settings", [
    h("button", { class: "btn lkp-btn sp-adv-toggle", type: "button", "data-action": "sp-advanced", "aria-expanded": "false", on: { click: (e) => { advOpen.v = !advOpen.v; const b = e.currentTarget; b.setAttribute("aria-expanded", String(advOpen.v)); if (b.lastChild) b.lastChild.textContent = advOpen.v ? "Hide advanced settings" : "Show advanced settings"; drawAdv(); } } }, icon("settings", 15), "Show advanced settings"),
    advBody]);

  // ================================================================ G Ports
  const portsBody = h("div", { class: "sp-ports" });
  const drawPorts = () => {
    const have = incoming(), ty = types(), out = L.outputColumns(have, ty, c, dialect());
    const used = new Map();
    for (const p of c.parameters) if (L.isInput(p) && p.source === "field" && p.value) used.set(p.value, [...(used.get(p.value) || []), p.name]);
    const outs = out.filter((o) => o.kind !== "kept");
    fill(portsBody,
      h("div", { class: "sp-ports-title" }, "Input ports"),
      h("div", { class: "lkp-table sp-table" }, h("div", { class: "lkp-thead sp-itr" }, ["Port", "Datatype", "Mapped to parameter"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody sp-inlist" }, have.length ? have.map((f) => h("div", { class: "lkp-tr sp-itr", "data-role": "sp-input-row", "data-column": f }, h("div", { class: "lkp-td mono", title: f }, f), h("div", { class: "lkp-td mono" }, ty[f] || "—"),
          h("div", { class: "lkp-td sp-role" }, used.has(f) ? used.get(f).join(", ") : "passed through"))) : h("div", { class: "lkp-none", "data-role": "sp-no-inputs" }, "Connect this node's input to see its ports. Every incoming column passes through unchanged."))),
      h("div", { class: "sp-ports-title" }, "Output ports"),
      h("div", { class: "lkp-table sp-table" }, h("div", { class: "lkp-thead sp-otr" }, ["Port", "Datatype", "Comes from"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody" }, outs.length ? outs.map((o) => h("div", { class: `lkp-tr sp-otr sp-k-${o.kind}`, "data-role": "sp-output-row", "data-port": o.name }, h("div", { class: "lkp-td mono", title: o.name }, o.name), h("div", { class: "lkp-td mono" }, o.type || "—"),
          h("div", { class: "lkp-td sp-role" }, o.kind === "param" ? `${o.direction} parameter` : "result set column"))) : h("div", { class: "lkp-none", "data-role": "sp-no-outputs" }, "No output ports yet: OUT / INOUT / RETURN parameters and result columns become output ports."))),
      h("small", { class: "lkp-hint", "data-role": "sp-output-count" }, `${out.length} column${out.length === 1 ? "" : "s"} leave this node: the incoming ones, then the procedure's outputs.`));
  };
  drawPorts();
  refreshers.push(drawPorts);
  const ports = card("sp-ports-card", "sp-ports-card", "Ports", "layers", portsBody);

  // ================================================================ checks (own quick checks, then the engine's words)
  const problems = h("ul", { class: "lkp-problems", "data-role": "sp-problems" });
  const drawProblems = () => {
    const own = L.localProblems(c, incoming(), dialect());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const all = [...own, ...engine.filter((m) => !own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 30))))];
    fill(problems, [...new Set(all)].map((m) => h("li", {}, m)));
    problems.hidden = all.length === 0;
  };
  drawProblems();
  refreshers.push(drawProblems);
  refreshers.push(() => { if (!state.busy && !(state.status && state.status.kind === "ok" && state.status.fromAction)) { if (!state.status) paintStatus(); } });

  let fieldsSig = JSON.stringify(incoming());
  if (ctx.onFields) ctx.onFields(() => {                      // the engine answered: redraw the grid only when the incoming fields changed (typing must not lose its focus)
    const now = JSON.stringify(incoming());
    if (now !== fieldsSig) { fieldsSig = now; drawParams(); }
    drawPorts(); drawProblems(); drawRun(); if (!state.status || state.status.kind === "todo") paintStatus();
  });
  return h("div", { class: "sp", "data-role": "sp-panel" }, general, connection, params, result, execution, advanced, ports, problems);
}
