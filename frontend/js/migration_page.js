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
  let files = [];
  const output = h("div", {});
  const picker = h("select", { "aria-label": "Project", on: { change: () => mount(output) } }, projects.map((p) => h("option", { value: p.id }, p.name)));
  const base = () => `/projects/${picker.value}/migration/powercenter`;

  async function analyse(list) {
    const chosen = [...list].filter((f) => /\.xml$/i.test(f.name));
    if (!chosen.length) { toast("Choose PowerCenter XML files", "error"); return; }
    mount(output, loadingState());
    try {
      files = await Promise.all(chosen.map(readXml));
      show(await post(`${base()}/analyze`, { files }));
    } catch (e) { mount(output, h("p", { role: "alert" }, e.message)); }
  }

  function show(report) {
    const boxes = [];
    const rows = Object.entries(report.mappings).map(([name, r]) => {
      const ok = r.status !== "Unsupported";
      const box = h("input", { type: "checkbox", value: name, disabled: !ok, checked: ok, "aria-label": `Convert ${name}` });
      boxes.push(box);
      return h("tr", {}, h("td", {}, box), h("td", {}, name), h("td", {}, r.status), h("td", {}, r.notes.join("; ")));
    });
    const results = h("ul", {});
    const run = h("button", { class: "btn", type: "button", on: { click: async () => {
      const mappings = boxes.filter((b) => b.checked).map((b) => b.value);
      if (!mappings.length) { toast("No convertible mapping selected", "error"); return; }
      run.disabled = true;
      try {
        const done = await post(`${base()}/convert`, { files, mappings });
        mount(results, done.results.map((r) => h("li", {}, r.id ? h("a", { href: `#/mapping/${r.id}` }, r.name) : `${r.name}: ${r.error}`)));
      } catch (e) { toast(e.message, "error"); }
      run.disabled = false;
    } } }, "Convert selected");
    const list = (title, items) => items.length > 0 && h("details", {}, h("summary", {}, `${title} (${items.length})`), h("ul", {}, items.map((i) => h("li", {}, i))));
    mount(output,
      h("p", {}, Object.entries(report.counts).map(([k, n]) => `${n} ${k}`).join(" · ")),
      h("table", { class: "table" }, h("thead", {}, h("tr", {}, ["", "Mapping", "Status", "Reason or notes"].map((t) => h("th", {}, t)))), h("tbody", {}, rows)),
      run, results,
      list("Missing dependencies", report.missing), list("Warnings", report.warnings), list("Not converted yet", report.not_converted));
  }

  const drop = h("div", { class: "card", style: "border:2px dashed currentColor;padding:24px;text-align:center", on: {
    dragover: (e) => e.preventDefault(),
    drop: (e) => { e.preventDefault(); analyse(e.dataTransfer.files); } } },
    h("p", {}, "Drop PowerCenter XML exports here, or"),
    h("input", { type: "file", multiple: true, accept: ".xml", "aria-label": "XML files", on: { change: (e) => analyse(e.target.files) } }));
  mount(root, h("div", { class: "content" }, h("h1", {}, "Migration Studio: Informatica PowerCenter"), picker, drop, output));
  return {};
}
