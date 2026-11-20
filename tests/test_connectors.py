"""PostgreSQL operators tested against a simulated database (no real server needed).
They verify the generated SQL, the transaction behaviour and the safety rules.
The real database is exercised by tests/api_smoke_pg.py."""
import copy, json, os, tempfile, unittest
from collections import namedtuple
from unittest import mock

from engine.connectors import postgres as pg
from engine.runner import run_spec
from engine.secrets import resolve_secret

Col = namedtuple("Col", "name")
PASSWORD = "SECRETPW-123"
CFG = {"type": "postgres", "host": "h", "port": 5432, "database": "d", "user": "u", "password": PASSWORD, "sslmode": "prefer"}
SRC_ROWS = [(1, "  alice ", "ACTIVE", 15000), (2, "bob", "ACTIVE", 500), (3, "carol", "INACTIVE", 20000), (4, "dev", "ACTIVE", None)]


class FakeCursor:
    def __init__(self, conn, name=None):
        self.conn, self.name, self.rows, self.description = conn, name, [], None
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=None):
        self.conn.log.append(("execute", sql, params))
        r = self.conn.respond(sql, params) or {}
        self.rows = list(r.get("rows", []))
        self.description = [Col(n) for n in r["columns"]] if "columns" in r else None
    def executemany(self, sql, seq):
        seq = list(seq)
        self.conn.log.append(("executemany", sql, seq))
        if self.conn.fail_on_write:
            raise RuntimeError("simulated database failure")
        self.conn.written += seq
    def fetchall(self):
        out, self.rows = self.rows, []
        return out
    def fetchmany(self, n):
        out, self.rows = self.rows[:n], self.rows[n:]
        return out


class FakeConn:
    def __init__(self, respond, fail_on_write=False):
        self.respond, self.fail_on_write = respond, fail_on_write
        self.log, self.written, self.read_only = [], [], False
        self.committed = self.rolled_back = self.closed = False
    def cursor(self, name=None): return FakeCursor(self, name)
    def commit(self): self.committed = True
    def rollback(self): self.rolled_back = True
    def close(self): self.closed = True


def responder(target_columns=("customer_id", "customer_name", "tier")):
    def respond(sql, params):
        if "information_schema.columns" in sql:
            return {"rows": [(c, "text", "YES", None, None) for c in target_columns]} if params and params[1] == "dim" else {"rows": []}
        if "LIMIT 0" in sql:
            return {"columns": ["id", "name", "status", "balance"]}
        if sql.startswith("SELECT * FROM ("):
            return {"rows": SRC_ROWS}
        return {}
    return respond


def spec(strategy="upsert", **target_extra):
    t = {"connection": "demo", "object": "public.dim", "strategy": strategy,
         "fields": [{"target": "customer_id", "source": "id"}, {"target": "customer_name", "source": "NAME_UP"}, {"target": "tier", "source": "tier"}]}
    t.update(target_extra)
    if strategy == "upsert": t.setdefault("keys", ["customer_id"])
    return {"spec_version": "1.0", "mapping_id": "m", "parameters": [{"name": "p_status", "type": "string", "default": "ACTIVE"}],
            "nodes": [
                {"id": "src", "type": "pg_source", "config": {"connection": "demo", "object": "public.src"}},
                {"id": "flt", "type": "filter", "config": {"condition": "status = $p_status AND balance > 1000"}},
                {"id": "exp", "type": "expression", "config": {"outputs": [
                    {"name": "NAME_UP", "expr": "UPPER(TRIM(name))"}, {"name": "tier", "expr": "IIF(balance >= 10000, 'GOLD', 'STANDARD')"}]}},
                {"id": "tgt", "type": "pg_target", "config": t}],
            "edges": [{"from": "src.out", "to": "flt.in"}, {"from": "flt.out", "to": "exp.in"}, {"from": "exp.out", "to": "tgt.in"}]}


def run(sp, fail_on_write=False, params=None, resolver=None, columns=("customer_id", "customer_name", "tier")):
    made = []
    def fake_connect(cfg):
        c = FakeConn(responder(columns), fail_on_write); made.append(c); return c
    with mock.patch.object(pg, "connect", fake_connect):
        res = run_spec(sp, params, tempfile.gettempdir(), connections=resolver or (lambda n: dict(CFG)))
    return res, made


