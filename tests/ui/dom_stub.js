// A minimal stand-in for the browser DOM, enough to run the page code in Node and catch crashes and wiring mistakes.
class TextNode { constructor(t) { this.data = String(t); this.parentNode = null; } get textContent() { return this.data; } }
export class El {
  constructor(tag, ns) { this.tagName = tag; this.ns = ns; this.attrs = {}; this.listeners = {}; this.childNodes = []; this.parentNode = null; this.value = ""; this.checked = false; this.style = {}; }
  get children() { return this.childNodes.filter((n) => n instanceof El); }
  get classList() { const me = this; const cls = () => (me.attrs.class || "").split(/\s+/).filter(Boolean);
    return { contains: (c) => cls().includes(c), add: (c) => me.setAttribute("class", [...new Set([...cls(), c])].join(" ")), remove: (c) => me.setAttribute("class", cls().filter((x) => x !== c).join(" ")) }; }
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; } removeAttribute(k) { delete this.attrs[k]; } hasAttribute(k) { return k in this.attrs; }
  appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.childNodes.push(c); return c; }
  removeChild(c) { const i = this.childNodes.indexOf(c); if (i >= 0) this.childNodes.splice(i, 1); c.parentNode = null; return c; }
  replaceChildren(...nodes) { this.childNodes.forEach((c) => { c.parentNode = null; }); this.childNodes = []; nodes.forEach((n) => this.appendChild(typeof n === "string" ? new TextNode(n) : n)); }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter((x) => x !== f); }
  dispatch(type, props = {}) { const ev = { type, target: this, preventDefault() {}, stopPropagation() {}, ...props }; for (const f of [...(this.listeners[type] || [])]) f(ev); return ev; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(new TextNode(v)); }
  getBoundingClientRect() { return { left: 0, top: 0, width: 1000, height: 600 }; }
  focus() {}
  dispatchEvent(ev) { this.dispatch(ev.type); return true; }
  get isConnected() { let e = this; while (e.parentNode) e = e.parentNode; return e === document.documentElement; }
}

export function* walk(el) { yield el; for (const c of el.childNodes) if (c instanceof El) yield* walk(c); }
export const findAll = (root, pred) => [...walk(root)].filter(pred);
export const find = (root, pred) => findAll(root, pred)[0];
export const byAttr = (root, k, v) => find(root, (e) => e.attrs[k] === v);
export const allByClass = (root, cls) => findAll(root, (e) => e.classList.contains(cls));
export const text = (el) => el.textContent;

export function installDom() {
  const store = {};
  const winListeners = {};
  const body = new El("body"); const html = new El("html"); html.appendChild(body);
  const doc = {
    documentElement: html, body, listeners: {},
    createElement: (t) => new El(t), createElementNS: (ns, t) => new El(t, ns), createTextNode: (t) => new TextNode(t),
    getElementById: (id) => find(html, (e) => e.attrs.id === id) || null,
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter((x) => x !== f); },
    dispatch(type, props = {}) { for (const f of [...(this.listeners[type] || [])]) f({ type, preventDefault() {}, target: new El("body"), ...props }); },
  };
  let hash = "";
  const win = {
    location: { get hash() { return hash; }, set hash(v) { if (v !== hash) { hash = v; queueMicrotask(() => win.dispatch("hashchange")); } } },
    listeners: winListeners,
    addEventListener(t, f) { (winListeners[t] = winListeners[t] || []).push(f); },
    removeEventListener(t, f) { winListeners[t] = (winListeners[t] || []).filter((x) => x !== f); },
    dispatchEvent(ev) { for (const f of [...(winListeners[ev.type] || [])]) f(ev); return true; },
    dispatch(type, props = {}) { for (const f of [...(winListeners[type] || [])]) f({ type, preventDefault() {}, ...props }); },
    prompt: () => "v1", confirm: () => true,
  };
  globalThis.document = doc; globalThis.window = win; globalThis.Node = El;
  globalThis.sessionStorage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; } };
  for (const id of ["banner", "app", "toasts"]) { const d = new El("div"); d.setAttribute("id", id); body.appendChild(d); }
  return { doc, win, store };
}
