"""The Lookup transformation: CSV and (simulated) PostgreSQL lookup sources, simple and advanced conditions, override, policies."""
from collections import namedtuple
from unittest import mock

from engine.runner import run_spec

from tests.m12_util import Base, link, node, src, tgt

Col = namedtuple("Col", "name")
CUSTOMERS = "id,name,tier\n1,Ann,GOLD\n2,Bob,SILVER\n3,Cy,\n3,Cy2,BRONZE\n"
CUST_TYPES = {"id": "integer"}
ORDERS = "oid,cust,amount\n10,1,100\n11,2,50\n12,9,7\n13,,3\n14,3,20\n"
ORD_TYPES = {"oid": "integer", "cust": "integer", "amount": "decimal"}
BANDS = "grade,lo,hi\nLOW,0,99\nMID,100,999\nHIGH,1000,99999\n"
BAND_TYPES = {"lo": "decimal", "hi": "decimal"}


def lookup_cfg(**over):
    cfg = {"source": {"type": "csv", "path": "c.csv", "schema": CUST_TYPES}, "conditions": [{"input": "cust", "operator": "=", "lookup": "id"}],
           "return_fields": [{"field": "name", "output": "cust_name"}]}
    cfg.update(over)
    return cfg


class LookupBase(Base):
    def lookup(self, orders=ORDERS, customers=CUSTOMERS, **over):
        self.files(**{"o.csv": orders, "c.csv": customers, "b.csv": BANDS})
        res = self.run_it([src("s", "o.csv", ORD_TYPES), node("l", "lookup", **lookup_cfg(**over)), tgt("t")], [link("s", "l"), link("l", "t")])
        return res

    def errors(self, **over):
        res = self.lookup(**over)
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual(res["phase"], "validation", res)
        return " | ".join(res["validation_errors"])

    def rows(self):
        return [(r["oid"], r["cust_name"]) for r in self.read()]


class SimpleConditions(LookupBase):
    def test_matching_rows_get_the_lookup_values_and_the_rest_get_empty_values(self):
        res = self.ok(self.lookup(multiple_match="first"))
        self.assertEqual(self.rows(), [("10", "Ann"), ("11", "Bob"), ("12", ""), ("13", ""), ("14", "Cy")])
        self.assertEqual(list(self.read()[0]), ["oid", "cust", "amount", "cust_name"])
        st = res["nodes"]["l"]
        self.assertEqual((st["rows_in"], st["rows_out"]), (5, 5))
        self.assertEqual(st["details"], {"lookup_rows": 4, "matched": 3, "unmatched": 2, "multiple_matches": 1})

    def test_several_return_fields_with_defaults_for_rows_without_a_match(self):
        self.ok(self.lookup(return_fields=[{"field": "name", "output": "cust_name", "default": "unknown"}, {"field": "tier", "default": 0}]))
        rows = self.read()
        self.assertEqual((rows[2]["cust_name"], rows[2]["tier"]), ("unknown", "0"))
        self.assertEqual((rows[0]["cust_name"], rows[0]["tier"]), ("Ann", "GOLD"))          # output defaults to the column name

    def test_a_null_never_matches(self):
        self.ok(self.lookup())
        self.assertEqual(self.rows()[3], ("13", ""))                                          # the order without a customer

    def test_text_never_matches_a_number(self):
        res = self.ok(self.lookup(source={"type": "csv", "path": "c.csv"}))                    # ids read as text here
        self.assertEqual([r["cust_name"] for r in self.read()], ["", "", "", "", ""])
        self.assertEqual(res["nodes"]["l"]["details"]["matched"], 0)

    def test_more_than_one_condition_must_all_hold(self):
        self.ok(self.lookup(conditions=[{"input": "cust", "operator": "=", "lookup": "id"}, {"input": "amount", "operator": ">=", "lookup": "id"}]))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann", "Bob", "", "", "Cy"])  # amounts 100, 50, ... all >= the id

    def test_every_comparison_operator(self):
        # incoming cust = 2 against the lookup ids 1, 2, 3, 3 (names Ann, Bob, Cy, Cy2); the condition reads: incoming <op> lookup
        cases = {"=": ("Bob", "Bob"), "<>": ("Ann", "Cy2"), "<": ("Cy", "Cy2"), "<=": ("Bob", "Cy2"), ">": ("Ann", "Ann"), ">=": ("Ann", "Bob")}
        for op, (first, last) in cases.items():
            for policy, expected in (("first", first), ("last", last)):
                with self.subTest(op=op, policy=policy):
                    self.files(**{"o.csv": "oid,cust\n1,2\n", "c.csv": CUSTOMERS})
                    res = self.run_it([src("s", "o.csv", {"cust": "integer"}), node("l", "lookup", **lookup_cfg(conditions=[{"input": "cust", "operator": op, "lookup": "id"}], multiple_match=policy)), tgt("t")],
                                      [link("s", "l"), link("l", "t")])
                    self.ok(res)
                    self.assertEqual(self.read()[0]["cust_name"], expected)

    def test_ordering_text_against_numbers_rejects_the_row_with_a_reason(self):
        res = self.lookup(source={"type": "csv", "path": "c.csv"}, conditions=[{"input": "cust", "operator": "<", "lookup": "id"}])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["rejects_sample"][0]["code"], "LOOKUP_ERROR")
        self.assertIn("cannot compare", res["rejects_sample"][0]["message"])
        self.assertTrue(res["balanced"])

    def test_without_an_equality_every_lookup_row_is_tried(self):
        self.ok(self.lookup(conditions=[{"input": "amount", "operator": ">=", "lookup": "id"}], multiple_match="first"))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann"] * 5)                  # every amount is at least the smallest id


