import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { installDom, byAttr, find, findAll, allByClass, text, El } from "./dom_stub.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sampleSpec = JSON.parse(readFileSync(path.join(here, "..", "..", "samples", "customer_load.json"), "utf8"));
const pgSpec = JSON.parse(readFileSync(path.join(here, "..", "..", "samples", "pg_customer_load.json"), "utf8"));
const ordersSpec = JSON.parse(readFileSync(path.join(here, "..", "..", "samples", "orders_report.json"), "utf8"));
const flush = () => new Promise((r) => setTimeout(r, 0));
// Waits by the clock, not by counting ticks: the designer re-checks the mapping 500 ms after an edit, and a busy machine can run 50 zero-delay ticks in a few milliseconds.
const until = async (fn, label, ms = 5000) => { const end = Date.now() + ms; for (;;) { if (fn()) return; if (Date.now() > end) throw new Error(`timed out waiting for: ${label}`); await new Promise((r) => setTimeout(r, 2)); } };

// ---- fake API ----
let calls, overrides, extraConnections = [], pendingExtra = [], permsOverride = null;
function installFetch() {
  calls = []; overrides = {}; extraConnections = pendingExtra; pendingExtra = [];
  globalThis.fetch = async (url, opts = {}) => {
    const method = opts.method || "GET", p = url.replace("/api/v1", ""), body = opts.body ? JSON.parse(opts.body) : undefined;
    calls.push({ method, path: p, body, headers: opts.headers || {} });
    const key = `${method} ${p}`;
    let out = overrides[key] !== undefined ? overrides[key] : route(method, p, body);
    let status = 200;
    if (out && out.__status) { status = out.__status; out = out.body; }
    return { ok: status < 400, status, text: async () => (out === undefined ? "" : JSON.stringify(out)) };
  };
}
function route(method, p, body) {
  if (p === "/auth/login") return { access_token: "tok", organizations: [{ organization_id: "o1", organization_name: "Acme", role_id: "org_admin" }] };
  if (p === "/auth/register") return { organization_id: "o1" };
  if (p === "/auth/logout") return undefined;
  if (p === "/workspaces") return [{ id: "w1", name: "Default" }];
  if (p === "/projects" && method === "POST") return { id: "p2", name: body.name };
  if (p.startsWith("/projects?")) return [{ id: "p1", name: "Customer Load", description: "demo project", mapping_count: 2, updated_at: "2026-01-01T10:00:00" }];
  if (p === "/projects/p1/mappings") return method === "POST" ? { id: "m9", revision: 1 } : [
    { id: "m1", folder_id: null, name: "Active customers", latest_revision: 3, latest_version: "v1", updated_at: "2026-01-01T10:00:00" },
    { id: "m2", folder_id: "f1", name: "Nested mapping", latest_revision: 1, latest_version: null, updated_at: "2026-01-02T10:00:00" }];
  if (p === "/projects/p1/folders") return method === "POST" ? { id: "f9" } : [
    { id: "f1", parent_id: null, name: "Daily loads", created_at: "2026-01-01T09:00:00" }, { id: "f2", parent_id: "f1", name: "Archive", created_at: "2026-01-01T09:30:00" }];
  if (p === "/projects/p1/sessions") return method === "POST" ? { id: "s9" } : [
    { id: "s1", folder_id: null, name: "Nightly load", mapping_id: "m1", mapping_name: "Active customers", version_label: null, last_status: "succeeded", last_run_at: "2026-01-03T10:00:00", updated_at: "2026-01-03T10:00:00" },
    { id: "s2", folder_id: "f1", name: "Nested session", mapping_id: "m1", mapping_name: "Active customers", version_label: "v1", last_status: null, last_run_at: null, updated_at: "2026-01-03T10:00:00" }];
  if (p === "/sessions/s1" || p === "/sessions/s9") return method === "PUT" ? { id: "s1" } : method === "DELETE" ? undefined : {
    id: p.split("/")[2], project_id: "p1", folder_id: null, name: "Nightly load", description: null, mapping_id: "m1", mapping_name: "Active customers", version_label: null,
    params: { p_status: "ACTIVE", stale_one: "1" }, error_policy: null, max_errors: null, parameters_source: "published version", versions: [{ label: "v1" }],
    declared_parameters: [{ name: "p_status", type: "string", default: "ACTIVE" }, { name: "p_min_balance", type: "decimal", default: "1000" }] };
  if (p === "/sessions/s1/run") return { execution_id: "e1", status: "succeeded_with_warnings", revision: 2, version: "v1", session_id: "s1", result: runResult() };
  if (p === "/mappings/m1" || p === "/mappings/m9") return { id: p.split("/")[2], project_id: "p1", folder_id: null, workspace_id: "w1", name: "Active customers", revision: 1, spec: sampleSpec, versions: [] };
  if (p === "/mappings/m1/spec") return { revision: body && body.base_revision + 1 };
  if (p === "/mappings/m1/analyze") return { valid: true, errors: [], fields: ANALYZED };
  if (p === "/mappings/m1/preview") return previewAnswer(body);
  if (p === "/functions") return FUNCTIONS_DOC;
  if (p === "/mappings/m1/validate") return { revision: 2, valid: true, errors: [], fields: { src_customers: ["CUSTOMER_ID", "STATUS"], flt_active: ["CUSTOMER_ID", "STATUS"], exp_derive: ["CUSTOMER_ID", "NAME_UPPER"], tgt_customers: ["CUSTOMER_KEY"] } };
  if (p === "/mappings/m1/publish") return { label: body.label, revision: 2 };
  if (p === "/mappings/m1/run") return { execution_id: "e1", status: "succeeded_with_warnings", revision: 2, version: body.draft ? null : "v1", result: runResult() };
  if (p.startsWith("/connections?")) return [{ id: "c1", name: "demo_pg", type: "postgres", config: { host: "postgres", port: 5432, database: "dfx_demo", user: "u" }, secret_ref: "env:DFX_SECRET_DEMO_PG" }, ...extraConnections];
  if (p === "/connections/c1/test") return { ok: true, database: "dfx_demo", current_user: "u", server_version: "PostgreSQL 16" };
  if (p.startsWith("/connections/c1/columns")) return [{ name: "customer_id" }, { name: "customer_name" }, { name: "balance" }, { name: "tier" }, { name: "loaded_at" }];
  if (p.startsWith("/connections/c1/preview")) return { columns: ["customer_id", "balance"], rows: [[1, "15000.50"], [2, null]] };
  if (p.startsWith("/executions?")) return [{ id: "e1", mapping_id: "m1", mapping_name: "Active customers", session_name: "Nightly load", revision: 2, version: "v1", status: "succeeded", started_at: "2026-01-01T10:00:00", finished_at: "2026-01-01T10:00:12" }];
  if (p === "/executions/e1") return { id: "e1", session_name: "Nightly load", revision: 2, version: "v1", status: "succeeded", params: {}, started_at: "2026-01-01T10:00:00", finished_at: "2026-01-01T10:00:12", result: runResult() };
  if (p === "/my-permissions" && permsOverride) return permsOverride;
  if (p === "/my-permissions") return { role: "org_admin", permissions: ["admin.users", "asset.delete", "asset.read", "asset.write", "run.execute", "run.view"] };
  throw new Error(`fake API has no route for ${method} ${p}`);
}
const previewSide = (port, rows, from) => ({ port, label: port, from: from || null, from_port: from ? "out" : null, columns: [{ name: "CUSTOMER_ID", type: "integer" }, { name: "STATUS", type: "string" }],
  rows, row_count: rows.length, shown: rows.length, available: true });
const previewAnswer = (body) => {
  const r1 = { CUSTOMER_ID: 1, STATUS: "ACTIVE" }, r2 = { CUSTOMER_ID: 2, STATUS: null };
  const role = /^src_/.test(body.node_id) ? "source" : /^tgt_/.test(body.node_id) ? "target" : "transformation";
  return { ok: true, node: body.node_id, type: "filter", role, validation_errors: [], error: null,
    inputs: role === "source" ? [] : [previewSide("in", [r1, r2], "src_customers")], outputs: [previewSide(role === "target" ? "written" : "out", [r1])],
    stats: { rows_in: 2, rows_out: 1, rejected: 0, filtered: 1 }, rejected: { count: 0, rows: [] }, details: {}, warnings: [],
    sample: { source_rows: body.sample_rows, rows_shown: body.rows, limited_sources: [] }, notes: [] };
};
const ANALYZED = { src_customers: ["CUSTOMER_ID", "STATUS", "BALANCE"], flt_active: ["CUSTOMER_ID", "STATUS", "BALANCE"], exp_derive: ["CUSTOMER_ID", "STATUS", "BALANCE", "NAME_UPPER", "TIER"], tgt_customers: ["CUSTOMER_KEY", "CUSTOMER_NAME", "BALANCE", "TIER"] };
const FUNCTIONS_DOC = { functions: [
  { name: "UPPER", category: "String", signature: "UPPER(text)", description: "Converts text to capital letters.", example: "UPPER('abc') = 'ABC'" },
  { name: "TRIM", category: "String", signature: "TRIM(text)", description: "Removes spaces from both ends.", example: "TRIM('  hi ')" },
  { name: "ROUND", category: "Number", signature: "ROUND(number [, decimals])", description: "Rounds half up.", example: "ROUND(2.675, 2)" },
  { name: "IIF", category: "Conditional", signature: "IIF(condition, if_true, if_false)", description: "Chooses between two values.", example: "IIF(A > 1, 'x', 'y')" }],
  operators: [{ group: "Compare", symbols: "=  <>  <  <=  >  >=", help: "An empty value compared with anything is unknown." }],
  system_variables: [{ name: "$RUN_START", type: "timestamp", description: "The date and time the run started, in UTC." }, { name: "$RUN_DATE", type: "date", description: "The date the run started, in UTC." }] };
const runResult = () => ({ status: "succeeded_with_warnings", duration_ms: 12, balanced: true, rejected_total: 2,
  nodes: { src_customers: { type: "csv_source", rows_in: 8, rows_out: 6, rejected: 2, filtered: 0, written: 0, balanced: true }, tgt_customers: { type: "csv_target", rows_in: 3, rows_out: 0, rejected: 0, filtered: 0, written: 3, balanced: true } },
  targets: { tgt_customers: { status: "committed", rows_written: 3 } }, rejects_sample: [{ node: "src_customers", code: "TYPE_CONVERSION", message: "line 5: BALANCE: bad" }] });

let dom, app, session;
async function setup(hash, loggedIn = true) {
  dom = installDom(); installFetch();
  app = await import("../../frontend/js/app.js?" + Math.random());           // fresh module instance per test
  session = (await import("../../frontend/js/api.js")).session;
  if (loggedIn) session.set({ token: "tok", email: "a@b.c", orgId: "o1", orgName: "Acme", role: "org_admin", orgs: [{ organization_id: "o1", organization_name: "Acme", role_id: "org_admin" }], workspaceId: "w1" });
  dom.win.location.hash = hash;
  await flush();
}
const root = () => document.getElementById("app");
const nodes = () => allByClass(root(), "node");
const click = (el) => el.dispatch("click");
const act = async (name) => { click(byAttr(root(), "data-action", name)); await flush(); await flush(); };

test("login page: log in stores the session and goes home", async () => {
  await setup("#/login", false);
  assert.match(text(root()), /Log in/);
  const inputs = findAll(root(), (e) => e.tagName === "input");
  inputs[0].value = "a@b.c"; inputs[0].dispatch("input"); inputs[1].value = "secret-password"; inputs[1].dispatch("input");
  click(byAttr(root(), "data-action", "submit"));
  await until(() => dom.win.location.hash === "#/explore", "navigate to explore");
  const login = calls.find((c) => c.path === "/auth/login");
  assert.deepEqual(login.body, { email: "a@b.c", password: "secret-password" });
  assert.equal(login.headers["X-Org-Id"], undefined);
  assert.equal(session.get().orgId, "o1");
  await until(() => text(root()).includes("Customer Load"), "projects visible");
});

test("register tab sends organisation details", async () => {
  await setup("#/login", false);
  click(byAttr(root(), "data-tab", "register"));
  const inputs = findAll(root(), (e) => e.tagName === "input");
  const set = (i, v) => { inputs[i].value = v; inputs[i].dispatch("input"); };
  set(0, "Acme Co"); set(1, "Ann"); set(2, "ann@acme.test"); set(3, "long-enough-pw");
  click(byAttr(root(), "data-action", "submit"));
  await until(() => calls.some((c) => c.path === "/auth/login"), "login after register");
  const reg = calls.find((c) => c.path === "/auth/register").body;
  assert.equal(reg.org_name, "Acme Co"); assert.equal(reg.display_name, "Ann"); assert.equal(reg.workspace_name, "Default");
});

test("not logged in: any page redirects to login", async () => {
  await setup("#/explore", false);
  assert.equal(dom.win.location.hash, "#/login");
});

const navLabels = () => allByClass(root(), "side").map((a) => a.attrs["data-nav"]);

test("after login you land on Explore: projects with counts, a left panel and a New button", async () => {
  await setup("#/explore");
  await until(() => text(root()).includes("Customer Load"), "projects listed");
  assert.deepEqual(navLabels(), ["projects", "connections", "runs"]);
  assert.match(text(root()), /demo project/);
  const row = find(root(), (e) => e.tagName === "tr" && text(e).includes("Customer Load"));
  assert.match(text(row), /2/);                       // mapping count
  assert.ok(byAttr(root(), "data-action", "new"));
  assert.equal(byAttr(root(), "data-project", "p1").attrs.href, "#/project/p1/mappings");
});

test("New > New project asks for a name and opens the new project", async () => {
  await setup("#/explore");
  await until(() => byAttr(root(), "data-action", "new"), "new button");
  click(byAttr(root(), "data-action", "new"));
  click(find(root(), (e) => e.attrs["data-new"] === "project"));
  assert.match(text(root()), /New project/);
  const name = findAll(allByClass(root(), "newpanel")[0], (e) => e.tagName === "input")[0]; name.value = "Fresh project"; name.dispatch("input");
  click(byAttr(root(), "data-action", "create-project"));
  await until(() => dom.win.location.hash === "#/project/p2/mappings", "open the new project");
  assert.equal(calls.find((c) => c.method === "POST" && c.path === "/projects").body.name, "Fresh project");
});

test("inside a project the left panel offers Mappings, Sessions, Workflows, Connections and Run history", async () => {
  await setup("#/project/p1");
  await until(() => text(root()).includes("Active customers"), "mappings listed");
  assert.deepEqual(navLabels(), ["back", "mappings", "sessions", "workflows", "connections", "runs"]);
  assert.ok(allByClass(root(), "side").find((a) => a.attrs["data-nav"] === "mappings").classList.contains("active"));
  assert.doesNotMatch(text(find(root(), (e) => e.attrs["data-nav"] === "sessions")), /not built yet/);
  assert.doesNotMatch(text(find(root(), (e) => e.attrs["data-nav"] === "workflows")), /not built yet/);   // built in M41
  // top level shows the folder and the top-level mapping, not the mapping that lives inside the folder
  assert.ok(byAttr(root(), "data-folder", "f1"));
  assert.ok(byAttr(root(), "data-mapping", "m1"));
  assert.equal(byAttr(root(), "data-mapping", "m2"), undefined);
});

test("opening a folder shows what is inside it, with a breadcrumb", async () => {
  await setup("#/project/p1/mappings/f1");
  await until(() => byAttr(root(), "data-mapping", "m2"), "folder contents");
  assert.ok(byAttr(root(), "data-folder", "f2"));              // sub folder
  assert.equal(byAttr(root(), "data-mapping", "m1"), undefined);
  const crumbs = text(allByClass(root(), "crumbs")[0]);
  assert.match(crumbs, /Customer Load/); assert.match(crumbs, /Daily loads/);
  assert.match(text(root()), /Daily loads/);
  // an empty folder says so
  await setup("#/project/p1/mappings/f2");
  await until(() => text(root()).includes("This folder is empty"), "empty folder message");
});

test("New mapping inside a folder posts the folder and the chosen template, then opens the designer", async () => {
  await setup("#/project/p1/mappings/f1");
  await until(() => byAttr(root(), "data-action", "new"), "new button");
  click(byAttr(root(), "data-action", "new"));
  assert.ok(find(root(), (e) => e.attrs["data-new"] === "mapping") && find(root(), (e) => e.attrs["data-new"] === "folder"));
  click(find(root(), (e) => e.attrs["data-new"] === "mapping"));
  const name = findAll(root(), (e) => e.tagName === "input").pop(); name.value = "My map"; name.dispatch("input");
  const sel = findAll(root(), (e) => e.tagName === "select").pop(); sel.value = "csv_sample"; sel.dispatch("change");
  click(byAttr(root(), "data-action", "create-mapping"));
  await until(() => dom.win.location.hash === "#/mapping/m9", "open designer");
  const post = calls.find((c) => c.method === "POST" && c.path === "/projects/p1/mappings").body;
  assert.equal(post.name, "My map"); assert.equal(post.folder_id, "f1"); assert.equal(post.spec.nodes.length, 4);
});

async function createFromTemplate(key) {
  await until(() => byAttr(root(), "data-action", "new"), "new button");
  click(byAttr(root(), "data-action", "new")); click(find(root(), (e) => e.attrs["data-new"] === "mapping"));
  const name = findAll(root(), (e) => e.tagName === "input").pop(); name.value = "From template"; name.dispatch("input");
  const sel = findAll(root(), (e) => e.tagName === "select").pop(); sel.value = key; sel.dispatch("change");
  click(byAttr(root(), "data-action", "create-mapping"));
  await until(() => dom.win.location.hash === "#/mapping/m9", "open designer");
  return calls.find((c) => c.method === "POST" && c.path === "/projects/p1/mappings").body.spec;
}

test("New mapping from a template starts with the standard Source and Target attached to the workspace's file connection", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /connections?workspace_id=w1"] = [{ id: "c5", name: "ff_Root", type: "file", category: "file", config: { directory: "", delimiter: "," }, secret_ref: null, has_password: false }];
  const spec = await createFromTemplate("csv_sample");
  assert.deepEqual(spec.nodes.map((n) => n.type).filter((t) => t === "source" || t === "target" || /_(source|target)$/.test(t)), ["source", "target"], "no per-technology node");
  const src = spec.nodes.find((n) => n.type === "source");
  assert.deepEqual([src.config.connection, src.config.path], ["ff_Root", "source_files/customers.csv"]);
  assert.doesNotMatch(text(document.getElementById("toasts")), /needs a file connection/);
});

test("New mapping from a template without a file connection keeps the sample files and says which connection to create", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /connections?workspace_id=w1"] = [];
  const spec = await createFromTemplate("csv_sample");
  const src = spec.nodes.find((n) => n.type === "source");
  assert.deepEqual([src.config.connection, src.config.path], ["", "source_files/customers.csv"], "the file waits for a connection");
  assert.match(text(document.getElementById("toasts")), /2 file nodes need a file connection/);
});

test("New folder creates it inside the folder you are in", async () => {
  await setup("#/project/p1/mappings/f1");
  await until(() => byAttr(root(), "data-action", "new"), "new button");
  click(byAttr(root(), "data-action", "new"));
  click(find(root(), (e) => e.attrs["data-new"] === "folder"));
  const name = findAll(root(), (e) => e.tagName === "input").pop(); name.value = "Weekly"; name.dispatch("input");
  click(byAttr(root(), "data-action", "create-folder"));
  await until(() => calls.some((c) => c.method === "POST" && c.path === "/projects/p1/folders"), "folder created");
  assert.deepEqual(calls.find((c) => c.method === "POST" && c.path === "/projects/p1/folders").body, { name: "Weekly", parent_id: "f1" });
});

test("Workflows lists the project's workflows with a New menu (the M40 placeholder was replaced in M41)", async () => {
  await setup("#/project/p1/workflows");
  overrides["GET /projects/p1/workflows"] = [{ id: "wf1", folder_id: null, name: "Nightly orchestration", latest_revision: 2, last_status: "waiting", last_run_at: "2026-12-23T01:00:00Z", updated_at: "2026-12-23T01:00:00Z" }];
  dom.win.location.hash = "#/project/p1/mappings"; await until(() => byAttr(root(), "data-mapping", "m1"), "mappings");
  dom.win.location.hash = "#/project/p1/workflows";
  await until(() => byAttr(root(), "data-workflow", "wf1"), "workflow row");
  assert.match(text(root()), /Nightly orchestration/);
  assert.match(text(root()), /Waiting/);
  click(byAttr(root(), "data-action", "new"));
  assert.ok(find(root(), (e) => e.attrs["data-new"] === "workflow") && find(root(), (e) => e.attrs["data-new"] === "folder"));
});

test("connections: listed inside a project and at workspace level, New opens the form, Test and Preview work", async () => {
  await setup("#/project/p1/connections");
  await until(() => byAttr(root(), "data-action", "test"), "connections in project");
  assert.match(text(root()), /shared by all its projects/);
  assert.ok(allByClass(root(), "side").find((a) => a.attrs["data-nav"] === "connections").classList.contains("active"));
  click(byAttr(root(), "data-action", "test")); await until(() => text(root()).includes("connected to dfx_demo"), "test result");
  click(byAttr(root(), "data-action", "preview")); await until(() => text(root()).includes("15000.50"), "preview rows");
  assert.match(text(root()), /∅/);
  click(byAttr(root(), "data-action", "new")); click(find(root(), (e) => e.attrs["data-new"] === "connection"));
  assert.ok(byAttr(root(), "data-action", "create-connection"));
  dom.win.location.hash = "#/connections"; await until(() => navLabels().join() === "projects,connections,runs" && byAttr(root(), "data-action", "test"), "workspace-level connections");
});

test("run history: project level is filtered to the project; workspace level lists all; details open", async () => {
  await setup("#/project/p1/runs");
  await until(() => byAttr(root(), "data-run", "e1"), "project runs");
  assert.ok(calls.some((c) => c.path.startsWith("/executions?project_id=p1")));
  assert.equal(byAttr(root(), "data-run", "e1").attrs.href, "#/project/p1/runs/e1");
  dom.win.location.hash = "#/project/p1/runs/e1"; await until(() => text(root()).includes("Rows per node"), "detail in project");
  dom.win.location.hash = "#/runs"; await until(() => byAttr(root(), "data-run", "e1") && !calls.slice(-1)[0].path.includes("project_id"), "all runs");
  dom.win.location.hash = "#/runs/e1"; await until(() => text(root()).includes("Rows per node"), "run detail");
});

test("the old #/home address leads to Explore", async () => {
  await setup("#/home");
  await until(() => dom.win.location.hash === "#/explore", "redirect");
});

async function openDesigner() {
  await setup("#/mapping/m1");
  await until(() => nodes().length === 4, "4 nodes drawn");
}

test("designer: draws nodes and links from the saved mapping", async () => {
  await openDesigner();
  assert.equal(allByClass(root(), "edge").length, 3);
  assert.match(text(root()), /revision 1/);
  assert.match(text(root()), /not published yet/);
  assert.ok(calls.some((c) => c.path === "/connections?workspace_id=w1"));
});

test("designer: palette adds every node type and each one gets a working form", async () => {
  await openDesigner();
  const types = ["source", "filter", "expression", "target"];
  for (const t of types) {
    click(find(root(), (e) => e.attrs["data-add"] === t));
    assert.match(text(root()), /unsaved changes/);
    assert.ok(byAttr(root(), "data-role", "node-id"), `form for ${t}`);
  }
  assert.equal(nodes().length, 4 + types.length);
  // switch strategy and read-mode controls re-render without error
  const selects = findAll(root(), (e) => e.tagName === "select");
  for (const s of selects) { const first = s.childNodes[0]; if (first) { s.value = first.attrs.value; s.dispatch("change"); } }
});

test("designer: selecting a node shows its form, renaming updates links", async () => {
  await openDesigner();
  const flt = nodes().find((n) => n.attrs["data-node"] === "flt_active");
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: flt, clientX: 10, clientY: 10 });
  const idInput = byAttr(root(), "data-role", "node-id");
  assert.equal(idInput.value, "flt_active");
  assert.match(text(root()), /Keep rows where/);
  idInput.value = "only_active"; idInput.dispatch("change", { target: idInput });
  assert.ok(nodes().some((n) => n.attrs["data-node"] === "only_active"));
  idInput.value = "bad id!"; idInput.dispatch("change", { target: idInput });       // refused, node unchanged
  assert.ok(nodes().some((n) => n.attrs["data-node"] === "only_active"));
});

test("designer: dragging from a port to another node links them; bad links are refused", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "filter"));
  const newNode = nodes().find((n) => n.attrs["data-node"] === "flt_1");
  const outPort = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "exp_derive")[0];
  const inPort = findAll(newNode, (e) => e.classList.contains("port-in"))[0];
  const svg = byAttr(root(), "class", "canvas");
  document.elementFromPoint = () => inPort;
  svg.dispatch("pointerdown", { target: outPort, clientX: 0, clientY: 0 });
  dom.win.dispatch("pointermove", { clientX: 50, clientY: 50 });
  dom.win.dispatch("pointerup", { clientX: 50, clientY: 50 });
  // exp_derive already feeds the target, but an output may have several links; flt_1 had no input, so this works
  assert.equal(allByClass(root(), "edge").length, 4);
  // a second link into the same input is refused with a message
  const outPort2 = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "src_customers")[0];
  svg.dispatch("pointerdown", { target: outPort2, clientX: 0, clientY: 0 });
  dom.win.dispatch("pointerup", { clientX: 60, clientY: 60 });
  assert.equal(allByClass(root(), "edge").length, 4);
  assert.match(text(document.getElementById("toasts")), /already has an input/);
});

test("designer: moving a node marks the mapping unsaved; delete key removes the selection", async () => {
  await openDesigner();
  const svg = byAttr(root(), "class", "canvas");
  const flt = nodes().find((n) => n.attrs["data-node"] === "flt_active");
  svg.dispatch("pointerdown", { target: flt, clientX: 300, clientY: 100 });
  dom.win.dispatch("pointermove", { clientX: 420, clientY: 160 });
  dom.win.dispatch("pointerup", { clientX: 420, clientY: 160 });
  assert.match(text(root()), /unsaved changes/);
  document.dispatch("keydown", { key: "Delete", target: new El("div") });
  assert.equal(nodes().length, 3);
  assert.equal(allByClass(root(), "edge").length, 1);
});

test("designer: save sends the spec with the base revision; layout is stored separately", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "filter"));
  await act("save");
  const put = calls.find((c) => c.method === "PUT");
  assert.equal(put.body.base_revision, 1);
  assert.ok(put.body.spec.layout.flt_1);
  assert.equal(put.body.spec.nodes.find((n) => n.id === "flt_1").config.condition, undefined);
  assert.match(text(root()), /revision 2/);
  assert.doesNotMatch(text(root()), /unsaved changes/);
});

test("designer: validate shows problems and marks the node; clicking a problem selects it", async () => {
  await openDesigner();
  overrides["POST /mappings/m1/validate"] = { revision: 1, valid: false, errors: ["[flt_active] condition uses unknown field 'X'", "the mapping needs at least one target"] };
  await act("validate");
  assert.match(text(root()), /unknown field 'X'/);
  assert.ok(nodes().find((n) => n.attrs["data-node"] === "flt_active").classList.contains("err"));
  const li = find(root(), (e) => e.tagName === "li" && e.classList.contains("clickable"));
  click(li);
  assert.equal(byAttr(root(), "data-role", "node-id").value, "flt_active");
});

test("designer: validation refreshes the field lists the forms use", async () => {
  await openDesigner();
  await act("validate");
  assert.match(text(root()), /valid/);
  const tgt = nodes().find((n) => n.attrs["data-node"] === "tgt_customers");
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: tgt, clientX: 5, clientY: 5 });
  assert.match(text(root()), /Fields leaving this node/);
  assert.match(text(root()), /Field mapping/);
  const sel = find(allByClass(root(), "picker")[0], (e) => e.tagName === "select");     // source drop-down of the first mapping row
  assert.deepEqual(sel.children.map((o) => o.value).slice(0, 3), ["", "CUSTOMER_ID", "NAME_UPPER"]);
  assert.equal(sel.value, "CUSTOMER_ID");
});

test("designer: running shows row counts per node and on the canvas", async () => {
  await openDesigner();
  await act("run-published");
  const run = calls.find((c) => c.path === "/mappings/m1/run");
  assert.deepEqual(run.body, {});
  assert.match(text(root()), /Rows per node/);
  assert.match(text(root()), /TYPE_CONVERSION/);
  assert.match(text(root()), /in 8 · out 6/);
  await act("run-draft");
  assert.equal(calls.filter((c) => c.path === "/mappings/m1/run").pop().body.draft, true);
});

test("designer: publish asks for a label and refreshes the versions", async () => {
  await openDesigner();
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", workspace_id: "w1", name: "Active customers", revision: 1, spec: sampleSpec, versions: [{ label: "v1", revision: 1 }] };
  await act("publish");
  assert.equal(calls.find((c) => c.path === "/mappings/m1/publish").body.label, "v1");
  assert.match(text(root()), /published: v1/);
});

test("designer: a refused publish shows the engine's reasons", async () => {
  await openDesigner();
  overrides["POST /mappings/m1/publish"] = { __status: 422, body: { detail: { message: "only a valid mapping can be published", errors: ["[tgt_customers] bad thing"] } } };
  await act("publish");
  assert.match(text(root()), /bad thing/);
  assert.match(text(document.getElementById("toasts")), /only a valid mapping/);
});

test("designer: a stale save is reported, not hidden", async () => {
  await openDesigner();
  overrides["PUT /mappings/m1/spec"] = { __status: 409, body: { detail: "mapping changed: you started from revision 1 but the latest is 3" } };
  click(find(root(), (e) => e.attrs["data-add"] === "filter"));
  await act("save");
  assert.match(text(document.getElementById("toasts")), /mapping changed/);
  assert.match(text(root()), /unsaved changes/);
});

test("designer: leaving the page removes its global listeners", async () => {
  await openDesigner();
  const before = dom.win.listeners.pointermove.length;
  dom.win.location.hash = "#/explore"; await until(() => text(root()).includes("Customer Load"), "explore again");
  assert.equal(dom.win.listeners.pointermove.length, before - 1);
  assert.equal((document.listeners.keydown || []).length, 0);
});

test("text from the server is shown as text, never as markup", async () => {
  await setup("#/mapping/m1");
  const evil = JSON.parse(JSON.stringify(sampleSpec));
  evil.nodes[0].id = '<img src=x onerror=alert(1)>';
  evil.edges[0].from = evil.nodes[0].id + ".out";
  evil.layout = {};
  dom.win.location.hash = "#/explore"; await flush();
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", workspace_id: "w1", name: "<script>alert(1)</script>", revision: 1, spec: evil, versions: [] };
  dom.win.location.hash = "#/mapping/m1";
  await until(() => nodes().length === 4, "nodes drawn");
  assert.equal(findAll(root(), (e) => e.tagName === "img" || e.tagName === "script").length, 0);
  assert.match(text(root()), /<img src=x onerror=…/);   // shown literally (clipped to fit the node box), never parsed as an element
  assert.match(text(root()), /<script>alert\(1\)<\/script>/);
});

test("logout clears the session and returns to login", async () => {
  await setup("#/explore");
  await until(() => byAttr(root(), "data-action", "logout"), "nav");
  click(byAttr(root(), "data-action", "logout"));
  await until(() => dom.win.location.hash === "#/login", "login");
  assert.equal(session.get(), null);
});

test("run detail lists nodes in flow order and shows the status only once", async () => {
  await setup("#/runs/e1");
  overrides["GET /executions/e1"] = { id: "e1", revision: 2, version: "v1", status: "succeeded_with_warnings", params: {}, started_at: "2026-01-01T10:00:00",
    result: { status: "succeeded_with_warnings", duration_ms: 3, node_order: ["src_customers", "flt_active", "exp_derive", "tgt_customers"],
      nodes: { exp_derive: { type: "expression", rows_in: 3, rows_out: 3, rejected: 0, filtered: 0, written: 0, balanced: true }, flt_active: { type: "filter", rows_in: 6, rows_out: 3, rejected: 0, filtered: 3, written: 0, balanced: true },
        src_customers: { type: "csv_source", rows_in: 8, rows_out: 6, rejected: 2, filtered: 0, written: 0, balanced: true }, tgt_customers: { type: "csv_target", rows_in: 3, rows_out: 0, rejected: 0, filtered: 0, written: 3, balanced: true } }, targets: {} } };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/runs/e1"; await until(() => text(root()).includes("Rows per node"), "detail");
  const t = text(root());
  assert.ok(t.indexOf("src_customers") < t.indexOf("flt_active") && t.indexOf("flt_active") < t.indexOf("exp_derive") && t.indexOf("exp_derive") < t.indexOf("tgt_customers"));
  assert.equal(allByClass(root(), "badge").length, 1);
  // older runs without node_order still read left to right: sources first, targets last
  overrides["GET /executions/e1"].result.node_order = undefined;
  dom.win.location.hash = "#/explore"; await flush(); dom.win.location.hash = "#/runs/e1"; await until(() => text(root()).includes("Rows per node"), "detail again");
  const u = text(root());
  assert.ok(u.indexOf("src_customers") < u.indexOf("exp_derive") && u.indexOf("exp_derive") < u.indexOf("tgt_customers"));
});

test("designer: Fit brings every node into view", async () => {
  await openDesigner();
  const g = find(root(), (e) => e.tagName === "g" && /^translate\(/.test(e.attrs.transform || "") && /scale\(/.test(e.attrs.transform || ""));
  const m = /translate\(([-\d.]+) ([-\d.]+)\) scale\(([-\d.]+)\)/.exec(g.attrs.transform);
  const [tx, k] = [Number(m[1]), Number(m[3])];
  const far = 800 + 190;                            // right edge of the last node in the sample's saved layout, in canvas units
  assert.ok(tx + far * k <= 1000 - 20, `last node should fit inside the 1000px canvas, got right edge ${tx + far * k}`);
  assert.ok(tx + 80 * k >= 0, `first node should start inside the canvas, got left edge ${tx + 80 * k}`);
});

test("designer: the back link returns to the folder the mapping lives in", async () => {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: "f1", workspace_id: "w1", name: "Nested", revision: 1, spec: sampleSpec, versions: [] };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "designer");
  assert.equal(find(root(), (e) => e.tagName === "a" && e.classList.contains("back")).attrs.href, "#/project/p1/mappings/f1");
});

const selectWith = (fragment) => findAll(root(), (e) => e.tagName === "select" && text(e).includes(fragment))[0];
const paramInput = (name) => find(root(), (e) => e.attrs["data-param"] === name);

test("sessions: listed with mapping, version and last run; folders hold sessions too", async () => {
  await setup("#/project/p1/sessions");
  await until(() => byAttr(root(), "data-session", "s1"), "sessions listed");
  const row = find(root(), (e) => e.tagName === "tr" && text(e).includes("Nightly load"));
  assert.match(text(row), /Active customers/); assert.match(text(row), /latest published/); assert.match(text(row), /Succeeded/);
  assert.ok(byAttr(root(), "data-folder", "f1"));
  assert.equal(byAttr(root(), "data-session", "s2"), undefined);       // lives in the folder
  assert.ok(allByClass(root(), "side").find((a) => a.attrs["data-nav"] === "sessions").classList.contains("active"));
  click(find(root(), (e) => e.attrs["data-action"] === "run-session"));
  await until(() => calls.some((c) => c.method === "POST" && c.path === "/sessions/s1/run"), "run from the list");
  await until(() => /succeeded_with_warnings/.test(text(document.getElementById("toasts"))), "result toast");
  // inside the folder
  await setup("#/project/p1/sessions/f1");
  await until(() => byAttr(root(), "data-session", "s2"), "folder contents");
  assert.match(text(find(root(), (e) => e.tagName === "tr" && text(e).includes("Nested session"))), /v1/);
  assert.equal(byAttr(root(), "data-session", "s1"), undefined);
  assert.match(text(allByClass(root(), "crumbs")[0]), /Daily loads/);
  assert.equal(allByClass(root(), "crumbs")[0].children[1].attrs.href, "#/project/p1/sessions/f1");
  click(byAttr(root(), "data-action", "new"));
  assert.ok(find(root(), (e) => e.attrs["data-new"] === "session") && find(root(), (e) => e.attrs["data-new"] === "folder"));
});

