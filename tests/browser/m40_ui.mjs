// M40 real-browser check of the redesigned Normalizer panel, with real mouse and keyboard input. Needs the running stack, and /tmp/sess.json from
// m36_api_check.py (see README.md). Not part of the automated suites. It creates its own project, saves the M40 test mapping and runs it.
import chromium from "@sparticuz/chromium"; import puppeteer from "puppeteer-core"; import fs from "node:fs";
const REPO = process.env.REPO || new URL("../..", import.meta.url).pathname;
const sess = JSON.parse(fs.readFileSync("/tmp/sess.json"));
const SHOT = process.env.SHOT || "/tmp/m40_ui_screenshots/"; fs.mkdirSync(SHOT, { recursive: true });
const DATA = process.env.DFX_DATA_ROOT || "/tmp/dfxdata", BASE = "http://127.0.0.1:8765", API = BASE + "/api/v1";
const api = async (method, path, body) => (await fetch(API + path, { method, headers: { "Content-Type": "application/json", Authorization: "Bearer " + sess.token, "X-Org-Id": sess.org }, body: body && JSON.stringify(body) })).json();
const ws = await api("GET", "/workspaces"); const project = await api("POST", "/projects", { workspace_id: (ws.items || ws)[0].id, name: "M40 " + Date.now() });
const spec = JSON.parse(fs.readFileSync(`${REPO}/samples/m40_normalizer_test_mapping.json`));
const mapping = await api("POST", `/projects/${project.id}/mappings`, { name: "M40_Normalizer_Test_Mapping", spec });
let passed = 0, total = 0; const check = (name, ok, detail = "") => { total++; if (ok) passed++; console.log((ok ? "PASS " : "FAIL ") + name + (ok ? "" : "  :: " + String(detail).slice(0, 400))); };
const b = await puppeteer.launch({ args: [...chromium.args], executablePath: await chromium.executablePath(), headless: true, defaultViewport: { width: 1912, height: 927 } });
const page = await b.newPage(); const errors = [];
page.on("pageerror", (e) => errors.push(e.message)); page.on("console", (m) => { if (m.type() === "error" && !/favicon|inline style/.test(m.text())) errors.push(m.text()); });
page.on("dialog", (d) => d.accept());
await page.evaluateOnNewDocument((s) => { if (location.protocol !== "about:") sessionStorage.setItem("dfx_session", JSON.stringify(s)); }, { token: sess.token, orgId: sess.org });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const open = async (node) => { await page.goto("about:blank"); await page.goto(`${BASE}/#/mapping/${mapping.id}?node=${node}`, { waitUntil: "networkidle0" }); await page.waitForSelector('[data-role="normalizer-panel"]'); await sleep(1200); };
const R = (r) => `[data-role="${r}"]`, A = (a) => `[data-action="${a}"]`;
const all = (sel, p = "value") => page.$$eval(sel, (es, p) => es.map((e) => e[p]), p);
const tap = async (sel, i = 0) => { const els = await page.$$(sel); await els[i].evaluate((e) => e.scrollIntoView({ block: "center" })); await els[i].click(); await sleep(250); };
const retype = async (sel, text, i = 0) => { const els = await page.$$(sel); await els[i].evaluate((e) => { e.scrollIntoView({ block: "center" }); e.focus(); e.select(); }); await page.keyboard.press("Backspace"); await page.keyboard.type(text, { delay: 40 }); };
const choose = async (sel, v, i = 0) => { const els = await page.$$(sel); await els[i].select(v); await sleep(350); };
const focused = () => page.evaluate(() => document.activeElement.getAttribute("data-role") || document.activeElement.tagName);
const outNames = () => page.$$eval(R("normalizer-output-row"), (es) => es.map((e) => e.getAttribute("data-column")).join());
const problems = () => page.$$eval(R("normalizer-problems"), (es) => es.filter((e) => !e.hidden).map((e) => e.innerText).join(" | "));
const nodeIds = () => page.$$eval("g.node", (g) => g.map((x) => x.getAttribute("data-node")));
const big = async () => { await page.focus(R("splitter")); await page.keyboard.press("Home"); await sleep(200); };

