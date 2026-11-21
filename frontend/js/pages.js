// Screens: login, Explore (projects), project work areas (mappings, sessions, workflows, connections, run history).
import { h, mount, toast, fmtTime } from "./ui.js";
import { get, post, del, api, session, ApiError } from "./api.js";
import { field, textInput, selectInput } from "./forms.js";
import { badge, executionDetail } from "./results.js";
import { TEMPLATES } from "./templates.js";

const go = (hash) => { window.location.hash = hash; };
const reload = () => window.dispatchEvent(new Event("hashchange"));
const fail = (e) => toast(e instanceof ApiError ? e.message : `Unexpected error: ${e.message}`, "error");
const guarded = (fn) => async (...a) => { try { await fn(...a); } catch (e) { fail(e); if (!(e instanceof ApiError)) throw e; } };

// ---------- shared layout: left panel + content with a title row and a New button ----------
function workArea({ nav, title, crumbs, actions = [], body }) {
  return h("div", { class: "workarea" },
    h("aside", { class: "sidenav" }, nav.map((n) => (n.header
      ? h("div", { class: "sidehead" }, n.header)
      : h("a", { class: `side${n.active ? " active" : ""}`, href: n.href, "data-nav": n.key }, n.label, n.soon ? h("small", { class: "soon" }, "not built yet") : null)))),
    h("section", { class: "content" },
      crumbs ? h("div", { class: "crumbs" }, crumbs) : null,
      h("div", { class: "pagehead" }, h("h2", {}, title), h("div", { class: "actions" }, actions)),
      body));
}

function newMenu(items) {
  const list = h("div", { class: "items", hidden: true });
  const toggle = () => (list.hasAttribute("hidden") ? list.removeAttribute("hidden") : list.setAttribute("hidden", ""));
  for (const it of items) {
    list.appendChild(h("button", { class: "menuitem", type: "button", "data-new": it.key, on: { click: () => { list.setAttribute("hidden", ""); it.onClick(); } } }, it.label));
  }
  return h("div", { class: "menu" }, h("button", { class: "btn primary", type: "button", "data-action": "new", on: { click: toggle } }, "New ▾"), list);
}

const exploreNav = (active) => [
  { key: "projects", label: "Projects", href: "#/explore", active: active === "projects" },
  { key: "connections", label: "Connections", href: "#/connections", active: active === "connections" },
  { key: "runs", label: "Run history", href: "#/runs", active: active === "runs" },
];
const projectNav = (project, active) => [
  { header: project.name },
  { key: "back", label: "← All projects", href: "#/explore" },
  { key: "mappings", label: "Mappings", href: `#/project/${project.id}/mappings`, active: active === "mappings" },
  { key: "sessions", label: "Sessions", href: `#/project/${project.id}/sessions`, active: active === "sessions", soon: true },
  { key: "workflows", label: "Workflows", href: `#/project/${project.id}/workflows`, active: active === "workflows", soon: true },
  { key: "connections", label: "Connections", href: `#/project/${project.id}/connections`, active: active === "connections" },
  { key: "runs", label: "Run history", href: `#/project/${project.id}/runs`, active: active === "runs" },
];

async function currentWorkspace() {
  const list = await get("/workspaces");
  const want = (session.get() || {}).workspaceId;
  return { list, current: list.find((w) => w.id === want) || list[0] };
}

const table = (headers, rows) => h("table", { class: "grid" },
  h("thead", {}, h("tr", {}, headers.map((x) => h("th", {}, x)))),
  h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c))))));

// ---------- login ----------
export async function loginPage(root, _p, { onLogin }) {
  let mode = "login";
  const f = { email: "", password: "", org_name: "", display_name: "", workspace_name: "Default" };
  const render = () => {
    const inputs = [
      mode === "register" ? field("Organisation name", textInput(f.org_name, (v) => { f.org_name = v; })) : null,
      mode === "register" ? field("Your name", textInput(f.display_name, (v) => { f.display_name = v; })) : null,
      field("Email", textInput(f.email, (v) => { f.email = v; }, { type: "email", autocomplete: "username" })),
      field("Password", textInput(f.password, (v) => { f.password = v; }, { type: "password", autocomplete: mode === "login" ? "current-password" : "new-password" }), mode === "register" ? "At least 10 characters." : null),
      mode === "register" ? field("First workspace", textInput(f.workspace_name, (v) => { f.workspace_name = v; })) : null,
    ];
    mount(root, h("div", { class: "login" },
      h("h1", {}, "DataFlowX"),
      h("div", { class: "tabs" },
        h("button", { class: `tab${mode === "login" ? " active" : ""}`, type: "button", "data-tab": "login", on: { click: () => { mode = "login"; render(); } } }, "Log in"),
        h("button", { class: `tab${mode === "register" ? " active" : ""}`, type: "button", "data-tab": "register", on: { click: () => { mode = "register"; render(); } } }, "Create organisation")),
      h("div", { class: "form" }, ...inputs,
        h("button", { class: "btn primary", type: "button", "data-action": "submit", on: { click: guarded(submit) } }, mode === "login" ? "Log in" : "Create and log in"))));
  };
  async function submit() {
    if (mode === "register") await post("/auth/register", { org_name: f.org_name, email: f.email, display_name: f.display_name, password: f.password, workspace_name: f.workspace_name || "Default" });
    const r = await api("POST", "/auth/login", { email: f.email, password: f.password }, { noOrg: true });
    if (!r.organizations.length) throw new ApiError(403, "this account belongs to no organisation");
    const o = r.organizations[0];
    session.set({ token: r.access_token, email: f.email, orgId: o.organization_id, orgName: o.organization_name, role: o.role_id, orgs: r.organizations });
    onLogin();
  }
  render();
}

