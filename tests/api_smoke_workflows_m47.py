"""M47 end to end against a running stack (migration 015; DFX_TASK_POLICY set on the server):
   API=http://localhost:8000/api/v1 python3 tests/api_smoke_workflows_m47.py"""
import json, sys, time, types
from pathlib import Path
s = types.ModuleType("helpers"); s.__file__ = str(Path(__file__).with_name("api_smoke_workflows.py"))
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__)

api = s.account("m47")
load = lambda: json.loads((Path(__file__).resolve().parent.parent / "samples/m47_shell_python_integration_test.json").read_text())
_, ws = api("GET", "/workspaces")
_, p = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M47"})
st, envs = api("GET", "/task-environments")
s.check("an execution environment is offered", st == 200 and envs["enabled"] and envs["environments"][0]["name"] == "standard", envs)
s.check("no server paths or secret references are sent", "/bin/" not in json.dumps(envs) and "env:DFX" not in json.dumps(envs))

spec = load()
st, w = api("POST", f"/projects/{p['id']}/workflows", {"name": "WF_M47_SHELL_PYTHON_INTEGRATION_TEST", "spec": spec})
s.check("test workflow created", st == 201, w)
wid = w["id"]
back = api("GET", f"/workflows/{wid}")[1]["spec"]
s.check("configuration survives save and reopen", back == spec)
check = api("POST", f"/workflows/{wid}/validate", {"spec": spec})[1]
s.check("valid", check["errors"] == [], check)


def start(sp=None, params=None):
    if sp is not None:
        st_, r = api("PUT", f"/workflows/{wid}", {"spec": sp})
        assert st_ == 200, r
    return api("POST", f"/workflows/{wid}/run", {"params": params or {}})


def run(sp=None, params=None):
    st_, r = start(sp, params)
    return s.wait_run(api, r["run_id"], 90) if st_ < 300 else {"status": "refused", "http": st_, "detail": r, "result": {}}


def tasks(run_id):
    rows = api("GET", f"/task-executions?run_id={run_id}")[1]
    return [api("GET", f"/task-executions/{t['id']}")[1] for t in sorted(rows, key=lambda t: t["started_at"])]


r = run()
out = r["result"].get("outputs", {})
s.check("integration run succeeds", r["status"] == "succeeded", r)
s.check("parameter in, result out", out.get("calculated") == 200 and out.get("received") == "hello from WF_M47", out)
t = tasks(r["id"])
s.check("two task executions recorded", [x["task_type"] for x in t] == ["shell_task", "python_task"], t)
s.check("shell: stdout, exit code, times", "M47 shell task: hello from WF_M47" in t[0]["stdout"] and t[0]["exit_code"] == 0
        and t[0]["started_at"] and t[0]["finished_at"] and t[0]["duration_ms"] >= 0 and t[0]["environment"] == "standard", t[0])
s.check("python: stdout and stderr captured separately", "Welcome" in t[1]["stdout"] and "diagnostic" in t[1]["stderr"], t[1])
s.check("monitor names the workflow and task", (t[1]["workflow_name"], t[1]["task_name"]) == ("WF_M47_SHELL_PYTHON_INTEGRATION_TEST", "Python Task"), t[1])
r2 = run(params={"input_value": 7, "test_message": "x; id $(id)"})
s.check("run parameters reach the tasks, as data only", r2["status"] == "succeeded" and r2["result"]["outputs"]["calculated"] == 14
        and r2["result"]["outputs"]["received"] == "x; id $(id)", r2)


def variant(shell=None, python=None, params=None):
    sp = load()
    n = {x["id"]: x for x in sp["nodes"]}
    n["shell"]["config"].update(shell or {})
    n["python"]["config"].update(python or {})
    if params is not None:
        sp["parameters"] = params
    return sp


def refused(sp):
    r_ = run(sp)
    codes = {i["code"] for i in (r_.get("detail", {}).get("detail") or {}).get("issues", [])} if r_["status"] == "refused" else set()
    return codes


def failed(sp, code):
    r_ = run(sp)
    errors = r_["result"].get("errors", [])
    return r_["status"] == "failed" and errors and errors[0]["code"] == code, r_


