"""M46 end to end through the HTTP API against REAL PostgreSQL and MySQL.
Runs when DATABASE_URL (migrated through 014) is set; each dialect needs DFX_M46_PG_HOST / DFX_M46_MYSQL_HOST
with database, user dfx_m46 and password m46_password. Only tables named m46_* are created and dropped."""
import os
import tempfile
import threading
import time
import unittest
import uuid

ENABLED = bool(os.environ.get("DATABASE_URL"))
if ENABLED:
    from fastapi.testclient import TestClient
    from backend.app.main import app


def register(client):
    tag = uuid.uuid4().hex[:8]
    r = client.post("/api/v1/auth/register", json={"org_name": f"M46 {tag}", "email": f"m46-{tag}@test.example", "display_name": "M46", "password": "m46-test-password"})
    assert r.status_code == 201, r.text
    b = client.post("/api/v1/auth/login", json={"email": f"m46-{tag}@test.example", "password": "m46-test-password"}).json()
    org = (b.get("organizations") or b.get("orgs"))[0]["organization_id"]
    return {"Authorization": f"Bearer {b['access_token']}", "X-Org-Id": org}


class SqlScenario:
    """The M46_SQL_Editor_FileExplorer_Validation database scenario; subclasses give the dialect."""
    kind = None

    @classmethod
    def setUpClass(cls):
        host = os.environ.get(f"DFX_M46_{cls.env}_HOST")
        if not ENABLED or not host:
            raise unittest.SkipTest(f"no {cls.kind} server configured")
        os.environ.setdefault("DFX_SECRET_M46", "m46_password")
        cls.c = TestClient(app)
        cls.h = register(cls.c)
        ws = cls.c.get("/api/v1/workspaces", headers=cls.h).json()
        ws = ws[0]["id"] if ws else cls.c.post("/api/v1/workspaces", headers=cls.h, json={"name": "m46"}).json()["id"]
        r = cls.c.post("/api/v1/connections", headers=cls.h, json={"workspace_id": ws, "name": f"db_m46_{cls.kind}", "type": cls.kind, "host": host,
                                                                   "database": "dfx_m46", "user": "dfx_m46", "secret_ref": "env:DFX_SECRET_M46"})
        assert r.status_code == 201, r.text
        cls.conn_id = r.json()["id"]
        r = cls.c.post("/api/v1/sql/sessions", headers=cls.h, json={"connection_id": cls.conn_id})
        assert r.status_code == 201, r.text
        cls.sid = r.json()["session_id"]
        cls.schema = "public" if cls.kind == "postgres" else "dfx_m46"
        cls.post(cls, "DROP VIEW IF EXISTS m46_view; DROP TABLE IF EXISTS m46_customer_test; DROP TABLE IF EXISTS m46_city", confirm=True)

    def post(self, sql, **extra):
        return self.c.post(f"/api/v1/sql/sessions/{self.sid}/execute", headers=self.h, json={"connection_id": self.conn_id, "sql": sql, **extra})

    def run_sql(self, sql, **extra):
        r = self.post(sql, **extra)
        assert r.status_code == 200, r.text
        bad = [x for x in r.json()["results"] if x["status"] != "ok"]
        assert not bad, bad
        return r.json()["results"]

    def rows(self, result, **params):
        return self.c.get(f"/api/v1/sql/sessions/{self.sid}/results/{result['result']}", headers=self.h, params=params).json()["rows"]

    def test_scenario(self):
        ts = "TIMESTAMP"
        created = self.run_sql(f"CREATE TABLE m46_customer_test (customer_id INTEGER PRIMARY KEY, customer_name VARCHAR(150), email VARCHAR(200), city VARCHAR(100), "
                               f"credit_limit NUMERIC(12,2), is_active BOOLEAN, created_at {ts} DEFAULT CURRENT_TIMESTAMP);"
                               "CREATE TABLE m46_city (city VARCHAR(100), region VARCHAR(20))")
        self.assertEqual(len(created), 2)
        ins = self.run_sql("INSERT INTO m46_customer_test (customer_id, customer_name, email, city, credit_limit, is_active) VALUES "
                           "(1,'Asha','a@x.example','Tirupati',50000,true),(2,'Vijay','v@x.example','Chennai',75000.50,true),"
                           "(3,'Meena','m@x.example','Hyderabad',20000,false),(4,'=2+2',NULL,'Chennai',90000,true);"
                           "INSERT INTO m46_city VALUES ('Chennai','south'),('Tirupati','south')")
        self.assertEqual([x["affected"] for x in ins], [4, 2])

        everything = self.run_sql("SELECT * FROM m46_customer_test ORDER BY customer_id")[0]
        self.assertEqual(everything["row_count"], 4)
        self.assertEqual([c["name"] for c in everything["columns"]][:2], ["customer_id", "customer_name"])
        self.assertEqual(self.rows(everything, offset=1, limit=2)[0][0], 2)
        self.assertEqual(self.rows(everything, sort=4, desc=True)[0][0], 4)
        out = self.c.get(f"/api/v1/sql/sessions/{self.sid}/results/{everything['result']}/export", headers=self.h)
        self.assertEqual(out.status_code, 200)
        self.assertIn("customer_id,customer_name", out.text)
        self.assertIn("'=2+2", out.text)                     # spreadsheet formula neutralised
        js = self.c.get(f"/api/v1/sql/sessions/{self.sid}/results/{everything['result']}/export", headers=self.h, params={"format": "json"}).json()
        self.assertEqual(len(js), 4)

        queries = [("SELECT * FROM m46_customer_test WHERE city='Chennai'", 2),
                   ("SELECT c.customer_name, t.region FROM m46_customer_test c JOIN m46_city t ON t.city=c.city", 3),
                   ("WITH a AS (SELECT * FROM m46_customer_test WHERE is_active) SELECT count(*) FROM a", 1),
                   ("SELECT city, count(*), sum(credit_limit) FROM m46_customer_test GROUP BY city ORDER BY city", 3),
                   ("SELECT customer_id, rank() OVER (PARTITION BY city ORDER BY credit_limit DESC) r FROM m46_customer_test", 4),
                   ("SELECT city FROM m46_customer_test UNION SELECT city FROM m46_city", 3),
                   ("SELECT customer_id FROM m46_customer_test ORDER BY 1 LIMIT 2", 2),
                   ("SELECT customer_id FROM m46_customer_test WHERE 1=0", 0)]
        for sql, n in queries:
            self.assertEqual(self.run_sql(sql)[0]["row_count"], n, sql)
        self.assertTrue(self.run_sql("EXPLAIN SELECT * FROM m46_customer_test")[0]["row_count"] >= 1)

        capped = self.run_sql("SELECT * FROM m46_customer_test", max_rows=2)[0]
        self.assertEqual((capped["row_count"], capped["truncated"]), (2, True))

        self.assertEqual(self.run_sql("UPDATE m46_customer_test SET credit_limit=1 WHERE city='Chennai'")[0]["affected"], 2)
        self.assertEqual(self.run_sql("DELETE FROM m46_customer_test WHERE customer_id=3")[0]["affected"], 1)
        self.run_sql("ALTER TABLE m46_customer_test ADD COLUMN note VARCHAR(20); CREATE INDEX m46_city_ix ON m46_customer_test (city); "
                     "CREATE VIEW m46_view AS SELECT customer_id, city FROM m46_customer_test")

        # destructive statements are refused until confirmed, and nothing runs meanwhile
        r = self.post("SELECT 1; DELETE FROM m46_customer_test")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["connection"], f"db_m46_{self.kind}")
        self.assertEqual(self.run_sql("SELECT count(*) FROM m46_customer_test")[0]["row_count"], 1)

        # transactions belong to the user; a failing script stops at the first error
        r = self.post("BEGIN; DELETE FROM m46_customer_test WHERE customer_id=1")
        self.assertTrue(r.json()["in_transaction"])
        self.assertFalse(self.post("ROLLBACK").json()["in_transaction"])
        self.assertEqual(self.run_sql("SELECT * FROM m46_customer_test WHERE customer_id=1")[0]["row_count"], 1)
        out = self.post("SELECT 1; SELECT * FROM m46_missing; SELECT 2").json()
        self.assertEqual([x["status"] for x in out["results"]], ["ok", "error"])
        self.assertEqual(out["total_statements"], 3)
        self.assertIn("m46_missing", out["results"][1]["error"])
        self.assertEqual(self.run_sql("SELECT 1")[0]["row_count"], 1)          # the session survives errors
        cur = self.run_sql("SELECT 1; SELECT 2 AS two;", mode="current", cursor=12)
        self.assertEqual([c["name"] for c in cur[0]["columns"]], ["two"])

        # explorer
        base = f"/api/v1/sql/connections/{self.conn_id}"
        self.assertIn("dfx_m46", self.c.get(f"{base}/tree", headers=self.h).json()["databases"])
        q = {"database": "dfx_m46", "schema": self.schema}
        for group in self.c.get(f"{base}/tree", headers=self.h, params={"database": "dfx_m46"}).json()["groups"]:
            r = self.c.get(f"{base}/tree", headers=self.h, params={**q, "group": group})
            self.assertEqual(r.status_code, 200, f"{group}: {r.text}")
        d = self.c.get(f"{base}/object", headers=self.h, params={**q, "name": "m46_customer_test"}).json()
        self.assertEqual(d["columns"][0]["name"], "customer_id")
        self.assertIn("CREATE TABLE", d["definition"])
        self.assertTrue(any("m46_city_ix" == i["name"] for i in d["indexes"]))
        self.assertTrue(self.c.get(f"{base}/object", headers=self.h, params={**q, "name": "m46_view", "group": "views"}).json()["definition"])
        for action in ("select", "insert", "update", "delete", "create"):
            r = self.c.get(f"{base}/template", headers=self.h, params={**q, "name": "m46_customer_test", "action": action})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("m46_customer_test", r.json()["sql"])
        self.assertIn("city", self.c.get(f"{base}/completions", headers=self.h, params=q).json()["tables"]["m46_customer_test"])

        # cancellation
        got = {}
        worker = threading.Thread(target=lambda: got.update(self.post(self.sleep).json()))
        began = time.monotonic()
        worker.start()
        for _ in range(50):
            time.sleep(0.1)
            if self.c.post(f"/api/v1/sql/sessions/{self.sid}/cancel", headers=self.h).json()["cancelled"]:
                break
        worker.join(30)
        self.assertLess(time.monotonic() - began, 15)
        self.assertNotIn(2, [x["row_count"] for x in got["results"][1:]])
        self.assertEqual(len(got["results"]), 1)             # nothing after the cancelled statement ran

        # history
        h = self.c.get("/api/v1/sql/history", headers=self.h, params={"connection_id": self.conn_id, "limit": 500}).json()
        self.assertTrue(any(x["status"] == "error" for x in h))
        self.assertTrue(all("m46_password" not in x["statement"] for x in h))
        self.assertTrue(self.c.get("/api/v1/sql/history", headers=self.h, params={"q": "M46_MISSING", "status": "error"}).json())

        # another organisation sees nothing and cannot use the session
        other = register(self.c)
        self.assertEqual(self.c.get("/api/v1/sql/history", headers=other).json(), [])
        self.assertEqual(self.c.get(f"/api/v1/sql/sessions/{self.sid}", headers=other).status_code, 404)
        self.assertEqual(self.c.post("/api/v1/sql/sessions", headers=other, json={"connection_id": self.conn_id}).status_code, 404)

        self.assertEqual(self.post("DROP VIEW m46_view; DROP TABLE m46_city", confirm=True).status_code, 200)


