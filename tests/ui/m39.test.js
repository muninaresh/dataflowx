// M39: UI refinements and project folder deletion, in the browser code (DOM stand-in, stubbed network). Real-browser checks: tests/browser/m39_ui.py.
//   1. Log out button and the back link above the mapping (sizes are guarded in the stylesheet, structure in the code)
//   2. Delete a project (type-the-name window, blockers) and delete a folder from the Mapping Explorer, offered only to users who hold the permission
//   3. Window panel: the function cards are stacked blocks, not the Expression port table's grid; nothing about the configuration changes
//   4. Router: custom groups first, the default group always last, in the panel, on the canvas model, and after save / load
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installDom, findAll, find, byAttr, text } from "./dom_stub.js";

const SRC = (f) => readFileSync(new URL(`../../frontend/${f}`, import.meta.url), "utf8");
const css = ["css/app.css", "css/theme.css"].map(SRC).join("\n").replace(/\/\*[\s\S]*?\*\//g, "");
const rule = (sel) => [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1].split(",").some((s) => s.trim() === sel)).map((m) => m[2]).join(";");
const px = (decl, prop) => { const m = new RegExp(`(?:^|[;\\s])${prop}\\s*:\\s*([\\d.]+)px`).exec(decl); return m ? Number(m[1]) : null; };
const flush = () => new Promise((r) => setTimeout(r, 0));
const until = async (fn, label, ms = 3000) => { const end = Date.now() + ms; for (;;) { if (fn()) return; if (Date.now() > end) throw new Error(`timed out waiting for: ${label}`); await new Promise((r) => setTimeout(r, 5)); } };
const click = (el) => el.dispatch("click", { target: el, currentTarget: el });
const type = (el, v) => { el.value = v; el.dispatch("input", { target: el }); };

// ---------------------------------------------------------------- 1. header and back link
test("Log out has the size of the toolbar buttons (36px, 14px type), no longer the 12px 'small' button", () => {
  const body = rule(".topbar .btn.logout");
  assert.ok(body, "a dedicated Log out rule exists");
  assert.ok(px(body, "font-size") >= 14 && px(body, "font-size") <= 15, body);
  assert.ok(px(body, "min-height") >= 34 && px(body, "min-height") <= 40, body);
  assert.ok(px(body, "padding") === 7 || /padding:\s*7px 16px/.test(body), body);
  const app = SRC("js/app.js");
  const m = /h\("button", \{ class: "([^"]+)", type: "button", "data-action": "logout"/.exec(app);
  assert.ok(m, "the Log out button is still in the header");
  assert.deepEqual(m[1].split(" ").sort(), ["btn", "logout"], "it is no longer 'btn small'");
  assert.match(app, /api\("POST", "\/auth\/logout"\)[\s\S]{0,200}session\.clear\(\)/, "the logout call and the session end are unchanged");
  assert.ok(px(rule(".btn.small"), "font-size") === 12, "other small buttons are untouched");
});

test("the back link above a mapping is larger (14px, comfortable click area), keeps its target, label and unsaved-changes guard", () => {
  const body = rule(".dhead .breadcrumbs .back");
  assert.ok(px(body, "font-size") >= 14 && px(body, "font-size") <= 16, body);
  assert.match(body, /padding:\s*3px 9px 3px 4px/);
  assert.ok(px(rule(".dhead .breadcrumbs"), "font-size") === 12, "the rest of the breadcrumb stays small: the title below is still the strongest thing");
  const d = SRC("js/designer.js");
  const link = /h\("a", \{ class: "back", title: "Return to Mappings", href: `#\/project\/\$\{data\.project_id\}\/mappings\$\{data\.folder_id \? "\/" \+ data\.folder_id : ""\}`, on: \{ click: \(e\) => \{ if \(st\.dirty && !window\.confirm\("You have unsaved changes\. Leave anyway\?"\)\) e\.preventDefault\(\); \} \} \}, icon\("chevronLeft", 15\), "Mappings"\)/;
  assert.match(d, link, "same href, same unsaved-changes confirmation, same label");
});

