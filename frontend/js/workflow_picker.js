// M43: "Choose a Published Workflow": the project's own folders and published workflows, loaded fresh every time it opens.
// Uses the existing folder, workflow list and version APIs; only published, not deleted workflows can be picked.
import { h, mount, fmtTime } from "./ui.js";
import { get } from "./api.js";
import { openModal } from "./modal.js";
import { workflowIcon } from "./workflow_icons.js";

export const ROOT_LABEL = "Workflows";

/** Folders from the top level down to folderId. */
export function folderChain(folders, folderId) {
  const out = [], seen = new Set();
  for (let f = folders.find((x) => x.id === folderId); f && !seen.has(f.id); f = folders.find((x) => x.id === f.parent_id)) { out.unshift(f); seen.add(f.id); }
  return out;
}
export const folderPath = (folders, folderId) => [ROOT_LABEL, ...folderChain(folders, folderId).map((f) => f.name)].join(" / ");

/** How many of the workflows sit in a folder or anywhere below it. */
export const countIn = (folders, workflows, folderId) => workflows.filter((w) => folderChain(folders, w.folder_id).some((f) => f.id === folderId)).length;

/**
 * openWorkflowPicker({ projectId, excludeId, value, version, onSelect })
 * onSelect({ workflow_id, workflow_name, folder_id, folder_path, version }, published) is called on Select only.
 */
export async function openWorkflowPicker({ projectId, excludeId, value, version = "latest", onSelect }) {
  const st = { folders: [], workflows: [], folder: null, sel: null, version: "latest", versions: [] };
  const body = h("div", { class: "wf-picker", "data-role": "workflow-picker" }, h("p", { class: "help" }, "Loading published workflows…"));
  const select = h("button", { class: "btn primary", type: "button", "data-action": "picker-select", disabled: true }, "Select");
  const cancel = h("button", { class: "btn", type: "button", "data-action": "picker-cancel" }, "Cancel");
  const modal = openModal({ title: "Choose a Published Workflow", body, footer: [cancel, select], wide: true });
  cancel.addEventListener("click", () => modal.close(true));
  const chosen = () => st.workflows.find((w) => w.id === st.sel);
  select.addEventListener("click", () => {
    const w = chosen();
    if (!w) return;
    modal.close(true);
    onSelect({ workflow_id: w.id, workflow_name: w.name, folder_id: w.folder_id || null, folder_path: folderPath(st.folders, w.folder_id), version: st.version }, st.workflows);
  });

  async function pick(id, wanted = "latest") {
    st.sel = id; st.version = wanted; st.versions = [];
    paint();
    try {
      const list = await get(`/workflows/${id}/versions`);
      if (st.sel !== id) return;            // another one was picked meanwhile
      st.versions = list;
    } catch { /* "Latest published" stays available */ }
    paint();
  }
  const go = (folderId) => { st.folder = folderId; paint(); };

  function paint() {
    const here = st.folders.filter((f) => (f.parent_id || null) === st.folder);
    const items = st.workflows.filter((w) => (w.folder_id || null) === st.folder);
    const chain = folderChain(st.folders, st.folder);
    const crumb = (id, label, last) => h("button", { class: "linkbtn", type: "button", "data-crumb": id || "root", "aria-current": last ? "page" : null, on: { click: () => go(id) } }, label);
    const sel = chosen();
    const known = st.versions.map((v) => String(v.version));
    const gone = st.version !== "latest" && st.versions.length && !known.includes(String(st.version));
    mount(body,
      h("nav", { class: "wf-crumbs", "aria-label": "Folder", "data-role": "picker-breadcrumb" }, h("span", { class: "help" }, "Location:"),
        crumb(null, ROOT_LABEL, !chain.length), chain.map((f, i) => [h("span", { class: "help" }, "/"), crumb(f.id, f.name, i === chain.length - 1)])),
      h("h4", {}, "Folders"),
      here.length ? h("ul", { class: "wf-folders", "data-role": "picker-folders" }, here.map((f) => {
        const n = countIn(st.folders, st.workflows, f.id);
        return h("li", {}, h("button", { type: "button", "data-picker-folder": f.id, on: { click: () => go(f.id) } }, h("strong", {}, f.name), h("small", {}, `${n} published`)));
      })) : h("p", { class: "help", "data-role": "picker-no-folders" }, "No subfolders here."),
      h("h4", {}, "Published workflows"),
      items.length ? h("div", { class: "tablewrap wf-picklist" }, h("table", { class: "grid", "data-role": "picker-workflows" },
        h("thead", {}, h("tr", {}, ["", "Workflow name", "Description", "Version", "Updated"].map((x) => h("th", {}, x)))),
        h("tbody", {}, items.map((w) => h("tr", { class: w.id === st.sel ? "selected" : "", "data-picker-row": w.id, on: { click: () => { if (st.sel !== w.id) pick(w.id); } } },
          h("td", {}, h("input", { type: "radio", name: "wf-pick", checked: w.id === st.sel, "data-picker-workflow": w.id, "aria-label": `Select ${w.name}`, on: { change: () => pick(w.id) } })),
          h("td", {}, h("span", { class: "wf-pickname" }, workflowIcon("call_workflow", { size: 20 }), w.name)), h("td", {}, w.description || "—"),
          h("td", {}, `v${w.published_version}`), h("td", {}, fmtTime(w.updated_at)))))))
        : h("p", { class: "help", "data-role": "picker-empty" }, st.workflows.length ? "No published workflows in this folder." : "This project has no other published workflow yet. Open the child workflow and press Publish first."),
      sel ? h("div", { class: "wf-picked", "data-role": "picker-selected" }, h("p", {}, "Selected: ", h("strong", {}, sel.name), ` in ${folderPath(st.folders, sel.folder_id)}`),
        h("label", { class: "field" }, h("span", { class: "flabel" }, "Version to call"),
          h("select", { "data-role": "picker-version", value: String(st.version), on: { change: (e) => { st.version = e.target.value === "latest" ? "latest" : Number(e.target.value); paint(); } } },
            h("option", { value: "latest" }, `Latest published (now v${sel.published_version})`),
            st.versions.map((v) => h("option", { value: String(v.version) }, `v${v.version}${v.note ? ` · ${v.note}` : ""}`)),
            gone ? h("option", { value: String(st.version) }, `v${st.version} (not available)`) : null)),
        gone ? h("p", { class: "bad", "data-role": "picker-version-gone" }, `Version ${st.version} is not available. Choose another one.`) : null) : null);
    if (!sel || gone) select.setAttribute("disabled", ""); else select.removeAttribute("disabled");
    select.disabled = !sel || !!gone;
  }

  async function load() {
    try {
      const [folders, workflows] = await Promise.all([get(`/projects/${projectId}/folders`), get(`/projects/${projectId}/workflows`)]);
      st.folders = folders;
      st.workflows = workflows.filter((w) => w.id !== excludeId && w.published_version);
    } catch (e) {
      mount(body, h("p", { class: "bad", "data-role": "picker-error" }, `Could not load the published workflows: ${e.message}`),
        h("button", { class: "btn", type: "button", "data-action": "picker-retry", on: { click: load } }, "Try again"));
      return;
    }
    const current = st.workflows.find((w) => w.id === value);
    if (current) { st.folder = current.folder_id || null; await pick(current.id, version || "latest"); }
    else paint();
  }
  await load();
  return modal;
}
