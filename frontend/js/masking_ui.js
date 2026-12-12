// M35: the Masking transformation's properties panel.
// Cards, in the order of the milestone brief: A General, B Input columns, C Masking rules, D Output columns, E Advanced settings, then the list of
// problems and the last run's statistics. Same card look and the same hooks as the Rank / Transaction Control panels (lkp-card, lkp-field, lkp-table):
// ctx.touch (marks the mapping changed and asks the engine to re-check), ctx.fields("in"), ctx.onFields, ctx.incomingTypes, ctx.engineMessages,
// ctx.lastStats, ctx.idInput. Only the settings that belong to the chosen technique are shown. Masking is IRREVERSIBLE: the panel never calls it encryption.
// Imported by forms.js; it must not import forms.js.
import { h } from "./ui.js";
import { icon } from "./components.js";
import * as L from "./masking_logic.js";

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title)), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const iconBtn = (ic, title, action, onClick, disabled = false) => h("button", { class: "lkp-iconbtn", type: "button", title, "aria-label": title, "data-action": action, disabled, on: { click: onClick } }, icon(ic, 14));
const checkEl = (checked, onChange, attrs = {}) => h("input", { type: "checkbox", checked: !!checked, ...attrs, on: { change: (e) => onChange(e.target.checked) } });

