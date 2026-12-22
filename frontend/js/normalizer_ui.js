// M36, redesigned in M40: the Normalizer transformation's properties panel.
// Collapsible sections: General, Input fields, Repeating groups, Output fields, Processing options, then the last run's statistics. Each problem is
// shown in the section it belongs to (L.problemPlace). The sample rows and the number of output rows come from the existing Data Preview (the node's
// preview runs the same engine operator, so preview and run give the same rows). Uses ctx.touch, ctx.fields("in"), ctx.onFields, ctx.incomingTypes,
// ctx.engineMessages, ctx.lastStats, ctx.idInput, ctx.nameProblem. Imported by forms.js and designer.js; it must not import them.
// Text boxes are built once and only the tables around them are redrawn, so typing is never interrupted.
import { h } from "./ui.js";
import { icon } from "./components.js";
import { openModal } from "./modal.js";
import * as L from "./normalizer_logic.js";

const labelled = (label, control, { role, hint, cls = "", title } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role, title }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const iconBtn = (ic, title, action, onClick, disabled = false) => h("button", { class: "lkp-iconbtn", type: "button", title, "aria-label": title, "data-action": action, disabled, on: { click: onClick } }, icon(ic, 14));
const checkEl = (checked, onChange, attrs = {}) => h("input", { type: "checkbox", checked: !!checked, ...attrs, on: { change: (e) => onChange(e.target.checked) } });
const note = (text, attrs = {}) => h("p", { class: "nrm-note", ...attrs }, icon("info", 14), h("span", {}, text));
const problemList = (section) => h("ul", { class: "lkp-problems nrm-problems", "data-role": "normalizer-problems", "data-section": section, "aria-live": "polite" });
const table = (rowClass, heads, body) => h("div", { class: "lkp-table nrm-table" }, h("div", { class: `lkp-thead ${rowClass}` }, heads.map((x) => h("div", { class: "lkp-th" }, x))), body);

/** A yes / no window before something is thrown away. */
export function confirmRemove({ title, message, action, onConfirm }) {
  const cancel = h("button", { class: "btn", type: "button", "data-action": "cancel-remove" }, "Cancel");
  const ok = h("button", { class: "btn danger", type: "button", "data-action": "confirm-remove" }, action);
  const modal = openModal({ title, body: h("p", {}, message), footer: [cancel, ok], label: action });
  cancel.addEventListener("click", () => modal.close(true));
  ok.addEventListener("click", () => { modal.close(true); onConfirm(); });
  return modal;
}

const collapsed = new WeakMap();   // per node: the sections the user closed (kept while other nodes are looked at; not saved)

/** One collapsible section. The header shows a count and, so that a closed section cannot hide a problem, the number of problems in it. */
function section(node, key, title, ic, body) {
  const closed = collapsed.get(node) || new Set();
  collapsed.set(node, closed);
  const count = h("span", { class: "nrm-count" }), bad = h("span", { class: "nrm-bad" });
  count.hidden = true; bad.hidden = true;
  const chevron = h("span", { class: "nrm-chevron" });
  const bodyEl = h("div", { class: "nrm-body" }, body);
  const toggle = h("button", { class: "nrm-head", type: "button", "data-action": "normalizer-toggle", "data-section": key },
    icon(ic, 16), h("h4", {}, title), count, bad, chevron);
  const show = () => { const open = !closed.has(key); bodyEl.hidden = !open; toggle.setAttribute("aria-expanded", String(open)); fill(chevron, icon(open ? "chevronUp" : "chevronDown", 16)); };
  toggle.addEventListener("click", () => { if (closed.has(key)) closed.delete(key); else closed.add(key); show(); });
  show();
  const el = h("section", { class: `nrm-card nrm-${key}`, "data-role": `normalizer-${key}-card`, "aria-label": title }, toggle, bodyEl);
  const badge = (to, text) => { to.textContent = text; to.hidden = !text; };
  return { el, count: (t) => badge(count, t), bad: (n) => badge(bad, n ? `${n} problem${n === 1 ? "" : "s"}` : "") };
}