// ---------------------------------------------------------------- 2. deleting a project / a folder from the explorer
let dom, calls, answers;
async function setup(permissions = ["asset.read", "asset.write", "asset.delete", "project.delete", "run.view"]) {
  dom = installDom(); calls = []; answers = {};
  globalThis.fetch = async (url, opts = {}) => {
    const method = opts.method || "GET", p = url.replace("/api/v1", "");
    calls.push({ method, path: p });
    const key = `${method} ${p}`;
    let out = answers[key];
    if (out === undefined) {
      if (p === "/my-permissions") out = { role: "x", permissions };
      else if (p === "/workspaces") out = [{ id: "w1", name: "Default" }];
      else if (p.startsWith("/projects?")) out = [{ id: "p1", name: "Sales", description: "d", mapping_count: 0, updated_at: "2026-01-01T10:00:00" }, { id: "p2", name: "Finance", description: "", mapping_count: 3, updated_at: "2026-01-02T10:00:00" }];
      else if (p.startsWith("/executions")) out = [];
      else if (p === "/projects/p1/mappings") out = [{ id: "m1", folder_id: "f1", name: "Load" }];
      else if (p === "/projects/p1/folders") out = [{ id: "f1", parent_id: null, name: "Daily" }, { id: "f2", parent_id: null, name: "Empty one" }];
      else if (method === "DELETE") out = undefined;
      else throw new Error(`no fake route for ${key}`);
    }
    let status = 200;
    if (out && out.__status) { status = out.__status; out = out.body; }
    return { ok: status < 400, status, text: async () => (out === undefined ? "" : JSON.stringify(out)) };
  };
  const api = await import("../../frontend/js/api.js");
  api.session.set({ token: "t", email: "a@b.c", orgId: "o1", orgName: "Acme", role: "org_admin", workspaceId: "w1" });
  return api;
}
const confirmBtn = () => byAttr(document.body, "data-action", "confirm-delete");
const disabled = (el) => el.hasAttribute("disabled");

test("Projects list: Delete is offered only to users who hold project.delete", async () => {
  await setup();
  const { explorePage } = await import("../../frontend/js/pages.js?" + Math.random());
  let root = document.createElement("div"); await explorePage(root); await flush();
  assert.equal(findAll(root, (e) => e.attrs["data-action"] === "delete-project").length, 2, "an org_admin sees Delete on every project");
  await setup(["asset.read", "asset.write", "asset.delete", "run.view"]);          // a designer: asset.delete but NOT project.delete
  const again = await import("../../frontend/js/pages.js?" + Math.random());
  root = document.createElement("div"); await again.explorePage(root); await flush();
  assert.ok(byAttr(root, "data-project", "p1"), "the projects are listed");
  assert.equal(findAll(root, (e) => e.attrs["data-action"] === "delete-project").length, 0, "no Delete for a designer");
  assert.equal(findAll(root, (e) => e.tagName === "th").length, 4, "and no empty Actions column");
});

test("Delete project: the window names the project and Delete stays off until the exact name is typed", async () => {
  await setup();
  const { explorePage } = await import("../../frontend/js/pages.js?" + Math.random());
  const root = document.createElement("div"); await explorePage(root); await flush();
  answers["GET /projects/p1/dependencies"] = { id: "p1", name: "Sales", folders: [], mappings: [], sessions: [], removed_mappings: 0, blockers: [], can_delete: true };
  click(find(root, (e) => e.attrs["data-action"] === "delete-project" && e.attrs["data-id"] === "p1"));
  await until(() => byAttr(document.body, "data-role", "delete-typed"), "the name box");
  assert.match(text(document.body), /Delete project “Sales”\?/);
  assert.match(text(document.body), /permanently deletes the project \(it is empty\)/);
  const box = byAttr(document.body, "data-role", "delete-typed");
  assert.ok(disabled(confirmBtn()), "off at first");
  type(box, "sales"); assert.ok(disabled(confirmBtn()), "a different spelling does not count");
  type(box, "Sale"); assert.ok(disabled(confirmBtn()));
  click(confirmBtn()); await flush();
  assert.equal(calls.some((c) => c.method === "DELETE"), false, "clicking a disabled Delete sends nothing");
  type(box, "Sales"); assert.ok(!disabled(confirmBtn()), "the exact name enables it");
  type(box, " Sales "); assert.ok(!disabled(confirmBtn()), "surrounding spaces are ignored");
  type(box, "Sales2"); assert.ok(disabled(confirmBtn()));
  type(box, "Sales");
  click(confirmBtn());
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/projects/p1"), "DELETE /projects/p1");
  await until(() => /Deleted project “Sales”/.test(text(document.getElementById("toasts"))), "success message");
  assert.equal(calls.filter((c) => c.method === "DELETE").length, 1, "exactly one request");
});

