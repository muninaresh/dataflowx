"""Runs the orders sample (join, aggregate, sort) through the running system: create, validate, publish, run, history.
Needs only the running stack (no database changes in this update).   Usage (from the project folder):   python3 tests/api_smoke_transforms.py"""
import json, os, sys, urllib.request, urllib.error, uuid

BASE = os.environ.get("API", "http://localhost:8000/api/v1")
PW = "smoke-test-password-1"
failed = 0


def call(method, path, body=None, token=None, org=None):
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    if org: headers["X-Org-Id"] = str(org)
    req = urllib.request.Request(BASE + path, method=method, headers=headers, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw.decode(errors="replace")


def check(label, cond, detail=""):
    global failed
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:600]}"))
    if not cond: failed += 1


sfx = uuid.uuid4().hex[:8]
email = f"transforms-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"Transforms Org {sfx}", "email": email, "display_name": "T", "password": PW}); assert s == 201, r
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); token, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "Transformations"}, token, org)
spec = json.load(open(os.path.join("samples", "orders_report.json")))

s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Orders report", "spec": spec}, token, org); check("1 create the orders report mapping", s == 201, (s, m))
s, v = call("POST", f"/mappings/{m['id']}/validate", token=token, org=org)
check("2a validation passes and propagates fields through the join, aggregate and sort",
      s == 200 and v["valid"] and v["fields"]["join_customers"] == ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS", "cust_CUSTOMER_ID", "CUSTOMER_NAME", "cust_STATUS", "BALANCE", "SIGNUP_DATE"]
      and v["fields"]["agg_totals"] == ["CUSTOMER", "TOTAL_PAID", "ORDERS"], (s, v))

broken = json.loads(json.dumps(spec)); broken["edges"] = [e for e in broken["edges"] if not e["to"].endswith("join_customers.right")]
s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Broken join", "spec": broken}, token, org)
s, v2 = call("POST", f"/mappings/{m2['id']}/validate", token=token, org=org)
check("2b a join with a missing input is reported with the port name", s == 200 and not v2["valid"] and "port 'right'" in json.dumps(v2["errors"]), (s, v2))

s, p = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, token, org); check("3 publish", s == 201, (s, p))
s, run = call("POST", f"/mappings/{m['id']}/run", {}, token, org)
res = run.get("result", {}) if isinstance(run, dict) else {}
n = res.get("nodes", {})
check("4a run succeeds with warnings (two customer rows are rejected at the source)", s == 200 and run["status"] == "succeeded_with_warnings" and res.get("rejected_total") == 2, (s, run))
check("4b join: 14 rows in (8 left + 6 right), 6 out, 2 dropped", n["join_customers"]["rows_in"] == 14 and n["join_customers"]["rows_out"] == 6 and n["join_customers"]["filtered"] == 2, n.get("join_customers"))
check("4c aggregate: 6 rows into 4 groups; sort: 4 rows; target: 4 written", n["agg_totals"]["rows_out"] == 4 and n["srt_totals"]["rows_out"] == 4 and n["tgt_totals"]["written"] == 4, n)
check("4d every node balances and the flow order is recorded", res.get("balanced") is True and res["node_order"][0] in ("src_orders", "src_customers"), res)
check("4e join details are recorded", n["join_customers"]["details"]["pairs"] == 6 and n["join_customers"]["details"]["right_unmatched"] == 2, n["join_customers"])
s, ex = call("GET", f"/executions/{run['execution_id']}", token=token, org=org)
check("5 run history keeps the details (stored and read back from the database)", s == 200 and ex["result"]["nodes"]["agg_totals"]["details"] == {"groups": 4, "grouped_rows": 6}, (s, ex))
print("\nALL TRANSFORM CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
