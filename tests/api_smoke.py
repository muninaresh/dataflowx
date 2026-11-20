"""End-to-end API check against the running stack (standard library only).
Usage (stack running, migrations applied):   python3 tests/api_smoke.py
Prints PASS/FAIL per step and exits non-zero if anything fails."""
import json, os, sys, urllib.request, urllib.error, uuid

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
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw.decode(errors="replace")


def check(label, cond, detail=""):
    global failed
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {detail}"))
    if not cond: failed += 1


def register(tag):
    sfx = uuid.uuid4().hex[:8]
    s, b = call("POST", "/auth/register", {"org_name": f"{tag} Consulting {sfx}", "email": f"{tag.lower()}-{sfx}@test.example",
                                           "display_name": tag, "password": PW})
    return s, b, f"{tag.lower()}-{sfx}@test.example"


s, b = call("GET", "/health"); check("1 health", s == 200 and b.get("status") == "ok", (s, b))

sa, a, a_email = register("Alpha"); check("2a register Alpha", sa == 201, (sa, a))
sb, bb, b_email = register("Beta");  check("2b register Beta", sb == 201, (sb, bb))
if failed: sys.exit("registration failed - are migrations applied and DATAFLOWX_ALLOW_REGISTRATION=true?")
s, _ = call("POST", "/auth/register", {"org_name": "Dup Co", "email": a_email, "display_name": "x", "password": PW})
check("3 duplicate email -> 409", s == 409, s)
s, _ = call("POST", "/auth/register", {"org_name": "Weak Co", "email": "weak@test.example", "display_name": "x", "password": "short"})
check("3b short password refused (422)", s == 422, s)

s, _ = call("POST", "/auth/login", {"email": a_email, "password": "wrong-password-1"}); check("4a wrong password -> 401", s == 401, s)
s, _ = call("POST", "/auth/login", {"email": "nobody@test.example", "password": PW}); check("4b unknown user -> 401", s == 401, s)
s, la = call("POST", "/auth/login", {"email": a_email, "password": PW}); check("4c login Alpha", s == 200 and la.get("access_token"), (s, la))
s, lb = call("POST", "/auth/login", {"email": b_email, "password": PW}); check("4d login Beta", s == 200 and lb.get("access_token"), (s, lb))
ta, tb = la["access_token"], lb["access_token"]
org_a, org_b = a["organization_id"], bb["organization_id"]

s, me = call("GET", "/me", token=ta); check("5 /me lists the organisation", s == 200 and len(me["organizations"]) == 1 and me["organizations"][0]["role_id"] == "org_admin", (s, me))
s, _ = call("GET", "/projects", org=org_a); check("6a no token -> 401", s == 401, s)
s, _ = call("GET", "/projects", token="garbage", org=org_a); check("6b bad token -> 401", s == 401, s)
s, _ = call("GET", "/projects", token=ta); check("6c missing X-Org-Id -> 400", s == 400, s)

s, wsa = call("GET", "/workspaces", token=ta, org=org_a); check("7a Alpha has its default workspace", s == 200 and len(wsa) == 1, (s, wsa))
s, p = call("POST", "/projects", {"workspace_id": wsa[0]["id"], "name": "Customer Load"}, ta, org_a); check("7b create project", s == 201, (s, p))
s, _ = call("POST", "/projects", {"workspace_id": wsa[0]["id"], "name": "Customer Load"}, ta, org_a); check("7c duplicate project name -> 409", s == 409, s)
s, pl = call("GET", "/projects", token=ta, org=org_a); check("7d list shows 1 project", s == 200 and len(pl) == 1, (s, pl))
s, f1 = call("POST", f"/projects/{p['id']}/folders", {"name": "Mappings"}, ta, org_a); check("8a create folder", s == 201, (s, f1))
s, f2 = call("POST", f"/projects/{p['id']}/folders", {"name": "Daily", "parent_id": f1["id"]}, ta, org_a); check("8b create nested folder", s == 201, (s, f2))
s, _ = call("POST", f"/projects/{p['id']}/folders", {"name": "Mappings"}, ta, org_a); check("8c duplicate sibling folder -> 409", s == 409, s)

s, pl_b = call("GET", "/projects", token=tb, org=org_b); check("9a Beta sees no projects", s == 200 and pl_b == [], (s, pl_b))
s, _ = call("GET", "/projects", token=tb, org=org_a); check("9b Beta using Alpha's org id -> 403", s == 403, s)
s, _ = call("GET", f"/projects/{p['id']}/folders", token=tb, org=org_b); check("9c Beta cannot open Alpha's project (404)", s == 404, s)
s, _ = call("POST", f"/projects/{p['id']}/folders", {"name": "evil"}, tb, org_b); check("9d Beta cannot write into Alpha's project (404)", s == 404, s)
s, _ = call("POST", "/projects", {"workspace_id": wsa[0]["id"], "name": "evil"}, tb, org_b); check("9e Beta cannot create in Alpha's workspace (422)", s == 422, s)

s, au = call("GET", "/audit", token=ta, org=org_a)
actions = [e["action"] for e in au] if s == 200 else []
check("10a Alpha audit has register, project, 2 folders", s == 200 and {"organization.register", "project.create"} <= set(actions) and actions.count("folder.create") == 2, (s, actions))
s, au_b = call("GET", "/audit", token=tb, org=org_b)
check("10b Beta audit shows none of Alpha's events", s == 200 and "project.create" not in [e["action"] for e in au_b], (s, au_b))

spec_path = os.path.join("samples", "customer_load.json")
if os.path.exists(spec_path):
    s, _ = call("POST", "/dev/run", {"spec": json.load(open(spec_path))}); check("11a dev/run without login -> 401", s == 401, s)
    s, r = call("POST", "/dev/run", {"spec": json.load(open(spec_path))}, ta, org_a)
    check("11b dev/run with login runs the sample", s == 200 and r.get("status") == "succeeded_with_warnings" and r.get("balanced") is True, (s, r))
else:
    print("SKIP 11 (run from the project folder so samples/customer_load.json is found)")

s, _ = call("POST", "/auth/logout", token=ta); check("12a logout", s == 204, s)
s, _ = call("GET", "/me", token=ta); check("12b token no longer works", s == 401, s)

print("\nALL API CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