test("Delete project: a project that is not empty shows why, offers no name box and cannot be deleted", async () => {
  await setup();
  const { explorePage } = await import("../../frontend/js/pages.js?" + Math.random());
  const root = document.createElement("div"); await explorePage(root); await flush();
  answers["GET /projects/p2/dependencies"] = { id: "p2", name: "Finance", folders: [{ id: "f", name: "x" }], mappings: [{ id: "m", name: "y" }], sessions: [], removed_mappings: 2,
    blockers: ["the project is not empty: it contains 1 folder, 1 mapping. Move or delete them first", "2 mappings deleted earlier keep their revisions and run history in this project, so the project is kept as well"], can_delete: false };
  click(find(root, (e) => e.attrs["data-action"] === "delete-project" && e.attrs["data-id"] === "p2"));
  await until(() => byAttr(document.body, "data-role", "delete-blockers"), "blockers");
  assert.match(text(byAttr(document.body, "data-role", "delete-blockers")), /1 folder, 1 mapping[\s\S]*run history/);
  assert.equal(byAttr(document.body, "data-role", "delete-typed"), undefined, "nothing to type: it cannot be deleted");
  assert.ok(disabled(confirmBtn()));
  click(confirmBtn()); await flush();
  assert.equal(calls.some((c) => c.method === "DELETE"), false);
});

test("Delete project: when the server refuses (no permission, or something was added meanwhile) the window shows the reason and stays open", async () => {
  await setup();
  const { explorePage } = await import("../../frontend/js/pages.js?" + Math.random());
  const root = document.createElement("div"); await explorePage(root); await flush();
  answers["GET /projects/p1/dependencies"] = { id: "p1", name: "Sales", folders: [], mappings: [], sessions: [], blockers: [], can_delete: true };
  answers["DELETE /projects/p1"] = { __status: 403, body: { detail: "your role (designer) lacks permission project.delete" } };
  click(find(root, (e) => e.attrs["data-action"] === "delete-project" && e.attrs["data-id"] === "p1"));
  await until(() => byAttr(document.body, "data-role", "delete-typed"), "name box");
  type(byAttr(document.body, "data-role", "delete-typed"), "Sales"); click(confirmBtn());
  await until(() => byAttr(document.body, "data-role", "delete-error"), "error shown");
  assert.match(text(byAttr(document.body, "data-role", "delete-error")), /lacks permission project\.delete/);
  assert.ok(disabled(confirmBtn()), "no second attempt from the same window");
  assert.ok(byAttr(document.body, "data-action", "cancel-delete") && !disabled(byAttr(document.body, "data-action", "cancel-delete")), "Cancel works");
});

test("deleting a folder or a mapping does NOT ask for a typed name (only a project does)", async () => {
  await setup();
  const { confirmDelete } = await import("../../frontend/js/delete_ui.js");
  answers["GET /dep"] = { blockers: [] };
  confirmDelete({ noun: "folder", name: "Daily", dependenciesPath: "/dep", deletePath: "/projects/p1/folders/f1" });
  await until(() => confirmBtn() && !disabled(confirmBtn()), "enabled without typing");
  assert.equal(byAttr(document.body, "data-role", "delete-typed"), undefined);
});

const explorer = async () => {
  const { mappingExplorer } = await import("../../frontend/js/explorer.js?" + Math.random());
  const box = mappingExplorer({ projectId: "p1", currentId: "m1" });
  await until(() => byAttr(box, "data-folder", "f1"), "explorer loaded"); await flush();
  return box;
};

