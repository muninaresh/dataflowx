// M30: the Lookup transformation's properties panel.
// A 12-column grid of cards (General & Lookup Source | Lookup Conditions, Return Fields | Match Behavior, Cache & Performance) and a sticky Output Fields summary.
// It RE-ARRANGES and extends what the Lookup already has: the same connections, the same selection window (file browser / table browser), the same
// config keys (source, override, conditions, advanced_conditions, return_fields, multiple_match, no_match) plus the M30 keys the engine now runs
// (conditions[].boolean, return_fields[].include / .type, multiple_match any / all, no_match ignore / error, cache).
// Imported by forms.js; it must not import forms.js (forms.js passes what it owns in `parts`).
import { h, toast } from "./ui.js";
import { post } from "./api.js";
import { icon } from "./components.js";
import { isFileType, typeLabel, testMessage } from "./connections.js";
import { endpointControls } from "./endpoint_ui.js";
import {
  COLUMN_TYPE_LIST, CONDITION_OPERATORS, OPERATOR_HELP, BOOLEANS, isUnary, operatorOf, MULTIPLE_MATCH, NO_MATCH, matchHint, behaviourProblems,
  includedOf, outputFields, counts, returnProblems, problemCount, addAllColumns, matchingRows, conditionProblems,
  CACHE_TYPES, CACHE_CLEANUP, MEMORY_PRESETS, DEFAULT_CACHE, cacheView, cacheConfig, cacheProblems, usesDisk, schemaRows,
} from "./lookup_logic.js";

const MAX_ROWS_DRAWN = 200;                 // a lookup with thousands of columns draws this many rows at a time; the search and "Show more" reach the rest
const adv = new WeakMap();                  // node -> is Advanced Cache Settings open (kept while the panel is redrawn)
const sized = new WeakSet();                // nodes whose panel has already been given more room once

const sig = (x) => JSON.stringify(x);
const iconBtn = (ic, label, action, onClick, extra = {}) => h("button", { class: "lkp-iconbtn", type: "button", title: label, "aria-label": label, "data-action": action, ...extra, on: { click: onClick } }, icon(ic, 16));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } },
  options.map(([v, l, title]) => h("option", { value: v, title: title || null }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const labelled = (label, control, { role, cls = "", hint } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body, extra = null) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title), extra), h("div", { class: "lkp-card-body" }, body));

/**
 * ctx: touch, refreshPanel, fields(port), onFields(fn), connectionList(), checkNode, lookupFields(), lookupMeta(), lookupColumns(), refreshLookupSchema(), engineMessages(node), idInput, ensurePanelShare(ratio).
 * parts (built by forms.js): { legacy: [nodes] | null (an older explicit source), openAdvanced(), openOverride(), advancedCount(), parseDefault(text) }.
 */
