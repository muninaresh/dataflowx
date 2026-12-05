// M28: Data Lineage page. The fixture is real output of the lineage engine for samples/orders_report.json (target tgt_totals, column TOTAL_PAID).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installDom, find, findAll, allByClass, text } from "./dom_stub.js";

installDom();
const fx = JSON.parse(readFileSync(new URL("./fixtures/lineage_orders.json", import.meta.url), "utf8"));
const L = await import("../../frontend/js/lineage_logic.js");
const { createGraph } = await import("../../frontend/js/lineage_graph.js");
const { hasIcon } = await import("../../frontend/js/components.js");
const clickOn = (host, el, type = "click") => { const svg = find(host, (e) => e.tagName === "svg"); svg.dispatch(type, { target: el }); };
const flush = () => new Promise((r) => setTimeout(r, 0));
const until = async (fn, label, ms = 3000) => { const end = Date.now() + ms; for (;;) { if (fn()) return; if (Date.now() > end) throw new Error(`timed out: ${label}`); await flush(); } };
const lin = fx.lineage;

test("M28 logic: indexes, upstream and downstream follow the real links", () => {
  const ix = L.indexLineage(lin);
  const t = lin.nodes.find((n) => n.id === "tgt_totals"), p = t.ports.find((x) => x.selected);
  const up = L.upstreamOf(ix, t.id, p.id);
  assert.ok(up.has(L.portKey("src_orders", "o:out:AMOUNT")), "reaches the source column");
  assert.ok(![...up].some((k) => k.startsWith("tgt_totals|") && k !== L.portKey(t.id, p.id) && k.includes("o:")), "no other target port");
  const down = L.downstreamOf(ix, "src_orders", "o:out:AMOUNT");
  assert.ok(down.has(L.portKey(t.id, p.id)), "downstream reaches the target");
  const hl = L.highlightFor(ix, lin, t.id, p.id);
  assert.ok(hl.nodes.has("src_orders") && hl.edges.size > 0);
});

test("M28 logic: layout puts sources left of the target, one column per layer, nothing overlaps", () => {
  const lay = L.layout(lin);
  const src = lay.nodes.get("src_orders"), tgt = lay.nodes.get("tgt_totals");
  assert.ok(src.x < tgt.x);
  const cards = [...lay.nodes.values()];
  for (const a of cards) for (const b of cards) if (a !== b && a.x === b.x) assert.ok(a.y + a.h <= b.y || b.y + b.h <= a.y, `${a.id} overlaps ${b.id}`);
  const noCtx = L.layout(lin, { showContext: false });
  assert.ok(noCtx.nodes.size < lay.nodes.size, "context-only nodes are hidden");
  const f = L.fitView(lay, 800, 500);
  assert.ok(f.k > 0 && f.k <= 1);
});

test("M28 logic: zoom keeps the point under the cursor fixed and is clamped", () => {
  const v = L.zoomAt({ k: 1, tx: 0, ty: 0 }, 2, 100, 50);
  assert.equal(v.k, 2); assert.equal(v.tx, -100); assert.equal(v.ty, -50);
  assert.equal(L.zoomAt({ k: 2.5, tx: 0, ty: 0 }, 5, 0, 0).k, 2.5);
});

test("M28 logic: expression tokens mark the fields the column depends on", () => {
  const t = L.highlightExpression("IIF(STATUS = 'PAID', AMOUNT * $RATE, 0) || x", ["AMOUNT"]);
  const kinds = Object.fromEntries(t.filter((x) => x.t !== "ws").map((x) => [x.v, x.t]));
  assert.equal(kinds.IIF, "func"); assert.equal(kinds.STATUS, "field"); assert.equal(kinds["'PAID'"], "str"); assert.equal(kinds.$RATE, "param"); assert.equal(kinds["0"], "num"); assert.equal(kinds["||"], "op");
  assert.deepEqual(t.filter((x) => x.dep).map((x) => x.v), ["AMOUNT"]);
  assert.equal(t.map((x) => x.v).join(""), "IIF(STATUS = 'PAID', AMOUNT * $RATE, 0) || x", "tokens rebuild the text exactly");
});

