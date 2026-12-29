// M48: the properties of File Watcher, Wait for File and File Exists. Presentation only: the server's validation is the authority.
import { h, mount, fmtTime } from "./ui.js";

export const FILE_TYPES = ["file_watcher", "wait_for_file", "file_exists"];
export const isFileStep = (type) => FILE_TYPES.includes(type);
export const OUTPUT_LABELS = {
  file_found: "Found (Boolean result)", directory_exists: "Directory exists", file_path: "File path", file_name: "File name",
  file_extension: "File extension", file_size: "File size (bytes)", last_modified: "Last modified", detected_at: "Detection time",
  wait_seconds: "Wait duration (seconds)", wait_status: "Wait status", file_count: "Number of files", files: "All file paths (array)", match_count: "Matching files",
};
export const OUTPUTS = {
  file_exists: ["file_found", "directory_exists", "file_path", "file_name", "file_extension", "file_size", "last_modified", "match_count"],
  wait_for_file: ["file_found", "file_path", "file_name", "file_extension", "file_size", "last_modified", "detected_at", "wait_seconds", "wait_status"],
  file_watcher: ["file_path", "file_name", "file_extension", "file_size", "last_modified", "detected_at", "file_count", "files"],
};
const TYPE_OF = { file_found: "boolean", directory_exists: "boolean", file_size: "integer", file_count: "integer", match_count: "integer", wait_seconds: "decimal", files: "array" };

const num = (v, low, high) => v !== "" && v !== null && v !== undefined && Number.isFinite(Number(v)) && Number(v) >= low && Number(v) <= high;

/** {field: message} for what can be told in the browser; an empty object means nothing is obviously wrong. */
export function fileProblems(type, c) {
  const out = {};
  const dir = String(c.directory || "");
  if (dir.startsWith("/") || dir.includes("\\") || dir.split("/").includes("..")) out.directory = "Use a folder path relative to the data folder or connection, without '..'.";
  const name = String(c.file_name || "").trim();
  if (!name && !(type === "file_exists" && c.check_file === false) && !(type === "file_watcher" && String(c.include || "").trim())) out.file_name = "Enter a file name or pattern.";
  else if (name.includes("/") || name.includes("\\")) out.file_name = "A file name only: put folders in the directory path.";
  if (c.min_size !== "" && c.min_size !== undefined && c.min_size !== null && !num(c.min_size, 0, 1e15)) out.min_size = "A number of bytes, 0 or more.";
  if (type !== "file_exists") {
    if (!num(c.poll_seconds, 1, 3600)) out.poll_seconds = "From 1 to 3600 seconds.";
    if (c.check_stability !== false && !num(c.stable_seconds, 1, 3600)) out.stable_seconds = "From 1 to 3600 seconds.";
  }
  if (type === "wait_for_file" && c.timeout_enabled !== false) {
    const unit = { seconds: 1, minutes: 60, hours: 3600 }[c.timeout_unit || "minutes"];
    if (!num(Number(c.timeout_value) * unit, 1, 7 * 86400)) out.timeout_value = "From 1 second to 7 days.";
  }
  if (type === "file_watcher" && c.archive && !String(c.archive_directory || "").trim()) out.archive_directory = "Enter the archive directory.";
  return out;
}

export function fileSummary(node) {
  const c = node.config || {};
  const where = `${c.directory ? `${String(c.directory).replace(/\/$/, "")}/` : ""}${c.file_name || "?"}`;
  return c.enabled === false ? "disabled" : where;
}

