"""M31 SQL Transformation: engine tests (no web framework, no database server).

Sections follow the milestone brief: A transformation, B SQL execution, C parameters, D error handling, E integration.
The managed (SQLite) engine is exercised for real. The PostgreSQL and MySQL sessions run against fake drivers that record every
statement, so what is checked there is the statements and arguments that WOULD be sent (read-only session, bound values, staging
DDL, cleanup, error classes) - not a live server.
"""
import json
import os
import sys
import time
import types
from datetime import date
from unittest import mock

from engine import preview as pv
from engine import sql_exec as sx
from engine.analysis import analyze_spec
from engine.connectors import mysql as my
from engine.connectors import postgres as pg
from engine.lineage import trace_column
from engine.ops import SpecError
from engine.ops_sql import SqlTransformOp
from engine.runner import run_spec
from engine.spec import ALL_OPS, build_plan
from tests.m12_util import Base, link, node, src, tgt

CUSTOMERS = ("CUSTOMER_ID,FIRST_NAME,LAST_NAME,CITY,SALARY\n101,John,Smith,London,50000\n102,David,Brown,New York,60000\n103,Sarah,Wilson,London,70000\n"
             "104,Michael,Taylor,Singapore,80000\n105,Emma,Thomas,London,55000\n")
TYPES = {"CUSTOMER_ID": "integer", "SALARY": "decimal"}
EXAMPLE_SQL = """SELECT CUSTOMER_ID, UPPER(FIRST_NAME) AS FIRST_NAME, UPPER(LAST_NAME) AS LAST_NAME, CITY, SALARY,
       ROUND(SALARY * 1.10, 2) AS REVISED_SALARY,
       CASE WHEN SALARY >= 70000 THEN 'HIGH' WHEN SALARY >= 55000 THEN 'MEDIUM' ELSE 'LOW' END AS SALARY_CATEGORY
FROM INPUT WHERE SALARY >= 50000;"""


def sql_node(nid="q", sql="SELECT * FROM INPUT", **cfg):
    return node(nid, "sql_transform", **{"execution_mode": "managed", "sql": sql, **cfg})


class SqlBase(Base):
    def go(self, sql="SELECT * FROM INPUT", csv=CUSTOMERS, types_=TYPES, extra=None, edges=None, **cfg):
        self.files(**{"c.csv": csv})
        nodes = [src("s", "c.csv", types_), sql_node(sql=sql, **cfg), tgt("t")] + (extra or [])
        return self.run_it(nodes, edges or [link("s", "q"), link("q", "t")])

    def rows(self, sql, **kw):
        res = self.go(sql, **kw)
        self.ok(res)
        return self.read()

    def bad(self, sql="SELECT * FROM INPUT", **kw):
        res = self.go(sql, **kw)
        self.assertEqual(res["status"], "failed", res)
        return " | ".join(res.get("validation_errors") or [res.get("error") or ""])

    def spec(self, sql="SELECT * FROM INPUT", **cfg):
        self.files(**{"c.csv": CUSTOMERS})
        return {"spec_version": "1.0", "nodes": [src("s", "c.csv", TYPES), sql_node(sql=sql, **cfg), tgt("t")], "edges": [link("s", "q"), link("q", "t")]}

    def analyze(self, sql="SELECT * FROM INPUT", spec=None, **kw):
        return analyze_spec(spec or self.spec(sql, **kw), str(self.tmp))


# ---------------------------------------------------------------------------------------------------- A. the transformation itself
class A_Transformation(SqlBase):
    def test_it_is_registered_as_a_blocking_operator_with_one_input_and_one_output(self):
        cls = ALL_OPS["sql_transform"]
        self.assertIs(cls, SqlTransformOp)
        self.assertEqual((cls.kind, cls.shape, cls.input_ports, cls.output_ports, cls.is_target), ("sql_transform", "blocking", {"in": 1}, ("out",), False))

    def test_output_ports_are_the_columns_the_sql_returns_in_the_sql_order(self):
        a = self.analyze(EXAMPLE_SQL)
        self.assertTrue(a["valid"], a["errors"])
        self.assertEqual(a["fields"]["q"], ["CUSTOMER_ID", "FIRST_NAME", "LAST_NAME", "CITY", "SALARY", "REVISED_SALARY", "SALARY_CATEGORY"])

    def test_input_ports_are_the_incoming_columns(self):
        meta = self.analyze(EXAMPLE_SQL)["meta"]["q"]
        self.assertEqual([c["name"] for c in meta["input_columns"]], ["CUSTOMER_ID", "FIRST_NAME", "LAST_NAME", "CITY", "SALARY"])
        self.assertEqual(meta["input_columns"][0]["type"], "integer")

    def test_metadata_for_the_designer(self):
        meta = self.analyze(EXAMPLE_SQL)["meta"]["q"]
        self.assertEqual((meta["execution_mode"], meta["dialect"], meta["input_handling"], meta["input_table"], meta["statement"]), ("managed", "sqlite", "staged", "INPUT", "SELECT"))
        self.assertTrue(meta["limitations"])
        self.assertEqual(len(meta["output_columns"]), 7)

    def test_a_node_without_input_is_reported(self):
        spec = self.spec()
        spec["edges"] = [link("q", "t")]
        self.assertIn("has no input connected", " ".join(analyze_spec(spec, str(self.tmp))["errors"]))

    def test_a_second_input_link_is_refused(self):
        spec = self.spec()
        spec["nodes"].insert(1, src("s2", "c.csv", TYPES))
        spec["edges"].append(link("s2", "q"))
        self.assertIn("accepts 1 link", " ".join(analyze_spec(spec, str(self.tmp))["errors"]))

    def test_an_unlinked_output_is_a_dangling_branch(self):
        spec = self.spec()
        spec["edges"] = [link("s", "q")]
        self.assertIn("downstream", " ".join(analyze_spec(spec, str(self.tmp))["errors"]))

    def test_serialization_round_trip_gives_the_same_result(self):
        spec = self.spec(EXAMPLE_SQL, parameters=[], output_columns=[], description="d")
        again = json.loads(json.dumps(spec))
        self.assertEqual(again, spec)
        self.assertEqual(self.analyze(spec=again)["fields"], self.analyze(spec=spec)["fields"])
        self.ok(run_spec(again, None, str(self.tmp)))

    def test_save_and_reload_keeps_settings_and_connectivity(self):
        spec = self.spec(EXAMPLE_SQL, input_table="DATA", parameters=[{"name": "m", "type": "integer", "value": "1"}], timeout_seconds=5)
        spec["nodes"][1]["config"]["sql"] = EXAMPLE_SQL.replace("INPUT", "DATA") + "\n-- :m"
        path = self.tmp / "m.json"
        path.write_text(json.dumps(spec))
        loaded = json.loads(path.read_text())
        self.assertEqual(loaded["nodes"][1]["config"]["input_table"], "DATA")
        self.assertEqual(loaded["edges"], [link("s", "q"), link("q", "t")])
        a = analyze_spec(loaded, str(self.tmp))
        self.assertTrue(a["valid"], a["errors"])

    def test_it_is_a_normal_node_in_the_plan(self):
        plan = build_plan(self.spec(EXAMPLE_SQL), str(self.tmp))
        self.assertEqual(plan.order, ["s", "q", "t"])
        self.assertEqual(plan.links["q"]["in"], [("s", "out")])
        self.assertEqual(plan.outputs["q"]["out"], ["t"])


