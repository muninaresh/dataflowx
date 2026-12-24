"""M41: real-browser walkthrough of the Workflow Designer. Needs a running stack with migration 012 and Playwright with Chromium.
Usage (from the project folder):  BASE=http://localhost:8000 python3 tests/browser/m41_ui.py      (screenshots go to the system temp folder)"""
import json, time, uuid, urllib.request
from playwright.sync_api import sync_playwright
import os, tempfile
BASE=os.environ.get("BASE","http://localhost:8000"); API=BASE+"/api/v1"; SHOTS=tempfile.gettempdir()
def call(path, body=None, tok=None, org=None):
    h={"Content-Type":"application/json"}
    if tok: h["Authorization"]="Bearer "+tok
    if org: h["X-Org-Id"]=org
    r=urllib.request.urlopen(urllib.request.Request(API+path, data=json.dumps(body).encode() if body is not None else None, headers=h, method="POST" if body is not None else "GET"))
    return json.loads(r.read() or "null")
email=f"ui{uuid.uuid4().hex[:6]}@example.com"; pw="correct horse battery staple 9"
call("/auth/register",{"org_name":"UI "+uuid.uuid4().hex[:6],"email":email,"display_name":"ui","password":pw})
errors=[]; ok=[]
def check(c,label): ok.append((bool(c),label)); print(("PASS " if c else "FAIL ")+label, flush=True)
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={"width":1440,"height":900}); pg.set_default_timeout(8000)
    pg.on("pageerror", lambda e: errors.append("pageerror "+str(e)))
    pg.on("console", lambda m: errors.append("console "+m.text) if m.type=="error" else None)
    pg.on("dialog", lambda d: d.accept())
    pg.goto(BASE); pg.fill("input[type=email]",email); pg.fill("input[type=password]",pw); pg.click("button:has-text('Log in') >> nth=-1"); time.sleep(1)
    s=json.loads(pg.evaluate("sessionStorage.getItem('dfx_session')"))
    ws=call("/workspaces",tok=s["token"],org=s["orgId"]) 
    wsid=ws[0]["id"] if ws else call("/workspaces",{"name":"ws"},s["token"],s["orgId"])["id"]
    pid=call("/projects",{"workspace_id":wsid,"name":"UI project"},s["token"],s["orgId"])["id"]
    def new_workflow(name, template):
        pg.goto(f"{BASE}/#/project/{pid}/workflows"); pg.reload()
        pg.click("[data-action=new]"); pg.click("[data-new=workflow]")
        pg.fill(".newpanel input[type=text]",name); pg.select_option(".newpanel select",template)
        pg.click("[data-action=create-workflow]"); pg.wait_for_selector("[data-role=workflow-canvas] .wf-node, [data-role=palette]"); time.sleep(0.6)
    new_workflow("Built by hand","blank")
    check(pg.locator(".wf-pal").count()>=18, "palette lists the components")
    check(pg.locator("[data-role=palette] [data-category]").count()==7, "seven categories")
    pg.fill("[data-role=component-search]","catch"); check(pg.locator(".wf-pal").count()>=1 and pg.locator("[data-add=catch]").count()==1 and pg.locator("[data-add=wait]").count()==0, "search filters")
    pg.fill("[data-role=component-search]",""); pg.click("[data-category=looping] [data-action=toggle-category]"); check(pg.locator("[data-add=while]").count()==0,"category collapses")
    pg.click("[data-category=looping] [data-action=toggle-category]")
    start_nodes=pg.locator(".wf-node").count()
    pg.screenshot(path=f"{SHOTS}/m41_blank.png")
    # remove the start->end link, then drop a decision between them
    edge_total=pg.locator(".wf-edge").count()
    box=pg.locator("[data-role=workflow-canvas]").bounding_box()
    pg.drag_and_drop("[data-add=decision]","[data-role=workflow-canvas]",target_position={"x":box["width"]/2,"y":40})
    time.sleep(0.3); check(pg.locator(".wf-node.type-decision").count()==1,"drag and drop adds a component")
    pg.click("[data-action=tidy]") ; time.sleep(0.2)
    def port(node_sel, port): return pg.locator(f"{node_sel} [data-out-port={port}]")
    def connect(a, pt, b):
        s_=port(a,pt).bounding_box(); t=pg.locator(f"{b} .box").bounding_box()
        pg.mouse.move(s_["x"]+s_["width"]/2,s_["y"]+s_["height"]/2); pg.mouse.down(); pg.mouse.move(t["x"]+t["width"]/2,t["y"]+t["height"]/2,steps=6); pg.mouse.up(); time.sleep(0.15)
    connect(".type-start","out",".type-decision"); connect(".type-decision","true",".type-end")
    check(pg.locator(".wf-edge.true").count()==1,"true branch connected by dragging")
    pg.click("[data-action=validate]"); pg.wait_for_selector("[data-role=errors]")
    check(pg.locator("[data-issue]").count()>=1,"validation messages shown")
    pg.screenshot(path=f"{SHOTS}/m41_validation.png")
    pg.locator("[data-issue]").first.click(); time.sleep(0.2)
    check(pg.locator("[data-node-props]").count()==1,"clicking an error opens that component")
    pg.click(".type-decision .box"); pg.fill("[data-prop=condition]","1 = 1")
    connect(".type-decision","false",".type-end")
    pg.click("[data-action=save]"); time.sleep(0.8)
    check("revision 2" in pg.inner_text("[data-role=status]"),"save makes a revision")
    pg.reload(); pg.wait_for_selector(".wf-node"); time.sleep(0.5)
    check(pg.locator(".wf-node").count()==start_nodes+1 and pg.locator(".wf-edge.false").count()==1,"reload keeps the workflow")
    pg.click(".type-decision .box"); check(pg.input_value("[data-prop=condition]")=="1 = 1","reload keeps configuration")
    before=pg.locator(".type-decision").get_attribute("transform"); bb=pg.locator(".type-decision .box").bounding_box()
    pg.mouse.move(bb["x"]+90,bb["y"]+20); pg.mouse.down(); pg.mouse.move(bb["x"]+120,bb["y"]+130,steps=5); pg.mouse.up()
    check(pg.locator(".type-decision").get_attribute("transform")!=before and pg.locator(".wf-edge").count()==3,"moving keeps connections")
    g=pg.locator("[data-role=workflow-canvas] > g").first
    t0=g.get_attribute("transform"); pg.click("[data-action=zoom-in]"); t1=g.get_attribute("transform"); pg.mouse.move(box["x"]+20,box["y"]+20); pg.mouse.down(); pg.mouse.move(box["x"]+90,box["y"]+40); pg.mouse.up()
    check(t0!=t1 and g.get_attribute("transform")!=t1,"zoom and pan")
    pg.click("[data-action=fit]"); pg.click(".type-decision .box"); pg.keyboard.press("Delete"); time.sleep(0.2)
    check(pg.locator(".type-decision").count()==0 and pg.locator(".wf-edge").count()==0,"Delete removes the step and its links")
    new_workflow("Integration","integration")
    pg.screenshot(path=f"{SHOTS}/m41_integration.png")
    check(pg.locator(".wf-region").count()>=4,"loop and handler boundaries drawn")
    for cls in ["true","false","case","parallel","body","done","error"]:
        check(pg.locator(f".wf-edge.{cls}").count()>=1,f"{cls} connection styled")
    pg.click("[data-action=validate]"); pg.wait_for_selector("[data-role=valid], [data-role=warnings]")
    check(pg.locator("[data-role=errors]").count()==0,"integration sample validates")
    pg.click("[data-action=run]")
    pg.wait_for_selector("[data-role=run-outputs]",timeout=30000); time.sleep(1)
    head=pg.inner_text(".wf-run-head"); check("warnings" in head.lower(),"run finished with handled errors: "+head)
    check("ORDER_REVIEW" in pg.inner_text("[data-role=run-errors]"),"error table shows the caught error")
    check("main/" in pg.inner_text("[data-role=run-log]"),"log identifies iterations or branches")
    check(pg.locator(".wf-node.st-skipped").count()==4,"skipped steps coloured")
    pg.screenshot(path=f"{SHOTS}/m41_run.png")
    # every component's properties panel renders
    seen=set()
    for i in range(pg.locator(".wf-node").count()):
        n=pg.locator(".wf-node").nth(i); typ=[c for c in n.get_attribute("class").split() if c.startswith("type-")][0]
        if typ in seen: continue
        seen.add(typ); n.dispatch_event("pointerdown"); pg.mouse.up()
        check(pg.locator("[data-node-props] [data-section=General]").count()==1, "properties for "+typ[5:])
    pg.click("[data-tab=node]"); pg.click(".type-for_each >> nth=0", force=True) 
    pg.screenshot(path=f"{SHOTS}/m41_props.png")
    new_workflow("Abort","abort"); pg.click("[data-action=run]"); pg.wait_for_selector(".wf-run-head .badge.aborted",timeout=30000); check(True,"abort sample ends aborted")
    new_workflow("Failure","failure"); pg.click("[data-action=run]"); pg.wait_for_selector(".wf-run-head .badge.failed",timeout=30000); check("No stock" in pg.inner_text("[data-role=run-detail]"),"failure sample shows its message")
    pg.click("[data-action=delete-workflow]"); pg.wait_for_selector(".dlg, .modal, [role=dialog]")
    pg.locator("[role=dialog] button, .dlg button, .modal button").filter(has_text="Delete").last.click(); pg.wait_for_url("**/workflows"); pg.wait_for_selector("a[data-workflow]")
    check("/workflows" in pg.url and pg.locator("a[data-workflow]", has_text="Failure").count()==0,"delete returns to the list")
    pg.screenshot(path=f"{SHOTS}/m41_list.png")
    for w,h_ in [(1280,720),(1920,1080)]:
        pg.set_viewport_size({"width":w,"height":h_}); pg.click("a[data-workflow] >> text=Integration"); pg.wait_for_selector(".wf-node"); time.sleep(0.6)
        check(pg.evaluate("document.documentElement.scrollWidth<=window.innerWidth"),f"no horizontal scroll at {w}")
        pg.screenshot(path=f"{SHOTS}/m41_{w}.png"); pg.go_back(); time.sleep(0.5)
    b.close()
print("errors:",errors)
print(sum(c for c,_ in ok),"of",len(ok))
raise SystemExit(0 if all(c for c,_ in ok) and not errors else 1)
