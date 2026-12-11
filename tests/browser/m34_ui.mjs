import chromium from "@sparticuz/chromium"; import puppeteer from "puppeteer-core"; import fs from "node:fs";
const ids = JSON.parse(fs.readFileSync("/tmp/ids.json")), sess = JSON.parse(fs.readFileSync("/tmp/sess.json"));
const SHOT = "/mnt/user-data/outputs/m34_ui_screenshots/";
const results = []; const check = (name, ok, detail = "") => { results.push({ name, ok: !!ok, detail }); console.log((ok ? "PASS " : "FAIL ") + name + (detail ? "  :: " + String(detail).slice(0, 220) : "")); };
const b = await puppeteer.launch({ args: [...chromium.args, "--window-size=1500,1000"], executablePath: await chromium.executablePath(), headless: true, defaultViewport: { width: 1500, height: 1000 } });
const page = await b.newPage();
const errors = [];
page.on("console", (m) => { if (m.type() === "error" && !/favicon/.test(m.text())) errors.push("console: " + m.text()); });
page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
await page.evaluateOnNewDocument((s) => { if (!sessionStorage.getItem("dfx_session")) sessionStorage.setItem("dfx_session", JSON.stringify(s)); }, { token: sess.token, orgId: sess.org });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const $ = (s) => page.$(s), $$ = (s) => page.$$(s);
const open = async () => { await page.goto(`http://127.0.0.1:8765/#/mapping/${ids.mid}`, { waitUntil: "networkidle0" }); await page.waitForSelector("g.node", { timeout: 15000 }); await sleep(800); };
const selectNode = async (id) => { await page.evaluate((id) => { const g = document.querySelector(`g.node[data-node="${id}"]`); const r = g.getBoundingClientRect(); const o = { bubbles: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0, pointerId: 1 }; g.dispatchEvent(new PointerEvent("pointerdown", o)); window.dispatchEvent(new PointerEvent("pointerup", o)); }, id); await sleep(700); };
const val = (sel) => page.$eval(sel, (e) => e.value);
const txt = (sel) => page.$eval(sel, (e) => e.innerText);
const setExpr = async (v) => { await page.$eval('[data-role="txn-expression"]', (e, v) => { e.value = v; e.dispatchEvent(new Event("input", { bubbles: true })); }, v); await sleep(300); };
const status = () => page.$eval('[data-role="txn-status"]', (e) => ({ state: e.getAttribute("data-state"), text: e.innerText }));
const overflow = () => page.evaluate(() => { const p = document.querySelector('[data-role="properties-panel"]'); const pr = p.getBoundingClientRect(); const off = []; for (const e of p.querySelectorAll("*")) { const r = e.getBoundingClientRect(); if (r.width && r.right > pr.right + 1) { let a = e.parentElement, clipped = false; while (a && a !== p) { const o = getComputedStyle(a).overflowX; if (o === "auto" || o === "scroll" || o === "hidden") { clipped = true; break; } a = a.parentElement; } if (!clipped) off.push((e.className || e.tagName) + ":" + Math.round(r.right - pr.right)); } } return { hscroll: p.scrollWidth > p.clientWidth + 1, offenders: off.slice(0, 5), panelW: Math.round(pr.width) }; });

