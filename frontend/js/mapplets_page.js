// M49: Mapplet management. A Mapplet is built in the visual designer (mapplet_editor.js).
import { h, mount, toast, fmtTime } from "./ui.js";
import { get, post, put, del, session, can, loadPermissions } from "./api.js";
import { emptyState, loadingState } from "./components.js";
import { openModal, closeModal } from "./modal.js";
import { currentWorkspace } from "./pages.js";
import { summarize, copyName, STARTER } from "./mapplets_logic.js";

export async function mappletsPage(root) {
  mount(root, loadingState());
  const { list: workspaces, current } = await currentWorkspace();
  if (!current) { mount(root, emptyState({ title: "No workspace yet", text: "Create a workspace under Projects to add Mapplets." })); return {}; }
  session.update({ workspaceId: current.id });   // permissions are per workspace, so they are loaded after this
  await loadPermissions();
  const projects = await get(`/projects?workspace_id=${current.id}`);
  const workspacePicker = workspaces.length > 1 && h("select", { "aria-label": "Workspace", on: { change: async (e) => { session.update({ workspaceId: e.target.value }); await mappletsPage(root); } } },
    workspaces.map((w) => h("option", { value: w.id, selected: w.id === current.id }, w.name)));
  if (!projects.length) { mount(root, h("div", { class: "content" }, workspacePicker, emptyState({ title: "No project yet", text: "Create a project to add Mapplets." }))); return {}; }
  const write = can("asset.write");
  let project = projects[0].id, items = [], query = "";
  const rows = h("tbody", {});

  const safely = (fn) => async () => { try { await fn(); } catch (e) { toast(e.message, "error"); } };
  const button = (label, fn) => h("button", { class: "btn small", type: "button", on: { click: safely(fn) } }, label);
  const reload = async () => { items = await get(`/projects/${project}/mapplets`); draw(); };

  function create() {
    const name = h("input", { placeholder: "MP_Name", "aria-label": "Name" }), about = h("input", { placeholder: "Description", "aria-label": "Description" });
    const problems = h("p", { role: "alert" });
    const save = async () => {
      let made;
      try { made = await post(`/projects/${project}/mapplets`, { name: name.value.trim(), description: about.value, definition: STARTER }); }
      catch (e) { problems.textContent = e.message; return; }
      closeModal();
      window.location.hash = `#/mapplet/${made.id}`;
    };
    openModal({ title: "New Mapplet", body: h("div", {}, h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "Description", about), problems),
      footer: [button("Create and design", save)] });
  }

  async function dependencies(item) {
    const full = await get(`/mapplets/${item.id}`);
    openModal({ title: `Where ${item.name} is used`, body: full.used_by.length
      ? h("ul", {}, full.used_by.map((u) => h("li", {}, h("a", { href: `#/mapping/${u.mapping_id}`, on: { click: () => closeModal() } }, u.name), ` (version ${u.versions.join(", ")})`)))
      : h("p", {}, "No mapping uses this Mapplet.") });
  }

  function draw() {
    const shown = items.filter((m) => `${m.name} ${m.description || ""}`.toLowerCase().includes(query));
    mount(rows, ...shown.map((m) => {
      const c = summarize(m);
      return h("tr", {},
        [m.name, m.description || "", `v${m.version}`, c.transformations, c.inputs, c.outputs, m.usage_count, fmtTime(m.updated_at)].map((v) => h("td", {}, v)),
        h("td", {}, button(write ? "Design" : "Open", () => { window.location.hash = `#/mapplet/${m.id}`; }), button("Used by", () => dependencies(m)),
          write && button("Duplicate", async () => {
            await post(`/projects/${project}/mapplets`, { name: copyName(m.name, items.map((x) => x.name)), description: m.description, definition: m.definition });
            await reload();
          }),
          write && button("Delete", () => openModal({ title: `Delete ${m.name}?`, body: h("p", {}, "All its versions are removed."),
            footer: [button("Delete Mapplet", async () => { await del(`/mapplets/${m.id}`); closeModal(); await reload(); })] }))));
    }), ...(shown.length ? [] : [h("tr", {}, h("td", { colspan: 9 }, items.length ? "No Mapplet matches the search." : "No Mapplets in this project yet."))]));
  }

  mount(root, h("div", { class: "content" }, h("h1", {}, "Mapplets"),
    workspacePicker,
    h("select", { "aria-label": "Project", on: { input: async (e) => { project = e.target.value; await safely(reload)(); } } },
      projects.map((p) => h("option", { value: p.id }, p.name))),
    h("input", { type: "search", placeholder: "Search", "aria-label": "Search", on: { input: (e) => { query = e.target.value.toLowerCase(); draw(); } } }),
    write && button("New Mapplet", create),
    h("div", { style: "overflow-x:auto" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, ["Name", "Description", "Version", "Transformations", "Inputs", "Outputs", "Used by", "Modified", "Actions"].map((t) => h("th", {}, t)))),
      rows))));
  await safely(reload)();
  return {};
}
