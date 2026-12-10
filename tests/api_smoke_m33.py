"""End-to-end check of the Web Service transformation (M33) against the RUNNING stack: the sample mapping is saved through the real persistence API,
reopened, validated, analysed, previewed and run; Test API is called with its safety refusals; the target files are read back.

Needs: the stack (backend + PostgreSQL), the mock service `python3 -m tests.mock_ws_server --port 8089`, and the backend started with
DFX_WS_ALLOWED_HOSTS=127.0.0.1 (the mock is on loopback, which a run refuses otherwise) and DFX_SECRET_WS_TOKEN=mock-token-123.
DATA_ROOT (env DATA_ROOT, default ./samples) must be the folder the backend uses as its data folder.   Usage: python3 tests/api_smoke_m33.py"""
import copy, csv, json, os, urllib.request, urllib.error, uuid

BASE = os.environ.get("API", "http://localhost:8000/api/v1")
MOCK = os.environ.get("MOCK", "http://127.0.0.1:8089")
DATA = os.environ.get("DATA_ROOT", "samples")
PW = "smoke-test-password-1"
failed = 0


def call(method, path, body=None, token=None, org=None):
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    if org: headers["X-Org-Id"] = str(org)
    req = urllib.request.Request(BASE + path, method=method, headers=headers, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw.decode(errors="replace")


def check(label, cond, detail=""):
    global failed
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:700]}"))
    if not cond: failed += 1


def rows(name):
    with open(os.path.join(DATA, "target_files", name), newline="") as fh:
        return list(csv.DictReader(fh))


sfx = uuid.uuid4().hex[:8]
email = f"m33-{sfx}@test.example"
s, r = call("POST", "/auth/register", {"org_name": f"M33 Org {sfx}", "email": email, "display_name": "M33", "password": PW}); assert s == 201, (s, r)
s, lg = call("POST", "/auth/login", {"email": email, "password": PW}); tok, org, ws = lg["access_token"], r["organization_id"], r["workspace_id"]
s, proj = call("POST", "/projects", {"workspace_id": ws, "name": "M33 demo"}, tok, org)
spec = json.load(open("samples/m33_webservice_transformation_test.json"))
spec["parameters"][0]["default"] = MOCK
NAME = "M33_WebService_Transformation_Test"

# 1 persistence -----------------------------------------------------------------------------------------------------------------------------
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": NAME, "spec": spec}, tok, org)
check("1a the sample mapping is created through the persistence API", s == 201 and m["name"] == NAME, (s, m))
s, got = call("GET", f"/mappings/{m['id']}", None, tok, org)
check("1b it is read back exactly as it was saved (all three web service nodes, every setting)", s == 200 and got["spec"] == spec, (s, str(got)[:300]))
s, v = call("POST", f"/mappings/{m['id']}/validate", {"spec": spec}, tok, org)
check("1c the engine validates it", s == 200 and v["valid"] and v["errors"] == [], (s, v))
s, a = call("POST", f"/mappings/{m['id']}/analyze", {"spec": spec}, tok, org)
check("1d field propagation: the web service adds its answer fields and the expression sees them", s == 200 and a["fields"]["ws_verify_post"][-2:] == ["VERIFICATION_STATUS", "WS_HTTP_STATUS"]
      and "CUSTOMER_DISPLAY_NAME" in a["fields"]["expr_display_name"], (s, a.get("fields")))
edited = copy.deepcopy(spec); edited["nodes"][1]["config"]["timeout_seconds"] = 7
s, sv = call("PUT", f"/mappings/{m['id']}/spec", {"spec": edited, "base_revision": 1}, tok, org)
s2, got = call("GET", f"/mappings/{m['id']}", None, tok, org)
check("1e a changed setting is saved as a new revision and survives a reopen", s == 200 and sv["revision"] == 2 and got["spec"]["nodes"][1]["config"]["timeout_seconds"] == 7, (s, sv, got["spec"]["nodes"][1]["config"] if s2 == 200 else got))
bad = copy.deepcopy(spec); bad["nodes"][1]["config"]["auth"] = {"type": "bearer", "token": "plain-secret-value"}
s, r = call("PUT", f"/mappings/{m['id']}/spec", {"spec": bad}, tok, org)
check("1f a plain-text credential is refused when saving (not even as a draft) and the value is never echoed", s == 422 and "secret reference" in json.dumps(r) and "plain-secret-value" not in json.dumps(r), (s, r))
s, r = call("POST", f"/projects/{proj['id']}/mappings", {"name": NAME + "_bad", "spec": bad}, tok, org)
check("1g ...nor when creating a mapping", s == 422 and "plain-secret-value" not in json.dumps(r), (s, r))
s, r = call("GET", f"/mappings/{m['id']}", None, tok, org)
check("1h ...and the stored mapping is unchanged", s == 200 and "plain-secret-value" not in json.dumps(r), (s, str(r)[:200]))
s, v = call("POST", f"/mappings/{m['id']}/analyze", {"spec": bad}, tok, org)
check("1i analysing such a draft is refused too (422) and names the problem without the value", s == 422 and "secret reference" in json.dumps(v) and "plain-secret-value" not in json.dumps(v), (s, v))

