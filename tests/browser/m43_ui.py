"""M43: real-browser walkthrough (icons, published workflow selector, Call Workflow, Stop, Run history). Needs a running stack whose data
folder is samples/, and Playwright with Chromium.  BASE=http://localhost:8000 python3 tests/browser/m43_ui.py   (screenshots: system temp folder)"""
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
_, p = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M43 UI"})
_, fin = api("POST", f"/projects/{p['id']}/folders", {"name": "Finance"})
_, daily = api("POST", f"/projects/{p['id']}/folders", {"name": "Daily Processing", "parent_id": fin["id"]})
api("POST", f"/projects/{p['id']}/folders", {"name": "Reporting"})
_, child = api("POST", f"/projects/{p['id']}/workflows", {"name": "Customer_Load", "description": "Customer ETL", "folder_id": daily["id"], "spec": json.loads((ROOT / "samples/m43_child_test.json").read_text())})
spec = json.loads((ROOT / "samples/m43_orchestration_test.json").read_text())
_, parent = api("POST", f"/projects/{p['id']}/workflows", {"name": "WF_M43_PARENT", "spec": spec})
results, errors = [], []
def check(label, cond):
    results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + label, flush=True)

with sync_playwright() as pw:
    b = pw.chromium.launch(); pg = b.new_page(viewport={"width": 1912, "height": 927}); pg.set_default_timeout(10000)
    pg.on("pageerror", lambda e: errors.append(str(e))); pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
    pg.on("dialog", lambda d: d.accept())
    pg.goto(BASE); pg.fill("input[type=email]", email); pg.fill("input[type=password]", s.PW); pg.click("button:has-text('Log in') >> nth=-1"); time.sleep(1)
    pg.goto(f"{BASE}/#/workflow/{parent['id']}"); pg.wait_for_selector(".wf-node"); time.sleep(.8)
    check("palette icons are 30 px", pg.locator(".wf-pal .wf-icon svg").first.bounding_box()["width"] == 30)
    check("19 distinct palette icons", len(set(pg.eval_on_selector_all(".wf-pal .wf-icon path", "els => els.map(e => e.getAttribute('d'))"))) == 19)
    pg.screenshot(path=f"{SHOTS}/m43_designer.png")
    pg.click(".type-call_workflow .box")
    check("header icon is 26 px", pg.locator("[data-role=properties-panel] .phead .wf-icon svg").bounding_box()["width"] == 26)
    api("POST", f"/workflows/{child['id']}/publish", {})       # published AFTER the page was opened
    pg.click("[data-action=choose-workflow]"); pg.wait_for_selector("[data-picker-folder]")
    check("selector shows the project folders", pg.locator("[data-picker-folder]").count() == 2)
    pg.click(f"[data-picker-folder='{fin['id']}']"); pg.click(f"[data-picker-folder='{daily['id']}']")
    check("workflow published after opening the page is listed", pg.locator(f"[data-picker-row='{child['id']}']").count() == 1)
    pg.click(f"[data-picker-row='{child['id']}']"); pg.wait_for_selector("[data-role=picker-version] option[value='1']", state="attached")
    pg.screenshot(path=f"{SHOTS}/m43_picker.png")
    box = pg.locator("[data-role=modal]").bounding_box()
    check("dialog fits the viewport", box["y"] >= 0 and box["y"] + box["height"] <= 927 and box["x"] + box["width"] <= 1912)
    pg.click("[data-action=picker-select]")
    check("selection shown with its folder", "Daily Processing" in pg.inner_text("[data-role=call-target]"))
    pg.click("[data-action=save]"); time.sleep(.8); pg.reload(); pg.wait_for_selector(".wf-node"); time.sleep(.5); pg.click(".type-call_workflow .box")
    check("selection survives save and reload", "Customer_Load" in pg.inner_text("[data-role=call-target]"))
    pg.click("[data-action=run]"); pg.wait_for_selector("[data-role=child-runs]", timeout=20000)
    pg.wait_for_selector(".wf-run-head .badge.succeeded", timeout=30000)
    check("parent run succeeds in the designer", True)
    pg.click("[data-tab=workflow]"); pg.fill("[data-role=parameters] [data-decl=default] >> nth=1", "30"); pg.click("[data-action=run]")
    pg.wait_for_selector("[data-role=child-runs]", timeout=20000); time.sleep(1)
    run_url = f"{BASE}/#/project/{p['id']}/runs"
    pg.goto(run_url); pg.wait_for_selector("[data-role=workflow-runs] table")
    check("Run history shows the open run", any(x in pg.inner_text("[data-role=workflow-runs] tbody") for x in ("Running", "Waiting")))
    rid = api("GET", f"/workflow-runs?workflow_id={parent['id']}")[1][0]["id"]
    pg.click(f"[data-workflow-run='{rid}']"); pg.wait_for_selector("[data-action=cancel-run]")
    check("linked run opens with a Stop button", pg.inner_text("[data-action=cancel-run]").strip() == "Stop")
    pg.screenshot(path=f"{SHOTS}/m43_running.png")
    pg.click("[data-action=cancel-run]")
    pg.wait_for_selector(".wf-run-head .badge.stopped", timeout=30000)
    check("run ends Stopped and Stop disappears", pg.locator("[data-action=cancel-run]").count() == 0)
    pg.goto(run_url); pg.wait_for_selector("[data-role=workflow-runs] table")
    check("Run history shows Stopped and Succeeded", all(x in pg.inner_text("[data-role=workflow-runs] tbody") for x in ("Stopped", "Succeeded")))
    pg.reload(); pg.wait_for_selector("[data-role=workflow-runs] table")
    check("status survives a refresh", "Stopped" in pg.inner_text("[data-role=workflow-runs] tbody"))
    check("no sideways overflow", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    pg.screenshot(path=f"{SHOTS}/m43_history.png")
    b.close()
check(f"no browser errors {errors[:3]}", not errors)
print(f"{sum(results)}/{len(results)} passed"); raise SystemExit(0 if all(results) else 1)
