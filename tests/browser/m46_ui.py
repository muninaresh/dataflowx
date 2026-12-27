"""M46 UI run in a real browser against a running server (real PostgreSQL and MySQL).
  API=http://127.0.0.1:8000 DFX_M46_PG_HOST=127.0.0.1 DFX_M46_MYSQL_HOST=127.0.0.1 python3 tests/browser/m46_ui.py [screenshot_dir]
The server needs DFX_SECRET_M46=m46_password and a throwaway DFX_WORKSPACE_ROOTS (this script creates m46_validation_ui there)."""
import json
import os
import sys
import time
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

BASE = os.environ.get("API", "http://127.0.0.1:8000")
SHOTS = sys.argv[1] if len(sys.argv) > 1 else "/tmp/m46_shots"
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
email, password = f"ui-{tag}@test.example", "m46-test-password"
reg = call("POST", "/auth/register", {"org_name": f"M46 UI {tag}", "email": email, "display_name": "UI", "password": password})
login = call("POST", "/auth/login", {"email": email, "password": password})
H = {"Authorization": f"Bearer {login['access_token']}", "X-Org-Id": reg["organization_id"]}
for kind, env in (("postgres", "PG"), ("mysql", "MYSQL")):
    call("POST", "/connections", {"workspace_id": reg["workspace_id"], "name": f"db_m46_{kind}", "type": kind, "host": os.environ[f"DFX_M46_{env}_HOST"],
                                  "database": "dfx_m46", "user": "dfx_m46", "secret_ref": "env:DFX_SECRET_M46"}, H)


def wait(page, js, timeout=10000):
    """Polls from Python: page.wait_for_function needs eval, which the app's Content-Security-Policy (rightly) forbids."""
    end = time.time() + timeout / 1000
    while time.time() < end:
        if page.evaluate(js):
            return True
        time.sleep(0.1)
    return False


def set_sql(page, text):
    page.locator("[data-role=sql-editor-host] .cm-content").click()
    page.keyboard.press("Control+a")
    page.keyboard.press("Delete")
    page.keyboard.insert_text(text)


def has(page, selector, text, timeout=10000):
    try:
        page.locator(selector, has_text=text).first.wait_for(timeout=timeout)
        return True
    except Exception:
        return False


