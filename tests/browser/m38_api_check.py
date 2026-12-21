"""M38 check of the Stored Procedure transformation through the REAL backend, PostgreSQL and MySQL / MariaDB (running stack, see README.md in this folder):
creates the two test connections, browses procedures, reads parameter metadata, detects a result set with the rolled-back test call, saves / reloads / validates /
analyzes / previews / runs the sample mappings, and checks the files and the databases against hand-written expectations; failure cases (missing procedure, changed
signature, invalid configuration, rejected records) must come back as meaningful messages and never leak the password.
Backend on 127.0.0.1:8765 (DATAFLOWX_DATA_ROOT = DFX_DATA_ROOT, default /tmp/dfxdata); the test databases of tests/sp_db.py. Writes /tmp/ids38.json and /tmp/sess.json."""
import csv, json, os, shutil, sys, time, urllib.request, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, ROOT)
from tests import sp_db
B = "http://127.0.0.1:8765/api/v1"; tok = org = None
DATA = os.environ.get("DFX_DATA_ROOT", "/tmp/dfxdata")
results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + (f"  :: {str(detail)[:300]}" if (detail and not ok) else ""))
def call(method, path, body=None):
    req = urllib.request.Request(B + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok, "X-Org-Id": org} if tok else {})})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or "null")
os.makedirs(f"{DATA}/source_files", exist_ok=True); os.makedirs(f"{DATA}/target_files", exist_ok=True)
shutil.copy(os.path.join(ROOT, "samples", "source_files", "m38_customer_accounts.csv"), f"{DATA}/source_files/")
sp_db.load_pg(); sp_db.load_mysql()
for t in ("dfx_sp.customer_account_log", "dfx_sp.log_entries"): sp_db.execute("postgres", f"DELETE FROM {t}")
for t in ("customer_account_log", "log_entries"): sp_db.execute("mysql", f"DELETE FROM {t}")

email = f"m38-{int(time.time())}@example.com"
call("POST", "/auth/register", {"org_name": "M38 Org", "email": email, "display_name": "M38", "password": "m38-test-password"})
s, r = call("POST", "/auth/login", {"email": email, "password": "m38-test-password"}); tok = r["access_token"]; o = r["organizations"][0]; org = o.get("id") or o.get("organization_id") or o.get("org_id")
json.dump({"token": tok, "org": org}, open("/tmp/sess.json", "w"))
s, ws = call("GET", "/workspaces"); wid = ws[0]["id"] if isinstance(ws, list) else ws["items"][0]["id"]
s, p = call("POST", "/projects", {"workspace_id": wid, "name": "M38 Project " + time.strftime("%H%M%S")}); pid = p["id"]

def conn(name, cfg):
    return call("POST", "/connections", {"workspace_id": wid, "name": name, "type": cfg["type"], "host": cfg["host"], "port": cfg["port"], "database": cfg["database"], "user": cfg["user"], "password": cfg["password"], "sslmode": "disable"})
s, pgc = conn("db_m38_pg_sp_test", sp_db.PG); check("connection: PostgreSQL test connection created, the password is never returned", s == 201 and sp_db.PG["password"] not in json.dumps(pgc), (s, pgc))
s, myc = conn("db_m38_mysql_sp_test", sp_db.MY); check("connection: MySQL / MariaDB test connection created, the password is never returned", s == 201 and sp_db.MY["password"] not in json.dumps(myc), (s, myc))
PGID, MYID = pgc["id"], myc["id"]
s, tr = call("POST", f"/connections/{PGID}/test"); check("connection: the PostgreSQL connection tests ok", s == 200 and tr.get("ok") is True, tr)
s, tr = call("POST", f"/connections/{MYID}/test"); check("connection: the MySQL connection tests ok", s == 200 and tr.get("ok") is True, tr)