// ---------- Explore: the projects of this organisation ----------
export async function explorePage(root) {
  const { list, current } = await currentWorkspace();
  if (!current) { mount(root, h("div", { class: "content" }, h("p", {}, "This organisation has no workspace yet."))); return; }
  session.update({ workspaceId: current.id });
  const projects = await get(`/projects?workspace_id=${current.id}`);
  const panel = h("div", {});
  const form = { name: "", description: "" };
  const openForm = () => mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New project"),
    h("div", { class: "form" },
      field("Name", textInput("", (v) => { form.name = v; }, { placeholder: "e.g. Sales reporting" })),
      field("Description (optional)", textInput("", (v) => { form.description = v; })),
      h("div", { class: "row" },
        h("button", { class: "btn primary", type: "button", "data-action": "create-project", on: { click: guarded(async () => {
          const p = await post("/projects", { workspace_id: current.id, name: form.name, description: form.description || null });
          go(`#/project/${p.id}/mappings`);
        }) } }, "Create project"),
        h("button", { class: "btn", type: "button", on: { click: () => mount(panel) } }, "Cancel")))));
  mount(root, workArea({
    nav: exploreNav("projects"), title: "Projects",
    actions: [
      list.length > 1 ? selectInput(current.id, list.map((w) => [w.id, w.name]), (v) => { session.update({ workspaceId: v }); reload(); }) : h("span", { class: "help" }, `Workspace: ${current.name}`),
      newMenu([{ key: "project", label: "New project", onClick: openForm }]),
    ],
    body: [panel, projects.length
      ? table(["Name", "Description", "Mappings", "Updated"], projects.map((p) => [
        h("a", { href: `#/project/${p.id}/mappings`, "data-project": p.id }, p.name), p.description || "", p.mapping_count, fmtTime(p.updated_at)]))
      : h("p", { class: "help" }, "No projects yet. Use New to create the first one.")],
  }));
}

// ---------- project work areas ----------
export async function projectArea(root, [projectId, area = "mappings", sub]) {
  const { current } = await currentWorkspace();
  const project = (await get(`/projects?workspace_id=${current.id}`)).find((p) => p.id === projectId);
  if (!project) { mount(root, h("div", { class: "content" }, h("p", {}, "Project not found in this workspace."), h("a", { href: "#/explore" }, "← All projects"))); return; }
  const builders = { mappings: mappingsArea, sessions: soonArea, workflows: soonArea, connections: connectionsArea, runs: runsArea };
  const key = builders[area] ? area : "mappings";
  const part = await builders[key]({ project, workspace: current, sub, area: key });
  mount(root, workArea({ nav: projectNav(project, key), crumbs: part.crumbs, title: part.title, actions: part.actions, body: part.body }));
}

