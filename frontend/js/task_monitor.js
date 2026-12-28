// M47: script task executions in the Monitor: the table (Run tab and Run history) and the details window with the output.
import { h, mount, toast, fmtTime, fmtDuration } from "./ui.js";
import { get } from "./api.js";
import { openModal } from "./modal.js";
import { dataTable } from "./components.js";

const TYPE = { shell_task: "Shell / Command Task", python_task: "Python Task" };
const TONE = { succeeded: "ok", failed: "bad", timed_out: "bad", refused: "bad", interrupted: "bad", running: "run", cancelled: "off" };
export const SHOWN = 100_000;                 // characters of output drawn at first; the rest on request
const took = (t) => (t.duration_ms === null || t.duration_ms === undefined ? fmtDuration(t.started_at, t.finished_at) : t.duration_ms < 1000 ? `${t.duration_ms} ms` : `${(t.duration_ms / 1000).toFixed(1)} s`);
export const taskBadge = (status) => h("span", { class: `wf-taskstate ${TONE[status] || "off"}`, "data-task-status": status }, String(status).replace("_", " "));

export function taskTable(rows, { workflow = false } = {}) {
  const head = [...(workflow ? ["Workflow"] : []), "Task", "Type", "Status", "Exit code", "Retry", "Environment", "Started", "Ended", "Duration", "Error", "Execution ID"];
  return dataTable(head, rows.map((t) => [
    ...(workflow ? [h("a", { href: `#/workflow/${t.workflow_id}/run/${t.run_id}` }, t.workflow_name)] : []),
    h("button", { class: "linkbtn", type: "button", "data-task": t.id, title: "Show execution details", on: { click: () => openTask(t.id) } }, t.task_name),
    TYPE[t.task_type] || t.task_type, taskBadge(t.status), t.exit_code ?? "—", t.attempt - 1, t.environment,
    fmtTime(t.started_at), t.finished_at ? fmtTime(t.finished_at) : "—", took(t), t.error_message || "", h("code", {}, t.id)]), { className: "wf-tasks" });
}

function stream(title, role, text, truncated) {
  const pre = h("pre", { class: "wf-output", tabindex: "0", "data-role": role, "aria-label": title });
  const value = text || "";
  pre.textContent = value ? value.slice(0, SHOWN) : "(empty)";
  const all = value.length > SHOWN ? h("button", { class: "btn small", type: "button", "data-action": `show-all-${role}`, on: { click: () => { pre.textContent = value; all.remove(); } } }, `Show all ${value.length.toLocaleString("en")} characters`) : null;
  const copy = value ? h("button", { class: "btn small", type: "button", "data-action": `copy-${role}`, on: { click: () => navigator.clipboard.writeText(value).then(() => toast("Copied", "ok"), () => toast("The browser refused access to the clipboard", "error")) } }, "Copy") : null;
  return h("section", { class: "wf-stream" }, h("div", { class: "wf-stream-head" }, h("h4", {}, title), h("span", { class: "spacer" }), all, copy),
    truncated ? h("p", { class: "help", "data-role": `${role}-truncated` }, "The output was longer than the environment keeps; the end was cut off.") : null, pre);
}

export function taskDetails(t) {
  const fact = (k, v) => [h("dt", {}, k), h("dd", { "data-fact": k }, v === null || v === undefined || v === "" ? "—" : v)];
  return h("div", { class: "wf-taskdetail", "data-role": "task-detail" },
    h("dl", {}, fact("Workflow", t.workflow_name), fact("Task", t.task_name), fact("Task type", TYPE[t.task_type] || t.task_type), fact("Status", taskBadge(t.status)),
      fact("Execution ID", t.id), fact("Workflow run", t.run_id), fact("Environment", t.environment), fact("Exit code", t.exit_code),
      fact("Retry count", String(t.attempt - 1)), fact("Start time", fmtTime(t.started_at)), fact("End time", fmtTime(t.finished_at)), fact("Duration", took(t))),
    t.error_message ? h("p", { class: "bad", "data-role": "task-error" }, `${t.error_code}: ${t.error_message}`) : null,
    t.output_hidden ? h("p", { class: "help", "data-role": "output-hidden" }, "Your role may not read task output.")
      : [stream("Standard output", "stdout", t.stdout, t.stdout_truncated), stream("Standard error", "stderr", t.stderr, t.stderr_truncated),
        t.details && Object.keys(t.details).length ? h("details", {}, h("summary", {}, "How it was run"), h("pre", { class: "wf-output", "data-role": "task-how" }, JSON.stringify(t.details, null, 2))) : null]);
}

export async function openTask(id) {
  const box = h("div", {}, h("p", { class: "help" }, "Loading…"));
  const window_ = openModal({ title: "Task execution details", body: box, wide: true });
  const load = async () => {
    try {
      const t = await get(`/task-executions/${id}`);
      mount(box, taskDetails(t));
      window_.setFooter(t.status === "running" ? h("button", { class: "btn", type: "button", "data-action": "task-refresh", on: { click: load } }, "Refresh") : []);
    } catch (e) { mount(box, h("p", { class: "bad" }, e.message)); }
  };
  await load();
}
