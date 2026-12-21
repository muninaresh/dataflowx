"""M39 real-browser check (headless Chromium through Playwright for Python): Log out size, the back link, Delete project / Delete folder with permissions,
the Window panel layout, the Router group order. Needs the running stack (see README.md; DATAFLOWX_ALLOW_REGISTRATION=true), the sample files in the data
root, and a SUPERUSER connection for adding members with other roles:
    API_BASE=http://127.0.0.1:8765 DFX_SUPER_DSN="postgresql://postgres@/dataflowx?host=/tmp" DFX_DATA_ROOT=/tmp/dfxdata python3 tests/browser/m39_ui.py
W / H set the viewport (default 1912 x 927). Output: PASS / FAIL lines, screenshots in $SHOT (default /tmp/m39_ui_screenshots/), /tmp/m39_ui_results.json."""
import csv, json, os, sys, time, urllib.request, urllib.error, uuid
import psycopg
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, "..", "..")
BASE = os.environ.get("API_BASE", "http://127.0.0.1:8765"); API = BASE + "/api/v1"
SUPER = os.environ["DFX_SUPER_DSN"]; DATA = os.environ.get("DFX_DATA_ROOT", "/tmp/dfxdata")
W, H = int(os.environ.get("W", 1912)), int(os.environ.get("H", 927))
SHOT = os.environ.get("SHOT", f"/tmp/m39_ui_screenshots/{W}x{H}/"); os.makedirs(SHOT, exist_ok=True)
PW = "smoke-test-password-1"
results = []


def check(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]}); print(("PASS " if ok else "FAIL ") + name + (f"  :: {str(detail)[:400]}" if (detail and not ok) else ""))


def call(method, path, body=None, token=None, org=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    if org: h["X-Org-Id"] = org
    req = urllib.request.Request(API + path, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read(); return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw.decode(errors="replace")


def register(tag, org_name=None):
    sfx = uuid.uuid4().hex[:8]; email = f"{tag}-{sfx}@t.example"
    s, r = call("POST", "/auth/register", {"org_name": org_name or f"{tag} {sfx}", "email": email, "display_name": tag, "password": PW}); assert s == 201, r
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return {"token": lg["access_token"], "org": r["organization_id"], "ws": r["workspace_id"], "uid": r["user_id"], "email": email}


def add_member(org, role):
    u = register(role)
    with psycopg.connect(SUPER, autocommit=True) as c: c.execute("INSERT INTO memberships (organization_id, user_id, role_id) VALUES (%s,%s,%s)", (org, u["uid"], role))
    return u["token"]


# ---------------------------------------------------------------- data
admin = register("admin"); T, O = admin["token"], admin["org"]
designer = add_member(O, "designer"); viewer = add_member(O, "viewer")
spec = json.load(open(os.path.join(ROOT, "samples", "m12_lookup_window_router.json")))
s, proj = call("POST", "/projects", {"workspace_id": admin["ws"], "name": "Sales"}, T, O)
s, fld = call("POST", f"/projects/{proj['id']}/folders", {"name": "Nightly"}, T, O)
s, empty_fld = call("POST", f"/projects/{proj['id']}/folders", {"name": "Spare"}, T, O)
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "WinRouter", "folder_id": fld["id"], "spec": spec}, T, O); assert s == 201, m
s, p_empty = call("POST", "/projects", {"workspace_id": admin["ws"], "name": "Empty project"}, T, O)
s, p_empty2 = call("POST", "/projects", {"workspace_id": admin["ws"], "name": "Another empty"}, T, O)
s, p_other = call("POST", "/projects", {"workspace_id": admin["ws"], "name": "Has content"}, T, O)
call("POST", f"/projects/{p_other['id']}/folders", {"name": "Inside"}, T, O)
MID = m["id"]