/** ctx: { model, node, changed(), redraw(), fileConnections, watcher } -> { general: [...], sections: [...] } */
export function fileSections(ctx, section) {
  const { model, node } = ctx, c = node.config, t = node.type;
  const problemEls = {};
  const update = () => { const found = fileProblems(t, c); for (const [k, el] of Object.entries(problemEls)) el.textContent = found[k] || ""; };
  const set = (key) => (v) => { c[key] = v; ctx.changed(); update(); };
  const redo = (key) => (v) => { c[key] = v; ctx.changed(); ctx.redraw(); };
  const field = (label, control, key, help) => h("label", { class: "field" }, h("span", { class: "flabel", title: help || label }, label), control,
    help ? h("small", { class: "help" }, help) : null, key ? (problemEls[key] = h("small", { class: "bad", "data-problem": key, role: "alert" })) : null);
  const text = (key, label, help, attrs = {}) => field(label, h("input", { type: "text", "data-prop": key, value: c[key] === undefined || c[key] === null ? "" : String(c[key]), ...attrs,
    on: { input: (e) => set(key)(e.target.value) } }), key, help);
  const number = (key, label, help) => text(key, label, help, { inputmode: "numeric" });
  const select = (key, label, options, help, onChange) => field(label, h("select", { "data-prop": key, value: String(c[key] === undefined ? options[0][0] : c[key]),
    on: { change: (e) => (onChange || set(key))(e.target.value) } }, options.map(([v, l]) => h("option", { value: v }, l))), null, help);
  const check = (key, label, help, redraw) => h("label", { class: "check", title: help || label }, h("input", { type: "checkbox", "data-prop": key, checked: !!c[key],
    on: { change: (e) => (redraw ? redo(key) : set(key))(e.target.checked) } }), h("span", {}, label));

  const general = [
    field("Description", h("textarea", { rows: 2, "data-prop": "description", maxlength: 500, value: c.description || "", on: { input: (e) => set("description")(e.target.value) } })),
    check("enabled", "Enabled", t === "file_exists" ? "A disabled check takes the False path." : "A disabled step is passed through.", true),
  ];
  const connections = ctx.fileConnections || [];
  const location = [
    select("connection", "Location", [["", "Server data folder"], ...connections.map((n) => [n, `File connection ${n}`]),
      ...(c.connection && !connections.includes(c.connection) ? [[c.connection, `${c.connection} (missing)`]] : [])],
    "Paths cannot leave the server's data folder."),
    text("directory", "Directory path", t === "file_watcher" ? "Relative to the location. Empty = the location itself." : "Relative to the location. ${name} inserts a variable.", { placeholder: "incoming/bank" }),
  ];
  const name = [
    text("file_name", t === "file_watcher" ? "File name or pattern" : "Expected file name or pattern", "Examples: *.csv, BANK_*.csv, TRANSACTION_20261227.csv", { placeholder: "*.csv" }),
    check("wildcard", "Use wildcards ( * ? [ ] )", "Off: the name must match exactly."),
    check("case_sensitive", "Case-sensitive matching"),
  ];
  const sections = [];

  if (t === "file_watcher") {
    sections.push(section("Directory", ...location,
      select("subfolders", "Sub-folders", [["none", "This directory only"], ["one", "Include one level of sub-folders"], ["all", "Recursive: all levels"]], "Links to folders are not followed.")));
    sections.push(section("File matching", ...name,
      text("include", "Also include", "More names or patterns, comma separated."),
      text("exclude", "Exclude", "Comma separated. Temporary names are excluded by default."),
      text("extensions", "Extension filter", "Comma separated, for example csv, txt. Empty = any.")));
    sections.push(section("Monitoring",
      select("mode", "Monitoring mode", [["auto", "File events, with polling as a fallback"], ["polling", "Polling only (network mounts)"]]),
      number("poll_seconds", "Polling interval (seconds)"),
      number("debounce_seconds", "Debounce period (seconds)", "Groups a burst of file events into one scan. No effect when only polling."),
      number("max_hours", "Maximum monitoring duration (hours)", "0 = until stopped."),
      check("check_stability", "Check file stability", "Wait until size and modification time stop changing.", true),
      c.check_stability !== false ? number("stable_seconds", "Stable duration (seconds)") : null,
      number("min_size", "Minimum file size (bytes)", "Optional. Smaller files are not ready.")));
    sections.push(section("Event handling",
      select("trigger_mode", "Trigger", [["every", "For every matching file"], ["once", "Once, then stop monitoring"]]),
      select("grouping", "Multiple files", [["per_file", "One run per file"], ["batch", "One run for all files ready together"]]),
      select("duplicate_rule", "Ignore a duplicate event when", [["version", "Same name, size and modification time"], ["content", "Same name and same content"], ["name", "Same name (each name only once)"]]),
      check("process_existing", "Process files already present when monitoring starts"),
      check("archive", "Archive processed files", "Moved after the triggered run succeeds. Never overwrites.", true),
      c.archive ? text("archive_directory", "Archive directory", "Relative to the data folder, outside the watched directory.", { placeholder: "archive/bank" }) : null,
      select("on_error", "When the directory cannot be read", [["retry", "Keep monitoring and retry"], ["stop", "Stop monitoring"]])));
  }
  if (t === "wait_for_file") {
    sections.push(section("File", ...location, ...name));
    sections.push(section("Wait",
      number("poll_seconds", "Polling interval (seconds)", "The run holds no worker between checks."),
      check("timeout_enabled", "Time out", "Off: wait without limit.", true),
      c.timeout_enabled !== false ? number("timeout_value", "Maximum wait") : null,
      c.timeout_enabled !== false ? select("timeout_unit", "Time unit", [["seconds", "Seconds"], ["minutes", "Minutes"], ["hours", "Hours"]]) : h("p", { class: "help" }, "Waits until the file is ready or the run is stopped."),
      number("access_retries", "Retries after an access error", "Consecutive permission or file system errors tolerated.")));
    sections.push(section("File readiness",
      h("p", { class: "help" }, "Existence is always checked."),
      check("check_stability", "Check file stability", "Wait until size and modification time stop changing.", true),
      c.check_stability !== false ? number("stable_seconds", "Stable duration (seconds)") : null,
      number("min_size", "Minimum file size (bytes)", "Optional."),
      check("check_accessible", "Validate that the file can be opened")));
    sections.push(section("Timeout handling",
      select("on_timeout", "When the wait times out", [["stop", "Fail the step (a Catch Error can handle it)"], ["continue", "Continue, and finish with warnings"], ["failure_path", "Take the Timeout path"]],
        "There is no notification service: put a notifying activity on the Timeout or error path.", (v) => { c.on_timeout = v; ctx.changed(); ctx.pruned(); })));
  }
  if (t === "file_exists") {
    sections.push(section("File", ...location, ...name));
    sections.push(section("Validation",
      check("check_file", "Check that the file exists", "Off: only the directory is checked.", true),
      check("fail_if_no_directory", "Fail if the directory does not exist", "Off: a missing directory gives False."),
      check("check_accessible", "Validate that the file can be opened"),
      number("min_size", "Minimum file size (bytes)", "Optional."),
      text("extensions", "Required extension", "Optional, for example csv."),
      h("p", { class: "help" }, "Permission and file system errors fail the step. They are never reported as False.")));
  }

  const outputs = c.outputs || (c.outputs = []);
  sections.push(section("Output variables",
    h("p", { class: "help" }, "Store file properties in workflow variables so that later steps can use $name."),
    model.variables.length ? null : h("p", { class: "help", "data-role": "no-variables" }, "Declare variables in the Workflow tab first."),
    ...OUTPUTS[t].map((prop) => {
      const row = outputs.find((r) => r.from === prop);
      return h("label", { class: "field" }, h("span", { class: "flabel", title: `${prop} (${TYPE_OF[prop] || "string"})` }, OUTPUT_LABELS[prop]),
        h("select", { "data-output": prop, value: row ? row.name : "", on: { change: (e) => {
          c.outputs = (c.outputs || []).filter((r) => r.from !== prop);
          if (e.target.value) c.outputs.push({ from: prop, name: e.target.value });
          ctx.changed();
        } } }, h("option", { value: "" }, "(not stored)"), model.variables.map((v) => h("option", { value: v.name }, `${v.name} (${v.type || "string"})`))));
    })));
  if (t === "file_watcher" && ctx.watcher) sections.push(section("Live monitoring", watcherPanel(ctx.watcher)));
  update();
  return { general, sections };
}