# ---- browsing and metadata
s, sc = call("GET", f"/connections/{PGID}/schemas"); check("browse: schemas of the PostgreSQL connection include dfx_sp", s == 200 and "dfx_sp" in sc, sc)
s, sc = call("GET", f"/connections/{MYID}/schemas"); check("browse: schemas of the MySQL connection include dfx_sp_test", s == 200 and "dfx_sp_test" in sc, sc)
s, pl = call("GET", f"/connections/{PGID}/procedures?schema=dfx_sp"); names = {(x["name"], x["type"]) for x in pl}
check("browse: PostgreSQL procedures and functions are listed with their kind", s == 200 and ("sp_process_customer_account", "procedure") in names and ("fn_customer_account_result", "function") in names, pl[:3])
s, pl = call("GET", f"/connections/{MYID}/procedures?schema=dfx_sp_test"); names = {(x["name"], x["type"]) for x in pl}
check("browse: MySQL procedures and functions are listed with their kind", s == 200 and ("sp_process_customer_account", "procedure") in names and ("fn_add_tax", "function") in names, pl[:3])
s, pl = call("GET", f"/connections/{PGID}/procedures?schema=no_such_schema"); check("browse: an unknown schema gives an empty list, not an error", s == 200 and pl == [], (s, pl))
s, pl = call("GET", f"/connections/{PGID}/procedures?schema=bad%20schema"); check("browse: a schema name that is not a plain name is refused", s in (400, 422, 502), (s, pl))
s, m = call("GET", f"/connections/{PGID}/procedure?name=sp_process_customer_account&schema=dfx_sp")
check("metadata: PostgreSQL procedure parameters (4 IN, 3 OUT) in call order", s == 200 and [(p["name"], p["direction"]) for p in m["parameters"]] == [("in_customer_id", "in"), ("in_customer_name", "in"), ("in_account_type", "in"), ("in_account_balance", "in"), ("out_process_status", "out"), ("out_process_message", "out"), ("out_account_reference", "out")], m)
s, m = call("GET", f"/connections/{MYID}/procedure?name=sp_process_customer_account&schema=dfx_sp_test")
check("metadata: MySQL procedure parameters with datatypes and precision", s == 200 and [(p["direction"], p["data_type"]) for p in m["parameters"]][:4] == [("in", "int(11)"), ("in", "varchar(100)"), ("in", "varchar(20)"), ("in", "decimal(14,2)")] and m["parameters"][3]["precision"] == 14 and m["parameters"][3]["scale"] == 2, m)
check("metadata: MySQL says honestly that it cannot list result sets", m["result_sets_known"] is False and any("Detect result set" in n for n in m["notes"]), m["notes"])
s, m = call("GET", f"/connections/{PGID}/procedure?name=fn_customer_account_result&schema=dfx_sp")
check("metadata: a PostgreSQL function that returns a table exposes its columns", s == 200 and m["routine_type"] == "function" and [c["name"] for c in m["result_columns"]] == ["customer_id", "customer_name", "account_reference", "account_status", "processed_timestamp"], m)
for fn, cols in (("fn_setof_table", ["id", "name", "bal"]), ("fn_composite", ["id", "name", "bal"]), ("fn_setof_out", ["a", "b"])):
    s, m = call("GET", f"/connections/{PGID}/procedure?name={fn}&schema=dfx_sp")
    check(f"metadata: PostgreSQL {fn} exposes its result columns {cols} and no OUT parameters", s == 200 and m["returns"] == "table" and [c["name"] for c in m["result_columns"]] == cols and all(p["direction"] == "in" for p in m["parameters"]), m)
