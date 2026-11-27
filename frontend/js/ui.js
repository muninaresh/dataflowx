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

/** Date and time in the viewer's own time zone (times from the server carry a zone). */
export function fmtTime(iso) {
  if (!iso) return "";
  const text = String(iso);
  if (/[zZ]$|[+-]\d\d:?\d\d$/.test(text)) {
    const d = new Date(text);
    if (!Number.isNaN(d.getTime())) {
      const p = (n) => String(n).padStart(2, "0");
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    }
  }
  return text.replace("T", " ").slice(0, 19);
}

/** How long a run took, from its start and finish times; empty while it is still running. */
export function fmtDuration(start, end) {
  if (!start || !end) return "";
  const ms = new Date(end) - new Date(start);
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${ms} ms`;
  const sec = ms / 1000;
  if (sec < 60) return `${sec.toFixed(1)} s`;
  const m = Math.floor(sec / 60), r = Math.round(sec % 60);
  return m < 60 ? `${m} min ${r} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
