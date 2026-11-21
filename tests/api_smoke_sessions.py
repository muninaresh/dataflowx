"""End-to-end check of sessions: parameter values, pinned versions, error overrides, history, isolation.
Needs only the running stack with migrations applied (uses the CSV sample; no demo database needed).
Usage (from the project folder):   python3 tests/api_smoke_sessions.py"""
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
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:500]}"))
    if not cond: failed += 1


def new_org(tag):
    sfx = uuid.uuid4().hex[:8]
    email = f"{tag.lower()}-{sfx}@test.example"
    s, r = call("POST", "/auth/register", {"org_name": f"{tag} Org {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"]


def written(res): return res["result"]["nodes"]["tgt_customers"]["written"]


good = json.load(open(os.path.join("samples", "customer_load.json")))
ta, org_a, ws_a = new_org("Alpha")
s, proj = call("POST", "/projects", {"workspace_id": ws_a, "name": "Sessions demo"}, ta, org_a)
s, other = call("POST", "/projects", {"workspace_id": ws_a, "name": "Other project"}, ta, org_a)
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Customers", "spec": good}, ta, org_a)
s, m_other = call("POST", f"/projects/{other['id']}/mappings", {"name": "Elsewhere", "spec": good}, ta, org_a)
s, fld = call("POST", f"/projects/{proj['id']}/folders", {"name": "Nightly"}, ta, org_a)
s, p1 = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, ta, org_a); assert s == 201, p1

s, sess = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Inactive customers", "mapping_id": m["id"], "params": {"p_status": "INACTIVE"}}, ta, org_a)
check("1a create a session (unpinned, with a parameter value)", s == 201 and sess["version_label"] is None, (s, sess))
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Inactive customers", "mapping_id": m["id"]}, ta, org_a); check("1b duplicate name -> 409", s == 409, s)
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Inactive customers", "folder_id": fld["id"], "mapping_id": m["id"]}, ta, org_a); check("1c same name in a folder is allowed", s == 201, s)
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Wrong mapping", "mapping_id": m_other["id"]}, ta, org_a); check("1d mapping of another project -> 422", s == 422, s)
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Wrong version", "mapping_id": m["id"], "version": "v404"}, ta, org_a); check("1e unknown version -> 422", s == 422, s)
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Bad param", "mapping_id": m["id"], "params": {"bad name": "x"}}, ta, org_a); check("1f invalid parameter name -> 422", s == 422, s)
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Bad policy", "mapping_id": m["id"], "error_policy": "explode"}, ta, org_a); check("1g invalid error policy -> 422", s == 422, s)

s, g = call("GET", f"/sessions/{sess['id']}", token=ta, org=org_a)
check("2 session detail lists the mapping's declared parameters", s == 200 and [p["name"] for p in g["declared_parameters"]] == ["p_status", "p_min_balance"]
      and g["mapping_name"] == "Customers" and [v["label"] for v in g["versions"]] == ["v1"] and g["params"] == {"p_status": "INACTIVE"}, (s, g))
s, lst = call("GET", f"/projects/{proj['id']}/sessions", token=ta, org=org_a)
check("3 list shows mapping, version pin and no run yet", s == 200 and len(lst) == 2 and all(x["last_status"] is None for x in lst) and lst[0]["mapping_name"] == "Customers", (s, lst))

s, r1 = call("POST", f"/sessions/{sess['id']}/run", token=ta, org=org_a)
check("4a run uses the session's parameter (INACTIVE: 1 row written)", s == 200 and r1["version"] == "v1" and r1["session_id"] == sess["id"] and written(r1) == 1, (s, r1))
s, r2 = call("PUT", f"/sessions/{sess['id']}", {"name": "Inactive customers", "params": {"p_status": "ACTIVE"}}, ta, org_a); check("4b update parameters", s == 200, (s, r2))
s, r3 = call("POST", f"/sessions/{sess['id']}/run", token=ta, org=org_a)
check("4c run again with ACTIVE (3 rows written)", s == 200 and written(r3) == 3 and r3["status"] == "succeeded_with_warnings", (s, r3))
s, r4 = call("PUT", f"/sessions/{sess['id']}", {"name": "Inactive customers", "params": {"p_status": "ACTIVE"}, "error_policy": "fail"}, ta, org_a)
s, r5 = call("POST", f"/sessions/{sess['id']}/run", token=ta, org=org_a)
check("4d error policy 'fail' on the session makes bad rows fail the run", s == 200 and r5["status"] == "failed" and r5["result"]["targets"]["tgt_customers"]["status"] == "rolled_back", (s, r5))
s, bad = call("PUT", f"/sessions/{sess['id']}", {"name": "Inactive customers", "version": "v404"}, ta, org_a); check("4e cannot pin a version that does not exist (422)", s == 422, (s, bad))
s, r6 = call("PUT", f"/sessions/{sess['id']}", {"name": "Inactive customers", "params": {"no_such_param": "1"}}, ta, org_a)
s, r7 = call("POST", f"/sessions/{sess['id']}/run", token=ta, org=org_a)
check("4f an undeclared parameter is reported by validation, not ignored", r7["status"] == "failed" and "no_such_param" in json.dumps(r7["result"]), (s, r7))