export function lookupProperties(node, ctx, parts) {
  const c = node.config, t = ctx.touch;
  if (!c.source || typeof c.source !== "object") c.source = { connection: "" };
  const src = c.source;
  for (const k of ["conditions", "advanced_conditions", "return_fields"]) if (!Array.isArray(c[k])) c[k] = [];
  if (ctx.ensurePanelShare && !sized.has(node)) { sized.add(node); ctx.ensurePanelShare(0.78); }     // the canvas stays visible above; the panel gets the room

  const names = () => ctx.lookupFields() || null;
  const incoming = () => ctx.fields("in") || [];
  const meta = () => (ctx.lookupMeta && ctx.lookupMeta()) || {};
  const refreshers = [];                                              // run when the engine's answer arrives; each one redraws only when what it shows changed
  const watch = (read, redraw) => { let seen = sig(read()); refreshers.push(() => { const now = sig(read()); if (now !== seen) { seen = now; redraw(); } }); };
  const changed = () => { t(); summary.refresh(); };

  // ---- endpoint (connection + file / table), the same controls as a Source
  const conns = ctx.connectionList ? ctx.connectionList() : [];
  const legacy = !!src.type;
  const epNode = { type: "lookup_source", id: node.id, config: src };
  const epCtx = { ...ctx, touch: () => { const cn = conns.find((x) => x.name === src.connection); if (cn && isFileType(cn.type)) delete c.override; t(); } };   // an override is SQL: it goes when the lookup moves to a file
  const ep = endpointControls(epNode, epCtx, { hasOverride: !!c.override });
  const conn = legacy ? null : ep.conn;
  const isFile = legacy ? src.type === "csv" : !!conn && isFileType(conn.type);
  const isDb = legacy ? src.type !== "csv" : !!conn && !isFileType(conn.type);

  // ================================================================ General & Lookup Source
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const statusEl = h("span", { class: "lkp-status todo", "data-role": "lookup-status", role: "status" });
  const paintStatus = () => {
    const m = meta(), msgs = (ctx.engineMessages ? ctx.engineMessages(node) : []).filter((x) => /lookup (source|override)|config\.source|connection /i.test(x));
    let cls = "todo", ic = "alert", label = "No source selected", tip = "Choose a connection and the file or table to look up.";
    if (!legacy && !conn) { /* defaults above */ }
    else if (!legacy && ep.problems.length) { label = "Needs configuration"; tip = ep.problems.join(" "); }
    else if (msgs.length) { cls = "bad"; ic = "xCircle"; label = "Source problem"; tip = msgs.join(" "); }
    else if (m.lookup_fields) { cls = "ok"; ic = "checkCircle"; label = "Connected"; tip = `The engine read the lookup source (${typeLabel(m.source_type || (conn && conn.type) || "")}).`; }
    else { cls = "wait"; ic = "clock"; label = "Checking the source…"; tip = "Waiting for the engine to read the lookup source."; }
    statusEl.setAttribute("class", `lkp-status ${cls}`); statusEl.setAttribute("title", tip);
    statusEl.replaceChildren(icon(ic, 14), label);
  };
  paintStatus();
  refreshers.push(paintStatus);

  const testOut = h("span", { class: "lkp-testout", "data-role": "source-test-result", role: "status" });
  const testBtn = conn ? h("button", { class: "lkp-link", type: "button", "data-action": "test-source-connection", title: "Check that this connection can be reached", on: { click: async () => {
    testBtn.setAttribute("disabled", ""); testOut.replaceChildren("Testing…");
    let msg, ok = false;
    try { const r = await post(`/connections/${conn.id}/test`); ok = !!r.ok; msg = testMessage(r); } catch (e) { msg = `✗ ${(e && e.message) || "The connection could not be tested."}`; }
    testOut.setAttribute("class", `lkp-testout ${ok ? "good" : "bad"}`); testOut.replaceChildren(msg); testBtn.removeAttribute("disabled");
  } } }, icon("plug", 13), "Test") : null;

  const where = isFile ? src.path : (c.override ? "SQL override" : src.object);
  const objectBox = h("div", { class: `lkp-pathbox${where ? "" : " none"}`, "data-role": "lookup-object", title: where || "" }, where || (conn ? (isFile ? "No file selected" : "No table selected") : "—"));
  const browse = h("button", { class: "lkp-iconbtn browse", type: "button", "data-action": "select-object", disabled: conn ? null : true, title: conn ? `${ep.verb || "Browse…"}` : "Choose a lookup source first", "aria-label": "Browse",
    on: { click: () => ep.pick() } }, icon("folder", 16));

  const schemaHost = h("div", { class: "lkp-schema", "data-role": "lookup-schema" });
  const infoEl = h("small", { class: "lkp-info", "data-role": "lookup-columns" });
  const paintSchema = () => {
    const nm = names(), details = ctx.lookupColumns ? ctx.lookupColumns() : null;
    infoEl.replaceChildren(icon("info", 14), nm ? h("span", {}, `Detected Schema: ${nm.length} column${nm.length === 1 ? "" : "s"}`, h("span", { class: "lkp-colnames" }, ` (${nm.slice(0, 4).join(", ")}${nm.length > 4 ? ", …" : ""})`))
      : h("span", {}, "Schema not detected yet: choose the lookup source."));
    infoEl.setAttribute("title", nm ? nm.join(", ") : "");
    const rows = schemaRows(nm, { schema: src.schema, details, isFile });
    host.replaceChildren(...(rows.length ? rows.map((r) => h("div", { class: "lkp-tr", role: "row", "data-role": "schema-row", "data-column": r.name },
      h("span", { class: "lkp-td mono", title: r.name }, r.name),
      r.editable ? h("span", { class: "lkp-td" }, selectEl(r.type, COLUMN_TYPE_LIST.map((x) => [x, x]), (v) => {
        if (!src.schema) src.schema = {};
        if (v === "string") delete src.schema[r.name]; else src.schema[r.name] = v;            // a column that is not listed is read as text
        t(); paintSchema(); returns.redraw(); summary.refresh();
      }, { class: "lkp-compact", "aria-label": `Type of ${r.name}`, "data-column-type": r.name })) : h("span", { class: "lkp-td mono", title: r.type }, r.type || "—"),
      h("span", { class: "lkp-td", title: r.nullable === null ? "Not known for this source" : "" }, r.nullable === null ? "—" : r.nullable ? "Yes" : "No")))
      : [h("div", { class: "lkp-none" }, nm ? "The source has no columns." : "No columns yet.")]));
  };
  const host = h("div", { class: "lkp-tbody lkp-schema-body", "data-role": "schema-body" });
  schemaHost.appendChild(h("div", { class: "lkp-thead", role: "row" }, h("span", { class: "lkp-th" }, "Column Name"), h("span", { class: "lkp-th" }, "Data Type"), h("span", { class: "lkp-th" }, "Nullable")));
  schemaHost.appendChild(host);
  watch(() => [names(), ctx.lookupColumns ? ctx.lookupColumns() : null, src.schema], paintSchema);
  paintSchema();

  const refreshBtn = iconBtn("refresh", "Refresh schema: read the lookup source again", "refresh-lookup-schema", () => { if (ctx.refreshLookupSchema) ctx.refreshLookupSchema(); });
  const overrideBox = isDb || (legacy && src.type !== "csv") ? h("span", { class: "lkp-override", "data-role": "override-box" },
    h("button", { class: "lkp-link", type: "button", "data-action": "lookup-override", on: { click: () => parts.openOverride() } }, icon("edit", 13), c.override ? "Edit Lookup Override…" : "Lookup Override…"),
    c.override ? h("button", { class: "lkp-link", type: "button", "data-action": "clear-override", on: { click: () => { delete c.override; t(); ctx.refreshPanel(); } } }, "Clear") : null,
    c.override ? h("code", { class: "overridepreview", "data-role": "override-preview", title: c.override }, c.override.replace(/\s+/g, " ").slice(0, 80)) : null) : null;

  const sourceRows = h("div", { class: "lkp-row lkp-row-source" },
    labelled("Lookup Source", ep.select, { role: "lookup-source-field" }),
    labelled("File Path / Lookup Object", objectBox, { role: "lookup-object-field" }),
    labelled("\u00a0", browse, { cls: "lkp-browse-field" }));

  const general = card("lkp-general", "lookup-general", "General & Lookup Source", "settings", [
    h("div", { class: "lkp-row lkp-row-id" }, labelled("Node ID *", idControl, { role: "lookup-node-id" }),
      labelled("Lookup Mode", h("div", { class: "lkp-value", "data-role": "lookup-mode", title: "The lookup source is read for this node and every incoming row is looked up in it. Unconnected lookups are not supported." }, "Connected"), {}),
      h("div", { class: "lkp-statuscell" }, statusEl, testBtn, testOut)),
    legacy ? parts.legacyBlock : sourceRows,
    !legacy && ep.problems.length && conn ? h("ul", { class: "lkp-problems", "data-role": "endpoint-problems" }, ep.problems.map((m) => h("li", {}, m))) : null,
    h("div", { class: "lkp-schemabar" }, infoEl, h("span", { class: "lkp-spacer" }), overrideBox, refreshBtn),
    schemaHost,
  ]);

  // ================================================================ Lookup Conditions
  const condBody = h("div", { class: "lkp-tbody lkp-cond-body", "data-role": "conditions-body" });
  const condNotes = h("div", { class: "lkp-notes", "data-role": "condition-notes" });
  const fieldOptions = (list, value, label) => { const o = [["", `(${label})`], ...list.map((f) => [f, f])]; if (value && !list.includes(value)) o.push([value, `${value} (not available)`]); return o; };
  const picker = (list, value, label, set, attrs = {}) => (list && list.length ? selectEl(value || "", fieldOptions(list, value, label), set, attrs) : textEl(value, set, { placeholder: label, ...attrs }));
  function drawConditions() {
    const rows = c.conditions, inc = incoming(), lk = names();
    const problems = conditionProblems(c, inc, lk, meta().condition_warnings || []);
    condBody.replaceChildren(...(rows.length ? rows.map((cond, i) => {
      const op = operatorOf(cond.operator), unary = isUnary(op), bad = problems[i];
      const last = i === rows.length - 1;
      return h("div", { class: `lkp-tr lkp-cond${bad ? " has-problem" : ""}`, role: "row", "data-role": "condition-row", "data-index": String(i), title: bad ? bad.join("\n") : null },
        h("span", { class: "lkp-td" }, picker(inc, cond.input, "incoming field", (v) => { cond.input = v; changed(); drawConditions(); }, { "aria-label": "Incoming field", "data-field": "input" })),
        h("span", { class: "lkp-td" }, selectEl(op, CONDITION_OPERATORS.map(([v, l]) => [v, l, OPERATOR_HELP[v]]), (v) => { cond.operator = v; if (isUnary(v)) cond.lookup = ""; changed(); drawConditions(); }, { "aria-label": "Operator", "data-field": "operator", title: OPERATOR_HELP[op] || "" })),
        h("span", { class: "lkp-td" }, unary ? selectEl("", [["", "— not used —"]], () => {}, { disabled: true, "aria-label": "Lookup field", "data-field": "lookup", title: "IS NULL / IS NOT NULL test the incoming field only." })
          : picker(lk, cond.lookup, "lookup field", (v) => { cond.lookup = v; changed(); drawConditions(); }, { "aria-label": "Lookup field", "data-field": "lookup" })),
        h("span", { class: "lkp-td" }, selectEl(String(cond.boolean || "AND").toUpperCase(), BOOLEANS.map((b) => [b, b]), (v) => { cond.boolean = v; changed(); }, { "aria-label": "AND or OR", "data-field": "boolean",
          disabled: last ? true : null, title: last ? "AND / OR joins this condition to the next one." : "Joins this condition to the next one. AND binds tighter than OR." })),
        h("span", { class: "lkp-td lkp-act" }, iconBtn("trash", "Delete this condition", "lookup-condition-delete", () => { c.conditions.splice(i, 1); changed(); drawConditions(); }, { "data-index": String(i) })));
    }) : [h("div", { class: "lkp-none", "data-role": "conditions-empty" }, "No conditions yet. A Lookup needs at least one condition: compare an incoming field with a lookup field.")]));
    const notes = Object.entries(problems).flatMap(([i, ms]) => ms.map((m) => `Condition ${Number(i) + 1}: ${m}`));
    condNotes.replaceChildren(...notes.slice(0, 3).map((m) => h("div", { class: "lkp-note warn" }, icon("alert", 13), m)), ...(notes.length > 3 ? [h("div", { class: "lkp-note" }, `… and ${notes.length - 3} more`)] : []));
  }
  watch(() => [incoming(), names(), meta().condition_warnings], drawConditions);
  const advCount = parts.advancedCount;
  const conditions = card("lkp-conditions", "lookup-conditions", "Lookup Conditions", "filter", [
    h("div", { class: "lkp-table lkp-cond-table", role: "table", "aria-label": "Lookup conditions" },
      h("div", { class: "lkp-thead", role: "row" }, ...["Incoming Field", "Operator", "Lookup Field", "Boolean", "Actions"].map((x) => h("span", { class: "lkp-th" }, x))), condBody),
    condNotes,
    h("div", { class: "lkp-actions" },
      h("button", { class: "btn primary lkp-btn", type: "button", "data-action": "add-condition", on: { click: () => { c.conditions.push({ input: "", operator: "=", lookup: "", boolean: "AND" }); changed(); drawConditions(); } } }, icon("plus", 15), "Add Condition"),
      h("button", { class: "btn lkp-btn", type: "button", "data-action": "advanced-conditions", on: { click: () => parts.openAdvanced() } }, icon("sliders", 15), `Advanced Conditions${advCount() ? ` (${advCount()})` : ""}`),
      h("small", { class: "lkp-hint grow", "data-role": "advanced-summary" }, advCount() ? c.advanced_conditions.filter((x) => String(x.expr || "").trim()).map((x) => String(x.expr).trim().replace(/\s+/g, " ")).join("  AND  ").slice(0, 140)
        : "Ranges and expressions over both sides go in Advanced Conditions.")),
  ]);
  drawConditions();

  // ================================================================ Return Fields
  let query = "", drawn = MAX_ROWS_DRAWN;
  const retBody = h("div", { class: "lkp-tbody lkp-ret-body", "data-role": "return-body" });
  const retNotes = h("div", { class: "lkp-notes", "data-role": "return-notes" });
  const selectedEl = h("span", { class: "lkp-selected", "data-role": "selected-count" });
  const typeOf = (field) => { const d = (ctx.lookupColumns ? ctx.lookupColumns() : null) || []; const m = d.find((x) => x.name === field); if (isFile) return (src.schema && src.schema[field]) || (field ? "string" : ""); return m ? (m.data_type || m.type || "") : ""; };
  function paintSelected() {
    const k = counts(c, incoming(), names());
    selectedEl.replaceChildren(`${k.selected} field${k.selected === 1 ? "" : "s"} selected`);
    selectedEl.setAttribute("title", `${k.selected} of ${k.total} return fields are included in the output.`);
  }
  function drawReturns() {
    const rows = c.return_fields, lk = names(), inc = incoming(), problems = returnProblems(c, inc, lk);
    const visible = matchingRows(rows, query), shown = visible.slice(0, drawn);
    const empty = !rows.length ? "No return fields yet. Add Return Field, or Add All Lookup Columns." : !visible.length ? `No return field matches “${query}”.` : null;
    retBody.replaceChildren(...(empty ? [h("div", { class: "lkp-none", "data-role": "return-empty" }, empty)] : shown.map((i) => {
      const rf = rows[i], bad = problems[i], inc_ = includedOf(rf);
      const mark = (el) => { if (bad) { el.classList.add("invalid"); el.setAttribute("title", bad.join("\n")); } return el; };
      return h("div", { class: `lkp-tr lkp-ret${inc_ ? "" : " off"}${bad ? " has-problem" : ""}`, role: "row", "data-role": "return-row", "data-index": String(i), "data-field": rf.field || "" },
        h("span", { class: "lkp-td lkp-check" }, h("input", { type: "checkbox", checked: inc_, "aria-label": `Include ${rf.field || "field"}`, "data-field": "include", on: { change: (e) => { if (e.target.checked) delete rf.include; else rf.include = false; changed(); paintSelected(); drawReturns(); } } })),
        h("span", { class: "lkp-td" }, mark(picker(lk, rf.field, "lookup field", (v) => { rf.field = v; changed(); drawReturns(); paintSelected(); }, { "aria-label": "Lookup field", "data-field": "field" }))),
        h("span", { class: "lkp-td" }, mark(textEl(rf.output || "", (v) => { rf.output = v; changed(); paintProblems(); }, { placeholder: rf.field || "output name", "aria-label": "Output name", "data-field": "output" }))),
        h("span", { class: "lkp-td" }, textEl(rf.default ?? "", (v) => { rf.default = parts.parseDefault(v); t(); }, { placeholder: "—", "aria-label": "Default value", "data-field": "default", title: "Used when no lookup row matches." })),
        h("span", { class: "lkp-td" }, selectEl(rf.type || "", [["", typeOf(rf.field) ? `Source (${typeOf(rf.field)})` : "Source type"], ...COLUMN_TYPE_LIST.map((x) => [x, x])], (v) => { if (v) rf.type = v; else delete rf.type; t(); }, { "aria-label": "Data type", "data-field": "type", class: "lkp-compact" })),
        h("span", { class: "lkp-td lkp-act" }, iconBtn("trash", "Remove this return field", "return-field-delete", () => { c.return_fields.splice(i, 1); changed(); drawReturns(); paintSelected(); }, { "data-index": String(i) })));
    })), ...(visible.length > shown.length ? [h("button", { class: "lkp-more", type: "button", "data-action": "show-more-returns", on: { click: () => { drawn += MAX_ROWS_DRAWN; drawReturns(); } } }, `Show more (${visible.length - shown.length} more)`)] : []));
    retNotes.replaceChildren(...notesFor(problems));
  }
  /** Re-marks the rows that are on screen (and the notes) without redrawing them, so typing in a box is never interrupted. */
  function paintProblems() {
    const problems = returnProblems(c, incoming(), names());
    for (const row of retBody.children) {
      const bad = problems[Number(row.attrs ? row.attrs["data-index"] : row.getAttribute("data-index"))];
      if (row.classList.contains("lkp-ret")) { if (bad) row.classList.add("has-problem"); else row.classList.remove("has-problem"); }
    }
    retNotes.replaceChildren(...notesFor(problems));
  }
  function notesFor(problems) {
    const flat = Object.entries(problems).flatMap(([i, ms]) => ms.map((m) => `Return field ${Number(i) + 1}${c.return_fields[i] && c.return_fields[i].field ? ` (${c.return_fields[i].field})` : ""}: ${m}`));
    return [...flat.slice(0, 3).map((m) => h("div", { class: "lkp-note warn" }, icon("alert", 13), m)), ...(flat.length > 3 ? [h("div", { class: "lkp-note" }, `… and ${flat.length - 3} more problems`)] : [])];
  }
  const search = h("input", { type: "text", class: "lkp-search-input", placeholder: "Search return fields", "aria-label": "Search return fields", "data-role": "return-search", on: { input: (e) => { query = e.target.value; drawn = MAX_ROWS_DRAWN; drawReturns(); } } });
  const returns = { redraw: () => { drawReturns(); paintSelected(); } };
  watch(() => [names(), incoming()], returns.redraw);
  const addAll = () => {
    const nm = names();
    if (!nm) { toast("The lookup columns are not known yet: choose the source first.", "info"); return; }
    const added = addAllColumns(c, nm, incoming());
    if (!added) { toast("Every lookup column is already a return field.", "info"); return; }
    changed(); drawReturns(); paintSelected();
  };
  const returnCard = card("lkp-returns", "lookup-returns", "Return Fields", "list", [
    h("div", { class: "lkp-toolbar" }, h("label", { class: "lkp-search" }, icon("search", 15), search), h("span", { class: "lkp-spacer" }), selectedEl, h("span", { class: "lkp-infoicon", title: "Only ticked return fields become output fields. An unticked one is kept here but is not added to the rows." }, icon("info", 15))),
    h("div", { class: "lkp-table lkp-ret-table", role: "table", "aria-label": "Return fields" },
      h("div", { class: "lkp-thead", role: "row" }, ...["Include", "Lookup Field", "Output Name", "Default Value", "Data Type", "Actions"].map((x) => h("span", { class: "lkp-th" }, x))), retBody),
    retNotes,
    h("div", { class: "lkp-actions" },
      h("button", { class: "btn primary lkp-btn", type: "button", "data-action": "add-return-field", on: { click: () => { c.return_fields.push({ field: "", output: "", default: "" }); query = ""; search.value = ""; drawn = Math.max(drawn, c.return_fields.length); changed(); drawReturns(); paintSelected(); } } }, icon("plus", 15), "Add Return Field"),
      h("button", { class: "btn lkp-btn", type: "button", "data-action": "add-all-lookup", on: { click: addAll } }, icon("list", 15), "Add All Lookup Columns")),
  ]);
  drawReturns(); paintSelected();

  // ================================================================ Match Behavior
  const multiHint = h("small", { class: "lkp-hint", "data-role": "multiple-hint" }), noneHint = h("small", { class: "lkp-hint", "data-role": "none-hint" });
  const withUnknown = (list, value) => (value && !list.some((o) => o[0] === value) ? [...list, [value, `${value} (not supported)`]] : list);
  const paintHints = () => { multiHint.textContent = matchHint(MULTIPLE_MATCH, c.multiple_match || "first"); noneHint.textContent = matchHint(NO_MATCH, c.no_match || "null"); };
  paintHints();
  const behaviourNotes = behaviourProblems(c);
  const match = card("lkp-match", "lookup-match", "Match Behavior", "scale", [
    labelled("When several lookup rows match", selectEl(c.multiple_match || "first", withUnknown(MULTIPLE_MATCH, c.multiple_match).map(([v, l, tip]) => [v, l, tip]), (v) => { c.multiple_match = v; t(); paintHints(); summary.refresh(); }, { "data-role": "multiple-match" }), { cls: "lkp-full" }),
    multiHint,
    labelled("When no lookup row matches", selectEl(c.no_match || "null", withUnknown(NO_MATCH, c.no_match).map(([v, l, tip]) => [v, l, tip]), (v) => { c.no_match = v; t(); paintHints(); }, { "data-role": "no-match" }), { cls: "lkp-full" }),
    noneHint,
    ...behaviourNotes.map((m) => h("div", { class: "lkp-note warn" }, icon("alert", 13), m)),
  ]);

  // ================================================================ Cache & Performance
  const view = () => cacheView(c);
  const save = (patch) => { c.cache = cacheConfig({ ...view(), ...patch }); t(); };
  const cacheHost = h("div", { class: "lkp-cache", "data-role": "cache-controls" }), cacheNotes = h("div", { class: "lkp-notes", "data-role": "cache-notes" });
  function drawCache() {
    const v = view(), off = !v.enabled, disk = v.type === "disk";
    const dirNeeded = usesDisk(v);
    const switchEl = h("label", { class: "lkp-switch", title: "On: the lookup source is read once per run and kept. Off: it is read again for every batch of rows." },
      h("input", { type: "checkbox", role: "switch", checked: v.enabled, "data-role": "cache-enabled", "aria-label": "Caching Enabled", on: { change: (e) => { save({ enabled: e.target.checked, ...(e.target.checked ? {} : { persistent: false, rebuild: false, cleanup: "after_run" }) }); drawCache(); } } }), h("span", { class: "lkp-slider" }));
    const memory = h("div", { class: "lkp-unit" }, h("input", { type: "number", min: "1", step: "any", value: v.memory_mb, list: "dl-lkp-mem", placeholder: "No limit", disabled: off || disk ? true : null, "aria-label": "Memory in MB", "data-role": "cache-memory",
      title: disk ? "A disk cache does not use memory." : "Limit of the in-memory cache (an estimate). Empty means no limit.", on: { input: (e) => { save({ memory_mb: e.target.value }); drawCacheNotes(); } } }), h("span", { class: "lkp-suffix" }, "MB"),
    h("datalist", { id: "dl-lkp-mem" }, MEMORY_PRESETS.map((n) => h("option", { value: String(n) }))));
    cacheHost.replaceChildren(
      labelled("Caching Enabled", switchEl, { cls: "c-enabled" }),
      labelled("Cache Type", selectEl(v.type, CACHE_TYPES, (x) => { save({ type: x }); drawCache(); }, { disabled: off ? true : null, "data-role": "cache-type" }), { cls: "c-type" }),
      labelled("Memory", memory, { cls: "c-memory" }),
      labelled("Disk Overflow", selectEl(v.disk_overflow && !disk ? "yes" : "no", disk ? [["no", "Not needed"]] : [["yes", "Yes"], ["no", "No"]], (x) => { save({ disk_overflow: x === "yes" }); drawCache(); }, { disabled: off || disk ? true : null, "data-role": "cache-overflow",
        title: disk ? "A disk cache is already on disk." : "Yes: a cache that outgrows Memory moves to a file instead of stopping the run." }), { cls: "c-overflow" }),
      labelled("Cache Directory", textEl(v.directory, (x) => { save({ directory: x }); drawCacheNotes(); }, { placeholder: "lookup_cache", disabled: off || !dirNeeded ? true : null, "data-role": "cache-directory",
        title: dirNeeded ? "A folder inside the server's data folder." : "Only used when the cache is written to disk (Disk type, Disk Overflow or a persistent cache)." }), { cls: "c-directory" }),
      h("button", { class: `btn lkp-btn c-advanced${adv.get(node) ? " open" : ""}`, type: "button", "data-action": "advanced-cache", "aria-expanded": String(!!adv.get(node)), on: { click: () => { adv.set(node, !adv.get(node)); drawCache(); } } }, icon("settings", 15), "Advanced Cache Settings", icon(adv.get(node) ? "chevronUp" : "chevronDown", 14)));
    if (adv.get(node)) {
      const dis = off ? true : null, persistentOn = v.persistent && !off;
      cacheHost.appendChild(h("div", { class: "lkp-adv", "data-role": "cache-advanced" },
        labelled("Persistent Cache", h("label", { class: "lkp-switch", title: "Keep the cache file after the run and reuse it in the next run with the same lookup source." },
          h("input", { type: "checkbox", role: "switch", checked: v.persistent, disabled: dis, "data-role": "cache-persistent", "aria-label": "Persistent Cache", on: { change: (e) => { save({ persistent: e.target.checked, cleanup: e.target.checked ? "keep" : "after_run", rebuild: false }); drawCache(); } } }), h("span", { class: "lkp-slider" })), { cls: "a-persistent" }),
        labelled("Cache File Prefix", textEl(v.prefix, (x) => { save({ prefix: x }); drawCacheNotes(); }, { placeholder: "lookup", disabled: dis, "data-role": "cache-prefix", title: "The cache file name starts with this (then the node and a key of the lookup source)." }), { cls: "a-prefix" }),
        labelled("Rebuild Cache", h("label", { class: "lkp-check", title: "Ignore the existing persistent cache and build it again. It stays on until you untick it." },
          h("input", { type: "checkbox", checked: v.rebuild, disabled: persistentOn ? null : true, "data-role": "cache-rebuild", on: { change: (e) => { save({ rebuild: e.target.checked }); } } }), "Rebuild on every run"), { cls: "a-rebuild" }),
        labelled("Cache Cleanup Policy", selectEl(persistentOn ? v.cleanup : "after_run", persistentOn ? CACHE_CLEANUP.slice(1) : CACHE_CLEANUP.slice(0, 1), (x) => { save({ cleanup: x }); }, { disabled: persistentOn ? null : true, "data-role": "cache-cleanup",
          title: persistentOn ? "What happens to the cache file: kept, or built again once it is older than the chosen time." : "A temporary cache file is always deleted when the run ends." }), { cls: "a-cleanup" }),
        h("small", { class: "lkp-hint a-note" }, "The Memory setting covers the lookup rows and their index together: separate index and data cache sizes are not available. A persistent cache is found again by the lookup source, its file (size and date) and its keys; for a database use Rebuild Cache or an expiry when the data changes.")));
    }
    drawCacheNotes();
  }
  function drawCacheNotes() {
    const v = view(), msgs = cacheProblems(v);
    cacheNotes.replaceChildren(...msgs.map((m) => h("div", { class: "lkp-note warn", "data-role": "cache-problem" }, icon("alert", 13), m)),
      ...(!v.enabled ? [h("div", { class: "lkp-note", "data-role": "cache-off" }, icon("info", 13), "Caching is off: the lookup source is read again for every batch of incoming rows. Use this only for small sources.")] : []));
  }
  drawCache();
  const cacheCard = card("lkp-cache-card", "lookup-cache", "Cache & Performance", "bolt", [cacheHost, cacheNotes]);

  // ================================================================ Output Fields (sticky)
  const chips = h("div", { class: "lkp-chips", "data-role": "output-chips", tabindex: "0", "aria-label": "Output fields" });
  const countEl = h("span", { class: "lkp-outcount", "data-role": "output-count" }), ioEl = h("span", { class: "lkp-io", "data-role": "io-counts" });
  const summaryEl = h("footer", { class: "lkp-summary", "data-role": "output-summary" }, icon("checkCircle", 16), h("strong", {}, "Output Fields"), countEl, chips, ioEl);
  const summary = {
    el: summaryEl,
    refresh() {
      const out = outputFields(c, incoming()), k = counts(c, incoming(), names());
      countEl.replaceChildren(`(${out.length} field${out.length === 1 ? "" : "s"})`);
      chips.replaceChildren(...(out.length ? out.map((f) => h("span", { class: `lkp-chip ${f.kind}`, "data-field": f.name, title: f.kind === "in" ? "Incoming field" : "Added by this Lookup" }, f.name))
        : [h("small", { class: "lkp-hint" }, "No output fields yet: connect the input and choose return fields.")]));
      ioEl.replaceChildren(`In ${k.incoming} · Lookup ${k.lookup === null ? "?" : k.lookup} · Returned ${k.selected} · Out ${k.output}`);
      ioEl.setAttribute("title", `${k.incoming} incoming fields, ${k.lookup === null ? "an unknown number of" : k.lookup} lookup source columns, ${k.selected} return fields selected, ${k.output} output fields.`);
    },
  };
  summary.refresh();
  watch(() => [incoming(), names()], summary.refresh);

  if (ctx.onFields) ctx.onFields(() => refreshers.forEach((fn) => fn()));
  return h("div", { class: "form lkp", "data-role": "lookup-properties" },
    h("div", { class: "lkp-grid" }, general, conditions, returnCard, match, cacheCard), summaryEl);
}

export { DEFAULT_CACHE };
