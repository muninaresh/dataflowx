"""M34 Transaction Control. Three layers:
  1. pure validation / evaluation (no database),
  2. the target-side action ordering against a fake connection (exact sequence of write / commit / rollback calls),
  3. real PostgreSQL runs (skipped when no server is reachable; configure with DFX_M34_PG='{"host":..,"port":..,"database":..,"user":..,"password":..}').
"""
import json
import os
import unittest
from pathlib import Path

from engine import ops_txn
from engine.ops import Batch
from engine.runner import run_spec
from engine.spec import SpecError, build_plan
from engine.txn import TC_CONSTANTS, TCRows, TransactionError, TxnTargetMixin

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["ID", "DEPARTMENT", "STATUS", "AMOUNT", "VALIDATION_STATUS"]
PG = {"type": "postgres", "host": "127.0.0.1", "port": 5432, "database": "dfxtest", "user": "dfx", "password": "dfx", "sslmode": "disable"}
PG.update(json.loads(os.environ.get("DFX_M34_PG", "{}")))


def pg_available():
    try:
        import psycopg
        psycopg.connect(host=PG["host"], port=PG["port"], dbname=PG["database"], user=PG["user"], password=PG["password"], connect_timeout=3).close()
        return True
    except Exception:
        return False


HAVE_PG = pg_available()
ROWS = [dict(zip(FIELDS, r)) for r in [(1, "SALES", "COMPLETED", 1000, "VALID"), (2, "SALES", "COMPLETED", 1500, "VALID"), (3, "SALES", "COMPLETED", 2000, "VALID"),
        (4, "FINANCE", "COMPLETED", 2500, "VALID"), (5, "FINANCE", "ERROR", 3000, "ERROR"), (6, "FINANCE", "COMPLETED", 3500, "VALID"),
        (7, "HR", "COMPLETED", 4000, "VALID"), (8, "HR", "COMPLETED", 4500, "VALID")]]


def make_op(expr):
    op = ops_txn.TransactionControlOp("tc", {"expression": expr}, {"params": {}})
    op.out_fields(FIELDS)
    return op


class Analysis(unittest.TestCase):
    def msgs(self, text, fields=FIELDS):
        return ops_txn.analyze(text, fields, {})[1]

    def test_valid_expressions(self):
        for e in ["IIF(STATUS = 'COMPLETED', TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION)",
                  "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_AFTER, IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))",
                  "TC_COMMIT_AFTER", "DECODE(STATUS, 'ERROR', TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION)",
                  "IIF(ID = 8, ABORT('stop'), TC_CONTINUE_TRANSACTION)"]:
            self.assertEqual(self.msgs(e), [], e)

    def test_empty_expression_rejected(self):
        with self.assertRaises(SpecError):
            ops_txn.TransactionControlOp("tc", {"expression": "  "}, {"params": {}}).out_fields(FIELDS)

    def test_invalid_syntax(self):
        self.assertTrue(self.msgs("IIF(STATUS = 'A', TC_COMMIT_AFTER,")[0].startswith("expression:"))

    def test_unsupported_constant(self):
        self.assertIn("unsupported transaction control constant 'TC_COMMIT_NOW'", " ".join(self.msgs("IIF(ID = 1, TC_COMMIT_NOW, TC_CONTINUE_TRANSACTION)")))

    def test_unknown_field(self):
        self.assertIn("unknown field 'NOPE'", " ".join(self.msgs("IIF(NOPE = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")))

    def test_non_constant_results(self):
        for e in ["STATUS", "1", "'COMMIT'", "ID + 1", "IIF(ID = 1, TC_COMMIT_AFTER, 0)", "UPPER(STATUS)", "ID = 1"]:
            self.assertTrue(any("not a transaction control constant" in m for m in self.msgs(e)), e)

    def test_constant_only_allowed_as_result(self):
        self.assertTrue(any("can only be the result" in m for m in self.msgs("IIF(TC_COMMIT_AFTER = 2, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")))

    def test_decode_needs_default(self):
        self.assertTrue(any("DECODE needs a default" in m for m in self.msgs("DECODE(STATUS, 'ERROR', TC_ROLLBACK_AFTER)")))

    def test_field_named_like_a_constant(self):
        self.assertTrue(any("has the name of a transaction control constant" in m for m in self.msgs("TC_COMMIT_AFTER", FIELDS + ["TC_COMMIT_AFTER"])))

    def test_undeclared_parameter(self):
        self.assertTrue(any("undeclared parameter $p" in m for m in self.msgs("IIF(ID = $p, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")))

    def test_constants_table_matches_the_frontend(self):
        js = (ROOT / "frontend/js/txn_logic.js").read_text()
        for name in TC_CONSTANTS:
            self.assertIn(f'name: "{name}"', js)
        self.assertEqual(js.count('name: "TC_'), len(TC_CONSTANTS))


