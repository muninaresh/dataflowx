// M32: the Rank transformation's properties panel.
// Five cards in the order of the milestone brief: General, Partition (group by), Ranking columns, Rank output, Top N / Bottom N.
// Same card look as the Lookup and SQL Transformation panels (lkp-card, lkp-field, lkp-table) and the same hooks the designer gives every panel:
// ctx.touch (marks the mapping changed and asks the engine to re-check), ctx.fields("in") (columns arriving), ctx.onFields (called when the engine's
// answer arrives), ctx.incomingTypes (their datatypes), ctx.engineMessages (what the engine said about this node), ctx.lastStats (the last run).
// Imported by forms.js; it must not import forms.js.
import { h } from "./ui.js";
import { icon } from "./components.js";
import * as L from "./rank_logic.js";

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title)), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));   // replaceChildren(null) would insert the text "null"
const iconBtn = (ic, title, action, onClick, disabled = false) => h("button", { class: "lkp-iconbtn", type: "button", title, "aria-label": title, "data-action": action, disabled, on: { click: onClick } }, icon(ic, 14));

export function rankProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  if (!Array.isArray(c.partition_by)) c.partition_by = [];
  if (!Array.isArray(c.order_by)) c.order_by = [];
  if (!c.function) c.function = "rank";
  if (!c.type) c.type = "integer";
  if (!c.selection) c.selection = "all";
  if (c.output === undefined) c.output = "RANK";
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const changed = () => { t(); refresh(); };

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("rk-general", "rank-general-card", "General", "rank", [
    labelled("Transformation name", idControl, { role: "rank-name", hint: "Appears in logs and run results." }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "rank-description", placeholder: "What this ranking is for (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
    labelled("Ranking function", selectEl(c.function, L.RANK_FUNCTIONS, (v) => { c.function = v; changed(); }, { "data-role": "rank-function" }), { role: "rank-function-field" }),
  ]);

  // ================================================================ B Partition
  const partBody = h("div", { class: "rk-part" });
  const drawPartition = () => {
    const have = incoming(), chosen = c.partition_by, free = have.filter((f) => !chosen.includes(f));
    const move = (i, d) => { const j = i + d; if (j < 0 || j >= chosen.length) return; [chosen[i], chosen[j]] = [chosen[j], chosen[i]]; changed(); drawPartition(); };
    const available = h("div", { class: "rk-list", "data-role": "partition-available" },
      free.length ? free.map((f) => h("div", { class: "rk-item" }, h("span", { class: "rk-name", title: f }, f),
        iconBtn("plus", `Add ${f} to the partition`, "partition-add", () => { chosen.push(f); changed(); drawPartition(); })))
        : h("div", { class: "lkp-none" }, have.length ? "Every incoming column is selected." : "Connect this node's input to see its columns."));
    const selected = h("div", { class: "rk-list", "data-role": "partition-selected" },
      chosen.length ? chosen.map((f, i) => h("div", { class: `rk-item${have.length && !have.includes(f) ? " bad" : ""}`, "data-column": f },
        h("span", { class: "rk-index" }, String(i + 1)), h("span", { class: "rk-name", title: f }, f),
        have.length && !have.includes(f) ? h("span", { class: "rk-gone" }, "not available") : null,
        iconBtn("chevronUp", "Move up", "partition-up", () => move(i, -1), i === 0), iconBtn("chevronDown", "Move down", "partition-down", () => move(i, 1), i === chosen.length - 1),
        iconBtn("x", `Remove ${f}`, "partition-remove", () => { chosen.splice(i, 1); changed(); drawPartition(); })))
        : h("div", { class: "lkp-none" }, "No partition: the ranking covers all rows."));
    fill(partBody,
      h("div", { class: "rk-two" },
        h("div", { class: "lkp-field" }, h("span", { class: "lkp-label" }, "Available incoming columns"), available),
        h("div", { class: "lkp-field" }, h("span", { class: "lkp-label" }, "Selected partition columns"), selected)),
      h("small", { class: "lkp-hint" }, "Rows with the same values in these columns form one partition; the ranking starts again at 1 in each. Leave empty to rank all rows together."));
  };
  drawPartition();
  refreshers.push(drawPartition);
  const partition = card("rk-partition", "rank-partition-card", "Partition by (group)", "layers", partBody);

  // ================================================================ C Ranking columns
  const rankBody = h("div", { class: "rk-rank" });
  const drawRanking = () => {
    const have = incoming(), dt = types();
    const colSelect = (k) => {
      const opts = [["", "(choose a column)"], ...have.map((f) => [f, f])];
      if (k.field && !have.includes(k.field) && have.length) opts.push([k.field, `${k.field} (not available)`]);
      return have.length || !k.field ? selectEl(k.field || "", opts, (v) => { k.field = v; changed(); drawRanking(); }, { "data-role": "rank-column" })
        : textEl(k.field, (v) => { k.field = v; t(); }, { "data-role": "rank-column", placeholder: "column" });
    };
    const move = (i, d) => { const j = i + d; if (j < 0 || j >= c.order_by.length) return; [c.order_by[i], c.order_by[j]] = [c.order_by[j], c.order_by[i]]; changed(); drawRanking(); };
    const rows = c.order_by.map((k, i) => h("div", { class: `lkp-tr rk-tr${k.field && have.length && !have.includes(k.field) ? " has-problem" : ""}`, "data-role": "rank-row" },
      h("div", { class: "lkp-td" }, h("span", { class: "rk-index" }, String(i + 1)), colSelect(k)),
      h("div", { class: "lkp-td mono", "data-role": "rank-datatype" }, k.field && dt[k.field] ? dt[k.field] : "—"),
      h("div", { class: "lkp-td" }, selectEl(k.order || "asc", L.DIRECTIONS, (v) => { k.order = v; changed(); drawRanking(); }, { "data-role": "rank-direction" })),
      h("div", { class: "lkp-td" }, selectEl(k.nulls || "last", L.NULL_POSITIONS, (v) => { k.nulls = v; changed(); }, { "data-role": "rank-nulls" })),
      h("div", { class: "lkp-td lkp-act rk-acts" },
        iconBtn("chevronUp", "Higher priority", "rank-up", () => move(i, -1), i === 0), iconBtn("chevronDown", "Lower priority", "rank-down", () => move(i, 1), i === c.order_by.length - 1),
        iconBtn("trash", "Remove column", "rank-remove", () => { c.order_by.splice(i, 1); changed(); drawRanking(); }))));
    fill(rankBody,
      h("div", { class: "lkp-table rk-table" },
        h("div", { class: "lkp-thead rk-tr" }, ["Column", "Datatype", "Sort direction", "Null position", ""].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody" }, rows.length ? rows : h("div", { class: "lkp-none" }, "No ranking column yet. Add one."))),
      h("div", { class: "lkp-actions" },
        h("button", { class: "btn small lkp-btn", type: "button", "data-action": "rank-add", on: { click: () => { c.order_by.push({ field: "", order: "desc", nulls: "last" }); changed(); drawRanking(); } } }, icon("plus", 14), "Add ranking column")),
      h("small", { class: "lkp-hint" }, "Columns are compared in the order shown: the next column only decides rows that are equal in all columns above it. Rows equal in every column tie."));
  };
  drawRanking();
  refreshers.push(drawRanking);
  const ranking = card("rk-ranking", "rank-ranking-card", "Ranking columns", "sort", rankBody);

  // ================================================================ D Rank output
  const outInfo = h("small", { class: "lkp-hint", "data-role": "rank-output-info" });
  const drawOutput = () => fill(outInfo, `Adds the column ${c.output || "(name it)"} (${c.type}) after the ${incoming().length || "incoming"} incoming columns; every incoming column passes through unchanged and can be used by the steps after this one.`);
  drawOutput();
  refreshers.push(drawOutput);
  const output = card("rk-output", "rank-output-card", "Rank output", "key", [
    h("div", { class: "rk-row2" },
      labelled("Rank output column", textEl(c.output ?? "", (v) => { c.output = v; changed(); }, { "data-role": "rank-output", placeholder: "RANK" }), { role: "rank-output-field" }),
      labelled("Output datatype", selectEl(c.type, L.RANK_TYPES, (v) => { c.type = v; changed(); }, { "data-role": "rank-type" }), { role: "rank-type-field" })),
    outInfo,
  ]);

  // ================================================================ E Top N / Bottom N
  const topBody = h("div", { class: "rk-top" });
  const drawTop = () => {
    const on = c.selection !== "all";
    fill(topBody,
      h("div", { class: "rk-row3" },
        labelled("Selection", selectEl(c.selection, L.SELECTIONS, (v) => { c.selection = v; if (v === "all") { delete c.n; delete c.ties; } changed(); drawTop(); }, { "data-role": "rank-selection" })),
        labelled("N", textEl(c.n ?? "", (v) => { c.n = v === "" ? undefined : v; changed(); drawSemantics(); }, { "data-role": "rank-n", placeholder: on ? "e.g. 3" : "—", disabled: !on, inputmode: "numeric" })),
        labelled("Tie handling", selectEl(c.ties || "keep", L.TIE_MODES, (v) => { c.ties = v; changed(); drawSemantics(); }, { "data-role": "rank-ties", disabled: !on || c.function === "row_number" }))),
      semantics);
    drawSemantics();
  };
  const semantics = h("p", { class: "rk-semantics", "data-role": "rank-semantics" });
  const drawSemantics = () => fill(semantics, L.selectionText(c));
  drawTop();
  refreshers.push(drawSemantics);
  const top = card("rk-top-card", "rank-topn-card", "Top N / Bottom N", "filter", topBody);

  // ================================================================ checks (own quick checks, then the engine's words)
  const problems = h("ul", { class: "lkp-problems", "data-role": "rank-problems" });
  const drawProblems = () => {
    const own = L.localProblems(c, incoming());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const all = [...own, ...engine.filter((m) => !own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 30))))];
    fill(problems, [...new Set(all)].map((m) => h("li", {}, m)));
    problems.hidden = all.length === 0;
  };
  drawProblems();
  refreshers.push(drawProblems);

  // ================================================================ last run
  const stats = h("div", { class: "rk-stats", "data-role": "rank-stats" });
  const drawStats = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, d = st && st.details;
    fill(stats, d ? h("small", { class: "lkp-hint" }, `Last run: ${d.ranked_rows ?? 0} rows ranked in ${d.partitions ?? 0} partition${d.partitions === 1 ? "" : "s"}, ${d.rows_excluded ?? 0} removed by Top / Bottom N, ${st.rows_out ?? 0} rows out.`) : null);
  };
  drawStats();
  refreshers.push(drawStats);

  if (ctx.onFields) ctx.onFields(refresh);
  return h("div", { class: "rk", "data-role": "rank-panel" }, general, partition, ranking, output, top, problems, stats);
}
