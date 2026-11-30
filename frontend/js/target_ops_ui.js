// Target Operation settings (Insert, Update, Upsert, Delete, Data Driven) for target nodes.
// Everything is stored in node.config.operation; the engine (engine/target_ops.py) validates it and says what is wrong,
// so no second rulebook lives in the browser. The form only decides which settings are relevant to show.
// kit: the form helpers of forms.js ({ h, field, selectInput, checkInput, textInput, textArea, trackFocus, chipButton }).

export const OPERATION_CONSTANTS = ["DF_INSERT", "DF_UPDATE", "DF_UPSERT", "DF_DELETE", "DF_REJECT"];
export const MODE_OPTIONS = [["", "Load strategy (existing behaviour)"], ["insert", "Insert"], ["update", "Update"], ["upsert", "Upsert"], ["delete", "Delete"], ["data_driven", "Data Driven"]];
export const EXAMPLE_EXPRESSION = "IIF(STATUS = 'NEW', DF_INSERT,\n  IIF(STATUS = 'CHANGED', DF_UPDATE,\n    DF_REJECT))";   // shown as help only: never stored as the real logic

const MODE_HELP = {
  insert: "Every row is inserted. Duplicate keys and constraint violations are rejected row by row, never ignored.",
  update: "Rows update the target rows that have the same key. Rows without a match are handled by the policy below (default: rejected). Nothing is inserted.",
  upsert: "Rows update the target row with the same key, or are inserted when there is none (PostgreSQL ON CONFLICT).",
  delete: "The target row with the same key is deleted. Only the key columns are used to find it.",
  data_driven: "An expression decides the operation of every row. Rows it rejects go to the reject output.",
};
const UNMATCHED = [["reject", "Reject the row"], ["ignore_warn", "Ignore, with a warning"], ["count", "Ignore, only count it"]];
const INVALID = [["reject", "Reject the row"], ["fail", "Fail the mapping"]];
const DUPLICATE = [["reject", "Reject every row with the repeated key"], ["first_wins", "First row wins (arrival order)"], ["last_wins", "Last row wins (arrival order)"], ["connector", "Let the database decide"]];
const ORDERING = [["auto", "Group by operation when the keys allow it"], ["arrival", "Always keep arrival order"]];

/** Which settings matter for a mode. */
export function relevance(mode) {
  const keyed = { update: ["update"], upsert: ["upsert"], delete: ["delete"], data_driven: ["update", "upsert", "delete"] }[mode] || [];
  return {
    expression: mode === "data_driven",
    keyed,
    updateColumns: keyed.includes("update") || keyed.includes("upsert"),
    unmatchedUpdate: mode === "update" || mode === "data_driven",
    unmatchedDelete: mode === "delete" || mode === "data_driven",
    invalid: mode === "data_driven",
    duplicate: keyed.length > 0,
    ordering: mode === "data_driven",
  };
}

export const isActive = (c) => !!(c && c.operation && c.operation.enabled !== false && c.operation.mode);
export const modeOf = (c) => (isActive(c) ? c.operation.mode : "");
export const modeLabel = (mode) => (MODE_OPTIONS.find((o) => o[0] === mode) || [, mode])[1];

/** Switching modes never throws settings away: the expression, key lists and policies stay in config.operation.
 *  Choosing the load strategy again only switches the operation off (enabled: false). */
export function setMode(c, mode) {
  if (!mode) { if (c.operation) c.operation.enabled = false; return; }
  const op = c.operation || (c.operation = {});
  delete op.enabled;
  op.mode = mode;
  if (c.strategy === "upsert") {                                 // the old Upsert strategy cannot be combined with an operation
    if (!(op.keys || []).length && (c.keys || []).length) op.keys = c.keys.slice();
    c.strategy = "append";
  }
  if (c.strategy === "truncate_load" && mode !== "insert") c.strategy = "append";   // a truncate only makes sense when inserting
}

const toggle = (list, name) => (list.includes(name) ? list.filter((x) => x !== name) : [...list, name]);

