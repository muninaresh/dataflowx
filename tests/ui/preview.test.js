// Data Preview tab: drawing the server's answer (no browser, no server).
import test from "node:test";
import assert from "node:assert/strict";
import { installDom, byAttr, findAll, text } from "./dom_stub.js";

installDom();
const { dataPreviewTab, rowsTable, sampleNote, emptyText, fmtCount, cellView, SAMPLE_CHOICES } = await import("../../frontend/js/preview.js");

const side = (rows, extra = {}) => ({ port: "out", label: "out", from: null, from_port: null, columns: [{ name: "ID", type: "integer" }, { name: "NAME", type: "string" }], rows, row_count: rows.length, shown: rows.length, available: true, ...extra });
const data = (over = {}) => ({ ok: true, node: "n", type: "filter", role: "transformation", validation_errors: [], error: null, inputs: [side([{ ID: 1, NAME: "a" }], { label: "in", port: "in", from: "s" })], outputs: [side([{ ID: 1, NAME: "a" }])],
  stats: { rows_in: 1, rows_out: 1, rejected: 0, filtered: 0 }, rejected: { count: 0, rows: [] }, details: {}, warnings: [], sample: { source_rows: 1000, rows_shown: 50, limited_sources: [] }, notes: [], ...over });
const view = (over = {}) => ({ node: { id: "n", type: "filter" }, label: "Filter", status: "ready", data: data(), sample: 1000, ports: { in: 0, out: 0 }, onRefresh() {}, onSample() {}, onPort() {}, ...over });

test("counts are written with thousands separators", () => {
  assert.equal(fmtCount(0), "0"); assert.equal(fmtCount(999), "999"); assert.equal(fmtCount(1000), "1,000"); assert.equal(fmtCount(1234567), "1,234,567"); assert.equal(fmtCount(undefined), "0");
  assert.deepEqual(SAMPLE_CHOICES, [100, 500, 1000, 5000, 10000]);
});

test("values: empty is NULL (styled), empty text is marked, numbers and booleans are right-aligned or monospace, text is never markup", () => {
  assert.equal(cellView(null).classList.contains("pv-null"), true);
  assert.equal(text(cellView(null)), "NULL");
  assert.equal(text(cellView("")), "(empty text)");
  assert.equal(cellView(5, "integer").classList.contains("pv-num"), true);
  assert.equal(cellView("12.50", "decimal").classList.contains("pv-num"), true, "decimals arrive as text but are numbers");
  assert.equal(cellView(true).classList.contains("pv-bool"), true);
  assert.equal(text(cellView("<script>x</script>")), "<script>x</script>");
  assert.equal(cellView("x".repeat(100)).attrs.title.length, 100, "long text keeps the whole value in a tooltip");
});

test("the grid has one column per declared column with its datatype, a row number and the rows", () => {
  const t = rowsTable(side([{ ID: 1, NAME: "a" }, { ID: 2, NAME: null }]));
  assert.deepEqual(findAll(t, (e) => e.tagName === "th").map((e) => e.attrs["data-col"] || "#"), ["#", "ID", "NAME"]);
  assert.match(text(t), /integer/); assert.match(text(t), /string/);
  assert.equal(findAll(t, (e) => e.tagName === "tr").length, 3);
  assert.match(text(findAll(t, (e) => e.tagName === "tr")[2]), /NULL/);
});

test("a ready answer shows the statistics, the sample sentence, both panes and how many rows are shown", () => {
  const el = dataPreviewTab(view({ data: data({ stats: { rows_in: 1500, rows_out: 20, rejected: 3, filtered: 1477 }, outputs: [side([{ ID: 1, NAME: "a" }], { row_count: 20, shown: 1 })] }) }));
  assert.equal(el.attrs["data-node"], "n");
  assert.match(text(byAttr(el, "data-role", "pv-stats")), /1,500/);
  assert.match(text(byAttr(el, "data-role", "pv-stats")), /Rejected/); assert.match(text(byAttr(el, "data-role", "pv-stats")), /Filtered out/);
  assert.match(text(byAttr(el, "data-role", "pv-out")), /Showing the first 1 of 20 rows/);
  assert.match(text(byAttr(el, "data-role", "pv-note")), /all the rows in the sources/);
});

