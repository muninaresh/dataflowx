// Property forms for each node type. Every form edits node.config in place and calls touch().
// ctx (from the designer): touch, refreshPanel, connections, fields(port) -> field names arriving at that input,
// onFields(fn) -> run fn whenever the field lists are refreshed, functions {functions, operators},
// targetColumns() -> column names of the target table (or null), loadTargetColumns() -> Promise.
import { h, toast } from "./ui.js";
import { COLUMN_TYPES, legacyToPorts, connectionTypeOf, isDbTarget, isGenericEndpoint, isLegacyEndpoint, effectiveNode, flattenColumnName, routerPorts, renameGroupPort, removeGroupPort, ID_RE } from "./model.js";
import { openConditionEditor, interpretDraft } from "./condition_editor.js";
import { openSqlEditor } from "./sql_editor.js";
import { DB_TYPES, typeLabel as connTypeLabel, isFileType as isFileConnType } from "./connections.js";
import { validationBody } from "./validation_form.js";
import { endpointSection } from "./endpoint_ui.js";
import { sourceProperties } from "./source_ui.js";
import { delimiterInput } from "./delimiters.js";
import { convertLegacy, convertLookupSource } from "./endpoint.js";
import { operationSection, isActive as operationActive, modeOf } from "./target_ops_ui.js";
import { sameFamily, joinerRightNames } from "./types.js";
import { kindOf, KIND_HELP, SHORT_NOTE, badge, portDatatype, isCalculated, checksFor, functionBrowser, operatorsBlock, expressionEditor, newEditorState, hasDraft } from "./expr_editor.js";

export function field(label, input, help) {
  return h("label", { class: "field" }, h("span", { class: "flabel" }, label), input, help ? h("small", { class: "help" }, help) : null);
}
export const textInput = (value, onInput, attrs = {}) =>
  h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
export const textArea = (value, onInput, rows = 3, attrs = {}) =>
  h("textarea", { rows, value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
export function selectInput(value, options, onChange) {
  return h("select", { value, on: { change: (e) => onChange(e.target.value) } },
    options.map((o) => { const [v, l] = Array.isArray(o) ? o : [o, o]; return h("option", { value: v }, l); }));
}
export const checkInput = (checked, onChange, label) =>
  h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!checked, on: { change: (e) => onChange(e.target.checked) } }), label);

/** Editable list of rows. Column kinds: text (default), options (a select), pick(value, onChange) (custom control), text: "=" (a fixed label), textarea. */
export function rowsEditor({ rows, columns, onChange, addLabel = "Add", blank }) {
  const box = h("div", { class: "rows" });
  const cell = (row, c) => {
    const set = (v) => { row[c.key] = v; onChange(rows); };
    if (c.fixed) return h("span", { class: "eq" }, c.fixed);
    if (c.pick) return c.pick(row[c.key] ?? "", set);
    if (c.options) return selectInput(row[c.key] ?? "", c.options, set);
    if (c.textarea) return trackFocus(textArea(row[c.key] ?? "", set, 2, { placeholder: c.placeholder || c.key }));
    return textInput(row[c.key] ?? "", set, { placeholder: c.placeholder || c.key, list: c.list });
  };
  const render = () => box.replaceChildren(
    ...rows.map((row, i) => h("div", { class: "row" }, ...columns.map((c) => cell(row, c)),
      h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { rows.splice(i, 1); onChange(rows); render(); } } }, "×"))),
    h("button", { class: "add", type: "button", on: { click: () => { rows.push(blank()); onChange(rows); render(); } } }, addLabel));
  render();
  return box;
}

const typeOptions = (withBlank) => (withBlank ? [["", "(any)"]] : []).concat(COLUMN_TYPES.map((t) => [t, t]));

/** A field chooser: a drop-down of the fields that arrive at `port` once they are known, otherwise a text box. */
export function fieldPicker(ctx, port, value, onChange, placeholder = "choose a field") {
  const wrap = h("span", { class: "picker" });
  const build = () => {
    const fields = ctx.fields(port);
    if (!fields.length) return textInput(value, (v) => { value = v; onChange(v); }, { placeholder });
    const opts = [["", `(${placeholder})`], ...fields.map((f) => [f, f])];
    if (value && !fields.includes(value)) opts.push([value, `${value} (not available)`]);
    return selectInput(value || "", opts, (v) => { value = v; onChange(v); });
  };
  let seen = JSON.stringify(ctx.fields(port));
  wrap.appendChild(build());
  ctx.onFields(() => { const now = JSON.stringify(ctx.fields(port)); if (now !== seen) { seen = now; wrap.replaceChildren(build()); } });
  return wrap;
}

// ---- click-to-insert for expression boxes
let lastBox = null;
export function trackFocus(el) { el.addEventListener("focus", () => { lastBox = el; }); return el; }
export function insertText(text, cursorBack = 0) {
  const el = lastBox;
  if (!el) return false;
  const start = el.selectionStart ?? el.value.length, end = el.selectionEnd ?? start;
  el.value = el.value.slice(0, start) + text + el.value.slice(end);
  const pos = start + text.length - cursorBack;
  if (el.setSelectionRange) el.setSelectionRange(pos, pos);
  if (el.dispatchEvent) el.dispatchEvent(new Event("input", { bubbles: true }));
  if (el.focus) el.focus();
  return true;
}

/** The grouped function list (click inserts NAME() where you were typing) and the operator reference: the Filter and older Expression helpers. */
export function functionPanel(ctx) {
  const total = ((ctx.functions || {}).functions || []).length;
  return [h("details", {}, h("summary", {}, `Functions (${total})`), ...functionBrowser(ctx, insertText)), operatorsBlock(ctx)];
}

const chipButton = (name, extra = {}) => h("button", { class: "chip", type: "button", title: "Insert", "data-insert": name, ...extra, on: { click: () => insertText(name) } }, name);

/** Older expression nodes: incoming and outgoing fields plus the function list. Clicking a name inserts it where you were typing. */
function expressionHelper(ctx, outgoingNames) {
  const incoming = h("div", { class: "chips" }), outgoing = h("div", { class: "chips" });
  const fill = () => {
    const inc = ctx.fields("in");
    incoming.replaceChildren(...(inc.length ? inc.map((n) => chipButton(n)) : [h("small", { class: "help" }, "Connect this node's input to see its incoming fields.")]));
    const out = outgoingNames(inc);
    outgoing.replaceChildren(...(out.length ? out.map((n) => chipButton(n)) : [h("small", { class: "help" }, "none yet")]));
  };
  let seen = JSON.stringify(ctx.fields("in"));
  fill();
  ctx.onFields(() => { const now = JSON.stringify(ctx.fields("in")); if (now !== seen) { seen = now; fill(); } });
  const el = h("div", { class: "helper" }, h("h4", {}, "Incoming fields"), incoming, h("h4", {}, "Outgoing fields"), outgoing, ...functionPanel(ctx));
  el.refresh = fill;
  return el;
}

// ---- the port table of an Expression node: each port is Input, Output and/or Variable.
// Port kinds, help texts and checks live in expr_editor.js; the expression itself is written in the Expression tab.
function portTable(ctx, node, ed, onChange) {
  const c = node.config;
  const box = h("div", { class: "ports" });
  let checkCells = [], typeCells = [], moved = null;
  const buttons = new Map(), rows = new Map();
  // Input and pass-through ports show the ORIGINAL incoming datatype (read-only). Calculated ports choose a datatype, or "auto" to keep the expression's own.
  const typeSelect = (p) => {
    const dt = portDatatype(ctx, node, p);
    const sel = p.input && !p.variable
      ? selectInput(dt.type || "", [[dt.type || "", dt.label]], () => {})
      : selectInput(p.type || "", [["", "auto"], ...COLUMN_TYPES.map((t) => [t, t])], (v) => { p.type = v; onChange(); });
    sel.setAttribute("class", "ptype");
    sel.setAttribute("title", dt.title);
    if (p.input && !p.variable) sel.setAttribute("disabled", "");
    return sel;
  };
  const flag = (p, key, letter, title, apply) => h("label", { class: "flag", title }, h("input", { type: "checkbox", "data-flag": key, checked: !!p[key], on: { change: (e) => { apply(e.target.checked); render(); onChange(); } } }), letter);
  const openEditor = (p) => { ed.port = p; ed.view = "expression"; if (ctx.ensurePanelShare) ctx.ensurePanelShare(0.5); ctx.refreshPanel(); };
  const fillCheck = (cell, p, i) => {
    const warns = checksFor(ctx, node, i);
    cell.replaceChildren(...[
      warns.length ? h("small", { class: "warn", "data-role": "port-problem" }, warns.join(" ")) : h("small", { class: "good", "data-role": "port-ok" }, "✓ ok"),
      hasDraft(ed, p) ? h("small", { class: "warn", "data-role": "port-draft" }, "✎ Unconfirmed changes in the Expression tab") : null,
    ].filter(Boolean));
  };
  // Up and Down move the port exactly one place, found by the port itself (never by a position remembered from an earlier drawing).
  const move = (p, delta, dir) => {
    const from = c.ports.indexOf(p), to = from + delta;
    if (from < 0 || to < 0 || to >= c.ports.length) return;
    [c.ports[from], c.ports[to]] = [c.ports[to], c.ports[from]];
    moved = { p, dir };
    render(); onChange();
  };
  const card = (p, i) => {
    const kind = kindOf(p);
    const nameCtl = p.input && !p.variable
      ? h("span", { class: "pname" }, fieldPicker(ctx, "in", p.name || "", (v) => { p.name = v; onChange(); }, "incoming field"))
      : h("span", { class: "pname" }, textInput(p.name || "", (v) => { p.name = v; onChange(); }, { placeholder: "port name", "data-role": "port-name" }));
    const cell = h("div", { class: "pc-check" });
    checkCells.push([cell, p, i]);
    fillCheck(cell, p, i);
    const typeCell = h("div", { class: "pc-type" }, typeSelect(p));
    if (p.input && !p.variable) typeCells.push([typeCell, p]);
    const up = h("button", { class: "x", type: "button", title: "Move up one place", "aria-label": `Move ${p.name || "port"} up`, "data-action": "port-up", disabled: i === 0, on: { click: () => move(p, -1, "up") } }, "↑");
    const down = h("button", { class: "x", type: "button", title: "Move down one place", "aria-label": `Move ${p.name || "port"} down`, "data-action": "port-down", disabled: i === c.ports.length - 1, on: { click: () => move(p, 1, "down") } }, "↓");
    buttons.set(p, { up, down });
    const row = h("div", { class: `portcard kind-${kind}`, "data-port": p.name || "" },
      badge(kind, "pc-kind"),
      h("div", { class: "pc-name" }, nameCtl),
      h("div", { class: "pc-flags" },
        flag(p, "input", "I", "Input: reads the incoming field of this name", (on) => { p.input = on; if (on) { p.variable = false; p.expr = ""; p.type = ""; ed.drafts.delete(p); ed.checks.delete(p); } }),
        flag(p, "output", "O", "Output: the field leaves this node", (on) => { p.output = on; if (on) p.variable = false; }),
        flag(p, "variable", "V", "Variable: internal helper, never leaves this node", (on) => { p.variable = on; if (on) { p.input = false; p.output = false; } })),
      typeCell,
      isCalculated(p)
        ? h("div", { class: "pc-expr" },
          h("button", { class: `exprprev${p.expr ? "" : " empty"}`, type: "button", "data-role": "port-expr-preview", title: "Open this port's Expression tab", on: { click: () => openEditor(p) } }, p.expr || "(no expression yet: click to write one)"),
          h("button", { class: "btn small", type: "button", "data-action": "edit-expression", on: { click: () => openEditor(p) } }, "Expression…"))
        : h("small", { class: "pc-expr note", "data-role": "port-note", title: KIND_HELP[kind] }, SHORT_NOTE[kind] || ""),
      cell,
      h("div", { class: "pc-actions" }, up, down,
        h("button", { class: "x", type: "button", title: "Remove", "data-action": "port-remove", on: { click: () => { ed.drafts.delete(p); ed.checks.delete(p); c.ports.splice(c.ports.indexOf(p), 1); render(); onChange(); } } }, "×")));
    rows.set(p, row);
    return row;
  };
  const add = (port) => { c.ports.push(port); render(); onChange(); };
  const addAllIncoming = () => {
    const have = new Set(c.ports.filter((p) => p.input).map((p) => p.name));
    const fresh = ctx.fields("in").filter((f) => !have.has(f)).map((f) => ({ name: f, input: true, output: true }));
    if (!fresh.length) { toast(ctx.fields("in").length ? "Every incoming field is already a port." : "The incoming fields are not known yet: connect this node's input.", "info"); return; }
    const firstComputed = c.ports.findIndex((p) => !p.input);
    c.ports.splice(firstComputed < 0 ? c.ports.length : firstComputed, 0, ...fresh);   // inputs stay above the calculated ports
    render(); onChange();
  };
  const render = () => {
    checkCells = []; typeCells = []; buttons.clear(); rows.clear();
    box.replaceChildren(
      ...(c.ports.length
        ? [h("div", { class: "porthdr", "aria-hidden": "true" }, ["Type", "Port name", "I / O / V", "Datatype", "Expression", "Checks", ""].map((t) => h("span", {}, t))), ...c.ports.map(card)]
        : [h("p", { class: "help" }, "No ports yet. Add the incoming fields you need, then calculated fields.")]),
      h("div", { class: "mapbar" },
        h("button", { class: "btn small", type: "button", "data-action": "add-incoming", on: { click: addAllIncoming } }, "Add all incoming fields"),
        h("button", { class: "btn small", type: "button", "data-action": "add-input", on: { click: () => add({ name: "", input: true }) } }, "+ Input"),
        h("button", { class: "btn small", type: "button", "data-action": "add-variable", on: { click: () => add({ name: "", variable: true, expr: "" }) } }, "+ Variable"),
        h("button", { class: "btn small", type: "button", "data-action": "add-output", on: { click: () => add({ name: "", output: true, expr: "" }) } }, "+ Output")));
    if (moved) {                                    // the row jumped: keep the keyboard on it, show where it went, and keep it in view
      const row = rows.get(moved.p), b = buttons.get(moved.p);
      if (row) {
        row.classList.add("justmoved");
        const want = moved.dir === "up" ? b.up : b.down, other = moved.dir === "up" ? b.down : b.up;
        const target = want.hasAttribute("disabled") ? other : want;
        if (target.focus) target.focus();
        if (row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
      }
      moved = null;
    }
  };
  render();
  // The engine's latest answer or the incoming fields may change after a moment: refresh the check texts in place (never the inputs being typed in).
  const signature = () => JSON.stringify([ctx.fields("in"), ctx.engineMessages ? ctx.engineMessages(node) : [], ctx.incomingTypes ? ctx.incomingTypes(node) : {}]);
  let seen = signature();
  ctx.onFields(() => {
    const now = signature();
    if (now === seen) return;
    seen = now;
    checkCells.forEach(([cell, p, i]) => fillCheck(cell, p, i));
    typeCells.forEach(([cell, p]) => cell.replaceChildren(typeSelect(p)));
  });
  box.rerender = render;
  return box;
}

/** Under the port table: incoming fields (click to add as a pass-through port). What leaves the node is the designer's single "Fields leaving this node" section. */
function portsHelper(ctx, node) {
  const c = node.config;
  const incoming = h("div", { class: "chips" });
  const fill = () => {
    const have = new Set(c.ports.filter((p) => p.input).map((p) => p.name)), inc = ctx.fields("in");
    incoming.replaceChildren(...(inc.length ? inc.map((n) => h("button", {
      class: `chip${have.has(n) ? " added" : ""}`, type: "button", "data-add-port": n, title: have.has(n) ? "Already a port" : "Add as a pass-through port",
      on: { click: () => { if (!have.has(n)) { const firstComputed = c.ports.findIndex((p) => !p.input); c.ports.splice(firstComputed < 0 ? c.ports.length : firstComputed, 0, { name: n, input: true, output: true }); ctx.touch(); ctx.refreshPanel(); } } },
    }, n)) : [h("small", { class: "help" }, "Connect this node's input to see its incoming fields.")]));
  };
  fill();
  ctx.onFields(fill);
  const el = h("div", { class: "helper" },
    h("h4", {}, "Incoming fields (click to add as a pass-through port)"), incoming);
  el.refresh = fill;
  return el;
}

function jsonEditor(node, touch) {
  const msg = h("small", { class: "help" }, "");
  const area = textArea(JSON.stringify(node.config, null, 2), (v) => {
    try { node.config = JSON.parse(v); msg.textContent = ""; touch(); } catch (e) { msg.textContent = `not valid JSON yet: ${e.message}`; }
  }, 10);
  return h("div", {}, area, msg);
}

/** The target field mapping grid: every target column and the incoming field that feeds it. */
function mappingGrid(ctx, node) {
  const c = node.config;
  if (!Array.isArray(c.fields)) c.fields = [];
  const box = h("div", { class: "mapgrid" });
  const lower = (x) => String(x).toLowerCase();
  let seen = "";
  const render = () => {
    const incoming = ctx.fields("in"), table = isDbTarget(node.type) ? ctx.targetColumns() : null;
    seen = JSON.stringify([incoming, table]);
    const used = new Set(c.fields.filter((r) => r.target && r.source).map((r) => r.source));
    const mappedTargets = new Set(c.fields.filter((r) => r.target && r.source).map((r) => r.target));
    const mapByName = () => {
      if (table) c.fields = table.map((t) => ({ target: t, source: incoming.find((i) => lower(i) === lower(t)) || "" }));
      else c.fields = incoming.map((i) => ({ target: i, source: i }));
      ctx.touch(); render();
    };
    const rowEls = c.fields.map((r, i) => h("div", { class: "row maprow" },
      table ? selectInput(r.target || "", [["", "(target column)"], ...table.map((t) => [t, t])], (v) => { r.target = v; ctx.touch(); render(); })
        : textInput(r.target || "", (v) => { r.target = v; ctx.touch(); }, { placeholder: "target column" }),
      h("span", { class: "eq" }, "←"),
      fieldPicker(ctx, "in", r.source || "", (v) => { r.source = v; ctx.touch(); }, "not mapped"),
      h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { c.fields.splice(i, 1); ctx.touch(); render(); } } }, "×")));
    const notUsed = incoming.filter((f) => !used.has(f)), notLoaded = table ? table.filter((t) => !mappedTargets.has(t)) : [];
    const incomplete = c.fields.filter((r) => !(r.target && r.source) && (r.target || r.source)).length;
    box.replaceChildren(...[
      h("div", { class: "mapbar" },
        h("button", { class: "btn small", type: "button", "data-action": "map-by-name", on: { click: mapByName } }, table ? "Map to table columns by name" : "Map all fields by name"),
        h("button", { class: "btn small", type: "button", "data-action": "clear-mapping", on: { click: () => { c.fields = []; ctx.touch(); render(); } } }, "Clear"),
        isDbTarget(node.type) ? h("button", { class: "btn small", type: "button", "data-action": "load-columns", on: { click: () => ctx.loadTargetColumns().then(render) } }, table ? "Reload table columns" : "Load table columns") : null),
      c.fields.length ? h("div", { class: "rows" }, ...rowEls, h("button", { class: "add", type: "button", on: { click: () => { c.fields.push({ target: "", source: "" }); render(); } } }, "+ add row"))
        : h("div", {}, h("p", { class: "help" }, `No explicit mapping: every incoming field (${incoming.length}) is loaded under its own name.`),
          h("button", { class: "add", type: "button", on: { click: () => { c.fields.push({ target: "", source: "" }); render(); } } }, "+ add row")),
      c.fields.length && notUsed.length ? h("p", { class: "warn", "data-role": "unused-fields" }, `Incoming fields not loaded: ${notUsed.join(", ")}`) : null,
      table && c.fields.length && notLoaded.length ? h("p", { class: "warn", "data-role": "unmapped-columns" }, `Table columns that receive nothing: ${notLoaded.join(", ")}`) : null,
      incomplete ? h("p", { class: "warn" }, `${incomplete} row(s) need both a target and a source field; they are ignored until then.`) : null,
    ].filter(Boolean));
  };
  render();
  ctx.onFields(() => { if (JSON.stringify([ctx.fields("in"), isDbTarget(node.type) ? ctx.targetColumns() : null]) !== seen) render(); });
  return box;
}


