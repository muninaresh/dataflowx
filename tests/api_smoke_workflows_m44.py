"""M44 end to end against a running stack (no new migration):  API=http://localhost:8000/api/v1 python3 tests/api_smoke_workflows_m44.py
Creates its own organisation and project. The server's data folder must be samples/."""
import json, sys, types
from pathlib import Path
s = types.ModuleType("helpers"); s.__file__ = str(Path(__file__).with_name("api_smoke_workflows.py"))
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__)

api = s.account("m44")
load = lambda n: json.loads((s.SAMPLES / n).read_text())
_, ws = api("GET", "/workspaces")
_, p = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M44"})
folder = lambda name, parent=None: api("POST", f"/projects/{p['id']}/folders", {"name": name, "parent_id": parent})[1]["id"]
prod = folder("Production"); finance = folder("Finance", prod)
mapping = lambda name: api("POST", f"/projects/{p['id']}/mappings", {"name": name, "spec": load("customer_load.json")})[1]["id"]
session = lambda name, m: api("POST", f"/projects/{p['id']}/sessions", {"name": name, "mapping_id": m, "folder_id": finance})[1]["id"]
m_pub, m_draft = mapping("Customers"), mapping("Draft mapping")
s.check("publish mapping", api("POST", f"/mappings/{m_pub}/publish", {"label": "v1"})[0] == 201)
good, draft = session("Load_Customer_Data", m_pub), session("Not_Published", m_draft)
listed = {x["id"]: x for x in api("GET", f"/projects/{p['id']}/sessions")[1]}
s.check("session list says which version would run", (listed[good]["published_label"], listed[draft]["published_label"], listed[good]["folder_id"]) == ("v1", None, finance), listed)

spec = load("m44_orchestration_test.json")
node = lambda sp, i: next(n for n in sp["nodes"] if n["id"] == i)
node(spec, "load")["config"].update(session_id=good, session_name="Load_Customer_Data", folder_id=finance, folder_path="Workflows / Production / Finance")
st, w = api("POST", f"/projects/{p['id']}/workflows", {"name": "M44_Workflow_Orchestration_Enhancements_Test", "spec": spec})
s.check("test workflow created", st == 201, w)
wid = w["id"]
back = api("GET", f"/workflows/{wid}")[1]["spec"]
s.check("definition survives save and reopen", back["nodes"] == spec["nodes"] and back["edges"] == spec["edges"] and back["layout"] == spec["layout"])

check = lambda sp: api("POST", f"/workflows/{wid}/validate", {"spec": sp})[1]
s.check("valid, without warnings", (check(spec)["errors"], check(spec)["warnings"]) == ([], []), check(spec))
def changed(i, **cfg):
    sp = json.loads(json.dumps(spec)); node(sp, i)["config"].update(cfg); return check(sp)
codes = lambda r, k="errors": [(x["node"], x["code"]) for x in r[k]]
s.check("unpublished session is a warning, not a new error", codes(changed("load", session_id=draft), "warnings") == [("load", "UNPUBLISHED_SESSION")] and not changed("load", session_id=draft)["errors"])
s.check("no session selected", ("load", "MISSING") in codes(changed("load", session_id="")))
s.check("unknown session", ("load", "BAD_REFERENCE") in codes(changed("load", session_id="nonsense")))
for label, target in (("missing", "nowhere"), ("empty", ""), ("self", "goto"), ("Start", "start"), ("a loop body", "w_step")):
    s.check(f"Go To {label} target is refused", ("goto", "BAD_JUMP") in codes(changed("goto", target=target)), changed("goto", target=target)["errors"])

def run(**params):
    st_, r = api("POST", f"/workflows/{wid}/run", {"params": params})
    return s.wait_run(api, r["run_id"], 90) if st_ < 300 else {"status": f"refused {r}", "result": {}}
r = run()
out = r["result"].get("outputs", {})
s.check("run succeeds", r["status"].startswith("succeeded"), r.get("result"))
s.check("parallel branches, switch, loops and Go To path", out.get("route") == "high" and out.get("records") == 3 and out.get("w") == 3 and out.get("u") == 2 and out.get("extra") == "skipped", out)
s.check("Run Session ran the published mapping", str(out.get("load_status")).startswith("succeeded"), out)
for priority, want in (("medium", "medium"), ("low", "low"), ("zzz", "other")):
    s.check(f"switch takes the {want} case", run(priority=priority)["result"].get("outputs", {}).get("route") == want)
s.check("decision False path runs the extra step", run(skip_extra=False)["result"].get("outputs", {}).get("extra") == "ran")
print(f"{s.total - s.failed}/{s.total} passed"); sys.exit(1 if s.failed else 0)
