// Screens: login, Explore (projects), project work areas (mappings, sessions, workflows, connections, run history).
import { h, mount, toast, fmtTime, fmtDuration } from "./ui.js";
import { get, post, put, del, api, session, ApiError } from "./api.js";
import { field, textInput, selectInput, checkInput } from "./forms.js";
import { badge, executionDetail, runResult } from "./results.js";
import { TEMPLATES } from "./templates.js";
import { standardizeSpec } from "./endpoint.js";
import { CATEGORIES, SSL_MODES, DEFAULT_PORT, HOST_EXAMPLE, NAME_EXAMPLE, typeLabel, categoryLabel, typesOf, isFileType, prefixOf, stripTypedPrefix, fullName, blankConnection, fromRow, switchType, connectionProblems, connectionBody, testMessage, whereOf, passwordLabel } from "./connections.js";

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
  { key: "sessions", label: "Sessions", href: `#/project/${project.id}/sessions`, active: active === "sessions" },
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
  const builders = { mappings: (a) => folderArea({ ...a, kind: "mappings" }), sessions: (a) => folderArea({ ...a, kind: "sessions" }), workflows: soonArea, connections: connectionsArea, runs: runsArea };
  const key = builders[area] ? area : "mappings";
  const part = await builders[key]({ project, workspace: current, sub, area: key });
  mount(root, workArea({ nav: projectNav(project, key), crumbs: part.crumbs, title: part.title, actions: part.actions, body: part.body }));
}

// Folders are shared by all asset types of a project; each area shows its own kind of asset.
const KINDS = {
  mappings: {
    title: "Mappings", list: (project) => get(`/projects/${project.id}/mappings`),
    headers: ["Type", "Name", "Revision", "Published", "Updated"],
    folderRow: (f, link) => ["Folder", link, "", "", fmtTime(f.created_at)],
    row: (m) => ["Mapping", h("a", { href: `#/mapping/${m.id}`, "data-mapping": m.id }, m.name), m.latest_revision, m.latest_version || "—", fmtTime(m.updated_at)],
    empty: "No mappings or folders yet. Use New to create one.", newKey: "mapping", newLabel: "New mapping",
  },
  sessions: {
    title: "Sessions", list: (project) => get(`/projects/${project.id}/sessions`),
    headers: ["Type", "Name", "Mapping", "Version", "Last run", ""],
    folderRow: (f, link) => ["Folder", link, "", "", "", ""],
    row: (t) => ["Session", h("a", { href: `#/session/${t.id}`, "data-session": t.id }, t.name), t.mapping_name, t.version_label || "latest published",
      t.last_status ? [badge(t.last_status), " ", fmtTime(t.last_run_at)] : "—",
      h("button", { class: "btn small", type: "button", "data-action": "run-session", "data-session": t.id, on: { click: guarded(async () => {
        const r = await post(`/sessions/${t.id}/run`);
        toast(`${t.name}: ${r.status}`, r.status === "failed" ? "error" : "ok"); reload();
      }) } }, "Run")],
    empty: "No sessions yet. A session runs a published mapping with its own parameter values. Use New to create one.", newKey: "session", newLabel: "New session",
  },
};

