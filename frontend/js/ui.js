// Tiny DOM helpers. Text is always inserted as text nodes (never innerHTML), so data from the
// server or from users can never run as script.
const SVG_NS = "http://www.w3.org/2000/svg";

function build(el, props, children) {
  const p = props || {};
  for (const [k, v] of Object.entries(p)) {
    if (v === undefined || v === null || v === false || k === "value") continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else if (k === "checked") el.checked = true;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.appendChild(typeof c === "object" ? c : document.createTextNode(String(c)));
  }
  if ("value" in p && p.value !== undefined && p.value !== null) el.value = p.value; // after options exist (selects)
  return el;
}

export const h = (tag, props, ...children) => build(document.createElement(tag), props, children);
export const s = (tag, props, ...children) => build(document.createElementNS(SVG_NS, tag), props, children);

export function mount(root, ...nodes) {
  root.replaceChildren(...nodes.flat(Infinity).filter(Boolean));
}

export function toast(message, kind = "info") {
  const box = document.getElementById("toasts");
  if (!box) return;
  const el = h("div", { class: `toast ${kind}` }, message);
  box.appendChild(el);
  const t = setTimeout(() => el.remove(), kind === "error" ? 9000 : 3500);
  if (t && t.unref) t.unref();
}

export function showBanner(message) {
  const b = document.getElementById("banner");
  if (!b) return;
  b.textContent = message;
  b.removeAttribute("hidden");
}

export const fmtTime = (iso) => (iso ? String(iso).replace("T", " ").slice(0, 19) : "");
