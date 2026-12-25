"""M42 end to end against a running stack with migration 013:  API=http://localhost:8000/api/v1 python3 tests/api_smoke_workflows_m42.py"""
import json, sys, time
import types
from pathlib import Path
# reuse the helpers of the M41 script without running its checks
s = types.ModuleType("helpers"); s.__file__ = str(Path(__file__).with_name("api_smoke_workflows.py"))
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__)

api = s.account("m42")
_, ws = api("GET", "/workspaces")
_, p = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M42"})
load = lambda n: json.loads((s.SAMPLES / n).read_text())
make = lambda name, spec: api("POST", f"/projects/{p['id']}/workflows", {"name": name, "spec": spec})[1]["id"]
publish = lambda w: api("POST", f"/workflows/{w}/publish", {})
start = lambda w, **b: api("POST", f"/workflows/{w}/run", b)[1]["run_id"]
done = lambda r: s.wait_run(api, r)

child = make("WF_M42_CHILD_TEST", load("m42_child_test.json"))
spec = load("m42_orchestration_test.json"); spec["nodes"][3]["config"]["workflow_id"] = child
parent = make("WF_M42_ORCHESTRATION_TEST", spec)
s.check("parent cannot publish before the child", publish(parent)[0] == 422)
s.check("publish child v1", publish(child)[1]["version"] == 1)
s.check("publish parent v1", publish(parent)[1]["version"] == 1)
r = done(start(parent, version="latest"))
s.check("success with child", r["status"] == "succeeded" and r["result"]["outputs"] == {"done": 3, "child_rows": 1}, r.get("result"))
s.check("lineage", len(r["children"]) == 1 and done(r["children"][0]["id"])["parent_run_id"] == r["id"], r["children"])

failed = done(start(parent, version=1, params={"fail_child": True}))
s.check("child failure fails parent", failed["status"] == "failed" and failed["failed_steps"] == ["child"], failed["result"])
code, body = api("POST", f"/workflow-runs/{failed['id']}/restart", {"mode": "failed"})
s.check("repeating a child needs confirmation", code == 409 and body["detail"]["confirm_required"], body)
code, body = api("POST", f"/workflow-runs/{failed['id']}/restart", {"mode": "failed", "confirm": True, "reason": "retest"})
again = done(body["run_id"])
starts = [e["node"] for e in again["events"] if e["event"] == "node_started"]
s.check("resume skips completed steps", again["restart_of"] == failed["id"] and starts == ["child"], starts)
code, body = api("POST", f"/workflow-runs/{failed['id']}/restart", {"mode": "start"})
s.check("restart from start runs all", "m1" in [e["node"] for e in done(body["run_id"])["events"]])

for op, expected in (("cancel", "cancelled"), ("terminate", "terminated")):
    rid = start(parent, version=1, params={"delay": 30}); time.sleep(3)
    s.check(op + " accepted", api("POST", f"/workflow-runs/{rid}/{op}")[0] == 202)
    r = done(rid)
    s.check(op + " ends parent", r["status"] == expected, r["status"])
    s.check(op + " ends child", done(r["children"][0]["id"])["status"] == expected, r["children"])
    s.check(op + " again refused", api("POST", f"/workflow-runs/{rid}/{op}")[0] == 409)

rid = start(parent, version=1, params={"delay": 5}); time.sleep(1)
changed = load("m42_child_test.json"); changed["variables"][0]["default"] = 100
api("PUT", f"/workflows/{child}", {"spec": changed}); s.check("publish child v2", publish(child)[1]["version"] == 2)
s.check("running execution keeps its version", done(rid)["result"]["outputs"]["child_rows"] == 1)
s.check("new run takes latest", done(start(parent, version=1))["result"]["outputs"]["child_rows"] == 101)
s.check("old version unchanged", api("GET", f"/workflows/{child}/versions/1")[1]["spec"]["variables"][0]["default"] == 0)

loop = load("m42_child_test.json")
loop["nodes"].append({"id": "back", "type": "call_workflow", "config": {"workflow_id": parent}})
code, body = api("POST", f"/workflows/{child}/validate", {"spec": loop})
s.check("circular call detected", any(e["code"] == "CIRCULAR_CALL" for e in body["errors"]), body)
print(f"{s.total - s.failed}/{s.total} passed"); sys.exit(1 if s.failed else 0)
