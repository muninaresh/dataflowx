// Property forms for each node type. Every form edits node.config in place and calls touch().
// ctx (from the designer): touch, refreshPanel, connections, fields(port) -> field names arriving at that input,
// onFields(fn) -> run fn whenever the field lists are refreshed, functions {functions, operators},
// targetColumns() -> column names of the target table (or null), loadTargetColumns() -> Promise.
import { h, toast } from "./ui.js";
import { COLUMN_TYPES, legacyToPorts } from "./model.js";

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
function fieldPicker(ctx, port, value, onChange, placeholder = "choose a field") {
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
function trackFocus(el) { el.addEventListener("focus", () => { lastBox = el; }); return el; }
function insertText(text, cursorBack = 0) {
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

/** The grouped function list (click inserts NAME() where you were typing) and the operator reference. */
function functionPanel(ctx) {
  const info = h("div", { class: "fninfo" }, "Click a function to insert it; its description appears here.");
  const spec = ctx.functions || { functions: [], operators: [] };
  const categories = [...new Set(spec.functions.map((f) => f.category))];
  const functions = h("div", {}, ...categories.map((cat) => h("div", { class: "fncat" }, h("h5", {}, cat),
    h("div", { class: "chips" }, spec.functions.filter((f) => f.category === cat).map((f) => h("button", {
      class: "chip fn", type: "button", "data-fn": f.name, title: `${f.signature}: ${f.description}`,
      on: { click: () => {
        info.replaceChildren(h("strong", {}, f.signature), h("div", {}, f.description), h("code", {}, `Example: ${f.example}`));
        insertText(`${f.name}()`, 1);
      } },
    }, f.name))))));
  const operators = h("div", { class: "ops" }, spec.operators.map((o) => h("div", {}, h("strong", {}, `${o.group}: `), h("code", {}, o.symbols), ` ${o.help}`)));
  return [h("details", {}, h("summary", {}, `Functions (${spec.functions.length})`), info, functions), h("details", {}, h("summary", {}, "Operators and syntax"), operators)];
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

// ---- the port table of an Expression node: each port is Input, Output and/or Variable
const kindOf = (p) => (p.variable ? "variable" : p.input && p.output ? "pass-through" : p.input ? "input" : p.output ? "output" : "unset");
const KIND_HELP = {
  "pass-through": "Input and Output: the incoming value goes straight through.",
  input: "Input only: expressions can read it, but it does not leave this node.",
  output: "Output: a calculated field that leaves this node.",
  variable: "Variable: an internal helper for the ports below it. It never leaves this node: expose it through an output port.",
  unset: "Tick Input, Output or Variable.",
};

function portTable(ctx, node, onChange) {
  const c = node.config;
  const box = h("div", { class: "ports" });
  const problem = (p, i) => {
    if (!p.input && !p.output && !p.variable) return "Tick Input, Output or Variable.";
    if (!p.name) return "Give the port a name.";
    if (c.ports.some((q, j) => j !== i && q.name === p.name)) return "Another port has this name.";
    if ((p.output || p.variable) && !p.input && !p.expr) return "This port needs an expression.";
    const known = ctx.fields("in");
    if (p.input && !p.variable && known.length && !known.includes(p.name)) return "This is not an incoming field.";
    return "";
  };
  const typeSelect = (p) => {
    const sel = selectInput(p.type || "", [["", "(keep as calculated)"], ...COLUMN_TYPES.map((t) => [t, t])], (v) => { p.type = v; onChange(); });
    sel.setAttribute("class", "ptype");
    if (p.input) sel.setAttribute("disabled", "");
    return sel;
  };
  const flag = (p, key, letter, title, apply) => h("label", { class: "flag", title }, h("input", { type: "checkbox", "data-flag": key, checked: !!p[key], on: { change: (e) => { apply(e.target.checked); render(); onChange(); } } }), letter);
  const card = (p, i) => {
    const kind = kindOf(p), warn = problem(p, i);
    const nameCtl = p.input && !p.variable
      ? h("span", { class: "pname" }, fieldPicker(ctx, "in", p.name || "", (v) => { p.name = v; onChange(); }, "incoming field"))
      : h("span", { class: "pname" }, textInput(p.name || "", (v) => { p.name = v; onChange(); }, { placeholder: "port name", "data-role": "port-name" }));
    const computed = (p.output || p.variable) && !p.input;
    return h("div", { class: `portcard kind-${kind}`, "data-port": p.name || "" },
      h("div", { class: "porthead" },
        h("span", { class: "kindbadge", title: KIND_HELP[kind] }, kind),
        nameCtl,
        flag(p, "input", "I", "Input: reads the incoming field of this name", (on) => { p.input = on; if (on) { p.variable = false; p.expr = ""; p.type = ""; } }),
        flag(p, "output", "O", "Output: the field leaves this node", (on) => { p.output = on; if (on) p.variable = false; }),
        flag(p, "variable", "V", "Variable: internal helper, never leaves this node", (on) => { p.variable = on; if (on) { p.input = false; p.output = false; } }),
        typeSelect(p),
        h("button", { class: "x", type: "button", title: "Move up", "data-action": "port-up", on: { click: () => { if (i > 0) { [c.ports[i - 1], c.ports[i]] = [c.ports[i], c.ports[i - 1]]; render(); onChange(); } } } }, "↑"),
        h("button", { class: "x", type: "button", title: "Move down", "data-action": "port-down", on: { click: () => { if (i < c.ports.length - 1) { [c.ports[i + 1], c.ports[i]] = [c.ports[i], c.ports[i + 1]]; render(); onChange(); } } } }, "↓"),
        h("button", { class: "x", type: "button", title: "Remove", "data-action": "port-remove", on: { click: () => { c.ports.splice(i, 1); render(); onChange(); } } }, "×")),
      computed
        ? trackFocus(textArea(p.expr || "", (v) => { p.expr = v; onChange(); }, 2, { placeholder: "expression, e.g. UPPER(TRIM(NAME))", "data-role": "port-expr" }))
        : h("small", { class: "help" }, KIND_HELP[kind]),
      warn ? h("small", { class: "warn", "data-role": "port-problem" }, warn) : null);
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
  const render = () => box.replaceChildren(
    ...(c.ports.length ? c.ports.map(card) : [h("p", { class: "help" }, "No ports yet. Add the incoming fields you need, then calculated fields.")]),
    h("div", { class: "mapbar" },
      h("button", { class: "btn small", type: "button", "data-action": "add-incoming", on: { click: addAllIncoming } }, "Add all incoming fields"),
      h("button", { class: "btn small", type: "button", "data-action": "add-input", on: { click: () => add({ name: "", input: true }) } }, "+ Input"),
      h("button", { class: "btn small", type: "button", "data-action": "add-variable", on: { click: () => add({ name: "", variable: true, expr: "" }) } }, "+ Variable"),
      h("button", { class: "btn small", type: "button", "data-action": "add-output", on: { click: () => add({ name: "", output: true, expr: "" }) } }, "+ Output")));
  render();
  box.rerender = render;
  return box;
}

function portsHelper(ctx, node) {
  const c = node.config;
  const incoming = h("div", { class: "chips" }), usable = h("div", { class: "chips" }), leaving = h("div", { class: "chips" });
  const fill = () => {
    const have = new Set(c.ports.filter((p) => p.input).map((p) => p.name)), inc = ctx.fields("in");
    incoming.replaceChildren(...(inc.length ? inc.map((n) => h("button", {
      class: `chip${have.has(n) ? " added" : ""}`, type: "button", "data-add-port": n, title: have.has(n) ? "Already a port" : "Add as a pass-through port",
      on: { click: () => { if (!have.has(n)) { const firstComputed = c.ports.findIndex((p) => !p.input); c.ports.splice(firstComputed < 0 ? c.ports.length : firstComputed, 0, { name: n, input: true, output: true }); ctx.touch(); ctx.refreshPanel(); } } },
    }, n)) : [h("small", { class: "help" }, "Connect this node's input to see its incoming fields.")]));
    const names = c.ports.filter((p) => p.name).map((p) => p.name);
    usable.replaceChildren(...(names.length ? names.map((n) => chipButton(n)) : [h("small", { class: "help" }, "none yet")]));
    const out = c.ports.filter((p) => p.output && p.name).map((p) => p.name);
    leaving.replaceChildren(...(out.length ? out.map((n) => h("span", { class: "chip static", "data-leaving": n }, n)) : [h("small", { class: "help" }, "none yet: tick Output on a port")]));
  };
  fill();
  ctx.onFields(fill);
  const el = h("div", { class: "helper" },
    h("h4", {}, "Incoming fields (click to add as a pass-through port)"), incoming,
    h("h4", {}, "Ports you can use in expressions (click to insert)"), usable,
    h("h4", {}, "Leaving this node"), leaving, ...functionPanel(ctx));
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
    const incoming = ctx.fields("in"), table = node.type === "pg_target" ? ctx.targetColumns() : null;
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
        node.type === "pg_target" ? h("button", { class: "btn small", type: "button", "data-action": "load-columns", on: { click: () => ctx.loadTargetColumns().then(render) } }, table ? "Reload table columns" : "Load table columns") : null),
      c.fields.length ? h("div", { class: "rows" }, ...rowEls, h("button", { class: "add", type: "button", on: { click: () => { c.fields.push({ target: "", source: "" }); render(); } } }, "+ add row"))
        : h("div", {}, h("p", { class: "help" }, `No explicit mapping: every incoming field (${incoming.length}) is loaded under its own name.`),
          h("button", { class: "add", type: "button", on: { click: () => { c.fields.push({ target: "", source: "" }); render(); } } }, "+ add row")),
      c.fields.length && notUsed.length ? h("p", { class: "warn", "data-role": "unused-fields" }, `Incoming fields not loaded: ${notUsed.join(", ")}`) : null,
      table && c.fields.length && notLoaded.length ? h("p", { class: "warn", "data-role": "unmapped-columns" }, `Table columns that receive nothing: ${notLoaded.join(", ")}`) : null,
      incomplete ? h("p", { class: "warn" }, `${incomplete} row(s) need both a target and a source field; they are ignored until then.`) : null,
    ].filter(Boolean));
  };
  render();
  ctx.onFields(() => { if (JSON.stringify([ctx.fields("in"), node.type === "pg_target" ? ctx.targetColumns() : null]) !== seen) render(); });
  return box;
}

