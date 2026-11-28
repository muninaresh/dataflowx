"""Checks the designer's support endpoints: the function list and the analysis of an UNSAVED mapping.
Needs only the running stack (no database changes).   Usage (from the project folder):   python3 tests/api_smoke_designer.py"""
import copy, json, os, sys, urllib.request, urllib.error, uuid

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


def new_org(tag):
    sfx = uuid.uuid4().hex[:8]
    email = f"{tag.lower()}-{sfx}@test.example"
    s, r = call("POST", "/auth/register", {"org_name": f"{tag} Org {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"]


spec = json.load(open(os.path.join("samples", "orders_report.json")))
ta, org_a, ws_a = new_org("Alpha")
s, proj = call("POST", "/projects", {"workspace_id": ws_a, "name": "Designer support"}, ta, org_a)
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Orders", "spec": spec}, ta, org_a)

s, f = call("GET", "/functions"); check("1a function list needs a login (401)", s == 401, s)
s, f = call("GET", "/functions", token=ta)
names = [x["name"] for x in f["functions"]] if s == 200 else []
expected_groups = {"String", "Number", "Math", "Date and time", "Conversion", "Checks", "Conditional", "Empty values", "Encoding", "Errors"}
check("1b about 100 documented functions across the ten groups", s == 200 and len(names) >= 95 and {x["category"] for x in f["functions"]} == expected_groups, (s, len(names)))
check("1d the names the designer needs are there", {"UPPER", "DECODE", "ADD_MONTHS", "TO_CHAR", "ERROR", "SPLIT_PART", "MD5", "NVL2"} <= set(names), names)
check("1c each function has a signature, description and example", all(x["signature"] and x["description"] and x["example"] for x in f["functions"]) and len(f["operators"]) >= 5, f)
check("1d system variables are listed, from the engine's own list", s == 200 and [v["name"] for v in f.get("system_variables", [])] == ["$RUN_START", "$RUN_DATE"] and all(v["type"] and v["description"] for v in f["system_variables"]), f.get("system_variables"))

s, rev0 = call("GET", f"/mappings/{m['id']}/revisions", token=ta, org=org_a)
s, a = call("POST", f"/mappings/{m['id']}/analyze", {"spec": spec}, ta, org_a)
check("2a analysis of a good unsaved mapping: valid, with the fields at every node",
      s == 200 and a["valid"] and a["fields"]["src_orders"] == ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"] and a["fields"]["agg_totals"] == ["CUSTOMER", "TOTAL_PAID", "ORDERS"], (s, a))

half = copy.deepcopy(spec)
half["nodes"] = [n if n["id"] != "join_customers" else {**n, "config": {"join_type": "inner"}} for n in half["nodes"]]   # join condition not filled in yet
s, b = call("POST", f"/mappings/{m['id']}/analyze", {"spec": half}, ta, org_a)
check("2b a half-finished mapping still reports the fields upstream of the gaps",
      s == 200 and not b["valid"] and b["fields"]["src_customers"] == ["CUSTOMER_ID", "CUSTOMER_NAME", "STATUS", "BALANCE", "SIGNUP_DATE"] and b["fields"]["flt_paid"] == ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS"] and b["fields"]["join_customers"] is None, (s, b))
check("2c ...and says what is missing (nodes after a broken one are checked once it is fixed)", "conditions" in json.dumps(b["errors"]), b["errors"])

s, c = call("POST", f"/mappings/{m['id']}/analyze", {"spec": {"spec_version": "1.0", "nodes": [{"id": "j", "type": "joiner", "config": {"conditions": "nonsense"}}, {"id": "a", "type": "aggregator", "config": {"group_by": "x", "aggregates": [1]}}], "edges": []}}, ta, org_a)
check("2d malformed settings give messages, never a server error", s == 200 and not c["valid"] and c["errors"], (s, c))
s, _ = call("POST", f"/mappings/{m['id']}/analyze", {"spec": {"nodes": "x", "edges": []}}, ta, org_a); check("2e a spec without node and edge lists -> 422", s == 422, s)
s, _ = call("POST", f"/mappings/{m['id']}/analyze", {"spec": {"nodes": ["x" * 600000], "edges": []}}, ta, org_a); check("2f an oversized spec -> 422", s == 422, s)
s, rev1 = call("GET", f"/mappings/{m['id']}/revisions", token=ta, org=org_a)
check("3 analysing never saves anything (same revisions as before)", len(rev1) == len(rev0) == 1, (len(rev0), len(rev1)))

s, v = call("POST", f"/mappings/{m['id']}/validate", token=ta, org=org_a); check("4 validation of the saved mapping still works and carries the fields", s == 200 and v["valid"] and v["fields"]["agg_totals"], (s, v))
s, _ = call("PUT", f"/mappings/{m['id']}/spec", {"spec": half, "base_revision": 1}, ta, org_a)
s, v2 = call("POST", f"/mappings/{m['id']}/validate", token=ta, org=org_a)
check("5 validating a saved half-finished mapping lists the problems and the fields that are known", s == 200 and not v2["valid"] and v2["fields"]["src_orders"], (s, v2))

tb, org_b, ws_b = new_org("Beta")
s, _ = call("POST", f"/mappings/{m['id']}/analyze", {"spec": spec}, tb, org_b); check("6a Beta cannot analyse against Alpha's mapping (404)", s == 404, s)
s, _ = call("POST", f"/mappings/{m['id']}/analyze", {"spec": spec}, None, org_a); check("6b no login (401)", s == 401, s)
print("\nALL DESIGNER CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
