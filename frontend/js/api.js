// REST client. The session (token and chosen organisation) lives in sessionStorage: it ends when the tab closes.
const KEY = "dfx_session";

export const session = {
  get() { try { return JSON.parse(sessionStorage.getItem(KEY)) || null; } catch { return null; } },
  set(v) { sessionStorage.setItem(KEY, JSON.stringify(v)); },
  update(patch) { this.set({ ...(this.get() || {}), ...patch }); },
  clear() { sessionStorage.removeItem(KEY); },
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
