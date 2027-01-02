// M51: Migration Studio, PowerCenter XML import.
import { h, mount, toast } from "./ui.js";
import { get, post, session, can, loadPermissions } from "./api.js";
import { emptyState, loadingState } from "./components.js";
import { currentWorkspace } from "./pages.js";

async function readXml(file) {
  const buffer = await file.arrayBuffer();
  const head = new TextDecoder("latin1").decode(buffer.slice(0, 200));
  const encoding = /encoding="([^"]+)"/i.exec(head)?.[1] || "utf-8";
  return { name: file.name, content: new TextDecoder(encoding).decode(buffer) };
}

export async function migrationPage(root) {
  mount(root, loadingState());
  const { current } = await currentWorkspace();
  if (!current) { mount(root, emptyState({ title: "No workspace yet", text: "Create a workspace first." })); return {}; }
  session.update({ workspaceId: current.id });
  await loadPermissions();
  const projects = await get(`/projects?workspace_id=${current.id}`);
  if (!projects.length || !can("asset.write")) {
    mount(root, emptyState({ title: "Cannot import here", text: "You need a project and permission to create mappings." }));
    return {};
  }
  let files = [], parms = [], report = null, tab = "Overview", selected = "", saved = {};
  const picker = h("select", { "aria-label": "Project", on: { change: () => { saved = {}; draw(); } } }, projects.map((p) => h("option", { value: p.id }, p.name)));
  const base = () => `/projects/${picker.value}/migration/powercenter`;
  const results = h("section", { class: "card", style: "padding:16px;min-width:0" });
  const card = (title, ...kids) => h("section", { class: "card", style: "padding:16px;margin-bottom:12px" }, h("h2", {}, title), ...kids);

  const slots = { xml: ["Mappings and workflows (XML)", ".xml,.map", false], params: ["Parameter files", ".par,.prm,.parm,.txt", true],
    scripts: ["Shell scripts", ".sh,.ksh,.bat,.cmd", true], procedures: ["Stored procedures", ".sql,.prc,.ddl", true] };
  const chosen = { xml: [], params: [], scripts: [], procedures: [] }, na = {};
  function ready() {
    start.disabled = !Object.entries(slots).every(([k, [, , optional]]) => chosen[k].length || (optional && na[k]));
  }
  function slot([key, [label, accept, optional]]) {
    const input = h("input", { type: "file", multiple: true, accept, "aria-label": label });
    const status = h("span", {}, "");
    const take = async (list) => {
      try { chosen[key] = await Promise.all([...list].map(readXml)); } catch (e) { toast(e.message, "error"); return; }
      files = chosen.xml; parms = chosen.params; report = null; saved = {};
      mount(status, ` ${chosen[key].length} file(s)`); ready(); draw();
    };
    input.addEventListener("change", () => take(input.files));
    const skip = optional && h("label", {}, h("input", { type: "checkbox", on: { change: (e) => {
      na[key] = e.target.checked; input.disabled = na[key]; if (na[key]) { input.value = ""; take([]); } ready(); } } }), " NA");
    return h("div", { style: "border:2px dashed currentColor;border-radius:8px;padding:10px;margin-bottom:8px", on: {
      dragover: (e) => e.preventDefault(), drop: (e) => { e.preventDefault(); if (!na[key]) take(e.dataTransfer.files); } } },
      h("strong", {}, label), h("div", {}, input, status), skip || null);
  }

  const start = h("button", { class: "btn btn-primary", type: "button", disabled: true, on: { click: async () => {
    start.disabled = true;
    mount(results, loadingState());
    try {
      report = await post(`${base()}/analyze`, { files, params: parms, scripts: chosen.scripts.map((f) => f.name), procedures: chosen.procedures.map((f) => f.name) });
      selected = Object.keys(report.specs)[0] || Object.keys(report.mappings)[0] || "";
      tab = "Overview"; draw();
      remember(`${Object.keys(report.specs).length} of ${Object.keys(report.mappings).length} mappings convertible`);
    } catch (e) { mount(results, h("p", { role: "alert" }, e.message)); }
    start.disabled = false;
  } } }, "Start assessment");

  async function save() {
    const mappings = Object.keys(report.specs).filter((n) => !saved[n]?.id);
    if (!mappings.length) { toast("Nothing new to save", "error"); return; }
    try {
      for (const r of (await post(`${base()}/convert`, { files, params: parms, scripts: chosen.scripts.map((f) => f.name), procedures: chosen.procedures.map((f) => f.name), mappings, workflows: Object.keys(report.workflows).filter((n) => report.workflows[n] === "Convertible") })).results) saved[r.name] = r;
      draw();
    } catch (e) { toast(e.message, "error"); }
  }

  const table = (heads, rows) => h("div", { style: "overflow-x:auto" }, h("table", { class: "table" },
    h("thead", {}, h("tr", {}, heads.map((t) => h("th", {}, t)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
  const items = (list, none) => list.length ? h("ul", {}, list.map((i) => h("li", {}, i))) : h("p", {}, none);

  function view() {
    const spec = report.specs[selected], info = report.mappings[selected];
    const size = (n) => report.mappings[n].blockers?.length || 0;   // closest to convertible first
    const names = Object.keys(report.mappings).sort((x, y) => size(x) - size(y));
    const total = names.length, ok = Object.keys(report.specs).length;
    if (tab === "Overview") return [
      h("p", { role: "status" }, `${ok} of ${total} mappings can be converted (${total ? Math.floor(100 * ok / total) : 0}%). ${total - ok} unsupported.`),
      h("p", {}, "Conversion is not proof of matching results. Review and reconcile the output."),
      table(["Mapping", "Status", "Reason or notes", "Saved"], names.map((n) => [n, report.mappings[n].status, [...report.mappings[n].notes, ...(report.mappings[n].blockers || [])].join("; "),
        saved[n]?.id ? h("a", { href: `#/mapping/${saved[n].id}` }, "View in Designer") : saved[n]?.error || ""]))];
    if (tab === "Dependencies") return [h("h3", {}, "Missing"), items(report.missing, "No missing session or worklet references found."),
      h("h3", {}, "Warnings"), items(report.warnings, "None.")];
    if (tab === "Workflows") return [table(["Workflow", "Result"], Object.entries(report.workflows).map(([n, why]) => [n, saved[n]?.workflow ? "Saved" : saved[n]?.error || why]))];
    if (tab === "Reconcile") return reconcile();
    if (tab === "History") return [items(history(), "No earlier assessments in this browser.")];
    const pick = h("select", { "aria-label": "Mapping", on: { change: (e) => { selected = e.target.value; draw(); } } },
      names.map((n) => h("option", { value: n, selected: n === selected }, n)));
    if (!info) return [h("p", {}, "No mappings found.")];
    if (tab === "Transformations") return [pick,
      spec ? diagram(spec) : h("p", {}, `Not converted: ${info.notes.join("; ")}`),
      table(["PowerCenter object", "PowerCenter type"], (report.transforms[selected] || []).map((t) => [t.name, t.type]))];
    return [pick, h("pre", { style: "overflow:auto;max-height:420px" }, spec ? JSON.stringify(spec, null, 2) : "No code generated for an unsupported mapping.")];
  }

  const history = () => { try { return JSON.parse(localStorage.getItem("dfx.migrations")) || []; } catch { return []; } };
  function remember(summary) {
    const entry = `${new Date().toLocaleString()} · ${files.map((f) => f.name).join(", ")} · ${summary}`;
    try { localStorage.setItem("dfx.migrations", JSON.stringify([entry, ...history()].slice(0, 20))); } catch { /* history is optional */ }
  }

  function diagram(spec) {
    const flow = h("div", { style: "display:flex;gap:8px;align-items:center;width:max-content;transform-origin:left top" },
      spec.nodes.flatMap((n, i) => [i ? h("span", {}, "→") : null, h("span", { class: "card", style: "padding:10px" }, n.type)]).filter(Boolean));
    const zoom = h("input", { type: "range", min: "50", max: "150", value: "100", "aria-label": "Zoom",
      on: { input: (e) => { flow.style.transform = `scale(${e.target.value / 100})`; } } });
    return h("div", {}, zoom, h("div", { style: "overflow:auto;min-height:90px" }, flow));
  }

  function reconcile() {
    const a = h("input", { type: "file", accept: ".csv", "aria-label": "PowerCenter output" });
    const b = h("input", { type: "file", accept: ".csv", "aria-label": "DataFlowX output" });
    const out = h("p", { role: "status" });
    const run = async () => {
      if (!a.files[0] || !b.files[0]) { toast("Choose both CSV files", "error"); return; }
      const [x, y] = await Promise.all([a.files[0], b.files[0]].map(async (f) => (await f.text()).split(/\r?\n/).filter(Boolean)));
      const count = new Map();
      for (const row of x.slice(1)) count.set(row, (count.get(row) || 0) + 1);
      for (const row of y.slice(1)) count.set(row, (count.get(row) || 0) - 1);
      const diff = [...count.values()];
      const missing = diff.reduce((s, n) => s + Math.max(n, 0), 0), extra = diff.reduce((s, n) => s + Math.max(-n, 0), 0);
      mount(out, x[0] !== y[0] ? "Column headers differ." : `${x.length - 1} vs ${y.length - 1} rows. Missing in DataFlowX: ${missing}. Extra: ${extra}.`);
    };
    return [h("p", {}, "Compare output rows as exact text, ignoring row order. One row per line."), h("label", {}, "PowerCenter CSV ", a),
      h("label", {}, "DataFlowX CSV ", b), h("button", { class: "btn", type: "button", on: { click: run } }, "Compare"), out];
  }

  function download() {
    const link = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" })), download: "migration-report.json" });
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function draw() {
    if (!report) { mount(results, h("h2", {}, "3 · Migration results"), h("p", {}, "Select files and start the assessment.")); return; }
    const count = Object.entries(report.counts).map(([k, n]) => `${n} ${k}`).join(" · ");
    mount(results, h("h2", {}, "3 · Migration results"), h("p", {}, count),
      h("div", {}, ["Overview", "Transformations", "Dependencies", "Workflows", "Generated code", "Reconcile", "History"].map((t) =>
        h("button", { class: t === tab ? "btn btn-primary" : "btn", type: "button", "aria-pressed": String(t === tab), on: { click: () => { tab = t; draw(); } } }, t))),
      view(),
      h("button", { class: "btn btn-primary", type: "button", disabled: !Object.keys(report.specs).length, on: { click: save } }, "Save migration"),
      h("button", { class: "btn", type: "button", on: { click: download } }, "Download report"));
  }

  draw();
  mount(root, h("div", { class: "content" }, h("h1", {}, "Migration Studio"),
    h("p", {}, "Convert PowerCenter exports into DataFlowX mappings."),
    h("div", { style: "display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start" },
      h("div", { style: "flex:1 1 280px" },
        card("1 · Select source", ...Object.entries(slots).map(slot), h("p", {}, "Choose files or tick NA. Scripts and procedures are listed in the report but not converted.")),
        card("2 · Migration options", h("label", {}, "Target project ", picker), h("p", {}, "Mode: 1:1 conversion. Unsupported logic is reported, never dropped."), start)),
      h("div", { style: "flex:3 1 520px;min-width:0" }, results))));
  return {};
}