/** Chips to pick columns (composite keys = several chips). With no known columns it falls back to a comma separated text box. */
function columnChips(kit, choices, list, onChange, role) {
  const { h, textInput } = kit;
  const box = h("div", { class: "colpick", "data-role": role });
  const render = () => {
    const unknown = list.filter((x) => choices.length && !choices.includes(x));
    box.replaceChildren(...[
      choices.length
        ? h("div", { class: "colchips" }, choices.map((n) => h("button", {
          class: `chip${list.includes(n) ? " on" : ""}`, type: "button", "data-col": n, "aria-pressed": list.includes(n) ? "true" : "false",
          title: list.includes(n) ? "Click to remove" : "Click to add", on: { click: () => { onChange(toggle(list, n)); list = toggle(list, n); render(); } } }, n)))
        : h("div", {}, textInput(list.join(", "), (v) => { list = v.split(",").map((x) => x.trim()).filter(Boolean); onChange(list); }, { placeholder: "column names, separated by commas", "data-role": `${role}-text` }),
          h("small", { class: "help" }, "Choose the connection and table to pick from its columns.")),
      unknown.length ? h("p", { class: "warn" }, `Not among the mapped target columns: ${unknown.join(", ")}`) : null,
    ].filter(Boolean));
  };
  render();
  return box;
}

