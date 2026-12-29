// M41: the properties of one workflow component, in logical sections. Only what applies to the component is shown.
import { h } from "./ui.js";
import * as W from "./workflow_model.js";
import { workflowIcon } from "./workflow_icons.js";
import { ROOT_LABEL } from "./workflow_picker.js";
import { isTask, taskSections } from "./task_ui.js";
import { isFileStep, fileSections } from "./file_ui.js";

const input = (value, onInput, attrs = {}) => h("input", { type: "text", value: value === undefined || value === null ? "" : String(value), ...attrs, on: { input: (e) => onInput(e.target.value) } });
const select = (value, options, onChange, attrs = {}) => h("select", { value: value === undefined || value === null ? "" : String(value), ...attrs, on: { change: (e) => onChange(e.target.value) } },
  options.map(([v, l]) => h("option", { value: v }, l)));
const checkbox = (value, label, onChange, attrs = {}) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!value, ...attrs, on: { change: (e) => onChange(e.target.checked) } }), h("span", {}, label));
/** A labelled control with a tooltip on the label and an optional line of help. */
const row = (label, control, help, tip) => h("label", { class: "field" }, h("span", { class: "flabel", title: tip || help || label }, label), control, help ? h("small", { class: "help" }, help) : null);
const section = (title, ...children) => h("details", { class: "wf-section", open: true, "data-section": title }, h("summary", {}, title), h("div", { class: "wf-section-body" }, ...children));

export function namesInScope(model, nodeId) {
  const out = [...model.parameters.map((p) => p.name), ...model.variables.map((v) => v.name)];
  const regions = W.regions(model);
  for (const [owner, members] of Object.entries(regions)) {
    if (!members.has(nodeId)) continue;
    const n = W.getNode(model, owner);
    if (n.type === "catch") out.push("error_code", "error_message", "error_node", "error_details");
    else {
      out.push(n.config.index_variable || "index");
      if (n.type === "for_each") out.push(n.config.item_variable || "item");
    }
  }
  return [...out.filter(Boolean), "execution_id", "RUN_START", "RUN_DATE"];
}