class Operator(unittest.TestCase):
    def test_rows_pass_unchanged_with_actions(self):
        op = make_op("IIF(ID = 2, TC_COMMIT_BEFORE, IIF(ID = 5, TC_ROLLBACK_AFTER, IIF(ID = 7, TC_COMMIT_AFTER, IIF(ID = 8, TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION))))")
        res = op.process(list(ROWS))
        self.assertEqual(list(res.rows), ROWS)                       # same rows, same order, no field added or removed
        self.assertEqual(res.rows.tc, [(1, 1, 2), (4, 4, 5), (6, 2, 7), (7, 3, 8)])
        self.assertEqual(op.out_fields(FIELDS), FIELDS)

    def test_record_numbers_continue_across_batches(self):
        op = make_op("IIF(ID = 6, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        op.process(ROWS[:4])
        self.assertEqual(op.process(ROWS[4:]).rows.tc, [(1, 2, 6)])

    def test_evaluation_failure_keeps_earlier_actions(self):
        op = make_op("IIF(ID = 3, TC_COMMIT_AFTER, IIF(ID >= 5, IIF(STATUS = 5, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION), TC_CONTINUE_TRANSACTION))")
        gen = op.process_chunks(list(ROWS))
        first = next(gen)
        self.assertEqual([r["ID"] for r in first.rows], [1, 2, 3, 4])    # rows before the failing row 5 are still delivered, with their actions
        self.assertEqual(first.rows.tc, [(2, 2, 3)])
        with self.assertRaises(TransactionError) as cm:
            next(gen)
        self.assertIn("record 5", str(cm.exception))

    def test_non_integer_result_stops_the_run(self):
        op = make_op("IIF(ID = 1, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        op.eval_ast = ("lit", 9)
        with self.assertRaises(TransactionError):
            op.process(ROWS[:1])


class FakeConn:
    def __init__(self, calls, fail=None):
        self.calls, self.fail = calls, fail

    def commit(self):
        self.calls.append("commit")
        if self.fail == "commit":
            raise RuntimeError("connection lost")

    def rollback(self):
        self.calls.append("rollback")
        if self.fail == "rollback":
            raise RuntimeError("connection lost")


class FakeTarget(TxnTargetMixin):
    id = "tgt"

    def __init__(self, fail=None):
        self.calls, self.rows_written, self.early_committed_rows = [], 0, 0
        self.conn = FakeConn(self.calls, fail)

    def process(self, rows):
        self.calls.append("write:" + ",".join(str(r["ID"]) for r in rows))
        self.rows_written += len(rows)
        return Batch([], [], 0, written=len(rows))

    def op_classify_error(self, exc):
        return ("fatal", "x", f"safe:{exc}")


def feed(target, expr, batch=100):
    op = make_op(expr)
    target.txn_ctl = op
    for i in range(0, len(ROWS), batch):
        for res in op.process_chunks(ROWS[i:i + batch]):
            target.process_tc(res.rows)
    return op


class ActionOrder(unittest.TestCase):
    def test_commit_before_commits_then_writes_the_row(self):
        t = FakeTarget()
        feed(t, "IIF(ID = 5, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(t.calls, ["write:1,2,3,4", "commit", "write:5,6,7,8"])
        self.assertEqual(t.early_committed_rows, 4)

    def test_commit_after_writes_the_row_then_commits(self):
        t = FakeTarget()
        feed(t, "IIF(ID = 5, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(t.calls, ["write:1,2,3,4,5", "commit", "write:6,7,8"])
        self.assertEqual(t.early_committed_rows, 5)

    def test_rollback_before_rolls_back_then_writes_the_row(self):
        t = FakeTarget()
        feed(t, "IIF(ID = 5, TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(t.calls, ["write:1,2,3,4", "rollback", "write:5,6,7,8"])
        self.assertEqual((t.rows_written, t.tc_rolled_back_rows), (4, 4))

    def test_rollback_after_writes_the_row_then_rolls_back(self):
        t = FakeTarget()
        feed(t, "IIF(ID = 5, TC_ROLLBACK_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(t.calls, ["write:1,2,3,4,5", "rollback", "write:6,7,8"])
        self.assertEqual((t.rows_written, t.tc_rolled_back_rows), (3, 5))

    def test_continue_never_touches_the_transaction(self):
        t = FakeTarget()
        feed(t, "TC_CONTINUE_TRANSACTION")
        self.assertEqual(t.calls, ["write:1,2,3,4,5,6,7,8"])

    def test_result_does_not_depend_on_batch_size(self):
        expr = "IIF(ID = 3, TC_COMMIT_AFTER, IIF(ID = 6, TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION))"
        sequences = []
        for batch in (100, 3, 1):
            t = FakeTarget()
            feed(t, expr, batch)
            sequences.append(("".join(c[0] if not c.startswith("write") else c.split(":")[1].replace(",", "") for c in t.calls)))
        self.assertEqual(len(set(s.replace("", "") for s in sequences)), 1)

    def test_multiple_boundaries_in_one_batch(self):
        t = FakeTarget()
        feed(t, "IIF(ID = 2, TC_COMMIT_AFTER, IIF(ID = 4, TC_ROLLBACK_BEFORE, IIF(ID = 7, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION)))")
        self.assertEqual(t.calls, ["write:1,2", "commit", "write:3", "rollback", "write:4,5,6", "commit", "write:7,8"])
        self.assertEqual((t.early_committed_rows, t.tc_rolled_back_rows, t.rows_written), (5, 1, 7))

    def test_commit_failure_raises_a_clear_error_and_logs(self):
        t = FakeTarget(fail="commit")
        with self.assertRaises(TransactionError) as cm:
            feed(t, "IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertIn("commit failed at record 4 (TC_COMMIT_AFTER)", str(cm.exception))
        self.assertEqual(t.early_committed_rows, 0)                   # nothing was made permanent
        ev = t.txn_ctl.log.events[-1]
        self.assertEqual((ev["event"], ev["status"], ev["record"]), ("commit_failed", "failed", 4))

    def test_rollback_failure_raises(self):
        t = FakeTarget(fail="rollback")
        with self.assertRaises(TransactionError) as cm:
            feed(t, "IIF(ID = 2, TC_ROLLBACK_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertIn("rollback failed at record 2", str(cm.exception))
        self.assertEqual(t.txn_ctl.log.counts["rollback_failures"], 1)

    def test_log_events_and_counters(self):
        t = FakeTarget()
        op = feed(t, "IIF(ID = 5, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION)")
        c = op.log.counts
        self.assertEqual((c["rows_evaluated"], c["continued"], c["commit_before"], c["commits"], c["rows_committed_by_tc"]), (8, 7, 1, 1, 4))
        self.assertEqual([e["event"] for e in op.log.events], ["transaction_started", "commit", "transaction_started"])
        self.assertEqual(op.log.events[1]["record"], 5)
        self.assertNotIn("password", json.dumps(op.log.events).lower())


def spec_for(expr, target_type="pg_target", table="public.m34_tc_target", **target_cfg):
    tgt = {"id": "tgt", "type": target_type, "config": {"connection": "pg", "object": table, "strategy": "append",
           "fields": [{"target": c.lower(), "source": c} for c in FIELDS], **target_cfg}}
    return {"spec_version": "1.0", "nodes": [
        {"id": "src", "type": "csv_source", "config": {"path": "source_files/m34_tc_transactions.csv", "schema": {"ID": "integer", "AMOUNT": "decimal"}}},
        {"id": "tc", "type": "transaction_control", "config": {"expression": expr}}, tgt],
        "edges": [{"from": "src.out", "to": "tc.in"}, {"from": "tc.out", "to": "tgt.in"}]}


@unittest.skipUnless(HAVE_PG, "no PostgreSQL reachable (set DFX_M34_PG)")
class RealPostgres(unittest.TestCase):
    def db(self):
        import psycopg
        return psycopg.connect(host=PG["host"], port=PG["port"], dbname=PG["database"], user=PG["user"], password=PG["password"], autocommit=True)

    def setUp(self):
        with self.db() as c:
            c.execute("DROP TABLE IF EXISTS public.m34_tc_target")
            c.execute("CREATE TABLE public.m34_tc_target (id integer primary key, department text, status text, amount numeric, validation_status text)")

    def tearDown(self):
        with self.db() as c:
            c.execute("DROP TABLE IF EXISTS public.m34_tc_target")

    def run_it(self, expr, batch_size=1000, **kw):
        return run_spec(spec_for(expr, **kw), data_root=str(ROOT / "samples"), batch_size=batch_size, connections=lambda n: PG)

    def ids(self):
        with self.db() as c:
            return [r[0] for r in c.execute("select id from public.m34_tc_target order by id")]

    def test_scenarios_at_every_batch_size(self):
        cases = [
            ("commit before (then run fails at 8)", "IIF(ID = 8, ABORT('stop'), IIF(ID = 5, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION))", [1, 2, 3, 4], "failed"),
            ("commit after (then run fails at 8)", "IIF(ID = 8, ABORT('stop'), IIF(ID = 5, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))", [1, 2, 3, 4, 5], "failed"),
            ("rollback before", "IIF(ID = 5, TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION)", [5, 6, 7, 8], "succeeded"),
            ("rollback after", "IIF(ID = 5, TC_ROLLBACK_AFTER, TC_CONTINUE_TRANSACTION)", [6, 7, 8], "succeeded"),
            ("continue then failure: one transaction", "IIF(ID = 8, ABORT('stop'), TC_CONTINUE_TRANSACTION)", [], "failed"),
            ("continue to the end", "TC_CONTINUE_TRANSACTION", [1, 2, 3, 4, 5, 6, 7, 8], "succeeded"),
            ("conditional", "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_AFTER, IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))", [1, 2, 3, 4, 6, 7, 8], "succeeded"),
        ]
        for batch in (1000, 3, 1):
            for name, expr, want, status in cases:
                with self.subTest(case=name, batch=batch):
                    self.setUp()
                    r = self.run_it(expr, batch)
                    self.assertEqual((r["status"], self.ids()), (status, want), r.get("error"))

    def test_outcomes_report_rolled_back_rows(self):
        r = self.run_it("IIF(ID = 5, TC_ROLLBACK_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(r["targets"]["tgt"], {"status": "committed", "rows_written": 3, "rows_rolled_back": 5})
        self.assertTrue(r["balanced"])
        self.assertEqual([e["event"] for e in r["transaction_log"]][:3], ["transaction_started", "rollback", "transaction_started"])

    def test_database_error_rolls_back_the_open_transaction_only(self):
        with self.db() as c:
            c.execute("INSERT INTO public.m34_tc_target (id) VALUES (7)")           # row 7 will violate the primary key
        r = self.run_it("IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(r["status"], "failed")
        self.assertEqual(self.ids(), [1, 2, 3, 4, 7])                              # 1-4 were committed, 5-6 rolled back, 7 is the pre-existing row
        self.assertEqual(r["targets"]["tgt"]["status"], "partially_committed")
        self.assertEqual(r["targets"]["tgt"]["rows_committed"], 4)

    def test_database_error_without_a_commit_leaves_nothing(self):
        with self.db() as c:
            c.execute("INSERT INTO public.m34_tc_target (id) VALUES (7)")
        r = self.run_it("TC_CONTINUE_TRANSACTION")
        self.assertEqual((r["status"], self.ids(), r["targets"]["tgt"]["status"]), ("failed", [7], "rolled_back"))

    def _kill_after(self, last_id, expr):
        from engine import pg_ops
        original = pg_ops.PgTarget.process

        def process(target, rows):
            out = original(target, rows)
            if rows and rows[-1]["ID"] == last_id:
                with self.db() as c:
                    c.execute("select pg_terminate_backend(%s)", (target.conn.info.backend_pid,))
            return out
        pg_ops.PgTarget.process = process
        try:
            return self.run_it(expr, batch_size=1)
        finally:
            pg_ops.PgTarget.process = original

    def test_connection_lost_before_a_commit(self):
        r = self._kill_after(4, "IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertEqual(r["status"], "failed")
        self.assertIn("commit failed at record 4", r["error"])
        self.assertEqual(self.ids(), [])                                            # the commit never happened: nothing is permanent
        self.assertNotIn(PG["password"] + "@", r["error"])
        self.assertTrue(any(e["event"] == "commit_failed" and e["status"] == "failed" for e in r["transaction_log"]))
        self.assertEqual(r["targets"]["tgt"]["status"], "rolled_back")              # rollback on the dead connection did not hide the real error

    def test_connection_lost_after_a_commit_keeps_the_committed_part(self):
        r = self._kill_after(5, "IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        self.assertEqual((r["status"], self.ids()), ("failed", [1, 2, 3, 4]))
        self.assertEqual(r["targets"]["tgt"]["status"], "partially_committed")

    def test_no_transaction_control_is_unchanged(self):
        spec = spec_for("TC_CONTINUE_TRANSACTION")
        spec["nodes"].pop(1)
        spec["edges"] = [{"from": "src.out", "to": "tgt.in"}]
        r = run_spec(spec, data_root=str(ROOT / "samples"), connections=lambda n: PG)
        self.assertEqual((r["status"], self.ids()), ("succeeded", [1, 2, 3, 4, 5, 6, 7, 8]))
        self.assertEqual(r["targets"]["tgt"], {"status": "committed", "rows_written": 8})
        self.assertEqual(r["transaction_log"], [])

    def _with_window(self, expr):
        sp = spec_for(expr)
        sp["nodes"].insert(1, {"id": "win", "type": "window", "config": {"order_by": [{"field": "ID", "order": "asc"}],
                                "functions": [{"name": "PREV_DEPARTMENT", "function": "lag", "field": "DEPARTMENT"}, {"name": "RN", "function": "row_number"}]}})
        sp["edges"] = [{"from": "src.out", "to": "win.in"}, {"from": "win.out", "to": "tc.in"}, {"from": "tc.out", "to": "tgt.in"}]
        return run_spec(sp, data_root=str(ROOT / "samples"), connections=lambda n: PG)

    def test_new_transaction_when_the_department_changes(self):
        """The expression has no 'previous row'; an upstream Window node (LAG) supplies it as a field."""
        r = self._with_window("IIF(ID = 8, ABORT('stop'), IIF(NOT ISNULL(PREV_DEPARTMENT) AND DEPARTMENT != PREV_DEPARTMENT, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION))")
        self.assertEqual((r["status"], self.ids()), ("failed", [1, 2, 3, 4, 5, 6]))      # SALES 1-3 and FINANCE 4-6 were committed, HR 7 was rolled back

    def test_commit_every_n_records(self):
        """A record counter from the Window node (ROW_NUMBER) gives 'commit every 3 records'."""
        r = self._with_window("IIF(ID = 8, ABORT('stop'), IIF(MOD(RN, 3) = 0, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))")
        self.assertEqual((r["status"], self.ids()), ("failed", [1, 2, 3, 4, 5, 6]))

    def test_shipped_sample_mapping(self):
        sql = (ROOT / "db/demo/m34_tc_setup.sql").read_text()
        with self.db() as c:
            for stmt in [s for s in sql.split(";") if s.strip() and "GRANT" not in s]:
                c.execute(stmt)
        spec = json.loads((ROOT / "samples/m34_tc_transaction_control_test.json").read_text())
        r = run_spec(spec, data_root=str(ROOT / "samples"), connections=lambda n: PG)
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        want = {"t1_commit_before": [1, 2, 3, 4], "t2_commit_after": [1, 2, 3, 4, 5], "t3_rollback_before": [5, 6, 7, 8],
                "t4_rollback_after": [6, 7, 8], "t5_continue": list(range(1, 9)), "t6_conditional": [1, 2, 3, 4, 6, 7, 8]}
        with self.db() as c:
            for k, ids in want.items():
                self.assertEqual([x[0] for x in c.execute(f"select id from public.m34_{k} order by id")], ids, k)
                c.execute(f"DROP TABLE public.m34_{k}")


MY = {"type": "mysql", "host": "127.0.0.1", "port": 3306, "database": "dfxtest", "user": "dfx", "password": "dfx", "sslmode": "disable"}
MY.update(json.loads(os.environ.get("DFX_M34_MYSQL", "{}")))


def mysql_available():
    try:
        import pymysql
        pymysql.connect(host=MY["host"], port=MY["port"], user=MY["user"], password=MY["password"], database=MY["database"], connect_timeout=3).close()
        return True
    except Exception:
        return False


@unittest.skipUnless(mysql_available(), "no MySQL / MariaDB reachable (set DFX_M34_MYSQL)")
class RealMySQL(unittest.TestCase):
    """The same transaction semantics on a MySQL target (InnoDB). Verified against MariaDB 10.11."""

    def db(self):
        import pymysql
        return pymysql.connect(host=MY["host"], port=MY["port"], user=MY["user"], password=MY["password"], database=MY["database"], autocommit=True)

    def setUp(self):
        c = self.db().cursor()
        c.execute("DROP TABLE IF EXISTS m34_tc_target")
        c.execute("CREATE TABLE m34_tc_target (id int primary key, department varchar(50), status varchar(50), amount decimal(12,2), validation_status varchar(50)) ENGINE=InnoDB")

    def tearDown(self):
        self.db().cursor().execute("DROP TABLE IF EXISTS m34_tc_target")

    def ids(self):
        c = self.db().cursor()
        c.execute("select id from m34_tc_target order by id")
        return [r[0] for r in c.fetchall()]

    def run_it(self, expr, batch_size=1000, fail=False, **cfg):
        sp = spec_for(expr, target_type="mysql_target", table="dfxtest.m34_tc_target", **cfg)
        if fail:
            sp["settings"] = {"error_policy": "fail"}
        return run_spec(sp, data_root=str(ROOT / "samples"), batch_size=batch_size, connections=lambda n: MY)

    def test_scenarios_at_every_batch_size(self):
        cases = [("commit before", "IIF(ID = 8, ABORT('stop'), IIF(ID = 5, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION))", [1, 2, 3, 4], "failed"),
                 ("commit after", "IIF(ID = 8, ABORT('stop'), IIF(ID = 5, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))", [1, 2, 3, 4, 5], "failed"),
                 ("rollback before", "IIF(ID = 5, TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION)", [5, 6, 7, 8], "succeeded"),
                 ("rollback after", "IIF(ID = 5, TC_ROLLBACK_AFTER, TC_CONTINUE_TRANSACTION)", [6, 7, 8], "succeeded"),
                 ("continue then failure", "IIF(ID = 8, ABORT('stop'), TC_CONTINUE_TRANSACTION)", [], "failed"),
                 ("conditional", "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_AFTER, IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))", [1, 2, 3, 4, 6, 7, 8], "succeeded")]
        for batch in (1000, 3, 1):
            for name, expr, want, status in cases:
                with self.subTest(case=name, batch=batch):
                    self.setUp()
                    r = self.run_it(expr, batch)
                    self.assertEqual((r["status"], self.ids()), (status, want), r.get("error"))

    def test_database_error_with_fail_policy(self):
        self.db().cursor().execute("INSERT INTO m34_tc_target (id) VALUES (7)")
        r = self.run_it("IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)", fail=True)
        self.assertEqual((r["status"], self.ids(), r["targets"]["tgt"]["status"]), ("failed", [1, 2, 3, 4, 7], "partially_committed"))

    def test_connection_killed_before_and_after_a_commit(self):
        from engine import mysql_ops
        original = mysql_ops.MySqlTarget.process
        for last, want, outcome in [(4, [], "rolled_back"), (5, [1, 2, 3, 4], "partially_committed")]:
            def process(target, rows, last=last):
                out = original(target, rows)
                if rows and rows[-1]["ID"] == last:
                    self.db().cursor().execute(f"KILL {target.conn.thread_id()}")
                return out
            self.setUp()
            mysql_ops.MySqlTarget.process = process
            try:
                r = self.run_it("IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)", batch_size=1, fail=True)
            finally:
                mysql_ops.MySqlTarget.process = original
            self.assertEqual((r["status"], self.ids(), r["targets"]["tgt"]["status"]), ("failed", want, outcome))
            self.assertNotIn(MY["password"] + "@", str(r.get("error")))

    def test_commit_interval_is_refused(self):
        r = self.run_it("TC_COMMIT_AFTER", operation={"commit_interval": 10})
        self.assertIn("cannot be combined", json.dumps(r.get("validation_errors") or r.get("error")))


class GraphRules(unittest.TestCase):
    """Validation of what may follow the node. Uses a PostgreSQL target definition but never connects (planning only)."""

    def errors(self, spec):
        try:
            build_plan(spec, str(ROOT / "samples"), None, lambda n: PG)
        except SpecError as exc:
            return " | ".join(exc.args[0]) if isinstance(exc.args[0], list) else str(exc)
        except Exception as exc:                           # no server: the target inspection fails, which is after the graph checks
            return f"OTHER {exc}"
        return ""

    def test_must_feed_a_database_target_directly(self):
        spec = spec_for("TC_COMMIT_AFTER")
        spec["nodes"][2] = {"id": "tgt", "type": "csv_target", "config": {"path": "target_files/x.csv"}}
        self.assertIn("must be linked directly to a PostgreSQL or MySQL target", self.errors(spec))

    def test_transformation_between_tc_and_target_is_refused(self):
        spec = spec_for("TC_COMMIT_AFTER")
        spec["nodes"].insert(2, {"id": "flt", "type": "filter", "config": {"condition": "ID > 0"}})
        spec["edges"] = [{"from": "src.out", "to": "tc.in"}, {"from": "tc.out", "to": "flt.in"}, {"from": "flt.out", "to": "tgt.in"}]
        self.assertIn("must be linked directly", self.errors(spec))

    def _with_table(self, fn):
        import psycopg
        conn = psycopg.connect(host=PG["host"], port=PG["port"], dbname=PG["database"], user=PG["user"], password=PG["password"], autocommit=True)
        conn.execute("DROP TABLE IF EXISTS public.m34_tc_target")
        conn.execute("CREATE TABLE public.m34_tc_target (id integer primary key, department text, status text, amount numeric, validation_status text)")
        try:
            return fn()
        finally:
            conn.execute("DROP TABLE IF EXISTS public.m34_tc_target")
            conn.close()

    @unittest.skipUnless(HAVE_PG, "target inspection needs a reachable PostgreSQL")
    def test_commit_interval_and_truncate_load_are_refused(self):
        self._with_table(self._commit_interval_and_truncate)

    def _commit_interval_and_truncate(self):
        self.assertIn("commit_interval cannot be combined", self.errors(spec_for("TC_COMMIT_AFTER", operation={"commit_interval": 10})))
        self.assertIn("truncate_load cannot be combined", self.errors(spec_for("TC_COMMIT_AFTER", strategy="truncate_load", confirm_truncate=True)))

    def test_no_children_is_the_usual_dangling_error_not_a_crash(self):
        spec = spec_for("TC_COMMIT_AFTER")
        spec["nodes"].pop()
        spec["edges"].pop()
        self.assertNotIn("Traceback", self.errors(spec))


if __name__ == "__main__":
    unittest.main()
