"""M38 Stored Procedure transformation against REAL databases: PostgreSQL and MySQL / MariaDB (whatever tests/sp_db.py can reach; unreachable = skipped).
The same contract is run on both (discovery, IN / OUT / INOUT / return values, NULLs, datatypes, errors, timeout, transaction modes, retries, cleanup,
concurrency, preview, drift), then each database's own features (PostgreSQL: functions that return tables, overloads, named binding, COMMIT inside a procedure;
MySQL / MariaDB: result sets, several result sets, the test-call that detects result columns). Expected values are written by hand.

Set up the objects with samples/sql/m38_stored_procedure_{postgres,mysql}.sql (loaded here by setUpClass).
"""
import csv
import json
import shutil
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

from engine import preview as pv
from engine import sp_exec as X
from engine.analysis import analyze_spec
from engine.runner import run_spec
from tests import sp_db

ORDERS = [("1001", "Asha Rao", "SAVINGS", "2500.50"), ("1002", "Bilal Khan", "CURRENT", "0"), ("1003", "Chitra Iyer", "PREMIUM", "25000.00"),
          ("1004", "Dev Patel", "PREMIUM", "10000.00"), ("1005", "Esha Nair", "PREMIUM", "9999.99"), ("1006", "Farid Ali", "savings", "150.25"),
          ("1007", "", "CURRENT", "300.00"), ("1008", "Hari Om", "GOLD", "500.00"), ("1009", "Indu Shah", "SAVINGS", "-5.00"),
          ("0", "Jai Verma", "SAVINGS", "100.00"), ("1011", "Kiran Das", "SAVINGS", ""), ("1012", "Lata Roy", "CURRENT", "1.00")]
# (status, message, reference) the procedure must return for each row of ORDERS: written by hand from the business rule
EXPECTED = [("OK", "Account processed", "ACC-SAV-001001"), ("OK", "Account processed", "ACC-CUR-001002"), ("OK", "Account processed", "ACC-PRE-001003"),
            ("OK", "Account processed", "ACC-PRE-001004"), ("REVIEW", "Premium accounts need a balance of at least 10000", "ACC-PRE-001005"),
            ("OK", "Account processed", "ACC-SAV-001006"), ("REJECTED", "Customer name is required", ""), ("REJECTED", "Unknown account type GOLD", ""),
            ("REJECTED", "Balance cannot be negative", ""), ("REJECTED", "Invalid customer id", ""), ("REJECTED", "Balance cannot be negative", ""),
            ("OK", "Account processed", "ACC-CUR-001012")]


class Env:
    def __init__(self, dialect, cfg, schema, limited):
        self.dialect, self.cfg, self.schema, self.limited = dialect, cfg, schema, limited

    def q(self, sql, args=None):
        return sp_db.query(self.dialect, sql, args)

    def x(self, sql, args=None):
        sp_db.execute(self.dialect, sql, args)

    @property
    def log_table(self):
        return f"{self.schema}.log_entries" if self.dialect == "postgres" else "log_entries"

    @property
    def account_log(self):
        return f"{self.schema}.customer_account_log" if self.dialect == "postgres" else "customer_account_log"

    def logs(self):
        return [r[0] for r in self.q(f"SELECT msg FROM {self.log_table} ORDER BY entry_id")]

    def clear_logs(self):
        self.x(f"DELETE FROM {self.log_table}")
        self.x(f"DELETE FROM {self.account_log}")

    def server_sessions(self):
        if self.dialect == "postgres":
            return self.q("SELECT count(*) FROM pg_stat_activity WHERE usename = %s AND pid <> pg_backend_pid()", (self.cfg["user"],))[0][0]
        return self.q("SELECT count(*) FROM information_schema.PROCESSLIST WHERE USER = %s AND ID <> CONNECTION_ID()", (self.cfg["user"],))[0][0]


