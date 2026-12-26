"""M44: real-browser walkthrough (right-side branches, Go To, published session selector, Documentation). Needs a running stack whose data
folder is samples/, and Playwright with Chromium.  BASE=http://localhost:8000 python3 tests/browser/m44_ui.py   (screenshots: system temp folder)"""
import json, os, tempfile, time, types, uuid
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BASE = os.environ.get("BASE", "http://localhost:8000"); SHOTS = tempfile.gettempdir()
s = types.ModuleType("helpers"); s.__file__ = str(ROOT / "tests/api_smoke_workflows.py")
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__); s.BASE = BASE + "/api/v1"
email = f"ui{uuid.uuid4().hex[:6]}@test.example"
_, a = s.call("POST", "/auth/register", {"org_name": "UI " + uuid.uuid4().hex[:6], "email": email, "display_name": "ui", "password": s.PW})
_, lg = s.call("POST", "/auth/login", {"email": email, "password": s.PW})
api = lambda m, p, b=None: s.call(m, p, b, lg["access_token"], a["organization_id"])
_, ws = api("GET", "/workspaces")
_, p = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M44 UI"})
folder = lambda name, parent=None: api("POST", f"/projects/{p['id']}/folders", {"name": name, "parent_id": parent})[1]["id"]
prod = folder("Production"); fin = folder("Finance", prod); folder("Reporting", prod)
load = lambda n: json.loads((ROOT / "samples" / n).read_text())
mapping = lambda name: api("POST", f"/projects/{p['id']}/mappings", {"name": name, "spec": load("customer_load.json")})[1]["id"]
m1, m2 = mapping("Customers"), mapping("Unpublished")
api("POST", f"/mappings/{m1}/publish", {"label": "v1"})
session = lambda name, m: api("POST", f"/projects/{p['id']}/sessions", {"name": name, "mapping_id": m, "folder_id": fin})[1]["id"]
good, hidden = session("Load_Customer_Data", m1), session("Not_Published", m2)
_, w = api("POST", f"/projects/{p['id']}/workflows", {"name": "M44_Workflow_Orchestration_Enhancements_Test", "spec": load("m44_orchestration_test.json")})
results, errors = [], []
def check(label, cond):
    results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + label, flush=True)

GEOMETRY = """nodes => nodes.map(g => { const box = g.querySelector('.box'), w = +box.getAttribute('width');
  const ports = [...g.querySelectorAll('.port-out')], labels = [...g.querySelectorAll('.plabel')].map(t => t.getBBox()), titles = [g.querySelector('.t1'), g.querySelector('.t2')].map(t => t.getBBox());
  const hit = labels.some(a => titles.some(b => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height));
  return { id: g.dataset.node, right: ports.every(p => +p.getAttribute('cx') === w), inside: labels.every(a => a.x > 0 && a.x + a.width < w), hit, ports: ports.length, h: +box.getAttribute('height') }; })"""
OVERLAPS = """nodes => { const r = nodes.map(g => g.querySelector('.box').getBoundingClientRect()); let n = 0;
  r.forEach((a, i) => r.slice(i + 1).forEach(b => { if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) n++; })); return n; }"""

