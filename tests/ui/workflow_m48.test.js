// M48: the three File Management components — model rules, property panels, watcher controls and the sample workflows.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { El, find, installDom, byAttr, findAll, allByClass, text } from "./dom_stub.js";
import * as W from "../../frontend/js/workflow_model.js";
import { WORKFLOW_TEMPLATES } from "../../frontend/js/workflow_templates.js";
import { FILE_TYPES, OUTPUTS, fileProblems, fileSummary } from "../../frontend/js/file_ui.js";

// The shared DOM stub has no querySelector or append; the panels only ever ask for one class.
El.prototype.append ||= function (...nodes) { nodes.forEach((n) => this.appendChild(n)); };
El.prototype.querySelector ||= function (selector) { return find(this, (e) => e !== this && e.classList.contains(selector.slice(1))) || null; };

const root_dir = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const CATALOGUE = JSON.parse(execFileSync("python3", ["-c", "import json; from engine.workflow.catalog import catalogue; print(json.dumps(catalogue()))"], { cwd: root_dir, env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" } }));
const TYPES = W.byType(CATALOGUE);
const SAMPLES = ["m48_watcher", "m48_wait", "m48_exists", "m48_combined"];
const blank = () => W.fromSpec(WORKFLOW_TEMPLATES.blank.spec);

test("model: each file component is added with its own default configuration", () => {
  const m = blank();
  for (const type of FILE_TYPES) {
    const r = W.addNode(m, TYPES, type, 10, 10);
    assert.ok(r.ok, type);
    assert.equal(r.node.config.enabled, true, type);
  }
  assert.equal(W.addNode(m, TYPES, "file_watcher", 0, 0).ok, false, "only one watcher per workflow");
});

test("model: ports of File Exists and of Wait for File with a timeout path", () => {
  const m = blank();
  const exists = W.addNode(m, TYPES, "file_exists", 0, 0).node, wait = W.addNode(m, TYPES, "wait_for_file", 0, 0).node;
  assert.deepEqual(W.portsOf(exists, TYPES), ["true", "false"]);
  assert.deepEqual(W.portsOf(wait, TYPES), ["out"]);
  wait.config.on_timeout = "failure_path";
  assert.deepEqual(W.portsOf(wait, TYPES), ["out", "timeout"]);
  assert.equal(W.portLabel(wait, "timeout"), "Timeout");
  W.connect(m, TYPES, wait.id, "timeout", "finish");
  wait.config.on_timeout = "stop";
  W.pruneEdges(m, TYPES);
  assert.equal(m.edges.some((e) => e.port === "timeout"), false);
});

test("model: duplicating gives a new id and an independent copy of the configuration", () => {
  const m = blank();
  const a = W.addNode(m, TYPES, "wait_for_file", 40, 40).node;
  a.config.file_name = "A.csv";
  const b = W.duplicateNode(m, TYPES, a.id).node;
  assert.notEqual(b.id, a.id);
  assert.deepEqual(b.config, a.config);
  b.config.file_name = "B.csv";
  assert.equal(a.config.file_name, "A.csv");
  assert.equal(m.edges.some((e) => e.from === b.id || e.to === b.id), false);
});

test("model: the four sample workflows survive save and reopen", () => {
  for (const name of SAMPLES) {
    const spec = WORKFLOW_TEMPLATES[name].spec, again = W.toSpec(W.fromSpec(spec));
    assert.deepEqual(W.toSpec(W.fromSpec(again)), again, name);
    assert.deepEqual(again.nodes.map((n) => [n.id, n.type, n.config]), spec.nodes.map((n) => [n.id, n.type, n.config || {}]), name);
    assert.equal(again.edges.length, spec.edges.length, name);
  }
});

test("validation: names, paths and ranges are checked in the browser", () => {
  const good = { ...TYPES.wait_for_file.defaults, file_name: "a.csv" };
  assert.deepEqual(fileProblems("wait_for_file", good), {});
  assert.ok(fileProblems("wait_for_file", { ...good, file_name: "" }).file_name);
  assert.ok(fileProblems("wait_for_file", { ...good, file_name: "x/a.csv" }).file_name);
  for (const directory of ["/etc", "../x", "a/../../b", "a\\b"]) assert.ok(fileProblems("wait_for_file", { ...good, directory }).directory, directory);
  assert.ok(fileProblems("wait_for_file", { ...good, poll_seconds: 0 }).poll_seconds);
  assert.ok(fileProblems("wait_for_file", { ...good, timeout_value: 0 }).timeout_value);
  assert.equal(fileProblems("wait_for_file", { ...good, timeout_value: 0, timeout_enabled: false }).timeout_value, undefined);
  const watch = { ...TYPES.file_watcher.defaults, file_name: "*.csv", archive: true, archive_directory: "" };
  assert.ok(fileProblems("file_watcher", watch).archive_directory);
});

test("summary and outputs", () => {
  assert.equal(fileSummary({ config: { directory: "in/", file_name: "a.csv" } }), "in/a.csv");
  assert.equal(fileSummary({ config: { enabled: false, file_name: "a.csv" } }), "disabled");
  assert.ok(OUTPUTS.file_exists.includes("file_found") && OUTPUTS.wait_for_file.includes("wait_status") && OUTPUTS.file_watcher.includes("files"));
});

// ---------- the page ----------
let dom, calls, overrides, saved, watcher;
const until = async (fn, label, ms = 5000) => { const end = Date.now() + ms; for (;;) { if (fn()) return; if (Date.now() > end) throw new Error(`timed out waiting for: ${label}`); await new Promise((r) => setTimeout(r, 2)); } };
function route(method, p, body) {
  if (p === "/my-permissions") return { permissions: overrides.permissions || ["asset.read", "asset.write", "asset.delete", "run.execute", "run.view"] };
  if (p === "/workflow-components") return CATALOGUE;
  if (p === "/workflows/wf1" && method === "PUT") { saved = body; return { revision: body.base_revision + 1 }; }
  if (p === "/workflows/wf1") return { id: "wf1", project_id: "p1", folder_id: null, workspace_id: "w1", name: "Files", revision: 1, spec: saved ? saved.spec : overrides.spec || WORKFLOW_TEMPLATES.blank.spec };
  if (p === "/projects/p1/sessions") return [];
  if (p.startsWith("/connections")) return [{ name: "demo_pg", type: "postgres" }, { name: "landing", type: "file" }];
  if (p === "/workflows/wf1/file-watcher/start") { watcher = { status: "active", version_no: 1, started_at: "2026-12-28T10:00:00Z" }; return watcher; }
  if (p === "/workflows/wf1/file-watcher/stop") { watcher = { ...watcher, status: "stopped", stop_reason: "stopped by a user" }; return watcher; }
  if (p === "/workflows/wf1/file-watcher") return { watcher, events: watcher ? [{ path: "in/a.csv", status: "triggered", run_id: "r9" }] : [] };
  if (p.startsWith("/workflow-runs?")) return [];
  throw new Error(`fake API has no route for ${method} ${p}`);
}
const root = () => document.getElementById("app");
const q = (k, v) => byAttr(root(), k, v);
const canvasNodes = () => allByClass(root(), "wf-node");
const click = (el) => el.dispatch("click");
const type = (el, value, event = "input") => { el.value = value; el.dispatch(event); };
const toggle = (prop, on) => { const el = q("data-prop", prop); el.checked = on; el.dispatch("change"); };
const sections = () => findAll(root(), (e) => e.attrs["data-section"]).map((e) => e.attrs["data-section"]);
const props = () => findAll(root(), (e) => e.attrs["data-prop"]).map((e) => e.attrs["data-prop"]);

async function open(extra = {}) {
  dom = installDom(); calls = []; overrides = extra; saved = null; watcher = null;
  globalThis.fetch = async (url, opts = {}) => {
    const method = opts.method || "GET", p = url.replace("/api/v1", ""), body = opts.body ? JSON.parse(opts.body) : undefined;
    calls.push({ method, path: p, body });
    const out = route(method, p, body);
    return { ok: true, status: 200, text: async () => JSON.stringify(out) };
  };
  await import("../../frontend/js/app.js?m48" + Math.random());
  const { session } = await import("../../frontend/js/api.js");
  session.set({ token: "tok" + Math.random(), email: "a@b.c", orgId: "o1", orgName: "Acme", role: "org_admin", orgs: [], workspaceId: "w1" });
  dom.win.location.hash = "#/workflow/wf1";
  await until(() => canvasNodes().length > 0, "designer");
}

test("page: File Management category lists the three components; search and drag and drop work", async () => {
  await open();
  for (const t of FILE_TYPES) {
    assert.equal(q("data-add", t).attrs.draggable, "true");
    assert.ok(text(q("data-add", t)).includes(TYPES[t].label));
  }
  type(q("data-role", "component-search"), "watcher");
  assert.ok(q("data-add", "file_watcher") && !q("data-add", "decision"));
  type(q("data-role", "component-search"), "");
  for (const t of FILE_TYPES) {
    await open();
    const data = {};
    const dataTransfer = { setData: (k, v) => { data[k] = v; }, getData: (k) => data[k] || "", get types() { return Object.keys(data); } };
    q("data-add", t).dispatch("dragstart", { dataTransfer });
    q("data-role", "workflow-canvas").dispatch("drop", { dataTransfer, clientX: 400, clientY: 200 });
    assert.equal(canvasNodes().filter((g) => g.classList.contains(`type-${t}`)).length, 1, t);
    assert.ok(q("data-section", "General") && q("data-section", "Output variables"), t);
  }
});

test("page: each panel has its own sections and no setting appears twice", async () => {
  const expected = { file_watcher: ["Directory", "File matching", "Monitoring", "Event handling", "Output variables", "Live monitoring"],
    wait_for_file: ["File", "Wait", "File readiness", "Timeout handling", "Output variables"], file_exists: ["File", "Validation", "Output variables"] };
  for (const t of FILE_TYPES) {
    await open();
    click(q("data-add", t));
    for (const s of expected[t]) assert.ok(sections().includes(s), `${t}: ${s}`);
    const all = props();
    assert.equal(new Set(all).size, all.length, `${t}: duplicated fields ${all}`);
    assert.ok(all.includes("enabled") && all.includes("description") && all.includes("connection"), t);
    const conn = findAll(q("data-prop", "connection"), (e) => e.tagName === "option").map((e) => text(e));
    assert.deepEqual(conn, ["Server data folder", "File connection landing"], "only file connections are offered");
  }
});

test("page: dependent fields appear and disappear", async () => {
  await open();
  click(q("data-add", "wait_for_file"));
  assert.ok(q("data-prop", "timeout_value") && q("data-prop", "stable_seconds"));
  toggle("timeout_enabled", false);
  assert.equal(q("data-prop", "timeout_value"), undefined);
  toggle("check_stability", false);
  assert.equal(q("data-prop", "stable_seconds"), undefined);
});

test("page: configuration is validated, saved and reopened", async () => {
  await open();
  click(q("data-add", "file_exists"));
  type(q("data-prop", "directory"), "../outside");
  assert.ok(text(q("data-problem", "directory")).includes("without '..'"));
  type(q("data-prop", "directory"), "incoming");
  assert.equal(text(q("data-problem", "directory")), "");
  type(q("data-prop", "file_name"), "reference.csv");
  type(q("data-prop", "description"), "Is the reference file there?");
  click(q("data-action", "save"));
  await until(() => saved, "saved");
  const node = saved.spec.nodes.find((n) => n.type === "file_exists");
  assert.deepEqual([node.config.directory, node.config.file_name, node.config.description], ["incoming", "reference.csv", "Is the reference file there?"]);
  await open({ spec: saved.spec });
  assert.ok(canvasNodes().some((g) => g.classList.contains("type-file_exists")));
});

test("page: duplicate and delete", async () => {
  await open();
  click(q("data-add", "wait_for_file"));
  click(q("data-action", "duplicate"));
  const of = () => canvasNodes().filter((g) => g.classList.contains("type-wait_for_file")).length;
  assert.equal(of(), 2);
  document.dispatch("keydown", { key: "Delete" });
  assert.equal(of(), 1);
});

test("page: the watcher panel starts and stops monitoring and lists detected files", async () => {
  await open();
  click(q("data-add", "file_watcher"));
  await until(() => q("data-action", "start-monitoring"), "start button");
  click(q("data-action", "start-monitoring"));
  await until(() => q("data-action", "stop-monitoring"), "stop button");
  assert.ok(text(q("data-role", "watcher-status")).includes("Monitoring"));
  assert.ok(text(q("data-role", "watcher-events")).includes("in/a.csv"));
  click(q("data-action", "stop-monitoring"));
  await until(() => q("data-action", "start-monitoring"), "stopped");
  assert.deepEqual(calls.filter((c) => c.method === "POST").map((c) => c.path), ["/workflows/wf1/file-watcher/start", "/workflows/wf1/file-watcher/stop"]);
});

test("page: without run permission there is no Start button", async () => {
  await open({ permissions: ["asset.read", "asset.write", "run.view"] });
  click(q("data-add", "file_watcher"));
  await until(() => q("data-role", "watcher-status"), "status");
  assert.equal(q("data-action", "start-monitoring"), undefined);
});
