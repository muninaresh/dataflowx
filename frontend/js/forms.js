// Property forms for each node type. Every form edits node.config in place and calls touch().
import { h } from "./ui.js";
import { COLUMN_TYPES } from "./model.js";

export function field(label, input, help) {
  return h("label", { class: "field" }, h("span", { class: "flabel" }, label), input, help ? h("small", { class: "help" }, help) : null);
}
export const textInput = (value, onInput, attrs = {}) =>
  h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
export const textArea = (value, onInput, rows = 3) =>
  h("textarea", { rows, value: value ?? "", on: { input: (e) => onInput(e.target.value) } });
export function selectInput(value, options, onChange) {
  return h("select", { value, on: { change: (e) => onChange(e.target.value) } },
    options.map((o) => { const [v, l] = Array.isArray(o) ? o : [o, o]; return h("option", { value: v }, l); }));
}
export const checkInput = (checked, onChange, label) =>
  h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!checked, on: { change: (e) => onChange(e.target.checked) } }), label);

/** Editable list of rows. `columns`: [{key, placeholder, options?, list?}]. onChange gets the rows array. */
export function rowsEditor({ rows, columns, onChange, addLabel = "Add", blank }) {
  const box = h("div", { class: "rows" });
  const render = () => box.replaceChildren(
    ...rows.map((row, i) => h("div", { class: "row" },
      ...columns.map((c) => c.options
        ? selectInput(row[c.key] ?? "", c.options, (v) => { row[c.key] = v; onChange(rows); })
        : textInput(row[c.key] ?? "", (v) => { row[c.key] = v; onChange(rows); }, { placeholder: c.placeholder || c.key, list: c.list })),
      h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { rows.splice(i, 1); onChange(rows); render(); } } }, "×"))),
    h("button", { class: "add", type: "button", on: { click: () => { rows.push(blank()); onChange(rows); render(); } } }, addLabel));
  render();
  return box;
}

const typeOptions = (withBlank) => (withBlank ? [["", "(any)"]] : []).concat(COLUMN_TYPES.map((t) => [t, t]));

function jsonEditor(node, touch) {
  const msg = h("small", { class: "help" }, "");
  const area = textArea(JSON.stringify(node.config, null, 2), (v) => {
    try { node.config = JSON.parse(v); msg.textContent = ""; touch(); } catch (e) { msg.textContent = `not valid JSON yet: ${e.message}`; }
  }, 10);
  return h("div", {}, area, msg);
}

export function nodeForm(node, ctx) {
  const c = node.config;
  const t = ctx.touch;
  const lists = [
    h("datalist", { id: "dl-conns" }, (ctx.connections || []).map((n) => h("option", { value: n }))),
    h("datalist", { id: "dl-fields" }, (ctx.upstreamFields || []).map((n) => h("option", { value: n }))),
  ];
  const connection = () => field("Connection", textInput(c.connection, (v) => { c.connection = v; t(); }, { list: "dl-conns", placeholder: "connection name" }),
    "Created on the Connections page.");
  const fieldMap = () => {
    if (!Array.isArray(c.fields)) c.fields = [];
    return field("Column mapping", rowsEditor({
      rows: c.fields, columns: [{ key: "target", placeholder: "target column" }, { key: "source", placeholder: "from field", list: "dl-fields" }],
      onChange: t, addLabel: "+ add column", blank: () => ({ target: "", source: "" }),
    }), "Leave empty to load every upstream field under its own name.");
  };
  const strategy = (options) => selectInput(c.strategy || options[0], options, (v) => { c.strategy = v; if (v === "truncate_load" && c.confirm_truncate === undefined) c.confirm_truncate = false; t(); ctx.refreshPanel(); });
  const confirm = () => (c.strategy === "truncate_load"
    ? checkInput(c.confirm_truncate === true, (v) => { c.confirm_truncate = v; t(); }, "I confirm: existing data in the target is replaced")
    : null);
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
      const mode = c.query ? "query" : "table";
      body = [
        connection(),
        field("Read from", selectInput(mode, [["table", "Table or view"], ["query", "SQL query"]], (v) => {
          if (v === "table") { delete c.query; c.object = c.object || ""; } else { delete c.object; c.query = c.query || ""; }
          t(); ctx.refreshPanel();
        })),
        mode === "table"
          ? field("Table", textInput(c.object, (v) => { c.object = v; t(); }, { placeholder: "schema.table" }))
          : field("SQL (SELECT only)", textArea(c.query, (v) => { c.query = v; t(); }, 5), "Runs read-only, as a sub-select."),
      ];
      break;
    }
    case "filter":
      body = [field("Keep rows where", textArea(c.condition, (v) => { c.condition = v; t(); }, 3), "Example: STATUS = $p_status AND BALANCE > 1000. Rows where the result is unknown (NULL) are removed.")];
      break;
    case "expression": {
      if (!Array.isArray(c.outputs)) c.outputs = [];
      body = [field("Output fields", rowsEditor({
        rows: c.outputs, columns: [{ key: "name", placeholder: "new field" }, { key: "expr", placeholder: "expression, e.g. UPPER(TRIM(NAME))" }, { key: "type", options: typeOptions(true) }],
        onChange: t, addLabel: "+ add field", blank: () => ({ name: "", expr: "", type: "" }),
      }), "Later fields can use earlier ones.")];
      break;
    }
    case "csv_target":
      body = [
        field("File path", textInput(c.path, (v) => { c.path = v; t(); }, { placeholder: "out/result.csv" })),
        field("Load strategy", strategy(["truncate_load", "append"])), confirm(), fieldMap(),
      ];
      break;
    case "pg_target":
      body = [
        connection(),
        field("Table", textInput(c.object, (v) => { c.object = v; t(); }, { placeholder: "schema.table" }), "The table must already exist."),
        field("Load strategy", strategy(["upsert", "append", "truncate_load"])), confirm(),
        c.strategy === "upsert"
          ? field("Key columns", textInput((c.keys || []).join(", "), (v) => { c.keys = v.split(",").map((x) => x.trim()).filter(Boolean); t(); }, { placeholder: "customer_id" }), "Rows with the same key are updated; others are inserted.")
          : null,
        fieldMap(),
      ];
      break;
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