class PostgresScenario(SqlScenario, unittest.TestCase):
    kind, env = "postgres", "PG"
    sleep = "SELECT pg_sleep(20); SELECT 1 UNION SELECT 2"

    def test_postgres_specifics(self):
        out = self.run_sql("DROP FUNCTION IF EXISTS m46_f(); CREATE FUNCTION m46_f() RETURNS int LANGUAGE plpgsql AS $$ BEGIN RAISE NOTICE 'hi'; RETURN 7; END $$; SELECT m46_f()", confirm=True)
        self.assertEqual(out[-1]["messages"], ["NOTICE: hi"])
        ret = self.run_sql("CREATE TEMP TABLE m46_t (a int); INSERT INTO m46_t VALUES (1),(2) RETURNING a", max_rows=1)
        self.assertEqual((ret[1]["affected"], ret[1]["row_count"], ret[1]["truncated"]), (2, 1, True))
        self.run_sql("DROP FUNCTION m46_f()", confirm=True)


class MySqlScenario(SqlScenario, unittest.TestCase):
    kind, env = "mysql", "MYSQL"
    sleep = "SELECT sleep(20); SELECT 1 UNION SELECT 2"

    def test_mysql_specifics(self):
        out = self.run_sql("DROP PROCEDURE IF EXISTS m46_p;\nDELIMITER //\nCREATE PROCEDURE m46_p() BEGIN SELECT 1 AS a; SELECT 2 AS b; END//\nDELIMITER ;\nCALL m46_p(); SHOW TABLES", confirm=True)
        self.assertEqual([c["name"] for x in out if x["columns"] for c in x["columns"]][:2], ["a", "b"])
        self.run_sql("CREATE TEMPORARY TABLE m46_r (id INT PRIMARY KEY, v INT); INSERT INTO m46_r VALUES (1,1)")
        self.assertEqual(self.post("REPLACE INTO m46_r VALUES (1,2)", confirm=True).json()["results"][0]["affected"], 2)
        self.assertEqual(self.run_sql("DESCRIBE m46_r")[0]["row_count"], 2)
        self.run_sql("DROP PROCEDURE m46_p", confirm=True)


