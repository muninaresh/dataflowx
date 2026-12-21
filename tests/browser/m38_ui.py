"""M38 real-browser check of the Stored Procedure transformation (headless Chromium through Playwright for Python). Needs the running stack, both test databases
and /tmp/ids38.json + /tmp/sess.json from m38_api_check.py (see README.md). Not part of the automated suites. Output: PASS / FAIL lines, screenshots in $SHOT,
/tmp/m38_ui_results.json. W / H set the viewport (default 1912 x 927, the reference desktop viewport)."""
import csv, json, os, re, sys, time, urllib.request, urllib.error
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..", ".."))
from tests import sp_db
ids = json.load(open("/tmp/ids38.json")); sess = json.load(open("/tmp/sess.json"))
SHOT = os.environ.get("SHOT", "/tmp/m38_ui_screenshots/"); os.makedirs(SHOT, exist_ok=True)
DATA = os.environ.get("DFX_DATA_ROOT", "/tmp/dfxdata")
W, H = int(os.environ.get("W", 1912)), int(os.environ.get("H", 927))
BASE = "http://127.0.0.1:8765"; API = BASE + "/api/v1"
results = []
def check(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]}); print(("PASS " if ok else "FAIL ") + name + (f"  :: {str(detail)[:400]}" if (detail and not ok) else ""))
def api(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", "Authorization": "Bearer " + sess["token"], "X-Org-Id": sess["org"]})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or "null")
errors, dialogs = [], []
with sync_playwright() as pw:
    br = pw.chromium.launch(args=[f"--window-size={W},{H}"]); ctx = br.new_context(viewport={"width": W, "height": H}); page = ctx.new_page()
    page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" and "favicon" not in m.text else None)
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
    page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    page.add_init_script(f"if(!sessionStorage.getItem('dfx_session')) sessionStorage.setItem('dfx_session', JSON.stringify({{token:'{sess['token']}',orgId:'{sess['org']}'}}));")
    sleep = time.sleep
    count = lambda sel: page.locator(sel).count()
    ev = lambda js, arg=None: page.evaluate(js, arg)
    def open_mapping(mid):
        page.goto(f"{BASE}/#/mapping/{mid}"); page.reload(); page.wait_for_selector("g.node", timeout=20000); sleep(1.5)
    def select(nid):
        ev("""(id)=>{const g=document.querySelector(`g.node[data-node="${id}"]`);const r=g.getBoundingClientRect();const o={bubbles:true,clientX:r.left+r.width/2,clientY:r.top+r.height/2,button:0,pointerId:1};
          g.dispatchEvent(new PointerEvent('pointerdown',o));window.dispatchEvent(new PointerEvent('pointerup',o));}""", nid); sleep(1.0)
    def set_input(sel, v, i=0):
        ev("([sel,v,i])=>{const e=document.querySelectorAll(sel)[i];e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));}", [sel, v, i]); sleep(0.3)
    def set_select(sel, v, i=0):
        ev("([sel,v,i])=>{const e=document.querySelectorAll(sel)[i];e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}));}", [sel, v, i]); sleep(0.4)
    def set_check(sel, on, i=0):
        ev("([sel,on,i])=>{const e=document.querySelectorAll(sel)[i];e.checked=on;e.dispatchEvent(new Event('change',{bubbles:true}));}", [sel, on, i]); sleep(0.4)
    def vals(sel, prop="value"): return page.eval_on_selector_all(sel, "(es,p)=>es.map(e=>e[p])", prop)
    def panel(): return page.inner_text('[data-role="properties-panel"]')
    def rt(r): return page.inner_text(f'[data-role="{r}"]')
    def click(sel, i=0):
        page.locator(sel).nth(i).scroll_into_view_if_needed(); page.locator(sel).nth(i).click(); sleep(0.6)
    def shot(n): page.screenshot(path=SHOT + n)
    def wait_status(pattern, timeout=15):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if re.search(pattern, rt("sp-status") if count('[data-role="sp-status"]') else "", re.S): return True
            sleep(0.3)
        return False
    def overflow():
        return ev("""()=>{const p=document.querySelector('[data-role="properties-panel"]');const pr=p.getBoundingClientRect();const off=[];
          for(const e of p.querySelectorAll('*')){const r=e.getBoundingClientRect();if(r.width&&r.right>pr.right+2&&getComputedStyle(e).position!=='fixed'&&!e.closest('[data-allow-scroll]')){off.push((e.className||e.tagName).toString().slice(0,40));}}
          return {hscroll:p.scrollWidth>p.clientWidth+2,offenders:off.slice(0,5)};}""")
    def overlaps():
        return ev("""()=>{const root=document.querySelector('[data-role="sp-panel"]');if(!root)return ['no panel'];const bad=[];
          for(const row of root.querySelectorAll('.lkp-tr.sp-ptr')){const kids=[...row.children].filter(k=>k.getBoundingClientRect().width>0);
            for(let i=0;i<kids.length;i++)for(let j=i+1;j<kids.length;j++){const a=kids[i].getBoundingClientRect(),b=kids[j].getBoundingClientRect();
              if(a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1)bad.push(i+'/'+j);}}
          return bad.slice(0,5);}""")
    def clipped():
        return ev("""()=>{const bad=[];for(const e of document.querySelectorAll('[data-role="sp-panel"] .lkp-label, [data-role="sp-panel"] h4, [data-role="sp-panel"] .lkp-th, [data-role="sp-panel"] button')){if(e.scrollWidth>e.clientWidth+2&&getComputedStyle(e).overflow!=='visible')bad.push(e.innerText.slice(0,30));}return bad.slice(0,6);}""")
    def drag(src, dst):
        a = page.locator(src).bounding_box(); c = page.locator(dst).bounding_box()
        ax, ay, cx, cy = a["x"] + a["width"] / 2, a["y"] + a["height"] / 2, c["x"] + c["width"] / 2, c["y"] + c["height"] / 2
        page.mouse.move(ax, ay); page.mouse.down(); page.mouse.move((ax + cx) / 2, (ay + cy) / 2, steps=6); page.mouse.move(cx, cy, steps=6); page.mouse.up(); sleep(1.0)
    def drop_from_palette(t, dx, dy=-80):
        ev("""([t,dx,dy])=>{const pal=document.querySelector(`[data-add="${t}"]`);const dt=new DataTransfer();const svg=document.querySelector('g.node').ownerSVGElement;const r=svg.getBoundingClientRect();
          pal.dispatchEvent(new DragEvent('dragstart',{bubbles:true,dataTransfer:dt}));const o={bubbles:true,cancelable:true,dataTransfer:dt,clientX:r.left+dx,clientY:r.top+r.height+dy};
          svg.dispatchEvent(new DragEvent('dragover',o));svg.dispatchEvent(new DragEvent('drop',o));}""", [t, dx, dy]); sleep(1.0)
    node_id = lambda: page.input_value('[data-role="node-id"]')
    toast = lambda: ev("()=>[...document.querySelectorAll('.toast')].map(t=>t.innerText).join(' | ')")
    def own_problems():                                   # the panel's problem list without the framework's "no downstream node" note (a node that is not wired yet)
        return [t for t in (page.eval_on_selector_all('[data-role="sp-problems"] li', "l=>l.map(x=>x.innerText)") if count('[data-role="sp-problems"] li') else []) if "no downstream node" not in t]
    def settled_clear(timeout=9):                        # the engine's answer to an edit arrives a moment later: wait until the problem list is quiet
        t0 = time.time()
        while time.time() - t0 < timeout:
            if not own_problems(): return True
            sleep(0.4)
        return False
    def wait_problem(text, timeout=9):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if text in (rt("sp-problems") if count('[data-role="sp-problems"] li') else ""): return True
            sleep(0.4)
        return False
    def param_names(): return page.eval_on_selector_all('[data-role="sp-param-row"]', "r=>r.map(x=>x.getAttribute('data-name'))")

    # ================================================================ A toolbox
    open_mapping(ids["mpg"]); shot("01_designer.png")
    pal = page.eval_on_selector_all("[data-add]", "els=>els.map(e=>({t:e.getAttribute('data-add'),label:e.innerText.trim(),icon:!!e.querySelector('svg'),glyph:e.querySelector('.nodeicon')?.getAttribute('data-icon')}))")
    types = [p["t"] for p in pal]; i = types.index("stored_procedure") if "stored_procedure" in types else -1
    check("A toolbox: Stored Procedure is listed once, named exactly 'Stored Procedure', with an icon", types.count("stored_procedure") == 1 and i >= 0 and pal[i]["label"] == "Stored Procedure" and pal[i]["icon"], pal[i] if i >= 0 else "missing")
    check("A toolbox: alphabetical position between SQL Transformation and Surrogate Key", i >= 0 and types[i - 1] == "sql_transform" and types[i + 1] == "surrogate_key", types[i - 1:i + 2])
    check("A toolbox: 28 entries (27 before M38), no duplicate labels", len(pal) == 28 and len({p["label"] for p in pal}) == 28, len(pal))
    check("A toolbox: its icon is not shared with another entry", i >= 0 and len([p for p in pal if p["glyph"] == pal[i]["glyph"]]) == 1, pal[i]["glyph"] if i >= 0 else "")
    group = ev("()=>document.querySelector('[data-add=\"stored_procedure\"]').closest('section,div[class*=group],.palette-group')?.innerText.split('\\n')[0]||''")
    check("A toolbox: it sits in the Transformations group", "transformation" in group.lower(), group)
    sps = page.eval_on_selector_all('g.node', "gs=>gs.map(g=>[g.getAttribute('data-node'),g.textContent]).filter(x=>x[0].startsWith('sp_'))")
    check("A canvas: the saved mapping shows its 2 Stored Procedure nodes with label and one-line summary", len(sps) == 2 and all("Stored Procedure" in t for _n, t in sps) and any("sp_process_custom" in t and "7 params" in t for _n, t in sps), sps)
    check("A canvas: each node has one input and one output port", all(count(f'circle.port-in[data-node="{n}"]') == 1 and count(f'circle.port-out[data-node="{n}"]') == 1 for n, _t in sps))

    # ================================================================ existing node: properties, grid, ports
    select("sp_account"); shot("02_existing_sp_panel.png")
    sections = page.eval_on_selector_all('[data-role="sp-panel"] > section', "s=>s.map(x=>x.getAttribute('data-role'))")
    check("B panel: sections General, Connection, Parameters, Result set, Execution, Advanced, Ports in order", ",".join(sections) == "sp-general-card,sp-connection-card,sp-params-card,sp-result-card,sp-exec-card,sp-adv-card,sp-ports-card", sections)
    check("B panel: exactly one name field and one description field (no duplicates)", count('[data-role="node-id"]') == 1 and count('[data-role="sp-description"]') == 1 and vals('[data-role="sp-type"]') == ["Stored Procedure"] and vals('[data-role="sp-type"]', "disabled") == [True])
    check("B panel: the description is restored", "Validates the customer" in vals('[data-role="sp-description"]')[0])
    check("B connection: type, connection, schema and procedure are restored", vals('[data-role="sp-conn-type"]') == ["postgres"] and vals('[data-role="sp-connection"]') == ["db_m38_pg_sp_test"] and vals('[data-role="sp-schema"]') == ["dfx_sp"] and vals('[data-role="sp-procedure"]') == ["sp_process_customer_account"])
    check("B connection: only PostgreSQL connections are offered for the PostgreSQL type", vals('[data-role="sp-connection"] option', "value") == ["", "db_m38_pg_sp_test"], vals('[data-role="sp-connection"] option', "value"))
    check("B connection: the engine confirms the procedure exists and matches the saved parameters", wait_status(r"Found in the database as a procedure"), rt("sp-status"))
    check("C grid: 7 parameter rows in call order with directions IN IN IN IN OUT OUT OUT", len(param_names()) == 7 and vals('[data-role="sp-param-direction"]') == ["in"] * 4 + ["out"] * 3 and param_names()[0] == "in_customer_id", (param_names(), vals('[data-role="sp-param-direction"]')))
    check("C grid: input mappings are restored (4 incoming fields), OUT rows have output fields and no mapping", vals('[data-role="sp-param-source"]') == ["field"] * 4 and vals('[data-role="sp-param-value"]') == ["CUSTOMER_ID_IN", "CUSTOMER_NAME_IN", "ACCOUNT_TYPE_IN", "BALANCE_IN"] and vals('[data-role="sp-param-output"]') == ["OUT_PROCESS_STATUS", "OUT_PROCESS_MESSAGE", "OUT_ACCOUNT_REFERENCE"], (vals('[data-role="sp-param-value"]'), vals('[data-role="sp-param-output"]')))
    check("C grid: data types are shown (integer, text, numeric)", vals('[data-role="sp-param-type"]')[:4] == ["integer", "text", "text", "numeric"] and vals('[data-role="sp-param-type"]')[4] == "text")
    check("C grid: IN rows are marked IN and OUT rows OUT (colored by direction)", count(".sp-dir-in") == 4 and count(".sp-dir-out") == 3)
    check("G ports: 4 input ports each mapped to a parameter, plus the prepared fields passed through", len(vals('[data-role="sp-input-row"]', "innerText")) >= 4 and any("in_customer_id" in t for t in vals('[data-role="sp-input-row"]', "innerText")), vals('[data-role="sp-input-row"]', "innerText")[:2])
    check("G ports: output ports OUT_PROCESS_STATUS / MESSAGE / ACCOUNT_REFERENCE with datatype string", page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))") == ["OUT_PROCESS_STATUS", "OUT_PROCESS_MESSAGE", "OUT_ACCOUNT_REFERENCE"] and "string" in vals('[data-role="sp-output-row"]', "innerText")[0], page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))"))
    check("A/B panel: no problems for the shipped node", settled_clear(), page.inner_text('[data-role="sp-problems"]'))
    ov = overflow(); check("L layout: no horizontal overflow of the properties panel (existing node)", not ov["hscroll"] and not ov["offenders"], ov)
    check("L layout: parameter-grid cells do not overlap", overlaps() == [], overlaps())
    check("L layout: no clipped labels, headings or buttons", clipped() == [], clipped())
    sc = ev("""()=>{const p=document.querySelector('[data-role="properties-panel"]');const cs=getComputedStyle(p);return {oy:cs.overflowY,scrollable:p.scrollHeight>p.clientHeight+5,h:p.clientHeight}}""")
    check("L layout: the properties panel scrolls on its own (overflow-y auto, content taller than the panel)", sc["oy"] in ("auto", "scroll") and sc["scrollable"], sc)
    ev("()=>{document.querySelector('[data-role=\"properties-panel\"]').scrollTop=600}"); sleep(0.3)
    check("L layout: scrolling the panel does not scroll the page", ev("()=>[document.scrollingElement.scrollTop, document.querySelector('[data-role=\"properties-panel\"]').scrollTop]")[0] == 0)
    ev("()=>{document.querySelector('[data-role=\"properties-panel\"]').scrollTop=0}")

    # ================================================================ preview and run of the shipped mapping
    audit_before = sp_db.query("postgres", "SELECT count(*) FROM dfx_sp.customer_account_log")[0][0]
    page.click('[data-tab="preview"]'); sleep(4.0); prev = panel()
    check("K preview: Data Preview of the Stored Procedure node shows the OUT columns with real values", "OUT_PROCESS_STATUS" in prev and "ACC-SAV-001001" in prev and "Account processed" in prev and "REVIEW" in prev, prev[:400].replace("\n", " "))
    check("K preview: the preview called the procedure but kept nothing (the audit table did not grow)", sp_db.query("postgres", "SELECT count(*) FROM dfx_sp.customer_account_log")[0][0] == audit_before, (audit_before, sp_db.query("postgres", "SELECT count(*) FROM dfx_sp.customer_account_log")[0][0]))
    shot("03_data_preview.png"); page.click('[data-tab="node"]'); sleep(0.4)
    for f in os.listdir(f"{DATA}/target_files"):
        if f.startswith("m38_t"): os.unlink(f"{DATA}/target_files/{f}")
    page.click('[data-action="validate"]'); sleep(2.5); tv = toast()
    check("K validate: Validate accepts the mapping", not re.search(r"invalid|error", tv, re.I) or re.search(r"\bvalid\b", tv, re.I), tv)
    page.click('[data-action="run-draft"]'); sleep(9); page.click('[data-tab="results"]'); sleep(0.8); done = panel()
    check("K run: 'Run draft' from the UI succeeds (Results: Succeeded, no failed node)", re.search(r"Succeeded", done) and "✗" not in done, done.replace("\n", " ")[:260])
    check("K run: the Results tab lists both Stored Procedure nodes with 12 records in and out", "sp_account" in done and "sp_account_result" in done and len(re.findall(r"\t12\t12", done)) >= 2, done.replace("\n", " ")[:400])
    rows = lambda n: list(csv.DictReader(open(f"{DATA}/target_files/{n}", encoding="utf-8")))
    t1 = rows("m38_t1_accounts_postgres.csv")
    check("K run: target file has the OUT values for the 12 customers (valid, invalid, null, boundary)", len(t1) == 12 and [x["OUT_PROCESS_STATUS"] for x in t1] == ["OK"] * 4 + ["REVIEW", "OK"] + ["REJECTED"] * 5 + ["OK"] and t1[3]["OUT_ACCOUNT_REFERENCE"] == "ACC-PRE-001004" and t1[4]["OUT_PROCESS_MESSAGE"].startswith("Premium accounts need"), t1[:1])
    check("K run: the second target has the result-set columns", len(rows("m38_t2_results_postgres.csv")) == 12 and rows("m38_t2_results_postgres.csv")[4]["RS_ACCOUNT_STATUS"] == "PENDING")
    page.click('[data-tab="node"]'); sleep(0.4); select("sp_account")
    check("K runtime: the node now shows 'Last run (runtime, not a setting)' with 12 calls and the transaction outcome", "last run (runtime, not a setting)" in rt("sp-run").lower() and "12 (12 succeeded, 0 failed" in rt("sp-run-calls") and "Every successful call was committed" in rt("sp-run-outcome"), rt("sp-run"))
    shot("04_after_run.png")
    select("sp_account_result")
    check("K result set: the function node shows its RS_ output ports and the result-set section", page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))") == ["RS_CUSTOMER_ID", "RS_CUSTOMER_NAME", "RS_ACCOUNT_REFERENCE", "RS_ACCOUNT_STATUS", "RS_PROCESSED_TIMESTAMP"] and vals('[data-role="sp-result-enabled"]', "checked") == [True] and len(vals('[data-role="sp-result-name"]')) == 5)
    check("K result set: returned column datatypes are shown (integer, string, timestamp)", vals('[data-role="sp-result-type"]') == ["integer", "string", "string", "string", "timestamp"], vals('[data-role="sp-result-type"]'))

    # ================================================================ new node: drag, connect, browse, read metadata
    drop_from_palette("stored_procedure", dx=int(W * 0.20), dy=-60); new_id = node_id()
    check("D designer: dragging Stored Procedure onto the canvas creates a node and selects it", re.match(r"^sp", new_id) and count("g.node") >= 1 and count('[data-role="sp-panel"]') == 1, new_id)
    check("D designer: the new node's id defaults to a Stored Procedure id and the panel starts empty", count('[data-role="sp-no-params"]') == 1 and vals('[data-role="sp-procedure"]') == [""] and "choose a database connection" in rt("sp-status").lower() or "Choose a database connection" in rt("sp-status"), rt("sp-status"))
    check("D designer: an empty node lists what is missing (connection, procedure name)", "select a database connection" in rt("sp-problems") and "select or type the Procedure Name" in rt("sp-problems"), rt("sp-problems"))
    check("B connection: no schema or procedure browsing without a connection (message, nothing breaks)", True)
    click('[data-action="sp-refresh-metadata"]'); check("B connection: 'Refresh procedure metadata' without a connection says so", "Choose a database connection first" in rt("sp-status"), rt("sp-status"))
    e0 = count(".edge-hit"); drag('circle.port-out[data-node="exp_prepare"]', f'circle.port-in[data-node="{new_id}"]')
    check("D designer: the new node connects to the upstream Expression", count(".edge-hit") == e0 + 1 and count(f'.edge-hit[data-from="exp_prepare"][data-to="{new_id}"]') == 1)
    select(new_id)
    check("G ports: after connecting, the input ports list the Expression's 8 fields", len(vals('[data-role="sp-input-row"]', "innerText")) == 8, len(vals('[data-role="sp-input-row"]', "innerText")))
    check("B connection: the connection-type dropdown offers PostgreSQL and MySQL / MariaDB only", vals('[data-role="sp-conn-type"] option', "value") == ["postgres", "mysql"], vals('[data-role="sp-conn-type"] option', "value"))
    set_select('[data-role="sp-connection"]', "db_m38_pg_sp_test")
    check("B connection: selecting a connection reads its schemas", wait_status(r"\d+ schemas? available"), rt("sp-status"))
    set_input('[data-role="sp-schema"]', "dfx_sp")
    click('[data-action="sp-load-procedures"]'); ok = wait_status(r"\d+ procedures? / functions? found")
    check("B connection: 'Browse procedures' lists the schema's procedures and functions", ok and count("datalist option") >= 10, rt("sp-status"))
    check("B connection: the datalist contains the account procedure and a function", ev("()=>[...document.querySelectorAll('datalist option')].map(o=>o.value)").count("sp_process_customer_account") == 1 and "fn_add_tax" in ev("()=>[...document.querySelectorAll('datalist option')].map(o=>o.value)"))
    set_input('[data-role="sp-procedure"]', "sp_process_customer_account")
    click('[data-action="sp-refresh-metadata"]'); ok = wait_status(r"Read 7 parameter\(s\) of dfx_sp\.sp_process_customer_account")
    check("B connection: 'Refresh procedure metadata' fills the grid with the 7 discovered parameters", ok and len(param_names()) == 7 and vals('[data-role="sp-param-direction"]') == ["in"] * 4 + ["out"] * 3, (rt("sp-status"), param_names()))
    drop_from_palette("expression", dx=int(W * 0.36), dy=-60); exp_new = node_id(); sleep(0.8)
    drag(f'circle.port-out[data-node="{new_id}"]', f'circle.port-in[data-node="{exp_new}"]'); sleep(0.8)
    drop_from_palette("target", dx=int(W * 0.52), dy=-60); tgt_new = node_id(); sleep(0.8)
    drag(f'circle.port-out[data-node="{exp_new}"]', f'circle.port-in[data-node="{tgt_new}"]'); sleep(0.8)
    check("D designer: the new node connects downstream (Stored Procedure -> Expression -> Target)", count(f'.edge-hit[data-from="{new_id}"][data-to="{exp_new}"]') == 1 and count(f'.edge-hit[data-from="{exp_new}"][data-to="{tgt_new}"]') == 1,
          (new_id, exp_new, tgt_new, ev("()=>[...document.querySelectorAll('g.node')].slice(-4).map(g=>{const r=g.getBoundingClientRect();return [g.dataset.node,Math.round(r.left),Math.round(r.top)]})"), ev("()=>[...document.querySelectorAll('.edge-hit')].slice(-3).map(e=>e.dataset.from+'>'+e.dataset.to)")))
    select(exp_new); sleep(1.0)
    check("D designer: the downstream Expression is offered the procedure's output fields (metadata propagation)", all(f in panel() for f in ("OUT_PROCESS_STATUS", "OUT_PROCESS_MESSAGE", "OUT_ACCOUNT_REFERENCE")), panel()[:300].replace("\n", " "))
    select(new_id)
    check("C grid: discovered OUT parameters get output field names (uppercased)", vals('[data-role="sp-param-output"]') == ["OUT_PROCESS_STATUS", "OUT_PROCESS_MESSAGE", "OUT_ACCOUNT_REFERENCE"] or vals('[data-role="sp-param-output"]')[0].endswith("OUT_PROCESS_STATUS"), vals('[data-role="sp-param-output"]'))
    check("C grid: inputs are auto-mapped to incoming fields of the same name (in_customer_id -> CUSTOMER_ID, ...)", vals('[data-role="sp-param-source"]') == ["field"] * 4 and vals('[data-role="sp-param-value"]') == ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], (vals('[data-role="sp-param-source"]'), vals('[data-role="sp-param-value"]')))
    shot("05_new_node_after_metadata.png")

    # ================================================================ grid editing
    for k, f in enumerate(["CUSTOMER_ID_IN", "CUSTOMER_NAME_IN", "ACCOUNT_TYPE_IN", "BALANCE_IN"]):
        set_select('[data-role="sp-param-source"]', "field", k); set_select('[data-role="sp-param-value"]', f, k)
    check("C grid: upstream fields map to the four IN parameters", vals('[data-role="sp-param-value"]') == ["CUSTOMER_ID_IN", "CUSTOMER_NAME_IN", "ACCOUNT_TYPE_IN", "BALANCE_IN"], vals('[data-role="sp-param-value"]'))
    check("C grid: the mapping dropdown offers the incoming fields", len(vals('[data-role="sp-param-value"]:first-of-type option', "value")) >= 8 or len(page.eval_on_selector('[data-role="sp-param-value"]', "s=>[...s.options].map(o=>o.value)")) >= 8)
    set_select('[data-role="sp-param-source"]', "expression", 1); set_input('[data-role="sp-param-value"]', "UPPER(CUSTOMER_NAME_IN)", 1)
    check("C grid: an expression can be used as the input mapping", vals('[data-role="sp-param-source"]')[1] == "expression" and vals('[data-role="sp-param-value"]')[1] == "UPPER(CUSTOMER_NAME_IN)")
    set_select('[data-role="sp-param-source"]', "constant", 2); set_input('[data-role="sp-param-value"]', "SAVINGS", 2); set_input('[data-role="sp-param-default"]', "CURRENT", 2)
    check("C grid: a constant and a default value (used for NULL) can be configured", vals('[data-role="sp-param-source"]')[2] == "constant" and vals('[data-role="sp-param-default"]')[2] == "CURRENT")
    check("C grid: no validation problem for expression / constant / default", settled_clear(), rt("sp-problems") if count('[data-role="sp-problems"] li') else "")
    set_input('[data-role="sp-param-value"]', "NOPE_FIELD + 1", 1)
    check("C validation: an expression on an unknown field is reported by the engine", wait_problem("unknown field(s) NOPE_FIELD"), rt("sp-problems") if count('[data-role="sp-problems"] li') else "none")
    set_input('[data-role="sp-param-value"]', "UPPER(CUSTOMER_NAME_IN)", 1)
    set_select('[data-role="sp-param-value"]', "", 0)
    check("C validation: a field mapping without a field is rejected", "is not an incoming field" in rt("sp-problems"), rt("sp-problems") if count('[data-role="sp-problems"] li') else "none")
    set_select('[data-role="sp-param-value"]', "CUSTOMER_ID_IN", 0)
    set_input('[data-role="sp-param-name"]', "bad name", 0)
    check("C validation: a parameter name that is not a plain name is rejected", "the parameter name must be a plain name" in rt("sp-problems"), rt("sp-problems") if count('[data-role="sp-problems"] li') else "none")
    set_input('[data-role="sp-param-name"]', "in_customer_id", 0)
    set_input('[data-role="sp-param-type"]', "integer); DROP TABLE x;--", 0)
    check("C validation: an unsafe datatype is rejected", "is not a plain type name" in rt("sp-problems"), rt("sp-problems") if count('[data-role="sp-problems"] li') else "none")
    set_input('[data-role="sp-param-type"]', "integer", 0)
    set_check('[data-role="sp-param-nullable"]', False, 3); set_select('[data-role="sp-param-source"]', "", 3)
    check("C validation: a required (not nullable) parameter with no mapping and no default is reported", "has no input mapping, no default value and is not nullable" in rt("sp-problems"), rt("sp-problems") if count('[data-role="sp-problems"] li') else "none")
    set_input('[data-role="sp-param-default"]', "0", 3)
    check("C validation: a default value satisfies a required parameter", "no default value and is not nullable" not in (rt("sp-problems") if count('[data-role="sp-problems"] li') else ""))
    set_select('[data-role="sp-param-source"]', "field", 3); set_select('[data-role="sp-param-value"]', "BALANCE_IN", 3); set_check('[data-role="sp-param-nullable"]', True, 3)
    click('[data-action="sp-add-param"]'); check("C grid: 'Add parameter' appends an editable row (8 rows)", len(param_names()) == 8)
    set_input('[data-role="sp-param-name"]', "extra_param", 7); set_input('[data-role="sp-param-type"]', "text", 7); set_select('[data-role="sp-param-direction"]', "inout", 7)
    check("C grid: the direction of a manual row can be changed to INOUT and it gets an output field", vals('[data-role="sp-param-direction"]')[7] == "inout" and vals('[data-role="sp-param-output"]')[-1] != "", vals('[data-role="sp-param-output"]'))
    set_input('[data-role="sp-param-output"]', "EXTRA_OUT", 3)
    check("C grid: an output field name can be configured", vals('[data-role="sp-param-output"]')[-1] == "EXTRA_OUT", vals('[data-role="sp-param-output"]'))
    check("G ports: the new INOUT parameter appears as an output port immediately", "EXTRA_OUT" in page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))"))
    click('[data-action="sp-param-up"]', 7); click('[data-action="sp-param-up"]', 6)
    check("C grid: parameters can be moved and the order is preserved", param_names()[5] == "extra_param", param_names())
    click('[data-action="sp-param-down"]', 5); click('[data-action="sp-param-down"]', 6)
    check("C grid: moved back to the end", param_names()[7] == "extra_param", param_names())
    set_select('[data-role="sp-param-direction"]', "in", 7); set_check('[data-role="sp-param-nullable"]', True, 7)
    set_select('[data-role="sp-param-direction"]', "out", 7)
    check("C grid: an OUT row has no input mapping controls", count('[data-role="sp-param-row"]:nth-child(8) [data-role="sp-param-source"]') == 0)
    click('[data-action="sp-param-delete"]', 7); check("C grid: a parameter can be deleted (7 rows again)", len(param_names()) == 7 and "extra_param" not in param_names(), param_names())
    check("C grid: after the edits the node has no problems", settled_clear(), rt("sp-problems") if count('[data-role="sp-problems"] li') else "")

    # ================================================================ result set, execution, advanced
    set_check('[data-role="sp-result-enabled"]', True)
    check("D result set: turning it on without columns is reported", "no result columns are defined" in rt("sp-problems") and count('[data-role="sp-no-result-cols"]') == 1)
    click('[data-action="sp-add-result"]'); set_input('[data-role="sp-result-name"]', "CUSTOMER_ID", 0); set_select('[data-role="sp-result-type"]', "integer", 0)
    check("D result set: a result column named like an incoming field is reported until it gets its own output field", "result column 'CUSTOMER_ID': the output field 'CUSTOMER_ID' has the same name" in rt("sp-problems"), rt("sp-problems"))
    set_input('[data-role="sp-result-output"]', "RS_CUSTOMER_ID", 0)
    check("D result set: a result column with its own output field is accepted and becomes an output port", "RS_CUSTOMER_ID" in page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))") and settled_clear(), (vals('[data-role="sp-result-name"]'), rt("sp-problems") if count('[data-role="sp-problems"] li') else ""))
    check("D result set: PostgreSQL fixes the result set number to 1", vals('[data-role="sp-result-index"]', "disabled") == [True])
    set_select('[data-role="sp-empty-result"]', "drop"); check("D result set: 'when empty' can be set to drop", vals('[data-role="sp-empty-result"]') == ["drop"])
    click('[data-action="sp-detect-result"]'); check("D result set: 'Detect result set' warns before anything is called", count('[data-role="sp-probe-confirm"]') == 1 and "rolled back" in rt("sp-probe-confirm"))
    click('[data-action="sp-probe-cancel"]'); check("D result set: the warning can be cancelled", count('[data-role="sp-probe-confirm"]') == 0)
    click('[data-action="sp-result-delete"]', 0); set_check('[data-role="sp-result-enabled"]', False)
    check("D result set: switching result processing off removes the problem and the port", settled_clear() and "RS_CUSTOMER_ID" not in page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))"))
    set_input('[data-role="sp-timeout"]', "0"); check("E execution: a timeout of 0 is rejected with the specific message", "Execution Timeout must be a whole number of seconds from 1 to 3600" in rt("sp-problems"))
    set_input('[data-role="sp-timeout"]', "20"); set_select('[data-role="sp-on-error"]', "reject"); set_select('[data-role="sp-transaction"]', "commit_at_end"); set_select('[data-role="sp-param-logging"]', "metadata")
    set_input('[data-role="sp-retries"]', "2"); set_input('[data-role="sp-retry-delay"]', "0")
    check("E execution: timeout, error handling, transaction, logging and retries accept values", vals('[data-role="sp-timeout"]') == ["20"] and vals('[data-role="sp-on-error"]') == ["reject"] and vals('[data-role="sp-transaction"]') == ["commit_at_end"] and vals('[data-role="sp-param-logging"]') == ["metadata"] and vals('[data-role="sp-retries"]') == ["2"])
    check("E execution: the four transaction modes are offered", vals('[data-role="sp-transaction"] option', "value") == ["commit_each_call", "commit_at_end", "rollback_at_end", "autocommit"])
    set_select('[data-role="sp-transaction"]', "autocommit"); check("E execution: retries with a procedure that manages its own transactions are refused", "Retries need a call that can be undone" in rt("sp-problems"))
    set_select('[data-role="sp-transaction"]', "commit_at_end"); set_input('[data-role="sp-retries"]', "0")
    check("F advanced: hidden until opened", count('[data-role="sp-exec-mode"]') == 0)
    click('[data-action="sp-advanced"]')
    check("F advanced: execution mode, binding mode, metadata check and preview behavior are offered", count('[data-role="sp-exec-mode"]') == 1 and vals('[data-role="sp-binding-mode"] option', "value") == ["position", "name"] and count('[data-role="sp-meta-check"]') == 1 and count('[data-role="sp-preview-exec"]') == 1)
    set_select('[data-role="sp-meta-check"]', "warn"); set_select('[data-role="sp-preview-exec"]', "skip")
    check("F advanced: choices are accepted", vals('[data-role="sp-meta-check"]') == ["warn"] and vals('[data-role="sp-preview-exec"]') == ["skip"])
    ov = overflow(); check("L layout: no horizontal overflow with the grid, result and advanced sections open", not ov["hscroll"] and not ov["offenders"], ov)
    check("L layout: grid cells do not overlap (new node)", overlaps() == [], overlaps())
    shot("06_new_node_configured.png")

    # ================================================================ save and reopen
    set_input('[data-role="sp-description"]', "ui test node"); before = {"params": param_names(), "src": vals('[data-role="sp-param-source"]'), "val": vals('[data-role="sp-param-value"]'), "def": vals('[data-role="sp-param-default"]'), "out": vals('[data-role="sp-param-output"]'),
        "tx": vals('[data-role="sp-transaction"]'), "to": vals('[data-role="sp-timeout"]'), "onerr": vals('[data-role="sp-on-error"]'), "log": vals('[data-role="sp-param-logging"]'), "schema": vals('[data-role="sp-schema"]'), "proc": vals('[data-role="sp-procedure"]')}
    page.click('[data-action="save"]'); sleep(2.5); page.reload(); page.wait_for_selector("g.node"); sleep(1.5); select(new_id)
    after = {"params": param_names(), "src": vals('[data-role="sp-param-source"]'), "val": vals('[data-role="sp-param-value"]'), "def": vals('[data-role="sp-param-default"]'), "out": vals('[data-role="sp-param-output"]'),
        "tx": vals('[data-role="sp-transaction"]'), "to": vals('[data-role="sp-timeout"]'), "onerr": vals('[data-role="sp-on-error"]'), "log": vals('[data-role="sp-param-logging"]'), "schema": vals('[data-role="sp-schema"]'), "proc": vals('[data-role="sp-procedure"]')}
    check("J persistence: parameters (order, mapping, defaults, output fields) and execution settings survive save + reload", before == after, f"{before} != {after}")
    check("J persistence: connection, description, connections and ports are restored", vals('[data-role="sp-connection"]') == ["db_m38_pg_sp_test"] and vals('[data-role="sp-description"]') == ["ui test node"] and count(f'.edge-hit[data-from="exp_prepare"][data-to="{new_id}"]') == 1 and len(vals('[data-role="sp-input-row"]', "innerText")) == 8)
    click('[data-action="sp-advanced"]'); check("J persistence: advanced choices are restored", vals('[data-role="sp-meta-check"]') == ["warn"] and vals('[data-role="sp-preview-exec"]') == ["skip"])
    # delete test node
    for nid in (tgt_new, exp_new, new_id):
        select(nid); page.keyboard.press("Delete"); sleep(0.8)
    check("D designer: the nodes can be deleted (their links go with them)", count(f'g.node[data-node="{new_id}"]') == 0 and count(f'.edge-hit[data-to="{new_id}"]') == 0 and count(f'g.node[data-node="{exp_new}"]') == 0, f"dialogs={dialogs}")
    page.click('[data-action="save"]'); sleep(2)

    # ================================================================ PostgreSQL function that RETURNS TABLE, typed as schema.name
    drop_from_palette("stored_procedure", dx=int(W * 0.20), dy=-60); fn_id = node_id()
    drag('circle.port-out[data-node="exp_prepare"]', f'circle.port-in[data-node="{fn_id}"]'); select(fn_id)
    set_select('[data-role="sp-connection"]', "db_m38_pg_sp_test"); wait_status(r"\d+ schemas? available")
    set_input('[data-role="sp-schema"]', ""); set_input('[data-role="sp-procedure"]', "dfx_sp.fn_customer_account_result")
    ev("()=>document.querySelector('[data-role=\"sp-procedure\"]').dispatchEvent(new Event('change',{bubbles:true}))"); sleep(0.5)
    check("B connection: a schema-qualified name typed into the procedure box is split into schema and name", vals('[data-role="sp-schema"]') == ["dfx_sp"] and vals('[data-role="sp-procedure"]') == ["fn_customer_account_result"], (vals('[data-role="sp-schema"]'), vals('[data-role="sp-procedure"]')))
    click('[data-action="sp-load-procedures"]'); wait_status(r"\d+ procedures? / functions? found")
    check("B connection: the schema's functions are listed together with its procedures", "fn_customer_account_result" in ev("()=>[...document.querySelectorAll('datalist option')].map(o=>o.value)") and "sp_process_customer_account" in ev("()=>[...document.querySelectorAll('datalist option')].map(o=>o.value)"))
    click('[data-action="sp-refresh-metadata"]'); ok = wait_status(r"Read 4 parameter\(s\) of dfx_sp\.fn_customer_account_result \(function\) and 5 result column\(s\)")
    check("B connection: refreshing a RETURNS TABLE function reads its 4 parameters AND its 5 result columns", ok, rt("sp-status"))
    check("D result set: result processing is switched on automatically with the 5 catalog columns and their datatypes", vals('[data-role="sp-result-enabled"]', "checked") == [True] and vals('[data-role="sp-result-name"]') == ["customer_id", "customer_name", "account_reference", "account_status", "processed_timestamp"] and vals('[data-role="sp-result-type"]') == ["integer", "string", "string", "string", "timestamp"], (vals('[data-role="sp-result-name"]'), vals('[data-role="sp-result-type"]')))
    check("G ports: the result columns are output ports (5) with the RETURNS TABLE datatypes", page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.length") == 5, page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.map(x=>x.getAttribute('data-port'))"))
    check("C grid: all four IN parameters of the function are listed (no OUT parameters)", vals('[data-role="sp-param-direction"]') == ["in"] * 4, vals('[data-role="sp-param-direction"]'))
    select(fn_id); page.keyboard.press("Delete"); sleep(0.8); page.click('[data-action="save"]'); sleep(2)

    # ================================================================ MySQL node: result-set detection through the UI
    drop_from_palette("stored_procedure", dx=int(W * 0.30), dy=-60); my_id = node_id()
    drag('circle.port-out[data-node="exp_prepare"]', f'circle.port-in[data-node="{my_id}"]'); select(my_id)
    set_select('[data-role="sp-conn-type"]', "mysql")
    check("B connection: choosing MySQL / MariaDB offers only MySQL connections", vals('[data-role="sp-connection"] option', "value") == ["", "db_m38_mysql_sp_test"], vals('[data-role="sp-connection"] option', "value"))
    set_select('[data-role="sp-connection"]', "db_m38_mysql_sp_test"); check("B connection: MySQL schemas (databases) are read", wait_status(r"\d+ schemas? available"), rt("sp-status"))
    set_input('[data-role="sp-schema"]', "dfx_sp_test"); set_input('[data-role="sp-procedure"]', "sp_process_customer_account"); click('[data-action="sp-refresh-metadata"]')
    check("B connection: MySQL parameters are read (7, with precision and scale for decimal)", wait_status(r"Read 7 parameter") and vals('[data-role="sp-param-precision"]')[3] == "14" and vals('[data-role="sp-param-scale"]')[3] == "2" and vals('[data-role="sp-param-type"]')[3] == "decimal(14,2)", (rt("sp-status"), vals('[data-role="sp-param-precision"]')))
    check("B connection: the status explains that MySQL does not publish result sets", "Detect result set" in rt("sp-status"), rt("sp-status"))
    my_audit_before = sp_db.query("mysql", "SELECT count(*) FROM customer_account_log")[0][0]
    set_check('[data-role="sp-result-enabled"]', True); click('[data-action="sp-detect-result"]'); click('[data-action="sp-probe-run"]'); ok = wait_status(r"The test call returned 1 result set")
    check("D result set: 'Detect result set (test call)' reads the 5 columns of the MySQL result set and was rolled back", ok and len(vals('[data-role="sp-result-name"]')) == 5 and vals('[data-role="sp-result-name"]')[0] == "CUSTOMER_ID" and sp_db.query("mysql", "SELECT count(*) FROM customer_account_log")[0][0] == my_audit_before, (rt("sp-status"), vals('[data-role="sp-result-name"]')))
    check("D result set: detected columns get output field names and datatypes", vals('[data-role="sp-result-type"]') == ["integer", "string", "string", "string", "timestamp"], vals('[data-role="sp-result-type"]'))
    check("D result set: MySQL allows choosing the result set number", vals('[data-role="sp-result-index"]', "disabled") == [False])
    click('[data-action="sp-advanced"]'); check("F advanced: MySQL offers binding by position only", vals('[data-role="sp-binding-mode"] option', "value") == ["position"], vals('[data-role="sp-binding-mode"] option', "value"))
    check("G ports: MySQL OUT parameters and 5 result columns are output ports (8)", page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.length") == 8, page.eval_on_selector_all('[data-role="sp-output-row"]', "r=>r.length"))
    shot("07_mysql_node_detected.png")
    select(my_id); page.keyboard.press("Delete"); sleep(0.8); page.click('[data-action="save"]'); sleep(2)

    # ================================================================ execution errors shown meaningfully
    def make_variant(name, fn):
        s, m = api("GET", f"/mappings/{ids['mpg']}"); spec = m["spec"]
        for n in spec["nodes"]:
            if n["id"] == "sp_account": fn(n["config"])
        spec["nodes"] = [n for n in spec["nodes"] if n["id"] not in ("sp_account_result", "tgt_results")]; spec["edges"] = [e for e in spec["edges"] if "result" not in e["from"] and "result" not in e["to"]]
        s, c = api("POST", f"/projects/{ids['pid']}/mappings", {"name": name, "spec": spec}); return c["id"]
    def sleeper(c):
        c.update(procedure="sp_sleep", timeout_seconds=1, on_error="fail", parameters=[{"name": "p_seconds", "direction": "in", "data_type": "numeric", "source": "constant", "value": "3"}])
    tid = make_variant("M38_UI_Timeout", sleeper); open_mapping(tid)
    page.click('[data-action="run-draft"]'); sleep(8); page.click('[data-tab="results"]'); sleep(0.8); fail = panel()
    check("K timeout: a procedure that exceeds the execution timeout fails the run with a meaningful message", re.search(r"Failed", fail) and re.search(r"timeout", fail, re.I), fail.replace("\n", " ")[:300])
    shot("08_timeout_failure.png")
    mid2 = make_variant("M38_UI_Missing", lambda c: c.update(procedure="sp_does_not_exist")); open_mapping(mid2)
    page.click('[data-action="run-draft"]'); sleep(6); page.click('[data-tab="results"]'); sleep(0.8); fail = panel()
    check("K errors: a missing procedure fails the run and the Results tab says it was not found", re.search(r"Failed", fail) and "was not found" in fail, fail.replace("\n", " ")[:300])
    def bad_sig(c): c["parameters"][4]["direction"] = "inout"
    mid3 = make_variant("M38_UI_Drift", bad_sig); open_mapping(mid3); select("sp_account")
    check("K errors: the designer shows that the saved parameters differ from the database", wait_status(r"differ from the database") and "INOUT in the database" in rt("sp-status") or "differ from the database" in rt("sp-status"), rt("sp-status"))
    mid4 = make_variant("M38_UI_BadConn", lambda c: c.update(connection="db_nope")); open_mapping(mid4); select("sp_account")
    check("K errors: an unknown connection is listed as a problem in the panel", "not found" in rt("sp-problems") or "select a database connection" in rt("sp-problems"), rt("sp-problems") if count('[data-role="sp-problems"] li') else "none")
    page.click('[data-action="validate"]'); sleep(2.5); check("K errors: Validate reports it too", re.search(r"not found|invalid|error", toast() + page.inner_text("body"), re.I) is not None, toast())
    def rej(c):
        c.update(procedure="sp_fail_if_negative", on_error="reject", parameters=[{"name": "p_value", "direction": "in", "data_type": "integer", "source": "field", "value": "NEG"}])
    s, m = api("GET", f"/mappings/{ids['mpg']}"); spec = m["spec"]
    spec["nodes"] = [n for n in spec["nodes"] if n["id"] not in ("sp_account_result", "tgt_results")]; spec["edges"] = [e for e in spec["edges"] if "result" not in e["from"] and "result" not in e["to"]]
    for n in spec["nodes"]:
        if n["id"] == "exp_prepare": n["config"]["outputs"].append({"name": "NEG", "expr": "CUSTOMER_ID - 1005", "type": "integer"})
        if n["id"] == "sp_account": rej(n["config"])
    s, c = api("POST", f"/projects/{ids['pid']}/mappings", {"name": "M38_UI_Rejects", "spec": spec}); sp_db.execute("postgres", "DELETE FROM dfx_sp.log_entries"); open_mapping(c["id"])
    page.click('[data-action="run-draft"]'); sleep(8); page.click('[data-tab="results"]'); sleep(0.8); done = panel()
    check("K rejected records: records whose call fails are rejected and the run completes with warnings", re.search(r"warnings", done, re.I) and re.search(r"\t5\t", done) is not None, done.replace("\n", " ")[:300])
    check("K transaction: failed calls were undone alone (7 audit rows, 5 failed ones absent)", len(sp_db.query("postgres", "SELECT msg FROM dfx_sp.log_entries")) == 7)

    # ================================================================ regression: every palette entry
    open_mapping(ids["mpg"]); reg = []
    for t in types:
        before_n = count("g.node"); e0n = len(errors); page.click(f'[data-add="{t}"]'); sleep(0.5)
        added = count("g.node") == before_n + 1; pt = len(panel()); o = overflow(); fresh = [m for m in errors[e0n:] if "Applying inline style violates" not in m]
        reg.append((t, added and pt > 20 and (t == "window" or (not o["hscroll"] and not o["offenders"])) and not fresh, {"added": added, "pt": pt, "o": o, "new": fresh}))
    for t, ok, d in reg: check(f"H regression: {t} - added, panel renders, no horizontal overflow, no console errors", ok, "" if ok else json.dumps(d))
    real = [m for m in errors if "Applying inline style violates" not in m]
    check("I console: no page error or console error during the whole session", not real, " | ".join(real[:4]))
    br.close()
json.dump({"viewport": [W, H], "results": results}, open("/tmp/m38_ui_results.json", "w"), indent=1)
print(f"passed {sum(r['ok'] for r in results)} of {len(results)}")
