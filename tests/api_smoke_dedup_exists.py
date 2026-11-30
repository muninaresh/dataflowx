"""Runs the Deduplicate + Row Existence sample through the running system: create, validate (good and broken), publish, run, history.
Needs only the running stack (no database changes).   Usage (from the project folder):   python3 tests/api_smoke_dedup_exists.py"""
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
email = f"dedup-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"Dedup Org {sfx}", "email": email, "display_name": "T", "password": PW}); assert s == 201, r
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); token, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "Dedup and existence"}, token, org)
spec = json.load(open(os.path.join("samples", "customer_dedup_exists.json")))
mk = lambda name, sp: call("POST", f"/projects/{proj['id']}/mappings", {"name": name, "spec": sp}, token, org)
validate = lambda mid: call("POST", f"/mappings/{mid}/validate", token=token, org=org)

s, m = mk("Customer dedup + exists", spec); check("1 create the mapping", s == 201, (s, m))
s, v = validate(m["id"])
check("2a validation passes; fields propagate through both new nodes (reference fields never leave Row Existence)",
      s == 200 and v["valid"] and v["fields"]["dedup_latest"] == ["CUSTOMER_ID", "EMAIL", "UPDATED_AT", "BALANCE"] and v["fields"]["exists_not_blocked"] == ["CUSTOMER_ID", "EMAIL", "UPDATED_AT", "BALANCE"], (s, v))

broken = json.loads(json.dumps(spec)); broken["edges"] = [e for e in broken["edges"] if not e["to"].endswith("exists_not_blocked.reference")]
s, m2 = mk("Missing reference", broken); s, v2 = validate(m2["id"])
check("2b a Row Existence without its reference input is reported with the port name", s == 200 and not v2["valid"] and "port 'reference'" in json.dumps(v2["errors"]), (s, v2))

unlinked = json.loads(json.dumps(spec)); unlinked["edges"] = [e for e in unlinked["edges"] if e["from"] != "dedup_latest.duplicates"]; unlinked["nodes"] = [n for n in unlinked["nodes"] if n["id"] != "tgt_duplicates"]
s, m3 = mk("Route without link", unlinked); s, v3 = validate(m3["id"])
check("2c routing duplicates without linking the output is reported for the node", s == 200 and not v3["valid"] and "[dedup_latest] duplicate_rows is 'route': link the 'duplicates' output" in json.dumps(v3["errors"]), (s, v3))

wrong = json.loads(json.dumps(spec)); [n for n in wrong["nodes"] if n["id"] == "exists_not_blocked"][0]["config"]["conditions"][0]["reference"] = "NOPE"
s, m4 = mk("Unknown field", wrong); s, v4 = validate(m4["id"])
check("2d a condition on a missing reference field names the node and the input", s == 200 and not v4["valid"] and "[exists_not_blocked] condition 1: field 'NOPE' does not exist on the reference input" in json.dumps(v4["errors"]), (s, v4))

s, p = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, token, org); check("3 publish", s == 201, (s, p))
s, run = call("POST", f"/mappings/{m['id']}/run", {}, token, org)
res = run.get("result", {}) if isinstance(run, dict) else {}
n = res.get("nodes", {})
check("4a run succeeds", s == 200 and run["status"] == "succeeded", (s, run))
d, x = n.get("dedup_latest", {}), n.get("exists_not_blocked", {})
check("4b deduplicate: 8 rows in, 6 kept, 2 duplicates routed", (d.get("rows_in"), d.get("rows_out")) == (8, 6) and d["details"]["rows_routed"] == 2 and d["details"]["duplicate_groups"] == 2, d)
check("4c row existence: 6 primary + 4 reference rows in, 4 out, 2 removed by Not Exists, hash strategy",
      (x.get("rows_in"), x.get("rows_out"), x.get("filtered")) == (10, 4, 2) and x["details"]["strategy"] == "hash_set" and x["details"]["matched"] == 2, x)
check("4d targets: 4 clean rows and 2 duplicate rows written", n["tgt_clean"]["written"] == 4 and n["tgt_duplicates"]["written"] == 2, n)
check("4e every node balances", res.get("balanced") is True, res)
s, ex = call("GET", f"/executions/{run['execution_id']}", token=token, org=org)
check("5 run history keeps the statistics of both nodes", s == 200 and ex["result"]["nodes"]["exists_not_blocked"]["details"]["reference_keys"] == 3 and ex["result"]["nodes"]["dedup_latest"]["details"]["distinct_keys"] == 6, (s, ex))
print("\nALL DEDUP / EXISTENCE CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