# ---------------------------------------------------------------------------------------------------- B. SQL execution (managed engine)
class B_Execution(SqlBase):
    def test_basic_select(self):
        self.assertEqual(len(self.rows("SELECT * FROM INPUT")), 5)

    def test_select_with_where(self):
        self.assertEqual([r["CUSTOMER_ID"] for r in self.rows("SELECT CUSTOMER_ID FROM INPUT WHERE CITY = 'London' ORDER BY CUSTOMER_ID")], ["101", "103", "105"])

    def test_select_with_join(self):
        got = self.rows("SELECT a.CUSTOMER_ID AS A, b.CUSTOMER_ID AS B FROM INPUT a JOIN INPUT b ON a.CITY = b.CITY AND a.CUSTOMER_ID < b.CUSTOMER_ID ORDER BY 1, 2")
        self.assertEqual([(r["A"], r["B"]) for r in got], [("101", "103"), ("101", "105"), ("103", "105")])

    def test_select_with_group_by_and_aggregates(self):
        got = self.rows("SELECT CITY, COUNT(*) AS N, SUM(SALARY) AS TOTAL, MIN(SALARY) AS LO, MAX(SALARY) AS HI, AVG(SALARY) AS MEAN FROM INPUT GROUP BY CITY HAVING COUNT(*) > 1")
        self.assertEqual(got, [{"CITY": "London", "N": "3", "TOTAL": "175000", "LO": "50000", "HI": "70000", "MEAN": "58333.333333333336"}])

    def test_select_with_case(self):
        got = {r["CUSTOMER_ID"]: r["SALARY_CATEGORY"] for r in self.rows(EXAMPLE_SQL)}
        self.assertEqual(got, {"101": "LOW", "102": "MEDIUM", "103": "HIGH", "104": "HIGH", "105": "MEDIUM"})

    def test_select_with_subquery(self):
        got = self.rows("SELECT CUSTOMER_ID FROM INPUT WHERE SALARY > (SELECT AVG(SALARY) FROM INPUT) ORDER BY 1")
        self.assertEqual([r["CUSTOMER_ID"] for r in got], ["103", "104"])

    def test_select_with_cte(self):
        got = self.rows("WITH rich AS (SELECT * FROM INPUT WHERE SALARY >= 60000), n AS (SELECT COUNT(*) AS C FROM rich) SELECT r.CUSTOMER_ID, n.C FROM rich r, n ORDER BY 1")
        self.assertEqual([(r["CUSTOMER_ID"], r["C"]) for r in got], [("102", "3"), ("103", "3"), ("104", "3")])

    def test_recursive_cte(self):
        got = self.rows("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 4) SELECT i FROM n")
        self.assertEqual([r["i"] for r in got], ["1", "2", "3", "4"])

    def test_select_with_window_functions(self):
        got = self.rows("SELECT CUSTOMER_ID, ROW_NUMBER() OVER (PARTITION BY CITY ORDER BY SALARY DESC) AS RN, SUM(SALARY) OVER (PARTITION BY CITY) AS CITY_TOTAL FROM INPUT ORDER BY 1")
        self.assertEqual([(r["CUSTOMER_ID"], r["RN"], r["CITY_TOTAL"]) for r in got][:3], [("101", "3", "175000"), ("102", "1", "60000"), ("103", "1", "175000")])

    def test_calculated_columns_and_aliases(self):
        got = self.rows("SELECT SALARY * 2 AS DOUBLE_SALARY, FIRST_NAME || ' ' || LAST_NAME AS FULL_NAME, 'x' AS CONST FROM INPUT WHERE CUSTOMER_ID = 101")
        self.assertEqual(got, [{"DOUBLE_SALARY": "100000", "FULL_NAME": "John Smith", "CONST": "x"}])

    def test_the_example_from_the_brief(self):
        got = self.rows(EXAMPLE_SQL)
        self.assertEqual(list(got[0]), ["CUSTOMER_ID", "FIRST_NAME", "LAST_NAME", "CITY", "SALARY", "REVISED_SALARY", "SALARY_CATEGORY"])
        self.assertEqual(got[0]["FIRST_NAME"], "JOHN")
        self.assertEqual(got[3]["REVISED_SALARY"], "88000.0")

    def test_a_trailing_semicolon_and_comments_are_fine(self):
        self.assertEqual(len(self.rows("-- all of them\nSELECT * /* every column */ FROM INPUT;  ")), 5)

    def test_values_statement(self):
        self.assertEqual(len(self.rows("VALUES (1, 'a'), (2, 'b')")), 2)   # columns are column1, column2

    def test_an_empty_input_still_runs_the_sql(self):
        res = self.go("SELECT COUNT(*) AS N FROM INPUT", csv="CUSTOMER_ID,FIRST_NAME,LAST_NAME,CITY,SALARY\n")
        self.ok(res)
        self.assertEqual(self.read(), [{"N": "0"}])

    def test_the_result_can_have_more_or_fewer_rows_than_the_input_and_the_run_is_balanced(self):
        res = self.go("SELECT CITY FROM INPUT GROUP BY CITY")
        self.ok(res)
        self.assertEqual((res["nodes"]["q"]["rows_in"], res["nodes"]["q"]["rows_out"]), (5, 3))

    def test_special_characters_in_data_do_not_matter(self):
        csv = "CUSTOMER_ID,FIRST_NAME,LAST_NAME,CITY,SALARY\n1,\"O'Brien\",\"a;b\",\"x\"\"y\",1\n"
        self.assertEqual(self.rows("SELECT FIRST_NAME, LAST_NAME, CITY FROM INPUT", csv=csv), [{"FIRST_NAME": "O'Brien", "LAST_NAME": "a;b", "CITY": 'x"y'}])

    def test_a_custom_input_table_name(self):
        self.assertEqual(len(self.rows("SELECT * FROM customers_in", input_table="customers_in")), 5)

    def test_many_rows_stream_in_batches(self):
        big = "CUSTOMER_ID,FIRST_NAME,LAST_NAME,CITY,SALARY\n" + "".join(f"{i},a,b,c,{i}\n" for i in range(5000))
        res = self.go("SELECT CUSTOMER_ID, SALARY FROM INPUT WHERE CUSTOMER_ID % 2 = 0", csv=big)
        self.ok(res)
        self.assertEqual(res["nodes"]["q"]["rows_out"], 2500)
        self.assertEqual(res["nodes"]["q"]["details"]["input_rows"], 5000)

    def test_dates_and_booleans_come_back_typed_when_the_columns_are_saved_with_types(self):
        csv = "ID,D,FLAG\n1,2024-03-05,true\n"
        res = self.go("SELECT D, FLAG FROM INPUT", csv=csv, types_={"ID": "integer", "D": "date", "FLAG": "boolean"},
                      output_columns=[{"name": "D", "type": "date"}, {"name": "FLAG", "type": "boolean"}])
        self.ok(res)
        self.assertEqual(self.read(), [{"D": "2024-03-05", "FLAG": "true"}])
        self.assertEqual(sx.result_value("2024-03-05", "date"), date(2024, 3, 5))

    def test_statistics_are_reported(self):
        d = self.go(EXAMPLE_SQL)["nodes"]["q"]["details"]
        self.assertEqual((d["execution_mode"], d["dialect"], d["input_handling"], d["input_rows"], d["rows_returned"], d["statement"]), ("managed", "sqlite", "staged", 5, 5, "SELECT"))
        self.assertIn("duration_ms", d)
        self.assertNotIn("password", json.dumps(d))