class MultipleAndMissingMatches(LookupBase):
    def test_first_last_and_error_for_a_customer_found_twice(self):
        self.ok(self.lookup(multiple_match="first"))
        self.assertEqual(self.rows()[4], ("14", "Cy"))
        self.ok(self.lookup(multiple_match="last"))
        self.assertEqual(self.rows()[4], ("14", "Cy2"))
        res = self.lookup(multiple_match="error")
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["rejects_sample"][0]["code"], "LOOKUP_MULTIPLE_MATCH")
        self.assertEqual(len(self.read()), 4)
        self.assertTrue(res["balanced"])

    def test_rows_without_a_match_can_be_rejected(self):
        res = self.lookup(no_match="reject")
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual({r["code"] for r in res["rejects_sample"]}, {"LOOKUP_NO_MATCH"})
        self.assertIn("cust=9", " ".join(r["message"] for r in res["rejects_sample"]))
        self.assertEqual([r["oid"] for r in self.read()], ["10", "11", "14"])
        self.assertTrue(res["balanced"])


class AdvancedConditions(LookupBase):
    def test_a_range_lookup_with_in_and_lkp_prefixes(self):
        self.files(**{"o.csv": ORDERS, "b.csv": BANDS})
        res = self.run_it([src("s", "o.csv", ORD_TYPES),
                           node("l", "lookup", source={"type": "csv", "path": "b.csv", "schema": BAND_TYPES}, advanced_conditions=[{"expr": "IN_amount >= LKP_lo AND IN_amount <= LKP_hi"}],
                                return_fields=[{"field": "grade"}]), tgt("t")], [link("s", "l"), link("l", "t")])
        self.ok(res)
        self.assertEqual([r["grade"] for r in self.read()], ["MID", "LOW", "LOW", "LOW", "LOW"])

    def test_simple_and_advanced_conditions_work_together(self):
        self.ok(self.lookup(advanced_conditions=[{"expr": "UPPER(LKP_name) = 'BOB' OR IN_amount > 1000"}]))
        self.assertEqual([r["cust_name"] for r in self.read()], ["", "Bob", "", "", ""])

    def test_every_expression_function_is_available(self):
        self.ok(self.lookup(conditions=[], advanced_conditions=[{"expr": "IN_cust = LKP_id AND SUBSTR(LKP_name, 1, 1) = 'A' AND COALESCE(LKP_tier, 'x') <> 'x'"}]))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann", "", "", "", ""])

    def test_several_advanced_conditions_must_all_hold(self):
        self.ok(self.lookup(conditions=[], advanced_conditions=[{"expr": "IN_cust = LKP_id"}, {"expr": "LKP_name = 'Bob'"}]))
        self.assertEqual([r["cust_name"] for r in self.read()], ["", "Bob", "", "", ""])

    def test_a_condition_that_cannot_be_calculated_rejects_the_row(self):
        res = self.lookup(conditions=[], advanced_conditions=[{"expr": "IN_cust = LKP_name"}])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["rejects_sample"][0]["code"], "LOOKUP_ERROR")

    def test_unknown_names_come_with_a_hint_about_the_prefixes(self):
        msg = self.errors(conditions=[], advanced_conditions=[{"expr": "cust = LKP_id"}])
        self.assertIn("advanced condition 1 uses unknown field 'cust': write IN_cust for the incoming field or LKP_cust for the lookup column", msg)
        self.assertIn("advanced condition 1 uses unknown field 'LKP_nope'", self.errors(conditions=[], advanced_conditions=[{"expr": "LKP_nope = 1"}]))
        self.assertIn("advanced condition 2:", self.errors(conditions=[], advanced_conditions=[{"expr": "IN_cust = LKP_id"}, {"expr": "IN_cust = ="}]))
        self.assertIn("undeclared parameter $x", self.errors(conditions=[], advanced_conditions=[{"expr": "IN_cust = $x"}]))