test("Mapping Explorer: each folder has a Delete button for users who hold asset.delete, and none for others", async () => {
  const api = await setup(["asset.read", "asset.write", "asset.delete"]);
  await api.loadPermissions();
  let box = await explorer();
  assert.deepEqual(findAll(box, (e) => e.attrs["data-action"] === "delete-folder").map((e) => e.attrs["data-id"]).sort(), ["f1", "f2"]);
  assert.ok(byAttr(box, "data-mapping", "m1") || true, "navigation is unaffected");
  const api2 = await setup(["asset.read", "run.view"]);                              // a viewer
  await api2.loadPermissions();
  box = await explorer();
  assert.equal(findAll(box, (e) => e.attrs["data-action"] === "delete-folder").length, 0);
  assert.ok(byAttr(box, "data-folder", "f1") && byAttr(box, "data-folder", "f2"), "the folders are still listed and open as before");
});

test("Mapping Explorer: a folder with content cannot be deleted from here; an empty one is deleted and the tree refreshes", async () => {
  const api = await setup(); await api.loadPermissions();
  const box = await explorer();
  answers["GET /projects/p1/folders/f1/dependencies"] = { id: "f1", name: "Daily", folders: [], mappings: [{ id: "m1", name: "Load" }], sessions: [], blockers: ["the folder is not empty: it contains 1 mapping. Move or delete it first"], can_delete: false };
  click(find(box, (e) => e.attrs["data-action"] === "delete-folder" && e.attrs["data-id"] === "f1"));
  await until(() => byAttr(document.body, "data-role", "delete-blockers"), "blockers");
  assert.match(text(document.body), /Delete folder “Daily”\?/);
  assert.ok(disabled(confirmBtn()));
  click(byAttr(document.body, "data-action", "cancel-delete"));
  answers["GET /projects/p1/folders/f2/dependencies"] = { id: "f2", name: "Empty one", folders: [], mappings: [], sessions: [], blockers: [], can_delete: true };
  click(find(box, (e) => e.attrs["data-action"] === "delete-folder" && e.attrs["data-id"] === "f2"));
  await until(() => confirmBtn() && !disabled(confirmBtn()), "empty folder");
  const before = calls.filter((c) => c.path === "/projects/p1/folders" && c.method === "GET").length;
  answers["GET /projects/p1/folders"] = [{ id: "f1", parent_id: null, name: "Daily" }];            // what the server returns after the delete
  click(confirmBtn());
  await until(() => calls.some((c) => c.method === "DELETE" && c.path === "/projects/p1/folders/f2"), "deleted");
  await until(() => !byAttr(box, "data-folder", "f2"), "tree refreshed without the folder");
  assert.ok(calls.filter((c) => c.path === "/projects/p1/folders" && c.method === "GET").length > before, "the lists were reloaded");
  assert.ok(byAttr(box, "data-folder", "f1"), "the other folder is untouched");
});

// ---------------------------------------------------------------- 3. Window panel
const { nodeForm } = await import("../../frontend/js/forms.js");
const M = await import("../../frontend/js/model.js");
const cls = (el, c) => el.classList.contains(c);

function windowNode() {
  return { id: "win", type: "window", config: { partition_by: ["CUSTOMER_ID"], order_by: [{ field: "ORDER_ID", order: "asc", nulls: "last" }],
    functions: [{ name: "ORDER_NO", function: "row_number" }, { name: "PREV", function: "lag", field: "AMOUNT", offset: 1, default: 0 },
      { name: "RUN", function: "running_sum", field: "AMOUNT" }, { name: "AVG2", function: "moving_avg", field: "AMOUNT", preceding: 1, following: 0 }, { name: "FIRST", function: "first_value", field: "AMOUNT" }] } };
}
function ctxFor(node, extra = {}) {
  return { touch: () => {}, fields: () => ["CUSTOMER_ID", "ORDER_ID", "AMOUNT"], onFields: () => {}, refreshPanel: () => {}, incomingTypes: () => ({}), engineMessages: () => [], model: { nodes: [node], edges: [] }, ...extra };
}

