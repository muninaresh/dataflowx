// Property form of the Data Validation node: a structured rule editor, the handling of invalid records and the validation columns.
// The engine (engine/ops_quality.py, engine/validation_rules.py) is the authority: this form builds the same JSON, gives quick hints,
// and shows the engine's own messages under the rule they belong to. It receives the shared form helpers from forms.js (H).
import { h } from "./ui.js";
import { COLUMN_TYPES, RULE_TYPES, VALIDATION_COLUMNS } from "./model.js";

const OPEN = new WeakMap();                                   // rule object -> its card is expanded (UI state, never saved)
const CATEGORY = Object.fromEntries(RULE_TYPES.map((r) => [r.type, r.category]));
const LABEL = Object.fromEntries(RULE_TYPES.map((r) => [r.type, r.label]));
const OPERATORS = [[">", "greater than (>)"], [">=", "greater than or equal (>=)"], ["<", "less than (<)"], ["<=", "less than or equal (<=)"], ["=", "equal to (=)"], ["<>", "not equal to (<>)"]];
const FORMATS = [["email", "Email address"], ["phone", "Phone number"], ["postal_code", "Postal code"], ["url", "URL"], ["uuid", "UUID"], ["ip_address", "IP address (v4 or v6)"],
  ["alpha", "Letters only"], ["alphanumeric", "Letters and digits only"], ["digits", "Digits only"], ["date", "Date"], ["timestamp", "Timestamp"]];
const COUNTRIES = [["any", "Any country (3 to 10 letters, digits, space, hyphen)"], ["US", "United States"], ["CA", "Canada"], ["UK", "United Kingdom"], ["IN", "India"], ["DE", "Germany"], ["FR", "France"],
  ["AU", "Australia"], ["NL", "Netherlands"], ["JP", "Japan"], ["BR", "Brazil"]];
const INVALID_WHEN = [["any_mandatory", "A mandatory rule fails (optional rules only warn)"], ["any", "Any rule fails (optional rules too)"], ["all_mandatory", "All mandatory rules fail"], ["combination", "A chosen combination of rules fails"]];
const INVALID_WHEN_HELP = {
  any_mandatory: "Optional rules never make a record invalid: a record that only fails optional rules stays valid and gets the status WARNING.",
  any: "Every enabled rule counts, mandatory or optional.",
  all_mandatory: "A record is invalid only when every mandatory rule fails. Records that fail some of them are valid with the status WARNING.",
  combination: "Build one or more groups of rules. A record is invalid when ALL the rules of at least one group fail.",
};
const INVALID_ROWS = [["route", "Send to the “invalid” output"], ["discard", "Discard (counted as filtered)"], ["reject", "Count as rejected rows of the run"], ["flag", "Keep every record and flag it (one output)"]];
const INVALID_ROWS_HELP = {
  route: "Drag from this node's lower “invalid” dot to another node, for example a target file. Invalid records keep all original fields and add the validation columns.",
  discard: "Invalid records are dropped. Their number is shown in the run statistics.",
  reject: "Invalid records appear in the run's rejected rows and reject file (code VALIDATION_FAILED) and follow the mapping's error policy and error limit. The reject file contains the whole record.",
  flag: "Nothing is separated: every record leaves through the “out” output with the validation columns, so a later Filter or Router can decide.",
};
const TYPE_DEFAULTS = {
  data_type: () => ({ expected: "integer", check: "convertible" }),
  null_check: () => ({ expect: "present", missing: ["null", "empty", "blank"] }),
  range: () => ({ value_type: "number", min: "", max: "", min_inclusive: true, max_inclusive: true }),
  comparison: () => ({ operator: ">", value: "", value_type: "number" }),
  numeric_precision: () => ({ precision: "", scale: "", ignore_trailing_zeros: true }),
  length: () => ({ min_length: "", max_length: "" }),
  format: () => ({ format: "email" }),
  regex: () => ({ pattern: "", match: "full", case_sensitive: true }),
  allowed_values: () => ({ values: [] }),
  expression: () => ({ expression: "" }),
};
const COMMON = ["name", "description", "enabled", "mandatory", "message", "sensitive", "column"];

