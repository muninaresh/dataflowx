"""M47 UI run in a real browser against a running server (migration 015, DFX_TASK_POLICY set):
  API=http://127.0.0.1:8000 python3 tests/browser/m47_ui.py [screenshot_dir]"""
import json
import os
import sys
import time
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

BASE = os.environ.get("API", "http://127.0.0.1:8000")
SHOTS = sys.argv[1] if len(sys.argv) > 1 else "/tmp/m47_shots"
os.makedirs(SHOTS, exist_ok=True)
results, problems = [], []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else f"  -> {detail}"), flush=True)


def call(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE + "/api/v1" + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


tag = uuid.uuid4().hex[:6]
email, password = f"ui-{tag}@test.example", "m47-test-password"
reg = call("POST", "/auth/register", {"org_name": f"M47 UI {tag}", "email": email, "display_name": "UI", "password": password})
login = call("POST", "/auth/login", {"email": email, "password": password})
H = {"Authorization": f"Bearer {login['access_token']}", "X-Org-Id": reg["organization_id"]}
project = call("POST", "/projects", {"workspace_id": reg["workspace_id"], "name": "UI"}, H)["id"]


def wait(fn, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1912, "height": 927})
    page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    # Known since M46: Chromium adds a style attribute while editing in CodeMirror's contenteditable and the CSP refuses it
    # (harmless: the text is unaffected). Only that message is set aside.
    page.on("console", lambda m: m.type == "error" and "Applying inline style violates" not in m.text and problems.append(f"console: {m.text}"))
    page.on("dialog", lambda d: d.accept())
    page.goto(BASE + "/#/login")
    page.locator("input[type=email]").first.fill(email)
    page.locator("input[type=password]").first.fill(password)
    page.locator("[data-action=submit]").click()
    page.wait_for_url("**/#/explore")

    def new_workflow(name, template):
        blank = {"nodes": [{"id": "start", "type": "start", "name": "Start", "config": {}}, {"id": "finish", "type": "end", "name": "End", "config": {}}],
                 "edges": [], "parameters": [], "variables": [], "layout": {"start": {"x": 40, "y": 100}, "finish": {"x": 1000, "y": 100}}}
        w = call("POST", f"/projects/{project}/workflows", {"name": name, "spec": blank}, H)
        page.goto(f"{BASE}/#/workflow/{w['id']}")
        page.locator("[data-role=workflow-canvas]").wait_for()
        return w["id"]

    node = lambda nid: page.locator(f".wf-node[data-node={nid}]")
    prop = lambda name: page.locator(f"[data-node-props] [data-prop={name}]")
    panel = page.locator("[data-role=properties-panel]")

    def overflow():
        return page.evaluate("() => [document.documentElement.scrollWidth - window.innerWidth, ...[...document.querySelectorAll('[data-role=properties-panel], .wf-section, .modal')].map(e => e.scrollWidth - e.clientWidth)].filter(x => x > 1)")

    def connect(a, port, b):
        s = page.locator(f".wf-node[data-node={a}] [data-out-port={port}]").bounding_box()
        t = node(b).bounding_box()
        page.mouse.move(s["x"] + s["width"] / 2, s["y"] + s["height"] / 2)
        page.mouse.down()
        page.mouse.move(t["x"] + 40, t["y"] + t["height"] / 2, steps=8)
        page.mouse.up()

    def select(nid):
        node(nid).click(position={"x": 30, "y": 20})
        if page.locator(f"[data-node-props={nid}]").count() == 0:      # an already selected step keeps the current tab
            page.locator("[data-role=properties-panel] .tabs button", has_text="Properties").click()
        page.locator(f"[data-node-props={nid}]").wait_for()

    wid = new_workflow("UI designer", "blank")
    check("palette lists both components under Activities", page.locator("[data-category=activities] [data-add=shell_task]").is_visible() and page.locator("[data-category=activities] [data-add=python_task]").is_visible())
    page.locator("[data-role=component-search]").fill("python")
    check("palette search finds the Python Task", page.locator("[data-add=python_task]").is_visible() and page.locator("[data-add=start]").count() == 0)
    page.locator("[data-role=component-search]").fill("")

    # ---- drag and drop, move, connect
    canvas = page.locator("[data-role=workflow-canvas]")
    box = canvas.bounding_box()
    page.locator("[data-add=shell_task]").drag_to(canvas, target_position={"x": box["width"] * 0.35, "y": 70})
    page.locator("[data-add=python_task]").drag_to(canvas, target_position={"x": box["width"] * 0.65, "y": 70})
    check("both dropped on the canvas", node("shell_task_1").count() == 1 and node("python_task_1").count() == 1)
    before = node("shell_task_1").bounding_box()
    page.mouse.move(before["x"] + 100, before["y"] + 20)
    page.mouse.down()
    page.mouse.move(before["x"] + 100, before["y"] + 100, steps=6)
    page.mouse.up()
    check("a task can be moved", node("shell_task_1").bounding_box()["y"] - before["y"] > 40)
    connect("start", "out", "shell_task_1")
    connect("shell_task_1", "out", "python_task_1")
    connect("python_task_1", "out", "finish")
    check("connected upstream and downstream", page.locator(".edge-hit").count() == 3, page.locator(".edge-hit").count())

    # ---- shell properties
    select("shell_task_1")
    titles = page.locator("[data-node-props] .wf-section > summary").all_inner_texts()
    check("shell properties are in sections", [t.lower() for t in titles] == ["general", "command configuration", "execution settings", "input and output", "environment variables", "advanced settings"], titles)
    check("first environment is preselected", prop("environment").input_value() == "standard")
    check("required markers are shown", page.locator("[data-node-props] .wf-req").count() >= 4)
    check("required command is reported at once", page.locator("[data-problem=command]").inner_text() != "")
    shell_editor = page.locator("[data-node-props] .cm-content")
    shell_editor.wait_for()
    shell_editor.click()
    page.keyboard.type('echo "from the UI"\npwd')
    check("multiline command editor; message clears", wait(lambda: page.locator("[data-problem=command]").inner_text() == "") and prop("command").input_value().split("\n") == ['echo "from the UI"', "pwd"], prop("command").input_value())
    page.keyboard.press("Backspace")
    page.keyboard.press("Delete")
    check("Backspace / Delete in the editor does not delete the step", node("shell_task_1").count() == 1)
    page.keyboard.type("d")
    prop("timeout_seconds").fill("0")
    check("invalid timeout is reported", "from 1 to 600" in page.locator("[data-problem=timeout_seconds]").inner_text())
    prop("timeout_seconds").fill("30")
    prop("retries").fill("2")
    prop("retry_interval_seconds").fill("1")
    prop("continue_on_error").check()
    prop("working_directory").fill("")
    prop("command_type").select_option("script_file")
    check("script type shows the script path instead of the editor", prop("script_path").is_visible() and page.locator("[data-node-props] .cm-content").count() == 0)
    prop("command_type").select_option("command")
    page.locator("[data-action=add-env]").click()
    page.locator("[data-node-props] [data-role=env] [data-map=name]").fill("APP_MODE")
    page.locator("[data-node-props] [data-role=env] [data-map=value]").fill("ui")
    check("panel scrolls on its own", panel.evaluate("e => e.scrollHeight > e.clientHeight && getComputedStyle(e).overflowY === 'auto'"))
    panel.evaluate("e => e.scrollTop = 0")
    page.screenshot(path=f"{SHOTS}/1_shell_properties.png")
    check("no horizontal overflow (shell)", overflow() == [], overflow())

    # ---- python properties
    select("python_task_1")
    prop("interpreter").wait_for()
    check("interpreter preselected from the environment", prop("interpreter").input_value() == "python3")
    editor = page.locator("[data-node-props] .cm-content")
    editor.wait_for()
    editor.click()
    page.keyboard.type("def f(x):\nreturn x * 2\n")
    code = prop("code").input_value()
    check("Python editor indents after a colon", code.startswith("def f(x):\n  ") and code.split("\n")[1].strip() == "return x * 2", repr(code))
    check("Python syntax highlighting", page.evaluate("() => { const r = document.querySelector('[data-node-props] .wf-code-host').shadowRoot; const spans = [...r.querySelectorAll('.cm-line span[class]')]; return new Set(spans.map(s => getComputedStyle(s).color)).size > 1; }"))
    panel.evaluate("e => e.scrollTop = 0")
    editor.scroll_into_view_if_needed()
    page.screenshot(path=f"{SHOTS}/2_python_editor.png")
    page.keyboard.press("Control+a")
    page.keyboard.insert_text("def (:")
    page.locator("[data-action=validate]").click()
    check("Validate reports the syntax error", wait(lambda: "syntax error" in page.locator("[data-role=errors]").inner_text().lower()))
    page.screenshot(path=f"{SHOTS}/3_validation.png")
    select_tab = lambda name: page.locator("[data-role=properties-panel] .tabs button", has_text=name).click()
    select_tab("Properties")
    select("python_task_1")
    editor.wait_for()
    editor.click()
    page.keyboard.press("Control+a")
    page.keyboard.insert_text("print('ui python')\nresult = {'n': 5}")
    prop("source").select_option("file")
    prop("script_path").fill("double.py")
    check("script file path configuration", prop("script_path").input_value() == "double.py")
    prop("source").select_option("inline")
    prop("arguments").fill("first\nsecond")
    prop("requirements").fill("requests")
    page.locator("[data-action=add-inputs]").click()
    page.locator("[data-node-props] [data-role=inputs] [data-map=name]").fill("v")
    page.locator("[data-node-props] [data-role=inputs] [data-map=expression]").fill("$execution_id")
    select_tab("Workflow")
    page.locator("[data-action=add-variables]").click()
    select_tab("Properties")
    page.locator("[data-action=add-outputs]").click()
    page.locator("[data-node-props] [data-role=outputs] [data-map=variable]").select_option("var1")
    page.locator("[data-node-props] [data-role=outputs] [data-map=from]").fill("result.n")
    prop("timeout_seconds").fill("45")
    prop("retries").fill("1")
    prop("priority").select_option("low")
    check("no horizontal overflow (python)", overflow() == [], overflow())
    page.locator("[data-action=validate]").click()
    check("an unapproved library is a validation error", wait(lambda: "requests" in page.locator("[data-role=errors]").inner_text()))
    select_tab("Properties")
    select("python_task_1")
    prop("requirements").fill("")

    # ---- save, reopen
    page.locator("[data-action=save]").click()
    check("saved", wait(lambda: "unsaved" not in page.locator("[data-role=status]").inner_text()))
    page.reload()
    node("python_task_1").wait_for()
    select("shell_task_1")
    check("shell settings persist", [prop(k).input_value() for k in ("command", "timeout_seconds", "retries")] == ['echo "from the UI"\npwd', "30", "2"] and prop("continue_on_error").is_checked(),
          [prop(k).input_value() for k in ("command", "timeout_seconds", "retries")])
    select("python_task_1")
    check("python settings persist", [prop(k).input_value() for k in ("code", "timeout_seconds", "arguments", "priority")] == ["print('ui python')\nresult = {'n': 5}", "45", "first\nsecond", "low"]
          and page.locator("[data-role=outputs] [data-map=from]").input_value() == "result.n")
    check("connections persist", page.locator(".edge-hit").count() == 3)

    # ---- run from the designer and monitor
    page.locator("[data-action=run]").click()
    tasks = page.locator("[data-role=run-tasks] tbody tr")
    check("both tasks appear with status", wait(lambda: tasks.count() == 2 and page.locator("[data-role=run-tasks] [data-task-status=succeeded]").count() == 2, 30), page.locator("[data-role=run-detail]").inner_text()[:600] if page.locator("[data-role=run-detail]").count() else "no run")
    heads = [h.lower() for h in page.locator("[data-role=run-tasks] th").all_inner_texts()]
    check("monitor columns", all(x in heads for x in ["status", "exit code", "retry", "environment", "started", "ended", "duration", "error", "execution id"]), heads)
    check("canvas shows step status", "completed" in node("python_task_1").text_content())
    page.screenshot(path=f"{SHOTS}/4_run_monitor.png")
    tasks.nth(1).locator("[data-task]").click()
    page.locator("[data-role=task-detail]").wait_for()
    check("details: stdout, stderr, exit code", "ui python" in page.locator("[data-role=stdout]").inner_text() and page.locator("[data-role=stderr]").inner_text() == "(empty)" and page.locator("[data-fact='Exit code']").inner_text() == "0")
    page.screenshot(path=f"{SHOTS}/5_task_details.png")
    page.locator("[data-action=modal-close]").click()

    # ---- delete, unaffected components
    select("python_task_1")
    page.locator("[data-node-props] [data-action=delete]").click()
    check("delete removes the task and its links", node("python_task_1").count() == 0 and page.locator(".edge-hit").count() == 1)
    page.locator("[data-add=wait]").click()
    check("existing components still configure", prop("duration").is_visible())

    # ---- failure, retries, errors and very large output
    spec = json.load(open(os.path.join(os.path.dirname(__file__), "../../samples/m47_shell_python_integration_test.json")))
    n = {x["id"]: x for x in spec["nodes"]}
    n["shell"]["config"].update(command="false", retries=1, retry_interval_seconds=0, continue_on_error=True, outputs=n["shell"]["config"]["outputs"][:2])
    n["python"]["config"].update(code="import sys\nfor i in range(20000): print('line', i, 'x' * 40)\nraise ValueError('broken on purpose')", outputs=[])
    w = call("POST", f"/projects/{project}/workflows", {"name": "UI failing", "spec": spec}, H)
    page.goto(f"{BASE}/#/workflow/{w['id']}")
    node("shell").wait_for()
    page.locator("[data-action=run]").click()
    check("failed run shows attempts and errors", wait(lambda: page.locator("[data-role=run-tasks] tbody tr").count() == 3 and page.locator("[data-role=run-tasks] [data-task-status=failed]").count() == 3, 30))
    check("retry count shown", page.locator("[data-role=run-tasks] tbody tr").nth(1).locator("td").nth(4).inner_text() == "1")
    check("ignored failure is marked on the canvas", wait(lambda: "continued" in node("shell").text_content()))
    started = time.time()
    page.locator("[data-role=run-tasks] tbody tr").nth(2).locator("[data-task]").click()
    page.locator("[data-role=task-detail]").wait_for()
    check("large output opens quickly and is partial", time.time() - started < 5 and len(page.locator("[data-role=stdout]").text_content()) == 100000, time.time() - started)
    check("error details and truncation notice", "ValueError" in page.locator("[data-role=task-error]").inner_text() and page.locator("[data-role=stdout-truncated]").count() == 1 and "broken on purpose" in page.locator("[data-role=stderr]").inner_text())
    page.locator("[data-action=show-all-stdout]").click()
    check("all kept output on request", len(page.locator("[data-role=stdout]").text_content()) > 200000)
    check("output scrolls inside the window", page.locator("[data-role=stdout]").evaluate("e => e.clientHeight <= 260 && e.scrollHeight > e.clientHeight"))
    check("no horizontal overflow (details)", overflow() == [], overflow())
    check("window fits the screen", page.locator("[data-role=modal]").bounding_box()["height"] <= 927)
    page.screenshot(path=f"{SHOTS}/6_failed_details.png")
    page.locator("[data-action=modal-close]").click()

    # ---- Run history (workspace and project)
    for url in (f"{BASE}/#/runs", f"{BASE}/#/project/{project}/runs"):
        page.goto(url)
        card = page.locator("[data-role=task-runs]")
        card.wait_for()
        check(f"Run history lists task executions ({'project' if 'project' in url else 'all'})", card.locator("tbody tr").count() >= 5 and card.locator("th", has_text="Workflow").count() == 1)
        check("no page-level horizontal overflow", page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"))
    page.screenshot(path=f"{SHOTS}/7_run_history.png")
    page.locator("[data-role=task-runs] [data-task]").first.click()
    check("details open from Run history", wait(lambda: page.locator("[data-role=task-detail]").count() == 1))

    page.locator("[data-action=modal-close]").click()

    # ---- sample template through the New menu
    page.goto(f"{BASE}/#/project/{project}/workflows")
    page.locator("[data-action=new]").click()
    page.get_by_text("New workflow", exact=True).click()
    page.locator(".newpanel input").fill("From sample")
    page.locator(".newpanel select").select_option("script_tasks")
    page.locator("[data-action=create-workflow]").click()
    node("validate").wait_for()
    page.locator("[data-action=run]").click()
    check("the M47 sample runs from the designer", wait(lambda: "Succeeded" in page.locator("[data-role=run-detail]").inner_text(), 30), page.locator("[data-role=run-tasks]").count())
    page.screenshot(path=f"{SHOTS}/8_sample_run.png")
    check("no browser errors", not problems, problems[:5])
    browser.close()

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