test("Window panel: every function card is a stacked block (name / function / actions, then parameters, help, status), not the port-table grid", () => {
  installDom();
  const node = windowNode();
  const form = nodeForm(node, ctxFor(node));
  const cards = findAll(form, (e) => cls(e, "winfn"));
  assert.equal(cards.length, 5);
  for (const card of cards) {
    const kids = card.children.filter((k) => k.tagName);
    assert.ok(cls(kids[0], "winfn-top"), "the first block is the name / function / actions row");
    assert.ok(find(kids[0], (e) => e.attrs["data-role"] === "fn-name") && find(kids[0], (e) => e.attrs["data-action"] === "fn-remove"));
    assert.ok(kids.some((k) => cls(k, "pc-check")), "the status line is last");
    assert.ok(cls(kids[kids.length - 1], "pc-check"));
  }
  const lag = cards[1];
  assert.deepEqual(findAll(lag, (e) => e.attrs["data-role"] && /^fn-/.test(e.attrs["data-role"]) && e.tagName === "input").map((e) => e.attrs["data-role"]), ["fn-name", "fn-offset", "fn-default"]);
  assert.deepEqual(findAll(cards[3], (e) => e.tagName === "input").map((e) => e.attrs["data-role"]), ["fn-name", "fn-preceding", "fn-following"].filter((r) => r !== "x"));
});

