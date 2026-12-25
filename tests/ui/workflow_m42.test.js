// M42: publish, version selection, run actions and Call Workflow settings, on the DOM stub with a fake API.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { installDom, byAttr, find, findAll, allByClass, text } from "./dom_stub.js";
import * as W from "../../frontend/js/workflow_model.js";
import { WORKFLOW_TEMPLATES } from "../../frontend/js/workflow_templates.js";

const root_dir = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
// the real catalogue from the server code, so the designer is tested against what it will actually receive
const CATALOGUE = JSON.parse(execFileSync("python3", ["-c", "import json; from engine.workflow.catalog import catalogue; print(json.dumps(catalogue()))"], { cwd: root_dir, env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" } }));
const TYPES = W.byType(CATALOGUE);
const SIXTEEN = ["start", "end", "decision", "switch", "parallel", "merge", "wait", "jump", "for_each", "while", "until", "break", "continue", "terminate", "throw_error", "catch"];
const blank = () => W.fromSpec(WORKFLOW_TEMPLATES.blank.spec);

// ---------- the page ----------
let dom, calls, overrides, saved;
const flush = () => new Promise((r) => setTimeout(r, 0));
const until = async (fn, label, ms = 5000) => { const end = Date.now() + ms; for (;;) { if (fn()) return; if (Date.now() > end) throw new Error(`timed out waiting for: ${label}`); await new Promise((r) => setTimeout(r, 2)); } };
function route(method, p, body) {
  if (p === "/projects/p1/folders") return [{ id: "f1", parent_id: null, name: "Finance" }, { id: "f2", parent_id: "f1", name: "Daily" }, { id: "f3", parent_id: null, name: "Empty" }];
  if (p === "/workflows/c1/versions") return [{ version: 2 }, { version: 1 }];
  if (p === "/projects/p1/workflows" && overrides.noChild) return [];
  if (p === "/projects/p1/workflows") return [{ id: "c1", name: "Child", folder_id: "f2", published_version: 2 }, { id: "d1", name: "Draft only", published_version: null }];
  if (p === "/workflows/wf1/versions") return overrides.versions || [];
  if (p === "/workflows/wf1/versions/1") return { version: 1, spec: WORKFLOW_TEMPLATES.blank.spec };
  if (p === "/workflows/wf1/publish") { overrides.versions = [{ version: 1, revision: 1, published_at: "2026-12-25T10:00:00Z", published_by: "a@b.c" }]; return { version: 1 }; }
  if (p === "/workflow-runs/r1/terminate") return {};
  if (p === "/workflow-runs/r1/restart") return { run_id: "r1" };
  if (p.startsWith("/workflow-runs/r1") && method === "GET" && overrides.run) return overrides.run;
  if (p === "/my-permissions") return { permissions: overrides.permissions || ["asset.read", "asset.write", "asset.delete", "run.execute", "run.view"] };
  if (p === "/workflow-components") return CATALOGUE;
  if (p === "/workflows/wf1" && method === "PUT") { saved = body; return { revision: body.base_revision + 1 }; }
  if (p === "/workflows/wf1") return { id: "wf1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Orchestration", revision: 1, spec: saved ? saved.spec : overrides.spec || WORKFLOW_TEMPLATES.blank.spec };
  if (p === "/projects/p1/sessions") return [{ id: "s1", name: "Nightly" }];
  if (p.startsWith("/connections")) return [{ name: "demo_pg", type: "postgres" }];
  if (p === "/workflows/wf1/validate") return overrides.validation || { errors: [], warnings: [] };
  if (p === "/workflows/wf1/run") return { run_id: "r1", status: "queued", revision: 1 };
  if (p.startsWith("/workflow-runs?")) return [];
  if (p.startsWith("/workflow-runs/r1/cancel")) return { status: "cancelled" };
  if (p.startsWith("/workflow-runs/r1")) return { id: "r1", revision: 1, status: "failed", started_at: "2026-12-23T10:00:00Z", finished_at: "2026-12-23T10:00:02Z",
    result: { reason: "NO_STOCK: none", nodes: { start: { status: "completed" }, finish: { status: "skipped" } }, errors: [{ code: "NO_STOCK", node: "x", frame: "main", handled: false, message: "none" }], outputs: { k: 1 } },
    events: [{ seq: 1, at: "2026-12-23T10:00:00Z", frame: "main/loop[0]", node: "start", level: "info", message: "Start started" }] };
  throw new Error(`fake API has no route for ${method} ${p}`);
}
const root = () => document.getElementById("app");
const q = (k, v) => byAttr(root(), k, v);
const canvasNodes = () => allByClass(root(), "wf-node");
const click = (el) => el.dispatch("click");
const type = (el, value, event = "input") => { el.value = value; el.dispatch(event); };
const press = (el) => q("data-role", "workflow-canvas").dispatch("pointerdown", { target: el, clientX: 0, clientY: 0 });
const select = (nodeId) => { press(canvasNodes().find((g) => g.attrs["data-node"] === nodeId)); dom.win.dispatch("pointerup", {}); };

async function open(extra = {}) {
  dom = installDom(); calls = []; overrides = extra; saved = null;
  globalThis.fetch = async (url, opts = {}) => {
    const method = opts.method || "GET", p = url.replace("/api/v1", ""), body = opts.body ? JSON.parse(opts.body) : undefined;
    calls.push({ method, path: p, body });
    const out = route(method, p, body);
    return { ok: true, status: 200, text: async () => JSON.stringify(out) };
  };
  await import("../../frontend/js/app.js?wf" + Math.random());
  const { session } = await import("../../frontend/js/api.js");
  session.set({ token: "tok" + Math.random(), email: "a@b.c", orgId: "o1", orgName: "Acme", role: "org_admin", orgs: [], workspaceId: "w1" });
  dom.win.location.hash = "#/workflow/wf1";
  await until(() => canvasNodes().length > 0, "designer");
}

const base = { id: "r1", revision: 1, status: "failed", started_at: "2026-12-25T10:00:00Z", events: [], children: [], result: { nodes: {} } };
const runIt = async (run, versions) => {
  await open({ run: { ...base, ...run }, versions });
  dom.win.confirm = () => true;
  click(q("data-action", "run"));
  await until(() => q("data-role", "run-facts"), "run detail");
};
const posted = (suffix) => calls.filter((c) => c.method === "POST" && c.path.endsWith(suffix));

test("publish shows the version and its history", async () => {
  await open();
  dom.win.confirm = () => true;
  assert.ok(text(q("data-role", "status")).includes("not published"));
  click(q("data-action", "publish"));
  await until(() => text(q("data-role", "status")).includes("published v1"), "published");
  assert.equal(posted("/publish").length, 1);
});

test("a chosen published version is sent with the run", async () => {
  await open({ versions: [{ version: 1, revision: 1 }], run: base });
  click(find(root(), (e) => e.tagName === "button" && text(e) === "Run"));
  await until(() => q("data-role", "run-version"), "selector");
  type(q("data-role", "run-version"), "1", "change");
  await until(() => !q("data-action", "start-run").disabled, "idle");
  click(q("data-action", "start-run"));
  await until(() => posted("/run").length === 1, "run");
  assert.equal(posted("/run")[0].body.version, 1);
});

test("only the actions the server allows are offered, and restart posts its mode", async () => {
  await runIt({ actions: { restart_failed: true, restart_start: true }, failed_steps: ["start"], children: [{ id: "k", workflow_name: "Child", status: "failed" }] });
  assert.ok(q("data-action", "restart-failed") && q("data-action", "restart-start"));
  assert.ok(!q("data-action", "cancel-run") && !q("data-action", "terminate-run") && !q("data-action", "recover-run"));
  assert.ok(q("data-role", "failed-steps") && q("data-role", "child-runs"));
  click(q("data-action", "restart-failed"));
  await until(() => posted("/restart").length, "restart");
  assert.equal(posted("/restart")[0].body.mode, "failed");
});

test("terminate asks first, and a stopping run says what it waits for", async () => {
  await runIt({ status: "running", phase: "cancelling", actions: { terminate: true } });
  assert.ok(text(q("data-role", "run-phase")).includes("cannot be interrupted"));
  dom.win.confirm = () => false;
  click(q("data-action", "terminate-run"));
  await flush();
  assert.equal(posted("/terminate").length, 0);
});

test("Call Workflow offers published workflows and parameter mapping", async () => {
  await open();
  click(q("data-add", "call_workflow"));
  click(q("data-action", "choose-workflow"));
  const picker = () => byAttr(document.body, "data-role", "workflow-picker");
  await until(() => byAttr(document.body, "data-picker-folder", "f1"), "folders");
  assert.ok(!text(picker()).includes("Draft only"));
  click(byAttr(document.body, "data-action", "picker-cancel"));
  assert.ok(!picker() && q("data-role", "call-none"));
  click(q("data-action", "add-params"));
  assert.ok(q("data-map", "expression"));
});

// ---------- M43 ----------
const anywhere = (k, v) => byAttr(document.body, k, v);
const openPicker = async (extra) => {
  await open(extra);
  click(q("data-add", "call_workflow"));
  click(q("data-action", "choose-workflow"));
  await until(() => anywhere("data-crumb", "root"), "picker");
};

test("M43: folders, nesting, breadcrumb, empty folder, selection and persistence", async () => {
  await openPicker();
  assert.ok(anywhere("data-action", "picker-select").disabled);
  click(anywhere("data-picker-folder", "f3"));
  assert.ok(anywhere("data-role", "picker-empty"));
  click(anywhere("data-crumb", "root"));
  click(anywhere("data-picker-folder", "f1"));
  click(anywhere("data-picker-folder", "f2"));
  assert.ok(text(anywhere("data-role", "picker-breadcrumb")).includes("Daily"));
  click(anywhere("data-picker-row", "c1"));
  click(anywhere("data-crumb", "f1"));                       // the selection survives navigation
  assert.ok(text(anywhere("data-role", "picker-selected")).includes("Child"));
  await until(() => text(anywhere("data-role", "picker-version")).includes("v1"), "versions");
  click(anywhere("data-action", "picker-select"));
  assert.ok(text(q("data-role", "call-target")).includes("Workflows / Finance / Daily"));
  click(q("data-action", "save"));
  await until(() => saved, "save");
  const config = saved.spec.nodes.find((n) => n.type === "call_workflow").config;
  assert.deepEqual([config.workflow_id, config.workflow_name, config.folder_id, config.version], ["c1", "Child", "f2", "latest"]);
});

test("M43: a chosen child that is gone is reported", async () => {
  const spec = { workflow_version: "1.0", nodes: [{ id: "k", type: "call_workflow", name: "K", config: { workflow_id: "c1", workflow_name: "Old child" } }], edges: [], layout: { k: { x: 0, y: 0 } } };
  await open({ spec, noChild: true });
  select("k");
  assert.ok(q("data-role", "call-unavailable"));
});

test("M43: Stop replaces Cancel run, posts the cancel request and shows Stopping then Stopped", async () => {
  await runIt({ status: "running", actions: { cancel: true } });
  assert.equal(text(q("data-action", "cancel-run")), "Stop");
  click(q("data-action", "cancel-run"));
  await until(() => posted("/cancel").length === 1, "stop request");
  await runIt({ status: "running", cancel_requested: true, actions: {} });
  assert.ok(q("data-action", "stopping-run").attrs.disabled !== undefined && text(root()).includes("Stopping"));
  await runIt({ status: "cancelled", cancel_requested: true, actions: {} });
  assert.ok(!q("data-action", "cancel-run") && !q("data-action", "stopping-run") && text(q("data-role", "run-detail")).includes("Stopped"));
});

test("M43: run states shown to the user", async () => {
  const { runState } = await import("../../frontend/js/run_status.js");
  const of = (status, cancel_requested) => runState({ status, cancel_requested });
  assert.deepEqual([of("queued"), of("running"), of("running", true), of("cancelled", true), of("cancelled", false), of("succeeded", true), of("failed")],
    ["pending", "running", "stopping", "stopped", "cancelled", "succeeded", "failed"]);
});

test("M43: Run history lists workflow runs with their status and a link to the run", async () => {
  dom = installDom(); calls = [];
  const rows = [{ id: "r9", workflow_id: "wf1", workflow_name: "Orchestration", status: "cancelled", cancel_requested: true, revision: 1, started_at: "2026-12-25T10:00:00Z", finished_at: "2026-12-25T10:00:02Z" }];
  globalThis.fetch = async () => ({ ok: true, status: 200, text: async () => JSON.stringify(rows) });
  const { workflowRunsCard } = await import("../../frontend/js/pages.js");
  const card = await workflowRunsCard("limit=50");
  assert.ok(text(card.el).includes("Stopped") && text(card.el).includes("r9"));
  assert.equal(byAttr(card.el, "data-workflow-run", "r9").attrs.href, "#/workflow/wf1/run/r9");
  card.cleanup();
});

test("M43: every component is drawn with its own icon in the palette", async () => {
  await open();
  const drawn = findAll(root(), (e) => e.attrs["data-wf-icon"] && e.classList.contains("wf-icon"));
  const paths = new Map(drawn.map((e) => [e.attrs["data-wf-icon"], find(e, (x) => x.tagName === "path").attrs.d]));
  assert.equal(paths.size, CATALOGUE.components.length);
  assert.equal(new Set(paths.values()).size, paths.size);
});
