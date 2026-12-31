// Router, page shell and global error display.
import { h, mount, showBanner } from "./ui.js";
import { api, session } from "./api.js";
import { loginPage, explorePage, projectArea, connectionsPage, runsPage, sessionPage } from "./pages.js";
import { designerPage } from "./designer.js";
import { lineagePage } from "./lineage.js";
import { workflowPage } from "./workflow_designer.js";
import { docsPage } from "./docs_page.js";
import { agentPage } from "./agent.js";
import { sqlPage } from "./sql_page.js";
import { filesPage } from "./files_page.js";
import { mappletEditorPage } from "./mapplet_editor.js";
import { mappletsPage } from "./mapplets_page.js";
import { migrationPage } from "./migration_page.js";
import { icon, initials, errorState } from "./components.js";

const ROUTES = [
  [/^#\/login$/, loginPage, false],
  [/^#\/explore$/, explorePage],
  [/^#\/connections$/, connectionsPage],
  [/^#\/runs(?:\/([A-Za-z0-9-]+))?$/, runsPage],
  [/^#\/project\/([A-Za-z0-9-]+)(?:\/([a-z]+))?(?:\/([A-Za-z0-9-]+))?$/, projectArea],
  [/^#\/agent(?:\/builder)?$/, agentPage],
  [/^#\/sql$/, sqlPage],
  [/^#\/files$/, filesPage],
  [/^#\/mapplets$/, mappletsPage],
  [/^#\/migration$/, migrationPage],
  [/^#\/mapplet\/([A-Za-z0-9-]+)$/, mappletEditorPage],
  [/^#\/lineage$/, lineagePage],
  [/^#\/docs(?:\/([a-z]+))?$/, docsPage],
  [/^#\/mapping\/([A-Za-z0-9-]+)(?:\?node=([^&]+))?$/, designerPage],
  [/^#\/session\/([A-Za-z0-9-]+)$/, sessionPage],
  [/^#\/workflow\/([A-Za-z0-9-]+)(?:\/run\/([A-Za-z0-9-]+))?$/, workflowPage],
];

let cleanup = null;
let seq = 0;

// ---------- application shell: sidebar + top header ----------
const COLLAPSE_KEY = "dfx.sidebar.collapsed";
const loadCollapsed = () => { try { return globalThis.localStorage && globalThis.localStorage.getItem(COLLAPSE_KEY) === "1"; } catch { return false; } };
const saveCollapsed = (v) => { try { if (globalThis.localStorage) globalThis.localStorage.setItem(COLLAPSE_KEY, v ? "1" : "0"); } catch { /* not remembered */ } };

// Existing destinations only: nothing here is a placeholder. `match` says which routes light the item up.
const NAV = [
  { key: "projects", label: "Projects", href: "#/explore", icon: "home", match: /^#\/(explore|project\/|mapping\/|session\/|workflow\/)/ },
  { key: "agent", label: "AI Agent", href: "#/agent", icon: "rocket", match: /^#\/agent/ },
  { key: "connections", label: "Connections", href: "#/connections", icon: "plug", match: /^#\/connections/ },
  { key: "sql", label: "SQL Editor", href: "#/sql", icon: "database", match: /^#\/sql/ },
  { key: "mapplets", label: "Mapplets", href: "#/mapplets", icon: "plug", match: /^#\/mapplets/ },
  { key: "migration", label: "Migration Studio", href: "#/migration", icon: "plug", match: /^#\/migration/ },
  { key: "files", label: "File Explorer", href: "#/files", icon: "folder", match: /^#\/files/ },
  { key: "runs", label: "Run history", href: "#/runs", icon: "history", match: /^#\/runs/ },
  { key: "lineage", label: "Data Lineage", href: "#/lineage", icon: "lineage", match: /^#\/lineage/ },
  { key: "docs", label: "Documentation", href: "#/docs", icon: "book", match: /^#\/docs/ },
];

function shell(content, wide) {
  const sess = session.get();
  const orgs = sess.orgs || [];
  const hash = window.location.hash || "#/explore";
  const frame = h("div", { class: `appshell${loadCollapsed() ? " collapsed" : ""}` });
  const toggleCollapse = () => { const on = !frame.classList.contains("collapsed"); if (on) frame.classList.add("collapsed"); else frame.classList.remove("collapsed"); saveCollapsed(on); };
  const toggleOpen = () => { if (frame.classList.contains("navopen")) frame.classList.remove("navopen"); else frame.classList.add("navopen"); };
  const closeOpen = () => frame.classList.remove("navopen");

  const sidebar = h("nav", { class: "appnav", "aria-label": "Main navigation", "data-role": "appnav" },
    h("a", { class: "logo", href: "#/explore", on: { click: closeOpen } }, h("span", { class: "logomark" }, "D"), h("span", { class: "logotext" }, "DataFlowX")),
    h("div", { class: "tagline" }, "Design · Transform · Orchestrate"),
    h("div", { class: "navlist" }, NAV.map((n) => h("a", { class: `navitem${n.match.test(hash) ? " active" : ""}`, href: n.href, title: n.label, "data-appnav": n.key, "aria-current": n.match.test(hash) ? "page" : null, on: { click: closeOpen } },
      icon(n.icon, 19), h("span", { class: "label" }, n.label)))),
    h("div", { class: "navfoot" }, h("button", { class: "collapse-btn", type: "button", "data-action": "collapse-sidebar", title: "Collapse or expand the sidebar", on: { click: toggleCollapse } }, icon("menu", 18), h("span", { class: "label" }, "Collapse"))));

  const orgControl = orgs.length > 1
    ? h("label", { class: "wsbox" }, h("span", { class: "wslabel" }, "Organisation"),
      h("select", { value: sess.orgId, "data-role": "org", "aria-label": "Organisation", on: { change: (e) => {
        const o = orgs.find((x) => x.organization_id === e.target.value);
        session.update({ orgId: o.organization_id, orgName: o.organization_name, role: o.role_id, workspaceId: undefined });
        window.location.hash = "#/explore"; render();
      } } }, orgs.map((o) => h("option", { value: o.organization_id }, o.organization_name))))
    : h("span", { class: "wsbox who" }, h("span", { class: "wslabel" }, "Organisation"), h("strong", {}, sess.orgName));

  const topbar = h("header", { class: "topbar" },
    h("button", { class: "iconbtn menu-toggle", type: "button", title: "Menu", "aria-label": "Open the menu", "data-action": "open-menu", on: { click: toggleOpen } }, icon("menu", 20)),
    orgControl,
    h("span", { class: "spacer" }),
    h("div", { class: "userbox" }, h("span", { class: "avatar", "aria-hidden": "true" }, initials(sess.email)),
      h("div", { class: "userinfo" }, h("strong", { class: "who" }, sess.email), h("span", {}, sess.role)),
      h("button", { class: "btn logout", type: "button", "data-action": "logout", title: "Log out", on: { click: async () => {
        try { await api("POST", "/auth/logout"); } catch { /* already invalid */ }
        session.clear(); window.location.hash = "#/login"; render();
      } } }, icon("logout", 16), "Log out")));

  mount(frame, sidebar, topbar, h("main", { class: wide ? "wide" : "" }, content));
  return [frame];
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
    mount(root, ...shell(holder, page === designerPage || page === workflowPage || page === agentPage || page === sqlPage || page === filesPage));
    const result = await page(holder, params);
    if (mySeq !== seq) { if (result && result.cleanup) result.cleanup(); return; } // user navigated away meanwhile
    if (result && result.cleanup) cleanup = result.cleanup;
  } catch (e) {
    if (mySeq !== seq) return;
    if (e && e.status === 401) return;
    mount(holder.isConnected !== false ? holder : root, h("div", { class: "content" }, errorState(`Could not load this page: ${e.message}`), h("p", {}, h("a", { href: "#/explore" }, "← Projects"))));
    if (!(e && e.status)) console.error(e);
  }
}

window.addEventListener("hashchange", render);
window.addEventListener("error", (e) => showBanner(`Script error: ${e.message}`));
window.addEventListener("unhandledrejection", (e) => showBanner(`Error: ${e.reason && e.reason.message ? e.reason.message : e.reason}`));
render();
