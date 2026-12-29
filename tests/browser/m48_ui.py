"""M48: real-browser walkthrough of File Watcher, Wait for File and File Exists. Needs a running stack (migration 016) and
Playwright with Chromium. DFX_DATA_DIR is the server's data folder as seen from here.

  BASE=http://localhost:8000 DFX_DATA_DIR=samples python3 tests/browser/m48_ui.py [screenshot_dir]"""
import json, os, shutil, sys, tempfile, time, types, uuid
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BASE = os.environ.get("BASE", "http://localhost:8000")
DATA = Path(os.environ.get("DFX_DATA_DIR", ROOT / "samples")).resolve()
WORK = DATA / "source_files/m48_test"
SHOTS = sys.argv[1] if len(sys.argv) > 1 else tempfile.gettempdir()
os.makedirs(SHOTS, exist_ok=True)
s = types.ModuleType("helpers"); s.__file__ = str(ROOT / "tests/api_smoke_workflows.py")
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__); s.BASE = BASE + "/api/v1"
email = f"ui{uuid.uuid4().hex[:6]}@test.example"
_, a = s.call("POST", "/auth/register", {"org_name": "M48 UI " + uuid.uuid4().hex[:6], "email": email, "display_name": "ui", "password": s.PW})
_, lg = s.call("POST", "/auth/login", {"email": email, "password": s.PW})
api = lambda m, p, b=None: s.call(m, p, b, lg["access_token"], a["organization_id"])
_, ws = api("GET", "/workspaces")
_, project = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M48 UI"})

shutil.rmtree(WORK, ignore_errors=True)
for d in ("incoming", "wait", "exists", "combined/incoming", "combined/reference", "combined/optional", "archive"):
    (WORK / d).mkdir(parents=True, exist_ok=True)
for p in [WORK, *WORK.rglob("*")]:
    os.chmod(p, 0o777)


def put(rel, fixture):
    path = WORK / rel
    path.write_bytes((ROOT / "samples/source_files/m48" / fixture).read_bytes())
    os.chmod(path, 0o666)


def create(name, spec):
    st, w = api("POST", f"/projects/{project['id']}/workflows", {"name": name, "spec": spec})
    assert st == 201, w
    return w["id"]


results, errors = [], []


def check(label, cond, detail=""):
    results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  -> {detail}"), flush=True)


# Layout inspection of the properties panel, run inside the page.
LAYOUT = """() => {
  const panel = document.querySelector('[data-role=properties-panel]');
  const shown = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const controls = [...panel.querySelectorAll('input,select,textarea,button')].filter(shown);
  const overlaps = [];
  controls.forEach((x, i) => controls.slice(i + 1).forEach((y) => {
    const a = x.getBoundingClientRect(), b = y.getBoundingClientRect();
    if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlaps.push((x.dataset.prop || x.textContent) + ' / ' + (y.dataset.prop || y.textContent));
  }));
  const clipped = [...panel.querySelectorAll('.flabel,.help,summary,h3,label.check span,button,td')].filter(shown)
    .filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible' || e.getBoundingClientRect().right > panel.getBoundingClientRect().right + 1)
    .map((e) => e.textContent.slice(0, 60));
  const ctx = document.createElement('canvas').getContext('2d');
  const cut = [...panel.querySelectorAll('select')].filter(shown).filter((e) => { const st = getComputedStyle(e); ctx.font = `${st.fontSize} ${st.fontFamily}`;
    return ctx.measureText(e.options[e.selectedIndex]?.text || '').width > e.clientWidth - 18; }).map((e) => e.dataset.prop || e.dataset.output);
  const empty = [...panel.querySelectorAll('select')].filter((e) => !e.options.length || e.selectedIndex < 0).map((e) => e.dataset.prop || e.dataset.output);
  const unlabelled = controls.filter((e) => e.tagName !== 'BUTTON' && !(e.labels && e.labels.length && e.labels[0].textContent.trim()) && !e.getAttribute('aria-label')).map((e) => e.dataset.prop);
  const props = [...panel.querySelectorAll('[data-prop]')].map((e) => e.dataset.prop);
  return { overlaps, clipped, cut, empty, unlabelled, duplicated: props.filter((p, i) => props.indexOf(p) !== i),
    sections: [...panel.querySelectorAll('[data-section]')].map((e) => e.dataset.section),
    sideways: [panel, ...panel.querySelectorAll('.wf-section, .wf-sections')].some((e) => e.scrollWidth > e.clientWidth + 1) || document.documentElement.scrollWidth > window.innerWidth };
}"""

