// Mapping Explorer: the designer's left sidebar. Lists the project's folders and mappings so you can switch
// mappings without going back to the project page. It is navigation; the one thing it can change (M39) is deleting an EMPTY folder, offered
// only to users who hold asset.delete and always through the same confirmation window as the project pages (the server checks again).
import { h, mount } from "./ui.js";
import { get, can } from "./api.js";
import { confirmDelete } from "./delete_ui.js";
import { icon } from "./components.js";

/** Nest mappings under their folders. A folder whose parent is missing is shown at the top level. */
export function buildTree(folders, mappings) {
  const byId = new Map(folders.map((f) => [f.id, { ...f, folders: [], mappings: [] }]));
  const root = { folders: [], mappings: [] };
  for (const f of byId.values()) (byId.get(f.parent_id) || root).folders.push(f);
  for (const m of mappings) (byId.get(m.folder_id) || root).mappings.push(m);
  const byName = (a, b) => String(a.name).localeCompare(String(b.name));
  const sort = (n) => { n.folders.sort(byName); n.mappings.sort(byName); n.folders.forEach(sort); };
  sort(root);
  return root;
}

/** Ids of the folders that contain `mappingId`, from the outermost to the innermost. */
export function folderChain(folders, mappings, mappingId) {
  const m = mappings.find((x) => x.id === mappingId);
  const chain = [];
  const seen = new Set();
  for (let f = m && folders.find((x) => x.id === m.folder_id); f && !seen.has(f.id); f = folders.find((x) => x.id === f.parent_id)) { seen.add(f.id); chain.unshift(f.id); }
  return chain;
}

/**
 * Builds the sidebar element. It fills itself in once the lists arrive.
 * opts: projectId, currentId, onNavigate(event) (called before a link is followed, may preventDefault),
 *       isDisposed() -> true once the designer has been left.
 */
export function mappingExplorer({ projectId, currentId, onNavigate, isDisposed = () => false }) {
  const box = h("section", { class: "explorer", "data-role": "explorer" });
  const body = h("div", { class: "exbody" });
  const filter = h("input", { type: "text", placeholder: "Filter mappings", "data-role": "explorer-filter", "aria-label": "Filter mappings" });
  const data = { folders: [], mappings: [], open: new Set(), query: "", state: "loading" };

  const link = (m) => h("a", { class: `exitem${m.id === currentId ? " active" : ""}`, href: `#/mapping/${m.id}`, "data-mapping": m.id,
    title: m.name, "aria-current": m.id === currentId ? "page" : null, on: { click: (e) => { if (onNavigate && m.id !== currentId) onNavigate(e); } } }, m.name);

  function renderNode(node, q, depth) {
    const items = [];
    for (const f of node.folders) {
      const inner = renderNode(f, q, depth + 1);
      if (q && !inner.length) continue;
      const open = q ? true : data.open.has(f.id);
      items.push(h("li", { class: "exfolder" }, h("div", { class: "exfolder-row" },
        h("button", { class: "exfolder-btn", type: "button", "data-folder": f.id, "aria-expanded": open ? "true" : "false",
          on: { click: () => { if (data.open.has(f.id)) data.open.delete(f.id); else data.open.add(f.id); paint(); } } }, open ? "▾\u00a0" : "▸\u00a0", f.name),
        can("asset.delete") ? h("button", { class: "exfolder-del", type: "button", "data-action": "delete-folder", "data-id": f.id, title: `Delete folder ${f.name}`, "aria-label": `Delete folder ${f.name}`,
          on: { click: () => confirmDelete({ noun: "folder", name: f.name, dependenciesPath: `/projects/${projectId}/folders/${f.id}/dependencies`,
            deletePath: `/projects/${projectId}/folders/${f.id}`, onDeleted: () => { data.open.delete(f.id); load(); } }) } }, icon("trash", 13)) : null),
        open ? h("ul", { class: "extree" }, inner) : null));
    }
    for (const m of node.mappings) if (!q || String(m.name).toLowerCase().includes(q)) items.push(h("li", {}, link(m)));
    return items;
  }

  function paint() {
    if (data.state === "loading") return mount(body, h("p", { class: "help" }, "Loading mappings…"));
    if (data.state === "error") return mount(body, h("p", { class: "help" }, "The mapping list could not be loaded."));
    const q = data.query.trim().toLowerCase();
    const items = renderNode(buildTree(data.folders, data.mappings), q, 0);
    mount(body, items.length ? h("ul", { class: "extree root" }, items) : h("p", { class: "help" }, q ? "No mapping matches." : "This project has no mappings."));
  }

  filter.addEventListener("input", (e) => { data.query = e.target.value; paint(); });
  mount(box,
    h("div", { class: "exhead" }, h("strong", {}, "Mapping Explorer")),
    h("a", { class: "exall", href: `#/project/${projectId}/mappings`, "data-role": "explorer-all", on: { click: (e) => { if (onNavigate) onNavigate(e); } } }, "← All mappings and folders"),
    filter, body);
  paint();

  const load = (first) => Promise.all([get(`/projects/${projectId}/mappings`), get(`/projects/${projectId}/folders`)]).then(([mappings, folders]) => {
    if (isDisposed()) return;
    data.mappings = mappings || []; data.folders = folders || []; data.state = "ready";
    if (first) data.open = new Set(folderChain(data.folders, data.mappings, currentId));
    paint();
  }).catch(() => { if (isDisposed()) return; data.state = "error"; paint(); });
  load(true);

  return box;
}
