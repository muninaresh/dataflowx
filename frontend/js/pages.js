// Screens other than the designer.
import { h, mount, toast, fmtTime } from "./ui.js";
import { get, post, del, api, session, ApiError } from "./api.js";
import { field, textInput, selectInput } from "./forms.js";
import { badge, executionDetail } from "./results.js";
import { TEMPLATES } from "./templates.js";

const go = (hash) => { window.location.hash = hash; };
const fail = (e) => toast(e instanceof ApiError ? e.message : `Unexpected error: ${e.message}`, "error");
const guarded = (fn) => async (...a) => { try { await fn(...a); } catch (e) { fail(e); if (!(e instanceof ApiError)) throw e; } };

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

async function currentWorkspace() {
  const list = await get("/workspaces");
  const want = (session.get() || {}).workspaceId;
  return { list, current: list.find((w) => w.id === want) || list[0] };
}

export async function homePage(root) {
  const { list, current } = await currentWorkspace();
  if (!current) { mount(root, h("p", {}, "This organisation has no workspace yet.")); return; }
  session.update({ workspaceId: current.id });
  const projects = await get(`/projects?workspace_id=${current.id}`);
  let name = "";
  mount(root, h("div", { class: "page" },
    h("h2", {}, "Projects"),
    h("div", { class: "toolbar2" }, h("label", {}, "Workspace "),
      selectInput(current.id, list.map((w) => [w.id, w.name]), (v) => { session.update({ workspaceId: v }); window.dispatchEvent(new Event("hashchange")); })),
    projects.length ? h("ul", { class: "cards" }, projects.map((p) => h("li", {}, h("a", { href: `#/project/${p.id}`, "data-project": p.id }, p.name), p.description ? h("small", {}, p.description) : null)))
      : h("p", { class: "help" }, "No projects yet. Create the first one below."),
    h("div", { class: "form inline" }, textInput("", (v) => { name = v; }, { placeholder: "new project name" }),
      h("button", { class: "btn primary", type: "button", "data-action": "create-project", on: { click: guarded(async () => {
        const p = await post("/projects", { workspace_id: current.id, name });
        go(`#/project/${p.id}`);
      }) } }, "Create project"))));
}

export async function projectPage(root, [projectId]) {
  const { current } = await currentWorkspace();
  const projects = await get(`/projects?workspace_id=${current.id}`);
  const project = projects.find((p) => p.id === projectId);
  if (!project) { mount(root, h("div", { class: "page" }, h("p", {}, "Project not found in this workspace."), h("a", { href: "#/home" }, "← Projects"))); return; }
  const mappings = await get(`/projects/${projectId}/mappings`);
  let name = "", template = "blank";
  mount(root, h("div", { class: "page" },
    h("a", { href: "#/home" }, "← Projects"),
    h("h2", {}, project.name),
    h("h3", {}, "Mappings"),
    mappings.length ? h("table", { class: "grid" }, h("thead", {}, h("tr", {}, ["Name", "Revision", "Published", "Updated"].map((x) => h("th", {}, x)))),
      h("tbody", {}, mappings.map((m) => h("tr", {}, h("td", {}, h("a", { href: `#/mapping/${m.id}`, "data-mapping": m.id }, m.name)), h("td", {}, m.latest_revision), h("td", {}, m.latest_version || "—"), h("td", {}, fmtTime(m.updated_at))))))
      : h("p", { class: "help" }, "No mappings yet."),
    h("h3", {}, "New mapping"),
    h("div", { class: "form" },
      field("Name", textInput("", (v) => { name = v; }, { placeholder: "e.g. Load active customers" })),
      field("Start from", selectInput(template, Object.entries(TEMPLATES).map(([k, t]) => [k, t.label]), (v) => { template = v; })),
      h("button", { class: "btn primary", type: "button", "data-action": "create-mapping", on: { click: guarded(async () => {
        const m = await post(`/projects/${projectId}/mappings`, { name, spec: TEMPLATES[template].spec });
        go(`#/mapping/${m.id}`);
      }) } }, "Create mapping"))));
}