/** ctx: { model, types, node, changed(), redraw(), sessions, connections, remove(), issues } */
export function nodeProperties(ctx) {
  const { model, node, types } = ctx;
  const c = node.config, info = types[node.type];
  const set = (key) => (v) => { c[key] = v; ctx.changed(); };
  const setAndRedraw = (key) => (v) => { c[key] = v; ctx.changed(); ctx.redraw(); };
  const expr = (key, label, placeholder, help) => row(label, h("textarea", { rows: 2, value: c[key] || "", placeholder, "data-prop": key, spellcheck: "false", on: { input: (e) => set(key)(e.target.value) } }), help);
  const number = (key, label, help, attrs = {}) => row(label, input(c[key], set(key), { "data-prop": key, inputmode: "numeric", ...attrs }), help);
  const variableHint = () => h("p", { class: "help", "data-role": "wf-names" }, "Expressions use $name. Available here: ", namesInScope(model, node.id).map((n) => `$${n}`).join(", "));
  const branchList = () => h("ul", { class: "wf-branches", "data-role": "branches" }, W.portsOf(node, types).map((port) => {
    const e = model.edges.find((x) => x.from === node.id && x.port === port);
    return h("li", {}, h("strong", {}, W.portLabel(node, port) || "next"), " → ", e ? (W.getNode(model, e.to) || {}).name : h("em", {}, "not connected"));
  }));

  const general = section("General",
    row("Name", input(node.name, (v) => { node.name = v || node.id; ctx.changed(); }, { "data-prop": "name", maxlength: 80 })),
    h("p", { class: "help" }, `${info.label}. ${info.description} Step id: ${node.id}`));
  const out = [general];
  const t = node.type;

  if (t === "start") out.push(section("Configuration", h("p", { class: "help" }, "Parameters and variables are declared in the Workflow tab. They are initialised here when a run starts.")));
  if (t === "end") {
    const all = [...model.parameters.map((p) => p.name), ...model.variables.map((v) => v.name)];
    out.push(section("Configuration", h("p", { class: "flabel" }, "Outputs recorded in the run summary"),
      all.length ? h("div", { "data-prop": "outputs" }, all.map((n) => checkbox((c.outputs || []).includes(n), n, (on) => {
        c.outputs = on ? [...(c.outputs || []), n] : (c.outputs || []).filter((x) => x !== n); ctx.changed();
      }, { "data-output": n }))) : h("p", { class: "help" }, "Declare parameters or variables in the Workflow tab first.")));
  }
  if (t === "decision") out.push(section("Conditions", expr("condition", "Condition", "$order_total > 1000", "True takes the True path; false or empty takes the False path."), variableHint()), section("Configuration", branchList()));
  if (t === "switch") {
    const cases = c.cases || (c.cases = []);
    const nextId = () => { let i = 1; while (cases.some((x) => x.id === `c${i}`)) i += 1; return `c${i}`; };
    out.push(section("Conditions", expr("expression", "Switch expression", "$priority", "Evaluated once per run of this step."), variableHint()),
      section("Configuration",
        h("p", { class: "flabel" }, "Cases"),
        h("div", { class: "rows", "data-role": "cases" }, cases.map((cs, i) => h("div", { class: "row" },
          input(cs.value, (v) => { cs.value = v; ctx.changed(); }, { "data-case": cs.id, placeholder: "value", "aria-label": "Case value" }),
          h("button", { class: "x", type: "button", title: "Remove this case", "data-action": "remove-case", on: { click: () => { cases.splice(i, 1); W.pruneEdges(model, types); ctx.changed(); ctx.redraw(); } } }, "×"))),
          h("button", { class: "add", type: "button", "data-action": "add-case", on: { click: () => { cases.push({ id: nextId(), value: "" }); ctx.changed(); ctx.redraw(); } } }, "+ case")),
        checkbox(c.case_insensitive, "Ignore upper / lower case", set("case_insensitive")),
        h("p", { class: "help" }, "The default branch is taken when no case matches."), branchList()));
  }
  if (t === "parallel") out.push(
    section("Configuration", row("Number of branches", select(c.branches || 2, Array.from({ length: 9 }, (_, i) => [String(i + 2), String(i + 2)]), (v) => { c.branches = Number(v); W.pruneEdges(model, types); ctx.changed(); ctx.redraw(); }, { "data-prop": "branches" })), branchList()),
    section("Execution Settings", h("p", { class: "help" }, "All branches start at the same time. Join them with a Merge / Join.")),
    section("Error Handling", row("When a branch fails", select(c.failure_policy, [["fail_fast", "Fail fast: stop the other branches"], ["wait_all", "Let the other branches finish first"]], set("failure_policy"), { "data-prop": "failure_policy" }))));
  if (t === "merge") {
    const incoming = model.edges.filter((e) => e.to === node.id);
    out.push(section("Configuration", h("p", { class: "flabel" }, `Incoming branches (${incoming.length})`),
      h("ul", { class: "wf-branches", "data-role": "incoming" }, incoming.map((e) => h("li", {}, (W.getNode(model, e.from) || {}).name)))),
      section("Execution Settings",
        row("Synchronization", select(c.policy, [["all", "Wait for all branches"], ["any", "Continue when any branch completes"]], setAndRedraw("policy"), { "data-prop": "policy" })),
        c.policy === "any" ? checkbox(c.cancel_remaining !== false, "Cancel the branches still running", set("cancel_remaining"), { "data-prop": "cancel_remaining" }) : null),
      section("Error Handling", row("If a branch failed", select(c.on_failure, [["fail", "Fail"], ["continue", "Continue if at least one branch succeeded"]], set("on_failure"), { "data-prop": "on_failure" }),
        "Applies when the Parallel Paths step lets the other branches finish.")));
  }
  if (t === "wait") out.push(section("Configuration",
    row("Duration", input(c.duration, set("duration"), { "data-prop": "duration" }), "A number, or an expression such as $delay. At most 7 days."),
    row("Time unit", select(c.unit, [["seconds", "Seconds"], ["minutes", "Minutes"], ["hours", "Hours"]], set("unit"), { "data-prop": "unit" })),
    h("p", { class: "help" }, "A waiting run is saved in the database and holds no worker.")));
  if (t === "jump") out.push(section("Configuration",
    row("Target step", jumpSelect(ctx, c), "Choosing a step connects to it. It must be in the same loop body or path as this Jump.")),
    section("Advanced Settings", number("max_jumps", "Maximum jumps per run", "Loop protection: the run fails with JUMP_LIMIT beyond this.")));
  if (t === "terminate") out.push(section("Configuration",
    row("Final status", select(c.status, [["failed", "Failed"], ["succeeded", "Succeeded"], ["cancelled", "Cancelled"], ["aborted", "Aborted"]], set("status"), { "data-prop": "status" })),
    row("Reason", input(c.reason, set("reason"), { "data-prop": "reason" }), "Recorded with the run. ${name} inserts a variable."),
    h("p", { class: "help" }, "Stops every active branch and loop. A mapping already running finishes, but nothing new starts.")));
  if (t === "for_each") {
    const source = c.source || "expression";
    const sourceFields = source === "expression" ? [expr("collection", "Collection expression", "$files", "An array parameter or variable.")]
      : source === "list" ? [row("Items", h("textarea", { rows: 4, value: (c.items || []).join("\n"), "data-prop": "items", on: { input: (e) => { c.items = e.target.value.split("\n").filter((x) => x.trim() !== ""); ctx.changed(); } } }), "One item per line.")]
      : source === "files" ? [row("File pattern", input(c.pattern, set("pattern"), { "data-prop": "pattern", placeholder: "source_files/*.csv" }), "Inside the server's data folder.")]
      : source === "records" ? [row("Delimited file", input(c.path, set("path"), { "data-prop": "path", placeholder: "source_files/customers.csv" }), "The first line names the fields; each record is $item_FIELD. Database query results are not supported."),
        row("Delimiter", input(c.delimiter, set("delimiter"), { "data-prop": "delimiter", maxlength: 1 }))]
      : [row("Connection", select(c.connection, [["", "Choose a connection…"], ...ctx.connections.map((n) => [n, n])], set("connection"), { "data-prop": "connection" })),
        row("Schema", input(c.schema, set("schema"), { "data-prop": "schema", placeholder: "public" }), "Each item is a table name.")];
    out.push(section("Configuration",
      row("Iterate over", select(source, [["expression", "Array parameter / variable"], ["list", "Fixed list"], ["files", "Files"], ["records", "Records of a file"], ["tables", "Tables of a connection"]], setAndRedraw("source"), { "data-prop": "source" })),
      ...sourceFields,
      row("Current item variable", input(c.item_variable, set("item_variable"), { "data-prop": "item_variable" })),
      row("Index variable", input(c.index_variable, set("index_variable"), { "data-prop": "index_variable" }), "Starts at 0.")),
      section("Execution Settings",
        row("Mode", select(c.mode, [["sequential", "Sequential"], ["parallel", "Parallel"]], setAndRedraw("mode"), { "data-prop": "mode" })),
        c.mode === "parallel" ? number("max_concurrency", "Maximum concurrency", "1 to 32 iterations at once.") : null),
      section("Advanced Settings", number("max_iterations", "Maximum items", "A larger collection fails with LOOP_LIMIT.")));
  }
  if (t === "while" || t === "until") out.push(
    section("Conditions", expr("condition", "Loop condition", "$counter < 10", t === "while" ? "Checked before every iteration; the body repeats while it is true." : "The loop stops when it becomes true."), variableHint()),
    section("Execution Settings", number("max_iterations", "Maximum iterations", "The run fails with LOOP_LIMIT if the loop would go further."),
      t === "until" ? row("Check the condition", select(c.check, [["after", "After each iteration (runs at least once)"], ["before", "Before each iteration"]], set("check"), { "data-prop": "check" })) : null),
    section("Advanced Settings", row("Index variable", input(c.index_variable, set("index_variable"), { "data-prop": "index_variable" }), "Starts at 0.")));
  if (t === "break" || t === "continue") out.push(section("Configuration", h("p", { class: "help" }, t === "break" ? "Leaves the nearest loop and continues with its done path." : "Ends this iteration of the nearest loop; the next one starts.")));
  if (t === "throw_error") out.push(section("Configuration",
    row("Error code", input(c.code, set("code"), { "data-prop": "code" })),
    row("Error message", h("textarea", { rows: 2, value: c.message || "", "data-prop": "message", on: { input: (e) => set("message")(e.target.value) } }), "${name} inserts a variable."),
    h("p", { class: "help" }, "Its output is followed only when a Catch Error resumes after it.")));
  if (t === "catch") {
    const nodes = c.nodes || (c.nodes = []);
    out.push(section("Configuration",
      row("Error scope", select(c.scope, [["workflow", "Whole workflow"], ["nodes", "Selected steps"]], setAndRedraw("scope"), { "data-prop": "scope" }),
        "Whole workflow works like try / catch around the main flow: an error inside a loop ends that loop. To handle it and keep looping, select the step itself."),
      c.scope === "nodes" ? h("div", { class: "wf-checklist", "data-prop": "nodes" }, model.nodes.filter((n) => !["start", "end", "catch"].includes(n.type)).map((n) => checkbox(nodes.includes(n.id), n.name, (on) => {
        c.nodes = on ? [...(c.nodes || []), n.id] : (c.nodes || []).filter((x) => x !== n.id); ctx.changed();
      }, { "data-scope": n.id }))) : null),
      section("Error Handling",
        row("Error codes", input((c.codes || []).join(", "), (v) => { c.codes = v.split(",").map((x) => x.trim()).filter(Boolean); ctx.changed(); }, { "data-prop": "codes", placeholder: "all codes" }), "Comma separated; a trailing * matches a prefix."),
        row("After the handler", select(c.recovery, [["resume", "Resume after the failed step"], ["stop_path", "Stop the failed path, keep the rest"], ["fail", "Fail anyway (clean up, then fail)"]], set("recovery"), { "data-prop": "recovery" })),
        h("p", { class: "help" }, "Inside the handler: $error_code, $error_message, $error_node, $error_details, $execution_id.")));
  }
  if (t === "set_variable") {
    const list = c.assignments || (c.assignments = []);
    out.push(section("Configuration",
      h("div", { class: "rows", "data-role": "assignments" }, list.map((a, i) => h("div", { class: "row" },
        select(a.name, [["", "variable…"], ...model.variables.map((v) => [v.name, v.name])], (v) => { a.name = v; ctx.changed(); }, { "data-assign": "name", "aria-label": "Variable" }),
        input(a.expression, (v) => { a.expression = v; ctx.changed(); }, { "data-assign": "expression", placeholder: "expression", "aria-label": "Value" }),
        h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { list.splice(i, 1); ctx.changed(); ctx.redraw(); } } }, "×"))),
        h("button", { class: "add", type: "button", "data-action": "add-assignment", on: { click: () => { list.push({ name: "", expression: "" }); ctx.changed(); ctx.redraw(); } } }, "+ assignment")),
      model.variables.length ? null : h("p", { class: "help" }, "Declare variables in the Workflow tab first."), variableHint()));
  }
  if (t === "call_workflow") {
    const params = c.params || (c.params = []), outputs = c.outputs || (c.outputs = []);
    const mapping = (list, key, first, second, control) => h("div", { class: "rows", "data-role": key }, list.map((a, i) => h("div", { class: "row" }, control(a),
      h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { list.splice(i, 1); ctx.changed(); ctx.redraw(); } } }, "×"))),
      h("button", { class: "add", type: "button", "data-action": `add-${key}`, on: { click: () => { list.push({ name: "", [second]: "" }); ctx.changed(); ctx.redraw(); } } }, first));
    const text = (a, field, hint) => input(a[field], (v) => { a[field] = v; ctx.changed(); }, { placeholder: hint, "data-map": field, "aria-label": hint });
    out.push(section("Configuration",
      callTarget(ctx, c),
      row("Version", input(c.version, (v) => { c.version = v === "" || v === "latest" ? "latest" : Number(v) || v; ctx.changed(); }, { "data-prop": "version" }), "latest, or a published version number."),
      checkbox(c.wait !== false, "Wait for the child to finish", (on) => { c.wait = on; ctx.changed(); }, { "data-prop": "wait" })),
      section("Parameter mapping", mapping(params, "params", "+ parameter", "expression", (a) => [text(a, "name", "child parameter"), text(a, "expression", "expression")])),
      section("Outputs", mapping(outputs, "outputs", "+ output", "from", (a) => [select(a.name, [["", "variable…"], ...model.variables.map((v) => [v.name, v.name])], (v) => { a.name = v; ctx.changed(); }, { "data-map": "variable", "aria-label": "Variable" }), text(a, "from", "child output")])));
  }
  if (t === "run_session") out.push(
    section("Configuration", sessionTarget(ctx, c),
      row("Store the run status in", select(c.status_variable, [["", "(nowhere)"], ...model.variables.map((v) => [v.name, v.name])], set("status_variable"), { "data-prop": "status_variable" }))),
    section("Error Handling", number("retries", "Retries", "0 to 10. Only use retries when running the mapping twice is safe."), number("retry_interval_seconds", "Retry interval (seconds)", "The run waits without holding a worker.")),
    section("Advanced Settings", checkbox(c.rerun_if_interrupted, "Run again if the service restarts while it is running", set("rerun_if_interrupted"), { "data-prop": "rerun_if_interrupted" })));

  if (isTask(t)) {
    const task = taskSections({ model, node, changed: ctx.changed, redraw: ctx.redraw, environments: ctx.environments, names: namesInScope(model, node.id) });
    (general.querySelector(".wf-section-body") || general).append(...task.general.filter(Boolean));
    out.push(...task.sections);
  }

  if (isFileStep(t)) {
    const file = fileSections({ model, node, changed: ctx.changed, redraw: ctx.redraw, fileConnections: ctx.fileConnections, watcher: ctx.watcher,
      pruned: () => { W.pruneEdges(model, types); ctx.changed(); ctx.redraw(); } }, section);
    (general.querySelector(".wf-section-body") || general).append(...file.general);
    out.push(...file.sections);
  }

  const mine = ctx.issues || [];
  return h("div", { class: "wf-props", "data-node-props": node.id },
    h("div", { class: "phead" }, workflowIcon(node.type, { size: 26, category: info.category }), h("h3", { "data-role": "node-title" }, info.label), h("span", { class: "spacer" }),
      isFileStep(t) && t !== "file_watcher" && ctx.duplicate ? h("button", { class: "btn", type: "button", "data-action": "duplicate", on: { click: ctx.duplicate } }, "Duplicate") : null,
      h("button", { class: "btn danger", type: "button", "data-action": "delete", on: { click: ctx.remove } }, "Delete")),
    mine.length ? h("ul", { class: "errors" }, mine.map((i) => h("li", { class: i.level }, i.message))) : null,
    h("div", { class: "wf-sections" }, out));
}

