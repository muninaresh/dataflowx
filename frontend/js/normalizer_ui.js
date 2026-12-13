// M36: the Normalizer transformation's properties panel.
// Cards: A General, B Input columns (what arrives, what is carried over), C Repeating groups (one block per group with its columns and occurrence
// numbers), D Output columns (the schema the engine will produce), E Processing options, then the list of problems and the last run's statistics.
// Same card look and hooks as the Rank / Masking panels (lkp-card, lkp-field, lkp-table): ctx.touch, ctx.fields("in"), ctx.onFields, ctx.incomingTypes,
// ctx.engineMessages, ctx.lastStats, ctx.idInput. The sample rows and the number of output rows come from the existing Data Preview (the node's
// preview runs the same engine operator, so preview and run give the same rows). Imported by forms.js; it must not import forms.js.
import { h } from "./ui.js";
import { icon } from "./components.js";
import * as L from "./normalizer_logic.js";

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title)), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const iconBtn = (ic, title, action, onClick, disabled = false) => h("button", { class: "lkp-iconbtn", type: "button", title, "aria-label": title, "data-action": action, disabled, on: { click: onClick } }, icon(ic, 14));
const checkEl = (checked, onChange, attrs = {}) => h("input", { type: "checkbox", checked: !!checked, ...attrs, on: { change: (e) => onChange(e.target.checked) } });