// ---------------------------------------------------------------- Window
export const WINDOW_FUNCTIONS = [
  ["row_number", "ROW_NUMBER: 1, 2, 3 … in the partition"], ["rank", "RANK: ties share a rank, gaps after"], ["dense_rank", "DENSE_RANK: ties share a rank, no gaps"],
  ["lag", "LAG: value from an earlier row"], ["lead", "LEAD: value from a later row"], ["first_value", "FIRST_VALUE: first row of the partition"],
  ["last_value", "LAST_VALUE: last row of the partition"], ["running_sum", "Running SUM: total up to this row"], ["moving_avg", "Moving AVG: average of nearby rows"],
];
const NEEDS_FIELD = ["lag", "lead", "first_value", "last_value", "running_sum", "moving_avg"];
const FUNCTION_HELP = {
  row_number: "Numbers the rows of each partition 1, 2, 3 … in the order above.",
  rank: "Rows with equal order values share a rank; the next rank skips (1, 1, 3). Needs an order.",
  dense_rank: "Rows with equal order values share a rank; no gaps (1, 1, 2). Needs an order.",
  lag: "The value of the field from `offset` rows BEFORE this one; the default is used when there is no such row.",
  lead: "The value of the field from `offset` rows AFTER this one; the default is used when there is no such row.",
  first_value: "The value of the field in the first row of the partition.",
  last_value: "The value of the field in the last row of the partition (the whole partition, for every row).",
  running_sum: "Adds up the field from the first row of the partition to this row. Empty values add nothing.",
  moving_avg: "Average of the field over `preceding` rows before, this row and `following` rows after. Empty values are ignored.",
};

/** Text typed in a Default box becomes a number when it looks like one, true/false when it says so, otherwise stays text. Empty means none. */
export function parseDefault(text) {
  const t = String(text ?? "").trim();
  if (t === "") return "";
  if (/^-?\d+$/.test(t)) return Number(t);
  if (/^-?\d+\.\d+$/.test(t)) return Number(t);
  if (t === "true" || t === "false") return t === "true";
  return String(text);
}

function windowForm(ctx, node) {
  const c = node.config, t = ctx.touch;
  if (!Array.isArray(c.partition_by)) c.partition_by = [];
  if (!Array.isArray(c.order_by)) c.order_by = [];
  if (!Array.isArray(c.functions)) c.functions = [];
  const pick = (port, placeholder) => (value, set) => fieldPicker(ctx, port, value, set, placeholder);
  const box = h("div", { class: "winfuncs", "data-role": "window-functions" });
  let checkCells = [];

  const problems = (f, i) => {
    const own = [];
    if (!f.name) own.push("Give the output field a name.");
    else if (c.functions.some((g, j) => j !== i && g.name === f.name)) own.push("Another function has this name.");
    else if (!ID_RE.test(f.name)) own.push("Use letters, digits and underscore, not starting with a digit.");
    if (NEEDS_FIELD.includes(f.function) && !f.field) own.push("Choose the input field.");
    if (own.length) return own;
    const re = new RegExp(`^function '${String(f.name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}'`);
    return (ctx.engineMessages ? ctx.engineMessages(node) : []).filter((m) => re.test(m));
  };
  const fillCheck = (cell, f, i) => {
    const warns = problems(f, i);
    cell.replaceChildren(warns.length ? h("small", { class: "warn", "data-role": "function-problem" }, warns.join(" ")) : h("small", { class: "good", "data-role": "function-ok" }, "✓ ok"));
  };
  const numberBox = (value, onInput, placeholder, attrs = {}) => textInput(value ?? "", onInput, { placeholder, class: "num", ...attrs });

  const card = (f, i) => {
    const cell = h("div", { class: "pc-check" });
    checkCells.push([cell, f, i]);
    fillCheck(cell, f, i);
    const params = [];
    if (NEEDS_FIELD.includes(f.function)) params.push(h("label", { class: "fparam" }, h("span", { class: "flabel" }, "Input field"), fieldPicker(ctx, "in", f.field || "", (v) => { f.field = v; t(); render(); }, "input field")));
    if (f.function === "lag" || f.function === "lead") {
      params.push(h("label", { class: "fparam" }, h("span", { class: "flabel" }, "Offset (rows)"), numberBox(f.offset ?? 1, (v) => { f.offset = v; t(); }, "1", { "data-role": "fn-offset" })));
      params.push(h("label", { class: "fparam" }, h("span", { class: "flabel" }, "Default if no row"), textInput(f.default ?? "", (v) => { f.default = parseDefault(v); t(); }, { placeholder: "empty", "data-role": "fn-default" })));
    }
    if (f.function === "moving_avg") {
      params.push(h("label", { class: "fparam" }, h("span", { class: "flabel" }, "Rows before"), numberBox(f.preceding ?? "", (v) => { f.preceding = v; t(); }, "e.g. 2", { "data-role": "fn-preceding" })));
      params.push(h("label", { class: "fparam" }, h("span", { class: "flabel" }, "Rows after"), numberBox(f.following ?? 0, (v) => { f.following = v; t(); }, "0", { "data-role": "fn-following" })));
    }
    return h("div", { class: "portcard winfn", "data-function": f.name || "" },
      h("div", { class: "winfn-top" },
        h("label", { class: "fparam grow" }, h("span", { class: "flabel" }, "Output field"), textInput(f.name || "", (v) => { f.name = v; t(); checkCells.forEach(([cl, g, k]) => fillCheck(cl, g, k)); }, { placeholder: "new field name", "data-role": "fn-name" })),
        h("label", { class: "fparam grow" }, h("span", { class: "flabel" }, "Function"), selectInput(f.function || "row_number", WINDOW_FUNCTIONS, (v) => { f.function = v; t(); render(); note(); })),
        h("div", { class: "pc-actions" },
          h("button", { class: "x", type: "button", title: "Move up", "data-action": "fn-up", on: { click: () => { if (i > 0) { [c.functions[i - 1], c.functions[i]] = [c.functions[i], c.functions[i - 1]]; t(); render(); } } } }, "↑"),
          h("button", { class: "x", type: "button", title: "Move down", "data-action": "fn-down", on: { click: () => { if (i < c.functions.length - 1) { [c.functions[i + 1], c.functions[i]] = [c.functions[i], c.functions[i + 1]]; t(); render(); } } } }, "↓"),
          h("button", { class: "x", type: "button", title: "Remove", "data-action": "fn-remove", on: { click: () => { c.functions.splice(i, 1); t(); render(); } } }, "×"))),
      params.length ? h("div", { class: "winfn-params" }, ...params) : null,
      h("small", { class: "help" }, FUNCTION_HELP[f.function] || ""),
      cell);
  };
  const render = () => {
    checkCells = [];
    box.replaceChildren(...(c.functions.length ? c.functions.map(card) : [h("p", { class: "help" }, "No functions yet. Add one: each adds a new field to every row.")]),
      h("button", { class: "add", type: "button", "data-action": "fn-add", on: { click: () => { c.functions.push({ name: "", function: "row_number" }); t(); render(); } } }, "+ add function"));
  };
  render();
  ctx.onFields(() => checkCells.forEach(([cell, f, i]) => fillCheck(cell, f, i)));

  const hasOrder = () => c.order_by.some((k) => k.field);
  const orderNote = h("small", { class: "warn", "data-role": "window-order-note" });
  function note() {
    const needs = c.functions.filter((f) => f.function && f.function !== "row_number").map((f) => f.name || f.function);
    orderNote.textContent = needs.length && !hasOrder() ? `These functions need an order: ${needs.join(", ")}. Add at least one order field.` : "";
  }
  note();
  return [
    field("Partition by", rowsEditor({
      rows: c.partition_by.map((f) => ({ field: f })), columns: [{ key: "field", pick: pick("in", "partition field") }],
      onChange: (rows) => { c.partition_by = rows.map((r) => r.field).filter(Boolean); t(); }, addLabel: "+ add partition field", blank: () => ({ field: "" }),
    }), "Rows with the same values in these fields form one group; the functions start again in each. Leave empty to treat all rows as one group."),
    field("Order by", rowsEditor({
      rows: c.order_by, columns: [{ key: "field", pick: pick("in", "order field") }, { key: "order", options: [["asc", "ascending"], ["desc", "descending"]] }, { key: "nulls", options: [["last", "empty last"], ["first", "empty first"]] }],
      onChange: () => { t(); note(); }, addLabel: "+ add order field", blank: () => ({ field: "", order: "asc", nulls: "last" }),
    }), "The order of the rows inside each group. Every function except ROW_NUMBER needs it."),
    orderNote,
    field("Window functions", box, "Each function adds one field. Rows leave grouped by partition, in this order. The node holds every row in memory."),
  ];
}