/** The chosen child workflow and the button that opens the folder-based selector. */
function callTarget(ctx, c) {
  const known = ctx.workflows ? ctx.workflows.find((w) => w.id === c.workflow_id) : null;
  const missing = !!c.workflow_id && !!ctx.workflows && !known;
  const name = (known && known.name) || c.workflow_name || c.workflow_id;
  return h("div", { class: "field wf-call", "data-prop": "workflow_id" },
    h("span", { class: "flabel" }, "Workflow"),
    c.workflow_id ? h("div", { class: "wf-call-target", "data-role": "call-target" }, workflowIcon("call_workflow", { size: 26 }),
      h("span", {}, h("strong", {}, name), h("small", { class: "help" }, `${c.folder_path || ROOT_LABEL} · ${c.version === undefined || c.version === "latest" ? "latest published version" : `version ${c.version}`}`)))
      : h("small", { class: "help", "data-role": "call-none" }, "No workflow selected."),
    missing ? h("small", { class: "bad", "data-role": "call-unavailable" }, "This workflow is deleted or has no published version any more. Choose another one.") : null,
    h("button", { class: "btn", type: "button", "data-action": "choose-workflow", on: { click: () => ctx.chooseWorkflow && ctx.chooseWorkflow() } }, c.workflow_id ? "Change workflow…" : "Choose a Published Workflow"));
}

