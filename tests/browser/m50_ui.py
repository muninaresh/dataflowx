"""M50 designer in a real browser. The API is a stand-in that uses the real engine; no database or FastAPI needed.
Run from the repository root: python3 tests/browser/m50_ui.py"""
import functools, http.server, json, sys, threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from engine.mapplet_store import analyze_definition, preview_definition  # noqa: E402

defn = json.loads((ROOT / "samples/m50_mapplet_customer_test.json").read_text())["mapplets"]["MP_Customer_Standardization@1"]
saved = []


def api(route):
    url, req = route.request.url, route.request
    if url.endswith("mapplets-preview"):
        d = req.post_data_json
        body = preview_definition(d["definition"], d["node_id"], d["rows"])
    elif url.endswith("mapplets-analyze"):
        body = analyze_definition(req.post_data_json["definition"])
    elif req.method == "PUT":
        saved.append(req.post_data_json["definition"]); body = {"version": 2}
    elif url.endswith("/mapplets/abc"):
        body = {"id": "abc", "project_id": "p1", "name": defn["name"], "description": "", "versions": [{"version": 1, "definition": defn}]}
    elif url.endswith("/functions"):
        body = {"functions": [], "operators": []}
    elif url.endswith("/workspaces"):
        body = [{"id": "w", "name": "Main workspace"}]
    elif "/projects?workspace_id=w" in url:
        body = [{"id": "p1", "name": "Demo project"}]
    elif url.endswith("/projects/p1/mapplets"):
        body = [{"id": "abc", "name": defn["name"], "description": "", "version": 1, "definition": defn, "usage_count": 0, "updated_at": "2026-12-30T10:00:00Z"}]
    elif "permissions" in url or url.endswith("/me"):
        body = {"permissions": ["asset.read", "asset.write"]}
    else:
        body = []
    route.fulfill(json=body)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "frontend")))
threading.Thread(target=server.serve_forever, daemon=True).start()
key = (ROOT / "frontend/js/api.js").read_text().split('const KEY = "')[1].split('"')[0]
with sync_playwright() as p:
    page = p.chromium.launch().new_page(viewport={"width": 1500, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/api/**", api)
    page.add_init_script(f"sessionStorage.setItem('{key}', JSON.stringify({{token:'t', orgId:'o', workspaceId:'w'}}))")
    page.goto(f"http://127.0.0.1:{server.server_port}/index.html#/mapplet/abc")
    page.get_by_text("No problems found.").wait_for(timeout=8000)
    assert page.locator('[data-node="out"]').bounding_box()["x"] < 1300
    page.click('[data-action="add-parameter"]')
    assert page.locator('[data-role="parameter"]').count() == 2
    page.click('[data-add="sorter"]')
    assert page.locator('[data-node]').count() == 5
    page.get_by_role("button", name="Delete transformation").click()
    page.locator('[data-edge="exp-flt"]').dispatch_event("click")
    assert page.locator('[data-edge]').count() == 2
    page.locator('[data-out="exp:out"]').click()
    page.locator('[data-in="flt:in"]').click()
    assert page.locator('[data-edge]').count() == 3
    page.click('[data-group="mapplet_output"]')
    assert page.locator('[data-node]').count() == 5
    page.get_by_role("button", name="Delete group").click()
    page.screenshot(path="/tmp/m50_designer.png")
    page.click('[data-action="save"]')
    page.locator('[data-node="exp"]').click()
    page.wait_for_timeout(200)
    page.screenshot(path="/tmp/m50_expr.png")
    shown = page.eval_on_selector_all('[data-role="properties-panel"] select', "els => els.map(e => e.selectedOptions[0]?.textContent)")
    assert "unknown" not in shown and "string" in shown, shown
    page.click('[data-action="zoom-out"]')
    assert page.locator('[data-zoom="0.9"]').count() == 1
    page.get_by_text("Data preview").click()
    page.get_by_label("IN_FIRST_NAME row 1", exact=True).fill("  asha ")
    page.click('[data-action="preview"]')
    page.get_by_role("cell", name="Asha", exact=True).first.wait_for(timeout=5000)
    page.screenshot(path="/tmp/m50_preview.png")
    broken = []
    for kind in page.eval_on_selector_all("[data-add]", "els => els.map(e => e.dataset.add)"):
        before = len(errors)
        page.click(f'[data-add="{kind}"]')
        page.wait_for_timeout(120)
        if len(errors) > before or page.locator('[data-role="properties-panel"] h3').count() == 0:
            broken.append((kind, errors[before:]))
        else:
            page.get_by_role("button", name="Delete transformation").first.click()
    assert not broken, broken
    page.wait_for_timeout(500)
    page.screenshot(path="/tmp/m50_designer.png")
    # the management page, starting as a fresh login does: no workspace chosen yet
    fresh = page.context.browser.new_page()
    fresh.on("pageerror", lambda e: errors.append(str(e)))
    fresh.route("**/api/**", api)
    fresh.add_init_script(f"sessionStorage.setItem('{key}', JSON.stringify({{token:'t', orgId:'o'}}))")
    fresh.goto(f"http://127.0.0.1:{server.server_port}/index.html#/mapplets")
    fresh.get_by_role("cell", name=defn["name"]).wait_for(timeout=8000)
    fresh.get_by_role("button", name="New Mapplet").click()
    assert fresh.locator("textarea").count() == 0
    fresh.get_by_label("Name").fill("MP_New")
    fresh.get_by_role("button", name="Create and design").wait_for(timeout=3000)
    fresh.screenshot(path="/tmp/m50_list.png")
    assert not errors, errors
    assert saved and len(saved[0]["nodes"]) == 2 and len(saved[0]["edges"]) == 3, saved
    print("PASS")
server.shutdown()
