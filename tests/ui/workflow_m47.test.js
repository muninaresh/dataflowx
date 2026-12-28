// M47: Shell / Command and Python task panels (logic and DOM). The real-browser run is tests/browser/m47_ui.py.
import test from "node:test";
import assert from "node:assert/strict";
import { installDom } from "./dom_stub.js";

installDom();
const T = await import("../../frontend/js/task_ui.js");
const M = await import("../../frontend/js/task_monitor.js");
const { WORKFLOW_ICONS } = await import("../../frontend/js/workflow_icons.js");

const ENV = { name: "standard", commands: ["echo"], interpreters: ["python3"], libraries: [], env_refs: [], env_names: ["APP_*"], service_accounts: ["default"],
  shell_scripts: ["hello.sh"], python_scripts: ["double.py"], allow_inline_python: true, allow_inline_shell: false, max_timeout_seconds: 600 };
const config = (extra = {}) => ({ environment: "standard", timeout_seconds: 60, retries: 0, retry_interval_seconds: 30, success_exit_codes: "0", outputs: [], env: [], env_refs: [], arguments: [], ...extra });

test("required fields and ranges are reported", () => {
  assert.deepEqual(T.taskProblems("shell_task", config({ command: "echo hi" }), ENV), {});
  const bad = T.taskProblems("shell_task", config({ environment: "", command: " ", timeout_seconds: 601, retries: 11, success_exit_codes: "a" }), ENV);
  assert.deepEqual(Object.keys(bad).sort(), ["command", "environment", "retries", "success_exit_codes", "timeout_seconds"]);
  assert.deepEqual(Object.keys(T.taskProblems("python_task", config({ source: "inline", code: "" }), ENV)).sort(), ["code", "interpreter"]);
  assert.ok(T.taskProblems("python_task", config({ source: "file", interpreter: "python3" }), ENV).script_path);
});

test("a new task takes the first environment and interpreter; other steps are untouched", () => {
  const py = { type: "python_task", config: {} }, wait = { type: "wait", config: {} };
  T.presetTask(py, [ENV]);
  T.presetTask(wait, [ENV]);
  assert.deepEqual([py.config, wait.config], [{ environment: "standard", interpreter: "python3" }, {}]);
});

test("canvas summary", () => {
  assert.equal(T.taskSummary({ type: "shell_task", config: { command: "echo a\npwd" } }), "echo a");
  assert.equal(T.taskSummary({ type: "python_task", config: { code: "a\nb\n" } }), "2 lines of Python");
  assert.equal(T.taskSummary({ type: "python_task", config: { source: "file", script_path: "x.py", enabled: false } }), "disabled · x.py");
});

const panel = (type, extra = {}, environments = [ENV]) => T.taskSections({ model: { variables: [{ name: "v" }], parameters: [] }, node: { id: "n1", type, config: config(extra) },
  changed() {}, redraw() {}, environments, names: ["execution_id"] });

test("the panel is in named sections and offers only what the environment allows", () => {
  const shell = panel("shell_task", { command: "" });
  assert.deepEqual(shell.sections.map((s) => s.getAttribute("data-section")), ["Command configuration", "Execution settings", "Input and output", "Environment variables", "Advanced settings"]);
  assert.ok(shell.general.length >= 3);
  const python = panel("python_task", { source: "inline", code: "x" });
  assert.equal(python.sections[0].getAttribute("data-section"), "Python configuration");
});

test("task details hide output from roles that may not read it", () => {
  const base = { task_type: "python_task", status: "failed", attempt: 2, id: "i", stdout: "OUT", stderr: "ERR" };
  const open = M.taskDetails(base).textContent, hidden = M.taskDetails({ ...base, output_hidden: true, stdout: null, stderr: null }).textContent;
  assert.ok(open.includes("OUT") && open.includes("ERR"));
  assert.ok(hidden.includes("may not read task output") && !hidden.includes("Standard output"));
});

test("both components have icons", () => assert.ok(WORKFLOW_ICONS.shell_task && WORKFLOW_ICONS.python_task));
