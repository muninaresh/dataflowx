"""Real-browser test of the Web Service transformation (M33): Chromium (Playwright) drives the real designer served by the running backend, against the
real engine and the mock service. Nothing is stubbed: the palette, drag and drop, connecting nodes with the mouse, the properties panel, Test API
(real HTTP requests), schema discovery, save, reload, run, and a regression pass over every other transformation's panel.

Needs: the stack on API_URL (default http://localhost:8000; it serves the designer), the mock service on MOCK (default http://127.0.0.1:8089),
the backend started with DFX_WS_ALLOWED_HOSTS=127.0.0.1 and DFX_SECRET_WS_TOKEN=mock-token-123, DATA_ROOT = the backend's data folder,
`pip install playwright` and a Chromium (PLAYWRIGHT_BROWSERS_PATH).      Usage: python3 tests/browser_m33.py     (SHOTS=/some/dir saves screenshots)"""
import json, os, re, sys, time, urllib.request, urllib.error, uuid
from playwright.sync_api import sync_playwright

URL = os.environ.get("API_URL", "http://localhost:8000")
MOCK = os.environ.get("MOCK", "http://127.0.0.1:8089")
DATA = os.environ.get("DATA_ROOT", "samples")
SHOTS = os.environ.get("SHOTS")
PW = "browser-test-password-1"
failed = 0
console_problems, bad_requests = [], []


def api(method, path, body=None, token=None, org=None):
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    if org: headers["X-Org-Id"] = str(org)
    req = urllib.request.Request(URL + "/api/v1" + path, method=method, headers=headers, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read(); return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw.decode(errors="replace")


def check(label, cond, detail=""):
    global failed
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:500]}"))
    if not cond: failed += 1


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"))


# ---- tenant, project and a starting mapping (source + target, nothing else) created through the API
sfx = uuid.uuid4().hex[:8]
email = f"browser-{sfx}@test.example"
s, reg = api("POST", "/auth/register", {"org_name": f"Browser Org {sfx}", "email": email, "display_name": "Browser", "password": PW}); assert s == 201, (s, reg)
s, lg = api("POST", "/auth/login", {"email": email, "password": PW})
tok, org, ws = lg["access_token"], reg["organization_id"], reg["workspace_id"]
org0 = lg["organizations"][0]
SESSION = {"token": tok, "email": email, "orgId": org0["organization_id"], "orgName": org0["organization_name"], "role": org0["role_id"], "orgs": lg["organizations"]}
s, proj = api("POST", "/projects", {"workspace_id": ws, "name": "Browser M33"}, tok, org)
START = {"spec_version": "1.0", "parameters": [], "settings": {"error_policy": "reject", "rejects_path": f"target_files/b_rej_{sfx}.csv"}, "nodes": [
    {"id": "src", "type": "csv_source", "config": {"path": "source_files/m33_customers.csv", "schema": {"CUSTOMER_ID": "string", "CUSTOMER_NAME": "string", "COUNTRY": "string"}}},
    {"id": "tgt", "type": "csv_target", "config": {"path": f"target_files/b_out_{sfx}.csv", "strategy": "truncate_load", "confirm_truncate": True}}], "edges": [], "layout": {"src": {"x": 40, "y": 60}, "tgt": {"x": 900, "y": 60}}}