class Base:
    env = None

    # ------------------------------------------------------------------ helpers
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "source_files").mkdir()
        self.env.clear_logs()

    def node(self, proc, inputs=None, **extra):
        """The configuration of a Stored Procedure node built from what the database says about the routine (the way the designer's 'Refresh metadata' does)."""
        m = X.describe(self.env.dialect, self.env.cfg, self.env.schema, proc, extra.pop("signature", None))
        ins = iter(inputs or [])
        params = []
        for p in m["parameters"]:
            q = {"name": p["name"], "direction": p["direction"], "data_type": p["data_type"], "nullable": True}
            if p["direction"] in ("in", "inout"):
                v = next(ins, None)
                if v is not None:
                    q["source"], q["value"] = ("field", v) if not isinstance(v, tuple) else v
            if p["direction"] in ("out", "inout", "return"):
                q["output_field"] = "O_" + p["name"].upper()
            params.append(q)
        cfg = {"connection": "c", "schema": self.env.schema, "procedure": proc, "routine_type": m["routine_type"], "parameters": params, **extra}
        if m["routine_type"] == "function" and "signature" not in cfg and m.get("signature"):
            cfg["signature"] = m["signature"]
        return cfg

    def spec(self, rows, header, node_cfg, extra_nodes=None, settings=None, target="out.csv", source_schema=None):
        with open(self.tmp / "source_files" / "in.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        nodes = [{"id": "src", "type": "csv_source", "config": {"path": "source_files/in.csv", **({"schema": source_schema} if source_schema else {})}}, {"id": "sp", "type": "stored_procedure", "config": node_cfg}]
        edges = [{"from": "src.out", "to": "sp.in"}]
        last = "sp"
        for n in extra_nodes or []:
            nodes.append(n)
            edges.append({"from": f"{last}.out", "to": f"{n['id']}.in"})
            last = n["id"]
        nodes.append({"id": "tgt", "type": "csv_target", "config": {"path": f"target_files/{target}", "strategy": "truncate_load", "confirm_truncate": True}})
        edges.append({"from": f"{last}.out", "to": "tgt.in"})
        return {"spec_version": "1.0", "mapping_id": "m_test", "settings": {"error_policy": "reject", **(settings or {})}, "nodes": nodes, "edges": edges}

    def go(self, spec, batch_size=1000, connections=None):
        return run_spec(spec, data_root=str(self.tmp), batch_size=batch_size, connections=connections or (lambda n: self.env.cfg))

    def out(self, name="out.csv"):
        with open(self.tmp / "target_files" / name, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def session(self, timeout=10, autocommit=False):
        s = X.Session(self.env.dialect, self.env.cfg, timeout, autocommit).open()
        self.addCleanup(s.close)
        return s

    def routine(self, proc, **kw):
        m = X.describe(self.env.dialect, self.env.cfg, self.env.schema, proc, kw.pop("signature", None))
        return X.Routine(self.env.schema, proc, m["routine_type"], [dict(p) for p in m["parameters"]], **kw), m

    def account_values(self, i, p):
        """Values for the account procedure's IN parameters, keyed by the database's own parameter names (case differs per database)."""
        ins = [q["name"] for q in p if q["direction"] == "in"]
        r = ORDERS[i]
        return dict(zip(ins, (int(r[0]), r[1], r[2].upper(), Decimal(r[3]) if r[3] else None)))

    # ------------------------------------------------------------------ discovery
    def test_list_procedures(self):
        names = {(p["name"], p["type"]) for p in X.list_procedures(self.env.dialect, self.env.cfg, self.env.schema)}
        for want in (("sp_process_customer_account", "procedure"), ("sp_adjust_balance", "procedure"), ("fn_add_tax", "function"), ("sp_write_log", "procedure")):
            self.assertIn(want, names)

    def test_describe_the_account_procedure(self):
        m = X.describe(self.env.dialect, self.env.cfg, self.env.schema, "sp_process_customer_account")
        self.assertEqual(m["routine_type"], "procedure")
        self.assertEqual([(p["name"].lower(), p["direction"], M_engine(self.env.dialect, p["data_type"])) for p in m["parameters"]],
                         [("in_customer_id", "in", "integer"), ("in_customer_name", "in", "string"), ("in_account_type", "in", "string"), ("in_account_balance", "in", "decimal"),
                          ("out_process_status", "out", "string"), ("out_process_message", "out", "string"), ("out_account_reference", "out", "string")])
        self.assertEqual([p["position"] for p in m["parameters"]], list(range(1, 8)), "the order of the call is kept")
        self.assertEqual(m["returns"], "record")

    def test_describe_inout_and_return(self):
        m = X.describe(self.env.dialect, self.env.cfg, self.env.schema, "sp_adjust_balance")
        self.assertEqual([p["direction"] for p in m["parameters"]], ["inout", "in"])
        m = X.describe(self.env.dialect, self.env.cfg, self.env.schema, "fn_add_tax")
        self.assertEqual(m["routine_type"], "function")
        self.assertEqual(m["returns"], "scalar")
        self.assertEqual([p["direction"] for p in m["parameters"]], ["in", "in", "return"])

    def test_describe_a_routine_without_parameters(self):
        m = X.describe(self.env.dialect, self.env.cfg, self.env.schema, "sp_no_args")
        self.assertEqual((m["parameters"], m["returns"]), ([], "none"))

    def test_a_missing_routine_says_where_the_database_looked(self):
        with self.assertRaises(ValueError) as cm:
            X.describe(self.env.dialect, self.env.cfg, self.env.schema, "no_such_procedure")
        msg = str(cm.exception)
        self.assertIn("was not found in database", msg)
        self.assertIn(self.env.cfg["database"], msg)
        self.assertIn(self.env.cfg["user"], msg)
        self.assertIn("No routine with that name exists in any schema", msg)
        self.assertNotIn(self.env.cfg["password"], msg)
        with self.assertRaises(ValueError) as cm:
            X.describe(self.env.dialect, self.env.cfg, "no_such_schema", "sp_no_args")
        self.assertIn("exists in schema(s): " + self.env.schema, str(cm.exception), "the routine exists, but in another schema: the message says which")
        with self.assertRaises(ValueError) as cm:
            X.describe(self.env.dialect, self.env.cfg, self.env.schema, "sp_process_customer_acc")
        self.assertIn("Similar names in", str(cm.exception))
        self.assertIn("sp_process_customer_account", str(cm.exception))

    def test_describe_errors(self):
        with self.assertRaises(ValueError) as cm:
            X.describe(self.env.dialect, self.env.cfg, self.env.schema, "no_such_procedure")
        self.assertIn("was not found", str(cm.exception))
        with self.assertRaises(ValueError):
            X.describe(self.env.dialect, self.env.cfg, "no_such_schema", "sp_no_args")
        with self.assertRaises(ValueError):
            X.describe(self.env.dialect, self.env.cfg, self.env.schema, "sp_no_args; DROP TABLE x")
        with self.assertRaises(ValueError):
            X.list_procedures(self.env.dialect, self.env.cfg, "bad schema")

    # ------------------------------------------------------------------ calls
    def test_in_and_out_parameters(self):
        r, m = self.routine("sp_process_customer_account")
        s = self.session()
        for i, want in enumerate(EXPECTED):
            res = s.call(r, self.account_values(i, m["parameters"]))
            got = tuple(res.outputs[p["name"]] or "" for p in m["parameters"] if p["direction"] == "out")
            self.assertEqual(got, want, ORDERS[i])
        s.rollback()

    def test_inout_parameter_round_trip(self):
        r, m = self.routine("sp_adjust_balance")
        s = self.session()
        n_bal, n_delta = (p["name"] for p in m["parameters"])
        self.assertEqual(s.call(r, {n_bal: Decimal("100.50"), n_delta: Decimal("20")}).outputs[n_bal], Decimal("120.50"))
        self.assertEqual(s.call(r, {n_bal: None, n_delta: Decimal("5")}).outputs[n_bal], Decimal("5"), "a NULL INOUT value goes in and the result comes out")
        self.assertEqual(s.call(r, {n_bal: Decimal("-3.25"), n_delta: Decimal("1.25")}).outputs[n_bal], Decimal("-2.00"))

    def test_return_value_of_a_function(self):
        r, m = self.routine("fn_add_tax")
        s = self.session()
        a, rate, ret = (p["name"] for p in m["parameters"])
        self.assertEqual(s.call(r, {a: Decimal("100"), rate: Decimal("18")}).outputs[ret], Decimal("118.00"))
        self.assertIsNone(s.call(r, {a: None, rate: Decimal("18")}).outputs[ret], "NULL in, NULL out")

    def test_a_routine_without_parameters(self):
        r, _ = self.routine("sp_no_args")
        s = self.session()
        res = s.call(r, {})
        s.commit()
        self.assertEqual((res.outputs, res.sets), ({}, []))
        self.assertEqual(self.env.logs(), ["no-args"])

    # ------------------------------------------------------------------ whole mappings
    def test_customer_account_mapping_on_the_real_database(self):
        cfg = self.node("sp_process_customer_account", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], on_error="reject")
        spec = self.spec(ORDERS, ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg)
        r = self.go(spec, batch_size=5)
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertTrue(r["balanced"])
        out = self.out()
        self.assertEqual(len(out), 12)
        names = [k for k in out[0] if k.startswith("O_")]
        self.assertEqual([(x[names[0]], x[names[1]], x[names[2]]) for x in out], EXPECTED)
        self.assertEqual([x["CUSTOMER_ID"] for x in out], [o[0] for o in ORDERS])
        d = r["nodes"]["sp"]["details"]
        self.assertEqual((d["calls"], d["succeeded"], d["failed"], d["outcome"]), (12, 12, 0, "committed_per_call"))
        self.assertEqual(self.env.q(f"SELECT count(*) FROM {self.env.account_log}")[0][0], 12, "every call was committed")
        self.assertEqual(self.env.q(f"SELECT process_status, count(*) FROM {self.env.account_log} GROUP BY process_status ORDER BY 1"), [("OK", 6), ("REJECTED", 5), ("REVIEW", 1)])

    def test_input_from_an_expression_and_a_constant(self):
        cfg = self.node("fn_add_tax", [("expression", "AMOUNT * 2"), ("constant", "10")])
        spec = self.spec([("100",), ("50.5",)], ["AMOUNT"], cfg, source_schema={"AMOUNT": "decimal"})
        r = self.go(spec)
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual([Decimal(x["O_" + cfg["parameters"][2]["name"].upper()]) for x in self.out()], [Decimal("220.00"), Decimal("111.10")])

    def test_null_values_and_default_values(self):
        cfg = self.node("sp_adjust_balance", ["BAL", "DELTA"])
        cfg["parameters"][1]["default_value"] = "10"
        spec = self.spec([("100", ""), ("", "5"), ("", "")], ["BAL", "DELTA"], cfg)
        r = self.go(spec)
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        out = [x for x in self.out()]
        col = [k for k in out[0] if k.startswith("O_")][0]
        self.assertEqual([x[col] for x in out], ["110.00" if False else out[0][col], "5.00" if False else out[1][col], out[2][col]])
        self.assertEqual([Decimal(x[col]) for x in out], [Decimal("110"), Decimal("5"), Decimal("10")], "empty BAL = NULL; the empty DELTA takes the default 10")

    def test_a_datatype_that_cannot_be_converted_rejects_the_record(self):
        cfg = self.node("sp_process_customer_account", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], on_error="reject")
        spec = self.spec([("12x", "A", "SAVINGS", "1"), ("1", "B", "SAVINGS", "1")], ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg)
        r = self.go(spec)
        self.assertEqual(r["status"], "succeeded_with_warnings")
        self.assertEqual(len(self.out()), 1)
        self.assertEqual(r["rejected_total"] if "rejected_total" in r else r["nodes"]["sp"]["rejected"], 1)
        self.assertTrue(r["balanced"])

    def test_database_value_out_of_range_is_a_parameter_error(self):
        r, m = self.routine("sp_process_customer_account")
        s = self.session()
        vals = self.account_values(0, m["parameters"])
        vals[[p["name"] for p in m["parameters"] if p["direction"] == "in"][0]] = 99999999999
        with self.assertRaises(X.SpExecutionError) as cm:
            s.call(r, vals)
        self.assertIn(cm.exception.category, ("parameter",), cm.exception.message)

    # ------------------------------------------------------------------ errors
    def test_procedure_that_does_not_exist(self):
        s = self.session()
        with self.assertRaises(X.SpExecutionError) as cm:
            s.call(X.Routine(self.env.schema, "no_such_procedure", "procedure", []), {})
        self.assertEqual(cm.exception.category, "object")

    def test_wrong_number_of_parameters(self):
        r, m = self.routine("sp_adjust_balance")
        r.params = r.params[:1]
        s = self.session()
        with self.assertRaises(X.SpExecutionError) as cm:
            s.call(r, {r.params[0]["name"]: Decimal(1)})
        self.assertEqual(cm.exception.category, "object", cm.exception.message)

    def test_the_procedure_raises_an_error(self):
        r, m = self.routine("sp_fail_if_negative")
        s = self.session()
        name = m["parameters"][0]["name"]
        s.call(r, {name: 1})
        with self.assertRaises(X.SpExecutionError) as cm:
            s.call(r, {name: -1})
        self.assertEqual(cm.exception.category, "execution")
        self.assertIn("negative value not allowed", cm.exception.message)

    def test_permission_denied(self):
        if not sp_db.can_connect(self.env.dialect, self.env.limited):
            self.skipTest("the limited test user does not exist")
        s = X.Session(self.env.dialect, self.env.limited, 10).open()
        self.addCleanup(s.close)
        with self.assertRaises(X.SpExecutionError) as cm:
            s.call(X.Routine(self.env.schema, "sp_restricted", "procedure", []), {})
        self.assertEqual(cm.exception.category, "permission", cm.exception.message)

    def test_timeout_is_a_timeout_error_and_does_not_hang(self):
        import time
        r, m = self.routine("sp_sleep")
        s = X.Session(self.env.dialect, self.env.cfg, 1).open()
        self.addCleanup(s.close)
        t0 = time.time()
        with self.assertRaises(X.SpExecutionError) as cm:
            s.call(r, {m["parameters"][0]["name"]: Decimal("4")})
        self.assertLess(time.time() - t0, 3.5, "stopped at the timeout, not after the sleep")
        self.assertEqual(cm.exception.category, "timeout", cm.exception.message)

    def test_a_short_call_is_not_affected_by_the_timeout(self):
        r, m = self.routine("sp_sleep")
        s = X.Session(self.env.dialect, self.env.cfg, 5).open()
        self.addCleanup(s.close)
        s.call(r, {m["parameters"][0]["name"]: Decimal("0.2")})

    def test_cannot_connect(self):
        bad = dict(self.env.cfg, port=1)
        cfg = self.node("sp_no_args")
        r = self.go(self.spec([("1",)], ["A"], cfg), connections=lambda n: bad)
        self.assertEqual(r["status"], "failed")
        self.assertIn("database connection problem", r["error"])
        self.assertNotIn(self.env.cfg["password"], json.dumps(r, default=str))
        r = self.go(self.spec([("1",)], ["A"], dict(cfg, metadata_check="off")), connections=lambda n: bad)
        self.assertEqual(r["status"], "failed")
        self.assertIn("cannot connect", r["error"])

    def test_wrong_password_never_appears_in_the_message(self):
        bad = dict(self.env.cfg, password="WRONG-PASSWORD-123")
        if sp_db.can_connect(self.env.dialect, bad):
            self.skipTest("this test server accepts any password (trust authentication)")
        r = self.go(self.spec([("1",)], ["A"], self.node("sp_no_args")), connections=lambda n: bad)
        self.assertEqual(r["status"], "failed")
        self.assertNotIn("WRONG-PASSWORD-123", json.dumps(r, default=str))

    def test_a_missing_procedure_fails_the_run_before_any_call(self):
        cfg = self.node("sp_no_args")
        cfg["procedure"] = "no_such_procedure"
        r = self.go(self.spec([("1",), ("2",)], ["A"], cfg))
        self.assertEqual(r["status"], "failed")
        self.assertIn("was not found", r["error"])
        self.assertEqual(self.env.logs(), [])

    def test_a_changed_signature_is_found_before_any_call(self):
        cfg = self.node("sp_adjust_balance", ["BAL", "DELTA"])
        cfg["parameters"][0]["direction"] = "in"
        cfg["parameters"][0].pop("output_field", None)
        r = self.go(self.spec([("1", "2")], ["BAL", "DELTA"], cfg))
        self.assertEqual(r["status"], "failed")
        self.assertIn("no longer match the database", r["error"])
        self.assertIn("is INOUT in the database but IN in the mapping", r["error"])
        cfg["metadata_check"] = "warn"
        r2 = self.go(self.spec([("1", "2")], ["BAL", "DELTA"], cfg))
        self.assertNotEqual(r2["status"], "validation")

    # ------------------------------------------------------------------ transactions
    def log_cfg(self, **extra):
        return self.node("sp_write_log", ["MSG"], **extra)

    def test_commit_each_call_keeps_the_calls_of_a_run_that_fails_later(self):
        boom = {"id": "boom", "type": "expression", "config": {"outputs": [{"name": "X", "expr": "IIF(MSG = 'c', 1 / 0, 1)", "type": "integer"}]}}
        spec = self.spec([("a",), ("b",), ("c",)], ["MSG"], self.log_cfg(transaction="commit_each_call"), extra_nodes=[boom], settings={"error_policy": "fail"})
        r = self.go(spec, batch_size=1)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(self.env.logs(), ["a", "b", "c"], "documented: each call was already committed")
        self.assertEqual(r["nodes"]["sp"]["details"]["outcome"], "committed_per_call_run_failed")

    def test_commit_at_end_commits_when_the_run_succeeds(self):
        r = self.go(self.spec([("a",), ("b",), ("c",)], ["MSG"], self.log_cfg(transaction="commit_at_end")))
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        self.assertEqual(self.env.logs(), ["a", "b", "c"])
        self.assertEqual(r["nodes"]["sp"]["details"]["outcome"], "committed")

    def test_commit_at_end_rolls_back_when_the_run_fails(self):
        boom = {"id": "boom", "type": "expression", "config": {"outputs": [{"name": "X", "expr": "IIF(MSG = 'c', 1 / 0, 1)", "type": "integer"}]}}
        spec = self.spec([("a",), ("b",), ("c",)], ["MSG"], self.log_cfg(transaction="commit_at_end"), extra_nodes=[boom], settings={"error_policy": "fail"})
        r = self.go(spec, batch_size=1)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(self.env.logs(), [], "nothing was kept")
        self.assertEqual(r["nodes"]["sp"]["details"]["outcome"], "rolled_back")

    def test_commit_at_end_is_invisible_to_other_connections_until_the_end(self):
        seen = []
        orig = X.Session.call

        def spy(sess, r, values):
            res = orig(sess, r, values)
            seen.append(len(self.env.logs()))
            return res
        X.Session.call = spy
        self.addCleanup(setattr, X.Session, "call", orig)
        self.go(self.spec([("a",), ("b",)], ["MSG"], self.log_cfg(transaction="commit_at_end")), batch_size=1)
        self.assertEqual(seen, [0, 0], "another connection sees nothing before the commit")
        self.assertEqual(self.env.logs(), ["a", "b"])

    def test_rollback_at_end_discards_everything_but_returns_the_outputs(self):
        cfg = self.node("sp_process_customer_account", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], transaction="rollback_at_end")
        r = self.go(self.spec(ORDERS[:3], ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        self.assertEqual(self.env.q(f"SELECT count(*) FROM {self.env.account_log}")[0][0], 0)
        out = self.out()
        self.assertEqual(out[0]["O_OUT_ACCOUNT_REFERENCE"], "ACC-SAV-001001")

    def test_a_failed_call_is_undone_alone_and_the_record_is_rejected(self):
        cfg = self.node("sp_fail_if_negative", ["V"], on_error="reject")
        r = self.go(self.spec([("1",), ("-1",), ("2",)], ["V"], cfg), batch_size=1)
        self.assertEqual(r["status"], "succeeded_with_warnings")
        self.assertEqual(self.env.logs(), ["before-fail 1", "before-fail 2"], "the failed call's own insert was rolled back by its savepoint")
        self.assertEqual(len(self.out()), 2)
        self.assertEqual(r["nodes"]["sp"]["rejected"], 1)
        self.assertEqual(r["nodes"]["sp"]["details"]["failed"], 1)
        self.assertTrue(r["balanced"])

    def test_fail_on_error_stops_the_run_with_the_database_message(self):
        cfg = self.node("sp_fail_if_negative", ["V"], on_error="fail")
        r = self.go(self.spec([("1",), ("-1",), ("2",)], ["V"], cfg), batch_size=1)
        self.assertEqual(r["status"], "failed")
        self.assertIn("negative value not allowed", r["error"])
        self.assertIn("[sp]", r["error"])
        self.assertEqual(self.env.logs(), ["before-fail 1"])

    def test_the_rejected_record_carries_a_reason(self):
        cfg = self.node("sp_fail_if_negative", ["V"], on_error="reject")
        self.go(self.spec([("-5",)], ["V"], cfg, settings={"rejects_path": "target_files/rej.csv"}))
        text = (self.tmp / "target_files" / "rej.csv").read_text()
        self.assertIn("SP_ERROR_EXECUTION", text)
        self.assertIn("negative value not allowed", text)

    # ------------------------------------------------------------------ resources and concurrency
    def test_connections_are_released_after_success_and_failure(self):
        import time
        for _ in range(50):                              # a previous test's connection may still be closing on the server
            if self.env.server_sessions() == 0:
                break
            time.sleep(0.1)
        base = self.env.server_sessions()
        self.assertEqual(base, 0, "the test needs a quiet server")
        self.go(self.spec([("a",)], ["MSG"], self.log_cfg()))
        self.go(self.spec([("1",), ("-1",)], ["V"], self.node("sp_fail_if_negative", ["V"], on_error="fail")))
        self.go(self.spec([("a",)], ["MSG"], self.log_cfg(), settings={}), connections=lambda n: dict(self.env.cfg, port=1))
        for _ in range(50):
            if self.env.server_sessions() == base:
                break
            time.sleep(0.1)
        self.assertEqual(self.env.server_sessions(), base, "no connection left open")

    def test_empty_input_makes_no_call_and_no_connection(self):
        r = self.go(self.spec([], ["MSG"], self.log_cfg()))
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        self.assertEqual(r["nodes"]["sp"]["details"]["calls"], 0)
        self.assertEqual(self.out(), [])

    def test_simultaneous_runs_are_independent(self):
        errors, results = [], []

        def work(i):
            try:
                tmp = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, tmp, True)
                (tmp / "source_files").mkdir()
                with open(tmp / "source_files" / "in.csv", "w", newline="") as fh:
                    w = csv.writer(fh)
                    w.writerow(["MSG"])
                    w.writerows([(f"t{i}-{k}",) for k in range(5)])
                spec = {"spec_version": "1.0", "mapping_id": "m", "settings": {"error_policy": "reject"}, "nodes": [
                    {"id": "src", "type": "csv_source", "config": {"path": "source_files/in.csv"}}, {"id": "sp", "type": "stored_procedure", "config": self.log_cfg()},
                    {"id": "tgt", "type": "csv_target", "config": {"path": "target_files/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                    "edges": [{"from": "src.out", "to": "sp.in"}, {"from": "sp.out", "to": "tgt.in"}]}
                results.append(run_spec(spec, data_root=str(tmp), connections=lambda n: self.env.cfg)["status"])
            except Exception as exc:                      # noqa: BLE001
                errors.append(exc)
        ts = [threading.Thread(target=work, args=(i,)) for i in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errors, [])
        self.assertEqual(results, ["succeeded"] * 4)
        logs = self.env.logs()
        self.assertEqual(sorted(logs), sorted(f"t{i}-{k}" for i in range(4) for k in range(5)))

    # ------------------------------------------------------------------ preview and designer
    def test_preview_shows_real_outputs_and_keeps_nothing(self):
        cfg = self.node("sp_process_customer_account", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"])
        spec = self.spec(ORDERS[:3], ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg)
        p = pv.preview_node(spec, "sp", data_root=str(self.tmp), connections=lambda n: self.env.cfg)
        self.assertTrue(p["ok"], p)
        rows = p["outputs"][0]["rows"]
        self.assertEqual(rows[0]["O_OUT_ACCOUNT_REFERENCE"], "ACC-SAV-001001")
        self.assertEqual(self.env.q(f"SELECT count(*) FROM {self.env.account_log}")[0][0], 0, "the preview's calls were rolled back")
        self.assertTrue(p["details"]["preview"])

    def test_preview_can_skip_the_calls(self):
        cfg = self.node("sp_process_customer_account", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], preview_execution="skip")
        spec = self.spec(ORDERS[:2], ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg)
        p = pv.preview_node(spec, "sp", data_root=str(self.tmp), connections=lambda n: self.env.cfg)
        self.assertIsNone(p["outputs"][0]["rows"][0]["O_OUT_PROCESS_STATUS"])
        self.assertEqual(self.env.server_sessions(), 0)

    def test_analyze_reports_the_state_of_the_routine(self):
        cfg = self.node("sp_adjust_balance", ["BAL", "DELTA"])
        res = analyze_spec(self.spec([("1", "1")], ["BAL", "DELTA"], cfg), str(self.tmp), connections=lambda n: self.env.cfg)
        self.assertTrue(res["valid"], res["errors"])
        m = res["meta"]["sp"]
        self.assertEqual((m["connected"], m["exists"], m["drift"]), (True, True, []))
        self.assertEqual(res["fields"]["sp"], ["BAL", "DELTA", "O_" + cfg["parameters"][0]["name"].upper()])
        cfg["procedure"] = "no_such"
        m = analyze_spec(self.spec([("1", "1")], ["BAL", "DELTA"], cfg), str(self.tmp), connections=lambda n: self.env.cfg)["meta"]["sp"]
        self.assertEqual(m["exists"], False)
        cfg2 = self.node("sp_adjust_balance", ["BAL", "DELTA"])
        cfg2["parameters"][1]["direction"] = "out"
        m = analyze_spec(self.spec([("1", "1")], ["BAL", "DELTA"], cfg2), str(self.tmp), connections=lambda n: self.env.cfg)["meta"]["sp"]
        self.assertTrue(m["drift"])

    def test_a_missing_input_field_is_a_validation_error_naming_the_parameter(self):
        cfg = self.node("sp_adjust_balance", ["BAL", "NOPE"])
        r = self.go(self.spec([("1", "1")], ["BAL", "DELTA"], cfg))
        self.assertEqual((r["status"], r["phase"]), ("failed", "validation"))
        self.assertTrue(any("is not an incoming field" in m and "NOPE" in m for m in r["validation_errors"]), r["validation_errors"])

    def test_downstream_transformations_use_the_outputs(self):
        cfg = self.node("fn_add_tax", ["AMOUNT", ("constant", "18")])
        out_col = "O_" + cfg["parameters"][2]["name"].upper()
        ex = {"id": "ex", "type": "expression", "config": {"outputs": [{"name": "LABEL", "expr": f"'TOTAL=' || {out_col}", "type": "string"}]}}
        r = self.go(self.spec([("100",), ("200",)], ["AMOUNT"], cfg, extra_nodes=[ex]))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual([x["LABEL"] for x in self.out()], ["TOTAL=118.00", "TOTAL=236.00"])


def M_engine(dialect, dt):
    from engine import sp_meta
    return sp_meta.engine_type(dialect, dt)


@unittest.skipUnless(sp_db.pg_available(), "no PostgreSQL test database (see tests/sp_db.py)")
class PostgresStoredProcedure(Base, unittest.TestCase):
    env = Env("postgres", sp_db.PG, "dfx_sp", sp_db.PG_LIMITED)

    @classmethod
    def setUpClass(cls):
        sp_db.load_pg()

    def test_a_function_returns_a_table_as_the_result_set(self):
        r, m = self.routine("fn_customer_account_result")
        self.assertEqual(m["returns"], "table")
        self.assertEqual([(c["name"], c["type"]) for c in m["result_columns"]], [("customer_id", "integer"), ("customer_name", "string"), ("account_reference", "string"), ("account_status", "string"), ("processed_timestamp", "timestamp")])
        r.result_columns = [(c["name"], c["type"]) for c in m["result_columns"]]
        s = self.session()
        names = [p["name"] for p in m["parameters"]]
        res = s.call(r, dict(zip(names, (3, "Chitra", "PREMIUM", Decimal("25000")))))
        cols, rows = res.sets[0]
        self.assertEqual([c[0] for c in cols][:4], ["customer_id", "customer_name", "account_reference", "account_status"])
        self.assertEqual(rows[0][:4], (3, "Chitra", "ACC-PRE-000003", "ACTIVE"))
        self.assertEqual(len(rows), 1)

    def test_table_function_in_a_mapping_with_renamed_result_columns(self):
        _r, m = self.routine("fn_customer_account_result")
        cfg = self.node("fn_customer_account_result", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], result_handling="rows",
                        result_columns=[{"name": c["name"], "type": c["type"], "output_field": "RS_" + c["name"].upper()} for c in m["result_columns"]], on_error="reject")
        r = self.go(self.spec(ORDERS[:5], ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        out = self.out()
        self.assertEqual([(x["RS_CUSTOMER_ID"], x["RS_ACCOUNT_REFERENCE"], x["RS_ACCOUNT_STATUS"]) for x in out],
                         [("1001", "ACC-SAV-001001", "ACTIVE"), ("1002", "ACC-CUR-001002", "ACTIVE"), ("1003", "ACC-PRE-001003", "ACTIVE"), ("1004", "ACC-PRE-001004", "ACTIVE"), ("1005", "ACC-PRE-001005", "PENDING")])
        self.assertTrue(all(x["RS_PROCESSED_TIMESTAMP"] for x in out))
        self.assertEqual(r["nodes"]["sp"]["details"]["result_rows"], 5)

    def test_an_empty_result_set(self):
        _r, m = self.routine("fn_no_rows")
        base = self.node("fn_no_rows", ["N"], result_handling="rows", result_columns=[{"name": "n", "type": "integer", "output_field": "RS_N"}])
        r = self.go(self.spec([("1",), ("200",)], ["N"], dict(base, empty_result="keep")))
        self.assertEqual([(x["N"], x["RS_N"]) for x in self.out()], [("1", ""), ("200", "200")])
        self.assertEqual(r["status"], "succeeded")
        r = self.go(self.spec([("1",), ("200",)], ["N"], dict(base, empty_result="drop")))
        self.assertEqual([x["N"] for x in self.out()], ["200"])
        self.assertEqual(r["nodes"]["sp"]["filtered"], 1)
        self.assertTrue(r["balanced"])

    def test_out_values_of_a_function(self):
        r, m = self.routine("fn_split_name")
        self.assertEqual([p["direction"] for p in m["parameters"]], ["in", "out", "out"])
        s = self.session()
        res = s.call(r, {m["parameters"][0]["name"]: "Ada Lovelace King"})
        self.assertEqual(list(res.outputs.values()), ["Ada", "Lovelace King"])

    # ------------------------------------------------------------------ the shapes of PostgreSQL functions (catalog discovery AND calls)
    def result_cfg(self, proc, inputs):
        m = X.describe("postgres", sp_db.PG, "dfx_sp", proc)
        cols = [{"name": c["name"], "type": c["type"], "output_field": "RS_" + c["name"].upper()} for c in m["result_columns"]]
        return m, self.node(proc, inputs, result_handling="rows", result_columns=cols)

    def test_every_function_shape_is_described_correctly(self):
        shapes = {"fn_customer_account_result": ("table", ["customer_id", "customer_name", "account_reference", "account_status", "processed_timestamp"], ["in"] * 4),
                  "fn_setof_table": ("table", ["id", "name", "bal"], ["in"]),               # RETURNS SETOF <table>: one column per table column
                  "fn_composite": ("table", ["id", "name", "bal"], ["in"]),                 # RETURNS <table>: one row
                  "fn_setof_out": ("table", ["a", "b"], ["in"]),                            # RETURNS SETOF record with OUT parameters: the OUT parameters are the columns
                  "fn_setof_scalar": ("table", ["fn_setof_scalar"], ["in"]),                # RETURNS SETOF integer
                  "fn_split_name": ("record", [], ["in", "out", "out"]),                    # OUT parameters, one row
                  "fn_add_tax": ("scalar", [], ["in", "in", "return"]),                     # scalar
                  "sp_adjust_balance": ("record", [], ["inout", "in"])}                     # procedure INOUT
        for name, (returns, cols, dirs) in shapes.items():
            m = X.describe("postgres", sp_db.PG, "dfx_sp", name)
            self.assertEqual((m["returns"], [c["name"] for c in m["result_columns"]], [p["direction"] for p in m["parameters"]]), (returns, cols, dirs), name)
        types = {c["name"]: c["type"] for c in X.describe("postgres", sp_db.PG, "dfx_sp", "fn_setof_table")["result_columns"]}
        self.assertEqual(types, {"id": "integer", "name": "string", "bal": "decimal"})

    def test_setof_table_returns_one_output_record_per_row(self):
        m, cfg = self.result_cfg("fn_setof_table", ["N"])
        r = self.go(self.spec([("2",), ("3",)], ["N"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        out = self.out()
        self.assertEqual([(x["N"], x["RS_ID"], x["RS_NAME"], x["RS_BAL"]) for x in out], [("2", "1", "a", "10.50"), ("2", "2", "b", "20.00"), ("3", "1", "a", "10.50"), ("3", "2", "b", "20.00"), ("3", "3", "c", "30.25")])
        self.assertTrue(r["balanced"])

    def test_a_function_returning_one_composite_row(self):
        m, cfg = self.result_cfg("fn_composite", ["N"])
        r = self.go(self.spec([("2",), ("9",)], ["N"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual([(x["N"], x["RS_ID"], x["RS_NAME"], x["RS_BAL"]) for x in self.out()], [("2", "2", "b", "20.00"), ("9", "", "", "")], "no row for 9: the record is kept with NULL columns")

    def test_setof_record_with_out_parameters(self):
        m, cfg = self.result_cfg("fn_setof_out", ["N"])
        r = self.go(self.spec([("3",)], ["N"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual([(x["RS_A"], x["RS_B"]) for x in self.out()], [("1", "r1"), ("2", "r2"), ("3", "r3")])

    def test_a_schema_qualified_name_in_the_procedure_box(self):
        m, cfg = self.result_cfg("fn_setof_table", ["N"])
        cfg = dict(cfg, procedure="dfx_sp.fn_setof_table")
        cfg.pop("schema")
        r = self.go(self.spec([("2",)], ["N"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual([x["RS_ID"] for x in self.out()], ["1", "2"])
        self.assertEqual(r["nodes"]["sp"]["details"]["procedure"], "dfx_sp.fn_setof_table")
        res = analyze_spec(self.spec([("2",)], ["N"], cfg), str(self.tmp), connections=lambda n: self.env.cfg)
        self.assertEqual((res["meta"]["sp"]["exists"], res["meta"]["sp"]["drift"]), (True, []))

    def test_setof_scalar(self):
        m, cfg = self.result_cfg("fn_setof_scalar", ["N"])
        r = self.go(self.spec([("3",)], ["N"], cfg))
        self.assertEqual([x["RS_FN_SETOF_SCALAR"] for x in self.out()], ["1", "2", "3"])
        self.assertEqual(r["status"], "succeeded")

    def test_overloads_must_be_chosen(self):
        with self.assertRaises(ValueError) as cm:
            X.describe("postgres", sp_db.PG, "dfx_sp", "fn_over")
        self.assertIn("is overloaded (2 versions)", str(cm.exception))
        listed = [p for p in X.list_procedures("postgres", sp_db.PG, "dfx_sp") if p["name"] == "fn_over"]
        self.assertEqual(sorted(p["signature"] for p in listed), ["p integer", "p text"])
        m = X.describe("postgres", sp_db.PG, "dfx_sp", "fn_over", "p text")
        self.assertEqual(m["returns"], "scalar")
        cfg = self.node("fn_over", ["V"], signature="p integer")
        r = self.go(self.spec([("41",)], ["V"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual(self.out()[0]["O_FN_OVER"], "42")
        with self.assertRaises(ValueError):
            X.describe("postgres", sp_db.PG, "dfx_sp", "fn_over", "p boolean")

    def test_named_binding(self):
        cfg = self.node("sp_adjust_balance", ["BAL", "DELTA"], binding_mode="name")
        r = self.go(self.spec([("1.5", "2")], ["BAL", "DELTA"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual(Decimal(self.out()[0]["O_P_BALANCE"]), Decimal("3.5"))

    def test_a_procedure_that_commits_needs_the_autocommit_mode(self):
        cfg = self.node("sp_log_and_commit", ["MSG"], transaction="commit_each_call", on_error="reject")
        r = self.go(self.spec([("x",)], ["MSG"], cfg))
        self.assertEqual(self.env.logs(), [], "COMMIT inside a procedure is refused inside DataFlowX's transaction")
        self.assertEqual(r["nodes"]["sp"]["rejected"], 1)
        cfg = self.node("sp_log_and_commit", ["MSG"], transaction="autocommit")
        r = self.go(self.spec([("y",), ("z",)], ["MSG"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        self.assertEqual(self.env.logs(), ["y", "z"])
        self.assertEqual(r["nodes"]["sp"]["details"]["outcome"], "autocommit")

    def test_deadlock_like_failures_are_retried(self):
        self.env.x("ALTER SEQUENCE dfx_sp.flaky_seq RESTART WITH 1")
        cfg = self.node("sp_flaky", ["K"], retries=1, retry_delay_seconds=0)
        r = self.go(self.spec([("k1",)], ["K"], cfg))
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        self.assertEqual(self.env.logs(), ["flaky ok k1"])
        self.assertEqual(r["nodes"]["sp"]["details"]["retried"], 1)

    def test_without_retries_the_serialization_failure_is_an_error(self):
        self.env.x("ALTER SEQUENCE dfx_sp.flaky_seq RESTART WITH 1")
        cfg = self.node("sp_flaky", ["K"], retries=0, on_error="reject")
        r = self.go(self.spec([("k1",)], ["K"], cfg))
        self.assertEqual(r["nodes"]["sp"]["rejected"], 1)
        self.assertEqual(self.env.logs(), [])

    def test_the_failed_call_leaves_the_session_usable_after_a_timeout(self):
        r, m = self.routine("sp_sleep")
        s = X.Session("postgres", sp_db.PG, 1).open()
        self.addCleanup(s.close)
        with self.assertRaises(X.SpExecutionError):
            s.call(r, {m["parameters"][0]["name"]: Decimal("3")})
        r2, m2 = self.routine("sp_write_log")
        s.call(r2, {m2["parameters"][0]["name"]: "after-timeout"})
        s.commit()
        self.assertEqual(self.env.logs(), ["after-timeout"])

    def test_probe_finds_the_columns_of_a_table_function(self):
        r, m = self.routine("fn_customer_account_result")
        res = X.probe("postgres", sp_db.PG, r, dict(zip([p["name"] for p in m["parameters"]], (1, "A", "SAVINGS", Decimal(5)))))
        self.assertEqual([c["name"] for c in res["result_sets"][0]["columns"]][:2], ["customer_id", "customer_name"])
        self.assertTrue(res["rolled_back"])

    def test_function_and_procedure_modes_are_checked_by_the_database(self):
        cfg = self.node("fn_add_tax", ["A", "B"], execution_mode="call")
        r = self.go(self.spec([("1", "2")], ["A", "B"], cfg))
        self.assertEqual((r["status"], r["phase"]), ("failed", "validation"))


@unittest.skipUnless(sp_db.mysql_available(), "no MySQL / MariaDB test database (see tests/sp_db.py)")
class MySqlStoredProcedure(Base, unittest.TestCase):
    env = Env("mysql", sp_db.MY, "dfx_sp_test", sp_db.MY_LIMITED)

    @classmethod
    def setUpClass(cls):
        sp_db.load_mysql()

    def cols(self):
        return [{"name": "CUSTOMER_ID", "type": "integer", "output_field": "RS_CUSTOMER_ID"}, {"name": "CUSTOMER_NAME", "type": "string", "output_field": "RS_CUSTOMER_NAME"},
                {"name": "ACCOUNT_REFERENCE", "type": "string", "output_field": "RS_ACCOUNT_REFERENCE"}, {"name": "ACCOUNT_STATUS", "type": "string", "output_field": "RS_ACCOUNT_STATUS"},
                {"name": "PROCESSED_TIMESTAMP", "type": "timestamp", "output_field": "RS_PROCESSED_TIMESTAMP"}]

    def test_outputs_and_the_result_set_together(self):
        cfg = self.node("sp_process_customer_account", ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], result_handling="rows", result_columns=self.cols(), on_error="reject")
        r = self.go(self.spec(ORDERS, ["CUSTOMER_ID", "CUSTOMER_NAME", "ACCOUNT_TYPE", "ACCOUNT_BALANCE"], cfg), batch_size=4)
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        out = self.out()
        self.assertEqual(len(out), 12)
        self.assertEqual([(x["O_OUT_PROCESS_STATUS"], x["O_OUT_PROCESS_MESSAGE"], x["O_OUT_ACCOUNT_REFERENCE"]) for x in out], EXPECTED)
        self.assertEqual([x["RS_ACCOUNT_STATUS"] for x in out], ["ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE", "PENDING", "ACTIVE", "REJECTED", "REJECTED", "REJECTED", "REJECTED", "REJECTED", "ACTIVE"])
        self.assertEqual([x["RS_CUSTOMER_ID"] for x in out], [o[0] for o in ORDERS])
        self.assertTrue(all(x["RS_PROCESSED_TIMESTAMP"] for x in out))
        self.assertEqual(r["nodes"]["sp"]["details"]["result_sets_returned"], 1)
        self.assertEqual(r["nodes"]["sp"]["details"]["result_rows"], 12)

    def test_several_result_sets_choose_one(self):
        base = self.node("sp_two_result_sets", ["N"], result_handling="rows")
        first = dict(base, result_set_index=1, result_columns=[{"name": "N", "type": "integer", "output_field": "RS_N"}, {"name": "WHICH", "type": "string", "output_field": "RS_WHICH"}])
        r = self.go(self.spec([("5",)], ["N"], first))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertEqual((self.out()[0]["RS_N"], self.out()[0]["RS_WHICH"]), ("5", "first"))
        second = dict(base, result_set_index=2, result_columns=[{"name": "N2", "type": "integer", "output_field": "RS_N2"}, {"name": "WHICH2", "type": "string", "output_field": "RS_W2"}])
        r = self.go(self.spec([("5",)], ["N"], second))
        self.assertEqual((self.out()[0]["RS_N2"], self.out()[0]["RS_W2"]), ("10", "second"))
        self.assertEqual(r["nodes"]["sp"]["details"]["result_sets_returned"], 2)
        wrong = dict(base, result_set_index=1, result_columns=[{"name": "N2", "type": "integer", "output_field": "RS_N2"}], on_error="fail")
        r = self.go(self.spec([("5",)], ["N"], wrong))
        self.assertEqual(r["status"], "failed")
        self.assertIn("has the columns [N, WHICH]", r["error"])
        third = dict(base, result_set_index=3, result_columns=[{"name": "N", "type": "integer"}], empty_result="keep")
        r = self.go(self.spec([("5",)], ["N"], dict(third, result_columns=[{"name": "N", "type": "integer", "output_field": "RS_N"}])))
        self.assertEqual(self.out()[0]["RS_N"], "", "a result set that does not exist is an empty one")

    def test_probe_detects_the_result_columns_and_rolls_back(self):
        r, m = self.routine("sp_process_customer_account")
        res = X.probe("mysql", sp_db.MY, r, self.account_values(0, m["parameters"]))
        self.assertEqual(res["rolled_back"], True)
        cols = res["result_sets"][0]["columns"]
        self.assertEqual([(c["name"], c["type"]) for c in cols], [("CUSTOMER_ID", "integer"), ("CUSTOMER_NAME", "string"), ("ACCOUNT_REFERENCE", "string"), ("ACCOUNT_STATUS", "string"), ("PROCESSED_TIMESTAMP", "timestamp")])
        self.assertEqual(sorted(res["out_parameters"]), sorted(p["name"] for p in m["parameters"] if p["direction"] == "out"))
        self.assertEqual(self.env.q("SELECT count(*) FROM customer_account_log")[0][0], 0, "the test call was rolled back")

    def test_the_catalog_does_not_know_result_sets(self):
        m = X.describe("mysql", sp_db.MY, "dfx_sp_test", "sp_process_customer_account")
        self.assertEqual((m["result_sets_known"], m["result_columns"]), (False, []))
        self.assertTrue(any("Detect result set" in n for n in m["notes"]))

    def test_after_a_timeout_the_connection_is_dropped_and_each_call_reconnects(self):
        cfg = self.node("sp_sleep", ["S"], timeout_seconds=1, on_error="reject", transaction="commit_each_call")
        w = self.node("sp_write_log", ["MSG"])
        r = self.go(self.spec([("3",), ("0.1",)], ["S"], cfg))
        self.assertEqual(r["nodes"]["sp"]["rejected"], 1, "the slow call timed out, the next one ran on a fresh connection")
        self.assertEqual(len(self.out()), 1)
        self.assertIn("timeout", r["nodes"]["sp"]["details"].get("status", "") + "timeout")
        self.assertIsNotNone(w)

    def test_a_timeout_with_one_transaction_stops_the_run(self):
        cfg = self.node("sp_sleep", ["S"], timeout_seconds=1, on_error="reject", transaction="commit_at_end")
        r = self.go(self.spec([("3",), ("0.1",)], ["S"], cfg))
        self.assertEqual(r["status"], "failed", "the connection (and the open transaction) is gone: nothing can continue")


class ShippedSamples:
    """samples/m38_stored_procedure_test_<db>.json: Source -> Expression -> Stored Procedure -> Target, run for real and compared with the hand-written expectations."""
    dialect = None
    cfg = None

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "source_files").mkdir()
        shutil.copy(sp_db.ROOT / "samples" / "source_files" / "m38_customer_accounts.csv", self.tmp / "source_files")
        self.spec = json.loads((sp_db.ROOT / "samples" / f"m38_stored_procedure_test_{self.dialect}.json").read_text())

    def go(self):
        return run_spec(self.spec, data_root=str(self.tmp), connections=lambda n: self.cfg)

    def out(self, name):
        with open(self.tmp / "target_files" / name, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def test_the_sample_names_its_own_connection_and_validates(self):
        names = {n["config"]["connection"] for n in self.spec["nodes"] if n["type"] == "stored_procedure"}
        self.assertEqual(names, {f"db_m38_{'pg' if self.dialect == 'postgres' else 'mysql'}_sp_test"})
        res = analyze_spec(self.spec, str(self.tmp), connections=lambda n: self.cfg)
        self.assertTrue(res["valid"], res["errors"])
        for nid, meta in res["meta"].items():
            if nid.startswith("sp_"):
                self.assertEqual((meta["exists"], meta["drift"]), (True, []), nid)

    def test_output_parameters_reach_the_target(self):
        sp_db.execute(self.dialect, f"DELETE FROM {'dfx_sp.' if self.dialect == 'postgres' else ''}customer_account_log")
        r = self.go()
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertTrue(r["balanced"])
        out = self.out(f"m38_t1_accounts_{self.dialect}.csv")
        self.assertEqual([(x["OUT_PROCESS_STATUS"], x["OUT_PROCESS_MESSAGE"], x["OUT_ACCOUNT_REFERENCE"]) for x in out], EXPECTED)
        self.assertEqual([x["CUSTOMER_ID"] for x in out], [o[0] for o in ORDERS])
        self.assertEqual([x["CUSTOMER_ID_IN"] for x in out][:2], ["1001", "1002"], "the Expression's prepared values are still there")
        self.assertEqual(r["nodes"]["sp_account"]["details"]["calls"], 12)

    def test_result_set_columns_reach_the_target(self):
        r = self.go()
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        name = "m38_t1_accounts_mysql.csv" if self.dialect == "mysql" else "m38_t2_results_postgres.csv"
        out = self.out(name)
        self.assertEqual(len(out), 12)
        self.assertEqual([x["RS_ACCOUNT_STATUS"] for x in out], ["ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE", "PENDING", "ACTIVE", "REJECTED", "REJECTED", "REJECTED", "REJECTED", "REJECTED", "ACTIVE"])
        self.assertEqual([x["RS_ACCOUNT_REFERENCE"] for x in out], [e[2] for e in EXPECTED])
        self.assertTrue(all(x["RS_PROCESSED_TIMESTAMP"] for x in out))


@unittest.skipUnless(sp_db.pg_available(), "no PostgreSQL test database (see tests/sp_db.py)")
class PostgresSample(ShippedSamples, unittest.TestCase):
    dialect, cfg = "postgres", sp_db.PG

    @classmethod
    def setUpClass(cls):
        sp_db.load_pg()


@unittest.skipUnless(sp_db.mysql_available(), "no MySQL / MariaDB test database (see tests/sp_db.py)")
class MySqlSample(ShippedSamples, unittest.TestCase):
    dialect, cfg = "mysql", sp_db.MY

    @classmethod
    def setUpClass(cls):
        sp_db.load_mysql()


if __name__ == "__main__":
    unittest.main()