export function normalizerProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  const d = L.normalizerDefaults();
  if (!Array.isArray(c.groups)) c.groups = [];
  for (const k of Object.keys(d)) if (c[k] === undefined) c[k] = d[k];
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const changed = () => { t(); refresh(); };                       // text boxes call this: everything except the group list (it would lose the focus) is redrawn
  let redrawGroups = () => {};
  const structural = () => { t(); redrawGroups(); refresh(); };    // adding / removing / choosing redraws the group list too

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("nrm-general", "normalizer-general-card", "General", "normalize", [
    labelled("Transformation name", idControl, { role: "normalizer-name", hint: "Appears in logs and run results." }),
    labelled("Transformation type", h("input", { type: "text", value: "Normalizer", disabled: true, "data-role": "normalizer-type" }), { hint: "Switching a transformation off is not supported by the engine: remove the node or its links instead." }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "normalizer-description", placeholder: "What this normalization is for (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
  ]);

  // ================================================================ B Input columns
  const inBody = h("div", { class: "nrm-in" });
  const drawInput = () => {
    const have = incoming(), dt = types();
    const repeating = new Map(L.activeGroups(c).flatMap((g) => g.cols.map((x) => [x.column, g.name])));
    const kept = L.keptFields(c, have);
    const keepAll = !Array.isArray(c.keep);
    const rows = have.map((f) => {
      const rep = repeating.get(f);
      const role = rep ? `repeating (${rep})` : kept.includes(f) ? "carried over" : "dropped";
      return h("div", { class: `lkp-tr nrm-itr${rep ? " is-rep" : ""}`, "data-role": "normalizer-input-row", "data-column": f },
        h("div", { class: "lkp-td lkp-check" }, rep ? h("span", { class: "nrm-tag" }, "↻") : checkEl(kept.includes(f), (v) => {
          const list = keepAll ? have.filter((x) => !repeating.has(x)) : [...c.keep];
          const next = v ? [...new Set([...list, f])] : list.filter((x) => x !== f);
          c.keep = have.filter((x) => next.includes(x));
          if (c.keep.length === have.filter((x) => !repeating.has(x)).length) delete c.keep;
          changed();
        }, { "data-role": "normalizer-keep", title: "Carry this field over to every output row" })),
        h("div", { class: "lkp-td mono", title: f }, f), h("div", { class: "lkp-td mono" }, dt[f] || "—"), h("div", { class: "lkp-td nrm-role" }, role));
    });
    fill(inBody,
      h("div", { class: "lkp-table nrm-table" },
        h("div", { class: "lkp-thead nrm-itr" }, ["Keep", "Input field", "Datatype", "Use"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody nrm-inlist" }, rows.length ? rows : h("div", { class: "lkp-none" }, "Connect this node's input to see its fields."))),
      h("small", { class: "lkp-hint" }, "Fields that are not repeating columns are carried over to every output row of their record. Untick a field to leave it out."));
  };
  drawInput();
  refreshers.push(drawInput);
  const input = card("nrm-input", "normalizer-input-card", "Input fields", "layers", inBody);

  // ================================================================ C Repeating groups
  const groupsBody = h("div", { class: "nrm-groups", "data-role": "normalizer-groups" });
  redrawGroups = () => {
    const have = incoming(), dt = types();
    const usedBy = new Map(c.groups.flatMap((g) => (g.columns || []).map((x) => [typeof x === "string" ? x : x.column, g.name])));
    const aligned = L.isAligned(c);
    const blocks = c.groups.map((g, gi) => {
      if (!Array.isArray(g.columns)) g.columns = [];
      const cols = g.columns;
      const colRow = (x, i) => {
        const free = have.filter((f) => f === x.column || !usedBy.has(f));
        const opts = [["", "(choose a column)"], ...free.map((f) => [f, f])];
        if (x.column && have.length && !have.includes(x.column)) opts.push([x.column, `${x.column} (not available)`]);
        const bad = x.column && have.length && !have.includes(x.column) && c.missing_columns !== "ignore";
        const move = (d) => { const j = i + d; if (j < 0 || j >= cols.length) return; [cols[i], cols[j]] = [cols[j], cols[i]]; structural(); };
        return h("div", { class: `lkp-tr nrm-ctr${x.enabled === false ? " off" : ""}${bad ? " has-problem" : ""}`, "data-role": "normalizer-column-row" },
          h("div", { class: "lkp-td lkp-check" }, checkEl(x.enabled !== false, (v) => { x.enabled = v; structural(); }, { "data-role": "normalizer-column-enabled", title: "Use this column" })),
          h("div", { class: "lkp-td" }, have.length || !x.column ? selectEl(x.column || "", opts, (v) => { x.column = v; structural(); }, { "data-role": "normalizer-column" })
            : textEl(x.column, (v) => { x.column = v; t(); }, { "data-role": "normalizer-column", placeholder: "input column" })),
          h("div", { class: "lkp-td mono", "data-role": "normalizer-column-type" }, x.column && dt[x.column] ? dt[x.column] : "—"),
          h("div", { class: "lkp-td" }, textEl(x.occurrence ?? "", (v) => { x.occurrence = v === "" ? undefined : v; changed(); }, { "data-role": "normalizer-occurrence", inputmode: "numeric", placeholder: String(i + 1), title: "Occurrence number of this column inside the group" })),
          h("div", { class: "lkp-td lkp-act nrm-acts" },
            iconBtn("chevronUp", "Move up", "normalizer-column-up", () => move(-1), i === 0), iconBtn("chevronDown", "Move down", "normalizer-column-down", () => move(1), i === cols.length - 1),
            iconBtn("trash", "Remove column", "normalizer-column-remove", () => { cols.splice(i, 1); structural(); })));
      };
      const free = have.filter((f) => !usedBy.has(f));
      return h("div", { class: `nrm-group${g.enabled === false ? " off" : ""}`, "data-role": "normalizer-group", "data-group": g.name },
        h("div", { class: "nrm-ghead" },
          h("div", { class: "lkp-check" }, checkEl(g.enabled !== false, (v) => { g.enabled = v; structural(); }, { "data-role": "normalizer-group-enabled", title: "Use this group" })),
          labelled("Group name", textEl(g.name ?? "", (v) => { g.name = v; changed(); }, { "data-role": "normalizer-group-name", placeholder: "e.g. PHONE" })),
          labelled("Output field", textEl(g.output ?? "", (v) => { g.output = v; changed(); }, { "data-role": "normalizer-group-output", placeholder: g.name || "output field" })),
          labelled("Output datatype", selectEl(g.type || "auto", L.OUTPUT_TYPES, (v) => { g.type = v; changed(); }, { "data-role": "normalizer-group-type" })),
          labelled("Group identifier", textEl(g.group_id ?? "", (v) => { g.group_id = v; t(); }, { "data-role": "normalizer-group-id", placeholder: g.name || "value for the group field", title: "Written to the group field of every row of this group" })),
          iconBtn("trash", "Remove group", "normalizer-group-remove", () => { c.groups.splice(gi, 1); structural(); })),
        h("div", { class: "lkp-table nrm-table" },
          h("div", { class: "lkp-thead nrm-ctr" }, ["On", "Input column", "Datatype", "Occurrence", ""].map((x) => h("div", { class: "lkp-th" }, x))),
          h("div", { class: "lkp-tbody" }, cols.length ? cols.map(colRow) : h("div", { class: "lkp-none" }, "No input column yet. Add the columns that repeat."))),
        h("div", { class: "lkp-actions" },
          h("button", { class: "btn small lkp-btn", type: "button", "data-action": "normalizer-column-add", on: { click: () => { cols.push({ column: free[0] || "", occurrence: cols.length + 1, enabled: true }); structural(); } } }, icon("plus", 14), "Add input column")));
    });
    const suggestions = L.suggestGroups(have, c);
    fill(groupsBody, blocks.length ? blocks : h("div", { class: "lkp-none", "data-role": "normalizer-no-groups" }, "No repeating group yet. Add a group, or let the Normalizer find repeating columns (PHONE_1, PHONE_2 …)."),
      h("div", { class: "lkp-actions" },
        h("button", { class: "btn small lkp-btn", type: "button", "data-action": "normalizer-group-add", on: { click: () => { c.groups.push(L.newGroup(c)); structural(); } } }, icon("plus", 14), "Add repeating group"),
        h("button", { class: "btn small lkp-btn", type: "button", "data-action": "normalizer-suggest", disabled: !suggestions.length, title: suggestions.length ? `Found: ${suggestions.map((s) => s.name).join(", ")}` : "No unused columns with a shared name and a number at the end were found",
          on: { click: () => { for (const s of suggestions) c.groups.push(s); structural(); } } }, icon("searchCheck", 14), suggestions.length ? `Find repeating columns (${suggestions.length})` : "Find repeating columns")),
      aligned ? h("small", { class: "lkp-hint" }, "Aligned groups: row k takes the k-th written value of every group, so the occurrence is the row number.") : null,
      h("small", { class: "lkp-hint" }, "Each column can belong to one group only. Values leave in occurrence order. The occurrence number is free: use 1, 2, 3 … or your own numbers."));
  };
  redrawGroups();
  const groups = card("nrm-groups-card", "normalizer-groups-card", "Repeating groups", "normalize", groupsBody);

  // ================================================================ D Output columns
  const outBody = h("div", { class: "nrm-out" });
  const drawOutput = () => {
    const have = incoming(), cols = L.outputColumns(have, types(), c);
    const KIND = { kept: "carried over", value: "normalized value", group: "group identifier", source: "source column name", occurrence: "occurrence" };
    const aligned = L.isAligned(c);
    fill(outBody,
      h("div", { class: "nrm-gen" },
        labelled("Occurrence field", textEl(c.occurrence_field ?? "", (v) => { c.occurrence_field = v; changed(); }, { "data-role": "normalizer-occurrence-field", placeholder: "OCCURRENCE (empty = none)" }), { hint: "Empty = no occurrence field." }),
        aligned ? h("small", { class: "lkp-hint", "data-role": "normalizer-aligned-note" }, "Group and source fields are not available for aligned groups (one row belongs to several groups).") : [
          labelled("Group field", textEl(c.group_field ?? "", (v) => { c.group_field = v; changed(); }, { "data-role": "normalizer-group-field", placeholder: "e.g. GROUP_NAME (optional)" }), { hint: "Receives the group identifier." }),
          labelled("Source column field", textEl(c.source_field ?? "", (v) => { c.source_field = v; changed(); }, { "data-role": "normalizer-source-field", placeholder: "e.g. PHONE_TYPE (optional)" }), { hint: "Receives the name of the input column." }),
        ]),
      h("div", { class: "lkp-table nrm-table" },
        h("div", { class: "lkp-thead nrm-otr" }, ["#", "Output field", "Datatype", "Kind"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody nrm-outlist" }, cols.length ? cols.map((o, i) => h("div", { class: `lkp-tr nrm-otr nrm-k-${o.kind}`, "data-role": "normalizer-output-row", "data-column": o.name },
          h("div", { class: "lkp-td" }, h("span", { class: "nrm-index" }, String(i + 1))), h("div", { class: "lkp-td mono", title: o.name }, o.name), h("div", { class: "lkp-td mono" }, o.type || "—"), h("div", { class: "lkp-td nrm-role" }, KIND[o.kind])))
          : h("div", { class: "lkp-none" }, "The output fields appear once a group has columns."))),
      h("small", { class: "lkp-hint" }, "Rename a normalized value in its group (Output field). These fields, with their datatypes, are what the steps after this one can use."));
  };
  drawOutput();
  refreshers.push(drawOutput);
  const output = card("nrm-output", "normalizer-output-card", "Output fields", "key", outBody);

  // ================================================================ E Processing options
  const optBody = h("div", { class: "nrm-opts" });
  const semantics = h("p", { class: "nrm-semantics", "data-role": "normalizer-semantics" });
  let optionsSig = "";
  const sigOf = () => `${L.activeGroups(c).length > 1}|${L.isAligned(c)}`;
  const drawOptions = () => {
    optionsSig = sigOf();
    const many = L.activeGroups(c).length > 1;
    fill(optBody,
      h("div", { class: "nrm-row2" },
        labelled("NULL values", selectEl(c.null_handling, L.NULL_MODES, (v) => { c.null_handling = v; changed(); }, { "data-role": "normalizer-null-handling" })),
        labelled("Empty text", selectEl(c.empty_handling, L.EMPTY_MODES, (v) => { c.empty_handling = v; changed(); }, { "data-role": "normalizer-empty-handling" }))),
      h("div", { class: "nrm-row2" },
        labelled("Text of spaces only", selectEl(c.blank_handling, L.BLANK_MODES, (v) => { c.blank_handling = v; changed(); }, { "data-role": "normalizer-blank-handling" })),
        labelled("Input record without any row", selectEl(c.empty_record, L.EMPTY_RECORD, (v) => { c.empty_record = v; changed(); }, { "data-role": "normalizer-empty-record" }))),
      h("div", { class: "nrm-row2" },
        labelled("Occurrence numbering", selectEl(L.isAligned(c) ? "sequence" : c.occurrence_numbering, L.NUMBERING, (v) => { c.occurrence_numbering = v; changed(); }, { "data-role": "normalizer-numbering", disabled: L.isAligned(c) }),
          { hint: L.isAligned(c) ? "Aligned groups always number by row (sequence)." : "Position keeps the number configured for the column even when earlier values are skipped." }),
        labelled("Several groups", selectEl(c.multi_group, L.MULTI_GROUP, (v) => { c.multi_group = v; if (v === "align") { delete c.group_field; delete c.source_field; } structural(); drawOptions(); }, { "data-role": "normalizer-multi-group", disabled: !many && c.multi_group !== "align" }),
          { hint: many ? "Never a Cartesian product." : "Only matters with two or more groups." })),
      h("div", { class: "nrm-row2" },
        labelled("Missing input column", selectEl(c.missing_columns, L.MISSING_MODES, (v) => { c.missing_columns = v; structural(); }, { "data-role": "normalizer-missing" })),
        labelled("Value that cannot be converted", selectEl(c.on_error, L.ERROR_MODES, (v) => { c.on_error = v; changed(); }, { "data-role": "normalizer-on-error" }), { hint: "Only when an output datatype is chosen." })),
      semantics);
    fill(semantics, L.semanticsText(c));
  };
  drawOptions();
  refreshers.push(() => { if (sigOf() !== optionsSig) drawOptions(); else fill(semantics, L.semanticsText(c)); });   // the group count / alignment decide what is enabled
  const options = card("nrm-options", "normalizer-options-card", "Processing options", "sliders", optBody);

  // ================================================================ checks (own quick checks, then the engine's words)
  const problems = h("ul", { class: "lkp-problems", "data-role": "normalizer-problems" });
  const drawProblems = () => {
    const own = L.localProblems(c, incoming(), types());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const all = [...own, ...engine.filter((m) => !own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 30))))];
    fill(problems, [...new Set(all)].map((m) => h("li", {}, m)));
    problems.hidden = all.length === 0;
  };
  drawProblems();
  refreshers.push(drawProblems);

  // ================================================================ last run
  const stats = h("div", { class: "nrm-stats", "data-role": "normalizer-stats" });
  const drawStats = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, dd = st && st.details;
    fill(stats, dd ? h("small", { class: "lkp-hint" }, `Last run: ${st.rows_in ?? 0} input records → ${st.rows_out ?? 0} output rows; ${dd.values_skipped ?? 0} values skipped, ${dd.records_without_output ?? 0} records without a row, ${st.rejected ?? 0} rejected.`) : null);
  };
  drawStats();
  refreshers.push(drawStats);

  if (ctx.onFields) ctx.onFields(() => { redrawGroups(); refresh(); });
  return h("div", { class: "nrm", "data-role": "normalizer-panel" }, general, input, groups, output, options, problems, stats);
}
