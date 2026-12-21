"""M38 Stored Procedure transformation, the parts that need no database: statement construction and injection safety, datatype rules, value conversion,
redaction, error classification, validation messages, and the operator's behavior against a FAKE session (failure paths that are hard to cause on a
real database: lost connections, retries, commit failures, every on_error / transaction combination, resource cleanup). Real PostgreSQL and
MySQL / MariaDB runs are in tests/test_storedproc_db_m38.py. Expected values are written by hand.
"""
import unittest
from datetime import date, datetime
from decimal import Decimal

from engine import sp_exec as X
from engine import sp_meta as M
from engine.ops import SpecError
from engine.ops_storedproc import StoredProcedureOp
from engine.sp_meta import SpExecutionError, SpParameterError
from engine.spec import ALL_OPS

PG = {"type": "postgres", "host": "h", "port": 1, "database": "d", "user": "u", "password": "SECRET-PW"}
MY = {"type": "mysql", "host": "h", "port": 1, "database": "d", "user": "u", "password": "SECRET-PW"}


def P(name, direction="in", dt="integer", **kw):
    return {"name": name, "direction": direction, "data_type": dt, **kw}


def make(cfg, fields=("ID", "NAME"), dialect="postgres", params=None, preview=False):
    conn = PG if dialect == "postgres" else MY
    ctx = {"params": params or {}, "data_root": ".", "connections": lambda n: conn, "preview": preview, "mapping_id": "m_test"}
    op = StoredProcedureOp("sp1", {"connection": "c", "schema": "s", "procedure": "p", **cfg}, ctx)
    return op, op.out_fields(list(fields))


def problems(cfg, fields=("ID", "NAME"), dialect="postgres"):
    try:
        make(cfg, fields, dialect)
    except SpecError as exc:
        return exc.messages
    return []


class FakeSession:
    """Stands in for sp_exec.Session. `script` is a list of results / exceptions handed out per call (the last one repeats)."""
    instances = []

    def __init__(self, dialect, cfg, timeout_s=60, autocommit=False):
        self.args = (dialect, cfg, timeout_s, autocommit)
        self.log, self.script, self.closed = [], FakeSession.script_default, False
        self.n = 0
        FakeSession.instances.append(self)

    script_default = []

    def open(self):
        self.log.append("open")
        return self

    def reopen(self):
        self.log.append("reopen")
        return self

    def call(self, routine, values):
        self.log.append(("call", dict(values)))
        item = self.script[min(self.n, len(self.script) - 1)] if self.script else X.CallResult({}, [])
        self.n += 1
        if isinstance(item, Exception):
            raise item
        return item(values) if callable(item) else item

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")

    def close(self):
        self.closed = True
        self.log.append("close")


class WithFake(unittest.TestCase):
    def setUp(self):
        self._real = X.Session
        X.Session = FakeSession
        FakeSession.instances = []
        FakeSession.script_default = []
        self._describe = X.describe
        X.describe = lambda *a, **k: (_ for _ in ()).throw(AssertionError("metadata check should be off in these tests"))
        self.addCleanup(self._restore)

    def _restore(self):
        X.Session = self._real
        X.describe = self._describe

    def op(self, cfg, script=None, **kw):
        cfg = {"metadata_check": "off", **cfg}
        op, names = make(cfg, **kw)
        FakeSession.script_default = script or [X.CallResult({"o": 1}, [])]
        return op

    @staticmethod
    def rows(n):
        return [{"ID": i, "NAME": f"n{i}"} for i in range(1, n + 1)]


BASE = {"parameters": [P("a"), P("o", "out", "text", output_field="OUT_O")]}
INP = {"parameters": [P("a", source="field", value="ID"), P("o", "out", "text", output_field="OUT_O")]}


class Types(unittest.TestCase):
    def test_engine_types_postgres(self):
        for dt, t in (("integer", "integer"), ("int4", "integer"), ("bigint", "integer"), ("smallint", "integer"), ("numeric", "decimal"), ("numeric(12,2)", "decimal"),
                      ("money", "decimal"), ("double precision", "float"), ("real", "float"), ("boolean", "boolean"), ("date", "date"),
                      ("timestamp without time zone", "timestamp"), ("timestamp with time zone", "timestamp"), ("text", "string"), ("character varying", "string"),
                      ("uuid", "string"), ("jsonb", "string"), ("", "string")):
            self.assertEqual(M.engine_type("postgres", dt), t, dt)

    def test_engine_types_mysql(self):
        for dt, t in (("int(11)", "integer"), ("bigint", "integer"), ("tinyint(1)", "boolean"), ("tinyint(4)", "integer"), ("int unsigned", "integer"), ("decimal(14,2)", "decimal"),
                      ("double", "float"), ("date", "date"), ("datetime", "timestamp"), ("timestamp", "timestamp"), ("varchar(100)", "string"), ("text", "string")):
            self.assertEqual(M.engine_type("mysql", dt), t, dt)

    def test_data_type_names(self):
        for ok in ("integer", "numeric(12,2)", "numeric(12, 2)", "character varying", "character varying(50)", "timestamp without time zone", "integer[]", "varchar(100)", "int(11)", "double precision"):
            self.assertIsNone(M.check_data_type("postgres", ok), ok)
        for bad in ("integer); DROP TABLE x;--", "text'", "integer;", "int --", "", None, "int(11", "x" * 70, "integer, text", "text::int", "\"quoted\"", "numeric(1,2,3)"):
            self.assertIsNotNone(M.check_data_type("postgres", bad), repr(bad))

    def test_pg_cast_refuses_unsafe_types(self):
        self.assertEqual(M.pg_cast(" numeric(12,2) "), "numeric(12,2)")
        with self.assertRaises(ValueError):
            M.pg_cast("integer); DROP TABLE x;--")


