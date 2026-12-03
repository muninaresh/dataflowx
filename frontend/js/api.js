// REST client. The session (token and chosen organisation) lives in sessionStorage: it ends when the tab closes.
const KEY = "dfx_session";

// What the signed-in user may do in the chosen organisation, as the server reports it. It is only used to show the actions that will be
// accepted (a Delete button for someone who cannot delete would just fail); the server checks every request itself.
let perms = { key: null, list: [] };

export const session = {
  get() { try { return JSON.parse(sessionStorage.getItem(KEY)) || null; } catch { return null; } },
  set(v) { sessionStorage.setItem(KEY, JSON.stringify(v)); perms = { key: null, list: [] }; },
  update(patch) { this.set({ ...(this.get() || {}), ...patch }); },
  clear() { sessionStorage.removeItem(KEY); perms = { key: null, list: [] }; },
};

export class ApiError extends Error {
  constructor(status, message, data) { super(message); this.status = status; this.data = data; }
}

function messageOf(data, status) {
  const d = data && data.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => `${(x.loc || []).slice(1).join(".")}: ${x.msg}`).join("; ");
  if (d && typeof d === "object") return (d.message || "request refused") + (d.errors ? `: ${d.errors.join("; ")}` : "");
  return `request failed (${status})`;
}

export async function api(method, path, body, opts = {}) {
  const sess = session.get();
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (sess && sess.token) headers["Authorization"] = `Bearer ${sess.token}`;
  if (sess && sess.orgId && !opts.noOrg) headers["X-Org-Id"] = sess.orgId;
  const res = await fetch("/api/v1" + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await res.text();
  let data = null;
  if (text) { try { data = JSON.parse(text); } catch { data = text; } }
  if (!res.ok) {
    if (res.status === 401 && sess) { session.clear(); window.location.hash = "#/login"; }
    throw new ApiError(res.status, messageOf(data, res.status), data);
  }
  return data;
}

export const get = (p) => api("GET", p);
export const post = (p, b) => api("POST", p, b === undefined ? {} : b);
export const put = (p, b) => api("PUT", p, b);
export const del = (p) => api("DELETE", p);

/** Load (once per login and organisation) what the user may do. Never throws: when it cannot be loaded nothing extra is offered. */
export async function loadPermissions() {
  const sess = session.get();
  if (!sess || !sess.token || !sess.orgId) return [];
  const key = `${sess.token}|${sess.orgId}`;
  if (perms.key === key) return perms.list;
  try {
    const r = await get("/my-permissions");
    perms = { key, list: Array.isArray(r && r.permissions) ? r.permissions : [] };
  } catch { perms = { key: null, list: [] }; }
  return perms.list;
}

/** Whether the user holds a permission (call loadPermissions first, once, on the screen). */
export const can = (permission) => perms.list.includes(permission);