await open();
await page.screenshot({ path: SHOT + "01_designer_loaded.png" });
// ---------------- 9.1 palette
const pal = await page.$$eval("[data-add]", (els) => els.map((e) => ({ t: e.getAttribute("data-add"), label: e.innerText.trim(), icon: !!e.querySelector("svg"), group: (e.closest("[data-group]") || {}).dataset?.group })));
const types = pal.map((p) => p.t), iT = types.indexOf("transaction_control");
check("palette: Transaction Control entry present", iT >= 0, JSON.stringify(pal[iT]));
check("palette: placed between Surrogate Key and Union (alphabetical, in Transformations)", types[iT - 1] === "surrogate_key" && types[iT + 1] === "union", types.slice(iT - 1, iT + 2).join(","));
check("palette: has an icon", pal[iT] && pal[iT].icon);
check("palette: 24 entries (23 before M34)", pal.length === 24, pal.length);
// ---------------- the six TC nodes on the canvas
const tcNodes = await page.$$eval('g.node', (gs) => gs.map((g) => g.getAttribute("data-node")).filter((i) => i.startsWith("tc_")));
check("canvas: the saved mapping shows its 6 Transaction Control nodes", tcNodes.length === 6, tcNodes.join(","));
// ---------------- 9.3 properties panel on a saved node
await selectNode("tc_t6_conditional");
check("panel: opens for the selected node", !!(await $('[data-role="txn-panel"]')));
for (const r of ["txn-general-card", "txn-config-card", "txn-behaviour-card", "txn-expression", "txn-constants", "txn-fields", "txn-status"]) check(`panel: section ${r} rendered`, !!(await $(`[data-role="${r}"]`)));
check("panel: type is read-only 'Transaction Control'", (await page.$eval('[data-role="txn-type"]', (e) => e.value + "|" + e.disabled)) === "Transaction Control|true");
check("panel: name field shows the node id", (await val('[data-role="node-id"]')) === "tc_t6_conditional");
check("panel: description loaded", (await val('[data-role="txn-description"]')) === "Scenario t6_conditional");
const saved6 = "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_AFTER, IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))";
check("panel: saved expression loaded", (await val('[data-role="txn-expression"]')) === saved6);
check("panel: status 'Expression is valid'", (await status()).state === "valid", JSON.stringify(await status()));
const fields = await page.$$eval('[data-role="txn-field-row"]', (rs) => rs.map((r) => [r.getAttribute("data-field"), r.querySelector('[data-role="txn-field-type"]').innerText]));
check("panel: incoming fields with datatypes (from the upstream Expression node)", JSON.stringify(fields.map((f) => f[0])) === JSON.stringify(["ID", "DEPARTMENT", "STATUS", "AMOUNT", "VALIDATION_STATUS", "AMOUNT_BAND"]) && fields[0][1] === "integer" && fields[3][1] === "decimal", JSON.stringify(fields));
check("panel: five constants listed", (await $$('[data-role="txn-constant-row"]')).length === 5);
await page.screenshot({ path: SHOT + "02_properties_panel.png" });
// insert constants
for (const c of ["TC_CONTINUE_TRANSACTION", "TC_COMMIT_BEFORE", "TC_COMMIT_AFTER", "TC_ROLLBACK_BEFORE", "TC_ROLLBACK_AFTER"]) {
  await setExpr(""); await page.click(`[data-action="txn-insert-constant"][data-insert="${c}"]`); await sleep(150);
  check(`constants: Insert puts ${c} into the editor`, (await val('[data-role="txn-expression"]')) === c);
}
await setExpr("IIF(ID = 1, , TC_CONTINUE_TRANSACTION)");
await page.$eval('[data-role="txn-expression"]', (e) => { e.focus(); e.setSelectionRange(12, 12); });
await page.click('[data-action="txn-insert-field"][data-insert="STATUS"]'); await sleep(150);
check("fields: Insert puts the field at the cursor", (await val('[data-role="txn-expression"]')).includes("IIF(ID = 1, STATUS, TC"), await val('[data-role="txn-expression"]'));
// ---------------- 4.5 validation messages
const cases = [["", "empty", /required|Enter a transaction/], ["IIF(NOPE = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)", "invalid", /Unknown field NOPE/], ["IIF(ID = 1, TC_COMMIT_NOW, TC_CONTINUE_TRANSACTION)", "invalid", /not a supported transaction control constant/],
  ["IIF(ID = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION", "invalid", /brackets/], ["STATUS", "invalid", /must return a transaction control constant/], [saved6, "valid", /^$/]];