s, pl = call("GET", f"/connections/{PGID}/procedures?schema=dfx_sp"); check("browse: functions of every shape are listed (RETURNS TABLE, SETOF table, composite, SETOF record, scalar)", {"fn_customer_account_result", "fn_setof_table", "fn_composite", "fn_setof_out", "fn_setof_scalar", "fn_add_tax"} <= {x["name"] for x in pl}, [x["name"] for x in pl])
s, m = call("GET", f"/connections/{PGID}/procedure?name=fn_add_tax&schema=dfx_sp"); check("metadata: a scalar function has a RETURN parameter", s == 200 and m["parameters"][-1]["direction"] == "return", m)
s, m = call("GET", f"/connections/{PGID}/procedure?name=sp_adjust_balance&schema=dfx_sp"); check("metadata: an INOUT parameter is reported as INOUT", s == 200 and m["parameters"][0]["direction"] == "inout", m)
s, m = call("GET", f"/connections/{PGID}/procedure?name=fn_over&schema=dfx_sp"); check("metadata: an overloaded function asks which one (meaningful message)", s in (422, 502) and "overloaded" in json.dumps(m), (s, m))
s, m = call("GET", f"/connections/{PGID}/procedure?name=nope&schema=dfx_sp"); check("metadata: a missing procedure is a meaningful error", s in (422, 502) and "was not found" in json.dumps(m), (s, m))
s, m = call("GET", f"/connections/{MYID}/procedure?name=nope&schema=dfx_sp_test"); check("metadata: a missing MySQL procedure is a meaningful error", s in (422, 502) and "was not found" in json.dumps(m), (s, m))
s, m = call("GET", f"/connections/{PGID}/procedure?name=x;DROP&schema=dfx_sp"); check("metadata: a name that is not a plain name is refused", s in (400, 422, 502), (s, m))
s, pr = call("POST", f"/connections/{MYID}/procedure/probe", {"name": "sp_process_customer_account", "schema": "dfx_sp_test", "routine_type": "procedure",
    "parameters": [{"name": "IN_CUSTOMER_ID", "direction": "in", "data_type": "int(11)"}, {"name": "IN_CUSTOMER_NAME", "direction": "in", "data_type": "varchar(100)"}, {"name": "IN_ACCOUNT_TYPE", "direction": "in", "data_type": "varchar(20)"},
                   {"name": "IN_ACCOUNT_BALANCE", "direction": "in", "data_type": "decimal(14,2)"}, {"name": "OUT_PROCESS_STATUS", "direction": "out", "data_type": "varchar(20)"}, {"name": "OUT_PROCESS_MESSAGE", "direction": "out", "data_type": "varchar(200)"}, {"name": "OUT_ACCOUNT_REFERENCE", "direction": "out", "data_type": "varchar(30)"}],
    "values": {"IN_CUSTOMER_ID": "1", "IN_CUSTOMER_NAME": "A", "IN_ACCOUNT_TYPE": "SAVINGS", "IN_ACCOUNT_BALANCE": "5"}})
check("probe: the test call finds the five result columns and is rolled back", s == 200 and [(c["name"], c["type"]) for c in pr["result_sets"][0]["columns"]] == [("CUSTOMER_ID", "integer"), ("CUSTOMER_NAME", "string"), ("ACCOUNT_REFERENCE", "string"), ("ACCOUNT_STATUS", "string"), ("PROCESSED_TIMESTAMP", "timestamp")] and pr["rolled_back"] and sp_db.query("mysql", "SELECT count(*) FROM customer_account_log")[0][0] == 0, pr)
check("probe: no row value is returned (only the shape)", "Account processed" not in json.dumps(pr) and "ACC-SAV" not in json.dumps(pr))
s, pr = call("POST", f"/connections/{MYID}/procedure/probe", {"name": "sp_process_customer_account", "schema": "dfx_sp_test", "parameters": [{"name": "x", "direction": "in", "data_type": "int); DROP TABLE x;--"}], "values": {}})
check("probe: an unsafe datatype is refused", s in (400, 422, 502), (s, pr))

# ---- the sample mappings through the persistence API
spec_pg = json.load(open(os.path.join(ROOT, "samples", "m38_stored_procedure_test_postgres.json"))); spec_my = json.load(open(os.path.join(ROOT, "samples", "m38_stored_procedure_test_mysql.json")))
s, mp = call("POST", f"/projects/{pid}/mappings", {"name": "M38_Stored_Procedure_Test_PostgreSQL", "spec": spec_pg}); check("save: the PostgreSQL test mapping is created through the real persistence API", s in (200, 201), (s, mp)); MPG = mp["id"]
s, mm = call("POST", f"/projects/{pid}/mappings", {"name": "M38_Stored_Procedure_Test_MySQL", "spec": spec_my}); check("save: the MySQL test mapping is created", s in (200, 201), (s, mm)); MMY = mm["id"]
s, g = call("GET", f"/mappings/{MPG}"); check("reload: the stored PostgreSQL spec is identical (every node, parameter and setting)", g["spec"] == spec_pg)
s, g = call("GET", f"/mappings/{MMY}"); check("reload: the stored MySQL spec is identical", g["spec"] == spec_my)
for lab, mid in (("PostgreSQL", MPG), ("MySQL", MMY)):
    s, v = call("POST", f"/mappings/{mid}/validate", {}); check(f"validate: the {lab} mapping is valid", v.get("valid") is True, v.get("errors"))
