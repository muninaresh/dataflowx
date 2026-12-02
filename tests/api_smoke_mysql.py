"""End-to-end check of MySQL connections and operators against the running stack (real MySQL, real backend).
Prereqs:  docker compose --profile mysql up -d mysql postgres && ./db/migrate.sh && docker compose up -d --build backend
          (the mysql service loads db/demo/mysql_setup_demo.sql: dedicated database dfx_mysql_demo, users dfx_demo_user / dfx_readonly)
Usage:    python3 tests/api_smoke_mysql.py   (run from the project folder)
Only the dedicated database dfx_mysql_demo is written to; nothing else is touched."""
import json, os, sys, urllib.parse, urllib.request, urllib.error, uuid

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
    s, r = call("POST", "/auth/register", {"org_name": f"{tag} Data {sfx}", "email": email, "display_name": tag, "password": PW})
    assert s == 201, (s, r)
    s, lg = call("POST", "/auth/login", {"email": email, "password": PW})
    return lg["access_token"], r["organization_id"], r["workspace_id"]


def q(**kw): return "?" + urllib.parse.urlencode(kw)


ta, org_a, ws_a = new_org("Alpha")
A = dict(token=ta, org=org_a)
body = {"workspace_id": ws_a, "name": "db_demo_mysql", "type": "mysql", "host": "mysql", "database": "dfx_mysql_demo",
        "user": "dfx_demo_user", "secret_ref": "env:DFX_SECRET_DEMO_MYSQL"}                       # no port: must default to 3306

# ---- validation of the connection settings
s, _ = call("POST", "/connections", dict(body, secret_ref="hunter2"), **A);        check("1a raw password as secret_ref -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(body, secret_ref="env:DATABASE_URL"), **A); check("1b platform variable as secret_ref -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(body, port=70000), **A);                   check("1c port out of range -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(body, host="bad host;"), **A);             check("1d bad host -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(body, sslmode="prefer"), **A);             check("1e sslmode 'prefer' is not offered for MySQL -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(body, database=""), **A);                  check("1f missing database -> 422", s == 422, s)
s, _ = call("POST", "/connections", dict(body, type="oracle"), **A);                check("1g unknown type -> 422", s == 422, s)

# ---- test BEFORE saving, then create
s, t = call("POST", "/connections/test", {k: v for k, v in body.items() if k not in ("workspace_id", "name")}, **A)
check("2a test-before-save connects", s == 200 and t.get("ok") is True and t.get("database") == "dfx_mysql_demo" and t.get("current_user", "").startswith("dfx_demo_user"), (s, t))
s, lst = call("GET", "/connections", **A);                                         check("2b testing did not save anything", s == 200 and lst == [], lst)
s, c = call("POST", "/connections", body, **A)
check("2c create connection (port defaulted to 3306, no password in the response)", s == 201 and c["config"]["port"] == 3306 and c["type"] == "mysql" and "password" not in json.dumps(c) and "demo_password" not in json.dumps(c), (s, c))
cid = c["id"]
s, _ = call("POST", "/connections", body, **A);                                     check("2d duplicate name -> 409", s == 409, s)
s, t = call("POST", f"/connections/{cid}/test", **A)
check("3 saved connection tests ok (real round trip)", s == 200 and t.get("ok") is True and t.get("server_version"), (s, t))

# ---- negative connection tests: meaningful messages, never the password
def test_variant(label, expect, **changes):
    s, t = call("POST", "/connections/test", {k: v for k, v in dict(body, **changes).items() if k not in ("workspace_id", "name")}, **A)
    txt = json.dumps(t)
    check(label, s == 200 and t.get("ok") is False and expect in txt and "demo_password" not in txt, (s, t))

test_variant("4a unreachable host -> readable error", "could not be resolved", host="no-such-host.invalid")
test_variant("4b closed port -> readable error", "cannot reach the MySQL server", port=1)
test_variant("4c wrong user -> access denied", "username or password is incorrect", user="nobody")
test_variant("4d missing database -> readable error", "database does not exist", database="no_such_db_xyz")
s, b = call("POST", "/connections", dict(body, name="db_broken", secret_ref="env:DFX_SECRET_NOT_SET"), **A)
s2, t2 = call("POST", f"/connections/{b['id']}/test", **A)
check("4e unset secret -> clear 422", s2 == 422 and "not set" in json.dumps(t2), (s2, t2))

# ---- edit
s, e = call("PUT", f"/connections/{cid}", {k: v for k, v in dict(body, port=3306, user="dfx_readonly", secret_ref="env:DFX_SECRET_DEMO_MYSQL_RO").items() if k not in ("workspace_id", "name")}, **A)
check("5a edit connection (switch to the read-only user)", s == 200 and e["config"]["user"] == "dfx_readonly" and e["name"] == "db_demo_mysql", (s, e))
s, _ = call("PUT", f"/connections/{cid}", {"type": "postgres", "host": "h", "database": "d", "user": "u"}, **A); check("5b the type cannot be changed -> 422", s == 422, s)
s, t = call("POST", f"/connections/{cid}/test", **A); check("5c edited connection connects as the read-only user", t.get("ok") is True and t.get("current_user", "").startswith("dfx_readonly"), t)

# ---- discovery and preview (through the read-only user)
s, sc = call("GET", f"/connections/{cid}/schemas", **A);          check("6a schemas include dfx_mysql_demo, no system schemas", s == 200 and "dfx_mysql_demo" in sc and "mysql" not in sc and "information_schema" not in sc, (s, sc))
s, ob = call("GET", f"/connections/{cid}/objects" + q(schema="dfx_mysql_demo"), **A)
check("6b objects list both demo tables", s == 200 and {"customers_src", "customers_dim"} <= {o["name"] for o in ob}, (s, ob))
s, co = call("GET", f"/connections/{cid}/columns" + q(schema="dfx_mysql_demo", table="customers_src"), **A)
types = {x["name"]: x.get("engine_type") for x in co} if s == 200 else {}
check("6c columns carry types and nullability; tinyint(1) -> boolean, decimal -> decimal", s == 200 and types.get("customer_id") == "integer" and types.get("is_vip") == "boolean" and types.get("balance") == "decimal"
      and next(x for x in co if x["name"] == "balance")["nullable"] is True and next(x for x in co if x["name"] == "customer_id")["nullable"] is False, (s, co))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="customers_src"), **A); check("6d preview shows 8 source rows", s == 200 and len(pv["rows"]) == 8, (s, pv))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="x`; DROP TABLE customers_src;--"), **A); check("6e injection attempt just fails (502)", s == 502, (s, pv))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="customers_src"), **A); check("6f source table still intact", s == 200 and len(pv["rows"]) == 8, (s, pv))