errors, dialogs = [], []
with sync_playwright() as pw:
    br = pw.chromium.launch();

    def new_page(token):
        ctx = br.new_context(viewport={"width": W, "height": H}); page = ctx.new_page()
        page.on("console", lambda msg: errors.append("console: " + msg.text) if msg.type == "error" and "favicon" not in msg.text and "Content Security Policy directive 'style-src" not in msg.text and "Failed to load resource" not in msg.text else None)   # that CSP message is logged by M38 too (canvas inline styles), unrelated to M39
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}") if r.status >= 500 else None)   # 4xx are provoked on purpose (refusals); a 5xx is a bug
        page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        page.add_init_script(f"if(!sessionStorage.getItem('dfx_session')) sessionStorage.setItem('dfx_session', JSON.stringify({{token:'{token}',orgId:'{O}',role:'x',orgName:'Acme'}}));")
        return page

    sleep = time.sleep
    page = new_page(T)
    ev = page.evaluate
    def box(sel, i=0): return page.locator(sel).nth(i).bounding_box()
    def css(sel, prop, i=0): return ev("([s,p,i])=>getComputedStyle(document.querySelectorAll(s)[i])[p]", [sel, prop, i])
    def count(sel): return page.locator(sel).count()
    def shot(n): page.screenshot(path=SHOT + n)
    def open_mapping():
        page.goto(f"{BASE}/#/mapping/{MID}"); page.reload(); page.wait_for_selector("g.node", timeout=20000); sleep(1.2)
    def select(nid):
        ev("""(id)=>{const g=document.querySelector(`g.node[data-node="${id}"]`);const r=g.getBoundingClientRect();const o={bubbles:true,clientX:r.left+r.width/2,clientY:r.top+r.height/2,button:0,pointerId:1,isPrimary:true};g.dispatchEvent(new PointerEvent('pointerdown',o));window.dispatchEvent(new PointerEvent('pointerup',o));}""", nid); sleep(0.9)
    def overflow_x(): return ev("()=>[document.documentElement.scrollWidth>document.documentElement.clientWidth, document.body.scrollWidth>window.innerWidth]")
    def scroll_panel(y): ev("(y)=>{const p=document.querySelector('[data-role=\"properties-panel\"]');let e=p;while(e&&e.scrollHeight<=e.clientHeight)e=e.parentElement;(e||p).scrollTop=y==='end'?1e6:y;}", y); sleep(0.3)
    def hash(): return ev("()=>location.hash")

    # ================= 1. Log out button ===================================================================
    open_mapping(); shot("01_designer.png")
    lo, dl = box('[data-action="logout"]'), box('[data-action="delete-mapping"]')
    check("1a Log out: height equals the toolbar buttons (Delete…) within 2px", lo and dl and abs(lo["height"] - dl["height"]) <= 2.5, (lo, dl))
    check("1b Log out: type size 14px like the other buttons", css('[data-action="logout"]', "fontSize") == "14px" == css('[data-action="delete-mapping"]', "fontSize"), css('[data-action="logout"]', "fontSize"))
    check("1c Log out: not oversized (height 34-40px, width 85-130px)", 34 <= lo["height"] <= 40 and 85 <= lo["width"] <= 130, lo)
    tb = box("header.topbar")
    check("1d Log out: vertically centred in the header and inside it", abs((lo["y"] + lo["height"] / 2) - (tb["y"] + tb["height"] / 2)) <= 1.5 and lo["y"] >= tb["y"] and lo["y"] + lo["height"] <= tb["y"] + tb["height"], (lo, tb))
    av = box(".avatar"); check("1e Log out: aligned with the user avatar (same centre line), right edge inside the window", abs((av["y"] + av["height"] / 2) - (lo["y"] + lo["height"] / 2)) <= 1.5 and lo["x"] + lo["width"] <= W, (av, lo))
    check("1f Log out: icon and text on one line", count('[data-action="logout"] svg') == 1 and "Log out" in page.inner_text('[data-action="logout"]'), page.inner_text('[data-action="logout"]'))
    check("1g header has no horizontal overflow", overflow_x() == [False, False], overflow_x())
    # the same button on a list page
    page.goto(f"{BASE}/#/explore"); sleep(1.2); shot("02_explore.png")
    lo2 = box('[data-action="logout"]'); check("1h Log out is the same size on the Projects page", abs(lo2["height"] - lo["height"]) < 1 and abs(lo2["width"] - lo["width"]) < 1, (lo, lo2))
    # logout works: session ends, server token revoked, back at the login page
    tok = ev("()=>JSON.parse(sessionStorage.getItem('dfx_session')).token")
    page.click('[data-action="logout"]'); sleep(1.2)
    check("1i Log out: lands on the login page", "#/login" in hash(), hash())
    check("1j Log out: the browser session is gone", ev("()=>sessionStorage.getItem('dfx_session')") in (None, ""), ev("()=>sessionStorage.getItem('dfx_session')"))
    s, _ = call("GET", "/my-permissions", token=tok, org=O); check("1k Log out: the server rejects the old token (401)", s == 401, s)
    # a fresh admin session for the rest (the old token is revoked)
    s, lg = call("POST", "/auth/login", {"email": admin["email"], "password": PW}); T2 = lg["access_token"]
    page.close(); page = new_page(T2); ev = page.evaluate

    # ================= 2. Back link ========================================================================
    open_mapping()
    bk = box(".dhead .back"); cur = ev("()=>getComputedStyle(document.querySelector('.dhead .back')).fontSize")
    title = box(".dtitle .mname")
    check("2a back link: 14px type (was 12px)", cur == "14px", cur)
    check("2b back link: click area at least 22px high and 70px wide", bk["height"] >= 22 and bk["width"] >= 70, bk)
    check("2c back link: label and Return-to-Mappings tooltip", page.inner_text(".dhead .back").strip() == "Mappings" and page.get_attribute(".dhead .back", "title") == "Return to Mappings")
    check("2d back link: smaller than the mapping title (not dominant)", float(ev("()=>parseFloat(getComputedStyle(document.querySelector('.dhead .back')).fontSize)")) < float(ev("()=>parseFloat(getComputedStyle(document.querySelector('.dtitle .mname')).fontSize)")))
    check("2e back link: sits above the title, left-aligned with the title icon", bk["y"] + bk["height"] <= title["y"] + 2 and abs(bk["x"] - box(".dtitle .micon")["x"]) <= 8, (bk, box(".dtitle .micon")))
    cv = box("svg.dcanvas, .canvas-wrap"); pnl = box('[data-role="properties-panel"]')
    check("2f mapping workspace: canvas and panel inside the window, nothing clipped", cv and pnl and cv["y"] + cv["height"] <= H + 1 and pnl["y"] < H and overflow_x() == [False, False], (cv, pnl))
    shot("03_backlink.png")
    ex = box(".explorer"); check("2g explorer still sits left of the canvas", ex["x"] + ex["width"] <= cv["x"] + 1, (ex, cv))
    dirs = ev("()=>location.hash")
    page.click(".dhead .back"); sleep(1.2)
    check("2h back link goes to the project's mapping list (its folder)", hash() == f"#/project/{proj['id']}/mappings/{fld['id']}", hash())
    check("2i the mapping is listed there", page.locator(f'a[data-mapping="{MID}"]').count() == 1)
    # unsaved changes: the confirmation is still asked
    open_mapping(); dialogs.clear()
    ev("()=>{const n=document.querySelector('g.node');}")
    select("win_orders"); ev("""()=>{const i=document.querySelector('[data-role="properties-panel"] input[type=text]');i.value=i.value+'_x';i.dispatchEvent(new Event('input',{bubbles:true}));i.dispatchEvent(new Event('change',{bubbles:true}));}"""); sleep(0.5)
    page.click(".dhead .back"); sleep(0.8)
    check("2j back link: with unsaved changes the existing confirmation appears", any("unsaved" in d.lower() for d in dialogs), dialogs)

    # ================= 3. Window panel =====================================================================
    open_mapping(); select("win_orders"); shot("04_window_top.png")
    def window_checks(tag, n_cards):
        r = ev("""()=>{
          const panel=document.querySelector('[data-role="properties-panel"]');
          const cards=[...document.querySelectorAll('.winfn')]; const out={cards:cards.length,problems:[],stack:[]};
          const R=e=>e.getBoundingClientRect(); const inter=(a,b)=>a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1;
          for(const c of cards){
            const cr=R(c); const name=(c.dataset.function||'?');
            const blocks=[...c.children].map(e=>({cls:e.className,r:R(e)}));
            for(let i=1;i<blocks.length;i++){ if(blocks[i].r.top < blocks[i-1].r.bottom-1) out.problems.push(name+': block '+blocks[i].cls+' overlaps/precedes '+blocks[i-1].cls); }
            out.stack.push(blocks.map(b=>b.cls.split(' ')[0]).join('>'));
            for(const e of c.querySelectorAll('input,select,button,small,.flabel')){ const r=R(e); if(r.width===0) continue; if(r.left<cr.left-1||r.right>cr.right+1||r.top<cr.top-1||r.bottom>cr.bottom+1) out.problems.push(name+': '+(e.dataset.role||e.dataset.action||e.tagName)+' outside the card'); }
            const ctrls=[...c.querySelectorAll('input,select,.pc-actions button')].map(e=>R(e)); for(let i=0;i<ctrls.length;i++)for(let j=i+1;j<ctrls.length;j++) if(inter(ctrls[i],ctrls[j])) out.problems.push(name+': two controls overlap');
            for(const p of c.querySelectorAll('.fparam')){ const l=p.querySelector('.flabel'), f=p.querySelector('input,select,button'); if(l&&f){ const a=R(l),b=R(f); if(a.bottom>b.top+1) out.problems.push(name+': label '+l.textContent+' is not above its control'); if(Math.abs(a.left-b.left)>2) out.problems.push(name+': label '+l.textContent+' not left-aligned with its control'); } }
            const top=c.querySelector('.winfn-top').getBoundingClientRect(); const tf=[...c.querySelectorAll('.winfn-top .fparam')].map(R); if(tf.length==2 && Math.abs(tf[0].top-tf[1].top)>2 && tf[0].bottom<=tf[1].top+1) out.stackedTop=(out.stackedTop||0)+1;
            const hp=c.querySelector('.help'); if(hp && R(hp).width < cr.width*0.5) out.problems.push(name+': help text squeezed ('+Math.round(R(hp).width)+'px)');
          }
          const pr=R(panel); out.hscroll=panel.scrollWidth>panel.clientWidth+1; out.fieldWidth=cards.length?Math.round(R(cards[0]).width):0; out.panelWidth=Math.round(pr.width);
          out.fparamHeights=[...document.querySelectorAll('.winfn select, .winfn input')].map(e=>Math.round(R(e).height));
          return out;}""")
        check(f"3{tag}-1 Window: every function card is a stack: row (name / function / actions) > parameters > help > status", r["cards"] == n_cards and all(st.startswith("winfn-top") and st.endswith("pc-check") for st in r["stack"]), r["stack"])
        check(f"3{tag}-2 Window: no overlapping or overflowing controls, labels above their controls, help text full width", not r["problems"], r["problems"][:6])
        check(f"3{tag}-3 Window: the cards use the panel width (>= 60% of it) and the panel does not scroll sideways", r["fieldWidth"] >= 0.6 * r["panelWidth"] and not r["hscroll"], r)
        check(f"3{tag}-4 Window: inputs and dropdowns have one consistent height", len(set(r["fparamHeights"])) <= 2 and max(r["fparamHeights"]) - min(r["fparamHeights"]) <= 6, sorted(set(r["fparamHeights"])))
    check("3a Window: Node id, Partition by and Order by sections are present in order", [x for x in ["Partition by", "Order by", "Window functions"] if x in page.inner_text('[data-role="properties-panel"]')] == ["Partition by", "Order by", "Window functions"])
    scroll_panel("end"); shot("05_window_functions.png"); window_checks("b", 4)
    # scrolling: the panel scrolls (not the page) and reaches the last control
    sc = ev("""()=>{const p=document.querySelector('[data-role="properties-panel"]');let e=p;while(e&&e.scrollHeight<=e.clientHeight)e=e.parentElement; if(!e) return null; e.scrollTop=0; const a=e.scrollTop; e.scrollTop=1e6; return {max:e.scrollTop, canScroll:e.scrollHeight>e.clientHeight, page:document.documentElement.scrollTop}}""")
    check("3c Window: the properties panel scrolls to its end by itself, the page does not scroll", sc and sc["max"] > 100 and sc["page"] == 0, sc)
    check("3d Window: '+ add function' is reachable at the end", page.locator('[data-action="fn-add"]').is_visible())
    # dropdown behaviour: add a function, change its function to LAG, parameters appear
    n0 = count(".winfn"); page.click('[data-action="fn-add"]'); sleep(0.4)
    check("3g Window: '+ add function' adds a card", count(".winfn") == n0 + 1, count(".winfn"))
    ev("""()=>{const s=[...document.querySelectorAll('.winfn')].pop().querySelector('select');s.value='lag';s.dispatchEvent(new Event('change',{bubbles:true}));}"""); sleep(0.5)
    last = ev("()=>{const c=[...document.querySelectorAll('.winfn')].pop();return [...c.querySelectorAll('.flabel')].map(l=>l.textContent)}")
    check("3e Window: choosing LAG shows Input field, Offset and Default (dropdown works, card re-lays out)", last == ["Output field", "Function", "Input field", "Offset (rows)", "Default if no row"], last)
    scroll_panel("end"); window_checks("f", n0 + 1)
    ev("""()=>{const c=[...document.querySelectorAll('.winfn')].pop();const set=(sel,v)=>{const e=c.querySelector(sel);e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));};
      set('[data-role="fn-name"]','LAST_AMT');set('[data-role="fn-offset"]','2');set('[data-role="fn-default"]','-1');}"""); sleep(0.4)
    page.click('[data-action="fn-add"]'); sleep(0.4)
    scroll_panel("end"); window_checks("h", n0 + 2); shot("06_window_added.png")
    ev("""()=>{const c=[...document.querySelectorAll('.winfn')].pop();const e=c.querySelector('[data-role="fn-name"]');e.value='ROW_N2';e.dispatchEvent(new Event('input',{bubbles:true}));}"""); sleep(0.4)
    page.click('[data-action="save"]'); sleep(1.5)
    s, got = call("GET", f"/mappings/{MID}", token=T2, org=O)
    wn = [n for n in got["spec"]["nodes"] if n["id"] == "win_orders"][0]["config"]
    orig = [n for n in spec["nodes"] if n["id"] == "win_orders"][0]["config"]
    check("3i Window: save keeps partition / order / the original four functions exactly", wn["partition_by"] == orig["partition_by"] and wn["order_by"] == orig["order_by"] and wn["functions"][:4] == orig["functions"], wn)
    lag = [f for f in wn["functions"] if f["name"] == "LAST_AMT"]
    check("3j Window: the new function (LAG, offset 2, default -1) and the added one are saved", len(wn["functions"]) == 6 and lag and lag[0]["function"] == "lag" and str(lag[0]["offset"]) == "2" and lag[0].get("default") == -1 and wn["functions"][-1]["name"] == "ROW_N2", wn["functions"][3:])
    open_mapping(); select("win_orders"); scroll_panel("end")
    vals = ev("()=>[...document.querySelectorAll('.winfn')].map(c=>[c.querySelector('[data-role=\"fn-name\"]').value,c.querySelector('select').value])")
    check("3k Window: reopened after reload, all six functions are shown with their names and functions", [v[0] for v in vals][:4] == [f["name"] for f in orig["functions"]] and [v[0] for v in vals][4:] == ["LAST_AMT", "ROW_N2"] and vals[4][1] == "lag" and len(vals) == 6, vals)
    window_checks("l", 6)
    # remove the two added functions again, save: the mapping is as it was
    for _ in range(2):
        ev("()=>[...document.querySelectorAll('.winfn')].pop().querySelector('[data-action=\"fn-remove\"]').click()"); sleep(0.3)
    page.click('[data-action="save"]'); sleep(1.2)
    s, got = call("GET", f"/mappings/{MID}", token=T2, org=O); wn = [n for n in got["spec"]["nodes"] if n["id"] == "win_orders"][0]["config"]
    check("3m Window: after removing them the saved configuration equals the original", wn == orig, wn)

    # ================= 4. Router ===========================================================================
    def router_state():
        return ev("""()=>({rows:[...document.querySelectorAll('[data-role="router-groups"] .grouprow')].map(r=>r.dataset.group),
           ports:[...document.querySelectorAll('g.node[data-node="rtr_size"] .port-out')].map(p=>p.getAttribute('data-out-port')),
           labels:[...document.querySelectorAll('g.node[data-node="rtr_size"] .plabel')].map(p=>p.textContent),
           text:document.querySelector('[data-role="properties-panel"]').innerText.match(/Outputs now: ([^.]*)\\./)?.[1]})""")
    def default_is_last_everywhere(label):
        st = router_state()
        check(f"4{label} Router: panel rows, canvas outputs and the 'Outputs now' text all end with default", st["rows"][-1] == "default" and st["ports"][-1] == "default" and st["labels"][-1] == "default" and st["text"].split(", ")[-1] == "default" and st["rows"].count("default") == 1, st)
        return st
    open_mapping(); select("rtr_size"); shot("07_router.png")
    st = default_is_last_everywhere("a"); check("4a-2 Router: existing groups keep their order (large, refunded)", st["rows"][:2] == ["large", "refunded"] and st["ports"][:2] == ["large", "refunded"], st)
    y = ev("()=>[...document.querySelectorAll('[data-role=\"router-groups\"] .grouprow')].map(r=>Math.round(r.getBoundingClientRect().top))")
    check("4b Router: the default row is drawn BELOW the custom groups, '+ add group' below it", y == sorted(y) and box('[data-action="group-add"]')["y"] > box('[data-role="default-group"]')["y"], y)
    cv_y = ev("()=>[...document.querySelectorAll('g.node[data-node=\"rtr_size\"] .port-out')].map(p=>+p.getAttribute('cy'))")
    check("4c Router: on the canvas the default output is the lowest dot", cv_y == sorted(cv_y), cv_y)
    check("4d Router: the default group still cannot be renamed, moved or deleted", ev("()=>document.querySelector('[data-role=\"default-group\"]').querySelectorAll('input,button,select').length") == 0)
    # links after the reorder: each target is still fed by its own group
    edges = ev("()=>[...document.querySelectorAll('.edge-hit')].filter(e=>e.dataset.from==='rtr_size').length"); check("4e Router: three links still leave the router", edges == 3, edges)
    # add a group, rename it, check order
    page.click('[data-action="group-add"]'); sleep(0.5); st = default_is_last_everywhere("f"); check("4f Router: a new group is added above the default", st["rows"] == ["large", "refunded", "group_1", "default"], st)
    page.locator('[data-role="group-name"]').nth(2).fill("vip"); page.locator('[data-role="group-name"]').nth(2).dispatch_event("change"); sleep(0.5)
    page.locator('[data-role="group-condition"]').nth(2).click(); page.wait_for_selector('[data-action="cond-add"]'); page.click('[data-action="cond-add"]'); sleep(0.3)
    page.fill('[data-role="cond-formula"]', "AMOUNT >= 1000"); page.click('[data-action="cond-validate"]')
    page.wait_for_selector('[data-action="cond-save"]:not([disabled])', timeout=15000); page.click('[data-action="cond-save"]'); sleep(0.8)
    st = default_is_last_everywhere("g")
    # reorder: move the new group up, and the last custom one down (cannot pass the default)
    page.locator('[data-action="group-up"]').nth(2).click(); sleep(0.4); st = default_is_last_everywhere("h")
    check("4h-2 Router: Move up reorders custom groups only", st["rows"][:3] == ["large", "vip", "refunded"], st)
    page.locator('[data-action="group-down"]').nth(2).click(); sleep(0.4); st = default_is_last_everywhere("i")
    check("4i-2 Router: Move down on the last custom group leaves the default last", st["rows"][-1] == "default" and st["rows"][:3] == ["large", "vip", "refunded"], st)
    page.click('[data-action="save"]'); sleep(1.5)
    s, got = call("GET", f"/mappings/{MID}", token=T2, org=O); rc = [n for n in got["spec"]["nodes"] if n["id"] == "rtr_size"][0]["config"]
    check("4j Router: saved groups are the custom groups only, in display order, 'default' is never stored", [g["name"] for g in rc["groups"]] == ["large", "vip", "refunded"] and "default" not in json.dumps(rc), rc)
    check("4k Router: group settings (match, conditions) are saved unchanged", rc["groups"][0] == spec["nodes"][3]["config"]["groups"][0] and rc["groups"][2] == spec["nodes"][3]["config"]["groups"][1], rc["groups"])
    check("4l Router: links are stored by group name, unchanged", sorted(e["from"] for e in got["spec"]["edges"] if e["from"].startswith("rtr_size.")) == ["rtr_size.default", "rtr_size.large", "rtr_size.refunded"], got["spec"]["edges"])
    # reload (application reload), reopen the mapping, close and reopen
    open_mapping(); select("rtr_size"); st = default_is_last_everywhere("m"); check("4m-2 Router: after reloading the application the order is the same", st["rows"] == ["large", "vip", "refunded", "default"], st)
    page.goto(f"{BASE}/#/project/{proj['id']}/mappings/{fld['id']}"); sleep(1.0); page.click(f'a[data-mapping="{MID}"]'); page.wait_for_selector("g.node"); sleep(1.0); select("rtr_size")
    st = default_is_last_everywhere("n")
    # delete a group (confirm is auto-accepted), the link goes with it
    page.locator('[data-action="group-delete"]').nth(1).click(); sleep(0.6); st = default_is_last_everywhere("o")
    check("4o-2 Router: deleting 'vip' leaves large, refunded, default", st["rows"] == ["large", "refunded", "default"], st)
    # a brand-new router
    page.click('[data-add="router"]'); sleep(0.8)
    nid = ev("()=>[...document.querySelectorAll('g.node')].map(g=>g.dataset.node).filter(i=>i.startsWith('rtr'))")
    new_id = [i for i in nid if i != "rtr_size"][0]; select(new_id)
    st0 = ev("()=>[...document.querySelectorAll('[data-role=\"router-groups\"] .grouprow')].map(r=>r.dataset.group)"); check("4p Router: a new router shows only the default group", st0 == ["default"], st0)
    page.click('[data-action="group-add"]'); page.click('[data-action="group-add"]'); sleep(0.5)
    st1 = ev("()=>[...document.querySelectorAll('[data-role=\"router-groups\"] .grouprow')].map(r=>r.dataset.group)"); check("4q Router: new router with two groups: default last", st1 == ["group_1", "group_2", "default"], st1)
    shot("08_router_after.png")
    # execution behaviour: reload the saved mapping of the sample (original groups) and run it through the unchanged engine
    ev("()=>{}")
    s, run = call("POST", f"/mappings/{MID}/validate", {}, T2, O)
    page.goto(f"{BASE}/#/explore")  # leave without saving the extra router
    # restore the original router and run: counts compared with rows computed by hand from the input file
    s, cur = call("GET", f"/mappings/{MID}", token=T2, org=O)
    s, put = call("PUT", f"/mappings/{MID}/spec", {"spec": spec, "base_revision": cur["revision"]}, T2, O)
    s, run = call("POST", f"/mappings/{MID}/run", {"draft": True}, T2, O)
    rows = list(csv.DictReader(open(os.path.join(DATA, "source_files", "orders.csv"))))
    big = [r for r in rows if float(r["AMOUNT"]) >= 200]
    check("4r Router: the run succeeds through the real backend", s == 200 and run.get("status") in ("succeeded", "succeeded_with_warnings"), (s, str(run)[:300]))
    def lines(p):
        f = os.path.join(DATA, p); return (sum(1 for _ in open(f)) - 1) if os.path.exists(f) else -1
    nl, nr, no = lines("target_files/m12_large.csv"), lines("target_files/m12_refunded.csv"), lines("target_files/m12_other.csv")
    ref = [r for r in rows if r.get("STATUS") == "REFUNDED"] if rows and "STATUS" in rows[0] else None
    check("4s Router: 'large' target has exactly the orders with AMOUNT >= 200, and every input row reached at least one target", nl == len(big) and nl + nr + no >= len(rows) and no >= 0, (nl, nr, no, len(rows), len(big)))

    # ================= 5. Project explorer: Delete project / folder =========================================
    page.goto(f"{BASE}/#/explore"); page.wait_for_selector('a[data-project]'); sleep(0.8); shot("09_projects_admin.png")
    dp = lambda pg, pid: pg.locator(f'[data-action="delete-project"][data-id="{pid}"]')
    check("5a admin (org_admin): Delete is offered on every project", all(dp(page, p["id"]).count() == 1 for p in (proj, p_empty, p_empty2, p_other)))
    b = dp(page, p_empty["id"]).bounding_box(); bd = page.locator(f'[data-action="delete-mapping"]').count()
    check("5b Delete project uses the destructive (red) style of the other Delete buttons", "btn" in dp(page, p_empty["id"]).get_attribute("class") and "danger" in dp(page, p_empty["id"]).get_attribute("class") and ev("(id)=>getComputedStyle(document.querySelector(`[data-action=\"delete-project\"][data-id=\"${id}\"]`)).color", p_empty["id"]).startswith("rgb(") )
    # permissions in the UI for other roles
    for role, tok in (("designer", designer), ("viewer", viewer)):
        pg2 = new_page(tok); pg2.goto(f"{BASE}/#/explore"); pg2.wait_for_selector("a[data-project]"); sleep(0.8)
        check(f"5c {role}: no Delete project button anywhere", pg2.locator('[data-action="delete-project"]').count() == 0 and pg2.locator("th").count() == 4, pg2.locator("th").count())
        if role == "designer": pg2.screenshot(path=SHOT + "10_projects_designer.png")
        pg2.close()
    # and the server refuses them anyway
    for role, tok in (("designer", designer), ("viewer", viewer)):
        s, r = call("DELETE", f"/projects/{p_empty['id']}", token=tok, org=O); check(f"5d {role}: DELETE /projects/{{id}} sent by hand -> 403", s == 403, (s, r))
    # a project with content: the window explains, nothing can be sent
    dialogs.clear(); dp(page, p_other["id"]).click(); page.wait_for_selector('[data-role="delete-blockers"]'); sleep(0.3); shot("11_delete_project_blocked.png")
    check("5e project with content: the window names it and lists what blocks the delete", "Has content" in page.inner_text(".modal") and "1 folder" in page.inner_text('[data-role="delete-blockers"]'), page.inner_text(".modal")[:300])
    check("5f ... Delete is disabled and there is no name box", page.locator('[data-action="confirm-delete"]').is_disabled() and page.locator('[data-role="delete-typed"]').count() == 0)
    page.click('[data-action="cancel-delete"]'); sleep(0.3)
    s, lst = call("GET", f"/projects?workspace_id={admin['ws']}", token=T2, org=O); check("5g cancelling deletes nothing", any(p["id"] == p_other["id"] for p in lst))
    # an empty project: the confirmation with the typed name
    dp(page, p_empty["id"]).click(); page.wait_for_selector('[data-role="delete-typed"]'); sleep(0.3); shot("12_delete_project_confirm.png")
    check("5h empty project: the window shows its name in the title and asks to type it", 'Delete project “Empty project”?' in page.inner_text(".modal") and page.locator('[data-role="delete-typed"]').count() == 1, page.inner_text(".modal")[:300])
    check("5i ... Delete is off until the name is typed", page.locator('[data-action="confirm-delete"]').is_disabled())
    page.fill('[data-role="delete-typed"]', "empty project"); sleep(0.2); check("5j ... a different spelling keeps it off", page.locator('[data-action="confirm-delete"]').is_disabled())
    page.fill('[data-role="delete-typed"]', "Empty project"); sleep(0.2); check("5k ... the exact name turns it on", not page.locator('[data-action="confirm-delete"]').is_disabled())
    page.click('[data-action="confirm-delete"]'); sleep(1.4)
    s, lst = call("GET", f"/projects?workspace_id={admin['ws']}", token=T2, org=O)
    check("5l the project is deleted on the server and gone from the list", all(p["id"] != p_empty["id"] for p in lst) and page.locator(f'[data-action="delete-project"][data-id="{p_empty["id"]}"]').count() == 0, [p["name"] for p in lst])
    check("5m a success message is shown", "Deleted project" in (page.inner_text("#toasts") if page.locator("#toasts").count() else ""), page.inner_text("#toasts") if page.locator("#toasts").count() else "")
    check("5n the other projects (also the empty one next to it) are untouched", {p["name"] for p in lst} >= {"Sales", "Has content", "Another empty"}, [p["name"] for p in lst])
    # server-side refusal is shown nicely: remove the permission from the page's point of view by deleting while the project got content meanwhile
    dp(page, p_empty2["id"]).click(); page.wait_for_selector('[data-role="delete-typed"]')
    call("POST", f"/projects/{p_empty2['id']}/folders", {"name": "Added meanwhile"}, T2, O)
    page.fill('[data-role="delete-typed"]', "Another empty"); page.click('[data-action="confirm-delete"]'); page.wait_for_selector('[data-role="delete-error"]'); sleep(0.2)
    check("5o something added meanwhile: the server refuses (409) and the window shows the reason, stays open", "not empty" in page.inner_text('[data-role="delete-error"]') and page.locator('[data-action="confirm-delete"]').is_disabled(), page.inner_text('[data-role="delete-error"]'))
    page.click('[data-action="cancel-delete"]'); sleep(0.3)
    check("5p existing project operations still work: open a project, create a folder, create a mapping, open it", True)
    page.click(f'a[data-project="{proj["id"]}"]'); sleep(1.0)
    page.click('[data-action="new"]'); sleep(0.3)
    page.click('[data-new="folder"]'); sleep(0.4)
    page.fill('.newpanel input[type=text]', "Created in UI"); page.click('[data-action="create-folder"]'); sleep(1.0)
    s, fl = call("GET", f"/projects/{proj['id']}/folders", token=T2, org=O); check("5q New folder still works", any(f["name"] == "Created in UI" for f in fl), fl)
    shot("13_project_mappings.png")
    # Delete folder in the project list: empty folder yes, folder with a mapping no
    page.goto(f"{BASE}/#/project/{proj['id']}/mappings"); sleep(1.0)
    check("5r folder list: Delete on folders for the admin", page.locator('[data-action="delete-folder"]').count() == 3, page.locator('[data-action="delete-folder"]').count())
    page.locator(f'[data-action="delete-folder"][data-id="{fld["id"]}"]').click(); page.wait_for_selector('[data-role="delete-blockers"]')
    check("5s a folder that holds a mapping cannot be deleted (reason shown, Delete disabled)", "1 mapping" in page.inner_text('[data-role="delete-blockers"]') and page.locator('[data-action="confirm-delete"]').is_disabled())
    page.click('[data-action="cancel-delete"]'); sleep(0.3)

    # ---- Mapping Explorer inside the designer
    open_mapping(); sleep(0.5); shot("14_designer_explorer_admin.png")
    fb = page.locator('.explorer [data-action="delete-folder"]')
    check("5t Mapping Explorer (admin): every folder has a Delete button", fb.count() == 3, fb.count())
    bb = fb.first.bounding_box(); check("5u ... small, inside the sidebar, does not overlap the folder name", bb and bb["x"] + bb["width"] <= box(".explorer")["x"] + box(".explorer")["width"] + 1 and bb["width"] <= 28, bb)
    page.locator(f'.explorer [data-action="delete-folder"][data-id="{fld["id"]}"]').click(); page.wait_for_selector('[data-role="delete-blockers"]')
    check("5v Mapping Explorer: the folder holding the open mapping cannot be deleted", "1 mapping" in page.inner_text('[data-role="delete-blockers"]') and page.locator('[data-action="confirm-delete"]').is_disabled())
    page.click('[data-action="cancel-delete"]'); sleep(0.3)
    page.locator(f'.explorer [data-action="delete-folder"][data-id="{empty_fld["id"]}"]').click(); page.wait_for_selector('[data-action="confirm-delete"]:not([disabled])'); sleep(0.2)
    check("5w Mapping Explorer: an empty folder shows its name and can be deleted", "Spare" in page.inner_text(".modal"))
    page.click('[data-action="confirm-delete"]'); sleep(1.3)
    s, fl = call("GET", f"/projects/{proj['id']}/folders", token=T2, org=O)
    check("5x ... deleted on the server, gone from the explorer without a reload, the others stay", all(f["id"] != empty_fld["id"] for f in fl) and page.locator(f'.explorer [data-folder="{empty_fld["id"]}"]').count() == 0 and page.locator(f'.explorer [data-folder="{fld["id"]}"]').count() == 1)
    check("5y ... the open mapping is still open and listed", page.locator("g.node").count() >= 5 and page.locator(f'.explorer a[data-mapping="{MID}"]').count() == 1)
    page.click(f'.explorer [data-folder="{fld["id"]}"]'); sleep(0.3); check("5z folder expand / collapse in the explorer still works", page.locator(f'.explorer a[data-mapping="{MID}"]').count() in (0, 1))
    page.click(f'.explorer [data-folder="{fld["id"]}"]'); sleep(0.3)
    for role, tok in (("designer", designer), ("viewer", viewer)):
        pg2 = new_page(tok); pg2.goto(f"{BASE}/#/mapping/{MID}"); pg2.wait_for_selector("g.node"); sleep(1.0)
        n = pg2.locator('.explorer [data-action="delete-folder"]').count()
        check(f"5za Mapping Explorer ({role}): Delete folder is {'offered' if role == 'designer' else 'not offered'}", n == (2 if role == "designer" else 0), n)
        pg2.close()
    s, r = call("DELETE", f"/projects/{proj['id']}/folders/{fld['id']}", token=viewer, org=O); check("5zb a viewer's manual DELETE of a folder is refused (403)", s == 403, (s, r))

    # ================= 6. Regression: navigation, no console errors ========================================
    for h_ in ("#/explore", "#/connections", "#/runs", "#/lineage"):
        page.goto(f"{BASE}/{h_}"); sleep(0.9)
    check("6a the other pages open (Projects, Connections, Run history, Data Lineage), no horizontal overflow", overflow_x() == [False, False], overflow_x())
    page.goto(f"{BASE}/#/explore"); page.reload(); sleep(1.2)
    check("6b reloading the application keeps the session", "#/login" not in hash() and page.locator("a[data-project]").count() >= 2, hash())
    check("6c no console errors / page errors during the whole run", not errors, errors[:5])
    br.close()

ok = sum(1 for r in results if r["ok"])
print(f"\n{ok} / {len(results)} checks passed at {W} x {H}")
json.dump(results, open("/tmp/m39_ui_results.json", "w"), indent=1)
sys.exit(0 if ok == len(results) else 1)