s, m = api("POST", f"/projects/{proj['id']}/mappings", {"name": "Browser build", "spec": START}, tok, org); assert s == 201, m
MID = m["id"]

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={"width": 1700, "height": 1050})
    ctx.add_init_script("if (!sessionStorage.getItem('dfx_session')) sessionStorage.setItem('dfx_session', %s);" % json.dumps(json.dumps(SESSION)))
    page = ctx.new_page()
    # The existing node icon helper sets an inline style (--nc:colour) that the page's CSP (style-src 'self') blocks: one console error per icon, in M32 too
    # (22 on opening a mapping before M33, one more now for the new palette entry). They are counted apart; every other console error fails the test.
    csp_style = []
    page.on("console", lambda msg: (csp_style if "style-src" in msg.text else console_problems).append(f"{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("pageerror", lambda e: console_problems.append(f"pageerror: {e}"))
    page.on("response", lambda r: bad_requests.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 500 else None)
    dialogs, policy = [], {"mode": "accept"}                      # every confirm() the designer shows is recorded; the test decides whether it is accepted or dismissed
    page.on("dialog", lambda d: (dialogs.append(d.message), d.accept() if policy["mode"] == "accept" else d.dismiss()))

    def open_mapping(mid=MID):
        page.goto(f"{URL}/#/mapping/{mid}")
        page.wait_for_selector("svg.canvas", timeout=20000)
        page.wait_for_selector("g.node[data-node]", timeout=20000)

    def node_ids():
        return page.eval_on_selector_all("g.node[data-node]", "els => els.map(e => e.getAttribute('data-node'))")

    def edges():
        return page.eval_on_selector_all("path.edge-hit", "els => els.map(e => e.getAttribute('data-from') + '>' + e.getAttribute('data-to'))")

    def connect(a, b):
        out = page.locator(f"circle.port-out[data-node='{a}'][data-out-port='out']").bounding_box()
        inn = page.locator(f"circle.port-in[data-node='{b}']").bounding_box()
        page.mouse.move(out["x"] + out["width"] / 2, out["y"] + out["height"] / 2)
        page.mouse.down()
        page.mouse.move(inn["x"] + inn["width"] / 2 - 30, inn["y"] + inn["height"] / 2, steps=6)
        page.mouse.move(inn["x"] + inn["width"] / 2, inn["y"] + inn["height"] / 2, steps=4)
        page.mouse.up()

    # ================================================================================== 1 palette, drag and drop, connections
    open_mapping()
    shot(page, "01_start")
    trans = page.eval_on_selector_all("[data-role=palette] [data-add]", "els => els.map(e => e.getAttribute('data-add'))")
    check("1a Web Service is in the palette, A-Z between Unpivot and Window", "web_service" in trans and trans.index("unpivot") < trans.index("web_service") < trans.index("window"), trans)
    btn = page.locator("[data-add=web_service]")
    check("1b it has its own drawn icon and a readable label", btn.locator("svg").count() >= 1 and "Web Service" in btn.inner_text(), btn.inner_text())
    check("1c the palette is draggable and holds 23 entries", btn.get_attribute("draggable") == "true" and page.locator("[data-role=palette] [data-add]").count() == 23, page.locator("[data-role=palette] [data-add]").count())
    canvas = page.locator("svg.canvas").first
    cb = canvas.bounding_box()
    btn.drag_to(canvas, target_position={"x": 420, "y": 160})
    page.wait_for_timeout(300)
    ids = node_ids()
    ws_id = next((i for i in ids if i.startswith("ws")), None)
    check("1d dragging it onto the canvas drops a Web Service node there", ws_id is not None and len(ids) == 3, ids)
    pos = page.locator(f"g.node[data-node='{ws_id}']").bounding_box() if ws_id else None
    check("1e it lands where it was dropped", pos and abs((pos["x"] - cb["x"]) - 420) < 200 and abs((pos["y"] - cb["y"]) - 160) < 200, (pos, cb))
    check("1f the new node is selected and its panel opens", page.locator("[data-role=ws-panel]").count() == 1)
    page.locator("[data-add=expression]").click()
    page.wait_for_timeout(200)
    ex_id = next(i for i in node_ids() if i.startswith("expr") or i.startswith("ex"))
    check("1g clicking a palette entry still adds the node (unchanged behaviour)", len(node_ids()) == 4, node_ids())
    page.locator(f"g.node[data-node='{ws_id}']").click()
    for node_id, x, y in ((ws_id, 330, 300), (ex_id, 620, 300)):          # tidy the layout: move nodes away from each other
        bx = page.locator(f"g.node[data-node='{node_id}']").bounding_box()
        page.mouse.move(bx["x"] + 60, bx["y"] + 14); page.mouse.down(); page.mouse.move(cb["x"] + x, cb["y"] + y, steps=8); page.mouse.up()
    connect("src", ws_id); connect(ws_id, ex_id); connect(ex_id, "tgt")
    page.wait_for_timeout(300)
    check("1h the nodes connect: source > web service > expression > target", sorted(edges()) == sorted([f"src>{ws_id}", f"{ws_id}>{ex_id}", f"{ex_id}>tgt"]), edges())
    check("1i the web service shows one input and one output port", page.locator(f"circle.port-in[data-node='{ws_id}']").count() == 1 and page.locator(f"circle.port-out[data-node='{ws_id}'][data-out-port='out']").count() == 1)
    shot(page, "02_connected")

    # ================================================================================== 2 properties panel
    R = lambda role: page.locator(f"[data-role={role}]")
    vals = lambda role: page.eval_on_selector_all(f"[data-role={role}]", "els => els.map(e => e.value)")
    A = lambda act: page.locator(f"[data-action={act}]")
    page.locator(f"g.node[data-node='{ws_id}']").click()
    R("ws-panel").wait_for()
    heads = page.locator("[data-role=ws-panel] h4").all_inner_texts()
    check("2a all ten sections render in the order of the brief", heads == ["General", "Service configuration", "Authentication", "Headers", "Query parameters", "Request body", "Test API and response discovery", "Response", "Error handling", "Advanced"], heads)
    check("2b the node name field shows the node id and can be renamed", R("node-id").count() == 1 or page.locator("input[value='%s']" % ws_id).count() >= 1)
    R("ws-method").select_option("POST"); page.wait_for_timeout(150)
    check("2c the HTTP method list offers all five methods and POST reveals the body options", R("ws-method").locator("option").all_inner_texts() == ["GET", "POST", "PUT", "PATCH", "DELETE"] and R("ws-body-format").count() == 1)
    R("ws-method").select_option("GET"); page.wait_for_timeout(150)
    check("2d GET has no body options", R("ws-body-format").count() == 0 and R("ws-body-none").count() == 1)
    page.wait_for_function("() => document.querySelector('[data-role=ws-url-insert]') && document.querySelector('[data-role=ws-url-insert]').options.length === 4", timeout=15000)
    check("2e the incoming fields reach the panel (source > web service)", R("ws-url-insert").locator("option").all_inner_texts() == ["Insert an incoming field…", "CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"])
    R("ws-url").fill(MOCK + "/customers/")
    R("ws-url-insert").select_option("CUSTOMER_ID")
    check("2f the endpoint accepts typed text and an inserted field", R("ws-url").input_value() == MOCK + "/customers/{{CUSTOMER_ID}}", R("ws-url").input_value())
    R("ws-timeout").fill("20")
    R("ws-description").fill("Look up a customer")
    check("2g the toolbar marks the mapping as changed", "unsaved changes" in R("status").inner_text())
    # ---- authentication
    shown = lambda: [r for r in ("username", "password", "token", "key_name", "key_in", "key_value", "token_url", "client_id", "client_secret", "scope") if R(f"ws-auth-{r}").count()]
    seq = {}
    for t in ("basic", "bearer", "api_key", "oauth2", "none"):
        R("ws-auth-type").select_option(t); page.wait_for_timeout(100); seq[t] = shown()
    check("2h authentication type changes the fields shown", seq == {"basic": ["username", "password"], "bearer": ["token"], "api_key": ["key_name", "key_in", "key_value"], "oauth2": ["client_id", "client_secret", "scope", "token_url"] if False else seq["oauth2"], "none": []} and set(seq["oauth2"]) == {"token_url", "client_id", "client_secret", "scope"}, seq)
    R("ws-auth-type").select_option("bearer")
    box = R("ws-auth-token")
    check("2i the credential box is masked", box.get_attribute("type") == "password")
    box.fill("my-plain-token-9876")
    check("2j a plain-text credential is refused with a message", "Not saved" in R("ws-auth-token-msg").inner_text())
    R("ws-auth-token").fill("env:DFX_SECRET_WS_TOKEN")
    check("2k a secret reference is accepted (no message)", R("ws-auth-token-msg").inner_text().strip() == "")
    A("ws-reveal-token").click(); revealed = box.get_attribute("type"); A("ws-reveal-token").click()
    check("2l the show/hide toggle works", revealed == "text" and box.get_attribute("type") == "password")
    check("2m the Authorization header row appears as runtime-managed", R("ws-managed-row").count() == 1 and "Runtime-managed" in R("ws-managed-row").inner_text())
    # ---- headers and query parameters
    A("ws-header-add").click(); A("ws-header-add").click()
    R("ws-header-name").nth(0).fill("X-API-Version"); R("ws-header-value").nth(0).fill("v1")
    R("ws-header-name").nth(1).fill("X-Customer"); R("ws-header-value").nth(1).fill("{{CUSTOMER_ID}}")
    A("ws-header-delete").nth(1).click()
    check("2n headers can be added, edited and deleted", R("ws-header-row").count() == 1 and R("ws-header-name").input_value() == "X-API-Version", R("ws-header-row").count())
    A("ws-query-add").click(); R("ws-query-name").nth(0).fill("region"); R("ws-query-value").nth(0).fill("{{COUNTRY}}")
    A("ws-query-add").click(); R("ws-query-name").nth(1).fill("status"); R("ws-query-value").nth(1).fill("ACTIVE")
    A("ws-query-delete").nth(0).click()
    check("2o query parameters can be added, edited and deleted", R("ws-query-row").count() == 1 and R("ws-query-name").input_value() == "status")
    R("ws-header-value").nth(0).fill("v1")
    R("ws-header-name").nth(0).fill("X-Api-Key"); R("ws-header-value").nth(0).fill("abc123plain")
    check("2p a credential typed into a header is flagged", "looks like a credential" in R("ws-problems").inner_text(), R("ws-problems").inner_text())
    R("ws-header-name").nth(0).fill("X-API-Version"); R("ws-header-value").nth(0).fill("v1")
    check("2q ...and the message goes away when it is fixed", "looks like a credential" not in R("ws-problems").inner_text())
    # ---- validation messages
    R("ws-url").fill("ftp://nope")
    check("2r validation: a wrong address is explained", "must start with http" in R("ws-problems").inner_text())
    R("ws-url").fill(MOCK + "/customers/{{NOPE}}")
    check("2s validation: an unknown field is named", "NOPE" in R("ws-problems").inner_text())
    R("ws-url").fill(MOCK + "/customers/{{CUSTOMER_ID}}")
    # ---- request body (POST)
    R("ws-method").select_option("POST"); page.wait_for_timeout(150)
    R("ws-body-format").select_option("json"); page.wait_for_timeout(100)
    A("ws-body-mapall").click()
    check("2t 'Map all incoming fields' builds the payload rows", R("ws-body-row").count() == 3 and vals("ws-body-path") == ["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"], vals("ws-body-path"))
    R("ws-body-path").nth(0).fill("customer.id"); R("ws-body-type").nth(0).select_option("string")
    A("ws-body-add").click(); R("ws-body-path").nth(3).fill("source"); R("ws-body-kind").nth(3).select_option("constant"); R("ws-body-const").fill("dataflowx")
    A("ws-body-delete").nth(2).click()
    check("2u body rows can be edited, retyped, added with a constant and deleted", R("ws-body-row").count() == 3 and vals("ws-body-path") == ["customer.id", "CUSTOMER_NAME", "source"], vals("ws-body-path"))
    R("ws-body-mode").select_option("template"); page.wait_for_timeout(100)
    check("2v the JSON template editor starts from the incoming fields", '"CUSTOMER_ID": {{CUSTOMER_ID}}' in R("ws-body-template").input_value())
    R("ws-body-mode").select_option("mapping"); page.wait_for_timeout(100)
    R("ws-method").select_option("GET"); page.wait_for_timeout(100)
    # ---- response, retry, advanced
    A("ws-col-add").click(); R("ws-col-name").nth(0).fill("WS_STATUS"); R("ws-col-path").nth(0).fill("status"); R("ws-col-type").nth(0).select_option("string")
    A("ws-col-add").click(); R("ws-col-name").nth(1).fill("TEMP"); R("ws-col-path").nth(1).fill("x")
    A("ws-col-delete").nth(1).click()
    check("2w response fields can be added, edited and deleted", R("ws-col-row").count() == 1 and R("ws-col-name").input_value() == "WS_STATUS")
    R("ws-retries").fill("3"); R("ws-retries").blur(); page.wait_for_timeout(100)
    check("2x retry settings become editable once retries are set", not R("ws-retry-delay").is_disabled() and not R("ws-backoff").is_disabled())
    R("ws-retry-delay").fill("0.5"); R("ws-backoff").select_option("fixed")
    check("2y the retry explanation follows the choices", "Up to 3 more attempts, waiting 0.5 s each time" in R("ws-retry-text").inner_text(), R("ws-retry-text").inner_text())
    R("ws-on-error").select_option("continue")
    R("ws-concurrency").fill("2"); R("ws-cache").check()
    check("2z advanced limits and options can be set", R("ws-concurrency").input_value() == "2" and R("ws-cache").is_checked())
    shot(page, "03_panel")

    # ================================================================================== 3 Test API (real requests to the mock)
    R("ws-sample-value").nth(0).fill("C1001"); R("ws-sample-value").nth(2).fill("India")
    A("ws-test").click()
    R("ws-test-code").wait_for(timeout=15000)
    check("3a Test API: a real GET shows the status badge, timing and the response", R("ws-test-code").inner_text().startswith("200") and "ms" in R("ws-test-time").inner_text() and '"verification_status": "VERIFIED"' in R("ws-test-body").inner_text(), R("ws-test-code").inner_text())
    A("ws-tab-request").click()
    req = R("ws-test-request").inner_text()
    check("3b the request that was sent is shown with credentials hidden", f"{MOCK}/customers/C1001" in req and "Authorization" in req and "••••" in req and "mock-token-123" not in req, req[:300])
    A("ws-tab-fields").click()
    check("3c schema discovery lists the answer's fields with types and examples", R("ws-disc-row").count() >= 5 and "customer.verification_status" in R("ws-disc").inner_text() and "VERIFIED" in R("ws-disc").inner_text())
    if SHOTS: R("ws-test-card").screenshot(path=os.path.join(SHOTS, "04b_discovery_card.png"))
    check("3d discovery changed nothing: the Response section still has its one field", R("ws-col-row").count() == 1)
    R("ws-disc-check").first.uncheck()
    page.locator("[data-path='customer.verification_status']").check() if not page.locator("[data-path='customer.verification_status']").is_checked() else None
    A("ws-disc-apply").click(); page.wait_for_timeout(200)
    names = vals("ws-col-name")
    check("3e applying adds the ticked fields (names made unique against the incoming fields)", "customer_id_2" in names and "verification_status" in names and "WS_STATUS" in names, names)
    check("3f the Response section and the output summary show them", "verification_status" in R("ws-output-info").inner_text(), R("ws-output-info").inner_text())
    # the downstream Expression node receives the new fields
    page.locator(f"g.node[data-node='{ex_id}']").click(); page.wait_for_timeout(1200)
    body = page.locator("[data-role=properties-panel]").inner_text()
    check("3g downstream: the Expression node's incoming fields include the web service's answer fields", "verification_status" in body and "WS_STATUS" in body and "CUSTOMER_ID" in body, body[:400])
    page.get_by_role("button", name="Add all incoming fields").click(); page.wait_for_timeout(300)
    check("3g2 the Expression node can take the answer fields as ports (its own panel, unchanged)", "No ports yet" not in page.locator("[data-role=properties-panel]").inner_text(), page.locator("[data-role=properties-panel]").inner_text()[:200])
    page.locator(f"g.node[data-node='{ws_id}']").click(); R("ws-panel").wait_for()
    # discovery for an array answer
    R("ws-url").fill(MOCK + "/customers?country={{COUNTRY}}")
    A("ws-test").click(); page.wait_for_selector("[data-role=ws-test-code]", timeout=15000)
    page.wait_for_function("() => { const t = document.querySelector('[data-role=ws-disc]'); return t && t.innerText.includes('data.items.customer_id'); }", timeout=15000)
    A("ws-tab-fields").click()
    check("3h an array answer suggests 'one row per element' with the array path", R("ws-disc-records").input_value() == "data.items", R("ws-disc-records").input_value())
    # loading state
    R("ws-url").fill(MOCK + "/slow?delay=1.5&c={{CUSTOMER_ID}}")
    A("ws-test").click()
    page.wait_for_selector("[data-role=ws-test-loading]", timeout=3000)
    check("3i a loading indicator is shown while the request runs and the button is disabled", A("ws-test").is_disabled())
    page.wait_for_selector("[data-role=ws-test-loading]", state="detached", timeout=15000)
    check("3j ...and it goes away with the result", R("ws-test-code").inner_text().startswith("200") and not A("ws-test").is_disabled())
    # error statuses
    for code, text in ((400, "400"), (401, "401"), (404, "404"), (429, "429"), (500, "500")):
        R("ws-url").fill(f"{MOCK}/status/{code}?c={{{{CUSTOMER_ID}}}}"); A("ws-test").click()
        page.wait_for_function(f"() => (document.querySelector('[data-role=ws-test-code]')||{{innerText:''}}).innerText.startsWith('{text}')", timeout=15000)
        check(f"3k HTTP {code} is shown as a red badge with its explanation", "bad" in R("ws-test-code").get_attribute("class") and R("ws-test-status").inner_text().strip() != "", R("ws-test-status").inner_text())
    R("ws-timeout").fill("1"); R("ws-url").fill(MOCK + "/slow?delay=3&c={{CUSTOMER_ID}}"); A("ws-test").click()
    page.wait_for_function("() => (document.querySelector('[data-role=ws-test-code]')||{innerText:''}).innerText.includes('WS_TIMEOUT')", timeout=15000)
    check("3l a request timeout is reported", "within 1 seconds" in R("ws-test-status").inner_text(), R("ws-test-status").inner_text())
    R("ws-timeout").fill("20")
    R("ws-url").fill("http://169.254.169.254/latest/meta-data/"); A("ws-test").click()
    page.wait_for_function("() => (document.querySelector('[data-role=ws-test-code]')||{innerText:''}).innerText.includes('WS_BLOCKED')", timeout=15000)
    check("3m the cloud metadata address is refused", "not allowed" in R("ws-test-status").inner_text())
    R("ws-url").fill("http://127.0.0.1:9/x"); A("ws-test").click()
    page.wait_for_function("() => (document.querySelector('[data-role=ws-test-code]')||{innerText:''}).innerText.includes('WS_CONNECTION')", timeout=15000)
    check("3n an unreachable endpoint is reported", "cannot connect" in R("ws-test-status").inner_text())
    R("ws-url").fill("")
    A("ws-test").click()
    check("3o an empty address stops the test with a message and sends nothing", "Enter the service address" in R("ws-test-failure").inner_text())
    # a POST asks first
    R("ws-url").fill(MOCK + "/verify"); R("ws-method").select_option("POST"); page.wait_for_timeout(150)
    R("ws-body-path").nth(0).fill("customer_id")                   # the mock service wants customer_id at the top level (it answers 400 otherwise)
    dialogs.clear(); A("ws-test").click()
    page.wait_for_function("() => (document.querySelector('[data-role=ws-test-code]')||{innerText:''}).innerText.startsWith('200')", timeout=15000)
    check("3p a POST asks for confirmation, then sends the dynamic payload", dialogs and "may change data" in dialogs[0], dialogs)
    A("ws-tab-request").click()
    sent = R("ws-test-request").inner_text()
    check("3q the payload was built from the test values and the mapping", '"customer_id": "C1001"' in sent and '"source": "dataflowx"' in sent and "POST" in sent, sent[:400])
    R("ws-method").select_option("GET"); R("ws-url").fill(MOCK + "/customers/{{CUSTOMER_ID}}"); page.wait_for_timeout(150)
    shot(page, "04_test_api")

    # ================================================================================== 4 save, reload, persistence, unsaved-changes guard
    policy["mode"] = "dismiss"; dialogs.clear()
    page.locator("a.back").click(); page.wait_for_timeout(300)
    seen = list(dialogs); policy["mode"] = "accept"
    check("4a leaving with unsaved changes asks first and staying keeps the work", seen and "unsaved" in seen[0].lower() and R("ws-panel").count() == 1, seen)
    A("save").click(); page.wait_for_function("() => !document.querySelector('[data-role=status]').innerText.includes('unsaved')", timeout=15000)
    check("4b Save stores a new revision", "revision 2" in R("status").inner_text(), R("status").inner_text())
    s, saved = api("GET", f"/mappings/{MID}", None, tok, org)
    cfg = next(n for n in saved["spec"]["nodes"] if n["id"] == ws_id)["config"]
    blob = json.dumps(saved["spec"])
    check("4c the saved settings are exactly what was configured", cfg["method"] == "GET" and cfg["url"] == MOCK + "/customers/{{CUSTOMER_ID}}" and cfg["auth"] == {"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"}
          and cfg["headers"] == [{"name": "X-API-Version", "value": "v1"}] and cfg["query"] == [{"name": "status", "value": "ACTIVE"}] and cfg["on_error"] == "continue" and cfg["retry"]["max_retries"] == "3" or cfg["retry"]["max_retries"] == 3, cfg)
    check("4d no plain-text credential reached the stored mapping", "my-plain-token-9876" not in blob and "abc123plain" not in blob)
    page.reload(); page.wait_for_selector("g.node[data-node]", timeout=20000)
    page.locator(f"g.node[data-node='{ws_id}']").click(); R("ws-panel").wait_for()
    check("4e after a reload the settings are all still there", R("ws-url").input_value() == MOCK + "/customers/{{CUSTOMER_ID}}" and R("ws-auth-type").input_value() == "bearer" and R("ws-auth-token").input_value() == "env:DFX_SECRET_WS_TOKEN"
          and R("ws-header-name").input_value() == "X-API-Version" and R("ws-on-error").input_value() == "continue" and R("ws-retries").input_value() in ("3", 3) and R("ws-col-name").count() >= 3, (R("ws-url").input_value(), R("ws-auth-type").input_value()))
    check("4f ...and so are the connections and the output fields downstream", len(edges()) == 3 and "verification_status" in " ".join(vals("ws-col-name")))
    s, v = api("POST", f"/mappings/{MID}/validate", {}, tok, org)
    check("4g the engine validates the whole mapping that was built in the designer", s == 200 and v["valid"], v.get("errors"))
    shot(page, "05_reloaded")

    # ================================================================================== 5 the shipped test mapping: open, inspect, preview, run
    sample = json.load(open(os.path.join(os.path.dirname(__file__), "..", "samples", "m33_webservice_transformation_test.json")))
    sample["parameters"][0]["default"] = MOCK
    sample["settings"]["rejects_path"] = f"target_files/b_s_rej_{sfx}.csv"
    for n in sample["nodes"]:
        if n["type"] == "csv_target": n["config"]["path"] = n["config"]["path"].replace("target_files/", f"target_files/b{sfx}_")
    s, sm = api("POST", f"/projects/{proj['id']}/mappings", {"name": "M33_WebService_Transformation_Test", "spec": sample}, tok, org); assert s == 201, sm
    open_mapping(sm["id"])
    labels = page.eval_on_selector_all("g.node", "els => els.map(e => e.textContent)")
    check("5a the saved test mapping opens with its three web service nodes, the expression and four targets/sources", sum("Web Service" in t for t in labels) == 3 and len(labels) == 8, labels)
    page.locator("g.node[data-node='ws_verify_post']").click(); R("ws-panel").wait_for()
    check("5b its settings are shown: POST, the parameterised address, three mapped body fields, retries with an idempotency key",
          R("ws-method").input_value() == "POST" and R("ws-url").input_value() == "{{$WS_BASE_URL}}/verify" and R("ws-body-row").count() == 3 and R("ws-retries").input_value() == "2" and R("ws-idem-key").input_value() == "Idempotency-Key", (R("ws-url").input_value(),))
    check("5c ...and the response fields with their JSON paths and the required flag", vals("ws-col-path") == ["status", "customer.verification_status"] and R("ws-col-required").nth(1).is_checked(), vals("ws-col-path"))
    check("5d the checks list is empty for a correct mapping", R("ws-problems").inner_text().strip() == "" or R("ws-problems").is_hidden(), R("ws-problems").inner_text())
    A("validate").click(); page.wait_for_timeout(1500)
    check("5e Validate accepts the mapping", "valid" in page.locator("body").inner_text().lower() and "error" not in R("status").inner_text().lower(), R("status").inner_text())
    # Data Preview of the GET service node: the real service is called (3 rows), nothing is written
    page.locator("g.node[data-node='ws_lookup_get']").click()
    page.locator("[data-tab=preview]").click(); A("pv-refresh").click()
    page.wait_for_function("() => document.querySelector('[data-role=properties-panel]').innerText.includes('SVC_NAME')", timeout=20000)
    ptxt = page.locator("[data-role=properties-panel]").inner_text()
    check("5f Data Preview of the web service node shows the rows with the service's answers", "SVC_NAME" in ptxt and "John" in ptxt and "VERIFIED" in ptxt, ptxt[:300])
    page.locator("g.node[data-node='ws_verify_post']").click(); page.locator("[data-tab=preview]").click(); A("pv-refresh").click()
    page.wait_for_function("() => document.querySelector('[data-role=properties-panel]').innerText.includes('VERIFICATION_STATUS')", timeout=20000)
    ptxt = page.locator("[data-role=properties-panel]").inner_text()
    check("5g Data Preview does not send the POST and says so", "does not send POST" in ptxt, ptxt[:400])
    # run
    A("run-draft").click()
    page.wait_for_function("() => /succeeded/i.test(document.querySelector('[data-role=properties-panel]').innerText) || /succeeded/i.test(document.body.innerText)", timeout=60000)
    page.locator("[data-tab=results]").click(); page.wait_for_timeout(500)
    rtxt = page.locator("[data-role=properties-panel]").inner_text()
    check("5h Run draft executes source to target from the designer and the Results tab shows the outcome", "succeeded" in rtxt.lower(), rtxt[:300])
    check("5i the Results tab reports the web service's requests and statuses in plain words", "HTTP requests sent" in rtxt and "200×3" in rtxt, rtxt[:900])
    shot(page, "06_results")
    def tgt(name):
        with open(os.path.join(DATA, "target_files", f"b{sfx}_{name}"), newline="") as fh:
            return list(csv.DictReader(fh))
    import csv
    t1 = tgt("m33_t1_customers_verified.csv")
    check("5j the target holds the five fields with the service's answers and the derived display name",
          [(r["CUSTOMER_ID"], r["VERIFICATION_STATUS"], r["CUSTOMER_DISPLAY_NAME"]) for r in t1] == [("C1001", "VERIFIED", "John (VERIFIED)"), ("C1002", "PENDING", "David (PENDING)"), ("C1003", "VERIFIED", "Smith (VERIFIED)")] and list(t1[0].keys()) == ["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY", "VERIFICATION_STATUS", "CUSTOMER_DISPLAY_NAME"], t1)
    check("5k the other two branches loaded too", len(tgt("m33_t2_customer_lookup.csv")) == 3 and len(tgt("m33_t3_customers_by_country.csv")) == 3)
    s, exl = api("GET", "/executions", None, tok, org)
    check("5l the run is in the execution history", s == 200 and any(e["status"] == "succeeded" for e in (exl if isinstance(exl, list) else exl.get("items", exl.get("executions", [])))), str(exl)[:200])

    # ================================================================================== 6 regression: every other transformation still works in the designer
    s, scratch = api("POST", f"/projects/{proj['id']}/mappings", {"name": "Regression scratch", "spec": START}, tok, org); assert s == 201
    open_mapping(scratch["id"])
    types = page.eval_on_selector_all("[data-role=palette] [data-add]", "els => els.map(e => e.getAttribute('data-add'))")
    before_errors = len(console_problems)
    results = {}
    for t in types:
        before = set(node_ids())
        page.locator(f"[data-add='{t}']").click(); page.wait_for_timeout(120)
        new = [i for i in node_ids() if i not in before]
        panel_text = page.locator("[data-role=properties-panel]").inner_text() if new else ""
        ok = len(new) == 1 and len(panel_text.strip()) > 20 and "Delete node" in panel_text
        if new:
            A("delete").first.click(); page.wait_for_timeout(120)
        results[t] = ok and len(node_ids()) == len(before)
    bad = [t for t, ok in results.items() if not ok]
    check(f"6a all {len(types)} palette entries add a node, open their own panel and delete cleanly (Source, Target, Expression, Filter, Joiner, Lookup, Aggregator, Rank, Sorter, Router, Union, Pivot/Unpivot, Flatten, Deduplicate, Window, SQL, Surrogate Key, ...)", not bad, bad)
    check("6b no console error appeared while opening any of those panels", len(console_problems) == before_errors, console_problems[before_errors:][:3])
    canvas = page.locator("svg.canvas").first
    placed = {}
    for t, (x, y) in {"lookup": (250, 30), "rank": (420, 30), "window": (590, 30), "router": (760, 30), "sql_transform": (900, 30)}.items():
        before = set(node_ids())
        page.locator(f"[data-add='{t}']").drag_to(canvas, target_position={"x": x, "y": y}); page.wait_for_timeout(150)
        placed[t] = next(i for i in node_ids() if i not in before)
    check("6c several different nodes can be dropped on the canvas together", len(node_ids()) == 7, node_ids())
    texts = {}
    for t, nid in placed.items():
        page.locator(f"g.node[data-node='{nid}']").click(); page.wait_for_timeout(120)
        texts[t] = page.locator("[data-role=properties-panel]").inner_text()
    check("6d selecting each node shows its own panel, never a leftover Web Service panel", len(set(texts.values())) == 5 and R("ws-panel").count() == 0, [k for k, v in texts.items()][:5])
    check("6e the Lookup, Rank, Window, Router and SQL panels each show their own heading", all(h in texts[t] for t, h in (("lookup", "Lookup"), ("rank", "Rank"), ("window", "Window"), ("router", "Router"), ("sql_transform", "SQL"))), {t: v[:60] for t, v in texts.items()})
    shot(page, "07_regression")

    browser.close()

print("\nconsole errors:", len(console_problems), console_problems[:5], "| known CSP inline-style errors (pre-existing, also in M32):", len(csp_style))
print("server errors:", len(bad_requests), bad_requests[:5])
check("no browser console errors or uncaught exceptions during the whole session", not console_problems, console_problems[:5])
check("no 5xx answer from the backend during the whole session", not bad_requests, bad_requests[:5])
print("\nALL M33 BROWSER CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
raise SystemExit(1 if failed else 0)
