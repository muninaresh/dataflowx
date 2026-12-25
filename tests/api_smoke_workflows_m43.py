"""M43 end to end against a running stack (no new migration):  API=http://localhost:8000/api/v1 python3 tests/api_smoke_workflows_m43.py
The server's data folder must be samples/ (the mapping branch loads a sample CSV)."""
import json, sys, time, types
from pathlib import Path
s = types.ModuleType("helpers"); s.__file__ = str(Path(__file__).with_name("api_smoke_workflows.py"))
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__)     # the M41 helpers, without its checks

api = s.account("m43")
load = lambda n: json.loads((s.SAMPLES / n).read_text())
_, ws = api("GET", "/workspaces")
_, p = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M43"})
folder = lambda name, parent=None: api("POST", f"/projects/{p['id']}/folders", {"name": name, "parent_id": parent})[1]["id"]
finance = folder("Finance"); daily = folder("Daily Processing", finance); folder("Empty")
make = lambda name, spec, fid=None: api("POST", f"/projects/{p['id']}/workflows", {"name": name, "spec": spec, "folder_id": fid, "description": name})[1]["id"]
publish = lambda w: api("POST", f"/workflows/{w}/publish", {})
start = lambda w, **b: api("POST", f"/workflows/{w}/run", b)[1]["run_id"]
done = lambda r: s.wait_run(api, r)

child = make("WF_M43_CHILD", load("m43_child_test.json"), daily)
draft = make("WF_M43_DRAFT", load("m43_child_test.json"), daily)
listed = lambda: {w["id"]: w for w in api("GET", f"/projects/{p['id']}/workflows")[1]}
s.check("unpublished child is not listed as published", listed()[child]["published_version"] is None)
s.check("publish child", publish(child)[1]["version"] == 1)
s.check("list carries folder, description and version", [listed()[child][k] for k in ("folder_id", "published_version", "description")] == [daily, 1, "WF_M43_CHILD"], listed()[child])
s.check("draft stays unpublished", listed()[draft]["published_version"] is None)

spec = load("m43_orchestration_test.json")
step = next(n for n in spec["nodes"] if n["id"] == "child")
step["config"].update(workflow_id=child, workflow_name="WF_M43_CHILD", folder_id=daily, folder_path="Workflows / Finance / Daily Processing")
# the local branch becomes a real mapping: publish it, make a session, run it from the workflow
_, m = api("POST", f"/projects/{p['id']}/mappings", {"name": "Customers", "spec": load("customer_load.json")})
s.check("publish mapping", api("POST", f"/mappings/{m['id']}/publish", {"label": "v1"})[0] == 201)
_, sess = api("POST", f"/projects/{p['id']}/sessions", {"name": "Customers", "mapping_id": m["id"]})
local = next(n for n in spec["nodes"] if n["id"] == "local")
local.update(type="run_session", name="Mapping Task", config={"session_id": sess["id"]})

parent = make("WF_M43_PARENT", spec)
s.check("publish parent", publish(parent)[0] == 201)
kept = next(n for n in api("GET", f"/workflows/{parent}")[1]["spec"]["nodes"] if n["id"] == "child")["config"]
s.check("reference survives save and reopen", kept["workflow_id"] == child and kept["folder_id"] == daily, kept)

r = done(start(parent, version="latest"))
s.check("child branch succeeds", r["status"] == "succeeded" and r["result"]["outputs"] == {"route": "assigned", "child_rows": 1}, r.get("result"))
s.check("child run is linked to the parent", len(r["children"]) == 1 and done(r["children"][0]["id"])["parent_run_id"] == r["id"], r["children"])
m_run = done(start(parent, params={"use_child": False}))
s.check("mapping branch runs the session", m_run["status"].startswith("succeeded") and not m_run["children"], m_run.get("result"))

bad = done(start(parent, params={"fail_child": True}))
s.check("child failure reaches the parent with its reason", bad["status"] == "failed" and "CHILD_FAILED" in bad["result"]["reason"] and "forced child failure" in bad["result"]["reason"], bad.get("result"))

def invalid(change):
    broken = json.loads(json.dumps(spec))
    next(n for n in broken["nodes"] if n["id"] == "child")["config"].update(change)
    return [e["message"] for e in api("POST", f"/workflows/{parent}/validate", {"spec": broken})[1]["errors"]]
s.check("no workflow selected", any("choose a workflow" in x for x in invalid({"workflow_id": ""})))
s.check("invalid reference", any("does not exist" in x for x in invalid({"workflow_id": "nonsense"})))
s.check("unpublished child", any("no published version" in x for x in invalid({"workflow_id": draft})))
s.check("unavailable version", any("version 9" in x for x in invalid({"version": 9})), invalid({"version": 9}))
s.check("existing version accepted", invalid({"version": 1}) == [])

# Stop: queued/running/waiting run, its child, the history list, and a second Stop
rid = start(parent, params={"delay": 30}); time.sleep(2.5)
row = lambda: next(x for x in api("GET", f"/workflow-runs?project_id={p['id']}&limit=50")[1] if x["id"] == rid)
s.check("open run shows as open in history", row()["status"] in ("running", "waiting"), row())
s.check("Stop accepted", api("POST", f"/workflow-runs/{rid}/cancel")[0] == 202)
s.check("stop is recorded at once", row()["cancel_requested"] is True)
r = done(rid)
s.check("parent ends stopped, not succeeded", (r["status"], r["cancel_requested"], r["result"]["reason"]) == ("cancelled", True, "Stopped by a user"), r.get("result"))
c = done(r["children"][0]["id"])
s.check("child is stopped too", (c["status"], c["cancel_requested"]) == ("cancelled", True), c["status"])
s.check("history agrees with the run", (row()["status"], row()["reason"]) == (r["status"], "Stopped by a user") and row()["finished_at"])
s.check("no Stop on a stopped run", not r["actions"]["cancel"] and api("POST", f"/workflow-runs/{rid}/cancel")[0] == 409)

rid = start(parent, params={"delay": 30}); time.sleep(2.5)
kid = api("GET", f"/workflow-runs/{rid}")[1]["children"][0]["id"]
api("POST", f"/workflow-runs/{kid}/cancel")
r = done(rid)
s.check("stopping only the child fails the parent and says why", r["status"] == "failed" and "was stopped" in r["result"]["reason"], r.get("result"))

s.check("delete child", api("DELETE", f"/workflows/{child}")[0] == 204)
s.check("deleted child is refused at run", api("POST", f"/workflows/{parent}/run", {})[0] == 422)
hist = api("GET", f"/workflow-runs?workflow_id={child}")[1]
s.check("history of the deleted child is kept and marked", hist and all(x["workflow_deleted"] for x in hist), hist[:1])
print(f"{s.total - s.failed}/{s.total} passed"); sys.exit(1 if s.failed else 0)