async function folderArea({ project, sub, kind }) {
  const cfg = KINDS[kind];
  const [folders, items, mappings] = await Promise.all([
    get(`/projects/${project.id}/folders`), cfg.list(project), kind === "sessions" ? get(`/projects/${project.id}/mappings`) : Promise.resolve([])]);
  const folder = folders.find((f) => f.id === sub) || null;
  const here = folder ? folder.id : null;
  const chain = [];
  for (let f = folder; f; f = folders.find((x) => x.id === f.parent_id)) chain.unshift(f);
  const crumbs = [h("a", { href: `#/project/${project.id}/${kind}` }, project.name), ...chain.flatMap((f) => [" / ", h("a", { href: `#/project/${project.id}/${kind}/${f.id}` }, f.name)])];
  const panel = h("div", {});
  const close = () => mount(panel);
  const cancel = h("button", { class: "btn", type: "button", on: { click: close } }, "Cancel");
  const newFolder = () => {
    const f = { name: "" };
    mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New folder"), h("div", { class: "form" },
      field("Name", textInput("", (v) => { f.name = v; }, { placeholder: "e.g. Daily loads" })),
      h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", "data-action": "create-folder", on: { click: guarded(async () => {
        await post(`/projects/${project.id}/folders`, { name: f.name, parent_id: here }); reload();
      }) } }, "Create folder"), cancel))));
  };
  const newMapping = () => {
    const f = { name: "", template: "blank" };
    mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New mapping"), h("div", { class: "form" },
      field("Name", textInput("", (v) => { f.name = v; }, { placeholder: "e.g. Load active customers" })),
      field("Start from", selectInput("blank", Object.entries(TEMPLATES).map(([k, t]) => [k, t.label]), (v) => { f.template = v; })),
      h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", "data-action": "create-mapping", on: { click: guarded(async () => {
        // starter templates are written with the per-technology nodes; the mapping starts with the standard Source / Target / Lookup for this workspace's connections
        const { current } = await currentWorkspace();
        let conns = [];
        try { conns = await get(`/connections?workspace_id=${current.id}`); } catch { conns = []; }   // no permission or no connections: the template just waits for one
        const { spec, pending } = standardizeSpec(TEMPLATES[f.template].spec, conns);
        const m = await post(`/projects/${project.id}/mappings`, { name: f.name, folder_id: here, spec });
        if (pending) toast(`${pending} file ${pending === 1 ? "node needs" : "nodes need"} a file connection: create one on the Connections page (Files, folder empty for the sample data), then select it in the node.`, "ok");
        go(`#/mapping/${m.id}`);
      }) } }, "Create mapping"), cancel))));
  };
  const newSession = () => {
    const f = { name: "", mapping_id: mappings[0] ? mappings[0].id : "" };
    mount(panel, h("div", { class: "newpanel" }, h("h3", {}, "New session"),
      mappings.length ? h("div", { class: "form" },
        field("Name", textInput("", (v) => { f.name = v; }, { placeholder: "e.g. Nightly customer load" })),
        field("Mapping to run", selectInput(f.mapping_id, mappings.map((m) => [m.id, m.latest_version ? `${m.name} (published ${m.latest_version})` : `${m.name} (not published yet)`]), (v) => { f.mapping_id = v; }),
          "A session can only run a mapping once it has a published version."),
        h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", "data-action": "create-session", on: { click: guarded(async () => {
          const t = await post(`/projects/${project.id}/sessions`, { name: f.name, mapping_id: f.mapping_id, folder_id: here });
          go(`#/session/${t.id}`);
        }) } }, "Create session"), cancel))
        : h("div", {}, h("p", {}, "This project has no mappings yet. Create a mapping first."), cancel)));
  };
  const menu = [{ key: cfg.newKey, label: cfg.newLabel, onClick: kind === "mappings" ? newMapping : newSession }, { key: "folder", label: "New folder", onClick: newFolder }];
  const rows = [
    ...folders.filter((f) => (f.parent_id || null) === here).map((f) => cfg.folderRow(f, h("a", { href: `#/project/${project.id}/${kind}/${f.id}`, "data-folder": f.id }, f.name))),
    ...items.filter((i) => (i.folder_id || null) === here).map(cfg.row),
  ];
  return {
    crumbs, title: folder ? folder.name : cfg.title, actions: [newMenu(menu)],
    body: [panel, rows.length ? table(cfg.headers, rows) : h("p", { class: "help" }, folder ? "This folder is empty." : cfg.empty)],
  };
}

