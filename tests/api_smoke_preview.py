"""End-to-end check of the Data Preview endpoint against the running stack: it previews the UNSAVED draft, is read-only, is limited to the
caller's organisation, rejects bad requests and is audited. Needs the running stack (no database changes; uses the CSV samples).
The viewer / operator refusal (they lack asset.write) is covered by tests/test_preview.py and tests/ui/render.test.js: this stack has
no API for giving a user a different role.   Usage (from the project folder):   python3 tests/api_smoke_preview.py"""
import copy, json, os, urllib.request, urllib.error, uuid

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
ta, org_a, ws_a = new_org("PreviewA")
tb, org_b, ws_b = new_org("PreviewB")
s, proj = call("POST", "/projects", {"workspace_id": ws_a, "name": "Preview demo"}, ta, org_a)
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Orders", "spec": spec}, ta, org_a); assert s == 201, m
P = f"/mappings/{m['id']}/preview"

s, r = call("POST", P, {"spec": spec, "node_id": "join_customers"}, ta, org_a)
check("1a a transformation previews: two inputs, one output, statistics", s == 200 and r["ok"] and [i["label"] for i in r["inputs"]] == ["left", "right"] and r["outputs"][0]["row_count"] == 6 and r["stats"]["rows_in"] == 14, (s, r))
s, r = call("POST", P, {"spec": spec, "node_id": "src_customers"}, ta, org_a)
check("1b a source previews its own rows and lists the rejected ones", s == 200 and r["role"] == "source" and r["inputs"] == [] and r["rejected"]["count"] == 2, (s, r))
s, r = call("POST", P, {"spec": spec, "node_id": "tgt_totals"}, ta, org_a)
check("1c a target previews what it would write, and nothing is written", s == 200 and r["role"] == "target" and r["outputs"][0]["label"] == "written" and r["notes"] == ["target_not_written"], (s, r))

draft = copy.deepcopy(spec)
next(n for n in draft["nodes"] if n["id"] == "flt_paid")["config"]["condition"] = "STATUS = 'REFUNDED'"
s, a = call("POST", P, {"spec": spec, "node_id": "flt_paid"}, ta, org_a)
s, b = call("POST", P, {"spec": draft, "node_id": "flt_paid"}, ta, org_a)
check("2a the preview follows the unsaved draft sent with the request", a["outputs"][0]["row_count"] != b["outputs"][0]["row_count"], (a["outputs"][0]["row_count"], b["outputs"][0]["row_count"]))
s, g = call("GET", f"/mappings/{m['id']}", token=ta, org=org_a)
check("2b previewing saved nothing (still revision 1)", g["revision"] == 1, g.get("revision"))

s, r = call("POST", P, {"spec": spec, "node_id": "src_orders", "sample_rows": 3, "rows": 2}, ta, org_a)
check("3a the sample size and the rows shown are honoured", s == 200 and r["outputs"][0]["row_count"] == 3 and len(r["outputs"][0]["rows"]) == 2 and r["sample"]["limited_sources"] == ["src_orders"], (s, r))
for label, body in (("sample_rows 0", {"sample_rows": 0}), ("sample_rows too large", {"sample_rows": 10 ** 9}), ("rows 0", {"rows": 0}), ("rows too large", {"rows": 100000}), ("no node_id", {"node_id": ""})):
    s, r = call("POST", P, {"spec": spec, "node_id": "src_orders", **body}, ta, org_a)
    check(f"3b {label} is refused (422)", s == 422, (s, r))
s, r = call("POST", P, {"spec": {"nodes": "x", "edges": []}, "node_id": "x"}, ta, org_a); check("3c a malformed document is refused (422)", s == 422, (s, r))

s, r = call("POST", P, {"spec": spec, "node_id": "ghost"}, ta, org_a)
check("4a an unknown node is explained, not a server error", s == 200 and not r["ok"] and "not in the mapping" in r["validation_errors"][0], (s, r))
broken = copy.deepcopy(spec); next(n for n in broken["nodes"] if n["id"] == "src_orders")["config"]["path"] = "source_files/nope.csv"
s, r = call("POST", P, {"spec": broken, "node_id": "flt_paid"}, ta, org_a)
check("4b a problem upstream is reported with the engine's own message", s == 200 and not r["ok"] and any("File not found" in e for e in r["validation_errors"]), (s, r))
escape = copy.deepcopy(spec); next(n for n in escape["nodes"] if n["id"] == "src_orders")["config"]["path"] = "../../etc/passwd"
s, r = call("POST", P, {"spec": escape, "node_id": "src_orders"}, ta, org_a)
check("4c a path outside the data folder is refused", s == 200 and not r["ok"] and any("outside" in e for e in r["validation_errors"]), (s, r))

s, _ = call("POST", P, {"spec": spec, "node_id": "src_orders"}); check("5a no token -> 401", s == 401, s)
s, _ = call("POST", P, {"spec": spec, "node_id": "src_orders"}, tb, org_b); check("5b another organisation cannot preview this mapping (404)", s == 404, s)
s, _ = call("POST", P, {"spec": spec, "node_id": "src_orders"}, tb, org_a); check("5c ...nor by claiming this organisation (403)", s == 403, s)
s, _ = call("POST", f"/mappings/{uuid.uuid4()}/preview", {"spec": spec, "node_id": "src_orders"}, ta, org_a); check("5d an unknown mapping -> 404", s == 404, s)

# Every preview also writes an audit event (action mapping.preview: node, node type, ok, sample size; never the data). There is no listing endpoint for
# audit events in this build: look in the audit_events table.
print("\nALL PREVIEW CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