with sync_playwright() as pw:
    b = pw.chromium.launch(); pg = b.new_page(viewport={"width": 1912, "height": 927}); pg.set_default_timeout(10000)
    pg.on("pageerror", lambda e: errors.append(str(e))); pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
    pg.on("dialog", lambda d: d.accept())
    pg.goto(BASE); pg.fill("input[type=email]", email); pg.fill("input[type=password]", s.PW); pg.click("button:has-text('Log in') >> nth=-1"); time.sleep(1)
    open_wf = lambda: (pg.goto(f"{BASE}/#/workflow/{w['id']}"), pg.reload(), pg.wait_for_selector(".wf-node"), time.sleep(.8))
    node = lambda i: pg.locator(f".wf-node[data-node='{i}']")
    geo = lambda: {g["id"]: g for g in pg.eval_on_selector_all(".wf-node", GEOMETRY)}
    edges = lambda: pg.locator("path.wf-edge:not(.temp)").count()
    open_wf()
    g = geo()
    for i in ("split", "route", "check", "each", "wloop", "uloop"):
        check(f"{i}: outputs on the right, names inside and clear of the title", g[i]["ports"] >= 2 and g[i]["right"] and g[i]["inside"] and not g[i]["hit"])
    check("no step covers another", pg.eval_on_selector_all(".wf-node", OVERLAPS) == 0)
    check("loop names", node("wloop").locator(".plabel").all_text_contents() == ["Loop", "Done"])
    pg.click("[data-action=fit]"); time.sleep(.3); pg.screenshot(path=f"{SHOTS}/m44_canvas.png")
    total = edges()
    node("split").locator(".box").click(); pg.select_option("[data-prop=branches]", "10"); time.sleep(.3)
    check("ten branches: ten outputs, taller step, no overlap", geo()["split"]["ports"] == 10 and geo()["split"]["h"] == 292 and pg.eval_on_selector_all(".wf-node", OVERLAPS) == 0)
    pg.select_option("[data-prop=branches]", "3"); time.sleep(.3)
    check("back to three keeps the connections", geo()["split"]["ports"] == 3 and edges() == total)
    node("route").locator(".box").click(); pg.click("[data-action=add-case]")
    check("added case is shown as Case 4 above Default", node("route").locator(".plabel").all_text_contents()[-2:] == ["Case 4", "Default"])
    pg.locator("[data-action=remove-case]").nth(3).click()
    check("removed case", geo()["route"]["ports"] == 4 and edges() == total)
    # connect by dragging from a right-side output
    pg.click("[data-action=fit]"); time.sleep(.3)
    node("check").locator(".box").click(); time.sleep(.2)
    src = node("check").locator(".port-false").bounding_box(); t = node("load").locator(".box").bounding_box()
    pg.mouse.move(src["x"] + src["width"] / 2, src["y"] + src["height"] / 2); pg.mouse.down(); pg.mouse.move(t["x"] + t["width"] / 2, t["y"] + t["height"] / 2, steps=8); pg.mouse.up(); time.sleep(.3)
    check("dragging from a right-side output moves that connection", edges() == total and pg.locator("path.edge-hit[data-from=check][data-from-port=false][data-to=load]").count() == 1)
    before = node("check").get_attribute("transform"); box = node("check").locator(".box").bounding_box()
    pg.mouse.move(box["x"] + 20, box["y"] + 10); pg.mouse.down(); pg.mouse.move(box["x"] + 50, box["y"] + 80, steps=5); pg.mouse.up()
    check("moving a step keeps its connections", node("check").get_attribute("transform") != before and edges() == total)
    pg.click("[data-action=zoom-in]"); pg.click("[data-action=zoom-out]"); check("zoom works", edges() == total)
    open_wf()     # discard the edits above (never saved)
    # Go To
    node("goto").locator(".box").click()
    options = pg.locator("[data-prop=target] option").all_inner_texts()
    check("target list shows step names", any(o.startswith("Run Session (") for o in options) and not any(o.startswith("Go To load") for o in options))
    goto = lambda: [e.get_attribute("data-ref") for e in pg.locator("path.wf-edge.goto").all()]
    check("one drawn connection to the target", goto() == ["goto>load"])
    pg.select_option("[data-prop=target]", "end"); time.sleep(.5)
    check("changing the target moves the connection", goto() == ["goto>end"])
    pg.select_option("[data-prop=target]", "load"); pg.select_option("[data-prop=target]", "load"); time.sleep(.5)
    check("choosing again never duplicates it", goto() == ["goto>load"])
    node("load").locator(".box").click(); pg.click("[data-action=delete]"); time.sleep(.3)
    check("deleting the target removes the connection", goto() == [])
    pg.click("[data-action=validate]"); pg.wait_for_selector("[data-role=errors]")
    check("and validation reports the Go To", "choose an existing target step" in pg.inner_text("[data-role=errors]"))
    open_wf()
    # Run Session
    node("load").locator(".box").click(); pg.click("[data-action=choose-session]"); pg.wait_for_selector("[data-picker-folder]")
    pg.click("[data-action=picker-cancel]")
    check("cancel changes nothing", pg.locator("[data-role=session-none]").count() == 1)
    pg.click("[data-action=choose-session]"); pg.click(f"[data-picker-folder='{prod}']"); pg.click(f"[data-picker-folder='{fin}']")
    check("nested folder path", "Production" in pg.inner_text("[data-role=picker-breadcrumb]") and "Finance" in pg.inner_text("[data-role=picker-breadcrumb]"))
    check("only the published session is offered", pg.locator(f"[data-picker-row='{good}']").count() == 1 and pg.locator(f"[data-picker-row='{hidden}']").count() == 0)
    pg.click(f"[data-picker-row='{good}']"); pg.screenshot(path=f"{SHOTS}/m44_session_picker.png")
    pg.click("[data-action=picker-select]")
    check("selection shown on the step and canvas", "Finance" in pg.inner_text("[data-role=session-target]") and "Load_Customer" in node("load").locator(".t2").text_content())
    node("goto").locator(".box").click(); pg.select_option("[data-prop=target]", "load"); time.sleep(.5)
    pg.click("[data-action=save]"); time.sleep(1); open_wf()
    node("load").locator(".box").click()
    check("session and Go To connection restored after reload", "Load_Customer_Data" in pg.inner_text("[data-role=session-target]") and goto() == ["goto>load"])
    pg.click("[data-action=run]"); pg.wait_for_selector(".wf-run-head .badge.succeeded, .wf-run-head .badge.succeeded_with_warnings", timeout=60000)
    check("the saved test workflow runs to success", True)
    pg.screenshot(path=f"{SHOTS}/m44_run.png")
    check("a session used by a saved workflow cannot be deleted", api("DELETE", f"/sessions/{good}")[0] == 409)
    # Documentation
    pg.click("[data-appnav=docs]"); pg.wait_for_selector("[data-role=doc-body] h2")
    check("README view shows M44", "Current version: M44" in pg.inner_text("[data-role=doc-body]") and "What’s new in M44" in pg.inner_text("[data-role=doc-body]").replace("'", "’"))
    pg.screenshot(path=f"{SHOTS}/m44_readme.png")
    pg.click("[data-doc-link*='version-m44'] >> nth=0"); pg.wait_for_selector("[data-anchor^='version-m44']")
    time.sleep(.5); top = pg.locator("[data-anchor^='version-m44']").bounding_box()["y"]
    check("README link opens the M44 release notes at that section", "release overview" in pg.inner_text("[data-role=doc-body]").lower() and 0 <= top < 927)
    pg.screenshot(path=f"{SHOTS}/m44_notes.png")
    check("no sideways page overflow", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    b.close()
check(f"no browser errors {errors[:3]}", not errors)
print(f"{sum(results)}/{len(results)} passed"); raise SystemExit(0 if all(results) else 1)