async function mappingsArea({ project, sub }) {
  const [folders, mappings] = await Promise.all([get(`/projects/${project.id}/folders`), get(`/projects/${project.id}/mappings`)]);
  const folder = folders.find((f) => f.id === sub) || null;
  const here = folder ? folder.id : null;
  const chain = [];
  for (let f = folder; f; f = folders.find((x) => x.id === f.parent_id)) chain.unshift(f);
  const crumbs = [h("a", { href: `#/project/${project.id}/mappings` }, project.name), ...chain.flatMap((f) => [" / ", h("a", { href: `#/project/${project.id}/mappings/${f.id}` }, f.name)])];
  const subfolders = folders.filter((f) => (f.parent_id || null) === here);
  const items = mappings.filter((m) => (m.folder_id || null) === here);
  const panel = h("div", {});
  const mform = { name: "", template: "blank" }, fform = { name: "" };
  const newMapping = () => mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New mapping"),
    h("div", { class: "form" },
      field("Name", textInput("", (v) => { mform.name = v; }, { placeholder: "e.g. Load active customers" })),
      field("Start from", selectInput("blank", Object.entries(TEMPLATES).map(([k, t]) => [k, t.label]), (v) => { mform.template = v; })),
      h("div", { class: "row" },
        h("button", { class: "btn primary", type: "button", "data-action": "create-mapping", on: { click: guarded(async () => {
          const m = await post(`/projects/${project.id}/mappings`, { name: mform.name, folder_id: here, spec: TEMPLATES[mform.template].spec });
          go(`#/mapping/${m.id}`);
        }) } }, "Create mapping"),
        h("button", { class: "btn", type: "button", on: { click: () => mount(panel) } }, "Cancel")))));
  const newFolder = () => mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New folder"),
    h("div", { class: "form" },
      field("Name", textInput("", (v) => { fform.name = v; }, { placeholder: "e.g. Daily loads" })),
      h("div", { class: "row" },
        h("button", { class: "btn primary", type: "button", "data-action": "create-folder", on: { click: guarded(async () => {
          await post(`/projects/${project.id}/folders`, { name: fform.name, parent_id: here });
          reload();
        }) } }, "Create folder"),
        h("button", { class: "btn", type: "button", on: { click: () => mount(panel) } }, "Cancel")))));
  const rows = [
    ...subfolders.map((f) => ["Folder", h("a", { href: `#/project/${project.id}/mappings/${f.id}`, "data-folder": f.id }, f.name), "", "", fmtTime(f.created_at)]),
    ...items.map((m) => ["Mapping", h("a", { href: `#/mapping/${m.id}`, "data-mapping": m.id }, m.name), m.latest_revision, m.latest_version || "—", fmtTime(m.updated_at)]),
  ];
  return {
    crumbs, title: folder ? folder.name : "Mappings",
    actions: [newMenu([{ key: "mapping", label: "New mapping", onClick: newMapping }, { key: "folder", label: "New folder", onClick: newFolder }])],
    body: [panel, rows.length ? table(["Type", "Name", "Revision", "Published", "Updated"], rows)
      : h("p", { class: "help" }, folder ? "This folder is empty." : "No mappings or folders yet. Use New to create one.")],
  };
}

function soonArea({ project, area }) {
  const text = area === "sessions"
    ? "A session runs a mapping with its own parameter values, schedule and retry rules, so one mapping can serve development, test and production. Sessions are the next thing to be built."
    : "A workflow chains sessions together with success and failure branches, waits and notifications. Workflows come after sessions.";
  return {
    title: area === "sessions" ? "Sessions" : "Workflows",
    actions: [h("button", { class: "btn primary", type: "button", disabled: true, "data-action": "new-disabled", title: "Not built yet" }, "New ▾")],
    body: h("div", { class: "newpanel" }, h("h3", {}, "Not built yet"), h("p", {}, text), h("p", { class: "help" }, "Until then, run mappings from the designer (Run draft or Run published).")),
  };
}

