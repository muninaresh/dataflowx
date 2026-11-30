"""Flatten / Explode through the running system: the structure-inference endpoint, validation (field propagation, combine rules),
save / publish / run of samples/orders_flatten.json and the run statistics.
Needs only the running stack (no database changes).   Usage (from the project folder):   python3 tests/api_smoke_flatten.py"""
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
email = f"flatten-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"Flatten Org {sfx}", "email": email, "display_name": "F", "password": PW}); assert s == 201, r
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); token, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "Flatten"}, token, org)
spec = json.load(open(os.path.join("samples", "orders_flatten.json")))

sample = {"order_id": 1, "customer": {"id": 1, "address": {"city": "NY"}}, "items": [{"product": "L", "quantity": 1}], "tags": ["a"]}
s, inf = call("POST", "/transformations/flatten/infer", {"samples": [json.dumps(sample)], "explode": ["items"], "delimiter": "_"}, token, org)
check("1a infer: columns, arrays and a tree come back", s == 200 and [c["name"] for c in inf["columns"]] == ["order_id", "customer_id", "customer_address_city", "items_product", "items_quantity"]
      and {a["path"] for a in inf["arrays"]} == {"items", "tags"} and inf["tree"]["kind"] == "object", (s, inf))
s, bad = call("POST", "/transformations/flatten/infer", {"samples": ["{oops"]}, token, org)
check("1b infer: an unreadable sample is reported, not a server error", s == 200 and bad["errors"] and bad["documents"] == 0, (s, bad))
s, big = call("POST", "/transformations/flatten/infer", {"samples": []}, token, org)
check("1c infer: no samples is refused", s == 422, (s, big))
s, anon = call("POST", "/transformations/flatten/infer", {"samples": ["{}"]})
check("1d infer: needs a signed-in user", s in (401, 403), (s, anon))

s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Orders flatten", "spec": spec}, token, org); check("2 create the mapping", s == 201, (s, m))
s, v = call("POST", f"/mappings/{m['id']}/validate", token=token, org=org)
check("3a validation propagates the output fields (kept field, flattened columns, element columns, index)",
      s == 200 and v["valid"] and v["fields"]["flat_orders"] == ["order_id", "customer_id", "customer_name", "customer_address_city", "customer_address_country", "product", "quantity", "line_no"], (s, v))

broken = json.loads(json.dumps(spec)); broken["nodes"][1]["config"]["explode"].append({"path": "tags"})
s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Two arrays no combine", "spec": broken}, token, org)
s, v2 = call("POST", f"/mappings/{m2['id']}/validate", token=token, org=org)
check("3b two arrays without a combine setting are refused with the options named", s == 200 and not v2["valid"] and "config.combine" in json.dumps(v2["errors"]) and "cartesian" in json.dumps(v2["errors"]), (s, v2))

dup = json.loads(json.dumps(spec)); dup["nodes"][1]["config"]["columns"].append({"path": "x", "name": "product"})
s, m3 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Duplicate name", "spec": dup}, token, org)
s, v3 = call("POST", f"/mappings/{m3['id']}/validate", token=token, org=org)
check("3c a duplicate output column name is refused", s == 200 and not v3["valid"] and "same name as another output column" in json.dumps(v3["errors"]), (s, v3))

s, p = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, token, org); check("4 publish", s == 201, (s, p))
s, run = call("POST", f"/mappings/{m['id']}/run", {}, token, org)
res = run.get("result", {}) if isinstance(run, dict) else {}
f = res.get("nodes", {}).get("flat_orders", {})
check("5a run succeeds with one warning (the malformed JSON record is rejected)", s == 200 and run["status"] == "succeeded_with_warnings" and res.get("rejected_total") == 1, (s, run))
check("5b 4 records in, 4 rows out (2 items + the kept empty order + 1 item), balanced", f.get("rows_in") == 4 and f.get("rows_out") == 4 and f.get("balanced") is True and res.get("balanced") is True, f)
check("5c flatten details are recorded", f.get("details", {}).get("empty_arrays") == 1 and f["details"]["malformed_records"] == 1 and f["details"]["rows_generated"] == 4, f)
s, ex = call("GET", f"/executions/{run['execution_id']}", token=token, org=org)
check("6 run history keeps the flatten details", s == 200 and ex["result"]["nodes"]["flat_orders"]["details"]["rows_generated"] == 4, (s, ex))
print("\nALL FLATTEN CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