class Values(unittest.TestCase):
    def test_conversions(self):
        self.assertEqual(M.to_param_value("42", "integer"), 42)
        self.assertEqual(M.to_param_value(Decimal("7.0"), "integer"), 7)
        self.assertEqual(M.to_param_value("12.50", "decimal"), Decimal("12.50"))
        self.assertEqual(M.to_param_value(3, "float"), 3.0)
        self.assertIs(M.to_param_value("Yes", "boolean"), True)
        self.assertIs(M.to_param_value("0", "boolean"), False)
        self.assertEqual(M.to_param_value("2026-12-31", "date"), date(2026, 12, 31))
        self.assertEqual(M.to_param_value("2026-12-31T10:20:30", "timestamp"), datetime(2026, 12, 31, 10, 20, 30))
        self.assertEqual(M.to_param_value(12, "string"), "12")
        self.assertIsNone(M.to_param_value(None, "integer"))

    def test_empty_text_is_null_except_for_strings(self):
        for t in ("integer", "decimal", "float", "boolean", "date", "timestamp"):
            self.assertIsNone(M.to_param_value("  ", t), t)
        self.assertEqual(M.to_param_value("", "string"), "")

    def test_bad_values_raise_without_echoing_the_value(self):
        for v, t in (("abc", "integer"), (1.5, "integer"), ("x", "decimal"), (True, "decimal"), ("maybe", "boolean"), ("31/12/2026", "date"), (float("nan"), "decimal")):
            with self.assertRaises(SpParameterError) as cm:
                M.to_param_value(v, t, "parameter p")
            self.assertNotIn(str(v), str(cm.exception).replace("float", "").replace("nan", "") if v != "x" else "")
            self.assertIn("parameter p", str(cm.exception))
        with self.assertRaises(SpParameterError) as cm:
            M.to_param_value("my-secret-value", "integer")
        self.assertNotIn("my-secret-value", str(cm.exception))

    def test_result_values(self):
        self.assertEqual(M.to_engine_value(b"\x01\xff"), "01ff")
        self.assertEqual(M.to_engine_value({"a": 1}), '{"a": 1}')
        self.assertEqual(M.convert_result("5", "integer"), 5)
        self.assertIsNone(M.convert_result(None, "integer"))
        with self.assertRaises(SpExecutionError) as cm:
            M.convert_result("abc", "integer")
        self.assertEqual(cm.exception.category, "result")

    def test_redaction(self):
        self.assertEqual(M.loggable(P("a"), None), "NULL")
        self.assertEqual(M.loggable(P("password"), "hunter2"), "***")
        self.assertEqual(M.loggable(P("api_key"), "k"), "***")
        self.assertEqual(M.loggable(P("a", sensitive=True), "v"), "***")
        self.assertEqual(M.loggable(P("a"), "short"), "short")
        long = M.loggable(P("a"), "x" * 100)
        self.assertTrue(long.startswith("x" * 40) and "100 characters" in long and len(long) < 80)
        self.assertEqual(M.loggable(P("card_no"), "4111"), "***")


class Statements(unittest.TestCase):
    def routine(self, params, mode="auto", rtype="procedure", binding="position"):
        return X.Routine("sch", "proc", rtype, params, mode, binding)

    def test_postgres_procedure_call(self):
        r = self.routine([P("a"), P("b", dt="numeric(12,2)"), P("o", "out", "text"), P("io", "inout", "integer")])
        text, bound = X.build_pg_call(r, {"a": 1, "b": Decimal("2.5"), "io": 9})
        self.assertEqual(text, 'CALL "sch"."proc"(%s::integer, %s::numeric(12,2), NULL::text, %s::integer)')
        self.assertEqual(bound, [1, Decimal("2.5"), 9])

    def test_postgres_function_call_leaves_out_values_out_of_the_arguments(self):
        r = self.routine([P("a"), P("o", "out", "text"), P("ret", "return", "integer")], rtype="function")
        text, bound = X.build_pg_call(r, {"a": 3})
        self.assertEqual(text, 'SELECT * FROM "sch"."proc"(%s::integer)')
        self.assertEqual(bound, [3])

    def test_postgres_named_binding_and_database_default(self):
        r = self.routine([P("a"), P("b", dt="text")], binding="name")
        text, bound = X.build_pg_call(r, {"a": 1, "b": X.DB_DEFAULT})
        self.assertEqual(text, 'CALL "sch"."proc"("a" => %s::integer, "b" => DEFAULT)')
        self.assertEqual(bound, [1])

    def test_values_never_become_statement_text(self):
        evil = "x'); DROP TABLE users;--"
        text, bound = X.build_pg_call(self.routine([P("a", dt="text")]), {"a": evil})
        self.assertNotIn("DROP", text)
        self.assertEqual(bound, [evil])
        pre, text, bound, outvars = X.build_my_call(self.routine([P("a", dt="varchar(10)"), P("io", "inout", "varchar(10)")]), {"a": evil, "io": evil})
        self.assertNotIn("DROP", text + "".join(s for s, _ in pre))
        self.assertEqual(bound, [evil])
        self.assertEqual(pre[0][1], [evil])

    def test_mysql_calls(self):
        r = self.routine([P("a", dt="int(11)"), P("io", "inout", "decimal(10,2)"), P("o", "out", "varchar(5)")])
        pre, text, bound, outvars = X.build_my_call(r, {"a": 4, "io": Decimal("1.5")})
        self.assertEqual(text, "CALL `sch`.`proc`(%s, @dfx_o2, @dfx_o3)")
        self.assertEqual(bound, [4])
        self.assertEqual(pre, [("SET @dfx_o2 = %s", [Decimal("1.5")]), ("SET @dfx_o3 = NULL", [])])
        self.assertEqual(outvars, [("@dfx_o2", "io"), ("@dfx_o3", "o")])
        pre, text, bound, outvars = X.build_my_call(self.routine([P("a", dt="int"), P("r", "return", "int")], rtype="function"), {"a": 2})
        self.assertEqual((text, bound, pre, outvars), ("SELECT `sch`.`proc`(%s)", [2], [], []))

    def test_identifiers_are_checked(self):
        for kw in ({"schema": "s; DROP"}, {"name": "p x"}, {"name": "p\"q"}, {"name": ""}, {"schema": "1x"}):
            r = X.Routine(kw.get("schema", "s"), kw.get("name", "p"), "procedure", [])
            with self.assertRaises(ValueError):
                X.build_pg_call(r, {})
            with self.assertRaises(ValueError):
                X.build_my_call(r, {})
        with self.assertRaises(ValueError):
            X.build_pg_call(self.routine([P("bad name")], binding="name"), {"bad name": 1})
        with self.assertRaises(ValueError):
            X.build_pg_call(self.routine([P("a", dt="integer); --")]), {"a": 1})

    def test_call_mode(self):
        self.assertEqual(self.routine([]).mode(), "call")
        self.assertEqual(self.routine([], rtype="function").mode(), "select")
        self.assertEqual(self.routine([], mode="select").mode(), "select")