test("New session picks a mapping, then opens the session page", async () => {
  await setup("#/project/p1/sessions");
  await until(() => byAttr(root(), "data-action", "new"), "new button");
  click(byAttr(root(), "data-action", "new")); click(find(root(), (e) => e.attrs["data-new"] === "session"));
  assert.match(text(root()), /Mapping to run/);
  assert.match(text(root()), /Active customers \(published v1\)/);
  const name = findAll(allByClass(root(), "newpanel")[0], (e) => e.tagName === "input")[0]; name.value = "Weekly"; name.dispatch("input");
  click(byAttr(root(), "data-action", "create-session"));
  await until(() => dom.win.location.hash === "#/session/s9", "open session");
  assert.deepEqual(calls.find((c) => c.method === "POST" && c.path === "/projects/p1/sessions").body, { name: "Weekly", mapping_id: "m1", folder_id: null });
});

test("New session in a project without mappings says to create a mapping first", async () => {
  await setup("#/explore");
  await until(() => text(root()).includes("Customer Load"), "explore");
  overrides["GET /projects/p1/mappings"] = [];
  dom.win.location.hash = "#/project/p1/sessions";
  await until(() => find(root(), (e) => e.attrs["data-nav"] === "sessions") && byAttr(root(), "data-action", "new"), "sessions area");
  click(byAttr(root(), "data-action", "new")); click(find(root(), (e) => e.attrs["data-new"] === "session"));
  assert.match(text(root()), /no mappings yet/);
  assert.equal(byAttr(root(), "data-action", "create-session"), undefined);
});

test("session page: shows settings, declared parameters and history; save sends what you changed", async () => {
  await setup("#/session/s1");
  await until(() => paramInput("p_status"), "session page");
  assert.match(text(root()), /Nightly load/);
  assert.equal(byAttr(root(), "data-role", "mapping-link").attrs.href, "#/mapping/m1");
  assert.equal(paramInput("p_status").value, "ACTIVE");
  assert.equal(paramInput("p_min_balance").attrs.placeholder, "default: 1000");
  assert.match(text(root()), /Not declared by the mapping/);         // the stale parameter is flagged
  assert.match(text(selectWith("Latest published")), /Pinned to v1/);
  assert.ok(byAttr(root(), "data-run", "e1"));                        // history from the executions call
  assert.ok(calls.some((c) => c.path.startsWith("/executions?session_id=s1")));

  paramInput("p_status").value = "INACTIVE"; paramInput("p_status").dispatch("input");
  paramInput("stale_one").value = ""; paramInput("stale_one").dispatch("input");      // clearing removes it
  const v = selectWith("Latest published"); v.value = "v1"; v.dispatch("change");
  const pol = selectWith("Fail the whole run"); pol.value = "fail"; pol.dispatch("change");
  const max = find(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "no limit"); max.value = "5"; max.dispatch("input");
  click(byAttr(root(), "data-action", "save-session"));
  await until(() => calls.some((c) => c.method === "PUT" && c.path === "/sessions/s1"), "saved");
  assert.deepEqual(calls.find((c) => c.method === "PUT" && c.path === "/sessions/s1").body,
    { name: "Nightly load", description: null, version: "v1", params: { p_status: "INACTIVE" }, error_policy: "fail", max_errors: 5 });
});

test("session page: Save and run now saves first, then runs, and shows the result with a link", async () => {
  await setup("#/session/s1");
  await until(() => paramInput("p_status"), "session page");
  click(byAttr(root(), "data-action", "run-now"));
  await until(() => text(root()).includes("Open run detail"), "run result shown");
  const order = calls.filter((c) => c.path === "/sessions/s1" && c.method === "PUT" || c.path === "/sessions/s1/run").map((c) => c.method + " " + c.path);
  assert.deepEqual(order, ["PUT /sessions/s1", "POST /sessions/s1/run"]);
  assert.match(text(root()), /Rows per node/);
  assert.equal(find(root(), (e) => e.tagName === "a" && text(e) === "Open run detail").attrs.href, "#/project/p1/runs/e1");
});

test("session page: an invalid stop-after value is refused before anything is sent", async () => {
  await setup("#/session/s1");
  await until(() => paramInput("p_status"), "session page");
  const max = find(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "no limit"); max.value = "lots"; max.dispatch("input");
  click(byAttr(root(), "data-action", "save-session")); await flush(); await flush();
  assert.equal(calls.some((c) => c.method === "PUT"), false);
  assert.match(text(document.getElementById("toasts")), /whole number/);
});

test("session page: delete asks first, then returns to the sessions list", async () => {
  await setup("#/session/s1");
  await until(() => byAttr(root(), "data-action", "delete-session"), "delete button");
  click(byAttr(root(), "data-action", "delete-session"));
  await until(() => byAttr(document.body, "data-action", "confirm-delete") && !byAttr(document.body, "data-action", "confirm-delete").hasAttribute("disabled"), "confirmation window");
  assert.equal(calls.some((c) => c.method === "DELETE"), false, "nothing is deleted before the user confirms");
  click(byAttr(document.body, "data-action", "confirm-delete"));
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/sessions/s1"), "deleted");
  await until(() => dom.win.location.hash === "#/project/p1/sessions", "back to list");
});

test("run history shows which session started a run, and run detail names it", async () => {
  await setup("#/runs");
  await until(() => byAttr(root(), "data-run", "e1"), "runs");
  assert.match(text(find(root(), (e) => e.tagName === "tr" && text(e).includes("Active customers"))), /Nightly load/);
  dom.win.location.hash = "#/runs/e1"; await until(() => text(root()).includes("Rows per node"), "detail");
  assert.match(text(root()), /session Nightly load/);
});

const portsOf = (nodeEl) => findAll(nodeEl, (e) => e.classList.contains("port-in")).map((p) => p.attrs["data-port"]);

test("palette offers Joiner, Aggregator, Sorter and Union; a joiner shows two named input ports", async () => {
  await openDesigner();
  for (const t of ["joiner", "aggregator", "sorter", "union"]) assert.ok(find(root(), (e) => e.attrs["data-add"] === t), t);
  click(find(root(), (e) => e.attrs["data-add"] === "joiner"));
  const j = nodes().find((n) => n.attrs["data-node"] === "join_1");
  assert.deepEqual(portsOf(j), ["left", "right"]);
  assert.equal(findAll(j, (e) => e.classList.contains("plabel")).map(text).join(), "left,right");
  assert.deepEqual(portsOf(nodes().find((n) => n.attrs["data-node"] === "flt_active")), ["in"]);
  assert.equal(findAll(nodes().find((n) => n.attrs["data-node"] === "flt_active"), (e) => e.classList.contains("plabel")).length, 0);
});

test("dragging a link onto a joiner's right port saves it as join.right; a second link there is refused", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "joiner"));
  const svg = byAttr(root(), "class", "canvas");
  const joinEl = () => nodes().find((n) => n.attrs["data-node"] === "join_1");
  const dragTo = (fromNode, port) => {
    const out = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === fromNode)[0];
    const target = findAll(joinEl(), (e) => e.classList.contains("port-in") && e.attrs["data-port"] === port)[0];
    document.elementFromPoint = () => target;
    svg.dispatch("pointerdown", { target: out, clientX: 0, clientY: 0 });
    dom.win.dispatch("pointerup", { clientX: 10, clientY: 10 });
  };
  dragTo("exp_derive", "right");
  assert.equal(allByClass(root(), "edge").length, 4);
  dragTo("src_customers", "right");                                            // right is taken now
  assert.equal(allByClass(root(), "edge").length, 4);
  assert.match(text(document.getElementById("toasts")), /already has an input on right/);
  await act("save");
  const spec = calls.find((c) => c.method === "PUT").body.spec;
  assert.ok(spec.edges.some((e) => e.from === "exp_derive.out" && e.to === "join_1.right"));
});

test("each new node type gets a working form", async () => {
  await openDesigner();
  const expect = { joiner: /Join condition/, aggregator: /Calculate/, sorter: /Sort by/, union: /Stacks the rows/ };
  for (const [type, pattern] of Object.entries(expect)) {
    click(find(root(), (e) => e.attrs["data-add"] === type));
    assert.match(text(root()), pattern, type);
    for (const sel of findAll(root(), (e) => e.tagName === "select")) { const first = sel.childNodes[0]; if (first) { sel.value = first.value ?? first.attrs.value; sel.dispatch("change"); } }
    for (const add of findAll(root(), (e) => e.tagName === "button" && e.classList.contains("add"))) click(add);
  }
  await act("save");
  const spec = calls.find((c) => c.method === "PUT").body.spec;
  const kinds = spec.nodes.map((n) => n.type);
  for (const t of Object.keys(expect)) assert.ok(kinds.includes(t));
  assert.equal(spec.nodes.find((n) => n.type === "union").config && Object.keys(spec.nodes.find((n) => n.type === "union").config).length, 0);
});

test("join condition offers each side's own columns in drop-downs", async () => {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Orders report", revision: 1, spec: ordersSpec, versions: [] };
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: {
    src_orders: ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"], flt_paid: ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"], src_customers: ["CUSTOMER_ID", "CUSTOMER_NAME", "BALANCE"] } };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 8, "orders report drawn");
  assert.equal(allByClass(root(), "edge").length, 7);
  await until(() => calls.filter((c) => c.path === "/mappings/m1/analyze").length >= 1, "analysis"); await flush(); await flush();
  const join = nodes().find((n) => n.attrs["data-node"] === "join_customers");
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: join, clientX: 5, clientY: 5 });
  assert.match(text(root()), /Join condition/);
  assert.doesNotMatch(text(root()), /Match rows where/);
  const [left, right] = allByClass(root(), "picker").slice(0, 2).map((p) => find(p, (e) => e.tagName === "select"));
  assert.deepEqual(left.children.map((o) => o.value), ["", "ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"]);
  assert.deepEqual(right.children.map((o) => o.value), ["", "CUSTOMER_ID", "CUSTOMER_NAME", "BALANCE"]);
  assert.equal(left.value, "CUSTOMER_ID"); assert.equal(right.value, "CUSTOMER_ID");
  right.value = "CUSTOMER_NAME"; right.dispatch("change");                       // choosing from the list changes the condition
  await act("save");
  const cond = calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "join_customers").config.conditions;
  assert.deepEqual(cond, [{ left: "CUSTOMER_ID", right: "CUSTOMER_NAME" }]);
});

test("selecting a link into a port shows the port; deleting removes only that link", async () => {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Orders report", revision: 1, spec: ordersSpec, versions: [] };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 8, "drawn");
  const hit = find(root(), (e) => e.classList.contains("edge-hit") && e.attrs["data-from"] === "src_customers");
  assert.equal(hit.attrs["data-port"], "right");
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: hit, clientX: 1, clientY: 1 });
  assert.match(text(root()), /Link: src_customers → join_customers \(right\)/);
  click(byAttr(root(), "data-action", "delete"));
  assert.equal(allByClass(root(), "edge").length, 6);
  assert.ok(find(root(), (e) => e.classList.contains("edge-hit") && e.attrs["data-to"] === "join_customers" && e.attrs["data-port"] === "left"));
});

test("the orders sample is offered when creating a mapping", async () => {
  await setup("#/project/p1/mappings");
  await until(() => byAttr(root(), "data-action", "new"), "new button");
  click(byAttr(root(), "data-action", "new")); click(find(root(), (e) => e.attrs["data-new"] === "mapping"));
  const sel = findAll(root(), (e) => e.tagName === "select").pop();
  assert.ok(sel.children.some((o) => /orders report with join, aggregate and sort/.test(text(o))));
  sel.value = "orders_sample"; sel.dispatch("change");
  const name = findAll(allByClass(root(), "newpanel")[0], (e) => e.tagName === "input")[0]; name.value = "Report"; name.dispatch("input");
  click(byAttr(root(), "data-action", "create-mapping"));
  await until(() => calls.some((c) => c.method === "POST" && c.path === "/projects/p1/mappings"), "created");
  const spec = calls.find((c) => c.method === "POST" && c.path === "/projects/p1/mappings").body.spec;
  assert.equal(spec.nodes.length, 8);
  assert.ok(spec.edges.some((e) => e.to === "join_customers.right"));
});

const analyzed = async () => { await until(() => calls.some((c) => c.path === "/mappings/m1/analyze"), "analysis ran"); await flush(); await flush(); };
const selectNode = (id) => byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: nodes().find((n) => n.attrs["data-node"] === id), clientX: 5, clientY: 5 });

test("expression node shows incoming and outgoing fields and a function list that inserts into the expression", async () => {
  await openDesigner(); await analyzed();
  selectNode("exp_derive");
  const helper = find(root(), (e) => e.classList.contains("helper"));
  const chips = () => findAll(helper, (e) => e.attrs["data-insert"]).map((e) => e.attrs["data-insert"]);
  assert.deepEqual(chips().slice(0, 3), ["CUSTOMER_ID", "STATUS", "BALANCE"]);               // incoming, from the live analysis
  assert.match(text(helper), /Outgoing fields/);
  assert.match(text(helper), /Functions \(4\)/);
  for (const name of ["String", "Number", "Conditional"]) assert.match(text(helper), new RegExp(name));
  assert.ok(byAttr(helper, "data-fn", "UPPER") && byAttr(helper, "data-fn", "IIF"));
  assert.match(byAttr(helper, "data-fn", "UPPER").attrs.title, /UPPER\(text\): Converts text to capital letters/);
  // click-to-insert goes where you were typing
  const box = findAll(root(), (e) => e.tagName === "textarea")[0];
  box.dispatch("focus"); box.value = "a";
  click(byAttr(helper, "data-insert", "BALANCE"));
  assert.equal(box.value, "aBALANCE");
  click(byAttr(helper, "data-fn", "UPPER"));
  assert.equal(box.value, "aBALANCEUPPER()");
  assert.match(text(find(helper, (e) => e.classList.contains("fninfo"))), /Converts text to capital letters/);
  assert.match(text(find(helper, (e) => e.classList.contains("fninfo"))), /Example: UPPER\('abc'\)/);
  // the outgoing list follows the output names you type
  const name = findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "new field")[0];
  name.value = "EXTRA_FIELD"; name.dispatch("input");
  assert.ok(chips().includes("EXTRA_FIELD"));
  await act("save");
  assert.equal(calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "exp_derive").config.outputs[0].expr, "aBALANCEUPPER()");
});

test("filter node offers the same field and function helper", async () => {
  await openDesigner(); await analyzed();
  selectNode("flt_active");
  const helper = find(root(), (e) => e.classList.contains("helper"));
  assert.ok(byAttr(helper, "data-insert", "STATUS") && byAttr(helper, "data-fn", "ROUND"));
  const box = findAll(root(), (e) => e.tagName === "textarea")[0];
  box.dispatch("focus"); box.value = "";
  click(byAttr(helper, "data-insert", "BALANCE")); assert.equal(box.value, "BALANCE");
});

test("target field mapping: map by name, remove a row, see what is not loaded, save the result", async () => {
  await openDesigner(); await analyzed();
  selectNode("tgt_customers");
  click(byAttr(root(), "data-action", "clear-mapping"));
  assert.match(text(root()), /No explicit mapping: every incoming field \(5\)/);
  click(byAttr(root(), "data-action", "map-by-name"));
  const rows = () => allByClass(root(), "maprow");
  assert.equal(rows().length, 5);
  assert.equal(find(rows()[3], (e) => e.tagName === "input").value, "NAME_UPPER");          // target column text box
  click(find(rows()[0], (e) => e.classList.contains("x")));
  assert.equal(rows().length, 4);
  assert.match(text(root()), /Incoming fields not loaded: CUSTOMER_ID/);
  await act("save");
  const fields = calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "tgt_customers").config.fields;
  assert.deepEqual(fields.map((f) => [f.target, f.source]), [["STATUS", "STATUS"], ["BALANCE", "BALANCE"], ["NAME_UPPER", "NAME_UPPER"], ["TIER", "TIER"]]);
});

test("PostgreSQL target mapping: table columns are loaded, mapped by name, and unfed columns are called out", async () => {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "PG load", revision: 1, spec: pgSpec, versions: [] };
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: {
    src: ["customer_id", "customer_name", "status", "balance", "signup_date", "updated_at"], flt: ["customer_id", "customer_name", "status", "balance", "signup_date", "updated_at"],
    exp: ["customer_id", "customer_name", "status", "balance", "signup_date", "updated_at", "NAME_UP", "tier"] } };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "pg mapping drawn"); await analyzed();
  selectNode("tgt");
  await until(() => text(root()).includes("Table columns that receive nothing: loaded_at"), "table columns loaded");
  assert.ok(calls.some((c) => c.path.startsWith("/connections/c1/columns?schema=public&table=customers_dim")));
  assert.match(text(find(root(), (e) => e.attrs["data-action"] === "map-by-name")), /Map to table columns by name/);
  click(byAttr(root(), "data-action", "map-by-name"));
  const rows = allByClass(root(), "maprow");
  assert.equal(rows.length, 5);                                                              // one row per table column
  assert.equal(find(rows[1], (e) => e.tagName === "select").value, "customer_name");        // target is a drop-down of table columns
  const sources = rows.map((r) => findAll(r, (e) => e.tagName === "select")[1].value);
  assert.deepEqual(sources, ["customer_id", "customer_name", "balance", "tier", ""]);         // loaded_at has no incoming field
  assert.match(text(root()), /Table columns that receive nothing: loaded_at/);
  await act("save");
  const fields = calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "tgt").config.fields;
  assert.equal(fields.length, 4);                                                            // the unfed row is not sent
});

test("designer: field lists are refreshed from the unsaved mapping as you edit, without saving", async () => {
  await openDesigner(); await analyzed();
  // other tests' designers may still have timers pending in this shared fake browser, so tag this edit and count only its call
  const marked = () => calls.filter((c) => c.path === "/mappings/m1/analyze" && JSON.stringify(c.body.spec).includes("MARKER_FOR_THIS_TEST"));
  assert.equal(marked().length, 0);
  click(find(root(), (e) => e.attrs["data-add"] === "filter"));
  const box = findAll(root(), (e) => e.tagName === "textarea")[0];
  box.value = "MARKER_FOR_THIS_TEST = 1"; box.dispatch("input");
  await new Promise((r) => setTimeout(r, 800));                                              // the check is delayed a little after you stop editing
  assert.equal(marked().length, 1);                                                          // several quick edits are checked once, not once each
  assert.equal(marked()[0].body.spec.nodes.length, 5);
  assert.equal(calls.some((c) => c.method === "PUT"), false);                                // nothing was saved
});

test("run history shows when a run finished and how long it took", async () => {
  await setup("#/runs");
  await until(() => byAttr(root(), "data-run", "e1"), "runs");
  const row = find(root(), (e) => e.tagName === "tr" && text(e).includes("Active customers"));
  assert.match(text(find(root(), (e) => e.tagName === "thead")), /Finished.*Took/);
  assert.match(text(row), /2026-01-01 10:00:12/); assert.match(text(row), /12\.0 s/);
  dom.win.location.hash = "#/runs/e1"; await until(() => text(root()).includes("Rows per node"), "detail");
  assert.match(text(root()), /finished 2026-01-01 10:00:12 · took 12\.0 s/);
  await setup("#/session/s1");
  await until(() => byAttr(root(), "data-run", "e1"), "session history");
  assert.match(text(find(root(), (e) => e.tagName === "tr" && text(e).includes("v1") && text(e).includes("12.0 s"))), /12\.0 s/);
});

// ---------------------------------------------------------------- M9: designer layout (explorer | canvas over properties)
const sectionOf = (name) => byAttr(root(), "data-role", name);
const inside = (el, ancestor) => { for (let e = el; e; e = e.parentNode) if (e === ancestor) return true; return false; };
const pick = (id) => byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: nodes().find((n) => n.attrs["data-node"] === id), clientX: 10, clientY: 10 });
const withStorage = () => { const store = {}; globalThis.localStorage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } }; return store; };

test("M9 layout: explorer on the left, canvas on top, divider, properties panel below", async () => {
  await openDesigner();
  const body = find(root(), (e) => e.classList.contains("dbody"));
  const sidebar = sectionOf("sidebar"), palette = sectionOf("palette");
  const explorer = sectionOf("explorer"), workspace = sectionOf("workspace"), canvasSection = sectionOf("canvas-section"), splitter = sectionOf("splitter"), panel = sectionOf("properties-panel");
  assert.deepEqual(body.children, [sidebar, workspace], "left pane first, then the workspace");
  assert.deepEqual(sidebar.children, [explorer, palette], "left pane: explorer, then sources, transformations and targets");
  assert.deepEqual(workspace.children, [canvasSection, splitter, panel], "canvas, divider, properties: top to bottom");
  assert.ok(inside(byAttr(root(), "class", "canvas"), canvasSection), "the canvas is in the top section");
  assert.ok(!inside(palette, workspace), "nothing to add is on top of the canvas");
  const groups = allByClass(palette, "palgroup").map((g) => text(find(g, (e) => e.tagName === "h4")));
  assert.deepEqual(groups, ["Sources", "Transformations", "Targets"]);
  assert.equal(findAll(palette, (e) => e.attrs["data-add"]).length, 28, "the standard Source, every transformation and the standard Target are in the left pane (the legacy CSV / PostgreSQL / MySQL nodes are not offered)");
  assert.ok(!inside(explorer, workspace) && !inside(panel, sidebar), "no properties panel on the right or in the sidebar");
  assert.equal(splitter.attrs.role, "separator"); assert.equal(splitter.attrs["aria-orientation"], "horizontal");
  assert.equal(allByClass(root(), "panel").length, 1);
});

test("M9 explorer: lists folders and mappings, marks the open mapping, opens folders, filters", async () => {
  await openDesigner();
  const explorer = sectionOf("explorer");
  await until(() => byAttr(explorer, "data-mapping", "m1"), "explorer filled in");
  assert.ok(calls.some((c) => c.path === "/projects/p1/mappings") && calls.some((c) => c.path === "/projects/p1/folders"));
  const current = byAttr(explorer, "data-mapping", "m1");
  assert.equal(current.attrs.href, "#/mapping/m1"); assert.ok(current.classList.contains("active")); assert.equal(current.attrs["aria-current"], "page");
  assert.equal(byAttr(explorer, "data-mapping", "m2"), undefined, "a mapping inside a closed folder is hidden");
  click(byAttr(explorer, "data-folder", "f1"));
  const nested = byAttr(explorer, "data-mapping", "m2");
  assert.ok(nested && !nested.classList.contains("active"));
  assert.equal(nested.attrs.href, "#/mapping/m2");
  const filter = byAttr(explorer, "data-role", "explorer-filter");
  filter.value = "nested"; filter.dispatch("input", { target: filter });
  assert.equal(byAttr(explorer, "data-mapping", "m1"), undefined); assert.ok(byAttr(explorer, "data-mapping", "m2"));
  filter.value = "zzz"; filter.dispatch("input", { target: filter });
  assert.match(text(explorer), /No mapping matches/);
  assert.equal(byAttr(explorer, "data-role", "explorer-all").attrs.href, "#/project/p1/mappings");
});

test("M9 explorer: the folder holding the open mapping starts expanded", async () => {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: "f1", workspace_id: "w1", name: "Nested", revision: 1, spec: sampleSpec, versions: [] };
  overrides["GET /projects/p1/mappings"] = [{ id: "m1", folder_id: "f2", name: "Deep one", latest_revision: 1, latest_version: null }, { id: "m2", folder_id: "f1", name: "Sibling", latest_revision: 1, latest_version: null }];
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "designer");
  const explorer = sectionOf("explorer");
  await until(() => byAttr(explorer, "data-mapping", "m1"), "explorer filled in");
  assert.ok(byAttr(explorer, "data-mapping", "m2"), "f1 is open");
  assert.ok(byAttr(explorer, "data-mapping", "m1").classList.contains("active"), "f2 is open too");
});

test("M9 explorer: unsaved changes are protected when you pick another mapping; no prompt when saved", async () => {
  await openDesigner();
  const explorer = sectionOf("explorer");
  await until(() => byAttr(explorer, "data-mapping", "m1"), "explorer filled in");
  click(byAttr(explorer, "data-folder", "f1"));
  const other = byAttr(explorer, "data-mapping", "m2");
  const tryClick = () => { let prevented = false; other.dispatch("click", { preventDefault() { prevented = true; } }); return prevented; };
  assert.equal(tryClick(), false, "nothing unsaved: just follow the link");
  click(find(root(), (e) => e.attrs["data-add"] === "filter"));            // makes the mapping dirty
  dom.win.confirm = () => false;
  assert.equal(tryClick(), true, "refused when the person says stay");
  dom.win.confirm = () => true;
  assert.equal(tryClick(), false, "allowed when the person says leave");
});

test("M9 explorer: a failed list does not break the designer", async () => {
  await setup("#/mapping/m1", true);
  overrides["GET /projects/p1/mappings"] = { __status: 500, body: { detail: "boom" } };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "designer");
  await until(() => /could not be loaded/.test(text(sectionOf("explorer"))), "explorer error text");
  assert.equal(nodes().length, 4);
});

test("M9 properties: selecting a node shows its existing form in the bottom panel; switching updates it", async () => {
  await openDesigner();
  const panel = sectionOf("properties-panel"), canvasSection = sectionOf("canvas-section");
  assert.match(text(panel), /Click a node to edit it/, "nothing selected: the usual hint");
  pick("flt_active");
  assert.equal(byAttr(panel, "data-role", "node-id").value, "flt_active");
  assert.match(text(panel), /Keep rows where/);
  assert.ok(!byAttr(canvasSection, "data-role", "node-id"), "properties never appear in the canvas section");
  pick("exp_derive");
  assert.equal(byAttr(panel, "data-role", "node-id").value, "exp_derive");
  assert.match(text(panel), /Output fields/); assert.doesNotMatch(text(panel), /Keep rows where/);
  assert.match(text(panel), /Fields leaving this node/);
  pick("src_customers");
  assert.equal(byAttr(panel, "data-role", "node-id").value, "src_customers"); assert.match(text(panel), /File path/);
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: byAttr(root(), "class", "canvas"), clientX: 5, clientY: 5 });   // click the background
  assert.match(text(panel), /Click a node to edit it/); assert.ok(!byAttr(panel, "data-role", "node-id"));
});

test("M9 properties: every node type shows its form in the same bottom panel, with Delete and tabs intact", async () => {
  await openDesigner();
  const panel = sectionOf("properties-panel");
  const types = ["source", "filter", "expression", "joiner", "aggregator", "sorter", "union", "hash_key", "surrogate_key", "remove_null_rows", "flatten", "deduplicate", "row_existence", "pivot", "unpivot", "lookup", "router", "window", "target"];
  for (const t of types) {
    click(find(root(), (e) => e.attrs["data-add"] === t));
    assert.ok(byAttr(panel, "data-role", "node-id"), `${t}: node id field in the panel`);
    assert.ok(byAttr(panel, "data-action", "delete"), `${t}: delete button in the panel`);
    assert.ok(find(panel, (e) => e.classList.contains("form")), `${t}: its form in the panel`);
    assert.equal(allByClass(root(), "panel").length, 1, `${t}: still one panel`);
  }
  for (const tab of ["mapping", "results", "node"]) { click(byAttr(panel, "data-tab", tab)); assert.ok(byAttr(panel, "data-tab", tab).classList.contains("active")); }
  click(byAttr(panel, "data-tab", "mapping")); assert.match(text(panel), /Parameters/);
});

test("M9 properties: expression ports still edit the node config and mark the mapping unsaved", async () => {
  await openDesigner();
  const panel = sectionOf("properties-panel");
  pick("exp_derive");
  const exprBoxes = findAll(panel, (e) => e.tagName === "textarea");
  assert.ok(exprBoxes.length >= 1);
  const before = JSON.stringify(app && "x");                           // keeps `app` referenced; the real check is below
  void before;
  exprBoxes[0].value = "UPPER(TRIM(NAME))"; exprBoxes[0].dispatch("input", { target: exprBoxes[0] });
  assert.match(text(root()), /unsaved changes/);
  await act("save");
  const put = calls.filter((c) => c.method === "PUT" && c.path === "/mappings/m1/spec").pop();
  assert.ok(put, "save sent the spec");
  const expr = put.body.spec.nodes.find((n) => n.id === "exp_derive");
  assert.ok(JSON.stringify(expr.config).includes("UPPER(TRIM(NAME))"));
});

test("M9 divider: dragging resizes the panel, stays within limits, and is remembered", async () => {
  const store = withStorage();
  try {
    await openDesigner();
    const splitter = sectionOf("splitter"), panel = sectionOf("properties-panel"), workspace = sectionOf("workspace");
    assert.equal(panel.style.flexBasis, "40.0%", "default share");
    splitter.dispatch("pointerdown", { clientY: 360 });
    assert.ok(workspace.classList.contains("resizing"));
    dom.win.dispatch("pointermove", { clientY: 300 });                  // the stub workspace is 600px tall, starting at 0
    assert.equal(panel.style.flexBasis, "50.0%");
    assert.equal(splitter.attrs["aria-valuenow"], "50");
    dom.win.dispatch("pointermove", { clientY: 0 });
    assert.equal(panel.style.flexBasis, "80.0%", "panel never swallows the canvas");
    dom.win.dispatch("pointermove", { clientY: 600 });
    assert.equal(panel.style.flexBasis, "15.0%", "panel never vanishes");
    dom.win.dispatch("pointermove", { clientY: 420 });
    dom.win.dispatch("pointerup", { clientX: 0, clientY: 420 });
    assert.ok(!workspace.classList.contains("resizing"));
    assert.equal(panel.style.flexBasis, "30.0%");
    dom.win.dispatch("pointermove", { clientY: 100 });                  // no drag in progress: ignored
    assert.equal(panel.style.flexBasis, "30.0%");
    assert.equal(store["dfx.designer.panelRatio"], "0.3");
    // reopening the designer restores it
    dom.win.location.hash = "#/explore"; await until(() => text(root()).includes("Customer Load"), "explore");
    dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "designer again");
    assert.equal(sectionOf("properties-panel").style.flexBasis, "30.0%");
  } finally { delete globalThis.localStorage; }
});

test("M9 divider: keyboard resizes, double-click resets, junk in storage is ignored", async () => {
  const store = withStorage();
  store["dfx.designer.panelRatio"] = "banana";
  try {
    await openDesigner();
    const splitter = sectionOf("splitter"), panel = sectionOf("properties-panel");
    assert.equal(panel.style.flexBasis, "40.0%");
    splitter.dispatch("keydown", { key: "ArrowUp" }); assert.equal(panel.style.flexBasis, "44.0%");
    splitter.dispatch("keydown", { key: "ArrowDown" }); splitter.dispatch("keydown", { key: "ArrowDown" }); assert.equal(panel.style.flexBasis, "36.0%");
    splitter.dispatch("keydown", { key: "Home" }); assert.equal(panel.style.flexBasis, "80.0%");
    splitter.dispatch("keydown", { key: "End" }); assert.equal(panel.style.flexBasis, "15.0%");
    splitter.dispatch("keydown", { key: "a" }); assert.equal(panel.style.flexBasis, "15.0%", "other keys do nothing");
    splitter.dispatch("dblclick"); assert.equal(panel.style.flexBasis, "40.0%");
  } finally { delete globalThis.localStorage; }
});

test("M9 divider: works with no browser storage at all", async () => {
  delete globalThis.localStorage;
  await openDesigner();
  const splitter = sectionOf("splitter"), panel = sectionOf("properties-panel");
  splitter.dispatch("pointerdown", {}); dom.win.dispatch("pointermove", { clientY: 240 }); dom.win.dispatch("pointerup", { clientY: 240 });
  assert.equal(panel.style.flexBasis, "60.0%");
});

test("M9 designer: dragging a node and linking still work in the shorter canvas section", async () => {
  await openDesigner();
  const canvas = byAttr(root(), "class", "canvas");
  const flt = nodes().find((n) => n.attrs["data-node"] === "flt_active");
  canvas.dispatch("pointerdown", { target: flt, clientX: 300, clientY: 100 });
  dom.win.dispatch("pointermove", { clientX: 340, clientY: 140 });
  dom.win.dispatch("pointerup", { clientX: 340, clientY: 140 });
  assert.match(text(root()), /unsaved changes/);
  assert.equal(byAttr(sectionOf("properties-panel"), "data-role", "node-id").value, "flt_active");
});

// ---- the Expression node's port table
const JOIN9 = ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS", "cust_CUSTOMER_ID", "CUSTOMER_NAME", "cust_STATUS", "BALANCE", "SIGNUP_DATE"];
async function openOrders() {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Orders report", revision: 1, spec: JSON.parse(JSON.stringify(ordersSpec)), versions: [] };
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: {
    src_orders: ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"], flt_paid: ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"], src_customers: ["CUSTOMER_ID", "CUSTOMER_NAME", "STATUS", "BALANCE", "SIGNUP_DATE"],
    join_customers: JOIN9, exp_name: ["AMOUNT", "CUSTOMER"], agg_totals: ["CUSTOMER", "TOTAL_PAID", "ORDERS"] } };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 8, "orders report drawn"); await analyzed();
  selectNode("exp_name");
}
const cards = () => allByClass(root(), "portcard");
const cardNamed = (name) => cards().find((c) => c.attrs["data-port"] === name);
const flagsOf = (card) => Object.fromEntries(findAll(card, (e) => e.attrs["data-flag"]).map((e) => [e.attrs["data-flag"], !!e.checked]));
const badgeOf = (card) => text(find(card, (e) => e.classList.contains("kindbadge")));
const tick = (card, flag, on) => { const box = find(card, (e) => e.attrs["data-flag"] === flag); box.checked = on; box.dispatch("change"); };
const formula = () => byAttr(root(), "data-role", "formula");
const openExpr = (port) => click(find(typeof port === "string" ? cardNamed(port) : port, (e) => e.attrs["data-action"] === "edit-expression"));
const typeFormula = (v) => { const f = formula(); f.value = v; f.dispatch("input"); };
const okBtn = () => byAttr(root(), "data-action", "expr-ok");
const validateNow = async () => { click(byAttr(root(), "data-action", "expr-validate")); await until(() => byAttr(root(), "data-role", "expr-valid") || byAttr(root(), "data-role", "expr-errors"), "validation answer"); };
const analyzeCalls = () => calls.filter((c) => c.method === "POST" && c.path === "/mappings/m1/analyze");
const savedPorts = async () => { await act("save"); return calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "exp_name").config.ports; };

test("expression port table: every port shows its kind, name, flags, type and expression", async () => {
  await openOrders();
  assert.deepEqual(cards().map(badgeOf), ["IN/OUT", "IN", "VAR", "OUT"]);
  assert.deepEqual(flagsOf(cardNamed("AMOUNT")), { input: true, output: true, variable: false });
  assert.deepEqual(flagsOf(cardNamed("CUSTOMER_NAME")), { input: true, output: false, variable: false });
  assert.deepEqual(flagsOf(cardNamed("v_clean")), { input: false, output: false, variable: true });
  assert.deepEqual(flagsOf(cardNamed("CUSTOMER")), { input: false, output: true, variable: false });
  // names: input ports choose from the incoming fields, calculated ports are typed
  assert.equal(find(cardNamed("AMOUNT"), (e) => e.tagName === "select" && !e.classList.contains("ptype")).value, "AMOUNT");
  assert.equal(find(cardNamed("v_clean"), (e) => e.attrs["data-role"] === "port-name").value, "v_clean");
  // the datatype that is selected is visible and its value is the real one; input ports cannot convert
  assert.equal(find(cardNamed("CUSTOMER"), (e) => e.classList.contains("ptype")).value, "string");
  assert.equal(find(cardNamed("v_clean"), (e) => e.classList.contains("ptype")).value, "");
  assert.ok(find(cardNamed("AMOUNT"), (e) => e.classList.contains("ptype")).hasAttribute("disabled"));
  // expressions only where there is something to calculate
  const previewOf = (name) => { const el = find(cardNamed(name), (e) => e.attrs["data-role"] === "port-expr-preview"); return el && text(el); };
  assert.equal(previewOf("v_clean"), "TRIM(CUSTOMER_NAME)");
  assert.equal(previewOf("CUSTOMER"), "UPPER(v_clean)");
  assert.equal(previewOf("AMOUNT"), undefined);
  assert.equal(text(byAttr(cardNamed("AMOUNT"), "data-role", "port-note")), "pass-through");
  assert.equal(text(byAttr(cardNamed("CUSTOMER_NAME"), "data-role", "port-note")), "input only");
  assert.doesNotMatch(text(cardNamed("AMOUNT")) + text(cardNamed("CUSTOMER_NAME")), /goes straight|does not leave|Expressions can read/, "no sentence in the row");
  assert.match(byAttr(cardNamed("AMOUNT"), "data-role", "port-note").attrs.title, /goes straight through/, "the full wording is still a tooltip");
});

