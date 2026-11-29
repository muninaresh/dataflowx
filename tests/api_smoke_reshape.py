"""Pivot and Unpivot through the running system: create, validate (schema propagation + clear errors), publish (versioning),
run, read back from history.  Needs only the running stack.   Usage (from the project folder):   python3 tests/api_smoke_reshape.py"""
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
email = f"reshape-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"Reshape Org {sfx}", "email": email, "display_name": "T", "password": PW}); assert s == 201, r
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); token, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "Reshape"}, token, org)
spec = json.load(open(os.path.join("samples", "orders_pivot.json")))

s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Orders pivot", "spec": spec}, token, org); check("1 create the pivot / unpivot mapping", s == 201, (s, m))
s, v = call("POST", f"/mappings/{m['id']}/validate", token=token, org=org)
check("2a validation passes; the output schema comes from the configured pivot columns and the unpivot names",
      s == 200 and v["valid"] and v["fields"]["pivot_status"] == ["CUSTOMER_ID", "PAID_AMOUNT", "REFUNDED_AMOUNT"]
      and v["fields"]["unpiv_status"] == ["CUSTOMER_ID", "STATUS", "AMOUNT"], (s, v))

bad = json.loads(json.dumps(spec)); bad["nodes"][1]["config"].update({"pivot_key": "NOPE", "function": "median"})
s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Broken reshape", "spec": bad}, token, org)
s, v2 = call("POST", f"/mappings/{m2['id']}/validate", token=token, org=org)
errs = json.dumps(v2.get("errors"))
check("2b invalid settings give clear errors naming the node", s == 200 and not v2["valid"] and "[pivot_status]" in errs and "NOPE" in errs and "median" in errs, (s, v2))
bad2 = json.loads(json.dumps(spec)); bad2["nodes"][3]["config"].update({"columns": ["PAID_AMOUNT", "PAID_AMOUNT"], "id_columns": ["PAID_AMOUNT"]})
s, m3 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Broken unpivot", "spec": bad2}, token, org)
s, v3 = call("POST", f"/mappings/{m3['id']}/validate", token=token, org=org)
check("2c invalid unpivot settings are reported with the node name", s == 200 and not v3["valid"] and "[unpiv_status]" in json.dumps(v3.get("errors")), (s, v3))

s, p = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, token, org); check("3 publish (the pivot / unpivot settings are versioned)", s == 201, (s, p))
s, run = call("POST", f"/mappings/{m['id']}/run", {}, token, org)
res = run.get("result", {}) if isinstance(run, dict) else {}
n = res.get("nodes", {})
check("4a run succeeds and every node balances", s == 200 and run["status"] == "succeeded" and res.get("balanced") is True, (s, run))
check("4b pivot: 9 rows into 7 groups; unpivot: 7 rows into 14", n["pivot_status"]["rows_in"] == 9 and n["pivot_status"]["rows_out"] == 7 and n["unpiv_status"]["rows_out"] == 14, n)
check("4c pivot details are recorded", n["pivot_status"]["details"]["groups"] == 7 and n["pivot_status"]["details"]["pivoted_rows"] == 9, n["pivot_status"])
s, ex = call("GET", f"/executions/{run['execution_id']}", token=token, org=org)
check("5 run history keeps the details", s == 200 and ex["result"]["nodes"]["pivot_status"]["details"]["groups"] == 7, (s, ex))
print("\nALL RESHAPE CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