s, pv = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="no_such_table"), **A); check("6g missing table -> readable 502", s == 502 and "table does not exist" in json.dumps(pv), (s, pv))

spec = json.load(open(os.path.join("samples", "mysql_customer_load.json")))

# ---- insufficient permissions: the read-only user can plan the mapping but not write
s, r = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a}, **A)
check("7a read-only user: run fails cleanly and rolls back", r.get("status") == "failed" and r.get("targets", {}).get("tgt", {}).get("status") == "rolled_back" and "insufficient privileges" in json.dumps(r), r)

# ---- back to the read/write user: the real sample mapping
s, _ = call("PUT", f"/connections/{cid}", {k: v for k, v in dict(body, port=3306).items() if k not in ("workspace_id", "name")}, **A)
s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="customers_dim"), **A)
if not (s == 200 and dim["rows"] == []):
    sys.exit("customers_dim is not empty: re-run db/demo/mysql_setup_demo.sql to reset the demo data, then try again")
s, r = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a}, **A)
n = r.get("nodes", {}) if isinstance(r, dict) else {}
check("8a CSV -> MySQL mapping runs and commits", s == 200 and r.get("status") == "succeeded_with_warnings" and r.get("targets", {}).get("tgt", {}).get("status") == "committed", (s, r))
check("8b row accounting: 8 read, 2 bad CSV rows rejected, 3 filtered, 3 written, balanced", n.get("src", {}).get("rows_in") == 8 and n.get("src", {}).get("rejected") == 2 and n.get("flt", {}).get("filtered") == 3 and n.get("tgt", {}).get("written") == 3 and r.get("balanced") is True, n)
check("8c password not present in the run result", "demo_password" not in json.dumps(r), "password leaked")
s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="customers_dim"), **A)
cols = dim["columns"]; rows = {row[cols.index("customer_id")]: row for row in dim["rows"]}
check("9a MySQL table holds customers 1, 5, 7", sorted(rows) == [1, 5, 7], dim)
check("9b values transformed (ALICE RAO/GOLD, ESHA PATEL/STANDARD, GITA MENON/GOLD) and the DATE column arrived",
      rows[1][cols.index("customer_name")] == "ALICE RAO" and rows[1][cols.index("tier")] == "GOLD" and rows[5][cols.index("tier")] == "STANDARD"
      and rows[7][cols.index("customer_name")] == "GITA MENON" and str(rows[1][cols.index("signup_date")]).startswith("2024-01-15"), rows)