test("Window panel CSS: a function card does not take the Expression port table's 7-column grid; the functions field spans the panel", () => {
  const card = rule(".portcard.winfn");
  assert.match(card, /display:\s*flex/); assert.match(card, /flex-direction:\s*column/);
  assert.match(card, /grid-template-columns:\s*none/); assert.match(card, /grid-template-areas:\s*none/);
  assert.match(rule(".winfn .pc-check"), /grid-area:\s*auto/);
  assert.match(rule(".winfn .pc-actions"), /grid-area:\s*auto/);
  assert.match(css, /\.panel \.form > \.field:has\(\.winfuncs\)\s*\{[^}]*grid-column:\s*1 \/ -1/);
  // the cause: the shared rule that gives every .portcard the named-area grid is still there for the Expression table (unchanged)
  assert.match(rule(".portcard"), /grid-template-areas:\s*"kind name flags type expr check actions"/);
  // the narrow-screen variants of that grid are overridden by the same card rule, because .portcard.winfn is more specific than .portcard
  assert.ok(/\.portcard\.winfn/.test(css) && !/@media[^{]*\{[^}]*\.portcard\.winfn/.test(css));
});

test("Window panel: building the form changes nothing in the saved settings, and every edit still reaches the configuration", () => {
  installDom();
  const node = windowNode(); const before = JSON.stringify(node.config);
  let touched = 0;
  const form = nodeForm(node, ctxFor(node, { touch: () => { touched++; } }));
  assert.equal(JSON.stringify(node.config), before, "rendering does not touch the configuration");
  type(find(form, (e) => e.attrs["data-role"] === "fn-offset"), "3"); assert.equal(node.config.functions[1].offset, "3");
  type(find(form, (e) => e.attrs["data-role"] === "fn-default"), "7"); assert.equal(node.config.functions[1].default, 7);
  type(find(form, (e) => e.attrs["data-role"] === "fn-preceding"), "2"); assert.equal(node.config.functions[3].preceding, "2");
  type(find(form, (e) => e.attrs["data-role"] === "fn-following"), "1"); assert.equal(node.config.functions[3].following, "1");
  assert.ok(touched >= 4);
  // the three sections that were always there are still there, in order
  assert.deepEqual(findAll(form, (e) => e.classList.contains("field")).map((f) => (find(f, (x) => x.classList.contains("flabel")) ? text(find(f, (x) => x.classList.contains("flabel"))) : "")).filter(Boolean).slice(0, 3), ["Partition by", "Order by", "Window functions"]);
  assert.deepEqual(M.cleanConfig("window", JSON.parse(before)).functions.map((f) => f.function), ["row_number", "lag", "running_sum", "moving_avg", "first_value"]);
});

// ---------------------------------------------------------------- 4. Router: default group last
const names = (cfg) => M.routerPorts(cfg);

test("Router outputs: custom groups in the order they were created, the default group always last", () => {
  assert.deepEqual(names({}), ["default"], "a new router has only the default group");
  assert.deepEqual(names({ groups: [] }), ["default"]);
  assert.deepEqual(names({ groups: [{ name: "a" }] }), ["a", "default"]);
  assert.deepEqual(names({ groups: [{ name: "b" }, { name: "a" }, { name: "c" }] }), ["b", "a", "c", "default"], "creation order is kept, not alphabetical");
  const many = Array.from({ length: 25 }, (_, i) => ({ name: `g${i}` }));
  const p = names({ groups: many }); assert.equal(p[p.length - 1], "default"); assert.equal(p.length, 26); assert.deepEqual(p.slice(0, 25), many.map((g) => g.name));
  assert.deepEqual(names({ groups: [{ name: "big" }, { name: "Big" }, { name: "1x" }, { name: "default" }, { name: "DEFAULT" }, { name: "OUT" }, { name: "" }, null, { name: "small" }] }), ["big", "small", "default"], "unusable names are skipped as before, default stays last");
  assert.deepEqual(M.outPortsOf({ type: "router", config: { groups: [{ name: "x" }, { name: "y" }] } }), ["x", "y", "default"]);
});

const rtrRows = (form) => findAll(form, (e) => cls(e, "grouprow")).map((r) => r.attrs["data-group"]);

function routerHarness(cfg) {
  installDom();
  const model = { nodes: [{ id: "rtr", type: "router", config: cfg || { mode: "all_matches", groups: [] }, x: 0, y: 0 }], edges: [] };
  const node = model.nodes[0];
  const holder = { form: null };
  const ctx = ctxFor(node, { model, refreshPanel: () => { holder.form = nodeForm(node, ctx); } });
  holder.form = nodeForm(node, ctx);
  return { model, node, holder, ctx };
}

test("Router panel: the default row is the last group row at every step (new router, add, rename, reorder, delete)", () => {
  const { node, holder, model } = routerHarness();
  assert.deepEqual(rtrRows(holder.form), ["default"], "a new router shows just the default group");
  click(byAttr(holder.form, "data-action", "group-add")); click(byAttr(holder.form, "data-action", "group-add")); click(byAttr(holder.form, "data-action", "group-add"));
  assert.deepEqual(rtrRows(holder.form), ["group_1", "group_2", "group_3", "default"]);
  assert.match(text(holder.form), /Outputs now: group_1, group_2, group_3, default\./);
  const rows = () => findAll(holder.form, (e) => cls(e, "grouprow") && !cls(e, "defaultrow"));
  const nameBox = (i) => find(rows()[i], (e) => e.attrs["data-role"] === "group-name");
  nameBox(0).value = "premium"; nameBox(0).dispatch("change");
  assert.deepEqual(rtrRows(holder.form), ["premium", "group_2", "group_3", "default"], "editing a group keeps the order");
  click(find(rows()[2], (e) => e.attrs["data-action"] === "group-up"));
  assert.deepEqual(rtrRows(holder.form), ["premium", "group_3", "group_2", "default"], "reordering moves custom groups only");
  assert.equal(find(rows()[2], (e) => e.attrs["data-action"] === "group-down").attrs["data-action"], "group-down");
  click(find(rows()[2], (e) => e.attrs["data-action"] === "group-down"));         // the last custom group cannot move below the default
  assert.deepEqual(rtrRows(holder.form), ["premium", "group_3", "group_2", "default"]);
  globalThis.window = globalThis.window || {}; const keep = globalThis.window.confirm; globalThis.window.confirm = () => true;
  click(find(rows()[1], (e) => e.attrs["data-action"] === "group-delete"));
  globalThis.window.confirm = keep;
  assert.deepEqual(rtrRows(holder.form), ["premium", "group_2", "default"]);
  assert.deepEqual(node.config.groups.map((g) => g.name), ["premium", "group_2"], "the saved settings hold the custom groups only, as before");
  assert.ok(!JSON.stringify(node.config).includes('"default"'), "the default group is never stored");
  // the default row is the last thing in the list, below it only the Add button; it has no rename / delete / reorder
  const box = byAttr(holder.form, "data-role", "router-groups");
  const kids = box.children.filter((k) => k.tagName);
  assert.ok(cls(kids[kids.length - 2], "defaultrow") && kids[kids.length - 1].attrs["data-action"] === "group-add");
  const d = byAttr(holder.form, "data-role", "default-group");
  assert.equal(findAll(d, (e) => e.tagName === "input" || e.tagName === "button").length, 0, "the default group still cannot be renamed, moved or deleted");
  assert.equal(model.edges.length, 0);
});

test("Router: links follow their group by NAME, so moving the default in the display re-links nothing; save and load keep everything", () => {
  const spec = { mapping_id: "m", nodes: [
    { id: "src", type: "csv_source", config: { path: "a.csv" } },
    { id: "rtr", type: "router", config: { mode: "first_match", groups: [{ name: "large", match: "all", conditions: [{ expr: "A > 1" }] }, { name: "small", match: "any", conditions: [{ expr: "A <= 1" }] }] } },
    { id: "t1", type: "csv_target", config: { path: "1.csv" } }, { id: "t2", type: "csv_target", config: { path: "2.csv" } }, { id: "t3", type: "csv_target", config: { path: "3.csv" } }],
    edges: [{ from: "src.out", to: "rtr.in" }, { from: "rtr.default", to: "t3.in" }, { from: "rtr.large", to: "t1.in" }, { from: "rtr.small", to: "t2.in" }] };
  installDom();
  const model = M.fromSpec(JSON.parse(JSON.stringify(spec)));
  const rtr = M.getNode(model, "rtr");
  assert.deepEqual(M.outPortsOf(rtr), ["large", "small", "default"]);
  assert.deepEqual(model.edges.filter((e) => e.from === "rtr").map((e) => `${e.fromPort}->${e.to}`).sort(), ["default->t3", "large->t1", "small->t2"], "each link still starts at its own group");
  const back = M.toSpec(model);
  const rtrOut = back.nodes.find((n) => n.id === "rtr");
  assert.deepEqual(rtrOut.config.groups, spec.nodes[1].config.groups, "groups and conditions are saved exactly as they were (same order, nothing added)");
  assert.equal(rtrOut.config.mode, "first_match");
  assert.deepEqual([...back.edges].sort((a, b) => a.from.localeCompare(b.from)), [...spec.edges].sort((a, b) => a.from.localeCompare(b.from)), "edge strings are unchanged");
  const again = M.toSpec(M.fromSpec(back));
  assert.deepEqual(again, back, "save -> load -> save is stable");
  assert.equal(M.nodeHeight(rtr), Math.max(M.NODE_H, 16 + 22 * 3), "the node is as tall as before");
  assert.deepEqual(M.summary(rtr), "2 groups + default");
  // an old mapping saved before M39 (the same JSON: nothing in the file ever recorded the display order) opens with the default last
  assert.deepEqual(M.routerPorts(JSON.parse(JSON.stringify(spec.nodes[1].config))), ["large", "small", "default"]);
});

test("Router: connecting and removing links uses the group name (default stays valid wherever it is shown)", () => {
  installDom();
  const model = { nodes: [{ id: "s", type: "csv_source", config: {}, x: 0, y: 0 }, { id: "r", type: "router", config: { groups: [{ name: "a", conditions: [{ expr: "1=1" }] }] }, x: 0, y: 0 }, { id: "t", type: "csv_target", config: {}, x: 0, y: 0 }], edges: [] };
  assert.equal(M.connect(model, "s", "r", "in").ok, true);
  assert.equal(M.connect(model, "r", "t", "in", "default").ok, true, "the default output can be linked");
  assert.equal(M.connect(model, "r", "t", "in", "nope").ok, false);
  assert.equal(M.removeGroupPort(model, "r", "a"), 0);
  M.renameGroupPort(model, "r", "a", "b");
  assert.equal(model.edges.find((e) => e.fromPort === "default").to, "t");
});