class FakeExc(Exception):
    def __init__(self, msg, sqlstate=None, errno=None):
        super().__init__(msg)
        self.sqlstate = sqlstate
        self.args = (errno, msg) if errno is not None else (msg,)


class Classify(unittest.TestCase):
    def cat(self, exc, dialect):
        return X.classify(exc, dialect, PG if dialect == "postgres" else MY, 5).category

    def test_postgres_states(self):
        for state, cat in (("42883", "object"), ("3F000", "object"), ("42501", "permission"), ("57014", "timeout"), ("40001", "deadlock"), ("40P01", "deadlock"), ("22003", "parameter"),
                           ("22P02", "parameter"), ("42804", "parameter"), ("08006", "connection"), ("28P01", "connection"), ("57P01", "connection"), ("P0001", "execution"), ("23505", "execution"), ("XX000", "execution")):
            self.assertEqual(self.cat(FakeExc("m", state), "postgres"), cat, state)

    def test_mysql_errnos(self):
        for no, cat in ((1305, "object"), (1049, "object"), (1370, "permission"), (1044, "permission"), (1318, "object"), (1366, "parameter"), (1264, "parameter"), (1213, "deadlock"), (1205, "deadlock"),
                        (2013, "timeout"), (2003, "connection"), (1644, "execution"), (1999, "execution")):
            class MyErr(Exception):
                pass
            e = MyErr(no, "msg")
            self.assertEqual(self.cat(e, "mysql"), cat, no)

    def test_messages_never_contain_the_password(self):
        class MyErr(Exception):
            pass
        err = X.classify(MyErr(1045, "Access denied for user 'u' using password: SECRET-PW"), "mysql", MY, 5)
        self.assertNotIn("SECRET-PW", err.message)
        err = X.classify(FakeExc("connection to server failed password SECRET-PW", "08006"), "postgres", PG)
        self.assertEqual(err.category, "connection")

    def test_an_error_already_classified_is_kept(self):
        e = SpExecutionError("timeout", "x")
        self.assertIs(X.classify(e, "postgres"), e)