# ---------------------------------------------------------------------------------------------------- C. parameters
class C_Parameters(SqlBase):
    P = [{"name": "min_salary", "type": "integer", "value": "60000"}]

    def test_a_valid_parameter_is_bound(self):
        self.assertEqual(len(self.rows("SELECT * FROM INPUT WHERE SALARY >= :min_salary", parameters=self.P)), 3)

    def test_a_missing_value_is_reported(self):
        msg = self.bad("SELECT * FROM INPUT WHERE SALARY >= :min_salary", parameters=[{"name": "min_salary", "type": "integer"}])
        self.assertIn("min_salary: no value", msg)

    def test_a_placeholder_without_a_declaration_is_reported(self):
        self.assertIn("uses :cutoff but no parameter cutoff is declared", self.bad("SELECT * FROM INPUT WHERE SALARY >= :cutoff"))

    def test_a_value_of_the_wrong_type_is_reported(self):
        msg = self.bad("SELECT * FROM INPUT WHERE SALARY >= :m", parameters=[{"name": "m", "type": "integer", "value": "abc"}])
        self.assertIn("parameter m: cannot convert 'abc' to integer", msg)

    def test_an_unknown_type_is_reported(self):
        self.assertIn("the type must be one of", self.bad("SELECT :m", parameters=[{"name": "m", "type": "money", "value": "1"}]))

    def test_a_duplicate_declaration_is_reported(self):
        self.assertIn("declared twice", self.bad("SELECT :m", parameters=[{"name": "m", "type": "string", "value": "1"}] * 2))

    def test_values_are_bound_never_pasted_into_the_text(self):
        evil = "x'; DROP TABLE INPUT; --"
        got = self.rows("SELECT :v AS V, COUNT(*) AS N FROM INPUT", parameters=[{"name": "v", "type": "string", "value": evil}])
        self.assertEqual(got, [{"V": evil, "N": "5"}])

    def test_an_injection_attempt_in_a_filter_matches_nothing_and_changes_nothing(self):
        got = self.rows("SELECT * FROM INPUT WHERE CITY = :c", parameters=[{"name": "c", "type": "string", "value": "London' OR '1'='1"}])
        self.assertEqual(got, [])

    def test_bind_never_puts_the_value_in_the_statement(self):
        text, args = sx.bind("SELECT * FROM t WHERE a = :a AND b = :b", {"a": "'; DROP TABLE t; --", "b": 5}, "postgres")
        self.assertEqual((text, args), ("SELECT * FROM t WHERE a = %s AND b = %s", ["'; DROP TABLE t; --", 5]))
        self.assertNotIn("DROP", text)

    def test_colons_that_are_not_placeholders_are_left_alone(self):
        sql = "SELECT a::int, ':not', x /* :nor */ FROM t -- :nope\n WHERE y = :real"
        self.assertEqual(sx.placeholder_names(sql, "postgres"), ["real"])
        self.assertEqual(sx.placeholder_names("SELECT @a := 1, b FROM t WHERE c[1:2]", "mysql"), [])

    def test_a_percent_sign_in_the_sql_survives_for_percent_style_drivers(self):
        text, args = sx.bind("SELECT * FROM t WHERE n LIKE '50%' AND a = :a", {"a": 1}, "mysql")
        self.assertEqual(text, "SELECT * FROM t WHERE n LIKE '50%%' AND a = %s")
        self.assertEqual(sx.bind("SELECT '50%' FROM t", {}, "mysql"), ("SELECT '50%' FROM t", None))

    def test_a_mapping_parameter_supplies_the_value_with_its_own_type(self):
        spec = self.spec("SELECT * FROM INPUT WHERE SALARY >= :m", parameters=[{"name": "m", "type": "integer", "mapping_parameter": "p_min"}])
        spec["parameters"] = [{"name": "p_min", "type": "integer", "default": "70000"}]
        res = run_spec(spec, None, str(self.tmp))
        self.ok(res)
        self.assertEqual(len(self.read()), 2)
        res = run_spec(spec, {"p_min": "50000"}, str(self.tmp))                 # a run-time override
        self.assertEqual(len(self.read()), 5)

    def test_a_mapping_parameter_that_does_not_exist_is_reported(self):
        self.assertIn("mapping parameter 'nope' is not declared", self.bad("SELECT :m", parameters=[{"name": "m", "type": "string", "mapping_parameter": "nope"}]))

    def test_the_run_date_system_parameter_can_be_used(self):
        got = self.rows("SELECT :d AS D FROM INPUT LIMIT 1", parameters=[{"name": "d", "type": "date", "mapping_parameter": "RUN_DATE"}])
        self.assertRegex(got[0]["D"], r"^\d{4}-\d{2}-\d{2}$")

    def test_a_declared_but_unused_parameter_is_a_warning_not_an_error(self):
        res = self.go("SELECT * FROM INPUT", parameters=self.P)
        self.ok(res)
        self.assertTrue(any("never uses :min_salary" in w["message"] for w in res["warnings"]))

    def test_parameter_values_are_not_in_the_run_details(self):
        d = self.go("SELECT :v AS V FROM INPUT", parameters=[{"name": "v", "type": "string", "value": "TOP-SECRET-VALUE"}])["nodes"]["q"]["details"]
        self.assertNotIn("TOP-SECRET-VALUE", json.dumps(d))
        self.assertEqual(d["parameters_bound"], 1)