s, a = call("POST", f"/mappings/{MPG}/analyze", {"spec": spec_pg}); fl = a.get("fields", {}); meta = a.get("meta", {})
check("analyze: OUT parameters are known as output ports before any run, and reach the target", fl.get("sp_account", [])[-3:] == ["OUT_PROCESS_STATUS", "OUT_PROCESS_MESSAGE", "OUT_ACCOUNT_REFERENCE"] and fl.get("tgt_accounts", [])[-3:] == fl["sp_account"][-3:], fl.get("sp_account"))
check("analyze: the result-set function node exposes its RS_ columns", fl.get("sp_account_result", [])[-5:] == ["RS_CUSTOMER_ID", "RS_CUSTOMER_NAME", "RS_ACCOUNT_REFERENCE", "RS_ACCOUNT_STATUS", "RS_PROCESSED_TIMESTAMP"], fl.get("sp_account_result"))
check("analyze: the designer is told the routine exists and matches the saved parameters", meta.get("sp_account", {}).get("exists") is True and meta["sp_account"]["drift"] == [], meta.get("sp_account"))
s, a = call("POST", f"/mappings/{MMY}/analyze", {"spec": spec_my}); fl = a.get("fields", {})
check("analyze: MySQL OUT parameters and result columns are output ports", fl.get("sp_account", [])[-8:] == ["OUT_PROCESS_STATUS", "OUT_PROCESS_MESSAGE", "OUT_ACCOUNT_REFERENCE", "RS_CUSTOMER_ID", "RS_CUSTOMER_NAME", "RS_ACCOUNT_REFERENCE", "RS_ACCOUNT_STATUS", "RS_PROCESSED_TIMESTAMP"], fl.get("sp_account"))

# invalid configurations come back with the engine's words
def variant(spec, nid, fn):
    sp = json.loads(json.dumps(spec)); fn([n for n in sp["nodes"] if n["id"] == nid][0]["config"]); return sp
def analyze(label, fn, expect, spec=spec_pg, nid="sp_account", mid=MPG):
    s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": variant(spec, nid, fn)}); errs = " | ".join(e for e in a.get("errors", []) if nid in e)
    check(f"analyze [{label}]: {expect!r} reported", expect in errs and a.get("valid") is False, errs[:260])
analyze("no connection", lambda c: c.pop("connection"), "select a database connection")
analyze("unknown connection", lambda c: c.update(connection="db_nope"), "not found")
analyze("no procedure", lambda c: c.update(procedure=""), "select or type the Procedure Name")
analyze("unsafe procedure name", lambda c: c.update(procedure="p; DROP TABLE x"), "is not a plain name")
analyze("bad timeout", lambda c: c.update(timeout_seconds=0), "Execution Timeout must be a whole number of seconds")
analyze("input from a missing field", lambda c: c["parameters"][0].update(value="NOPE"), "is not an incoming field")
analyze("duplicate parameter", lambda c: c["parameters"].append(dict(c["parameters"][0])), "is listed twice")
analyze("unsafe datatype", lambda c: c["parameters"][0].update(data_type="integer); DROP"), "is not a plain type name")
analyze("output name clash", lambda c: c["parameters"][4].update(output_field="CUSTOMER_ID"), "has the same name as another field")
analyze("result columns missing", lambda c: c.update(result_handling="rows"), "no result columns are defined", nid="sp_account")
analyze("MySQL binding by name", lambda c: c.update(binding_mode="name"), "can only bind parameters by position", spec=spec_my, mid=MMY)
analyze("retries with autocommit", lambda c: c.update(transaction="autocommit", retries=1), "Retries need a call that can be undone")

# ---- preview
s, pv = call("POST", f"/mappings/{MPG}/preview", {"node_id": "sp_account", "spec": spec_pg}); out = ((pv or {}).get("outputs") or [{}])[0]
check("preview: the procedure's OUT values are shown (reference ACC-SAV-001001)", out.get("row_count", 0) > 0 and out["rows"][0].get("OUT_ACCOUNT_REFERENCE") == "ACC-SAV-001001", str(pv)[:300])
check("preview: the calls were rolled back (the audit table is still empty)", sp_db.query("postgres", "SELECT count(*) FROM dfx_sp.customer_account_log")[0][0] == 0)
s, pv = call("POST", f"/mappings/{MMY}/preview", {"node_id": "sp_account", "spec": spec_my}); out = ((pv or {}).get("outputs") or [{}])[0]
check("preview: MySQL shows OUT values and result-set columns, and keeps nothing", out.get("rows", [{}])[0].get("RS_ACCOUNT_STATUS") == "ACTIVE" and sp_db.query("mysql", "SELECT count(*) FROM customer_account_log")[0][0] == 0, str(pv)[:300])

