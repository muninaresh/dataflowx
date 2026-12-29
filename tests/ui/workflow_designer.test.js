// M41: the Workflow Designer — the pure model, and the page run against the DOM stub with a fake API.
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

test("model: every component can be added with its default configuration; only one Start", () => {
  const m = blank();
  for (const type of SIXTEEN.filter((t) => t !== "start")) assert.ok(W.addNode(m, TYPES, type, 10, 10).ok, type);
  assert.equal(W.addNode(m, TYPES, "start", 0, 0).ok, false);
  assert.equal(new Set(m.nodes.map((n) => n.id)).size, m.nodes.length);
});

test("model: connecting moves an occupied output, and refuses self links, cycles and links into Start or Catch", () => {
  const m = W.fromSpec({ nodes: [{ id: "s", type: "start" }, { id: "a", type: "wait", config: {} }, { id: "b", type: "wait", config: {} }, { id: "c", type: "catch", config: {} }], edges: [] });
  assert.ok(W.connect(m, TYPES, "s", "out", "a").ok);
  assert.equal(W.connect(m, TYPES, "s", "out", "b").replaced, true);
  assert.equal(m.edges.length, 1);
  assert.ok(W.connect(m, TYPES, "b", "out", "a").ok);
  for (const [from, to] of [["a", "a"], ["a", "b"], ["a", "s"], ["a", "c"]]) assert.equal(W.connect(m, TYPES, from, "out", to).ok, false, `${from}>${to}`);
  assert.equal(W.connect(m, TYPES, "a", "nope", "b").ok, false);
});

test("model: switch cases and parallel branches create outputs; removing them removes their links", () => {
  const m = blank();
  const sw = W.addNode(m, TYPES, "switch", 0, 0).node, p = W.addNode(m, TYPES, "parallel", 0, 0).node;
  sw.config.cases = [{ id: "c1", value: "x" }, { id: "c2", value: "y" }];
  assert.deepEqual(W.portsOf(sw, TYPES), ["c1", "c2", "default"]);
  p.config.branches = 3;
  assert.deepEqual(W.portsOf(p, TYPES), ["b1", "b2", "b3"]);
  W.connect(m, TYPES, p.id, "b3", "finish");
  p.config.branches = 2;
  W.pruneEdges(m, TYPES);
  assert.equal(m.edges.some((e) => e.port === "b3"), false);
  assert.equal(W.portLabel(sw, "c2"), "y");
});

test("model: deleting a step also clears links, jump targets and catch scopes that named it", () => {
  const m = blank();
  const w = W.addNode(m, TYPES, "wait", 0, 0).node, j = W.addNode(m, TYPES, "jump", 0, 0).node, c = W.addNode(m, TYPES, "catch", 0, 0).node;
  j.config.target = w.id; c.config.nodes = [w.id];
  W.connect(m, TYPES, "start", "out", w.id);
  W.removeNode(m, w.id);
  assert.deepEqual([j.config.target, c.config.nodes, m.edges.some((e) => e.to === w.id)], ["", [], false]);
});

test("model: save and reopen keeps the structure, configuration, layout, parameters and variables", () => {
  for (const name of ["integration", "abort", "failure"]) {
    const spec = WORKFLOW_TEMPLATES[name].spec, again = W.toSpec(W.fromSpec(spec));
    assert.deepEqual(W.toSpec(W.fromSpec(again)), again, name);
    assert.equal(again.nodes.length, spec.nodes.length);
    assert.equal(again.edges.length, spec.edges.length);
    assert.deepEqual(again.layout, spec.layout);
    assert.deepEqual(again.parameters, spec.parameters || []);
  }
});

test("model: loop and handler boundaries, connection kinds and tidy layout", () => {
  const m = W.fromSpec(WORKFLOW_TEMPLATES.integration.spec);
  const boxes = W.regionBoxes(m);
  assert.equal(boxes.filter((b) => b.kind === "loop").length, 3);
  assert.equal(boxes.filter((b) => b.kind === "handler").length, 1);
  const kinds = new Set(m.edges.map((e) => W.edgeKind(m, e)));
  for (const k of ["normal", "true", "false", "case", "default", "parallel", "body", "done", "error"]) assert.ok(kinds.has(k), k);
  const ab = W.fromSpec(WORKFLOW_TEMPLATES.abort.spec);
  assert.ok(ab.edges.some((e) => W.edgeKind(ab, e) === "terminate"));
  W.autoLayout(m);
  assert.equal(new Set(m.nodes.map((n) => `${n.x},${n.y}`)).size, m.nodes.length, "no two steps on top of each other");
});

test("model: names of parameters and variables are checked", () => {
  const m = W.fromSpec({ nodes: [], edges: [], parameters: [{ name: "a" }], variables: [{ name: "b" }] });
  assert.match(W.declarationProblem(m, "variables", 1, "a"), /already used/);
  assert.match(W.declarationProblem(m, "variables", 1, "2x"), /letters/);
  assert.match(W.declarationProblem(m, "variables", 1, "execution_id"), /reserved/);
  assert.equal(W.declarationProblem(m, "variables", 0, "b"), null);
});