// ---------------------------------------------------------------- Router
function routerForm(ctx, node) {
  const c = node.config, t = ctx.touch;
  if (!Array.isArray(c.groups)) c.groups = [];
  const box = h("div", { class: "groups", "data-role": "router-groups" });
  const summary = (g) => {
    const n = (g.conditions || []).filter((x) => x && String(x.expr || "").trim()).length;
    if (!n) return "(no condition yet: click to add one)";
    const first = String(g.conditions.find((x) => String(x.expr || "").trim()).expr).trim().replace(/\s+/g, " ");
    return `${n} condition${n === 1 ? "" : "s"}: ${first.length > 60 ? first.slice(0, 59) + "…" : first}${n > 1 ? " …" : ""}`;
  };

  function openEditor(g) {
    const fields = ctx.fields("in");
    openConditionEditor({
      title: `Conditions of group “${g.name || "(unnamed)"}”`,
      intro: `A row goes to this group when ${g.match === "any" ? "AT LEAST ONE" : "EVERY"} condition below is true. Each condition is an expression that gives true or false; every DataFlowX function can be used. An unknown (NULL) result counts as not true.`,
      conditions: g.conditions || [], ctx,
      fieldSets: [{ title: "Incoming fields", names: fields, empty: "Connect this node's input to see its fields." }],
      validate: async (drafts) => {
        const r = await ctx.checkNode(node, (cfg) => { const target = cfg.groups[c.groups.indexOf(g)]; target.conditions = drafts; });
        const name = String(g.name || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const mineRe = new RegExp(`^group '${name}'`);
        return interpretDraft(r, node.id, (m) => mineRe.test(m), (m) => { const x = /^group '[^']*' condition (\d+)/.exec(m); return x ? Number(x[1]) - 1 : null; });
      },
      onSave: (conds) => { g.conditions = conds; t(); ctx.refreshPanel(); },
    });
  }

  const render = () => {
    const rows = c.groups.map((g, i) => h("div", { class: "grouprow", "data-group": g.name || "" },
      h("span", { class: "gname" }, textInput(g.name || "", () => {}, { placeholder: "group name", "data-role": "group-name" })),
      selectInput(g.match || "all", [["all", "all conditions (AND)"], ["any", "any condition (OR)"]], (v) => { g.match = v; t(); render(); }),
      h("button", { class: `exprprev${(g.conditions || []).some((x) => x && String(x.expr || "").trim()) ? "" : " empty"}`, type: "button", "data-role": "group-condition", title: "Open the condition editor", on: { click: () => openEditor(g) } }, summary(g)),
      h("span", { class: "pc-actions" },
        h("button", { class: "x", type: "button", title: "Move up", "data-action": "group-up", on: { click: () => { if (i > 0) { [c.groups[i - 1], c.groups[i]] = [c.groups[i], c.groups[i - 1]]; t(); render(); } } } }, "↑"),
        h("button", { class: "x", type: "button", title: "Move down", "data-action": "group-down", on: { click: () => { if (i < c.groups.length - 1) { [c.groups[i + 1], c.groups[i]] = [c.groups[i], c.groups[i + 1]]; t(); render(); } } } }, "↓"),
        h("button", { class: "x", type: "button", title: "Delete this group", "data-action": "group-delete", on: { click: () => deleteGroup(i) } }, "×"))));
    // the name boxes commit on change (leaving the box), so a link follows the group only when the new name is a valid output name
    rows.forEach((row, i) => {
      const input = row.children[0].children[0], g = c.groups[i];
      input.addEventListener("change", (e) => commitName(g, e.target.value.trim(), input));
      const msgs = groupMessages(g, i);
      if (msgs.length) row.appendChild(h("small", { class: "warn grouprow-warn", "data-role": "group-problem" }, msgs.join(" ")));
    });
    box.replaceChildren(
      h("div", { class: "grouprow defaultrow", "data-group": "default", "data-role": "default-group" },
        h("span", { class: "gname" }, h("strong", {}, "default")), h("span", { class: "help" }, "created automatically"),
        h("span", { class: "help grow" }, "Rows that match no group above go here. It cannot be renamed or deleted."), h("span", {})),
      ...rows,
      h("button", { class: "add", type: "button", "data-action": "group-add", on: { click: addGroup } }, "+ add group"));
  };

  function groupMessages(g, i) {
    const out = [];
    const name = g.name || "";
    if (!name) out.push("Give the group a name.");
    else if (!ID_RE.test(name)) out.push("Use letters, digits and underscore, not starting with a digit.");
    else if (["default", "out"].includes(name.toLowerCase())) out.push(`“${name}” is reserved.`);
    else if (c.groups.some((o, j) => j !== i && (o.name || "").toLowerCase() === name.toLowerCase())) out.push("Another group has this name.");
    if (!(g.conditions || []).some((x) => x && String(x.expr || "").trim())) out.push("Add at least one condition.");
    return out;
  }

  function nextName() { for (let n = 1; ; n++) { const name = `group_${n}`; if (!c.groups.some((g) => g.name === name)) return name; } }
  function addGroup() { c.groups.push({ name: nextName(), match: "all", conditions: [] }); t(); ctx.refreshPanel(); }
  function commitName(g, value, input) {
    const old = g.name || "";
    if (value === old) return;
    const others = c.groups.filter((o) => o !== g).map((o) => (o.name || "").toLowerCase());
    if (!ID_RE.test(value) || ["default", "out"].includes(value.toLowerCase()) || others.includes(value.toLowerCase())) {
      toast(!ID_RE.test(value) ? "Group names use letters, digits and underscore, and start with a letter or underscore." : `“${value}” is reserved or already used by another group.`, "error");
      input.value = old;
      return;
    }
    g.name = value;
    if (old) renameGroupPort(ctx.model, node.id, old, value);
    t(); ctx.refreshPanel();
  }
  function deleteGroup(i) {
    const g = c.groups[i], linked = ctx.model.edges.filter((e) => e.from === node.id && e.fromPort === g.name).length;
    if ((linked || (g.conditions || []).length) && !window.confirm(`Delete group “${g.name || "(unnamed)"}”${linked ? ` and its ${linked} link${linked === 1 ? "" : "s"}` : ""}?`)) return;
    c.groups.splice(i, 1);
    if (g.name) removeGroupPort(ctx.model, node.id, g.name);
    t(); ctx.refreshPanel();
  }
  render();
  ctx.onFields(() => { /* names and conditions are edited here; nothing depends on the incoming fields */ });
  return [
    field("Routing mode", selectInput(c.mode || "all_matches", [["all_matches", "Every group a row satisfies (a row can go to several)"], ["first_match", "Only the first group a row satisfies"]], (v) => { c.mode = v; t(); }),
      "Rows that satisfy no group always go to the default group."),
    field("Groups", box, `Each group is an output of this node: drag from its dot on the node's right edge to link it. Outputs now: ${routerPorts(c).join(", ")}.`),
  ];
}

// ---------------------------------------------------------------- Lookup
const LOOKUP_OPERATORS = [["=", "="], ["<>", "<>"], ["<", "<"], ["<=", "<="], [">", ">"], [">=", ">="]];

function lookupForm(ctx, node) {
  const c = node.config, t = ctx.touch;
  if (!c.source || typeof c.source !== "object") c.source = { connection: "" };
  const src = c.source;
  if (!Array.isArray(c.conditions)) c.conditions = [];
  if (!Array.isArray(c.advanced_conditions)) c.advanced_conditions = [];
  if (!Array.isArray(c.return_fields)) c.return_fields = [];
  const lookupFields = () => (ctx.lookupFields && ctx.lookupFields()) || [];
  const lookupPicker = (placeholder) => (value, set) => {
    const wrap = h("span", { class: "picker" });
    const build = () => {
      const names = lookupFields();
      if (!names.length) return textInput(value, (v) => { value = v; set(v); }, { placeholder });
      const opts = [["", `(${placeholder})`], ...names.map((f) => [f, f])];
      if (value && !names.includes(value)) opts.push([value, `${value} (not available)`]);
      return selectInput(value || "", opts, (v) => { value = v; set(v); });
    };
    let seen = JSON.stringify(lookupFields());
    wrap.appendChild(build());
    ctx.onFields(() => { const now = JSON.stringify(lookupFields()); if (now !== seen) { seen = now; wrap.replaceChildren(build()); } });
    return wrap;
  };
  const inPick = (value, set) => fieldPicker(ctx, "in", value, set, "incoming field");

  // --- source
  // The standard way: choose a connection, then the file or table in the selection window (same as a Source). Its settings follow the connection's type:
  // column types for a file, the Lookup override for a database. A source saved with an explicit type (CSV / PostgreSQL / MySQL) keeps working and can be converted.
  const conns = ctx.connectionList ? ctx.connectionList() : [];
  const legacySource = !!src.type;
  const srcConn = conns.find((x) => x.name === src.connection) || null;
  const isDb = legacySource ? src.type !== "csv" : !!srcConn && !isFileConnType(srcConn.type);
  const isFile = legacySource ? src.type === "csv" : !!srcConn && isFileConnType(srcConn.type);
  const columnTypes = () => {
    if (!src.schema) src.schema = {};
    return field("Column types", rowsEditor({
      rows: Object.entries(src.schema).map(([column, type]) => ({ column, type })),
      columns: [{ key: "column", placeholder: "column" }, { key: "type", options: typeOptions(false) }],
      onChange: (rows) => { src.schema = Object.fromEntries(rows.filter((r) => r.column).map((r) => [r.column, r.type || "string"])); t(); },
      addLabel: "+ add column type", blank: () => ({ column: "", type: "string" }),
    }), "Give key columns the same type as the incoming field: text never equals a number.");
  };
  const overrideBox = () => h("div", { class: "field overridebox", "data-role": "override-box" },
    h("span", { class: "flabel" }, "Lookup override"),
    h("div", { class: "overriderow" },
      h("button", { class: "btn", type: "button", "data-action": "lookup-override", on: { click: openOverride } }, c.override ? "Edit Lookup Override…" : "Lookup Override…"),
      c.override ? h("button", { class: "btn small", type: "button", "data-action": "clear-override", on: { click: () => { delete c.override; t(); ctx.refreshPanel(); } } }, "Clear") : null,
      c.override ? h("code", { class: "overridepreview", "data-role": "override-preview", title: c.override }, c.override.replace(/\s+/g, " ").slice(0, 120)) : h("small", { class: "help" }, "none: the table above is read")),
    h("small", { class: "help" }, "Your own SELECT replaces the table. It opens in its own window and is validated before it is saved."));
  let sourceBlock;
  if (!legacySource) {
    sourceBlock = [
      h("p", { class: "help" }, "Read once into memory when the run starts; every incoming row is looked up in it."),
      ...endpointSection({ type: "lookup_source", id: node.id, config: src },
        // an override is SQL: it goes when the lookup moves to a file connection
        { ...ctx, touch: () => { const cn = conns.find((x) => x.name === src.connection); if (cn && isFileConnType(cn.type)) delete c.override; t(); } }, { hasOverride: !!c.override }),
      isFile ? columnTypes() : null,
      isDb ? overrideBox() : null,
    ].filter(Boolean);
  } else {
    const files = conns.filter((x) => isFileConnType(x.type));
    let chosen = files.length ? files[0].name : "";
    const names = ctx.connectionsByType ? ctx.connectionsByType(src.type) : (ctx.connections || []);
    sourceBlock = [
      h("div", { class: "notice", "data-role": "legacy-endpoint" },
        h("p", {}, `This lookup source uses the older ${src.type === "csv" ? "CSV file" : connTypeLabel(src.type)} setting. It still runs; the standard way is a connection plus the file or table chosen in a window.`),
        src.type === "csv" ? (files.length ? selectInput(chosen, files.map((x) => [x.name, x.name]), (v) => { chosen = v; }) : h("small", { class: "help" }, "Create a file connection (ff_…) on the Connections page to convert this source.")) : null,
        src.type !== "csv" || files.length ? h("button", { class: "btn small", type: "button", "data-action": "convert-lookup-source", on: { click: () => {
          const r = convertLookupSource(src, conns, chosen);
          if (!r.ok) { toast(r.reason, "error"); return; }
          c.source = r.source; t(); ctx.refreshPanel();
        } } }, "Convert to the standard source") : null),
      ...(src.type === "csv" ? [
        field("File path", textInput(src.path, (v) => { src.path = v; t(); }, { placeholder: "customers.csv" }), "Relative to the server's data folder."), columnTypes(),
      ] : [
        h("datalist", { id: "dl-lkp-conns" }, names.map((n) => h("option", { value: n }))),
        field(`${connTypeLabel(src.type)} connection`, textInput(src.connection, (v) => { src.connection = v; t(); }, { list: "dl-lkp-conns", placeholder: "connection name", "data-role": "lookup-connection" })),
        field("Table", textInput(src.object, (v) => { src.object = v; t(); }, { placeholder: src.type === "mysql" ? "database.table" : "schema.table" }), c.override ? "Not used while a Lookup override is set." : "Reads every column."),
        overrideBox(),
      ]),
    ];
  }

  function openOverride() {
    openSqlEditor({
      sql: c.override || (src.object ? `SELECT * FROM ${src.object}` : ""),
      validate: async (sql) => {
        const r = await ctx.checkNode(node, (cfg) => { cfg.override = sql; });
        const mine = ((r.errors || []).filter((e) => e.startsWith(`[${node.id}] `)).map((e) => e.slice(node.id.length + 3)))
          .filter((m) => /^(lookup (source|override)|a Lookup override|the Lookup override|config\.(source|connection)|source\.type|connection )/.test(m));
        const info = (r.meta || {})[node.id];
        if (mine.length) return { ok: false, messages: mine };
        if (!info || !info.lookup_fields) return { ok: false, messages: ["The query could not be checked yet: choose the connection first."] };
        return { ok: true, messages: [], columns: info.lookup_fields };
      },
      onSave: (sql) => { if (sql) c.override = sql; else delete c.override; t(); ctx.refreshPanel(); },
    });
  }

  // --- conditions
  const condBox = rowsEditor({
    rows: c.conditions, columns: [{ key: "input", pick: (v, set) => inPick(v, set) }, { key: "operator", options: LOOKUP_OPERATORS }, { key: "lookup", pick: lookupPicker("lookup column") }],
    onChange: t, addLabel: "+ add condition", blank: () => ({ input: "", operator: "=", lookup: "" }),
  });
  const advCount = () => c.advanced_conditions.filter((x) => x && String(x.expr || "").trim()).length;
  function openAdvanced() {
    const incoming = ctx.fields("in").map((f) => `IN_${f}`), lk = lookupFields().map((f) => `LKP_${f}`);
    openConditionEditor({
      title: "Advanced lookup conditions", noun: "condition", ctx,
      intro: "Write conditions over both sides: incoming fields start with IN_ and lookup columns with LKP_ (for example IN_AMOUNT >= LKP_MIN_AMOUNT). All conditions, and the simple conditions above, must be true together.",
      conditions: c.advanced_conditions,
      fieldSets: [{ title: "Incoming fields (IN_)", names: incoming, empty: "Connect this node's input to see its fields." }, { title: "Lookup columns (LKP_)", names: lk, empty: "Choose the lookup source to see its columns." }],
      validate: async (drafts) => {
        const r = await ctx.checkNode(node, (cfg) => { cfg.advanced_conditions = drafts; });
        return interpretDraft(r, node.id, (m) => /^advanced condition \d+/.test(m) || /^(lookup (source|override)|config\.source)/.test(m), (m) => { const x = /^advanced condition (\d+)/.exec(m); return x ? Number(x[1]) - 1 : null; });
      },
      onSave: (conds) => { c.advanced_conditions = conds; t(); ctx.refreshPanel(); },
    });
  }

  // --- return fields
  const returnBox = rowsEditor({
    rows: c.return_fields, columns: [{ key: "field", pick: lookupPicker("lookup column") }, { key: "output", placeholder: "output name (same as column)" },
      { key: "default", placeholder: "default if no match", pick: (v, set) => textInput(v ?? "", (x) => set(parseDefault(x)), { placeholder: "default if no match" }) }],
    onChange: t, addLabel: "+ add return field", blank: () => ({ field: "", output: "", default: "" }),
  });
  const addAll = () => {
    const have = new Set(c.return_fields.map((r) => r.field)), incoming = new Set(ctx.fields("in")), used = new Set([...incoming, ...c.return_fields.map((r) => r.output || r.field)]);
    const fresh = lookupFields().filter((f) => !have.has(f)).map((f) => {
      let out = f;
      if (used.has(out)) out = `lkp_${f}`;
      used.add(out);
      return out === f ? { field: f, output: "", default: "" } : { field: f, output: out, default: "" };
    });
    if (!fresh.length) { toast(lookupFields().length ? "Every lookup column is already returned." : "The lookup columns are not known yet: choose the source first.", "info"); return; }
    c.return_fields.push(...fresh); t(); ctx.refreshPanel();
  };

  const columnsNote = () => (lookupFields().length ? `Lookup columns: ${lookupFields().join(", ")}` : "The lookup columns appear once the source can be read.");
  const colsEl = h("small", { class: "help", "data-role": "lookup-columns" }, columnsNote());
  ctx.onFields(() => { colsEl.textContent = columnsNote(); });

  return [
    ...sourceBlock, colsEl,
    field("Lookup conditions", condBox, "Each row compares an incoming field with a lookup column; every row must be true. A NULL never matches. Equality (=) conditions make the lookup fast."),
    h("div", { class: "field" }, h("span", { class: "flabel" }, "Advanced conditions"),
      h("div", { class: "overriderow" }, h("button", { class: "btn", type: "button", "data-action": "advanced-conditions", on: { click: openAdvanced } }, `Advanced Conditions…${advCount() ? ` (${advCount()})` : ""}`),
        h("small", { class: "help", "data-role": "advanced-summary" }, advCount() ? c.advanced_conditions.filter((x) => String(x.expr || "").trim()).map((x) => String(x.expr).trim().replace(/\s+/g, " ")).join("  AND  ").slice(0, 140) : "none: use this for ranges and expressions over both sides"))),
    field("Return fields", returnBox, "The lookup columns added to every row. The output name must be new; the default is used when nothing matches."),
    h("div", { class: "mapbar" }, h("button", { class: "btn small", type: "button", "data-action": "add-all-lookup", on: { click: addAll } }, "Add all lookup columns")),
    field("When several lookup rows match", selectInput(c.multiple_match || "first", [["first", "Use the first row"], ["last", "Use the last row"], ["error", "Reject the incoming row"]], (v) => { c.multiple_match = v; t(); }), "First and last follow the order of the lookup source."),
    field("When no lookup row matches", selectInput(c.no_match || "null", [["null", "Return empty values (or the defaults)"], ["reject", "Reject the incoming row"]], (v) => { c.no_match = v; t(); })),
  ];
}

/** Friendly names for the statistics an operator reports (run results and the node form). */
const STAT_LABELS = {
  rows_checked: "Rows checked", rows_kept: "Rows kept", rows_removed: "Rows removed (NULL found)", rows_routed: "Rows sent to the second output",
  duplicates_found: "Duplicate rows (not kept)", duplicate_groups: "Keys that had duplicates", distinct_keys: "Distinct keys", null_key_rows: "Rows with a NULL key (never duplicates)",
  primary_in: "Primary rows", reference_in: "Reference rows", matched: "Primary rows with a match", unmatched: "Primary rows without a match",
  reference_keys: "Reference entries held in memory", strategy: "Matching strategy",
  rows_valid: "Valid records", rows_warning: "Valid records with warnings", rows_invalid: "Invalid records", rows_to_invalid_output: "Records sent to the invalid output", failed_rule_total: "Rule failures in total",
  records_in: "JSON records read", records_ok: "Records flattened", rows_generated: "Rows produced", records_without_rows: "Records that gave no row",
  empty_arrays: "Empty arrays", null_arrays: "Null or missing arrays", null_elements: "Null array elements", malformed_records: "Malformed JSON records",
  structure_errors: "Unexpected structure", values_set_to_null: "Values set to NULL (could not convert)", largest_record_rows: "Most rows from one record",
  routed_rows: "Rows routed", unlinked_outputs: "Outputs not linked (their rows are dropped)", lookup_rows: "Lookup rows loaded",
  multiple_matches: "Rows with several matches", partitions: "Partitions", windowed_rows: "Rows windowed",
  load_method: "Load method", list_file: "List file", source_directory: "Source directory", files_listed: "Files listed", files_processed: "Files read",
  files_skipped: "Files skipped", files_failed: "Files failed", rows_read: "Records read from all files", blank_lines_ignored: "Blank lines ignored in the list",
  files_not_shown: "More files (see the run's full per-file list)",
  hashed_fields: "Fields hashed", first_key: "First key", last_key: "Last key", sorted_rows: "Rows sorted", groups: "Groups", grouped_rows: "Rows grouped",
};
/** Statistics whose key means something else for one node type (Row Existence and Lookup both report "matched"). */
const STAT_LABELS_BY_TYPE = { lookup: { matched: "Rows matched", unmatched: "Rows not matched" } };
export function statLabel(key, nodeType) {
  const own = nodeType && STAT_LABELS_BY_TYPE[nodeType];
  if (own && own[key]) return own[key];
  if (STAT_LABELS[key]) return STAT_LABELS[key];
  const m = /^nulls_in_(.+)$/.exec(key);
  if (m) return `NULL values in ${m[1]}`;
  const fl = /^file_(\d+)$/.exec(key);                                   // M29: one line per file of an Indirect Source
  if (fl) return `File ${fl[1]}`;
  const rf = /^rule_failed:(.+)$/.exec(key);
  if (rf) return `Records failing rule ${rf[1]}`;
  const t = key.replace(/_/g, " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/** Choose fields from the incoming ones: click to add or remove. `ordered` also lists the choice with up / down / remove (order matters for a hash).
 *  Without known incoming fields (input not linked yet) it falls back to a comma separated text box. `list` is edited in place. */
function columnPicker(ctx, list, onChange, { ordered = false, port = "in" } = {}) {
  const box = h("div", { class: "colpick", "data-role": "column-picker" });
  let seen = JSON.stringify(ctx.fields(port));
  const set = (next) => { list.splice(0, list.length, ...next); onChange(); render(); };
  const render = () => {
    const incoming = ctx.fields(port);
    const missing = incoming.length ? list.filter((c) => !incoming.includes(c)) : [];
    const move = (i, d) => { const next = list.slice(); const j = i + d; if (j < 0 || j >= next.length) return; [next[i], next[j]] = [next[j], next[i]]; set(next); };
    box.replaceChildren(...[
      incoming.length ? h("div", { class: "mapbar" },
        h("button", { class: "btn small", type: "button", "data-action": "select-all", on: { click: () => set(incoming.slice()) } }, "Select all incoming fields"),
        h("button", { class: "btn small", type: "button", "data-action": "clear-columns", on: { click: () => set([]) } }, "Clear")) : null,
      incoming.length
        ? h("div", { class: "colchips" }, incoming.map((f) => h("button", {
          class: `chip${list.includes(f) ? " on" : ""}`, type: "button", "data-col": f, "aria-pressed": list.includes(f) ? "true" : "false", title: list.includes(f) ? "Click to remove" : "Click to add",
          on: { click: () => set(list.includes(f) ? list.filter((x) => x !== f) : [...list, f]) } }, f)))
        : h("div", {}, textInput(list.join(", "), (v) => { list.splice(0, list.length, ...v.split(",").map((x) => x.trim()).filter(Boolean)); onChange(); }, { placeholder: "field names, separated by commas", "data-role": "column-text" }),
          h("small", { class: "help" }, "Connect this node's input to choose from its fields.")),
      ordered && list.length ? h("ol", { class: "orderlist", "data-role": "column-order" }, list.map((c, i) => h("li", { "data-col": c },
        h("span", { class: "chip static" }, c),
        h("button", { class: "x", type: "button", title: "Earlier", "data-action": "col-up", on: { click: () => move(i, -1) } }, "↑"),
        h("button", { class: "x", type: "button", title: "Later", "data-action": "col-down", on: { click: () => move(i, 1) } }, "↓"),
        h("button", { class: "x", type: "button", title: "Remove", "data-action": "col-remove", on: { click: () => set(list.filter((_, k) => k !== i)) } }, "×")))) : null,
      missing.length ? h("p", { class: "warn", "data-role": "missing-columns" }, `Not available upstream: ${missing.join(", ")}`) : null,
    ].filter(Boolean));
  };
  render();
  ctx.onFields(() => { const now = JSON.stringify(ctx.fields(port)); if (now !== seen) { seen = now; render(); } });
  return box;
}

// ---- the Joiner: three tabs. "Join" is the default (column pairs); "Advanced Condition" takes a formula; "Output Columns" chooses what leaves the node.
const joinerView = new WeakMap();
const typeLabel = (t) => t || "unknown";

function joinerForm(ctx, node, pick) {
  const c = node.config, t = ctx.touch;
  const view = joinerView.get(node) || { view: "join" };
  joinerView.set(node, view);
  const types = () => ({ left: ctx.incomingTypes(node, "left"), right: ctx.incomingTypes(node, "right") });
  const advanced = () => c.condition_mode === "advanced";

  // What the engine says about this Joiner right now (datatype mismatches, name conflicts, bad formulas ...), shown on every tab.
  const messages = h("ul", { class: "errors", "data-role": "join-errors" });
  const fillMessages = () => { const m = ctx.engineMessages(node); messages.replaceChildren(...m.map((x) => h("li", {}, x))); messages.hidden = !m.length; };
  fillMessages(); ctx.onFields(fillMessages);

  const tab = (k, label) => h("button", { class: `subtab${view.view === k ? " active" : ""}`, type: "button", role: "tab", "data-subtab": k, "aria-selected": view.view === k ? "true" : "false",
    on: { click: () => { if (view.view !== k) { view.view = k; ctx.refreshPanel(); } } } }, label, k === "advanced" && advanced() ? " (in use)" : "");
  const bar = h("div", { class: "subtabs", role: "tablist" }, tab("join", "Join"), tab("advanced", "Advanced Condition"), tab("output", "Output Columns"));

  let content;
  if (view.view === "advanced") content = joinerAdvanced(ctx, node, types);
  else if (view.view === "output") content = joinerOutputs(ctx, node, types);
  else content = joinerSimple(ctx, node, pick, types, advanced);
  return [h("div", { class: "joinwork" }, bar, messages, ...content)];
}

function joinerSimple(ctx, node, pick, types, advanced) {
  const c = node.config, t = ctx.touch;
  // One line per condition: the two columns with their datatypes; a mismatch is shown in red as soon as it is chosen.
  const checks = h("ul", { class: "joinchecks", "data-role": "join-type-checks" });
  const fillChecks = () => {
    const ty = types();
    checks.replaceChildren(...c.conditions.filter((x) => x.left && x.right).map((x) => {
      const lt = ty.left[x.left], rt = ty.right[x.right], bad = !sameFamily(lt, rt);
      return h("li", { class: bad ? "bad" : "ok", "data-role": bad ? "join-type-error" : "join-type-ok" },
        bad ? `Data type mismatch: left ${x.left} is ${lt} but right ${x.right} is ${rt}. Choose columns of the same type.`
          : `${x.left} (${typeLabel(lt)}) = ${x.right} (${typeLabel(rt)})`);
    }));
  };
  fillChecks(); ctx.onFields(fillChecks);
  return [
    advanced() ? h("div", { class: "notice", "data-role": "join-advanced-active" }, h("p", {}, "The Advanced Condition is being used, so the column pairs below are ignored."),
      h("button", { class: "btn small", type: "button", "data-action": "use-simple", on: { click: () => { c.condition_mode = "simple"; t(); ctx.refreshPanel(); } } }, "Use the column pairs instead")) : null,
    field("Join type", selectInput(c.join_type || "inner", [["inner", "Inner: only rows that match"], ["left", "Left: every left row, matched or not"], ["right", "Right: every right row, matched or not"], ["full", "Full: every row from both"]], (v) => { c.join_type = v; t(); })),
    field("Join condition", rowsEditor({
      rows: c.conditions, columns: [{ key: "left", pick: pick("left", "left field") }, { fixed: "=" }, { key: "right", pick: pick("right", "right field") }],
      onChange: () => { t(); fillChecks(); }, addLabel: "+ add condition", blank: () => ({ left: "", right: "" }),
    }), "Each row compares one left field with one right field; every row must match. The two fields need the same type (all number types are compatible). A NULL never matches anything. The right input is held in memory, so put the smaller input on the right."),
    checks,
    field("Prefix for right fields whose name is already used", textInput(c.right_prefix ?? "right_", (v) => { c.right_prefix = v; t(); }), "Only colliding names are renamed (upper and lower case are not told apart), for example right_CUSTOMER_ID."),
  ];
}

function joinerAdvanced(ctx, node, types) {
  const c = node.config, t = ctx.touch;
  const result = h("div", { class: "joinresult", "data-role": "join-condition-result", hidden: true });
  const area = trackFocus(h("textarea", { rows: 4, class: "joincond", "data-role": "join-condition", placeholder: "for example: CUSTOMER_ID = ID AND (AMOUNT > 100 OR VIP = TRUE)", spellcheck: "false",
    value: c.condition ?? "", on: { input: (e) => { c.condition = e.target.value; result.hidden = true; t(); } } }));
  const use = checkInput(advanced(c), (v) => { c.condition_mode = v ? "advanced" : "simple"; t(); ctx.refreshPanel(); }, "Use this condition instead of the column pairs on the Join tab");
  const chips = h("div", { class: "joincols" });
  const fillChips = () => {
    const ty = types(), left = ctx.fields("left"), right = ctx.fields("right");
    const names = joinerRightNames(left, right, c.right_prefix ?? "right_");
    const chip = (name, type, title) => h("button", { class: "chip", type: "button", "data-insert": name, title, on: { click: () => insertText(name) } }, name, h("span", { class: "ctype" }, typeLabel(type)));
    chips.replaceChildren(
      h("h4", {}, "Left input columns"),
      h("div", { class: "chips" }, left.length ? left.map((n) => chip(n, ty.left[n], "Left column: click to insert")) : [h("small", { class: "help" }, "Connect the left input to see its columns.")]),
      h("h4", {}, "Right input columns"),
      h("div", { class: "chips" }, right.length ? names.map(([r, n]) => chip(n, ty.right[r], n === r ? "Right column: click to insert" : `Right column ${r}: its name is already used on the left, so use ${n}`)) : [h("small", { class: "help" }, "Connect the right input to see its columns.")]));
  };
  fillChips(); ctx.onFields(fillChips);
  const word = (text, label = text.trim()) => h("button", { class: "chip op", type: "button", "data-insert": text, on: { click: () => insertText(text) } }, label);
  const validate = h("button", { class: "btn small", type: "button", "data-action": "validate-join-condition", on: { click: async () => {
    result.hidden = false; result.className = "joinresult"; result.textContent = "Checking…";
    try {
      const r = await ctx.checkJoinCondition(node, c.condition ?? "");
      result.className = `joinresult ${r.ok ? "ok" : "bad"}`;
      result.replaceChildren(...(r.ok ? [h("p", {}, "The condition is valid: the syntax, the column names and the datatypes are fine.")] : [h("ul", { class: "errors" }, r.messages.map((m) => h("li", {}, m)))]));
    } catch (e) { result.className = "joinresult bad"; result.textContent = `Could not check the condition: ${e.message}`; }
  } } }, "Validate condition");
  return [
    use,
    h("div", { class: "field" }, h("span", { class: "flabel" }, "Advanced join condition"), area,
      h("small", { class: "help" }, "A formula that is true when a left row and a right row belong together. Use AND, OR, NOT and brackets, comparisons (= <> < <= > >=), calculations and functions, with columns of both inputs. A right column whose name is already used on the left is called right_ plus its name (the prefix on the Join tab). Columns not chosen as output can still be used here."),
      h("div", { class: "chips opbar" }, word(" AND "), word(" OR "), word("NOT "), word("("), word(")"), word(" = "), word(" <> "), word(" < "), word(" <= "), word(" > "), word(" >= "), word(" IS NULL ", "IS NULL")),
      h("div", { class: "joinactions" }, validate)),
    result, chips, ...functionPanel(ctx),
  ];
}
const advanced = (c) => c.condition_mode === "advanced";

function joinerOutputs(ctx, node, types) {
  const c = node.config, t = ctx.touch;
  const prefix = () => c.right_prefix ?? "right_";
  const box = h("div", { class: "outcols", "data-role": "output-columns" });
  const count = h("span", { class: "outcount", "data-role": "output-count" });
  // The rows shown: the saved list (in its order) plus every incoming column that is not in it yet. Not customised: every column, right-hand names as the default naming gives them.
  // The name a column has when nothing was typed: a right column whose name is already used on the left gets the prefix (right_CUSTOMER_ID).
  let defaultName = (side, n) => n;
  const build = () => {
    const left = ctx.fields("left"), right = ctx.fields("right"), ty = types();
    const dnames = new Map(joinerRightNames(left, right, prefix()));
    defaultName = (side, n) => (side === "right" && dnames.has(n) ? dnames.get(n) : n);
    const have = (side, n) => (side === "left" ? left : right).includes(n);
    const type = (side, n) => (side === "left" ? ty.left : ty.right)[n];
    if (!Array.isArray(c.output_columns)) {
      const names = new Map(joinerRightNames(left, right, prefix()));
      return [...left.map((n) => ({ side: "left", name: n, output: n, include: true })), ...right.map((n) => ({ side: "right", name: n, output: names.get(n), include: true }))]
        .map((r) => ({ ...r, type: type(r.side, r.name), missing: false }));
    }
    const saved = c.output_columns.filter((o) => o && o.name && (o.side === "left" || o.side === "right"));
    const rows = saved.map((o) => ({ side: o.side, name: o.name, output: o.output || defaultName(o.side, o.name), include: o.include !== false, type: type(o.side, o.name), missing: !have(o.side, o.name) }));
    for (const side of ["left", "right"]) for (const n of side === "left" ? left : right) if (!saved.some((o) => o.side === side && o.name === n)) rows.push({ side, name: n, output: defaultName(side, n), include: false, type: type(side, n), missing: false, fresh: true });
    return rows;
  };
  let rows = build();
  const commit = () => { c.output_columns = rows.filter((r) => !r.missing || r.include).map((r) => ({ side: r.side, name: r.name, output: r.output, include: r.include })); t(); };
  const els = [];
  // Duplicate output names (ignoring upper/lower case) are marked on the rows involved; nothing is saved differently, the engine refuses them too.
  const refresh = () => {
    const seen = new Map();
    for (const r of rows) if (r.include && r.output) { const k = r.output.toLowerCase(); seen.set(k, [...(seen.get(k) || []), r]); }
    els.forEach((e, i) => {
      const r = rows[i], twins = r.include && r.output ? seen.get(r.output.toLowerCase()) : null, dupe = twins && twins.length > 1;
      const mark = (cls, on) => e.row.classList[on ? "add" : "remove"](cls);
      mark("dupe", !!dupe); mark("off", !r.include);
      e.note.textContent = r.missing ? "no longer in the input" : dupe ? `Duplicate name: also used by ${twins.filter((x) => x !== r).map((x) => `${x.output} (${x.side})`).join(", ")}` : r.fresh && !r.include ? "new column" : "";
      e.note.className = `onote${dupe || r.missing ? " bad" : ""}`;
      if (dupe) e.note.setAttribute("data-role", "out-dup"); else e.note.removeAttribute("data-role");
    });
    const on = rows.filter((r) => r.include).length;
    count.textContent = `${on} of ${rows.length} columns selected`;
  };
  const draw = () => {
    els.length = 0;
    if (!rows.length) { box.replaceChildren(h("p", { class: "help" }, "Connect the left and the right input to choose output columns.")); count.textContent = ""; return; }
    const line = (r, i) => {
      const note = h("small", { class: "onote" });
      const name = h("input", { type: "text", value: r.output ?? "", "data-role": "out-name", "aria-label": `Output name for ${r.side} ${r.name}`, disabled: !r.include ? true : null, on: { input: (e) => { r.output = e.target.value.trim(); commit(); refresh(); } } });
      const tick = h("input", { type: "checkbox", checked: r.include, "data-role": "out-include", "aria-label": `Include ${r.side} ${r.name}`, on: { change: (e) => { r.include = e.target.checked; if (r.include && !r.output) { r.output = defaultName(r.side, r.name); name.value = r.output; } commit(); if (r.include) name.removeAttribute("disabled"); else name.setAttribute("disabled", ""); refresh(); } } });
      const row = h("div", { class: "outrow", "data-side": r.side, "data-col": r.name }, tick, h("span", { class: `sidebadge sb-${r.side}`, title: r.side === "left" ? "Left input" : "Right input" }, r.side === "left" ? "L" : "R"),
        h("span", { class: "oname", title: r.name }, r.name), h("span", { class: "ctype" }, typeLabel(r.type)), name, note,
        r.missing ? h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { rows.splice(i, 1); commit(); draw(); } } }, "×") : h("span", {}));
      els.push({ row, note });
      return row;
    };
    box.replaceChildren(h("div", { class: "outhead" }, h("span", {}, ""), h("span", {}, "Side"), h("span", {}, "Column"), h("span", {}, "Type"), h("span", {}, "Output name"), h("span", {}, ""), h("span", {}, "")), ...rows.map(line));
    refresh();
  };
  const setAll = (v) => { rows.forEach((r) => { r.include = v; if (v && !r.output) r.output = defaultName(r.side, r.name); }); commit(); draw(); };
  const tools = h("div", { class: "outtools" },
    h("button", { class: "btn small", type: "button", "data-action": "select-all", on: { click: () => setAll(true) } }, "Select all"),
    h("button", { class: "btn small", type: "button", "data-action": "clear-all", on: { click: () => setAll(false) } }, "Clear all"),
    h("button", { class: "btn small", type: "button", "data-action": "reset-output", title: "Every column, named as before", on: { click: () => { delete c.output_columns; t(); rows = build(); draw(); } } }, "Reset to default"),
    count);
  draw();
  let seen = JSON.stringify([ctx.fields("left"), ctx.fields("right"), types()]);
  ctx.onFields(() => { const now = JSON.stringify([ctx.fields("left"), ctx.fields("right"), types()]); if (now !== seen) { seen = now; rows = build(); draw(); } });
  return [
    h("p", { class: "help" }, "Tick the columns that should leave this node and rename them if you like. Only the ticked columns reach the next transformations. Names that are the same except for upper/lower case count as duplicates and must be changed."),
    tools, box,
  ];
}

const numberText = (value, onValue, attrs = {}) => textInput(value ?? "", (v) => onValue(v.trim() === "" ? undefined : Number(v)), { inputmode: "numeric", ...attrs });

/** What the last run reported for this node (rows checked, removed, per column NULL counts ...). */
export function lastRunStats(ctx, node) {
  const st = ctx.lastStats ? ctx.lastStats(node) : null;
  if (!st) return null;
  const rows = [["Rows in", st.rows_in], ["Rows out", st.rows_out], ["Filtered (discarded)", st.filtered], ["Rejected (counted as errors)", st.rejected],
    ...Object.entries(st.details || {}).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => [statLabel(k, node.type), v])];
  return h("div", { class: "statsbox", "data-role": "node-stats" }, h("h4", {}, "Last run"),
    h("table", { class: "grid" }, h("tbody", {}, rows.map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", {}, String(v)))))));
}


const FLATTEN_COLUMN_TYPES = [["auto", "auto (JSON's own type)"], ...COLUMN_TYPES.map((t) => [t, t])];
const FLATTEN_DELIMITERS = [["_", "_  (customer_address_city)"], [".", ".  (customer.address.city)"], ["__", "__"], ["-", "-"]];

/** Flatten / Explode: the JSON field, the structure (detected from a sample document), the columns, the arrays that become rows, and what to do with problems. */
function flattenForm(node, ctx) {
  const c = node.config, t = ctx.touch;
  if (!Array.isArray(c.columns)) c.columns = [];
  if (!Array.isArray(c.explode)) c.explode = [];
  const found = { result: null, error: "", busy: false };
  const holder = h("div", { class: "flatten-structure", "data-role": "flatten-structure" });
  const columnsBox = h("div", { "data-role": "flatten-columns" }), explodeBox = h("div", { "data-role": "flatten-explode" }), checks = h("div", { "data-role": "flatten-checks" });
  const arrayPaths = () => (found.result ? found.result.arrays.map((a) => a.path) : []);

  const columnsOf = (explode) => {
    const wanted = explode.map((x) => x.path);
    return ctx.inferFlatten({ samples: [sampleBox.value], root: c.root || "", delimiter: c.delimiter || "_", prefix: c.prefix || "", explode: wanted });
  };
  const detect = async (explodePaths) => {
    found.busy = true; found.error = ""; renderStructure();
    try {
      found.result = await ctx.inferFlatten({ samples: [sampleBox.value], root: c.root || "", delimiter: c.delimiter || "_", prefix: c.prefix || "", explode: explodePaths ?? c.explode.map((x) => x.path) });
      if (found.result.errors && found.result.errors.length) found.error = found.result.errors.join("; ");
    } catch (e) { found.error = e.message || String(e); }
    found.busy = false; renderStructure();
  };
  const sampleBox = textArea("", () => {}, 6, { placeholder: '{"customer": {"id": 1, "name": "Ann"}, "items": [{"product": "Pen", "quantity": 2}]}', "data-role": "flatten-sample" });

  const useSuggested = () => {
    const keepEdits = new Map(c.columns.map((x) => [x.path, x]));
    c.columns = found.result.columns.map((x) => ({ path: x.path, name: x.name, type: x.type, ...(keepEdits.get(x.path) && keepEdits.get(x.path).include === false ? { include: false } : {}) }));
    t(); renderColumns(); renderChecks(); renderStructure();
  };
  const toggleArray = (path, on) => {
    c.explode = on ? [...c.explode, { path, on_empty: "drop", on_null: "drop" }] : c.explode.filter((x) => x.path !== path);
    t(); renderExplode(); detect(c.explode.map((x) => x.path)).then(() => { if (found.result && !found.error) useSuggested(); });
  };

  const treeRows = (nodeInfo, depth) => {
    const pad = { style: `margin-left:${depth * 14}px` };
    if (nodeInfo.kind === "object") return (nodeInfo.children || []).flatMap((ch) => [h("div", { class: "treerow", ...pad }, `${ch.name} `, h("small", { class: "help" }, ch.kind === "object" ? "object" : ch.kind === "array" ? "array" : ch.type || ch.kind)), ...(ch.kind === "object" ? treeRows(ch, depth + 1) : [])]);
    return [];
  };
  const renderStructure = () => {
    const r = found.result;
    holder.replaceChildren(...[
      found.error ? h("p", { class: "warn", "data-role": "flatten-detect-error" }, found.error) : null,
      found.busy ? h("small", { class: "help" }, "Reading the sample…") : null,
      r && r.arrays.length ? h("div", { "data-role": "flatten-arrays" }, h("h4", {}, "Arrays found (tick one to turn its elements into rows)"),
        ...r.arrays.map((a) => h("div", { class: "row" },
          checkInput(c.explode.some((x) => x.path === a.path), (on) => toggleArray(a.path, on), `${a.path}  (${a.element === "object" ? `objects: ${a.fields.join(", ") || "no fields"}` : a.element === "primitive" ? "values" : a.element})`)))) : null,
      r && r.tree && r.tree.children && r.tree.kind === "object" ? h("details", { class: "advanced" }, h("summary", {}, "Structure"), h("div", { class: "tree", "data-role": "flatten-tree" }, ...treeRows(r.tree, 0))) : null,
      r && r.columns.length ? h("button", { class: "btn small", type: "button", "data-action": "flatten-use-columns", on: { click: useSuggested } }, `Use the ${r.columns.length} suggested columns`) : null,
    ].filter(Boolean));
  };

  const renderColumns = () => columnsBox.replaceChildren(rowsEditor({
    rows: c.columns,
    columns: [
      { key: "path", placeholder: "customer.address.city", list: "dl-flatten-paths" },
      { key: "name", placeholder: "name (from the path)" },
      { key: "type", options: FLATTEN_COLUMN_TYPES },
      { key: "include", pick: (value, set) => checkInput(value !== false, (on) => { set(on); renderChecks(); }, "include") },
    ],
    onChange: () => { t(); renderChecks(); }, addLabel: "+ add column", blank: () => ({ path: "", name: "", type: "auto", include: true }),
  }));
  const renderExplode = () => explodeBox.replaceChildren(rowsEditor({
    rows: c.explode,
    columns: [
      { key: "path", placeholder: "items", list: "dl-flatten-arrays" },
      { key: "on_empty", options: [["drop", "empty array: no row"], ["keep", "empty array: keep parent"]] },
      { key: "on_null", options: [["drop", "null array: no row"], ["keep", "null array: keep parent"]] },
      { key: "index_field", placeholder: "position field (optional)" },
    ],
    onChange: () => { t(); renderChecks(); renderCombine(); }, addLabel: "+ add array to explode", blank: () => ({ path: "", on_empty: "drop", on_null: "drop", index_field: "" }),
  }));
  const combineBox = h("div", { "data-role": "flatten-combine" });
  const renderCombine = () => {
    const n = c.explode.filter((x) => x.path).length;
    combineBox.replaceChildren(...(n > 1 ? [field("How the arrays combine", selectInput(c.combine || "", [["", "(choose)"], ["hierarchical", "Hierarchical: each array inside the previous one"], ["cartesian", "Cartesian: every combination (rows multiply)"], ["zip", "Zip: matched by position, shorter ones padded with NULL"]], (v) => { if (v) c.combine = v; else delete c.combine; t(); renderChecks(); }),
      c.combine === "cartesian" ? "Rows = the product of the array lengths for each record. Raise or lower the cap under More options." : "Several arrays at once need an explicit choice, so rows are never multiplied by accident. Or chain several Flatten nodes.")] : []));
  };
  // what the engine last said about this node, plus the names the columns will get
  const renderChecks = () => {
    const names = c.columns.filter((x) => x.path && x.include !== false).map((x) => flattenColumnName(c, x));
    const dup = names.filter((n, i) => names.indexOf(n) !== i);
    const messages = [...(ctx.engineMessages ? ctx.engineMessages(node) : []), ...(dup.length ? [`Duplicate output names in this list: ${[...new Set(dup)].join(", ")}`] : [])];
    const unique = [...new Set(messages)];
    checks.replaceChildren(...(unique.length ? unique.map((m) => h("p", { class: "warn", "data-role": "flatten-problem" }, m)) : []),
      ...(names.length ? [h("small", { class: "help", "data-role": "flatten-output-names" }, `Output columns: ${names.join(", ")}`)] : []));
  };

  const keepBox = h("div", { "data-role": "flatten-keep" });
  const renderKeep = () => keepBox.replaceChildren(...[
    checkInput(!Array.isArray(c.keep_fields), (all) => { if (all) delete c.keep_fields; else c.keep_fields = ctx.fields("in").slice(); t(); renderKeep(); renderChecks(); }, "Keep every incoming field on each output row (including the JSON field)"),
    Array.isArray(c.keep_fields) ? columnPicker(ctx, c.keep_fields, () => { t(); renderChecks(); }) : null].filter(Boolean));

  renderColumns(); renderExplode(); renderCombine(); renderChecks(); renderKeep(); renderStructure();
  ctx.onFields(() => renderChecks());
  return [
    h("datalist", { id: "dl-flatten-arrays" }), h("datalist", { id: "dl-flatten-paths" }),
    field("JSON field", fieldPicker(ctx, "in", c.source || "", (v) => { c.source = v; t(); }, "field with the JSON"), "A text field (for example a CSV column or a PostgreSQL json column) holding a JSON document. An object that is already parsed also works."),
    h("div", { class: "optgrid" },
      field("Start at (optional)", textInput(c.root ?? "", (v) => { c.root = v; t(); }, { placeholder: "whole document", "data-role": "flatten-root" }), "A path to the object to read from, such as data.order. Column and array paths are relative to it. A document that is itself an array: leave empty and explode $."),
      field("Name delimiter", selectInput(c.delimiter || "_", FLATTEN_DELIMITERS, (v) => { c.delimiter = v; t(); renderChecks(); }), "Joins the parts of a derived column name. Names with a dot cannot be used in expressions."),
      field("Name prefix (optional)", textInput(c.prefix ?? "", (v) => { c.prefix = v; t(); renderChecks(); }, { placeholder: "none", "data-role": "flatten-prefix" }))),
    h("details", { class: "advanced", open: c.columns.length ? null : "", "data-role": "flatten-detect" }, h("summary", {}, "Detect the structure from a sample document"),
      field("Sample JSON", sampleBox, "Paste one or more representative documents. Nothing is stored."),
      h("button", { class: "btn small", type: "button", "data-action": "flatten-detect", on: { click: () => detect() } }, "Detect structure"), holder),
    field("Output columns", columnsBox, "Path (relative to the start), name, datatype and whether it is included. Under an exploded array, start the path with the array's path: items.product."),
    field("Arrays that become rows", explodeBox, "One output row per element; every other column is repeated. Each array says what happens when it is empty or null."),
    combineBox, checks,
    h("div", { class: "optgrid" },
      field("Null elements in an array", selectInput(c.null_elements || "keep", [["keep", "Keep (row with NULL values)"], ["skip", "Skip"]], (v) => { c.null_elements = v; t(); })),
      field("Malformed or unexpected JSON", selectInput(c.on_error || "reject", [["reject", "Reject the record"], ["skip", "Skip it (counted as filtered)"], ["null", "Keep one row with NULL columns"]], (v) => { c.on_error = v; t(); }),
        "Also covers a value that cannot be converted to the chosen datatype (with the last option only that value becomes NULL).")),
    field("Incoming fields", keepBox, "Fields that are not kept leave the node."),
    h("details", { class: "advanced" }, h("summary", {}, "More options"),
      field("Largest number of rows from one record", numberText(c.max_rows_per_record, (v) => { c.max_rows_per_record = v; t(); }, { placeholder: "1000000" }), "A record that would produce more is rejected (code FLATTEN_LIMIT). One record's rows are held in memory at once.")),
    lastRunStats(ctx, node),
  ];
}

/**
 * The two settings of a CSV source that are not the connection or the file: the delimiter drop-down and the optional column types.
 * Built once here and used by the CSV source form below and by the standard Source's layout (source_ui.js), so there is one implementation.
 */
export function csvSourceParts(node, ctx) {
  const c = node.config, t = ctx.touch;
  if (!c.schema) c.schema = {};
  return {
    delimiter: delimiterInput(c.delimiter ?? ",", (v) => { c.delimiter = v; t(); }, { "data-role": "node-delimiter" }),
    columnTypes: rowsEditor({
      rows: Object.entries(c.schema).map(([column, type]) => ({ column, type })),
      columns: [{ key: "column", placeholder: "column" }, { key: "type", options: typeOptions(false) }],
      onChange: (rows) => { c.schema = Object.fromEntries(rows.filter((r) => r.column).map((r) => [r.column, r.type || "string"])); t(); },
      addLabel: "+ add column type", blank: () => ({ column: "", type: "string" }),
    }),
  };
}

/**
 * The standard Source / Target: the connection and the selected file / table / query come from the shared endpoint section; the settings that
 * belong to the connection's type (CSV delimiter and column types, load strategy, key columns, target operations, field mapping) are the existing
 * forms of the operator that will run it, shown without their own connection / path / table fields.
 */
function endpointForm(node, ctx) {
  if (node.type === "source") {            // M27: the Source has its own compact layout (source_ui.js); Target keeps the standard block below
    const eff = effectiveNode(ctx.model, node);
    return sourceProperties(node, ctx, eff.type === "csv_source" ? csvSourceParts(eff, ctx) : null);
  }
  const section = endpointSection(node, ctx);
  const eff = effectiveNode(ctx.model, node);
  const rest = eff !== node ? nodeForm(eff, ctx, { generic: true }).childNodes : [];
  return h("div", { class: "form" }, ...section, ...rest);
}

/** Legacy Source / Target nodes keep working; this offers to turn one into the standard node. */
function legacyNotice(node, ctx) {
  const isCsv = node.type === "csv_source" || node.type === "csv_target";
  const files = (ctx.connectionList ? ctx.connectionList() : []).filter((x) => x.type === "file");
  let chosen = files.length ? files[0].name : "";
  return h("div", { class: "notice", "data-role": "legacy-endpoint" },
    h("p", {}, `This is a legacy ${node.type.endsWith("_source") ? "source" : "target"} node. It still runs, but new mappings use the standard ${node.type.endsWith("_source") ? "Source" : "Target"}, which works through a connection.`),
    isCsv ? (files.length ? selectInput(chosen, files.map((x) => [x.name, x.name]), (v) => { chosen = v; }) : h("small", { class: "help" }, "Create a file connection (ff_…) on the Connections page to convert this node.")) : null,
    !isCsv || files.length ? h("button", { class: "btn small", type: "button", "data-action": "convert-endpoint", on: { click: () => {
      const r = convertLegacy(node, ctx.connectionList ? ctx.connectionList() : [], chosen);
      if (!r.ok) { toast(r.reason, "error"); return; }
      node.type = r.type; node.config = r.config; ctx.touch(); ctx.refreshPanel();
    } } }, "Convert to standard " + (node.type.endsWith("_source") ? "Source" : "Target")) : null);
}

export function nodeForm(node, ctx, opts = {}) {
  if (isGenericEndpoint(node.type)) return endpointForm(node, ctx);
  const generic = !!opts.generic;                  // true: shown inside a standard Source / Target, whose connection and object are chosen above
  const c = node.config;
  const t = ctx.touch;
  // Only connections of the right kind are offered: a MySQL node lists MySQL connections, a PostgreSQL node PostgreSQL ones.
  const connKind = connectionTypeOf(node.type);
  const connNames = ctx.connectionsByType && connKind ? ctx.connectionsByType(connKind) : (ctx.connections || []);
  const lists = [h("datalist", { id: "dl-conns" }, connNames.map((n) => h("option", { value: n })))];
  const connection = () => field("Connection", textInput(c.connection, (v) => { c.connection = v; t(); }, { list: "dl-conns", placeholder: "connection name" }),
    "Created on the Connections page.");
  const strategy = (options) => selectInput(c.strategy || options[0], options, (v) => { c.strategy = v; if (v === "truncate_load" && c.confirm_truncate === undefined) c.confirm_truncate = false; t(); ctx.refreshPanel(); });
  const confirm = () => (c.strategy === "truncate_load"
    ? checkInput(c.confirm_truncate === true, (v) => { c.confirm_truncate = v; t(); }, "I confirm: existing data in the target is replaced")
    : null);
  const pick = (port, placeholder) => (value, set) => fieldPicker(ctx, port, value, set, placeholder);
  let body;
  switch (node.type) {
    case "csv_source": {
      const parts = csvSourceParts(node, ctx);
      body = [
        generic ? null : field("File path", textInput(c.path, (v) => { c.path = v; t(); }, { placeholder: "customers.csv" }), "Relative to the server's data folder."),
        field("Delimiter", parts.delimiter, "How the columns of the file are separated. Choose Custom for any other single character."),
        field("Column types (optional)", parts.columnTypes, "Unlisted columns are read as text."),
      ].filter(Boolean);
      break;
    }
    case "pg_source": case "mysql_source": {
      if (generic) { body = []; break; }                // the standard Source chose connection, table or query in its selection window
      const ns = node.type === "mysql_source" ? "database" : "schema";   // in MySQL a schema is a database
      const mode = c.query !== undefined && !c.object ? "query" : "table";
      body = [
        connection(),
        field("Read from", selectInput(mode, [["table", "Table or view"], ["query", "SQL override (your own SELECT)"]], (v) => {
          if (v === "table") { delete c.query; c.object = c.object || ""; } else { c.query = c.query || (c.object ? `SELECT * FROM ${c.object}` : ""); delete c.object; }
          t(); ctx.refreshPanel();
        })),
        mode === "table"
          ? field("Table", textInput(c.object, (v) => { c.object = v; t(); }, { placeholder: `${ns}.table` }), c.object ? `SQL that will run: SELECT * FROM ${c.object}` : "Reads every column. Choose “SQL override” to write your own SELECT.")
          : field("SQL (SELECT only)", textArea(c.query, (v) => { c.query = v; t(); }, 6), "Runs read-only, as a sub-select. The columns it returns become this node's fields."),
      ];
      break;
    }
    case "filter":
      body = [
        field("Keep rows where", trackFocus(textArea(c.condition, (v) => { c.condition = v; t(); }, 3)), "Example: STATUS = $p_status AND BALANCE > 1000. Rows where the result is unknown (NULL) are removed."),
        expressionHelper(ctx, (incoming) => incoming),
      ];
      break;
    case "expression": {
      if (Array.isArray(c.ports)) {
        const ed = (ctx.editorState && ctx.editorState(node)) || newEditorState();
        const helper = portsHelper(ctx, node);
        const edited = c.ports.some((p) => hasDraft(ed, p));
        const NEEDS_PORT = "Needs an Output or Variable port: input and pass-through ports have no expression.";
        let hasCalculated = c.ports.some(isCalculated);
        if (!hasCalculated && ed.view === "expression") ed.view = "ports";       // nothing left that takes an expression
        const tabButtons = {};
        // The Expression tab follows the ports as they change (a port gets or loses its expression without redrawing the panel).
        const syncTabs = () => {
          hasCalculated = c.ports.some(isCalculated);
          const b = tabButtons.expression;
          if (hasCalculated) { b.removeAttribute("disabled"); b.removeAttribute("title"); } else { b.setAttribute("disabled", ""); b.setAttribute("title", NEEDS_PORT); }
        };
        const tab = (k, label) => (tabButtons[k] = h("button", { class: `subtab${ed.view === k ? " active" : ""}`, type: "button", role: "tab", "data-subtab": k, "aria-selected": ed.view === k ? "true" : "false",
          disabled: k === "expression" && !hasCalculated, title: k === "expression" && !hasCalculated ? NEEDS_PORT : null,
          on: { click: () => { if (k === "expression" && !hasCalculated) return; if (ed.view !== k) { ed.view = k; if (k === "expression" && ctx.ensurePanelShare) ctx.ensurePanelShare(0.5); ctx.refreshPanel(); } } } }, label, k === "expression" && edited ? " ✎" : ""));
        body = [h("div", { class: "exprwork" },
          h("div", { class: "subtabs", role: "tablist" }, tab("ports", "Ports"), tab("expression", "Expression")),
          ...(ed.view === "expression" ? [expressionEditor({ ctx, node, ed })] : [
            h("p", { class: "help porthelp" }, "Each port is Input, Output and/or Variable. Ports are worked out from top to bottom: an expression can use any input port and any port above it. Variables are internal; only Output ports leave this node. Open a port's Expression tab to write its expression."),
            portTable(ctx, node, ed, () => { t(); helper.refresh(); syncTabs(); }), helper]))];
      } else {
        if (!Array.isArray(c.outputs)) c.outputs = [];
        const helper = expressionHelper(ctx, (incoming) => [...new Set([...incoming, ...c.outputs.map((o) => o.name).filter(Boolean)])]);
        body = [
          h("div", { class: "notice" }, h("p", {}, "This node uses the older layout: every incoming field passes through and the fields below are added. Convert it to the port table to see and control which fields are inputs, outputs and variables."),
            h("button", { class: "btn small", type: "button", "data-action": "convert-ports", on: { click: () => {
              const r = legacyToPorts(c, ctx.fields("in"));
              if (!r.ok) { toast(r.reason, "error"); return; }
              c.ports = r.ports; delete c.outputs; t(); ctx.refreshPanel();
            } } }, "Convert to port table")),
          field("Output fields", rowsEditor({
            rows: c.outputs, columns: [{ key: "name", placeholder: "new field" }, { key: "type", options: typeOptions(true) }, { key: "expr", placeholder: "expression, e.g. UPPER(TRIM(NAME))", textarea: true }],
            onChange: () => { t(); helper.refresh(); }, addLabel: "+ add field", blank: () => ({ name: "", expr: "", type: "" }),
          }), "Later fields can use earlier ones. Click a field or function below to insert it where you were typing."),
          helper,
        ];
      }
      break;
    }
    case "joiner": {
      if (!Array.isArray(c.conditions)) c.conditions = [];
      body = joinerForm(ctx, node, pick);
      break;
    }
    case "aggregator": {
      if (!Array.isArray(c.group_by)) c.group_by = [];
      if (!Array.isArray(c.aggregates)) c.aggregates = [];
      body = [
        field("Group by", rowsEditor({
          rows: c.group_by.map((f) => ({ field: f })), columns: [{ key: "field", pick: pick("in", "field") }],
          onChange: (rows) => { c.group_by = rows.map((r) => r.field).filter(Boolean); t(); }, addLabel: "+ add field", blank: () => ({ field: "" }),
        }), "Leave empty for one total over all rows."),
        field("Calculate", rowsEditor({
          rows: c.aggregates, columns: [{ key: "name", placeholder: "result name" },
            { key: "function", options: [["sum", "sum"], ["count", "count (not empty)"], ["count_all", "count rows"], ["min", "smallest"], ["max", "largest"], ["avg", "average"]] },
            { key: "field", pick: pick("in", "of field") }],
          onChange: t, addLabel: "+ add calculation", blank: () => ({ name: "", function: "sum", field: "" }),
        }), "Empty values are ignored; counting rows needs no field."),
      ];
      break;
    }
    case "sorter": {
      if (!Array.isArray(c.keys)) c.keys = [];
      body = [field("Sort by", rowsEditor({
        rows: c.keys, columns: [{ key: "field", pick: pick("in", "field") }, { key: "order", options: [["asc", "ascending"], ["desc", "descending"]] }, { key: "nulls", options: [["last", "empty last"], ["first", "empty first"]] }],
        onChange: t, addLabel: "+ add sort field", blank: () => ({ field: "", order: "asc", nulls: "last" }),
      }), "Sorting holds every row in memory. Rows with equal keys keep their order.")];
      break;
    }
    case "hash_key": {
      if (!Array.isArray(c.columns)) c.columns = [];
      if (!Array.isArray(c.exclude)) c.exclude = [];
      const row = c.scope === "row";
      body = [
        h("div", { class: "optgrid" },
          field("Output field", textInput(c.output, (v) => { c.output = v; t(); }, { placeholder: "HASH_KEY", "data-role": "hash-output" }), "A new field; it must not already exist upstream."),
          field("Output datatype", selectInput(c.type || "string", [["string", "string (hash as hex text)"], ["integer", "integer (first 63 bits of the hash)"]], (v) => { c.type = v; if (v !== "string") delete c.length; t(); ctx.refreshPanel(); }),
            c.type === "integer" ? "A whole number is shorter but collisions become possible on very large data." : "64 hex characters with SHA-256."),
          field("Hash", selectInput(row ? "row" : "columns", [["columns", "Selected fields (deterministic key)"], ["row", "Entire row (row-level hash)"]], (v) => { c.scope = v; t(); ctx.refreshPanel(); }),
            row ? "Every incoming field, in name order, so the hash does not depend on the order of the fields. Use it to detect changed rows."
              : "Only the fields you choose, in the order you list them. Use it as a repeatable business key.")),
        row
          ? field("Leave out of the hash (optional)", columnPicker(ctx, c.exclude, t), "For example load dates or other audit fields that should not make two rows different.")
          : field("Fields to hash", columnPicker(ctx, c.columns, t, { ordered: true }), "The same values always give the same key. The order of this list is part of the key."),
        h("details", { class: "advanced" }, h("summary", {}, "More options"),
          h("div", { class: "optgrid" },
            field("Algorithm", selectInput(c.algorithm || "sha256", [["sha256", "SHA-256 (default)"], ["sha384", "SHA-384"], ["sha512", "SHA-512"]], (v) => { c.algorithm = v; t(); })),
            field("Empty (NULL) values", selectInput(c.null_handling || "marker", [["marker", "NULL is different from empty text"], ["empty", "NULL counts as empty text"]], (v) => { c.null_handling = v; t(); })),
            field("Salt (optional)", textInput(c.salt ?? "", (v) => { c.salt = v; t(); }, { placeholder: "none" }), "Text put in front of the values. The same salt must be used wherever the key is recomputed."),
            c.type === "integer" ? null : field("Keep the first … characters", numberText(c.length, (v) => { c.length = v; t(); }, { placeholder: "all" }), "From 8 to 128; shorter keys collide sooner."),
            h("div", { class: "field" },
              checkInput(c.trim === true, (v) => { c.trim = v; t(); }, "Ignore spaces at the start and end of text"),
              checkInput(c.case_sensitive === false, (v) => { c.case_sensitive = !v; t(); }, "Ignore upper / lower case"))),
          h("p", { class: "help" }, "Numbers are compared by value (1, 1.0 and 1.00 give the same key), dates as 2024-03-31, text exactly as written. The expression function HASH_KEY(a, b, ...) gives the same key with the default options.")),
      ];
      break;
    }
    case "surrogate_key": {
      const text = c.type === "string";
      body = [
        h("div", { class: "optgrid" },
          field("Output field", textInput(c.output, (v) => { c.output = v; t(); }, { placeholder: "SURROGATE_KEY", "data-role": "sk-output" }), "A new field; it must not already exist upstream."),
          field("Output datatype", selectInput(c.type || "integer", [["integer", "integer"], ["string", "string (prefix + number)"]], (v) => { c.type = v; if (v !== "string") { delete c.prefix; delete c.width; } t(); ctx.refreshPanel(); })),
          field("Start at", numberText(c.start ?? 1, (v) => { c.start = v; t(); }, { placeholder: "1" })),
          field("Increase by", numberText(c.step ?? 1, (v) => { c.step = v; t(); }, { placeholder: "1" }), "Cannot be 0; a negative number counts down."),
          text ? field("Prefix", textInput(c.prefix ?? "", (v) => { c.prefix = v; t(); }, { placeholder: "CUST-" })) : null,
          text ? field("Zero-pad to width", numberText(c.width, (v) => { c.width = v; t(); }, { placeholder: "none" }), "For example 5 gives 00042.") : null),
        h("p", { class: "help" }, "Every row that leaves this node gets the next number, in the order the rows arrive, so there are no gaps. The numbers start again at the start value in every run and are NOT the same for the same row in another run: for a repeatable key use the Hash Key transformation."),
      ];
      break;
    }
    case "remove_null_rows": {
      if (!Array.isArray(c.columns)) c.columns = [];
      const mode = c.rejected_rows || "discard", linked = ctx.outLinks ? ctx.outLinks("rejected") : 0;
      body = [
        field("Fields to check for NULL", columnPicker(ctx, c.columns, t), "Only these fields are looked at; every field still passes through."),
        h("div", { class: "optgrid" },
          field("Remove a row when", selectInput(c.remove_when || "any", [["any", "Any selected field is NULL"], ["all", "All selected fields are NULL"]], (v) => { c.remove_when = v; t(); }),
            (c.remove_when || "any") === "all" ? "A row with at least one value in the selected fields stays." : "A row stays only when every selected field has a value."),
          field("Removed rows", selectInput(mode, [["discard", "Discard (counted as filtered)"], ["route", "Send to the “rejected” output"], ["reject", "Count as rejected rows of the run"]], (v) => { c.rejected_rows = v; t(); ctx.refreshPanel(); }),
            mode === "route" ? "Drag from this node's lower “rejected” dot to another node, for example a target file."
              : mode === "reject" ? "They appear in the run's rejected rows and reject file (code NULL_ROW) and follow the mapping's error policy and error limit."
                : "They are dropped. Their number is shown in the run statistics."),
          h("div", { class: "field" }, checkInput(c.blank_as_null === true, (v) => { c.blank_as_null = v; t(); }, "Treat empty or blank text as NULL"))),
        mode === "route" && !linked ? h("p", { class: "warn", "data-role": "route-unlinked" }, "The “rejected” output is not linked yet: link it to a node, or choose another option for removed rows.") : null,
        mode !== "route" && linked ? h("p", { class: "warn", "data-role": "route-ignored" }, "The “rejected” output is linked but removed rows are not sent there. Choose “Send to the rejected output”.") : null,
        lastRunStats(ctx, node),
      ].filter(Boolean);
      break;
    }
    case "data_validation":
      body = validationBody(node, ctx, { field, textInput, textArea, selectInput, checkInput, fieldPicker, lastRunStats, trackFocus, insertText, functionPanel });
      break;
    case "pivot": {
      if (!Array.isArray(c.group_by)) c.group_by = [];
      if (!Array.isArray(c.pivot_values)) c.pivot_values = [];
      const fn = c.function || "sum", counting = fn === "count_all", other = c.unexpected === "other";
      const bulk = textArea("", () => {}, 3, { placeholder: "Q1, Q2, Q3, Q4   (comma or one per line)", "data-role": "pivot-bulk" });
      const valuesBox = h("div", { "data-role": "pivot-values" });
      const drawValues = () => valuesBox.replaceChildren(rowsEditor({
        rows: c.pivot_values,
        columns: [
          { key: "value", pick: (v, set) => v === null ? h("span", { class: "eq" }, "(NULL key)") : textInput(v ?? "", set, { placeholder: "pivot value, e.g. Q1" }) },
          { key: "column", placeholder: "column name (optional)" }],
        onChange: t, addLabel: "+ add pivot value", blank: () => ({ value: "", column: "" }),
      }));
      drawValues();
      const addBulk = () => {
        const parts = bulk.value.split(/[\n,]+/).map((x) => x.trim()).filter(Boolean);
        const have = new Set(c.pivot_values.map((r) => String(r.value)));
        for (const p of parts) if (!have.has(p)) { have.add(p); c.pivot_values.push({ value: p }); }
        bulk.value = ""; t(); drawValues();
      };
      body = [
        field("Group by (rows of the result)", columnPicker(ctx, c.group_by, t), "One output row per distinct combination of these fields. Leave empty for a single total row."),
        h("div", { class: "optgrid" },
          field("Pivot key (its values become columns)", fieldPicker(ctx, "in", c.pivot_key || "", (v) => { c.pivot_key = v; t(); }, "pivot key")),
          field("Calculate", selectInput(fn, [["sum", "sum"], ["count", "count (not empty)"], ["count_all", "count rows"], ["min", "smallest"], ["max", "largest"], ["avg", "average"], ["first", "first value"], ["last", "last value"], ["single", "single value (duplicates are errors)"]], (v) => { c.function = v; if (v !== "sum" && v !== "count" && v !== "count_all" && c.missing === "zero") c.missing = "null"; t(); ctx.refreshPanel(); })),
          counting ? null : field("Value field", fieldPicker(ctx, "in", c.value || "", (v) => { c.value = v; t(); }, "value field"))),
        field("Pivot values (become the new columns)", h("div", {}, valuesBox,
          h("div", { class: "mapbar" }, bulk,
            h("button", { class: "btn small", type: "button", "data-action": "pivot-add-bulk", on: { click: addBulk } }, "Add these values"),
            h("button", { class: "btn small", type: "button", "data-action": "pivot-add-null", on: { click: () => { if (!c.pivot_values.some((r) => r.value === null)) { c.pivot_values.push({ value: null, column: "NULL_KEY" }); t(); drawValues(); } } } }, "+ column for empty keys"))),
          "The columns are fixed by this list, so the output layout never changes with the data. Leave the column name empty to use the value (Q1 → Q1, 2024 → V_2024)."),
        h("div", { class: "optgrid" },
          field("A pivot value that is not listed", selectInput(c.unexpected || "reject", [["reject", "Reject the row (code PIVOT_VALUE_UNEXPECTED)"], ["ignore", "Ignore it (counted as filtered)"], ["other", "Collect in an extra column"]], (v) => { c.unexpected = v; t(); ctx.refreshPanel(); })),
          other ? field("Extra column name", textInput(c.other_column ?? "", (v) => { c.other_column = v; t(); }, { placeholder: "OTHER" })) : null,
          field("Group without a row for a pivot value", selectInput(c.missing || "null", [["null", "Leave empty (NULL)"], ["zero", "Zero (sum and count only)"]], (v) => { c.missing = v; t(); }))),
        h("div", { class: "field" },
          checkInput(c.case_sensitive === false, (v) => { c.case_sensitive = !v; t(); }, "Ignore upper / lower case when matching pivot values"),
          checkInput(c.trim === true, (v) => { c.trim = v; t(); }, "Ignore spaces at the start and end of the pivot key")),
        h("p", { class: "help" }, "Empty values in the value field are ignored by sum, average, smallest, largest and count. Pivot keys match by value, so 2024 and \"2024\" are the same."),
        lastRunStats(ctx, node),
      ].filter(Boolean);
      break;
    }
    case "unpivot": {
      if (!Array.isArray(c.columns)) c.columns = [];
      if (!c.labels || typeof c.labels !== "object") c.labels = {};
      const types = ctx.incomingTypes ? ctx.incomingTypes(node) || {} : {};
      const kinds = [...new Set(c.columns.map((n) => types[n]).filter(Boolean))];
      const mixed = (c.value_type || "auto") === "auto" && kinds.length > 1;
      const labelBox = h("div", { "data-role": "unpivot-labels" });
      const drawLabels = () => labelBox.replaceChildren(...c.columns.map((n) => h("div", { class: "row" }, h("span", { class: "chip static" }, n),
        textInput(c.labels[n] ?? "", (v) => { if (v === "") delete c.labels[n]; else c.labels[n] = v; t(); }, { placeholder: `label (default ${n})`, "data-label-for": n }))));
      drawLabels();
      body = [
        field("Columns to turn into rows", columnPicker(ctx, c.columns, () => { t(); drawLabels(); ctx.refreshPanel(); }), "Each selected column becomes one output row per input row."),
        h("div", { class: "optgrid" },
          field("Name column (holds the old column name)", textInput(c.name_column ?? "", (v) => { c.name_column = v; t(); }, { placeholder: "ATTRIBUTE", "data-role": "unpivot-name" })),
          field("Value column (holds the value)", textInput(c.value_column ?? "", (v) => { c.value_column = v; t(); }, { placeholder: "VALUE", "data-role": "unpivot-value" })),
          field("Value datatype", selectInput(c.value_type || "auto", [["auto", "Keep as is (all columns must be alike)"], ...COLUMN_TYPES.map((x) => [x, `Convert to ${x}`])], (v) => { c.value_type = v; t(); ctx.refreshPanel(); })),
          (c.value_type || "auto") === "auto" ? null : field("A value that cannot be converted", selectInput(c.convert_errors || "reject", [["reject", "Reject the row"], ["null", "Set the value to NULL"]], (v) => { c.convert_errors = v; t(); }))),
        mixed ? h("p", { class: "warn", "data-role": "unpivot-mixed" }, `The selected columns have different datatypes (${kinds.join(", ")}). Choose a datatype to convert them to, otherwise rows are rejected.`) : null,
        h("div", { class: "field" }, checkInput(c.include_nulls === true, (v) => { c.include_nulls = v; t(); }, "Keep rows for empty (NULL) values")),
        c.columns.length ? h("details", { class: "advanced" }, h("summary", {}, "Names for the old columns (optional)"), labelBox,
          h("p", { class: "help" }, "By default the name column holds the column's own name.")) : null,
        h("p", { class: "help" }, "Every other incoming field is kept on each new row as an identifier."),
        lastRunStats(ctx, node),
      ].filter(Boolean);
      break;
    }
    case "deduplicate": {
      if (!Array.isArray(c.columns)) c.columns = [];
      if (!Array.isArray(c.exclude)) c.exclude = [];
      if (!Array.isArray(c.output_columns)) c.output_columns = [];
      const all = c.scope === "all", keep = c.keep || "first", mode = c.duplicate_rows || "discard", linked = ctx.outLinks ? ctx.outLinks("duplicates") : 0;
      if ((keep === "sorted_first" || keep === "sorted_last") && !Array.isArray(c.sort)) c.sort = [{ field: "", order: "asc", nulls: "last" }];
      const KEEP_HELP = { first: "The first row that arrives for each key. Rows are passed on as they arrive.", last: "The last row that arrives for each key. Rows are held until the end of the input.",
        min: "The row with the smallest value of the field below. A NULL is never the smallest; if equal, the earliest row is kept.", max: "The row with the largest value of the field below. A NULL is never the largest; if equal, the earliest row is kept.",
        sorted_first: "Sort the rows of each key as below and keep the first one. If the sort fields are equal, the earliest row is kept.", sorted_last: "Sort the rows of each key as below and keep the last one. If the sort fields are equal, the latest row is kept." };
      body = [
        h("div", { class: "optgrid" },
          field("Duplicates are rows with the same", selectInput(all ? "all" : "columns", [["columns", "Selected fields (a composite key when several)"], ["all", "Values in every field"]], (v) => { c.scope = v; t(); ctx.refreshPanel(); }),
            all ? "Every incoming field is compared, except the ones you leave out below." : "Rows are the same when all the selected fields are the same.")),
        all ? field("Leave out of the comparison (optional)", columnPicker(ctx, c.exclude, t), "For example load dates or other audit fields that should not make two rows different.")
          : field("Key fields", columnPicker(ctx, c.columns, t), "The fields that identify a duplicate, for example CUSTOMER_ID."),
        h("div", { class: "optgrid" },
          field("Row to keep", selectInput(keep, [["first", "First row"], ["last", "Last row"], ["min", "Smallest value of a field"], ["max", "Largest value of a field"], ["sorted_first", "First row of a sort order"], ["sorted_last", "Last row of a sort order"]],
            (v) => { c.keep = v; if (v === "min" || v === "max") c.value_column = c.value_column || ""; t(); ctx.refreshPanel(); }), KEEP_HELP[keep]),
          keep === "min" || keep === "max" ? field(keep === "min" ? "Smallest value of" : "Largest value of", fieldPicker(ctx, "in", c.value_column || "", (v) => { c.value_column = v; t(); }, "choose a field")) : null),
        keep === "sorted_first" || keep === "sorted_last" ? field("Sort order", rowsEditor({
          rows: c.sort, columns: [{ key: "field", pick: pick("in", "field") }, { key: "order", options: [["asc", "ascending"], ["desc", "descending"]] }, { key: "nulls", options: [["last", "empty last"], ["first", "empty first"]] }],
          onChange: t, addLabel: "+ add sort field", blank: () => ({ field: "", order: "asc", nulls: "last" }),
        }), "Several fields can be used: the next one decides when the previous ones are equal.") : null,
        h("div", { class: "optgrid" },
          field("Rows with an empty (NULL) key field", selectInput(c.null_handling || "equal", [["equal", "Are duplicates of each other"], ["distinct", "Are never duplicates (all kept)"]], (v) => { c.null_handling = v; t(); })),
          field("Duplicate rows", selectInput(mode, [["discard", "Discard (counted as filtered)"], ["route", "Send to the “duplicates” output"]], (v) => { c.duplicate_rows = v; t(); ctx.refreshPanel(); }),
            mode === "route" ? "Drag from this node's lower “duplicates” dot to another node, for example a target file." : "They are dropped. Their number is shown in the run statistics."),
          h("div", { class: "field" },
            checkInput(c.trim === true, (v) => { c.trim = v; t(); }, "Ignore spaces at the start and end of text"),
            checkInput(c.case_sensitive === false, (v) => { c.case_sensitive = !v; t(); }, "Ignore upper / lower case"))),
        mode === "route" && !linked ? h("p", { class: "warn", "data-role": "route-unlinked" }, "The “duplicates” output is not linked yet: link it to a node, or choose Discard.") : null,
        mode !== "route" && linked ? h("p", { class: "warn", "data-role": "route-ignored" }, "The “duplicates” output is linked but duplicate rows are not sent there. Choose “Send to the duplicates output”.") : null,
        h("details", { class: "advanced" }, h("summary", {}, "Fields that leave this node (optional)"),
          field("Only these fields", columnPicker(ctx, c.output_columns, t, { ordered: true }), "Leave empty to pass every incoming field. The key and sort fields do not have to be among them.")),
        h("p", { class: "help" }, "Kept rows leave in the order they arrived. Memory: one entry per distinct key (and, except for “first row”, one held row per key); the run stops with a message if there are more than the mapping's buffered-rows limit."),
        lastRunStats(ctx, node),
      ].filter(Boolean);
      break;
    }
    case "row_existence": {
      if (!Array.isArray(c.conditions)) c.conditions = [];
      if (!Array.isArray(c.output_columns)) c.output_columns = [];
      const prefix = c.reference_prefix || "REF_", exists = c.mode !== "not_exists";
      const warnings = h("div", { "data-role": "match-problems" });
      const logicShown = c.conditions.length > 1;                    // the AND / OR choice only makes sense with several conditions
      const showProblems = () => warnings.replaceChildren(...(ctx.matchProblems ? ctx.matchProblems() : []).map((m) => h("p", { class: "warn", "data-role": "match-problem" }, m)));
      showProblems();
      ctx.onFields(showProblems);
      const chips = h("div", { class: "chips" });
      const fillChips = () => {
        const p = ctx.fields("primary"), r = ctx.fields("reference");
        chips.replaceChildren(...(p.length || r.length ? [...p.map((n) => chipButton(n)), ...r.map((n) => chipButton(`${prefix}${n}`, { class: "chip fn" }))] : [h("small", { class: "help" }, "Connect both inputs to see their fields.")]));
      };
      fillChips();
      let chipsSeen = JSON.stringify([ctx.fields("primary"), ctx.fields("reference")]);
      ctx.onFields(() => { const now = JSON.stringify([ctx.fields("primary"), ctx.fields("reference")]); if (now !== chipsSeen) { chipsSeen = now; fillChips(); } });
      body = [
        field("Pass primary rows that", selectInput(exists ? "exists" : "not_exists", [["exists", "Exist: have a matching reference row"], ["not_exists", "Do not exist: have no matching reference row"]], (v) => { c.mode = v; t(); ctx.refreshPanel(); }),
          exists ? "Like SQL EXISTS (a semi-join): each primary row comes out once, however many reference rows match. No reference field is added."
            : "Like SQL NOT EXISTS (an anti-join): primary rows with no match. A row with an empty (NULL) key has no match, so it passes."),
        field("Match when", rowsEditor({
          rows: c.conditions, columns: [{ key: "primary", pick: pick("primary", "primary field") }, { key: "operator", options: [["=", "="], ["<>", "<>"], ["<", "<"], ["<=", "<="], [">", ">"], [">=", ">="]] }, { key: "reference", pick: pick("reference", "reference field") }],
          onChange: () => { t(); showProblems(); if ((c.conditions.length > 1) !== logicShown) ctx.refreshPanel(); }, addLabel: "+ add condition", blank: () => ({ primary: "", reference: "", operator: "=" }),
        }), "Several conditions make a composite key. Equal fields (=) are matched through a hash lookup, which is the fast way."),
        logicShown ? field("Conditions are combined with", selectInput(c.logic || "and", [["and", "AND: all of them must match"], ["or", "OR: any of them may match"]], (v) => { c.logic = v; t(); })) : null,
        warnings,
        field("Advanced condition (optional)", trackFocus(textArea(c.expression ?? "", (v) => { c.expression = v; t(); }, 3, { placeholder: `amount >= ${prefix}limit AND ${prefix}status = 'ACTIVE'` })),
          `Use primary fields by name and reference fields with the prefix ${prefix}. With conditions above, both must hold. Without an equality condition every primary row is compared with every reference row, which is slow for large inputs.`),
        h("div", { class: "helper" }, h("h4", {}, `Primary fields, and reference fields (${prefix}…): click to insert`), chips, ...functionPanel(ctx)),
        h("div", { class: "optgrid" },
          field("Empty (NULL) values", selectInput(c.null_handling || "no_match", [["no_match", "Match nothing, not even another NULL"], ["match", "A NULL matches a NULL (with =)"]], (v) => { c.null_handling = v; t(); })),
          h("div", { class: "field" },
            checkInput(c.trim === true, (v) => { c.trim = v; t(); }, "Ignore spaces at the start and end of text"),
            checkInput(c.case_sensitive === false, (v) => { c.case_sensitive = !v; t(); }, "Ignore upper / lower case"))),
        h("details", { class: "advanced" }, h("summary", {}, "More options"),
          h("div", { class: "optgrid" }, field("Prefix of reference fields in the advanced condition", textInput(c.reference_prefix ?? "", (v) => { c.reference_prefix = v; t(); ctx.refreshPanel(); }, { placeholder: "REF_" }), "Change it when a primary field already starts with REF_.")),
          field("Fields that leave this node (optional)", columnPicker(ctx, c.output_columns, t, { ordered: true, port: "primary" }), "Only primary fields can leave. Leave empty to pass every primary field.")),
        h("p", { class: "help" }, "Put the smaller input on the reference side: it is read completely and held in memory before the primary rows are checked."),
        lastRunStats(ctx, node),
      ].filter(Boolean);
      break;
    }
    case "flatten":
      body = flattenForm(node, ctx);
      break;
    case "window": body = windowForm(ctx, node); break;
    case "router": body = routerForm(ctx, node); break;
    case "lookup": body = lookupForm(ctx, node); break;
    case "union":
      body = [h("p", { class: "help" }, "Stacks the rows of every linked input into one. Every input must have the same field names; their order may differ. Link as many inputs as you need to this node's input dot.")];
      break;
    case "csv_target":
      body = [
        generic ? null : field("File path", textInput(c.path, (v) => { c.path = v; t(); }, { placeholder: "out/result.csv" })),
        field("Delimiter", delimiterInput(c.delimiter ?? ",", (v) => { c.delimiter = v; t(); }, { "data-role": "node-delimiter" }), "How the columns of the file are written. When appending, the existing file must use the same delimiter."),
        field("Load strategy", strategy(["truncate_load", "append"])), confirm(),
        ...operationSection(node, ctx, { h, field, selectInput, checkInput, textInput, textArea, trackFocus, chipButton }),
        field("Field mapping", mappingGrid(ctx, node), "Target columns on the left, the incoming field that feeds each on the right."),
      ].filter(Boolean);
      break;
    case "pg_target": case "mysql_target": {
      const ns = node.type === "mysql_target" ? "database" : "schema";
      const keyChoices = () => (ctx.targetColumns() || c.fields.map((r) => r.target).filter(Boolean));
      body = [
        generic ? null : connection(),
        generic ? (node.type === "mysql_target" ? h("p", { class: "help" }, "The table must already exist and use InnoDB. Upsert keys must match its PRIMARY or a UNIQUE index.") : null)
          : field("Table", textInput(c.object, (v) => { c.object = v; t(); }, { placeholder: `${ns}.table` }),
            node.type === "mysql_target" ? "The table must already exist and use InnoDB. Upsert keys must match its PRIMARY or a UNIQUE index." : "The table must already exist."),
        ...operationSection(node, ctx, { h, field, selectInput, checkInput, textInput, textArea, trackFocus, chipButton }),
        ...(!operationActive(c) ? [field("Load strategy", strategy(["upsert", "append", "truncate_load"])), confirm()]
          : modeOf(c) === "insert" ? [field("Load strategy", strategy(["append", "truncate_load"])), confirm()] : []),
        c.strategy === "upsert" && !operationActive(c)
          ? field("Key columns", rowsEditor({
            rows: (c.keys || []).map((k) => ({ key: k })),
            columns: [{ key: "key", pick: (value, set) => { const names = keyChoices(); return names.length ? selectInput(value, [["", "(key column)"], ...names.map((n) => [n, n])], set) : textInput(value, set, { placeholder: "key column" }); } }],
            onChange: (rows) => { c.keys = rows.map((r) => r.key).filter(Boolean); t(); }, addLabel: "+ add key column", blank: () => ({ key: "" }),
          }), "Rows with the same key are updated; others are inserted.")
          : null,
        field("Field mapping", mappingGrid(ctx, node), "Target table columns on the left, the incoming field that feeds each on the right."),
      ].filter(Boolean);
      break;
    }
    default:
      body = [h("p", { class: "help" }, "This node type is not known to the designer. Its settings are kept as they are; you can edit the raw JSON."), jsonEditor(node, t)];
  }
  return h("div", { class: "form" }, ...lists, ...(isLegacyEndpoint(node.type) && !generic ? [legacyNotice(node, ctx)] : []), ...body);
}

export function mappingForm(model, touch) {
  const base = model.base;
  if (!Array.isArray(base.parameters)) base.parameters = [];
  if (!base.settings) base.settings = {};
  const st = base.settings;
  return h("div", { class: "form" },
    field("Parameters", rowsEditor({
      rows: base.parameters, columns: [{ key: "name", placeholder: "name" }, { key: "type", options: typeOptions(false) }, { key: "default", placeholder: "default" }],
      onChange: touch, addLabel: "+ add parameter", blank: () => ({ name: "", type: "string", default: "" }),
    }), "Use in expressions as $name, for example STATUS = $p_status."),
    field("When a row has a problem", selectInput(st.error_policy || "reject", [["reject", "Reject the row and continue"], ["fail", "Fail the whole run"]], (v) => { st.error_policy = v; touch(); })),
    field("Stop after this many rejected rows", textInput(st.max_errors ?? "", (v) => {
      const n = Number.parseInt(v, 10);
      if (v.trim() === "") delete st.max_errors; else if (Number.isInteger(n) && n >= 0) st.max_errors = n; else return;
      touch();
    }, { placeholder: "no limit" })),
    field("Write rejected rows to", textInput(st.rejects_path ?? "", (v) => { st.rejects_path = v; touch(); }, { placeholder: "out/rejects.csv" }), "Optional file in the data folder."));
}