# ---- real runs
for f in os.listdir(f"{DATA}/target_files"):
    if f.startswith("m38_"): os.unlink(f"{DATA}/target_files/{f}")
EXPECTED = [("OK", "Account processed", "ACC-SAV-001001"), ("OK", "Account processed", "ACC-CUR-001002"), ("OK", "Account processed", "ACC-PRE-001003"), ("OK", "Account processed", "ACC-PRE-001004"), ("REVIEW", "Premium accounts need a balance of at least 10000", "ACC-PRE-001005"),
            ("OK", "Account processed", "ACC-SAV-001006"), ("REJECTED", "Customer name is required", ""), ("REJECTED", "Unknown account type GOLD", ""), ("REJECTED", "Balance cannot be negative", ""), ("REJECTED", "Invalid customer id", ""), ("REJECTED", "Balance cannot be negative", ""), ("OK", "Account processed", "ACC-CUR-001012")]
def rows(name): return list(csv.DictReader(open(f"{DATA}/target_files/{name}", encoding="utf-8")))
s, r = call("POST", f"/mappings/{MPG}/run", {"draft": True}); res = r.get("result") or {}
check("run PostgreSQL: the mapping succeeds and the numbers balance", r.get("status") == "succeeded" and res.get("balanced") is True, f"{r.get('status')} {res.get('error')} {res.get('validation_errors')}")
d = (res.get("nodes") or {}).get("sp_account", {}).get("details", {})
check("run PostgreSQL: statistics (12 calls, 12 succeeded, committed per call, duration reported)", d.get("calls") == 12 and d.get("succeeded") == 12 and d.get("outcome") == "committed_per_call" and "duration_ms" in d and d.get("procedure") == "dfx_sp.sp_process_customer_account", d)
t1 = rows("m38_t1_accounts_postgres.csv")
check("run PostgreSQL: target holds status, message and reference for all 12 customers (valid, invalid, NULL and boundary cases)", [(x["OUT_PROCESS_STATUS"], x["OUT_PROCESS_MESSAGE"], x["OUT_ACCOUNT_REFERENCE"]) for x in t1] == EXPECTED, t1[:2])
t2 = rows("m38_t2_results_postgres.csv")
check("run PostgreSQL: the result-set function's columns reach the second target", len(t2) == 12 and [x["RS_ACCOUNT_STATUS"] for x in t2][4] == "PENDING" and all(x["RS_PROCESSED_TIMESTAMP"] for x in t2), t2[:1])
check("run PostgreSQL: the procedure's work is in the database (12 audit rows: 6 OK, 5 REJECTED, 1 REVIEW)", sp_db.query("postgres", "SELECT process_status, count(*) FROM dfx_sp.customer_account_log GROUP BY 1 ORDER BY 1") == [("OK", 6), ("REJECTED", 5), ("REVIEW", 1)])
s, r = call("POST", f"/mappings/{MMY}/run", {"draft": True}); res = r.get("result") or {}
check("run MySQL: the mapping succeeds and the numbers balance", r.get("status") == "succeeded" and res.get("balanced") is True, f"{r.get('status')} {res.get('error')} {res.get('validation_errors')}")
t3 = rows("m38_t1_accounts_mysql.csv")
check("run MySQL: OUT parameters for all 12 customers equal the expected values", [(x["OUT_PROCESS_STATUS"], x["OUT_PROCESS_MESSAGE"], x["OUT_ACCOUNT_REFERENCE"]) for x in t3] == EXPECTED, t3[:2])
check("run MySQL: result-set columns (id, name, reference, status, timestamp) are in the same records", [x["RS_ACCOUNT_STATUS"] for x in t3] == ["ACTIVE"] * 4 + ["PENDING", "ACTIVE"] + ["REJECTED"] * 5 + ["ACTIVE"] and all(x["RS_PROCESSED_TIMESTAMP"] for x in t3))
check("run MySQL: 12 audit rows were committed", sp_db.query("mysql", "SELECT count(*) FROM customer_account_log")[0][0] == 12)
check("run: no password anywhere in the run results", sp_db.PG["password"] not in json.dumps(res, default=str) and sp_db.MY["password"] not in json.dumps(res, default=str))

