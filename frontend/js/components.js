// Reusable presentation components for the DataFlowX design system.
// Pure DOM builders on top of ui.js: no data fetching, no business rules. Every control keeps the data-* attributes
// the pages pass in, so tests and scripts can still find them. Text is always inserted as text nodes.
import { h, s } from "./ui.js";

// ---------- icons (24x24 stroke icons; drawn here so no icon library is needed) ----------
const ICONS = {
  folder: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  flow: "M5 5h4v4H5zM15 15h4v4h-4zM15 5h4v4h-4zM9 7h6M17 9v6M7 9v4a2 2 0 0 0 2 2h6",
  plug: "M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0zM12 16v5",
  list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  lineage: "M4 6h4v4H4zM4 14h4v4H4zM16 10h4v4h-4zM8 8h3a3 3 0 0 1 3 3v0M8 16h3a3 3 0 0 0 3-3v0M14 12h2",
  download: "M12 4v11M7 11l5 5 5-5M5 20h14",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2",
  home: "M3 11l9-8 9 8M5 10v10h14V10",
  play: "M7 4l13 8-13 8z",
  check: "M5 12l4 4 10-10",
  checkCircle: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM8 12l3 3 5-6",
  alert: "M12 3l10 18H2zM12 10v5M12 18h.01",
  xCircle: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9 9l6 6M15 9l-6 6",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3",
  plus: "M12 5v14M5 12h14",
  refresh: "M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4",
  chevronLeft: "M15 6l-6 6 6 6",
  chevronRight: "M9 6l6 6-6 6",
  chevronDown: "M6 9l6 6 6-6",
  menu: "M4 6h16M4 12h16M4 18h16",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  logout: "M9 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4M16 8l4 4-4 4M20 12H9",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  eyeOff: "M3 3l18 18M10.6 6.1A9.7 9.7 0 0 1 12 5c6 0 10 7 10 7a17 17 0 0 1-3.2 3.9M6.3 6.8C3.6 8.6 2 12 2 12s4 7 10 7a9.6 9.6 0 0 0 4-.9",
  database: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  file: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6",
  filter: "M3 5h18l-7 8v6l-4 2v-8z",
  sigma: "M18 5H6l6 7-6 7h12",
  join: "M9 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM15 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12z",
  sort: "M7 4v16M3 16l4 4 4-4M17 20V4M13 8l4-4 4 4",
  branch: "M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
  edit: "M4 20h4L19 9l-4-4L4 16zM14 6l4 4",
  trash: "M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3",
  copy: "M9 9h11v11H9zM5 15V5h10",
  more: "M12 6h.01M12 12h.01M12 18h.01",
  zoomIn: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3M11 8v6M8 11h6",
  zoomOut: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3M8 11h6",
  fit: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
  layout: "M3 5h7v6H3zM14 5h7v6h-7zM3 15h7v4H3zM14 15h7v4h-7z",
  save: "M5 3h11l4 4v14H5zM8 3v5h7M8 21v-7h8v7",
  rocket: "M5 15c-1 1-2 4-2 6 2 0 5-1 6-2M14 4c4-1 6-1 6-1s0 2-1 6l-6 6-5-5zM9 14l-4-1 2-3 4-1",
  info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v6M12 7.5h.01",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3 1a7 7 0 0 0-2-1.2L14 3h-4l-.6 2.7a7 7 0 0 0-2 1.2l-2.3-1-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 2 1.2L10 21h4l.6-2.7a7 7 0 0 0 2-1.2l2.3 1 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z",
  // --- M27: one dedicated glyph per transformation (see node_icons.js)
  target: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 16.5a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9zM12 12h.01",
  fx: "M13 4h-1a3 3 0 0 0-3 3v13M6 11h7M14 13l6 7M20 13l-6 7",
  layers: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
  union: "M6 4v7a6 6 0 0 0 12 0V4",
  split: "M12 21v-7M12 14L6 8M12 14l6-6M6 12V8h4M18 12V8h-4",
  appWindow: "M3 4h18v16H3zM3 9h18M6.5 6.5h.01M9.5 6.5h.01",
  pivot: "M4 4v6a4 4 0 0 0 4 4h12M16 10l4 4-4 4",
  unpivot: "M3 4h12a4 4 0 0 1 4 4v12M15 16l4 4 4-4",
  normalize: "M3 5h18M3 12h18M3 19h18M8 5v14M14 8.5l3.5 3.5-3.5 3.5",    // M36
  storedproc: "M4 5.5C4 4.1 7.6 3 12 3s8 1.1 8 2.5S16.4 8 12 8 4 6.9 4 5.5zM4 5.5v6C4 12.9 7.6 14 12 14M20 5.5v3M4 11.5v6C4 18.9 7.6 20 12 20M15.5 16l2 2 3.5-4",   // M38: a database cylinder with a check (a procedure that has run)
  sequence: "M4 6.5l1.8-1.3V10M4 15h3.2l-3.2 4.2h3.4M11 7h9M11 13h9M11 18.5h9",    // M37: a numbered list 1, 2, 3
  braces: "M8 3H7a2 2 0 0 0-2 2v4a2 2 0 0 1-2 2 2 2 0 0 1 2 2v4a2 2 0 0 0 2 2h1M16 3h1a2 2 0 0 1 2 2v4a2 2 0 0 0 2 2 2 2 0 0 0-2 2v4a2 2 0 0 1-2 2h-1",
  book: "M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM4 21V5M8 7h7",
  searchCheck: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3M8 11l2 2 4-4",
  maximize: "M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3",
  sqlTerminal: "M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM7 10l3 2-3 2M12 15h5",
  emptySet: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM6 18L18 6",
  hash: "M5 9h14M5 15h14M10 4L8 20M16 4l-2 16",
  key: "M7.5 19.5a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM10.5 12.5L20 3M16 7l3 3M13 10l2 2",
  sliders: "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M14 4v4M8 10v4M16 16v4",
  scale: "M12 3v18M5 21h14M5 7h14M5 7l-3 7a3 3 0 0 0 6 0zM19 7l-3 7a3 3 0 0 0 6 0z",
  bolt: "M13 2L4 14h7l-1 8 9-12h-7z",
  arrowRight: "M4 12h15M13 6l6 6-6 6",
  chevronUp: "M6 15l6-6 6 6",
  shieldCheck: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM8.5 12l2.5 2.5 4.5-5",
  rank: "M3 21h18M5 21v-7h4v7M10 21V6h4v15M15 21v-10h4v10M12 2.5v.01",   // M32: a podium
  mask: "M3 7c0-1 1-2 2-2h14c1 0 2 1 2 2v4c0 5-4 8-9 8s-9-3-9-8zM7.5 10.5c.8-.7 2.2-.7 3 0M13.5 10.5c.8-.7 2.2-.7 3 0M9 15c1.7 1.2 4.3 1.2 6 0",   // M35: a face mask
  txn: "M4 12a8 8 0 0 1 14-5.3M20 4v4h-4M20 12a8 8 0 0 1-14 5.3M4 20v-4h4M9.5 12l2 2 3.5-3.5",   // M34: circular arrows with a tick (commit / rollback)
  x: "M6 6l12 12M18 6L6 18",
  webService: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9s-1.3 6.3-3.8 9c-2.5-2.7-3.8-5.7-3.8-9s1.3-6.3 3.8-9z",   // M33: a globe
};