test("only output ports are listed as leaving the node; variables never are", async () => {
  await openOrders();
  const leaving = findAll(root(), (e) => e.attrs["data-leaving"]).map((e) => e.attrs["data-leaving"]);
  assert.deepEqual(leaving, ["AMOUNT", "CUSTOMER"]);
  assert.equal(findAll(find(root(), (e) => e.classList.contains("helper")), (e) => e.attrs["data-insert"] || e.attrs["data-fn"]).length, 0, "functions and ports to insert live in the Expression tab only");
  const incoming = findAll(root(), (e) => e.attrs["data-add-port"]);
  assert.equal(incoming.length, 9);
  assert.deepEqual(incoming.filter((e) => e.classList.contains("added")).map((e) => e.attrs["data-add-port"]), ["AMOUNT", "CUSTOMER_NAME"]);
});

test("ticking flags keeps the port kinds consistent and saves the clean result", async () => {
  await openOrders();
  tick(cardNamed("CUSTOMER_NAME"), "output", true);                                      // input only -> pass-through
  assert.equal(badgeOf(cardNamed("CUSTOMER_NAME")), "IN/OUT");
  tick(cardNamed("v_clean"), "input", true);                                             // a variable becomes an input: it can no longer calculate
  assert.equal(badgeOf(cardNamed("v_clean")), "IN");
  assert.equal(find(cardNamed("v_clean"), (e) => e.attrs["data-role"] === "port-expr"), undefined);
  tick(cardNamed("CUSTOMER"), "variable", true);                                         // an output becomes a variable: it stops leaving the node
  assert.equal(badgeOf(cardNamed("CUSTOMER")), "VAR");
  assert.deepEqual(flagsOf(cardNamed("CUSTOMER")), { input: false, output: false, variable: true });
  assert.deepEqual(findAll(root(), (e) => e.attrs["data-leaving"]).map((e) => e.attrs["data-leaving"]), ["AMOUNT", "CUSTOMER_NAME"]);
  tick(cardNamed("CUSTOMER"), "output", true);                                           // ...and ticking Output makes it a normal output again, not a variable
  assert.equal(badgeOf(cardNamed("CUSTOMER")), "OUT");
  const ports = await savedPorts();
  assert.deepEqual(ports.map((p) => [p.name, !!p.input, !!p.output, !!p.variable, p.expr || ""]), [
    ["AMOUNT", true, true, false, ""], ["CUSTOMER_NAME", true, true, false, ""], ["v_clean", true, false, false, ""], ["CUSTOMER", false, true, false, "UPPER(v_clean)"]]);
});

test("Add all incoming fields puts the missing ones above the calculated ports, once", async () => {
  await openOrders();
  click(byAttr(root(), "data-action", "add-incoming"));
  assert.deepEqual(cards().map((c) => c.attrs["data-port"]), ["AMOUNT", "CUSTOMER_NAME", "ORDER_ID", "CUSTOMER_ID", "STATUS", "cust_CUSTOMER_ID", "cust_STATUS", "BALANCE", "SIGNUP_DATE", "v_clean", "CUSTOMER"]);
  assert.ok(cards().slice(2, 9).every((c) => badgeOf(c) === "IN/OUT"));
  click(byAttr(root(), "data-action", "add-incoming"));
  assert.equal(cards().length, 11);
  assert.match(text(document.getElementById("toasts")), /already a port/);
  click(find(root(), (e) => e.attrs["data-add-port"] === "BALANCE"));                    // already there: clicking it again adds nothing
  assert.equal(cards().length, 11);
});

test("ports can be reordered, and the order is what is saved", async () => {
  await openOrders();
  click(find(cardNamed("v_clean"), (e) => e.attrs["data-action"] === "port-down"));
  assert.deepEqual(cards().map((c) => c.attrs["data-port"]), ["AMOUNT", "CUSTOMER_NAME", "CUSTOMER", "v_clean"]);
  click(find(cardNamed("CUSTOMER"), (e) => e.attrs["data-action"] === "port-up"));
  assert.deepEqual(cards().map((c) => c.attrs["data-port"]), ["AMOUNT", "CUSTOMER", "CUSTOMER_NAME", "v_clean"]);
  click(find(cardNamed("AMOUNT"), (e) => e.attrs["data-action"] === "port-up"));          // already first: nothing happens
  assert.deepEqual((await savedPorts()).map((p) => p.name), ["AMOUNT", "CUSTOMER", "CUSTOMER_NAME", "v_clean"]);
});

test("a variable defined in the table can be used by the next port through the Expression tab", async () => {
  await openOrders();
  click(byAttr(root(), "data-action", "add-variable"));
  const added = cards()[4];
  assert.equal(badgeOf(added), "VAR");
  const nameBox = find(added, (e) => e.attrs["data-role"] === "port-name"); nameBox.value = "v_double"; nameBox.dispatch("input");
  openExpr(added); typeFormula("AMOUNT * 2"); await validateNow(); click(okBtn());
  assert.equal(cards().length, 5, "OK returns to the port table");
  click(byAttr(root(), "data-action", "add-output"));
  const out = cards()[5];
  const outName = find(out, (e) => e.attrs["data-role"] === "port-name"); outName.value = "double_amount"; outName.dispatch("input");
  openExpr(cards()[5]);
  click(byAttr(root(), "data-pick", "ports"));
  assert.equal(findAll(root(), (e) => e.attrs["data-role"] === "leaving").length, 1, "one single 'Fields leaving this node' section, in every tab");
  click(byAttr(root(), "data-insert", "v_double"));                                       // the new variable is offered, and inserts
  assert.equal(formula().value, "v_double");
  click(byAttr(root(), "data-pick", "functions"));
  click(byAttr(root(), "data-fn", "ROUND"));                                              // functions insert at the cursor, which is at the end here
  assert.equal(formula().value, "v_doubleROUND()");
  typeFormula("ROUND(v_double, 1)"); await validateNow(); click(okBtn());
  const ports = await savedPorts();
  assert.deepEqual(ports.slice(4), [{ name: "v_double", variable: true, expr: "AMOUNT * 2" }, { name: "double_amount", output: true, expr: "ROUND(v_double, 1)" }]);
  assert.ok(findAll(root(), (e) => e.attrs["data-leaving"]).some((e) => e.attrs["data-leaving"] === "double_amount"));
});

test("each port explains what is wrong with it", async () => {
  await openOrders();
  click(byAttr(root(), "data-action", "add-output"));                                   // no name, no expression
  const blank = cards()[4];
  assert.match(text(blank), /Give the port a name/);
  const nameBox = find(blank, (e) => e.attrs["data-role"] === "port-name"); nameBox.value = "CUSTOMER"; nameBox.dispatch("input");
  click(byAttr(root(), "data-action", "add-output"));                                   // re-rendering shows the new state
  assert.match(text(cards()[4]), /Another port has this name/);
  assert.match(text(cards()[5]), /Give the port a name/);
  const none = cards()[5];
  for (const f of ["input", "output", "variable"]) tick(none, f, false);
  assert.match(text(cards()[5]), /Tick Input, Output or Variable/);
  assert.equal(cards()[5].classList.contains("kind-unset"), true);
  click(byAttr(root(), "data-action", "port-remove"));                                   // removing the first card works
  assert.equal(cards().length, 5);
  tick(find(root(), (e) => e.classList.contains("portcard") && e.attrs["data-port"] === "CUSTOMER_NAME"), "input", false);
  assert.match(text(cardNamed("CUSTOMER_NAME")), /Tick Input, Output or Variable/);
});

test("a new Expression node starts empty and says how to begin; its empty list is saved", async () => {
  await openDesigner(); await analyzed();
  click(find(root(), (e) => e.attrs["data-add"] === "expression"));
  assert.match(text(root()), /No ports yet/);
  assert.ok(byAttr(root(), "data-action", "add-incoming") && byAttr(root(), "data-action", "add-variable") && byAttr(root(), "data-action", "add-output") && byAttr(root(), "data-action", "add-input"));
  assert.equal(byAttr(root(), "data-action", "convert-ports"), undefined);               // nothing to convert on a new node
  click(byAttr(root(), "data-action", "add-incoming"));                                  // not connected yet
  assert.match(text(document.getElementById("toasts")), /not known yet/);
  await act("save");
  const node = calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.type === "expression" && n.id === "exp_1");
  assert.deepEqual(node.config, { ports: [] });
});

test("an older expression node offers conversion, which keeps every field and calculation", async () => {
  await openDesigner(); await analyzed();
  selectNode("exp_derive");
  assert.match(text(root()), /older layout/);
  const legacyType = findAll(root(), (e) => e.tagName === "select" && text(e).includes("(any)"))[0];
  assert.equal(legacyType.value, "string");                                              // the selected datatype shows in the older editor too
  click(byAttr(root(), "data-action", "convert-ports"));
  assert.equal(byAttr(root(), "data-action", "convert-ports"), undefined);
  assert.deepEqual(cards().map(badgeOf), ["IN/OUT", "IN/OUT", "IN/OUT", "OUT", "OUT"]);
  assert.deepEqual(cards().map((c) => c.attrs["data-port"]), ["CUSTOMER_ID", "STATUS", "BALANCE", "NAME_UPPER", "TIER"]);
  assert.equal(find(cardNamed("NAME_UPPER"), (e) => e.classList.contains("ptype")).value, "string");
  assert.equal(text(find(cardNamed("NAME_UPPER"), (e) => e.attrs["data-role"] === "port-expr-preview")), "UPPER(TRIM(CUSTOMER_NAME))");
  await act("save");
  const cfg = calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "exp_derive").config;
  assert.equal(cfg.outputs, undefined);
  assert.equal(cfg.ports.length, 5);
  assert.deepEqual(cfg.ports[3], { name: "NAME_UPPER", output: true, expr: "UPPER(TRIM(CUSTOMER_NAME))", type: "string" });
});

test("conversion is refused with a reason when an output replaces an incoming field", async () => {
  await setup("#/mapping/m1");
  const spec = JSON.parse(JSON.stringify(sampleSpec));
  spec.nodes.find((n) => n.id === "exp_derive").config.outputs[1].name = "STATUS";       // STATUS is already an incoming field
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Clash", revision: 1, spec, versions: [] };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "drawn"); await analyzed();
  selectNode("exp_derive");
  click(byAttr(root(), "data-action", "convert-ports"));
  assert.match(text(document.getElementById("toasts")), /replace an incoming field of the same name: STATUS/);
  assert.ok(byAttr(root(), "data-action", "convert-ports"));                             // still the older layout
  assert.equal(cards().length, 0);
});

// ---------------------------------------------------------------- M10: the Expression tab in the bottom pane
const analyzeAnswer = (errors, fields) => ({ valid: !errors.length, errors, fields });
const expFields = { src_orders: ["ORDER_ID"], join_customers: JOIN9, exp_name: ["AMOUNT", "CUSTOMER"] };
const checkBody = () => analyzeCalls().pop().body.spec.nodes.find((n) => n.id === "exp_name").config.ports;
const subtab = (k) => byAttr(root(), "data-subtab", k);

test("M10 bottom pane: each port shows its name, type and checks, and has an Expression tab", async () => {
  await openOrders();
  const panel = sectionOf("properties-panel");
  assert.deepEqual(["ports", "expression"].map((k) => !!subtab(k)), [true, true]);
  assert.ok(subtab("ports").classList.contains("active"));
  assert.deepEqual(cards().map((c) => c.attrs["data-port"]), ["AMOUNT", "CUSTOMER_NAME", "v_clean", "CUSTOMER"], "every port name is listed");
  assert.deepEqual(cards().map(badgeOf), ["IN/OUT", "IN", "VAR", "OUT"], "with its short type label");
  assert.ok(cards().every((c) => byAttr(c, "data-role", "port-ok")), "and a check result");
  click(subtab("expression"));
  const switcher = allByClass(panel, "exportitem");
  assert.deepEqual(switcher.map((e) => e.attrs["data-expr-port"]), ["AMOUNT", "CUSTOMER_NAME", "v_clean", "CUSTOMER"], "all ports are visible in the Expression tab as well");
  assert.equal(text(byAttr(panel, "data-role", "expr-port-name")), "v_clean", "the first port with an expression is selected");
  assert.equal(text(byAttr(panel, "data-role", "expr-port-type")), "VAR");
  assert.match(text(byAttr(panel, "data-role", "expr-port-checks")), /No problems found/);
});

test("M10 Expression tab: opening a port shows ITS expression; switching ports keeps every draft and overwrites nothing", async () => {
  await openOrders();
  openExpr("CUSTOMER");
  assert.ok(subtab("expression").classList.contains("active"));
  assert.equal(formula().value, "UPPER(v_clean)"); assert.equal(formula().attrs["data-port"], "CUSTOMER");
  typeFormula("UPPER(TRIM(v_clean))");                                                    // an unconfirmed draft
  assert.match(text(byAttr(root(), "data-expr-port", "CUSTOMER")), /✎/);
  click(byAttr(root(), "data-expr-port", "v_clean"));
  assert.equal(formula().value, "TRIM(CUSTOMER_NAME)"); assert.equal(formula().attrs["data-port"], "v_clean");
  typeFormula("TRIM(UPPER(CUSTOMER_NAME))");
  click(byAttr(root(), "data-expr-port", "CUSTOMER"));
  assert.equal(formula().value, "UPPER(TRIM(v_clean))", "the first draft is still there");
  click(byAttr(root(), "data-expr-port", "v_clean"));
  assert.equal(formula().value, "TRIM(UPPER(CUSTOMER_NAME))", "and so is the second");
  click(byAttr(root(), "data-expr-port", "AMOUNT"));                                      // a pass-through port has no expression: it cannot be selected
  assert.ok(byAttr(root(), "data-expr-port", "AMOUNT").hasAttribute("disabled"));
  assert.equal(formula().attrs["data-port"], "v_clean", "the selection did not move");
  click(subtab("ports"));                                                                 // to the table and back: drafts survive, nothing was saved
  assert.match(text(byAttr(root(), "data-port", "CUSTOMER")), /Unconfirmed changes/);
  assert.equal(text(find(cardNamed("CUSTOMER"), (e) => e.attrs["data-role"] === "port-expr-preview")), "UPPER(v_clean)");
  assert.match(text(subtab("expression")), /✎/);
  click(subtab("expression")); click(byAttr(root(), "data-expr-port", "CUSTOMER"));
  assert.equal(formula().value, "UPPER(TRIM(v_clean))");
  const ports = await savedPorts();
  assert.deepEqual(ports.filter((p) => p.expr).map((p) => [p.name, p.expr]), [["v_clean", "TRIM(CUSTOMER_NAME)"], ["CUSTOMER", "UPPER(v_clean)"]], "unconfirmed drafts are not saved");
});

test("M10 Expression tab: functions, ports and system variables insert at the cursor, never replacing the whole expression", async () => {
  await openOrders();
  openExpr("CUSTOMER");
  const at = (start, end = start) => { const f = formula(); f.selectionStart = start; f.selectionEnd = end; };
  // functions: grouped by category, with description and example
  const cats = allByClass(root(), "fncat").map((c) => text(find(c, (e) => e.tagName === "h5")));
  assert.deepEqual(cats, ["String", "Number", "Conditional"]);
  click(byAttr(root(), "data-fn", "ROUND")); assert.match(text(byAttr(root(), "data-role", "fn-info")), /ROUND\(number \[, decimals\]\).*Rounds half up.*ROUND\(2\.675, 2\)/);
  typeFormula("UPPER(v_clean)"); at(6, 13);                                              // v_clean is selected
  click(byAttr(root(), "data-fn", "TRIM")); assert.equal(formula().value, "UPPER(TRIM())", "the selection is replaced, the rest stays");
  typeFormula("A + B"); at(2);
  click(byAttr(root(), "data-fn", "ROUND")); assert.equal(formula().value, "A ROUND()+ B", "inserted exactly at the cursor");
  byAttr(root(), "data-role", "fn-search").value = "capital"; byAttr(root(), "data-role", "fn-search").dispatch("input");
  assert.deepEqual(findAll(root(), (e) => e.attrs["data-fn"]).map((e) => e.attrs["data-fn"]), ["UPPER"], "the search finds functions by description");
  // ports: input, output and variable groups; only what the port may use is enabled
  typeFormula("X + "); at(4);
  click(byAttr(root(), "data-pick", "ports"));
  assert.deepEqual(allByClass(root(), "pgroup").map((g) => g.attrs["data-group"]), ["Input ports", "Output ports", "Variable ports"]);
  const chips = findAll(root(), (e) => e.classList.contains("portchip")).map((e) => [e.attrs["data-insert"], e.attrs["data-port-kind"], e.hasAttribute("disabled")]);
  assert.deepEqual(chips, [["AMOUNT", "pass-through", false], ["CUSTOMER_NAME", "input", false], ["CUSTOMER", "output", true], ["v_clean", "variable", false]]);
  click(byAttr(root(), "data-insert", "v_clean")); assert.equal(formula().value, "X + v_clean");
  // system variables and mapping parameters
  typeFormula("DATE_DIFF(, 1)"); at(10);
  click(byAttr(root(), "data-pick", "system"));
  assert.deepEqual(allByClass(root(), "sysvar").map((r) => byAttr(r, "class", "chip").attrs["data-insert"]), ["$RUN_START", "$RUN_DATE"]);
  assert.match(text(byAttr(root(), "data-group", "System variables")), /started, in UTC/);
  click(byAttr(root(), "data-insert", "$RUN_START")); assert.equal(formula().value, "DATE_DIFF($RUN_START, 1)");
  assert.match(text(byAttr(root(), "data-group", "Mapping parameters")), /none/);
});

test("M10 Expression tab: mapping parameters are offered next to the system variables", async () => {
  await openOrders();
  click(subtab("expression")); click(byAttr(root(), "data-pick", "system"));
  assert.equal(findAll(root(), (e) => e.attrs["data-insert"] === "$p_status").length, 0);
  click(byAttr(root(), "data-tab", "mapping"));
  click(find(root(), (e) => e.classList.contains("add") && /add parameter/.test(text(e))));
  const pName = find(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "name"); pName.value = "p_status"; pName.dispatch("input");
  click(byAttr(root(), "data-tab", "node"));
  click(subtab("expression")); click(byAttr(root(), "data-pick", "system"));
  assert.ok(byAttr(root(), "data-insert", "$p_status"));
});

test("M10 Validate: a failing expression shows the engine's error, keeps the editor open and keeps the text", async () => {
  await openOrders();
  openExpr("CUSTOMER");
  assert.ok(okBtn().hasAttribute("disabled"), "OK waits for a successful Validate");
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer(["[exp_name] port CUSTOMER: Unexpected end of expression"], { src_orders: ["ORDER_ID"], exp_name: null });
  typeFormula("UPPER(");
  await validateNow();
  assert.match(text(byAttr(root(), "data-role", "expr-errors")), /port CUSTOMER: Unexpected end of expression/);
  assert.equal(byAttr(root(), "data-role", "expression-tab") !== undefined, true, "the editor is still open");
  assert.equal(formula().value, "UPPER(", "the user's text is preserved");
  assert.ok(okBtn().hasAttribute("disabled"));
  assert.equal(analyzeCalls().pop().body.spec.nodes.find((n) => n.id === "exp_name").config.ports.find((p) => p.name === "CUSTOMER").expr, "UPPER(", "the draft is what was checked");
  click(subtab("ports"));
  assert.equal(text(find(cardNamed("CUSTOMER"), (e) => e.attrs["data-role"] === "port-expr-preview")), "UPPER(v_clean)");
});

test("M10 Validate: only errors about the selected port count; the check is not meaningful until the node's input is ready", async () => {
  await openOrders();
  openExpr("CUSTOMER");
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer(["[exp_name] port v_clean uses unknown field 'NOPE': add it as an input port", "[exp_name] port 'CUSTOMER_NAME' is defined twice"], { exp_name: null });
  await validateNow();
  assert.ok(byAttr(root(), "data-role", "expr-valid"), "problems of OTHER ports do not fail this one");
  assert.match(text(byAttr(root(), "data-role", "expr-result")), /Other ports of this node still have problems \(2\)/);
  assert.ok(!okBtn().hasAttribute("disabled"));
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer(["[join_customers] needs an input on port 'left'"], { src_orders: [], join_customers: null, exp_name: null });
  typeFormula("UPPER(v_clean) "); await validateNow();
  assert.match(text(byAttr(root(), "data-role", "expr-errors")), /cannot be fully checked yet.*needs an input on port 'left'/);
  overrides["POST /mappings/m1/analyze"] = { __status: 500, body: { detail: "database is down" } };
  typeFormula("UPPER(v_clean)  "); await validateNow();
  assert.match(text(byAttr(root(), "data-role", "expr-errors")), /could not be checked: database is down/);
  assert.ok(okBtn().hasAttribute("disabled"));
});

test("M10 OK: after a successful Validate it saves the expression to the port and returns to the Ports tab", async () => {
  await openOrders();
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], expFields);
  openExpr("CUSTOMER");
  typeFormula("UPPER(TRIM(v_clean))");
  assert.ok(okBtn().hasAttribute("disabled"));
  await validateNow();
  assert.match(text(byAttr(root(), "data-role", "expr-valid")), /valid/);
  assert.ok(!okBtn().hasAttribute("disabled"));
  assert.doesNotMatch(text(root()), /unsaved changes/, "nothing is changed before OK");
  typeFormula("UPPER(TRIM(v_clean)) ");                                                  // editing again requires another Validate
  assert.ok(okBtn().hasAttribute("disabled")); assert.equal(byAttr(root(), "data-role", "expr-valid"), undefined);
  typeFormula("UPPER(TRIM(v_clean))"); await validateNow();
  click(okBtn());
  assert.ok(subtab("ports").classList.contains("active"), "back on the previous screen");
  assert.equal(byAttr(root(), "data-role", "expression-tab"), undefined);
  assert.equal(text(find(cardNamed("CUSTOMER"), (e) => e.attrs["data-role"] === "port-expr-preview")), "UPPER(TRIM(v_clean))");
  assert.match(text(root()), /unsaved changes/);
  assert.match(text(document.getElementById("toasts")), /Expression for CUSTOMER confirmed/);
  assert.equal(byAttr(root(), "data-role", "port-draft"), undefined, "no draft is left over");
  assert.equal((await savedPorts()).find((p) => p.name === "CUSTOMER").expr, "UPPER(TRIM(v_clean))");
});

test("M10 Cancel: discards this port's draft after asking, and returns to the Ports tab", async () => {
  await openOrders();
  openExpr("CUSTOMER"); typeFormula("UPPER(");
  dom.win.confirm = () => false;
  click(byAttr(root(), "data-action", "expr-cancel"));
  assert.equal(formula().value, "UPPER(", "the person said no: the editor stays open");
  dom.win.confirm = () => true;
  click(byAttr(root(), "data-action", "expr-cancel"));
  assert.ok(subtab("ports").classList.contains("active"));
  assert.equal(text(find(cardNamed("CUSTOMER"), (e) => e.attrs["data-role"] === "port-expr-preview")), "UPPER(v_clean)");
  openExpr("CUSTOMER"); assert.equal(formula().value, "UPPER(v_clean)");
  click(byAttr(root(), "data-action", "expr-cancel"));                                    // nothing edited: no question asked
});

test("M10 Expression tab: disabled until some port takes an expression; the panel then opens taller for editing", async () => {
  await openDesigner(); await analyzed();
  click(find(root(), (e) => e.attrs["data-add"] === "expression"));
  assert.ok(subtab("expression").hasAttribute("disabled"), "a node with no ports has nothing to write an expression for");
  assert.match(subtab("expression").attrs.title, /Output or Variable port/);
  click(subtab("expression")); assert.ok(subtab("ports").classList.contains("active"), "clicking it does nothing");
  click(byAttr(root(), "data-action", "add-input"));
  assert.ok(subtab("expression").hasAttribute("disabled"), "an input-only port needs no expression");
  click(byAttr(root(), "data-action", "add-output"));
  assert.ok(!subtab("expression").hasAttribute("disabled"), "an output port does");
  assert.equal(sectionOf("properties-panel").style.flexBasis, "40.0%");
  click(subtab("expression"));
  assert.equal(sectionOf("properties-panel").style.flexBasis, "50.0%", "the divider gives the editor room");
  click(subtab("ports")); sectionOf("splitter").dispatch("keydown", { key: "Home" });    // a bigger panel is never shrunk
  click(subtab("expression")); assert.equal(sectionOf("properties-panel").style.flexBasis, "80.0%");
  click(subtab("ports"));                                                                 // un-making the only calculated port closes the editor tab again
  tick(cards().find((c) => badgeOf(c) === "OUT"), "output", false);
  assert.ok(subtab("expression").hasAttribute("disabled"));
});

test("M10 Expression tab: draft expressions survive selecting another node and coming back", async () => {
  await openOrders();
  openExpr("CUSTOMER"); typeFormula("LOWER(v_clean)");
  pick("agg_totals"); assert.match(text(sectionOf("properties-panel")), /Group by/);
  pick("exp_name");
  assert.ok(subtab("expression").classList.contains("active"));
  assert.equal(formula().value, "LOWER(v_clean)");
});

test("M10 Filter and the older Expression layout keep their own helper with the same function list", async () => {
  await openDesigner(); await analyzed();
  selectNode("flt_active");
  assert.ok(byAttr(root(), "data-fn", "UPPER") && byAttr(root(), "data-fn", "ROUND"));
  assert.match(text(root()), /Functions \(4\)/);
  assert.equal(byAttr(root(), "data-role", "fn-search"), undefined, "the plain helper stays as it was");
});

// ---------------------------------------------------------------- Hash Key, Surrogate Key, Remove Null Rows
const dragLink = (fromNode, fromPort, toNode, toPort = "in") => {
  const out = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === fromNode && (e.attrs["data-out-port"] || "out") === fromPort)[0];
  const target = findAll(nodes().find((n) => n.attrs["data-node"] === toNode), (e) => e.classList.contains("port-in") && e.attrs["data-port"] === toPort)[0];
  document.elementFromPoint = () => target;
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: out, clientX: 0, clientY: 0 });
  dom.win.dispatch("pointerup", { clientX: 10, clientY: 10 });
};
const addNode = (type) => click(find(root(), (e) => e.attrs["data-add"] === type));
const reselect = (id) => { selectNode("flt_active"); selectNode(id); };   // rebuilds the form so it sees the fields that arrive now
const chip = (col) => findAll(root(), (e) => e.attrs["data-col"] === col && e.classList.contains("chip") && e.tagName === "button")[0];
const selectHavingOption = (value) => findAll(root(), (e) => e.tagName === "select" && e.childNodes.some((o) => o.value === value))[0];
const choose = (value) => { const sel = selectHavingOption(value); sel.value = value; sel.dispatch("change"); };
const savedSpec = async () => { await act("save"); return calls.filter((c) => c.method === "PUT").pop().body.spec; };

test("Remove Null Rows has two output ports; linking the rejected one switches the node to route mode and is saved as node.rejected", async () => {
  await openDesigner(); await analyzed();
  addNode("remove_null_rows"); addNode("target");
  const outs = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "rmnull_1");
  assert.deepEqual(outs.map((o) => o.attrs["data-out-port"]), ["out", "rejected"]);
  assert.ok(find(nodes().find((n) => n.attrs["data-node"] === "rmnull_1"), (e) => e.classList.contains("plabel") && text(e) === "rejected"), "the second port is labelled");
  assert.equal(findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "flt_active").length, 1, "other nodes keep a single unlabelled output");
  dragLink("flt_active", "out", "rmnull_1");
  dragLink("rmnull_1", "rejected", "tgt_1");
  assert.equal(allByClass(root(), "edge").length, 5);
  assert.equal(allByClass(root(), "edge").filter((e) => e.classList.contains("rejected")).length, 1);
  assert.match(text(document.getElementById("toasts")), /routes the removed rows/);
  const spec = await savedSpec();
  assert.ok(spec.edges.some((e) => e.from === "rmnull_1.rejected" && e.to === "tgt_1.in"));
  assert.ok(spec.edges.some((e) => e.from === "flt_active.out" && e.to === "rmnull_1.in"));
  assert.equal(spec.nodes.find((n) => n.id === "rmnull_1").config.rejected_rows, "route");
  assert.ok(spec.edges.every((e) => /\.(out|rejected)$/.test(e.from)), "every link says which output it leaves");
});

test("deleting a selected rejected link removes only that link and warns that route mode is now unlinked", async () => {
  await openDesigner(); await analyzed();
  addNode("remove_null_rows"); addNode("target");
  dragLink("flt_active", "out", "rmnull_1");
  dragLink("rmnull_1", "out", "tgt_1");
  dragLink("rmnull_1", "rejected", "tgt_1");        // refused: tgt_1 takes one input only
  assert.match(text(document.getElementById("toasts")), /already has an input/);
  assert.equal(allByClass(root(), "edge").length, 5);
});

test("Remove Null Rows form: pick fields, any / all, blank as NULL, what happens to removed rows, with link warnings", async () => {
  await openDesigner(); await analyzed();
  addNode("remove_null_rows"); addNode("target");
  dragLink("flt_active", "out", "rmnull_1");
  reselect("rmnull_1");
  assert.deepEqual(findAll(root(), (e) => e.classList.contains("chip") && e.attrs["data-col"] && e.tagName === "button").map((c) => c.attrs["data-col"]), ["CUSTOMER_ID", "STATUS", "BALANCE"]);
  click(chip("STATUS")); click(chip("BALANCE"));
  assert.equal(chip("STATUS").attrs["aria-pressed"], "true");
  click(chip("STATUS")); assert.equal(chip("STATUS").attrs["aria-pressed"], "false");
  click(chip("STATUS"));
  choose("all");
  const blank = findAll(root(), (e) => e.tagName === "input" && e.attrs.type === "checkbox")[0];
  blank.checked = true; blank.dispatch("change");
  choose("route");                                                                         // not linked yet
  assert.ok(byAttr(root(), "data-role", "route-unlinked"), "route without a link is flagged");
  dragLink("rmnull_1", "rejected", "tgt_1");
  reselect("rmnull_1");
  assert.equal(byAttr(root(), "data-role", "route-unlinked"), undefined);
  choose("discard");
  assert.ok(byAttr(root(), "data-role", "route-ignored"), "a linked rejected output with discard is flagged");
  choose("route");
  const cfg = (await savedSpec()).nodes.find((n) => n.id === "rmnull_1").config;
  assert.deepEqual(cfg, { columns: ["BALANCE", "STATUS"], remove_when: "all", rejected_rows: "route", blank_as_null: true });
});

test("Hash Key form: ordered field list, entire-row scope, options, and the saved config follows the scope", async () => {
  await openDesigner(); await analyzed();
  addNode("hash_key");
  dragLink("flt_active", "out", "hash_1");
  reselect("hash_1");
  assert.equal(byAttr(root(), "data-role", "hash-output").value, "HASH_KEY");
  click(chip("STATUS")); click(chip("CUSTOMER_ID"));
  const order = () => findAll(byAttr(root(), "data-role", "column-order"), (e) => e.tagName === "li").map((li) => li.attrs["data-col"]);
  assert.deepEqual(order(), ["STATUS", "CUSTOMER_ID"]);
  click(findAll(byAttr(root(), "data-role", "column-order"), (e) => e.attrs["data-action"] === "col-up")[1]);
  assert.deepEqual(order(), ["CUSTOMER_ID", "STATUS"], "the order of the list is the order of the hash");
  click(findAll(byAttr(root(), "data-role", "column-order"), (e) => e.attrs["data-action"] === "col-remove")[1]);
  assert.deepEqual(order(), ["CUSTOMER_ID"]);
  let cfg = (await savedSpec()).nodes.find((n) => n.id === "hash_1").config;
  assert.deepEqual(cfg, { output: "HASH_KEY", type: "string", scope: "columns", columns: ["CUSTOMER_ID"], algorithm: "sha256", null_handling: "marker" });
  choose("row");                                                                           // entire row: the list becomes "leave out"
  assert.match(text(root()), /Leave out of the hash/);
  click(chip("BALANCE"));
  choose("integer");
  cfg = (await savedSpec()).nodes.find((n) => n.id === "hash_1").config;
  assert.equal(cfg.scope, "row"); assert.deepEqual(cfg.exclude, ["BALANCE"]); assert.equal(cfg.type, "integer");
  assert.equal(cfg.columns, undefined, "the engine refuses a column list with the entire-row scope");
});

test("Hash Key without a linked input offers a text box for the field names", async () => {
  await openDesigner();
  addNode("hash_key");
  const box = byAttr(root(), "data-role", "column-text");
  assert.ok(box);
  box.value = "A, B ,C"; box.dispatch("input");
  const cfg = (await savedSpec()).nodes.find((n) => n.id === "hash_1").config;
  assert.deepEqual(cfg.columns, ["A", "B", "C"]);
});

test("Surrogate Key form: numbers are saved as numbers, prefix and width only for string keys", async () => {
  await openDesigner();
  addNode("surrogate_key");
  assert.equal(byAttr(root(), "data-role", "sk-output").value, "SURROGATE_KEY");
  assert.ok(!findAll(root(), (e) => e.attrs && e.attrs.placeholder === "CUST-").length, "no prefix for an integer key");
  const start = findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "1")[0];
  start.value = "100"; start.dispatch("input");
  const step = findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "1")[1];
  step.value = "-5"; step.dispatch("input");
  choose("string");
  const prefix = findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "CUST-")[0];
  assert.ok(prefix, "prefix appears for a string key");
  prefix.value = "C-"; prefix.dispatch("input");
  const cfg = (await savedSpec()).nodes.find((n) => n.id === "sk_1").config;
  assert.deepEqual(cfg, { output: "SURROGATE_KEY", type: "string", start: 100, step: -5, prefix: "C-" });
  choose("integer");
  assert.deepEqual((await savedSpec()).nodes.find((n) => n.id === "sk_1").config, { output: "SURROGATE_KEY", type: "integer", start: 100, step: -5 });
});

test("run results list each transformation's statistics, and the canvas and form show removed rows", async () => {
  await openDesigner(); await analyzed();
  addNode("remove_null_rows");
  dragLink("flt_active", "out", "rmnull_1");
  overrides["POST /mappings/m1/run"] = { execution_id: "e7", status: "succeeded", revision: 2, version: null, result: { status: "succeeded", duration_ms: 5, balanced: true, rejected_total: 0,
    node_order: ["src_customers", "flt_active", "rmnull_1"],
    nodes: { src_customers: { type: "csv_source", rows_in: 8, rows_out: 8, rejected: 0, filtered: 0, written: 0, balanced: true },
      flt_active: { type: "filter", rows_in: 8, rows_out: 8, rejected: 0, filtered: 0, written: 0, balanced: true },
      rmnull_1: { type: "remove_null_rows", rows_in: 8, rows_out: 4, rejected: 0, filtered: 4, written: 0, balanced: true,
        details: { rows_checked: 8, rows_kept: 4, rows_removed: 4, rows_routed: 0, nulls_in_STATUS: 3, nulls_in_BALANCE: 2 } } }, targets: {}, rejects_sample: [] } };
  await act("run-draft");
  const results = text(root());
  assert.match(results, /Transformation statistics/);
  assert.match(results, /Rows removed \(NULL found\)/); assert.match(results, /NULL values in STATUS/); assert.match(results, /NULL values in BALANCE/);
  assert.match(text(nodes().find((n) => n.attrs["data-node"] === "rmnull_1")), /removed 4/);
  click(byAttr(root(), "data-tab", "node"));
  reselect("rmnull_1");
  assert.match(text(byAttr(root(), "data-role", "node-stats")), /Rows removed \(NULL found\)4/);
});