export function normalizerProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  const d = L.normalizerDefaults();
  if (!Array.isArray(c.groups)) c.groups = [];
  for (const k of Object.keys(d)) if (c[k] === undefined) c[k] = d[k];
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const changed = () => { t(); refresh(); };                       // text boxes call this: the tables are redrawn, the boxes themselves stay
  let redrawGroups = () => {};
  const structural = () => { L.pruneKeep(c); t(); redrawGroups(); refresh(); };    // adding / removing / choosing redraws the group list too

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const nameError = h("small", { class: "nrm-error", "data-role": "normalizer-name-error", "aria-live": "polite" });
  nameError.hidden = true;
  if (ctx.nameProblem) idControl.addEventListener("input", () => { const why = ctx.nameProblem(idControl.value.trim()); nameError.textContent = why || ""; nameError.hidden = !why; });
  const general = section(node, "general", "General", "settings", h("div", { class: "nrm-pair" },
    h("div", { class: "nrm-namecell" }, labelled("Transformation name *", idControl, { role: "normalizer-name", title: "Unique in this mapping. Appears in logs and run results." }), nameError),
    labelled("Description", h("textarea", { rows: (c.description || "").length > 90 ? 2 : 1, "data-role": "normalizer-description", placeholder: "What this normalization is for (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || ""), { title: "Optional. Saved with the mapping; it does not change the result." })));

  // ================================================================ B Input fields
  const inBody = h("div", { class: "nrm-stack" }), inProblems = problemList("input");
  const input = section(node, "input", "Input fields", "database", [inBody,
    note("Fields that are not repeating columns are carried over to every output row of their record. Untick a field to leave it out."), inProblems]);
  const dropKept = (f) => { c.keep = c.keep.filter((x) => x !== f); changed(); };
  const drawInput = () => {
    const have = incoming(), dt = types(), stale = L.staleKept(c, have);
    const repeating = new Map(L.activeGroups(c).flatMap((g) => g.cols.map((x) => [x.column, g.name])));
    const kept = L.keptFields(c, have);
    const keepAll = !Array.isArray(c.keep);
    const row = (f, cls, first, use) => h("div", { class: `lkp-tr nrm-itr${cls}`, "data-role": "normalizer-input-row", "data-column": f },
      h("div", { class: "lkp-td lkp-check" }, first),
      h("div", { class: "lkp-td mono", title: f }, f), h("div", { class: "lkp-td mono" }, dt[f] || "—"), h("div", { class: "lkp-td nrm-role" }, use));
    const unkeep = (f) => iconBtn("trash", "Remove from the kept list", "normalizer-unkeep", () => dropKept(f));
    const rows = have.map((f) => {
      const rep = repeating.get(f);
      if (rep) return row(f, " is-rep", h("span", { class: "nrm-tag", title: "Set in Repeating groups" }, "↻"),
        !keepAll && c.keep.includes(f) ? [`repeating (${rep}), also listed as kept `, unkeep(f)] : `repeating (${rep})`);
      return row(f, "", checkEl(kept.includes(f), (v) => {
        const list = keepAll ? have.filter((x) => !repeating.has(x)) : [...c.keep];
        const next = v ? [...new Set([...list, f])] : list.filter((x) => x !== f);
        c.keep = [...have.filter((x) => next.includes(x)), ...L.staleKept({ keep: next }, have)];
        if (!L.staleKept(c, have).length && c.keep.length === have.filter((x) => !repeating.has(x)).length) delete c.keep;
        changed();
      }, { "data-role": "normalizer-keep", title: "Carry this field over to every output row", "aria-label": `Keep ${f}` }), kept.includes(f) ? "carried over" : "dropped");
    });
    for (const f of stale) rows.push(row(f, " has-problem", "", ["kept, but no longer arrives ", unkeep(f)]));
    input.count(have.length ? `${have.length} field${have.length === 1 ? "" : "s"}` : "");
    fill(inBody, table("nrm-itr", ["Keep", "Input field", "Datatype", "Use"],
      h("div", { class: "lkp-tbody nrm-inlist" }, rows.length ? rows : h("div", { class: "lkp-none" }, "Connect this node's input to see its fields."))));
  };
  drawInput();
  refreshers.push(drawInput);

  // ================================================================ C Repeating groups
  const groupsBody = h("div", { class: "nrm-groups", "data-role": "normalizer-groups" }), groupsProblems = problemList("groups");
  const groups = section(node, "groups", "Repeating groups", "normalize", [groupsBody, groupsProblems]);
  let groupLists = [], orderHints = [], drawProblems = () => {};
  const drawOrder = () => orderHints.forEach(({ el, cols }) => { el.hidden = !L.orderDiffers(cols); });
  refreshers.push(drawOrder);
  redrawGroups = () => {
    const have = incoming(), dt = types();
    const usedBy = new Map(c.groups.flatMap((g) => (g.columns || []).map((x) => [typeof x === "string" ? x : x.column, g.name])));
    const aligned = L.isAligned(c);
    groupLists = []; orderHints = [];
    const blocks = c.groups.map((g, gi) => {
      if (!Array.isArray(g.columns)) g.columns = [];
      g.columns.forEach((x, i) => { if (typeof x === "string") g.columns[i] = { column: x }; });
      const cols = g.columns;
      const colRow = (x, i) => {
        const free = have.filter((f) => f === x.column || !usedBy.has(f));
        const opts = [["", "(choose a column)"], ...free.map((f) => [f, f])];
        if (x.column && have.length && !have.includes(x.column)) opts.push([x.column, `${x.column} (not available)`]);
        const bad = x.column && have.length && !have.includes(x.column) && c.missing_columns !== "ignore";
        const move = (d) => { const j = i + d; if (j < 0 || j >= cols.length) return; [cols[i], cols[j]] = [cols[j], cols[i]]; structural(); };
        return h("div", { class: `lkp-tr nrm-ctr${x.enabled === false ? " off" : ""}${bad ? " has-problem" : ""}`, "data-role": "normalizer-column-row" },
          h("div", { class: "lkp-td lkp-check" }, checkEl(x.enabled !== false, (v) => { x.enabled = v; structural(); }, { "data-role": "normalizer-column-enabled", title: "Use this column", "aria-label": "Use this column" })),
          h("div", { class: "lkp-td" }, have.length || !x.column ? selectEl(x.column || "", opts, (v) => { x.column = v; structural(); }, { "data-role": "normalizer-column", "aria-label": "Input column" })
            : textEl(x.column, (v) => { x.column = v; changed(); }, { "data-role": "normalizer-column", placeholder: "input column", "aria-label": "Input column" })),
          h("div", { class: "lkp-td mono", "data-role": "normalizer-column-type" }, x.column && dt[x.column] ? dt[x.column] : "—"),
          h("div", { class: "lkp-td" }, textEl(x.occurrence ?? "", (v) => { x.occurrence = v === "" ? undefined : v; changed(); }, { "data-role": "normalizer-occurrence", inputmode: "numeric", placeholder: String(i + 1), title: "Occurrence number of this column inside the group", "aria-label": "Occurrence" })),
          h("div", { class: "lkp-td lkp-act nrm-acts" },
            iconBtn("chevronUp", "Move up", "normalizer-column-up", () => move(-1), i === 0), iconBtn("chevronDown", "Move down", "normalizer-column-down", () => move(1), i === cols.length - 1),
            iconBtn("trash", "Remove column", "normalizer-column-remove", () => { cols.splice(i, 1); structural(); })));
      };
      const free = have.filter((f) => !usedBy.has(f));
      const list = problemList(`group:${gi}`);
      groupLists[gi] = list;
      const hint = h("div", { class: "nrm-order", "data-role": "normalizer-order-hint" },
        h("span", {}, "Values leave in occurrence number order, not in the order of these rows."),
        h("button", { class: "btn small", type: "button", "data-action": "normalizer-renumber", on: { click: () => { L.renumber(cols); structural(); } } }, "Number by row order"));
      orderHints.push({ el: hint, cols });
      const remove = () => { const at = c.groups.indexOf(g); if (at >= 0) { c.groups.splice(at, 1); structural(); } };
      return h("div", { class: `nrm-group${g.enabled === false ? " off" : ""}`, "data-role": "normalizer-group", "data-group": g.name },
        h("div", { class: "nrm-ghead" },
          h("label", { class: "nrm-enabled" }, checkEl(g.enabled !== false, (v) => { g.enabled = v; structural(); }, { "data-role": "normalizer-group-enabled", title: "Use this group" }), h("span", {}, "Enabled")),
          labelled("Group name", textEl(g.name ?? "", (v) => { g.name = v; changed(); }, { "data-role": "normalizer-group-name", placeholder: "e.g. PHONE" })),
          labelled("Output field", textEl(g.output ?? "", (v) => { g.output = v; changed(); }, { "data-role": "normalizer-group-output", placeholder: g.name || "output field" }), { title: "Receives the values. Empty = the group name." }),
          labelled("Output datatype", selectEl(g.type || "auto", L.OUTPUT_TYPES, (v) => { g.type = v; changed(); }, { "data-role": "normalizer-group-type" })),
          labelled("Group identifier", textEl(g.group_id ?? "", (v) => { g.group_id = v; t(); }, { "data-role": "normalizer-group-id", placeholder: g.name || "value for the group field" }), { title: "Written to the group field of every row of this group. Empty = the group name." }),
          iconBtn("trash", "Remove group", "normalizer-group-remove", () => {
            if (!cols.length) { remove(); return; }
            confirmRemove({ title: `Remove group “${g.name}”?`, message: `Its ${cols.length} input column${cols.length === 1 ? "" : "s"} will no longer be normalized.`, action: "Remove group", onConfirm: remove });
          })),
        g.enabled === false ? h("small", { class: "lkp-hint" }, "Disabled: its columns are treated as ordinary input fields.") : null,
        table("nrm-ctr", ["On", "Input column", "Datatype", "Occurrence", "Order"],
          h("div", { class: "lkp-tbody" }, cols.length ? cols.map(colRow) : h("div", { class: "lkp-none" }, "No input column yet. Add the columns that repeat."))),
        h("div", { class: "lkp-actions" },
          h("button", { class: "btn small lkp-btn", type: "button", "data-action": "normalizer-column-add", on: { click: () => { cols.push({ column: free[0] || "", occurrence: L.nextOccurrence(cols), enabled: true }); structural(); } } }, icon("plus", 14), "Add input column"),
          hint),
        list);
    });
    const suggestions = L.suggestGroups(have, c);
    groups.count(c.groups.length ? `${c.groups.length} group${c.groups.length === 1 ? "" : "s"}` : "");
    fill(groupsBody, blocks.length ? blocks : h("div", { class: "lkp-none", "data-role": "normalizer-no-groups" }, "No repeating group yet. Add a group, or let the Normalizer find repeating columns (PHONE_1, PHONE_2 …)."),
      h("div", { class: "lkp-actions" },
        h("button", { class: "btn small lkp-btn", type: "button", "data-action": "normalizer-group-add", on: { click: () => { c.groups.push(L.newGroup(c)); structural(); } } }, icon("plus", 14), "Add repeating group"),
        h("button", { class: "btn small lkp-btn", type: "button", "data-action": "normalizer-suggest", disabled: !suggestions.length, title: suggestions.length ? `Found: ${suggestions.map((s) => s.name).join(", ")}` : "No unused columns with a shared name and a number at the end were found",
          on: { click: () => { for (const s of suggestions) c.groups.push(s); structural(); } } }, icon("searchCheck", 14), suggestions.length ? `Find repeating columns (${suggestions.length})` : "Find repeating columns")),
      note(`${aligned ? "Aligned groups: row k takes the k-th written value of every group, so the occurrence is the row number. " : ""}Each value in a group's columns becomes its own output row. A column can belong to one group only; occurrence numbers can be 1, 2, 3 … or your own.`));
    drawOrder();
    drawProblems();
  };

  // ================================================================ D Output fields
  const outList = h("div", { class: "lkp-tbody nrm-outlist" }), outProblems = problemList("output"), outGen = h("div", { class: "nrm-gen" });
  const output = section(node, "output", "Output fields", "arrowRight", [outGen,
    table("nrm-otr", ["#", "Output field", "Datatype", "Kind", "Group", "Source column"], outList),
    note("Rename a normalized value in its group (Output field). These fields, with their datatypes, are what the steps after this one receive."), outProblems]);
  // The name boxes are built only when the alignment changes, never while one is being typed in.
  let genAligned = null;
  const drawGenerated = () => {
    const aligned = L.isAligned(c);
    if (aligned === genAligned) return;
    genAligned = aligned;
    fill(outGen,
      labelled("Occurrence field", textEl(c.occurrence_field ?? "", (v) => { c.occurrence_field = v; changed(); }, { "data-role": "normalizer-occurrence-field", placeholder: "empty = no occurrence field" }), { title: "Integer field with the occurrence number. Empty = none." }),
      aligned ? h("small", { class: "lkp-hint nrm-wide", "data-role": "normalizer-aligned-note" }, "Group and source fields are not available for aligned groups (one row belongs to several groups).") : [
        labelled("Group field", textEl(c.group_field ?? "", (v) => { c.group_field = v; changed(); }, { "data-role": "normalizer-group-field", placeholder: "e.g. GROUP_NAME (optional)" }), { title: "Receives the group identifier." }),
        labelled("Source column field", textEl(c.source_field ?? "", (v) => { c.source_field = v; changed(); }, { "data-role": "normalizer-source-field", placeholder: "e.g. PHONE_TYPE (optional)" }), { title: "Receives the name of the input column." }),
      ]);
  };
  const KIND = { kept: "carried over", value: "normalized value", group: "group identifier", source: "source column name", occurrence: "occurrence" };
  const drawOutput = () => {
    drawGenerated();
    const cols = L.outputDetails(incoming(), types(), c);
    output.count(cols.length ? `${cols.length} field${cols.length === 1 ? "" : "s"}` : "");
    const cell = (text, cls = "mono") => h("div", { class: `lkp-td ${cls}`, title: text }, text || "—");
    fill(outList, cols.length ? cols.map((o, i) => h("div", { class: `lkp-tr nrm-otr nrm-k-${o.kind}`, "data-role": "normalizer-output-row", "data-column": o.name },
      h("div", { class: "lkp-td" }, h("span", { class: "nrm-index" }, String(i + 1))), cell(o.name), cell(o.type), cell(KIND[o.kind], "nrm-role"), cell(o.groups.join(", ")), cell(o.sources.join(", "))))
      : h("div", { class: "lkp-none" }, "The output fields appear once a group has columns."));
  };
  drawOutput();
  refreshers.push(drawOutput);

  // ================================================================ E Processing options
  const optBody = h("div", { class: "nrm-opts" }), optProblems = problemList("options");
  const options = section(node, "options", "Processing options", "sliders", [optBody, optProblems]);
  const semantics = h("span", { "data-role": "normalizer-semantics" });
  let optionsSig = "";
  const sigOf = () => `${L.activeGroups(c).length > 1}|${L.isAligned(c)}`;
  const drawOptions = () => {
    optionsSig = sigOf();
    const many = L.activeGroups(c).length > 1;
    const option = (label, key, list, hint, extra = {}, apply = changed, value = c[key]) => labelled(label, selectEl(value, list, (v) => { c[key] = v; apply(); }, extra), { cls: "nrm-opt", title: hint });
    fill(optBody,
      h("div", { class: "nrm-pair" },
        h("fieldset", { class: "nrm-set" }, h("legend", {}, "Input data handling"),
          option("NULL values", "null_handling", L.NULL_MODES, "What a NULL repeating value produces.", { "data-role": "normalizer-null-handling" }),
          option("Empty text", "empty_handling", L.EMPTY_MODES, "What empty text in a repeating column produces.", { "data-role": "normalizer-empty-handling" }),
          option("Text of spaces only", "blank_handling", L.BLANK_MODES, "Whether spaces-only text counts as empty text.", { "data-role": "normalizer-blank-handling" }),
          option("Missing input column", "missing_columns", L.MISSING_MODES, "A repeating column that does not arrive from upstream.", { "data-role": "normalizer-missing" }, structural),
          option("Value that cannot be converted", "on_error", L.ERROR_MODES, "Only when an output datatype is chosen for the group.", { "data-role": "normalizer-on-error" })),
        h("fieldset", { class: "nrm-set" }, h("legend", {}, "Record processing"),
          option("Input record without any row", "empty_record", L.EMPTY_RECORD, "A record whose repeating values were all skipped.", { "data-role": "normalizer-empty-record" }),
          option("Occurrence numbering", "occurrence_numbering", L.NUMBERING, L.isAligned(c) ? "Aligned groups always number by row (sequence)." : "Position keeps the number configured for the column even when earlier values are skipped.",
            { "data-role": "normalizer-numbering", disabled: L.isAligned(c) }, changed, L.isAligned(c) ? "sequence" : c.occurrence_numbering),
          option("Several groups", "multi_group", L.MULTI_GROUP, many ? "Never a Cartesian product." : "Only matters with two or more groups.",
            { "data-role": "normalizer-multi-group", disabled: !many && c.multi_group !== "align" }, () => { if (c.multi_group === "align") { delete c.group_field; delete c.source_field; } structural(); drawOptions(); }))),
      h("p", { class: "nrm-note" }, icon("info", 14), semantics));
    semantics.textContent = L.semanticsText(c);
  };
  drawOptions();
  refreshers.push(() => { if (sigOf() !== optionsSig) drawOptions(); else semantics.textContent = L.semanticsText(c); });   // the group count / alignment decide what is enabled

  // ================================================================ checks (own quick checks, then the engine's words), each next to its section
  const general_ = problemList("general");
  drawProblems = () => {
    const own = L.localProblems(c, incoming(), types());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const all = [...new Set([...own, ...engine.filter((m) => !own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 30))))])];
    const places = all.map((m) => [L.problemPlace(m, c), m]);
    const put = (list, place) => { const mine = places.filter(([p]) => p === place).map(([, m]) => m); fill(list, mine.map((m) => h("li", {}, m))); list.hidden = !mine.length; };
    put(general_, "general"); put(inProblems, "input"); put(groupsProblems, "groups"); put(outProblems, "output"); put(optProblems, "options");
    groupLists.forEach((list, i) => put(list, `group:${i}`));
    input.bad(places.filter(([p]) => p === "input").length);
    groups.bad(places.filter(([p]) => p.startsWith("group")).length);
    output.bad(places.filter(([p]) => p === "output").length);
    options.bad(places.filter(([p]) => p === "options").length);
  };
  redrawGroups();
  refreshers.push(() => drawProblems());

  // ================================================================ last run
  const stats = h("div", { class: "nrm-stats", "data-role": "normalizer-stats" });
  const drawStats = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, dd = st && st.details;
    fill(stats, dd ? h("small", { class: "lkp-hint" }, `Last run: ${st.rows_in ?? 0} input records → ${st.rows_out ?? 0} output rows; ${dd.values_skipped ?? 0} values skipped, ${dd.records_without_output ?? 0} records without a row, ${st.rejected ?? 0} rejected.`) : null);
  };
  drawStats();
  refreshers.push(drawStats);

  // The engine answers half a second after an edit. The group boxes are rebuilt only when what arrives from upstream changed; the focus is put back.
  const upstream = () => JSON.stringify([incoming(), types()]);
  let seen = upstream();
  if (ctx.onFields) ctx.onFields(() => {
    const now = upstream();
    if (now !== seen) { seen = now; keepFocus(groupsBody, redrawGroups); }
    refresh();
  });
  return h("div", { class: "nrm", "data-role": "normalizer-panel" }, general_, general.el, input.el, groups.el, output.el, options.el, stats);
}

/** Redraws `box` and puts the keyboard focus back into the control of the same role and position. */
function keepFocus(box, redraw) {
  const a = document.activeElement, role = a && a.getAttribute && a.getAttribute("data-role");
  if (!role || !box.querySelectorAll || !box.contains(a)) { redraw(); return; }
  const same = () => [...box.querySelectorAll(`[data-role="${role}"]`)];
  const at = same().indexOf(a);
  redraw();
  const next = same()[at];
  if (next) next.focus();
}
