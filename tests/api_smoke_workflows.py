"""M41 end-to-end API check of workflows against the running stack (standard library only).
Usage (stack running, migrations applied):   API=http://localhost:8000/api/v1 python3 tests/api_smoke_workflows.py
Prints PASS/FAIL per step and exits non-zero if anything fails. The sample workflows need the data root to be samples/."""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = os.environ.get("API", "http://localhost:8000/api/v1")
SAMPLES = Path(__file__).resolve().parent.parent / "samples"
PW = "smoke-test-password-1"
failed = total = 0


def call(method, path, body=None, token=None, org=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if org:
        headers["X-Org-Id"] = str(org)
    req = urllib.request.Request(BASE + path, method=method, headers=headers, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode(errors="replace")


def check(label, cond, detail=""):
    global failed, total
    total += 1
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:600]}"))
    if not cond:
        failed += 1


def account(tag):
    email = f"{tag}-{uuid.uuid4().hex[:8]}@test.example"
    s, a = call("POST", "/auth/register", {"org_name": f"{tag} {uuid.uuid4().hex[:6]}", "email": email, "display_name": tag, "password": PW})
    if s != 201:
        sys.exit(f"registration failed: {s} {a}")
    _, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    org = a["organization_id"]
    return lambda m, p, b=None: call(m, p, b, lg["access_token"], org)


def wait_run(api, run_id, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        _, run = api("GET", f"/workflow-runs/{run_id}")
        if run["status"] not in ("queued", "running", "waiting"):
            return run
        time.sleep(0.3)
    return run


def sample(name):
    return json.loads((SAMPLES / f"m41_orchestration_{name}_test.json").read_text())


def n(i, t, **c):
    return {"id": i, "type": t, "name": i, "config": c}


def e(a, b, p="out"):
    return {"from": a, "port": p, "to": b}


def wf(nodes, edges, **kw):
    return {"workflow_version": "1.0", "parameters": kw.get("parameters", []), "variables": kw.get("variables", []), "nodes": nodes, "edges": edges, "layout": {}}


api = account("wfa")
s, ws = api("GET", "/workspaces")
s, project = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "Orchestration"})
check("project created", s == 201, project)
pid = project["id"]
s, cat = api("GET", "/workflow-components")
check("catalogue lists the 16 orchestration components", s == 200 and sum(c["orchestration"] for c in cat["components"]) == 16, cat)


def create(name, spec, folder=None):
    s, w = api("POST", f"/projects/{pid}/workflows", {"name": name, "spec": spec, "folder_id": folder})
    check(f"create workflow {name}", s == 201, w)
    return w["id"]


def run(wid, params=None):
    s, r = api("POST", f"/workflows/{wid}/run", {"params": params or {}})
    check("run accepted (202, queued)", s == 202 and r["status"] == "queued", r)
    return wait_run(api, r["run_id"])


# ---------- the integration test workflow
wid = create("M41_Integration", sample("integration"))
s, got = api("GET", f"/workflows/{wid}")
check("save / reload keeps the definition exactly", s == 200 and got["spec"] == sample("integration") and got["revision"] == 1)
s, v = api("POST", f"/workflows/{wid}/validate", {"spec": got["spec"]})
check("validates without errors or warnings", s == 200 and v == {"errors": [], "warnings": []}, v)
r = run(wid)
res = r["result"]
expected = {"route": "bulk", "lane": "fast", "customer_check": "passed", "stock_check": "passed", "files_done": 2, "counter": 3, "attempts": 2,
            "manual_step_ran": False, "recovered_code": "ORDER_REVIEW", "recovered_message": "Order total 1500 needs review after 2 attempts"}
