"""End-to-end check of saved mappings, revisions, validation, publishing, runs and history.
Needs only the running stack with migrations applied (uses the CSV sample; no demo database needed).
Usage (from the project folder):   python3 tests/api_smoke_mappings.py"""
import copy, json, os, sys, urllib.request, urllib.error, uuid

BASE = os.environ.get("API", "http://localhost:8000/api/v1")
PW = "smoke-test-password-1"
failed = 0


def call(method, path, body=None, token=None, org=None):
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    if org: headers["X-Org-Id"] = str(org)
    req = urllib.request.Request(BASE + path, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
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
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:500]}"))
    if not cond: failed += 1


def new_org(tag):
    sfx = uuid.uuid4().hex[:8]
    email = f"{tag.lower()}-{sfx}@test.example"
    s, r = call("POST", "/auth/register", {"org_name": f"{tag} Maps {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"]


good = json.load(open(os.path.join("samples", "customer_load.json")))
ta, org_a, ws_a = new_org("Alpha")
s, proj = call("POST", "/projects", {"workspace_id": ws_a, "name": "Customer Load"}, ta, org_a); assert s == 201, proj

s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Active customers", "spec": good}, ta, org_a)
check("1a create mapping (revision 1)", s == 201 and m.get("revision") == 1, (s, m)); mid = m["id"]
s, _ = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Active customers", "spec": good}, ta, org_a); check("1b duplicate name -> 409", s == 409, s)
s, _ = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Bad", "spec": {"nodes": "x"}}, ta, org_a); check("1c malformed spec -> 422", s == 422, s)
s, big = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Huge", "spec": {"nodes": ["x" * 600000], "edges": []}}, ta, org_a); check("1d oversized spec refused", s == 422, s)
s, g = call("GET", f"/mappings/{mid}", token=ta, org=org_a)
check("2 get returns the spec, revision 1, no versions", s == 200 and g["revision"] == 1 and g["spec"]["mapping_id"] == "m_customer_load" and g["versions"] == [], (s, g))

changed = copy.deepcopy(good); changed["layout"]["flt_active"]["x"] = 999
s, r2 = call("PUT", f"/mappings/{mid}/spec", {"spec": changed, "note": "moved a node", "base_revision": 1}, ta, org_a); check("3a save creates revision 2", s == 200 and r2["revision"] == 2, (s, r2))
s, _ = call("PUT", f"/mappings/{mid}/spec", {"spec": changed, "base_revision": 1}, ta, org_a); check("3b stale base_revision -> 409", s == 409, s)
s, revs = call("GET", f"/mappings/{mid}/revisions", token=ta, org=org_a); check("3c two revisions listed", s == 200 and [r["revision"] for r in revs] == [2, 1], (s, revs))
s, g1 = call("GET", f"/mappings/{mid}?revision=1", token=ta, org=org_a); check("3d old revision is intact", s == 200 and g1["spec"]["layout"]["flt_active"]["x"] == 320, (s, g1))

s, v = call("POST", f"/mappings/{mid}/validate", token=ta, org=org_a)
check("4a validate ok, fields propagated", s == 200 and v["valid"] and v["fields"]["tgt_customers"] == ["CUSTOMER_KEY", "CUSTOMER_NAME", "BALANCE", "TIER"], (s, v))
broken = copy.deepcopy(good); broken["nodes"][1]["config"]["condition"] = "NO_SUCH_FIELD = 1"
s, r3 = call("PUT", f"/mappings/{mid}/spec", {"spec": broken, "base_revision": 2}, ta, org_a); check("4b a broken mapping can still be SAVED as a draft", s == 200 and r3["revision"] == 3, (s, r3))
s, v = call("POST", f"/mappings/{mid}/validate", token=ta, org=org_a); check("4c validate reports the problem", s == 200 and v["valid"] is False and "NO_SUCH_FIELD" in json.dumps(v["errors"]), (s, v))
s, p = call("POST", f"/mappings/{mid}/publish", {"label": "v1"}, ta, org_a); check("4d broken mapping cannot be published (422)", s == 422, (s, p))

s, r4 = call("PUT", f"/mappings/{mid}/spec", {"spec": good, "note": "fixed", "base_revision": 3}, ta, org_a); check("5a fixed revision 4 saved", s == 200 and r4["revision"] == 4, (s, r4))
s, p = call("POST", f"/mappings/{mid}/publish", {"label": "v1"}, ta, org_a); check("5b publish revision 4 as v1", s == 201 and p["revision"] == 4 and p["label"] == "v1", (s, p))
s, _ = call("POST", f"/mappings/{mid}/publish", {"label": "v1"}, ta, org_a); check("5c duplicate label -> 409", s == 409, s)

s, run1 = call("POST", f"/mappings/{mid}/run", {}, ta, org_a)
res = run1.get("result", {}) if isinstance(run1, dict) else {}
n = res.get("nodes", {})
check("6a run executes published v1", s == 200 and run1.get("version") == "v1" and run1.get("revision") == 4 and run1.get("status") == "succeeded_with_warnings", (s, run1))
check("6b accounting: 8 read, 2 rejected, 3 filtered, 3 written, balanced", n.get("src_customers", {}).get("rows_in") == 8 and n.get("src_customers", {}).get("rejected") == 2
      and n.get("flt_active", {}).get("filtered") == 3 and n.get("tgt_customers", {}).get("written") == 3 and res.get("balanced") is True, n)
s, ex = call("GET", f"/executions/{run1['execution_id']}", token=ta, org=org_a)
check("6c execution stored with revision, version and result", s == 200 and ex["revision"] == 4 and ex["version"] == "v1" and ex["result"]["status"] == "succeeded_with_warnings", (s, ex))

later = copy.deepcopy(good); later["parameters"][1]["default"] = "1000000000"
s, r5 = call("PUT", f"/mappings/{mid}/spec", {"spec": later, "base_revision": 4}, ta, org_a); check("7a revision 5 saved after publishing", s == 200 and r5["revision"] == 5, (s, r5))
s, run2 = call("POST", f"/mappings/{mid}/run", {}, ta, org_a)
check("7b default run still uses published v1 (3 rows written)", run2["result"]["nodes"]["tgt_customers"]["written"] == 3 and run2["revision"] == 4, run2)
s, run3 = call("POST", f"/mappings/{mid}/run", {"draft": True}, ta, org_a)
check("7c draft run uses latest revision 5 (0 rows written)", run3["revision"] == 5 and run3["version"] is None and run3["result"]["nodes"]["tgt_customers"]["written"] == 0, run3)
s, _ = call("POST", f"/mappings/{mid}/run", {"version": "nope"}, ta, org_a); check("7d unknown version -> 404", s == 404, s)
s, run4 = call("POST", f"/mappings/{mid}/run", {"params": {"p_status": "INACTIVE"}}, ta, org_a)
check("7e run-time parameter override (INACTIVE -> 1 row)", run4["result"]["nodes"]["tgt_customers"]["written"] == 1, run4)
s, hist = call("GET", f"/executions?mapping_id={mid}", token=ta, org=org_a)
check("7f history lists 4 runs, newest first", s == 200 and len(hist) == 4 and hist[0]["started_at"] >= hist[-1]["started_at"], (s, hist))

s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Never published", "spec": good}, ta, org_a)
s, nr = call("POST", f"/mappings/{m2['id']}/run", {}, ta, org_a); check("8 running a never-published mapping -> 409", s == 409 and "publish" in json.dumps(nr), (s, nr))
s, fail_run = call("POST", f"/mappings/{m2['id']}/run", {"draft": True}, ta, org_a); check("8b draft run of it works", s == 200 and fail_run["status"] == "succeeded_with_warnings", (s, fail_run))

tb, org_b, ws_b = new_org("Beta")
s, _ = call("GET", f"/mappings/{mid}", token=tb, org=org_b); check("9a Beta cannot read Alpha's mapping (404)", s == 404, s)
s, _ = call("PUT", f"/mappings/{mid}/spec", {"spec": good}, tb, org_b); check("9b Beta cannot save into it (404)", s == 404, s)
s, _ = call("POST", f"/mappings/{mid}/run", {}, tb, org_b); check("9c Beta cannot run it (404)", s == 404, s)
s, _ = call("GET", f"/executions/{run1['execution_id']}", token=tb, org=org_b); check("9d Beta cannot read its execution (404)", s == 404, s)
s, hb = call("GET", "/executions", token=tb, org=org_b); check("9e Beta history is empty", s == 200 and hb == [], (s, hb))
s, _ = call("GET", f"/projects/{proj['id']}/mappings", token=tb, org=org_b); check("9f Beta cannot list Alpha's project mappings (404)", s == 404, s)

s, au = call("GET", "/audit", token=ta, org=org_a); acts = [e["action"] for e in au]
check("10 audit has create, save, publish, run", {"mapping.create", "mapping.save", "mapping.publish", "mapping.run"} <= set(acts), acts)
print("\nALL MAPPING CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
