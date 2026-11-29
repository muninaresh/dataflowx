"""Engine-level end-to-end test against a REAL MySQL / MariaDB server (no backend, no Docker needed).
It creates its OWN throw-away database and users, runs the sample mapping through the real engine and PyMySQL, verifies
the result with independent SQL, runs the negative cases, then drops everything it created. It refuses to run if the
database already exists, so existing data can never be touched.

  pip install pymysql cryptography
  DFX_E2E_ADMIN_PASSWORD=... python3 tests/e2e_mysql_real.py           (run from the project folder)

Env:  DFX_E2E_HOST (127.0.0.1)  DFX_E2E_PORT (3306)  DFX_E2E_ADMIN_USER (root)  DFX_E2E_ADMIN_PASSWORD (required)
The admin account only needs CREATE DATABASE / CREATE USER / GRANT rights."""
import csv, json, os, shutil, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pymysql
from engine.connectors import mysql as my
from engine.runner import run_spec

HOST, PORT = os.environ.get("DFX_E2E_HOST", "127.0.0.1"), int(os.environ.get("DFX_E2E_PORT", "3306"))
ADMIN, ADMIN_PW = os.environ.get("DFX_E2E_ADMIN_USER", "root"), os.environ.get("DFX_E2E_ADMIN_PASSWORD")
DB, RW, RO, RW_PW, RO_PW = "dfx_e2e_test", "dfx_e2e_rw", "dfx_e2e_ro", "e2e-rw-Passw0rd!", "e2e-ro-Passw0rd!"
SAMPLES = Path(__file__).resolve().parent.parent / "samples"
failed = 0


def check(label, cond, detail=""):
    global failed
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"   -> {str(detail)[:500]}"))
    if not cond: failed += 1


if not ADMIN_PW:
    sys.exit("set DFX_E2E_ADMIN_PASSWORD (and DFX_E2E_HOST / DFX_E2E_PORT / DFX_E2E_ADMIN_USER if needed)")
admin = pymysql.connect(host=HOST, port=PORT, user=ADMIN, password=ADMIN_PW, autocommit=True)


def sql(statement, params=None, conn=None):
    with (conn or admin).cursor() as cur:
        cur.execute(statement, params)
        return cur.fetchall()


if sql("SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s", (DB,)):
    sys.exit(f"database {DB} already exists: refusing to touch it. Drop it yourself if it is a leftover of an earlier run.")