await open("nrm_t01_scores"); await big();
check("header: title and one Delete, above the tabs", await page.evaluate(() => { const bar = document.querySelector('[data-role="normalizer-bar"]'); const t = bar.querySelector("h3").getBoundingClientRect(), tabs = bar.querySelector(".tabs").getBoundingClientRect(); return t.bottom <= tabs.top && bar.querySelectorAll('[data-action="delete"]').length === 1 && bar.querySelector("h3").innerText.trim() === "Normalizer"; }));
check("tabs: Properties, Data Preview, Mapping, Results", (await all(".panel .tab", "innerText")).join() === "Properties,Data Preview,Mapping,Results");
check("general: name and description, no type field", (await all(R("node-id")))[0] === "nrm_t01_scores" && !(await page.$(R("normalizer-type"))));
check("main scenario: output schema", (await outNames()) === "STUDENT_ID,NAME,SCORE,ATTEMPT", await outNames());
await page.screenshot({ path: SHOT + "01_top.png" });
for (const key of ["general", "input", "groups", "output", "options"]) {
  const head = `${A("normalizer-toggle")}[data-section="${key}"]`; const shown = () => page.$eval(`.nrm-${key} .nrm-body`, (e) => e.getBoundingClientRect().height);
  await tap(head); const closed = await shown(); await tap(head); const reopened = await shown();
  check(`section ${key}: collapses and expands`, closed === 0 && reopened > 20, `${closed}/${reopened}`);
}
await page.focus(`${A("normalizer-toggle")}[data-section="input"]`); await page.keyboard.press("Enter"); await sleep(200);
check("section header works from the keyboard", (await page.$eval(".nrm-input .nrm-body", (e) => e.hidden))); await page.keyboard.press("Enter");

await retype(R("normalizer-occurrence-field"), "TRY_NO"); await sleep(1400);
check("typing a whole word in the occurrence field keeps the focus (also after the engine answers)", (await all(R("normalizer-occurrence-field")))[0] === "TRY_NO" && (await focused()) === "normalizer-occurrence-field", await focused());
await retype(R("normalizer-group-output"), "MARK"); await sleep(1400);
check("group output field keeps the focus after the engine answers", (await focused()) === "normalizer-group-output" && (await outNames()) === "STUDENT_ID,NAME,MARK,TRY_NO", await outNames());
await retype(R("normalizer-group-name"), "MARKS"); await retype(R("normalizer-group-id"), "exam"); await retype(R("normalizer-group-field"), "KIND"); await retype(R("normalizer-source-field"), "FROM_COL");
await retype(R("normalizer-description"), "edited in the browser");
await choose(R("normalizer-group-type"), "decimal");
check("datatype choice reaches the output metadata", /decimal/.test((await all(R("normalizer-output-row"), "innerText"))[2]));

await tap(A("normalizer-column-down"), 0);
check("move down: rows swap, numbers travel with their column, and the panel says what decides the order", (await all(R("normalizer-column"))).join() === "SCORE_2,SCORE_1,SCORE_3" && (await all(R("normalizer-occurrence"))).join() === "2,1,3" && !(await page.$eval(R("normalizer-order-hint"), (e) => e.hidden)));
await tap(A("normalizer-renumber"));
check("number by row order", (await all(R("normalizer-occurrence"))).join() === "1,2,3");
await tap(A("normalizer-column-up"), 1);
check("move up", (await all(R("normalizer-column"))).join() === "SCORE_1,SCORE_2,SCORE_3");
await tap(A("normalizer-column-remove"), 0);
check("remove a column: it becomes a carried field", /SCORE_1/.test(await outNames()));
await tap(A("normalizer-column-add"));
check("add a column: free occurrence number, no duplicate error", (await all(R("normalizer-occurrence"))).join() === "1,3,4" && !/used by both/.test(await problems()), (await all(R("normalizer-occurrence"))).join() + " " + await problems());
await choose(R("normalizer-column"), "SCORE_1", 2);
await tap(R("normalizer-column-enabled"), 1);
check("disable a column", (await page.$$(".nrm-ctr.off")).length === 1); await tap(R("normalizer-column-enabled"), 1);
await tap(R("normalizer-group-enabled"));
check("disable the group: said in the groups section", /every repeating group is disabled/.test(await problems())); await tap(R("normalizer-group-enabled"));
await tap(R("normalizer-keep"), 1);
check("exclude an input field", !/NAME/.test(await outNames()), await outNames());
for (const [role, v] of [["null-handling", "emit"], ["empty-handling", "keep"], ["blank-handling", "as_value"], ["missing", "ignore"], ["on-error", "null"], ["empty-record", "keep_one"], ["numbering", "sequence"]]) await choose(R("normalizer-" + role), v);
await tap(A("normalizer-group-add")); await tap(A("normalizer-group-remove"), 1);
check("an empty group is removed without a question", (await page.$$(R("normalizer-group"))).length === 1 && !(await page.$(R("modal"))));
await tap(A("normalizer-group-remove"));
check("removing a group with columns asks first", !!(await page.$(R("modal")))); await page.screenshot({ path: SHOT + "02_confirm_group.png" });
await tap(A("cancel-remove"));
check("cancel keeps the group", (await page.$$(R("normalizer-group"))).length === 1);

