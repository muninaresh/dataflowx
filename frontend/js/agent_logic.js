// AI Agent (M45): the pure state of a Builder conversation (no DOM, no network).
export const MAX_INPUT = 4000;
export const MODULES = [
  { key: "builder", label: "Builder", ready: true, hint: "Build mappings, sessions and workflows from plain language" },
  { key: "analyser", label: "Analyser", ready: false, hint: "Analyse logic, performance and lineage" },
  { key: "fixer", label: "Fixer", ready: false, hint: "Find and resolve errors and failures" },
];
const emptyPlan = () => ({ mappings: [], sessions: [], workflows: [] });
export const newState = () => ({ messages: [], plan: emptyPlan(), built: emptyPlan(), proposal: null, results: null });
const clone = (x) => JSON.parse(JSON.stringify(x));

/** A state read from storage, or a fresh one when it is missing or damaged. */
export function restore(text) {
  try {
    const s = JSON.parse(text);
    return s && Array.isArray(s.messages) && s.plan && s.built ? { ...newState(), ...s } : newState();
  } catch { return newState(); }
}
export function inputProblem(text) {
  const t = String(text || "").trim();
  if (!t) return "Type what you want to build.";
  if (t.length > MAX_INPUT) return `Keep a message under ${MAX_INPUT} characters.`;
  return null;
}
/** What the server is sent: the latest messages, starting with one of the user's. */
export function wireMessages(state) {
  const all = state.messages.filter((m) => m.role === "user" || m.role === "assistant").map((m) => ({ role: m.role, content: m.text.slice(0, 8000) }));
  const last = all.slice(-30);
  while (last.length && last[0].role !== "user") last.shift();
  return last;
}
export function applyResult(state, event) {
  const questions = event.questions || [];
  const text = [event.reply, ...questions.map((q) => q.text)].filter(Boolean).join("\n") || "I did not change anything.";
  state.messages.push({ role: "assistant", text, questions, unsupported: event.unsupported || [] });
  state.plan = event.plan || state.plan;
  state.results = null;
  const pending = (event.preview || []).some((a) => a.action !== "unchanged");
  state.proposal = pending || (event.errors || []).length
    ? { preview: event.preview || [], errors: event.errors || [], changes: event.changes || [], destructive: event.destructive || [], ready: !!event.ready }
    : null;
  return state;
}
export function applyBuild(state, event) {
  state.plan = event.plan || state.plan;
  state.results = { ok: !!event.ok, items: event.results || [], error: event.error || null };
  const saved = (event.results || []).map((r) => `${r.kind} ${r.name}`).join(", ");
  const text = event.ok ? `Built and validated: ${saved || "nothing needed saving"}.`
    : `${event.error || "Some assets did not pass validation."}${saved ? ` Saved so far: ${saved}.` : ""}`;
  state.messages.push({ role: event.ok ? "assistant" : "error", text });
  if (event.ok) { state.built = clone(state.plan); state.proposal = null; }
  return state;
}
/** Cancel: drop the proposed changes, keep what has been saved. */
export function discardProposal(state) {
  state.plan = clone(state.built);
  state.proposal = null;
  state.messages.push({ role: "assistant", text: "Cancelled. The proposed changes were discarded; nothing was saved." });
  return state;
}
export const needsConfirm = (p) => !!p && (p.changes.length > 0 || p.destructive.length > 0);
export const openHref = (item) => `#/${item.kind}/${item.id}`;
/** Counts and connections for the side panel. */
export function summarize(plan) {
  const steps = (plan.mappings || []).flatMap((m) => m.steps || []);
  const connections = new Set(), types = new Set();
  for (const s of steps) {
    const c = s.type === "lookup" ? (s.config || {}).source : s.config;
    if (c && c.connection) connections.add(c.connection);
    if (s.type !== "source" && s.type !== "target") types.add(s.type);
  }
  return { mappings: (plan.mappings || []).map((m) => m.name), sessions: (plan.sessions || []).map((s) => s.name),
    workflows: (plan.workflows || []).map((w) => w.name), connections: [...connections], types: [...types] };
}