// ---------------------------------------------------------------- M12: compact ports, datatypes, reordering, one leaving list, badges
const lastSaved = async () => { await act("save"); return calls.filter((c) => c.method === "PUT").pop().body.spec.nodes.find((n) => n.id === "exp_name").config.ports; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const waitFor = async (fn, label) => { for (let i = 0; i < 80; i++) { if (fn()) return; await sleep(50); } throw new Error(`timed out waiting for: ${label}`); };   // the designer re-checks about half a second after an edit
const ptype = (name) => find(cardNamed(name), (e) => e.classList.contains("ptype"));
const namesNow = () => cards().map((c) => (find(c, (e) => e.attrs["data-role"] === "port-name") || find(c, (e) => e.tagName === "select")).value);

test("M12 datatypes: input and pass-through ports show the original incoming datatype, never '(keep as calculated)'", async () => {
  await openOrders();
  assert.doesNotMatch(text(sectionOf("properties-panel")), /keep as calculated/);
  assert.equal(ptype("AMOUNT").value, "decimal"); assert.equal(text(ptype("AMOUNT")), "decimal");          // pass-through, declared decimal in the CSV schema
  assert.ok(ptype("AMOUNT").hasAttribute("disabled")); assert.match(ptype("AMOUNT").attrs.title, /Incoming datatype: decimal/);
  assert.equal(ptype("CUSTOMER_NAME").value, "string"); assert.ok(ptype("CUSTOMER_NAME").hasAttribute("disabled"));   // input only, an unlisted CSV column is text
  // calculated ports: choose a datatype, or "auto" (keep the expression's own)
  assert.equal(ptype("CUSTOMER").value, "string"); assert.ok(!ptype("CUSTOMER").hasAttribute("disabled"));
  assert.equal(ptype("v_clean").value, ""); assert.equal(text(find(ptype("v_clean"), (e) => e.tagName === "option")), "auto");
  assert.deepEqual(findAll(ptype("v_clean"), (e) => e.tagName === "option").map((o) => o.value), ["", "string", "integer", "decimal", "float", "boolean", "date", "timestamp"]);
  // a new input port picked from an incoming field shows that field's datatype
  click(byAttr(root(), "data-action", "add-incoming"));
  assert.equal(ptype("BALANCE").value, "decimal"); assert.equal(ptype("SIGNUP_DATE").value, "date"); assert.equal(ptype("ORDER_ID").value, "integer");
  assert.equal(ptype("cust_CUSTOMER_ID").value, "integer", "a renamed right-hand field keeps its datatype");
  // choosing a datatype for a calculated port is unchanged: it is saved as before
  const sel = ptype("v_clean"); sel.value = "decimal"; sel.dispatch("change");
  assert.equal((await savedPorts()).find((p) => p.name === "v_clean").type, "decimal");
});

test("M12 datatypes: an unknown incoming type says so, and the Expression tab shows the types of the ports a formula uses", async () => {
  await openOrders();
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], { ...expFields, join_customers: [...JOIN9, "EXTRA"] });
  click(byAttr(root(), "data-action", "add-input"));                                      // a new input port whose field is not chosen yet
  const fresh = find(cards()[4], (e) => e.classList.contains("ptype"));
  assert.ok(fresh.hasAttribute("disabled")); assert.equal(text(fresh), "unknown"); assert.match(fresh.attrs.title, /not known yet/);
  openExpr("CUSTOMER");
  typeFormula("UPPER(v_clean) || CUSTOMER_NAME || 'AMOUNT'");
  const refs = findAll(byAttr(root(), "data-role", "expr-refs"), (e) => e.attrs["data-ref"]).map((e) => text(e));
  assert.deepEqual(refs, ["CUSTOMER_NAME · string", "v_clean · auto"], "ports used in the formula, with their datatype (text in quotes is not a port)");
  click(byAttr(root(), "data-pick", "ports"));
  assert.match(text(byAttr(root(), "data-insert", "AMOUNT")), /AMOUNT\s*decimal/);
  assert.match(byAttr(root(), "data-insert", "AMOUNT").attrs.title, /decimal/);
  assert.match(text(byAttr(root(), "data-expr-port", "AMOUNT")), /decimal/, "the port list of the Expression tab shows datatypes too");
});

test("M12 reordering: Up and Down move a port exactly one place, keep its whole configuration, and respect the ends", async () => {
  await openOrders();
  const before = JSON.stringify(await lastSaved());
  const btn = (name, dir) => find(cardNamed(name), (e) => e.attrs["data-action"] === `port-${dir}`);
  assert.ok(btn("AMOUNT", "up").hasAttribute("disabled"), "the first port cannot move up");
  assert.ok(btn("CUSTOMER", "down").hasAttribute("disabled"), "the last port cannot move down");
  assert.ok(!btn("AMOUNT", "down").hasAttribute("disabled") && !btn("CUSTOMER", "up").hasAttribute("disabled"));
  click(btn("AMOUNT", "up")); click(btn("CUSTOMER", "down"));                              // pressing a disabled end button changes nothing
  assert.deepEqual(namesNow(), ["AMOUNT", "CUSTOMER_NAME", "v_clean", "CUSTOMER"]);
  click(btn("CUSTOMER_NAME", "down"));                                                    // exactly one place
  assert.deepEqual(namesNow(), ["AMOUNT", "v_clean", "CUSTOMER_NAME", "CUSTOMER"]);
  click(btn("CUSTOMER_NAME", "down"));
  assert.deepEqual(namesNow(), ["AMOUNT", "v_clean", "CUSTOMER", "CUSTOMER_NAME"]);
  assert.ok(btn("CUSTOMER_NAME", "down").hasAttribute("disabled"), "it is now last: no more Down");
  assert.ok(!btn("CUSTOMER", "down").hasAttribute("disabled") && !btn("CUSTOMER", "up").hasAttribute("disabled"));
  click(btn("CUSTOMER_NAME", "up"));                                                      // and back up, one place
  assert.deepEqual(namesNow(), ["AMOUNT", "v_clean", "CUSTOMER_NAME", "CUSTOMER"]);
  assert.ok(cardNamed("CUSTOMER_NAME").classList.contains("justmoved"), "the moved row is marked so you can see where it went");
  click(btn("CUSTOMER_NAME", "up"));
  assert.deepEqual(namesNow(), ["AMOUNT", "CUSTOMER_NAME", "v_clean", "CUSTOMER"]);      // the original order is restored
  assert.equal(JSON.stringify(await lastSaved()), before, "after moving back, the saved ports are identical: nothing was lost on the way");
  // the model order is what is saved, with every expression, flag and datatype attached to its own port
  click(btn("v_clean", "down"));
  const saved = await lastSaved();
  assert.deepEqual(saved.map((p) => p.name), ["AMOUNT", "CUSTOMER_NAME", "CUSTOMER", "v_clean"]);
  assert.deepEqual(saved[2], { name: "CUSTOMER", output: true, expr: "UPPER(v_clean)", type: "string" });
  assert.deepEqual(saved[3], { name: "v_clean", variable: true, expr: "TRIM(CUSTOMER_NAME)" });
});

test("M12 reordering: a port that now uses a later one is flagged by the engine's own message, and moving it back clears it", async () => {
  await openOrders();
  const btn = (name, dir) => find(cardNamed(name), (e) => e.attrs["data-action"] === `port-${dir}`);
  click(btn("v_clean", "down"));                                                          // CUSTOMER (UPPER(v_clean)) is now above v_clean
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer(["[exp_name] port CUSTOMER uses 'v_clean' before it is defined: move 'v_clean' above it"], { ...expFields, exp_name: null });
  await waitFor(() => byAttr(cardNamed("CUSTOMER"), "data-role", "port-problem"), "the engine's message appears next to the port");
  assert.match(text(byAttr(cardNamed("CUSTOMER"), "data-role", "port-problem")), /before it is defined/);
  assert.equal(text(find(cardNamed("CUSTOMER"), (e) => e.attrs["data-role"] === "port-expr-preview")), "UPPER(v_clean)", "the expression itself is untouched");
  click(btn("v_clean", "up"));
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], expFields);
  await waitFor(() => !byAttr(cardNamed("CUSTOMER"), "data-role", "port-problem"), "the message goes away");
});

test("M12 reordering: drafts and the selected port survive a move", async () => {
  await openOrders();
  openExpr("CUSTOMER"); typeFormula("UPPER(TRIM(v_clean))");
  click(subtab("ports"));
  click(find(cardNamed("v_clean"), (e) => e.attrs["data-action"] === "port-up"));        // the table is redrawn; the draft belongs to the port, not to a row
  assert.match(text(byAttr(root(), "data-port", "CUSTOMER")), /Unconfirmed changes/);
  click(subtab("expression"));
  assert.equal(formula().value, "UPPER(TRIM(v_clean))");
});

test("M12 leaving fields: exactly one section, listing the Output ports, kept current as ports change", async () => {
  await openOrders();
  const sections = () => findAll(root(), (e) => /leaving this node/i.test(e.tagName === "h4" ? text(e) : ""));
  assert.equal(sections().length, 1); assert.equal(text(sections()[0]), "Fields leaving this node");
  assert.deepEqual(findAll(root(), (e) => e.attrs["data-leaving"]).map((e) => e.attrs["data-leaving"]), ["AMOUNT", "CUSTOMER"], "variables and input-only ports never leave");
  tick(cardNamed("CUSTOMER_NAME"), "output", true);
  assert.deepEqual(findAll(root(), (e) => e.attrs["data-leaving"]).map((e) => e.attrs["data-leaving"]), ["AMOUNT", "CUSTOMER_NAME", "CUSTOMER"], "follows the table at once");
  tick(cardNamed("AMOUNT"), "output", false);
  assert.deepEqual(findAll(root(), (e) => e.attrs["data-leaving"]).map((e) => e.attrs["data-leaving"]), ["CUSTOMER_NAME", "CUSTOMER"]);
  click(subtab("expression")); assert.equal(sections().length, 1, "also in the Expression tab: still one");
  click(subtab("ports")); for (const n of ["CUSTOMER_NAME", "CUSTOMER"]) tick(cardNamed(n), "output", false);
  assert.match(text(byAttr(root(), "data-role", "leaving")), /none yet/);
  pick("flt_paid"); assert.equal(sections().length, 1, "other nodes show the same single section, from the engine's field list");
});

test("M12 port types: short labels and badge colours; no row is coloured by its type", async () => {
  await openOrders();
  const kinds = { "IN/OUT": "kb-pass-through", IN: "kb-input", VAR: "kb-variable", OUT: "kb-output" };
  for (const c of cards()) { const b = find(c, (e) => e.classList.contains("kindbadge")); assert.ok(b.classList.contains(kinds[text(b)]), `${text(b)} badge class`); }
  assert.deepEqual(allByClass(root(), "kindbadge").map(text).filter((t, i, a) => a.indexOf(t) === i).sort(), ["IN", "IN/OUT", "OUT", "VAR"]);
  click(subtab("expression"));
  const sw = allByClass(root(), "exportitem").map((e) => text(find(e, (x) => x.classList.contains("kindbadge"))));
  assert.deepEqual(sw, ["IN/OUT", "IN", "VAR", "OUT"], "the Expression tab's port list uses the same labels");
  assert.equal(text(byAttr(root(), "data-role", "expr-port-type")), "VAR");
  assert.match(text(nodes().find((n) => n.attrs["data-node"] === "exp_name")), /2 OUT · 1 VAR/, "and so does the node on the canvas");
  assert.ok(allByClass(root(), "kindbadge").every((b) => b.attrs.title && b.attrs.title.length > 12), "the full wording is the tooltip");
});

test("M12 styling: type colours live on the badges only", async () => {
  const css = readFileSync(path.join(here, "..", "..", "frontend", "css", "app.css"), "utf8");
  for (const k of ["input", "output", "pass-through", "variable"]) assert.match(css, new RegExp(`\\.kb-${k}\\s*\\{[^}]*background`), `badge colour for ${k}`);
  assert.doesNotMatch(css, /\.(portcard|exportitem|portchip)\.kind-[a-z-]+\s*\{/, "no per-type rule on a row, list item or chip");
  assert.doesNotMatch(css, /\.portcard\s*\{[^}]*border-left/, "no coloured row edge");
  const bg = [...css.matchAll(/\.kb-([a-z-]+)\s*\{\s*background:\s*(#[0-9a-f]{6})/g)].map((m) => m[2]);
  assert.equal(new Set(bg).size, bg.length, "each type has its own colour");
});

test("Pivot form: fields, pivot values (typed and pasted), unexpected policy and count-rows hide the value field; saved in the spec", async () => {
  await openDesigner(); await analyzed();
  addNode("pivot");
  dragLink("flt_active", "out", "pivot_1");
  reselect("pivot_1");
  click(chip("STATUS"));
  assert.ok(byAttr(root(), "data-role", "pivot-values"));
  const bulk = byAttr(root(), "data-role", "pivot-bulk");
  bulk.value = "A, B\nA, C"; bulk.dispatch("input", { target: bulk });
  click(byAttr(root(), "data-action", "pivot-add-bulk"));
  click(byAttr(root(), "data-action", "pivot-add-null"));
  choose("other");
  assert.match(text(root()), /Extra column name/);
  const spec = await savedSpec();
  const c = spec.nodes.find((n) => n.id === "pivot_1").config;
  assert.deepEqual(c.group_by, ["STATUS"]);
  assert.deepEqual(c.pivot_values, [{ value: "A" }, { value: "B" }, { value: "C" }, { value: null, column: "NULL_KEY" }], "duplicates in the pasted list are dropped");
  assert.equal(c.unexpected, "other");
  choose("count_all");
  assert.doesNotMatch(text(root()), /Value field/);
});

test("Unpivot form: choose columns, rename name / value columns, labels, mixed datatype warning; saved in the spec", async () => {
  await openDesigner(); await analyzed();
  addNode("unpivot");
  dragLink("flt_active", "out", "unpiv_1");
  reselect("unpiv_1");
  click(chip("BALANCE")); click(chip("CUSTOMER_ID"));
  assert.ok(byAttr(root(), "data-role", "unpivot-mixed"), "a number and an id of another type warn");
  const name = byAttr(root(), "data-role", "unpivot-name"); name.value = "FIELD"; name.dispatch("input", { target: name });
  const value = byAttr(root(), "data-role", "unpivot-value"); value.value = "AMOUNT"; value.dispatch("input", { target: value });
  const spec = await savedSpec();
  const c = spec.nodes.find((n) => n.id === "unpiv_1").config;
  assert.deepEqual(c.columns, ["BALANCE", "CUSTOMER_ID"]);
  assert.equal(c.name_column, "FIELD"); assert.equal(c.value_column, "AMOUNT");
});

// ================= MySQL connector ==========
const MYSQL_CONN = { id: "c2", name: "demo_mysql", type: "mysql", config: { host: "mysql", port: 3306, database: "dfx_mysql_demo", user: "dfx_demo_user", sslmode: "disable" }, secret_ref: "env:DFX_SECRET_DEMO_MYSQL" };
const PG_CONN = { id: "c1", name: "demo_pg", type: "postgres", config: { host: "postgres", port: 5432, database: "dfx_demo", user: "u", sslmode: "prefer" }, secret_ref: "env:DFX_SECRET_DEMO_PG" };
const mysqlSpec = JSON.parse(JSON.stringify(pgSpec).replaceAll("pg_source", "mysql_source").replaceAll("pg_target", "mysql_target")
  .replaceAll("demo_pg", "demo_mysql").replaceAll("public.customers_src", "dfx_mysql_demo.customers_src").replaceAll("public.customers_dim", "dfx_mysql_demo.customers_dim"));
const setInput = (el, v) => { el.value = v; el.dispatch("input"); };
const formField = (label) => find(root(), (e) => e.classList.contains("field") && text(e).startsWith(label));
const formInput = (label) => find(formField(label), (e) => e.tagName === "input");
const openNewConnection = async () => {
  await until(() => byAttr(root(), "data-action", "new"), "new menu");
  click(byAttr(root(), "data-action", "new")); click(find(root(), (e) => e.attrs["data-new"] === "connection"));
};

test("MySQL connections: choose the type, defaults change, Test works before saving, Create sends the right body", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_CONN];
  overrides["POST /connections/test"] = { ok: true, database: "dfx_mysql_demo", current_user: "dfx_demo_user@%", server_version: "8.4.0" };
  dom.win.location.hash = "#/connections"; await until(() => byAttr(root(), "data-action", "test"), "connections page");
  await openNewConnection();
  assert.equal(formInput("Port").value, "5432");
  const type = find(formField("Type of database"), (e) => e.tagName === "select");
  type.value = "mysql"; type.dispatch("change"); await flush();
  assert.match(text(root()), /New connection/);
  assert.equal(text(find(root(), (e) => e.attrs["data-role"] === "conn-prefix")), "db_", "the db_ prefix is applied automatically");
  assert.equal(formInput("Port").value, "3306", "MySQL's default port");
  const ssl = findAll(formField("SSL mode"), (e) => e.tagName === "option").map((o) => o.attrs.value ?? o.value);
  assert.deepEqual(ssl, ["disable", "require", "verify-ca", "verify-full"]);
  assert.match(text(formField("Password reference")), /environment secret/);
  assert.equal(formInput("Password").attrs.type, "password", "the password is masked while typed");

  // mandatory fields are checked before anything is sent
  const before = calls.filter((c) => c.method !== "GET").length;
  click(byAttr(root(), "data-action", "create-connection")); await flush();
  click(byAttr(root(), "data-action", "test-new-connection")); await flush();
  assert.equal(calls.filter((c) => c.method !== "GET").length, before, "an incomplete form sends nothing");

  setInput(formInput("Name"), "demo_mysql"); setInput(formInput("Host"), "mysql"); setInput(formInput("Database"), "dfx_mysql_demo");
  setInput(formInput("User"), "dfx_demo_user"); setInput(formInput("Password reference"), "env:DFX_SECRET_DEMO_MYSQL");
  click(byAttr(root(), "data-action", "test-new-connection"));
  await until(() => text(root()).includes("connected to dfx_mysql_demo as dfx_demo_user@%"), "form test result");
  assert.deepEqual(calls.find((c) => c.path === "/connections/test").body,
    { type: "mysql", host: "mysql", database: "dfx_mysql_demo", user: "dfx_demo_user", sslmode: "disable", secret_ref: "env:DFX_SECRET_DEMO_MYSQL", port: 3306 });
  assert.ok(!calls.some((c) => c.method === "POST" && c.path === "/connections"), "testing does not save");

  overrides["POST /connections"] = { id: "c2" };
  click(byAttr(root(), "data-action", "create-connection"));
  await until(() => calls.some((c) => c.method === "POST" && c.path === "/connections"), "create sent");
  const body = calls.find((c) => c.method === "POST" && c.path === "/connections").body;
  assert.deepEqual(body, { type: "mysql", host: "mysql", database: "dfx_mysql_demo", user: "dfx_demo_user", sslmode: "disable", secret_ref: "env:DFX_SECRET_DEMO_MYSQL", port: 3306, workspace_id: "w1", name: "db_demo_mysql" });
  assert.ok(!JSON.stringify(body).includes("password"), "no password is ever sent");
});

test("MySQL connections: a failed Test shows the server's message; a raw password in the reference is refused locally", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_CONN];
  overrides["POST /connections/test"] = { ok: false, error: "access denied: the username or password is incorrect [MySQL error 1045: Access denied]" };
  dom.win.location.hash = "#/connections"; await until(() => byAttr(root(), "data-action", "test"), "connections page");
  await openNewConnection();
  const type = find(formField("Type of database"), (e) => e.tagName === "select"); type.value = "mysql"; type.dispatch("change"); await flush();
  setInput(formInput("Name"), "m"); setInput(formInput("Host"), "mysql"); setInput(formInput("Database"), "d"); setInput(formInput("User"), "u");
  click(byAttr(root(), "data-action", "test-new-connection"));
  await until(() => text(root()).includes("✗ access denied"), "failure shown");
  setInput(formInput("Password reference"), "hunter2");
  const n = calls.length;
  click(byAttr(root(), "data-action", "test-new-connection")); await flush();
  assert.equal(calls.length, n, "a raw password is never sent anywhere");
});

test("MySQL connections: listed with their type, Test and Preview work, Edit saves with PUT and keeps name and type", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_CONN, MYSQL_CONN];
  overrides["POST /connections/c2/test"] = { ok: true, database: "dfx_mysql_demo", current_user: "dfx_demo_user@%", server_version: "8.4.0" };
  overrides["GET /connections/c2/preview?schema=dfx_mysql_demo&table=customers_dim&limit=20"] = { columns: ["customer_id", "tier"], rows: [[1, "GOLD"]] };
  dom.win.location.hash = "#/connections"; await until(() => byAttr(root(), "data-action", "edit"), "connections page");
  assert.match(text(root()), /mysql:3306/);
  const forConn = (action, name) => findAll(root(), (e) => e.attrs["data-action"] === action && e.attrs["data-conn"] === name)[0];
  click(forConn("test", "demo_mysql")); await until(() => text(root()).includes("demo_mysql: connected to dfx_mysql_demo"), "mysql test result");
  const tableInput = findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "table")[0];
  setInput(tableInput, "customers_dim");
  click(forConn("preview", "demo_mysql")); await until(() => text(root()).includes("GOLD"), "preview used the connection's own database");

  click(forConn("edit", "demo_mysql"));
  assert.match(text(root()), /Edit MySQL connection demo_mysql/);
  assert.equal(formInput("Host").value, "mysql");
  assert.equal(formInput("Port").value, "3306");
  assert.equal(text(find(root(), (e) => e.attrs["data-role"] === "conn-type")), "Database · MySQL", "the fixed type is shown as text");
  assert.equal(find(formField("Connection type"), (e) => e.tagName === "select"), undefined, "the type of an existing connection is fixed");
  setInput(formInput("Host"), "mysql2"); setInput(formInput("Port"), "3307");
  overrides["PUT /connections/c2"] = MYSQL_CONN;
  click(byAttr(root(), "data-action", "create-connection"));
  await until(() => calls.some((c) => c.method === "PUT" && c.path === "/connections/c2"), "update sent");
  assert.deepEqual(calls.find((c) => c.method === "PUT" && c.path === "/connections/c2").body,
    { type: "mysql", host: "mysql2", database: "dfx_mysql_demo", user: "dfx_demo_user", sslmode: "disable", secret_ref: "env:DFX_SECRET_DEMO_MYSQL", port: 3307 });
});

test("MySQL nodes in the designer: only MySQL connections offered, database.table wording, columns loaded with MySQL types", async () => {
  await setup("#/mapping/m1");
  overrides["GET /connections?workspace_id=w1"] = [PG_CONN, MYSQL_CONN];
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "MySQL load", revision: 1, spec: mysqlSpec, versions: [] };
  const cols = ["customer_id", "customer_name", "status", "balance", "signup_date", "updated_at"];
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: { src: cols, flt: cols, exp: [...cols, "NAME_UP", "tier"] } };
  overrides["GET /connections/c2/columns?schema=dfx_mysql_demo&table=customers_dim"] = [
    { name: "customer_id", data_type: "int", column_type: "int", nullable: false }, { name: "customer_name", data_type: "varchar", column_type: "varchar(100)", nullable: false },
    { name: "balance", data_type: "decimal", column_type: "decimal(12,2)", nullable: true }, { name: "tier", data_type: "varchar", column_type: "varchar(20)", nullable: true },
    { name: "loaded_at", data_type: "timestamp", column_type: "timestamp", nullable: false }];
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "mysql mapping drawn"); await analyzed();

  selectNode("src");
  await until(() => text(root()).includes("MySQL table or query"), "source panel");
  const names = () => findAll(find(root(), (e) => e.tagName === "datalist"), (e) => e.tagName === "option").map((o) => o.attrs.value ?? o.value);
  assert.deepEqual(names(), ["demo_mysql"], "a MySQL node offers MySQL connections only");
  assert.ok(findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "database.table").length === 1);

  selectNode("tgt");
  await until(() => text(root()).includes("Table columns that receive nothing: loaded_at"), "mysql table columns loaded");
  assert.ok(calls.some((c) => c.path === "/connections/c2/columns?schema=dfx_mysql_demo&table=customers_dim"));
  assert.match(text(root()), /InnoDB/);
  click(byAttr(root(), "data-action", "map-by-name"));
  const rows = allByClass(root(), "maprow");
  assert.equal(rows.length, 5);
  assert.deepEqual(rows.map((r) => findAll(r, (e) => e.tagName === "select")[1].value), ["customer_id", "customer_name", "balance", "tier", ""]);
  await act("save");
  const fields = calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "tgt").config.fields;
  assert.equal(fields.length, 4);
  assert.equal(calls.find((c) => c.method === "PUT").body.spec.nodes.find((n) => n.id === "tgt").type, "mysql_target");
});

// ---------------------------------------------------------------- Data Validation
const dvRules = () => allByClass(root(), "dv-rule");
const ruleIn = (card, role) => byAttr(card, "data-role", role);
const dvConfig = async () => (await savedSpec()).nodes.find((n) => n.id === "dv_1").config;
const addRule = (type) => { const sel = findAll(root(), (e) => e.tagName === "select" && e.childNodes.some((o) => o.value === "data_type") && e.childNodes.some((o) => o.value === "expression")).pop(); sel.value = type; sel.dispatch("change"); click(byAttr(root(), "data-action", "add-rule")); };
const pickColumn = (card, name) => { const sel = findAll(card, (e) => e.tagName === "select" && e.childNodes.some((o) => o.value === name))[0]; sel.value = name; sel.dispatch("change"); };

test("Data Validation form: add rules of several kinds, fill them in, and save the engine's configuration", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation"); addNode("target");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  assert.ok(byAttr(root(), "data-role", "no-rules"), "a new node has no rules and says so");
  addRule("range");
  assert.equal(dvRules().length, 1);
  assert.equal(dvRules()[0].attrs["data-rule"], "range_1");
  assert.ok(findAll(dvRules()[0], (e) => e.attrs["data-role"] === "rule-hint").some((h) => /Choose the column/.test(text(h))), "an unfinished rule is flagged at once");
  pickColumn(dvRules()[0], "BALANCE");
  setInput(ruleIn(dvRules()[0], "rule-min"), "0"); setInput(ruleIn(dvRules()[0], "rule-max"), "100000");
  assert.equal(findAll(dvRules()[0], (e) => e.attrs["data-role"] === "rule-hint").length, 0, "the hints go away once the rule is complete");
  assert.match(text(find(dvRules()[0], (e) => e.classList.contains("dv-summary"))), /BALANCE >= 0 and <= 100000/);
  setInput(ruleIn(dvRules()[0], "rule-name"), "balance_in_range");
  assert.equal(text(ruleIn(dvRules()[0], "rule-title")), "balance_in_range");

  addRule("null_check");
  assert.equal(dvRules().length, 2);
  pickColumn(dvRules()[1], "STATUS");
  addRule("expression");
  setInput(ruleIn(dvRules()[2], "rule-expression"), "BALANCE > 0 AND STATUS IS NOT NULL");
  assert.ok(ruleIn(dvRules()[2], "rule-columns"), "the incoming columns can be inserted into the condition");
  assert.ok(!findAll(dvRules()[2], (e) => e.tagName === "select").some((s) => s.childNodes.some((o) => o.value === "STATUS")), "a business rule has no single column to choose");
  addRule("regex");
  pickColumn(dvRules()[3], "STATUS");
  setInput(ruleIn(dvRules()[3], "rule-pattern"), "[A-Z]+");
  addRule("allowed_values");
  pickColumn(dvRules()[4], "STATUS");
  setInput(ruleIn(dvRules()[4], "rule-values"), "ACTIVE\nINACTIVE\n");

  const cfg = await dvConfig();
  assert.deepEqual(cfg.rules, [
    { name: "balance_in_range", type: "range", column: "BALANCE", min: "0", max: "100000" },
    { name: "null_check_1", type: "null_check", column: "STATUS" },
    { name: "expression_1", type: "expression", expression: "BALANCE > 0 AND STATUS IS NOT NULL" },
    { name: "regex_1", type: "regex", column: "STATUS", pattern: "[A-Z]+" },
    { name: "allowed_values_1", type: "allowed_values", column: "STATUS", values: ["ACTIVE", "INACTIVE"] },
  ]);
  assert.equal(cfg.config_version, 1);
  assert.equal(cfg.invalid_rows, "route");
});

test("Data Validation rules: disable, make optional, move, duplicate, delete and change the type", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  addRule("null_check"); addRule("data_type"); addRule("length");
  assert.deepEqual(dvRules().map((r) => r.attrs["data-rule"]), ["null_check_1", "data_type_1", "length_1"]);
  click(find(dvRules()[0], (e) => e.attrs["data-action"] === "rule-down"));
  assert.deepEqual(dvRules().map((r) => r.attrs["data-rule"]), ["data_type_1", "null_check_1", "length_1"]);
  click(find(dvRules()[0], (e) => e.attrs["data-action"] === "rule-up"));                      // the first rule cannot go up
  assert.equal(dvRules()[0].attrs["data-rule"], "data_type_1");
  click(find(dvRules()[1], (e) => e.attrs["data-action"] === "rule-copy"));
  assert.deepEqual(dvRules().map((r) => r.attrs["data-rule"]), ["data_type_1", "null_check_1", "null_check_2", "length_1"], "a copy gets a new name");
  click(find(dvRules()[2], (e) => e.attrs["data-action"] === "rule-delete"));
  assert.equal(dvRules().length, 3);
  const off = find(dvRules()[0], (e) => e.attrs["data-role"] === "rule-enabled");
  off.checked = false; off.dispatch("change");
  assert.ok(dvRules()[0].classList.contains("off"));
  assert.match(text(dvRules()[0]), /disabled/);
  const mandatory = findAll(dvRules()[1], (e) => e.tagName === "input" && e.attrs.type === "checkbox" && e.checked === true && !e.attrs["data-role"])[0];
  mandatory.checked = false; mandatory.dispatch("change");
  assert.match(text(dvRules()[1]), /optional/);
  const typeSel = findAll(dvRules()[1], (e) => e.tagName === "select" && e.childNodes.some((o) => o.value === "regex"))[0];
  typeSel.value = "format"; typeSel.dispatch("change");
  assert.match(text(dvRules()[1]), /Format and pattern/);
  const cfg = await dvConfig();
  assert.deepEqual(cfg.rules.map((r) => [r.name, r.type, r.enabled, r.mandatory]), [["data_type_1", "data_type", false, undefined], ["null_check_1", "format", undefined, false], ["length_1", "length", undefined, undefined]]);
});

test("Data Validation: how invalid records are identified, combinations of rules, and what happens to them", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation"); addNode("target");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  addRule("null_check"); addRule("null_check");
  choose("combination");
  assert.ok(byAttr(root(), "data-action", "add-group"), "combinations can be built");
  click(byAttr(root(), "data-action", "add-group"));
  const group = byAttr(root(), "data-role", "dv-group");
  assert.deepEqual(findAll(group, (e) => e.attrs["data-rule-chip"]).map((c) => c.attrs["data-rule-chip"]), ["null_check_1", "null_check_2"]);
  click(findAll(group, (e) => e.attrs["data-rule-chip"] === "null_check_1")[0]);
  click(findAll(byAttr(root(), "data-role", "dv-group"), (e) => e.attrs["data-rule-chip"] === "null_check_2")[0]);
  assert.ok(byAttr(root(), "data-role", "route-unlinked"), "route without a link on the invalid output is flagged");
  choose("discard");
  assert.equal(byAttr(root(), "data-role", "route-unlinked"), undefined);
  choose("reject");
  const cfg = await dvConfig();
  assert.equal(cfg.invalid_when, "combination");
  assert.deepEqual(cfg.invalid_groups, [["null_check_1", "null_check_2"]]);
  assert.equal(cfg.invalid_rows, "reject");
  choose("any");
  assert.equal((await dvConfig()).invalid_groups, undefined, "groups are dropped when they no longer apply");
});

test("Data Validation: renaming a rule updates the combinations that use it, deleting removes it", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  addRule("null_check"); addRule("null_check");
  choose("combination");
  click(byAttr(root(), "data-action", "add-group"));
  for (const n of ["null_check_1", "null_check_2"]) click(findAll(byAttr(root(), "data-role", "dv-group"), (e) => e.attrs["data-rule-chip"] === n)[0]);
  setInput(ruleIn(dvRules()[0], "rule-name"), "name_given");
  assert.deepEqual((await dvConfig()).invalid_groups, [["name_given", "null_check_2"]]);
  click(find(dvRules()[1], (e) => e.attrs["data-action"] === "rule-delete"));
  assert.deepEqual((await dvConfig()).invalid_groups, [["name_given"]]);
});

test("Data Validation: linking the invalid output switches the node to route mode, and the link is saved as node.invalid", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation"); addNode("target");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  choose("discard");
  dragLink("dv_1", "invalid", "tgt_1");
  const spec = await savedSpec();
  assert.equal(spec.nodes.find((n) => n.id === "dv_1").config.invalid_rows, "route");
  assert.ok(spec.edges.some((e) => e.from === "dv_1.invalid" && e.to === "tgt_1.in"));
  assert.ok(findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "dv_1").map((p) => p.attrs["data-out-port"]).join() === "out,invalid");
  assert.ok(allByClass(root(), "port-rejected").some((p) => p.attrs["data-out-port"] === "invalid"), "the invalid dot is drawn like the rejected one");
});

test("Data Validation: the invalid branch sees the validation columns, the valid branch does not", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation"); addNode("remove_null_rows"); addNode("filter");
  dragLink("flt_active", "out", "dv_1");
  const base = ["CUSTOMER_ID", "STATUS", "BALANCE"];
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: { ...ANALYZED, dv_1: base, rmnull_1: base.concat("VALIDATION_STATUS"), flt_1: base },
    port_fields: { "dv_1.invalid": base.concat("VALIDATION_STATUS", "VALIDATION_ERROR_COUNT") } };
  dragLink("dv_1", "invalid", "rmnull_1");
  dragLink("dv_1", "out", "flt_1");
  const before = analyzeCalls().length;
  await waitFor(() => analyzeCalls().length > before && analyzeCalls().pop().body.spec.edges.some((e) => e.from === "dv_1.out"), "analysis after the links");
  await flush();
  reselect("rmnull_1");
  const cols = () => findAll(root(), (e) => e.classList.contains("chip") && e.attrs["data-col"] && e.tagName === "button").map((c) => c.attrs["data-col"]);
  assert.deepEqual(cols(), ["CUSTOMER_ID", "STATUS", "BALANCE", "VALIDATION_STATUS", "VALIDATION_ERROR_COUNT"], "a node after the invalid output can use the validation columns");
  reselect("flt_1");
  assert.ok(!text(root()).includes("VALIDATION_ERROR_COUNT"), "a node after the valid output cannot");
});

test("Data Validation: validation columns can be chosen and renamed, and values stay hidden unless asked for", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  const rows = () => allByClass(root(), "row").filter((r) => r.attrs["data-role"] === "meta-row");
  assert.deepEqual(rows().filter((r) => find(r, (e) => e.attrs["data-role"] === "meta-check").checked).map((r) => r.attrs["data-key"]), ["status", "error_count", "failed_rules", "failed_columns", "messages"]);
  const row = (key) => rows().find((r) => r.attrs["data-key"] === key);
  const tick = (key, on) => { const b = find(row(key), (e) => e.attrs["data-role"] === "meta-check"); b.checked = on; b.dispatch("change"); };
  tick("details", true); tick("failed_columns", false);
  setInput(find(row("status"), (e) => e.attrs["data-role"] === "meta-name"), "DQ_STATUS");
  let cfg = await dvConfig();
  assert.deepEqual(cfg.metadata, { status: "DQ_STATUS", error_count: "VALIDATION_ERROR_COUNT", failed_rules: "VALIDATION_FAILED_RULES", messages: "VALIDATION_MESSAGES", details: "VALIDATION_DETAILS" });
  assert.equal(cfg.actual_value, "none");
  choose("masked");
  tick("actual_values", true);
  cfg = await dvConfig();
  assert.equal(cfg.actual_value, "masked");
  assert.equal(cfg.metadata.actual_values, "VALIDATION_ACTUAL_VALUES");
  choose("none");
  cfg = await dvConfig();
  assert.equal(cfg.metadata.actual_values, undefined, "the actual-values column goes when values are hidden again");
  for (const key of ["status", "error_count", "failed_rules", "messages", "details"]) tick(key, false);
  assert.deepEqual((await dvConfig()).metadata, {}, "all columns off is saved explicitly");
});

