"""Runs the Data Validation sample through the running system: create, validate (per-port field names), publish, run, history.
Needs only the running stack (no database changes).   Usage (from the project folder):   python3 tests/api_smoke_validation.py"""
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
email = f"validation-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"Validation Org {sfx}", "email": email, "display_name": "V", "password": PW}); assert s == 201, r
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); token, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "Validation"}, token, org)
spec = json.load(open(os.path.join("samples", "customer_validation.json")))
META = ["VALIDATION_STATUS", "VALIDATION_ERROR_COUNT", "VALIDATION_FAILED_RULES", "VALIDATION_FAILED_COLUMNS", "VALIDATION_MESSAGES"]
BASE_FIELDS = ["CUSTOMER_ID", "CUSTOMER_NAME", "STATUS", "BALANCE", "SIGNUP_DATE"]

s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Customer validation", "spec": spec}, token, org); check("1 create the validation mapping", s == 201, (s, m))
s, v = call("POST", f"/mappings/{m['id']}/validate", token=token, org=org)
check("2a validation passes", s == 200 and v["valid"], (s, v))
check("2b the valid output keeps the incoming fields, the invalid output adds the validation columns",
      v["fields"]["dv_customers"] == BASE_FIELDS and v["port_fields"] == {"dv_customers.invalid": BASE_FIELDS + META} and v["fields"]["tgt_invalid"] == BASE_FIELDS + META and v["fields"]["tgt_valid"] == BASE_FIELDS, v)

bad_rule = json.loads(json.dumps(spec))
dv = next(n for n in bad_rule["nodes"] if n["type"] == "data_validation")
dv["config"]["rules"].append({"name": "evil", "type": "regex", "column": "STATUS", "pattern": "(a+)+$"})
dv["config"]["rules"].append({"name": "ghost", "type": "null_check", "column": "NO_SUCH_COLUMN"})
s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Bad rules", "spec": bad_rule}, token, org)
s, v2 = call("POST", f"/mappings/{m2['id']}/validate", token=token, org=org)
msgs = json.dumps(v2.get("errors"))
check("2c a runaway regular expression and an unknown column are reported with the rule name", s == 200 and not v2["valid"] and "rule 'evil'" in msgs and "take forever" in msgs and "rule 'ghost': column 'NO_SUCH_COLUMN'" in msgs, (s, v2))
s, an = call("POST", f"/mappings/{m2['id']}/analyze", {"spec": bad_rule}, token, org)
check("2d analyze still returns the field names (the designer needs them while editing)", s == 200 and an["fields"]["src_customers"] == BASE_FIELDS, (s, an))

s, p = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, token, org); check("3 publish", s == 201, (s, p))
s, run = call("POST", f"/mappings/{m['id']}/run", {}, token, org)
res = run.get("result", {}) if isinstance(run, dict) else {}
n = res.get("nodes", {})
d = n.get("dv_customers", {}).get("details", {})
check("4a run succeeds", s == 200 and run["status"] == "succeeded", (s, run))
check("4b 8 records checked: 6 valid, 2 invalid, both routed", d.get("rows_checked") == 8 and d.get("rows_valid") == 6 and d.get("rows_invalid") == 2 and d.get("rows_to_invalid_output") == 2, d)
check("4c each target received its share", n["tgt_valid"]["written"] == 6 and n["tgt_invalid"]["written"] == 2, n)
check("4d every node balances", res.get("balanced") is True, res)
check("4e failures are counted per rule", d.get("rule_failed:balance_is_number") == 1 and d.get("rule_failed:signup_is_date") == 1, d)
s, ex = call("GET", f"/executions/{run['execution_id']}", token=token, org=org)
check("5 run history keeps the validation statistics", s == 200 and ex["result"]["nodes"]["dv_customers"]["details"]["rows_invalid"] == 2, (s, ex))
print("\nALL VALIDATION CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
