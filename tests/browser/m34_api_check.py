import json, urllib.request, urllib.error, subprocess, os, sys
B="http://127.0.0.1:8765/api/v1"; tok=None; org=None
def call(method, path, body=None):
    req=urllib.request.Request(B+path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type":"application/json", **({"Authorization":"Bearer "+tok,"X-Org-Id":org} if tok else {})})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or "null")
s,r=call("POST","/auth/register",{"org_name":"M34 Org","email":"m34@example.com","display_name":"M34","password":"m34-test-password"}); print("register",s)
s,r=call("POST","/auth/login",{"email":"m34@example.com","password":"m34-test-password"}); print("login",s,list(r)); tok=r["access_token"]; o=r["organizations"][0]; org=o.get("id") or o.get("organization_id") or o.get("org_id"); json.dump({"token":tok,"org":org},open("/tmp/sess.json","w"))
s,ws=call("GET","/workspaces"); wid=ws[0]["id"] if isinstance(ws,list) else ws["items"][0]["id"]
s,p=call("POST","/projects",{"workspace_id":wid,"name":"M34 Project "+__import__("time").strftime("%H%M%S")}); print("project",s); pid=p["id"]
s,c=call("POST","/connections",{"workspace_id":wid,"name":"db_demo_pg","type":"postgres","host":"127.0.0.1","port":5432,"database":"dfxtest","user":"dfx","password":"dfx","sslmode":"disable"}); print("connection",s,json.dumps(c)[:200])
spec=json.loads(open("/home/claude/dataflowx-main/samples/m34_tc_transaction_control_test.json").read().replace("demo_pg","db_demo_pg"))
s,m=call("POST",f"/projects/{pid}/mappings",{"name":"M34_TC_TRANSACTION_CONTROL_TEST","spec":spec}); print("create mapping",s); mid=m["id"]
open("/tmp/ids.json","w").write(json.dumps({"pid":pid,"mid":mid,"wid":wid}))
# Test 10 (server side): saved spec comes back identical
s,g=call("GET",f"/mappings/{mid}"); got=g.get("spec") or g.get("revision",{}).get("spec"); print("reload identical to saved:", got==spec, "| keys",list(g)[:8])
# Test 7 through the real endpoints: /analyze (unsaved, what the designer calls) and /validate (the stored revision)
def variant(expr):
    sp=json.loads(json.dumps(spec)); [n for n in sp["nodes"] if n["id"]=="tc_t6_conditional"][0]["config"]["expression"]=expr; return sp
GOOD=[n for n in spec["nodes"] if n["id"]=="tc_t6_conditional"][0]["config"]["expression"]
for label,expr in [("valid",GOOD),("empty",""),("bad syntax","IIF(ID = 1, TC_COMMIT_AFTER,"),("unsupported constant","IIF(ID = 1, TC_COMMIT_NOW, TC_CONTINUE_TRANSACTION)"),("unknown field","IIF(NOPE = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)"),("not a constant","STATUS"),("number result","IIF(ID = 1, 1, 0)"),("constant in condition","IIF(TC_COMMIT_AFTER = 2, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")]:
    s,v=call("POST",f"/mappings/{mid}/analyze",{"spec":variant(expr)}); errs=[e for e in v.get("errors",[]) if "tc_t6" in e]
    print(f"analyze  [{label}] -> {s} valid={v.get('valid')} {errs[:1]}")
# an invalid draft can be saved (as for every transformation), but validate and run refuse it
s,sv=call("PUT",f"/mappings/{mid}/spec",{"spec":variant("IIF(NOPE = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")}); print("save invalid draft ->",s,sv)
s,v=call("POST",f"/mappings/{mid}/validate",{}); print("validate stored invalid ->",s,"valid=",v.get("valid"),[e for e in v.get("errors",[]) if "tc_t6" in e][:1])
s,r=call("POST",f"/mappings/{mid}/run",{"draft":True}); print("run invalid ->",s,json.dumps(r)[:200])
# restore the good spec, run it for real through the API, and look at the tables
s,sv=call("PUT",f"/mappings/{mid}/spec",{"spec":spec}); print("save good ->",s,sv)
s,r=call("POST",f"/mappings/{mid}/run",{"draft":True}); print("run good ->",s,json.dumps(r)[:600])
s,g=call("GET",f"/mappings/{mid}"); print("reloaded after save identical:", g["spec"]==spec, "revision", g["revision"])
import psycopg
with psycopg.connect(host="127.0.0.1",dbname="dfxtest",user="dfx",password="dfx") as c:
    for k in ["t1_commit_before","t2_commit_after","t3_rollback_before","t4_rollback_after","t5_continue","t6_conditional"]:
        print("table",k,[x[0] for x in c.execute(f"select id from public.m34_{k} order by id")])