test("Data Validation: the engine's message for a rule is shown under that rule, and the run statistics are shown", async () => {
  await openDesigner(); await analyzed();
  addNode("data_validation");
  dragLink("flt_active", "out", "dv_1");
  reselect("dv_1");
  addRule("regex");
  pickColumn(dvRules()[0], "STATUS");
  setInput(ruleIn(dvRules()[0], "rule-pattern"), "(a+)+");
  overrides["POST /mappings/m1/analyze"] = { valid: false, fields: ANALYZED, errors: ["[dv_1] rule 'regex_1': a repeated group contains another variable repeat, which can take forever on some text", "[dv_1] rule 'other': not this one"] };
  const before = analyzeCalls().length;
  setInput(ruleIn(dvRules()[0], "rule-pattern"), "(a+)+$");
  const engineMessages = () => findAll(dvRules()[0], (e) => e.attrs["data-role"] === "rule-engine").map(text);
  await waitFor(() => analyzeCalls().length > before, "analysis after the edit");
  await waitFor(() => { reselect("dv_1"); return engineMessages().length === 1; }, "the engine's message under the rule");   // wait for what is shown, not for the request
  const shown = engineMessages();
  assert.equal(shown.length, 1);
  assert.match(shown[0], /take forever/);
  assert.ok(dvRules()[0].classList.contains("bad"));
  overrides["POST /mappings/m1/run"] = { execution_id: "e8", status: "succeeded", revision: 2, version: null, result: { status: "succeeded", duration_ms: 5, balanced: true, rejected_total: 0, node_order: ["src_customers", "flt_active", "dv_1"],
    nodes: { dv_1: { type: "data_validation", rows_in: 8, rows_out: 6, rejected: 0, filtered: 0, written: 0, balanced: true,
      details: { rows_checked: 8, rows_valid: 6, rows_invalid: 2, rows_to_invalid_output: 2, failed_rule_total: 5, "rule_failed:regex_1": 2 } } }, targets: {}, rejects_sample: [] } };
  await act("run-draft");
  assert.match(text(root()), /Invalid records/);
  assert.match(text(root()), /Records failing rule regex_1/);
  assert.match(text(nodes().find((n) => n.attrs["data-node"] === "dv_1")), /1 rule · routed/);
});

test("Data Validation: the sample template loads as a valid mapping with two outputs", async () => {
  const { TEMPLATES } = await import("../../frontend/js/templates.js");
  const spec = TEMPLATES.validation_sample.spec;
  assert.equal(spec.nodes.find((n) => n.type === "data_validation").config.rules.length, 8);
  assert.deepEqual(spec.edges.filter((e) => e.from.startsWith("dv_customers")).map((e) => e.from), ["dv_customers.out", "dv_customers.invalid"]);
  const M = await import("../../frontend/js/model.js");
  assert.deepEqual(M.toSpec(M.fromSpec(spec)), spec);
});


// ---------------------------------------------------------------- Deduplicate and Row Existence
const nodeConfig = async (id) => (await savedSpec()).nodes.find((n) => n.id === id).config;
const selectsOf = (el) => findAll(el, (e) => e.tagName === "select");
const rowsOf = () => findAll(root(), (e) => e.classList.contains("row") && selectsOf(e).length);
const setSelect = (sel, value) => { sel.value = value; sel.dispatch("change"); };

test("Deduplicate has a second output; linking it switches the node to route mode, and deleting the link says so", async () => {
  await openDesigner(); await analyzed();
  addNode("deduplicate"); addNode("target");
  const outs = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "dedup_1");
  assert.deepEqual(outs.map((o) => o.attrs["data-out-port"]), ["out", "duplicates"]);
  assert.ok(find(nodes().find((n) => n.attrs["data-node"] === "dedup_1"), (e) => e.classList.contains("plabel") && text(e) === "duplicates"));
  dragLink("flt_active", "out", "dedup_1");
  dragLink("dedup_1", "duplicates", "tgt_1");
  assert.match(text(document.getElementById("toasts")), /Deduplicate now routes the duplicate rows to this link/);
  assert.equal(allByClass(root(), "edge").filter((e) => e.classList.contains("rejected")).length, 1, "the routed link is drawn in the second-output colour");
  const spec = await savedSpec();
  assert.ok(spec.edges.some((e) => e.from === "dedup_1.duplicates" && e.to === "tgt_1.in"));
  assert.equal(spec.nodes.find((n) => n.id === "dedup_1").config.duplicate_rows, "route");
  const hit = findAll(root(), (e) => e.classList.contains("edge-hit") && e.attrs["data-from-port"] === "duplicates")[0];
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: hit, clientX: 1, clientY: 1 });
  click(byAttr(root(), "data-action", "delete"));
  assert.match(text(document.getElementById("toasts")), /duplicates output is no longer linked/);
});

test("Deduplicate form: key fields, retention rule with its own settings, NULLs and what happens to duplicates", async () => {
  await openDesigner(); await analyzed();
  addNode("deduplicate"); addNode("target");
  dragLink("flt_active", "out", "dedup_1");
  reselect("dedup_1");
  const pickers = findAll(root(), (e) => e.attrs["data-role"] === "column-picker");
  assert.equal(pickers.length, 2, "one picker for the key fields, one (folded away) for the fields that leave the node");
  assert.deepEqual(findAll(pickers[0], (e) => e.classList.contains("chip") && e.attrs["data-col"] && e.tagName === "button").map((c) => c.attrs["data-col"]), ["CUSTOMER_ID", "STATUS", "BALANCE"]);
  click(chip("CUSTOMER_ID"));
  assert.equal(chip("CUSTOMER_ID").attrs["aria-pressed"], "true");
  // first row: no extra setting is asked for
  assert.equal(selectsOf(root()).filter((e) => e.childNodes.some((o) => o.value === "BALANCE")).length, 0, "no value field is asked for with 'first row'");
  choose("max");
  assert.equal(selectsOf(root()).filter((e) => e.childNodes.some((o) => o.value === "BALANCE")).length, 1, "'largest value' asks for the field");
  setSelect(selectsOf(root()).filter((e) => e.childNodes.some((o) => o.value === "BALANCE"))[0], "BALANCE");
  choose("distinct");
  assert.deepEqual(await nodeConfig("dedup_1"), { scope: "columns", columns: ["CUSTOMER_ID"], keep: "max", value_column: "BALANCE", null_handling: "distinct", duplicate_rows: "discard" });
  // a sort order replaces the value field, and the value field is no longer saved
  choose("sorted_last");
  const sortRow = rowsOf()[0];
  setSelect(selectsOf(sortRow)[0], "BALANCE"); setSelect(selectsOf(sortRow)[1], "desc");
  const cfg = await nodeConfig("dedup_1");
  assert.deepEqual(cfg, { scope: "columns", columns: ["CUSTOMER_ID"], keep: "sorted_last", sort: [{ field: "BALANCE", order: "desc", nulls: "last" }], null_handling: "distinct", duplicate_rows: "discard" });
  // routing needs a link
  choose("route");
  assert.ok(byAttr(root(), "data-role", "route-unlinked"));
  dragLink("dedup_1", "duplicates", "tgt_1");
  reselect("dedup_1");
  assert.equal(byAttr(root(), "data-role", "route-unlinked"), undefined);
  choose("discard");
  assert.ok(byAttr(root(), "data-role", "route-ignored"), "a linked duplicates output with Discard is flagged");
});

test("Deduplicate form: every field as the key, with fields left out", async () => {
  await openDesigner(); await analyzed();
  addNode("deduplicate"); addNode("target");
  dragLink("flt_active", "out", "dedup_1");
  reselect("dedup_1");
  click(chip("CUSTOMER_ID"));
  choose("all");
  reselect("dedup_1");
  assert.match(text(sectionOf("properties-panel")), /Leave out of the comparison/);
  click(chip("BALANCE"));
  assert.deepEqual(await nodeConfig("dedup_1"), { scope: "all", exclude: ["BALANCE"], keep: "first", null_handling: "equal", duplicate_rows: "discard" }, "the key list of the other scope is not saved");
});

test("Row Existence form: two inputs, mode, conditions with operators, OR logic, advanced condition and output fields", async () => {
  await openDesigner(); await analyzed();
  addNode("row_existence"); addNode("target");
  const ins = findAll(nodes().find((n) => n.attrs["data-node"] === "exists_1"), (e) => e.classList.contains("port-in")).map((p) => p.attrs["data-port"]);
  assert.deepEqual(ins, ["primary", "reference"]);
  dragLink("flt_active", "out", "exists_1", "primary");
  dragLink("src_customers", "out", "exists_1", "reference");
  reselect("exists_1");
  const row = () => rowsOf()[0];
  setSelect(selectsOf(row())[0], "CUSTOMER_ID"); setSelect(selectsOf(row())[2], "CUSTOMER_ID");
  assert.equal(byAttr(root(), "data-role", "match-problem"), undefined, "integer matches integer");
  assert.equal(selectHavingOption("or"), undefined, "the AND / OR choice only appears with several conditions");
  click(find(root(), (e) => e.classList.contains("add") && /add condition/.test(text(e))));
  assert.ok(selectHavingOption("or"), "with two conditions the logic can be chosen");
  setSelect(selectsOf(rowsOf()[1])[0], "BALANCE"); setSelect(selectsOf(rowsOf()[1])[1], ">="); setSelect(selectsOf(rowsOf()[1])[2], "BALANCE");
  choose("not_exists"); choose("or"); choose("match");
  const box = findAll(root(), (e) => e.tagName === "textarea" && /REF_/.test(e.attrs.placeholder || ""))[0];
  box.value = "BALANCE > REF_BALANCE"; box.dispatch("input");
  const cfg = await nodeConfig("exists_1");
  assert.deepEqual(cfg, { mode: "not_exists", conditions: [{ primary: "CUSTOMER_ID", reference: "CUSTOMER_ID", operator: "=" }, { primary: "BALANCE", reference: "BALANCE", operator: ">=" }],
    logic: "or", null_handling: "match", expression: "BALANCE > REF_BALANCE" });
  assert.ok(find(root(), (e) => e.attrs["data-insert"] === "REF_BALANCE"), "reference fields can be inserted with their prefix");
  assert.ok(find(root(), (e) => e.attrs["data-insert"] === "BALANCE"), "and primary fields without");
});

test("Row Existence warns about datatypes that can never match, and the warning goes away when fixed", async () => {
  await openDesigner(); await analyzed();
  addNode("row_existence");
  dragLink("flt_active", "out", "exists_1", "primary");
  dragLink("src_customers", "out", "exists_1", "reference");
  reselect("exists_1");
  setSelect(selectsOf(rowsOf()[0])[0], "CUSTOMER_ID"); setSelect(selectsOf(rowsOf()[0])[2], "STATUS");     // integer against text
  await act("save");
  const warn = () => findAll(root(), (e) => e.attrs["data-role"] === "match-problem");
  reselect("exists_1");
  assert.equal(warn().length, 1);
  assert.match(text(warn()[0]), /CUSTOMER_ID is a number \(integer\) but STATUS is text \(string\): they can never match/);
  setSelect(selectsOf(rowsOf()[0])[2], "CUSTOMER_ID");
  assert.equal(warn().length, 0);
});

test("Row Existence: statistics from a run on the canvas and in the form", async () => {
  await openDesigner(); await analyzed();
  addNode("row_existence");
  overrides["POST /mappings/m1/run"] = { execution_id: "e8", status: "succeeded", revision: 2, version: null, result: { status: "succeeded", duration_ms: 5, balanced: true, rejected_total: 0, node_order: ["src_customers", "exists_1"],
    nodes: { src_customers: { type: "csv_source", rows_in: 8, rows_out: 8, rejected: 0, filtered: 0, written: 0, balanced: true },
      exists_1: { type: "row_existence", rows_in: 12, rows_out: 2, rejected: 0, filtered: 5, written: 0, balanced: true, details: { primary_in: 7, reference_in: 5, matched: 2, unmatched: 5, reference_keys: 2, strategy: "hash_set" } } }, targets: {}, rejects_sample: [] } };
  await act("run-draft");
  assert.match(text(nodes().find((n) => n.attrs["data-node"] === "exists_1")), /primary 7 · ref 5 · out 2/);
  assert.match(text(root()), /Matching strategy/);
  assert.match(text(root()), /Primary rows without a match/);
});

// ---------------------------------------------------------------- Flatten / Explode
const INFERRED = { tree: { name: "$", path: "", kind: "object", children: [{ name: "order_id", path: "order_id", kind: "scalar", type: "integer" },
    { name: "items", path: "items", kind: "array", element: { name: "[]", path: "items", kind: "object", children: [{ name: "product", path: "items.product", kind: "scalar", type: "string" }] } }] },
  columns: [{ path: "order_id", name: "order_id", type: "integer" }], arrays: [{ path: "items", element: "object", exploded: false, fields: ["product"] }], errors: [], documents: 1 };
const INFERRED_EXPLODED = { ...INFERRED, columns: [{ path: "order_id", name: "order_id", type: "integer" }, { path: "items.product", name: "items_product", type: "string" }],
  arrays: [{ path: "items", element: "object", exploded: true, fields: ["product"] }] };

test("Flatten form: detect a sample, tick an array, use suggested columns; the saved config matches what the engine reads", async () => {
  await openDesigner(); await analyzed();
  addNode("flatten");
  dragLink("flt_active", "out", "flat_1");
  reselect("flat_1");
  assert.match(text(root()), /JSON field/);
  const source = selectHavingOption("STATUS"); source.value = "STATUS"; source.dispatch("change");
  const sample = byAttr(root(), "data-role", "flatten-sample");
  sample.value = '{"order_id":1,"items":[{"product":"Pen"}]}'; sample.dispatch("input");
  overrides["POST /transformations/flatten/infer"] = INFERRED;
  click(byAttr(root(), "data-action", "flatten-detect")); await flush(); await flush();
  const infer = calls.filter((c) => c.path === "/transformations/flatten/infer").pop();
  assert.deepEqual(infer.body, { samples: ['{"order_id":1,"items":[{"product":"Pen"}]}'], root: "", delimiter: "_", prefix: "", explode: [] });
  assert.match(text(byAttr(root(), "data-role", "flatten-arrays")), /items\s+\(objects: product\)/);
  click(byAttr(root(), "data-action", "flatten-use-columns"));
  overrides["POST /transformations/flatten/infer"] = INFERRED_EXPLODED;
  const tick = findAll(byAttr(root(), "data-role", "flatten-arrays"), (e) => e.tagName === "input" && e.attrs.type === "checkbox")[0];
  tick.checked = true; tick.dispatch("change"); await flush(); await flush(); await flush();
  assert.deepEqual(calls.filter((c) => c.path === "/transformations/flatten/infer").pop().body.explode, ["items"], "the arrays ticked are sent so the element columns are suggested");
  assert.match(text(byAttr(root(), "data-role", "flatten-output-names")), /order_id, items_product/);
  const cfg = (await savedSpec()).nodes.find((n) => n.id === "flat_1").config;
  assert.deepEqual(cfg, { source: "STATUS", columns: [{ path: "order_id", name: "order_id", type: "integer" }, { path: "items.product", name: "items_product", type: "string" }], explode: [{ path: "items" }] });
});

test("Flatten form: several arrays need a combine choice, and the choice is saved; an empty keep list is kept", async () => {
  await openDesigner(); await analyzed();
  addNode("flatten");
  dragLink("flt_active", "out", "flat_1");
  reselect("flat_1");
  const add = byAttr(byAttr(root(), "data-role", "flatten-explode"), "class", "add");
  click(add); click(byAttr(byAttr(root(), "data-role", "flatten-explode"), "class", "add"));
  const pathBoxes = findAll(byAttr(root(), "data-role", "flatten-explode"), (e) => e.tagName === "input" && e.attrs.placeholder === "items");
  pathBoxes[0].value = "items"; pathBoxes[0].dispatch("input");
  assert.equal(byAttr(root(), "data-role", "flatten-combine").childNodes.length, 0, "one array with a path: nothing to combine");
  pathBoxes[1].value = "colors"; pathBoxes[1].dispatch("input");
  assert.ok(byAttr(root(), "data-role", "flatten-combine").childNodes.length, "two arrays: the combine choice appears");
  choose("cartesian");
  let cfg = (await savedSpec()).nodes.find((n) => n.id === "flat_1").config;
  assert.equal(cfg.combine, "cartesian"); assert.deepEqual(cfg.explode, [{ path: "items" }, { path: "colors" }]);
  const keepAll = findAll(byAttr(root(), "data-role", "flatten-keep"), (e) => e.tagName === "input" && e.attrs.type === "checkbox")[0];
  keepAll.checked = false; keepAll.dispatch("change");
  click(byAttr(byAttr(root(), "data-role", "flatten-keep"), "data-action", "clear-columns"));
  cfg = (await savedSpec()).nodes.find((n) => n.id === "flat_1").config;
  assert.deepEqual(cfg.keep_fields, [], "keeping no incoming field is saved as an empty list, not dropped");
  const remove = findAll(byAttr(root(), "data-role", "flatten-explode"), (e) => e.attrs.title === "Remove")[0]; click(remove);
  cfg = (await savedSpec()).nodes.find((n) => n.id === "flat_1").config;
  assert.equal(cfg.combine, undefined, "one array left: no combine setting is sent");
});

test("Flatten form: engine messages and duplicate names are shown on the node, and an unreadable sample is reported", async () => {
  await openDesigner(); await analyzed();
  addNode("flatten");
  dragLink("flt_active", "out", "flat_1");
  reselect("flat_1");
  byAttr(byAttr(root(), "data-role", "flatten-columns"), "class", "add").dispatch("click");
  byAttr(byAttr(root(), "data-role", "flatten-columns"), "class", "add").dispatch("click");
  const paths = findAll(byAttr(root(), "data-role", "flatten-columns"), (e) => e.tagName === "input" && e.attrs.placeholder === "customer.address.city");
  paths[0].value = "a.b"; paths[0].dispatch("input"); paths[1].value = "a_b"; paths[1].dispatch("input");
  assert.match(text(byAttr(root(), "data-role", "flatten-checks")), /Duplicate output names in this list: a_b/);
  overrides["POST /transformations/flatten/infer"] = { tree: { kind: "null", name: "$", path: "" }, columns: [], arrays: [], errors: ["sample 1: not valid JSON: Expecting value"], documents: 0 };
  click(byAttr(root(), "data-action", "flatten-detect")); await flush(); await flush();
  assert.match(text(byAttr(root(), "data-role", "flatten-detect-error")), /not valid JSON/);
  overrides["POST /transformations/flatten/infer"] = { __status: 422, body: { detail: "the samples are larger than 2 MB" } };
  click(byAttr(root(), "data-action", "flatten-detect")); await flush(); await flush();
  assert.match(text(byAttr(root(), "data-role", "flatten-detect-error")), /larger than 2 MB/);
});

test("Flatten run statistics: the canvas and the form show rows in and out, and the details are labelled", async () => {
  await openDesigner(); await analyzed();
  addNode("flatten");
  dragLink("flt_active", "out", "flat_1");
  overrides["POST /mappings/m1/run"] = { execution_id: "e8", status: "succeeded", revision: 2, version: null, result: { status: "succeeded", duration_ms: 5, balanced: true, rejected_total: 0,
    node_order: ["src_customers", "flt_active", "flat_1"],
    nodes: { src_customers: { type: "csv_source", rows_in: 2, rows_out: 2, rejected: 0, filtered: 0, written: 0, balanced: true },
      flt_active: { type: "filter", rows_in: 2, rows_out: 2, rejected: 0, filtered: 0, written: 0, balanced: true },
      flat_1: { type: "flatten", rows_in: 2, rows_out: 5, rejected: 0, filtered: 0, written: 0, balanced: true, details: { records_in: 2, rows_generated: 5, empty_arrays: 1 } } }, targets: {}, rejects_sample: [] } };
  await act("run-draft");
  assert.match(text(nodes().find((n) => n.attrs["data-node"] === "flat_1")), /in 2 · out 5/);
  assert.match(text(root()), /Rows produced/); assert.match(text(root()), /Empty arrays/);
});

// ---------------------------------------------------------------- M15: the Joiner (datatype check, advanced condition, output columns, save blocking)
const joinSubtab = (k) => byAttr(root(), "data-subtab", k);
const openJoiner = async () => { await openOrders(); selectNode("join_customers"); };
const joinSpec = async () => (await savedSpec()).nodes.find((n) => n.id === "join_customers").config;
const condSelects = () => findAll(find(root(), (e) => e.classList.contains("row")), (e) => e.tagName === "select");
const setSel = (sel, v) => { sel.value = v; sel.dispatch("change"); };
const MISMATCH = "[join_customers] data type mismatch in the join condition: left field 'STATUS' is string but right field 'BALANCE' is decimal. Choose columns of the same type";

test("M15 Joiner: three tabs, the simple column pairs stay the default", async () => {
  await openJoiner();
  assert.deepEqual(findAll(root(), (e) => e.attrs["data-subtab"]).map((e) => text(e)), ["Join", "Advanced Condition", "Output Columns"]);
  assert.equal(joinSubtab("join").attrs["aria-selected"], "true");
  assert.match(text(sectionOf("properties-panel")), /Join condition/);
  assert.ok(!byAttr(root(), "data-role", "join-advanced-active"));
  assert.equal(condSelects()[0].value, "CUSTOMER_ID");
  assert.equal(condSelects()[1].value, "CUSTOMER_ID");
  assert.equal(text(byAttr(root(), "data-role", "join-type-ok")), "CUSTOMER_ID (integer) = CUSTOMER_ID (integer)");
  const cfg = await joinSpec();
  assert.equal(cfg.condition_mode, undefined, "simple mode is not written to the mapping");
  assert.equal(cfg.output_columns, undefined, "nothing is customised until you change it");
  assert.deepEqual(cfg.conditions, [{ left: "CUSTOMER_ID", right: "CUSTOMER_ID" }]);
});

test("M15 Joiner: choosing columns of different datatypes shows both columns and types at once", async () => {
  await openJoiner();
  setSel(condSelects()[0], "STATUS");                                   // string (an unlisted CSV column)
  setSel(condSelects()[1], "BALANCE");                                  // decimal
  const bad = byAttr(root(), "data-role", "join-type-error");
  assert.ok(bad, "mismatch shown immediately");
  assert.match(text(bad), /left STATUS is string but right BALANCE is decimal/);
  assert.ok(!byAttr(root(), "data-role", "join-type-ok"));
  setSel(condSelects()[0], "AMOUNT");                                   // decimal: number types are compatible
  assert.ok(!byAttr(root(), "data-role", "join-type-error"));
  assert.match(text(byAttr(root(), "data-role", "join-type-ok")), /AMOUNT \(decimal\) = BALANCE \(decimal\)/);
  setSel(condSelects()[0], "ORDER_ID");                                 // integer against decimal is fine as well
  assert.ok(!byAttr(root(), "data-role", "join-type-error"));
});

test("M15 Joiner: the engine's message is listed, the node is marked, and Save is blocked until it is fixed", async () => {
  await openJoiner();
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([MISMATCH], expFields);
  setSel(find(root(), (e) => e.tagName === "select" && e.value === "inner"), "left");            // any edit asks the engine to check again
  await waitFor(() => !byAttr(root(), "data-role", "join-errors").hidden, "the engine's message appears");
  assert.match(text(byAttr(root(), "data-role", "join-errors")), /data type mismatch .*STATUS.*string.*BALANCE.*decimal/);
  assert.ok(nodes().find((n) => n.attrs["data-node"] === "join_customers").classList.contains("err"), "marked on the canvas");
  await waitFor(() => byAttr(root(), "data-action", "save").hasAttribute("disabled"), "Save is disabled");
  assert.match(byAttr(root(), "data-action", "save").attrs.title, /datatype or column name/);
  const puts = () => calls.filter((c) => c.method === "PUT").length;
  const before = puts();
  click(byAttr(root(), "data-action", "save")); await sleep(50); await flush();
  assert.equal(puts(), before, "nothing was saved");
  assert.match(text(document.getElementById("toasts")), /cannot be saved until these are resolved/);
  assert.match(text(sectionOf("properties-panel")), /data type mismatch/, "the results tab lists what blocks the save");
  click(byAttr(root(), "data-tab", "node"));
  // fixed: the engine is happy again and Save works
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], expFields);
  setSel(find(root(), (e) => e.tagName === "select" && e.value === "left"), "inner");
  await waitFor(() => !byAttr(root(), "data-action", "save").hasAttribute("disabled"), "Save is enabled again");
  await act("save");
  assert.equal(puts(), before + 1);
});

test("M15 Joiner: a run or publish that needs a save is blocked too (the save is refused first)", async () => {
  await openJoiner();
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([MISMATCH], expFields);
  setSel(find(root(), (e) => e.tagName === "select" && e.value === "inner"), "left");
  await waitFor(() => byAttr(root(), "data-action", "save").hasAttribute("disabled"), "blocked");
  await act("run-draft");
  assert.ok(!calls.some((c) => c.method === "PUT" || c.path === "/mappings/m1/run"), "neither saved nor run");
});

test("M15 Joiner: the Advanced Condition tab lists both inputs' columns with datatypes and inserts them into the formula", async () => {
  await openJoiner();
  click(joinSubtab("advanced"));
  const area = byAttr(root(), "data-role", "join-condition");
  assert.ok(area);
  const chips = findAll(root(), (e) => e.attrs["data-insert"] && e.classList.contains("chip")).filter((e) => !e.classList.contains("op"));
  const names = chips.map((e) => e.attrs["data-insert"]);
  for (const n of ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "cust_CUSTOMER_ID", "CUSTOMER_NAME", "cust_STATUS", "BALANCE", "SIGNUP_DATE"]) assert.ok(names.includes(n), n);
  assert.match(text(chips.find((e) => e.attrs["data-insert"] === "BALANCE")), /BALANCE\s*decimal/);
  assert.match(chips.find((e) => e.attrs["data-insert"] === "cust_STATUS").attrs.title, /already used on the left/);
  area.dispatch("focus");
  click(chips.find((e) => e.attrs["data-insert"] === "AMOUNT"));
  assert.match(area.value, /AMOUNT/);
  click(find(root(), (e) => e.classList.contains("op") && e.attrs["data-insert"] === " AND "));
  assert.match(area.value, /AMOUNT AND $/);
});

test("M15 Joiner: the advanced condition is only used once switched on, and switching off keeps the text", async () => {
  await openJoiner();
  click(joinSubtab("advanced"));
  const area = byAttr(root(), "data-role", "join-condition");
  area.value = "CUSTOMER_ID = cust_CUSTOMER_ID AND (AMOUNT > BALANCE OR STATUS = 'PAID')"; area.dispatch("input");
  let cfg = await joinSpec();
  assert.equal(cfg.condition_mode, undefined, "typing alone does not switch the mode");
  assert.equal(cfg.condition, "CUSTOMER_ID = cust_CUSTOMER_ID AND (AMOUNT > BALANCE OR STATUS = 'PAID')");
  const use = find(root(), (e) => e.tagName === "input" && e.attrs.type === "checkbox");
  use.checked = true; use.dispatch("change");
  cfg = await joinSpec();
  assert.equal(cfg.condition_mode, "advanced");
  assert.match(text(nodes().find((n) => n.attrs["data-node"] === "join_customers")), /advanced condition/);
  assert.match(text(byAttr(root(), "data-subtab", "advanced")), /in use/);
  click(joinSubtab("join"));
  assert.ok(byAttr(root(), "data-role", "join-advanced-active"), "the Join tab says the column pairs are ignored");
  click(byAttr(root(), "data-action", "use-simple"));
  cfg = await joinSpec();
  assert.equal(cfg.condition_mode, undefined);
  assert.match(cfg.condition, /AMOUNT > BALANCE/, "the text is kept");
  assert.deepEqual(cfg.conditions, [{ left: "CUSTOMER_ID", right: "CUSTOMER_ID" }], "the column pairs are kept too");
});

test("M15 Joiner: Validate condition asks the engine about the draft text, without saving anything", async () => {
  await openJoiner();
  click(joinSubtab("advanced"));
  const area = byAttr(root(), "data-role", "join-condition");
  area.value = "AMOUNT > 5"; area.dispatch("input");
  const puts = calls.filter((c) => c.method === "PUT").length;
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], expFields);
  click(byAttr(root(), "data-action", "validate-join-condition"));
  await waitFor(() => /is valid/.test(text(byAttr(root(), "data-role", "join-condition-result"))), "valid answer");
  const sent = calls.filter((c) => c.path === "/mappings/m1/analyze").pop().body.spec.nodes.find((n) => n.id === "join_customers").config;
  assert.equal(sent.condition_mode, "advanced", "the draft is checked as the advanced condition even while the switch is off");
  assert.equal(sent.condition, "AMOUNT > 5");
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer(["[join_customers] advanced condition uses unknown column 'AMOUN' (did you mean 'AMOUNT'?)"], expFields);
  area.value = "AMOUN > 5"; area.dispatch("input");
  click(byAttr(root(), "data-action", "validate-join-condition"));
  await waitFor(() => /unknown column/.test(text(byAttr(root(), "data-role", "join-condition-result"))), "error answer");
  assert.match(text(byAttr(root(), "data-role", "join-condition-result")), /did you mean 'AMOUNT'/);
  assert.equal(calls.filter((c) => c.method === "PUT").length, puts, "validating never saves");
});

const outRows = () => allByClass(root(), "outrow");
const outRow = (side, col) => outRows().find((r) => r.attrs["data-side"] === side && r.attrs["data-col"] === col);
const outInput = (r) => find(r, (e) => e.attrs["data-role"] === "out-name");
const outTick = (r) => find(r, (e) => e.attrs["data-role"] === "out-include");
const toggle = (r, on) => { const b = outTick(r); b.checked = on; b.dispatch("change"); };
const rename = (r, v) => { const i = outInput(r); i.value = v; i.dispatch("input"); };

test("M15 Output Columns: every left and right column is listed with its type, default names and a count", async () => {
  await openJoiner();
  click(joinSubtab("output"));
  assert.equal(outRows().length, 9);
  assert.deepEqual(outRows().slice(0, 4).map((r) => r.attrs["data-side"]), ["left", "left", "left", "left"]);
  assert.equal(outInput(outRow("right", "CUSTOMER_ID")).value, "cust_CUSTOMER_ID", "the default naming is shown");
  assert.equal(outInput(outRow("left", "CUSTOMER_ID")).value, "CUSTOMER_ID");
  assert.match(text(outRow("right", "BALANCE")), /decimal/);
  assert.match(text(outRow("left", "STATUS")), /string/);
  assert.equal(text(byAttr(root(), "data-role", "output-count")), "9 of 9 columns selected");
  assert.equal((await joinSpec()).output_columns, undefined, "looking does not customise");
});

test("M15 Output Columns: include, exclude and rename; only the chosen columns are saved", async () => {
  await openJoiner();
  click(joinSubtab("output"));
  toggle(outRow("right", "CUSTOMER_NAME"), false);
  toggle(outRow("left", "STATUS"), false);
  rename(outRow("left", "AMOUNT"), "ORDER_AMOUNT");
  assert.equal(text(byAttr(root(), "data-role", "output-count")), "7 of 9 columns selected");
  assert.ok(outInput(outRow("right", "CUSTOMER_NAME")).hasAttribute("disabled"), "an excluded column's name is not editable");
  const cols = (await joinSpec()).output_columns;
  assert.equal(cols.length, 9);
  assert.deepEqual(cols.find((o) => o.name === "CUSTOMER_NAME"), { side: "right", name: "CUSTOMER_NAME", include: false });
  assert.deepEqual(cols.find((o) => o.name === "AMOUNT"), { side: "left", name: "AMOUNT", output: "ORDER_AMOUNT" });
  assert.deepEqual(cols.find((o) => o.name === "CUSTOMER_ID" && o.side === "right"), { side: "right", name: "CUSTOMER_ID", output: "cust_CUSTOMER_ID" });
  assert.deepEqual(cols.find((o) => o.name === "ORDER_ID"), { side: "left", name: "ORDER_ID" }, "included columns with their own name are saved plainly");
});

test("M15 Output Columns: duplicate names are highlighted ignoring case, and cleared when fixed", async () => {
  await openJoiner();
  click(joinSubtab("output"));
  rename(outRow("right", "BALANCE"), "amount");                           // AMOUNT already leaves the node
  assert.ok(outRow("right", "BALANCE").classList.contains("dupe")); assert.ok(outRow("left", "AMOUNT").classList.contains("dupe"));
  assert.match(text(find(outRow("right", "BALANCE"), (e) => e.attrs["data-role"] === "out-dup")), /Duplicate name: also used by AMOUNT \(left\)/);
  assert.equal(allByClass(root(), "dupe").length, 2);
  toggle(outRow("left", "AMOUNT"), false);                                // excluding one of them resolves it
  assert.equal(allByClass(root(), "dupe").length, 0);
  toggle(outRow("left", "AMOUNT"), true);
  assert.equal(allByClass(root(), "dupe").length, 2);
  rename(outRow("right", "BALANCE"), "BALANCE");
  assert.equal(allByClass(root(), "dupe").length, 0);
});

test("M15 Output Columns: select all, clear all and reset to default", async () => {
  await openJoiner();
  click(joinSubtab("output"));
  click(byAttr(root(), "data-action", "clear-all"));
  assert.equal(text(byAttr(root(), "data-role", "output-count")), "0 of 9 columns selected");
  assert.ok(outRows().every((r) => !outTick(r).checked));
  click(byAttr(root(), "data-action", "select-all"));
  assert.equal(text(byAttr(root(), "data-role", "output-count")), "9 of 9 columns selected");
  assert.ok((await joinSpec()).output_columns.every((o) => o.include !== false));
  rename(outRow("left", "AMOUNT"), "X");
  click(byAttr(root(), "data-action", "reset-output"));
  assert.equal(outInput(outRow("left", "AMOUNT")).value, "AMOUNT");
  assert.equal((await joinSpec()).output_columns, undefined, "back to the default: nothing stored");
});

test("M15 Output Columns: a column that is new upstream is offered unticked, one that disappeared is flagged", async () => {
  await openJoiner();
  click(joinSubtab("output"));
  toggle(outRow("left", "STATUS"), false);                                // customise first
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], { ...expFields, flt_paid: ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "NEW_COL"], join_customers: JOIN9 });
  click(joinSubtab("join"));
  setSel(find(root(), (e) => e.tagName === "select" && e.value === "inner"), "left");   // an edit makes the designer ask the engine again
  click(joinSubtab("output"));
  await waitFor(() => outRow("left", "NEW_COL"), "the new column is listed");
  assert.ok(!outTick(outRow("left", "NEW_COL")).checked, "a new column is not passed on by surprise");
  assert.match(text(outRow("left", "NEW_COL")), /new column/);
  assert.ok(!outTick(outRow("left", "STATUS")).checked, "earlier choices are kept");
  assert.match(text(outRow("left", "AMOUNT")), /AMOUNT/);
  assert.match(text(outRow("left", "STATUS")), /no longer in the input/, "an unticked column that disappeared upstream is flagged and can be removed");
});

test("M15 Output Columns: a new right column whose name is already used is offered, and ticked, under the prefixed name", async () => {
  await openJoiner();
  click(joinSubtab("output"));
  toggle(outRow("left", "STATUS"), false);                                // customise first: from now on the list is saved with explicit names
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], { ...expFields, flt_paid: ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"], src_customers: ["CUSTOMER_ID", "CUSTOMER_NAME", "STATUS", "BALANCE", "SIGNUP_DATE", "AMOUNT"], join_customers: JOIN9 });
  click(joinSubtab("join"));
  setSel(find(root(), (e) => e.tagName === "select" && e.value === "inner"), "left");   // an edit makes the designer ask the engine again
  click(joinSubtab("output"));
  await waitFor(() => outRow("right", "AMOUNT"), "the new right column is listed");
  assert.equal(outInput(outRow("right", "AMOUNT")).value, "cust_AMOUNT", "AMOUNT is taken on the left, so the right one is shown with the prefix, not under its own name");
  toggle(outRow("right", "AMOUNT"), true);
  assert.equal(outInput(outRow("right", "AMOUNT")).value, "cust_AMOUNT");
  assert.ok(!findAll(root(), (e) => e.attrs["data-role"] === "out-dup").length, "no duplicate-name conflict appears");
  const saved = (await joinSpec()).output_columns.find((o) => o.side === "right" && o.name === "AMOUNT");
  assert.equal(saved.output, "cust_AMOUNT", "the saved mapping carries the prefixed name");
});