function jumpSelect(ctx, c) {
  const { model, node, types } = ctx;
  const targets = W.jumpTargets(model, node.id);
  const count = {};
  for (const t of targets) count[t.node.name] = (count[t.node.name] || 0) + 1;
  const gone = c.target && !targets.some((t) => t.node.id === c.target);
  return h("select", { value: c.target || "", "data-prop": "target", on: { change: (e) => { c.target = e.target.value; ctx.changed(); ctx.redraw(); if (c.target && ctx.checkJump) ctx.checkJump(); } } },
    h("option", { value: "" }, "Choose a step…"),
    targets.map((t) => h("option", { value: t.node.id, disabled: !t.allowed && t.node.id !== c.target },
      `${t.node.name} (${types[t.node.type].label})${count[t.node.name] > 1 ? ` · ${t.node.id}` : ""}${t.allowed ? "" : " — other loop or handler"}`)),
    gone ? h("option", { value: c.target }, "(missing step)") : null);
}

/** M44: the chosen session and the button that opens the folder-based selector. */
function sessionTarget(ctx, c) {
  const known = ctx.sessions ? ctx.sessions.find((s) => s.id === c.session_id) : null;
  const name = (known && known.name) || c.session_name || c.session_id;
  const problem = !c.session_id || !ctx.sessions ? null : !known ? "This session is deleted or no longer in this project. Choose another one."
    : known.published_label === null ? "This session's mapping has no published version, so the step would fail. Publish the mapping or choose another session." : null;
  return h("div", { class: "field wf-call", "data-prop": "session_id" },
    h("span", { class: "flabel" }, "Session"),
    c.session_id ? h("div", { class: "wf-call-target", "data-role": "session-target" }, workflowIcon("run_session", { size: 26 }),
      h("span", {}, h("strong", {}, name), h("small", { class: "help" }, [c.folder_path || ROOT_LABEL, known && known.mapping_name].filter(Boolean).join(" · "))))
      : h("small", { class: "help", "data-role": "session-none" }, "No session selected."),
    problem ? h("small", { class: "bad", "data-role": "session-unavailable" }, problem) : null,
    h("button", { class: "btn", type: "button", "data-action": "choose-session", on: { click: () => ctx.chooseSession && ctx.chooseSession() } }, c.session_id ? "Change session…" : "Choose a Published Session"),
    h("small", { class: "help" }, "Runs the session's published mapping with its own parameters."));
}