export function operationSection(node, ctx, kit) {
  const { h, field, selectInput, checkInput, textInput, textArea, trackFocus, chipButton } = kit;
  const c = node.config, t = ctx.touch;
  const isFile = !["pg_target", "mysql_target"].includes(node.type);
  if (isFile) {
    return [h("p", { class: "help", "data-role": "file-operation-note" }, "File targets support Insert only (append to the file or replace it). Update, Upsert, Delete and Data Driven need a database target.")];
  }
  const out = [];
  const mode = modeOf(c);
  out.push(field("Target operation", selectInput(mode, MODE_OPTIONS, (v) => { setMode(c, v); t(); ctx.refreshPanel(); }),
    mode ? MODE_HELP[mode] : "Choose an operation to load by Insert, Update, Upsert, Delete, or let an expression decide for every row (Data Driven). Left as it is, the target keeps using its load strategy."));
  if (!mode) return out;

  const op = c.operation, rel = relevance(mode);
  const choices = () => (ctx.targetColumns && ctx.targetColumns()) || (c.fields || []).map((r) => r.target).filter(Boolean);
  const set = (key, value) => { if (value === undefined || (Array.isArray(value) && !value.length) || value === "") delete op[key]; else op[key] = value; t(); };

  // ---- Data Driven: the expression
  if (rel.expression) {
    const area = trackFocus(textArea(op.expression || "", (v) => { op.expression = v; t(); }, 5, { "data-role": "operation-expression", placeholder: "IIF(…, DF_INSERT, DF_REJECT)" }));
    const msgs = h("ul", { class: "errors", "data-role": "operation-messages" });
    const fill = () => {
      const m = (ctx.engineMessages ? ctx.engineMessages(node) : []) || [];
      msgs.replaceChildren(...m.map((x) => h("li", {}, x)));
    };
    fill();
    ctx.onFields(fill);
    out.push(
      field("Operation expression", area, "Returns the operation for each row. Uses the normal expression functions and the incoming fields; $parameters work too."),
      h("div", { class: "helper", "data-role": "operation-helper" },
        h("h4", {}, "Operation values"),
        h("div", { class: "chips" }, OPERATION_CONSTANTS.map((n) => chipButton(n))),
        h("p", { class: "help", "data-role": "operation-return" }, "The expression must return one of the values above. NULL or any other value is never treated as Insert: such rows are rejected (or fail the mapping, see Advanced settings)."),
        h("details", {}, h("summary", {}, "Example"), h("pre", { "data-role": "operation-example" }, EXAMPLE_EXPRESSION))),
      h("div", { class: "mapbar" }, h("button", { class: "btn small", type: "button", "data-action": "validate-operation", on: { click: () => { if (ctx.analyzeNow) ctx.analyzeNow(); } } }, "Validate expression")),
      msgs);
  }

  // ---- keys
  if (rel.keyed.length) {
    const names = ["keys", "update_keys", "upsert_keys", "delete_keys"];
    let separate = rel.keyed.length > 1 && ["update_keys", "upsert_keys", "delete_keys"].some((k) => (op[k] || []).length);
    const keyBox = h("div", { "data-role": "keys" });
    const renderKeys = () => {
      const kids = [];
      if (rel.keyed.length > 1) {
        kids.push(checkInput(separate, (v) => {
          separate = v;
          if (!v) for (const k of ["update_keys", "upsert_keys", "delete_keys"]) delete op[k];   // back to one shared list for every operation
          t(); renderKeys();
        }, "Use different key columns for Update, Upsert and Delete"));
      }
      if (!separate) {
        kids.push(field(rel.keyed.length > 1 ? "Key columns (all operations)" : `${mode === "update" ? "Update" : mode === "upsert" ? "Upsert" : "Delete"} key columns`,
          columnChips(kit, choices(), op.keys || [], (v) => set("keys", v), "shared-keys"),
          "The incoming values of these columns find the target row. Use several columns for a composite key. A NULL key is rejected."));
      } else {
        for (const o of rel.keyed) {
          const key = `${o}_keys`;
          kids.push(field(`${o[0].toUpperCase()}${o.slice(1)} key columns`, columnChips(kit, choices(), op[key] || [], (v) => set(key, v), `${o}-keys`)));
        }
      }
      keyBox.replaceChildren(...kids);
    };
    renderKeys();
    out.push(keyBox);
  }

  // ---- update columns and null handling
  if (rel.updateColumns) {
    const cols = choices();
    const selected = Array.isArray(op.update_columns);
    const colBox = h("div", { "data-role": "update-columns" });
    const renderCols = () => colBox.replaceChildren(...[
      field("Columns to update", selectInput(selected ? "selected" : "all", [["all", "All mapped columns except the keys"], ["selected", "Only the columns I choose"]],
        (v) => { if (v === "all") delete op.update_columns; else op.update_columns = cols.filter((n) => !(op.keys || []).includes(n)); t(); ctx.refreshPanel(); }),
        "Key columns are never updated. Columns that are not mapped are never touched."),
      Array.isArray(op.update_columns) ? columnChips(kit, cols, op.update_columns, (v) => { op.update_columns = v; t(); }, "update-column-list") : null,
    ].filter(Boolean));
    renderCols();
    out.push(colBox,
      field("Update null values", selectInput(op.update_null_values === true ? "yes" : "no", [["no", "Disabled: a NULL keeps the existing value"], ["yes", "Enabled: a NULL overwrites the existing value"]],
        (v) => { if (v === "yes") op.update_null_values = true; else delete op.update_null_values; t(); }),
        "PostgreSQL supports keeping the existing value. With Disabled, a column can never be set to NULL by this target."));
  }

  // ---- what to do with problem rows
  if (rel.unmatchedUpdate) out.push(field("Update finds no matching row", selectInput(op.unmatched_update || "reject", UNMATCHED, (v) => set("unmatched_update", v === "reject" ? undefined : v))));
  if (rel.unmatchedDelete) out.push(field("Delete finds no matching row", selectInput(op.unmatched_delete || "reject", UNMATCHED, (v) => set("unmatched_delete", v === "reject" ? undefined : v))));

  const whole = (key, label, help, placeholder) => field(label, textInput(op[key] ?? "", (v) => {
    const n = Number.parseInt(v, 10);
    if (v.trim() === "") delete op[key]; else if (Number.isInteger(n) && n >= 0) op[key] = n; else return;
    t();
  }, { placeholder, inputmode: "numeric", "data-role": key }), help);
  out.push(h("details", { class: "advanced", "data-role": "operation-advanced" }, h("summary", {}, "Advanced settings"),
    rel.invalid ? field("Invalid operation", selectInput(op.invalid_operation || "reject", INVALID, (v) => set("invalid_operation", v === "reject" ? undefined : v)),
      "What happens when the expression fails or returns something that is not an operation.") : null,
    rel.duplicate ? field("Repeated keys in one batch", selectInput(op.duplicate_key || "reject", DUPLICATE, (v) => set("duplicate_key", v === "reject" ? undefined : v)),
      "Two rows with the same key in one batch are ambiguous. By default none of them is applied.") : null,
    rel.ordering ? field("Order of operations", selectInput(op.ordering || "auto", ORDERING, (v) => set("ordering", v === "auto" ? undefined : v))) : null,
    whole("batch_size", "Batch size", "Rows sent to the database together (default 1000).", "1000"),
    whole("commit_interval", "Commit interval", "0 (default) commits once, when the whole run succeeds. A number commits every that many rows: committed rows stay if a later row fails.", "0"),
    whole("max_retries", "Retries", "For deadlocks and serialization failures only (default 2, at most 5).", "2")));
  out.push(h("p", { class: "help", "data-role": "capabilities" }, `${node.type === "mysql_target" ? "MySQL (InnoDB)" : "PostgreSQL"}: Insert, Update, Upsert (native), Delete and Data Driven are supported. A bad row is isolated and rejected with a savepoint; the rest of the batch still loads.`));
  return out;
}