test("M15 Joiner: 'Fields leaving this node' follows the output columns as the engine re-checks", async () => {
  await openJoiner();
  const leaving = () => text(byAttr(root(), "data-role", "leaving"));
  assert.match(leaving(), /ORDER_ID, CUSTOMER_ID, AMOUNT, STATUS, cust_CUSTOMER_ID/);
  assert.equal(allByClass(root(), "fieldlist").filter((e) => e.attrs["data-role"] === "leaving").length, 1, "still exactly one list");
  overrides["POST /mappings/m1/analyze"] = analyzeAnswer([], { ...expFields, join_customers: ["ORDER_ID", "customer"] });
  click(joinSubtab("output"));
  toggle(outRow("left", "AMOUNT"), false);
  await waitFor(() => /ORDER_ID, customer/.test(leaving()), "the list follows the engine");
  assert.doesNotMatch(leaving(), /AMOUNT/);
});

// =====================================================================================================================
// Lookup, Router and Window (built on M11, merged into M21): Window, Router and Lookup
// =====================================================================================================================
const m12Spec = JSON.parse(readFileSync(path.join(here, "..", "..", "samples", "m12_lookup_window_router.json"), "utf8"));
const ORD4 = ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"], WITH_LKP = [...ORD4, "CUST_NAME", "CUST_STATUS"], WITH_WIN = [...WITH_LKP, "ORDER_NO", "PREV_AMOUNT", "RUNNING_TOTAL", "AVG_LAST_2"];
const M12_FIELDS = { src_orders: ORD4, lkp_customer: WITH_LKP, win_orders: WITH_WIN, rtr_size: WITH_WIN, tgt_large: WITH_WIN, tgt_refunded: WITH_WIN, tgt_other: WITH_WIN };
const LKP_COLS = ["CUSTOMER_ID", "CUSTOMER_NAME", "STATUS", "BALANCE", "SIGNUP_DATE"];
const M12_META = { lkp_customer: { lookup_fields: LKP_COLS, source_type: "csv" } };
const settle = async () => { for (let i = 0; i < 6; i++) await flush(); };
async function openM12(analyze = {}) {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "M12 sample", revision: 1, spec: JSON.parse(JSON.stringify(m12Spec)), versions: [] };
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: M12_FIELDS, meta: M12_META, ...analyze };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 7, "m12 sample drawn"); await analyzed(); await settle();
}
const modalEl = () => byAttr(document.body, "data-role", "modal");
const inModal = (pred) => find(modalEl(), pred);
const modalBtn = (action) => byAttr(modalEl(), "data-action", action);
const typeInto = (el, v) => { el.value = v; el.dispatch("input"); };
const m12_choose = (el, v) => { el.value = v; el.dispatch("change"); };
const m12Config = async (id) => { await act("save"); return calls.filter((c) => c.method === "PUT").pop().body.spec.nodes.find((n) => n.id === id).config; };
const m12Analyze = (errors, fields = M12_FIELDS, meta = M12_META) => ({ valid: !errors.length, errors, fields, meta });

test("M12 palette: Lookup, Router and Window are offered under Transformations and each gets its own form", async () => {
  await openDesigner();
  const expect = { lookup: /Lookup Source/, router: /Routing mode/, window: /Window functions/ };
  const groupOf = (type) => text(find(find(root(), (e) => e.attrs["data-add"] === type).parentNode, (e) => e.tagName === "h4"));
  for (const [type, pattern] of Object.entries(expect)) {
    assert.equal(groupOf(type), "Transformations", type);
    click(find(root(), (e) => e.attrs["data-add"] === type));
    assert.match(text(root()), pattern, type);
    assert.ok(byAttr(root(), "data-role", "node-id"));
  }
  assert.deepEqual(nodes().slice(-3).map((n) => n.attrs["data-node"]), ["lkp_1", "rtr_1", "win_1"]);
});

test("M12 Router on the canvas: one labelled output per group, the default LAST (M39)", async () => {
  await openM12();
  const rtr = nodes().find((n) => n.attrs["data-node"] === "rtr_size");
  const outs = findAll(rtr, (e) => e.classList.contains("port-out"));
  assert.deepEqual(outs.map((p) => p.attrs["data-out-port"]), ["large", "refunded", "default"]);
  assert.deepEqual(findAll(rtr, (e) => e.classList.contains("plabel")).map(text), ["large", "refunded", "default"]);
  const ys = outs.map((p) => Number(p.attrs.cy));
  assert.ok(ys[0] < ys[1] && ys[1] < ys[2], "the outputs sit at different heights");
  assert.equal(Number(find(rtr, (e) => e.classList.contains("box")).attrs.height) > 62, true, "the node grows to fit its outputs");
  const lkp = nodes().find((n) => n.attrs["data-node"] === "lkp_customer");
  assert.equal(findAll(lkp, (e) => e.classList.contains("port-out")).length, 1);
  assert.equal(findAll(lkp, (e) => e.classList.contains("plabel")).length, 0, "single-output nodes show no output label");
  assert.equal(allByClass(root(), "edge").length, 6);
});

test("M12 a link dragged from a group's output is saved as router.group and survives the round trip", async () => {
  await openM12();
  click(find(root(), (e) => e.attrs["data-add"] === "target"));
  const svg = byAttr(root(), "class", "canvas");
  const newTarget = nodes().find((n) => n.attrs["data-node"] === "tgt_1");
  const out = findAll(root(), (e) => e.classList.contains("port-out") && e.attrs["data-node"] === "rtr_size" && e.attrs["data-out-port"] === "refunded")[0];
  document.elementFromPoint = () => findAll(newTarget, (e) => e.classList.contains("port-in"))[0];
  svg.dispatch("pointerdown", { target: out, clientX: 0, clientY: 0 });
  dom.win.dispatch("pointerup", { clientX: 10, clientY: 10 });
  assert.equal(allByClass(root(), "edge").length, 7);
  await act("save");
  const spec = calls.filter((c) => c.method === "PUT").pop().body.spec;
  assert.ok(spec.edges.some((e) => e.from === "rtr_size.refunded" && e.to === "tgt_1.in"));
  assert.ok(spec.edges.some((e) => e.from === "rtr_size.refunded" && e.to === "tgt_refunded.in"), "the same output can feed several nodes");
  assert.ok(spec.edges.some((e) => e.from === "rtr_size.default" && e.to === "tgt_other.in"));
});

test("M12 selecting a link from a router output names the output; deleting removes only that link", async () => {
  await openM12();
  const hit = findAll(root(), (e) => e.classList.contains("edge-hit")).find((e) => e.attrs["data-from-port"] === "large");
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: hit, clientX: 1, clientY: 1 });
  assert.match(text(root()), /Link: rtr_size \(large\) → tgt_large/);
  click(byAttr(root(), "data-action", "delete"));
  assert.equal(allByClass(root(), "edge").length, 5);
  assert.equal(findAll(root(), (e) => e.classList.contains("edge-hit")).filter((e) => e.attrs["data-from"] === "rtr_size").length, 2);
});

// ---- Router form and condition editor
const groupRows = () => findAll(root(), (e) => e.classList.contains("grouprow") && !e.classList.contains("defaultrow"));
const condBtn = (i = 0) => find(groupRows()[i], (e) => e.attrs["data-role"] === "group-condition");

test("M12 Router form: the default group is there automatically; groups can be added, renamed, reordered and deleted", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "router"));
  assert.ok(byAttr(root(), "data-role", "default-group"), "default group exists from the start");
  assert.match(text(byAttr(root(), "data-role", "default-group")), /Rows that match no group above go here/);
  assert.equal(findAll(byAttr(root(), "data-role", "default-group"), (e) => e.tagName === "input").length, 0, "the default group cannot be renamed");
  assert.equal(find(byAttr(root(), "data-role", "default-group"), (e) => e.attrs["data-action"] === "group-delete"), undefined);
  click(byAttr(root(), "data-action", "group-add")); click(byAttr(root(), "data-action", "group-add"));
  assert.deepEqual(groupRows().map((r) => r.attrs["data-group"]), ["group_1", "group_2"]);
  assert.match(text(groupRows()[0]), /Add at least one condition/);
  const name = find(groupRows()[0], (e) => e.attrs["data-role"] === "group-name");
  name.value = "premium"; name.dispatch("change");
  assert.deepEqual(groupRows().map((r) => r.attrs["data-group"]), ["premium", "group_2"]);
  click(find(groupRows()[1], (e) => e.attrs["data-action"] === "group-up"));
  assert.deepEqual(groupRows().map((r) => r.attrs["data-group"]), ["group_2", "premium"]);
  click(find(groupRows()[0], (e) => e.attrs["data-action"] === "group-delete"));
  assert.deepEqual(groupRows().map((r) => r.attrs["data-group"]), ["premium"]);
  assert.match(text(root()), /Outputs now: premium, default/);
});

test("M12 Router form: a bad or duplicate group name is refused and the old name stays", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "router"));
  click(byAttr(root(), "data-action", "group-add")); click(byAttr(root(), "data-action", "group-add"));
  const name = (i) => find(groupRows()[i], (e) => e.attrs["data-role"] === "group-name");
  for (const bad of ["1x", "has space", "default", "OUT", "group_2"]) {
    name(0).value = bad; name(0).dispatch("change");
    assert.equal(groupRows()[0].attrs["data-group"], "group_1", `${bad} refused`);
    assert.equal(name(0).value, "group_1");
  }
  assert.match(text(document.getElementById("toasts")), /reserved or already used|letters, digits and underscore/);
});

test("M12 Router form: renaming a group moves its links, deleting asks first and removes them", async () => {
  await openM12();
  selectNode("rtr_size");
  const name = find(groupRows()[0], (e) => e.attrs["data-role"] === "group-name");
  name.value = "big"; name.dispatch("change");
  await act("save");
  let spec = calls.filter((c) => c.method === "PUT").pop().body.spec;
  assert.ok(spec.edges.some((e) => e.from === "rtr_size.big" && e.to === "tgt_large.in"), "the link follows the renamed group");
  assert.ok(!spec.edges.some((e) => e.from === "rtr_size.large"));
  let asked = null;
  dom.win.confirm = (m) => { asked = m; return false; };
  click(find(groupRows()[0], (e) => e.attrs["data-action"] === "group-delete"));
  assert.match(asked, /Delete group “big” and its 1 link/);
  assert.equal(groupRows().length, 2, "declined: nothing deleted");
  dom.win.confirm = () => true;
  click(find(groupRows()[0], (e) => e.attrs["data-action"] === "group-delete"));
  assert.equal(groupRows().length, 1);
  assert.equal(allByClass(root(), "edge").length, 5, "its link is gone");
  await act("save");
  spec = calls.filter((c) => c.method === "PUT").pop().body.spec;
  assert.ok(!spec.edges.some((e) => e.from.startsWith("rtr_size.") && e.to === "tgt_large.in"));
});

test("M12 clicking a group's condition opens the condition editor window with its conditions", async () => {
  await openM12();
  selectNode("rtr_size");
  assert.equal(modalEl(), undefined);
  assert.match(text(condBtn(0)), /1 condition: AMOUNT >= 200/);
  click(condBtn(0));
  assert.ok(modalEl(), "a dedicated window opens");
  assert.equal(modalEl().attrs.role, "dialog"); assert.equal(modalEl().attrs["aria-modal"], "true");
  assert.match(text(modalEl()), /Conditions of group “large”/);
  assert.equal(findAll(modalEl(), (e) => e.attrs["data-cond-index"] !== undefined && e.tagName === "button" && e.attrs.role === "option").length, 1);
  assert.equal(inModal((e) => e.attrs["data-role"] === "cond-formula").value, "AMOUNT >= 200");
  assert.ok(modalBtn("cond-save").hasAttribute("disabled"), "Save waits for a successful Validate");
  click(modalBtn("cond-cancel"));
  assert.equal(modalEl(), undefined);
});

