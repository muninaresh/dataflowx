// The Expression node's port helpers and its Expression tab (M10).
//   * kindOf / KIND_HELP / portProblem / checksFor: the one definition of what a port is and what is wrong with it (the port table
//     and the Expression tab both use it).
//   * functionBrowser: the one function list (categories, descriptions, examples); the older Filter / Expression helpers use it too.
//   * expressionEditor: pick a port, edit ITS expression, insert functions, ports and system variables at the cursor, Validate, OK.
// Nothing here parses or evaluates an expression: Validate asks the engine (through ctx.checkExpression), so there is no second parser.
import { h, toast } from "./ui.js";
import { errorsByNode } from "./model.js";

// ---------------------------------------------------------------- ports: kind, help, checks
export const kindOf = (p) => (p.variable ? "variable" : p.input && p.output ? "pass-through" : p.input ? "input" : p.output ? "output" : "unset");
export const KIND_HELP = {
  "pass-through": "Input and Output: the incoming value goes straight through.",
  input: "Input only: expressions can read it, but it does not leave this node.",
  output: "Output: a calculated field that leaves this node.",
  variable: "Variable: an internal helper for the ports below it. It never leaves this node: expose it through an output port.",
  unset: "Tick Input, Output or Variable.",
};
/** The short port-type labels used everywhere in the Expression UI. The long wording stays available as a tooltip (KIND_HELP). */
export const BADGE_LABEL = { input: "IN", output: "OUT", "pass-through": "IN/OUT", variable: "VAR", unset: "—" };
/** A compact coloured port-type badge (the colour is on the badge only, never on a whole row). */
export const badge = (kind, extraClass = "", attrs = {}) => h("span", { class: `kindbadge kb-${kind}${extraClass ? ` ${extraClass}` : ""}`, title: KIND_HELP[kind], "data-kind": kind, ...attrs }, BADGE_LABEL[kind]);
/** One short word for ports that only read or pass the incoming field, instead of a sentence in every row. */
export const SHORT_NOTE = { "pass-through": "pass-through", input: "input only", unset: "" };

/**
 * The datatype to show for a port: input and pass-through ports show the ORIGINAL incoming type (ctx.incomingTypes), a calculated port
 * its declared datatype, or "auto" when none is chosen (the expression's own result type is kept).
 */
export function portDatatype(ctx, node, p) {
  if (p.input && !p.variable) {
    const t = ctx.incomingTypes ? (ctx.incomingTypes(node) || {})[p.name] : null;
    return { type: t || null, label: t || "unknown", source: "incoming", title: t ? `Incoming datatype: ${t}` : "The incoming datatype is not known yet (for example a SQL override, or an input that is not connected)." };
  }
  return { type: p.type || null, label: p.type || "auto", source: p.type ? "declared" : "auto", title: p.type ? `Result converted to ${p.type}` : "Auto: the result keeps the datatype the expression produces." };
}

/** Names of other ports that a formula mentions (a plain word match, text inside quotes ignored; the engine does the real parsing). */
export function referencedPorts(text, ports, self) {
  const words = new Set(String(text || "").replace(/'(?:[^']|'')*'/g, " ").match(/[A-Za-z_][A-Za-z0-9_]*/g) || []);
  return ports.filter((q) => q !== self && q.name && words.has(q.name));
}
/** A port with an expression of its own: a calculated output or a variable. Input and pass-through ports only read the incoming field. */
export const isCalculated = (p) => (p.output || p.variable) && !p.input;

/** What the designer can tell about port `i` without asking the server (same rules as M8). Empty text means no problem. */
export function portProblem(ports, i, incoming) {
  const p = ports[i];
  if (!p.input && !p.output && !p.variable) return "Tick Input, Output or Variable.";
  if (!p.name) return "Give the port a name.";
  if (ports.some((q, j) => j !== i && q.name === p.name)) return "Another port has this name.";
  if ((p.output || p.variable) && !p.input && !p.expr) return "This port needs an expression.";
  if (p.input && !p.variable && incoming && incoming.length && !incoming.includes(p.name)) return "This is not an incoming field.";
  return "";
}