class LookupValidation(LookupBase):
    def test_a_condition_is_required(self):
        self.assertIn("at least one lookup condition", self.errors(conditions=[]))

    def test_simple_conditions_are_checked(self):
        self.assertIn("condition 1: incoming field 'nope' does not exist upstream", self.errors(conditions=[{"input": "nope", "operator": "=", "lookup": "id"}]))
        self.assertIn("condition 1: lookup column 'nope' does not exist in the lookup source", self.errors(conditions=[{"input": "cust", "operator": "=", "lookup": "nope"}]))
        self.assertIn("condition 1: operator must be one of", self.errors(conditions=[{"input": "cust", "operator": "~", "lookup": "id"}]))
        self.assertIn("condition 1: choose the incoming field", self.errors(conditions=[{"input": "", "operator": "=", "lookup": "id"}]))

    def test_return_fields_are_checked(self):
        self.assertIn("at least one return field", self.errors(return_fields=[]))
        self.assertIn("lookup column 'nope' does not exist", self.errors(return_fields=[{"field": "nope"}]))
        self.assertIn("already used by an incoming field: set a different output name", self.errors(return_fields=[{"field": "name", "output": "amount"}]))
        self.assertIn("already used by another return field", self.errors(return_fields=[{"field": "name"}, {"field": "name"}]))
        self.assertIn("output name must be letters", self.errors(return_fields=[{"field": "name", "output": "1x"}]))
        self.assertIn("default must be a single value", self.errors(return_fields=[{"field": "name", "output": "x", "default": {"a": 1}}]))

    def test_a_return_field_cannot_silently_replace_an_incoming_field(self):
        self.assertIn("set a different output name", self.errors(return_fields=[{"field": "id", "output": "oid"}]))

    def test_policies_are_checked(self):
        self.assertIn("multiple_match must be one of", self.errors(multiple_match="some"))   # M30: "any" became a valid policy
        self.assertIn("no_match must be one of", self.errors(no_match="drop"))

    def test_the_source_is_checked_with_plain_messages(self):
        self.assertIn("config.source is required", self.errors(source=None))
        self.assertIn("source.type must be one of", self.errors(source={"type": "excel"}))
        self.assertIn("lookup source: File not found: nope.csv", self.errors(source={"type": "csv", "path": "nope.csv"}))
        self.assertIn("lookup source: config.path is required", self.errors(source={"type": "csv"}))
        self.assertIn("lookup source: schema field 'zzz' is not in the file header", self.errors(source={"type": "csv", "path": "c.csv", "schema": {"zzz": "integer"}}))

    def test_an_override_is_not_allowed_for_a_file(self):
        self.assertIn("only works with a database lookup source", self.errors(override="SELECT 1"))

    def test_the_lookup_columns_are_reported_even_while_the_input_is_missing(self):
        from engine.analysis import analyze_spec
        self.files(**{"c.csv": CUSTOMERS})
        spec = {"spec_version": "1.0", "nodes": [node("l", "lookup", **lookup_cfg()), tgt("t")], "edges": [link("l", "t")]}
        res = analyze_spec(spec, str(self.tmp))
        self.assertFalse(res["valid"])
        self.assertIn("[l] has no input connected", res["errors"])
        self.assertEqual(res["meta"]["l"], {"lookup_fields": ["id", "name", "tier"], "source_type": "csv"})

    def test_a_source_problem_is_reported_even_while_the_input_is_missing(self):
        from engine.analysis import analyze_spec
        spec = {"spec_version": "1.0", "nodes": [node("l", "lookup", **lookup_cfg(source={"type": "csv", "path": "gone.csv"})), tgt("t")], "edges": [link("l", "t")]}
        res = analyze_spec(spec, str(self.tmp))
        self.assertIn("[l] lookup source: File not found: gone.csv", res["errors"])

    def test_a_lookup_file_with_unreadable_rows_stops_the_run(self):
        res = self.lookup(customers="id,name,tier\nx,Ann,GOLD\n1,Bob,S\n", source={"type": "csv", "path": "c.csv", "schema": CUST_TYPES})
        self.assertEqual(res["status"], "failed", res)
        self.assertIn("lookup source has 1 row(s) that cannot be read", res["error"])

    def test_the_lookup_is_held_in_memory_within_the_limit(self):
        self.files(**{"o.csv": ORDERS, "c.csv": CUSTOMERS})
        res = self.run_it([src("s", "o.csv", ORD_TYPES), node("l", "lookup", **lookup_cfg()), tgt("t")], [link("s", "l"), link("l", "t")], settings={"max_buffered_rows": 3})
        self.assertEqual(res["status"], "failed")
        self.assertIn("lookup source has more than 3 rows", res["error"])