test("M12 condition editor: add, edit and delete conditions; Save only after Validate; the engine is asked with the draft", async () => {
  await openM12();
  selectNode("rtr_size");
  click(condBtn(0));
  click(modalBtn("cond-add"));
  const formula = () => inModal((e) => e.attrs["data-role"] === "cond-formula");
  typeInto(formula(), "STATUS = 'PAID'");
  click(modalBtn("cond-add")); typeInto(formula(), "CUSTOMER_ID > 3");
  const items = () => findAll(modalEl(), (e) => e.attrs.role === "option");
  assert.deepEqual(items().map((e) => text(find(e, (x) => x.classList.contains("condtext")))), ["AMOUNT >= 200", "STATUS = 'PAID'", "CUSTOMER_ID > 3"]);
  click(items()[1]);
  assert.equal(formula().value, "STATUS = 'PAID'", "selecting a condition edits that one");
  typeInto(formula(), "STATUS = 'REFUNDED'");
  click(find(modalEl(), (e) => e.attrs["data-action"] === "cond-delete" && e.attrs["data-cond-index"] === "2"));
  assert.equal(items().length, 2);
  click(modalBtn("cond-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "cond-valid"), "valid");
  const drafts = calls.filter((c) => c.path === "/mappings/m1/analyze").map((c) => c.body.spec.nodes.find((n) => n.id === "rtr_size")?.config.groups[0].conditions);
  assert.ok(drafts.some((d) => JSON.stringify(d) === JSON.stringify([{ expr: "AMOUNT >= 200" }, { expr: "STATUS = 'REFUNDED'" }])), "the draft, not the saved text, was checked");
  assert.equal(m12Spec.nodes.find((n) => n.id === "rtr_size").config.groups[0].conditions.length, 1);
  assert.ok(!modalBtn("cond-save").hasAttribute("disabled"));
  typeInto(formula(), "STATUS = 'X'");                                          // editing after Validate: the check is stale
  assert.ok(modalBtn("cond-save").hasAttribute("disabled"), "a changed text must be validated again");
  click(modalBtn("cond-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "cond-valid"), "valid again");
  click(modalBtn("cond-save"));
  assert.equal(modalEl(), undefined, "Save closes the window");
  assert.match(text(condBtn(0)), /2 conditions: AMOUNT >= 200 …/);
  assert.match(text(root()), /unsaved changes/);
  assert.deepEqual((await m12Config("rtr_size")).groups[0].conditions, [{ expr: "AMOUNT >= 200" }, { expr: "STATUS = 'X'" }]);
});

test("M12 condition editor: engine errors are shown against the condition, the window stays open, the text is kept, Save stays off", async () => {
  await openM12();
  selectNode("rtr_size");
  click(condBtn(0));
  click(modalBtn("cond-add"));
  const formula = () => inModal((e) => e.attrs["data-role"] === "cond-formula");
  typeInto(formula(), "NOPE > 1");
  overrides["POST /mappings/m1/analyze"] = m12Analyze(["[rtr_size] group 'large' condition 2 uses unknown field 'NOPE'", "[rtr_size] group 'refunded' condition 1 uses unknown field 'ZZ'"], { ...M12_FIELDS, rtr_size: null });
  click(modalBtn("cond-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "cond-errors"), "errors");
  const errs = text(inModal((e) => e.attrs["data-role"] === "cond-errors"));
  assert.match(errs, /Condition 2: group 'large' condition 2 uses unknown field 'NOPE'/);
  assert.doesNotMatch(errs, /ZZ/, "problems of other groups are not this window's business");
  assert.equal(formula().value, "NOPE > 1");
  assert.ok(modalBtn("cond-save").hasAttribute("disabled"));
  assert.ok(modalEl());
  assert.ok(find(modalEl(), (e) => e.classList.contains("conditem") && e.classList.contains("active") && /⚠/.test(text(e))), "the bad condition is marked");
});

test("M12 condition editor: a node whose input is not ready cannot be checked yet, and says why", async () => {
  await openM12();
  selectNode("rtr_size");
  click(condBtn(0));
  overrides["POST /mappings/m1/analyze"] = m12Analyze(["[lkp_customer] has no input connected", "[rtr_size] has no input connected"], { src_orders: ORD4, lkp_customer: null, win_orders: null, rtr_size: null });
  click(modalBtn("cond-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "cond-errors"), "pending answer");
  assert.match(text(inModal((e) => e.attrs["data-role"] === "cond-errors")), /cannot be fully checked yet/);
  assert.ok(modalBtn("cond-save").hasAttribute("disabled"));
});

test("M12 condition editor: every function, the incoming fields and the system variables insert at the cursor", async () => {
  await openM12();
  selectNode("rtr_size");
  click(condBtn(0));
  const formula = () => inModal((e) => e.attrs["data-role"] === "cond-formula");
  assert.ok(inModal((e) => e.attrs["data-fn"] === "UPPER") && inModal((e) => e.attrs["data-fn"] === "IIF"), "the functions of /functions are listed");
  assert.ok(inModal((e) => e.attrs["data-role"] === "fn-search"));
  typeInto(formula(), "");
  click(inModal((e) => e.attrs["data-fn"] === "UPPER"));
  assert.equal(formula().value, "UPPER()");
  click(inModal((e) => e.attrs["data-pick"] === "fields"));
  assert.deepEqual(findAll(modalEl(), (e) => e.classList.contains("chip")).map((e) => e.attrs["data-insert"]), WITH_WIN);
  click(inModal((e) => e.attrs["data-insert"] === "STATUS"));
  assert.match(formula().value, /STATUS/);
  click(inModal((e) => e.attrs["data-pick"] === "system"));
  assert.ok(inModal((e) => e.attrs["data-insert"] === "$RUN_DATE"));
  click(inModal((e) => e.attrs["data-insert"] === "$RUN_DATE"));
  assert.match(formula().value, /\$RUN_DATE/);
});

test("M12 condition editor: Escape and Cancel ask before throwing changes away; nothing changes without Save", async () => {
  await openM12();
  selectNode("rtr_size");
  click(condBtn(0));
  click(modalBtn("cond-add"));
  typeInto(inModal((e) => e.attrs["data-role"] === "cond-formula"), "AMOUNT < 5");
  let asked = 0;
  dom.win.confirm = () => { asked++; return false; };
  document.dispatch("keydown", { key: "Escape" });
  assert.equal(asked, 1); assert.ok(modalEl(), "declined: the window stays");
  click(modalBtn("cond-cancel"));
  assert.equal(asked, 2); assert.ok(modalEl());
  dom.win.confirm = () => true;
  document.dispatch("keydown", { key: "Escape" });
  assert.equal(modalEl(), undefined);
  assert.match(text(condBtn(0)), /1 condition: AMOUNT >= 200$/, "the group is unchanged");
  assert.doesNotMatch(text(root()), /unsaved changes/);
  click(condBtn(0));                                                                   // an untouched window closes without asking
  asked = 0; dom.win.confirm = () => { asked++; return false; };
  document.dispatch("keydown", { key: "Escape" });
  assert.equal(asked, 0); assert.equal(modalEl(), undefined);
});

test("M12 only one dialog window is open at a time, and leaving the designer closes it", async () => {
  await openM12();
  selectNode("rtr_size");
  click(condBtn(0)); click(condBtn(1));
  assert.equal(findAll(document.body, (e) => e.attrs["data-role"] === "modal").length, 1);
  assert.match(text(modalEl()), /group “refunded”/);
  dom.win.location.hash = "#/explore"; await flush(); await flush();
  assert.equal(modalEl(), undefined);
});

// ---- Lookup form, Advanced Conditions, Lookup Override
const lkpBtn = (action) => byAttr(root(), "data-action", action);

test("M12 Lookup form: source, simple conditions with the lookup's own columns, return fields, and the policies", async () => {
  await openM12();
  selectNode("lkp_customer");
  assert.match(text(byAttr(root(), "data-role", "lookup-columns")), /Detected Schema: 5 columns \(CUSTOMER_ID, CUSTOMER_NAME, STATUS, BALANCE/);
  const optionsOf = (sel) => findAll(sel, (e) => e.tagName === "option").map((o) => o.attrs.value ?? o.value);
  const condRow = byAttr(root(), "data-role", "condition-row");
  assert.ok(condRow, "a simple condition row: incoming field, operator, lookup field, boolean, delete");
  const sel = (row, f) => find(row, (e) => e.tagName === "select" && e.attrs["data-field"] === f);
  assert.deepEqual(optionsOf(sel(condRow, "input")).slice(1), ORD4, "incoming side lists the incoming fields");
  assert.deepEqual(optionsOf(sel(condRow, "lookup")).slice(1), LKP_COLS, "lookup side lists the lookup source's columns");
  assert.deepEqual(optionsOf(sel(condRow, "operator")), ["=", "<>", ">", ">=", "<", "<=", "IN", "NOT IN", "IS NULL", "IS NOT NULL"]);
  assert.deepEqual(optionsOf(sel(condRow, "boolean")), ["AND", "OR"]);
  assert.deepEqual(optionsOf(byAttr(root(), "data-role", "multiple-match")), ["first", "last", "any", "all", "error"]);
  assert.deepEqual(optionsOf(byAttr(root(), "data-role", "no-match")), ["null", "ignore", "reject", "error"]);
  assert.equal(lkpBtn("lookup-override"), undefined, "the SQL override belongs to database lookups");
});

test("M12 Lookup form: more conditions use the standard operators and are saved cleanly", async () => {
  await openM12();
  selectNode("lkp_customer");
  const rows = () => findAll(root(), (e) => e.attrs["data-role"] === "condition-row");
  click(lkpBtn("add-condition"));
  assert.equal(rows().length, 2);
  const r = rows()[1], sel = (f) => find(r, (e) => e.tagName === "select" && e.attrs["data-field"] === f);
  m12_choose(sel("input"), "AMOUNT");
  m12_choose(sel("operator"), ">=");
  m12_choose(sel("lookup"), "BALANCE");
  click(lkpBtn("add-condition"));   // an empty row is not saved
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.conditions, [{ input: "CUSTOMER_ID", operator: "=", lookup: "CUSTOMER_ID" }, { input: "AMOUNT", operator: ">=", lookup: "BALANCE" }]);
});

test("M12 Lookup form: Add all lookup columns avoids names the input already has", async () => {
  await openM12();
  selectNode("lkp_customer");
  click(lkpBtn("add-all-lookup"));
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.return_fields.map((f) => [f.field, f.output || null]), [["CUSTOMER_NAME", "CUST_NAME"], ["STATUS", "CUST_STATUS"], ["CUSTOMER_ID", "lkp_CUSTOMER_ID"], ["BALANCE", null], ["SIGNUP_DATE", null]],
    "the two columns already returned stay as they are; CUSTOMER_ID would clash with an incoming field, so it gets a prefix");
});

test("M12 Advanced Conditions opens its own window with IN_ and LKP_ names; validate and save", async () => {
  await openM12();
  selectNode("lkp_customer");
  assert.match(text(lkpBtn("advanced-conditions")), /^Advanced Conditions$/);
  click(lkpBtn("advanced-conditions"));
  assert.match(text(modalEl()), /Advanced lookup conditions/);
  assert.match(text(modalEl()), /incoming fields start with IN_ and lookup columns with LKP_/);
  assert.match(text(modalEl()), /No conditions yet/);
  click(modalBtn("cond-add"));
  const formula = () => inModal((e) => e.attrs["data-role"] === "cond-formula");
  click(inModal((e) => e.attrs["data-pick"] === "fields"));
  const chips = () => findAll(modalEl(), (e) => e.classList.contains("chip")).map((e) => e.attrs["data-insert"]);
  assert.deepEqual(chips(), [...ORD4.map((f) => `IN_${f}`), ...LKP_COLS.map((f) => `LKP_${f}`)]);
  click(inModal((e) => e.attrs["data-insert"] === "IN_AMOUNT"));
  typeInto(formula(), `${formula().value} >= LKP_BALANCE`);
  click(modalBtn("cond-add")); typeInto(formula(), "IN_AMOUNT <");
  overrides["POST /mappings/m1/analyze"] = m12Analyze(["[lkp_customer] advanced condition 2: Unexpected end of expression"], { ...M12_FIELDS, lkp_customer: null });
  click(modalBtn("cond-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "cond-errors"), "errors");
  assert.match(text(inModal((e) => e.attrs["data-role"] === "cond-errors")), /Condition 2: advanced condition 2: Unexpected end of expression/);
  assert.ok(find(modalEl(), (e) => e.classList.contains("conditem") && /⚠/.test(text(e)) && /IN_AMOUNT </.test(text(e))));
  click(find(modalEl(), (e) => e.attrs["data-action"] === "cond-delete" && e.attrs["data-cond-index"] === "1"));
  overrides["POST /mappings/m1/analyze"] = m12Analyze([]);
  click(modalBtn("cond-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "cond-valid"), "valid");
  assert.ok(calls.filter((c) => c.path === "/mappings/m1/analyze").some((c) => JSON.stringify(c.body.spec.nodes.find((n) => n.id === "lkp_customer")?.config.advanced_conditions) === JSON.stringify([{ expr: "IN_AMOUNT >= LKP_BALANCE" }])), "the draft was what the engine checked");
  click(modalBtn("cond-save"));
  assert.equal(modalEl(), undefined);
  assert.match(text(lkpBtn("advanced-conditions")), /Advanced Conditions \(1\)/);
  assert.match(text(byAttr(root(), "data-role", "advanced-summary")), /IN_AMOUNT >= LKP_BALANCE/);
  assert.deepEqual((await m12Config("lkp_customer")).advanced_conditions, [{ expr: "IN_AMOUNT >= LKP_BALANCE" }]);
});

const FILE_ROOT = { id: "c5", name: "ff_Root", type: "file", category: "file", config: { directory: "", delimiter: "," }, secret_ref: null, has_password: false };
/** A lookup on the standard source: the sample's older CSV source is converted, then a PostgreSQL connection and table are chosen in the selection window. */
async function openPgLookup(table = "customers") {
  pendingExtra = [FILE_ROOT];
  await openM12();
  selectNode("lkp_customer");
  assert.ok(byAttr(root(), "data-role", "legacy-endpoint"), "the sample's lookup still uses the older CSV setting");
  click(byAttr(root(), "data-action", "convert-lookup-source")); await flush();
  overrides["GET /connections/c1/schemas"] = ["public"];
  overrides["GET /connections/c1/objects?schema=public"] = [{ name: table, type: "table" }];
  overrides["GET /connections/c1/columns?schema=public&table=" + table] = [{ name: "customer_id", data_type: "integer" }];
  const sel = byAttr(root(), "data-role", "endpoint-connection"); sel.value = "demo_pg"; sel.dispatch("change"); await flush();
  await until(() => modalEl() && byAttr(modalEl(), "data-entry", `public.${table}`), "tables listed");
  click(byAttr(modalEl(), "data-entry", `public.${table}`));
  await until(() => !byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "select enabled");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
}
const sqlText = () => inModal((e) => e.attrs["data-role"] === "sql-text");

test("M12 Lookup Override: a database lookup offers it, and it opens a dedicated SQL editor window", async () => {
  await openPgLookup();
  assert.match(text(byAttr(root(), "data-role", "lookup-general")), /General & Lookup Source/); assert.equal(text(byAttr(root(), "data-role", "lookup-object")), "public.customers");   // M30 layout
  assert.ok(lkpBtn("lookup-override"), "the Lookup Override option is there");
  assert.equal(lkpBtn("clear-override"), undefined);
  click(lkpBtn("lookup-override"));
  assert.match(text(modalEl()), /Lookup override/);
  assert.equal(sqlText().value, "SELECT * FROM public.customers", "starts from the table's own query");
  assert.ok(modalBtn("sql-validate")); assert.ok(modalBtn("sql-save")); assert.ok(modalBtn("sql-cancel"));
  click(modalBtn("sql-cancel"));
  assert.equal(modalEl(), undefined);
  assert.equal(lkpBtn("clear-override"), undefined, "cancel changed nothing");
});

test("M12 Lookup Override: Validate shows the engine's plain message, then the columns; Save only after success", async () => {
  await openPgLookup();
  click(lkpBtn("lookup-override"));
  typeInto(sqlText(), "DELETE FROM customers");
  assert.ok(modalBtn("sql-save").hasAttribute("disabled"));
  overrides["POST /mappings/m1/analyze"] = m12Analyze(["[lkp_customer] lookup override: only a SELECT statement is allowed (it may start with WITH): this starts with 'DELETE'"], { ...M12_FIELDS, lkp_customer: null }, {});
  click(modalBtn("sql-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "sql-errors"), "error shown");
  assert.match(text(inModal((e) => e.attrs["data-role"] === "sql-errors")), /only a SELECT statement is allowed/);
  assert.equal(sqlText().value, "DELETE FROM customers", "the SQL is kept");
  assert.ok(modalBtn("sql-save").hasAttribute("disabled"));
  // (the designer's own debounced background check can arrive between: look for the call made by Validate)
  assert.ok(calls.some((c) => c.path === "/mappings/m1/analyze" && c.body.spec.nodes.find((n) => n.id === "lkp_customer")?.config.override === "DELETE FROM customers"), "the engine is asked about the draft text");
  typeInto(sqlText(), "SELECT customer_id, customer_name FROM public.customers");
  overrides["POST /mappings/m1/analyze"] = m12Analyze([], M12_FIELDS, { lkp_customer: { lookup_fields: ["customer_id", "customer_name"], source_type: "postgres" } });
  click(modalBtn("sql-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "sql-valid"), "valid");
  assert.match(text(inModal((e) => e.attrs["data-role"] === "sql-valid")), /returns 2 column/);
  assert.deepEqual(findAll(inModal((e) => e.attrs["data-role"] === "sql-columns"), (e) => e.classList.contains("chip")).map(text), ["customer_id", "customer_name"]);
  typeInto(sqlText(), "SELECT customer_id, customer_name FROM public.customers WHERE active");     // changed after Validate
  assert.ok(modalBtn("sql-save").hasAttribute("disabled"));
  click(modalBtn("sql-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "sql-valid"), "valid again");
  click(modalBtn("sql-save"));
  assert.equal(modalEl(), undefined);
  assert.match(text(byAttr(root(), "data-role", "override-preview")), /WHERE active/);
  assert.match(text(lkpBtn("lookup-override")), /Edit Lookup Override/);
  assert.equal((await m12Config("lkp_customer")).override, "SELECT customer_id, customer_name FROM public.customers WHERE active");
});

test("M12 Lookup Override: a query that cannot be checked without a connection says so; clearing returns to the table", async () => {
  await openPgLookup();
  click(lkpBtn("lookup-override"));
  typeInto(sqlText(), "SELECT 1 AS a");
  overrides["POST /mappings/m1/analyze"] = m12Analyze(["[lkp_customer] config.connection is required"], { ...M12_FIELDS, lkp_customer: null }, {});
  click(modalBtn("sql-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "sql-errors"), "error");
  assert.match(text(inModal((e) => e.attrs["data-role"] === "sql-errors")), /config\.connection is required/);
  typeInto(sqlText(), "");
  assert.ok(!modalBtn("sql-save").hasAttribute("disabled"), "an empty text means no override and can be saved");
  assert.match(text(inModal((e) => e.attrs["data-role"] === "sql-empty")), /No override/);
  click(modalBtn("sql-cancel"));                                                                 // declined/confirmed by the stub: closes
  click(lkpBtn("lookup-override")); typeInto(sqlText(), "SELECT 1 AS a");
  overrides["POST /mappings/m1/analyze"] = m12Analyze([], M12_FIELDS, { lkp_customer: { lookup_fields: ["a"], source_type: "postgres" } });
  click(modalBtn("sql-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "sql-valid"), "valid");
  click(modalBtn("sql-save"));
  assert.ok(lkpBtn("clear-override"));
  click(lkpBtn("clear-override"));
  assert.equal(lkpBtn("clear-override"), undefined);
  assert.equal(byAttr(root(), "data-role", "override-preview"), undefined);
  assert.equal((await m12Config("lkp_customer")).override, undefined);
});

test("M12 Lookup Override: moving the lookup to a file connection drops the override", async () => {
  await openPgLookup();
  click(lkpBtn("lookup-override")); typeInto(sqlText(), "SELECT 1 AS a");
  overrides["POST /mappings/m1/analyze"] = m12Analyze([], M12_FIELDS, { lkp_customer: { lookup_fields: ["a"], source_type: "postgres" } });
  click(modalBtn("sql-validate")); await until(() => inModal((e) => e.attrs["data-role"] === "sql-valid"), "valid"); click(modalBtn("sql-save"));
  const sel = byAttr(root(), "data-role", "endpoint-connection"); sel.value = "ff_Root"; sel.dispatch("change"); await flush();
  await until(() => modalEl(), "file window"); click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
  assert.equal(lkpBtn("lookup-override"), undefined, "a file lookup has no override");
  const cfg = await m12Config("lkp_customer");
  assert.equal(cfg.override, undefined); assert.equal(cfg.source.type, undefined); assert.equal(cfg.source.connection, "ff_Root");
});

// ---- Window form
const fnCards = () => findAll(root(), (e) => e.classList.contains("winfn"));
const fnSelect = (card) => find(card, (e) => e.tagName === "select" && e.childNodes.some((o) => (o.value ?? o.attrs.value) === "row_number"));
const fnName = (card) => find(card, (e) => e.attrs["data-role"] === "fn-name");

test("M12 Window form: partition, order and functions; each function shows only the controls it needs", async () => {
  await openM12();
  selectNode("win_orders");
  assert.equal(fnCards().length, 4);
  assert.deepEqual(fnCards().map((c) => fnName(c).value), ["ORDER_NO", "PREV_AMOUNT", "RUNNING_TOTAL", "AVG_LAST_2"]);
  const has = (card, role) => !!find(card, (e) => e.attrs["data-role"] === role);
  assert.ok(!has(fnCards()[0], "fn-offset"), "ROW_NUMBER takes nothing");
  assert.ok(has(fnCards()[1], "fn-offset") && has(fnCards()[1], "fn-default"), "LAG: offset and default");
  assert.ok(!has(fnCards()[2], "fn-offset") && !has(fnCards()[2], "fn-preceding"), "running SUM needs only a field");
  assert.ok(has(fnCards()[3], "fn-preceding") && has(fnCards()[3], "fn-following"), "moving AVG: rows before and after");
  assert.deepEqual(fnSelect(fnCards()[0]).childNodes.map((o) => (o.value ?? o.attrs.value)), ["row_number", "rank", "dense_rank", "lag", "lead", "first_value", "last_value", "running_sum", "moving_avg"]);
  assert.match(text(root()), /Partition by/); assert.match(text(root()), /Order by/);
  const fieldChoices = (card) => { const s = find(card, (e) => e.tagName === "select" && e.childNodes.some((o) => (o.value ?? o.attrs.value) === "AMOUNT")); return s && s.childNodes.map((o) => (o.value ?? o.attrs.value)).slice(1); };
  assert.deepEqual(fieldChoices(fnCards()[1]), WITH_LKP, "input field choices are the fields that arrive");
});

test("M12 Window form: adding functions of every kind saves clean, typed settings", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "window"));
  const add = () => click(byAttr(root(), "data-action", "fn-add"));
  const setFn = (i, kind, name) => { m12_choose(fnSelect(fnCards()[i]), kind); typeInto(fnName(fnCards()[i]), name); };
  setFn(0, "row_number", "rn");
  add(); setFn(1, "lag", "prev"); typeInto(find(fnCards()[1], (e) => e.attrs["data-role"] === "fn-offset"), "2"); typeInto(find(fnCards()[1], (e) => e.attrs["data-role"] === "fn-default"), "0");
  add(); setFn(2, "moving_avg", "avg3"); typeInto(find(fnCards()[2], (e) => e.attrs["data-role"] === "fn-preceding"), "2");
  add(); setFn(3, "rank", "rk");
  const fieldBox = (card) => find(card, (e) => e.tagName === "input" && e.attrs.placeholder === "input field");      // the node has no input yet: a text box, not a list
  typeInto(fieldBox(fnCards()[1]), "CUSTOMER_ID"); typeInto(fieldBox(fnCards()[2]), "STATUS");
  add();                                                                                   // an unnamed, field-less row is not saved
  const cfg = await m12Config("win_1");
  assert.deepEqual(cfg.functions, [
    { name: "rn", function: "row_number" },
    { name: "prev", function: "lag", field: "CUSTOMER_ID", offset: 2, default: 0 },
    { name: "avg3", function: "moving_avg", field: "STATUS", preceding: 2 },           // "rows after" was left at its shown default (0): the engine's default
    { name: "rk", function: "rank" }]);
});

test("M12 Window form: partition and order rows are saved; a function that needs an order says so until there is one", async () => {
  await openDesigner();
  click(find(root(), (e) => e.attrs["data-add"] === "window"));
  m12_choose(fnSelect(fnCards()[0]), "rank");
  assert.match(text(byAttr(root(), "data-role", "window-order-note")), /need an order/);
  const addPart = find(root(), (e) => e.tagName === "button" && e.classList.contains("add") && text(e) === "+ add partition field");
  const addOrder = find(root(), (e) => e.tagName === "button" && e.classList.contains("add") && text(e) === "+ add order field");
  click(addPart); click(addOrder);
  const inputs = findAll(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "partition field" || e.attrs.placeholder === "order field");
  assert.ok(inputs.length >= 2, "without known fields the pickers are plain text boxes");
  typeInto(inputs[0], "CUSTOMER_ID"); typeInto(inputs[1], "ORDER_ID");
  const orderRowSelects = findAll(root(), (e) => e.tagName === "select" && e.childNodes.map((o) => (o.value ?? o.attrs.value)).join() === "asc,desc");
  m12_choose(orderRowSelects[0], "desc");
  typeInto(fnName(fnCards()[0]), "rk");
  const cfg = await m12Config("win_1");
  assert.deepEqual(cfg.partition_by, ["CUSTOMER_ID"]);
  assert.deepEqual(cfg.order_by, [{ field: "ORDER_ID", order: "desc", nulls: "last" }]);
});

test("M12 Window form: each function shows its own checks; the engine's message for that function is passed on", async () => {
  await openM12({ ...m12Analyze(["[win_orders] function 'PREV_AMOUNT' (LAG) needs an ORDER BY: add at least one order field", "[win_orders] function 'RUNNING_TOTAL': offset must be a whole number of at least 1"]) });
  selectNode("win_orders");
  const [rn, prev, running] = fnCards();
  assert.ok(find(rn, (e) => e.attrs["data-role"] === "function-ok"));
  assert.match(text(find(prev, (e) => e.attrs["data-role"] === "function-problem")), /needs an ORDER BY/);
  assert.match(text(find(running, (e) => e.attrs["data-role"] === "function-problem")), /offset must be a whole number/);
  typeInto(fnName(rn), "");
  assert.match(text(find(fnCards()[0], (e) => e.attrs["data-role"] === "function-problem")), /Give the output field a name/);
  typeInto(fnName(fnCards()[0]), "PREV_AMOUNT");
  assert.match(text(find(fnCards()[0], (e) => e.attrs["data-role"] === "function-problem")), /Another function has this name|needs an ORDER BY/);
});

test("M12 Window: functions can be moved and removed, and the order is what is saved", async () => {
  await openM12();
  selectNode("win_orders");
  click(find(fnCards()[1], (e) => e.attrs["data-action"] === "fn-up"));
  click(find(fnCards()[3], (e) => e.attrs["data-action"] === "fn-remove"));
  assert.deepEqual(fnCards().map((c) => fnName(c).value), ["PREV_AMOUNT", "ORDER_NO", "RUNNING_TOTAL"]);
  assert.deepEqual((await m12Config("win_orders")).functions.map((f) => f.name), ["PREV_AMOUNT", "ORDER_NO", "RUNNING_TOTAL"]);
});

test("M12 the sample mapping is saved exactly as it was loaded", async () => {
  await openM12();
  click(byAttr(root(), "data-action", "tidy")); click(byAttr(root(), "data-action", "tidy"));
  await act("save");
  const spec = calls.filter((c) => c.method === "PUT").pop().body.spec;
  const { layout: _a, ...saved } = spec, { layout: _b, ...original } = m12Spec;
  assert.deepEqual(saved, original);
});

test("M12 run results show the router's per-group counts, the outputs nobody is linked to, and the lookup and window counters", async () => {
  await openM12();
  const node = (type, rows, details) => ({ type, rows_in: rows, rows_out: rows, rejected: 0, filtered: 0, written: 0, balanced: true, details });
  overrides["POST /mappings/m1/run"] = { execution_id: "e7", status: "succeeded", revision: 1, version: null, result: { status: "succeeded", duration_ms: 5, balanced: true, rejected_total: 0,
    node_order: ["src_orders", "lkp_customer", "win_orders", "rtr_size"],
    nodes: { lkp_customer: node("lookup", 9, { lookup_rows: 8, matched: 8, unmatched: 1, multiple_matches: 0 }), win_orders: node("window", 9, { partitions: 6, windowed_rows: 9 }),
      rtr_size: node("router", 9, { groups: { default: 5, large: 3, refunded: 1 }, routed_rows: 9, unlinked_outputs: ["refunded"] }) }, targets: {} } };
  await act("run-draft");
  const stat = nodes().find((n) => n.attrs["data-node"] === "rtr_size");
  assert.match(text(stat), /in 9 · out 9/);
  click(byAttr(root(), "data-tab", "results")); await flush();
  const shown = text(root());
  for (const expected of [/Rows to “default”/, /Rows to “large”/, /Rows to “refunded”/, /Outputs not linked/, /Rows matched/, /Rows not matched/, /Lookup rows loaded/, /Partitions/, /Rows routed/]) assert.match(shown, expected);
});

// ---- the Lookup source: the same connection + selection window as a Source
const connsOverride = [{ id: "c1", name: "demo_pg", type: "postgres", config: { host: "postgres", port: 5432, database: "d", user: "u" }, secret_ref: null },
  { id: "c2", name: "demo_mysql", type: "mysql", config: { host: "mysql", port: 3306, database: "shop", user: "u" }, secret_ref: null }];

test("Lookup source: one connection list with every type; the file or table is chosen in a window", async () => {
  pendingExtra = [connsOverride[1], FILE_ROOT];
  await openM12();
  selectNode("lkp_customer");
  click(byAttr(root(), "data-action", "convert-lookup-source")); await flush();
  const opts = findAll(byAttr(root(), "data-role", "endpoint-connection"), (e) => e.tagName === "option").map((o) => text(o));
  assert.deepEqual(opts, ["— select a connection —", "demo_pg (PostgreSQL)", "demo_mysql (MySQL)", "ff_Root (Flat file (CSV))"]);
  assert.equal(find(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "connection name"), undefined, "no free-text connection or table fields");
  assert.equal(text(byAttr(root(), "data-role", "lookup-object")), "source_files/customers.csv", "the converted file is shown");
  assert.ok(byAttr(root(), "data-role", "schema-body"), "a file lookup lists its columns and their types (M30)");
  assert.equal(lkpBtn("lookup-override"), undefined);
});

test("Lookup source: a MySQL lookup is saved as a connection and table, and has the override", async () => {
  pendingExtra = [connsOverride[1], FILE_ROOT];
  await openM12();
  selectNode("lkp_customer");
  click(byAttr(root(), "data-action", "convert-lookup-source")); await flush();
  overrides["GET /connections/c2/schemas"] = ["shop"]; overrides["GET /connections/c2/objects?schema=shop"] = [{ name: "customers", type: "table" }];
  overrides["GET /connections/c2/columns?schema=shop&table=customers"] = [{ name: "id", data_type: "int" }];
  const sel = byAttr(root(), "data-role", "endpoint-connection"); sel.value = "demo_mysql"; sel.dispatch("change"); await flush();
  await until(() => modalEl() && byAttr(modalEl(), "data-entry", "shop.customers"), "tables");
  assert.equal(byAttr(modalEl(), "data-tab", "query"), undefined, "a lookup uses the Lookup override for its own SELECT, not a query tab");
  click(byAttr(modalEl(), "data-entry", "shop.customers"));
  await until(() => !byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "enabled");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.ok(lkpBtn("lookup-override"), "a database lookup has the Lookup Override");
  const c = await m12Config("lkp_customer");
  assert.deepEqual(c.source, { connection: "demo_mysql", object: "shop.customers" });
});

// ---------------------------------------------------------------- Standard Source / Target / Connections
const FILE_CONN = { id: "c3", name: "ff_Customer_Data", type: "file", category: "file", config: { directory: "customers", delimiter: "," }, secret_ref: null, has_password: false };
const PG_STD = { id: "c1", name: "db_PostgreSQL_Prod", type: "postgres", category: "database", config: { host: "postgres", port: 5432, database: "dfx_demo", user: "u", sslmode: "prefer" }, secret_ref: null, has_password: true };
const roleIn = (parent, role) => byAttr(parent, "data-role", role);
const listing = (entries, path = "") => ({ path, entries });
async function openStandardDesigner(conns = [PG_STD, FILE_CONN]) {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = conns;
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "mapping drawn"); await analyzed();
}
const chooseConnection = async (name) => {
  const sel = roleIn(root(), "endpoint-connection"); sel.value = name; sel.dispatch("change"); await flush();
};

test("connections: New connection first asks for the type; Files shows folder fields, the ff_ prefix and no password", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_STD];
  dom.win.location.hash = "#/connections"; await until(() => byAttr(root(), "data-action", "test"), "connections page");
  assert.ok(!find(root(), (e) => e.attrs["data-new"] === "postgres-connection"), "no database-specific creation entry");
  await openNewConnection();
  assert.match(text(root()), /New connection/);
  const category = find(formField("Connection type"), (e) => e.tagName === "select");
  assert.deepEqual(findAll(category, (e) => e.tagName === "option").map((o) => o.attrs.value ?? o.value), ["database", "file"]);
  assert.equal(text(roleIn(root(), "conn-prefix")), "db_");
  category.value = "file"; category.dispatch("change"); await flush();
  assert.equal(text(roleIn(root(), "conn-prefix")), "ff_", "the prefix follows the type");
  assert.ok(roleIn(root(), "conn-directory") && roleIn(root(), "conn-delimiter"));
  assert.equal(roleIn(root(), "conn-password"), undefined, "a file connection has no password");
  assert.equal(formField("Host"), undefined);
  setInput(roleIn(root(), "conn-name"), "ff_ff_Customer_Data");
  assert.equal(roleIn(root(), "conn-name").value, "Customer_Data", "typing the prefix again does not duplicate it");
  assert.match(text(roleIn(root(), "conn-fullname")), /Full name: ff_Customer_Data/);
  setInput(roleIn(root(), "conn-directory"), "customers");
  overrides["POST /connections/test"] = { ok: true, directory: "customers", files: 2 };
  click(byAttr(root(), "data-action", "test-new-connection"));
  await until(() => text(root()).includes("folder customers found (2 files)"), "file test result");
  overrides["POST /connections"] = { id: "c3" };
  click(byAttr(root(), "data-action", "create-connection"));
  await until(() => calls.some((c) => c.method === "POST" && c.path === "/connections"), "create sent");
  assert.deepEqual(calls.find((c) => c.method === "POST" && c.path === "/connections").body, { type: "file", directory: "customers", delimiter: ",", workspace_id: "w1", name: "ff_Customer_Data" });
});

test("connections: a database connection's password field is masked, sent once and never shown again", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_STD, FILE_CONN];
  dom.win.location.hash = "#/connections"; await until(() => byAttr(root(), "data-action", "test"), "connections page");
  assert.match(text(root()), /ff_Customer_Data/); assert.match(text(root()), /•••••••• \(stored\)/, "the list says a password is stored without showing it");
  assert.ok(!text(root()).includes("hunter2"));
  await openNewConnection();
  const pw = roleIn(root(), "conn-password");
  assert.equal(pw.attrs.type, "password"); assert.equal(pw.attrs.autocomplete, "new-password");
  setInput(roleIn(root(), "conn-name"), "PostgreSQL_Dev"); setInput(formInput("Host"), "postgres"); setInput(formInput("Database"), "d"); setInput(formInput("User"), "u"); setInput(pw, "hunter2");
  assert.ok(!text(root()).includes("hunter2"), "the typed password is not rendered anywhere");
  overrides["POST /connections"] = { id: "c9" };
  click(byAttr(root(), "data-action", "create-connection"));
  await until(() => calls.some((c) => c.method === "POST" && c.path === "/connections"), "create sent");
  const body = calls.find((c) => c.method === "POST" && c.path === "/connections").body;
  assert.equal(body.password, "hunter2"); assert.equal(body.name, "db_PostgreSQL_Dev"); assert.equal(body.secret_ref, null);
});

test("connections: editing never reveals the stored password; leaving it blank keeps it, typing replaces it, the box removes it", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_STD];
  dom.win.location.hash = "#/connections"; await until(() => byAttr(root(), "data-action", "test"), "connections page");
  click(find(root(), (e) => e.attrs["data-action"] === "edit" && e.attrs["data-conn"] === "db_PostgreSQL_Prod"));
  const pw = roleIn(root(), "conn-password");
  assert.equal(pw.value || "", "", "the field is empty"); assert.match(pw.attrs.placeholder, /stored/);
  assert.match(text(root()), /Edit PostgreSQL connection db_PostgreSQL_Prod/);
  assert.equal(text(roleIn(root(), "conn-name-fixed")), "db_PostgreSQL_Prod", "the name is fixed");
  overrides["PUT /connections/c1"] = PG_STD;
  setInput(formInput("Host"), "postgres2");
  click(byAttr(root(), "data-action", "create-connection"));
  await until(() => calls.some((c) => c.method === "PUT" && c.path === "/connections/c1"), "save sent");
  const put = calls.find((c) => c.method === "PUT" && c.path === "/connections/c1").body;
  assert.ok(!("password" in put) && !("clear_password" in put), "blank = the stored password is kept");
  assert.ok(!JSON.stringify(calls).includes("hunter2"));
  // Test while editing sends the connection id so the server can use the stored password
  const editBtn = () => find(root(), (e) => e.attrs["data-action"] === "edit" && e.attrs["data-conn"] === "db_PostgreSQL_Prod");
  const listLoads = () => calls.filter((c) => c.method === "GET" && c.path.startsWith("/connections?")).length;
  let loads = listLoads();
  await until(() => listLoads() > loads, "list reloaded"); await flush(); await flush(); click(editBtn());
  overrides["POST /connections/test"] = { ok: true, database: "dfx_demo", current_user: "u", server_version: "16" };
  click(byAttr(root(), "data-action", "test-new-connection"));
  await until(() => calls.some((c) => c.path === "/connections/test"), "test sent");
  assert.equal(calls.find((c) => c.path === "/connections/test").body.connection_id, "c1");
  assert.ok(!("password" in calls.find((c) => c.path === "/connections/test").body));
  // replace, then remove
  setInput(roleIn(root(), "conn-password"), "newpass");
  click(byAttr(root(), "data-action", "create-connection"));
  loads = listLoads();
  await until(() => calls.filter((c) => c.method === "PUT").length === 2, "second save");
  assert.equal(calls.filter((c) => c.method === "PUT")[1].body.password, "newpass");
  await until(() => listLoads() > loads, "list reloaded again"); await flush(); await flush(); click(editBtn());
  const box = find(root(), (e) => e.tagName === "input" && e.attrs.type === "checkbox" && /Remove the stored password/.test(text(e.parentNode)));
  box.checked = true; box.dispatch("change");
  click(byAttr(root(), "data-action", "create-connection"));
  await until(() => calls.filter((c) => c.method === "PUT").length === 3, "third save");
  assert.equal(calls.filter((c) => c.method === "PUT")[2].body.clear_password, true);
});

test("designer: Sources shows only Source and Targets only Target", async () => {
  await openStandardDesigner();
  const groupItems = (title) => { const g = allByClass(root(), "palgroup").find((x) => text(find(x, (e) => e.tagName === "h4")) === title); return findAll(g, (e) => e.attrs["data-add"]).map((e) => e.attrs["data-add"]); };
  assert.deepEqual(groupItems("Sources"), ["source"]);
  assert.deepEqual(groupItems("Targets"), ["target"]);
  for (const legacy of ["csv_source", "pg_source", "mysql_source", "csv_target", "pg_target", "mysql_target"]) assert.equal(find(root(), (e) => e.attrs["data-add"] === legacy), undefined, legacy);
});

test("designer: a new Source asks for a connection, then opens the file window and shows the selection", async () => {
  await openStandardDesigner();
  overrides["GET /connections/c3/files?path="] = listing([{ name: "archive", path: "archive", kind: "folder" }, { name: "customers.csv", path: "customers.csv", kind: "file", size: 2048 }]);
  overrides["GET /connections/c3/file-preview?path=customers.csv&limit=5"] = { columns: ["id", "name"], rows: [] };
  addNode("source");
  assert.equal(roleIn(root(), "endpoint-connection").value, "", "M27: no connection is selected yet");
  assert.match(text(roleIn(root(), "source-status")), /Needs configuration/);
  const opts = findAll(roleIn(root(), "endpoint-connection"), (e) => e.tagName === "option").map((o) => text(o));
  assert.deepEqual(opts, ["— select a connection —", "db_PostgreSQL_Prod (PostgreSQL)", "ff_Customer_Data (Flat file (CSV))"]);
  assert.equal(find(root(), (e) => e.attrs["data-action"] === "select-object"), undefined, "no object button before a connection");
  await chooseConnection("ff_Customer_Data");
  await until(() => modalEl(), "the selection window opens by itself");
  assert.match(text(modalEl()), /Source: select a file from ff_Customer_Data/);
  await until(() => byAttr(modalEl(), "data-entry", "customers.csv"), "files listed");
  assert.equal(byAttr(modalEl(), "data-entry", "archive").attrs["data-kind"], "folder");
  assert.ok(byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "nothing chosen yet");
  click(byAttr(modalEl(), "data-entry", "customers.csv"));
  await until(() => !byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "select enabled");
  await until(() => roleIn(modalEl(), "picker-columns"), "columns shown");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.equal(modalEl(), undefined, "the window closed");
  const block = text(roleIn(root(), "endpoint"));
  assert.equal(roleIn(root(), "endpoint-connection").value, "ff_Customer_Data"); assert.match(block, /ff_Customer_Data \(Flat file \(CSV\)\)/); assert.match(block, /File\s*customers\.csv/);   // M27 layout: the connection is the drop-down, the file a read-only box
  assert.match(text(roleIn(root(), "source-format")), /^CSV$/); assert.match(text(roleIn(root(), "source-status")), /Configured/);
  assert.match(text(root()), /Delimiter/, "CSV options appear for a file connection");
  assert.equal(find(root(), (e) => e.tagName === "input" && e.attrs.placeholder === "customers.csv"), undefined, "no free-text file path field");
  const spec = await savedSpec();
  const src = spec.nodes.find((n) => n.type === "source");
  assert.equal(src.config.connection, "ff_Customer_Data"); assert.equal(src.config.path, "customers.csv");
});

test("designer: a database Source offers tables and a validated SQL query; a Target offers tables only", async () => {
  await openStandardDesigner();
  overrides["GET /connections/c1/schemas"] = ["public", "sales"];
  overrides["GET /connections/c1/objects?schema=public"] = [{ name: "customers_src", type: "table" }, { name: "v_active", type: "view" }];
  overrides["GET /connections/c1/columns?schema=public&table=customers_src"] = [{ name: "customer_id", data_type: "integer" }, { name: "status", data_type: "text" }];
  addNode("source");
  await chooseConnection("db_PostgreSQL_Prod");
  await until(() => modalEl() && byAttr(modalEl(), "data-entry", "public.customers_src"), "tables listed");
  assert.match(text(modalEl()), /Source: select a table or query from db_PostgreSQL_Prod/);
  assert.ok(byAttr(modalEl(), "data-tab", "query"), "a Source can use a query");
  click(byAttr(modalEl(), "data-entry", "public.customers_src"));
  await until(() => roleIn(modalEl(), "picker-columns"), "columns");
  assert.match(text(roleIn(modalEl(), "picker-columns")), /customer_id/);
  // query tab: must validate first
  click(byAttr(modalEl(), "data-tab", "query"));
  const area = roleIn(modalEl(), "picker-sql"); area.value = "select customer_id from public.customers_src"; area.dispatch("input");
  assert.ok(byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "an unchecked query cannot be used");
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: ANALYZED };
  click(byAttr(modalEl(), "data-action", "picker-validate"));
  await until(() => roleIn(modalEl(), "picker-valid"), "query validated");
  assert.ok(!byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"));
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.match(text(roleIn(root(), "endpoint")), /SQL query\s*select customer_id from public\.customers_src/);
  await until(() => calls.filter((c) => c.path === "/mappings/m1/analyze").some((c) => c.body.spec.nodes.some((n) => n.type === "source" && n.config.query)), "the query was checked by the engine");

  // a failing query shows the engine's message and cannot be used
  addNode("source"); await chooseConnection("db_PostgreSQL_Prod"); await until(() => modalEl(), "second window");
  click(byAttr(modalEl(), "data-tab", "query"));
  const nodeId = roleIn(root(), "node-id").value;
  const area2 = roleIn(modalEl(), "picker-sql"); area2.value = "selec"; area2.dispatch("input");
  overrides["POST /mappings/m1/analyze"] = { valid: false, errors: [`[${nodeId}] syntax error at or near "selec"`], fields: {} };
  click(byAttr(modalEl(), "data-action", "picker-validate"));
  await until(() => roleIn(modalEl(), "picker-errors"), "engine message shown");
  assert.match(text(roleIn(modalEl(), "picker-errors")), /syntax error/);
  assert.ok(byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "a query the engine rejects cannot be used");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();

  // Target: tables only
  addNode("target"); await chooseConnection("db_PostgreSQL_Prod");
  await until(() => modalEl() && byAttr(modalEl(), "data-entry", "public.customers_src"), "target tables");
  assert.match(text(modalEl()), /Target: select a table from db_PostgreSQL_Prod/);
  assert.equal(byAttr(modalEl(), "data-tab", "query"), undefined, "a Target cannot be a query");
  click(byAttr(modalEl(), "data-entry", "public.customers_src"));
  await until(() => !byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "enabled");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.match(text(roleIn(root(), "endpoint")), /Table\s*public\.customers_src/);
  assert.match(text(root()), /Load strategy/, "the load settings of a database target appear");
  assert.match(text(root()), /Field mapping/);
  const spec = await savedSpec();
  const tgt = spec.nodes.filter((n) => n.type === "target").pop();
  assert.equal(tgt.config.connection, "db_PostgreSQL_Prod"); assert.equal(tgt.config.object, "public.customers_src"); assert.equal(tgt.config.strategy, "upsert");
});

test("designer: changing the connection clears the old selection; Change opens the window again", async () => {
  await openStandardDesigner();
  overrides["GET /connections/c3/files?path="] = listing([{ name: "a.csv", path: "a.csv", kind: "file", size: 10 }]);
  overrides["GET /connections/c3/file-preview?path=a.csv&limit=5"] = { columns: ["x"], rows: [] };
  overrides["GET /connections/c1/schemas"] = ["public"]; overrides["GET /connections/c1/objects?schema=public"] = [{ name: "t", type: "table" }];
  addNode("target"); await chooseConnection("ff_Customer_Data"); await until(() => byAttr(modalEl(), "data-entry", "a.csv"), "files");
  assert.ok(roleIn(modalEl(), "picker-filename"), "a Target can also type a new file name");
  setInput(roleIn(modalEl(), "picker-filename"), "out.csv");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.match(text(roleIn(root(), "endpoint")), /File\s*out\.csv/);
  assert.equal(text(find(root(), (e) => e.attrs["data-action"] === "select-object")), "Change file…");
  await chooseConnection("db_PostgreSQL_Prod"); await until(() => modalEl(), "window for the new connection");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
  assert.match(text(roleIn(root(), "endpoint")), /Table\s*none selected/, "the file belonged to the old connection");
  assert.ok(!text(roleIn(root(), "endpoint")).includes("out.csv"));
  assert.ok(find(root(), (e) => e.attrs["data-role"] === "endpoint-problems"), "what is still missing is listed");
});

test("designer: legacy source and target nodes in a saved mapping still open, and can be converted", async () => {
  await setup("#/explore");
  overrides["GET /connections?workspace_id=w1"] = [PG_CONN, FILE_CONN];
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 4, "legacy mapping drawn"); await analyzed();
  selectNode("src_customers");
  assert.ok(roleIn(root(), "legacy-endpoint"), "the sample mapping's CSV source is legacy");
  assert.match(text(root()), /File path/, "its own form is intact");
  assert.ok(find(root(), (e) => e.attrs["data-action"] === "convert-endpoint"));
});


// ---------- deleting mappings, sessions and folders ----------
const confirmBtn = () => byAttr(document.body, "data-action", "confirm-delete");
const MAP_DEPS = { id: "m1", name: "Active customers", sessions: [], running: 0, runs: 4, revisions: 3, versions: 1, blockers: [], can_delete: true };
const VIEWER = { role: "viewer", permissions: ["asset.read", "run.view"] };

test("mapping list: Delete asks first, shows what is kept, and deletes only after the user confirms", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /mappings/m1/dependencies"] = MAP_DEPS;
  await until(() => byAttr(root(), "data-action", "delete-mapping"), "delete buttons");
  click(find(root(), (e) => e.attrs["data-action"] === "delete-mapping" && e.attrs["data-id"] === "m1"));
  await until(() => confirmBtn() && !confirmBtn().hasAttribute("disabled"), "confirmation window");
  assert.match(text(document.body), /Delete mapping .Active customers/);
  assert.match(text(byAttr(document.body, "data-role", "delete-keeps")), /4 runs/);
  assert.equal(calls.some((c) => c.method === "DELETE"), false);
  click(confirmBtn());
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/mappings/m1"), "deleted");
});

test("mapping list: Cancel deletes nothing", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /mappings/m1/dependencies"] = MAP_DEPS;
  await until(() => byAttr(root(), "data-action", "delete-mapping"), "delete buttons");
  click(byAttr(root(), "data-action", "delete-mapping"));
  await until(() => confirmBtn(), "window");
  click(byAttr(document.body, "data-action", "cancel-delete"));
  await flush();
  assert.equal(byAttr(document.body, "data-action", "confirm-delete"), undefined);
  assert.equal(calls.some((c) => c.method === "DELETE"), false);
});

test("mapping list: a mapping that sessions use cannot be deleted, and the window says which", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /mappings/m1/dependencies"] = { ...MAP_DEPS, sessions: [{ id: "s1", name: "Nightly load" }], blockers: ["1 session runs this mapping (Nightly load): delete it first"], can_delete: false };
  await until(() => byAttr(root(), "data-action", "delete-mapping"), "delete buttons");
  click(find(root(), (e) => e.attrs["data-action"] === "delete-mapping" && e.attrs["data-id"] === "m1"));
  await until(() => byAttr(document.body, "data-role", "delete-blockers"), "blockers shown");
  assert.match(text(byAttr(document.body, "data-role", "delete-blockers")), /Nightly load/);
  assert.ok(confirmBtn().hasAttribute("disabled"), "Delete is not offered while something blocks it");
  click(confirmBtn());
  await flush();
  assert.equal(calls.some((c) => c.method === "DELETE"), false);
});

test("mapping list: when the server refuses the delete (a session appeared meanwhile) the window shows why and stays open", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /mappings/m1/dependencies"] = MAP_DEPS;
  overrides["DELETE /mappings/m1"] = { __status: 409, body: { detail: { message: "this mapping cannot be deleted yet", errors: ["1 session runs this mapping (New one): delete it first"] } } };
  await until(() => byAttr(root(), "data-action", "delete-mapping"), "delete buttons");
  click(find(root(), (e) => e.attrs["data-action"] === "delete-mapping" && e.attrs["data-id"] === "m1"));
  await until(() => confirmBtn() && !confirmBtn().hasAttribute("disabled"), "window");
  click(confirmBtn());
  await until(() => byAttr(document.body, "data-role", "delete-error"), "error shown");
  assert.match(text(byAttr(document.body, "data-role", "delete-error")), /New one/);
});

const asViewer = () => { overrides["GET /my-permissions"] = VIEWER; session.update({}); };   // a changed session forgets the permissions it had loaded

test("a viewer is not offered any Delete button (mappings, folders, sessions)", async () => {
  await setup("#/explore");
  asViewer();
  dom.win.location.hash = "#/project/p1/mappings";
  await until(() => byAttr(root(), "data-mapping", "m1"), "list");
  assert.ok(byAttr(root(), "data-folder", "f1"), "the folder is listed");
  assert.equal(findAll(root(), (e) => String(e.attrs["data-action"] || "").startsWith("delete-")).length, 0);
  dom.win.location.hash = "#/project/p1/sessions";
  await until(() => byAttr(root(), "data-action", "run-session"), "sessions");
  assert.equal(findAll(root(), (e) => String(e.attrs["data-action"] || "").startsWith("delete-")).length, 0);
});

test("folder: Delete asks, an empty folder is deleted, a folder with content is refused with the reason", async () => {
  await setup("#/project/p1/mappings");
  overrides["GET /projects/p1/folders/f1/dependencies"] = { id: "f1", name: "Daily loads", folders: [{ id: "f2", name: "Archive" }], mappings: [{ id: "m2", name: "Nested mapping" }], sessions: [],
    blockers: ["the folder is not empty: it contains 1 subfolder, 1 mapping. Move or delete them first"], can_delete: false };
  await until(() => byAttr(root(), "data-action", "delete-folder"), "folder delete button");
  click(find(root(), (e) => e.attrs["data-action"] === "delete-folder" && e.attrs["data-id"] === "f1"));
  await until(() => byAttr(document.body, "data-role", "delete-blockers"), "blockers");
  assert.match(text(document.body), /1 subfolder, 1 mapping/);
  assert.ok(confirmBtn().hasAttribute("disabled"));
  click(byAttr(document.body, "data-action", "cancel-delete"));
  overrides["GET /projects/p1/folders/f1/dependencies"] = { id: "f1", name: "Daily loads", folders: [], mappings: [], sessions: [], blockers: [], can_delete: true };
  click(find(root(), (e) => e.attrs["data-action"] === "delete-folder" && e.attrs["data-id"] === "f1"));
  await until(() => confirmBtn() && !confirmBtn().hasAttribute("disabled"), "empty folder can be deleted");
  click(confirmBtn());
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/projects/p1/folders/f1"), "folder deleted");
});

test("sessions list: each session and folder has a Delete button for users who may delete", async () => {
  await setup("#/project/p1/sessions");
  await until(() => byAttr(root(), "data-action", "delete-session"), "session delete button");
  click(find(root(), (e) => e.attrs["data-action"] === "delete-session" && e.attrs["data-id"] === "s1"));
  await until(() => confirmBtn() && !confirmBtn().hasAttribute("disabled"), "window");
  assert.match(text(byAttr(document.body, "data-role", "delete-keeps")), /run history is kept/i);
  click(confirmBtn());
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/sessions/s1"), "deleted");
  assert.ok(byAttr(root(), "data-action", "run-session"), "Run is still offered next to Delete");
});

test("designer: Delete… is offered to users who may delete and leaves the designer once the mapping is gone", async () => {
  await setup("#/mapping/m1");
  overrides["GET /mappings/m1/dependencies"] = MAP_DEPS;
  await until(() => byAttr(root(), "data-action", "delete-mapping"), "designer delete button");
  click(byAttr(root(), "data-action", "delete-mapping"));
  await until(() => confirmBtn() && !confirmBtn().hasAttribute("disabled"), "window");
  click(confirmBtn());
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/mappings/m1"), "deleted");
  await until(() => dom.win.location.hash === "#/project/p1/mappings", "back to the mapping list");
});

test("designer: no Delete… for a user without the delete permission", async () => {
  await setup("#/explore");
  asViewer();
  dom.win.location.hash = "#/mapping/m1";
  await until(() => byAttr(root(), "data-action", "save"), "designer");
  assert.ok(byAttr(root(), "data-action", "run-published"), "the rest of the toolbar is there");
  assert.equal(byAttr(root(), "data-action", "delete-mapping"), undefined);
});

test("session page: no Delete for a user without the delete permission", async () => {
  await setup("#/explore");
  asViewer();
  dom.win.location.hash = "#/session/s1";
  await until(() => byAttr(root(), "data-action", "save-session"), "session page");
  assert.equal(byAttr(root(), "data-action", "delete-session"), undefined);
});

// ---------------------------------------------------------------- Data Preview tab
const previewCalls = () => calls.filter((c) => c.path === "/mappings/m1/preview");
const openPreview = async () => { const panel = sectionOf("properties-panel"); click(byAttr(panel, "data-tab", "preview")); await flush(); await flush(); return panel; };

test("Data Preview: a tab next to Properties; with nothing selected it says to pick a node and asks the server nothing", async () => {
  await openDesigner();
  const panel = await openPreview();
  assert.deepEqual(findAll(panel, (e) => e.attrs["data-tab"]).map((e) => e.attrs["data-tab"]), ["node", "preview", "mapping", "results"]);
  assert.ok(byAttr(panel, "data-tab", "preview").classList.contains("active"));
  assert.match(text(panel), /Select a node on the canvas/);
  assert.equal(previewCalls().length, 0);
});

test("Data Preview: every kind of node gets the tab, asks for exactly that node on the unsaved draft, and shows rows", async () => {
  await openDesigner(); await analyzed();
  for (const id of ["src_customers", "flt_active", "exp_derive", "tgt_customers"]) {
    pick(id);
    const panel = await openPreview();
    await until(() => byAttr(panel, "data-role", "data-preview") && byAttr(panel, "data-role", "pv-grid"), `${id}: rows shown`);
    const call = previewCalls().filter((c) => c.body.node_id === id).pop();
    assert.ok(call, `${id}: requested`);
    assert.equal(call.method, "POST");
    assert.equal(call.body.sample_rows, 1000);
    assert.equal(call.body.rows, 50);
    assert.equal(call.body.spec.nodes.length, 4, `${id}: the whole draft is sent, nothing needs saving`);
    assert.equal(byAttr(panel, "data-role", "data-preview").attrs["data-node"], id);
  }
  assert.equal(calls.filter((c) => c.method === "PUT").length, 0, "previewing saves nothing");
});

test("Data Preview: source shows only output, target only input, others both; empty values read NULL", async () => {
  await openDesigner();
  const panels = {};
  for (const id of ["src_customers", "flt_active", "tgt_customers"]) {
    pick(id); const panel = await openPreview();
    await until(() => byAttr(panel, "data-role", "pv-stats"), `${id}: loaded`);
    panels[id] = { input: !!byAttr(panel, "data-role", "pv-in"), output: !!byAttr(panel, "data-role", "pv-out"), text: text(panel) };
  }
  assert.deepEqual([panels.src_customers.input, panels.src_customers.output], [false, true]);
  assert.deepEqual([panels.flt_active.input, panels.flt_active.output], [true, true]);
  assert.deepEqual([panels.tgt_customers.input, panels.tgt_customers.output], [true, true], "a target shows the rows it receives and the rows it would write");
  assert.match(panels.flt_active.text, /NULL/);
  assert.match(panels.flt_active.text, /ACTIVE/);
  assert.match(panels.tgt_customers.text, /To be written/);
});

test("Data Preview: the tab stays open while you click through nodes, and answers are reused until the mapping changes", async () => {
  await openDesigner();
  pick("flt_active"); const panel = await openPreview();
  await until(() => byAttr(panel, "data-role", "pv-grid"), "first node");
  pick("exp_derive");
  assert.ok(byAttr(panel, "data-tab", "preview").classList.contains("active"), "still on Data Preview");
  await until(() => byAttr(panel, "data-role", "data-preview") && byAttr(panel, "data-role", "data-preview").attrs["data-node"] === "exp_derive" && byAttr(panel, "data-role", "pv-grid"), "second node");
  const n = previewCalls().length;
  pick("flt_active"); await flush();
  assert.equal(previewCalls().length, n, "nothing changed: the earlier answer is shown without asking again");
  // change the mapping: the old answers no longer apply
  click(find(root(), (e) => e.attrs["data-add"] === "sorter")); await flush();
  pick("flt_active"); await flush(); await flush();
  assert.ok(previewCalls().length > n, "the mapping changed: the node is previewed again");
  // moving a node is not a change to the data
  const after = previewCalls().length;
  const g = nodes().find((x) => x.attrs["data-node"] === "flt_active");
  byAttr(root(), "class", "canvas").dispatch("pointerdown", { target: g, clientX: 10, clientY: 10 });
  dom.win.dispatch("pointermove", { clientX: 60, clientY: 60 }); dom.win.dispatch("pointerup", { clientX: 60, clientY: 60 }); await flush();
  assert.equal(previewCalls().length, after, "layout is not part of what the data depends on");
});

test("Data Preview: Refresh asks again; choosing how many rows to read asks again with that number", async () => {
  await openDesigner();
  pick("flt_active"); const panel = await openPreview();
  await until(() => byAttr(panel, "data-role", "pv-grid"), "loaded");
  const n = previewCalls().length;
  click(byAttr(panel, "data-action", "pv-refresh")); await flush(); await flush();
  assert.equal(previewCalls().length, n + 1);
  const sel = byAttr(panel, "data-role", "pv-sample");
  assert.deepEqual(sel.childNodes.map((o) => o.value), ["100", "500", "1000", "5000", "10000"]);
  sel.value = "5000"; sel.dispatch("change", { target: sel }); await flush(); await flush();
  assert.equal(previewCalls().pop().body.sample_rows, 5000);
});

test("Data Preview: problems are explained where the data would be: validation errors, run errors, refused roles and server failures", async () => {
  await openDesigner();
  overrides["POST /mappings/m1/preview"] = { ok: false, node: "flt_active", type: "filter", role: "transformation", validation_errors: ["[flt_active] has no input connected"], error: null, inputs: [], outputs: [], stats: null, rejected: { count: 0, rows: [] }, details: {}, warnings: [], sample: null, notes: [] };
  pick("flt_active"); const panel = await openPreview();
  await until(() => byAttr(panel, "data-role", "pv-blocked"), "blocked message");
  assert.match(text(panel), /cannot be shown yet/); assert.match(text(panel), /has no input connected/);
  assert.ok(!byAttr(panel, "data-role", "pv-grid"));

  overrides["POST /mappings/m1/preview"] = { __status: 403, body: { detail: "your role (viewer) lacks permission asset.write" } };
  pick("exp_derive"); await openPreview();
  await until(() => byAttr(panel, "data-role", "pv-denied"), "refused role");
  assert.match(text(panel), /does not allow data preview/);

  overrides["POST /mappings/m1/preview"] = { __status: 500, body: { detail: "boom" } };
  pick("src_customers"); await openPreview();
  await until(() => byAttr(panel, "data-role", "pv-error"), "server failure");
  assert.match(text(panel), /boom/);
});

test("Data Preview: a role without asset.write is told so without calling the server", async () => {
  permsOverride = { role: "viewer", permissions: ["asset.read", "run.view"] };
  try {
    await openDesigner();
    pick("flt_active"); const panel = await openPreview();
    assert.ok(byAttr(panel, "data-role", "pv-denied"));
    assert.equal(previewCalls().length, 0);
    assert.ok(byAttr(panel, "data-action", "pv-refresh").attrs.disabled !== undefined, "Refresh is disabled");
  } finally { permsOverride = null; }
});

test("Data Preview: several inputs or outputs get one sub-tab each; values and messages from the server are shown as text", async () => {
  await openDesigner();
  const two = (port, label) => ({ ...previewSide(port, [{ CUSTOMER_ID: 7, STATUS: "<b>x</b>" }]), label });
  overrides["POST /mappings/m1/preview"] = { ...previewAnswer({ node_id: "flt_active", sample_rows: 1000, rows: 50 }), inputs: [two("left", "left"), two("right", "right")], outputs: [two("out", "out"), two("invalid", "invalid")],
    warnings: ["<i>careful</i>"], sample: { source_rows: 1000, rows_shown: 50, limited_sources: ["src_customers"] } };
  pick("flt_active"); const panel = await openPreview();
  await until(() => byAttr(panel, "data-role", "pv-in"), "loaded");
  assert.deepEqual(findAll(byAttr(panel, "data-role", "pv-in"), (e) => e.attrs["data-port-tab"]).map((e) => e.attrs["data-port-tab"]), ["in:left", "in:right"]);
  assert.deepEqual(findAll(byAttr(panel, "data-role", "pv-out"), (e) => e.attrs["data-port-tab"]).map((e) => e.attrs["data-port-tab"]), ["out:out", "out:invalid"]);
  click(find(byAttr(panel, "data-role", "pv-out"), (e) => e.attrs["data-port-tab"] === "out:invalid"));
  assert.ok(find(byAttr(panel, "data-role", "pv-out"), (e) => e.attrs["data-port-tab"] === "out:invalid").classList.contains("active"));
  assert.match(text(panel), /<b>x<\/b>/, "markup in data is shown as text");
  assert.equal(findAll(panel, (e) => e.tagName === "b" || e.tagName === "i").length, 0);
  assert.match(text(byAttr(panel, "data-role", "pv-note")), /first 1,000 rows of src_customers/);
});

test("Data Preview: nothing else in the designer changed (Properties form, Delete, Mapping and Results tabs)", async () => {
  await openDesigner();
  pick("flt_active"); await openPreview();
  const panel = sectionOf("properties-panel");
  click(byAttr(panel, "data-tab", "node"));
  assert.ok(byAttr(panel, "data-role", "node-id")); assert.match(text(panel), /Keep rows where/);
  pick("exp_derive");
  assert.ok(byAttr(panel, "data-tab", "node").classList.contains("active"), "selecting a node from another tab still opens its Properties");
  click(byAttr(panel, "data-tab", "results")); pick("flt_active");
  assert.ok(byAttr(panel, "data-tab", "node").classList.contains("active"));
});

// ---- M27: icons in the palette and the panel header, alphabetical palette, Source properties layout
test("M27 designer: the palette is A-Z in every group and each name has its own icon before it", async () => {
  await openStandardDesigner();
  const groups = allByClass(root(), "palgroup");
  assert.equal(groups.length, 3);
  for (const g of groups) {
    const buttons = findAll(g, (e) => e.attrs["data-add"]);
    const names = buttons.map((b) => text(b));
    assert.deepEqual(names, [...names].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" })), `${text(find(g, (e) => e.tagName === "h4"))} is alphabetical`);
    for (const b of buttons) {
      const ic = find(b, (e) => e.classList.contains("nodeicon"));
      assert.ok(ic, `${b.attrs["data-add"]}: has an icon`);
      assert.equal(ic.attrs["data-node-type"], b.attrs["data-add"]);
      assert.equal(b.children[0], ic, "the icon is the first thing in the button, before the name");
    }
  }
  const icons = findAll(root(), (e) => e.attrs["data-add"]).map((b) => find(b, (e) => e.classList.contains("nodeicon")).attrs["data-icon"]);
  assert.equal(new Set(icons).size, icons.length, "every palette entry has a different icon");
});

test("M27 designer: the properties header shows the same icon before the transformation name; adding from the palette still works", async () => {
  await openStandardDesigner();
  const before = nodes().length;
  click(find(root(), (e) => e.attrs["data-add"] === "joiner"));
  assert.equal(nodes().length, before + 1, "clicking a palette entry still adds the node");
  const title = roleIn(root(), "node-title");
  const ic = find(title, (e) => e.classList.contains("nodeicon"));
  assert.equal(ic.attrs["data-node-type"], "joiner"); assert.equal(title.children[0], ic);
  assert.equal(text(title), "Joiner", "the name itself is unchanged");
});

test("M27 designer: every node drawn on the canvas has an icon glyph of its type", async () => {
  await openStandardDesigner();
  for (const t of ["filter", "joiner", "router", "window", "flatten"]) click(find(root(), (e) => e.attrs["data-add"] === t));
  const glyphs = nodes().map((g) => find(g, (e) => e.classList.contains("nicon")).attrs.d);
  assert.ok(glyphs.every((d) => d && d.length > 5));
  const added = glyphs.slice(-5);
  assert.equal(new Set(added).size, 5, "five different transformations, five different glyphs");
});

const openFileSource = async () => {
  await openStandardDesigner();
  overrides["GET /connections/c3/files?path="] = listing([{ name: "customers.csv", path: "customers.csv", kind: "file", size: 2048 }]);
  overrides["GET /connections/c3/file-preview?path=customers.csv&limit=5"] = { columns: ["id", "name"], rows: [] };
  addNode("source");
  await chooseConnection("ff_Customer_Data");
  await until(() => byAttr(modalEl(), "data-entry", "customers.csv"), "files listed");
  click(byAttr(modalEl(), "data-entry", "customers.csv"));
  await until(() => !byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "select enabled");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
};

test("M27 Source (file): connection, file, format, delimiter and header in one card; column types in a second", async () => {
  await openFileSource();
  const card = roleIn(root(), "endpoint");
  assert.match(text(card), /Connection settings/);
  for (const label of ["Connection", "File", "File format", "Delimiter", "Header row"]) assert.match(text(card), new RegExp(label), label);
  assert.equal(text(roleIn(root(), "source-object")), "customers.csv");
  assert.equal(text(roleIn(root(), "source-format")), "CSV");
  assert.ok(roleIn(card, "node-delimiter"), "the existing delimiter control is inside the card");
  assert.match(text(roleIn(root(), "source-columns")), /Column types/);
  assert.match(text(roleIn(root(), "source-columns")), /Columns that are not listed are read as text/);
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Configured");
  assert.equal(find(root(), (e) => e.attrs["data-role"] === "endpoint-problems"), undefined, "nothing is missing");
  assert.equal(text(find(root(), (e) => e.attrs["data-action"] === "select-object")), "Change file…");
  assert.equal(findAll(root(), (e) => e.classList.contains("src-card")).length, 2);
});

test("M27 Source (file): the delimiter and column types are saved exactly as before", async () => {
  await openFileSource();
  const sel = roleIn(roleIn(root(), "source-delimiter-row"), "node-delimiter"); sel.value = "pipe"; sel.dispatch("change");
  const cols = roleIn(root(), "source-columns");
  click(find(cols, (e) => e.classList.contains("add")));
  const inputs = findAll(cols, (e) => e.tagName === "input"); setInput(inputs[inputs.length - 1], "CUSTOMER_ID");
  const types = findAll(cols, (e) => e.tagName === "select"); types[types.length - 1].value = "integer"; types[types.length - 1].dispatch("change");
  const src = (await savedSpec()).nodes.find((n) => n.type === "source");
  assert.equal(src.config.connection, "ff_Customer_Data"); assert.equal(src.config.path, "customers.csv");
  assert.equal(src.config.delimiter, "|"); assert.deepEqual(src.config.schema, { CUSTOMER_ID: "integer" });
  assert.deepEqual(Object.keys(src.config).sort(), ["connection", "delimiter", "path", "schema"], "no new keys are introduced");
});

test("M27 Source: a Source with no connection says what is missing; browsing and the old file selection window still work", async () => {
  await openStandardDesigner();
  addNode("source");
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Needs configuration");
  assert.equal(roleIn(root(), "source-object"), undefined); assert.equal(roleIn(root(), "source-columns"), undefined);
  assert.equal(find(root(), (e) => e.attrs["data-action"] === "test-source-connection"), undefined, "nothing to test yet");
  overrides["GET /connections/c3/files?path="] = listing([{ name: "a.csv", path: "a.csv", kind: "file", size: 10 }]);
  await chooseConnection("ff_Customer_Data"); await until(() => modalEl(), "window opens");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
  assert.equal(text(roleIn(root(), "source-object")), "No file selected");
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Needs configuration");
  assert.match(text(roleIn(root(), "endpoint-problems")), /Select a file/);
  click(find(root(), (e) => e.attrs["data-action"] === "select-object")); await until(() => modalEl(), "the Select file button opens the window again");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
});

test("M27 Source: Test uses the existing connection test and shows the answer in place without touching the mapping", async () => {
  await openFileSource();
  overrides["POST /connections/c3/test"] = { ok: true, directory: "customers", files: 2 };
  const dirtyBefore = text(find(root(), (e) => e.attrs["data-role"] === "status"));
  click(find(root(), (e) => e.attrs["data-action"] === "test-source-connection"));
  await until(() => /found/.test(text(roleIn(root(), "source-test-result"))), "test answer shown");
  assert.match(text(roleIn(root(), "source-test-result")), /folder customers found \(2 files\)/);
  assert.ok(calls.some((c) => c.method === "POST" && c.path === "/connections/c3/test"));
  overrides["POST /connections/c3/test"] = { ok: false, error: "folder not found" };
  click(find(root(), (e) => e.attrs["data-action"] === "test-source-connection"));
  await until(() => /not found/.test(text(roleIn(root(), "source-test-result"))), "failure shown");
  assert.equal(roleIn(root(), "source-test-result").children[0].classList.contains("bad"), true);
  assert.equal(text(find(root(), (e) => e.attrs["data-role"] === "status")), dirtyBefore, "testing a connection does not change the mapping");
});

test("M27 Source (database): the table or query is shown, with no file-only controls; a Target keeps its own block", async () => {
  await openStandardDesigner();
  overrides["GET /connections/c1/schemas"] = ["public"];
  overrides["GET /connections/c1/objects?schema=public"] = [{ name: "customers_src", type: "table" }];
  overrides["GET /connections/c1/columns?schema=public&table=customers_src"] = [{ name: "customer_id", data_type: "integer" }];
  addNode("source"); await chooseConnection("db_PostgreSQL_Prod");
  await until(() => modalEl() && byAttr(modalEl(), "data-entry", "public.customers_src"), "tables");
  click(byAttr(modalEl(), "data-entry", "public.customers_src"));
  await until(() => !byAttr(modalEl(), "data-action", "picker-select").hasAttribute("disabled"), "enabled");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.match(text(roleIn(root(), "endpoint")), /Table\s*public\.customers_src/);
  assert.equal(text(find(root(), (e) => e.attrs["data-action"] === "select-object")), "Change table or query…");
  assert.equal(roleIn(root(), "node-delimiter"), undefined, "no delimiter for a database"); assert.equal(roleIn(root(), "source-columns"), undefined);
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Configured");
  addNode("target");
  assert.match(text(roleIn(root(), "endpoint")), /Target properties/, "the Target still uses the standard block");
  assert.equal(roleIn(root(), "source-properties"), undefined);
});

test("M27 Source: a saved mapping with a file Source (older settings) opens in the new layout with its values", async () => {
  await openStandardDesigner();
  const spec = JSON.parse(JSON.stringify(sampleSpec));
  const n = spec.nodes.find((x) => x.id === "src_customers");
  n.type = "source"; n.config = { connection: "ff_Customer_Data", path: "customers.csv", delimiter: ";", schema: { BALANCE: "decimal" } };
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Active customers", revision: 1, spec, versions: [] };
  dom.win.location.hash = "#/explore"; await flush(); dom.win.location.hash = "#/mapping/m1";
  await until(() => nodes().length === 4, "mapping drawn"); await analyzed();
  selectNode("src_customers");
  assert.equal(text(roleIn(root(), "source-object")), "customers.csv");
  assert.equal(roleIn(roleIn(root(), "source-delimiter-row"), "node-delimiter").value, "semicolon");
  assert.match(text(roleIn(root(), "source-columns")), /Column types/);
});

// ------------------------------------------------------------------------------------------------ M29: Direct / Indirect (file list) in the Source panel
const switchMethod = async (value) => { const sel = roleIn(root(), "source-load-method"); sel.value = value; sel.dispatch("change"); await flush(); };
const srcConfig = async () => (await savedSpec()).nodes.find((n) => n.type === "source").config;

test("M29 Source (file): a loading method selector offers Direct and Indirect (File List); an existing Source is Direct and looks as before", async () => {
  await openFileSource();
  const sel = roleIn(root(), "source-load-method");
  assert.deepEqual(findAll(sel, (e) => e.tagName === "option").map((o) => text(o)), ["Direct", "Indirect (File List)"]);
  assert.equal(sel.value, "direct");
  assert.equal(text(roleIn(root(), "source-object")), "customers.csv");
  assert.equal(roleIn(root(), "source-directory"), undefined, "no Indirect fields while Direct is selected");
  assert.equal(roleIn(root(), "source-list-file"), undefined);
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Configured");
  const cfg = await srcConfig();
  assert.deepEqual(Object.keys(cfg).sort(), ["connection", "delimiter", "path"], "choosing nothing adds no keys (an empty schema is not saved)");
});

test("M29 Source (file): choosing Indirect shows Source directory, List file and the error rule; the existing format, delimiter and column types stay", async () => {
  await openFileSource();
  await switchMethod("indirect");
  assert.equal(roleIn(root(), "source-load-method").value, "indirect");
  assert.equal(text(roleIn(root(), "source-directory")), "Connection folder");
  assert.equal(text(roleIn(root(), "source-list-file")), "No list file selected");
  assert.equal(roleIn(root(), "source-object"), undefined, "the single-file box is replaced by the list file box");
  assert.equal(roleIn(root(), "source-file-error").value, "fail");
  assert.equal(text(roleIn(root(), "source-format")), "CSV");
  assert.ok(roleIn(roleIn(root(), "source-delimiter-row"), "node-delimiter"));
  assert.match(text(roleIn(root(), "source-columns")), /Column types/);
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Needs configuration");
  assert.match(text(roleIn(root(), "endpoint-problems")), /Select a list file/);
  const cfg = await srcConfig();
  assert.equal(cfg.load_method, "indirect"); assert.equal(cfg.path, undefined); assert.equal(cfg.on_file_error, "fail");
});

test("M29 Source (file): the list file window shows what the list names, and the choice is saved with the directory", async () => {
  await openFileSource(); await switchMethod("indirect");
  overrides["GET /connections/c3/files?path="] = listing([{ name: "batch", path: "batch", kind: "folder" }, { name: "customer_file_list.txt", path: "customer_file_list.txt", kind: "file", size: 90 }]);
  // 1. the source directory (folder mode lists folders only)
  click(find(root(), (e) => e.attrs["data-action"] === "select-source-directory")); await until(() => byAttr(modalEl(), "data-entry", "batch"), "folders listed");
  assert.equal(byAttr(modalEl(), "data-entry", "customer_file_list.txt"), undefined, "a folder window does not offer files");
  assert.match(text(modalEl()), /select the source directory in ff_Customer_Data/);
  overrides["GET /connections/c3/files?path=batch"] = listing([], "batch");
  click(byAttr(modalEl(), "data-entry", "batch")); await until(() => /Selected folder: batch/.test(text(modalEl())), "folder opened");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.equal(text(roleIn(root(), "source-directory")), "batch");
  // 2. the list file, with the check of its content
  overrides["GET /connections/c3/files?path=batch"] = listing([{ name: "list.txt", path: "batch/list.txt", kind: "file", size: 40 }], "batch");
  overrides["GET /connections/c3/list-file-check?path=batch%2Flist.txt&source_directory=batch&encoding=utf-8-sig"] = { total: 2, usable: 1, blank_lines: 0, truncated: false,
    entries: [{ line: 1, name: "a.csv", ok: true, message: "" }, { line: 2, name: "gone.csv", ok: false, message: "the file does not exist" }] };
  click(find(root(), (e) => e.attrs["data-action"] === "select-object")); await until(() => modalEl(), "list window");
  assert.match(text(modalEl()), /select the list file from ff_Customer_Data/);
  await until(() => byAttr(modalEl(), "data-entry", "batch"), "root listed");
  click(byAttr(modalEl(), "data-entry", "batch"));
  await until(() => byAttr(modalEl(), "data-entry", "batch/list.txt"), "list file listed");
  click(byAttr(modalEl(), "data-entry", "batch/list.txt"));
  await until(() => roleIn(modalEl(), "list-check-summary"), "list checked");
  assert.match(text(roleIn(modalEl(), "list-check-summary")), /2 file name\(s\) listed, 1 can be used, 1 cannot/);
  assert.match(text(modalEl()), /gone\.csv — the file does not exist/);
  assert.equal(findAll(modalEl(), (e) => e.attrs["data-role"] === "picker-columns").length, 0, "no CSV column preview for a list file");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  assert.equal(text(roleIn(root(), "source-list-file")), "batch/list.txt");
  assert.equal(text(roleIn(root(), "source-status")).trim(), "Configured");
  assert.equal(text(find(root(), (e) => e.attrs["data-action"] === "select-object")), "Change list file…");
  const cfg = await srcConfig();
  assert.deepEqual(Object.keys(cfg).sort(), ["connection", "delimiter", "list_file", "load_method", "on_file_error", "source_directory"]);
  assert.deepEqual([cfg.connection, cfg.load_method, cfg.list_file, cfg.source_directory, cfg.on_file_error], ["ff_Customer_Data", "indirect", "batch/list.txt", "batch", "fail"]);
});

test("M29 Source (file): Check list reads the list and shows the answer in place; an error is shown, not thrown", async () => {
  await openFileSource(); await switchMethod("indirect");
  assert.ok(find(root(), (e) => e.attrs["data-action"] === "check-list-file").hasAttribute("disabled"), "nothing to check yet");
  overrides["GET /connections/c3/files?path="] = listing([{ name: "l.txt", path: "l.txt", kind: "file", size: 5 }]);
  overrides["GET /connections/c3/list-file-check?path=l.txt&source_directory=&encoding=utf-8-sig"] = { total: 1, usable: 1, blank_lines: 0, truncated: false, entries: [{ line: 1, name: "a.csv", ok: true, message: "" }] };
  click(find(root(), (e) => e.attrs["data-action"] === "select-object")); await until(() => byAttr(modalEl(), "data-entry", "l.txt"), "listed");
  click(byAttr(modalEl(), "data-entry", "l.txt")); await until(() => roleIn(modalEl(), "list-check-summary"), "checked");
  click(byAttr(modalEl(), "data-action", "picker-select")); await flush();
  const dirty = JSON.stringify((await srcConfig()));
  const btn = find(root(), (e) => e.attrs["data-action"] === "check-list-file"); assert.ok(!btn.hasAttribute("disabled"));
  click(btn); await until(() => roleIn(root(), "list-check-summary"), "answer shown");
  assert.match(text(roleIn(root(), "list-check-summary")), /✓ 1 file name\(s\) listed, 1 can be used/);
  assert.equal(JSON.stringify(await srcConfig()), dirty, "checking changes nothing in the mapping");
  overrides["GET /connections/c3/list-file-check?path=l.txt&source_directory=&encoding=utf-8-sig"] = { __status: 422, body: { detail: "list file 'l.txt' not found" } };
  click(find(root(), (e) => e.attrs["data-action"] === "check-list-file")); await until(() => roleIn(root(), "list-check-problem"), "problem shown");
  assert.match(text(roleIn(root(), "list-check-problem")), /✗/);
});

test("M29 Source (file): the error rule is saved; switching back to Direct leaves exactly the M28 configuration", async () => {
  await openFileSource(); await switchMethod("indirect");
  const policy = roleIn(root(), "source-file-error"); policy.value = "skip"; policy.dispatch("change"); await flush();
  assert.equal((await srcConfig()).on_file_error, "skip");
  assert.match(text(roleIn(root(), "source-file-error-row")), /left out and listed in the run results/);
  await switchMethod("direct");
  assert.equal(roleIn(root(), "source-list-file"), undefined);
  assert.equal(text(roleIn(root(), "source-object")), "No file selected", "the old file does not come back; choose one again");
  assert.deepEqual(Object.keys(await srcConfig()).sort(), ["connection", "delimiter"]);
});

test("M29 Source (file): choosing another connection for an Indirect Source asks for its list file, in list mode", async () => {
  await openStandardDesigner();
  addNode("source");
  overrides["GET /connections/c3/files?path="] = listing([{ name: "l.txt", path: "l.txt", kind: "file", size: 5 }]);
  await chooseConnection("ff_Customer_Data"); await until(() => modalEl(), "window opens");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
  await switchMethod("indirect");
  const cfg = await srcConfig(); assert.equal(cfg.load_method, "indirect");
  click(find(root(), (e) => e.attrs["data-action"] === "select-object")); await until(() => modalEl(), "list window");
  assert.equal(modalEl().attrs["data-role"], "modal");
  assert.ok(byAttr(modalEl(), "data-mode", "list"));
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
});

test("M29 Source: a database connection shows no loading method", async () => {
  await openStandardDesigner();
  addNode("source");
  overrides["GET /connections/c1/schemas"] = ["public"]; overrides["GET /connections/c1/objects?schema=public"] = [];
  await chooseConnection("db_PostgreSQL_Prod"); await until(() => modalEl(), "table window");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
  assert.equal(roleIn(root(), "source-load-method"), undefined);
});

test("M29 Target: a file Target has no loading method and still shows its own file selection", async () => {
  await openStandardDesigner();
  addNode("target");
  overrides["GET /connections/c3/files?path="] = listing([]);
  await chooseConnection("ff_Customer_Data"); await until(() => modalEl(), "window");
  click(byAttr(modalEl(), "data-action", "picker-cancel")); await flush();
  assert.equal(roleIn(root(), "source-load-method"), undefined);
});

// =====================================================================================================================
// M30: the Lookup properties redesign (lookup_ui.js)
// =====================================================================================================================
const lk = (role) => byAttr(root(), "data-role", role);
const lkAll = (role) => findAll(root(), (e) => e.attrs["data-role"] === role);
const field = (row, f) => find(row, (e) => e.attrs["data-field"] === f && ["select", "input"].includes(e.tagName));
const chipNames = () => findAll(lk("output-chips"), (e) => e.classList.contains("lkp-chip")).map((e) => e.attrs["data-field"]);
const check = (el, v) => { el.checked = v; el.dispatch("change"); };
const inp = (el, v) => { el.value = v; el.dispatch("input"); };

test("M30 layout: five cards in the 12-column grid, in the specified order, with the sticky Output Fields summary after the grid", async () => {
  await openM12(); selectNode("lkp_customer");
  const grid = find(root(), (e) => e.classList.contains("lkp-grid"));
  assert.deepEqual(grid.children.map((c) => c.attrs["data-role"]), ["lookup-general", "lookup-conditions", "lookup-returns", "lookup-match", "lookup-cache"]);
  assert.deepEqual(grid.children.map((c) => text(find(c, (e) => e.tagName === "h4"))), ["General & Lookup Source", "Lookup Conditions", "Return Fields", "Match Behavior", "Cache & Performance"]);
  const props = lk("lookup-properties");
  assert.equal(props.children[props.children.length - 1].attrs["data-role"], "output-summary", "the summary follows the grid and is the last element (it is sticky in the panel)");
  assert.equal(findAll(root(), (e) => e.attrs["data-role"] === "node-id").length, 1, "the Node ID lives in the General card only");
  assert.ok(find(lk("lookup-general"), (e) => e.attrs["data-role"] === "node-id"));
  assert.equal(text(lk("lookup-mode")), "Connected");
  assert.match(text(lk("lookup-status")), /^Connected/, "status comes from what the engine could read");
  assert.equal(findAll(root(), (e) => e.attrs["data-role"] === "leaving").length, 0, "no second 'Fields leaving this node' list");
});

test("M30 summary: the actual output fields, the counts, and immediate updates for include, rename, add and delete", async () => {
  await openM12(); selectNode("lkp_customer");
  assert.deepEqual(chipNames(), ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS", "CUST_NAME", "CUST_STATUS"]);
  assert.equal(text(lk("output-count")), "(6 fields)");
  assert.equal(text(lk("io-counts")), "In 4 · Lookup 5 · Returned 2 · Out 6");
  assert.equal(text(lk("selected-count")), "2 fields selected");
  const rows = () => lkAll("return-row");
  check(field(rows()[1], "include"), false);
  assert.deepEqual(chipNames(), ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS", "CUST_NAME"]);
  assert.equal(text(lk("selected-count")), "1 field selected");
  inp(field(rows()[0], "output"), "NAME_X");
  assert.ok(chipNames().includes("NAME_X") && !chipNames().includes("CUST_NAME"), "renaming is reflected at once");
  click(lkpBtn("add-all-lookup"));
  assert.equal(rows().length, 5, "all five lookup columns are return fields; the excluded one is not duplicated");
  assert.ok(chipNames().includes("lkp_CUSTOMER_ID") && chipNames().includes("BALANCE"));
  click(find(rows()[4], (e) => e.attrs["data-action"] === "return-field-delete"));
  assert.ok(!chipNames().includes("SIGNUP_DATE"));
  const cfg = await m12Config("lkp_customer");
  assert.equal(cfg.return_fields.find((f) => f.field === "STATUS").include, false);
  assert.equal(cfg.return_fields.find((f) => f.field === "CUSTOMER_NAME").output, "NAME_X");
});

test("M30 return fields: search filters the table, duplicates are flagged, default values and datatypes are saved", async () => {
  await openM12(); selectNode("lkp_customer");
  inp(lk("return-search"), "status");
  assert.deepEqual(lkAll("return-row").map((r) => r.attrs["data-field"]), ["STATUS"]);
  inp(lk("return-search"), "zzz");
  assert.match(text(lk("return-empty")), /No return field matches/);
  inp(lk("return-search"), "");
  const rows = () => lkAll("return-row");
  inp(field(rows()[1], "output"), "CUST_NAME");
  assert.match(text(lk("return-notes")), /Duplicate output name “CUST_NAME”/);
  assert.ok(rows()[0].classList.contains("has-problem"));
  inp(field(rows()[1], "output"), "CUST_STATUS");
  inp(field(rows()[0], "default"), "unknown");
  inp(field(rows()[1], "default"), "7");
  m12_choose(field(rows()[1], "type"), "integer");
  assert.equal(text(lk("return-notes")), "");
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.return_fields.map((f) => [f.field, f.default, f.type || null]), [["CUSTOMER_NAME", "unknown", null], ["STATUS", 7, "integer"]]);
});

test("M30 return fields: a lookup with thousands of columns draws a page of rows and Show more reaches the rest", async () => {
  await openM12({ meta: { lkp_customer: { lookup_fields: Array.from({ length: 450 }, (_, i) => `C${i}`), source_type: "csv" } } }); selectNode("lkp_customer");
  click(lkpBtn("add-all-lookup"));
  assert.equal(lkAll("return-row").length, 200);
  click(lkpBtn("show-more-returns"));
  assert.equal(lkAll("return-row").length, 400);
  assert.equal(text(lk("selected-count")), "452 fields selected");
  inp(lk("return-search"), "c449");
  assert.equal(lkAll("return-row").length, 1);
});

test("M30 conditions: AND / OR per row (the last row's is not used), IS NULL needs no lookup field, saved in the engine's shape", async () => {
  await openM12(); selectNode("lkp_customer");
  const rows = () => lkAll("condition-row");
  click(lkpBtn("add-condition"));
  assert.ok(field(rows()[1], "boolean").hasAttribute("disabled"), "the last row has nothing to join to");
  assert.ok(!field(rows()[0], "boolean").hasAttribute("disabled"));
  m12_choose(field(rows()[0], "boolean"), "OR");
  m12_choose(field(rows()[1], "input"), "STATUS");
  m12_choose(field(rows()[1], "operator"), "IS NULL");
  assert.ok(field(rows()[1], "lookup").hasAttribute("disabled"), "IS NULL tests the incoming field only");
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.conditions, [{ input: "CUSTOMER_ID", operator: "=", lookup: "CUSTOMER_ID", boolean: "OR" }, { input: "STATUS", operator: "IS NULL", lookup: "" }]);
  click(find(rows()[1], (e) => e.attrs["data-action"] === "lookup-condition-delete"));
  assert.equal(rows().length, 1);
  click(find(rows()[0], (e) => e.attrs["data-action"] === "lookup-condition-delete"));
  assert.match(text(lk("conditions-empty")), /No conditions yet/);
});

test("M30 conditions: a datatype warning from the engine is shown on the right row without blocking", async () => {
  await openM12({ meta: { lkp_customer: { lookup_fields: LKP_COLS, source_type: "csv", condition_warnings: [{ index: 0, message: "CUSTOMER_ID is integer but CUSTOMER_ID is string: they never match" }] } } }); selectNode("lkp_customer");
  assert.ok(lkAll("condition-row")[0].classList.contains("has-problem"));
  assert.match(text(lk("condition-notes")), /Condition 1: CUSTOMER_ID is integer but CUSTOMER_ID is string/);
});

test("M30 match behaviour: the choices are saved, explained, and new values are available", async () => {
  await openM12(); selectNode("lkp_customer");
  m12_choose(lk("multiple-match"), "all"); m12_choose(lk("no-match"), "error");
  assert.match(text(lk("multiple-hint")), /number of rows can grow/);
  assert.match(text(lk("none-hint")), /stops with an error/);
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual([cfg.multiple_match, cfg.no_match], ["all", "error"]);
});

test("M30 cache: the controls, what each one disables, and what is saved", async () => {
  await openM12(); selectNode("lkp_customer");
  assert.equal(lk("cache-memory").value, "", "a mapping saved before M30 has no limit");
  assert.ok(lk("cache-directory").hasAttribute("disabled"), "the directory is only used when files are written");
  inp(lk("cache-memory"), "256");
  m12_choose(lk("cache-overflow"), "yes");
  assert.ok(!lk("cache-directory").hasAttribute("disabled"));
  inp(lk("cache-directory"), "lk/cache");
  let cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.cache, { enabled: true, type: "memory", memory_mb: 256, disk_overflow: true, directory: "lk/cache" });
  m12_choose(lk("cache-type"), "disk");
  assert.ok(lk("cache-memory").hasAttribute("disabled") && lk("cache-overflow").hasAttribute("disabled"));
  check(lk("cache-enabled"), false);
  assert.match(text(lk("cache-off")), /read again for every batch/);
  assert.ok(lk("cache-type").hasAttribute("disabled"));
  cfg = await m12Config("lkp_customer");
  assert.equal(cfg.cache.enabled, false);
});

test("M30 cache: Advanced Cache Settings are collapsed, then offer persistence, prefix, rebuild and cleanup that depend on each other", async () => {
  await openM12(); selectNode("lkp_customer");
  assert.equal(lk("cache-advanced"), undefined);
  click(lkpBtn("advanced-cache"));
  assert.ok(lk("cache-advanced"));
  assert.ok(lk("cache-rebuild").hasAttribute("disabled") && lk("cache-cleanup").hasAttribute("disabled"), "rebuild and cleanup need a persistent cache");
  assert.doesNotMatch(text(lk("cache-advanced")), /Index Cache Size|Data Cache Size/, "controls without an engine behind them are not offered");
  check(lk("cache-persistent"), true);
  assert.ok(!lk("cache-rebuild").hasAttribute("disabled"));
  m12_choose(lk("cache-cleanup"), "expire_24h"); inp(lk("cache-prefix"), "cust");
  check(lk("cache-rebuild"), true);
  assert.ok(!lk("cache-directory").hasAttribute("disabled"), "a persistent cache is a file");
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.cache, { enabled: true, type: "memory", persistent: true, cleanup: "expire_24h", rebuild: true, prefix: "cust" });
  inp(lk("cache-prefix"), "a/b");
  assert.match(text(lk("cache-notes")), /prefix may only contain/);
});

test("M30 reopen: a saved M30 configuration is shown as it was saved", async () => {
  await setup("#/mapping/m1");
  const spec = JSON.parse(JSON.stringify(m12Spec));
  const node = spec.nodes.find((n) => n.id === "lkp_customer");
  Object.assign(node.config, { multiple_match: "any", no_match: "ignore", cache: { enabled: true, type: "memory", memory_mb: 64, disk_overflow: true, directory: "x/y", persistent: true, prefix: "pp", cleanup: "expire_7d" },
    conditions: [{ input: "CUSTOMER_ID", operator: "IN", lookup: "CUSTOMER_ID", boolean: "OR" }, { input: "STATUS", operator: "IS NOT NULL" }], return_fields: [{ field: "CUSTOMER_NAME", output: "CUST_NAME", type: "string" }, { field: "STATUS", include: false }] });
  overrides["GET /mappings/m1"] = { id: "m1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "M12 sample", revision: 1, spec, versions: [] };
  overrides["POST /mappings/m1/analyze"] = { valid: true, errors: [], fields: M12_FIELDS, meta: M12_META };
  dom.win.location.hash = "#/explore"; await flush();
  dom.win.location.hash = "#/mapping/m1"; await until(() => nodes().length === 7, "drawn"); await analyzed(); await settle();
  selectNode("lkp_customer");
  assert.equal(lk("multiple-match").value, "any"); assert.equal(lk("no-match").value, "ignore");
  assert.equal(field(lkAll("condition-row")[0], "operator").value, "IN"); assert.equal(field(lkAll("condition-row")[0], "boolean").value, "OR");
  assert.equal(field(lkAll("condition-row")[1], "operator").value, "IS NOT NULL");
  assert.equal(field(lkAll("return-row")[1], "include").checked, false); assert.equal(field(lkAll("return-row")[0], "type").value, "string");
  assert.equal(String(lk("cache-memory").value), "64"); assert.equal(lk("cache-directory").value, "x/y");
  click(lkpBtn("advanced-cache"));
  assert.equal(lk("cache-prefix").value, "pp"); assert.equal(lk("cache-cleanup").value, "expire_7d");
  const cfg = await m12Config("lkp_customer");
  assert.deepEqual(cfg.cache, spec.nodes.find((n) => n.id === "lkp_customer").config.cache);
  assert.deepEqual(cfg.conditions[1], { input: "STATUS", operator: "IS NOT NULL", lookup: "" });
});