check("integration run ends succeeded_with_warnings (one handled error)", r["status"] == "succeeded_with_warnings", res)
check("integration outputs are the documented values", res["outputs"] == expected, res["outputs"])
check("the error is recorded as handled", [(x["code"], x["handled"], x["node"]) for x in res["errors"]] == [("ORDER_REVIEW", True, "review")], res["errors"])
skipped = sorted(k for k, x in res["nodes"].items() if x["status"] == "skipped")
check("exactly the untaken steps were skipped", skipped == ["lane_normal", "lane_slow", "manual_step", "standard"], skipped)
events = r["events"]
at = {(x["node"], x["event"]): x["at"] for x in events}
check("the two parallel waits overlapped", at[("wait_b", "node_waiting")] < at[("wait_a", "node_completed")] and at[("wait_a", "node_waiting")] < at[("wait_b", "node_completed")])
check("the log names each iteration", {x["frame"] for x in events if x["node"] == "count_file" and x["event"] == "node_completed"} == {"main/each_file[0]", "main/each_file[2]"},
      {x["frame"] for x in events if x["node"] == "count_file" and x["event"] == "node_completed"})
check("log sequence numbers are unique and increasing", [x["seq"] for x in events] == sorted({x["seq"] for x in events}))
s, again = api("GET", f"/workflow-runs/{r['id']}?after={events[-3]['seq']}")
check("polling with ?after returns only newer entries", len(again["events"]) == 2, len(again["events"]))
r2 = run(wid, {"order_total": "10", "priority": "normal"})
check("parameters change the route (standard / normal)", r2["result"]["outputs"].get("route") == "standard" and r2["result"]["outputs"].get("lane") == "normal", r2["result"])
s, bad = api("POST", f"/workflows/{wid}/run", {"params": {"order_total": "abc"}})
check("a wrong parameter type is refused (422)", s == 422, bad)
s, bad = api("POST", f"/workflows/{wid}/run", {"params": {"nope": 1}})
check("an unknown parameter is refused (422)", s == 422, bad)

# ---------- abort and unhandled failure
r = run(create("M41_Abort", sample("abort")))
check("abort test ends aborted with its reason", r["status"] == "aborted" and r["result"]["reason"].startswith("Guard condition hit in "), r["result"])
check("abort test: the slow branch was stopped and never continued", r["result"]["nodes"]["slow"]["status"] == "aborted" and r["result"]["nodes"]["late_step"]["status"] == "skipped")
r = run(create("M41_Failure", sample("failure")))
check("unhandled error test ends failed with its code", r["status"] == "failed" and r["result"]["errors"][0]["code"] == "NO_STOCK" and r["result"]["errors"][0]["handled"] is False, r["result"])

# ---------- invalid workflows are refused
invalid = create("Invalid", wf([n("s", "start"), n("d", "decision", condition=""), n("x", "end")], [e("s", "d"), e("d", "x", "true")]))
s, bad = api("POST", f"/workflows/{invalid}/run", {})
codes = {i["code"] for i in bad["detail"]["issues"]} if s == 422 else set()
check("an invalid workflow is not run (422 with issues naming the step)", {"MISSING", "UNCONNECTED"} <= codes and all(i["node"] == "d" for i in bad["detail"]["issues"]), bad)

# ---------- waiting is persisted and holds no worker; cancel
waits = create("LongWait", wf([n("s", "start"), n("w", "wait", duration="1", unit="hours"), n("x", "end")], [e("s", "w"), e("w", "x")]))
ids = [api("POST", f"/workflows/{waits}/run", {})[1]["run_id"] for _ in range(12)]     # more runs than coordinator threads
time.sleep(2.5)
states = [api("GET", f"/workflow-runs/{i}")[1]["status"] for i in ids]
check("12 waiting runs are all 'waiting' (none blocks a worker)", states == ["waiting"] * 12, states)
r = run(create("Quick", sample("failure")))
check("another workflow still runs while they wait", r["status"] == "failed")
s, body = api("DELETE", f"/workflows/{waits}")
check("a workflow with open runs cannot be deleted (409)", s == 409, body)
for i in ids:
    api("POST", f"/workflow-runs/{i}/cancel")
states = [wait_run(api, i)["status"] for i in ids]
check("cancel stops every waiting run", states == ["cancelled"] * 12, states)
s, body = api("POST", f"/workflow-runs/{ids[0]}/cancel")
check("cancelling a finished run is refused (409)", s == 409, body)