# 2 Test API ---------------------------------------------------------------------------------------------------------------------------------
T = "/transformations/web_service/test"
s, r = call("POST", T, {"config": {"method": "GET", "url": MOCK + "/customers/{{CUSTOMER_ID}}"}, "sample": {"CUSTOMER_ID": "C1001"}}, tok, org)
check("2a a GET is sent and the answer is described with its fields", s == 200 and r["ok"] and r["response"]["status"] == 200 and any(f["path"] == "customer.verification_status" and f["sample"] == "VERIFIED" for f in r["discovery"]["fields"]), (s, str(r)[:400]))
s, r = call("POST", T, {"config": {"method": "POST", "url": MOCK + "/verify", "body": {"format": "json", "fields": [{"path": "customer_id", "kind": "field", "field": "CUSTOMER_ID"}]}}, "sample": {"CUSTOMER_ID": "C1002"}}, tok, org)
check("2b a POST is not sent without confirmation", s == 200 and r["needs_confirmation"] and r["request"] is None, (s, r))
s, r = call("POST", T, {"config": {"method": "POST", "url": MOCK + "/verify", "body": {"format": "json", "fields": [{"path": "customer_id", "kind": "field", "field": "CUSTOMER_ID"}]}}, "sample": {"CUSTOMER_ID": "C1002"}, "confirm_unsafe": True}, tok, org)
check("2c ...and is sent once confirmed, with the dynamic payload", s == 200 and r["ok"] and json.loads(r["request"]["body"]) == {"customer_id": "C1002"}, (s, str(r)[:400]))
s, r = call("POST", T, {"config": {"method": "GET", "url": MOCK + "/customers/NOPE"}}, tok, org)
check("2d a 404 is shown as a result, not as a failure of the tool", s == 200 and not r["ok"] and r["response"]["status"] == 404 and r["error"]["code"] == "WS_HTTP_404", (s, r))
for code in (400, 401, 429, 500):
    s, r = call("POST", T, {"config": {"method": "GET", "url": f"{MOCK}/status/{code}"}}, tok, org)
    check(f"2e HTTP {code} is reported with its code", s == 200 and r["response"]["status"] == code, (s, r))
s, r = call("POST", T, {"config": {"method": "GET", "url": MOCK + "/slow?delay=3", "timeout_seconds": 1}}, tok, org)
check("2f a timeout is reported", s == 200 and r["error"]["code"] == "WS_TIMEOUT", (s, r))
s, r = call("POST", T, {"config": {"method": "GET", "url": "http://169.254.169.254/latest/meta-data/"}}, tok, org)
check("2g the cloud metadata address is refused", s == 200 and r["error"]["code"] == "WS_BLOCKED" and r["response"] is None, (s, r))
s, r = call("POST", T, {"config": {"method": "GET", "url": MOCK + "/secure/bearer", "auth": {"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"}}}, tok, org)
check("2h a secret reference is used by the server and never returned", s == 200 and r["ok"] and "mock-token-123" not in json.dumps(r) and r["request"]["headers"]["Authorization"] == "••••", (s, str(r)[:400]))
s, r = call("POST", T, {"config": {"method": "GET", "url": MOCK + "/secure/bearer", "auth": {"type": "bearer", "token": "typed-in-plain"}}}, tok, org)
check("2i a plain-text token is refused and not echoed", s == 200 and r["validation_errors"] and "typed-in-plain" not in json.dumps(r), (s, r))
s, r = call("POST", T, {"config": {"method": "GET", "url": MOCK + "/x"}}, None, None)
check("2j no login -> 401", s == 401, (s, r))
s, r = call("POST", T, {"config": "nope"}, tok, org)
check("2k a malformed request -> 422", s == 422, (s, r))

