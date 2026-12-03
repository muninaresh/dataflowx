// Renders validation and run results.
import { h, fmtTime, fmtDuration } from "./ui.js";
import { statLabel } from "./forms.js";
import { statusBadge } from "./components.js";

const STATUS_TEXT = { succeeded: "Succeeded", succeeded_with_warnings: "Succeeded with warnings", failed: "Failed", running: "Running" };
export const badge = (status) => statusBadge(status, STATUS_TEXT[status]);

function table(headers, rows) {
  return h("table", { class: "grid" },
    h("thead", {}, h("tr", {}, headers.map((x) => h("th", {}, x)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c))))));
}

const errorList = (errors, onNode) => h("ul", { class: "errors" }, errors.map((e) => {
  const m = /^\[([A-Za-z0-9_]+)\]/.exec(e);
  return h("li", { class: m && onNode ? "clickable" : "", on: m && onNode ? { click: () => onNode(m[1]) } : {} }, e);
}));

const rank = (n) => (/_source$/.test(n.type) ? 0 : /_target$/.test(n.type) ? 2 : 1);

/** Nodes in flow order. The database stores JSON keys alphabetically, so the engine also records node_order. */
export function orderedNodes(result) {
  const order = result.node_order || [];
  return Object.entries(result.nodes || {}).sort((a, b) => {
    const ia = order.indexOf(a[0]), ib = order.indexOf(b[0]);
    if (ia >= 0 && ib >= 0) return ia - ib;
    return rank(a[1]) - rank(b[1]) || a[0].localeCompare(b[0]);
  });
}

/** A run result object (from the engine). */
export function runResult(result, onNode, showStatus = true) {
  const box = h("div", { class: "result" });
  if (!result) return box;
  box.appendChild(h("p", {}, showStatus ? badge(result.status) : null, showStatus ? " " : null, result.duration_ms !== undefined ? `${result.duration_ms} ms` : ""));
  if (result.validation_errors) {
    box.appendChild(h("p", { class: "bad" }, "The mapping was not run because it is not valid:"));
    box.appendChild(errorList(result.validation_errors, onNode));
  }
  if (result.error) box.appendChild(h("p", { class: "bad" }, result.error));
  if (result.nodes) {
    box.appendChild(h("h4", {}, "Rows per node"));
    box.appendChild(table(["Node", "In", "Out", "Rejected", "Filtered", "Written", "Balanced"],
      orderedNodes(result).map(([id, n]) => [id, n.rows_in, n.rows_out, n.rejected, n.filtered, n.written, n.balanced ? "✓" : "✗"])));
  }
  const detailRows = orderedNodes(result).flatMap(([id, n]) => {
    const rows = Object.entries(n.details || {}).filter(([, v]) => v !== null && v !== undefined && typeof v !== "object").map(([k, v]) => [id, statLabel(k, n.type), v]);
    if (n.type === "router" && n.details) {     // a router reports rows per group and the outputs nobody is linked to
      for (const [group, count] of Object.entries(n.details.groups || {})) rows.push([id, `Rows to “${group}”`, count]);
      const dropped = n.details.unlinked_outputs || [];
      if (dropped.length) rows.push([id, statLabel("unlinked_outputs"), dropped.join(", ")]);
    }
    return rows;
  });
  if (detailRows.length) {
    box.appendChild(h("h4", {}, "Transformation statistics"));
    box.appendChild(table(["Node", "Statistic", "Value"], detailRows));
  }
  if (result.targets && Object.keys(result.targets).length) {
    box.appendChild(h("h4", {}, "Targets"));
    box.appendChild(table(["Target", "Outcome", "Rows written"], Object.entries(result.targets).map(([id, t]) => [id, t.status, t.rows_written])));
  }
  if (result.rejects_sample && result.rejects_sample.length) {
    box.appendChild(h("h4", {}, `Rejected rows (${result.rejected_total} in total, first ${result.rejects_sample.length} shown)`));
    box.appendChild(table(["Node", "Code", "Message"], result.rejects_sample.map((r) => [r.node, r.code, r.message])));
  }
  return box;
}

export function renderResults(validation, run, onNode) {
  const box = h("div", { class: "results" });
  if (!validation && !run) box.appendChild(h("p", { class: "help" }, "Validate or run the mapping to see results here."));
  if (validation) {
    box.appendChild(h("h3", {}, `Validation of revision ${validation.revision ?? ""}`));
    if (validation.valid) box.appendChild(h("p", { class: "good" }, "✓ The mapping is valid."));
    else box.appendChild(errorList(validation.errors || [], onNode));
  }
  if (run) {
    box.appendChild(h("h3", {}, `Last run: revision ${run.revision}${run.version ? `, version ${run.version}` : " (draft)"}`));
    box.appendChild(runResult(run.result, onNode));
  }
  return box;
}

export function executionDetail(ex) {
  return h("div", {},
    h("p", {}, badge(ex.status), ` revision ${ex.revision}`, ex.version ? `, version ${ex.version}` : ", draft", ex.session_name ? ` · session ${ex.session_name}` : "", ` · started ${fmtTime(ex.started_at)}`,
      ex.finished_at ? ` · finished ${fmtTime(ex.finished_at)} · took ${fmtDuration(ex.started_at, ex.finished_at)}` : " · still running"),
    ex.params && Object.keys(ex.params).length ? h("p", { class: "help" }, `Parameters: ${JSON.stringify(ex.params)}`) : null,
    runResult(ex.result, undefined, false));
}