const esc = (s) => String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** Matches the engine's messages about one port: "port X ...", "input port 'X' ...", "port name 'X' ...". */
export const portRegex = (name) => new RegExp(`\\bport (?:name )?'?${esc(name)}'?(?![A-Za-z0-9_])`);

/** Checks to show for port `i`: the designer's own check first, otherwise whatever the engine last said about this port. */
export function checksFor(ctx, node, i) {
  const ports = node.config.ports, p = ports[i];
  const own = portProblem(ports, i, ctx.fields("in"));
  if (own) return [own];
  if (!p.name || !ctx.engineMessages) return [];
  const re = portRegex(p.name);
  return ctx.engineMessages(node).filter((m) => re.test(m));
}

/**
 * Turns the engine's answer for the whole (draft) mapping into an answer about ONE port.
 * result: {errors: ["[node] message", ...], fields: {node: [names] | null}} as returned by the analyze call.
 */
export function interpretCheck(result, nodeId, portName) {
  const errors = (result && result.errors) || [];
  const mine = errorsByNode(errors)[nodeId] || [];
  const re = portRegex(portName);
  const about = mine.filter((m) => re.test(m));
  if (about.length) return { ok: false, messages: about };
  const reached = Array.isArray(((result && result.fields) || {})[nodeId]) || mine.some((m) => /\bport\b|no output ports/.test(m));
  if (!reached) {
    return { ok: false, pending: true, messages: ["This expression cannot be fully checked yet because the input of this node is not ready. Fix these first:", ...errors.slice(0, 3).map((e) => e.replace(/^\[[^\]]*\]\s*/, ""))] };
  }
  const others = mine.filter((m) => !re.test(m));
  return { ok: true, messages: [], notes: others.length ? [`Other ports of this node still have problems (${others.length}): see the Ports tab.`] : [] };
}

/** One per Expression node: which sub-tab is open, which port is selected, and every unconfirmed draft (kept per port, so switching never loses work). */
export const newEditorState = () => ({ view: "ports", port: null, pick: "functions", drafts: new Map(), checks: new Map(), busy: null });
export const hasDraft = (ed, p) => ed.drafts.has(p) && ed.drafts.get(p) !== (p.expr || "");

// ---------------------------------------------------------------- inserting text at the cursor
export function insertAtCursor(el, text, cursorBack = 0) {
  if (!el) return false;
  const start = el.selectionStart ?? el.value.length, end = el.selectionEnd ?? start;   // the selection survives the textarea losing focus
  el.value = el.value.slice(0, start) + text + el.value.slice(end);
  const pos = start + text.length - cursorBack;
  if (el.setSelectionRange) el.setSelectionRange(pos, pos);
  if (el.dispatchEvent) el.dispatchEvent(new Event("input", { bubbles: true }));
  if (el.focus) el.focus();
  return true;
}

// ---------------------------------------------------------------- functions and operators (the single function list)
/** [info, list]: the grouped function chips and the box that explains the function you point at. `insert(text, cursorBack)` is called on click. */
export function functionBrowser(ctx, insert, { search = false } = {}) {
  const spec = ctx.functions || { functions: [], operators: [] };
  const info = h("div", { class: "fninfo", "data-role": "fn-info" }, "Click a function to insert it; its description appears here.");
  const list = h("div", { class: "fnlist" });
  const show = (f) => info.replaceChildren(h("strong", {}, f.signature), h("div", {}, f.description), h("code", {}, `Example: ${f.example}`));
  const draw = (query = "") => {
    const q = query.trim().toLowerCase();
    const fns = q ? spec.functions.filter((f) => `${f.name} ${f.category} ${f.description}`.toLowerCase().includes(q)) : spec.functions;
    const cats = [...new Set(fns.map((f) => f.category))];
    list.replaceChildren(...(cats.length
      ? cats.map((cat) => h("div", { class: "fncat" }, h("h5", {}, cat),
        h("div", { class: "chips" }, fns.filter((f) => f.category === cat).map((f) => h("button", {
          class: "chip fn", type: "button", "data-fn": f.name, title: `${f.signature}: ${f.description}`,
          on: { click: () => { show(f); insert(`${f.name}()`, 1); }, mouseenter: () => show(f), focus: () => show(f) },
        }, f.name)))))
      : [h("small", { class: "help" }, "No function matches.")]));
  };
  draw();
  const box = search ? h("input", { type: "text", placeholder: `Search ${spec.functions.length} functions`, "data-role": "fn-search", "aria-label": "Search functions", on: { input: (e) => draw(e.target.value) } }) : null;
  return [box, info, list].filter(Boolean);
}

