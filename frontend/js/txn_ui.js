// M34: the Transaction Control transformation's properties panel.
// Cards: General, Transaction control configuration (expression, validation status, constants, incoming fields, functions), How it behaves,
// then the list of problems and the last run's transaction statistics. Same card look as the Rank / Lookup panels (lkp-card, lkp-field, lkp-table);
// the expression box uses the same insert-at-cursor and function list as the Filter and Expression editors (expr_editor.js).
// Hooks come from the designer's ctx exactly as for Rank: touch, fields("in"), onFields, incomingTypes, engineMessages, lastStats, idInput, functions.
import { h } from "./ui.js";
import { icon } from "./components.js";
import { insertAtCursor, functionBrowser, operatorsBlock } from "./expr_editor.js";
import * as L from "./txn_logic.js";

const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title)), h("div", { class: "lkp-card-body" }, body));

export function transactionControlProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  if (typeof c.expression !== "string") c.expression = "";
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const refreshers = [];
  const refresh = () => refreshers.forEach((fn) => fn());

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("tc-general", "txn-general-card", "General", "txn", [
    labelled("Transformation name", idControl, { role: "txn-name", hint: "Appears in logs and run results." }),
    labelled("Transformation type", h("input", { type: "text", value: "Transaction Control", disabled: true, "data-role": "txn-type" }), { role: "txn-type-field" }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "txn-description", placeholder: "What this transaction control is for (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
  ]);

  // ================================================================ B Configuration
  const status = h("span", { class: "tc-status", "data-role": "txn-status" });
  const messages = h("ul", { class: "lkp-problems tc-messages", "data-role": "txn-messages" });
  const box = h("textarea", { class: "tc-expression mono", rows: 4, spellcheck: "false", "data-role": "txn-expression",
    placeholder: "IIF(STATUS = 'COMPLETED', TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)", on: { input: (e) => { c.expression = e.target.value; t(); drawChecks(); } } }, c.expression);
  const insert = (text, back = 0) => { insertAtCursor(box, text, back); };

  const problems = () => {
    const own = L.localProblems(c, incoming());
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const dup = (m) => own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 28)) || m.toLowerCase().includes(o.toLowerCase().slice(0, 28)));
    return [...new Set([...own, ...engine.filter((m) => !dup(m))])];
  };
  const drawChecks = () => {
    const all = problems(), empty = !c.expression.trim();
    status.className = `tc-status ${all.length ? "bad" : "ok"}`;
    status.setAttribute("data-state", all.length ? (empty ? "empty" : "invalid") : "valid");
    status.textContent = empty ? "Expression required" : all.length ? `${all.length} problem${all.length === 1 ? "" : "s"}` : "Expression is valid";
    fill(messages, all.map((m) => h("li", {}, m)));
    messages.hidden = all.length === 0;
  };
  refreshers.push(drawChecks);

  const constantsBody = h("div", { class: "lkp-table tc-constants", "data-role": "txn-constants" },
    h("div", { class: "lkp-thead tc-tr" }, ["Constant", "Meaning", ""].map((x) => h("div", { class: "lkp-th" }, x))),
    h("div", { class: "lkp-tbody" }, L.TC_CONSTANTS.map((k) => h("div", { class: "lkp-tr tc-tr", "data-role": "txn-constant-row", "data-constant": k.name },
      h("div", { class: "lkp-td mono", title: k.name }, k.name), h("div", { class: "lkp-td tc-desc" }, k.description),
      h("div", { class: "lkp-td lkp-act" }, h("button", { class: "btn small lkp-btn", type: "button", "data-action": "txn-insert-constant", "data-insert": k.name, title: `Insert ${k.name}`, on: { click: () => insert(k.name) } }, "Insert"))))));

  const fieldsBody = h("div", { class: "tc-fields", "data-role": "txn-fields" });
  const drawFields = () => {
    const have = incoming(), dt = types();
    fill(fieldsBody, have.length
      ? h("div", { class: "lkp-table" },
        h("div", { class: "lkp-thead tc-ftr" }, ["Field", "Datatype", ""].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody tc-fieldlist" }, have.map((f) => h("div", { class: "lkp-tr tc-ftr", "data-role": "txn-field-row", "data-field": f },
          h("div", { class: "lkp-td mono", title: f }, f), h("div", { class: "lkp-td mono", "data-role": "txn-field-type" }, dt[f] || "—"),
          h("div", { class: "lkp-td lkp-act" }, h("button", { class: "btn small lkp-btn", type: "button", "data-action": "txn-insert-field", "data-insert": f, title: `Insert ${f}`, on: { click: () => insert(f) } }, "Insert"))))))
      : h("div", { class: "lkp-none", "data-role": "txn-no-fields" }, "Connect this node's input to see the incoming fields."));
  };
  drawFields();
  refreshers.push(drawFields);

  const examples = h("div", { class: "tc-examples", "data-role": "txn-examples" }, L.EXAMPLES.map((e) =>
    h("button", { class: "chip", type: "button", title: e.expr, "data-action": "txn-example", on: { click: () => { box.value = e.expr; c.expression = e.expr; t(); drawChecks(); } } }, e.title)));
  const total = ((ctx.functions || {}).functions || []).length;
  const functions = h("details", { class: "tc-functions" }, h("summary", {}, `Functions (${total})`), ...functionBrowser(ctx, insert), operatorsBlock(ctx));

  const config = card("tc-config", "txn-config-card", "Transaction control configuration", "fx", [
    labelled("Transaction control expression", box, { role: "txn-expression-field", hint: "Evaluated for every incoming row. It must return a transaction control constant; IIF and DECODE can choose between them. Fields, $parameters and the usual functions can be used in the condition." }),
    h("div", { class: "tc-statusline" }, status),
    messages,
    h("div", { class: "lkp-field" }, h("span", { class: "lkp-label" }, "Examples (click to use)"), examples),
    h("div", { class: "lkp-field" }, h("span", { class: "lkp-label" }, "Available transaction constants"), constantsBody),
    h("div", { class: "lkp-field" }, h("span", { class: "lkp-label" }, "Incoming fields"), fieldsBody),
    functions,
  ]);

  // ================================================================ C Behaviour
  const behaviour = card("tc-behaviour", "txn-behaviour-card", "How it works", "info", [
    h("p", { class: "lkp-hint" }, "Rows pass through unchanged and in order; no field is added or removed. The database target that follows commits or rolls back its own connection at the row where the expression says so. Rows still open at the end of the data are committed when the run ends successfully."),
    h("ul", { class: "tc-notes" },
      h("li", {}, "Link this node directly to a PostgreSQL or MySQL target. Other transformations belong before it."),
      h("li", {}, "The target's commit interval and truncate load cannot be combined with Transaction Control."),
      h("li", {}, "With several targets each commits on its own connection; there is no atomic commit across databases."),
      h("li", {}, "If the expression fails for a row, the run stops: transactions committed earlier stay, the open one is rolled back.")),
  ]);

  // ================================================================ last run
  const stats = h("div", { class: "tc-stats", "data-role": "txn-stats" });
  const drawStats = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, d = st && st.details;
    fill(stats, d && d.rows_evaluated !== undefined ? h("small", { class: "lkp-hint" },
      `Last run: ${d.rows_evaluated} rows evaluated · continue ${d.continued} · commit before ${d.commit_before} · commit after ${d.commit_after} · rollback before ${d.rollback_before} · rollback after ${d.rollback_after}.`) : null);
  };
  drawStats();
  refreshers.push(drawStats);

  drawChecks();
  if (ctx.onFields) ctx.onFields(refresh);
  return h("div", { class: "tc", "data-role": "txn-panel" }, general, config, behaviour, stats);
}
