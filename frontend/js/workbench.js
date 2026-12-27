// M46: UI pieces shared by the SQL Editor and the File Explorer: code editor, tabs, splitters, context menu, dialogs, downloads.
import { h, mount, toast } from "./ui.js";
import { icon } from "./components.js";
import { openModal } from "./modal.js";
import { session } from "./api.js";

let cmPromise = null;
const loadCm = () => (cmPromise ||= import("./vendor/codemirror.js"));

/** One CodeMirror view; each open tab keeps its own state (text, selection, undo history). */
export async function codeView(parent, { onChange, keys = [] }) {
  const cm = await loadCm();
  const states = new Map();
  let key = null;
  // The page's Content-Security-Policy forbids <style> elements. Inside a shadow root CodeMirror uses constructed style sheets instead, which it allows.
  const shadow = parent.shadowRoot || parent.attachShadow({ mode: "open" });
  shadow.replaceChildren();
  const view = new cm.EditorView({ parent: shadow, root: shadow });
  const theme = cm.EditorView.theme({ "&": { height: "100%", fontSize: "13px", textAlign: "left" }, ".cm-scroller": { overflow: "auto", fontFamily: "var(--mono)" } });
  const language = (lang, dialect, schema) => {
    if (lang === "sql") return cm.sql({ dialect: dialect === "mysql" ? cm.MySQL : dialect === "postgres" ? cm.PostgreSQL : cm.StandardSQL, schema: schema || {}, upperCaseKeywords: true });
    if (["shell", "toml", "properties"].includes(lang)) return cm.StreamLanguage.define(cm[lang]);
    return cm[lang] ? cm[lang]() : [];
  };
  const make = (k, { value, lang, dialect, schema, readOnly }) => {
    const box = new cm.Compartment();
    const state = cm.EditorState.create({ doc: value, extensions: [
      cm.Prec.highest(cm.keymap.of([...keys, { key: "Mod-h", preventDefault: true, run: cm.openSearchPanel }])),
      cm.basicSetup, theme, cm.keymap.of([cm.indentWithTab]), box.of(language(lang, dialect, schema)),
      cm.EditorState.readOnly.of(!!readOnly),
      cm.EditorView.updateListener.of((u) => { if (u.docChanged) onChange(k, u.state.doc.toString()); }),
    ] });
    return { state, box, lang };
  };
  return {
    open(k, opts) {
      if (k === key) return;                              // already showing: keep it as it is
      if (key && states.has(key)) states.get(key).state = view.state;
      key = k;
      if (!states.has(k)) states.set(k, make(k, opts));
      view.setState(states.get(k).state);
    },
    forget(k) { states.delete(k); if (key === k) key = null; },
    setSchema(dialect, schema) { const s = states.get(key); if (s) view.dispatch({ effects: s.box.reconfigure(language("sql", dialect, schema)) }); },
    text: () => view.state.doc.toString(),
    setText(t) { view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: t } }); },
    selection() { const r = view.state.selection.main; return view.state.sliceDoc(r.from, r.to); },
    cursor: () => view.state.selection.main.head,
    focus: () => view.focus(),
    find: () => cm.openSearchPanel(view),
    comment: () => cm.toggleComment(view),
    complete: () => cm.startCompletion(view),
    undo: () => cm.undo(view),
    redo: () => cm.redo(view),
    destroy: () => view.destroy(),
  };
}

export function tabStrip(el, tabs, active, { onSelect, onClose, onRename, dirty, onNew, fixed }) {
  mount(el,
    fixed ? h("button", { class: `wb-tab${active === null ? " on" : ""}`, type: "button", "data-role": "wb-fixed-tab", on: { click: () => onSelect(null) } }, fixed) : null,
    tabs.map((t) => h("div", { class: `wb-tab${t.id === active ? " on" : ""}`, "data-tab": t.name },
      h("button", { type: "button", class: "wb-tabname", title: t.path || (onRename ? "Double-click to rename" : t.name), on: { click: () => onSelect(t.id), dblclick: () => onRename && onRename(t) } },
        t.name, dirty(t) ? h("span", { class: "wb-dirty", title: "Unsaved changes" }, " ●") : null),
      h("button", { type: "button", class: "wb-x", "aria-label": `Close ${t.name}`, "data-action": "close-tab", on: { click: () => onClose(t) } }, "×"))),
    onNew ? h("button", { type: "button", class: "iconbtn", title: "New tab", "aria-label": "New tab", "data-action": "new-tab", on: { click: onNew } }, icon("plus", 16)) : null);
}