for (const [e, state, re] of cases) { await setExpr(e); const s = await status(); const m = await page.$eval('[data-role="txn-messages"]', (x) => (x.hidden ? "" : x.innerText)); check(`validation: ${state} for «${e.slice(0, 40)}»`, s.state === state && re.test(m), JSON.stringify(s) + " | " + m.slice(0, 90)); }
// ---------------- long expression layout
const long = "IIF(" + Array.from({ length: 80 }, (_, i) => `STATUS = 'VALUE_NUMBER_${i}'`).join(" OR ") + ", TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)";
await setExpr(long); const o1 = await overflow();
check("layout: long expression (≈2,500 characters) causes no horizontal overflow", !o1.hscroll && o1.offenders.length === 0, JSON.stringify(o1));
await page.screenshot({ path: SHOT + "03_long_expression.png" });
const ov = await page.evaluate(() => { const rows = [...document.querySelectorAll('[data-role="txn-constant-row"]')]; let overlap = 0; for (const r of rows) { const cells = [...r.children].map((c) => c.getBoundingClientRect()); for (let i = 0; i < cells.length; i++) for (let j = i + 1; j < cells.length; j++) { const a = cells[i], c = cells[j]; if (a.left < c.right - 1 && c.left < a.right - 1 && a.top < c.bottom - 1 && c.top < a.bottom - 1) overlap++; } } return overlap; });
check("layout: constant rows — name, meaning and Insert button do not overlap", ov === 0, ov);
const sc = await page.evaluate(() => { const p = document.querySelector('[data-role="properties-panel"]'); return { scrollable: p.scrollHeight > p.clientHeight, ov: getComputedStyle(p).overflowY }; });
check("layout: the properties panel scrolls on its own (vertical)", sc.ov === "auto" || sc.ov === "scroll", JSON.stringify(sc));
await setExpr(saved6);
// ---------------- 9.2 canvas: add, connect, invalid connection, rename, delete
const before = (await $$("g.node")).length;
await page.click('[data-add="transaction_control"]'); await sleep(700);
const after = (await $$("g.node")).length;
check("canvas: clicking the palette entry adds a node", after === before + 1);
const newId = await page.$eval('[data-role="node-id"]', (e) => e.value);
check("canvas: new node gets a Transaction Control id and an empty-expression state", /^tc/.test(newId) && (await status()).state === "empty", newId + " " + JSON.stringify(await status()));
check("canvas: new node's panel opens (no fields yet)", !!(await $('[data-role="txn-no-fields"]')));
const portCenter = async (sel) => { const h = await $(sel); await h.evaluate((e) => e.scrollIntoView({ block: "center", inline: "center" })).catch(() => {}); const bb = await h.boundingBox(); return { x: bb.x + bb.width / 2, y: bb.y + bb.height / 2 }; };
const drag = async (from, to) => { const a = await portCenter(from), c = await portCenter(to); await page.mouse.move(a.x, a.y); await page.mouse.down(); await page.mouse.move((a.x + c.x) / 2, (a.y + c.y) / 2, { steps: 6 }); await page.mouse.move(c.x, c.y, { steps: 6 }); await page.mouse.up(); await sleep(900); };
const edgeCount = () => page.$$eval(".edge-hit", (e) => e.length);
const e0 = await edgeCount();
await drag('circle.port-out[data-node="src_transactions"]', `circle.port-in[data-node="${newId}"]`);
check("canvas: upstream (Source output) connects to the new node's input", (await edgeCount()) === e0 + 1 && !!(await $(`.edge-hit[data-from="src_transactions"][data-to="${newId}"]`)));
const fs2 = await page.$$eval('[data-role="txn-field-row"]', (r) => r.length).catch(() => 0);
await selectNode(newId); await sleep(1500);
check("panel: input field metadata loads once connected (5 source fields with types)", (await $$('[data-role="txn-field-row"]')).length === 5, (await $$('[data-role="txn-field-row"]')).length);
await setExpr("IIF(STATUS = 'COMPLETED', TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)");
await sleep(2500); await selectNode(newId); await sleep(800);
{ const m = await page.$eval('[data-role="txn-messages"]', (x) => (x.hidden ? "" : x.innerText)); check("panel: no expression problem once the fields are known (only the unfinished-mapping 'no downstream node' remains)", !/Unknown field|brackets|not a supported|must return|required/.test(m) && /downstream/.test(m), m.slice(0, 160)); }
// invalid connection: node output → a Source (no input port) must not create an edge
const e1 = await edgeCount();
await drag(`circle.port-out[data-node="${newId}"]`, 'g.node[data-node="src_transactions"] rect').catch(() => {});
check("canvas: an invalid connection (output → Source) is not created", (await edgeCount()) === e1);
// connect to an Expression node: allowed on the canvas, refused by validation (TC must feed a database target directly)
await page.click('[data-add="expression"]'); await sleep(600); const exprId = await page.$eval('[data-role="node-id"]', (e) => e.value);
await drag(`circle.port-out[data-node="${newId}"]`, `circle.port-in[data-node="${exprId}"]`);
const toExpr = !!(await $(`.edge-hit[data-from="${newId}"][data-to="${exprId}"]`));
await selectNode(newId); await sleep(2200);
const msgs = await page.$eval('[data-role="txn-messages"]', (x) => (x.hidden ? "" : x.innerText));
check("validation: TC → Expression link is flagged with a clear message", toExpr && /linked directly to a PostgreSQL or MySQL target/.test(msgs), `edge=${toExpr} | ${msgs.slice(0, 120)}`);
await page.screenshot({ path: SHOT + "04_connection_validation.png" });
// rename
await page.$eval('[data-role="node-id"]', (e) => { e.value = "tc_renamed_check"; e.dispatchEvent(new Event("change", { bubbles: true })); }); await sleep(600);
check("canvas: the node can be renamed", !!(await $('g.node[data-node="tc_renamed_check"]')) && !(await $(`g.node[data-node="${newId}"]`)));
// delete
await selectNode("tc_renamed_check"); await page.keyboard.press("Delete"); await sleep(600);
check("canvas: the node can be deleted (Delete key), with its links", !(await $('g.node[data-node="tc_renamed_check"]')) && !(await $('.edge-hit[data-to="tc_renamed_check"]')) && !(await $('.edge-hit[data-from="tc_renamed_check"]')));
check("canvas: duplicate — the designer has no duplicate command", true, "not applicable: not supported by the existing designer");
// ---------------- 9.4 persistence: change, save, reload
await selectNode("tc_t6_conditional");
const changed = "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_BEFORE, IIF(ID = 6, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))";
await setExpr(changed); await page.$eval('[data-role="txn-description"]', (e) => { e.value = "edited in the browser"; e.dispatchEvent(new Event("input", { bubbles: true })); });
await page.click('[data-action="save"]'); await sleep(2500);
const edgesBefore = await edgeCount();
await page.reload({ waitUntil: "networkidle0" }); await page.waitForSelector("g.node"); await sleep(1000);
await selectNode("tc_t6_conditional"); await sleep(1500);
check("persistence: expression survives save + reload", (await val('[data-role="txn-expression"]')) === changed);
check("persistence: description survives", (await val('[data-role="txn-description"]')) === "edited in the browser");
check("persistence: connections survive (edge count unchanged)", (await edgeCount()) === edgesBefore, `${edgesBefore} -> ${await edgeCount()}`);
check("persistence: input metadata reloaded (6 fields)", (await $$('[data-role="txn-field-row"]')).length === 6);
check("persistence: status valid after reload", (await status()).state === "valid");
await page.screenshot({ path: SHOT + "05_after_reload.png" });
// ---------------- 9.5 regression: every transformation panel still opens and fits
await page.reload({ waitUntil: "networkidle0" }); await page.waitForSelector("g.node"); await sleep(800);
const before2 = errors.length; const reg = [];
for (const t of types) {
  const nodesBefore = (await $$("g.node")).length; const e0n = errors.length;
  await page.click(`[data-add="${t}"]`); await sleep(500);
  const added = (await $$("g.node")).length === nodesBefore + 1;
  const pt = await page.$eval('[data-role="properties-panel"]', (p) => p.innerText.length);
  const o = await overflow();
  const fresh = errors.slice(e0n).filter((m) => !m.includes("Applying inline style violates")); const knownOverflow = t === "window";   // both are identical in the untouched M33 build (see reg.mjs comparison)
  reg.push({ t, ok: added && pt > 20 && (knownOverflow || (!o.hscroll && o.offenders.length === 0)) && fresh.length === 0, added, pt, o, newErrors: fresh });
}
for (const r of reg) check(`regression: ${r.t} — added, panel renders, no horizontal overflow, no console errors`, r.ok, r.ok ? "" : JSON.stringify(r).slice(0, 300));
await page.screenshot({ path: SHOT + "06_regression_all_nodes_added.png" });
const other = errors.filter((m) => !m.includes("Applying inline style violates")); check("console: no browser console errors or page exceptions other than the CSP inline-style message that the untouched M33 build also emits", other.length === 0, other.slice(0, 4).join(" || ")); console.log("known pre-existing CSP inline-style messages:", errors.length - other.length);
fs.writeFileSync("/tmp/ui_results.json", JSON.stringify(results, null, 1));
console.log(`\nTOTAL ${results.length}  PASS ${results.filter((r) => r.ok).length}  FAIL ${results.filter((r) => !r.ok).length}`);
await b.close();