# 3 preview ----------------------------------------------------------------------------------------------------------------------------------
P = f"/mappings/{m['id']}/preview"
s, r = call("POST", P, {"spec": spec, "node_id": "ws_lookup_get"}, tok, org)
check("3a Data Preview of a GET service node calls the service and shows its output", s == 200 and r["ok"] and r["outputs"][0]["row_count"] == 3 and "SVC_NAME" in json.dumps(r["outputs"][0]), (s, str(r)[:500]))
s, r = call("POST", P, {"spec": spec, "node_id": "ws_verify_post"}, tok, org)
check("3b Data Preview does NOT send the POST: rows come out with empty answers and a warning says why", s == 200 and r["ok"] and r["outputs"][0]["row_count"] == 3 and "does not send POST" in json.dumps(r), (s, str(r)[:500]))
s, r = call("POST", P, {"spec": spec, "node_id": "expr_display_name"}, tok, org)
check("3c previewing a node after the service works (the POST is not sent there either)", s == 200 and r["ok"], (s, str(r)[:300]))

# 4 run --------------------------------------------------------------------------------------------------------------------------------------
s, r = call("POST", f"/mappings/{m['id']}/run", {"draft": True}, tok, org)
res = r["result"] if s == 200 else {}
check("4a the saved mapping runs source to target", s == 200 and r["status"] == "succeeded" and res.get("balanced") is True, (s, str(r)[:600]))
t1 = rows("m33_t1_customers_verified.csv") if s == 200 else []
check("4b target 1 holds the five fields of the brief, built from the service's answers", t1 == [
    {"CUSTOMER_ID": "C1001", "CUSTOMER_NAME": "John", "COUNTRY": "India", "VERIFICATION_STATUS": "VERIFIED", "CUSTOMER_DISPLAY_NAME": "John (VERIFIED)"},
    {"CUSTOMER_ID": "C1002", "CUSTOMER_NAME": "David", "COUNTRY": "USA", "VERIFICATION_STATUS": "PENDING", "CUSTOMER_DISPLAY_NAME": "David (PENDING)"},
    {"CUSTOMER_ID": "C1003", "CUSTOMER_NAME": "Smith", "COUNTRY": "UK", "VERIFICATION_STATUS": "VERIFIED", "CUSTOMER_DISPLAY_NAME": "Smith (VERIFIED)"}], t1)
check("4c the GET branch and the array branch loaded too", len(rows("m33_t2_customer_lookup.csv")) == 3 and len(rows("m33_t3_customers_by_country.csv")) == 3)
n = res.get("nodes", {}).get("ws_verify_post", {})
check("4d the node reports its requests, statuses and timing in the run result", n.get("details", {}).get("requests_sent") == 3 and n["details"]["status_codes"] == "200×3" and "avg_ms" in n["details"], n)
s, ex = call("GET", f"/executions/{r['execution_id']}", None, tok, org)
check("4e the execution is recorded with that result", s == 200 and ex["status"] == "succeeded", (s, str(ex)[:200]))
s, r = call("POST", f"/mappings/{m['id']}/run", {"draft": True, "params": {"WS_BASE_URL": "http://127.0.0.1:9"}}, tok, org)
nn = r["result"]["nodes"]["ws_verify_post"] if s == 200 else {}
check("4f with the service unreachable every row is rejected after its retries, and the run says so", s == 200 and r["status"] in ("succeeded_with_warnings", "failed") and nn.get("rejected") == 3 and nn["details"]["retries"] == 6, (s, str(r)[:500]))
s, r = call("POST", f"/mappings/{m['id']}/run", {"draft": True, "params": {"WS_BASE_URL": "http://169.254.169.254"}}, tok, org)
check("4g a run cannot be pointed at the metadata address either", s == 200 and r["result"]["nodes"]["ws_verify_post"]["rejected"] == 3 and "WS_BLOCKED" in json.dumps(r["result"]), (s, str(r)[:400]))

print("\nALL M33 CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
raise SystemExit(1 if failed else 0)