# ---- failures
def run_variant(spec, nid, fn, name):
    s, m = call("POST", f"/projects/{pid}/mappings", {"name": name, "spec": variant(spec, nid, fn)}); s, r = call("POST", f"/mappings/{m['id']}/run", {"draft": True}); return r, m["id"]
r, _ = run_variant(spec_pg, "sp_account", lambda c: c.update(procedure="sp_does_not_exist"), "M38_Missing_Procedure")
check("failure: a missing procedure fails the run before any call, naming the procedure", r.get("status") == "failed" and "was not found" in str((r.get("result") or {}).get("error")), (r.get("result") or {}).get("error"))
r, _ = run_variant(spec_pg, "sp_account", lambda c: (c["parameters"][4].update(direction="inout")), "M38_Changed_Signature")
check("failure: a changed signature is found before any call and tells the user to refresh the metadata", r.get("status") == "failed" and "no longer match the database" in str((r.get("result") or {}).get("error")) and "Refresh the procedure metadata" in str((r.get("result") or {}).get("error")), (r.get("result") or {}).get("error"))
bad = dict(spec_pg); 
s, m = call("POST", f"/projects/{pid}/mappings", {"name": "M38_Bad_Connection", "spec": variant(spec_pg, "sp_account", lambda c: c.update(connection="db_nope"))}); s, r = call("POST", f"/mappings/{m['id']}/run", {"draft": True})
check("failure: an unknown connection is a validation error, nothing runs", r.get("status") == "failed" and (r.get("result") or {}).get("phase") == "validation", (r.get("result") or {}).get("validation_errors"))
fail_spec = json.loads(json.dumps(spec_pg)); 
for n in fail_spec["nodes"]:
    if n["id"] == "sp_account":
        n["config"] = {"connection": "db_m38_pg_sp_test", "schema": "dfx_sp", "procedure": "sp_fail_if_negative", "routine_type": "procedure", "on_error": "reject", "parameters": [{"name": "p_value", "direction": "in", "data_type": "integer", "source": "field", "value": "CUSTOMER_ID_IN"}]}
fail_spec["nodes"] = [n for n in fail_spec["nodes"] if n["id"] not in ("sp_account_result", "tgt_results")]; fail_spec["edges"] = [e for e in fail_spec["edges"] if "result" not in e["from"] and "result" not in e["to"]]
fail_spec["nodes"][1]["config"]["outputs"][0]["expr"] = "CUSTOMER_ID - 1005"
for f in ("m38_rejects_postgres.csv",): 
    if os.path.exists(f"{DATA}/target_files/{f}"): os.unlink(f"{DATA}/target_files/{f}")
sp_db.execute("postgres", "DELETE FROM dfx_sp.log_entries")
s, m = call("POST", f"/projects/{pid}/mappings", {"name": "M38_Rejected_Records", "spec": fail_spec}); s, r = call("POST", f"/mappings/{m['id']}/run", {"draft": True}); res = r.get("result") or {}
check("rejected records: records whose call fails are rejected with a reason, the others continue", r.get("status") == "succeeded_with_warnings" and res.get("balanced") is True and res["nodes"]["sp_account"]["rejected"] == 5, f"{r.get('status')} {res.get('error')} {res.get('validation_errors')}")
rej = open(f"{DATA}/target_files/m38_rejects_postgres.csv").read() if os.path.exists(f"{DATA}/target_files/m38_rejects_postgres.csv") else ""
check("rejected records: the rejects file names the code and the database's message", "SP_ERROR_EXECUTION" in rej and "negative value not allowed" in rej, rej[:300])
check("rejected records: the failed calls were undone, the others committed (7 audit rows)", len(sp_db.query("postgres", "SELECT msg FROM dfx_sp.log_entries")) == 7)
json.dump({"pid": pid, "wid": wid, "mpg": MPG, "mmy": MMY, "pgid": PGID, "myid": MYID}, open("/tmp/ids38.json", "w"))
print("passed", sum(results), "of", len(results))
