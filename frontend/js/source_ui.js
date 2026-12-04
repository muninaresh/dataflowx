// M27: the Source transformation's properties panel.
// A compact, two-card layout: "Connection settings" (connection, file or table, and the file's format and delimiter) next to
// "Column types" (files). It only RE-ARRANGES what the Source already supports: the same connection list, the same selection window
// (file browser / table browser + SQL query), the same config keys (connection, path, object, query, delimiter, schema).
// Nothing here is a new setting, and nothing is saved by this file except through the controls it is given.
// Imported by forms.js; it must not import forms.js (forms.js passes the file controls in as `parts`).
import { h, mount } from "./ui.js";
import { post } from "./api.js";
import { icon } from "./components.js";
import { isFileType, typeLabel, testMessage } from "./connections.js";
import { endpointControls } from "./endpoint_ui.js";

/** One labelled row of a card: label on the left (above the control on narrow screens), the control on the right. */
const row = (label, control, { role, hint } = {}) =>
  h("div", { class: "src-row", "data-role": role }, h("span", { class: "src-label" }, label), h("div", { class: "src-control" }, control, hint ? h("small", { class: "help" }, hint) : null));

/** Shows the selected file / table / query as read-only text with the button that opens the selection window. */
function chosen(value, placeholder, { verb, pick, mono = false, title }) {
  return h("div", { class: "src-choose" },
    h("div", { class: `src-pathbox${value ? "" : " none"}${mono ? " mono" : ""}`, "data-role": "source-object", title: title || value || "" }, value || placeholder),
    verb ? h("button", { class: "btn small src-browse", type: "button", "data-action": "select-object", on: { click: () => pick() } }, icon("folder", 15), verb) : null);
}

/** "Test" next to the connection: uses the existing POST /connections/{id}/test and shows the answer in place. Changes nothing in the mapping. */
function testButton(conn) {
  const out = h("span", { class: "src-test-result", "data-role": "source-test-result", role: "status" });
  const btn = h("button", { class: "btn small", type: "button", "data-action": "test-source-connection", title: "Check that this connection can be reached", on: { click: async () => {
    btn.setAttribute("disabled", ""); mount(out, h("span", { class: "help" }, "Testing…"));
    let msg, ok = false;
    try { const r = await post(`/connections/${conn.id}/test`); ok = !!r.ok; msg = testMessage(r); } catch (e) { msg = `✗ ${(e && e.message) || "The connection could not be tested."}`; }
    mount(out, h("span", { class: ok ? "good" : "bad" }, msg));
    btn.removeAttribute("disabled");
  } } }, icon("plug", 15), "Test");
  return h("span", { class: "src-test" }, btn, out);
}

/**
 * ctx: touch, refreshPanel, connectionList(), checkNode (see endpoint_ui.js).
 * parts (file connections only, built by forms.js from the existing CSV source settings): { delimiter, columnTypes } - the delimiter drop-down and the optional column types editor.
 */
export function sourceProperties(node, ctx, parts = null) {
  const { c, conns, conn, select, pick, problems, verb } = endpointControls(node, ctx);
  const file = !!conn && isFileType(conn.type);
  const ready = !!conn && problems.length === 0;

  const head = h("div", { class: "src-head" },
    h("p", { class: "src-intro" }, "Read data from a file or a database through a connection."),
    h("span", { class: `src-status ${ready ? "ok" : "todo"}`, "data-role": "source-status" }, icon(ready ? "checkCircle" : "alert", 14), ready ? "Configured" : "Needs configuration"));

  const body = [row("Connection", h("div", { class: "src-conn" }, select, conn ? testButton(conn) : null), { role: "source-connection-row",
    hint: !conns.length ? "There are no connections yet. Create one on the Connections page first." : (conn ? null : "Connections are created on the Connections page (db_… for databases, ff_… for files).") })];
  if (conn && file) {
    body.push(
      row("File", chosen(c.path, "No file selected", { verb, pick, title: c.path })),
      row("File format", h("span", { class: "src-value", "data-role": "source-format" }, typeLabel(conn.type).replace(/^Flat file \((.*)\)$/, "$1")), {}),
      row("Delimiter", parts && parts.delimiter ? parts.delimiter : h("span", { class: "src-value" }, c.delimiter || ","), { role: "source-delimiter-row" }),
      row("Header row", h("span", { class: "src-value", "data-role": "source-header" }, "Yes"), { hint: "The first row of the file names the columns." }));
  } else if (conn) {
    const isQuery = !c.object && !!c.query;
    body.push(row(isQuery ? "SQL query" : "Table", chosen(isQuery ? c.query : c.object, isQuery ? "No query" : "No table selected", { verb, pick, mono: true, title: isQuery ? c.query : c.object }), { role: "source-object-row" }));
  }

  const left = h("section", { class: "src-card", "data-role": "endpoint", "aria-label": "Connection settings" },
    h("header", { class: "src-card-head" }, icon("settings", 16), h("h4", {}, "Connection settings")), h("div", { class: "src-card-body" }, body));
  const cards = [left];
  if (conn && file && parts && parts.columnTypes) {
    cards.push(h("section", { class: "src-card", "data-role": "source-columns", "aria-label": "Column types" },
      h("header", { class: "src-card-head" }, icon("list", 16), h("h4", {}, "Column types"), h("span", { class: "src-optional" }, "optional")),
      h("div", { class: "src-card-body" }, h("p", { class: "help src-note" }, "Columns that are not listed are read as text."), parts.columnTypes)));
  }
  return h("div", { class: "form srcprops", "data-role": "source-properties" }, head, h("div", { class: `src-grid${cards.length > 1 ? "" : " single"}` }, cards),
    conn && problems.length ? h("ul", { class: "errors", "data-role": "endpoint-problems" }, problems.map((m) => h("li", {}, m))) : null);
}