test("how the sample was taken is stated honestly", () => {
  assert.match(sampleNote(data({ sample: { source_rows: 500, limited_sources: ["a", "b"] } })), /first 500 rows of a, b.*sample only/);
  assert.match(sampleNote(data({ notes: ["target_not_written"] })), /Nothing is written/);
});

test("empty sides explain themselves", () => {
  const empty = side([], { row_count: 0 });
  assert.match(emptyText(empty, "transformation", 10), /filtered, rejected or sent to another output/);
  assert.match(emptyText(empty, "transformation", 0), /^No rows/);
  assert.match(emptyText(empty, "source", 0), /source returned no rows/);
  assert.match(emptyText({ ...empty, available: false }, "transformation", 0), /see the message above/);
  const el = dataPreviewTab(view({ data: data({ outputs: [empty], stats: { rows_in: 1, rows_out: 0, rejected: 0, filtered: 1 } }) }));
  assert.ok(byAttr(el, "data-role", "pv-empty"));
});

test("loading, denied, error, idle and blocked states each say one clear thing; Refresh is disabled when it cannot work", () => {
  assert.match(text(dataPreviewTab(view({ status: "loading", data: null }))), /Reading the sample/);
  assert.ok(byAttr(dataPreviewTab(view({ status: "loading", data: null })), "data-action", "pv-refresh").attrs.disabled !== undefined);
  assert.ok(byAttr(dataPreviewTab(view({ status: "denied", data: null })), "data-role", "pv-denied"));
  assert.match(text(dataPreviewTab(view({ status: "error", data: null, error: "nope" }))), /nope/);
  assert.match(text(dataPreviewTab(view({ status: "idle", data: null }))), /Press Refresh/);
  const blocked = dataPreviewTab(view({ data: data({ ok: false, validation_errors: ["[n] bad"], inputs: [], outputs: [], stats: null }) }));
  assert.match(text(byAttr(blocked, "data-role", "pv-blocked")), /bad/);
  assert.ok(!byAttr(blocked, "data-role", "pv-in"));
  const failed = dataPreviewTab(view({ data: data({ ok: false, error: { node: "up", message: "boom" } }) }));
  assert.match(text(byAttr(failed, "data-role", "pv-run-error")), /stopped at up/); assert.match(text(failed), /boom/);
  const own = dataPreviewTab(view({ data: data({ ok: false, error: { node: "n", message: "boom" } }) }));
  assert.match(text(byAttr(own, "data-role", "pv-run-error")), /This node stopped/);
});

test("a changed mapping is announced on an answer that is still shown", () => {
  assert.ok(byAttr(dataPreviewTab(view({ stale: true })), "data-role", "pv-stale"));
  assert.ok(!byAttr(dataPreviewTab(view({ stale: false })), "data-role", "pv-stale"));
});

test("rejected rows and transformation statistics are offered folded away", () => {
  const el = dataPreviewTab(view({ data: data({ rejected: { count: 5, rows: [{ code: "X", message: "why", row: { A: 1 } }] }, details: { duplicates_found: 3, nested: { a: 1 } } }) }));
  assert.match(text(byAttr(el, "data-role", "pv-rejects")), /5 rejected rows \(first 1 listed\)/); assert.match(text(byAttr(el, "data-role", "pv-rejects")), /why/);
  assert.match(text(byAttr(el, "data-role", "pv-details")), /duplicates found/); assert.doesNotMatch(text(byAttr(el, "data-role", "pv-details")), /nested/);
});

test("the tab is wired to the server's limits and to the designer", async () => {
  const { readFileSync } = await import("node:fs");
  const designer = readFileSync(new URL("../../frontend/js/designer.js", import.meta.url), "utf8");
  assert.match(designer, /\["preview", "Data Preview"\]/);
  assert.match(designer, /from "\.\/preview\.js"/);
});