class Validation(unittest.TestCase):
    def has(self, cfg, text, **kw):
        msgs = problems(cfg, **kw)
        self.assertTrue(any(text in m for m in msgs), f"{text!r} not in {msgs}")
        return msgs

    def test_minimal_valid(self):
        self.assertEqual(problems(BASE), [])
        op, names = make(INP)
        self.assertEqual(names, ["ID", "NAME", "OUT_O"])
        self.assertEqual(op.out_type_map, {"OUT_O": "string"})

    def test_connection_problems(self):
        op = StoredProcedureOp("sp1", {"procedure": "p"}, {"params": {}, "connections": lambda n: PG})
        with self.assertRaises(SpecError) as cm:
            op.out_fields(["A"])
        self.assertTrue(any("select a database connection" in m for m in cm.exception.messages))
        for resolver, text in ((None, "no connections are available"), (lambda n: (_ for _ in ()).throw(KeyError(n)), "not found"), (lambda n: (_ for _ in ()).throw(ValueError("no password")), "no password"),
                               (lambda n: {"type": "file"}, "supported on")):
            op = StoredProcedureOp("sp1", {"connection": "c", "procedure": "p"}, {"params": {}, "connections": resolver})
            with self.assertRaises(SpecError) as cm:
                op.out_fields(["A"])
            self.assertTrue(any(text in m for m in cm.exception.messages), cm.exception.messages)

    def test_names(self):
        self.has({"procedure": ""}, "select or type the Procedure Name")
        self.has({"procedure": "p; DROP"}, "is not a plain name")
        self.has({"procedure": "my proc"}, "quoted or special names are not supported")
        self.has({"schema": "bad-schema"}, "Schema 'bad-schema' is not a plain name")

    def test_a_schema_qualified_procedure_name(self):
        op, _ = make({**BASE, "procedure": "other.proc", "schema": ""})
        self.assertEqual((op.schema, op.proc, op.routine.qualified), ("other", "proc", "other.proc"))
        op, _ = make({**BASE, "procedure": "SCH.proc", "schema": "sch"})
        self.assertEqual(op.routine.qualified, "SCH.proc", "the same schema in both places is fine (compared ignoring case)")
        self.has({**BASE, "procedure": "a.proc", "schema": "b"}, "names the schema 'a' but the Schema setting is 'b'")
        self.has({**BASE, "procedure": "a.b.c"}, "is not a plain name")
        self.has({**BASE, "procedure": ".proc"}, "is not a plain name")
        self.has({**BASE, "procedure": "a. b"}, "is not a plain name")

    def test_choices(self):
        for key, bad, label in (("transaction", "x", "Transaction Handling"), ("on_error", "x", "Error Handling"), ("parameter_logging", "x", "Parameter Logging"), ("execution_mode", "x", "Procedure Execution Mode"),
                                ("binding_mode", "x", "Parameter Binding Mode"), ("metadata_check", "x", "Metadata Check"), ("preview_execution", "x", "Data Preview Execution"),
                                ("result_handling", "x", "Result Set Processing"), ("empty_result", "x", "Empty Result Set"), ("routine_type", "x", "Routine Type")):
            self.has({**BASE, key: bad}, f"{label} 'x' is not supported")

    def test_numbers(self):
        self.has({**BASE, "timeout_seconds": 0}, "Execution Timeout must be a whole number of seconds from 1 to 3600")
        self.has({**BASE, "timeout_seconds": "x"}, "Execution Timeout")
        self.has({**BASE, "retries": 9}, "Retries must be a whole number from 0 to 5")
        self.has({**BASE, "retry_delay_seconds": 99}, "Retry Delay must be a whole number of seconds from 0 to 60")
        self.has({**BASE, "result_set_index": 0}, "Result Set Number must be a whole number from 1")
        self.assertEqual(problems({**BASE, "timeout_seconds": 3600, "retries": 5, "retry_delay_seconds": 0}), [])

    def test_dialect_specific_rules(self):
        self.has({**BASE, "result_set_index": 2}, "PostgreSQL returns at most one result set")
        self.has({**BASE, "routine_type": "function", "execution_mode": "call"}, "a PostgreSQL function is called with SELECT")
        self.has({**BASE, "execution_mode": "select"}, "a PostgreSQL procedure is called with CALL")
        self.has({**BASE, "binding_mode": "name"}, "can only bind parameters by position", dialect="mysql")
        self.assertEqual(problems({**BASE, "binding_mode": "name"}), [])
        self.assertEqual(problems({**BASE, "result_set_index": 2}, dialect="mysql"), [])

    def test_retries_need_an_undoable_call(self):
        self.has({**BASE, "transaction": "autocommit", "retries": 1}, "Retries need a call that can be undone")

    def test_parameter_rows(self):
        self.has({"parameters": [P("a"), P("A")]}, "is listed twice")
        self.has({"parameters": [P("bad name")]}, "the parameter name must be a plain name")
        self.has({"parameters": [P("a", "sideways")]}, "direction 'sideways' is not valid")
        self.has({"parameters": [P("a", dt="integer); drop")]}, "is not a plain type name")
        self.has({"parameters": [P("a", dt="")]}, "needs a data type")
        self.has({"parameters": ["x"]}, "is not a valid parameter row")
        self.has({"parameters": [P("r", "return")]}, "a procedure has no RETURN value")
        self.has({"routine_type": "function", "parameters": [P("r", "return"), P("r2", "return")]}, "only one RETURN value")
        self.has({"parameters": "x"}, "Procedure Parameters must be a list")
        self.assertEqual(problems({"routine_type": "function", "parameters": [P("r", "return")]}), [])

    def test_input_mappings(self):
        self.has({"parameters": [P("a", source="field", value="NOPE")]}, "the input mapping 'NOPE' is not an incoming field")
        self.has({"parameters": [P("a", source="banana", value="x")]}, "input mapping 'banana' is not valid")
        self.has({"parameters": [P("a", source="constant", value="abc")]}, "the constant cannot be converted to integer")
        self.has({"parameters": [P("a", source="expression", value="UPPER(")]}, "expression:")
        self.has({"parameters": [P("a", source="expression", value="NOPE + 1")]}, "unknown field(s) NOPE")
        self.has({"parameters": [P("a", source="expression", value="$missing")]}, "undeclared parameter(s) $missing")
        self.has({"parameters": [P("a", default_value="abc")]}, "the default value cannot be converted to integer")
        self.has({"parameters": [P("a", nullable=False)]}, "required parameter 'a' has no input mapping, no default value and is not nullable")
        self.assertEqual(problems({"parameters": [P("a", nullable=False, default_value="5")]}), [])
        self.assertEqual(problems({"parameters": [P("a", nullable=False, has_default=True)]}), [])
        self.assertEqual(problems({"parameters": [P("a", source="expression", value="ID * 2"), P("b", source="constant", value="7")]}), [])

    def test_output_names(self):
        self.has({"parameters": [P("o", "out", output_field="ID")]}, "has the same name as another field")
        self.has({"parameters": [P("o", "out", output_field="1x")]}, "the output field name '1x' is not valid")
        self.has({"parameters": [P("o1", "out", output_field="X"), P("o2", "out", output_field="x")]}, "has the same name as another field")
        op, names = make({"parameters": [P("o", "out", "text")]})
        self.assertEqual(names, ["ID", "NAME", "o"], "the output field defaults to the parameter name")

    def test_result_columns(self):
        cols = [{"name": "A", "type": "integer", "output_field": "RS_A"}, {"name": "B", "type": "string", "output_field": "RS_B"}]
        op, names = make({**BASE, "result_handling": "rows", "result_columns": cols})
        self.assertEqual(names, ["ID", "NAME", "OUT_O", "RS_A", "RS_B"])
        self.assertEqual(op.out_type_map, {"OUT_O": "string", "RS_A": "integer", "RS_B": "string"})
        self.has({**BASE, "result_handling": "rows"}, "no result columns are defined")
        self.has({**BASE, "result_handling": "rows", "result_columns": [{"name": "ID"}]}, "result column 'ID': the output field 'ID' has the same name")
        self.has({**BASE, "result_handling": "rows", "result_columns": [{"name": "A"}, {"name": "a"}]}, "is listed twice")
        self.has({**BASE, "result_handling": "rows", "result_columns": [{"name": "A b"}]}, "the name is not valid")
        self.has({**BASE, "result_handling": "rows", "result_columns": [{"name": "A", "type": "blob"}]}, "datatype 'blob' is not valid")
        self.has({**BASE, "result_handling": "rows", "result_columns": "x"}, "Result Columns must be a list")
        self.assertEqual(problems({**BASE, "result_columns": [{"name": "ID"}]}), [], "result columns are ignored while result processing is off")

    def test_every_message_has_the_node_id_and_all_are_listed_together(self):
        msgs = problems({"procedure": "", "timeout_seconds": 0, "transaction": "x"})
        self.assertEqual(len(msgs), 3)
        self.assertTrue(all(m.startswith("[sp1] ") for m in msgs))

    def test_registered(self):
        self.assertIs(ALL_OPS["stored_procedure"], StoredProcedureOp)