// Connections belong to the workspace, so every project of the workspace shares them.
async function connectionsBody(workspace) {
  const conns = await get(`/connections?workspace_id=${workspace.id}`);
  const f = { name: "", host: "", port: "5432", database: "", user: "", sslmode: "prefer", secret_ref: "" };
  const out = h("div", { class: "result" });
  const panel = h("div", {});
  const previewForm = { schema: "public", table: "" };
  const openForm = () => mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New PostgreSQL connection"),
    h("div", { class: "form" },
      field("Name", textInput("", (v) => { f.name = v; }, { placeholder: "demo_pg" }), "Letters, digits, . _ -  — mappings refer to this name."),
      field("Host", textInput("", (v) => { f.host = v; }, { placeholder: "postgres" })),
      field("Port", textInput(f.port, (v) => { f.port = v; })),
      field("Database", textInput("", (v) => { f.database = v; })),
      field("User", textInput("", (v) => { f.user = v; })),
      field("SSL mode", selectInput("prefer", ["disable", "allow", "prefer", "require", "verify-ca", "verify-full"], (v) => { f.sslmode = v; })),
      field("Password reference", textInput("", (v) => { f.secret_ref = v; }, { placeholder: "env:DFX_SECRET_DEMO_PG" }), "Must start with env:DFX_SECRET_ ."),
      h("div", { class: "row" },
        h("button", { class: "btn primary", type: "button", "data-action": "create-connection", on: { click: guarded(async () => {
          await post("/connections", { workspace_id: workspace.id, name: f.name, host: f.host, port: Number(f.port), database: f.database, user: f.user, sslmode: f.sslmode, secret_ref: f.secret_ref || null });
          toast("Connection created", "ok"); reload();
        }) } }, "Create connection"),
        h("button", { class: "btn", type: "button", on: { click: () => mount(panel) } }, "Cancel")))));
  const body = [
    h("p", { class: "help" }, `Connections belong to the workspace “${workspace.name}” and are shared by all its projects. A connection stores where the data lives plus a reference to its password (for example env:DFX_SECRET_DEMO_PG); the password itself is never stored here.`),
    panel,
    conns.length ? table(["Name", "Type", "Server", "Database", "User", "Password reference", ""], conns.map((c) => [c.name, c.type, `${c.config.host}:${c.config.port}`, c.config.database, c.config.user, c.secret_ref || "—",
      [h("button", { class: "btn small", type: "button", "data-action": "test", "data-conn": c.name, on: { click: guarded(async () => {
        const r = await post(`/connections/${c.id}/test`);
        mount(out, h("p", { class: r.ok ? "good" : "bad" }, r.ok ? `✓ ${c.name}: connected to ${r.database} as ${r.current_user} (${r.server_version})` : `✗ ${c.name}: ${r.error}`));
      }) } }, "Test"),
      h("button", { class: "btn small", type: "button", "data-action": "preview", "data-conn": c.name, on: { click: guarded(async () => {
        const r = await get(`/connections/${c.id}/preview?schema=${encodeURIComponent(previewForm.schema)}&table=${encodeURIComponent(previewForm.table)}&limit=20`);
        mount(out, h("p", {}, `${c.name}: ${previewForm.schema}.${previewForm.table} (first ${r.rows.length} rows)`), table(r.columns, r.rows.map((row) => row.map((v) => (v === null ? "∅" : String(v))))));
      }) } }, "Preview table"),
      h("button", { class: "btn small danger", type: "button", on: { click: guarded(async () => { if (window.confirm(`Delete connection ${c.name}?`)) { await del(`/connections/${c.id}`); reload(); } }) } }, "Delete")]]))
      : h("p", { class: "help" }, "No connections yet. Use New to create one."),
    conns.length ? h("div", { class: "form inline" }, h("span", {}, "Preview uses: "), textInput(previewForm.schema, (v) => { previewForm.schema = v; }, { placeholder: "schema" }), textInput(previewForm.table, (v) => { previewForm.table = v; }, { placeholder: "table" })) : null,
    out,
  ];
  return { body, actions: [newMenu([{ key: "connection", label: "New connection", onClick: openForm }])] };
}

async function connectionsArea({ workspace }) {
  const { body, actions } = await connectionsBody(workspace);
  return { title: "Connections", actions, body };
}

async function runsArea({ project, sub }) {
  if (sub) {
    const ex = await get(`/executions/${sub}`);
    return { crumbs: [h("a", { href: `#/project/${project.id}/runs` }, "Run history")], title: "Run detail", body: executionDetail(ex) };
  }
  const rows = await get(`/executions?project_id=${project.id}&limit=50`);
  return { title: "Run history", body: runsTable(rows, (r) => `#/project/${project.id}/runs/${r.id}`) };
}

function runsTable(rows, hrefOf) {
  return rows.length
    ? table(["Started", "Mapping", "Revision", "Version", "Status"], rows.map((r) => [h("a", { href: hrefOf(r), "data-run": r.id }, fmtTime(r.started_at)), r.mapping_name, r.revision, r.version || "draft", badge(r.status)]))
    : h("p", { class: "help" }, "No runs yet. Run a mapping from the designer.");
}

// ---------- workspace-level pages (reachable from Explore) ----------
export async function connectionsPage(root) {
  const { current } = await currentWorkspace();
  if (!current) { mount(root, h("div", { class: "content" }, h("p", {}, "No workspace."))); return; }
  const { body, actions } = await connectionsBody(current);
  mount(root, workArea({ nav: exploreNav("connections"), title: "Connections", actions, body }));
}

export async function runsPage(root, [executionId]) {
  if (executionId) {
    const ex = await get(`/executions/${executionId}`);
    mount(root, workArea({ nav: exploreNav("runs"), crumbs: [h("a", { href: "#/runs" }, "Run history")], title: "Run detail", body: executionDetail(ex) }));
    return;
  }
  const rows = await get("/executions?limit=50");
  mount(root, workArea({ nav: exploreNav("runs"), title: "Run history", body: runsTable(rows, (r) => `#/runs/${r.id}`) }));
}