# ---------------------------------------------------------------------------------------------------- D. errors
class D_Errors(SqlBase):
    def test_invalid_sql_is_a_database_check_error_of_the_syntax_kind(self):
        msg = self.bad("SELEC * FROM INPUT")
        self.assertIn("SQL validation: only a SELECT statement is allowed", msg)
        msg = self.bad("SELECT * FORM INPUT")
        self.assertIn("managed SQL engine error during SQL check (syntax)", msg)

    def test_an_unbalanced_text_is_a_validation_error(self):
        self.assertIn("SQL validation: a bracket '(' is never closed", self.bad("SELECT (1 FROM INPUT"))
        self.assertIn("SQL validation: a quote (') is never closed", self.bad("SELECT 'abc FROM INPUT"))

    def test_missing_sql(self):
        self.assertIn("SQL validation: the SQL is empty", self.bad(""))
        self.assertIn("SQL validation: the SQL has only comments", self.bad("-- nothing"))

    def test_statements_that_change_data_are_refused(self):
        for sql in ("INSERT INTO INPUT VALUES (1)", "DELETE FROM INPUT", "DROP TABLE INPUT", "UPDATE INPUT SET SALARY = 0",
                    "WITH x AS (SELECT 1) DELETE FROM INPUT", "SELECT * INTO copy FROM INPUT", "CREATE TABLE z AS SELECT 1", "PRAGMA table_info(INPUT)", "ATTACH DATABASE 'x' AS y"):
            with self.subTest(sql=sql):
                self.assertIn("SQL validation", self.bad(sql))

    def test_more_than_one_statement_is_refused(self):
        self.assertIn("only one statement is allowed", self.bad("SELECT 1; DELETE FROM INPUT"))

    def test_a_locking_clause_is_refused(self):
        self.assertIn("locking clause", self.bad("SELECT * FROM INPUT FOR UPDATE"))

    def test_column_names_that_look_like_keywords_are_fine(self):
        self.assertTrue(sx.check_statement("SELECT comment, begin, replace(a, 'x', 'y') FROM t", "postgres"))

    def test_the_managed_engine_refuses_writes_even_if_the_text_check_were_bypassed(self):
        s = sx.make_session("sqlite")
        s.open()
        s.stage_table("INPUT", [("A", "integer")])
        s.seal()
        for stmt in ("DELETE FROM INPUT", "INSERT INTO INPUT VALUES (1)", "DROP TABLE INPUT", "ATTACH DATABASE ':memory:' AS z", "PRAGMA query_only = OFF", "SELECT load_extension('x')"):
            with self.subTest(stmt=stmt), self.assertRaises(sx.SqlExecutionError) as cm:
                list(s.run(stmt, None, 10))
            self.assertEqual(cm.exception.category, "permission")
        s.close()

    def test_missing_table(self):
        msg = self.bad("SELECT * FROM NOPE")
        self.assertIn("error during SQL check (object)", msg)
        self.assertIn("NOPE", msg)

    def test_missing_column(self):
        self.assertIn("(object)", self.bad("SELECT NO_SUCH FROM INPUT"))

    def test_input_that_is_not_made_available_gives_a_clear_error_and_a_warning(self):
        res = self.go("SELECT * FROM INPUT", input_mode="none")
        self.assertEqual(res["status"], "failed")
        self.assertIn("(object)", " ".join(res["validation_errors"]))

    def test_missing_connection(self):
        self.assertIn("select a database connection", self.bad(execution_mode="database"))

    def test_an_unknown_connection(self):
        res = self.run_it(*self._db_nodes("db_nope"), connections=lambda n: (_ for _ in ()).throw(KeyError(n)))
        self.assertIn("connection 'db_nope' not found", " ".join(res["validation_errors"]))

    def test_a_connection_that_cannot_be_resolved(self):
        def boom(name):
            raise ValueError("this run needs workspace_id so connections can be looked up")
        res = self.run_it(*self._db_nodes("db_x"), connections=boom)
        self.assertIn("this run needs workspace_id", " ".join(res["validation_errors"]))

    def test_no_connections_available(self):
        res = self.run_it(*self._db_nodes("db_x"))
        self.assertIn("no connections are available", " ".join(res["validation_errors"]))

    def test_a_file_connection_is_an_unsupported_dialect(self):
        res = self.run_it(*self._db_nodes("ff_files"), connections=lambda n: {"type": "file", "directory": ""})
        self.assertIn("has no SQL support", " ".join(res["validation_errors"]))

    def _db_nodes(self, conn):
        self.files(**{"c.csv": CUSTOMERS})
        return [src("s", "c.csv", TYPES), node("q", "sql_transform", execution_mode="database", connection=conn, sql="SELECT 1 AS A"), tgt("t")], [link("s", "q"), link("q", "t")]

    def test_an_unknown_execution_mode(self):
        self.assertIn("execution_mode must be", self.bad(execution_mode="turbo"))

    def test_query_timeout_stops_the_query_and_fails_the_run_without_writing(self):
        t0 = time.monotonic()
        res = self.go("WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT COUNT(*) AS N FROM c", timeout_seconds=1)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(res["status"], "failed")
        blob = " ".join(res.get("validation_errors") or []) + (res.get("error") or "")
        self.assertIn("(timeout)", blob)
        self.assertFalse((self.tmp / "out.csv").exists())

    def test_a_timeout_setting_out_of_range_is_reported(self):
        self.assertIn("timeout_seconds must be between 1 and 3600", self.bad(timeout_seconds=0))
        self.assertIn("preview_limit must be between 1 and 1000", self.bad(preview_limit=5000))

    def test_a_failure_at_run_time_is_reported_as_failed_and_rolls_the_target_back(self):
        self.files(**{"c.csv": CUSTOMERS})
        with mock.patch.object(sx.SqliteSession, "_fetch", side_effect=sx.SqlExecutionError("execution", "disk on fire")):
            res = self.run_it([src("s", "c.csv", TYPES), sql_node(sql="SELECT * FROM INPUT"), tgt("t")], [link("s", "q"), link("q", "t")])
        self.assertEqual(res["status"], "failed")
        self.assertIn("[q] SQL execution failed (execution): disk on fire", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")
        self.assertFalse(res["balanced"] and res["status"] == "succeeded")

    def test_a_failed_query_is_never_reported_as_success(self):
        self.files(**{"c.csv": CUSTOMERS})
        # valid when checked, then the engine refuses while running
        with mock.patch.object(sx.SqliteSession, "_fetch", side_effect=sx.SqlExecutionError("syntax", "boom")):
            res = self.run_it([src("s", "c.csv", TYPES), sql_node(), tgt("t")], [link("s", "q"), link("q", "t")])
        self.assertNotIn(res["status"], ("succeeded", "succeeded_with_warnings"))

    def test_duplicate_output_column_names_are_an_invalid_output_schema(self):
        self.assertIn("output schema is not valid: the SQL returns the same column name twice", self.bad("SELECT 1 AS A, 2 AS a"))

    def test_an_unnamed_postgres_style_column_is_refused(self):
        with mock.patch.object(SqlTransformOp, "_describe", return_value=[{"name": "?column?", "type": None}]):
            self.assertIn("without a name", self.bad("SELECT 1"))

    def test_saved_output_columns_that_no_longer_match_are_refused(self):
        msg = self.bad("SELECT CUSTOMER_ID, CITY FROM INPUT", output_columns=[{"name": "CUSTOMER_ID"}, {"name": "OLD"}])
        self.assertIn("output schema is out of date", msg)
        self.assertIn("Refresh metadata", msg)

    def test_a_bad_saved_type_is_refused(self):
        self.assertIn("the type must be one of", self.bad("SELECT CUSTOMER_ID FROM INPUT", output_columns=[{"name": "CUSTOMER_ID", "type": "money"}]))

    def test_expressions_without_an_alias_are_a_warning(self):
        res = self.go("SELECT SALARY * 2 FROM INPUT")
        self.ok(res)
        self.assertTrue(any("not plain names" in w["message"] for w in res["warnings"]))

    def test_too_many_incoming_rows_for_the_managed_engine_stop_the_run(self):
        self.files(**{"c.csv": CUSTOMERS})
        res = self.run_it([src("s", "c.csv", TYPES), sql_node(), tgt("t")], [link("s", "q"), link("q", "t")], settings={"max_buffered_rows": 3})
        self.assertEqual(res["status"], "failed")
        self.assertIn("more than 3 incoming rows", res["error"])


# ---------------------------------------------------------------------------------------------------- E. integration
class E_Integration(SqlBase):
    def test_source_sql_target(self):
        res = self.go(EXAMPLE_SQL)
        self.ok(res)
        self.assertEqual(res["targets"]["t"]["rows_written"], 5)

    def test_source_sql_filter_target(self):
        res = self.go(EXAMPLE_SQL, extra=[node("f", "filter", condition="SALARY_CATEGORY = 'HIGH'")], edges=[link("s", "q"), link("q", "f"), link("f", "t")])
        self.ok(res)
        self.assertEqual([r["CUSTOMER_ID"] for r in self.read()], ["103", "104"])

    def test_source_joiner_sql_target(self):
        self.files(**{"c.csv": CUSTOMERS, "d.csv": "CITY,COUNTRY\nLondon,UK\nNew York,US\nSingapore,SG\n"})
        nodes = [src("s", "c.csv", TYPES), src("d", "d.csv"), node("j", "joiner", join_type="inner", conditions=[{"left": "CITY", "right": "CITY"}], right_prefix="r_"),
                 sql_node(sql="SELECT CUSTOMER_ID, COUNTRY, SALARY FROM INPUT WHERE COUNTRY = 'UK' ORDER BY CUSTOMER_ID"), tgt("t")]
        res = self.run_it(nodes, [link("s", "j", "left"), link("d", "j", "right"), link("j", "q"), link("q", "t")])
        self.ok(res)
        self.assertEqual([r["CUSTOMER_ID"] for r in self.read()], ["101", "103", "105"])

    def test_sql_expression_target(self):
        exp = node("e", "expression", ports=[{"name": "CUSTOMER_ID", "input": True, "output": True}, {"name": "REVISED_SALARY", "input": True, "output": True},
                                             {"name": "BONUS", "output": True, "type": "decimal", "expr": "REVISED_SALARY * 0.1"}])
        res = self.go(EXAMPLE_SQL, extra=[exp], edges=[link("s", "q"), link("q", "e"), link("e", "t")])
        self.ok(res)
        self.assertEqual(list(self.read()[0]), ["CUSTOMER_ID", "REVISED_SALARY", "BONUS"])

    def test_several_outputs_and_calculated_columns_reach_the_target(self):
        got = self.read() if self.ok(self.go(EXAMPLE_SQL)) else None
        self.assertEqual(len(got[0]), 7)
        self.assertEqual(got[1]["SALARY_CATEGORY"], "MEDIUM")

    def test_the_target_field_mapping_can_use_the_sql_columns(self):
        self.files(**{"c.csv": CUSTOMERS})
        t = tgt("t", fields=[{"target": "ID", "source": "CUSTOMER_ID"}, {"target": "CAT", "source": "SALARY_CATEGORY"}])
        self.ok(self.run_it([src("s", "c.csv", TYPES), sql_node(sql=EXAMPLE_SQL), t], [link("s", "q"), link("q", "t")]))
        self.assertEqual(list(self.read()[0]), ["ID", "CAT"])

    def test_a_target_mapping_to_a_column_the_sql_does_not_return_is_reported(self):
        self.files(**{"c.csv": CUSTOMERS})
        t = tgt("t", fields=[{"target": "X", "source": "NOT_RETURNED"}])
        res = self.run_it([src("s", "c.csv", TYPES), sql_node(sql="SELECT CUSTOMER_ID FROM INPUT"), t], [link("s", "q"), link("q", "t")])
        self.assertEqual(res["status"], "failed")

    def test_two_sql_transformations_in_a_row(self):
        two = sql_node("q2", sql="SELECT CITY, SUM(SALARY) AS T FROM INPUT GROUP BY CITY ORDER BY CITY")
        res = self.go("SELECT CITY, SALARY FROM INPUT", extra=[two], edges=[link("s", "q"), link("q", "q2"), link("q2", "t")])
        self.ok(res)
        self.assertEqual([(r["CITY"], r["T"]) for r in self.read()], [("London", "175000"), ("New York", "60000"), ("Singapore", "80000")])

    def test_incoming_columns_not_used_by_the_sql_do_not_leave(self):
        self.assertEqual(list(self.rows("SELECT CITY FROM INPUT")[0]), ["CITY"])

    def test_every_run_reports_the_sql_node(self):
        res = self.go(EXAMPLE_SQL)
        self.assertEqual(res["node_order"], ["s", "q", "t"])
        self.assertTrue(res["balanced"])

    def test_the_input_not_being_visible_is_reported_as_a_warning(self):
        res = self.go("SELECT 1 AS ONE, 2 AS TWO")
        self.ok(res)
        self.assertTrue(any("NOT available to the SQL" in w["message"] for w in res["warnings"]), res["warnings"])
        self.assertEqual(res["nodes"]["q"]["details"]["input_handling"], "not_used")
        self.assertEqual(res["nodes"]["q"]["details"]["input_rows"], 5)

    # ---- preview (Data Preview / Test SQL)
    def test_data_preview_shows_columns_types_counts_and_duration(self):
        spec = self.spec(EXAMPLE_SQL)
        r = pv.preview_node(spec, "q", str(self.tmp))
        self.assertTrue(r["ok"], r)
        out = r["outputs"][0]
        self.assertEqual([c["name"] for c in out["columns"]][:2], ["CUSTOMER_ID", "FIRST_NAME"])
        self.assertEqual(out["row_count"], 5)
        self.assertIn("duration_ms", r["details"])
        self.assertEqual(r["details"]["rows_returned"], 5)

    def test_the_preview_limit_caps_the_result_and_says_so(self):
        r = pv.preview_node(self.spec("SELECT * FROM INPUT", preview_limit=2), "q", str(self.tmp))
        self.assertEqual(r["outputs"][0]["row_count"], 2)
        self.assertTrue(r["details"]["truncated"])
        self.ok(run_spec(self.spec("SELECT * FROM INPUT", preview_limit=2), None, str(self.tmp)))
        self.assertEqual(len(self.read()), 5)                                  # a RUN is never capped by the preview limit

    def test_preview_reports_sql_errors_with_a_message(self):
        r = pv.preview_node(self.spec("SELECT * FROM NOPE"), "q", str(self.tmp))
        self.assertFalse(r["ok"])
        self.assertIn("(object)", " ".join(r["validation_errors"]))

    def test_preview_never_runs_a_destructive_statement(self):
        r = pv.preview_node(self.spec("DELETE FROM INPUT"), "q", str(self.tmp))
        self.assertIn("SQL validation", " ".join(r["validation_errors"]))

    def test_preview_does_not_write_the_target(self):
        pv.preview_node(self.spec(EXAMPLE_SQL), "t", str(self.tmp))
        self.assertFalse((self.tmp / "out.csv").exists())

    # ---- datatypes
    def test_saved_types_reach_the_target_checks(self):
        a = self.analyze(EXAMPLE_SQL, output_columns=[{"name": n, "type": t} for n, t in
                         [("CUSTOMER_ID", "integer"), ("FIRST_NAME", "string"), ("LAST_NAME", "string"), ("CITY", "string"), ("SALARY", "decimal"), ("REVISED_SALARY", "decimal"), ("SALARY_CATEGORY", "string")]])
        self.assertTrue(a["valid"], a["errors"])
        meta = {c["name"]: c for c in a["meta"]["q"]["output_columns"]}
        self.assertEqual((meta["REVISED_SALARY"]["type"], meta["REVISED_SALARY"]["source"]), ("decimal", "saved"))

    def test_unknown_types_stay_unknown_not_guessed(self):
        meta = {c["name"]: c for c in self.analyze(EXAMPLE_SQL)["meta"]["q"]["output_columns"]}
        self.assertIsNone(meta["REVISED_SALARY"]["type"])
        self.assertEqual(meta["REVISED_SALARY"]["source"], "unknown")

    # ---- lineage
    def trace(self, sql, col):
        return trace_column(self.spec(sql), "t", col)

    def test_lineage_of_the_example(self):
        for out, deps in [("CUSTOMER_ID", {"CUSTOMER_ID"}), ("FIRST_NAME", {"FIRST_NAME"}), ("REVISED_SALARY", {"SALARY"}), ("SALARY_CATEGORY", {"SALARY"})]:
            with self.subTest(out=out):
                r = self.trace(EXAMPLE_SQL, out)
                self.assertEqual(r["status"], "resolved")
                port = next(p for n in r["nodes"] if n["id"] == "q" for p in n["ports"] if p["dir"] == "out" and p["name"] == out)
                self.assertIn(port["kind"], ("direct", "derived", "calculated", "conditional"))
        r = self.trace(EXAMPLE_SQL, "REVISED_SALARY")
        q = next(n for n in r["nodes"] if n["id"] == "q")
        self.assertEqual([p["expression"] for p in q["ports"] if p["dir"] == "out"], ["ROUND(SALARY * 1.10, 2)"])
        edges = [(e["from_node"], e["to_port"], e["role"]) for e in r["edges"] if e["to_node"] == "q"]
        self.assertIn(("s", "i:in:SALARY", "value"), edges)                       # SALARY -> REVISED_SALARY, through the multiplication
        self.assertIn(("s", "i:in:SALARY", "condition"), edges)                   # and the WHERE clause only decides which rows leave

    def test_lineage_of_database_tables_is_reported_as_not_fully_traced(self):
        r = self.trace("SELECT CUSTOMER_ID, SALARY FROM OTHER_DB_TABLE", "SALARY")
        self.assertIn(r["status"], ("partial", "unresolved"))
        self.assertNotEqual(r["status"], "resolved")

    def test_lineage_of_unparsable_sql_is_unresolved_not_invented(self):
        r = trace_column({**self.spec(), "nodes": [src("s", "c.csv", TYPES), node("q", "sql_transform", execution_mode="managed", sql="SELECT ((( FROM"), tgt("t")]}, "t", "CUSTOMER_ID")
        self.assertEqual(r["status"], "unresolved")

    def test_lineage_of_a_constant(self):
        r = self.trace("SELECT CUSTOMER_ID, 'x' AS K FROM INPUT", "K")
        port = next(p for n in r["nodes"] if n["id"] == "q" for p in n["ports"] if p["dir"] == "out" and p["name"] == "K")
        self.assertEqual(port["kind"], "constant")


# ---------------------------------------------------------------------------------------------------- fake drivers: PostgreSQL / MySQL sessions
class FakeCursor:
    def __init__(self, conn, named=None):
        self.conn, self.named, self.description, self.rows = conn, named, None, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.log.append((sql, params))
        err = self.conn.fail_on and self.conn.fail_on(sql)
        if err:
            raise err
        if "LIMIT 0" in sql:
            self.description = self.conn.describe
        else:
            self.description = self.conn.describe
            self.rows = list(self.conn.result)

    def executemany(self, sql, data):
        self.conn.log.append((sql, [list(d) for d in data]))

    def fetchmany(self, n):
        out, self.rows = self.rows[:n], self.rows[n:]
        return out


class FakeConn:
    def __init__(self, describe, result, fail_on=None):
        self.describe, self.result, self.fail_on, self.log = describe, result, fail_on, []
        self.closed = self.rolled_back = self.committed = False

    def cursor(self, name=None):
        return FakeCursor(self, name)

    def rollback(self):
        self.rolled_back = True

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


class PgDesc:
    def __init__(self, name, code, precision=None, scale=None):
        self.name, self.type_code, self.precision, self.scale = name, code, precision, scale


class PgError(Exception):
    def __init__(self, msg, sqlstate):
        super().__init__(msg)
        self.sqlstate = sqlstate


class MyError(Exception):
    pass


PG_CFG = {"type": "postgres", "host": "h", "database": "d", "user": "u", "password": "SeCrEt-pw"}
MY_CFG = {"type": "mysql", "host": "h", "database": "d", "user": "u", "password": "SeCrEt-pw"}


class F_DatabaseSessions(SqlBase):
    def pg_conn(self, **kw):
        conn = FakeConn([PgDesc("CUSTOMER_ID", 23), PgDesc("REVISED", 1700, 12, 2)], [(101, "55000.00")], **kw)
        return conn, mock.patch.object(pg, "connect", return_value=conn)

    def db_spec(self, ctype="postgres", sql="SELECT CUSTOMER_ID, SALARY * 1.1 AS REVISED FROM INPUT WHERE SALARY >= :m", **cfg):
        self.files(**{"c.csv": CUSTOMERS})
        return {"spec_version": "1.0", "nodes": [src("s", "c.csv", TYPES), node("q", "sql_transform", execution_mode="database", connection="db_x", sql=sql,
                                                  parameters=[{"name": "m", "type": "integer", "value": "50000"}], **cfg), tgt("t")], "edges": [link("s", "q"), link("q", "t")]}

    def resolver(self, cfg):
        return lambda name: dict(cfg)

    def test_postgres_the_dialect_comes_from_the_connection_and_the_statements_are_read_only_and_bound(self):
        conn, patch = self.pg_conn()
        with patch:
            a = analyze_spec(self.db_spec(), str(self.tmp), self.resolver(PG_CFG))
        self.assertTrue(a["valid"], a["errors"])
        self.assertEqual(a["meta"]["q"]["dialect"], "postgres")
        self.assertEqual(a["fields"]["q"], ["CUSTOMER_ID", "REVISED"])
        sqls = [s for s, _ in conn.log]
        self.assertTrue(any(s.startswith("CREATE TEMPORARY TABLE") and "ON COMMIT DROP" in s for s in sqls))
        self.assertIn("SET TRANSACTION READ ONLY", sqls)
        self.assertLess(sqls.index("SET TRANSACTION READ ONLY"), next(i for i, s in enumerate(sqls) if "LIMIT 0" in s))
        describe = next((s, p) for s, p in conn.log if "LIMIT 0" in s)
        self.assertEqual(describe[1], [50000])
        self.assertIn("SALARY >= %s", describe[0])
        self.assertNotIn("50000", describe[0])
        self.assertTrue(conn.rolled_back and conn.closed)
        self.assertNotIn("SeCrEt-pw", json.dumps(a, default=str))

    def test_postgres_types_come_from_the_database(self):
        conn, patch = self.pg_conn()
        with patch:
            meta = analyze_spec(self.db_spec(), str(self.tmp), self.resolver(PG_CFG))["meta"]["q"]["output_columns"]
        self.assertEqual([(c["name"], c["type"], c["precision"], c["scale"], c["source"]) for c in meta], [("CUSTOMER_ID", "integer", None, None, "database"), ("REVISED", "decimal", 12, 2, "database")])

    def test_postgres_staging_uses_bound_rows_and_typed_columns(self):
        conn, patch = self.pg_conn()
        with patch:
            analyze_spec(self.db_spec(), str(self.tmp), self.resolver(PG_CFG))
        create = next(s for s, _ in conn.log if s.startswith("CREATE TEMPORARY TABLE"))
        self.assertTrue(create.startswith('CREATE TEMPORARY TABLE "input" ('), create)      # unquoted INPUT in the user's SQL means "input" in PostgreSQL
        self.assertIn('"CUSTOMER_ID" BIGINT', create)
        self.assertIn('"SALARY" NUMERIC', create)
        self.assertIn('"CITY" TEXT', create)

    def test_postgres_run_stages_rows_then_reads_with_a_server_side_cursor(self):
        conn, patch = self.pg_conn()
        spec = self.db_spec()
        with patch:
            res = run_spec(spec, None, str(self.tmp), connections=self.resolver(PG_CFG))
        self.assertEqual(res["status"], "succeeded", res)
        inserts = [(s, d) for s, d in conn.log if s.startswith("INSERT INTO")]
        self.assertEqual(len(inserts), 1)
        self.assertTrue(inserts[0][0].startswith('INSERT INTO "input" ('))
        self.assertEqual(len(inserts[0][1]), 5)
        self.assertEqual(inserts[0][1][0][0], 101)
        self.assertNotIn("John", inserts[0][0])                          # data travels as arguments, not as SQL text
        self.assertEqual(res["nodes"]["q"]["details"]["dialect"], "postgres")
        self.assertEqual(res["nodes"]["q"]["details"]["connection"], "db_x")
        self.assertEqual(self.read(), [{"CUSTOMER_ID": "101", "REVISED": "55000.00"}])

    def test_postgres_without_the_input_table_in_the_sql_nothing_is_staged_and_a_warning_says_so(self):
        conn, patch = self.pg_conn()
        spec = self.db_spec(sql="SELECT CUSTOMER_ID, 1 AS REVISED FROM customers WHERE SALARY >= :m")
        with patch:
            res = run_spec(spec, None, str(self.tmp), connections=self.resolver(PG_CFG))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertFalse(any(s.startswith("CREATE") or s.startswith("INSERT") for s, _ in conn.log))
        self.assertEqual(res["nodes"]["q"]["details"]["input_handling"], "not_used")
        self.assertTrue(any("NOT available to the SQL" in w["message"] for w in res["warnings"]))

    def test_postgres_error_classes_and_no_password_in_messages(self):
        cases = [("42P01", "object"), ("42601", "syntax"), ("42501", "permission"), ("57014", "timeout"), ("08006", "connection"), ("22012", "execution")]
        for state, cat in cases:
            with self.subTest(state=state):
                conn, patch = self.pg_conn(fail_on=lambda sql, st=state: PgError('relation "x" does not exist, password SeCrEt-pw', st) if "LIMIT 0" in sql else None)
                with patch:
                    a = analyze_spec(self.db_spec(), str(self.tmp), self.resolver(PG_CFG))
                msg = " ".join(a["errors"])
                self.assertIn(f"database error during SQL check ({cat})", msg)
                self.assertNotIn("SeCrEt-pw", msg)
                self.assertTrue(conn.closed)

    def test_postgres_a_connection_failure_is_a_connection_error_without_the_password(self):
        with mock.patch.object(pg, "connect", side_effect=PgError("could not connect with password SeCrEt-pw", "08001")):
            a = analyze_spec(self.db_spec(), str(self.tmp), self.resolver(PG_CFG))
        self.assertIn("(connection)", " ".join(a["errors"]))
        self.assertNotIn("SeCrEt-pw", " ".join(a["errors"]))

    def test_postgres_a_failure_while_running_fails_the_run_and_closes_the_session(self):
        conn, patch = self.pg_conn()
        spec = self.db_spec()
        with patch:
            built = build_plan(spec, str(self.tmp), None, self.resolver(PG_CFG))
        conn2 = FakeConn([PgDesc("CUSTOMER_ID", 23), PgDesc("REVISED", 1700)], [], fail_on=lambda sql: PgError("canceling statement due to statement timeout", "57014") if "LIMIT 0" not in sql and sql.startswith("SELECT CUSTOMER_ID") else None)
        with mock.patch.object(pg, "connect", return_value=conn2):
            res = run_spec(spec, None, str(self.tmp), connections=self.resolver(PG_CFG))
        self.assertEqual(res["status"], "failed")
        self.assertIn("SQL execution failed (timeout)", res["error"])
        self.assertTrue(conn2.closed and conn2.rolled_back)
        self.assertIsNotNone(built)

    def test_postgres_the_timeout_is_set_on_the_session(self):
        conn, patch = self.pg_conn()
        with patch:
            analyze_spec(self.db_spec(timeout_seconds=7), str(self.tmp), self.resolver(PG_CFG))
        self.assertIn(("SELECT set_config('statement_timeout', %s, true)", ("7000",)), conn.log)

    def my_conn(self, **kw):
        conn = FakeConn([("CUSTOMER_ID", 3, None, None, None, None, 0), ("REVISED", 246, None, None, 12, 2, 1)], [(101, "55000.00")], **kw)
        return conn, mock.patch.object(my, "connect", return_value=conn), mock.patch.object(my, "stream_cursor", side_effect=lambda c: c.cursor())

    def test_mysql_statements_are_read_only_bound_and_cleaned_up(self):
        conn, p1, p2 = self.my_conn()
        with p1, p2:
            a = analyze_spec(self.db_spec(), str(self.tmp), self.resolver(MY_CFG))
        self.assertTrue(a["valid"], a["errors"])
        self.assertEqual(a["meta"]["q"]["dialect"], "mysql")
        sqls = [s for s, _ in conn.log]
        self.assertTrue(any(s.startswith("CREATE TEMPORARY TABLE `INPUT`") for s in sqls))
        self.assertIn("SET SESSION TRANSACTION READ ONLY", sqls)
        self.assertIn("SET SESSION MAX_EXECUTION_TIME = 30000", sqls)         # a validation check is capped at 30 s whatever the run's timeout is
        describe = next((s, p) for s, p in conn.log if "LIMIT 0" in s)
        self.assertEqual(describe[1], [50000])
        self.assertTrue(conn.closed)
        meta = {c["name"]: c for c in a["meta"]["q"]["output_columns"]}
        self.assertEqual((meta["REVISED"]["type"], meta["REVISED"]["precision"], meta["REVISED"]["scale"], meta["REVISED"]["nullable"]), ("decimal", 12, 2, True))

    def test_mysql_error_classes(self):
        for code, cat in [(1146, "object"), (1064, "syntax"), (1142, "permission"), (3024, "timeout"), (2003, "connection"), (1366, "execution")]:
            with self.subTest(code=code):
                conn, p1, p2 = self.my_conn(fail_on=lambda sql, c=code: MyError(c, "boom with password SeCrEt-pw") if "LIMIT 0" in sql else None)
                with p1, p2:
                    a = analyze_spec(self.db_spec(), str(self.tmp), self.resolver(MY_CFG))
                msg = " ".join(a["errors"])
                self.assertIn(f"({cat})", msg)
                self.assertNotIn("SeCrEt-pw", msg)

    def test_mysql_percent_in_the_sql_is_escaped_only_when_there_are_arguments(self):
        conn, p1, p2 = self.my_conn()
        spec = self.db_spec(sql="SELECT CUSTOMER_ID, 1 AS REVISED FROM INPUT WHERE CITY LIKE 'Lon%' AND SALARY >= :m")
        with p1, p2:
            analyze_spec(spec, str(self.tmp), self.resolver(MY_CFG))
        self.assertIn("LIKE 'Lon%%'", next(s for s, _ in conn.log if "LIMIT 0" in s))

    def test_unsupported_dialects_are_named(self):
        with self.assertRaises(sx.SqlValidationError) as cm:
            sx.make_session("oracle")
        self.assertIn("not supported", cm.exception.messages[0])

    def test_the_staging_table_name_must_be_a_plain_identifier(self):
        self.assertIn("input_table", " ".join(analyze_spec(self.spec(input_table="a b; drop"), str(self.tmp))["errors"]))

    def test_passwords_never_reach_the_run_result(self):
        conn, patch = self.pg_conn()
        with patch:
            res = run_spec(self.db_spec(), None, str(self.tmp), connections=self.resolver(PG_CFG))
        self.assertNotIn("SeCrEt-pw", json.dumps(res, default=str))