class Operator(WithFake):
    def test_values_are_taken_converted_and_bound(self):
        cfg = {"parameters": [P("a", source="field", value="ID"), P("b", dt="text", source="expression", value="UPPER(NAME)"), P("c", dt="numeric", source="constant", value="2.5"),
                              P("d", default_value="7"), P("e", dt="text", source="field", value="NAME", default_value="dflt"), P("o", "out", "text", output_field="OUT_O")]}
        op = self.op(cfg, [X.CallResult({"o": "res"}, [])])
        res = op.process([{"ID": "5", "NAME": "ann"}, {"ID": 6, "NAME": None}])
        sess = FakeSession.instances[0]
        calls = [x[1] for x in sess.log if isinstance(x, tuple)]
        self.assertEqual(calls[0], {"a": 5, "b": "ANN", "c": Decimal("2.5"), "d": 7, "e": "ann"})
        self.assertEqual(calls[1], {"a": 6, "b": None, "c": Decimal("2.5"), "d": 7, "e": "dflt"}, "NULL expression result stays NULL; a NULL field takes the default")
        self.assertEqual([r["OUT_O"] for r in res.rows], ["res", "res"])
        self.assertEqual(res.rows[0]["NAME"], "ann")

    def test_database_default_marker_for_unmapped_parameters_with_a_default(self):
        op = self.op({"parameters": [P("a", has_default=True), P("b", source="field", value="ID")]})
        op.process(self.rows(1))
        self.assertIs([x[1] for x in FakeSession.instances[0].log if isinstance(x, tuple)][0]["a"], X.DB_DEFAULT)

    def test_out_values_are_converted_to_the_declared_type(self):
        op = self.op({"parameters": [P("n", "out", "numeric", output_field="N"), P("i", "out", "integer", output_field="I"), P("t", "out", "text", output_field="T")]},
                     [X.CallResult({"n": "12.50", "i": "7", "t": 5}, [])])
        r = op.process(self.rows(1)).rows[0]
        self.assertEqual((r["N"], r["I"], r["T"]), (Decimal("12.50"), 7, "5"))

    def test_unconvertible_out_value_is_a_result_error(self):
        op = self.op({"on_error": "reject", "parameters": [P("i", "out", "integer", output_field="I")]}, [X.CallResult({"i": "abc"}, [])])
        res = op.process(self.rows(1))                    # the OUT value does not fit its declared type: a result error, the record is rejected
        self.assertEqual((res.rows, res.rejected[0][1]), ([], "SP_ERROR_RESULT"))

    def test_parameter_errors_reject_or_stop(self):
        cfg = {"parameters": [P("a", source="field", value="NAME")]}
        op = self.op({**cfg, "on_error": "reject"})
        res = op.process(self.rows(2))
        self.assertEqual(len(res.rows), 0)
        self.assertEqual([c for _r, c, _m in res.rejected], ["SP_PARAMETER_ERROR"] * 2)
        self.assertNotIn("n1", res.rejected[0][2], "the value is not echoed")
        self.assertEqual(op.details["calls"], 0)
        op = self.op({**cfg, "on_error": "fail"})
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(1))
        self.assertIn("[sp1] s.p", str(cm.exception))

    def test_required_parameter_without_a_value(self):
        op = self.op({"on_error": "reject", "parameters": [P("a", source="field", value="ID", nullable=False)]})
        res = op.process([{"ID": 1, "NAME": "x"}, {"ID": None, "NAME": "y"}])
        self.assertEqual(len(res.rows), 1)
        self.assertEqual(len(res.rejected), 1)
        self.assertIn("parameter a is required (not nullable)", res.rejected[0][2])

    def test_database_errors_reject_the_record_and_continue(self):
        script = [SpExecutionError("execution", "bad"), X.CallResult({"o": "ok"}, []), SpExecutionError("parameter", "range")]
        op = self.op({**INP, "on_error": "reject"}, script)
        res = op.process(self.rows(3))
        self.assertEqual([r["OUT_O"] for r in res.rows], ["ok"])
        self.assertEqual([c for _r, c, _m in res.rejected], ["SP_ERROR_EXECUTION", "SP_ERROR_PARAMETER"])
        d = op.details
        self.assertEqual((d["calls"], d["succeeded"], d["failed"]), (3, 1, 2))
        self.assertTrue(op.balanced({"rows_in": 3, "rows_out": 1, "rejected": 2, "filtered": 0}))

    def test_database_errors_stop_the_run_when_asked(self):
        op = self.op({**INP, "on_error": "fail"}, [SpExecutionError("execution", "boom")])
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(2))
        self.assertEqual(cm.exception.category, "execution")
        self.assertIn("boom", str(cm.exception))
        self.assertEqual(op.details["status"], "failed")

    def test_structural_errors_always_stop_the_run(self):
        for cat in FATAL_CATS:
            op = self.op({**INP, "on_error": "reject"}, [SpExecutionError(cat, "structural")])
            with self.assertRaises(SpExecutionError, msg=cat):
                op.process(self.rows(3))

    def test_deadlocks_are_retried(self):
        script = [SpExecutionError("deadlock", "d"), SpExecutionError("deadlock", "d"), X.CallResult({"o": "ok"}, [])]
        op = self.op({**INP, "retries": 2, "retry_delay_seconds": 0}, script)
        res = op.process(self.rows(1))
        self.assertEqual(res.rows[0]["OUT_O"], "ok")
        self.assertEqual(op.details["retried"], 2)
        self.assertEqual(len([x for x in FakeSession.instances[0].log if isinstance(x, tuple)]), 3)

    def test_retries_are_limited(self):
        op = self.op({**INP, "retries": 1, "retry_delay_seconds": 0, "on_error": "fail"}, [SpExecutionError("deadlock", "d")])
        with self.assertRaises(SpExecutionError):
            op.process(self.rows(1))
        self.assertEqual(len([x for x in FakeSession.instances[0].log if isinstance(x, tuple)]), 2)

    def test_other_errors_are_not_retried(self):
        op = self.op({**INP, "retries": 3, "retry_delay_seconds": 0, "on_error": "reject"}, [SpExecutionError("execution", "e")])
        op.process(self.rows(1))
        self.assertEqual(len([x for x in FakeSession.instances[0].log if isinstance(x, tuple)]), 1)

    def test_a_lost_connection_is_reopened_only_where_nothing_uncommitted_is_lost(self):
        script = [SpExecutionError("connection", "lost"), X.CallResult({"o": "ok"}, [])]
        op = self.op({**INP, "retries": 1, "retry_delay_seconds": 0, "transaction": "commit_each_call"}, script)
        res = op.process(self.rows(1))
        self.assertEqual(res.rows[0]["OUT_O"], "ok")
        self.assertIn("reopen", FakeSession.instances[0].log)
        op = self.op({**INP, "retries": 1, "retry_delay_seconds": 0, "transaction": "commit_at_end"}, [SpExecutionError("connection", "lost")])
        with self.assertRaises(SpExecutionError):
            op.process(self.rows(1))
        self.assertNotIn("reopen", FakeSession.instances[-1].log)

    def test_commit_each_call(self):
        op = self.op({**INP, "transaction": "commit_each_call"})
        op.process(self.rows(3))
        log = FakeSession.instances[0].log
        self.assertEqual(log.count("commit"), 3)
        op.finish_run(True)
        op.cleanup()
        self.assertEqual(op.details["outcome"], "committed_per_call")
        self.assertTrue(FakeSession.instances[0].closed)

    def test_commit_at_end_commits_only_when_the_run_succeeds(self):
        op = self.op({**INP, "transaction": "commit_at_end"})
        op.process(self.rows(3))
        self.assertEqual(FakeSession.instances[0].log.count("commit"), 0)
        op.finish_run(True)
        self.assertEqual(FakeSession.instances[0].log.count("commit"), 1)
        self.assertEqual(op.details["outcome"], "committed")
        op2 = self.op({**INP, "transaction": "commit_at_end"})
        op2.process(self.rows(2))
        op2.finish_run(False)
        self.assertEqual(FakeSession.instances[-1].log.count("commit"), 0)
        self.assertEqual(op2.details["outcome"], "rolled_back")

    def test_rollback_at_end_never_commits(self):
        op = self.op({**INP, "transaction": "rollback_at_end"})
        op.process(self.rows(2))
        op.finish_run(True)
        log = FakeSession.instances[0].log
        self.assertEqual(log.count("commit"), 0)
        self.assertGreaterEqual(log.count("rollback"), 1)
        self.assertEqual(op.details["outcome"], "rolled_back")

    def test_autocommit_issues_no_commit_or_rollback(self):
        op = self.op({**INP, "transaction": "autocommit"})
        op.process(self.rows(2))
        op.finish_run(True)
        self.assertEqual(FakeSession.instances[0].args[3], True)
        self.assertEqual(op.details["outcome"], "autocommit")

    def test_a_failed_commit_at_end_is_reported(self):
        op = self.op({**INP, "transaction": "commit_at_end"})
        op.process(self.rows(1))
        FakeSession.instances[0].commit = lambda: (_ for _ in ()).throw(RuntimeError("disk"))
        with self.assertRaises(SpExecutionError) as cm:
            op.finish_run(True)
        self.assertIn("could not be committed", str(cm.exception))
        self.assertEqual(op.details["outcome"], "commit_failed")

    def test_cleanup_rolls_back_when_finish_run_was_not_reached_and_always_closes(self):
        op = self.op({**INP, "transaction": "commit_at_end"})
        op.process(self.rows(1))
        op.cleanup()
        sess = FakeSession.instances[0]
        self.assertIn("rollback", sess.log)
        self.assertTrue(sess.closed)
        self.assertEqual(op.details["outcome"], "rolled_back")
        op.cleanup()                                        # twice is harmless

    def test_the_session_is_closed_after_a_failure(self):
        op = self.op({**INP, "on_error": "fail"}, [SpExecutionError("execution", "boom")])
        with self.assertRaises(SpExecutionError):
            op.process(self.rows(1))
        op.finish_run(False)
        op.cleanup()
        self.assertTrue(FakeSession.instances[0].closed)

    def test_no_records_no_connection(self):
        op = self.op(INP)
        op.process([])
        op.finish_run(True)
        op.cleanup()
        self.assertEqual(FakeSession.instances, [])
        self.assertEqual(op.details["calls"], 0)
        self.assertEqual(op.details["outcome"], "not_started")

    def test_timeout_is_given_to_the_session(self):
        op = self.op({**INP, "timeout_seconds": 7})
        op.process(self.rows(1))
        self.assertEqual(FakeSession.instances[0].args[2], 7)

    def test_connect_failure_is_a_clear_error(self):
        def boom(*a, **k):
            raise RuntimeError("no route")
        op = self.op(INP)
        X.Session = type("S", (), {"__init__": lambda s, *a, **k: None, "open": boom})
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(1))
        self.assertEqual(cm.exception.category, "connection")
        self.assertIn("cannot connect", str(cm.exception))
        self.assertNotIn("SECRET-PW", str(cm.exception))


