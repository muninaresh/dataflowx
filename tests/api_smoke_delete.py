"""End-to-end check of deleting mappings, sessions and folders: permissions, dependency checks, kept history, tenant isolation.
Needs the running stack with migrations applied up to 010_delete_support (uses the CSV sample; no demo database needed).
Usage (from the project folder):   python3 tests/api_smoke_delete.py"""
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
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:500]}"))
    if not cond: failed += 1


def new_org(tag):
    sfx = uuid.uuid4().hex[:8]
    email = f"{tag.lower()}-{sfx}@test.example"
    s, r = call("POST", "/auth/register", {"org_name": f"{tag} Org {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"]


good = json.load(open(os.path.join("samples", "customer_load.json")))
ta, org_a, ws_a = new_org("Alpha")
s, proj = call("POST", "/projects", {"workspace_id": ws_a, "name": "Delete demo"}, ta, org_a)
s, perms = call("GET", "/my-permissions", token=ta, org=org_a)
check("0 an organisation admin holds asset.delete", s == 200 and "asset.delete" in perms["permissions"] and perms["role"] == "org_admin", (s, perms))

s, fld = call("POST", f"/projects/{proj['id']}/folders", {"name": "Nightly"}, ta, org_a)
s, sub = call("POST", f"/projects/{proj['id']}/folders", {"name": "Archive", "parent_id": fld["id"]}, ta, org_a)
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Customers", "folder_id": fld["id"], "spec": good}, ta, org_a)
s, p1 = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, ta, org_a); assert s == 201, p1
s, run = call("POST", f"/mappings/{m['id']}/run", {}, ta, org_a); assert s == 200, run
s, sess = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Nightly load", "mapping_id": m["id"]}, ta, org_a)

# ---- mapping: dependencies first
s, dep = call("GET", f"/mappings/{m['id']}/dependencies", token=ta, org=org_a)
check("1a dependencies name the session and count the kept history", s == 200 and [x["name"] for x in dep["sessions"]] == ["Nightly load"] and dep["runs"] >= 1 and dep["versions"] == 1 and not dep["can_delete"], (s, dep))
s, r = call("DELETE", f"/mappings/{m['id']}", token=ta, org=org_a)
check("1b a mapping that a session uses cannot be deleted (409, reason given)", s == 409 and "Nightly load" in json.dumps(r), (s, r))
s, g = call("GET", f"/mappings/{m['id']}", token=ta, org=org_a); check("1c it is still there", s == 200, (s, g))

# ---- folder: not empty
s, dep = call("GET", f"/projects/{proj['id']}/folders/{fld['id']}/dependencies", token=ta, org=org_a)
check("2a folder dependencies list subfolder, mapping and session", s == 200 and len(dep["folders"]) == 1 and len(dep["mappings"]) == 1 and not dep["can_delete"], (s, dep))
s, r = call("DELETE", f"/projects/{proj['id']}/folders/{fld['id']}", token=ta, org=org_a); check("2b a folder with content cannot be deleted (409)", s == 409, (s, r))

# ---- delete in the right order: session, then mapping, then folders
s, _ = call("DELETE", f"/sessions/{sess['id']}", token=ta, org=org_a); check("3a delete the session", s == 204, s)
s, dep = call("GET", f"/mappings/{m['id']}/dependencies", token=ta, org=org_a); check("3b the mapping can now be deleted", s == 200 and dep["can_delete"], (s, dep))
s, _ = call("DELETE", f"/mappings/{m['id']}", token=ta, org=org_a); check("3c delete the mapping", s == 204, s)
s, _ = call("GET", f"/mappings/{m['id']}", token=ta, org=org_a); check("3d it cannot be opened any more (404)", s == 404, s)
for what, call_args in (("save", ("PUT", f"/mappings/{m['id']}/spec", {"spec": good})), ("publish", ("POST", f"/mappings/{m['id']}/publish", {"label": "v9"})),
                        ("run", ("POST", f"/mappings/{m['id']}/run", {})), ("validate", ("POST", f"/mappings/{m['id']}/validate", {})), ("delete again", ("DELETE", f"/mappings/{m['id']}", None))):
    s, _ = call(call_args[0], call_args[1], call_args[2], ta, org_a); check(f"3e a deleted mapping cannot be changed: {what} -> 404", s == 404, s)
s, lst = call("GET", f"/projects/{proj['id']}/mappings", token=ta, org=org_a); check("3f it is gone from the project's list", s == 200 and all(x["id"] != m["id"] for x in lst), lst)
s, pr = call("GET", f"/projects?workspace_id={ws_a}", token=ta, org=org_a); check("3g the project's mapping count no longer includes it", [x["mapping_count"] for x in pr if x["id"] == proj["id"]] == [0], pr)
s, hist = call("GET", f"/executions?project_id={proj['id']}", token=ta, org=org_a); check("3h its run history is kept", s == 200 and any(h["mapping_id"] == m["id"] for h in hist), (s, hist))
s, m2 = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Customers", "folder_id": None, "spec": good}, ta, org_a); check("3i its name can be used again", s == 201, (s, m2))
s, bad = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Orphan", "mapping_id": m["id"]}, ta, org_a); check("3j a session cannot be created for a deleted mapping (422)", s == 422, (s, bad))

s, _ = call("DELETE", f"/projects/{proj['id']}/folders/{fld['id']}", token=ta, org=org_a); check("4a the parent folder still holds a subfolder (409)", s == 409, s)
s, _ = call("DELETE", f"/projects/{proj['id']}/folders/{sub['id']}", token=ta, org=org_a); check("4b delete the empty subfolder", s == 204, s)
s, _ = call("DELETE", f"/projects/{proj['id']}/folders/{fld['id']}", token=ta, org=org_a); check("4c now the parent folder is empty (the deleted mapping no longer holds it) and can go", s == 204, s)
s, fl = call("GET", f"/projects/{proj['id']}/folders", token=ta, org=org_a); check("4d folders are gone from the list", s == 200 and fl == [], (s, fl))
s, _ = call("DELETE", f"/projects/{proj['id']}/folders/{uuid.uuid4()}", token=ta, org=org_a); check("4e unknown folder -> 404", s == 404, s)

# ---- another organisation
tb, org_b, ws_b = new_org("Beta")
s, _ = call("DELETE", f"/mappings/{m2['id']}", token=tb, org=org_b); check("5a Beta cannot delete Alpha's mapping (404)", s == 404, s)
s, _ = call("GET", f"/mappings/{m2['id']}/dependencies", token=tb, org=org_b); check("5b nor read its dependencies (404)", s == 404, s)
s, fl2 = call("POST", f"/projects/{proj['id']}/folders", {"name": "x"}, ta, org_a)
s, _ = call("DELETE", f"/projects/{proj['id']}/folders/{fl2['id']}", token=tb, org=org_b); check("5c nor delete Alpha's folder (404)", s == 404, s)
s, _ = call("DELETE", f"/mappings/{m2['id']}", token=ta, org=org_a); check("5d Alpha can delete it", s == 204, s)

s, au = call("GET", "/audit", token=ta, org=org_a); acts = {e["action"] for e in au}
check("6 audit records every delete", {"mapping.delete", "session.delete", "folder.delete"} <= acts, acts)
print("\nALL DELETE CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
