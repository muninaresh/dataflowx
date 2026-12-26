// AI Agent page (M45). Builder is active; Analyser and Fixer are shown as coming later and have no functions.
import { h, mount, toast } from "./ui.js";
import { get, session, loadPermissions, can } from "./api.js";
import { button, icon, loadingState, errorState, emptyState, confirmDialog } from "./components.js";
import { NODE_TYPES } from "./model.js";
import * as L from "./agent_logic.js";

const EXAMPLES = [
  "Create a mapping that loads active customers from MySQL into PostgreSQL",
  "Create a session for the customer mapping",
  "Create a workflow that runs two sessions one after the other",
];
const read = (k) => { try { return sessionStorage.getItem(k); } catch { return null; } };
const write = (k, v) => { try { sessionStorage.setItem(k, v); } catch { /* not remembered */ } };

/** POST that answers with JSON lines; onEvent gets each one as it arrives. */
async function stream(path, body, onEvent, signal) {
  const s = session.get() || {};
  const res = await fetch("/api/v1" + path, { method: "POST", signal, body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${s.token}`, "X-Org-Id": s.orgId } });
  if (!res.ok) {
    let detail = `The request failed (${res.status}).`;
    try { const d = (await res.json()).detail; if (typeof d === "string") detail = d; } catch { /* keep the status */ }
    throw new Error(detail);
  }
  const reader = res.body.getReader(), decoder = new TextDecoder();
  let buffer = "", finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines.filter((x) => x.trim())) {
      const event = JSON.parse(line);
      if (event.type !== "progress") finished = true;
      onEvent(event);
    }
    if (done) break;
  }
  if (!finished) throw new Error("The connection ended before the answer was complete.");
}

export async function agentPage(root) {
  mount(root, h("div", { class: "content" }, loadingState("Loading the AI Agent…")));
  await loadPermissions();
  let projects, status;
  try { [projects, status] = await Promise.all([get("/projects"), get("/agent/status")]); }
  catch (e) { mount(root, h("div", { class: "content" }, errorState(e.message))); return {}; }

  const orgKey = `dfx.agent.${(session.get() || {}).orgId}`;
  let projectId = read(orgKey);
  if (!projects.some((p) => String(p.id) === projectId)) projectId = projects[0] ? String(projects[0].id) : null;
  let folders = [], folderId = "", state = L.newState(), progress = null, busy = false, draft = "", publish = true, confirmed = false, abort = null;
  const allowed = can("asset.write");
  const stateKey = () => `${orgKey}.${projectId}`;
  const save = () => write(stateKey(), JSON.stringify(state));

  async function openProject(id) {
    projectId = id; folderId = ""; folders = []; confirmed = false;
    write(orgKey, id || "");
    state = L.restore(read(stateKey()));
    if (id) { try { folders = await get(`/projects/${id}/folders`); } catch { folders = []; } }
    render();
  }

  async function run(path, body, finish) {
    busy = true; progress = []; abort = new AbortController();
    const key = stateKey(), target = state;
    render();
    try {
      await stream(path, body, (event) => {
        if (event.type === "progress") progress.push(event.text);
        else if (event.type === "error") target.messages.push({ role: "error", text: event.text });
        else finish(target, event);
        if (state === target) render();
      }, abort.signal);
    } catch (e) {
      if (e.name !== "AbortError") target.messages.push({ role: "error", text: e.message });
    }
    busy = false; progress = null; abort = null;
    write(key, JSON.stringify(target));
    render();
  }

  function send(text) {
    if (busy || !projectId) return;
    const problem = L.inputProblem(text);
    if (problem) { toast(problem, "error"); return; }
    state.messages.push({ role: "user", text: text.trim() });
    draft = ""; confirmed = false; state.results = null;
    save();
    run(`/projects/${projectId}/agent/chat`, { messages: L.wireMessages(state), plan: state.plan, folder_id: folderId || null }, L.applyResult);
  }

  function build() {
    const p = state.proposal;
    if (busy || !p || !p.ready || (L.needsConfirm(p) && !confirmed)) return;
    const runs = (state.plan.sessions || []).length + (state.plan.workflows || []).length > 0;
    run(`/projects/${projectId}/agent/build`, { messages: L.wireMessages(state), plan: state.plan, folder_id: folderId || null,
      publish: publish && runs, confirm: confirmed }, (s, e) => { confirmed = false; L.applyBuild(s, e); });
  }

  const focusInput = () => { const t = root.querySelector && root.querySelector("[data-role=agent-input]"); if (t) t.focus(); };

  function message(m, last) {
    const who = m.role === "user" ? "You" : m.role === "error" ? "Problem" : "Builder";
    return h("div", { class: `ag-msg ag-${m.role}`, role: m.role === "error" ? "alert" : null },
      h("div", { class: "ag-who" }, who), h("div", { class: "ag-text" }, m.text),
      (m.unsupported || []).length ? h("ul", { class: "ag-note ag-warn" }, m.unsupported.map((u) => h("li", {}, `Not available: ${u}`))) : null,
      last && !busy ? (m.questions || []).filter((q) => (q.options || []).length).map((q) => h("div", { class: "ag-options" },
        q.options.map((o) => h("button", { class: "btn small", type: "button", on: { click: () => send(o) } }, o)))) : null);
  }

  function artifact(a) {
    const label = (t) => (NODE_TYPES[t] ? NODE_TYPES[t].label : t.replace(/_/g, " "));
    return h("section", { class: "ag-artifact" },
      h("header", {}, h("strong", {}, `${a.kind[0].toUpperCase()}${a.kind.slice(1)}: ${a.name}`),
        h("span", { class: `ag-badge ag-${a.action}` }, { create: "New", update: "Changes", unchanged: "Saved" }[a.action])),
      a.mapping ? h("div", { class: "ag-line" }, `Runs mapping ${a.mapping}`) : null,
      Object.entries(a.settings || {}).map(([k, v]) => h("div", { class: "ag-line" }, `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`)),
      a.steps ? h("ol", { class: "ag-steps" }, a.steps.map((s) => h("li", {},
        h("span", { class: "ag-type" }, label(s.type)), h("span", { class: "ag-detail" }, s.detail),
        s.from.length ? h("span", { class: "ag-from" }, `from ${s.from.join(" and ")} → ${s.id}`) : h("span", { class: "ag-from" }, s.id)))) : null,
      (a.notes || []).map((n) => h("p", { class: "ag-note" }, n)),
      a.kind === "mapping" ? h("details", {}, h("summary", {}, "Technical details"),
        h("pre", {}, a.steps.map((s) => `${s.id} (${s.type})\n${JSON.stringify(s.config, null, 1)}`).join("\n\n"))) : null);
  }

  function proposal(p) {
    const runs = (state.plan.sessions || []).length + (state.plan.workflows || []).length > 0;
    return h("div", { class: "ag-proposal", "data-role": "agent-preview" },
      h("h3", {}, p.ready ? "Ready to build" : "Draft design"),
      p.preview.map(artifact),
      p.errors.length ? h("div", { class: "ag-note ag-bad", role: "alert" }, h("strong", {}, "Fix these before building"), h("ul", {}, p.errors.map((e) => h("li", {}, e)))) : null,
      p.ready && L.needsConfirm(p) ? h("label", { class: "ag-check ag-note ag-warn" },
        h("input", { type: "checkbox", "data-role": "agent-confirm", checked: confirmed, on: { change: (e) => { confirmed = e.target.checked; render(); } } }),
        h("span", {}, "I confirm: ", [...p.changes.map((c) => `change ${c}`), ...p.destructive].join("; "))) : null,
      p.ready && runs ? h("label", { class: "ag-check" },
        h("input", { type: "checkbox", checked: publish, on: { change: (e) => { publish = e.target.checked; } } }),
        h("span", {}, "Publish the mappings, so their sessions can run")) : null,
      h("div", { class: "ag-actions" },
        button("Build", { variant: "primary", icon: "check", action: "agent-build", onClick: build, disabled: busy || !p.ready || (L.needsConfirm(p) && !confirmed) }),
        button("Modify instructions", { action: "agent-modify", onClick: focusInput, disabled: busy }),
        button("Cancel", { variant: "ghost", action: "agent-cancel", disabled: busy, onClick: () => { L.discardProposal(state); save(); render(); } })));
  }

  function results(r) {
    if (!r.items.length) return null;
    return h("ul", { class: "ag-results" }, r.items.map((i) => h("li", {},
      icon(i.valid ? "check" : "alert", 16), h("span", {}, `${i.kind} ${i.name}: ${i.valid ? "saved and validated" : `saved, but ${i.errors.join("; ")}`}`),
      h("a", { class: "btn small", href: L.openHref(i) }, `Open ${i.kind}`))));
  }

  function summary() {
    const s = L.summarize(state.plan);
    const group = (title, items) => items.length ? [h("h4", {}, title), h("ul", {}, items.map((x) => h("li", {}, x)))] : null;
    const p = state.proposal;
    const label = busy ? "Working" : p ? (p.ready ? "Waiting for your approval" : "Needs more information") : state.results && state.results.ok ? "Built" : "Idle";
    return h("aside", { class: "ag-side", "aria-label": "Build summary" },
      h("h3", {}, "Build summary"), h("p", { class: "ag-status" }, label),
      group("Mappings", s.mappings), group("Sessions", s.sessions), group("Workflows", s.workflows),
      group("Connections", s.connections), group("Transformations", s.types.map((t) => (NODE_TYPES[t] ? NODE_TYPES[t].label : t))),
      status.configured ? h("p", { class: "ag-hint" }, `AI provider: ${status.provider}, ${status.model}. It receives your messages and table and column names, never data rows or passwords.`) : null);
  }

  function composer() {
    const off = !status.configured || !projectId || !allowed;
    const box = h("textarea", { class: "ag-input", "data-role": "agent-input", rows: 3, value: draft, maxlength: L.MAX_INPUT, disabled: off,
      "aria-label": "Describe what to build", placeholder: "Describe what to build. Enter sends, Shift+Enter starts a new line.",
      on: { input: (e) => { draft = e.target.value; },
        keydown: (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(box.value); } } } });
    return h("div", { class: "ag-composer" }, box,
      button("Send", { variant: "primary", action: "agent-send", onClick: () => send(box.value), disabled: off || busy }));
  }

  function render() {
    const tabs = h("div", { class: "ag-tabs", role: "tablist" }, L.MODULES.map((m) => h("button", { type: "button", role: "tab", class: `ag-tab${m.ready ? " ag-on" : ""}`,
      "aria-selected": m.ready ? "true" : "false", disabled: !m.ready, title: m.hint }, m.label, m.ready ? null : h("span", { class: "soon" }, "Coming soon"))));
    const pick = (label, value, options, onChange, role) => h("label", { class: "ag-pick" }, h("span", {}, label),
      h("select", { value, "data-role": role, disabled: busy, on: { change: (e) => onChange(e.target.value) } }, options.map(([v, t]) => h("option", { value: v }, t))));
    const head = h("div", { class: "ag-head" }, h("h2", {}, "AI Agent"), tabs, h("span", { class: "spacer" }),
      projects.length ? pick("Project", projectId, projects.map((p) => [String(p.id), p.name]), openProject, "agent-project") : null,
      folders.length ? pick("Save in", folderId, [["", "Project root"], ...folders.map((f) => [String(f.id), f.name])], (v) => { folderId = v; }, "agent-folder") : null,
      button("Clear conversation", { small: true, action: "agent-clear", disabled: busy || !state.messages.length,
        onClick: () => { if (confirmDialog("Clear the messages? The current design is kept.")) { state.messages = []; save(); render(); } } }),
      button("New conversation", { small: true, action: "agent-new", disabled: busy,
        onClick: () => { if (!state.messages.length || confirmDialog("Start again? Saved assets stay; the unsaved design is discarded.")) { state = L.newState(); confirmed = false; save(); render(); } } }));

    const notice = !allowed ? "Your role can view assets but not create them, so the Builder is read-only."
      : !status.configured ? `The Builder cannot read instructions yet. ${status.message}` : null;
    const empty = !projectId ? emptyState({ title: "No project yet", text: "Create a project first; the Builder saves what it makes there.", action: h("a", { class: "btn", href: "#/explore" }, "Go to Projects") })
      : !state.messages.length ? h("div", { class: "ag-empty" }, h("h3", {}, "What do you want to build?"),
        h("p", {}, "Say where the data comes from, what should happen to it and where it goes. You approve the design before anything is saved."),
        EXAMPLES.map((x) => h("button", { class: "btn", type: "button", disabled: !status.configured || !allowed, on: { click: () => { draft = x; render(); focusInput(); } } }, x))) : null;
    const last = state.messages.length - 1;
    const log = h("div", { class: "ag-log", "data-role": "agent-log", "aria-live": "polite" },
      empty, state.messages.map((m, i) => message(m, i === last)),
      state.results ? results(state.results) : null,
      state.proposal ? proposal(state.proposal) : null,
      progress ? h("ul", { class: "ag-progress", role: "status" }, progress.map((p, i) => h("li", {},
        i === progress.length - 1 ? h("span", { class: "spinner", "aria-hidden": "true" }) : icon("check", 14), p))) : null);
    mount(root, h("div", { class: "ag-page" }, head,
      notice ? h("div", { class: "ag-note ag-warn ag-notice", role: "alert", "data-role": "agent-notice" }, notice) : null,
      h("div", { class: "ag-body" }, h("div", { class: "ag-main" }, log, composer()), summary())));
    log.scrollTop = log.scrollHeight;
  }

  await openProject(projectId);
  return { cleanup: () => { if (abort) abort.abort(); } };
}