function soonArea() {
  return {
    title: "Workflows",
    actions: [h("button", { class: "btn primary", type: "button", disabled: true, "data-action": "new-disabled", title: "Not built yet" }, "New ▾")],
    body: h("div", { class: "newpanel" }, h("h3", {}, "Not built yet"),
      h("p", {}, "A workflow chains sessions together with success and failure branches, waits and notifications. Workflows come after schedules for sessions."),
      h("p", { class: "help" }, "Until then, run a session from the Sessions area, or a mapping from the designer.")),
  };
}

// Connections belong to the workspace, so every project of the workspace shares them.
// One standard flow for every kind: New connection -> choose the connection type (Database or Files) -> the fields of that type.
async function connectionsBody(workspace) {
  const conns = await get(`/connections?workspace_id=${workspace.id}`);
  const out = h("div", { class: "result" });
  const panel = h("div", {});
  const previewForm = { schema: "", table: "" };   // blank schema: PostgreSQL uses "public", MySQL the connection's own database
  const passwordInput = (value, onInput, placeholder) => h("input", { type: "password", autocomplete: "new-password", spellcheck: "false", "data-role": "conn-password", placeholder, on: { input: (e) => onInput(e.target.value) } });
  // One form for creating and editing. An existing connection keeps its name and type.
  const openForm = (existing = null, draft = null) => {
    const editing = !!existing;
    const f = draft || (editing ? fromRow(existing) : blankConnection("postgres"));
    const result = h("div", { class: "result" });
    const problems = () => connectionProblems(f, { creating: !editing });
    const check = () => { const p = problems(); if (p.length) toast(p[0], "error"); return !p.length; };
    const file = isFileType(f.type);
    const prefix = prefixOf(f.type);
    const preview = h("small", { class: "help", "data-role": "conn-fullname" });
    const showFull = () => preview.replaceChildren(f.name && stripTypedPrefix(f.type, f.name) ? `Full name: ${fullName(f.type, f.name)}` : `The ${prefix} prefix is added automatically.`);
    showFull();
    const nameInput = h("input", { type: "text", value: f.name, placeholder: NAME_EXAMPLE[f.type], "data-role": "conn-name", on: { input: (e) => {
      const rest = stripTypedPrefix(f.type, e.target.value);       // typing the prefix again never duplicates it
      f.name = rest; if (rest !== e.target.value) e.target.value = rest; showFull();
    } } });
    const done = () => { f.password = ""; mount(panel); };          // the typed password is dropped as soon as the form closes
    const dbFields = () => [
      field("Host", textInput(f.host, (v) => { f.host = v; }, { placeholder: HOST_EXAMPLE[f.type] }), "Host name or IP address."),
      field("Port", textInput(f.port, (v) => { f.port = v; }, { placeholder: DEFAULT_PORT[f.type] })),
      field("Database", textInput(f.database, (v) => { f.database = v; })),
      field("User", textInput(f.user, (v) => { f.user = v; })),
      field("SSL mode", selectInput(f.sslmode, SSL_MODES[f.type], (v) => { f.sslmode = v; })),
      field("Password", passwordInput(f.password, (v) => { f.password = v; }, editing && f.has_password ? "•••••••• stored: leave blank to keep it" : "password"),
        editing && f.has_password ? "The stored password is never shown. Type a new one only to replace it." : "Hidden while you type. Stored encrypted; it is never shown again."),
      editing && f.has_password ? checkInput(f.clear_password, (v) => { f.clear_password = v; }, "Remove the stored password") : null,
      field("Password reference (alternative)", textInput(f.secret_ref, (v) => { f.secret_ref = v; }, { placeholder: `env:DFX_SECRET_${f.type === "mysql" ? "DEMO_MYSQL" : "DEMO_PG"}` }),
        "Optional: the name of a server environment secret (env:DFX_SECRET_NAME) instead of a typed password."),
    ];
    const fileFields = () => [
      field("Folder", textInput(f.directory, (v) => { f.directory = v; }, { placeholder: "customers", "data-role": "conn-directory" }),
        "Relative to the server's data folder; leave empty for the data folder itself. Files are always chosen inside this folder."),
      field("Delimiter", textInput(f.delimiter, (v) => { f.delimiter = v; }, { "data-role": "conn-delimiter" }), "Default column separator of the files (a comma for CSV)."),
    ];
    mount(panel, h("div", { class: "newpanel" }, h("h3", {}, editing ? `Edit ${typeLabel(f.type)} connection ${f.name}` : "New connection"),
      h("div", { class: "form" },
        editing ? field("Connection type", h("p", { class: "help", "data-role": "conn-type" }, `${categoryLabel(f.category)} · ${typeLabel(f.type)}`), "The type of a connection cannot be changed.")
          : field("Connection type", selectInput(f.category, CATEGORIES.map((c) => [c.value, c.label]), (v) => openForm(null, switchType(f, typesOf(v)[0][0]))), "Choose what kind of connection this is; the fields below follow."),
        !editing && typesOf(f.category).length > 1
          ? field("Type of database", selectInput(f.type, typesOf(f.category), (v) => openForm(null, switchType(f, v)))) : null,
        editing ? field("Name", h("p", { class: "help", "data-role": "conn-name-fixed" }, f.name), "The name cannot be changed: mappings refer to it.")
          : field("Name", h("span", { class: "prefixed" }, h("span", { class: "prefix", "data-role": "conn-prefix" }, prefix), nameInput), preview),
        ...(file ? fileFields() : dbFields()),
        h("div", { class: "row" },
          h("button", { class: "btn", type: "button", "data-action": "test-new-connection", on: { click: guarded(async () => {
            if (!check()) return;
            const r = await post("/connections/test", { ...connectionBody(f, { creating: false }), ...(editing ? { connection_id: existing.id } : {}) });
            mount(result, h("p", { class: r.ok ? "good" : "bad", "data-role": "form-test-result" }, testMessage(r)));
          }) } }, "Test connection"),
          h("button", { class: "btn primary", type: "button", "data-action": "create-connection", on: { click: guarded(async () => {
            if (!check()) return;
            if (editing) { await put(`/connections/${existing.id}`, connectionBody(f, { creating: false })); toast("Connection saved", "ok"); }
            else { await post("/connections", connectionBody(f, { workspaceId: workspace.id })); toast("Connection created", "ok"); }
            done(); reload();
          }) } }, editing ? "Save changes" : "Create connection"),
          h("button", { class: "btn", type: "button", "data-action": "cancel-connection", on: { click: done } }, "Cancel")),
        result)));
  };
  const body = [
    h("p", { class: "help" }, `Connections belong to the workspace “${workspace.name}” and are shared by all its projects. Database connections (db_…) store where the data lives and its login; file connections (ff_…) point at a folder of flat files. Passwords are hidden while typed, stored encrypted and never shown again.`),
    panel,
    conns.length ? table(["Name", "Category", "Type", "Server / folder", "Database", "User", "Password", ""], conns.map((c) => [c.name, categoryLabel(c.category || (isFileType(c.type) ? "file" : "database")), typeLabel(c.type), whereOf(c), c.config.database || "—", c.config.user || "—", passwordLabel(c),
      [h("button", { class: "btn small", type: "button", "data-action": "test", "data-conn": c.name, on: { click: guarded(async () => {
        const r = await post(`/connections/${c.id}/test`);
        mount(out, h("p", { class: r.ok ? "good" : "bad" }, testMessage(r, c.name)));
      }) } }, "Test"),
      h("button", { class: "btn small", type: "button", "data-action": "edit", "data-conn": c.name, on: { click: () => openForm(c) } }, "Edit"),
      isFileType(c.type)
        ? h("button", { class: "btn small", type: "button", "data-action": "browse", "data-conn": c.name, on: { click: guarded(async () => {
          const r = await get(`/connections/${c.id}/files`);
          mount(out, h("p", {}, `${c.name}: ${r.entries.length} item(s) in ${whereOf(c)}`), table(["Name", "Kind", "Size"], r.entries.map((e) => [e.name, e.kind, e.size === undefined ? "" : String(e.size)])));
        }) } }, "Browse files")
        : h("button", { class: "btn small", type: "button", "data-action": "preview", "data-conn": c.name, on: { click: guarded(async () => {
          const schema = previewForm.schema || (c.type === "mysql" ? c.config.database : "public");
          const r = await get(`/connections/${c.id}/preview?schema=${encodeURIComponent(schema)}&table=${encodeURIComponent(previewForm.table)}&limit=20`);
          mount(out, h("p", {}, `${c.name}: ${schema}.${previewForm.table} (first ${r.rows.length} rows)`), table(r.columns, r.rows.map((row) => row.map((v) => (v === null ? "∅" : String(v))))));
        }) } }, "Preview table"),
      h("button", { class: "btn small danger", type: "button", on: { click: guarded(async () => { if (window.confirm(`Delete connection ${c.name}?`)) { await del(`/connections/${c.id}`); reload(); } }) } }, "Delete")]]))
      : h("p", { class: "help" }, "No connections yet. Use New → New connection to create one."),
    conns.some((c) => !isFileType(c.type)) ? h("div", { class: "form inline" }, h("span", {}, "Preview uses: "), textInput(previewForm.schema, (v) => { previewForm.schema = v; }, { placeholder: "schema / database" }), textInput(previewForm.table, (v) => { previewForm.table = v; }, { placeholder: "table" })) : null,
    out,
  ];
  return { body, actions: [newMenu([{ key: "connection", label: "New connection", onClick: () => openForm() }])] };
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
    ? table(["Started", "Finished", "Took", "Mapping", "Session", "Revision", "Version", "Status"], rows.map((r) => [h("a", { href: hrefOf(r), "data-run": r.id }, fmtTime(r.started_at)),
      r.finished_at ? fmtTime(r.finished_at) : "running…", fmtDuration(r.started_at, r.finished_at), r.mapping_name, r.session_name || "—", r.revision, r.version || "draft", badge(r.status)]))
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

// ---------- one session: settings, parameters, run, history ----------
export async function sessionPage(root, [sessionId]) {
  const t = await get(`/sessions/${sessionId}`);
  const { current } = await currentWorkspace();
  const project = (await get(`/projects?workspace_id=${current.id}`)).find((p) => p.id === t.project_id);
  const listHref = `#/project/${t.project_id}/sessions${t.folder_id ? "/" + t.folder_id : ""}`;
  const history = await get(`/executions?session_id=${sessionId}&limit=20`);
  const st = { name: t.name, description: t.description || "", version: t.version_label || "", params: { ...(t.params || {}) },
    error_policy: t.error_policy || "", max_errors: t.max_errors === null || t.max_errors === undefined ? "" : String(t.max_errors) };
  const declared = t.declared_parameters || [];
  const declaredNames = new Set(declared.map((p) => p.name));
  const extra = Object.keys(st.params).filter((k) => !declaredNames.has(k));
  const out = h("div", {});
  const paramRow = (name, type, def, note) => h("label", { class: "field" },
    h("span", { class: "flabel" }, `${name}${type ? ` (${type})` : ""}`),
    textInput(st.params[name] === undefined ? "" : String(st.params[name]), (v) => { if (v === "") delete st.params[name]; else st.params[name] = v; },
      { placeholder: def !== undefined && def !== null ? `default: ${def}` : "no default: a value is required", "data-param": name }),
    note ? h("small", { class: "help" }, note) : null);
  async function save() {
    const max = st.max_errors.trim() === "" ? null : Number.parseInt(st.max_errors, 10);
    if (max !== null && (!Number.isInteger(max) || max < 0)) throw new ApiError(422, "Stop-after must be a whole number, or empty for no limit");
    await api("PUT", `/sessions/${sessionId}`, { name: st.name, description: st.description || null, version: st.version || null, params: st.params, error_policy: st.error_policy || null, max_errors: max });
  }
  const body = [
    h("div", { class: "newpanel wide" }, h("div", { class: "form" },
      field("Name", textInput(st.name, (v) => { st.name = v; })),
      field("Description (optional)", textInput(st.description, (v) => { st.description = v; })),
      field("Mapping", h("div", {}, h("a", { href: `#/mapping/${t.mapping_id}`, "data-role": "mapping-link" }, t.mapping_name), h("small", { class: "help" }, " opens in the designer"))),
      field("Version to run", selectInput(st.version, [["", "Latest published"], ...t.versions.map((v) => [v.label, `Pinned to ${v.label}`])], (v) => { st.version = v; }),
        t.versions.length ? "Pinning keeps this session on that version even after newer ones are published." : "The mapping has no published version yet, so this session cannot run. Publish one in the designer."),
      h("h3", {}, "Parameter values"),
      declared.length || extra.length
        ? h("div", { class: "form" }, ...declared.map((p) => paramRow(p.name, p.type, p.default)), ...extra.map((n) => paramRow(n, "", undefined, "Not declared by the mapping: running will fail until you clear this.")),
          h("small", { class: "help" }, `Declared in the ${t.parameters_source}. Empty values use the mapping's default.`))
        : h("p", { class: "help" }, "This mapping declares no parameters."),
      h("h3", {}, "Error handling"),
      field("When a row has a problem", selectInput(st.error_policy, [["", "Use the mapping's setting"], ["reject", "Reject the row and continue"], ["fail", "Fail the whole run"]], (v) => { st.error_policy = v; })),
      field("Stop after this many rejected rows", textInput(st.max_errors, (v) => { st.max_errors = v; }, { placeholder: "no limit" })),
      h("div", { class: "row" },
        h("button", { class: "btn primary", type: "button", "data-action": "save-session", on: { click: guarded(async () => { await save(); toast("Session saved", "ok"); reload(); }) } }, "Save"),
        h("button", { class: "btn go", type: "button", "data-action": "run-now", on: { click: guarded(async () => {
          await save();                                         // a run always uses what is saved
          const r = await post(`/sessions/${sessionId}/run`);
          mount(out, h("h3", {}, `Run finished: revision ${r.revision}, version ${r.version}`), runResult(r.result),
            h("p", {}, h("a", { href: `#/project/${t.project_id}/runs/${r.execution_id}` }, "Open run detail")));
          toast(`Run finished: ${r.status}`, r.status === "failed" ? "error" : "ok");
        }) } }, "Save and run now"),
        h("button", { class: "btn danger", type: "button", "data-action": "delete-session", on: { click: guarded(async () => {
          if (window.confirm(`Delete session ${t.name}? Its run history is kept.`)) { await del(`/sessions/${sessionId}`); go(listHref); }
        }) } }, "Delete")))),
    out,
    h("h3", {}, "Run history"),
    history.length ? table(["Started", "Finished", "Took", "Version", "Status"], history.map((r) => [h("a", { href: `#/project/${t.project_id}/runs/${r.id}`, "data-run": r.id }, fmtTime(r.started_at)),
      r.finished_at ? fmtTime(r.finished_at) : "running…", fmtDuration(r.started_at, r.finished_at), r.version || "draft", badge(r.status)]))
      : h("p", { class: "help" }, "This session has not run yet."),
  ];
  mount(root, workArea({ nav: projectNav(project || { id: t.project_id, name: "Project" }, "sessions"), crumbs: [h("a", { href: listHref }, "← Sessions")], title: t.name, body }));
}