FATAL_CATS = ("object", "permission", "connection")


class Results(WithFake):
    COLS = [{"name": "A", "type": "integer", "output_field": "RS_A"}, {"name": "B", "type": "string", "output_field": "RS_B"}]
    CFG = {"parameters": [P("o", "out", "text", output_field="OUT_O")], "result_handling": "rows", "result_columns": COLS}

    @staticmethod
    def rs(rows, names=("A", "B")):
        return X.CallResult({"o": "x"}, [([(n, "string") for n in names], rows)])

    def test_one_output_record_per_result_row(self):
        op = self.op(self.CFG, [self.rs([(1, "p"), (2, "q"), (3, "r")])])
        res = op.process(self.rows(2))
        self.assertEqual(len(res.rows), 6)
        self.assertEqual([(r["ID"], r["RS_A"], r["RS_B"], r["OUT_O"]) for r in res.rows][:4], [(1, 1, "p", "x"), (1, 2, "q", "x"), (1, 3, "r", "x"), (2, 1, "p", "x")])
        self.assertEqual(op.details["result_rows"], 6)
        self.assertTrue(op.balanced({"rows_in": 2, "rows_out": 6, "rejected": 0, "filtered": 0}))

    def test_empty_result_keep_and_drop(self):
        op = self.op({**self.CFG, "empty_result": "keep"}, [self.rs([])])
        res = op.process(self.rows(2))
        self.assertEqual([(r["RS_A"], r["RS_B"], r["OUT_O"]) for r in res.rows], [(None, None, "x")] * 2)
        op = self.op({**self.CFG, "empty_result": "drop"}, [self.rs([])])
        res = op.process(self.rows(2))
        self.assertEqual((res.rows, res.filtered), ([], 2))
        self.assertTrue(op.balanced({"rows_in": 2, "rows_out": 0, "rejected": 0, "filtered": 2}))

    def test_a_missing_result_set_is_an_empty_one(self):
        op = self.op(self.CFG, [X.CallResult({"o": "x"}, [])])
        self.assertEqual(len(op.process(self.rows(1)).rows), 1)

    def test_columns_are_matched_by_name_not_position(self):
        op = self.op(self.CFG, [self.rs([("q", 9)], names=("b", "a"))])
        r = op.process(self.rows(1)).rows[0]
        self.assertEqual((r["RS_A"], r["RS_B"]), (9, "q"))

    def test_unexpected_structure_is_a_clear_error(self):
        op = self.op({**self.CFG, "on_error": "reject"}, [self.rs([(1, 2)], names=("A", "OTHER"))])
        res = op.process(self.rows(1))
        self.assertEqual(res.rows, [])
        self.assertEqual(res.rejected[0][1], "SP_ERROR_RESULT")
        self.assertIn("has the columns [A, OTHER]", res.rejected[0][2])
        self.assertIn("missing B", res.rejected[0][2])

    def test_the_chosen_result_set_is_read(self):
        two = X.CallResult({}, [([("X", "string")], [(1,)]), ([("A", "integer"), ("B", "string")], [(7, "z")])])
        op = self.op({**self.CFG, "result_set_index": 2}, [two], dialect="mysql")
        self.assertEqual(op.process(self.rows(1)).rows[0]["RS_A"], 7)
        self.assertEqual(op.details["result_sets_returned"], 2)

    def test_extra_columns_are_ignored(self):
        op = self.op(self.CFG, [self.rs([(1, "p", "extra")], names=("A", "B", "C"))])
        self.assertEqual(op.process(self.rows(1)).rows[0]["RS_A"], 1)

    def test_result_values_are_typed(self):
        op = self.op(self.CFG, [self.rs([("5", "p")])])
        self.assertEqual(op.process(self.rows(1)).rows[0]["RS_A"], 5)


