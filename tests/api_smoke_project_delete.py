"""M39 end-to-end check of deleting a PROJECT: the project.delete permission (org_admin only), the dependency checks, tenant isolation, audit.
Needs the running stack with migrations applied up to 011_project_delete (uses the CSV sample; no demo database needed).
The role checks need members with other roles: there is no invite API yet, so they are added with a SUPERUSER connection given in DFX_SUPER_DSN
(for example  postgresql://postgres@/dataflowx?host=/tmp ); without it those checks are reported as SKIP.
Usage (from the project folder):   API=http://localhost:8000/api/v1 DFX_SUPER_DSN=... python3 tests/api_smoke_project_delete.py"""
import json, os, sys, urllib.request, urllib.error, uuid

BASE = os.environ.get("API", "http://localhost:8000/api/v1")
SUPER = os.environ.get("DFX_SUPER_DSN")
PW = "smoke-test-password-1"
failed = skipped = 0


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


def skip(label):
    global skipped
    print("SKIP " + label + "   (set DFX_SUPER_DSN)"); skipped += 1


def register(tag, org_name=None):
    sfx = uuid.uuid4().hex[:8]
    email = f"{tag.lower()}-{sfx}@test.example"
    s, r = call("POST", "/auth/register", {"org_name": org_name or f"{tag} Org {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"], r["user_id"]


def member(org, role):
    """A user with the given role in an existing organisation (needs the superuser connection)."""
    import psycopg
    t, _o, _w, uid = register(role)
    with psycopg.connect(SUPER, autocommit=True) as c:
        c.execute("INSERT INTO memberships (organization_id, user_id, role_id) VALUES (%s,%s,%s)", (org, uid, role))
    return t


good = json.load(open(os.path.join("samples", "customer_load.json")))
ta, org_a, ws_a, _ = register("Alpha")

# ---- who holds the permission
s, perms = call("GET", "/my-permissions", token=ta, org=org_a)
check("0a an organisation admin holds project.delete", s == 200 and "project.delete" in perms["permissions"], (s, perms))
roles = {}
if SUPER:
    for role in ("designer", "operator", "viewer"):
        roles[role] = member(org_a, role)
        s, p = call("GET", "/my-permissions", token=roles[role], org=org_a)
        check(f"0b {role} does NOT hold project.delete (and designer keeps asset.delete)", s == 200 and "project.delete" not in p["permissions"] and (role != "designer" or "asset.delete" in p["permissions"]), (s, p))
else:
    skip("0b designer / operator / viewer do not hold project.delete")

s, proj = call("POST", "/projects", {"workspace_id": ws_a, "name": "Doomed"}, ta, org_a); assert s == 201, proj
s, other = call("POST", "/projects", {"workspace_id": ws_a, "name": "Untouched"}, ta, org_a); assert s == 201, other

# ---- authorization is enforced by the API itself, not only by hiding the button
s, r = call("DELETE", f"/projects/{proj['id']}"); check("1a no token -> 401", s == 401, (s, r))
s, r = call("DELETE", f"/projects/{proj['id']}", token=ta); check("1b no organisation header -> 400", s == 400, (s, r))
if SUPER:
    for role, tok in roles.items():
        s, r = call("DELETE", f"/projects/{proj['id']}", token=tok, org=org_a)
        check(f"1c {role}: DELETE /projects/{{id}} is refused (403) and names the missing permission", s == 403 and "project.delete" in json.dumps(r), (s, r))
    s, r = call("DELETE", f"/projects/{proj['id']}", token=roles["designer"], org=org_a)
    s, lst = call("GET", f"/projects?workspace_id={ws_a}", token=ta, org=org_a); check("1d the refused project is still there", any(p["id"] == proj["id"] for p in lst), lst)
    s, d = call("GET", f"/projects/{proj['id']}/dependencies", token=roles["viewer"], org=org_a); check("1e a viewer can read what a project contains (it is already visible in the lists), nothing more", s == 200, (s, d))
else:
    skip("1c other roles are refused with 403")

# ---- a project with content cannot be deleted: nothing is cascaded
s, fld = call("POST", f"/projects/{proj['id']}/folders", {"name": "Nightly"}, ta, org_a)
s, m = call("POST", f"/projects/{proj['id']}/mappings", {"name": "Customers", "folder_id": fld["id"], "spec": good}, ta, org_a); assert s == 201, m
s, p1 = call("POST", f"/mappings/{m['id']}/publish", {"label": "v1"}, ta, org_a); assert s == 201, p1
s, run = call("POST", f"/mappings/{m['id']}/run", {}, ta, org_a); assert s == 200, run
s, sess = call("POST", f"/projects/{proj['id']}/sessions", {"name": "Nightly load", "mapping_id": m["id"]}, ta, org_a); assert s == 201, sess
s, dep = call("GET", f"/projects/{proj['id']}/dependencies", token=ta, org=org_a)
check("2a dependencies name the folder, mapping and session and say it cannot be deleted", s == 200 and dep["name"] == "Doomed" and len(dep["folders"]) == 1 and len(dep["mappings"]) == 1 and len(dep["sessions"]) == 1 and not dep["can_delete"] and dep["blockers"], (s, dep))
s, r = call("DELETE", f"/projects/{proj['id']}", token=ta, org=org_a)
check("2b an admin cannot delete a project that is not empty (409, reason given)", s == 409 and "not empty" in json.dumps(r) and "1 folder" in json.dumps(r), (s, r))
s, g = call("GET", f"/mappings/{m['id']}", token=ta, org=org_a); check("2c nothing was deleted behind the user's back: the mapping is still there", s == 200, (s, g))
s, fl = call("GET", f"/projects/{proj['id']}/folders", token=ta, org=org_a); check("2d ... and so is the folder", s == 200 and len(fl) == 1, (s, fl))

# ---- empty it step by step (the existing deletes), the project still refuses while history is kept
call("DELETE", f"/sessions/{sess['id']}", token=ta, org=org_a)
s, _ = call("DELETE", f"/mappings/{m['id']}", token=ta, org=org_a); check("3a the mapping is deleted (it is only hidden: its history is kept)", s == 204, s)
call("DELETE", f"/projects/{proj['id']}/folders/{fld['id']}", token=ta, org=org_a)
s, dep = call("GET", f"/projects/{proj['id']}/dependencies", token=ta, org=org_a)
check("3b a project whose deleted mapping keeps run history is still protected", s == 200 and dep["removed_mappings"] == 1 and not dep["can_delete"] and "deleted earlier" in json.dumps(dep["blockers"]), (s, dep))
s, r = call("DELETE", f"/projects/{proj['id']}", token=ta, org=org_a); check("3c ... DELETE is refused (409), the run history survives", s == 409, (s, r))
s, hist = call("GET", f"/executions?project_id={proj['id']}", token=ta, org=org_a); check("3d the run history is intact", s == 200 and any(h["mapping_id"] == m["id"] for h in hist), (s, hist))

# ---- an empty project is deleted
s, _ = call("DELETE", f"/projects/{other['id']}", token=ta, org=org_a); check("4a an empty project is deleted by an admin (204)", s == 204, s)
s, lst = call("GET", f"/projects?workspace_id={ws_a}", token=ta, org=org_a); check("4b it is gone from the list, the other project is untouched", all(p["id"] != other["id"] for p in lst) and any(p["id"] == proj["id"] for p in lst), lst)
s, _ = call("DELETE", f"/projects/{other['id']}", token=ta, org=org_a); check("4c deleting it again -> 404", s == 404, s)
s, _ = call("GET", f"/projects/{other['id']}/dependencies", token=ta, org=org_a); check("4d its dependencies -> 404", s == 404, s)
s, _ = call("POST", "/projects", {"workspace_id": ws_a, "name": "Untouched"}, ta, org_a); check("4e its name can be used again", s == 201, s)
s, _ = call("DELETE", f"/projects/{uuid.uuid4()}", token=ta, org=org_a); check("4f unknown project -> 404", s == 404, s)
s, _ = call("DELETE", "/projects/not-a-uuid", token=ta, org=org_a); check("4g malformed id -> 422", s == 422, s)

# ---- another organisation (an admin elsewhere has the permission, but not over Alpha's data)
tb, org_b, ws_b, _ = register("Beta")
s, _ = call("DELETE", f"/projects/{proj['id']}", token=tb, org=org_b); check("5a Beta's admin cannot delete Alpha's project (404)", s == 404, s)
s, _ = call("GET", f"/projects/{proj['id']}/dependencies", token=tb, org=org_b); check("5b nor read its dependencies (404)", s == 404, s)
s, _ = call("DELETE", f"/projects/{proj['id']}", token=tb, org=org_a); check("5c nor by sending Alpha's organisation id (403, not a member)", s == 403, s)

# ---- a project that was empty from the start, with a designer asking (role still refused after the project is empty)
s, empty = call("POST", "/projects", {"workspace_id": ws_a, "name": "Empty one"}, ta, org_a)
if SUPER:
    s, r = call("DELETE", f"/projects/{empty['id']}", token=roles["designer"], org=org_a); check("6a even an EMPTY project cannot be deleted by a designer (403)", s == 403, (s, r))
else:
    skip("6a empty project and a designer")
s, _ = call("DELETE", f"/projects/{empty['id']}", token=ta, org=org_a); check("6b the admin can delete it", s == 204, s)

s, au = call("GET", "/audit", token=ta, org=org_a)
dels = [e for e in au if e["action"] == "project.delete"]
check("7 audit records each project delete with its name, by the admin", len(dels) == 2 and {e["detail"]["name"] for e in dels} == {"Untouched", "Empty one"} and all(e["object_type"] == "project" for e in dels), au[:3])
print(f"\n{'ALL PROJECT DELETE CHECKS PASSED' if not failed else f'{failed} CHECK(S) FAILED'}" + (f" ({skipped} skipped)" if skipped else ""))
sys.exit(1 if failed else 0)