export function maskingProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  const d = L.maskingDefaults();
  if (!Array.isArray(c.rules)) c.rules = [];
  for (const k of Object.keys(d)) if (c[k] === undefined) c[k] = d[k];
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const changed = () => { t(); refresh(); };                        // text boxes call this: everything except the rule list (it would lose the focus) is redrawn
  let redrawRules = () => {};
  const structural = () => { t(); refresh(); redrawRules(); };      // adding, removing, or changing a technique redraws the rules too

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("msk-general", "masking-general-card", "General", "mask", [
    labelled("Transformation name", idControl, { role: "masking-name", hint: "Appears in logs and run results." }),
    labelled("Transformation type", h("input", { type: "text", value: "Masking", disabled: true, "data-role": "masking-type" }), { role: "masking-type-field" }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "masking-description", placeholder: "What this masking protects (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
    h("p", { class: "msk-note", "data-role": "masking-security-note" }, icon("shield", 14),
      h("span", {}, "This is irreversible masking, not encryption: the original value cannot be recovered from the result. Character replacement, partial and random masking only obscure data; values that keep a prefix, a suffix or the original format still reveal that part.")),
  ]);

  // ================================================================ B Input columns
  const inputsBody = h("div", { class: "msk-inputs", "data-role": "masking-inputs" });
  const ruleFor = (col) => c.rules.find((r) => r && r.column === col);
  const drawInputs = () => {
    const have = incoming(), dt = types();
    fill(inputsBody, have.length
      ? h("div", { class: "lkp-table" },
        h("div", { class: "lkp-thead msk-itr" }, ["Mask", "Column", "Datatype", "Masking"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody msk-inputlist" }, have.map((f) => {
          const r = ruleFor(f), on = !!r && r.enabled !== false;
          return h("div", { class: `lkp-tr msk-itr${on ? " is-masked" : ""}`, "data-role": "masking-input-row", "data-column": f },
            h("div", { class: "lkp-td" }, checkEl(on, (v) => {
              if (!r) c.rules.push(L.newRule(f, dt[f] || null)); else r.enabled = v;
              structural();
              drawInputs();
            }, { "data-role": "masking-input-toggle", "aria-label": `Mask ${f}` })),
            h("div", { class: "lkp-td mono", title: f }, f), h("div", { class: "lkp-td mono", "data-role": "masking-input-type" }, dt[f] || "—"),
            h("div", { class: "lkp-td", "data-role": "masking-input-status" }, !r ? "Not masked" : r.enabled === false ? "Disabled" : `Enabled · ${L.TECHNIQUE_NAMES[r.technique] || "choose a technique"}`));
        })))
      : h("div", { class: "lkp-none", "data-role": "masking-no-fields" }, "Connect this node's input to see the incoming columns."));
  };
  drawInputs();
  refreshers.push(drawInputs);
  const inputs = card("msk-input-cols", "masking-inputs-card", "Input columns", "layers", [inputsBody,
    h("small", { class: "lkp-hint" }, "Tick a column to give it a masking rule. Columns without a rule pass through unchanged.")]);

  // ================================================================ C Masking rules
  const rulesBody = h("div", { class: "msk-rules", "data-role": "masking-rules" });
  const messages = h("ul", { class: "lkp-problems msk-messages", "data-role": "masking-messages" });
  const status = h("span", { class: "tc-status msk-status", "data-role": "masking-status" });

  const problems = () => {
    const own = L.localProblems(c, incoming(), types());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const dup = (m) => own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 28)) || m.toLowerCase().includes(o.toLowerCase().slice(0, 28)));
    return [...new Set([...own, ...engine.filter((m) => !dup(m))])];
  };
  const drawChecks = () => {
    const all = problems(), on = c.rules.filter((r) => r && r.column && r.enabled !== false).length;
    status.className = `tc-status msk-status ${all.length ? "bad" : "ok"}`;
    status.setAttribute("data-state", all.length ? (on ? "invalid" : "empty") : "valid");
    status.textContent = all.length ? `${all.length} problem${all.length === 1 ? "" : "s"}` : `${on} rule${on === 1 ? "" : "s"} enabled · configuration is valid`;
    fill(messages, all.map((m) => h("li", {}, m)));
    messages.hidden = all.length === 0;
  };
  refreshers.push(drawChecks);

  /** The fields that belong to one technique (a rule, a branch or the 'otherwise' rule). `s` is the settings object, `type` the column's datatype. */
  const settingsFields = (s, technique, type, role) => {
    const R = (x) => `${role}-${x}`;
    const num = (key, label, extra = {}) => labelled(label, textEl(s[key] ?? "", (v) => { s[key] = v; changed(); }, { "data-role": R(key), inputmode: "numeric", ...extra.attrs }), { role: R(`${key}-field`), hint: extra.hint, cls: "msk-narrow" });
    const charField = () => labelled("Masking character", textEl(s.char ?? L.DEFAULT_CHAR, (v) => { s.char = v; changed(); }, { "data-role": R("char"), maxlength: 1, placeholder: "X", size: 2 }), { role: R("char-field"), hint: "X, *, # …", cls: "msk-narrow" });
    const dateLike = type === "date" || type === "timestamp";
    const numeric = type === "integer" || type === "decimal" || type === "float";
    switch (technique) {
      case "full": return [charField(),
        labelled("Length", selectEl(s.length_mode || "same", L.FULL_LENGTH_MODES, (v) => { s.length_mode = v; if (v !== "fixed") delete s.fixed_length; changed(); redrawRules(); }, { "data-role": R("length_mode") }), { role: R("length_mode-field") }),
        s.length_mode === "fixed" ? num("fixed_length", "Fixed length", { hint: "1 to 1000" }) : null];
      case "partial": return [charField(), num("keep_prefix", "Retain prefix", { hint: "characters kept at the beginning" }), num("keep_suffix", "Retain suffix", { hint: "characters kept at the end" })];
      case "char_replace": return [charField(),
        labelled("Replace", selectEl(s.target || "letters", L.TARGETS, (v) => { s.target = v; if (v !== "listed" && v !== "except_listed") delete s.chars; changed(); redrawRules(); }, { "data-role": R("target") }), { role: R("target-field") }),
        s.target === "listed" || s.target === "except_listed" ? labelled("Characters", textEl(s.chars ?? "", (v) => { s.chars = v; changed(); }, { "data-role": R("chars"), placeholder: "-/ ." }), { role: R("chars-field"), hint: s.target === "listed" ? "These characters are replaced." : "These characters stay; all others are replaced." }) : null];
      case "random":
        if (dateLike) return [labelled("Earliest date", textEl(s.min_date ?? "", (v) => { s.min_date = v; changed(); }, { "data-role": R("min_date"), placeholder: "1950-01-01" }), { role: R("min_date-field"), cls: "msk-narrow" }),
          labelled("Latest date", textEl(s.max_date ?? "", (v) => { s.max_date = v; changed(); }, { "data-role": R("max_date"), placeholder: "2005-12-31" }), { role: R("max_date-field"), cls: "msk-narrow" })];
        if (type === "boolean") return [h("small", { class: "lkp-hint" }, "Each value becomes true or false at random.")];
        if (numeric) return [num("min", "Minimum", { hint: "empty: same number of digits as the original", attrs: { placeholder: "auto" } }), num("max", "Maximum", { attrs: { placeholder: "auto" } }),
          type === "integer" ? null : num("scale", "Decimals", { hint: "empty: as the original", attrs: { placeholder: "auto" } })];
        return [labelled("Character set", selectEl(s.charset || "alphanumeric", L.CHARSETS, (v) => { s.charset = v; if (v !== "custom") delete s.custom_chars; changed(); redrawRules(); }, { "data-role": R("charset") }), { role: R("charset-field") }),
          s.charset === "custom" ? labelled("Custom characters", textEl(s.custom_chars ?? "", (v) => { s.custom_chars = v; changed(); }, { "data-role": R("custom_chars"), placeholder: "ABC123" }), { role: R("custom_chars-field"), hint: "1 to 256 characters" }) : null,
          labelled("Length", selectEl(s.length_mode || "same", L.LENGTH_MODES, (v) => { s.length_mode = v; if (v !== "fixed") delete s.fixed_length; if (v !== "range") { delete s.min_length; delete s.max_length; } changed(); redrawRules(); }, { "data-role": R("length_mode") }), { role: R("length_mode-field") }),
          s.length_mode === "fixed" ? num("fixed_length", "Fixed length") : null,
          s.length_mode === "range" ? [num("min_length", "Minimum length"), num("max_length", "Maximum length")] : null];
      case "constant": return [labelled("Replacement value", textEl(s.value ?? "", (v) => { s.value = v; changed(); }, { "data-role": R("value"), placeholder: type === "date" ? "1900-01-01" : numeric ? "0" : "REDACTED" }), { role: R("value-field"), hint: `Must be a valid ${type && type !== "auto" ? type : "value for the output datatype"}.` })];
      case "null": return [h("small", { class: "lkp-hint" }, "The value becomes NULL. Nothing to configure.")];
      case "format_preserving": {
        const fmt = s.format || "auto", eff = fmt === "auto" ? (dateLike ? "date" : numeric ? "numeric" : "alphanumeric") : fmt;
        return [labelled("Format", selectEl(fmt, L.FORMATS, (v) => { s.format = v; for (const k of ["email_domain", "keep_domain", "date_format", "max_shift_days", "keep_prefix", "keep_suffix"]) delete s[k]; changed(); redrawRules(); }, { "data-role": R("format") }), { role: R("format-field") }),
          eff === "email" ? [labelled("Email domain", textEl(s.email_domain ?? "", (v) => { s.email_domain = v; changed(); }, { "data-role": R("email_domain"), placeholder: "example.com", disabled: s.keep_domain === true }), { role: R("email_domain-field") }),
            labelled("Keep the original domain", checkEl(s.keep_domain === true, (v) => { s.keep_domain = v; changed(); redrawRules(); }, { "data-role": R("keep_domain") }), { role: R("keep_domain-field"), cls: "msk-check" })] : null,
          eff === "date" ? [type === "date" || type === "timestamp" ? null : labelled("Date format", selectEl(s.date_format || "%Y-%m-%d", L.DATE_FORMATS, (v) => { s.date_format = v; changed(); }, { "data-role": R("date_format") }), { role: R("date_format-field"), hint: "How the text is written." }),
            num("max_shift_days", "Maximum shift (days)", { hint: "default 365", attrs: { placeholder: "365" } })] : null,
          eff === "phone" || eff === "numeric" || eff === "alphanumeric" ? [num("keep_prefix", "Retain prefix", { hint: "letters / digits kept at the beginning" }), num("keep_suffix", "Retain suffix", { hint: "letters / digits kept at the end" })] : null];
      }
      default: return [];
    }
  };

  /** One technique picker + its fields, for the 'otherwise' rule and for each branch of a conditional rule. */
  const techniquePicker = (s, type, role, onTechnique, { allowKeep = false } = {}) => {
    const options = allowKeep ? [["keep", "Keep the original value"], ...L.BASE_TECHNIQUES] : L.BASE_TECHNIQUES;
    return selectEl(s.technique || (allowKeep ? "keep" : "partial"), options, (v) => onTechnique(v), { "data-role": `${role}-technique` });
  };
  const resetSettings = (s, technique, type) => { for (const k of L.ALL_SETTINGS) delete s[k]; s.technique = technique; Object.assign(s, L.defaultsFor(technique, type)); };

  const drawRules = () => {
    const have = incoming(), dt = types();
    const colSelect = (r) => {
      const taken = new Set(c.rules.filter((x) => x !== r).map((x) => x.column));
      const opts = [["", "(choose a column)"], ...have.filter((f) => !taken.has(f) || f === r.column).map((f) => [f, f])];
      if (r.column && have.length && !have.includes(r.column)) opts.push([r.column, `${r.column} (not available)`]);
      return have.length || !r.column ? selectEl(r.column || "", opts, (v) => { r.column = v; structural(); drawInputs(); }, { "data-role": "masking-column" })
        : textEl(r.column, (v) => { r.column = v; changed(); }, { "data-role": "masking-column", placeholder: "column" });
    };
    const rows = c.rules.map((r, i) => {
      const type = dt[r.column] || null, tag = `masking-rule-${i}`;
      const outType = L.effectiveType(r, type);
      const body = [];
      if (r.technique === "conditional") {
        if (!Array.isArray(r.branches)) r.branches = [];
        r.branches.forEach((b, j) => {
          body.push(h("div", { class: "msk-branch", "data-role": "masking-branch", "data-branch": String(j) },
            h("div", { class: "msk-branch-head" }, h("strong", {}, `When`), labelled("Condition", textEl(b.condition ?? "", (v) => { b.condition = v; changed(); }, { "data-role": "masking-branch-condition", placeholder: "COUNTRY = 'India'", spellcheck: "false" }), { cls: "msk-grow" }),
              labelled("Apply", techniquePicker(b, outType, "masking-branch", (v) => { resetSettings(b, v, outType); structural(); }), { cls: "msk-narrow" }),
              iconBtn("trash", "Remove this branch", "masking-branch-remove", () => { r.branches.splice(j, 1); structural(); })),
            h("div", { class: "msk-fields" }, settingsFields(b, b.technique, outType, "masking-branch"))));
        });
        body.push(h("div", { class: "lkp-actions" }, h("button", { class: "btn small lkp-btn", type: "button", "data-action": "masking-branch-add", on: { click: () => { r.branches.push(L.newBranch(outType)); structural(); } } }, icon("plus", 14), "Add branch")));
        if (!r.otherwise || typeof r.otherwise !== "object") r.otherwise = { technique: "keep" };
        body.push(h("div", { class: "msk-branch msk-otherwise", "data-role": "masking-otherwise" },
          h("div", { class: "msk-branch-head" }, h("strong", {}, "Otherwise"), labelled("Apply", techniquePicker(r.otherwise, outType, "masking-otherwise", (v) => { if (v === "keep") r.otherwise = { technique: "keep" }; else resetSettings(r.otherwise, v, outType); structural(); }, { allowKeep: true }), { cls: "msk-narrow" })),
          r.otherwise.technique && r.otherwise.technique !== "keep" ? h("div", { class: "msk-fields" }, settingsFields(r.otherwise, r.otherwise.technique, outType, "masking-otherwise"))
            : h("small", { class: "lkp-hint" }, "Rows that match no branch keep their original value. Choose a technique to mask them as well.")));
      } else {
        body.push(h("div", { class: "msk-fields" }, settingsFields(r, r.technique, outType, "masking-rule"),
          labelled("Conditional expression", textEl(r.condition ?? "", (v) => { r.condition = v; changed(); }, { "data-role": "masking-condition", placeholder: "optional, e.g. COUNTRY = 'India'", spellcheck: "false" }),
            { role: "masking-condition-field", hint: "Mask only the rows where this is true; other rows keep their value.", cls: "msk-grow" })));
      }
      return h("div", { class: `msk-rule${r.enabled === false ? " is-off" : ""}`, "data-role": "masking-rule", "data-rule": String(i), "data-column": r.column || "" },
        h("div", { class: "msk-main" },
          h("div", { class: "msk-cell msk-on" }, checkEl(r.enabled !== false, (v) => { r.enabled = v; structural(); drawInputs(); }, { "data-role": "masking-enabled", "aria-label": "Masking enabled" })),
          h("div", { class: "msk-cell" }, colSelect(r)),
          h("div", { class: "msk-cell mono", "data-role": "masking-datatype", title: "Original datatype" }, type || "—"),
          h("div", { class: "msk-cell" }, selectEl(r.technique || "full", L.TECHNIQUES, (v) => {
            const keep = { column: r.column, enabled: r.enabled, output: r.output, output_type: r.output_type };
            const condition = r.technique !== "conditional" && v !== "conditional" ? r.condition : undefined;
            for (const k of Object.keys(r)) delete r[k];
            Object.assign(r, keep, { technique: v });
            if (condition) r.condition = condition;
            if (v === "conditional") Object.assign(r, { branches: [L.newBranch(outType)], otherwise: { technique: "keep" } });
            else Object.assign(r, L.defaultsFor(v, type));
            structural();
          }, { "data-role": "masking-technique" })),
          h("div", { class: "msk-cell" }, textEl(r.output ?? "", (v) => { r.output = v; changed(); }, { "data-role": "masking-output", placeholder: r.column || "output column", "aria-label": "Output column" })),
          h("div", { class: "msk-cell" }, selectEl(r.output_type || "auto", L.OUTPUT_TYPES, (v) => { r.output_type = v; structural(); }, { "data-role": "masking-output-type", title: outType ? `Resulting datatype: ${outType}` : "Datatype decided by the data" })),
          h("div", { class: "msk-cell msk-act" }, iconBtn("trash", "Remove this rule", "masking-remove", () => { c.rules.splice(i, 1); structural(); drawInputs(); }))),
        h("small", { class: "lkp-hint msk-help" }, L.TECHNIQUE_HELP[r.technique] || ""),
        ...body);
    });
    fill(rulesBody,
      h("div", { class: "msk-table" },
        h("div", { class: "lkp-thead msk-main msk-head" }, ["On", "Column", "Datatype", "Technique", "Output column", "Output type", ""].map((x) => h("div", { class: "lkp-th" }, x))),
        rows.length ? rows : h("div", { class: "lkp-none", "data-role": "masking-no-rules" }, "No masking rule yet. Add one, or tick a column under Input columns.")),
      h("div", { class: "lkp-actions" }, h("button", { class: "btn small lkp-btn", type: "button", "data-action": "masking-add", on: { click: () => {
        const used = new Set(c.rules.map((r) => r.column)), first = incoming().find((f) => !used.has(f)) || "";
        c.rules.push(L.newRule(first, types()[first] || null)); structural(); drawInputs();
      } } }, icon("plus", 14), "Add masking rule")));
  };
  redrawRules = drawRules;
  drawRules();
  const rules = card("msk-rules-card", "masking-rules-card", "Masking rules", "mask", [
    h("div", { class: "tc-statusline" }, status), messages, rulesBody]);

  // ================================================================ D Output columns
  const outBody = h("div", { class: "msk-outputs", "data-role": "masking-outputs" });
  const drawOutputs = () => {
    const cols = L.outputColumns(incoming(), types(), c);
    const label = { masked: "Masked (replaces the original)", new: "Masked (new column)", kept: "Original kept", passed: "Unchanged" };
    fill(outBody, cols.length
      ? h("div", { class: "lkp-table" },
        h("div", { class: "lkp-thead msk-otr" }, ["Output column", "Datatype", "From", "Status"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody msk-outlist" }, cols.map((o) => h("div", { class: `lkp-tr msk-otr is-${o.status}`, "data-role": "masking-output-row", "data-column": o.name, "data-status": o.status },
          h("div", { class: "lkp-td mono", title: o.name }, o.name), h("div", { class: "lkp-td mono" }, o.type || "—"), h("div", { class: "lkp-td mono", title: o.source }, o.source), h("div", { class: "lkp-td" }, label[o.status])))))
      : h("div", { class: "lkp-none" }, "Connect this node's input to see its output columns."));
  };
  drawOutputs();
  refreshers.push(drawOutputs);
  const keepNote = h("small", { class: "msk-warn", "data-role": "masking-keep-warning", hidden: c.keep_original !== true }, "The original, unmasked columns stay in the data flow and reach every transformation and target after this one.");
  const outputs = card("msk-output-cols", "masking-outputs-card", "Output columns", "key", [outBody,
    labelled("Keep the original columns when a rule writes to a new output column", checkEl(c.keep_original === true, (v) => { c.keep_original = v; keepNote.hidden = !v; changed(); }, { "data-role": "masking-keep-original" }), { role: "masking-keep-original-field", cls: "msk-check", hint: "Off (recommended): the original column is replaced by the masked one, so the sensitive value does not travel downstream." }),
    keepNote,
    h("small", { class: "lkp-hint" }, "A rule without an output name replaces its column in place. Downstream steps receive exactly the columns listed here, with these datatypes.")]);

  // ================================================================ E Advanced settings
  const deterministicBox = h("div", { class: "msk-det", "data-role": "masking-deterministic-box" });
  const drawAdvanced = () => fill(deterministicBox, c.mode === "deterministic" ? [
    labelled("Key reference", textEl(c.key_ref ?? "", (v) => { c.key_ref = v; changed(); }, { "data-role": "masking-key-ref", placeholder: "env:DFX_SECRET_MASKING_KEY", spellcheck: "false", autocomplete: "off" }), { role: "masking-key-ref-field", hint: "A reference to a secret held in the server's environment (at least 16 characters). The secret itself is never typed or stored here." }),
    h("small", { class: "msk-warn" }, "Deterministic masking is keyed pseudonymization, not encryption. The same value and key always give the same result, so whoever has the key can recreate and compare values. Different values can collide.")]
    : h("small", { class: "lkp-hint" }, "Non-deterministic masking uses the operating system's secure random generator: results change on every run and cannot be repeated. A fixed random seed is deliberately not offered, because a seeded generator is predictable; use deterministic mode for repeatable results."));
  drawAdvanced();
  const sel = (key, options, role, label, hint) => labelled(label, selectEl(c[key], options, (v) => { c[key] = v; changed(); }, { "data-role": role }), { role: `${role}-field`, hint });
  const advanced = card("msk-advanced", "masking-advanced-card", "Advanced settings", "sliders", [
    labelled("Masking mode", selectEl(c.mode, L.MODES, (v) => { c.mode = v; if (v !== "deterministic") delete c.key_ref; changed(); drawAdvanced(); }, { "data-role": "masking-mode" }), { role: "masking-mode-field" }),
    deterministicBox,
    h("div", { class: "msk-two" },
      sel("null_handling", L.NULL_MODES, "masking-null-handling", "NULL values", "Masking NULL only changes the techniques that need no input (constant, random, NULL, fixed-length full)."),
      sel("empty_handling", L.EMPTY_MODES, "masking-empty-handling", "Empty text")),
    h("div", { class: "msk-two" },
      sel("unknown_condition", L.UNKNOWN_MODES, "masking-unknown-condition", "Condition that is unknown (NULL)", "Applies to the conditions of the rules above."),
      sel("on_error", L.ERROR_MODES, "masking-on-error", "A value cannot be masked", "For example text that is not an email or not a date in the chosen format. The original value is never passed on.")),
    labelled("Case sensitive character lists", checkEl(c.case_sensitive !== false, (v) => { if (v) delete c.case_sensitive; else c.case_sensitive = false; changed(); }, { "data-role": "masking-case-sensitive" }), { role: "masking-case-sensitive-field", cls: "msk-check", hint: "Only used by character replacement with a list of characters." }),
  ]);

  // ================================================================ last run
  const stats = h("div", { class: "tc-stats", "data-role": "masking-stats" });
  const drawStats = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, dd = st && st.details;
    fill(stats, dd && dd.masked_values !== undefined ? h("small", { class: "lkp-hint" },
      `Last run: ${dd.masked_values} values masked · ${dd.kept_values} kept · ${dd.mask_errors} could not be masked${st.rejected ? ` · ${st.rejected} rows rejected` : ""} · ${dd.mode}. Original values are never written to the log.`) : null);
  };
  drawStats();
  refreshers.push(drawStats);

  // the incoming columns can change under the panel (a link is made, an upstream node is edited): redraw what depends on them
  drawChecks();
  let seen = JSON.stringify([incoming(), types()]);
  if (ctx.onFields) ctx.onFields(() => {
    refresh();
    const now = JSON.stringify([incoming(), types()]);
    if (now !== seen) { seen = now; drawRules(); }       // redrawing while someone types would take the focus away: only when the columns really changed
  });
  return h("div", { class: "msk", "data-role": "masking-panel" }, general, inputs, rules, outputs, advanced, stats);
}