class Permissions(unittest.TestCase):
    def test_viewer_is_refused_and_read_only_connection_blocks_writes(self):
        if not ENABLED or not os.environ.get("DFX_M46_PG_HOST"):
            raise unittest.SkipTest("no postgres server configured")
        from backend.app.db import connection, set_org
        os.environ.setdefault("DFX_SECRET_M46", "m46_password")
        c = TestClient(app)
        h = register(c)
        ws = c.get("/api/v1/workspaces", headers=h).json()[0]["id"]
        cid = c.post("/api/v1/connections", headers=h, json={"workspace_id": ws, "name": "db_m46_ro", "type": "postgres", "host": os.environ["DFX_M46_PG_HOST"],
                                                             "database": "dfx_m46", "user": "dfx_m46", "secret_ref": "env:DFX_SECRET_M46"}).json()["id"]
        os.environ["DFX_SQL_READONLY_CONNECTIONS"] = "db_m46_ro"
        try:
            sid = c.post("/api/v1/sql/sessions", headers=h, json={"connection_id": cid}).json()["session_id"]
            run = lambda sql: c.post(f"/api/v1/sql/sessions/{sid}/execute", headers=h, json={"connection_id": cid, "sql": sql, "confirm": True})
            self.assertEqual(run("SELECT 1").status_code, 200)
            self.assertEqual(run("CREATE TABLE m46_no (a int)").status_code, 403)
            empty = run("SELECT 1 AS a WHERE false").json()["results"][0]
            self.assertEqual([x["name"] for x in empty["columns"]], ["a"])          # headers even without rows
        finally:
            os.environ.pop("DFX_SQL_READONLY_CONNECTIONS")
        with connection() as conn:
            set_org(conn, h["X-Org-Id"])
            conn.execute("UPDATE memberships SET role_id = 'viewer' WHERE organization_id = %s", (h["X-Org-Id"],))
        self.assertEqual(run("SELECT 1").status_code, 403)
        self.assertEqual(c.get("/api/v1/sql/history", headers=h).status_code, 403)
        self.assertEqual(c.get("/api/v1/files/roots", headers=h).status_code, 403)


class FilesApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ENABLED:
            raise unittest.SkipTest("no metadata database configured")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old = os.environ.get("DFX_WORKSPACE_ROOTS")
        os.environ["DFX_WORKSPACE_ROOTS"] = f"workspace={cls.tmp.name}"
        cls.c = TestClient(app)
        cls.h = register(cls.c)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("DFX_WORKSPACE_ROOTS") if cls.old is None else os.environ.__setitem__("DFX_WORKSPACE_ROOTS", cls.old)
        cls.tmp.cleanup()

    def call(self, method, path, code=200, **kw):
        r = self.c.request(method, "/api/v1/files" + path, headers=self.h, **kw)
        self.assertEqual(r.status_code, code, r.text)
        self.assertNotIn(self.tmp.name, r.text)              # server paths never leave
        return r

    def test_file_scenario(self):
        r = "workspace"
        self.call("POST", "/folder", 201, json={"root": r, "path": "m46_validation"})
        for name in ("sql", "py", "json", "yaml", "csv", "xml", "md", "txt"):
            self.call("PUT", "/content", json={"root": r, "path": f"m46_validation/sample.{name}", "content": "x", "create": True})
        doc = self.call("GET", "/content", params={"root": r, "path": "m46_validation/sample.txt"}).json()
        self.call("PUT", "/content", json={"root": r, "path": "m46_validation/sample.txt", "content": "y", "etag": doc["etag"]})
        self.call("PUT", "/content", 409, json={"root": r, "path": "m46_validation/sample.txt", "content": "z", "etag": doc["etag"]})
        self.call("POST", "/copy", json={"root": r, "path": "m46_validation/sample.txt", "to": "m46_validation/copy.txt"})
        self.call("POST", "/move", json={"root": r, "path": "m46_validation/copy.txt", "to": "moved.txt"})
        self.assertEqual(self.call("GET", "/download", params={"root": r, "path": "moved.txt"}).content, b"y")
        self.call("PUT", "/upload", params={"root": r, "path": "up.bin"}, content=b"\x00\x01")
        self.call("PUT", "/upload", 409, params={"root": r, "path": "up.bin"}, content=b"2")
        self.assertEqual(len(self.call("GET", "/search", params={"root": r, "q": "sample"}).json()["entries"]), 8)
        self.call("GET", "/content", 403, params={"root": r, "path": "../etc/passwd"})
        self.call("GET", "/content", 403, params={"root": r, "path": "/etc/passwd"})
        self.call("PUT", "/upload", 403, params={"root": r, "path": ".env"}, content=b"x")
        self.call("POST", "/delete", 409, json={"root": r, "path": "m46_validation"})
        self.call("POST", "/delete", json={"root": r, "path": "m46_validation", "recursive": True})
        self.assertEqual({e["name"] for e in self.call("GET", "/list", params={"root": r}).json()["entries"]}, {"moved.txt", "up.bin"})
        self.assertEqual(self.c.get("/api/v1/files/roots").status_code, 401)
