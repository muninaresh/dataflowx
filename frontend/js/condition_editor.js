// The condition editor window (Router group conditions and Lookup advanced conditions).
// A list of conditions on the left (add, select, delete), the selected condition's expression in the middle, and on the right
// every DataFlowX function, the fields you can use, and the system variables and parameters, inserted at the cursor.
// Nothing here parses an expression: Validate asks the engine (through opts.validate), so there is no second parser in the browser.
// Save is available only after the CURRENT text has been validated successfully.
import { h, toast } from "./ui.js";
import { openModal } from "./modal.js";
import { errorsByNode } from "./model.js";
import { functionBrowser, operatorsBlock, insertAtCursor } from "./expr_editor.js";

/** Planner messages that say the node is not ready to be checked (as opposed to messages from the node's own settings). */
const NOT_READY = /has no input connected|has no downstream node|needs (an input|at least \d+ inputs)/;

/**
 * Turns the engine's answer for the whole draft mapping into an answer about this editor.
 * result: {errors, fields, meta}; belongs(message) -> true when the message is about what the editor edits;
 * indexOf(message) -> the 0-based condition number the message is about, or null.
 */
export function interpretDraft(result, nodeId, belongs, indexOf = () => null) {
  const all = errorsByNode((result && result.errors) || [])[nodeId] || [];
  const mine = all.filter(belongs);
  if (mine.length) return { ok: false, messages: mine.map((text) => ({ index: indexOf(text), text })), notes: [] };
  const reached = Array.isArray(((result && result.fields) || {})[nodeId]) || all.some((m) => !NOT_READY.test(m));
  if (!reached) {
    const upstream = ((result && result.errors) || []).filter((e) => !e.startsWith(`[${nodeId}]`)).slice(0, 3).map((e) => e.replace(/^\[[^\]]*\]\s*/, ""));
    return { ok: false, pending: true, messages: [{ index: null, text: "This cannot be fully checked yet because the input of this node is not ready. Fix these first:" }, ...upstream.map((text) => ({ index: null, text }))], notes: [] };
  }
  const others = all.filter((m) => !belongs(m) && !NOT_READY.test(m));
  return { ok: true, messages: [], notes: others.length ? [`Other settings of this node still have problems (${others.length}): see the node's properties.`] : [] };
}

/**
 * openConditionEditor({ title, intro, conditions, ctx, fieldSets, validate, onSave, minimum })
 *   conditions : [{expr}] the current conditions (copied: nothing changes until Save)
 *   fieldSets  : [{title, names, empty?, note?}] names that can be inserted
 *   validate   : async (conditions) -> {ok, messages: [{index|null, text}], notes?, pending?}
 *   onSave     : (conditions) => void, called only after a successful Validate
 */
