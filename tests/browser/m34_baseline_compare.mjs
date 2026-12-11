import chromium from "@sparticuz/chromium"; import puppeteer from "puppeteer-core"; import fs from "node:fs";
const [port, mid] = [process.argv[2], process.argv[3]]; const sess = JSON.parse(fs.readFileSync("/tmp/sess.json"));
const b = await puppeteer.launch({ args: [...chromium.args, "--window-size=1500,1000"], executablePath: await chromium.executablePath(), headless: true, defaultViewport: { width: 1500, height: 1000 } });
const page = await b.newPage(); let errs = []; page.on("console", (m) => { if (m.type() === "error" && !/favicon/.test(m.text())) errs.push(m.text().slice(0, 90)); }); page.on("pageerror", (e) => errs.push("pageerror " + e.message));
await page.evaluateOnNewDocument((s) => sessionStorage.setItem("dfx_session", JSON.stringify(s)), { token: sess.token, orgId: sess.org });
await page.goto(`http://127.0.0.1:${port}/#/mapping/${mid}`, { waitUntil: "networkidle0" }); await page.waitForSelector(".pal"); await new Promise((r) => setTimeout(r, 600));
console.log("load errors:", JSON.stringify([...new Set(errs)])); errs = [];
const types = await page.$$eval("[data-add]", (e) => e.map((x) => x.getAttribute("data-add")));
for (const t of types) { const e0 = errs.length; await page.click(`[data-add="${t}"]`); await new Promise((r) => setTimeout(r, 400));
  const o = await page.evaluate(() => { const p = document.querySelector('[data-role="properties-panel"]'); return { h: p.scrollWidth > p.clientWidth + 1, len: p.innerText.length }; });
  console.log(t.padEnd(22), "new errors:", errs.length - e0, "hscroll:", o.h, "panel text:", o.len); }
console.log("distinct errors:", JSON.stringify([...new Set(errs)]).slice(0, 300)); await b.close();
