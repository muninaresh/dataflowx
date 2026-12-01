"""Lookup, Window and Router through the running system: create, validate (fields, lookup columns, clear errors per node), publish, run,
read the per-group counts back.  Needs only the running stack.   Usage (from the project folder):   python3 tests/api_smoke_m12.py"""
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
email = f"m12-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"M12 Org {sfx}", "email": email, "display_name": "T", "password": PW}); assert s == 201, r
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); token, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "M12"}, token, org)
spec = json.load(open(os.path.join("samples", "m12_lookup_window_router.json")))


def create(name, sp):
    s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": name, "spec": sp}, token, org)
    assert s == 201, (s, m)
    return m


def validate(m):
    s, v = call("POST", f"/mappings/{m['id']}/validate", token=token, org=org)
    assert s == 200, (s, v)
    return v


m = create("Lookup window router", spec)
v = validate(m)
check("1a validation passes", v["valid"], v)
check("1b the lookup adds its return fields, the window its function fields, the router keeps them all",
      v["fields"]["lkp_customer"][-2:] == ["CUST_NAME", "CUST_STATUS"] and v["fields"]["win_orders"][-4:] == ["ORDER_NO", "PREV_AMOUNT", "RUNNING_TOTAL", "AVG_LAST_2"]
      and v["fields"]["rtr_size"] == v["fields"]["win_orders"], v["fields"])
check("1c the lookup source's columns come back for the designer's pickers", v["meta"]["lkp_customer"]["lookup_fields"][:2] == ["CUSTOMER_ID", "CUSTOMER_NAME"]
      and v["meta"]["lkp_customer"]["source_type"] == "csv", v.get("meta"))
s, an = call("POST", f"/mappings/{m['id']}/analyze", {"spec": spec}, token, org)
check("1d analyze (the unsaved draft) answers the same, with meta", s == 200 and an["valid"] and "lkp_customer" in an["meta"], (s, an))

bad = json.loads(json.dumps(spec))
bad["nodes"][3]["config"]["groups"][0]["conditions"][0]["expr"] = "NOPE > 1"
bad["nodes"][2]["config"]["functions"][1]["field"] = "MISSING"
bad["nodes"][1]["config"]["advanced_conditions"] = [{"expr": "CUSTOMER_ID = 1"}]
bad["nodes"][1]["config"]["override"] = "SELECT 1"
s, an = call("POST", f"/mappings/{m['id']}/analyze", {"spec": bad}, token, org)
errs = json.dumps(an.get("errors"))
check("2a router condition errors name the node, group and condition", s == 200 and not an["valid"] and "[rtr_size] group 'large' condition 1 uses unknown field 'NOPE'" in errs, (s, an))
check("2b a lookup override on a file source is refused with a plain message", "only works with a PostgreSQL lookup source" in errs, errs)
bad["nodes"][1]["config"].pop("override")
s, an = call("POST", f"/mappings/{m['id']}/analyze", {"spec": bad}, token, org)
errs = json.dumps(an.get("errors"))
check("2c an advanced condition without IN_ / LKP_ gets a hint", "write IN_CUSTOMER_ID for the incoming field or LKP_CUSTOMER_ID for the lookup column" in errs, errs)
check("2d a window function with an unknown input field is named", "[win_orders] function 'PREV_AMOUNT'" in errs and "MISSING" in errs, errs)

bad2 = json.loads(json.dumps(spec)); bad2["edges"][3]["from"] = "rtr_size.nope"
s, an = call("POST", f"/mappings/{m['id']}/analyze", {"spec": bad2}, token, org)
check("2e a link from an output the router does not have is refused, listing its outputs", "[rtr_size] has no output 'nope'; its outputs are ['default', 'large', 'refunded']" in json.dumps(an.get("errors")), an)

s, p = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, token, org); check("3 publish (the three transformations are versioned)", s == 201, (s, p))
s, run = call("POST", f"/mappings/{m['id']}/run", {}, token, org)
res = run.get("result", {}) if isinstance(run, dict) else {}
n = res.get("nodes", {})
check("4a run succeeds and every node balances", s == 200 and run["status"] == "succeeded" and res.get("balanced") is True, (s, run))
check("4b the router sent 3 / 1 / 5 rows to large / refunded / default", n["rtr_size"]["details"]["groups"] == {"default": 5, "large": 3, "refunded": 1}, n.get("rtr_size"))
check("4c lookup counters: 8 lookup rows loaded, 8 orders matched, 1 not", n["lkp_customer"]["details"]["lookup_rows"] == 8 and n["lkp_customer"]["details"]["matched"] == 8 and n["lkp_customer"]["details"]["unmatched"] == 1, n.get("lkp_customer"))
check("4d window counters: all 9 rows windowed", n["win_orders"]["details"]["windowed_rows"] == 9 and n["win_orders"]["rows_out"] == 9, n.get("win_orders"))
s, ex = call("GET", f"/executions/{run['execution_id']}", token=token, org=org)
check("5 the run is read back from the history with the router's per-group counts", s == 200 and ex["result"]["nodes"]["rtr_size"]["details"]["groups"]["large"] == 3, (s, ex))

print("\nALL PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