NAMES = {"file_watcher": ("File Watcher", ["General", "Directory", "File matching", "Monitoring", "Event handling", "Output variables", "Live monitoring"]),
         "wait_for_file": ("Wait for File", ["General", "File", "Wait", "File readiness", "Timeout handling", "Output variables"]),
         "file_exists": ("File Exists", ["General", "File", "Validation", "Output variables"])}
BLANK = {"workflow_version": "1.0", "parameters": [], "variables": [{"name": "found_path", "type": "string", "default": ""}],
         "nodes": [{"id": "start", "type": "start", "name": "Start", "config": {}}, {"id": "finish", "type": "end", "name": "End", "config": {}}],
         "edges": [], "layout": {"start": {"x": 40, "y": 200}, "finish": {"x": 900, "y": 200}}}

with sync_playwright() as pw:
    b = pw.chromium.launch(); pg = b.new_page(viewport={"width": 1912, "height": 927}); pg.set_default_timeout(15000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and errors.append(f"{m.text} {m.location.get('url', '')}"))
    pg.on("dialog", lambda d: d.accept())
    pg.goto(BASE); pg.fill("input[type=email]", email); pg.fill("input[type=password]", s.PW); pg.click("button:has-text('Log in') >> nth=-1"); time.sleep(1)

    def open_wf(wid):
        pg.goto(f"{BASE}/#/workflow/{wid}"); pg.reload(); pg.wait_for_selector(".wf-node"); time.sleep(.8)

    nodes = lambda t: pg.locator(f".wf-node.type-{t}")
    prop = lambda k: pg.locator(f"[data-role=properties-panel] [data-prop='{k}']")
    pick = lambda t: (nodes(t).first.locator(".box").click(), pg.get_by_text("Properties", exact=True).first.click(), pg.wait_for_selector("[data-section=General]"))
    saved = lambda wid: api("GET", f"/workflows/{wid}")[1]["spec"]

    def save():
        pg.click("[data-action=save]"); pg.wait_for_function("() => !/unsaved/.test(document.querySelector('[data-role=status]').textContent)"); time.sleep(.4)

    hand = create("M48_UI_PANELS", BLANK)
    open_wf(hand)

    print("== palette")
    cat = pg.locator("[data-role=palette] [data-category=files]")
    check("File Management category", "file management" in cat.inner_text().lower(), cat.inner_text())
    check("it holds exactly the three components", sorted(cat.locator("[data-add]").evaluate_all("els => els.map(e => e.dataset.add)")) == sorted(NAMES))
    for t, (label, _) in NAMES.items():
        item = cat.locator(f"[data-add={t}]")
        item.scroll_into_view_if_needed()
        text = item.inner_text()
        box = item.locator(".wf-icon svg").bounding_box()
        check(f"{label}: name, description and a rendered icon", label in text and len(text) > len(label) + 15 and box["width"] > 20 and item.locator("path").count() > 0, text)
    pg.fill("[data-role=component-search]", "file")
    check("search finds all three", all(pg.locator(f"[data-add={t}]").count() for t in NAMES))
    pg.fill("[data-role=component-search]", "")

    print("== drag and drop, panels and layout")
    canvas = pg.locator("[data-role=workflow-canvas]")
    for i, (t, (label, sections)) in enumerate(NAMES.items()):
        pg.drag_and_drop(f"[data-add={t}]", "[data-role=workflow-canvas]", target_position={"x": 260 + i * 230, "y": 80})
        time.sleep(.5)
        check(f"{label}: drag and drop adds it", nodes(t).count() == 1)
        pick(t); time.sleep(.3)
        check(f"{label}: its own properties panel", pg.locator("[data-role=node-title]").inner_text().strip().lower() == label.lower())
        r = pg.evaluate(LAYOUT)
        check(f"{label}: all sections render", r["sections"] == sections, r["sections"])
        for key, what in (("overlaps", "no overlapping controls"), ("clipped", "no clipped text"), ("cut", "no truncated dropdown values"),
                          ("empty", "no broken dropdowns"), ("unlabelled", "no missing labels"), ("duplicated", "no duplicated fields")):
            check(f"{label}: {what}", not r[key], r[key])
        check(f"{label}: no horizontal overflow", not r["sideways"])
        last = pg.locator("[data-role=properties-panel] [data-section]").last
        last.scroll_into_view_if_needed(); time.sleep(.2)
        lb = last.bounding_box()
        check(f"{label}: vertical scrolling reaches the last section", lb["y"] < 927 and lb["y"] + min(lb["height"], 40) > 0, lb)

    print("== validation")
    pick("file_exists")
    prop("directory").fill("../outside")
    check("an unsafe path is flagged while typing", "without" in pg.inner_text("[data-problem=directory]"))
    pg.click("[data-action=validate]"); time.sleep(1.5)
    body = pg.inner_text("body")
    check("server validation is shown", "file" in body.lower() and ("Enter a file name" in body or "'..'" in body or "not connected" in body.lower() or "traversal" in body.lower()), body[-600:])
    pg.screenshot(path=f"{SHOTS}/m48_validation.png")

    print("== save, reopen, edit, duplicate, delete")
    pick("file_exists"); prop("directory").fill("source_files/m48_test/exists"); prop("file_name").fill("reconciliation.csv"); prop("description").fill("Optional reconciliation file")
    pick("wait_for_file"); prop("directory").fill("source_files/m48_test/wait"); prop("file_name").fill("reference.csv"); prop("timeout_value").fill("2")
    prop("on_timeout").select_option("failure_path"); time.sleep(.5)
    check("Wait for File shows a Timeout output when configured", "Timeout" in pg.locator("[data-role=workflow-canvas]").text_content())
    pg.locator("[data-output=file_path]").select_option("found_path")
    pick("file_watcher"); prop("directory").fill("source_files/m48_test/incoming"); prop("file_name").fill("TRANSACTION_*.csv"); prop("stable_seconds").fill("3")
    canvas_text = pg.locator("[data-role=workflow-canvas]").text_content()
    check("File Exists renders True and False branches", "True" in canvas_text and "False" in canvas_text, canvas_text[:300])
    save(); open_wf(hand)
    pick("file_exists")
    check("File Exists values survive reopening", (prop("directory").input_value(), prop("file_name").input_value(), prop("description").input_value()) == ("source_files/m48_test/exists", "reconciliation.csv", "Optional reconciliation file"))
    pick("wait_for_file")
    check("Wait for File values survive reopening", (prop("file_name").input_value(), prop("timeout_value").input_value(), prop("on_timeout").input_value(), pg.locator("[data-output=file_path]").input_value()) == ("reference.csv", "2", "failure_path", "found_path"))
    pick("file_watcher")
    check("File Watcher values survive reopening", (prop("directory").input_value(), prop("file_name").input_value(), prop("stable_seconds").input_value()) == ("source_files/m48_test/incoming", "TRANSACTION_*.csv", "3"))
    pick("wait_for_file"); prop("file_name").fill("reference_v2.csv"); save()
    check("editing an existing step is saved", next(n for n in saved(hand)["nodes"] if n["type"] == "wait_for_file")["config"]["file_name"] == "reference_v2.csv")
    pg.click("[data-action=duplicate]"); time.sleep(.4)
    check("duplicate", nodes("wait_for_file").count() == 2)
    pg.click("[data-role=properties-panel] [data-action=delete]"); time.sleep(.4)
    check("delete the duplicate", nodes("wait_for_file").count() == 1)
    pick("file_exists"); pg.keyboard.press("Escape"); nodes("file_exists").first.locator(".box").click(); pg.click("[data-role=properties-panel] [data-action=delete]"); time.sleep(.4)
    check("delete a component", nodes("file_exists").count() == 0)
    save()
    check("deletion is saved", not any(n["type"] == "file_exists" for n in saved(hand)["nodes"]))

    print("== property panel screenshots")
    for t in NAMES:
        spec = json.loads((ROOT / f"samples/{ {'file_watcher': 'm48_test_file_watcher', 'wait_for_file': 'm48_test_wait_for_file', 'file_exists': 'm48_test_file_exists'}[t] }.json").read_text())
        wid = create("SHOT_" + t, spec)
        open_wf(wid); pick(t); time.sleep(.5)
        r = pg.evaluate(LAYOUT)
        check(f"{t}: sample configuration lays out cleanly", not any(r[k] for k in ("overlaps", "clipped", "cut", "empty", "unlabelled", "duplicated", "sideways")), r)
        pg.screenshot(path=f"{SHOTS}/m48_panel_{t}.png")
        pg.set_viewport_size({"width": 1912, "height": 2200}); time.sleep(.4)          # a second, taller capture: the whole panel
        handle = pg.locator("[data-role=properties-panel]")
        handle.screenshot(path=f"{SHOTS}/m48_panel_{t}_full.png")
        pg.set_viewport_size({"width": 1912, "height": 927}); time.sleep(.3)

    print("== execution statuses")
    exists_spec = json.loads((ROOT / "samples/m48_test_file_exists.json").read_text())
    wid = create("M48_TEST_FILE_EXISTS", exists_spec)
    open_wf(wid)
    pg.click("[data-action=run]"); pg.wait_for_selector(".wf-run-head .badge.succeeded", timeout=30000); time.sleep(.5)
    text = pg.locator("[data-role=workflow-canvas]").text_content()
    check("File Exists shows completed with its branch", "completed · FALSE" in text or "completed · TRUE" in text, text[:500])
    pg.screenshot(path=f"{SHOTS}/m48_exists_run.png")
    wait_spec = json.loads((ROOT / "samples/m48_test_wait_for_file.json").read_text())
    node = next(n for n in wait_spec["nodes"] if n["type"] == "wait_for_file")
    wid = create("M48_TEST_WAIT_FOR_FILE", wait_spec)
    open_wf(wid)
    pg.click("[data-action=run]")
    pg.wait_for_function("() => /waiting/i.test(document.querySelector('.wf-node.type-wait_for_file').textContent)", timeout=20000)
    check("Wait for File shows waiting", True)
    pg.screenshot(path=f"{SHOTS}/m48_waiting.png")
    cfg = node["config"]
    target = DATA / cfg["directory"] / cfg["file_name"]
    target.parent.mkdir(parents=True, exist_ok=True); os.chmod(target.parent, 0o777)
    target.write_bytes((ROOT / "samples/source_files/m48/reference.csv").read_bytes()); os.chmod(target, 0o666)
    pg.wait_for_selector(".wf-run-head .badge.succeeded", timeout=60000); time.sleep(.5)
    check("Wait for File completes once the file is ready", "completed" in nodes("wait_for_file").first.text_content(), nodes("wait_for_file").first.text_content())

    print("== combined workflow and live monitoring")
    combined = json.loads((ROOT / "samples/m48_test_combined_file_orchestration.json").read_text())
    wid = create("M48_TEST_COMBINED_FILE_ORCHESTRATION", combined)
    open_wf(wid)
    check("combined: all three components on one canvas", all(nodes(t).count() == 1 for t in NAMES))
    pg.click("[data-action=validate]"); time.sleep(1.5)
    check("combined: validates with no errors", pg.locator("ul.errors li.error").count() == 0, pg.locator("ul.errors").all_inner_texts())
    pg.screenshot(path=f"{SHOTS}/m48_combined.png")
    st, r = api("POST", f"/workflows/{wid}/publish", {})
    assert st == 201, r
    open_wf(wid); pick("file_watcher")
    pg.click("[data-action=start-monitoring]"); pg.wait_for_selector("[data-action=stop-monitoring]")
    check("monitoring starts from the panel", "Monitoring" in pg.inner_text("[data-role=watcher-status]"))
    put("combined/optional/reconciliation.csv", "reconciliation.csv")
    put("combined/reference/reference.csv", "reference.csv")
    time.sleep(2)
    put("combined/incoming/TRANSACTION_20261227.csv", "transactions.csv")
    pg.wait_for_selector("[data-watch-run]", timeout=40000)
    check("the detected file is listed with its run", "TRANSACTION_20261227.csv" in pg.inner_text("[data-role=watcher-events]"))
    r = pg.evaluate(LAYOUT)
    check("live monitoring lays out cleanly", not r["sideways"] and not r["clipped"] and not r["overlaps"], r)
    lines = pg.eval_on_selector_all("[data-role=watcher-events] td:nth-child(2)", "els => els.map(e => { const r = document.createRange(); r.selectNodeContents(e); return r.getClientRects().length; })")
    check("event statuses are not broken across lines", lines and all(n == 1 for n in lines), lines)
    pg.screenshot(path=f"{SHOTS}/m48_monitoring.png")
    pg.locator("[data-role=watcher]").screenshot(path=f"{SHOTS}/m48_monitoring_detail.png")
    pg.click("[data-action=stop-monitoring]"); pg.wait_for_selector("[data-action=start-monitoring]")
    check("monitoring stops from the panel", "Stopped" in pg.inner_text("[data-role=watcher-status]"))
    pg.click("[data-watch-run]"); pg.wait_for_selector(".wf-run-head .badge.succeeded", timeout=40000); time.sleep(.8)
    text = pg.locator("[data-role=workflow-canvas]").text_content()
    check("triggered run shows the statuses of the file steps", all("completed" in nodes(t).first.text_content() for t in NAMES), [nodes(t).first.text_content() for t in NAMES])
    pg.screenshot(path=f"{SHOTS}/m48_combined_run.png")
    check("no sideways page overflow", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    b.close()

shutil.rmtree(WORK, ignore_errors=True)
unexpected = [e for e in errors if "favicon.ico" not in e]
check(f"no browser console errors {unexpected[:4]}", not unexpected)
print(f"{sum(results)}/{len(results)} passed"); raise SystemExit(0 if all(results) else 1)