class PgOpTests(unittest.TestCase):
    def test_upsert_end_to_end_commits_once(self):
        res, made = run(spec("upsert"))
        self.assertEqual(res["status"], "succeeded", res)
        n = res["nodes"]
        self.assertEqual((n["src"]["rows_in"], n["flt"]["filtered"], n["tgt"]["written"]), (4, 3, 1))  # bob < 1000, carol inactive, dev NULL balance
        self.assertTrue(res["balanced"])
        writer = [c for c in made if c.written][0]
        self.assertEqual(writer.written, [[1, "ALICE", "GOLD"]])
        self.assertTrue(writer.committed and not writer.rolled_back and writer.closed)
        sql = [l for l in writer.log if l[0] == "executemany"][0][1]
        self.assertEqual(sql, 'INSERT INTO "public"."dim" ("customer_id", "customer_name", "tier") VALUES (%s, %s, %s) '
                              'ON CONFLICT ("customer_id") DO UPDATE SET "customer_name" = EXCLUDED."customer_name", "tier" = EXCLUDED."tier"')
        self.assertEqual(res["targets"]["tgt"]["status"], "committed")

    def test_source_reads_are_read_only_and_wrapped(self):
        res, made = run(spec("append"))
        readers = [c for c in made if c.read_only]
        self.assertTrue(readers, "source/validation connections must be read-only")
        stream = [l for c in made for l in c.log if l[0] == "execute" and l[1] == 'SELECT * FROM (SELECT * FROM "public"."src") AS _dfx_q']
        self.assertTrue(stream)

    def test_database_failure_rolls_back_and_never_commits(self):
        res, made = run(spec("truncate_load", confirm_truncate=True), fail_on_write=True)
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["targets"]["tgt"]["status"], "rolled_back")
        writer = [c for c in made if any(l[0] == "executemany" for l in c.log)][0]
        self.assertTrue(writer.rolled_back and not writer.committed and writer.closed)
        self.assertTrue(any("TRUNCATE TABLE" in str(l[1]) for l in writer.log))

    def test_truncate_needs_confirmation(self):
        res, _ = run(spec("truncate_load"))
        self.assertEqual(res["phase"], "validation")
        self.assertTrue(any("confirm_truncate" in e for e in res["validation_errors"]))

    def test_upsert_needs_keys_that_are_target_columns(self):
        sp = spec("upsert"); del sp["nodes"][3]["config"]["keys"]
        res, _ = run(sp)
        self.assertTrue(any("needs config.keys" in e for e in res["validation_errors"]))
        res, _ = run(spec("upsert", keys=["nope"]))
        self.assertTrue(any("'nope'" in e for e in res["validation_errors"]))

    def test_missing_table_or_column_is_reported_before_running(self):
        res, _ = run(spec("append", object="public.other"))
        self.assertTrue(any("not found" in e for e in res["validation_errors"]), res)
        res, _ = run(spec("append"), columns=("customer_id", "customer_name"))
        self.assertTrue(any("'tier' does not exist" in e for e in res["validation_errors"]), res)

    def test_connection_problems_are_clear(self):
        def missing(name): raise KeyError(name)
        def bad_secret(name): raise ValueError("secret DFX_SECRET_X is not set in the runtime environment")
        self.assertTrue(any("not found" in e for e in run(spec(), resolver=missing)[0]["validation_errors"]))
        self.assertTrue(any("is not set" in e for e in run(spec(), resolver=bad_secret)[0]["validation_errors"]))
        wrong = lambda n: dict(CFG, type="mysql")
        self.assertTrue(any("expected 'postgres'" in e for e in run(spec(), resolver=wrong)[0]["validation_errors"]))
        res = run_spec(spec(), None, tempfile.gettempdir())  # no resolver at all
        self.assertTrue(any("no connections are available" in e for e in res["validation_errors"]))

    def test_source_needs_exactly_one_of_object_or_query(self):
        sp = spec(); sp["nodes"][0]["config"]["query"] = "SELECT 1"
        self.assertTrue(any("exactly one" in e for e in run(sp)[0]["validation_errors"]))

    def test_query_is_wrapped_and_semicolons_stripped(self):
        sp = spec(); sp["nodes"][0]["config"] = {"connection": "demo", "query": "SELECT id, name, status, balance FROM t WHERE x = 1;  "}
        res, made = run(sp)
        wrapped = [l[1] for c in made for l in c.log if l[0] == "execute" and l[1].startswith("SELECT * FROM (SELECT id")]
        self.assertTrue(wrapped and all(w.startswith("SELECT * FROM (SELECT id, name, status, balance FROM t WHERE x = 1) AS _dfx_q") for w in wrapped))

    def test_password_never_appears_in_results(self):
        res, _ = run(spec("upsert"))
        self.assertNotIn(PASSWORD, json.dumps(res, default=str))
        bad = lambda n: (_ for _ in ()).throw(ValueError("x"))
        self.assertNotIn(PASSWORD, json.dumps(run(spec(), resolver=bad)[0], default=str))


class HelperTests(unittest.TestCase):
    def test_identifiers(self):
        self.assertEqual(pg.quote_ident('we"ird'), '"we""ird"')
        self.assertEqual(pg.parse_object("public.customers"), ("public", "customers"))
        for bad in ("customers", "a.b.c", "public.cust; DROP TABLE x", 'a."b"', "", None, "9a.b"):
            with self.assertRaises(ValueError, msg=str(bad)): pg.parse_object(bad)

    def test_secret_references_are_restricted(self):
        with mock.patch.dict(os.environ, {"DFX_SECRET_DEMO": "pw", "DATABASE_URL": "postgres://admin:topsecret@h/db"}):
            self.assertEqual(resolve_secret("env:DFX_SECRET_DEMO"), "pw")
            for bad in ("env:DATABASE_URL", "hunter2", "", None, "env:DFX_SECRET_MISSING_ONE", "file:/etc/passwd", "env:dfx_secret_demo"):
                with self.assertRaises(ValueError, msg=str(bad)): resolve_secret(bad)

    def test_value_normalisation(self):
        import uuid, datetime, decimal
        u = uuid.uuid4()
        self.assertEqual(pg.normalize(u), str(u))
        self.assertEqual(pg.normalize({"a": 1}), '{"a": 1}')
        self.assertEqual(pg.normalize(b"\x01\xff"), "01ff")
        self.assertEqual(pg.json_safe(decimal.Decimal("1.50")), "1.50")
        self.assertEqual(pg.json_safe(datetime.date(2024, 1, 2)), "2024-01-02")


if __name__ == "__main__":
    unittest.main()