class Logging(WithFake):
    def logs(self, cfg, rows=1, script=None):
        op = self.op(cfg, script)
        with self.assertLogs("dataflowx.storedproc", level="DEBUG") as cm:
            try:
                op.process(self.rows(rows))
            except SpExecutionError:
                pass
            op.finish_run(True)
            op.cleanup()
        return op, "\n".join(cm.output)

    def test_no_parameter_information_by_default(self):
        op, text = self.logs({"parameters": [P("a", source="field", value="NAME", dt="text"), P("o", "out", "text")]})
        self.assertNotIn("n1", text)
        self.assertEqual(op.details.get("diagnostics"), None)
        self.assertIn("node=sp1", text)
        self.assertIn("mapping=m_test", text)
        self.assertIn("procedure=s.p", text)
        self.assertNotIn("SECRET-PW", text)

    def test_metadata_level_shows_no_values(self):
        op, text = self.logs({"parameter_logging": "metadata", "parameters": [P("a", source="field", value="NAME", dt="text"), P("o", "out", "text")]})
        self.assertIn("a:IN:text=set", text)
        self.assertNotIn("n1", text)
        self.assertEqual(op.details["diagnostics"], ["a:IN:text=set, o:OUT"])

    def test_values_level_shows_short_values_but_never_sensitive_ones(self):
        op, text = self.logs({"parameter_logging": "values", "parameters": [P("a", source="field", value="NAME", dt="text"), P("password", source="constant", value="hunter2", dt="text"),
                                                                          P("tok", source="constant", value="abc", dt="text", sensitive=True)]})
        self.assertIn("a=n1", text)
        self.assertNotIn("hunter2", text + str(op.details))
        self.assertNotIn("tok=abc", text)
        self.assertIn("password=***", text)

    def test_failures_are_logged_with_context_and_without_secrets(self):
        op, text = self.logs({**INP, "on_error": "fail"}, script=[SpExecutionError("execution", "the procedure failed: something")])
        self.assertIn("status=failed", text)
        self.assertIn("category=execution", text)
        self.assertIn("total_ms=", text)
        self.assertNotIn("SECRET-PW", text)

    def test_run_summary_has_duration_and_outcome(self):
        op, text = self.logs(INP, rows=2)
        self.assertIn("calls=2", text)
        self.assertIn("total_ms=", text)
        self.assertIn("outcome=committed_per_call", text)
        self.assertEqual(op.details["calls"], 2)
        self.assertIn("duration_ms", op.details)


