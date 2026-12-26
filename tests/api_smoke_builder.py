"""M45 AI Builder end to end against a running stack: builds, saves, runs and checks M45_AI_BUILDER_CUSTOMER_LOAD.
Needs: migrations, the demo databases, db/demo/m45_*_setup.sql, and an AI provider configured on the backend
(tests/mock_llm_server.py for a repeatable run). Creates a NEW test organisation each time.
Env: API, DFX_PG_HOST, DFX_MYSQL_HOST (hosts as the BACKEND sees them)."""
import json, os, sys, urllib.request
sys.path.insert(0, os.path.dirname(__file__))
from api_smoke_sessions_util import call, check, new_org, result

PG, MY = os.environ.get("DFX_PG_HOST", "postgres"), os.environ.get("DFX_MYSQL_HOST", "mysql")
NAME = "M45_AI_BUILDER_CUSTOMER_LOAD"
tok, org, ws = new_org("Builder")
auth = {"token": tok, "org": org}
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "AI Builder test (test data)"}, **auth)
for name, kind, host, port, db, user, ref in (
        ("db_CUSTOMER", "mysql", MY, 3306, "dfx_mysql_demo", "dfx_demo_user", "env:DFX_SECRET_DEMO_MYSQL"),
        ("db_POSTGRES", "postgres", PG, 5432, "dfx_demo", "dfx_demo_user", "env:DFX_SECRET_DEMO_PG"),
        ("db_ARCHIVE", "mysql", MY, 3306, "dfx_mysql_demo", "dfx_demo_user", "env:DFX_SECRET_DEMO_MYSQL")):
    s, r = call("POST", "/connections", {"workspace_id": ws, "name": name, "type": kind, "host": host, "port": port,
                                          "database": db, "user": user, "secret_ref": ref}, **auth)
    check(f"connection {name}", s == 201, (s, r))

messages, plan = [], None


def agent(path, extra):
    req = urllib.request.Request(os.environ.get("API", "http://localhost:8000/api/v1") + f"/projects/{proj['id']}/agent/{path}",
                                 data=json.dumps({"messages": messages, **extra}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}", "X-Org-Id": str(org)})
    with urllib.request.urlopen(req, timeout=300) as r:
        return [json.loads(x) for x in r.read().decode().splitlines()][-1]


def say(text):
    global plan
    messages.append({"role": "user", "content": text})
    r = agent("chat", {"plan": plan})
    messages.append({"role": "assistant", "content": r.get("reply") or r.get("text") or "-"})
    plan = r.get("plan", plan)
    return r


def build(**extra):
    global plan
    r = agent("build", {"plan": plan, **extra})
    plan = r.get("plan", plan)
    return r


def assets(kind):
    return call("GET", f"/projects/{proj['id']}/{kind}", **auth)[1]


r = say("Read customer records from MySQL, remove records where CUSTOMER_ID is null, filter active customers, calculate customer age "
        "using DATE_OF_BIRTH, perform a lookup against CUSTOMER_MASTER using CUSTOMER_ID, and load the final result into PostgreSQL CUSTOMER_TARGET.")
check("1 two MySQL connections: the Builder asks instead of guessing", r["type"] == "result" and not r["ready"] and any("db_CUSTOMER" in q["options"] for q in r["questions"]), r)
r = say("Use db_CUSTOMER")
check("2 design is valid and ready", r["ready"] and not r["errors"], r)
check("3 nothing is saved before approval", assets("mappings") == [])
r = build()
check("4 mapping built and validated", r["ok"], r)
m = assets("mappings")
check("5 exactly one mapping with the test name", [x["name"] for x in m] == [NAME], m)
s, full = call("GET", f"/mappings/{m[0]['id']}", **auth)
check("6 expected flow", [n["type"] for n in full["spec"]["nodes"]] == ["source", "filter", "filter", "expression", "lookup", "target"], full["spec"])
s, run = call("POST", f"/mappings/{m[0]['id']}/run", {"draft": True}, **auth)
written = run.get("result", {}).get("nodes", {}).get("tgt", {}).get("written")
check("7 the mapping runs: 4 rows written (6 rows, 1 null id, 1 inactive)", s == 200 and run["status"] == "succeeded" and written == 4, run)

r = say("Create a session for the customer mapping, and a second one")
check("8 session design ready", r["ready"] and not r["errors"], r)
r = build(publish=True)
check("9 sessions built", r["ok"] and len(assets("sessions")) == 2, r)
r = say("Create a workflow that executes the two sessions sequentially")
check("10 workflow design ready", r["ready"] and not r["errors"], r)
r = build(publish=True)
w = assets("workflows")
check("11 workflow built and validated", r["ok"] and [x["name"] for x in w] == ["wf_customer"], r)
s, wf = call("GET", f"/workflows/{w[0]['id']}", **auth)
check("12 tasks in order", [(e["from"], e["to"]) for e in wf["spec"]["edges"]] == [("start", "run_1"), ("run_1", "run_2"), ("run_2", "end")], wf["spec"])

r = say("Add a Sorter transformation before the target")
check("13 change is proposed and flagged as an overwrite", r["ready"] and r["changes"], r)
r = build()
check("14 refused without confirmation", not r["ok"] and "Confirm" in r["error"], r)
r = build(confirm=True, publish=True)
after = assets("mappings")
s, full = call("GET", f"/mappings/{m[0]['id']}", **auth)
check("15 same mapping, new revision, Sorter before target, no duplicates",
      r["ok"] and len(after) == 1 and full["revision"] == 2 and len(assets("sessions")) == 2 and len(assets("workflows")) == 1
      and [n["type"] for n in full["spec"]["nodes"]][-2:] == ["sorter", "target"], (r, full))
r = say("Create a mapping to load employee data from Oracle to PostgreSQL")
check("16 Oracle is reported as unsupported, nothing proposed", r["unsupported"] == ["Oracle source"] and not r["ready"], r)
result()