export async function connectionsPage(root) {
  const { list, current } = await currentWorkspace();
  if (!current) { mount(root, h("p", {}, "No workspace.")); return; }
  const conns = await get(`/connections?workspace_id=${current.id}`);
  const f = { name: "", host: "", port: "5432", database: "", user: "", sslmode: "prefer", secret_ref: "" };
  const out = h("div", { class: "result" });
  const previewForm = { schema: "public", table: "" };
  mount(root, h("div", { class: "page" },
    h("h2", {}, "Connections"),
    h("p", { class: "help" }, `Workspace: ${current.name}. A connection stores where the data lives plus a reference to its password (for example env:DFX_SECRET_DEMO_PG). The password itself is never stored here.`),
    conns.length ? h("table", { class: "grid" }, h("thead", {}, h("tr", {}, ["Name", "Type", "Server", "Database", "User", "Password reference", ""].map((x) => h("th", {}, x)))),
      h("tbody", {}, conns.map((c) => h("tr", {}, h("td", {}, c.name), h("td", {}, c.type), h("td", {}, `${c.config.host}:${c.config.port}`), h("td", {}, c.config.database), h("td", {}, c.config.user), h("td", {}, c.secret_ref || "—"),
        h("td", {},
          h("button", { class: "btn small", type: "button", "data-action": "test", "data-conn": c.name, on: { click: guarded(async () => {
            const r = await post(`/connections/${c.id}/test`);
            mount(out, h("p", { class: r.ok ? "good" : "bad" }, r.ok ? `✓ ${c.name}: connected to ${r.database} as ${r.current_user} (${r.server_version})` : `✗ ${c.name}: ${r.error}`));
          }) } }, "Test"),
          h("button", { class: "btn small", type: "button", "data-action": "preview", "data-conn": c.name, on: { click: guarded(async () => {
            const r = await get(`/connections/${c.id}/preview?schema=${encodeURIComponent(previewForm.schema)}&table=${encodeURIComponent(previewForm.table)}&limit=20`);
            mount(out, h("p", {}, `${c.name}: ${previewForm.schema}.${previewForm.table} (first ${r.rows.length} rows)`),
              h("table", { class: "grid" }, h("thead", {}, h("tr", {}, r.columns.map((x) => h("th", {}, x)))), h("tbody", {}, r.rows.map((row) => h("tr", {}, row.map((v) => h("td", {}, v === null ? "∅" : String(v))))))));
          }) } }, "Preview table"),
          h("button", { class: "btn small danger", type: "button", on: { click: guarded(async () => { if (window.confirm(`Delete connection ${c.name}?`)) { await del(`/connections/${c.id}`); window.dispatchEvent(new Event("hashchange")); } }) } }, "Delete"))))))
      : h("p", { class: "help" }, "No connections yet."),
    conns.length ? h("div", { class: "form inline" }, h("span", {}, "Preview uses: "), textInput(previewForm.schema, (v) => { previewForm.schema = v; }, { placeholder: "schema" }), textInput(previewForm.table, (v) => { previewForm.table = v; }, { placeholder: "table" })) : null,
    out,
    h("h3", {}, "New PostgreSQL connection"),
    h("div", { class: "form" },
      field("Name", textInput("", (v) => { f.name = v; }, { placeholder: "demo_pg" }), "Letters, digits, . _ -  — mappings refer to this name."),
      field("Host", textInput("", (v) => { f.host = v; }, { placeholder: "postgres" })),
      field("Port", textInput(f.port, (v) => { f.port = v; })),
      field("Database", textInput("", (v) => { f.database = v; })),
      field("User", textInput("", (v) => { f.user = v; })),
      field("SSL mode", selectInput("prefer", ["disable", "allow", "prefer", "require", "verify-ca", "verify-full"], (v) => { f.sslmode = v; })),
      field("Password reference", textInput("", (v) => { f.secret_ref = v; }, { placeholder: "env:DFX_SECRET_DEMO_PG" }), "Must start with env:DFX_SECRET_ ."),
      h("button", { class: "btn primary", type: "button", "data-action": "create-connection", on: { click: guarded(async () => {
        await post("/connections", { workspace_id: current.id, name: f.name, host: f.host, port: Number(f.port), database: f.database, user: f.user, sslmode: f.sslmode, secret_ref: f.secret_ref || null });
        toast("Connection created", "ok"); window.dispatchEvent(new Event("hashchange"));
      }) } }, "Create connection"))));
}

export async function runsPage(root, [executionId]) {
  if (executionId) {
    const ex = await get(`/executions/${executionId}`);
    mount(root, h("div", { class: "page" }, h("a", { href: "#/runs" }, "← Run history"), h("h2", {}, "Run detail"), executionDetail(ex)));
    return;
  }
  const rows = await get("/executions?limit=50");
  mount(root, h("div", { class: "page" }, h("h2", {}, "Run history"),
    rows.length ? h("table", { class: "grid" }, h("thead", {}, h("tr", {}, ["Started", "Mapping", "Revision", "Version", "Status"].map((x) => h("th", {}, x)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, h("a", { href: `#/runs/${r.id}`, "data-run": r.id }, fmtTime(r.started_at))), h("td", {}, r.mapping_name), h("td", {}, r.revision), h("td", {}, r.version || "draft"), h("td", {}, badge(r.status))))))
      : h("p", { class: "help" }, "No runs yet. Run a mapping from the designer.")));
}
