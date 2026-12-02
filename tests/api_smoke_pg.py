"""End-to-end check of connections and the PostgreSQL operators against the running stack.
Prereqs:  docker compose up -d postgres && ./db/migrate.sh && ./db/setup_demo.sh && docker compose up -d --build backend
Usage:    python3 tests/api_smoke_pg.py   (run from the project folder)"""
import json, os, sys, urllib.parse, urllib.request, urllib.error, uuid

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
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:400]}"))
    if not cond: failed += 1


def new_org(tag):
    sfx = uuid.uuid4().hex[:8]
    email = f"{tag.lower()}-{sfx}@test.example"
    s, r = call("POST", "/auth/register", {"org_name": f"{tag} Data {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"]


def q(**kw): return "?" + urllib.parse.urlencode(kw)


ta, org_a, ws_a = new_org("Alpha")
conn_body = {"workspace_id": ws_a, "name": "db_demo_pg", "host": "postgres", "port": 5432, "database": "dfx_demo",
             "user": "dfx_demo_user", "secret_ref": "env:DFX_SECRET_DEMO_PG"}

s, _ = call("POST", "/connections", dict(conn_body, secret_ref="hunter2"), ta, org_a); check("1a raw password as secret_ref -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(conn_body, secret_ref="env:DATABASE_URL"), ta, org_a); check("1b platform variable as secret_ref -> 422", s == 422, s)
s, c = call("POST", "/connections", conn_body, ta, org_a); check("2a create connection", s == 201 and "password" not in json.dumps(c), (s, c))
cid = c["id"]
s, _ = call("POST", "/connections", conn_body, ta, org_a); check("2b duplicate name -> 409", s == 409, s)
s, t = call("POST", f"/connections/{cid}/test", token=ta, org=org_a)
check("3 test connection works", s == 200 and t.get("ok") is True and t.get("current_user") == "dfx_demo_user" and t.get("database") == "dfx_demo", (s, t))
s, b = call("POST", "/connections", dict(conn_body, name="db_broken", secret_ref="env:DFX_SECRET_NOT_SET"), ta, org_a)
s2, t2 = call("POST", f"/connections/{b['id']}/test", token=ta, org=org_a)
check("4 unset secret -> clear 422", s2 == 422 and "not set" in json.dumps(t2), (s2, t2))

s, sc = call("GET", f"/connections/{cid}/schemas", token=ta, org=org_a); check("5a schemas include public", s == 200 and "public" in sc, (s, sc))
s, ob = call("GET", f"/connections/{cid}/objects" + q(schema="public"), token=ta, org=org_a)
check("5b objects list both demo tables", s == 200 and {"customers_src", "customers_dim"} <= {o["name"] for o in ob}, (s, ob))
s, co = call("GET", f"/connections/{cid}/columns" + q(schema="public", table="customers_src"), token=ta, org=org_a)
check("5c columns include customer_id and balance", s == 200 and {"customer_id", "balance"} <= {x["name"] for x in co}, (s, co))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="public", table="customers_src"), token=ta, org=org_a)
check("6a preview shows 8 source rows", s == 200 and len(pv["rows"]) == 8, (s, pv))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="public", table='x"; DROP TABLE customers_src;--'), token=ta, org=org_a)
check("6b injection attempt just fails (502)", s == 502, (s, pv))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="public", table="customers_src"), token=ta, org=org_a)
check("6c source table still intact", s == 200 and len(pv["rows"]) == 8, (s, pv))

s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="public", table="customers_dim"), token=ta, org=org_a)
if not (s == 200 and dim["rows"] == []):
    sys.exit("customers_dim is not empty: run ./db/setup_demo.sh to reset the demo data, then try again")