/** A drag handle that resizes `target` (width or height). `sign` -1 when the target lies after the handle. Arrow keys work too. */
export function splitter(target, axis, sign = 1) {
  const horizontal = axis === "x";
  const el = h("div", { class: `wb-split ${axis}`, role: "separator", tabindex: "0", "aria-orientation": horizontal ? "vertical" : "horizontal", "aria-label": "Resize panel" });
  const size = () => (horizontal ? target.getBoundingClientRect().width : target.getBoundingClientRect().height);
  const set = (v) => { const limit = (horizontal ? window.innerWidth : window.innerHeight) * 0.7; const px = `${Math.round(Math.max(120, Math.min(limit, v)))}px`; target.style.flexBasis = px; };
  el.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const start = horizontal ? e.clientX : e.clientY, from = size();
    const move = (ev) => set(from + sign * ((horizontal ? ev.clientX : ev.clientY) - start));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  });
  el.addEventListener("keydown", (e) => {
    const d = { ArrowLeft: -24, ArrowUp: -24, ArrowRight: 24, ArrowDown: 24 }[e.key];
    if (d) { e.preventDefault(); set(size() + sign * d); }
  });
  return el;
}

let menuEl = null;
const closeMenu = () => { if (menuEl) { menuEl.remove(); menuEl = null; document.removeEventListener("pointerdown", outside, true); } };
const outside = (e) => { if (menuEl && !menuEl.contains(e.target)) closeMenu(); };
/** items: [label, action, danger] */
export function contextMenu(event, items) {
  event.preventDefault();
  event.stopPropagation();
  closeMenu();
  menuEl = h("div", { class: "wb-menu", role: "menu", "data-role": "context-menu" }, items.filter(Boolean).map(([label, action, danger]) =>
    h("button", { type: "button", role: "menuitem", class: danger ? "danger" : "", on: { click: () => { closeMenu(); action(); } } }, label)));
  menuEl.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });
  document.body.appendChild(menuEl);
  const r = menuEl.getBoundingClientRect();
  const at = event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : { x: event.target.getBoundingClientRect().left, y: event.target.getBoundingClientRect().bottom };
  menuEl.style.left = `${Math.max(4, Math.min(at.x, window.innerWidth - r.width - 4))}px`;
  menuEl.style.top = `${Math.max(4, Math.min(at.y, window.innerHeight - r.height - 4))}px`;
  menuEl.firstChild?.focus();
  document.addEventListener("pointerdown", outside, true);
}
export const closeContextMenu = closeMenu;

function dialog(title, body, okLabel, danger, read) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (done) return; done = true; resolve(v); m.close(true); };
    const submit = () => { const v = read(); if (v !== undefined) finish(v); };
    const m = openModal({ title, body, onClose: () => { done = true; resolve(null); return true; }, footer: [
      h("button", { class: `btn ${danger ? "danger" : "primary"}`, type: "button", "data-action": "dialog-ok", on: { click: submit } }, okLabel),
      h("button", { class: "btn", type: "button", "data-action": "dialog-cancel", on: { click: () => finish(null) } }, "Cancel")] });
    const input = m.el.querySelector?.("input");
    if (input) { input.focus(); input.select(); input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); }); }
  });
}
export const confirmBox = async (title, lines, okLabel = "OK", danger = true) => !!(await dialog(title, [].concat(lines).map((l) => h("p", {}, l)), okLabel, danger, () => true));
export function promptBox(title, label, value = "", check = () => null) {
  const input = h("input", { type: "text", value, "data-role": "dialog-input" });
  const error = h("p", { class: "wb-error", role: "alert" });
  return dialog(title, [h("label", { class: "field" }, h("span", { class: "flabel" }, label), input), error], "OK", false, () => {
    const problem = check(input.value);
    error.textContent = problem || "";
    return problem ? undefined : input.value.trim();
  });
}

export async function authFetch(path, options = {}) {
  const s = session.get();
  const res = await fetch(`/api/v1${path}`, { ...options, headers: { Authorization: `Bearer ${s.token}`, "X-Org-Id": s.orgId, ...(options.headers || {}) } });
  if (!res.ok) {
    let message = `request failed (${res.status})`;
    try { const d = (await res.json()).detail; if (typeof d === "string") message = d; } catch { /* not JSON */ }
    throw new Error(message);
  }
  return res;
}
export async function download(path, filename) {
  const url = URL.createObjectURL(await (await authFetch(path)).blob());
  const a = h("a", { href: url, download: filename });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied", "ok"); }
  catch { toast("The browser refused access to the clipboard", "error"); }
}
export const fail = (e) => toast(e.message || String(e), "error");
/** Keeps a rejected promise from an event handler visible to the user. */
export const safely = (fn) => (...args) => Promise.resolve(fn(...args)).catch(fail);
export const storage = {
  key: (name) => { const s = session.get() || {}; return `dfx.m46.${name}.${s.orgId || ""}.${s.email || ""}`; },
  load(name) { try { return JSON.parse(localStorage.getItem(this.key(name))); } catch { return null; } },
  save(name, value) { try { localStorage.setItem(this.key(name), JSON.stringify(value)); } catch { /* storage full or blocked: drafts are not remembered */ } },
};