test("M28 logic: detailed rows, ordering, context filter, search and CSV", () => {
  const all = L.detailRows(lin), noCtx = L.detailRows(lin, { context: false });
  assert.ok(all.length >= noCtx.length && noCtx.length > 0);
  assert.equal(L.detailRows(lin, { order: "source-first" })[0].step, all[all.length - 1].step);
  assert.ok(L.detailRows(lin, { query: "aggregator" }).every((r) => /aggregator/i.test(`${r.type} ${r.instance} ${r.info} ${r.expression} ${r.input} ${r.output}`)));
  const csv = L.detailCsv(all);
  assert.equal(csv.split("\n").length, all.length + 1);
  assert.match(csv.split("\n")[0], /^Step,Instance,Type/);
});

test("M28 logic: selection panel options and Submit validation", () => {
  const places = [{ key: "p/0", name: "Root", depth: 0, path: "P", mappings: [] }, { key: "p/1", name: "Child", depth: 1, path: "P / Child", mappings: [{ id: "m", name: "x" }] }];
  const o = L.folderOptions(places);
  assert.equal(o.length, 2); assert.ok(o[1].label.includes("Child") && o[1].label.length > o[0].label.length + 2, "children are indented");
  assert.equal(L.folderOptions(places, "child").length, 1);
  const tg = fx.targets[0];
  assert.equal(L.columnOptions(tg, "paid").length, 1); assert.equal(L.columnOptions(tg, "").length, tg.columns.length);
  assert.match(L.validateSelection({}), /folder/i); assert.match(L.validateSelection({ folder: "a" }), /mapping/i);
  assert.match(L.validateSelection({ folder: "a", mapping: "b" }), /target instance/i); assert.match(L.validateSelection({ folder: "a", mapping: "b", target: "c" }), /column/i);
  assert.equal(L.validateSelection({ folder: "a", mapping: "b", target: "c", column: "d" }), null);
});

test("M28 graph: draws every node, selecting a port highlights its path, toggle expands, double click opens the designer", () => {
  const host = new (find(document.documentElement, () => true).constructor)("div");
  let got = null, opened = null;
  const g = createGraph(host, lin, { onSelect: (s) => { got = s; }, onOpenDesigner: (id) => { opened = id; } });
  const nodes = findAll(host, (e) => e.getAttribute("data-node") && !e.getAttribute("data-port") && e.tagName === "g");
  assert.equal(nodes.length, lin.nodes.length);
  const portEl = find(host, (e) => e.getAttribute("data-port") === "o:out:AMOUNT" && e.getAttribute("data-node") === "src_orders");
  assert.ok(portEl);
  clickOn(host, portEl);
  assert.deepEqual(got, { kind: "port", node: "src_orders", port: "o:out:AMOUNT" });
  assert.ok(findAll(host, (e) => /lg-edge hl/.test(e.getAttribute("class") || "")).length > 0, "path edges are highlighted");
  g.select(null);
  assert.equal(findAll(host, (e) => /lg-edge hl/.test(e.getAttribute("class") || "")).length, 0);
  const before = findAll(host, (e) => e.getAttribute("data-port")).length;
  const tog = find(host, (e) => e.getAttribute("data-toggle") === "src_orders");
  if (tog) { clickOn(host, tog); assert.ok(findAll(host, (e) => e.getAttribute("data-port")).length > before, "expanding shows the other columns"); }
  const nodeEl = find(host, (e) => e.getAttribute("data-node") === "tgt_totals" && e.tagName === "g" && !e.getAttribute("data-port"));
  clickOn(host, nodeEl, "dblclick"); assert.equal(opened, "tgt_totals");
  g.zoomIn(); assert.ok(g.view().k >= 1 || g.view().k > 0); g.fit(); g.destroy();
});

test("M28 icons: the nav and graph glyphs are drawn", () => { for (const n of ["lineage", "download", "zoomIn", "zoomOut", "fit", "layers", "database"]) assert.ok(hasIcon(n), n); });

