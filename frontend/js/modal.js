// A small dialog window used by the condition editor and the SQL editor. One window at a time.
// Escape and the × button ask before closing when `onClose` says there is unsaved work; clicking outside never closes it.
import { h } from "./ui.js";

let current = null;

export function closeModal(force = true) {
  if (current) current.close(force);
}

/**
 * openModal({ title, body, footer, wide, onClose, label }) -> { el, close(force), setFooter(nodes), body }
 *   body, footer: DOM nodes (or arrays of them)
 *   onClose(): optional; return false to keep the window open (for example after the user declined to discard changes)
 */
export function openModal({ title, body, footer = [], wide = false, onClose, label }) {
  closeModal(true);
  const footerEl = h("div", { class: "modal-foot", "data-role": "modal-footer" }, footer);
  const bodyEl = h("div", { class: "modal-body", "data-role": "modal-body" }, body);
  let closed = false;
  const api = {
    body: bodyEl,
    setFooter(nodes) { footerEl.replaceChildren(...[].concat(nodes).flat(Infinity).filter(Boolean)); },
    close(force = false) {
      if (closed) return true;
      if (!force && onClose && onClose() === false) return false;
      closed = true;
      document.removeEventListener("keydown", onKey);
      overlay.remove();
      if (current === api) current = null;
      return true;
    },
  };
  const onKey = (ev) => { if (ev.key === "Escape") { if (ev.preventDefault) ev.preventDefault(); api.close(false); } };
  const dialog = h("div", { class: `modal${wide ? " wide" : ""}`, role: "dialog", "aria-modal": "true", "aria-label": label || title, "data-role": "modal", tabindex: "-1" },
    h("div", { class: "modal-head" }, h("h3", {}, title),
      h("button", { class: "x", type: "button", title: "Close", "aria-label": "Close", "data-action": "modal-close", on: { click: () => api.close(false) } }, "×")),
    bodyEl, footerEl);
  const overlay = h("div", { class: "modal-overlay", "data-role": "modal-overlay" }, dialog);
  document.body.appendChild(overlay);
  document.addEventListener("keydown", onKey);
  if (dialog.focus) dialog.focus();
  api.el = dialog;
  current = api;
  return api;
}