def ok_dialog(page, value=None):
    page.locator("[data-role=modal]").wait_for()
    if value is not None:
        page.locator("[data-role=dialog-input]").fill(value)
    page.locator("[data-action=dialog-ok]").click()


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1912, "height": 927}, accept_downloads=True)
    page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    page.on("console", lambda m: m.type == "error" and problems.append(f"console: {m.text}"))
    page.goto(BASE + "/#/login")
    page.locator("input[type=email]").first.fill(email)
    page.locator("input[type=password]").first.fill(password)
    page.locator("[data-action=submit]").click()
    page.locator("[data-appnav=sql]").wait_for()

    # ------------------------------------------------------------ SQL Editor, both dialects
    page.locator("[data-appnav=sql]").click()
    page.locator("[data-role=sql-editor-host] .cm-content").wait_for()
    check("SQL Editor opens with the code editor", page.locator(".cm-lineNumbers").count() and page.locator(".cm-foldGutter").count())
    for kind, schema in (("postgres", "public"), ("mysql", "dfx_m46")):
        label = "PostgreSQL" if kind == "postgres" else "MySQL"
        cid = page.locator("[data-role=sql-connection] option", has_text=f"db_m46_{kind}").get_attribute("value")
        page.locator("[data-role=sql-connection]").select_option(cid)
        page.locator("[data-action=connect]").click()
        check(f"{label}: connect", has(page, "[data-role=sql-conn-status]", f"Connected: db_m46_{kind}"))
        set_sql(page, "DROP TABLE IF EXISTS m46_customer_test;\nCREATE TABLE m46_customer_test (customer_id INTEGER PRIMARY KEY, city VARCHAR(50));\n"
                      "INSERT INTO m46_customer_test VALUES (1,'Chennai'),(2,'Tirupati'),(3,'Chennai');")
        page.keyboard.press("Control+Shift+Enter")
        check(f"{label}: DROP asks for confirmation naming the connection", has(page, "[data-role=modal]", f"db_m46_{kind}"))
        ok_dialog(page)
        check(f"{label}: script runs, affected rows shown", has(page, "[data-role=messages]", "Rows affected: 3"), page.locator("[data-role=results-body]").inner_text()[:300])
        set_sql(page, "SELECT * FROM m46_customer_test ORDER BY customer_id;")
        page.keyboard.press("Control+Enter")
        check(f"{label}: Ctrl+Enter shows the grid", has(page, "[data-role=result-summary]", "3 rows fetched"))
        page.locator("[data-role=result-grid] .wb-sort", has_text="city").click()
        check(f"{label}: column sort", wait(page, "document.querySelector('[data-role=result-grid] tbody tr td:nth-child(3)')?.textContent === 'Chennai'"))
        with page.expect_download() as dl:
            page.locator("[data-action=export-csv]").click()
        check(f"{label}: CSV export", "customer_id,city" in open(dl.value.path()).read())
        set_sql(page, "SELECT * FROM m46_nothing_here;")
        page.keyboard.press("Control+Enter")
        check(f"{label}: error shown, editor still usable", has(page, "[data-role=messages]", "Query failed") and page.locator("[data-action=run]").is_enabled())
        set_sql(page, "SELECT sleep(20);" if kind == "mysql" else "SELECT pg_sleep(20);")
        began = time.time()
        page.keyboard.press("Control+Enter")
        page.locator("[data-action=cancel]:not([disabled])").wait_for()
        time.sleep(0.8)
        page.locator("[data-action=cancel]").click()
        page.locator("[data-action=run]:not([disabled])").wait_for(timeout=15000)
        check(f"{label}: cancel stops the query", time.time() - began < 12)

        tree = page.locator("[data-role=db-tree]")
        tree.locator(".wb-node[data-node=dfx_m46]").first.click()
        if kind == "postgres":
            tree.locator(".wb-node[data-node=public]").first.click()
        tree.locator(".wb-node[data-node=Tables]").first.click()
        table = tree.locator(".wb-node[data-node=m46_customer_test]")
        table.wait_for()
        check(f"{label}: explorer lists the table", table.count() == 1)
        table.click(button="right")
        menu = page.locator("[data-role=context-menu]")
        items = menu.inner_text()
        check(f"{label}: table context menu", all(x in items for x in ("View data", "Generate SELECT", "Generate CREATE TABLE", "Truncate", "Drop table")), items)
        menu.locator("button", has_text="View data").click()
        check(f"{label}: View data", has(page, "[data-role=result-summary]", "3 rows fetched"))
        tree.locator(".wb-node[data-node=m46_customer_test]").click(button="right")
        page.locator("[data-role=context-menu] button", has_text="Open structure").click()
        check(f"{label}: structure and definition in Properties", has(page, "[data-role=definition]", "CREATE TABLE"))
        page.locator("[data-action=bottom-history]").click()
        check(f"{label}: history lists statements", has(page, "[data-role=history-list]", "m46_nothing_here"))
        page.locator("[data-action=bottom-results]").click()

    page.locator("[data-action=new-tab]").click()
    set_sql(page, "SEL")
    page.keyboard.press("Control+Space")
    check("autocomplete offers SELECT", has(page, ".cm-tooltip-autocomplete", "SELECT"))
    page.keyboard.press("Escape")
    set_sql(page, "select 1 -- draft")
    check("unsaved tab is marked", page.locator(".wb-tab.on .wb-dirty").count() == 1)
    page.keyboard.press("Control+h")
    check("Ctrl+H opens find and replace", page.locator(".cm-search input[name=replace]").count() == 1)
    page.keyboard.press("Escape")
    page.locator("[data-role=sql-editor-host] .cm-content").click()
    page.keyboard.press("Control+s")
    ok_dialog(page, f"ui script {tag}")
    check("Ctrl+S saves and names the tab", has(page, ".wb-tab.on", f"ui script {tag}") and wait(page, "!document.querySelector('.wb-tab.on .wb-dirty')"))
    set_sql(page, "select 2")
    page.reload()
    page.locator("[data-role=sql-editor-host] .cm-content").wait_for()
    check("drafts survive a browser reload", has(page, "[data-role=sql-editor-host] .cm-content", "select 2"))
    page.locator(".wb-tab.on [data-action=close-tab]").click()
    check("closing an unsaved tab asks first", has(page, "[data-role=modal]", "not saved"))
    ok_dialog(page)

    before = page.locator(".wb-side.left").bounding_box()["width"]
    box = page.locator(".wb-split.x").first.bounding_box()
    page.mouse.move(box["x"] + 2, box["y"] + 200)
    page.mouse.down()
    page.mouse.move(box["x"] + 122, box["y"] + 200)
    page.mouse.up()
    check("panel resize", page.locator(".wb-side.left").bounding_box()["width"] > before + 80)

    def layout(name, ready):
        for w, hgt in ((1912, 927), (1600, 900), (1366, 768), (800, 700)):
            page.set_viewport_size({"width": w, "height": hgt})
            time.sleep(0.3)
            over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            clipped = page.evaluate("""[...document.querySelectorAll('.wb-toolbar .btn, .wb-toolbar select')].filter(e => { const r = e.getBoundingClientRect();
                return r.width && (r.right > innerWidth + 1 || r.bottom > innerHeight); }).map(e => e.textContent.slice(0, 20))""")
            editor_h = page.evaluate(ready)
            check(f"{name} layout {w}x{hgt}: no page overflow, no clipped controls, usable height", over <= 0 and not clipped and editor_h >= 90, (over, clipped, editor_h))
            page.screenshot(path=f"{SHOTS}/{name}_{w}.png")
        page.set_viewport_size({"width": 1912, "height": 927})

    page.locator(".wb-tab").first.locator(".wb-tabname").click()
    page.locator("[data-action=run-script]").click()
    time.sleep(1)
    if page.locator("[data-role=modal]").count():
        ok_dialog(page)
    layout("sql", "document.querySelector('[data-role=sql-editor-host]').getBoundingClientRect().height")

    # ------------------------------------------------------------ File Explorer
    page.locator("[data-appnav=files]").click()
    page.locator("[data-role=file-list]").wait_for()
    folder = f"m46_validation_ui_{tag}"
    page.locator("[data-action=new-folder]").click()
    ok_dialog(page, folder)
    page.locator(f"tr[data-file={folder}]").wait_for()
    check("create folder", True)
    page.locator(f"tr[data-file={folder}] .wb-name").click()
    check("navigate into folder, breadcrumb", has(page, "[data-role=crumbs]", folder) and has(page, "[data-role=file-list]", "This folder is empty"))

    def new_file(name, text):
        page.locator(".wb-tabs [data-role=wb-fixed-tab]").click()
        page.locator("[data-action=new-file]").click()
        ok_dialog(page, name)
        page.locator(".wb-tab.on", has_text=name).wait_for()
        page.locator("[data-role=file-editor-host] .cm-content").click()
        page.keyboard.insert_text(text)
        page.keyboard.press("Control+s")
        return wait(page, "!document.querySelector('.wb-tab.on .wb-dirty')")

    files = {"sample.sql": "select 1;", "sample.py": "print(1)", "sample.json": '{"a":12345678901234567890}', "sample.yaml": "a: 1", "sample.csv": 'id,name\n1,"Rao, A"\n',
             "sample.xml": "<a><b/></a>", "sample.md": "# Title\n\ntext", "sample.txt": "hello"}
    for name, text in files.items():
        check(f"create, edit and save {name}", new_file(name, text))

    def show(name):
        page.locator(".wb-tab .wb-tabname", has_text=name).click()

    show("sample.json")
    page.locator("[data-action=validate]").click()
    check("JSON validation", has(page, "#toasts", "Valid JSON"))
    page.locator("[data-action=format-json]").click()
    check("JSON format keeps large numbers exact", has(page, "[data-role=file-editor-host]", "12345678901234567890"))
    check("unsaved indicator on file tab", page.locator(".wb-tab.on .wb-dirty").count() == 1)
    page.locator(".wb-tab.on [data-action=close-tab]").click()
    check("closing an edited file asks first", has(page, "[data-role=modal]", "unsaved"))
    page.locator("[data-action=dialog-cancel]").click()
    page.locator("[data-action=save]").click()
    show("sample.csv")
    page.locator("[data-action=toggle-preview]").click()
    check("CSV table preview", has(page, "[data-role=csv-table] td", "Rao, A"))
    show("sample.md")
    page.locator("[data-action=toggle-preview]").click()
    check("Markdown preview", has(page, "[data-role=file-preview] h2", "Title"))
    show("sample.py")
    page.locator("[data-role=file-editor-host] .cm-line span[class]").first.wait_for(timeout=10000)
    check("syntax highlighting", page.locator("[data-role=file-editor-host] .cm-line span[class]").count() > 0)

    page.locator(".wb-tabs [data-role=wb-fixed-tab]").click()
    page.locator("tr[data-file='sample.txt']").wait_for()

    def action(file, item):
        page.locator(f"tr[data-file='{file}'] .wb-more").click()
        page.locator("[data-role=context-menu] button", has_text=item).click()

    action("sample.txt", "Rename")
    ok_dialog(page, "renamed.txt")
    check("rename (open tab follows)", has(page, "[data-role=file-list]", "renamed.txt") and has(page, ".wb-tab", "renamed.txt"))
    action("renamed.txt", "Copy to")
    ok_dialog(page, f"{folder}/copied.txt")
    check("copy", has(page, "[data-role=file-list]", "copied.txt"))
    action("copied.txt", "Move to")
    ok_dialog(page, f"moved_{tag}.txt")
    check("move", wait(page, "!document.querySelector(\"tr[data-file='copied.txt']\")"))
    with page.expect_download() as dl:
        action("renamed.txt", "Download")
    check("download", open(dl.value.path()).read() == "hello")
    action("renamed.txt", "Delete")
    ok_dialog(page)
    check("delete with confirmation", wait(page, "!document.querySelector(\"tr[data-file='renamed.txt']\")"))
    with page.expect_file_chooser() as chooser:
        page.locator("[data-action=upload]").click()
    chooser.value.set_files({"name": "uploaded.csv", "mimeType": "text/csv", "buffer": b"a,b\n1,2\n"})
    check("upload", has(page, "[data-role=file-list]", "uploaded.csv"))
    page.locator("[data-action=sort-size]").click()
    sizes = page.locator(".wb-files tbody tr td:nth-child(4)").all_inner_texts()
    check("sort by size", sizes == sorted(sizes, key=lambda s: int(s.split()[0])), sizes)
    page.locator("[data-role=type-filter]").select_option("csv")
    check("type filter", page.locator(".wb-files tbody tr").count() == 2)
    page.locator("[data-role=type-filter]").select_option("")
    page.locator("[data-role=file-search]").fill("uploaded")
    page.locator("[data-role=file-search]").press("Enter")
    check("search", has(page, "[data-role=file-list]", f"{folder}/uploaded.csv"))
    page.locator("[data-role=file-search]").fill("")
    page.locator("[data-role=file-search]").press("Enter")
    page.locator("[data-action=new-file]").click()
    ok_dialog(page, ".env")
    check("secrets file is refused with a message", has(page, "#toasts", "secrets or credentials"))
    show("sample.sql")
    layout("files", "document.querySelector('[data-role=file-editor-host]').getBoundingClientRect().height")

    # existing screens still open
    for nav in ("projects", "connections", "runs", "lineage", "docs", "agent"):
        page.locator(f"[data-appnav={nav}]").click()
        time.sleep(0.7)
        check(f"existing page still opens: {nav}", page.locator("main").inner_text().strip() and "Could not load" not in page.locator("main").inner_text())
    browser.close()

unexpected = [x for x in problems if not any(s in x for s in ("status of 4", "status of 502"))]
check("no script errors and no CSP violations", not unexpected, unexpected[:5])
print(f"\n{sum(results)}/{len(results)} passed; screenshots in {SHOTS}")
sys.exit(0 if all(results) else 1)