// ---------- the page ----------
let dom, calls, overrides, saved;
const flush = () => new Promise((r) => setTimeout(r, 0));
const until = async (fn, label, ms = 5000) => { const end = Date.now() + ms; for (;;) { if (fn()) return; if (Date.now() > end) throw new Error(`timed out waiting for: ${label}`); await new Promise((r) => setTimeout(r, 2)); } };
function route(method, p, body) {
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

test("page: palette has all sixteen components in categories with icon, name and description", async () => {
  await open();
  for (const t of SIXTEEN) {
    const item = q("data-add", t);
    assert.ok(item, t);
    assert.equal(item.attrs.draggable, "true");
    assert.ok(text(item).includes(TYPES[t].label) && text(item).includes(TYPES[t].description), t);
    assert.ok(find(item, (e) => e.tagName === "svg"), "icon");
  }
  const cats = findAll(root(), (e) => e.attrs["data-category"]).map((e) => e.attrs["data-category"]);
  assert.deepEqual(cats, ["lifecycle", "routing", "parallel", "looping", "control", "errors", "activities", "files"]);
});

test("page: search filters the palette and categories collapse", async () => {
  await open();
  type(q("data-role", "component-search"), "loop");
  assert.ok(q("data-add", "while") && !q("data-add", "wait"));
  type(q("data-role", "component-search"), "zzz");
  assert.ok(q("data-role", "no-components"));
  type(q("data-role", "component-search"), "");
  click(find(q("data-category", "routing"), (e) => e.attrs["data-action"] === "toggle-category"));
  assert.equal(q("data-add", "decision"), undefined);
});

test("page: drag and drop adds each component and shows only its own properties", async () => {
  for (const t of SIXTEEN.filter((x) => x !== "start")) {
    await open();
    const data = {};
    const dataTransfer = { setData: (k, v) => { data[k] = v; }, getData: (k) => data[k] || "", get types() { return Object.keys(data); } };
    q("data-add", t).dispatch("dragstart", { dataTransfer });
    q("data-role", "workflow-canvas").dispatch("drop", { dataTransfer, clientX: 400, clientY: 200 });
    const added = canvasNodes().filter((g) => g.classList.contains(`type-${t}`));
    assert.equal(added.length, t === "end" ? 2 : 1, t);
    assert.ok(q("data-section", "General"), t);
    assert.ok(findAll(root(), (e) => e.attrs["data-section"]).length >= 2, `${t} has a configuration section`);
    assert.equal(!!q("data-prop", "condition"), ["decision", "while", "until"].includes(t), `condition field for ${t}`);
    assert.equal(!!q("data-prop", "duration"), t === "wait");
    assert.equal(!!q("data-prop", "max_concurrency"), false);
  }
});

test("page: connect by dragging, select and delete a connection, then delete a step with the keyboard", async () => {
  await open();
  click(q("data-add", "decision"));
  const port = find(root(), (e) => e.attrs["data-out-port"] === "true");
  press(port);
  document.elementFromPoint = () => canvasNodes().find((g) => g.attrs["data-node"] === "finish");
  dom.win.dispatch("pointerup", { clientX: 1, clientY: 1 });
  assert.ok(allByClass(root(), "wf-edge").some((e) => e.classList.contains("true")));
  const before = allByClass(root(), "edge-hit").length;
  press(find(root(), (e) => e.attrs["data-from-port"] === "true"));
  assert.match(text(q("data-role", "edge-info")), /True/);
  click(q("data-action", "delete"));
  assert.equal(allByClass(root(), "edge-hit").length, before - 1);
  select("decision_1");
  document.dispatch("keydown", { key: "Delete" });
  assert.equal(canvasNodes().some((g) => g.classList.contains("type-decision")), false);
});

test("page: moving a step keeps its connections; zoom and pan change the view", async () => {
  await open();
  const view = () => q("data-role", "workflow-canvas").childNodes[0].attrs.transform;
  const at = () => canvasNodes().find((g) => g.attrs["data-node"] === "finish").attrs.transform;
  const from = at(), links = allByClass(root(), "wf-edge").length;
  press(canvasNodes().find((g) => g.attrs["data-node"] === "finish"));
  dom.win.dispatch("pointermove", { clientX: 90, clientY: 60 });
  dom.win.dispatch("pointerup", {});
  assert.notEqual(at(), from);
  assert.equal(allByClass(root(), "wf-edge").length, links);
  const v = view();
  click(q("data-action", "zoom-in"));
  assert.notEqual(view(), v);
  const zoomed = view();
  press(q("data-role", "workflow-canvas"));
  dom.win.dispatch("pointermove", { clientX: 40, clientY: 30 });
  dom.win.dispatch("pointerup", {});
  assert.notEqual(view(), zoomed);
});

test("page: configure, save and reload", async () => {
  await open();
  click(q("data-add", "wait"));
  type(q("data-prop", "duration"), "5");
  type(q("data-prop", "unit"), "minutes", "change");
  assert.match(text(q("data-role", "status")), /unsaved/);
  click(q("data-action", "save"));
  await until(() => saved, "saved");
  assert.equal(saved.base_revision, 1);
  const wait = saved.spec.nodes.find((n) => n.type === "wait");
  assert.deepEqual([wait.config.duration, wait.config.unit, !!saved.spec.layout[wait.id]], ["5", "minutes", true]);
  await until(() => /revision 2/.test(text(q("data-role", "status"))), "revision");
  dom.win.location.hash = "#/nowhere"; await flush();
  dom.win.location.hash = "#/workflow/wf1";
  await until(() => canvasNodes().some((g) => g.classList.contains("type-wait")), "reopened");
});

test("page: switch cases, loop mode and catch scope reveal their settings", async () => {
  await open();
  click(q("data-add", "switch"));
  click(q("data-action", "add-case"));
  assert.ok(findAll(root(), (e) => e.attrs["data-case"]).length >= 1);
  click(q("data-add", "for_each"));
  type(q("data-prop", "mode"), "parallel", "change");
  assert.ok(q("data-prop", "max_concurrency"));
  type(q("data-prop", "source"), "files", "change");
  assert.ok(q("data-prop", "pattern") && !q("data-prop", "collection"));
  click(q("data-add", "catch"));
  type(q("data-prop", "scope"), "nodes", "change");
  assert.ok(q("data-prop", "nodes"));
});

test("page: parameters and variables are declared in the Workflow tab", async () => {
  await open();
  click(q("data-tab", "workflow"));
  click(q("data-action", "add-parameters"));
  click(q("data-action", "add-variables"));
  click(q("data-action", "save"));
  await until(() => saved, "saved");
  assert.deepEqual([saved.spec.parameters.map((p) => p.name), saved.spec.variables.map((v) => v.name)], [["param1"], ["var1"]]);
});

test("page: validation messages are listed and clicking one opens the component", async () => {
  await open({ validation: { errors: [{ node: "finish", code: "UNCONNECTED", message: "End: not connected" }], warnings: [] } });
  click(q("data-action", "validate"));
  await until(() => q("data-issue", "UNCONNECTED"), "errors");
  assert.ok(canvasNodes().find((g) => g.attrs["data-node"] === "finish").classList.contains("err"));
  click(q("data-issue", "UNCONNECTED"));
  assert.ok(q("data-node-props", "finish"));
});

test("page: run shows status, errors, outputs, the log with its iteration, and colours the steps", async () => {
  await open();
  click(q("data-action", "run"));
  await until(() => q("data-role", "run-log"), "run detail");
  assert.match(text(q("data-role", "run-errors")), /NO_STOCK/);
  assert.match(text(q("data-role", "run-log")), /main\/loop\[0\]/);
  assert.match(text(q("data-role", "run-outputs")), /k1/);
  assert.ok(canvasNodes().find((g) => g.attrs["data-node"] === "finish").classList.contains("st-skipped"));
  assert.ok(calls.some((c) => c.method === "POST" && c.path === "/workflows/wf1/run"));
});

test("page: a log longer than one server page is fetched completely", async () => {
  await open();
  const entry = (seq) => ({ seq, at: "2026-12-23T10:00:00Z", frame: "main", node: "start", level: "info", message: `entry ${seq}` });
  const page = (from, count) => ({ id: "r1", revision: 1, status: "succeeded", started_at: "2026-12-23T10:00:00Z", result: {}, events: Array.from({ length: count }, (_, i) => entry(from + i)) });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts) => (url.includes("/workflow-runs/r1") ? { ok: true, status: 200, text: async () => JSON.stringify(url.includes("after=1000") ? page(1001, 5) : page(1, 1000)) } : real(url, opts));
  click(q("data-action", "run"));
  await until(() => q("data-role", "run-log") && /entry 1005/.test(text(q("data-role", "run-log"))), "second page of the log");
});

test("page: a run is not started while there are validation errors", async () => {
  await open({ validation: { errors: [{ node: "finish", code: "X", message: "bad" }], warnings: [] } });
  click(q("data-action", "run"));
  await until(() => q("data-issue", "X"), "errors");
  assert.equal(calls.some((c) => c.path === "/workflows/wf1/run"), false);
});

test("page: a viewer cannot save, delete or add components", async () => {
  await open({ permissions: ["asset.read", "run.view"] });
  assert.equal(q("data-action", "save"), undefined);
  assert.equal(q("data-action", "run"), undefined);
  assert.equal(q("data-action", "delete-workflow"), undefined);
  const count = canvasNodes().length;
  click(q("data-add", "wait"));
  assert.equal(canvasNodes().length, count);
});