class Preview(WithFake):
    def test_preview_runs_in_a_rolled_back_transaction_whatever_the_setting(self):
        op, _ = make({"metadata_check": "off", **INP, "transaction": "commit_each_call"}, preview=True)
        FakeSession.script_default = [X.CallResult({"o": "v"}, [])]
        res = op.process([{"ID": 1, "NAME": "a"}])
        sess = FakeSession.instances[0]
        self.assertEqual(sess.log.count("commit"), 0)
        self.assertEqual(res.rows[0]["OUT_O"], "v")
        op.finish_run(True)
        op.cleanup()
        self.assertIn("rollback", sess.log)
        self.assertTrue(op.details["preview"])

    def test_preview_can_skip_the_call(self):
        op, _ = make({"metadata_check": "off", **INP, "preview_execution": "skip"}, preview=True)
        res = op.process([{"ID": 1, "NAME": "a"}])
        self.assertEqual(FakeSession.instances, [])
        self.assertIsNone(res.rows[0]["OUT_O"])
        self.assertTrue(any("did not call the procedure" in w for w in op.warnings))

    def test_a_procedure_that_manages_its_transactions_is_not_run_in_preview(self):
        op, _ = make({"metadata_check": "off", **INP, "transaction": "autocommit"}, preview=True)
        op.process([{"ID": 1, "NAME": "a"}])
        self.assertEqual(FakeSession.instances, [])
        self.assertTrue(any("cannot be rolled back" in w for w in op.warnings))


class MetadataCheck(WithFake):
    def meta(self, params, rtype="procedure"):
        return {"routine_type": rtype, "parameters": params, "result_columns": [], "result_sets_known": True, "returns": "none", "notes": [], "schema": "s", "name": "p", "signature": ""}

    def setUp(self):
        super().setUp()
        self.db = [P("a"), P("o", "out", "text")]

    def op_with(self, db_params, check, cfg=INP, rtype="procedure"):
        X.describe = lambda *a, **k: self.meta(db_params, rtype)
        op = self.op({**cfg, "metadata_check": check})
        FakeSession.script_default = [X.CallResult({"o": "v"}, [])]
        return op

    def test_matching_metadata_passes(self):
        op = self.op_with(self.db, "fail")
        self.assertEqual(len(op.process(self.rows(1)).rows), 1)
        self.assertEqual(op.warnings, [])

    def test_a_missing_procedure_is_found_before_any_call(self):
        def gone(*a, **k):
            raise ValueError("procedure or function s.p was not found (or this user cannot see it)")
        X.describe = gone
        op = self.op({**INP, "metadata_check": "fail"})
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(1))
        self.assertEqual(cm.exception.category, "object")
        self.assertIn("was not found", str(cm.exception))
        self.assertEqual(FakeSession.instances, [], "no connection for calls was opened")

    def test_drift_fails_by_default(self):
        op = self.op_with([P("a"), P("o", "inout", "text")], "fail")
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(1))
        self.assertIn("parameter 'o' is INOUT in the database but OUT in the mapping", str(cm.exception))
        self.assertIn("Refresh the procedure metadata", str(cm.exception))

    def test_parameter_count_drift(self):
        op = self.op_with([P("a"), P("o", "out", "text"), P("extra")], "fail")
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(1))
        self.assertIn("the database routine has 3 parameter(s), the mapping has 2", str(cm.exception))

    def test_drift_can_be_a_warning(self):
        op = self.op_with([P("a"), P("o", "inout", "text")], "warn")
        self.assertEqual(len(op.process(self.rows(1)).rows), 1)
        self.assertTrue(any("no longer match the database" in w for w in op.warnings))

    def test_routine_type_drift(self):
        op = self.op_with(self.db, "fail", rtype="function")
        with self.assertRaises(SpExecutionError) as cm:
            op.process(self.rows(1))
        self.assertIn("the database routine is a function but the mapping calls a procedure", str(cm.exception))

    def test_check_off_does_not_read_metadata(self):
        X.describe = lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not be called"))
        op = self.op({**INP, "metadata_check": "off"})
        op.process(self.rows(1))

    def test_names_are_compared_ignoring_case(self):
        op = self.op_with([P("A"), P("O", "out", "text")], "fail")
        op.process(self.rows(1))

    def test_designer_meta_reports_without_raising(self):
        op, _ = make(INP)
        X.describe = lambda *a, **k: self.meta(self.db)
        m = op.designer_meta()
        self.assertEqual((m["connected"], m["exists"], m["drift"]), (True, True, []))
        X.describe = lambda *a, **k: self.meta([P("a")])
        self.assertEqual(len(op.designer_meta()["drift"]), 1)
        X.describe = lambda *a, **k: (_ for _ in ()).throw(ValueError("not found"))
        m = op.designer_meta()
        self.assertEqual((m["exists"], m["error"]), (False, "not found"))
        X.describe = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
        m = op.designer_meta()
        self.assertEqual(m["connected"], False)


class Metrics(WithFake):
    def test_balanced_and_details(self):
        op = self.op(INP)
        res = op.process(self.rows(4))
        self.assertEqual(len(res.rows), 4)
        self.assertTrue(op.balanced({"rows_in": 4, "rows_out": 4, "rejected": 0, "filtered": 0}))
        self.assertFalse(op.balanced({"rows_in": 4, "rows_out": 3, "rejected": 0, "filtered": 0}))
        d = op.details
        self.assertEqual((d["procedure"], d["dialect"], d["routine_type"], d["calls"], d["succeeded"], d["failed"]), ("s.p", "postgres", "procedure", 4, 4, 0))

    def test_incoming_records_are_not_modified(self):
        op = self.op(INP)
        data = self.rows(2)
        op.process(data)
        self.assertEqual(data, self.rows(2))


if __name__ == "__main__":
    unittest.main()