await retype(R("node-id"), "src_students");
check("a taken name is said while typing", /already used/.test(await page.$eval(R("normalizer-name-error"), (e) => e.innerText)));
await retype(R("node-id"), "NRM_SCORE"); await page.keyboard.press("Tab"); await sleep(800);
check("rename", (await nodeIds()).includes("NRM_SCORE"));
await page.click(A("save")); await sleep(2500);
await open("NRM_SCORE"); await big();
const kept = await page.evaluate(() => ["group-name", "group-output", "group-id", "group-type", "group-field", "source-field", "occurrence-field", "description", "null-handling", "empty-handling", "blank-handling", "missing", "on-error", "empty-record", "numbering"].map((r) => document.querySelector(`[data-role="normalizer-${r}"]`).value).join());
check("save and reopen: every setting is back", kept === "MARKS,MARK,exam,decimal,KIND,FROM_COL,TRY_NO,edited in the browser,emit,keep,as_value,ignore,null,keep_one,sequence", kept);
check("save and reopen: column order and excluded field are back", (await all(R("normalizer-column"))).join() === "SCORE_2,SCORE_3,SCORE_1" && !/NAME/.test(await outNames()), (await all(R("normalizer-column"))).join());

// upstream metadata changes: the file of the source gets a column, then loses one that is repeating
const file = `${DATA}/source_files/m40_normalizer_students.csv`, original = fs.readFileSync(file, "utf8");
fs.writeFileSync(file, original.replace("SCORE_3\n", "SCORE_3,EXTRA\n").replace(/(\d)\n(?=.)/g, "$1,x\n").replace(/9\n$/, "9,x\n"));
await open("NRM_SCORE"); await sleep(800);
check("upstream gains a field: it is listed and offered", (await page.$$(R("normalizer-input-row"))).length === 6);
const saved = (await api("GET", `/mappings/${mapping.id}`)).spec;
saved.nodes.find((n) => n.id === "src_students").config.schema = {};   // a declared type for a vanished column would be the Source's own error
await api("PUT", `/mappings/${mapping.id}/spec`, { spec: saved });
fs.writeFileSync(file, "STUDENT_ID,NAME,SCORE_1,SCORE_2\n101,John,85,90\n");
await open("NRM_SCORE"); await sleep(800);
check("upstream loses a repeating field: shown as not available (ignored here by choice)", (await page.$$eval(R("normalizer-column"), (s) => s.map((x) => (x.selectedOptions ? x.selectedOptions[0].textContent : x.value)).join())).includes("SCORE_3 (not available)"));
fs.writeFileSync(file, original);