# ------------------------------------------------------------------------------------------- PostgreSQL (simulated)
PG_CFG = {"type": "postgres", "host": "h", "port": 5432, "database": "d", "user": "u", "password": "x", "sslmode": "prefer"}
PG_ROWS = [(1, "Ann", "GOLD"), (2, "Bob", "SILVER"), (3, "Cy", None)]


class FakeCursor:
    def __init__(self, conn): self.conn = conn
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=None): self.conn.executed.append(sql); self.rows = list(PG_ROWS)
    def fetchmany(self, n): out, self.rows = self.rows[:n], self.rows[n:]; return out


class FakeConn:
    def __init__(self): self.executed, self.closed = [], False
    def cursor(self, name=None): return FakeCursor(self)
    def close(self): self.closed = True


class PostgresLookup(LookupBase):
    def setUp(self):
        super().setUp()
        self.described, self.conn = [], FakeConn()
        self.fail_with = None

        def describe(cfg, sql):
            self.described.append(sql)
            if self.fail_with:
                raise RuntimeError(self.fail_with)
            return ["id", "name", "tier"]
        p1 = mock.patch("engine.connectors.postgres.describe", describe)
        p2 = mock.patch("engine.connectors.postgres.connect_ro", lambda cfg: self.conn)
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def pg(self, **over):
        self.files(**{"o.csv": ORDERS})
        cfg = lookup_cfg(source={"type": "postgres", "connection": "dwh", "object": "public.customers"}, **over)
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg), tgt("t")], "edges": [link("s", "l"), link("l", "t")]}
        return run_spec(spec, None, str(self.tmp), connections=lambda name: dict(PG_CFG) if name == "dwh" else (_ for _ in ()).throw(KeyError(name)))

    def test_a_table_lookup_reads_the_table_read_only_and_adds_the_fields(self):
        self.ok(self.pg())
        self.assertEqual(self.rows(), [("10", "Ann"), ("11", "Bob"), ("12", ""), ("13", ""), ("14", "Cy")])
        self.assertIn('FROM "public"."customers"', self.conn.executed[0])
        self.assertTrue(self.conn.closed)

    def test_an_override_replaces_the_table(self):
        self.ok(self.pg(override="SELECT id, name, tier FROM public.customers WHERE active;  "))
        self.assertIn("SELECT id, name, tier FROM public.customers WHERE active\n) AS _dfx_lkp", self.conn.executed[0])
        self.assertNotIn('"public"."customers"', self.conn.executed[0])

    def test_a_trailing_comment_cannot_swallow_the_closing_bracket(self):
        self.ok(self.pg(override="SELECT * FROM t -- latest only"))
        self.assertIn("-- latest only\n) AS _dfx_lkp", self.conn.executed[0])

    def test_bad_overrides_are_explained_before_the_database_is_asked(self):
        for sql, word in {"DELETE FROM t": "only a SELECT statement", "SELECT 1; SELECT 2": "only one statement", "SELECT (1": "never closed"}.items():
            with self.subTest(sql=sql):
                res = self.pg(override=sql)
                self.assertEqual(res["status"], "failed")
                self.assertTrue(any(m.startswith("[l] lookup override: ") and word in m for m in res["validation_errors"]), res["validation_errors"])
        self.assertEqual(self.described, [])

    def test_the_databases_own_complaint_is_passed_on(self):
        self.fail_with = 'column "nope" does not exist'
        res = self.pg(override="SELECT nope FROM t")
        self.assertIn('[l] lookup override: the database rejected the query: column "nope" does not exist', res["validation_errors"])
        res = self.pg()
        self.assertTrue(any(m.startswith("[l] lookup source: the database rejected the query") for m in res["validation_errors"]), res)

    def test_a_blank_override_means_use_the_table_and_no_table_means_say_so(self):
        self.ok(self.pg(override="   "))
        self.files(**{"o.csv": ORDERS})
        cfg = lookup_cfg(source={"type": "postgres", "connection": "dwh"})
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg), tgt("t")], "edges": [link("s", "l"), link("l", "t")]}
        res = run_spec(spec, None, str(self.tmp), connections=lambda name: dict(PG_CFG))
        self.assertIn("[l] lookup source: choose a table (schema.table) or write a Lookup override", res["validation_errors"])

    def test_a_missing_connection_is_named(self):
        self.files(**{"o.csv": ORDERS})
        cfg = lookup_cfg(source={"type": "postgres", "connection": "nope", "object": "public.customers"})
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg), tgt("t")], "edges": [link("s", "l"), link("l", "t")]}
        res = run_spec(spec, None, str(self.tmp), connections=lambda name: (_ for _ in ()).throw(KeyError(name)))
        self.assertIn("[l] connection 'nope' not found", res["validation_errors"])

    def test_duplicate_column_names_need_aliases(self):
        with mock.patch("engine.connectors.postgres.describe", lambda cfg, sql: ["id", "id"]):
            res = self.pg(override="SELECT a.id, b.id FROM a JOIN b ON true")
        self.assertTrue(any("duplicate column names; give them aliases" in m for m in res["validation_errors"]), res)

    def test_the_lookup_columns_are_reported_for_the_designer(self):
        from engine.analysis import analyze_spec
        spec = {"spec_version": "1.0", "nodes": [node("l", "lookup", **lookup_cfg(source={"type": "postgres", "connection": "dwh", "object": "public.customers"})), tgt("t")], "edges": [link("l", "t")]}
        res = analyze_spec(spec, str(self.tmp), lambda name: dict(PG_CFG))
        self.assertEqual(res["meta"]["l"], {"lookup_fields": ["id", "name", "tier"], "source_type": "postgres"})