spec = json.load(open(os.path.join("samples", "pg_customer_load.json")))
s, r = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a}, ta, org_a)
n = r.get("nodes", {}) if isinstance(r, dict) else {}
check("7a pg mapping runs and commits", s == 200 and r.get("status") == "succeeded" and r.get("targets", {}).get("tgt", {}).get("status") == "committed", (s, r))
check("7b row accounting: 8 read, 3 filtered, 5 written, balanced", n.get("src", {}).get("rows_in") == 8 and n.get("flt", {}).get("filtered") == 3 and n.get("tgt", {}).get("written") == 5 and r.get("balanced") is True, n)
check("7c password not present in the run result", "demo_password" not in json.dumps(r), "password leaked")
s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="public", table="customers_dim"), token=ta, org=org_a)
cols = dim["columns"]; ids = sorted(row[cols.index("customer_id")] for row in dim["rows"])
names = {row[cols.index("customer_id")]: (row[cols.index("customer_name")], row[cols.index("tier")]) for row in dim["rows"]}
check("8a target holds customers 1,4,5,7,8", ids == [1, 4, 5, 7, 8], dim)
check("8b values transformed (ALICE RAO / GOLD, GITA MENON / GOLD, DINESH KUMAR / STANDARD)",
      names.get(1) == ("ALICE RAO", "GOLD") and names.get(7) == ("GITA MENON", "GOLD") and names.get(4) == ("DINESH KUMAR", "STANDARD"), names)
s, r2 = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a}, ta, org_a)
s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="public", table="customers_dim"), token=ta, org=org_a)
check("9 running again does not duplicate rows (upsert)", r2.get("status") == "succeeded" and len(dim["rows"]) == 5, (r2.get("status"), len(dim["rows"])))
s, r3 = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a, "params": {"p_status": "INACTIVE"}}, ta, org_a)
s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="public", table="customers_dim"), token=ta, org=org_a)
check("10 parameter override loads the INACTIVE customer too (6 rows)", r3.get("status") == "succeeded" and len(dim["rows"]) == 6, (r3.get("status"), len(dim["rows"])))

bad = json.loads(json.dumps(spec)); bad["nodes"][0]["config"]["connection"] = "nope"
s, r4 = call("POST", "/dev/run", {"spec": bad, "workspace_id": ws_a}, ta, org_a)
check("11a unknown connection name -> validation error", r4.get("phase") == "validation" and "not found" in json.dumps(r4), r4)
s, r5 = call("POST", "/dev/run", {"spec": spec}, ta, org_a)
check("11b no workspace_id -> clear validation error", r5.get("phase") == "validation" and "workspace_id" in json.dumps(r5), r5)

tb, org_b, ws_b = new_org("Beta")
s, lst = call("GET", "/connections", token=tb, org=org_b); check("12a Beta sees no connections", s == 200 and lst == [], (s, lst))
s, _ = call("GET", f"/connections/{cid}/schemas", token=tb, org=org_b); check("12b Beta cannot browse Alpha's connection (404)", s == 404, s)
s, _ = call("POST", f"/connections/{cid}/test", token=tb, org=org_b); check("12c Beta cannot test Alpha's connection (404)", s == 404, s)
s, rb = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a}, tb, org_b)
check("12d Beta cannot run a mapping through Alpha's connection", rb.get("phase") == "validation" and "not found" in json.dumps(rb), rb)
s, _ = call("DELETE", f"/connections/{cid}", token=tb, org=org_b); check("12e Beta cannot delete it (404)", s == 404, s)

s, au = call("GET", "/audit", token=ta, org=org_a)
acts = [e["action"] for e in au]
check("13 audit records create, test, preview, runs", {"connection.create", "connection.test", "connection.preview", "run.dev"} <= set(acts), acts)
s, _ = call("DELETE", f"/connections/{cid}", token=ta, org=org_a); check("14a delete connection", s == 204, s)
s, lst = call("GET", "/connections", token=ta, org=org_a); check("14b only the 'db_broken' one is left", s == 200 and [x["name"] for x in lst] == ["db_broken"], lst)

print("\nALL PG CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