s, r2 = call("POST", "/dev/run", {"spec": spec, "workspace_id": ws_a}, **A)
s, dim = call("GET", f"/connections/{cid}/preview" + q(schema="dfx_mysql_demo", table="customers_dim"), **A)
check("10 running again does not duplicate rows (ON DUPLICATE KEY UPDATE)", r2.get("status") == "succeeded_with_warnings" and len(dim["rows"]) == 3, (r2.get("status"), len(dim["rows"])))

# ---- MySQL -> CSV
s, r3 = call("POST", "/dev/run", {"spec": json.load(open(os.path.join("samples", "mysql_to_csv.json"))), "workspace_id": ws_a}, **A)
check("11 MySQL -> CSV mapping runs (7 ACTIVE source rows) and balances", r3.get("status") == "succeeded" and r3.get("nodes", {}).get("tgt", {}).get("written") == 7 and r3.get("balanced") is True, r3)

# ---- bad mapping inputs
bad = json.loads(json.dumps(spec)); bad["nodes"][3]["config"]["object"] = "dfx_mysql_demo.no_such_table"
s, r4 = call("POST", "/dev/run", {"spec": bad, "workspace_id": ws_a}, **A); check("12a missing target table -> validation error", r4.get("phase") == "validation" and "not found" in json.dumps(r4), r4)
bad = json.loads(json.dumps(spec)); bad["nodes"][3]["config"]["fields"][2]["target"] = "no_such_col"
s, r5 = call("POST", "/dev/run", {"spec": bad, "workspace_id": ws_a}, **A); check("12b missing target column -> validation error", r5.get("phase") == "validation" and "no_such_col" in json.dumps(r5), r5)
bad = json.loads(json.dumps(spec)); bad["nodes"][3]["config"]["keys"] = ["customer_name"]
s, r6 = call("POST", "/dev/run", {"spec": bad, "workspace_id": ws_a}, **A); check("12c upsert key without a unique index -> validation error", r6.get("phase") == "validation" and "PRIMARY KEY or UNIQUE" in json.dumps(r6), r6)
bad = json.loads(json.dumps(spec)); bad["nodes"][3]["config"]["connection"] = "nope"
s, r7 = call("POST", "/dev/run", {"spec": bad, "workspace_id": ws_a}, **A); check("12d unknown connection name -> validation error", r7.get("phase") == "validation" and "not found" in json.dumps(r7), r7)
badq = {"spec_version": "1.0", "mapping_id": "m", "nodes": [{"id": "s", "type": "mysql_source", "config": {"connection": "db_demo_mysql", "query": "SELEC broken"}},
        {"id": "t", "type": "csv_target", "config": {"path": "out/x.csv", "strategy": "truncate_load", "confirm_truncate": True}}], "edges": [{"from": "s.out", "to": "t.in"}]}
s, r8 = call("POST", "/dev/run", {"spec": badq, "workspace_id": ws_a}, **A); check("12e invalid SQL -> validation error with a syntax message", r8.get("phase") == "validation" and "syntax error" in json.dumps(r8), r8)

# ---- isolation between organisations
tb, org_b, ws_b = new_org("Beta")
s, lst = call("GET", "/connections", token=tb, org=org_b);                       check("13a Beta sees no connections", s == 200 and lst == [], (s, lst))
s, _ = call("GET", f"/connections/{cid}/schemas", token=tb, org=org_b);         check("13b Beta cannot browse Alpha's MySQL connection (404)", s == 404, s)
s, _ = call("PUT", f"/connections/{cid}", {k: v for k, v in body.items() if k not in ("workspace_id", "name")}, token=tb, org=org_b); check("13c Beta cannot edit it (404)", s == 404, s)
s, _ = call("DELETE", f"/connections/{cid}", token=tb, org=org_b);              check("13d Beta cannot delete it (404)", s == 404, s)

s, au = call("GET", "/audit", **A)
acts = [x["action"] for x in au]
check("14 audit records create, update, test, preview, runs", {"connection.create", "connection.update", "connection.test", "connection.preview", "run.dev"} <= set(acts), acts)
s, _ = call("DELETE", f"/connections/{cid}", **A);                              check("15a delete connection", s == 204, s)
s, lst = call("GET", "/connections", **A);                                       check("15b only the 'db_broken' one is left", s == 200 and [x["name"] for x in lst] == ["db_broken"], lst)

print("\nALL MYSQL CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