s.check("01 invalid command is refused before the run", "COMMAND_NOT_ALLOWED" in refused(variant(shell={"command": "nonsense"})))
ok, d = failed(variant(shell={"command": "false", "outputs": []}), "TASK_FAILED"); s.check("02 non-zero exit code fails the run", ok, d)
t = tasks(d["id"]); s.check("   ...with exit code recorded and downstream not run", t[0]["exit_code"] == 1 and len(t) == 1 and d["result"]["nodes"]["python"]["status"] != "completed", t)
ok, d = failed(variant(shell={"command": "sleep 30", "timeout_seconds": 1, "outputs": []}), "TASK_TIMEOUT"); s.check("03 shell timeout", ok and tasks(d["id"])[0]["status"] == "timed_out", d)
s.check("04 invalid Python syntax is refused", "PYTHON_SYNTAX" in refused(variant(python={"code": "def (:"})))
ok, d = failed(variant(python={"code": "raise ValueError('detail-x')", "outputs": []}), "TASK_FAILED")
s.check("05 Python exception: in stderr, not in the run log", ok and "detail-x" in tasks(d["id"])[1]["stderr"] and "detail-x" not in json.dumps(d), d)
ok, d = failed(variant(python={"code": "import time; time.sleep(30)", "timeout_seconds": 1, "outputs": []}), "TASK_TIMEOUT"); s.check("06 Python timeout", ok, d)
params = load()["parameters"]; params[0]["default"] = ""
ok, d = failed(variant(params=params, shell={"command": "true"}), "MISSING_INPUT")
s.check("07 missing workflow input", ok, d)
s.check("08 invalid script path", "SCRIPT_NOT_FOUND" in refused(variant(python={"source": "file", "script_path": "gone.py"}))
        and "PATH_NOT_ALLOWED" in refused(variant(python={"source": "file", "script_path": "../x.py"})))
s.check("09 unauthorised command", "COMMAND_NOT_ALLOWED" in refused(variant(shell={"command": "rm -rf /tmp/x"}))
        and "COMMAND_NOT_ALLOWED" in refused(variant(shell={"command_type": "inline", "command": "id"})))
ok, d = failed(variant(python={"code": "open('/etc/passwd').read()", "outputs": []}), "TASK_FAILED")
s.check("10 unauthorised file access", ok and "PermissionError" in tasks(d["id"])[1]["stderr"], d)
ok, d = failed(variant(shell={"command": "false", "retries": 2, "retry_interval_seconds": 1, "outputs": []}), "TASK_FAILED")
s.check("11 retries: three attempts recorded", ok and [x["attempt"] for x in tasks(d["id"])] == [1, 2, 3], d)
r = run(variant(shell={"command": "false", "continue_on_error": True}))
s.check("12 continue on error: downstream runs, validation takes the False path",
        r["result"]["nodes"]["python"]["status"] == "completed" and r["result"]["nodes"]["invalid"]["status"] == "failed", r)

# ---- stop / terminate, history, access
slow = variant(shell={"command": "sleep 40", "timeout_seconds": 60, "outputs": []})
_, started = start(slow)
for _ in range(100):
    if api("GET", f"/task-executions?run_id={started['run_id']}")[1]:
        break
    time.sleep(0.1)
s.check("a running task is visible", api("GET", f"/task-executions?run_id={started['run_id']}")[1][0]["status"] == "running")
asked = time.time()
api("POST", f"/workflow-runs/{started['run_id']}/terminate")
r = s.wait_run(api, started["run_id"], 30)
s.check("Terminate stops the script", r["status"] == "terminated" and time.time() - asked < 15 and tasks(started["run_id"])[0]["status"] == "cancelled", r)
start(load())
st, _ = api("GET", "/task-executions?status=failed")
s.check("history can be filtered by status", st == 200 and _ and all(x["status"] == "failed" for x in _))
other = s.account("m47other")
s.check("another organisation sees nothing", other("GET", "/task-executions")[1] == [] and other("GET", f"/task-executions/{t[0]['id']}")[0] == 404)
print(f"{s.total - s.failed}/{s.total} passed"); sys.exit(1 if s.failed else 0)