# ------------------------------------------------------------------------------------------- MySQL (simulated)
MY_CFG = {"type": "mysql", "host": "h", "port": 3306, "database": "d", "user": "u", "password": "x", "sslmode": "disable"}


class MyCursor:
    def __init__(self, conn): self.conn = conn
    def execute(self, sql, params=None): self.conn.executed.append(sql); self.rows = list(PG_ROWS)
    def fetchmany(self, n): out, self.rows = self.rows[:n], self.rows[n:]; return out


class MyConn:
    def __init__(self): self.executed, self.closed = [], False


class MySqlLookup(LookupBase):
    """The same Lookup, pointed at a MySQL connection: nothing in it is specific to one database."""
    def setUp(self):
        super().setUp()
        self.described, self.conn = [], MyConn()
        def describe(cfg, sql):
            self.described.append(sql)
            return ["id", "name", "tier"]
        patches = [mock.patch("engine.connectors.mysql.describe", describe), mock.patch("engine.connectors.mysql.connect_ro", lambda cfg: self.conn),
                   mock.patch("engine.connectors.mysql.stream_cursor", lambda conn: MyCursor(conn)), mock.patch("engine.connectors.mysql.close_quietly", lambda conn: setattr(conn, "closed", True))]
        for p in patches:
            p.start(); self.addCleanup(p.stop)

    def run_my(self, source=None, connections=None, **over):
        self.files(**{"o.csv": ORDERS})
        cfg = lookup_cfg(source=source or {"type": "mysql", "connection": "mydwh", "object": "shop.customers"}, **over)
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg), tgt("t")], "edges": [link("s", "l"), link("l", "t")]}
        return run_spec(spec, None, str(self.tmp), connections=connections or (lambda name: dict(MY_CFG) if name == "mydwh" else (_ for _ in ()).throw(KeyError(name))))

    def test_a_mysql_table_lookup_adds_the_fields_and_reads_with_backtick_names(self):
        self.ok(self.run_my())
        self.assertEqual(self.rows(), [("10", "Ann"), ("11", "Bob"), ("12", ""), ("13", ""), ("14", "Cy")])
        self.assertIn("`shop`.`customers`", self.conn.executed[0])
        self.assertTrue(self.conn.closed)

    def test_a_mysql_override_is_checked_with_mysql_rules(self):
        self.ok(self.run_my(override="SELECT id, name, tier FROM `shop`.`customers` WHERE note <> 'a;b' # latest\n"))
        self.assertIn("# latest", self.conn.executed[0])
        res = self.run_my(override="SELECT 1; DELETE FROM t")
        self.assertTrue(any("lookup override: only one statement" in m for m in res["validation_errors"]), res["validation_errors"])

    def test_a_connection_of_another_type_is_refused_by_name(self):
        res = self.run_my(connections=lambda name: dict(PG_CFG))
        self.assertTrue(any("is type 'postgres', expected 'mysql'" in m for m in res["validation_errors"]), res["validation_errors"])

    def test_the_designer_is_told_the_source_type(self):
        from engine.analysis import analyze_spec
        spec = {"spec_version": "1.0", "nodes": [node("l", "lookup", **lookup_cfg(source={"type": "mysql", "connection": "mydwh", "object": "shop.customers"})), tgt("t")], "edges": [link("l", "t")]}
        res = analyze_spec(spec, str(self.tmp), lambda name: dict(MY_CFG))
        self.assertEqual(res["meta"]["l"], {"lookup_fields": ["id", "name", "tier"], "source_type": "mysql"})

    def test_an_unknown_source_type_lists_what_is_available(self):
        res = self.run_my(source={"type": "oracle", "connection": "x", "object": "a.b"})
        self.assertTrue(any("source.type must be one of ('csv', 'postgres', 'mysql')" in m for m in res["validation_errors"]), res["validation_errors"])