/** Status of the published workflow's watcher, with Start and Stop. Refreshes itself while it is on screen. */
export function watcherPanel(api) {
  const box = h("div", { class: "wf-watch", "data-role": "watcher" }, h("p", { class: "help", "data-role": "watcher-loading" }, "Loading…"));
  let timer = null, shown = false;
  const later = () => {
    clearTimeout(timer);
    timer = setTimeout(() => { if (box.isConnected) refresh(); }, 3000);
    if (timer && timer.unref) timer.unref();
  };
  async function refresh() {
    let data;
    try { data = await api.load(); }
    catch (e) { mount(box, h("p", { class: "bad", role: "alert" }, `Monitoring status is not available: ${e.message}`)); return; }
    if (shown && box.isConnected === false) return;
    shown = true;
    const w = data.watcher, active = !!w && w.status === "active";
    mount(box,
      h("p", { "data-role": "watcher-status" }, h("span", { class: `wf-taskstate ${active ? (w.last_error || w.stale ? "bad" : "ok") : ""}` }, active ? (w.stale ? "Not scanning" : w.last_error ? "Active, with errors" : "Monitoring") : "Stopped"),
        w ? ` version ${w.version_no}` : ""),
      w ? h("p", { class: "help" }, active ? `Started ${fmtTime(w.started_at)}${w.last_scan_at ? ` · last scan ${fmtTime(w.last_scan_at)}` : " · not scanned yet"}` : `${w.stop_reason || "stopped"}`) : h("p", { class: "help" }, "Publish the workflow, then start monitoring. The published version is what runs."),
      w && w.last_error ? h("p", { class: "bad", "data-role": "watcher-error" }, w.last_error) : null,
      h("div", { class: "row" }, api.canRun ? (active
        ? h("button", { class: "btn danger", type: "button", "data-action": "stop-monitoring", on: { click: async () => { await api.stop(); refresh(); } } }, "Stop monitoring")
        : h("button", { class: "btn go", type: "button", "data-action": "start-monitoring", on: { click: async () => { await api.start(); refresh(); } } }, "Start monitoring")) : null),
      data.events.length ? h("table", { class: "grid", "data-role": "watcher-events" }, h("tbody", {}, data.events.map((ev) => h("tr", {},
        h("td", { class: "wf-path" }, ev.path), h("td", {}, ev.status.replace(/_/g, " ")),
        h("td", {}, ev.run_id ? h("button", { class: "linkbtn", type: "button", "data-watch-run": ev.run_id, on: { click: () => api.openRun(ev.run_id) } }, "run") : ""))))) : null);
    later();
  }
  refresh();
  return box;
}
