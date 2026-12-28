// M47: the properties of the Shell / Command and Python tasks, and their code editor.
// Like the other components, the panel only edits node.config; the server validates it and decides what may run.
import { h } from "./ui.js";

export const TASK_TYPES = ["shell_task", "python_task"];
export const isTask = (type) => TASK_TYPES.includes(type);
const ENCODINGS = ["utf-8", "latin-1", "cp1252", "utf-16", "ascii"];

/** Problems the browser can see at once, as {field: message}. The server's validation stays the authority. */
export function taskProblems(type, config, environment) {
  const out = {}, whole = (v, lo, hi) => /^\d+$/.test(String(v)) && Number(v) >= lo && Number(v) <= hi;
  if (!config.environment) out.environment = "Choose an execution environment.";
  const max = environment ? environment.max_timeout_seconds : 86400;
  if (!whole(config.timeout_seconds, 1, max)) out.timeout_seconds = `Enter a whole number from 1 to ${max}.`;
  if (!whole(config.retries, 0, 10)) out.retries = "Enter a whole number from 0 to 10.";
  if (!whole(config.retry_interval_seconds, 0, 3600)) out.retry_interval_seconds = "Enter a whole number from 0 to 3600.";
  const codes = String(config.success_exit_codes || "").split(",").map((x) => x.trim()).filter(Boolean);
  if (!codes.length || codes.some((c) => !whole(c, 0, 255))) out.success_exit_codes = "Numbers from 0 to 255, separated by commas.";
  const fromFile = type === "shell_task" ? config.command_type === "script_file" : config.source === "file";
  if (fromFile) { if (!String(config.script_path || "").trim()) out.script_path = "Enter the script file path."; }
  else if (type === "shell_task") { if (!String(config.command || "").trim()) out.command = "Enter a command."; }
  else if (!String(config.code || "").trim()) out.code = "Enter the Python code.";
  if (type === "python_task" && !config.interpreter) out.interpreter = "Choose an interpreter.";
  return out;
}

export function taskSummary(node) {
  const c = node.config || {};
  const fromFile = node.type === "shell_task" ? c.command_type === "script_file" : c.source === "file";
  const what = fromFile ? c.script_path || "no script" : node.type === "shell_task" ? String(c.command || "").trim().split("\n")[0] || "no command"
    : String(c.code || "").trim() ? `${String(c.code).trim().split("\n").length} lines of Python` : "no code";
  return c.enabled === false ? `disabled · ${what}` : what;
}

/** What a new task starts with: the first environment this organisation may use. */
export function presetTask(node, environments) {
  const env = (environments || [])[0];
  if (!isTask(node.type) || !env) return;
  node.config.environment = env.name;
  if (node.type === "python_task") node.config.interpreter = env.interpreters[0] || "";
}

/** A textarea that always works, upgraded to the vendored CodeMirror (highlighting, indentation, find) once it has loaded. */
export function codeEditor({ value, language, label, onInput }) {
  const area = h("textarea", { class: "wf-code-text", rows: 12, spellcheck: "false", wrap: "off", autocomplete: "off", "aria-label": label, "data-prop": language === "python" ? "code" : "command", value: value || "" });
  area.addEventListener("input", (e) => onInput(e.target.value));
  area.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== "Tab") return;
    if (e.key === "Tab" && e.shiftKey) return;                // Shift+Tab leaves the editor
    const a = area.selectionStart, b = area.selectionEnd, text = area.value;
    if (a === undefined || a === null) return;
    const line = text.slice(text.lastIndexOf("\n", a - 1) + 1, a), indent = /^[ \t]*/.exec(line)[0];
    const insert = e.key === "Tab" ? "    " : `\n${indent}${language === "python" && /:\s*$/.test(line) ? "    " : ""}`;
    e.preventDefault();
    area.value = text.slice(0, a) + insert + text.slice(b);
    area.setSelectionRange(a + insert.length, a + insert.length);
    onInput(area.value);
  });
  const host = h("div", { class: "wf-code-host", "data-role": "code-host" });
  const box = h("div", { class: "wf-code", "data-language": language }, area, host);
  if (host.attachShadow) {
    // loaded on demand; if it cannot load, the textarea stays
    import("./workbench.js").then((w) => w.codeView(host, { onChange: (_, text) => { area.value = text; onInput(text); } })).then((view) => {
      view.open(label, { value: area.value, lang: language });
      box.classList.add("rich");
    }).catch(() => {});
  }
  return box;
}