# ---------- Run Session really runs a mapping
spec = {"spec_version": "1.0", "layout": {}, "parameters": [], "nodes": [
    {"id": "src", "type": "csv_source", "config": {"path": "source_files/customers.csv", "schema": {}}},
    {"id": "tgt", "type": "csv_target", "config": {"path": "target_files/wf_out.csv", "strategy": "append"}}], "edges": [{"from": "src", "to": "tgt"}]}
s, m = api("POST", f"/projects/{pid}/mappings", {"name": "wf_copy", "spec": spec})
s, p = api("POST", f"/mappings/{m['id']}/publish", {"label": "v1"})
check("mapping published", s in (200, 201), p)
s, sess = api("POST", f"/projects/{pid}/sessions", {"name": "wf_session", "mapping_id": m["id"]})
check("session created", s == 201, sess)
etl = wf([n("s", "start"), n("load", "run_session", session_id=sess["id"], status_variable="st"), n("x", "end", outputs=["st"])],
         [e("s", "load"), e("load", "x")], variables=[{"name": "st", "type": "string", "default": ""}])
wid_etl = create("ETL", etl)
r = run(wid_etl)
check("Run Session succeeds and records its status", r["status"] == "succeeded" and r["result"]["outputs"]["st"].startswith("succeeded"), r["result"])
s, ex = api("GET", f"/executions?session_id={sess['id']}")
check("the mapping run is in the ordinary run history", s == 200 and len(ex) == 1 and str(ex[0]["id"]) == r["result"]["nodes"]["load"]["output"]["execution_id"], ex)
par = wf([n("s", "start"), n("p", "parallel", branches=2), n("a", "run_session", session_id=sess["id"]), n("b", "run_session", session_id=sess["id"]),
          n("m", "merge"), n("x", "end")], [e("s", "p"), e("p", "a", "b1"), e("p", "b", "b2"), e("a", "m"), e("b", "m"), e("m", "x")])
r = run(create("ParallelETL", par))
check("two sessions run on parallel branches", r["status"] == "succeeded" and len(api("GET", f"/executions?session_id={sess['id']}")[1]) == 3, r["result"])
s, body = api("DELETE", f"/sessions/{sess['id']}")
check("a session used by a workflow cannot be deleted (409)", s == 409 and "ETL" in json.dumps(body), body)

# ---------- revisions, conflicts, folders, deletion
s, saved = api("PUT", f"/workflows/{wid_etl}", {"spec": etl, "base_revision": 1})
check("saving makes revision 2", s == 200 and saved["revision"] == 2, saved)
s, body = api("PUT", f"/workflows/{wid_etl}", {"spec": etl, "base_revision": 1})
check("saving over someone else's revision is refused (409)", s == 409, body)
s, folder = api("POST", f"/projects/{pid}/folders", {"name": "flows"})
inside = create("InFolder", sample("failure"), folder["id"])
s, body = api("DELETE", f"/projects/{pid}/folders/{folder['id']}")
check("a folder holding a workflow cannot be deleted", s == 409 and "workflow" in json.dumps(body), body)
s, _ = api("DELETE", f"/workflows/{inside}")
check("workflow deleted", s == 204, s)
s, _ = api("DELETE", f"/projects/{pid}/folders/{folder['id']}")
check("then the folder can be deleted", s == 204, s)
s, _ = api("GET", f"/workflows/{inside}")
check("a deleted workflow is gone (404)", s == 404, s)

# ---------- tenant isolation and authentication
other = account("wfb")
check("another organisation cannot read the workflow", other("GET", f"/workflows/{wid}")[0] == 404)
check("another organisation cannot run it", other("POST", f"/workflows/{wid}/run", {})[0] == 404)
check("another organisation cannot see or cancel its runs", other("GET", f"/workflow-runs/{ids[0]}")[0] == 404 and other("POST", f"/workflow-runs/{ids[0]}/cancel")[0] == 404
      and other("GET", "/workflow-runs")[1] == [])
check("no token is refused", call("GET", "/workflow-components")[0] == 401)

print(f"\n{total - failed} of {total} checks passed")
sys.exit(1 if failed else 0)