// the other tabs, the run, and the test mapping's results
await api("PUT", `/mappings/${mapping.id}/spec`, { spec });
await open("nrm_t01_scores"); await big();
await page.click('[data-tab="preview"]'); await sleep(3000);
const prev = await page.$eval(R("properties-panel"), (e) => e.innerText);
check("Data Preview shows the normalized rows", /SCORE/.test(prev) && /ATTEMPT/.test(prev) && /John/.test(prev) && /\b9\b/.test(prev));
check("header stays on Data Preview", !!(await page.$(R("normalizer-bar"))));
await page.click('[data-tab="mapping"]'); await sleep(400);
check("Mapping tab renders", /Parameters/.test(await page.$eval(R("properties-panel"), (e) => e.innerText)));
for (const f of fs.readdirSync(`${DATA}/target_files`)) if (f.startsWith("m40_")) fs.unlinkSync(`${DATA}/target_files/${f}`);
await page.click(A("run-draft")); await sleep(6000);
check("Results tab after Run draft", /Succeeded with warnings/.test(await page.$eval(R("properties-panel"), (e) => e.innerText)));
const rows = fs.readFileSync(`${DATA}/target_files/m40_t01_scores.csv`, "utf8").trim().split(/\r?\n/);
check("run output is the expected table", rows.join(" ") === "STUDENT_ID,NAME,SCORE,ATTEMPT 101,John,85,1 101,John,90,2 101,John,78,3 102,Smith,72,1 102,Smith,88,2 102,Smith,95,3 103,David,91,1 103,David,84,2 103,David,89,3", rows.join(" "));
await page.click('[data-tab="node"]'); await sleep(1200);
check("last-run statistics in the panel", /3 input records → 9 output rows/.test(await page.$eval(R("normalizer-stats"), (e) => e.innerText)));

// layout at several sizes, every section open, on the two-group node
for (const [w, h] of [[1912, 927], [1366, 768], [1024, 700], [800, 700]]) {
  await page.setViewport({ width: w, height: h }); await open("nrm_t07_sequential"); await big();
  const o = await page.evaluate(() => { const p = document.querySelector('[data-role="properties-panel"]'), pr = p.getBoundingClientRect(); const off = [...p.querySelectorAll("*")].filter((e) => { const r = e.getBoundingClientRect(); return r.width && r.right > pr.right + 1 && !e.closest(".lkp-table"); }).map((e) => e.className || e.tagName);
    const crushed = [...p.querySelectorAll('.nrm input[type="text"], .nrm select')].filter((e) => e.getBoundingClientRect().width < 45).map((e) => e.getAttribute("data-role")); return { sx: p.scrollWidth - p.clientWidth, off: off.slice(0, 4), crushed, w: p.clientWidth, sy: p.scrollHeight > p.clientHeight, page: document.scrollingElement.scrollTop }; });
  check(`${w}x${h}: no horizontal overflow, the panel scrolls by itself (panel ${o.w}px)`, o.sx <= 1 && !o.off.length && o.sy && o.page === 0, JSON.stringify(o));
  check(`${w}x${h}: no control narrower than 45px`, !o.crushed.length, o.crushed.join());
  await page.screenshot({ path: SHOT + `size_${w}_a.png` });
  await page.$eval(R("properties-panel"), (p) => { p.scrollTop = p.scrollHeight; }); await sleep(200);
  check(`${w}x${h}: the header stays in view when scrolled`, await page.evaluate(() => Math.abs(document.querySelector('[data-role="normalizer-bar"]').getBoundingClientRect().top - document.querySelector('[data-role="properties-panel"]').getBoundingClientRect().top) <= 2));
  await page.screenshot({ path: SHOT + `size_${w}_b.png` });
}
await page.setViewport({ width: 1912, height: 927 }); await open("nrm_t01_scores");
await tap(`${R("normalizer-bar")} ${A("delete")}`);
check("Delete asks first", !!(await page.$(R("modal")))); await tap(A("cancel-remove"));
check("cancel keeps the node", (await nodeIds()).includes("nrm_t01_scores"));
await tap(`${R("normalizer-bar")} ${A("delete")}`); await tap(A("confirm-remove")); await sleep(500);
check("confirm deletes the node and its header", !(await nodeIds()).includes("nrm_t01_scores") && !(await page.$(R("normalizer-bar"))));
await page.click('g.node[data-node="src_students"]'); await sleep(500);
check("another node keeps its own header (tabs first, 'Delete node')", !(await page.$(R("normalizer-bar"))) && !!(await page.$(`.phead ${A("delete")}`)));
check("no page or console errors", !errors.length, errors.slice(0, 3).join(" | "));
console.log(`passed ${passed} of ${total}`);
await b.close();