# pinning: publish v2 with a very high default threshold, then compare pinned and unpinned sessions
later = copy.deepcopy(good); later["parameters"][1]["default"] = "1000000000"
s, rv = call("GET", f"/mappings/{m['id']}", token=ta, org=org_a)
s, _ = call("PUT", f"/mappings/{m['id']}/spec", {"spec": later, "base_revision": rv["revision"]}, ta, org_a)
s, p2 = call("POST", f"/mappings/{m['id']}/publish", {"label": "v2"}, ta, org_a); check("5a publish v2", s == 201, (s, p2))
s, pinned = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Pinned to v1", "mapping_id": m["id"], "version": "v1"}, ta, org_a)
s, floating = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Always latest", "mapping_id": m["id"]}, ta, org_a)
s, rp = call("POST", f"/sessions/{pinned['id']}/run", token=ta, org=org_a)
s, rf = call("POST", f"/sessions/{floating['id']}/run", token=ta, org=org_a)
check("5b pinned session keeps running v1 (3 rows)", rp["version"] == "v1" and written(rp) == 3, rp)
check("5c unpinned session follows the latest published v2 (0 rows)", rf["version"] == "v2" and written(rf) == 0, rf)

s, hist = call("GET", f"/executions?session_id={sess['id']}", token=ta, org=org_a)
check("6a run history of a session lists its runs with the session name", s == 200 and len(hist) == 4 and all(h["session_name"] == "Inactive customers" for h in hist), (s, hist))
s, det = call("GET", f"/executions/{rp['execution_id']}", token=ta, org=org_a); check("6b run detail names the session", s == 200 and det["session_name"] == "Pinned to v1", (s, det))
s, lst = call("GET", f"/projects/{proj['id']}/sessions", token=ta, org=org_a)
check("6c list shows each session's last run", all(x["last_status"] for x in lst if x["name"] in ("Inactive customers", "Pinned to v1", "Always latest") and x["folder_id"] is None), lst)

s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Unpublished", "spec": good}, ta, org_a)
s, nope = call("POST", f"/projects/{proj['id']}/sessions", {"name": "No version yet", "mapping_id": m2["id"]}, ta, org_a)
s, nr = call("POST", f"/sessions/{nope['id']}/run", token=ta, org=org_a); check("7 running a session whose mapping is unpublished -> 409", s == 409 and "publish" in json.dumps(nr), (s, nr))

s, _ = call("DELETE", f"/sessions/{sess['id']}", token=ta, org=org_a); check("8a delete a session", s == 204, s)
s, _ = call("GET", f"/sessions/{sess['id']}", token=ta, org=org_a); check("8b it is gone (404)", s == 404, s)
s, h2 = call("GET", f"/executions?mapping_id={m['id']}", token=ta, org=org_a); check("8c its runs stay in the history", s == 200 and len(h2) >= 6 and any(h["session_id"] is None for h in h2), (s, len(h2) if isinstance(h2, list) else h2))

tb, org_b, ws_b = new_org("Beta")
s, _ = call("GET", f"/sessions/{pinned['id']}", token=tb, org=org_b); check("9a Beta cannot read Alpha's session (404)", s == 404, s)
s, _ = call("POST", f"/sessions/{pinned['id']}/run", token=tb, org=org_b); check("9b Beta cannot run it (404)", s == 404, s)
s, _ = call("DELETE", f"/sessions/{pinned['id']}", token=tb, org=org_b); check("9c Beta cannot delete it (404)", s == 404, s)
s, _ = call("PUT", f"/sessions/{pinned['id']}", {"name": "x"}, tb, org_b); check("9d Beta cannot change it (404)", s == 404, s)
s, _ = call("GET", f"/projects/{proj['id']}/sessions", token=tb, org=org_b); check("9e Beta cannot list the project's sessions (404)", s == 404, s)
s, _ = call("POST", f"/projects/{proj['id']}/sessions", {"name": "evil", "mapping_id": m["id"]}, tb, org_b); check("9f Beta cannot create one there (404)", s == 404, s)

s, au = call("GET", "/audit", token=ta, org=org_a); acts = [e["action"] for e in au]
check("10 audit records create, update, delete and runs", {"session.create", "session.update", "session.delete", "mapping.run"} <= set(acts), acts)
print("\nALL SESSION CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