/** A new rule of a type, with a name that no other rule uses. */
export function blankRule(type, rules) {
  const taken = new Set((rules || []).map((r) => r.name));
  let n = 1;
  while (taken.has(`${type}_${n}`)) n++;
  return { name: `${type}_${n}`, type, column: "", enabled: true, mandatory: true, ...(TYPE_DEFAULTS[type] || (() => ({})))() };
}

/** Switches a rule to another type in place: the common settings stay, the settings of the old type go. */
export function changeRuleType(rule, type) {
  const keep = {};
  for (const k of COMMON) if (k in rule) keep[k] = rule[k];
  for (const k of Object.keys(rule)) delete rule[k];
  Object.assign(rule, { ...keep, type, ...(TYPE_DEFAULTS[type] || (() => ({})))() });
}

const show = (v) => (v === undefined || v === null || v === "" ? "?" : String(v));
/** One line describing what a rule checks, for the collapsed card. */
export function ruleSummary(r) {
  const col = r.column || "(choose a column)";
  switch (r.type) {
    case "data_type": return `${col} is ${r.check === "strict" ? "stored as " : "convertible to "}${r.expected || "?"}`;
    case "null_check": return r.expect === "absent" ? `${col} must be empty` : `${col} is required`;
    case "range": {
      const bits = [];
      if (r.min !== undefined && r.min !== "") bits.push(`${r.min_inclusive === false ? ">" : ">="} ${r.min}`);
      if (r.max !== undefined && r.max !== "") bits.push(`${r.max_inclusive === false ? "<" : "<="} ${r.max}`);
      return `${col} ${bits.join(" and ") || "needs a min or a max"}`;
    }
    case "comparison": return `${col} ${r.operator || "?"} ${show(r.value)}`;
    case "numeric_precision": return `${col}: precision ${show(r.precision)}, scale ${show(r.scale)}`;
    case "length": return `${col}: length ${r.min_length !== undefined && r.min_length !== "" ? `≥ ${r.min_length}` : ""}${r.max_length !== undefined && r.max_length !== "" ? ` ≤ ${r.max_length}` : ""}`.trimEnd();
    case "format": return `${col} is ${(FORMATS.find((f) => f[0] === r.format) || [0, r.format || "?"])[1].toLowerCase()}`;
    case "regex": return `${col} ${r.negate ? "must not match" : "matches"} ${r.pattern ? `/${r.pattern.length > 30 ? r.pattern.slice(0, 29) + "…" : r.pattern}/` : "(add a pattern)"}`;
    case "allowed_values": { const n = (r.values || []).filter((v) => v !== "").length; return `${col} ${r.negate ? "is none of" : "is one of"} ${n} value${n === 1 ? "" : "s"}`; }
    case "expression": return r.expression && r.expression.trim() ? (r.expression.trim().length > 60 ? r.expression.trim().slice(0, 59) + "…" : r.expression.trim()) : "(add a condition)";
    default: return "";
  }
}

/** Quick hints that need no round trip to the engine; the engine's messages (shown too) are the final word. */
export function localProblems(rule, rules) {
  const out = [];
  if (!rule.name || !String(rule.name).trim()) out.push("Give the rule a name.");
  else if (rules.filter((r) => r !== rule && String(r.name).trim() === String(rule.name).trim()).length) out.push("Another rule has the same name: rule names must be unique.");
  if (rule.type !== "expression" && !rule.column) out.push("Choose the column this rule checks.");
  if (rule.type === "range" && (rule.min === undefined || rule.min === "") && (rule.max === undefined || rule.max === "")) out.push("Give a minimum, a maximum, or both.");
  if (rule.type === "comparison" && (rule.value === undefined || rule.value === "")) out.push("Give the value to compare with.");
  if (rule.type === "numeric_precision" && (rule.precision === undefined || rule.precision === "") && (rule.scale === undefined || rule.scale === "")) out.push("Give a precision, a scale, or both.");
  if (rule.type === "length" && (rule.min_length === undefined || rule.min_length === "") && (rule.max_length === undefined || rule.max_length === "")) out.push("Give a minimum length, a maximum length, or both.");
  if (rule.type === "regex" && !(rule.pattern || "").length) out.push("Enter the regular expression.");
  if (rule.type === "allowed_values" && !(rule.values || []).some((v) => v !== "")) out.push("Enter at least one value.");
  if (rule.type === "expression" && !(rule.expression || "").trim()) out.push("Enter the condition a valid record must meet.");
  return out;
}