// ---- the page, with a fake API ----
function fakeApi(over = {}) {
  const calls = [];
  globalThis.fetch = async (url, opts = {}) => {
    const p = url.replace("/api/v1", ""), method = opts.method || "GET", body = opts.body ? JSON.parse(opts.body) : undefined;
    calls.push({ method, p, body });
    let out, status = 200;
    if (over[`${method} ${p}`]) { const o = over[`${method} ${p}`]; if (o.__status) { status = o.__status; out = o.body; } else out = o; }
    else if (p === "/my-permissions") out = { permissions: ["asset.read"] };
    else if (p === "/workspaces") out = [{ id: "w1", name: "Default" }];
    else if (p.startsWith("/lineage/catalog")) out = { places: [{ key: "p1/root", project_id: "p1", project_name: "Orders", folder_id: null, name: "Orders", path: "Orders", depth: 0, mappings: [{ id: "m1", name: "Orders report", latest_revision: 2 }] },
      { key: "p1/f1", project_id: "p1", project_name: "Orders", folder_id: "f1", name: "Reports", path: "Orders / Reports", depth: 1, mappings: [] }] };
    else if (p.startsWith("/mappings/m1/lineage/targets")) out = { mapping: { id: "m1", name: "Orders report" }, targets: fx.targets, live: false };
    else if (p === "/mappings/m1/lineage" && method === "POST") out = { ...fx.lineage, mapping: { id: "m1", name: "Orders report" }, live: false };
    else { status = 404; out = { detail: "not found" }; }
    return { ok: status < 400, status, text: async () => JSON.stringify(out) };
  };
  return calls;
}
const setSelect = (root, role, value) => { const el = find(root, (e) => e.getAttribute("data-role") === role); el.value = value; el.dispatch("change"); return el; };
const byRole = (root, role) => find(root, (e) => e.getAttribute("data-role") === role);

async function openPage(over) {
  sessionStorage.setItem("dfx_session", JSON.stringify({ token: "t", orgId: "o1", workspaceId: "w1", role: "org_admin", email: "a@b.c" }));
  const calls = fakeApi(over);
  const root = new (find(document.documentElement, () => true).constructor)("div");
  const { lineagePage } = await import("../../frontend/js/lineage.js");
  const res = await lineagePage(root, []);
  return { root, calls, res };
}

test("M28 page: Submit is validated step by step, then the lineage is requested and shown", async () => {
  const { root, calls, res } = await openPage();
  assert.match(text(byRole(root, "lineage-result")), /Trace a column back/);
  find(root, (e) => e.getAttribute("data-action") === "lineage-submit").dispatch("click");
  await flush();
  assert.match(text(byRole(root, "lineage-form-error")), /folder/i);
  const opts = findAll(byRole(root, "lineage-folder"), (e) => e.tagName === "option");
  assert.equal(opts.length, 3, "placeholder + two folders"); assert.ok(opts[2].textContent.includes("Reports"));
  assert.equal(byRole(root, "lineage-mapping").getAttribute("disabled"), "", "mapping waits for the folder");
  setSelect(root, "lineage-folder", "p1/root"); setSelect(root, "lineage-mapping", "m1");
  await until(() => byRole(root, "lineage-target") && !byRole(root, "lineage-target").hasAttribute("disabled"), "targets loaded");
  setSelect(root, "lineage-target", "tgt_totals");
  const cols = allByClass(byRole(root, "lineage-columns"), "lin-col");
  assert.equal(cols.length, 3); assert.match(text(cols[1]), /TOTAL_PAID/);
  const search = byRole(root, "lineage-column-search"); search.value = "ord"; search.dispatch("input");
  assert.equal(allByClass(byRole(root, "lineage-columns"), "lin-col").length, 1);
  search.value = ""; search.dispatch("input");
  find(root, (e) => e.getAttribute("data-action") === "lineage-submit").dispatch("click");
  await flush();
  assert.match(text(byRole(root, "lineage-form-error")), /column/i, "no column picked yet");
  find(byRole(root, "lineage-columns"), (e) => e.getAttribute("data-column") === "TOTAL_PAID").dispatch("click");
  find(root, (e) => e.getAttribute("data-action") === "lineage-submit").dispatch("click");
  await until(() => byRole(root, "lineage-status"), "result shown");
  const post = calls.find((c) => c.method === "POST" && c.p === "/mappings/m1/lineage");
  assert.deepEqual(post.body, { target_node: "tgt_totals", target_column: "TOTAL_PAID", live: false });
  assert.equal(byRole(root, "lineage-status").getAttribute("data-status"), fx.lineage.status);
  assert.ok(byRole(root, "lineage-graph") && findAll(byRole(root, "lineage-graph"), (e) => e.getAttribute("data-kind")).length === fx.lineage.nodes.length, "the graph shows every node");
  assert.match(text(byRole(root, "lineage-explanation")), /target column/i);
  assert.match(text(byRole(root, "lineage-sources")), /AMOUNT/);
  assert.ok(allByClass(byRole(root, "lineage-steps"), "no").length > 0);
  assert.match(text(byRole(root, "lineage-details")), /TOTAL_PAID/, "the target column is selected at first");
  res.cleanup();
});

