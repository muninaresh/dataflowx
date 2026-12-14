// M37: the Sequence Generator transformation's properties panel.
// Cards: A General, B Sequence configuration, C Ports (what arrives, what leaves), D Sequence information (saved settings, the LAST RUN, the stored
// position of a persistent sequence: three clearly labelled blocks), then the list of problems.
// Same card look and hooks as the Rank / Normalizer panels (lkp-card, lkp-field, lkp-table): ctx.touch, ctx.fields("in"), ctx.onFields, ctx.incomingTypes,
// ctx.engineMessages, ctx.lastStats, ctx.lookupMeta (what the engine reports about this node: the stored state of a persistent sequence), ctx.idInput.
// Imported by forms.js; it must not import forms.js.
import { h } from "./ui.js";
import { icon } from "./components.js";
import * as L from "./sequence_logic.js";

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title)), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
const textEl = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const checkEl = (checked, onChange, attrs = {}) => h("input", { type: "checkbox", checked: !!checked, ...attrs, on: { change: (e) => onChange(e.target.checked) } });
const fmt = (v) => (v === null || v === undefined ? "—" : typeof v === "number" ? v.toLocaleString("en-US") : String(v));
const kv = (label, value, role) => h("div", { class: "seq-kv", "data-role": role }, h("span", { class: "seq-k" }, label), h("span", { class: "seq-v mono" }, value));