/** The workflow's own settings: parameters and variables. */
export function workflowSettings(ctx) {
  const { model } = ctx;
  const table = (list, label, help) => {
    const items = model[list];
    return section(label, h("p", { class: "help" }, help),
      h("div", { class: "rows", "data-role": list }, items.map((v, i) => h("div", { class: "row wf-decl" },
        h("input", { type: "text", value: v.name, placeholder: "name", "aria-label": "Name", "data-decl": "name", on: { change: (e) => {
          const problem = W.declarationProblem(model, list, i, e.target.value);
          if (problem) { ctx.error(problem); e.target.value = v.name; return; }
          v.name = e.target.value; ctx.changed();
        } } }),
        select(v.type || "string", [["string", "string"], ["integer", "integer"], ["decimal", "decimal"], ["boolean", "boolean"], ["array", "array"]], (x) => { v.type = x; ctx.changed(); }, { "data-decl": "type", "aria-label": "Type" }),
        input(typeof v.default === "object" && v.default !== null ? JSON.stringify(v.default) : v.default, (x) => { v.default = x; ctx.changed(); }, { "data-decl": "default", placeholder: v.type === "array" ? '["a","b"]' : "default", "aria-label": "Default value" }),
        h("button", { class: "x", type: "button", title: "Remove", on: { click: () => { items.splice(i, 1); ctx.changed(); ctx.redraw(); } } }, "×"))),
        h("button", { class: "add", type: "button", "data-action": `add-${list}`, on: { click: () => {
          let n = 1; const base = list === "parameters" ? "param" : "var";
          while (W.declarationProblem(model, list, items.length, `${base}${n}`)) n += 1;
          items.push({ name: `${base}${n}`, type: "string", default: "" }); ctx.changed(); ctx.redraw();
        } } }, list === "parameters" ? "+ parameter" : "+ variable")));
  };
  return h("div", { class: "wf-props" }, h("div", { class: "wf-sections" },
    table("parameters", "Parameters", "Inputs of a run: a value can be given when the run starts."),
    table("variables", "Variables", "Working values, changed with Set Variable. All branches and loops share them.")));
}