test("M28 page: switching to the detailed view keeps the selection; the details tabs and the expression highlighting work", async () => {
  const { root, res } = await openPage();
  setSelect(root, "lineage-folder", "p1/root"); setSelect(root, "lineage-mapping", "m1");
  await until(() => !byRole(root, "lineage-target").hasAttribute("disabled"), "targets");
  setSelect(root, "lineage-target", "tgt_totals");
  find(byRole(root, "lineage-columns"), (e) => e.getAttribute("data-column") === "TOTAL_PAID").dispatch("click");
  find(root, (e) => e.getAttribute("data-action") === "lineage-submit").dispatch("click");
  await until(() => byRole(root, "lineage-status"), "result");
  const portEl = find(byRole(root, "lineage-graph"), (e) => e.getAttribute("data-port") === "o:out:AMOUNT" && e.getAttribute("data-node") === "exp_name");
  clickOn(byRole(root, "lineage-graph"), portEl);
  assert.match(text(byRole(root, "lineage-details")), /exp_name\.AMOUNT/);
  find(root, (e) => e.getAttribute("data-view") === "table").dispatch("click");
  assert.ok(!byRole(root, "lineage-table").hasAttribute("hidden")); assert.ok(byRole(root, "lineage-graph").hasAttribute("hidden"));
  const rows = findAll(byRole(root, "lineage-table"), (e) => e.tagName === "tr" && e.getAttribute("data-step"));
  assert.equal(rows.length, L.detailRows(fx.lineage).length);
  assert.match(text(byRole(root, "lineage-details")), /exp_name\.AMOUNT/, "selection survives the switch");
  assert.match(text(byRole(root, "lineage-table")), /Instance/);
  rows[0].dispatch("click");
  assert.ok(find(byRole(root, "lineage-table"), (e) => e.tagName === "tr" && /active/.test(e.getAttribute("class") || "")), "the clicked row is marked");
  find(root, (e) => e.getAttribute("data-view") === "graph").dispatch("click");
  assert.ok(!byRole(root, "lineage-graph").hasAttribute("hidden"));
  const aggr = find(byRole(root, "lineage-graph"), (e) => e.getAttribute("data-port") === "o:out:TOTAL_PAID" && e.getAttribute("data-node") === "agg_totals");
  clickOn(byRole(root, "lineage-graph"), aggr);
  find(byRole(root, "lineage-details"), (e) => e.getAttribute("data-tab") === "expression").dispatch("click");
  assert.match(text(byRole(byRole(root, "lineage-details"), "lineage-expression")), /SUM/i);
  find(byRole(root, "lineage-details"), (e) => e.getAttribute("data-tab") === "dependencies").dispatch("click");
  assert.match(text(byRole(root, "lineage-details")), /AMOUNT/);
  find(byRole(root, "lineage-details"), (e) => e.getAttribute("data-tab") === "configuration").dispatch("click");
  assert.match(text(byRole(root, "lineage-details")), /group by/i);
  res.cleanup();
});

test("M28 page: a server refusal is shown, not swallowed", async () => {
  const { root, res } = await openPage({ "POST /mappings/m1/lineage": { __status: 422, body: { detail: "target node is not in the mapping" } } });
  setSelect(root, "lineage-folder", "p1/root"); setSelect(root, "lineage-mapping", "m1");
  await until(() => !byRole(root, "lineage-target").hasAttribute("disabled"), "targets");
  setSelect(root, "lineage-target", "tgt_totals");
  find(byRole(root, "lineage-columns"), (e) => e.getAttribute("data-column") === "ORDERS").dispatch("click");
  find(root, (e) => e.getAttribute("data-action") === "lineage-submit").dispatch("click");
  await until(() => /not in the mapping/.test(text(byRole(root, "lineage-result"))), "error shown");
  res.cleanup();
});