export function sequenceProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  const d = L.sequenceDefaults();
  for (const k of Object.keys(d)) if (c[k] === undefined) c[k] = d[k];
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());
  const changed = () => { t(); refresh(); };
  let portsDraw = () => {};
  const changedKeepPorts = () => { t(); refreshers.forEach((fn) => { if (fn !== portsDraw) fn(); }); };   // typing in a port name must not redraw the port table (the box would lose the focus)
  let keptCurrval = "CURRVAL";                                    // the name CURRVAL had before it was switched off, so switching it on again restores it

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("seq-general", "sequence-general-card", "General", "sequence", [
    labelled("Transformation name", idControl, { role: "sequence-name", hint: "Appears in logs and run results." }),
    labelled("Transformation type", h("input", { type: "text", value: "Sequence Generator", disabled: true, "data-role": "sequence-type" })),
    labelled("Sequence name", textEl(c.sequence_name ?? "", (v) => { c.sequence_name = v; changed(); }, { "data-role": "sequence-sequence-name", placeholder: node.id }),
      { hint: "Names the sequence in messages and logs. A persistent sequence keeps its position under this name (letters, digits, _ . -)." }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "sequence-description", placeholder: "What this sequence is for (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
  ]);

  // ================================================================ B Sequence configuration
  const cfgBody = h("div", { class: "seq-cfg" });
  let cfgSig = "";
  const sigOf = () => `${c.data_type}|${c.scope}`;
  const numField = (label, key, role, opts = {}) => labelled(label, textEl(c[key] ?? "", (v) => { c[key] = v; changed(); }, { "data-role": role, inputmode: "numeric", placeholder: opts.placeholder || "", autocomplete: "off" }), { hint: opts.hint });
  const drawConfig = () => {
    cfgSig = sigOf();
    const dec = String(c.data_type).toLowerCase() === "decimal", persistent = c.scope === "persistent";
    const range = L.rangeOf(c.data_type, c.precision);
    fill(cfgBody,
      h("div", { class: "seq-row3" },
        numField("Start value", "start_value", "sequence-start", { hint: "The first value." }),
        numField("Increment by", "increment_by", "sequence-increment", { hint: "Negative counts down. Cannot be 0." }),
        numField("End value", "end_value", "sequence-end", { placeholder: "Unlimited", hint: "Optional. Empty = the limit of the datatype." })),
      h("div", { class: "seq-row3" },
        labelled("Data type", selectEl(c.data_type, L.DATA_TYPES, (v) => { c.data_type = v; if (v !== "decimal") delete c.precision; else if (c.precision === undefined) c.precision = 18; t(); drawConfig(); refresh(); }, { "data-role": "sequence-datatype" }),
          { hint: range ? `Values from ${range[0].toLocaleString("en-US")} to ${range[1].toLocaleString("en-US")}.` : undefined }),
        dec ? numField("Precision (digits)", "precision", "sequence-precision", { placeholder: "18", hint: "1 to 38. No decimal places." }) : null,
        h("label", { class: "lkp-field seq-check", "data-role": "sequence-cycle-field" }, h("span", { class: "lkp-label" }, "When the End value is reached"),
          h("span", { class: "seq-checkrow" }, checkEl(c.cycle === true, (v) => { c.cycle = v; changed(); }, { "data-role": "sequence-cycle" }), h("span", {}, "Cycle: start again at the Start value")),
          h("small", { class: "lkp-hint" }, "Off: the run stops with an error. On: values then repeat. Needs an End value."))),
      h("div", { class: "seq-row2" },
        labelled("Sequence scope", selectEl(c.scope, L.SCOPES, (v) => { c.scope = v; t(); drawConfig(); refresh(); }, { "data-role": "sequence-scope" }),
          { hint: persistent ? "The position is stored under the Sequence name and continues in the next run." : "Every run (and every preview) starts again at the Start value. Batches inside a run continue." }),
        persistent ? numField("Block size", "block_size", "sequence-block", { placeholder: String(L.DEFAULT_BLOCK), hint: "Values reserved from the stored sequence at a time (gaps are possible, repeats never)." }) : null),
      semantics);
    updateSemantics();
  };
  const semantics = h("p", { class: "seq-semantics", "data-role": "sequence-semantics" });
  const updateSemantics = () => { semantics.textContent = L.semanticsText(L.cleanSequence({ ...c })); };
  drawConfig();
  refreshers.push(() => { if (sigOf() !== cfgSig) drawConfig(); else updateSemantics(); });
  const config = card("seq-config", "sequence-config-card", "Sequence configuration", "sliders", cfgBody);

  // ================================================================ C Ports
  const portsBody = h("div", { class: "seq-ports" });
  const drawPorts = () => {
    const have = incoming(), dt = types(), out = L.outputColumns(have, dt, c);
    const typeLabel = String(c.data_type).toLowerCase() === "decimal" ? `decimal · ${L.rangeOf(c.data_type, c.precision) ? L.rangeOf(c.data_type, c.precision)[2] : "DECIMAL"}` : `integer · ${String(c.data_type).toUpperCase()}`;
    const inRows = have.map((f) => h("div", { class: "lkp-tr seq-itr", "data-role": "sequence-input-row", "data-column": f }, h("div", { class: "lkp-td mono", title: f }, f), h("div", { class: "lkp-td mono" }, dt[f] || "—"), h("div", { class: "lkp-td seq-role" }, "passed through")));
    const nv = L.outputNames(c);
    fill(portsBody,
      h("div", { class: "seq-ports-title" }, "Input ports"),
      h("div", { class: "lkp-table seq-table" },
        h("div", { class: "lkp-thead seq-itr" }, ["Port", "Datatype", "Use"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody seq-inlist" }, inRows.length ? inRows : h("div", { class: "lkp-none", "data-role": "sequence-no-inputs" }, "Connect this node's input to see its ports. Every incoming column passes through unchanged."))),
      h("div", { class: "seq-ports-title" }, "Output ports"),
      h("div", { class: "lkp-table seq-table" },
        h("div", { class: "lkp-thead seq-otr" }, ["Port", "Output name", "Datatype", "Meaning"].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody" },
          h("div", { class: "lkp-tr seq-otr seq-k-nextval", "data-role": "sequence-output-row", "data-port": "NEXTVAL" },
            h("div", { class: "lkp-td mono" }, "NEXTVAL"),
            h("div", { class: "lkp-td" }, textEl(c.nextval_field ?? "", (v) => { c.nextval_field = v; changedKeepPorts(); }, { "data-role": "sequence-nextval-name", placeholder: "NEXTVAL" })),
            h("div", { class: "lkp-td mono", "data-role": "sequence-nextval-type" }, typeLabel),
            h("div", { class: "lkp-td seq-role" }, "advances the sequence: the new value of this row")),
          h("div", { class: "lkp-tr seq-otr seq-k-currval", "data-role": "sequence-output-row", "data-port": "CURRVAL" },
            h("div", { class: "lkp-td mono seq-check-cell" }, checkEl(nv.currval !== "", (v) => { const now = L.outputNames(c).currval; if (!v && now) keptCurrval = now; c.currval_field = v ? keptCurrval : ""; changed(); }, { "data-role": "sequence-currval-enabled", title: "Produce the CURRVAL column" }), "CURRVAL"),
            h("div", { class: "lkp-td" }, textEl(c.currval_field ?? "", (v) => { c.currval_field = v; changedKeepPorts(); }, { "data-role": "sequence-currval-name", placeholder: "(none)", disabled: nv.currval === "" })),
            h("div", { class: "lkp-td mono", "data-role": "sequence-currval-type" }, nv.currval === "" ? "—" : typeLabel),
            h("div", { class: "lkp-td seq-role" }, "the current value: the value this row received, never advances")))),
      h("small", { class: "lkp-hint" }, "NEXTVAL and CURRVAL are added after the incoming columns and are available to every step after this one."),
      h("small", { class: "lkp-hint seq-count", "data-role": "sequence-output-count" }, `${out.length} output column${out.length === 1 ? "" : "s"} leave this node.`));
  };
  portsDraw = drawPorts;
  drawPorts();
  refreshers.push(drawPorts);
  const ports = card("seq-ports-card", "sequence-ports-card", "Ports", "layers", portsBody);

  // ================================================================ D Sequence information
  const infoBody = h("div", { class: "seq-info", "data-role": "sequence-info" });
  const drawInfo = () => {
    const range = L.rangeOf(c.data_type, c.precision);
    const start = c.start_value === "" || c.start_value === undefined ? 1 : c.start_value, inc = c.increment_by === "" || c.increment_by === undefined ? 1 : c.increment_by;
    const endShown = c.end_value === "" || c.end_value === undefined || c.end_value === null ? `Unlimited (datatype limit ${range ? (Number(inc) < 0 ? range[0] : range[1]).toLocaleString("en-US") : "—"})` : fmt(c.end_value);
    const saved = h("div", { class: "seq-block", "data-role": "sequence-info-saved" }, h("div", { class: "seq-block-title" }, "Configured (saved settings)"),
      kv("Start value", fmt(start), "sequence-info-start"), kv("Increment by", fmt(inc), "sequence-info-increment"), kv("End value", endShown, "sequence-info-end"),
      kv("Cycle", c.cycle === true ? "enabled" : "disabled", "sequence-info-cycle"), kv("Scope", c.scope === "persistent" ? "persistent (named)" : "each execution", "sequence-info-scope"));
    const st = ctx.lastStats ? ctx.lastStats(node) : null, dd = st && st.details;
    const run = dd && dd.sequence_name !== undefined
      ? h("div", { class: "seq-block seq-runtime", "data-role": "sequence-info-run" }, h("div", { class: "seq-block-title" }, "Last run (runtime, not a setting)"),
        kv("Current value (last generated)", dd.values_generated ? fmt(dd.last_value) : "— (none generated)", "sequence-info-current"),
        kv("Next value", dd.next_value === null || dd.next_value === undefined ? (dd.values_generated || dd.status !== "not_started" ? "— (sequence spent)" : "—") : fmt(dd.next_value), "sequence-info-next"),
        kv("Values generated", fmt(dd.values_generated), "sequence-info-count"), kv("Status", L.STATUS_TEXT[dd.status] || String(dd.status), "sequence-info-status"),
        dd.cycles_completed ? kv("Cycles completed", fmt(dd.cycles_completed), "sequence-info-cycles") : null,
        dd.blocks_reserved ? kv("Blocks reserved", `${fmt(dd.blocks_reserved)} × ${fmt(dd.block_size)}`, "sequence-info-blocks") : null)
      : h("div", { class: "seq-block seq-runtime seq-idle", "data-role": "sequence-info-run" }, h("div", { class: "seq-block-title" }, "Last run (runtime, not a setting)"),
        h("p", { class: "seq-none", "data-role": "sequence-info-none" }, "No run yet. The current and next values exist only while the transformation executes: run the mapping to see them here."));
    const meta = c.scope === "persistent" && ctx.lookupMeta ? ctx.lookupMeta() : null;
    let stored = null;
    if (c.scope === "persistent") {
      stored = h("div", { class: "seq-block seq-stored", "data-role": "sequence-info-stored" }, h("div", { class: "seq-block-title" }, "Stored sequence (read from the data folder)"),
        !meta ? h("p", { class: "seq-none" }, "Not available yet: it appears after the mapping has been validated.")
          : meta.state_error ? h("p", { class: "seq-bad", "data-role": "sequence-info-state-error" }, meta.state_error)
          : meta.stored === false ? h("p", { class: "seq-none", "data-role": "sequence-info-not-stored" }, "This sequence has not been used yet: its first run starts at the Start value.")
          : [kv("Next value to be given out", fmt(meta.stored_next), "sequence-info-stored-next"), kv("Cycles", fmt(meta.stored_cycles), "sequence-info-stored-cycles"), kv("Last changed", meta.stored_updated || "—", "sequence-info-stored-updated"),
            meta.definition_matches === false ? h("p", { class: "seq-bad", "data-role": "sequence-info-mismatch" }, "The stored sequence was created with different settings. A named sequence keeps its definition: use the original settings, choose another name, or reset the sequence.") : null]);
    }
    fill(infoBody, h("div", { class: "seq-blocks" }, saved, run, stored));
  };
  drawInfo();
  refreshers.push(drawInfo);
  const info = card("seq-info-card", "sequence-info-card", "Sequence information", "info", infoBody);

  // ================================================================ checks (own quick checks, then the engine's words)
  const problems = h("ul", { class: "lkp-problems", "data-role": "sequence-problems" });
  const drawProblems = () => {
    const own = L.localProblems(c, incoming());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const all = [...own, ...engine.filter((m) => !own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 30))))];
    fill(problems, [...new Set(all)].map((m) => h("li", {}, m)));
    problems.hidden = all.length === 0;
  };
  drawProblems();
  refreshers.push(drawProblems);

  if (ctx.onFields) ctx.onFields(() => refresh());
  return h("div", { class: "seq", "data-role": "sequence-panel" }, general, config, ports, info, problems);
}