export function validationBody(node, ctx, H) {
  const { field, textInput, textArea, selectInput, checkInput, fieldPicker, lastRunStats, trackFocus, insertText, functionPanel } = H;
  const c = node.config, t = ctx.touch;
  if (!Array.isArray(c.rules)) c.rules = [];
  if (!c.metadata || typeof c.metadata !== "object") c.metadata = {};
  const rules = c.rules;
  const engineFor = (rule) => (ctx.engineMessages ? ctx.engineMessages(node) : []).filter((m) => m.startsWith(`rule '${rule.name}'`));

  // ---------------------------------------------------------------------------------- rules
  const rulesBox = h("div", { class: "dv-rules", "data-role": "dv-rules" });
  const groupsBox = h("div", { "data-role": "dv-groups" });
  const renameInGroups = (from, to) => { c.invalid_groups = (c.invalid_groups || []).map((g) => g.map((n) => (n === from ? to : n))); };
  const dropFromGroups = (name) => { c.invalid_groups = (c.invalid_groups || []).map((g) => g.filter((n) => n !== name)).filter((g) => g.length); };

  function ruleFields(rule, redrawSummary) {
    const on = (k, v) => { rule[k] = v; t(); redrawSummary(); };
    const num = (k, placeholder, help, label) => field(label, textInput(rule[k] ?? "", (v) => on(k, v.trim()), { placeholder, "data-role": `rule-${k}` }), help);
    const nullHandling = (label, passText, failText) => field(label, selectInput(rule.on_null || (rule.type === "expression" ? "fail" : "pass"), [["pass", passText], ["fail", failText]], (v) => on("on_null", v)));
    switch (rule.type) {
      case "data_type":
        return [h("div", { class: "optgrid" },
          field("Expected datatype", selectInput(rule.expected || "integer", COLUMN_TYPES.map((x) => [x, x]), (v) => { on("expected", v); ctx.refreshPanel(); })),
          field("Check", selectInput(rule.check || "convertible", [["convertible", "The value can be converted (text “12” is an integer)"], ["strict", "The value is already of that datatype"]], (v) => { on("check", v); ctx.refreshPanel(); }),
            "Text columns read from a file need “can be converted”. Use “already of that datatype” after the source or an Expression has typed the column."),
          (rule.expected === "date" || rule.expected === "timestamp") && (rule.check || "convertible") === "convertible"
            ? field("Layout (optional)", textInput(rule.format ?? "", (v) => on("format", v), { placeholder: rule.expected === "date" ? "DD/MM/YYYY" : "DD/MM/YYYY HH24:MI:SS" }), "Empty means ISO (YYYY-MM-DD). Codes: YYYY MM DD HH24 MI SS.") : null,
          nullHandling("A NULL value", "passes (check it with a Null rule)", "fails"))];
      case "null_check": {
        const miss = Array.isArray(rule.missing) ? rule.missing : ["null", "empty", "blank"];
        const flip = (k, v) => on("missing", ["null", "empty", "blank"].filter((x) => (x === k ? v : miss.includes(x))));
        return [h("div", { class: "optgrid" },
          field("The column must", selectInput(rule.expect || "present", [["present", "have a value (required field)"], ["absent", "be empty"]], (v) => on("expect", v))),
          h("div", { class: "field" }, h("span", { class: "flabel" }, "Counts as “no value”"),
            checkInput(miss.includes("null"), (v) => flip("null", v), "NULL"),
            checkInput(miss.includes("empty"), (v) => flip("empty", v), "Empty text (zero characters)"),
            checkInput(miss.includes("blank"), (v) => flip("blank", v), "Only spaces"),
            h("small", { class: "help" }, "A file source turns empty text into NULL unless its “empty as NULL” option is off.")))];
      }
      case "range": {
        const kind = rule.value_type || "number";
        return [h("div", { class: "optgrid" },
          field("Compare as", selectInput(kind, [["number", "numbers"], ["date", "dates"], ["timestamp", "timestamps"]], (v) => { on("value_type", v); ctx.refreshPanel(); })),
          num("min", kind === "number" ? "no minimum" : "2024-01-01", "Leave empty for no lower limit.", "Minimum"),
          checkInput(rule.min_inclusive !== false, (v) => on("min_inclusive", v), "The minimum itself is allowed"),
          num("max", kind === "number" ? "no maximum" : "2024-12-31", "Leave empty for no upper limit.", "Maximum"),
          checkInput(rule.max_inclusive !== false, (v) => on("max_inclusive", v), "The maximum itself is allowed"),
          kind !== "number" ? field("Layout of text values (optional)", textInput(rule.date_format ?? "", (v) => on("date_format", v), { placeholder: "ISO" })) : null,
          nullHandling("A NULL value", "passes", "fails"))];
      }
      case "comparison": {
        const kind = rule.value_type || "number";
        return [h("div", { class: "optgrid" },
          field("The value must be", selectInput(rule.operator || ">", OPERATORS, (v) => on("operator", v))),
          num("value", kind === "number" ? "0" : "2024-01-01", null, "Compared with"),
          field("Compare as", selectInput(kind, [["number", "numbers"], ["date", "dates"], ["timestamp", "timestamps"]], (v) => { on("value_type", v); ctx.refreshPanel(); })),
          kind !== "number" ? field("Layout of text values (optional)", textInput(rule.date_format ?? "", (v) => on("date_format", v), { placeholder: "ISO" })) : null,
          nullHandling("A NULL value", "passes", "fails"))];
      }
      case "numeric_precision":
        return [h("div", { class: "optgrid" },
          num("precision", "for example 10", "Most digits in total, like DECIMAL(10,2). With a scale, this includes the digits after the point.", "Precision (total digits)"),
          num("scale", "for example 2", "Most digits after the decimal point.", "Scale (digits after the point)"),
          h("div", { class: "field" }, checkInput(rule.ignore_trailing_zeros !== false, (v) => on("ignore_trailing_zeros", v), "Ignore trailing zeros (12.50 counts as 12.5)")),
          nullHandling("A NULL value", "passes", "fails"))];
      case "length":
        return [h("div", { class: "optgrid" }, num("min_length", "none", null, "Shortest length"), num("max_length", "none", null, "Longest length"),
          h("div", { class: "field" }, checkInput(rule.trim === true, (v) => on("trim", v), "Ignore spaces at the start and end")),
          nullHandling("A NULL value", "passes", "fails"))];
      case "format": {
        const f = rule.format || "email";
        return [h("div", { class: "optgrid" },
          field("Format", selectInput(f, FORMATS, (v) => { on("format", v); ctx.refreshPanel(); })),
          f === "postal_code" ? field("Country", selectInput(rule.country || "any", COUNTRIES, (v) => on("country", v))) : null,
          f === "date" || f === "timestamp" ? field("Layout (optional)", textInput(rule.date_format ?? "", (v) => on("date_format", v), { placeholder: "ISO" }), "For example DD/MM/YYYY. Empty means ISO.") : null,
          nullHandling("A NULL value", "passes", "fails")),
        h("small", { class: "help" }, "Built-in formats are checked by the engine's own code, so they are fast and safe on any data.")];
      }
      case "regex":
        return [field("Regular expression", textInput(rule.pattern ?? "", (v) => on("pattern", v), { placeholder: "[A-Z]{2}[0-9]{4}", "data-role": "rule-pattern" }),
          "The whole value must match. Not allowed, because they can hang a run: back references, look-ahead and look-behind, and groups that repeat something variable such as (a+)+. At most two open-ended repeats (*, + or {n,}); values over 512 characters fail the rule."),
        h("div", { class: "optgrid" },
          field("Match", selectInput(rule.match || "full", [["full", "the whole value"], ["contains", "anywhere in the value (at most one open-ended repeat)"]], (v) => on("match", v))),
          h("div", { class: "field" }, checkInput(rule.case_sensitive !== false, (v) => on("case_sensitive", v), "Upper and lower case differ"), checkInput(rule.negate === true, (v) => on("negate", v), "The value must NOT match")),
          nullHandling("A NULL value", "passes", "fails"))];
      case "allowed_values":
        return [field("Values (one per line)", textArea((rule.values || []).join("\n"), (v) => on("values", v.split("\n").map((x) => x.replace(/\r$/, "")).filter((x) => x !== "")), 4, { "data-role": "rule-values" }),
          "Values are compared as text: 1 matches “1”."),
        h("div", { class: "optgrid" },
          h("div", { class: "field" }, checkInput(rule.case_sensitive !== false, (v) => on("case_sensitive", v), "Upper and lower case differ"), checkInput(rule.negate === true, (v) => on("negate", v), "The value must be NONE of these")),
          nullHandling("A NULL value", "passes", "fails"))];
      case "expression": {
        const box = trackFocus(textArea(rule.expression ?? "", (v) => on("expression", v), 3, { placeholder: "Start_Date <= End_Date", "data-role": "rule-expression" }));
        const cols = ctx.fields("in");
        return [field("Condition a valid record must meet", box, "Any DataFlowX expression that gives TRUE or FALSE, over one or several columns: AND, OR, NOT, IS NOT NULL, functions, $parameters."),
          cols.length ? h("div", { class: "colchips", "data-role": "rule-columns" }, cols.map((f) => h("button", { class: "chip", type: "button", title: "Insert at the cursor", on: { click: () => insertText(f) } }, f))) : null,
          h("div", { class: "optgrid" }, nullHandling("When the answer is unknown (a value is NULL)", "The record passes", "The record fails")),
          ...functionPanel(ctx)];
      }
      default: return [h("p", { class: "warn" }, `Unknown rule type ${rule.type}`)];
    }
  }

  function ruleCard(rule, i) {
    const open = OPEN.get(rule) === true;
    const fromEngine = engineFor(rule);
    const nameEl = h("span", { class: "dv-name", "data-role": "rule-title" }, rule.name || "(unnamed rule)");
    const summaryEl = h("span", { class: "dv-summary" }, ruleSummary(rule));
    const notesEl = h("div", { "data-role": "rule-notes" });
    const redrawNotes = () => notesEl.replaceChildren(...[...localProblems(rule, rules).map((p) => h("p", { class: "warn", "data-role": "rule-hint" }, p)), ...engineFor(rule).map((m) => h("p", { class: "warn", "data-role": "rule-engine" }, m))]);
    const redrawSummary = () => { summaryEl.textContent = ruleSummary(rule); redrawNotes(); };       // hints follow every edit
    const stop = (fn) => (e) => { if (e && e.stopPropagation) e.stopPropagation(); fn(e); };
    const move = (d) => { const j = i + d; if (j < 0 || j >= rules.length) return; [rules[i], rules[j]] = [rules[j], rules[i]]; t(); drawRules(); };
    const head = h("div", { class: "dv-head", "data-role": "rule-head", on: { click: () => { OPEN.set(rule, !open); drawRules(); } } },
      h("input", { type: "checkbox", checked: rule.enabled !== false, title: "Enabled", "data-role": "rule-enabled", on: { click: (e) => e.stopPropagation && e.stopPropagation(), change: (e) => { rule.enabled = e.target.checked; t(); drawRules(); } } }),
      nameEl,
      h("span", { class: "dv-cat" }, CATEGORY[rule.type] || rule.type),
      rule.mandatory === false ? h("span", { class: "dv-tag opt" }, "optional") : null,
      rule.enabled === false ? h("span", { class: "dv-tag off" }, "disabled") : null,
      h("button", { class: "x", type: "button", title: "Move up", "data-action": "rule-up", on: { click: stop(() => move(-1)) } }, "↑"),
      h("button", { class: "x", type: "button", title: "Move down", "data-action": "rule-down", on: { click: stop(() => move(1)) } }, "↓"),
      h("button", { class: "x", type: "button", title: "Duplicate", "data-action": "rule-copy", on: { click: stop(() => { const copy = JSON.parse(JSON.stringify(rule)); copy.name = blankRule(rule.type, rules).name; rules.splice(i + 1, 0, copy); OPEN.set(copy, true); t(); drawRules(); drawGroups(); }) } }, "⧉"),
      h("button", { class: "x", type: "button", title: "Delete rule", "data-action": "rule-delete", on: { click: stop(() => { rules.splice(i, 1); dropFromGroups(rule.name); t(); drawRules(); drawGroups(); }) } }, "×"),
      summaryEl);
    const card = h("div", { class: `dv-rule${rule.enabled === false ? " off" : ""}${fromEngine.length ? " bad" : ""}`, "data-role": "rule", "data-rule": rule.name }, head);
    if (open) {
      card.appendChild(h("div", { class: "dv-body" },
        h("div", { class: "optgrid" },
          field("Rule name", textInput(rule.name ?? "", (v) => { const old = rule.name; rule.name = v; if (c.invalid_groups) renameInGroups(old, v); nameEl.textContent = v || "(unnamed rule)"; t(); drawGroups(); }, { "data-role": "rule-name" })),
          field("Rule type", selectInput(rule.type, RULE_TYPES.map((r) => [r.type, `${r.category}: ${r.label}`]), (v) => { changeRuleType(rule, v); t(); drawRules(); })),
          rule.type === "expression" ? null : field("Column", fieldPicker(ctx, "in", rule.column || "", (v) => { rule.column = v; t(); redrawSummary(); }, "choose a column"), "The incoming column this rule checks."),
          h("div", { class: "field" }, checkInput(rule.mandatory !== false, (v) => { rule.mandatory = v; t(); drawRules(); }, "Mandatory rule"),
            h("small", { class: "help" }, "An optional rule that fails only adds a warning, unless the node is set to treat any failed rule as invalid."))),
        ...ruleFields(rule, redrawSummary),
        h("details", { class: "advanced" }, h("summary", {}, "Description, error message and data protection"),
          field("Description (optional)", textInput(rule.description ?? "", (v) => { rule.description = v; t(); }, { "data-role": "rule-description" })),
          field("Error message (optional)", textArea(rule.message ?? "", (v) => { rule.message = v; t(); }, 2, { placeholder: "{column} must be a valid email address", "data-role": "rule-message" }),
            "Placeholders: {column} {rule} {expected} {reason} {value}. {value} shows the offending value only when the node is set to show values (below) and this rule is not sensitive."),
          h("div", { class: "field" }, checkInput(rule.sensitive === true, (v) => { rule.sensitive = v; t(); }, "Sensitive: never show this rule's value in messages or details")))));
    }
    redrawNotes();
    card.appendChild(notesEl);
    return card;
  }

  function drawRules() {
    rulesBox.replaceChildren(...(rules.length ? rules.map(ruleCard) : [h("p", { class: "help", "data-role": "no-rules" }, "No validation rules yet. Add the first one below.")]));
  }

  let newType = "data_type";
  const addBar = h("div", { class: "dv-add" },
    selectInput(newType, RULE_TYPES.map((r) => [r.type, `${r.category}: ${r.label}`]), (v) => { newType = v; }),
    h("button", { class: "add", type: "button", "data-action": "add-rule", on: { click: () => { const r = blankRule(newType, rules); rules.push(r); OPEN.set(r, true); t(); drawRules(); drawGroups(); } } }, "+ add rule"));

  // ---------------------------------------------------------------------------------- invalid records
  function drawGroups() {
    if (c.invalid_when !== "combination") { groupsBox.replaceChildren(); return; }
    if (!Array.isArray(c.invalid_groups)) c.invalid_groups = [];
    const names = rules.map((r) => r.name).filter(Boolean);
    groupsBox.replaceChildren(
      ...c.invalid_groups.map((g, gi) => h("div", { class: "dv-group", "data-role": "dv-group" },
        h("span", { class: "help" }, "all of:"),
        ...names.map((n) => h("button", { class: `chip${g.includes(n) ? " on" : ""}`, type: "button", "data-rule-chip": n, "aria-pressed": g.includes(n) ? "true" : "false",
          on: { click: () => { c.invalid_groups[gi] = g.includes(n) ? g.filter((x) => x !== n) : [...g, n]; t(); drawGroups(); } } }, n)),
        h("button", { class: "x", type: "button", title: "Remove this combination", on: { click: () => { c.invalid_groups.splice(gi, 1); t(); drawGroups(); } } }, "×"))),
      h("button", { class: "add", type: "button", "data-action": "add-group", on: { click: () => { c.invalid_groups.push([]); t(); drawGroups(); } } }, "+ add combination"),
      ...(c.invalid_groups.some((g) => !g.length) ? [h("p", { class: "warn" }, "An empty combination is ignored: choose at least one rule in it.")] : []));
  }

  const handling = c.invalid_rows || "route", linked = ctx.outLinks ? ctx.outLinks("invalid") : 0;
  const when = c.invalid_when || "any_mandatory";

  // ---------------------------------------------------------------------------------- validation columns
  const policy = c.actual_value || "none";
  const columnRows = VALIDATION_COLUMNS.map((col) => {
    const on = typeof c.metadata[col.key] === "string" && c.metadata[col.key] !== "";
    return h("div", { class: "row", "data-role": "meta-row", "data-key": col.key },
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: on, "data-role": "meta-check", on: { change: (e) => { if (e.target.checked) c.metadata[col.key] = c.metadata[col.key] || col.name; else delete c.metadata[col.key]; t(); ctx.refreshPanel(); } } }), col.label),
      on ? textInput(c.metadata[col.key], (v) => { c.metadata[col.key] = v; t(); }, { placeholder: col.name, "data-role": "meta-name" }) : null);
  });

  drawRules();
  drawGroups();
  return [
    field("Validation rules", h("div", {}, rulesBox, addBar), "Every enabled rule is checked for every record, so the failure details are complete. Click a rule to edit it."),
    h("div", { class: "optgrid" },
      field("A record is invalid when", selectInput(when, INVALID_WHEN, (v) => { c.invalid_when = v; if (v !== "combination") delete c.invalid_groups; t(); ctx.refreshPanel(); }), INVALID_WHEN_HELP[when]),
      field("Invalid records", selectInput(handling, INVALID_ROWS, (v) => { c.invalid_rows = v; if (v === "flag") delete c.valid_metadata; t(); ctx.refreshPanel(); }), INVALID_ROWS_HELP[handling])),
    groupsBox,
    handling === "route" && !linked ? h("p", { class: "warn", "data-role": "route-unlinked" }, "The “invalid” output is not linked yet: link it to a node, or choose another option for invalid records.") : null,
    handling !== "route" && linked ? h("p", { class: "warn", "data-role": "route-ignored" }, "The “invalid” output is linked but invalid records are not sent there. Choose “Send to the invalid output”.") : null,
    h("details", { class: "advanced", open: true }, h("summary", {}, "Validation columns added to invalid records"),
      h("div", { class: "dv-cols", "data-role": "meta-columns" }, ...columnRows),
      handling === "flag" ? h("p", { class: "help" }, "Every record carries these columns in flag mode.")
        : h("div", { class: "field" }, checkInput(c.valid_metadata === true, (v) => { c.valid_metadata = v; t(); ctx.refreshPanel(); }, "Add the same columns to valid records too (VALID, or WARNING with the optional rules that failed)")),
      field("Show offending values", selectInput(policy, [["none", "Never (recommended)"], ["masked", "Masked (j*****e)"], ["full", "Full value, cut at 100 characters"]], (v) => { c.actual_value = v; if (v === "none") delete c.metadata.actual_values; t(); ctx.refreshPanel(); }),
        "By default no message, detail or log line contains a data value. Records themselves always keep their original values. A rule can opt out individually (Sensitive).")),
    lastRunStats(ctx, node),
  ].filter(Boolean);
}