export function nodeForm(node, ctx) {
  const c = node.config;
  const t = ctx.touch;
  const lists = [h("datalist", { id: "dl-conns" }, (ctx.connections || []).map((n) => h("option", { value: n })))];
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
      if (!c.schema) c.schema = {};
      body = [
        field("File path", textInput(c.path, (v) => { c.path = v; t(); }, { placeholder: "customers.csv" }), "Relative to the server's data folder."),
        field("Delimiter", textInput(c.delimiter ?? ",", (v) => { c.delimiter = v; t(); })),
        field("Column types (optional)", rowsEditor({
          rows: Object.entries(c.schema).map(([column, type]) => ({ column, type })),
          columns: [{ key: "column", placeholder: "column" }, { key: "type", options: typeOptions(false) }],
          onChange: (rows) => { c.schema = Object.fromEntries(rows.filter((r) => r.column).map((r) => [r.column, r.type || "string"])); t(); },
          addLabel: "+ add column type", blank: () => ({ column: "", type: "string" }),
        }), "Unlisted columns are read as text."),
      ];
      break;
    }
    case "pg_source": {
      const mode = c.query !== undefined && !c.object ? "query" : "table";
      body = [
        connection(),
        field("Read from", selectInput(mode, [["table", "Table or view"], ["query", "SQL override (your own SELECT)"]], (v) => {
          if (v === "table") { delete c.query; c.object = c.object || ""; } else { c.query = c.query || (c.object ? `SELECT * FROM ${c.object}` : ""); delete c.object; }
          t(); ctx.refreshPanel();
        })),
        mode === "table"
          ? field("Table", textInput(c.object, (v) => { c.object = v; t(); }, { placeholder: "schema.table" }), c.object ? `SQL that will run: SELECT * FROM ${c.object}` : "Reads every column. Choose “SQL override” to write your own SELECT.")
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
        const helper = portsHelper(ctx, node);
        body = [field("Ports", portTable(ctx, node, () => { t(); helper.refresh(); }),
          "Each port is Input, Output and/or Variable. Ports are worked out from top to bottom: an expression can use any input port and any port above it. Variables are internal; only Output ports leave this node."), helper];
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
      body = [
        field("Join type", selectInput(c.join_type || "inner", [["inner", "Inner: only rows that match"], ["left", "Left: every left row, matched or not"], ["right", "Right: every right row, matched or not"], ["full", "Full: every row from both"]], (v) => { c.join_type = v; t(); })),
        field("Join condition", rowsEditor({
          rows: c.conditions, columns: [{ key: "left", pick: pick("left", "left field") }, { fixed: "=" }, { key: "right", pick: pick("right", "right field") }],
          onChange: t, addLabel: "+ add condition", blank: () => ({ left: "", right: "" }),
        }), "Each row compares one left field with one right field; every row must match. A NULL never matches anything. The right input is held in memory, so put the smaller input on the right."),
        field("Prefix for right fields whose name is already used", textInput(c.right_prefix ?? "right_", (v) => { c.right_prefix = v; t(); }), "Only colliding names are renamed, for example right_CUSTOMER_ID."),
      ];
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
    case "union":
      body = [h("p", { class: "help" }, "Stacks the rows of every linked input into one. Every input must have the same field names; their order may differ. Link as many inputs as you need to this node's input dot.")];
      break;
    case "csv_target":
      body = [
        field("File path", textInput(c.path, (v) => { c.path = v; t(); }, { placeholder: "out/result.csv" })),
        field("Load strategy", strategy(["truncate_load", "append"])), confirm(),
        field("Field mapping", mappingGrid(ctx, node), "Target columns on the left, the incoming field that feeds each on the right."),
      ];
      break;
    case "pg_target": {
      const keyChoices = () => (ctx.targetColumns() || c.fields.map((r) => r.target).filter(Boolean));
      body = [
        connection(),
        field("Table", textInput(c.object, (v) => { c.object = v; t(); }, { placeholder: "schema.table" }), "The table must already exist."),
        field("Load strategy", strategy(["upsert", "append", "truncate_load"])), confirm(),
        c.strategy === "upsert"
          ? field("Key columns", rowsEditor({
            rows: (c.keys || []).map((k) => ({ key: k })),
            columns: [{ key: "key", pick: (value, set) => { const names = keyChoices(); return names.length ? selectInput(value, [["", "(key column)"], ...names.map((n) => [n, n])], set) : textInput(value, set, { placeholder: "key column" }); } }],
            onChange: (rows) => { c.keys = rows.map((r) => r.key).filter(Boolean); t(); }, addLabel: "+ add key column", blank: () => ({ key: "" }),
          }), "Rows with the same key are updated; others are inserted.")
          : null,
        field("Field mapping", mappingGrid(ctx, node), "Target table columns on the left, the incoming field that feeds each on the right."),
      ];
      break;
    }
    default:
      body = [h("p", { class: "help" }, "This node type is not known to the designer. Its settings are kept as they are; you can edit the raw JSON."), jsonEditor(node, t)];
  }
  return h("div", { class: "form" }, ...lists, ...body);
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