const input = (value, onInput, attrs = {}) => h("input", { type: "text", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const select = (value, options, onChange, attrs = {}) => h("select", { value: String(value ?? ""), ...attrs, on: { change: (e) => onChange(e.target.value) } },
  options.map(([v, l]) => h("option", { value: v }, l)));
const checkbox = (value, label, onChange, attrs = {}) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!value, ...attrs, on: { change: (e) => onChange(e.target.checked) } }), h("span", {}, label));
const area = (value, onInput, attrs = {}) => h("textarea", { rows: 3, spellcheck: "false", value: value ?? "", ...attrs, on: { input: (e) => onInput(e.target.value) } });
const section = (title, ...children) => h("details", { class: "wf-section", open: true, "data-section": title }, h("summary", {}, title), h("div", { class: "wf-section-body" }, ...children));
const lines = (text) => String(text).split("\n").filter((x) => x !== "");

/** A task's fields for the panel's own "General" section, and the sections that follow it (see workflow_props.js).
 *  ctx: { model, node, changed(), redraw(), environments (null when they could not be read), names } */
export function taskSections(ctx) {
  const { model, node } = ctx, c = node.config, python = node.type === "python_task";
  const environments = ctx.environments || [], env = environments.find((e) => e.name === c.environment);
  const problemEls = {};
  const update = () => {
    const found = taskProblems(node.type, c, env);
    for (const [key, el] of Object.entries(problemEls)) el.textContent = found[key] || "";
  };
  const set = (key) => (v) => { c[key] = v; ctx.changed(); update(); };
  const redo = (key) => (v) => { c[key] = v; ctx.changed(); ctx.redraw(); };
  const field = (label, control, { help, tip, required, key, wide } = {}) => {
    const problem = key ? (problemEls[key] = h("small", { class: "bad", "data-problem": key, role: "alert" })) : null;
    return h(wide ? "div" : "label", { class: "field" }, h("span", { class: "flabel", title: tip || help || label }, label, required ? h("span", { class: "wf-req", title: "Required" }, " *") : null),
      control, help ? h("small", { class: "help" }, help) : null, problem);
  };
  const choices = (current, values, empty) => [["", empty], ...values.map((v) => [v, v]), ...(current && !values.includes(current) ? [[current, `${current} (not available)`]] : [])];
  const number = (key, label, help) => field(label, input(c[key], set(key), { "data-prop": key, inputmode: "numeric" }), { help, key, required: true });
  const rows = (key, addLabel, blank, control) => {
    const list = c[key] || (c[key] = []);
    return h("div", { class: "rows", "data-role": key }, list.map((row, i) => h("div", { class: "row" }, control(row),
      h("button", { class: "x", type: "button", title: "Remove", "aria-label": "Remove", on: { click: () => { list.splice(i, 1); ctx.changed(); ctx.redraw(); } } }, "×"))),
      h("button", { class: "add", type: "button", "data-action": `add-${key}`, on: { click: () => { list.push({ ...blank }); ctx.changed(); ctx.redraw(); } } }, addLabel));
  };
  const text = (row, name, hint, attrs = {}) => input(row[name], (v) => { row[name] = v; ctx.changed(); }, { placeholder: hint, "aria-label": hint, "data-map": name, ...attrs });
  const scriptPath = (scripts) => {
    const id = `wf-scripts-${node.id}`;
    return field("Script file path", h("span", {}, input(c.script_path, set("script_path"), { "data-prop": "script_path", list: id, placeholder: python ? "double.py" : "hello.sh" }),
      h("datalist", { id }, scripts.map((s) => h("option", { value: s })))), { required: true, key: "script_path", help: "Relative to the environment's approved scripts folder.", wide: true });
  };
  const argumentsField = field("Execution arguments", area((c.arguments || []).join("\n"), (v) => { c.arguments = lines(v); ctx.changed(); }, { "data-prop": "arguments" }),
    { help: "One argument per line; ${name} inserts a parameter or variable. Each line stays one argument." });

  const general = [
    field("Description", area(c.description, set("description"), { rows: 2, "data-prop": "description", maxlength: 500 })),
    checkbox(c.enabled !== false, "Enabled", (on) => { c.enabled = on; ctx.changed(); }, { "data-prop": "enabled" }),
    field("Execution environment", select(c.environment, choices(c.environment, environments.map((e) => e.name), "Choose an environment…"), redo("environment"), { "data-prop": "environment" }),
      { required: true, key: "environment", help: env ? env.description : null }),
    ctx.environments && !environments.length ? h("p", { class: "bad", "data-role": "tasks-disabled" }, "Script tasks are not enabled for your organisation. An administrator sets DFX_TASK_POLICY on the server.") : null,
    ctx.environments === null ? h("p", { class: "bad" }, "The execution environments could not be read.") : null];

  let main;
  if (!python) {
    const mode = c.command_type || "command";
    main = section("Command configuration",
      field("Command / script type", select(mode, [["command", "Approved commands"], ["script_file", "Approved script file"], ["inline", "Inline shell script"]], redo("command_type"), { "data-prop": "command_type" }),
        { help: env && mode === "inline" && !env.allow_inline_shell ? "Inline scripts are not allowed in this environment." : null }),
      mode === "script_file" ? scriptPath(env ? env.shell_scripts : [])
        : field(mode === "inline" ? "Script content" : "Command content", codeEditor({ value: c.command, language: "shell", label: `Command of ${node.id}`, onInput: set("command") }),
          { required: true, key: "command", wide: true, help: mode === "command" ? `One command per line, run without a shell (no pipes or ;). Approved: ${env ? env.commands.join(", ") || "none" : "choose an environment"}.` : "Runs with bash inside the sandbox." }),
      argumentsField,
      field("Working directory", input(c.working_directory, set("working_directory"), { "data-prop": "working_directory", placeholder: "(temporary folder)" }), { help: "Relative to the environment's work folder. Empty: a private temporary folder." }));
  } else {
    const source = c.source || "inline";
    main = section("Python configuration",
      field("Source", select(source, [["inline", "Code entered here"], ["file", "Approved script file"]], redo("source"), { "data-prop": "source" }),
        { help: env && source === "inline" && !env.allow_inline_python ? "Inline code is not allowed in this environment." : null }),
      source === "file" ? scriptPath(env ? env.python_scripts : [])
        : field("Python code", codeEditor({ value: c.code, language: "python", label: `Python code of ${node.id}`, onInput: set("code") }),
          { required: true, key: "code", wide: true, help: "Read inputs['name']; set outputs['name'] or result to return values. Syntax is checked by Validate." }),
      field("Python interpreter", select(c.interpreter, choices(c.interpreter, env ? env.interpreters : [], "Choose an interpreter…"), set("interpreter"), { "data-prop": "interpreter" }),
        { required: true, key: "interpreter", help: "Interpreters and virtual environments approved by the administrator." }),
      argumentsField,
      field("Working directory", input(c.working_directory, set("working_directory"), { "data-prop": "working_directory", placeholder: "(temporary folder)" }), { help: "Relative to the environment's work folder. Empty: a private temporary folder." }),
      field("Required libraries", area((c.requirements || []).join("\n"), (v) => { c.requirements = lines(v).map((x) => x.trim()).filter(Boolean); ctx.changed(); }, { rows: 2, "data-prop": "requirements" }),
        { help: `One per line, name or name==version. Checked, never installed. Allowed: ${env && env.libraries.length ? env.libraries.join(", ") : "none"}.` }));
  }

  const execution = section("Execution settings",
    number("timeout_seconds", "Execution timeout (seconds)"),
    number("retries", "Retry count", "Only use retries when running it twice is safe."),
    number("retry_interval_seconds", "Retry interval (seconds)"),
    field("Success exit codes", input(c.success_exit_codes, set("success_exit_codes"), { "data-prop": "success_exit_codes" }), { key: "success_exit_codes", help: "Any other exit code is a failure." }),
    checkbox(c.continue_on_error, "Continue on error", set("continue_on_error"), { "data-prop": "continue_on_error" }),
    checkbox(c.capture_stdout !== false, "Capture standard output", set("capture_stdout"), { "data-prop": "capture_stdout" }),
    checkbox(c.capture_stderr !== false, "Capture standard error", set("capture_stderr"), { "data-prop": "capture_stderr" }),
    h("p", { class: "help" }, "For a separate failure path, add a Catch Error scoped to this step."));

  const sources = ["status", "exit_code", "stdout", "stderr", ...(python ? ["result"] : [])];
  const io = section("Input and output",
    python ? field("Input parameters", rows("inputs", "+ input", { name: "", expression: "", required: true }, (r) => [
      text(r, "name", "input name"), text(r, "expression", "$parameter or expression"),
      checkbox(r.required !== false, "required", (on) => { r.required = on; ctx.changed(); })]), { wide: true, help: `Available: ${ctx.names.map((n) => `$${n}`).join(", ")}. Earlier tasks pass values on through variables.` }) : null,
    field("Output variables", rows("outputs", "+ output", { name: "", from: "" }, (r) => [
      select(r.name, [["", "variable…"], ...model.variables.map((v) => [v.name, v.name])], (v) => { r.name = v; ctx.changed(); }, { "data-map": "variable", "aria-label": "Variable" }),
      text(r, "from", python ? "stdout, result.total…" : "stdout, exit_code…", { list: `wf-from-${node.id}` })]),
      { wide: true, help: model.variables.length ? `Task outputs: ${sources.join(", ")}${python ? ", or a key of outputs" : ""}.` : "Declare variables in the Workflow tab first." }),
    h("datalist", { id: `wf-from-${node.id}` }, sources.map((s) => h("option", { value: s }))));

  const environment = section("Environment variables",
    field("Values", rows("env", "+ variable", { name: "", value: "" }, (r) => [text(r, "name", "NAME"), text(r, "value", "value or ${name}")]),
      { wide: true, help: `Allowed names: ${env && env.env_names.length ? env.env_names.join(", ") : "none"}. Never put secrets here.` }),
    field("References (secrets)", rows("env_refs", "+ reference", { name: "", ref: "" }, (r) => [text(r, "name", "NAME"),
      select(r.ref, choices(r.ref, env ? env.env_refs : [], "reference…"), (v) => { r.ref = v; ctx.changed(); }, { "data-map": "ref", "aria-label": "Reference" })]),
      { wide: true, help: "Resolved on the server when the task starts; masked in its output." }));

  const advanced = section("Advanced settings",
    field("Execution user / service account", select(c.service_account || "default", (env ? env.service_accounts : ["default"]).map((a) => [a, a]), set("service_account"), { "data-prop": "service_account" })),
    field("Execution priority", select(c.priority || "normal", [["normal", "Normal"], ["low", "Low"], ["lowest", "Lowest"]], set("priority"), { "data-prop": "priority" }), { help: "Process priority can only be lowered." }),
    field("Output encoding", select(c.encoding || "utf-8", ENCODINGS.map((e) => [e, e]), set("encoding"), { "data-prop": "encoding" })),
    field("Logging", select(c.log_output || "always", [["always", "Keep output"], ["on_failure", "Keep output only when it fails"], ["never", "Do not keep output"]], set("log_output"), { "data-prop": "log_output" })),
    checkbox(c.rerun_if_interrupted, "Run again if the service restarts while it is running", set("rerun_if_interrupted"), { "data-prop": "rerun_if_interrupted" }));

  update();
  return { general, sections: [main, execution, io, environment, advanced] };
}