/** True when `name` is a drawn icon (icon() and iconPath() fall back to a generic glyph for unknown names). */
export const hasIcon = (name) => Object.prototype.hasOwnProperty.call(ICONS, name);

/** The path of an icon, for drawing it inside other SVG (the designer's nodes). */
export const iconPath = (name) => ICONS[name] || ICONS.flow;

/** icon("search") -> an inline SVG that takes its colour from the text colour around it. */
export function icon(name, size = 18) {
  return s("svg", { class: `icon icon-${name}`, viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false" },
    s("path", { d: ICONS[name] || ICONS.info }));
}

// ---------- buttons ----------
/** button("Save", { variant: "primary", icon: "save", action: "save", onClick }) -> class "btn <variant>"; the old .btn / .primary / .go / .danger names still apply. */
export function button(label, { variant = "", icon: ic, action, onClick, disabled, title, small, type = "button", attrs = {} } = {}) {
  return h("button", { class: `btn ${variant}${small ? " small" : ""}`.trim(), type, disabled, title, "data-action": action, on: onClick ? { click: onClick } : {}, ...attrs },
    ic ? icon(ic, 16) : null, label ? h("span", {}, label) : null);
}

export function iconButton(ic, label, { onClick, action, variant = "", disabled, attrs = {} } = {}) {
  return h("button", { class: `iconbtn ${variant}`.trim(), type: "button", title: label, "aria-label": label, disabled, "data-action": action, on: onClick ? { click: onClick } : {}, ...attrs }, icon(ic, 16));
}

// ---------- status badges ----------
const STATUS = {
  succeeded: ["Succeeded", "ok"], success: ["Success", "ok"], active: ["Active", "ok"], published: ["Published", "ok"], healthy: ["Healthy", "ok"],
  succeeded_with_warnings: ["Succeeded with warnings", "warn"], warning: ["Warning", "warn"], attention: ["Attention", "warn"],
  failed: ["Failed", "bad"], error: ["Error", "bad"],
  running: ["Running", "info"], queued: ["Queued", "info"],
  waiting: ["Waiting", "info"], aborted: ["Aborted", "bad"], terminated: ["Terminated", "bad"],
  pending: ["Pending", "neutral"], stopping: ["Stopping", "warn"], stopped: ["Stopped", "neutral"],     // M43: workflow runs (run_status.js)
  draft: ["Draft", "neutral"], cancelled: ["Cancelled", "neutral"], canceled: ["Cancelled", "neutral"],
};
const STATUS_ICON = { ok: "checkCircle", warn: "alert", bad: "xCircle", info: "clock", neutral: "clock" };

/** statusBadge("succeeded") -> coloured pill with an icon. Unknown states show their own text in the neutral colour. The legacy class (badge <status>) is kept. */
export function statusBadge(status, text) {
  const [label, tone] = STATUS[status] || [String(status || "unknown"), "neutral"];
  return h("span", { class: `badge ${status || ""} tone-${tone}` }, icon(STATUS_ICON[tone], 13), text || label);
}

// ---------- layout pieces ----------
/** breadcrumbs([[label, href?], ...]); the last item is the current page. */
export function breadcrumbs(items) {
  const parts = [];
  items.forEach((it, i) => {
    const [label, href] = Array.isArray(it) ? it : [it];
    if (i) parts.push(h("span", { class: "sep", "aria-hidden": "true" }, icon("chevronRight", 12)));
    parts.push(href && i < items.length - 1 ? h("a", { href }, label) : h("span", { class: "current", "aria-current": i === items.length - 1 ? "page" : null }, label));
  });
  return h("nav", { class: "breadcrumbs", "aria-label": "Breadcrumb" }, parts);
}

/** pageHeader({ title, description, crumbs, actions }) */
export function pageHeader({ title, description, crumbs, actions = [] }) {
  return h("div", { class: "pageheader" },
    crumbs ? h("div", { class: "crumbs" }, crumbs) : null,
    h("div", { class: "pagehead" },
      h("div", { class: "pagetitle" }, h("h2", {}, title), description ? h("p", { class: "pagedesc" }, description) : null),
      h("div", { class: "actions" }, actions)));
}

/** summaryCard({ label, value, icon, tone, hint }) */
export function summaryCard({ label, value, icon: ic, tone = "blue", hint, role }) {
  return h("div", { class: `summary tone-${tone}`, "data-role": role }, h("span", { class: "summary-icon" }, icon(ic || "info", 22)),
    h("div", { class: "summary-text" }, h("span", { class: "summary-label" }, label), h("strong", { class: "summary-value" }, value), hint ? h("span", { class: "summary-hint" }, hint) : null));
}

/** card({ title, action, body }): a titled panel (white surface, soft border). */
export function card({ title, action, body, className = "", role }) {
  return h("section", { class: `card ${className}`.trim(), "data-role": role },
    title ? h("header", { class: "card-head" }, h("h3", {}, title), action || null) : null,
    h("div", { class: "card-body" }, body));
}

export const emptyState = ({ title, text, action, icon: ic = "folder" } = {}) =>
  h("div", { class: "empty" }, h("span", { class: "empty-icon" }, icon(ic, 26)), title ? h("strong", {}, title) : null, text ? h("p", { class: "help" }, text) : null, action || null);

export const loadingState = (text = "Loading…") => h("div", { class: "loading", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), text);

export const errorState = (message, retry) => h("div", { class: "errorstate", role: "alert" }, icon("alert", 20), h("div", {}, h("strong", {}, "Something went wrong"), h("p", {}, message)),
  retry ? button("Try again", { onClick: retry }) : null);

// ---------- filters ----------
/** searchInput(value, onInput, placeholder) */
export function searchInput(value, onInput, placeholder = "Search…", role = "search") {
  const input = h("input", { type: "text", value, placeholder, "aria-label": placeholder, "data-role": role, on: { input: (e) => onInput(e.target.value) } });
  return h("label", { class: "searchbox" }, icon("search", 16), input);
}

/** filterSelect(value, [[value, label], ...], onChange, label) */
export function filterSelect(value, options, onChange, label, role) {
  return h("select", { class: "filter", value, "aria-label": label, "data-role": role, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l)));
}

