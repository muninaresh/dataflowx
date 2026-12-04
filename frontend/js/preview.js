// Data Preview tab of the designer's properties panel: the rows going into and coming out of the selected node.
// The server (POST /mappings/{id}/preview) runs the real operators on a sample of the sources, read-only; this file only draws the answer.
// The same screen serves every kind of node: a source shows what it reads, a target the rows it would receive, everything else both sides,
// with one sub-tab per input port (a Joiner's left and right) and per output port (a Router's groups, a Data Validation's invalid rows).
import { h } from "./ui.js";
import { nodeIcon } from "./node_icons.js";
import { icon, loadingState } from "./components.js";

export const SAMPLE_CHOICES = [100, 500, 1000, 5000, 10000];
export const DEFAULT_SAMPLE = 1000;
export const SHOWN_ROWS = 50;

export const fmtCount = (n) => String(Math.trunc(Number(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

const ROLE_TEXT = { source: "Source", target: "Target", transformation: "Transformation" };
const NUMERIC = new Set(["integer", "decimal", "float"]);

/** One value as the grid shows it. Empty values are drawn as NULL (styled), never as the text "null". */
export function cellView(value, type) {
  if (value === null || value === undefined) return h("span", { class: "pv-null", title: "empty value" }, "NULL");
  const t = typeof value === "boolean" ? "boolean" : typeof value === "number" ? (Number.isInteger(value) ? "integer" : "float") : type;
  const shown = typeof value === "string" ? value : String(value);
  return h("span", { class: NUMERIC.has(t) ? "pv-num" : t === "boolean" ? "pv-bool" : "pv-text", title: shown.length > 40 ? shown : null }, shown === "" ? h("em", {}, "(empty text)") : shown);
}

/** The grid for one side. `side` is an input or output of the server's answer. */
export function rowsTable(side) {
  const cols = side.columns || [];
  const head = h("tr", {}, h("th", { class: "pv-rownum", scope: "col" }, "#"), cols.map((c) => h("th", { scope: "col", "data-col": c.name, class: NUMERIC.has(c.type) ? "pv-num" : "" },
    h("span", { class: "pv-colname" }, c.name), c.type ? h("small", { class: "pv-coltype" }, c.type) : null)));
  const types = Object.fromEntries(cols.map((c) => [c.name, c.type]));
  const body = (side.rows || []).map((row, i) => h("tr", {}, h("td", { class: "pv-rownum" }, String(i + 1)),
    cols.map((c) => h("td", { class: NUMERIC.has(c.type) ? "pv-num" : "" }, cellView(row[c.name], types[c.name])))));
  return h("div", { class: "pv-tablewrap" }, h("table", { class: "grid pv-grid", "data-role": "pv-grid" }, h("thead", {}, head), h("tbody", {}, body)));
}

/** What to tell the person when a side has no rows. */
export function emptyText(side, role, inputsTotal) {
  if (!side.available) return "This node has not produced rows: see the message above.";
  if (role === "source") return "The source returned no rows.";
  if (side.row_count === 0 && inputsTotal > 0) return "No rows reach this output for the sample (they were filtered, rejected or sent to another output).";
  return "No rows.";
}

/** The sentence about how the sample was taken, from the server's `sample`, `notes` and `role`. */
export function sampleNote(data) {
  const s = data.sample || {};
  const parts = [];
  if ((s.limited_sources || []).length) {
    parts.push(`Based on the first ${fmtCount(s.source_rows)} rows of ${s.limited_sources.join(", ")}, which have more. Joins, lookups, duplicate checks and totals are worked out on this sample only: read more rows for a fuller picture.`);
  } else parts.push("Based on all the rows in the sources.");
  if ((data.notes || []).includes("target_not_written")) parts.push("Nothing is written: these are the rows the target would receive.");
  return parts.join(" ");
}

function statChip(label, value, tone = "") {
  return h("div", { class: `pv-stat ${tone}`, "data-stat": label.toLowerCase() }, h("strong", {}, fmtCount(value)), h("span", {}, label));
}

function summaryStrip(data) {
  const st = data.stats;
  if (!st) return null;
  const chips = [];
  if (data.role !== "source") chips.push(statChip("Rows in", st.rows_in));
  if (data.role !== "target") chips.push(statChip("Rows out", st.rows_out));
  if (data.role === "source" && st.rows_in !== st.rows_out) chips.unshift(statChip("Rows read", st.rows_in));
  if (st.rejected) chips.push(statChip("Rejected", st.rejected, "warn"));
  if (st.filtered) chips.push(statChip("Filtered out", st.filtered));
  return h("div", { class: "pv-stats", "data-role": "pv-stats" }, chips);
}

// One side (Input or Output): a heading, sub-tabs when there are several ports, the grid and a line saying how many rows are shown.
function pane(kind, sides, chosen, onPick, data) {
  const title = kind === "in" ? "Input" : data.role === "target" ? "To be written" : "Output";
  const box = h("section", { class: `pv-pane pv-${kind}`, "data-role": `pv-${kind}` });
  box.appendChild(h("div", { class: "pv-panehead" }, h("h4", {}, title),
    sides.length > 1 ? h("div", { class: "pv-ports", role: "tablist" }, sides.map((sd, i) => h("button", { class: `pv-port${i === chosen ? " active" : ""}`, type: "button", role: "tab",
      "aria-selected": i === chosen ? "true" : "false", "data-port-tab": `${kind}:${sd.label}`, on: { click: () => onPick(kind, i) } },
      sd.label, h("small", {}, fmtCount(sd.row_count))))) : null));
  if (!sides.length) {
    box.appendChild(h("p", { class: "pv-none help" }, kind === "in" ? "A source has no input: it reads its own file or table." : "The target's settings need attention before its rows can be shown as they would be written."));
    return box;
  }
  const side = sides[Math.min(chosen, sides.length - 1)];
  const inputsTotal = (data.inputs || []).reduce((n, x) => n + x.row_count, 0);
  if (side.from) box.appendChild(h("p", { class: "pv-from help" }, `from ${side.from}${side.from_port && side.from_port !== "out" ? ` (${side.from_port})` : ""}`));
  if (side.rows.length) {
    box.appendChild(rowsTable(side));
    box.appendChild(h("p", { class: "pv-count help", "data-role": "pv-count" },
      side.row_count > side.shown ? `Showing the first ${fmtCount(side.shown)} of ${fmtCount(side.row_count)} rows` : `${fmtCount(side.row_count)} ${side.row_count === 1 ? "row" : "rows"}`));
  } else {
    box.appendChild(h("p", { class: "pv-empty", "data-role": "pv-empty" }, emptyText(side, data.role, inputsTotal)));
    if ((side.columns || []).length) box.appendChild(rowsTable({ ...side, rows: [] }));
  }
  return box;
}

function rejectedBox(data) {
  const r = data.rejected || { count: 0, rows: [] };
  if (!r.count) return null;
  return h("details", { class: "pv-rejects", "data-role": "pv-rejects" },
    h("summary", {}, `${fmtCount(r.count)} rejected ${r.count === 1 ? "row" : "rows"}${r.rows.length < r.count ? ` (first ${r.rows.length} listed)` : ""}`),
    h("table", { class: "grid" }, h("thead", {}, h("tr", {}, ["Code", "Why", "Row"].map((x) => h("th", {}, x)))),
      h("tbody", {}, r.rows.map((x) => h("tr", {}, h("td", {}, x.code), h("td", {}, x.message), h("td", { class: "pv-rowjson" }, JSON.stringify(x.row)))))));
}

function detailsBox(data) {
  const rows = Object.entries(data.details || {}).filter(([, v]) => v !== null && typeof v !== "object");
  if (!rows.length) return null;
  return h("details", { class: "pv-details", "data-role": "pv-details" }, h("summary", {}, "Transformation statistics for this sample"),
    h("table", { class: "grid" }, h("tbody", {}, rows.map(([k, v]) => h("tr", {}, h("td", {}, k.replace(/_/g, " ")), h("td", { class: "pv-num" }, typeof v === "number" ? fmtCount(v) : String(v)))))));
}

const messageList = (items, cls) => h("ul", { class: cls, role: "alert" }, items.map((m) => h("li", {}, m)));

/** The whole tab. `view`:
 *   node {id, type}, label            what is selected
 *   status                            "idle" | "loading" | "ready" | "error" | "denied"
 *   data                              the server's answer (status "ready")
 *   error                             text (status "error")
 *   stale                             the mapping changed after this answer was worked out
 *   sample                            rows read from each source
 *   ports {in, out}                   chosen sub-tab of each side
 *   onRefresh(), onSample(n), onPort(kind, index)
 */
export function dataPreviewTab(view) {
  const { node, label, status, data } = view;
  const busy = status === "loading";
  const select = h("select", { "data-role": "pv-sample", "aria-label": "Rows to read from each source", disabled: busy, value: String(view.sample),
    on: { change: (e) => view.onSample(Number(e.target.value)) } }, SAMPLE_CHOICES.map((n) => h("option", { value: String(n) }, fmtCount(n))));
  const role = data && data.role;
  const root = h("div", { class: "pv", "data-role": "data-preview", "data-node": node.id },
    h("div", { class: "pv-head" },
      h("div", { class: "pv-title" }, h("strong", { class: "pv-name" }, nodeIcon(node.type, { size: 16 }), label), h("span", { class: "pv-id" }, node.id), role ? h("span", { class: "pv-role", "data-role": "pv-role" }, ROLE_TEXT[role] || "") : null),
      h("span", { class: "spacer" }),
      h("label", { class: "pv-sample" }, h("span", {}, "Rows to read"), select),
      h("button", { class: "btn primary", type: "button", "data-action": "pv-refresh", disabled: busy || status === "denied", on: { click: () => view.onRefresh() } }, icon("play", 15), busy ? "Loading…" : "Refresh")));
  if (view.stale && status === "ready") root.appendChild(h("p", { class: "pv-stale", "data-role": "pv-stale" }, "The mapping changed since this preview was worked out. Refresh to see the effect."));
  if (status === "loading") { root.appendChild(loadingState("Reading the sample and running the transformations…")); return root; }
  if (status === "denied") { root.appendChild(h("p", { class: "pv-denied", role: "alert", "data-role": "pv-denied" }, "Your role does not allow data preview, because it shows real rows from the sources. Ask an administrator for the designer role.")); return root; }
  if (status === "error") { root.appendChild(h("p", { class: "pv-error", role: "alert", "data-role": "pv-error" }, view.error || "The preview could not be loaded.")); return root; }
  if (status !== "ready" || !data) { root.appendChild(h("p", { class: "help" }, "Press Refresh to see the data.")); return root; }

  if (data.validation_errors && data.validation_errors.length) {
    root.appendChild(h("div", { class: "pv-blocked", "data-role": "pv-blocked" }, h("p", {}, h("strong", {}, "The preview cannot be shown yet. Fix this first:")), messageList(data.validation_errors, "errors")));
    return root;
  }
  if (data.error) root.appendChild(h("div", { class: "pv-blocked", "data-role": "pv-run-error" }, h("p", {}, h("strong", {}, data.error.node === node.id ? "This node stopped the preview:" : `The preview stopped at ${data.error.node}:`)), messageList([data.error.message], "errors")));
  if ((data.warnings || []).length) root.appendChild(messageList(data.warnings, "pv-warnings"));
  const add = (el) => { if (el) root.appendChild(el); };       // some parts are absent when there is nothing to show
  add(summaryStrip(data));
  root.appendChild(h("p", { class: "pv-note help", "data-role": "pv-note" }, sampleNote(data)));
  const ports = view.ports || {};
  const wide = h("div", { class: `pv-panes${data.role === "source" ? " single" : ""}` });   // a source has only an output; a target shows what reaches it and what it would write
  if (data.role !== "source") wide.appendChild(pane("in", data.inputs || [], ports.in || 0, view.onPort, data));
  wide.appendChild(pane("out", data.outputs || [], ports.out || 0, view.onPort, data));
  root.appendChild(wide);
  add(rejectedBox(data));
  add(detailsBox(data));
  return root;
}

/** The tab when no node is selected (a link or nothing). */
export const noNodeSelected = () => h("p", { class: "help", "data-role": "pv-none" }, "Select a node on the canvas to see the data going into and coming out of it.");
