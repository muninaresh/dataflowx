// Router, page shell and global error display.
import { h, mount, showBanner } from "./ui.js";
import { api, session } from "./api.js";
import { loginPage, explorePage, projectArea, connectionsPage, runsPage, sessionPage } from "./pages.js";
import { designerPage } from "./designer.js";

const ROUTES = [
  [/^#\/login$/, loginPage, false],
  [/^#\/explore$/, explorePage],
  [/^#\/connections$/, connectionsPage],
  [/^#\/runs(?:\/([A-Za-z0-9-]+))?$/, runsPage],
  [/^#\/project\/([A-Za-z0-9-]+)(?:\/([a-z]+))?(?:\/([A-Za-z0-9-]+))?$/, projectArea],
  [/^#\/mapping\/([A-Za-z0-9-]+)$/, designerPage],
  [/^#\/session\/([A-Za-z0-9-]+)$/, sessionPage],
];

let cleanup = null;
let seq = 0;

function shell(content, wide) {
  const sess = session.get();
  const orgs = sess.orgs || [];
  const nav = h("header", { class: "nav" },
    h("a", { class: "brand", href: "#/explore" }, "DataFlowX"),
    h("a", { href: "#/explore" }, "Explore"), h("a", { href: "#/runs" }, "Run history"),
    h("span", { class: "spacer" }),
    orgs.length > 1
      ? h("select", { value: sess.orgId, "data-role": "org", on: { change: (e) => {
          const o = orgs.find((x) => x.organization_id === e.target.value);
          session.update({ orgId: o.organization_id, orgName: o.organization_name, role: o.role_id, workspaceId: undefined });
          window.location.hash = "#/explore"; render();
        } } }, orgs.map((o) => h("option", { value: o.organization_id }, o.organization_name)))
      : h("span", { class: "who" }, sess.orgName),
    h("span", { class: "who" }, `${sess.email} (${sess.role})`),
    h("button", { class: "btn small", type: "button", "data-action": "logout", on: { click: async () => {
      try { await api("POST", "/auth/logout"); } catch { /* already invalid */ }
      session.clear(); window.location.hash = "#/login"; render();
    } } }, "Log out"));
  return [nav, h("main", { class: wide ? "wide" : "" }, content)];
}

export async function render() {
  const mySeq = ++seq;
  if (cleanup) { cleanup(); cleanup = null; }
  const root = document.getElementById("app");
  let hash = window.location.hash || "#/explore";
  if (hash === "#/home") hash = "#/explore";  // the old address of the project list
  if (!session.get() && hash !== "#/login") { window.location.hash = "#/login"; return; }
  if (session.get() && (hash === "#/login" || window.location.hash !== hash)) { window.location.hash = hash === "#/login" ? "#/explore" : hash; return; }
  const route = ROUTES.find(([re]) => re.test(hash));
  if (!route) { window.location.hash = "#/explore"; return; }
  const [re, page, authed = true] = route;
  const params = re.exec(hash).slice(1);
  const holder = h("div", { class: "pagehost" });
  try {
    if (!authed) { mount(root); await page(root, params, { onLogin: () => { window.location.hash = "#/explore"; render(); } }); return; }
    mount(root, ...shell(holder, page === designerPage));
    const result = await page(holder, params);
    if (mySeq !== seq) { if (result && result.cleanup) result.cleanup(); return; } // user navigated away meanwhile
    if (result && result.cleanup) cleanup = result.cleanup;
  } catch (e) {
    if (mySeq !== seq) return;
    if (e && e.status === 401) return;
    mount(holder.isConnected !== false ? holder : root, h("div", { class: "page" }, h("p", { class: "bad" }, `Could not load this page: ${e.message}`), h("a", { href: "#/explore" }, "← Projects")));
    if (!(e && e.status)) console.error(e);
  }
}

window.addEventListener("hashchange", render);
window.addEventListener("error", (e) => showBanner(`Script error: ${e.message}`));
window.addEventListener("unhandledrejection", (e) => showBanner(`Error: ${e.reason && e.reason.message ? e.reason.message : e.reason}`));
render();