export function openConditionEditor({ title, intro, conditions, ctx, fieldSets = [], validate, onSave, noun = "condition" }) {
  const initial = JSON.stringify((conditions || []).map((c) => c.expr || ""));
  const drafts = (conditions || []).map((c) => ({ expr: c.expr || "" }));
  let sel = drafts.length ? 0 : -1, result = null, busy = false, pick = "functions", formula = null;
  const snapshot = () => JSON.stringify(drafts.map((d) => d.expr));
  const fresh = () => (result && result.snapshot === snapshot() ? result : null);
  const dirty = () => snapshot() !== initial;

  const listEl = h("div", { class: "condlist", role: "listbox", "aria-label": "Conditions", "data-role": "cond-list" });
  const midEl = h("div", { class: "condmid" });
  const pickEl = h("div", { class: "expicker condpick", "data-role": "cond-picker" });
  const resultEl = h("div", { class: "exresult", "data-role": "cond-result", role: "status", "aria-live": "polite" });
  const validateBtn = h("button", { class: "btn", type: "button", "data-action": "cond-validate", on: { click: () => runValidate() } }, "Validate");
  const saveBtn = h("button", { class: "btn primary", type: "button", "data-action": "cond-save", disabled: true, title: "Available once the conditions have been validated", on: { click: save } }, "Save");
  const cancelBtn = h("button", { class: "btn", type: "button", "data-action": "cond-cancel", on: { click: () => modal.close(false) } }, "Cancel");

  const modal = openModal({
    title, wide: true, label: title,
    onClose: () => !(dirty() && !window.confirm("Discard your changes to these conditions?")),
    body: h("div", { class: "condwin" }, intro ? h("p", { class: "help condintro" }, intro) : null, h("div", { class: "condgrid" }, listEl, midEl, pickEl), resultEl),
    footer: [validateBtn, saveBtn, cancelBtn, h("small", { class: "help" }, "Validate checks every condition with the engine. Save keeps them and closes this window.")],
  });

  function statusOf(i) {
    const r = fresh();
    if (!r) return null;
    if (r.messages.some((m) => m.index === i)) return "bad";
    return r.ok ? "good" : null;
  }

  function drawList() {
    listEl.replaceChildren(
      ...drafts.map((d, i) => {
        const st = statusOf(i);
        return h("div", { class: `conditem${i === sel ? " active" : ""}` },
          h("button", { class: "condpick-btn", type: "button", role: "option", "aria-selected": i === sel ? "true" : "false", "data-cond-index": String(i), title: d.expr || "(empty)", on: { click: () => { sel = i; draw(); } } },
            h("span", { class: "condnum" }, `${i + 1}`), h("span", { class: "condtext" }, d.expr.trim() ? d.expr.trim().replace(/\s+/g, " ") : "(empty)"),
            st === "bad" ? h("span", { class: "bad", title: "This condition has a problem" }, "⚠") : st === "good" ? h("span", { class: "good" }, "✓") : null),
          h("button", { class: "x", type: "button", title: `Delete ${noun} ${i + 1}`, "data-action": "cond-delete", "data-cond-index": String(i), on: { click: () => remove(i) } }, "×"));
      }),
      h("button", { class: "add", type: "button", "data-action": "cond-add", on: { click: add } }, `+ Add ${noun}`));
  }

  function drawMid() {
    if (sel < 0 || !drafts[sel]) {
      formula = null;
      midEl.replaceChildren(h("p", { class: "help", "data-role": "cond-none" }, `No ${noun}s yet. Click “+ Add ${noun}” to write one.`));
      return;
    }
    const d = drafts[sel];
    formula = h("textarea", { class: "formula", rows: 7, spellcheck: "false", "data-role": "cond-formula", "aria-label": `Expression of ${noun} ${sel + 1}`, value: d.expr,
      placeholder: "Write the expression, or insert functions and fields from the lists. It must give true or false. Example: AMOUNT > 1000 AND STATUS = 'OPEN'" });
    formula.addEventListener("input", (e) => { d.expr = e.target.value; touchState(); });
    formula.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); runValidate(); } });
    midEl.replaceChildren(h("label", { class: "field" }, h("span", { class: "flabel" }, `${noun[0].toUpperCase()}${noun.slice(1)} ${sel + 1}`), formula));
  }

  function drawPick() {
    const insert = (text, back = 0) => insertAtCursor(formula, text, back);
    const tabs = h("div", { class: "picktabs", role: "tablist" }, [["functions", "Functions"], ["fields", "Fields"], ["system", "System variables"]].map(([k, label]) =>
      h("button", { class: `picktab${pick === k ? " active" : ""}`, type: "button", role: "tab", "data-pick": k, on: { click: () => { pick = k; drawPick(); } } }, label)));
    let body;
    if (pick === "fields") {
      body = h("div", { class: "pickbody" }, ...fieldSets.map((set) => h("div", { class: "pgroup", "data-group": set.title },
        h("h5", {}, set.title), set.note ? h("small", { class: "help" }, set.note) : null,
        set.names && set.names.length
          ? h("div", { class: "chips" }, set.names.map((n) => h("button", { class: "chip", type: "button", "data-insert": n, title: `Insert ${n}`, on: { click: () => insert(n) } }, n)))
          : h("small", { class: "help" }, set.empty || "none"))));
    } else if (pick === "system") {
      const sys = (ctx.functions && ctx.functions.system_variables) || [], params = ctx.parameters ? ctx.parameters() : [];
      const row = (name, note) => h("div", { class: "sysvar" }, h("button", { class: "chip", type: "button", "data-insert": name, title: `Insert ${name}`, on: { click: () => insert(name) } }, name), h("small", { class: "help" }, note));
      body = h("div", { class: "pickbody" },
        h("div", { class: "pgroup", "data-group": "System variables" }, h("h5", {}, "System variables"), ...(sys.length ? sys.map((v) => row(v.name, `${v.type}: ${v.description}`)) : [h("small", { class: "help" }, "none listed")])),
        h("div", { class: "pgroup", "data-group": "Mapping parameters" }, h("h5", {}, "Mapping parameters"), ...(params.length ? params.map((q) => row(`$${q.name}`, q.type || "string")) : [h("small", { class: "help" }, "none: add parameters on the Mapping tab")])));
    } else {
      body = h("div", { class: "pickbody" }, ...functionBrowser(ctx, insert, { search: true }), operatorsBlock(ctx));
    }
    pickEl.replaceChildren(tabs, body);
  }

  function drawResult() {
    const r = fresh();
    resultEl.replaceChildren(...(busy ? [h("small", { class: "help" }, "Checking…")]
      : !r ? []
        : r.ok ? [h("p", { class: "good", "data-role": "cond-valid" }, "✓ Every condition is valid. Click Save to keep them."), ...(r.notes || []).map((n) => h("small", { class: "warn" }, n))]
          : [h("ul", { class: "errors", "data-role": "cond-errors" }, r.messages.map((m) => h("li", {}, m.index !== null && m.index !== undefined ? `${noun[0].toUpperCase()}${noun.slice(1)} ${m.index + 1}: ${m.text}` : m.text))),
            h("small", { class: "help" }, "The window stays open and your text is kept: correct it and click Validate again.")]));
    const ok = !!(r && r.ok) && !busy;
    if (ok) saveBtn.removeAttribute("disabled"); else saveBtn.setAttribute("disabled", "");
    if (busy) validateBtn.setAttribute("disabled", ""); else validateBtn.removeAttribute("disabled");
  }

  const touchState = () => { drawList(); drawResult(); };
  function draw() { drawList(); drawMid(); drawPick(); drawResult(); }

  function add() { drafts.push({ expr: "" }); sel = drafts.length - 1; draw(); if (formula && formula.focus) formula.focus(); }
  function remove(i) {
    drafts.splice(i, 1);
    sel = drafts.length ? Math.min(sel > i ? sel - 1 : sel, drafts.length - 1) : -1;
    draw();
  }

  async function runValidate() {
    if (busy) return;
    busy = true; drawResult();
    let res;
    try { res = await validate(drafts.map((d) => ({ expr: d.expr }))); }
    catch (e) { res = { ok: false, messages: [{ index: null, text: `The conditions could not be checked: ${e.message}` }] }; }
    busy = false;
    result = { ...res, messages: res.messages || [], snapshot: snapshot() };
    drawList(); drawResult();
  }

  function save() {
    const r = fresh();
    if (!r || !r.ok) return;
    onSave(drafts.map((d) => ({ expr: d.expr })));
    toast("Conditions saved", "ok");
    modal.close(true);
  }

  draw();
  return { modal, drafts, validate: runValidate };
}
