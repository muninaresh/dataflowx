"""Checks for projects with folders and mappings inside them, project counts and the project run history.
Usage (stack running, migrations applied, from the project folder):   python3 tests/api_smoke_explore.py"""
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
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:400]}"))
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
s, p1 = call("POST", "/projects", {"workspace_id": ws_a, "name": "Sales"}, ta, org_a)
s, p2 = call("POST", "/projects", {"workspace_id": ws_a, "name": "Finance"}, ta, org_a)
s, lst = call("GET", f"/projects?workspace_id={ws_a}", token=ta, org=org_a)
check("1a projects list has a mapping count (0 to start)", s == 200 and [x["mapping_count"] for x in lst] == [0, 0] and all("updated_at" in x for x in lst), (s, lst))

s, f1 = call("POST", f"/projects/{p1['id']}/folders", {"name": "Daily loads"}, ta, org_a); check("2a create folder", s == 201, (s, f1))
s, f1b = call("POST", f"/projects/{p1['id']}/folders", {"name": "Archive", "parent_id": f1["id"]}, ta, org_a); check("2b create nested folder", s == 201, (s, f1b))
s, f2 = call("POST", f"/projects/{p2['id']}/folders", {"name": "Other project folder"}, ta, org_a)

s, m_top = call("POST", f"/projects/{p1['id']}/mappings", {"name": "Customers", "spec": good}, ta, org_a)
check("3a mapping at the project top level", s == 201 and m_top.get("folder_id") is None, (s, m_top))
s, m_in = call("POST", f"/projects/{p1['id']}/mappings", {"name": "Customers", "folder_id": f1["id"], "spec": good}, ta, org_a)
check("3b same name inside a folder is allowed", s == 201 and m_in.get("folder_id") == f1["id"], (s, m_in))
s, _ = call("POST", f"/projects/{p1['id']}/mappings", {"name": "Customers", "folder_id": f1["id"], "spec": good}, ta, org_a); check("3c same name in the same folder -> 409", s == 409, s)
s, _ = call("POST", f"/projects/{p1['id']}/mappings", {"name": "Customers", "spec": good}, ta, org_a); check("3d same name at the top level -> 409", s == 409, s)
s, _ = call("POST", f"/projects/{p1['id']}/mappings", {"name": "Wrong", "folder_id": f2["id"], "spec": good}, ta, org_a); check("3e folder of another project -> 422", s == 422, s)
s, _ = call("POST", f"/projects/{p1['id']}/mappings", {"name": "Wrong", "folder_id": str(uuid.uuid4()), "spec": good}, ta, org_a); check("3f unknown folder -> 422", s == 422, s)

s, ml = call("GET", f"/projects/{p1['id']}/mappings", token=ta, org=org_a)
check("4a mapping list shows each mapping's folder", s == 200 and sorted((x["folder_id"] or "top") for x in ml) == sorted(["top", f1["id"]]), (s, ml))
s, g = call("GET", f"/mappings/{m_in['id']}", token=ta, org=org_a); check("4b opening a mapping returns its folder", s == 200 and g["folder_id"] == f1["id"], (s, g))
s, fl = call("GET", f"/projects/{p1['id']}/folders", token=ta, org=org_a)
check("4c folder list has parents", s == 200 and {x["name"]: x["parent_id"] for x in fl} == {"Daily loads": None, "Archive": f1["id"]}, (s, fl))
s, lst = call("GET", f"/projects?workspace_id={ws_a}", token=ta, org=org_a)
check("4d project counts follow the mappings", {x["name"]: x["mapping_count"] for x in lst} == {"Sales": 2, "Finance": 0}, lst)

s, _ = call("POST", f"/mappings/{m_top['id']}/run", {"draft": True}, ta, org_a)
s, _ = call("POST", f"/mappings/{m_in['id']}/run", {"draft": True}, ta, org_a)
s, h1 = call("GET", f"/executions?project_id={p1['id']}", token=ta, org=org_a); check("5a project run history has both runs", s == 200 and len(h1) == 2, (s, h1))
s, h2 = call("GET", f"/executions?project_id={p2['id']}", token=ta, org=org_a); check("5b other project has none", s == 200 and h2 == [], (s, h2))
s, h3 = call("GET", f"/executions?project_id={p1['id']}&mapping_id={m_in['id']}", token=ta, org=org_a); check("5c filter by mapping inside the project", s == 200 and len(h3) == 1, (s, h3))

tb, org_b, ws_b = new_org("Beta")
s, _ = call("GET", f"/projects/{p1['id']}/folders", token=tb, org=org_b); check("6a Beta cannot list Alpha's folders (404)", s == 404, s)
s, _ = call("POST", f"/projects/{p1['id']}/mappings", {"name": "x", "folder_id": f1["id"], "spec": good}, tb, org_b); check("6b Beta cannot create in Alpha's folder (404)", s == 404, s)
s, hb = call("GET", f"/executions?project_id={p1['id']}", token=tb, org=org_b); check("6c Beta sees no runs of Alpha's project", s == 200 and hb == [], (s, hb))
s, lb = call("GET", f"/projects?workspace_id={ws_b}", token=tb, org=org_b); check("6d Beta sees no projects of Alpha", s == 200 and lb == [], (s, lb))

print("\nALL EXPLORE CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