export function operatorsBlock(ctx) {
  const spec = ctx.functions || { operators: [] };
  return h("details", {}, h("summary", {}, "Operators and syntax"),
    h("div", { class: "ops" }, (spec.operators || []).map((o) => h("div", {}, h("strong", {}, `${o.group}: `), h("code", {}, o.symbols), ` ${o.help}`))));
}

// ---------------------------------------------------------------- the Expression tab
/**
 * ctx needs: fields(port), functions, touch, refreshPanel, checkExpression(node, port, text) -> Promise<{ok, messages, notes?}>,
 *            parameters() -> [{name, type, default}], engineMessages(node) -> [message].
 * ed is the node's editor state (newEditorState()).
 */
export function expressionEditor({ ctx, node, ed }) {
  const c = node.config;
  const box = h("div", { class: "exprtab", "data-role": "expression-tab" });
  let formula = null, okBtn = null, resultEl = null, validateBtn = null, switcherEl = null, refsEl = null;

  const current = () => {
    if (!c.ports.includes(ed.port) || !isCalculated(ed.port)) ed.port = c.ports.find(isCalculated) || null;
    return ed.port;
  };
  const draftOf = (p) => (ed.drafts.has(p) ? ed.drafts.get(p) : p.expr || "");
  const freshCheck = (p) => { const k = ed.checks.get(p); return k && k.text === draftOf(p) ? k : null; };

  // ---- left: every port, with its type and state, always visible so you can jump between expressions
  function fillSwitcher() {
    const sel = current();
    switcherEl.replaceChildren(...c.ports.map((p, i) => {
      const kind = kindOf(p), problems = checksFor(ctx, node, i);
      const usable = isCalculated(p), dt = portDatatype(ctx, node, p);
      return h("button", { class: `exportitem kind-${kind}${p === sel ? " active" : ""}`, type: "button", role: "option", "aria-selected": p === sel ? "true" : "false", disabled: !usable,
        "data-expr-port": p.name || "", title: usable ? (problems[0] || KIND_HELP[kind]) : "No expression needed: this port only reads or passes the incoming field.", on: { click: () => { ed.port = p; draw(); } } },
      badge(kind), h("span", { class: "exname" }, p.name || "(unnamed)"), h("span", { class: "ctype", title: dt.title }, dt.label),
      hasDraft(ed, p) ? h("span", { class: "edited", title: "Edited, not confirmed yet" }, "✎") : problems.length ? h("span", { class: "bad", title: problems[0] }, "⚠") : null);
    }));
  }

  // ---- datatypes of the other ports the formula uses: a reference while you choose the datatype of a new variable or output
  function fillRefs(p) {
    if (!refsEl) return;
    const used = referencedPorts(draftOf(p), c.ports, p);
    refsEl.replaceChildren(...(used.length
      ? [h("small", { class: "help" }, "Datatypes of the ports used: "), ...used.map((q) => { const dt = portDatatype(ctx, node, q); return h("span", { class: "chip static", title: dt.title, "data-ref": q.name }, `${q.name} · ${dt.label}`); })]
      : []));
  }

  // ---- centre: port name, type, checks, and the formula of the selected port
  function updateActions() {
    const p = current();
    if (!p || !resultEl) return;
    const chk = freshCheck(p);
    if (chk && chk.ok) okBtn.removeAttribute("disabled"); else okBtn.setAttribute("disabled", "");
    if (ed.busy === p) validateBtn.setAttribute("disabled", ""); else validateBtn.removeAttribute("disabled");
    resultEl.replaceChildren(...(ed.busy === p ? [h("small", { class: "help" }, "Checking…")]
      : !chk ? []
        : chk.ok ? [h("p", { class: "good", "data-role": "expr-valid" }, "✓ The expression is valid. Click OK to confirm it."), ...(chk.notes || []).map((n) => h("small", { class: "warn" }, n))]
          : [h("ul", { class: "errors", "data-role": "expr-errors" }, chk.messages.map((m) => h("li", {}, m))), h("small", { class: "help" }, "The editor stays open and your expression is kept: correct it and click Validate again.")]));
  }

  async function validate() {
    const p = current();
    if (!p || ed.busy) return;
    const text = draftOf(p);
    ed.busy = p; updateActions();
    let res;
    try { res = await ctx.checkExpression(node, p, text); } catch (e) { res = { ok: false, messages: [`The expression could not be checked: ${e.message}`] }; }
    ed.busy = null;
    ed.checks.set(p, { text, ...res });
    updateActions();
  }

  function confirmOk() {
    const p = current(), chk = p && freshCheck(p);
    if (!chk || !chk.ok) return;
    p.expr = draftOf(p);
    ed.drafts.delete(p); ed.checks.delete(p);
    ctx.touch();
    ed.view = "ports";
    toast(`Expression for ${p.name} confirmed`, "ok");
    ctx.refreshPanel();
  }

  function cancel() {
    const p = current();
    if (p && hasDraft(ed, p) && !window.confirm("Discard your changes to this expression?")) return;
    if (p) { ed.drafts.delete(p); ed.checks.delete(p); }
    ed.view = "ports";
    ctx.refreshPanel();
  }

  function center(p) {
    const i = c.ports.indexOf(p), kind = kindOf(p), problems = checksFor(ctx, node, i);
    const head = h("div", { class: "exmeta-row" },
      h("div", { class: "exmeta" }, h("span", { class: "flabel" }, "Port name"), h("strong", { "data-role": "expr-port-name" }, p.name || "(unnamed)")),
      h("div", { class: "exmeta" }, h("span", { class: "flabel" }, "Port type"), h("span", {}, badge(kind, "", { "data-role": "expr-port-type" }), h("small", { class: "help", title: portDatatype(ctx, node, p).title }, ` datatype: ${portDatatype(ctx, node, p).label}`))),
      h("div", { class: "exmeta grow" }, h("span", { class: "flabel" }, "Checks"),
        problems.length ? h("ul", { class: "errors tight", "data-role": "expr-port-checks" }, problems.map((m) => h("li", {}, m))) : h("span", { class: "good", "data-role": "expr-port-checks" }, "✓ No problems found")));
    formula = h("textarea", { class: "formula", rows: 6, spellcheck: "false", "data-role": "formula", "data-port": p.name || "", "aria-label": `Expression for ${p.name || "this port"}`,
      placeholder: "Write the expression, or insert functions, ports and system variables from the lists. Example: UPPER(TRIM(NAME))", value: draftOf(p) });
    formula.addEventListener("input", (e) => {
      ed.drafts.set(p, e.target.value);
      if (!hasDraft(ed, p)) ed.drafts.delete(p);
      updateActions(); fillSwitcher(); fillRefs(p);
    });
    formula.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); validate(); } });
    validateBtn = h("button", { class: "btn", type: "button", "data-action": "expr-validate", on: { click: validate } }, "Validate");
    okBtn = h("button", { class: "btn primary", type: "button", "data-action": "expr-ok", disabled: true, title: "Available once the expression has been validated", on: { click: confirmOk } }, "OK");
    resultEl = h("div", { class: "exresult", "data-role": "expr-result", role: "status", "aria-live": "polite" });
    refsEl = h("div", { class: "exrefs", "data-role": "expr-refs" });
    fillRefs(p);
    return h("div", { class: "excenter" }, head,
      h("label", { class: "field" }, h("span", { class: "flabel" }, `Expression for ${p.name || "this port"}`), formula),
      refsEl,
      h("div", { class: "exbuttons" }, validateBtn, okBtn, h("button", { class: "btn", type: "button", "data-action": "expr-cancel", on: { click: cancel } }, "Cancel"),
        h("small", { class: "help" }, "Validate checks it with the engine. OK saves it to the port and returns to the Ports tab.")),
      resultEl);
  }

  // ---- right: functions, ports and system variables, inserted at the cursor
  function picker(p) {
    const insert = (text, back = 0) => insertAtCursor(formula, text, back);
    const body = h("div", { class: "pickbody" });
    const idx = c.ports.indexOf(p);
    const portChip = (q, j) => {
      const ok = q !== p && (!isCalculated(q) || j < idx);
      return h("button", { class: `chip portchip kind-${kindOf(q)}`, type: "button", "data-insert": q.name, "data-port-kind": kindOf(q), disabled: !ok,
        title: ok ? `Insert ${q.name} (${portDatatype(ctx, node, q).label})` : q === p ? "This is the port you are editing." : `${q.name} is defined below this port: move it above to use it.`, on: { click: () => insert(q.name) } },
      q.name, h("span", { class: "ctype" }, portDatatype(ctx, node, q).label));
    };
    const portGroup = (title, kinds, empty) => {
      const mine = c.ports.map((q, j) => [q, j]).filter(([q]) => q.name && kinds.includes(kindOf(q)));
      return h("div", { class: "pgroup", "data-group": title }, h("h5", {}, title),
        mine.length ? h("div", { class: "chips" }, mine.map(([q, j]) => portChip(q, j))) : h("small", { class: "help" }, empty));
    };
    const draw = () => {
      for (const b of [...tabs.children]) b.classList.remove("active");
      [...tabs.children].find((b) => b.getAttribute("data-pick") === ed.pick).classList.add("active");
      if (ed.pick === "ports") {
        body.replaceChildren(
          portGroup("Input ports", ["input", "pass-through"], "none: add the incoming fields on the Ports tab"),
          portGroup("Output ports", ["output"], "none yet"),
          portGroup("Variable ports", ["variable"], "none yet"),
          h("small", { class: "help" }, "Inputs can always be used. A calculated port can use only the ports above it."));
      } else if (ed.pick === "system") {
        const sys = (ctx.functions && ctx.functions.system_variables) || [], params = ctx.parameters ? ctx.parameters() : [];
        const row = (name, note) => h("div", { class: "sysvar" }, h("button", { class: "chip", type: "button", "data-insert": name, title: `Insert ${name}`, on: { click: () => insert(name) } }, name), h("small", { class: "help" }, note));
        body.replaceChildren(
          h("div", { class: "pgroup", "data-group": "System variables" }, h("h5", {}, "System variables"),
            ...(sys.length ? sys.map((v) => row(v.name, `${v.type}: ${v.description}`)) : [h("small", { class: "help" }, "The server did not list any: rebuild the backend so it matches this version.")])),
          h("div", { class: "pgroup", "data-group": "Mapping parameters" }, h("h5", {}, "Mapping parameters"),
            ...(params.length ? params.map((q) => row(`$${q.name}`, `${q.type || "string"}${q.default !== undefined && q.default !== "" ? `, default ${q.default}` : ""}`)) : [h("small", { class: "help" }, "none: add parameters on the Mapping tab")])));
      } else {
        body.replaceChildren(...functionBrowser(ctx, insert, { search: true }), operatorsBlock(ctx));
      }
    };
    const tabs = h("div", { class: "picktabs", role: "tablist" }, [["functions", "Functions"], ["ports", "Ports"], ["system", "System variables"]].map(([k, label]) =>
      h("button", { class: "picktab", type: "button", role: "tab", "data-pick": k, on: { click: () => { ed.pick = k; draw(); } } }, label)));
    draw();
    return h("div", { class: "expicker", "data-role": "expression-picker" }, tabs, body);
  }

  function draw() {
    const p = current();
    switcherEl = h("div", { class: "exports", role: "listbox", "aria-label": "Ports" });
    if (!p) {
      box.replaceChildren(h("p", { class: "help" }, "No port needs an expression yet. Add an Output or Variable port on the Ports tab, then come back to write its expression."));
      return;
    }
    fillSwitcher();
    const mid = center(p);
    box.replaceChildren(h("div", { class: "exgrid" }, switcherEl, mid, isCalculated(p) ? picker(p) : null));
    updateActions();
  }
  draw();
  box.redraw = draw;
  return box;
}