/** toolbarRow(...children): the filter row above a table. */
export const filterBar = (...children) => h("div", { class: "filterbar" }, children);

// ---------- tables ----------
/** dataTable(headers, rows, { className }) -> table.grid inside a scroll wrapper. Cells may be text or nodes. */
export function dataTable(headers, rows, { className = "" } = {}) {
  return h("div", { class: `tablewrap ${className}`.trim() }, h("table", { class: "grid" },
    h("thead", {}, h("tr", {}, headers.map((x) => h("th", {}, x)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
}

/** Pager state helper: pageOf(items, page, size) -> { items, page, pages, from, to, total } */
export function pageOf(items, page, size = 10) {
  const pages = Math.max(1, Math.ceil(items.length / size));
  const p = Math.min(Math.max(1, page), pages);
  const from = items.length ? (p - 1) * size : 0;
  return { items: items.slice(from, from + size), page: p, pages, from: from + (items.length ? 1 : 0), to: Math.min(items.length, from + size), total: items.length };
}

export function pager(info, onPage) {
  if (info.pages <= 1) return h("div", { class: "pager" }, h("span", { class: "help" }, info.total ? `Showing ${info.from}–${info.to} of ${info.total}` : ""));
  return h("div", { class: "pager" }, h("span", { class: "help" }, `Showing ${info.from}–${info.to} of ${info.total}`),
    h("div", { class: "pages" },
      iconButton("chevronLeft", "Previous page", { disabled: info.page <= 1, onClick: () => onPage(info.page - 1), attrs: { "data-action": "page-prev" } }),
      h("span", { class: "pageno" }, `${info.page} / ${info.pages}`),
      iconButton("chevronRight", "Next page", { disabled: info.page >= info.pages, onClick: () => onPage(info.page + 1), attrs: { "data-action": "page-next" } })));
}

// ---------- tabs ----------
/** tabBar([[key, label, icon?]], active, onSelect) -> the tab strip used by the designer panels. */
export function tabBar(items, active, onSelect, className = "tabs") {
  return h("div", { class: className, role: "tablist" }, items.map(([k, label, ic]) =>
    h("button", { class: `tab${active === k ? " active" : ""}`, type: "button", role: "tab", "aria-selected": active === k ? "true" : "false", "data-tab": k, on: { click: () => onSelect(k) } }, ic ? icon(ic, 15) : null, label)));
}

// ---------- confirmation ----------
/** confirmDialog(message) -> boolean. Uses the browser's own confirm so existing flows (and their tests) behave exactly as before. */
export const confirmDialog = (message) => window.confirm(message);

// ---------- avatar / initials ----------
export const initials = (text) => {
  const parts = String(text || "?").split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0] || "?")[0] + ((parts[1] || "")[0] || "")).toUpperCase();
};