tmp = Path(tempfile.mkdtemp())
try:
    sql(f"CREATE DATABASE `{DB}` CHARACTER SET utf8mb4")
    sql(f"CREATE TABLE `{DB}`.dim (customer_id INT NOT NULL PRIMARY KEY, customer_name VARCHAR(100) NOT NULL, balance DECIMAL(12,2), "
        "tier VARCHAR(20), signup_date DATE, loaded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB")
    sql(f"CREATE TABLE `{DB}`.short_names (customer_id INT NOT NULL PRIMARY KEY, customer_name VARCHAR(8) NOT NULL) ENGINE=InnoDB")
    sql(f"CREATE TABLE `{DB}`.myisam_t (customer_id INT NOT NULL PRIMARY KEY, customer_name VARCHAR(50) NOT NULL) ENGINE=MyISAM")
    sql(f"CREATE TABLE `{DB}`.src (id INT PRIMARY KEY, name VARCHAR(20), vip TINYINT(1), amount DECIMAL(10,2), born DATE, seen DATETIME, note TEXT)")
    sql(f"INSERT INTO `{DB}`.src VALUES (1,'a',1,10.50,'2024-01-02','2024-01-02 03:04:05','x'),(2,'b',0,NULL,NULL,NULL,NULL),(3,'c',NULL,7,'2024-02-02','2024-02-02 00:00:00','z')")
    for user, pw, grants in ((RW, RW_PW, "SELECT, INSERT, UPDATE, DELETE"), (RO, RO_PW, "SELECT")):
        sql(f"CREATE USER IF NOT EXISTS '{user}'@'%%' IDENTIFIED BY %s", (pw,))
        sql(f"GRANT {grants} ON `{DB}`.* TO '{user}'@'%'")

    base = {"type": "mysql", "host": HOST, "port": PORT, "database": DB, "user": RW, "password": RW_PW, "sslmode": "disable"}
    conns = {"rw": base, "ro": dict(base, user=RO, password=RO_PW)}
    resolver = lambda name: dict(conns[name])
    shutil.copy(SAMPLES / "customers.csv", tmp / "customers.csv")
    (tmp / "out").mkdir()

    (tmp / "clean.csv").write_text("CUSTOMER_ID,CUSTOMER_NAME,STATUS,BALANCE,SIGNUP_DATE\n1,alice rao,ACTIVE,15000.50,2024-01-15\n5,esha patel,ACTIVE,5200.75,2024-04-22\n")

    def sample_spec(connection="rw", object_=f"{DB}.dim", strategy="upsert", csv_name="customers.csv", settings=None, **extra):
        spec = json.loads((SAMPLES / "mysql_customer_load.json").read_text())
        spec["nodes"][0]["config"]["path"] = csv_name
        if settings is not None: spec["settings"] = settings
        cfg = spec["nodes"][3]["config"]
        cfg.update(connection=connection, object=object_, strategy=strategy, **extra)
        if strategy != "upsert": cfg.pop("keys", None)
        return spec

    # ---- connection, discovery, metadata
    info = my.test(base)
    check("1 test connection (real round trip)", info["database"] == DB and info["current_user"].startswith(RW) and info["server_version"], info)
    check("2a schemas: the test database is listed, system schemas are not", DB in my.list_schemas(base) and "mysql" not in my.list_schemas(base))
    check("2b tables discovered", {"dim", "src"} <= {o["name"] for o in my.list_objects(base, DB)})
    cols = {c["name"]: c for c in my.get_columns(base, DB, "src")}
    check("2c metadata: names, types, nullability", cols["id"]["nullable"] is False and cols["amount"]["nullable"] is True and cols["name"]["column_type"] == "varchar(20)", cols)
    check("2d type mapping on real metadata", {n: c["engine_type"] for n, c in cols.items()} == {"id": "integer", "name": "string", "vip": "boolean", "amount": "decimal", "born": "date", "seen": "timestamp", "note": "string"}, {n: c["engine_type"] for n, c in cols.items()})
    names, rows = my.preview(base, DB, "src", 10)
    check("2e preview returns JSON-safe values", names[0] == "id" and len(rows) == 3 and rows[0][3] == "10.50" and rows[0][4] == "2024-01-02", rows)

    # ---- connection failures (real network / server behaviour)
    for label, cfg, expect in (("3a wrong password", dict(base, password="wrong"), "username or password is incorrect"),
                               ("3b unknown host", dict(base, host="no-such-host.invalid"), "could not be resolved"),
                               ("3c closed port", dict(base, port=1), "cannot reach the MySQL server"),
                               ("3d missing database", dict(base, database="no_such_db_xyz"), "database does not exist")):
        try: my.test(cfg); check(label, False, "connected unexpectedly")
        except Exception as exc:
            msg = my.short_error(exc, cfg)
            check(label, expect in msg and cfg["password"] not in msg, msg)

    # ---- THE SAMPLE MAPPING: CSV -> filter -> expression -> MySQL
    res = run_spec(sample_spec(), None, str(tmp), connections=resolver)
    n = res["nodes"]
    check("4a sample mapping status", res["status"] == "succeeded_with_warnings" and res["targets"]["tgt"]["status"] == "committed", res)
    check("4b row counts: 8 read, 2 rejected by CSV typing, 3 filtered, 3 written, balanced", (n["src"]["rows_in"], n["src"]["rejected"], n["flt"]["filtered"], n["tgt"]["written"], res["balanced"]) == (8, 2, 3, 3, True), n)
    got = sql(f"SELECT customer_id, customer_name, balance, tier, signup_date FROM `{DB}`.dim ORDER BY customer_id")    # independent verification
    check("4c rows verified with independent SQL", [(r[0], r[1], str(r[2]), r[3], str(r[4])) for r in got] == [
        (1, "ALICE RAO", "15000.50", "GOLD", "2024-01-15"), (5, "ESHA PATEL", "5200.75", "STANDARD", "2024-04-22"), (7, "GITA MENON", "10000.00", "GOLD", "2024-06-18")], got)
    check("4d rejects file written", len(list(csv.reader(open(tmp / "out" / "mysql_customer_rejects.csv")))) == 3)
    res = run_spec(sample_spec(), None, str(tmp), connections=resolver)
    check("4e re-run is idempotent (upsert)", sql(f"SELECT COUNT(*) FROM `{DB}`.dim")[0][0] == 3 and res["nodes"]["tgt"]["written"] == 3)

    # ---- load modes
    sql(f"UPDATE `{DB}`.dim SET customer_name = 'CHANGED' WHERE customer_id = 1")
    run_spec(sample_spec(), None, str(tmp), connections=resolver)
    check("5a upsert updates changed rows", sql(f"SELECT customer_name FROM `{DB}`.dim WHERE customer_id = 1")[0][0] == "ALICE RAO")
    res = run_spec(sample_spec(strategy="append"), None, str(tmp), connections=resolver)
    check("5b append: duplicate keys are REJECTED row by row, run continues, nothing duplicated",
          res["status"] == "succeeded_with_warnings" and res["nodes"]["tgt"]["rejected"] == 3 and res["nodes"]["tgt"]["written"] == 0 and sql(f"SELECT COUNT(*) FROM `{DB}`.dim")[0][0] == 3
          and any(r["code"] == "MYSQL_1062" for r in res["rejects_sample"]), res)
    sql(f"INSERT INTO `{DB}`.dim (customer_id, customer_name) VALUES (99, 'STALE')")
    res = run_spec(sample_spec(strategy="truncate_load", confirm_truncate=True), None, str(tmp), connections=resolver)
    check("5c truncate_load replaces the data", [r[0] for r in sql(f"SELECT customer_id FROM `{DB}`.dim ORDER BY 1")] == [1, 5, 7] and res["targets"]["tgt"]["status"] == "committed", res)
    # a clean CSV (no bad rows), so any failure below comes from the DATABASE, not from the CSV source
    res = run_spec(sample_spec(csv_name="clean.csv", settings={"error_policy": "fail"}), None, str(tmp), connections=resolver)
    check("5d error_policy fail with nothing wrong: upsert succeeds", res["status"] == "succeeded", res)
    res = run_spec(sample_spec(strategy="append", csv_name="clean.csv", settings={"error_policy": "fail"}), None, str(tmp), connections=resolver)
    check("5e error_policy fail: a duplicate key fails the run and rolls back", res["status"] == "failed" and res["targets"]["tgt"]["status"] == "rolled_back"
          and [r[0] for r in sql(f"SELECT customer_id FROM `{DB}`.dim ORDER BY 1")] == [1, 5, 7], res)

    # ---- data problems
    res = run_spec(sample_spec(object_=f"{DB}.short_names", strategy="append", fields=[{"target": "customer_id", "source": "CUSTOMER_ID"}, {"target": "customer_name", "source": "NAME_UP"}]), None, str(tmp), connections=resolver)
    check("6a too-long values are rejected (strict mode), not silently cut", res["nodes"]["tgt"]["rejected"] >= 1 and all(len(r[0]) <= 8 for r in sql(f"SELECT customer_name FROM `{DB}`.short_names")) and any(r["code"] == "MYSQL_1406" for r in res["rejects_sample"]), res)
    res = run_spec(sample_spec(strategy="append", fields=[{"target": "customer_id", "source": "CUSTOMER_ID"}, {"target": "customer_name", "source": "NAME_UP"}, {"target": "balance", "source": "TIER"}]), None, str(tmp), connections=resolver)
    check("6b incompatible type (text into DECIMAL) is rejected per row", res["status"] == "succeeded_with_warnings" and res["nodes"]["tgt"]["written"] == 0 and any(r["code"] in ("MYSQL_1366", "MYSQL_1265", "MYSQL_1062") for r in res["rejects_sample"]), res)

    # ---- validation errors before running
    def errors(spec, **kw): return " | ".join(run_spec(spec, None, str(tmp), connections=resolver, **kw).get("validation_errors", []))
    check("7a missing table", "not found" in errors(sample_spec(object_=f"{DB}.nope")))
    check("7b missing column", "does not exist" in errors(sample_spec(fields=[{"target": "ghost", "source": "CUSTOMER_ID"}])))
    check("7c non-transactional engine refused", "cannot roll back" in errors(sample_spec(object_=f"{DB}.myisam_t", strategy="append", fields=[{"target": "customer_id", "source": "CUSTOMER_ID"}, {"target": "customer_name", "source": "NAME_UP"}])))
    check("7d upsert key without unique index refused", "PRIMARY KEY or UNIQUE" in errors(sample_spec(keys=["customer_name"])))
    check("7e invalid SQL in a source", "syntax error" in errors({"spec_version": "1.0", "mapping_id": "m", "nodes": [{"id": "s", "type": "mysql_source", "config": {"connection": "rw", "query": "SELEC 1"}}, {"id": "t", "type": "csv_target", "config": {"path": "out/y.csv", "strategy": "truncate_load", "confirm_truncate": True}}], "edges": [{"from": "s.out", "to": "t.in"}]}))

    # ---- permissions
    res = run_spec(sample_spec(connection="ro", strategy="append"), None, str(tmp), connections=resolver)
    check("8 read-only user: run fails cleanly with a privileges message, target unchanged", res["status"] == "failed" and "insufficient privileges" in json.dumps(res) and RO_PW not in json.dumps(res) and sql(f"SELECT COUNT(*) FROM `{DB}`.dim")[0][0] == 3, res)

    # ---- MySQL -> CSV (all MySQL types survive the trip)
    spec = {"spec_version": "1.0", "mapping_id": "m", "nodes": [{"id": "s", "type": "mysql_source", "config": {"connection": "rw", "object": f"{DB}.src"}},
            {"id": "t", "type": "csv_target", "config": {"path": "out/src.csv", "strategy": "truncate_load", "confirm_truncate": True}}], "edges": [{"from": "s.out", "to": "t.in"}]}
    res = run_spec(spec, None, str(tmp), batch_size=2, connections=resolver)
    out = list(csv.DictReader(open(tmp / "out" / "src.csv")))
    check("9a MySQL -> CSV in batches of 2: 3 rows, balanced", res["status"] == "succeeded" and res["nodes"]["s"]["rows_in"] == 3 and res["balanced"] and len(out) == 3, res)
    check("9b NULLs and types survive (decimal, date, datetime)", out[0]["amount"] == "10.50" and out[0]["born"] == "2024-01-02" and out[1]["amount"] == "" and out[1]["born"] == "", out)

    # ---- cleanup checks: no connections left behind
    left = [r for r in sql("SHOW PROCESSLIST") if r[3] == DB and r[1] in (RW, RO)]
    check("10 no connections left open by the engine", not left, left)
finally:
    for stmt in (f"DROP DATABASE IF EXISTS `{DB}`", f"DROP USER IF EXISTS '{RW}'@'%'", f"DROP USER IF EXISTS '{RO}'@'%'"):
        try: sql(stmt)
        except Exception as exc: print("cleanup problem:", exc)
    shutil.rmtree(tmp, True)
    admin.close()
print("\nALL REAL-SERVER CHECKS PASSED" if not failed else f"\n{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
