// M31: the SQL editor of the SQL Transformation. A plain <textarea> (so typing, selection, undo, accessibility and IME work as the browser does them)
// on top of a highlight layer, with a line-number gutter. No editor library is loaded: the page stays as small as before (no new dependency, no build step).
// Features: SQL syntax and keyword highlighting, line numbers, automatic indentation, Tab = two spaces (Esc then Tab moves on), comments, multi-line text,
// basic formatting, find and replace (Ctrl/Cmd+F), early syntax problems marked in the gutter, Ctrl/Cmd+Enter runs the test, a maximize button (Esc closes it).
// The highlight layer is built from text nodes only (see ui.js: nothing is ever inserted as HTML).
import { h } from "./ui.js";
import { icon } from "./components.js";
import * as L from "./sql_logic.js";

/**
 * sqlCodeEditor({ value, dialect: () => "postgres"|"mysql"|"sqlite", onInput(text), onRun(), placeholder, label })
 * -> { el, getValue(), setValue(text, notify), refresh(), focus() }
 */
export function sqlCodeEditor({ value = "", dialect = () => "postgres", onInput = () => {}, onRun = () => {}, placeholder = "", label = "SQL statement" } = {}) {
  let text = String(value ?? ""), maximized = false, tabMoves = false, findOpen = false, matchCase = false;
  const scan = () => L.scanDialect(dialect());

  const gutter = h("div", { class: "sqe-gutter", "aria-hidden": "true", "data-role": "sql-gutter" });
  const layer = h("pre", { class: "sqe-layer", "aria-hidden": "true", "data-role": "sql-layer" });
  const area = h("textarea", { class: "sqe-area", spellcheck: "false", wrap: "off", autocomplete: "off", autocapitalize: "off", "aria-label": label, placeholder, "data-role": "sql-text", value: text });
  area.value = text;
  const status = h("span", { class: "sqe-status", "data-role": "sql-status", role: "status", "aria-live": "polite" });
  const problemsEl = h("ul", { class: "sqe-problems", "data-role": "sql-problems" });

  // ---- find and replace
  const findIn = h("input", { type: "text", class: "sqe-find-in", placeholder: "Find", "aria-label": "Find", "data-role": "sql-find" });
  const replIn = h("input", { type: "text", class: "sqe-find-in", placeholder: "Replace with", "aria-label": "Replace with", "data-role": "sql-replace" });
  const findCount = h("small", { class: "help", "data-role": "sql-find-count" });
  const caseBox = h("input", { type: "checkbox", "data-role": "sql-find-case" });
  caseBox.addEventListener("change", (e) => { matchCase = !!e.target.checked; });
  const opts = () => ({ matchCase });
  const select = (i, len) => { if (i >= 0 && area.setSelectionRange) { area.focus(); area.setSelectionRange(i, i + len); } };
  const findNext = () => { const f = findIn.value; const from = area.selectionEnd ?? 0; const i = L.findNext(text, f, from, opts()); findCount.textContent = f ? (i < 0 ? "Not found" : "") : ""; select(i, f.length); };
  const replaceOne = () => {
    const f = findIn.value; if (!f) return;
    const a = area.selectionStart ?? 0, b = area.selectionEnd ?? 0;
    const sel = text.slice(a, b), same = matchCase ? sel === f : sel.toLowerCase() === f.toLowerCase();
    if (same) { set(text.slice(0, a) + replIn.value + text.slice(b), true); if (area.setSelectionRange) area.setSelectionRange(a + replIn.value.length, a + replIn.value.length); }
    findNext();
  };
  const replaceEvery = () => { const r = L.replaceAll(text, findIn.value, replIn.value, opts()); if (r.count) set(r.text, true); findCount.textContent = `${r.count} replaced`; };
  findIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findNext(); } if (e.key === "Escape") toggleFind(false); });
  const findBar = h("div", { class: "sqe-findbar", "data-role": "sql-findbar", hidden: true },
    findIn, replIn,
    h("button", { class: "btn small", type: "button", "data-action": "sql-find-next", on: { click: findNext } }, "Next"),
    h("button", { class: "btn small", type: "button", "data-action": "sql-replace-one", on: { click: replaceOne } }, "Replace"),
    h("button", { class: "btn small", type: "button", "data-action": "sql-replace-all", on: { click: replaceEvery } }, "Replace all"),
    h("label", { class: "check" }, caseBox, "Match case"), findCount);
  function toggleFind(open = !findOpen) {
    findOpen = open;
    if (open) { findBar.removeAttribute("hidden"); findIn.focus(); } else { findBar.setAttribute("hidden", ""); area.focus(); }
  }

  // ---- drawing
  function draw() {
    layer.replaceChildren(...L.highlightSegments(text, scan()).map((g) => (g.cls ? h("span", { class: g.cls }, g.text) : g.text)));
    const problems = L.localProblems(text, scan()), bad = new Map();
    for (const p of problems) if (!bad.has(p.line)) bad.set(p.line, p.message);
    const n = L.lineCount(text);
    gutter.replaceChildren(...Array.from({ length: n }, (_, i) => h("div", { class: `sqe-ln${bad.has(i + 1) ? " sqe-err" : ""}`, title: bad.get(i + 1) || null }, String(i + 1))));
    problemsEl.replaceChildren(...problems.slice(0, 5).map((p) => h("li", {}, `Line ${p.line}: ${p.message}`)));
    status.textContent = text.trim() ? `${n} line${n === 1 ? "" : "s"}${problems.length ? ` · ${problems.length} problem${problems.length === 1 ? "" : "s"}` : " · no syntax problems found"}` : "Empty";
    status.classList.remove("bad"); if (problems.length) status.classList.add("bad");
    area.setAttribute("aria-invalid", problems.length ? "true" : "false");
  }
  function sync() { gutter.scrollTop = area.scrollTop || 0; layer.scrollTop = area.scrollTop || 0; layer.scrollLeft = area.scrollLeft || 0; }

  function set(next, notify) {
    text = String(next ?? ""); area.value = text; draw();
    if (notify) onInput(text);
  }
  area.addEventListener("input", (e) => { text = e.target.value; draw(); onInput(text); });
  area.addEventListener("scroll", sync);
  area.addEventListener("keydown", (e) => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key === "Enter") { e.preventDefault(); onRun(); return; }
    if (mod && (e.key === "f" || e.key === "F") && !e.shiftKey) { e.preventDefault(); toggleFind(true); return; }
    if (e.key === "Escape") { if (maximized) { e.preventDefault(); setMax(false); } else tabMoves = true; return; }
    if (e.key === "Tab" && !e.shiftKey && !tabMoves) {
      e.preventDefault();
      const a = area.selectionStart ?? text.length, b = area.selectionEnd ?? a;
      set(text.slice(0, a) + "  " + text.slice(b), true);
      if (area.setSelectionRange) area.setSelectionRange(a + 2, a + 2);
      return;
    }
    tabMoves = false;
    if (e.key === "Enter" && !e.shiftKey && !mod) {
      e.preventDefault();
      const a = area.selectionStart ?? text.length, b = area.selectionEnd ?? a, ins = L.indentAfterEnter(text, a);
      set(text.slice(0, a) + ins + text.slice(b), true);
      if (area.setSelectionRange) area.setSelectionRange(a + ins.length, a + ins.length);
    }
  });
  area.addEventListener("keyup", () => { if (area.selectionStart !== undefined) { const before = text.slice(0, area.selectionStart); status.dataset.pos = `${before.split("\n").length}:${area.selectionStart - before.lastIndexOf("\n")}`; } });

  // ---- buttons
  const format = () => { set(L.formatSql(text, scan()), true); area.focus(); };
  const root = h("div", { class: "sqe", "data-role": "sql-editor" });
  function setMax(on) {
    maximized = on;
    if (on) root.classList.add("sqe-max"); else root.classList.remove("sqe-max");
    maxBtn.setAttribute("aria-pressed", on ? "true" : "false");
    maxBtn.title = on ? "Restore the editor size (Esc)" : "Maximize the editor";
    area.focus();
  }
  const btn = (action, ic, title, on, label) => h("button", { class: "btn small sqe-btn", type: "button", "data-action": action, title, "aria-label": title, on: { click: on } }, icon(ic, 14), label || null);
  const maxBtn = btn("sql-maximize", "maximize", "Maximize the editor", () => setMax(!maximized));
  [
    h("div", { class: "sqe-bar" },
      btn("sql-format", "braces", "Format the SQL (keywords upper case, one clause per line)", format, "Format"),
      btn("sql-find", "search", "Find and replace (Ctrl+F)", () => toggleFind(), "Find"),
      h("span", { class: "spacer" }), status, maxBtn),
    findBar,
    h("div", { class: "sqe-body" }, gutter, h("div", { class: "sqe-stack" }, layer, area)),
    problemsEl].forEach((part) => root.appendChild(part));
  draw();
  return { el: root, getValue: () => text, setValue: (v, notify = false) => set(v, notify), refresh: draw, focus: () => area.focus(), format };
}
