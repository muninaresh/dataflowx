"""Hash Key, Surrogate Key and Remove Null Rows: the hashing rules, each node end to end through the engine, routing, statistics and validation."""
import hashlib
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from engine import expression as ex
from engine import hashing
from engine.spec import build_plan
from engine.ops import SpecError
from tests.test_transforms import Base, node, src, tgt, edge

PEOPLE = "id,name,email,phone\n1,Ann,ann@x.com,111\n2,Bob,,222\n3,,,\n4,Di,di@x.com,\n5,,,555\n"
PEOPLE_TYPES = {"id": "integer"}


def redge(a, b, port="in"):
    return {"from": f"{a}.rejected", "to": f"{b}.{port}"}


class HashingRules(unittest.TestCase):
    def test_known_value_matches_plain_sha256_of_the_documented_payload(self):
        self.assertEqual(hashing.hash_hex(["a", "b"]), hashlib.sha256(b"1:a|1:b").hexdigest())
        self.assertEqual(hashing.hash_hex(["a", None]), hashlib.sha256(b"1:a|N").hexdigest())

    def test_same_values_same_hash_and_order_matters(self):
        self.assertEqual(hashing.hash_hex(["x", 1]), hashing.hash_hex(["x", 1]))
        self.assertNotEqual(hashing.hash_hex(["x", "y"]), hashing.hash_hex(["y", "x"]))

    def test_value_boundaries_cannot_blur(self):
        self.assertNotEqual(hashing.hash_hex(["ab", "c"]), hashing.hash_hex(["a", "bc"]))
        self.assertNotEqual(hashing.hash_hex(["a|1:b"]), hashing.hash_hex(["a", "b"]))

    def test_null_is_not_the_empty_text_unless_asked(self):
        self.assertNotEqual(hashing.hash_hex([None]), hashing.hash_hex([""]))
        self.assertNotEqual(hashing.hash_hex([None, "a"]), hashing.hash_hex(["a", None]))
        self.assertEqual(hashing.hash_hex([None], null_handling="empty"), hashing.hash_hex([""], null_handling="empty"))
        self.assertEqual(hashing.hash_hex([None], null_handling="empty"), hashing.hash_hex([""]))

    def test_numbers_hash_by_value_not_by_python_type(self):
        same = [1, Decimal("1"), Decimal("1.00"), 1.0, True and 1, "1", Decimal("1E+0")]
        self.assertEqual(len({hashing.hash_hex([v]) for v in same}), 1)
        self.assertEqual(len({hashing.hash_hex([v]) for v in (Decimal("100.50"), 100.5, Decimal("100.5"), "100.5")}), 1)
        self.assertEqual(hashing.hash_hex([Decimal("-0.0")]), hashing.hash_hex([0]))
        self.assertNotEqual(hashing.hash_hex([Decimal("1.5")]), hashing.hash_hex([Decimal("1.50001")]))
        self.assertEqual(hashing.canonical_text(Decimal("1E+30")), "1" + "0" * 30)        # exact, never rounded to 28 digits
        self.assertEqual(hashing.canonical_text(0.1), "0.1")

    def test_text_that_looks_like_a_number_is_not_reformatted(self):
        self.assertNotEqual(hashing.hash_hex(["1.50"]), hashing.hash_hex([Decimal("1.5")]))

    def test_booleans_dates_timestamps_bytes(self):
        self.assertEqual(hashing.canonical_text(True), "true")
        self.assertEqual(hashing.canonical_text(date(2024, 3, 31)), "2024-03-31")
        self.assertEqual(hashing.canonical_text(datetime(2024, 3, 31, 14, 5, 9)), "2024-03-31T14:05:09")
        aware = datetime(2024, 3, 31, 19, 35, 9, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.assertEqual(hashing.canonical_text(aware), "2024-03-31T14:05:09")                # time zones are converted to UTC
        self.assertEqual(hashing.canonical_text(b"\x01\xff"), "01ff")
        self.assertNotEqual(hashing.hash_hex([True]), hashing.hash_hex([1]))                  # true is not 1

    def test_unicode_is_normalised_and_options_apply(self):
        self.assertEqual(hashing.hash_hex(["é"]), hashing.hash_hex(["é"]))
        self.assertEqual(hashing.hash_hex(["  a "], trim=True), hashing.hash_hex(["a"]))
        self.assertNotEqual(hashing.hash_hex(["  a "]), hashing.hash_hex(["a"]))
        self.assertEqual(hashing.hash_hex(["ABC"], case_sensitive=False), hashing.hash_hex(["abc"]))
        self.assertNotEqual(hashing.hash_hex(["ABC"]), hashing.hash_hex(["abc"]))

    def test_salt_and_algorithm(self):
        self.assertNotEqual(hashing.hash_hex(["a"], salt="s1"), hashing.hash_hex(["a"], salt="s2"))
        self.assertEqual(len(hashing.hash_hex(["a"])), 64)
        self.assertEqual(len(hashing.hash_hex(["a"], algorithm="sha512")), 128)
        self.assertEqual(len(hashing.hash_hex(["a"], algorithm="sha384")), 96)

    def test_integer_hash_is_non_negative_63_bit_and_stable(self):
        n = hashing.hash_int(["a", "b"])
        self.assertEqual(n, hashing.hash_int(["a", "b"]))
        self.assertTrue(0 <= n < 2 ** 63)
        self.assertEqual(n, int(hashing.hash_hex(["a", "b"])[:16], 16) >> 1)


class HashExpressionFunction(unittest.TestCase):
    def test_matches_the_engine_rules(self):
        ev = lambda text, row=None: ex.evaluate(ex.parse(text), row or {}, {})
        self.assertEqual(ev("HASH_KEY('a', 'b')"), hashing.hash_hex(["a", "b"]))
        self.assertEqual(ev("HASH_KEY(A, B)", {"A": "x", "B": None}), hashing.hash_hex(["x", None]))
        self.assertEqual(ev("HASH_KEY(NULL)"), hashing.hash_hex([None]))
        self.assertEqual(ev("HASH_KEY(1.50)"), hashing.hash_hex([Decimal("1.5")]))
        with self.assertRaises(ex.ExpressionError):
            ex.parse("HASH_KEY()")


class HashKeyNode(Base):
    def run_hash(self, config, csv=PEOPLE, types=PEOPLE_TYPES, **kw):
        self.files(**{"p.csv": csv})
        return self.run_it([src("p", "p.csv", types), node("h", "hash_key", **config), tgt("t")], [edge("p", "h"), edge("h", "t")], **kw)

    def test_selected_columns_add_a_sha256_hex_key(self):
        res = self.run_hash({"output": "KEY", "scope": "columns", "columns": ["id", "name"]})
        self.assertEqual(res["status"], "succeeded", res)
        rows = self.read()
        self.assertEqual(list(rows[0]), ["id", "name", "email", "phone", "KEY"])
        self.assertEqual(rows[0]["KEY"], hashlib.sha256(b"1:1|3:Ann").hexdigest())
        self.assertEqual(len({r["KEY"] for r in rows}), 5)
        self.assertTrue(res["balanced"])
        self.assertEqual(res["nodes"]["h"]["details"]["hashed_fields"], 2)

    def test_identical_values_give_identical_keys_across_rows_and_runs(self):
        csv = "a,b\nx,1\nx,1\ny,1\n"
        cfg = {"output": "K", "columns": ["a", "b"]}
        self.run_hash(cfg, csv, {"b": "integer"})
        first = [r["K"] for r in self.read()]
        self.assertEqual(first[0], first[1])
        self.assertNotEqual(first[0], first[2])
        self.run_hash(cfg, csv, {"b": "integer"})
        self.assertEqual([r["K"] for r in self.read()], first)

    def test_columns_hash_in_the_order_you_list_them(self):
        self.run_hash({"output": "K", "columns": ["id", "name"]})
        a = [r["K"] for r in self.read()]
        self.run_hash({"output": "K", "columns": ["name", "id"]})
        self.assertNotEqual(a, [r["K"] for r in self.read()])

    def test_nulls_are_hashed_consistently(self):
        res = self.run_hash({"output": "K", "columns": ["email"]})
        rows = self.read()
        self.assertEqual(rows[1]["K"], hashing.hash_hex([None]))               # NULL is its own value, not an error
        self.assertEqual(rows[1]["K"], rows[2]["K"])
        self.assertEqual(res["rejected_total"], 0)
        self.run_hash({"output": "K", "columns": ["email"], "null_handling": "empty"})
        self.assertEqual(self.read()[1]["K"], hashing.hash_hex([""]))

    def test_entire_row_hash_ignores_the_field_order_and_excludes_what_you_say(self):
        self.run_hash({"output": "RH", "scope": "row"})
        base = {r["id"]: r["RH"] for r in self.read()}
        self.assertEqual(len(set(base.values())), 5)
        reordered = "phone,email,name,id\n111,ann@x.com,Ann,1\n222,,Bob,2\n,,,3\n,di@x.com,Di,4\n555,,,5\n"
        self.run_hash({"output": "RH", "scope": "row"}, reordered)
        self.assertEqual({r["id"]: r["RH"] for r in self.read()}, base)
        self.run_hash({"output": "RH", "scope": "row", "exclude": ["id"]})
        no_id = {r["id"]: r["RH"] for r in self.read()}
        self.assertEqual(no_id["3"], hashing.hash_hex([None, None, None]))                     # email, name, phone are all NULL on row 3
        self.assertNotEqual(no_id, base)
        self.run_hash({"output": "RH", "scope": "row", "exclude": ["id"]}, "id,name,email,phone\n9,Ann,ann@x.com,111\n")
        self.assertEqual(self.read()[0]["RH"], no_id["1"])                       # a different id, the same row hash without it

    def test_row_scope_and_column_scope_are_different_keys(self):
        self.run_hash({"output": "K", "scope": "row"})
        row_hash = [r["K"] for r in self.read()]
        self.run_hash({"output": "K", "scope": "columns", "columns": ["id", "name", "email", "phone"]})
        self.assertNotEqual(row_hash, [r["K"] for r in self.read()])   # row scope sorts the fields by name: email, id, name, phone

    def test_entire_row_hash_equals_selected_hash_over_the_sorted_names(self):
        self.run_hash({"output": "K", "scope": "row"})
        row_hash = [r["K"] for r in self.read()]
        self.run_hash({"output": "K", "scope": "columns", "columns": ["email", "id", "name", "phone"]})
        self.assertEqual(row_hash, [r["K"] for r in self.read()])

    def test_output_type_integer_and_string_length(self):
        self.run_hash({"output": "K", "columns": ["id"], "type": "integer"})
        for r in self.read():
            self.assertTrue(0 <= int(r["K"]) < 2 ** 63)
        self.run_hash({"output": "K", "columns": ["id"], "length": 16})
        self.assertTrue(all(len(r["K"]) == 16 for r in self.read()))
        self.run_hash({"output": "K", "columns": ["id"], "algorithm": "sha512"})
        self.assertTrue(all(len(r["K"]) == 128 for r in self.read()))

    def test_salt_trim_and_case_options(self):
        csv = "n\n Ann\nann \nANN\n"
        self.run_hash({"output": "K", "columns": ["n"], "trim": True, "case_sensitive": False}, csv, {})
        keys = {r["K"] for r in self.read()}
        self.assertEqual(len(keys), 1)
        self.run_hash({"output": "K", "columns": ["n"]}, csv, {})
        self.assertEqual(len({r["K"] for r in self.read()}), 3)

    def test_matches_the_expression_function(self):
        self.files(**{"p.csv": PEOPLE})
        exp = node("e", "expression", ports=[{"name": "id", "input": True, "output": True}, {"name": "name", "input": True, "output": True},
                                             {"name": "EXPR_KEY", "output": True, "expr": "HASH_KEY(id, name)"}])
        res = self.run_it([src("p", "p.csv", PEOPLE_TYPES), exp, node("h", "hash_key", output="KEY", columns=["id", "name"]), tgt("t")],
                          [edge("p", "e"), edge("e", "h"), edge("h", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        for r in self.read():
            self.assertEqual(r["EXPR_KEY"], r["KEY"])

    def test_hash_key_output_can_feed_a_later_expression_and_filter(self):
        self.files(**{"p.csv": PEOPLE})
        res = self.run_it([src("p", "p.csv", PEOPLE_TYPES), node("h", "hash_key", output="K", columns=["id"]),
                           node("f", "filter", condition="LENGTH(K) = 64 AND id > 3"), tgt("t")], [edge("p", "h"), edge("h", "f"), edge("f", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["id"] for r in self.read()], ["4", "5"])

    def test_batches_do_not_change_the_result(self):
        self.run_hash({"output": "K", "columns": ["id", "name"]})
        whole = self.read()
        self.run_hash({"output": "K", "columns": ["id", "name"]}, batch_size=2)
        self.assertEqual(self.read(), whole)

    def test_validation_messages(self):
        cases = [
            ({"output": "K"}, "needs at least one field"),
            ({"output": "K", "columns": ["nope"]}, "'nope' does not exist upstream"),
            ({"output": "K", "columns": ["id", "id"]}, "more than once"),
            ({"output": "id", "columns": ["name"]}, "already exists"),
            ({"output": "1bad", "columns": ["id"]}, "valid new field name"),
            ({"columns": ["id"]}, "valid new field name"),
            ({"output": "K", "columns": ["id"], "type": "decimal"}, "config.type"),
            ({"output": "K", "columns": ["id"], "scope": "table"}, "config.scope"),
            ({"output": "K", "columns": ["id"], "algorithm": "md5"}, "config.algorithm"),
            ({"output": "K", "columns": ["id"], "null_handling": "zero"}, "config.null_handling"),
            ({"output": "K", "columns": ["id"], "length": 4}, "config.length"),
            ({"output": "K", "columns": ["id"], "type": "integer", "length": 16}, "only applies to type 'string'"),
            ({"output": "K", "scope": "row", "columns": ["id"]}, "remove config.columns"),
            ({"output": "K", "columns": ["id"], "exclude": ["name"]}, "only applies to scope 'row'"),
            ({"output": "K", "scope": "row", "exclude": ["id", "name", "email", "phone"]}, "nothing to hash"),
            ({"output": "K", "scope": "row", "exclude": ["zzz"]}, "'zzz' does not exist"),
            ({"output": "K", "columns": ["id"], "trim": "yes"}, "config.trim"),
        ]
        for cfg, text in cases:
            res = self.run_hash(cfg)
            self.assertEqual(res["status"], "failed", cfg)
            self.assertTrue(any(text in m and m.startswith("[h]") for m in res["validation_errors"]), (cfg, res["validation_errors"]))


class SurrogateKeyNode(Base):
    def run_sk(self, config, nodes_before=(), edges_before=()):
        self.files(**{"p.csv": PEOPLE})
        nodes = [src("p", "p.csv", PEOPLE_TYPES), *nodes_before, node("k", "surrogate_key", **config), tgt("t")]
        prev = nodes_before[-1]["id"] if nodes_before else "p"
        return self.run_it(nodes, [*edges_before, edge(prev, "k"), edge("k", "t")])

    def test_default_sequence_from_one(self):
        res = self.run_sk({"output": "SK"})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["SK"] for r in self.read()], ["1", "2", "3", "4", "5"])
        self.assertEqual(res["nodes"]["k"]["details"], {"first_key": 1, "last_key": 5})
        self.assertTrue(res["balanced"])

    def test_start_and_step_including_negative(self):
        self.run_sk({"output": "SK", "start": 100, "step": 10})
        self.assertEqual([r["SK"] for r in self.read()], ["100", "110", "120", "130", "140"])
        self.run_sk({"output": "SK", "start": 0, "step": -1})
        self.assertEqual([r["SK"] for r in self.read()], ["0", "-1", "-2", "-3", "-4"])

    def test_string_keys_with_prefix_and_width(self):
        self.run_sk({"output": "SK", "type": "string", "prefix": "CUST-", "width": 5, "start": 7})
        self.assertEqual([r["SK"] for r in self.read()][:2], ["CUST-00007", "CUST-00008"])

    def test_no_gaps_for_rows_removed_before_it(self):
        flt = node("f", "filter", condition="id <> 2 AND id <> 4")
        res = self.run_sk({"output": "SK"}, [flt], [edge("p", "f")])
        self.assertEqual([(r["id"], r["SK"]) for r in self.read()], [("1", "1"), ("3", "2"), ("5", "3")])
        self.assertTrue(res["balanced"])

    def test_numbers_continue_across_batches_and_restart_each_run(self):
        self.files(**{"p.csv": PEOPLE})
        spec = [src("p", "p.csv", PEOPLE_TYPES), node("k", "surrogate_key", output="SK"), tgt("t")]
        for _ in range(2):
            self.run_it(spec, [edge("p", "k"), edge("k", "t")], batch_size=2)
            self.assertEqual([r["SK"] for r in self.read()], ["1", "2", "3", "4", "5"])

    def test_validation_messages(self):
        cases = [({}, "valid new field name"), ({"output": "id"}, "already exists"), ({"output": "S", "step": 0}, "cannot be 0"),
                 ({"output": "S", "start": "1"}, "config.start"), ({"output": "S", "step": 1.5}, "config.step"), ({"output": "S", "type": "decimal"}, "config.type"),
                 ({"output": "S", "prefix": "A"}, "only applies to type 'string'"), ({"output": "S", "type": "string", "width": 0}, "config.width"),
                 ({"output": "S", "width": 4}, "only applies to type 'string'")]
        for cfg, text in cases:
            res = self.run_sk(cfg)
            self.assertEqual(res["status"], "failed", cfg)
            self.assertTrue(any(text in m for m in res["validation_errors"]), (cfg, res["validation_errors"]))


class RemoveNullRowsNode(Base):
    COLS = ["name", "email", "phone"]

    def setUp(self):
        super().setUp()
        self.files(**{"p.csv": PEOPLE})

    def run_rn(self, config, extra_nodes=(), extra_edges=(), source=None, **kw):
        nodes = [source or src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", **config), tgt("t"), *extra_nodes]
        return self.run_it(nodes, [edge("p", "n"), edge("n", "t"), *extra_edges], **kw)

    def ids(self, path="out.csv"):
        return [r["id"] for r in self.read(path)]

    def test_remove_when_any_selected_column_is_null(self):
        res = self.run_rn({"columns": self.COLS, "remove_when": "any"})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids(), ["1"])
        n = res["nodes"]["n"]
        self.assertEqual((n["rows_in"], n["rows_out"], n["filtered"], n["rejected"]), (5, 1, 4, 0))
        self.assertTrue(res["balanced"], res["nodes"])

    def test_remove_when_all_selected_columns_are_null(self):
        res = self.run_rn({"columns": self.COLS, "remove_when": "all"})
        self.assertEqual(self.ids(), ["1", "2", "4", "5"])
        self.assertEqual(res["nodes"]["n"]["filtered"], 1)
        self.assertTrue(res["balanced"])

    def test_only_the_selected_columns_are_checked(self):
        self.run_rn({"columns": ["name"]})
        self.assertEqual(self.ids(), ["1", "2", "4"])
        self.run_rn({"columns": ["email", "phone"], "remove_when": "all"})
        self.assertEqual(self.ids(), ["1", "2", "4", "5"])

    def test_default_is_any_and_discard(self):
        self.run_rn({"columns": ["phone"]})
        self.assertEqual(self.ids(), ["1", "2", "5"])

    def test_statistics_show_removed_rows_and_nulls_per_column(self):
        res = self.run_rn({"columns": self.COLS})
        d = res["nodes"]["n"]["details"]
        self.assertEqual((d["rows_checked"], d["rows_kept"], d["rows_removed"], d["rows_routed"]), (5, 1, 4, 0))
        self.assertEqual((d["nulls_in_name"], d["nulls_in_email"], d["nulls_in_phone"]), (2, 3, 2))

    def test_blank_text_is_only_null_when_asked(self):
        raw = {"id": "p", "type": "csv_source", "config": {"path": "p.csv", "schema": PEOPLE_TYPES, "empty_as_null": False}}
        self.run_rn({"columns": ["name"]}, source=raw)
        self.assertEqual(self.ids(), ["1", "2", "3", "4", "5"])                    # '' is text, not NULL
        res = self.run_rn({"columns": ["name"], "blank_as_null": True}, source=raw)
        self.assertEqual(self.ids(), ["1", "2", "4"])
        self.assertEqual(res["nodes"]["n"]["details"]["nulls_in_name"], 2)
        self.files(**{"p.csv": "id,name\n1,   \n2,x\n"})
        self.run_rn({"columns": ["name"], "blank_as_null": True}, source={"id": "p", "type": "csv_source", "config": {"path": "p.csv", "schema": PEOPLE_TYPES, "empty_as_null": False}})
        self.assertEqual(self.ids(), ["2"])

    def test_route_sends_removed_rows_to_the_rejected_output(self):
        res = self.run_rn({"columns": self.COLS, "rejected_rows": "route"}, [tgt("bad", "bad.csv")], [redge("n", "bad")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids(), ["1"])
        self.assertEqual(self.ids("bad.csv"), ["2", "3", "4", "5"])
        n = res["nodes"]["n"]
        self.assertEqual((n["rows_in"], n["rows_out"], n["filtered"], n["rejected"], n["details"]["rows_routed"]), (5, 1, 0, 0, 4))
        self.assertEqual(res["rejected_total"], 0)
        self.assertEqual(res["nodes"]["bad"]["written"], 4)
        self.assertTrue(res["balanced"], res["nodes"])

    def test_route_in_small_batches_keeps_every_row_and_order(self):
        res = self.run_rn({"columns": self.COLS, "remove_when": "any", "rejected_rows": "route"}, [tgt("bad", "bad.csv")], [redge("n", "bad")], batch_size=2)
        self.assertEqual(self.ids(), ["1"])
        self.assertEqual(self.ids("bad.csv"), ["2", "3", "4", "5"])
        self.assertTrue(res["balanced"])

    def test_rejected_output_can_go_through_further_transformations(self):
        extra = [node("s", "sorter", keys=[{"field": "id", "order": "desc"}]), node("hk", "hash_key", output="BAD_KEY", columns=["id"]), tgt("bad", "bad.csv")]
        res = self.run_rn({"columns": self.COLS, "rejected_rows": "route"}, extra, [redge("n", "s"), edge("s", "hk"), edge("hk", "bad")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids("bad.csv"), ["5", "4", "3", "2"])
        self.assertIn("BAD_KEY", self.read("bad.csv")[0])
        self.assertTrue(res["balanced"])

    def test_good_rows_can_fan_out_while_rejected_rows_are_routed(self):
        extra = [tgt("t2", "copy.csv"), tgt("bad", "bad.csv")]
        res = self.run_rn({"columns": ["email"], "rejected_rows": "route"}, extra, [edge("n", "t2"), redge("n", "bad")], batch_size=1)
        self.assertEqual(self.ids(), self.ids("copy.csv"))
        self.assertEqual(sorted(self.ids() + self.ids("bad.csv")), ["1", "2", "3", "4", "5"])
        self.assertTrue(res["balanced"])

    def test_both_outputs_can_be_stacked_again_by_a_union(self):
        nodes = [src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", columns=self.COLS, rejected_rows="route"), node("u", "union"), tgt("t")]
        res = self.run_it(nodes, [edge("p", "n"), edge("n", "u"), redge("n", "u"), edge("u", "t")], batch_size=2)
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(sorted(self.ids()), ["1", "2", "3", "4", "5"])
        self.assertTrue(res["balanced"], res["nodes"])

    def test_buffer_limit_stops_a_run_where_one_output_waits_too_long(self):
        extra = [tgt("bad", "bad.csv")]
        nodes = [src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", columns=["name"], rejected_rows="route"),
                 node("s", "sorter", keys=[{"field": "id"}]), tgt("t"), *extra]
        # the sorter holds the good branch until it has every row, so the rejected rows pile up behind it; with a tiny limit the run stops with a clear message
        res = self.run_it(nodes, [edge("p", "n"), edge("n", "s"), edge("s", "t"), redge("n", "bad")], settings={"max_buffered_rows": 1}, batch_size=5)
        self.assertEqual(res["status"], "failed")

    def test_reject_mode_counts_rows_as_rejected_with_a_reason_and_a_reject_file(self):
        res = self.run_rn({"columns": self.COLS, "rejected_rows": "reject"}, settings={"rejects_path": "rej.csv"})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertEqual(self.ids(), ["1"])
        n = res["nodes"]["n"]
        self.assertEqual((n["rejected"], n["filtered"]), (4, 0))
        self.assertEqual(res["rejected_total"], 4)
        self.assertEqual({r["code"] for r in res["rejects_sample"]}, {"NULL_ROW"})
        messages = " | ".join(r["message"] for r in res["rejects_sample"])
        self.assertIn("NULL in name, email, phone", messages)
        self.assertIn("NULL in phone", messages)
        rows = self.read("rej.csv")
        self.assertEqual(len(rows), 4)
        self.assertEqual(json.loads(rows[0]["row_json"])["id"], 2)
        self.assertTrue(res["balanced"])

    def test_reject_mode_follows_the_error_policy(self):
        res = self.run_rn({"columns": self.COLS, "rejected_rows": "reject"}, settings={"error_policy": "fail"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("NULL_ROW", res["error"])
        res = self.run_rn({"columns": self.COLS, "rejected_rows": "reject"}, settings={"max_errors": 2})
        self.assertEqual(res["status"], "failed")

    def test_nothing_is_removed_when_no_nulls(self):
        self.files(**{"p.csv": "id,name\n1,a\n2,b\n"})
        res = self.run_rn({"columns": ["name"]})
        self.assertEqual(self.ids(), ["1", "2"])
        self.assertEqual(res["nodes"]["n"]["details"]["rows_removed"], 0)

    def test_empty_input(self):
        self.files(**{"p.csv": "id,name\n"})
        res = self.run_rn({"columns": ["name"]})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids(), [])
        self.assertTrue(res["balanced"])

    def test_fields_pass_through_unchanged(self):
        self.run_rn({"columns": ["name"]})
        self.assertEqual(list(self.read()[0]), ["id", "name", "email", "phone"])

    def test_validation_messages(self):
        for cfg, text in [({}, "needs at least one field"), ({"columns": []}, "needs at least one field"), ({"columns": ["nope"]}, "'nope' does not exist upstream"),
                          ({"columns": ["name", "name"]}, "more than once"), ({"columns": "name"}, "list of field names"),
                          ({"columns": ["name"], "remove_when": "some"}, "config.remove_when"), ({"columns": ["name"], "rejected_rows": "bin"}, "config.rejected_rows"),
                          ({"columns": ["name"], "blank_as_null": "yes"}, "config.blank_as_null")]:
            res = self.run_rn(cfg)
            self.assertEqual(res["status"], "failed", cfg)
            self.assertTrue(any(text in m and m.startswith("[n]") for m in res["validation_errors"]), (cfg, res["validation_errors"]))

    def test_route_needs_the_rejected_output_linked_and_the_other_way_round(self):
        res = self.run_rn({"columns": ["name"], "rejected_rows": "route"})
        self.assertTrue(any("link the 'rejected' output" in m for m in res["validation_errors"]), res)
        res = self.run_rn({"columns": ["name"], "rejected_rows": "discard"}, [tgt("bad", "bad.csv")], [redge("n", "bad")])
        self.assertTrue(any("nothing would arrive there" in m for m in res["validation_errors"]), res)
        res = self.run_rn({"columns": ["name"], "rejected_rows": "reject"}, [tgt("bad", "bad.csv")], [redge("n", "bad")])
        self.assertTrue(any("nothing would arrive there" in m for m in res["validation_errors"]), res)

    def test_the_out_output_must_still_be_linked(self):
        nodes = [src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", columns=["name"], rejected_rows="route"), tgt("bad", "bad.csv")]
        res = self.run_it(nodes, [edge("p", "n"), redge("n", "bad")])
        self.assertTrue(any("'out' output is not linked" in m for m in res["validation_errors"]), res)

    def test_other_nodes_have_no_rejected_output(self):
        res = self.run_it([src("p", "p.csv", PEOPLE_TYPES), node("f", "filter", condition="id > 0"), tgt("t")], [edge("p", "f"), {"from": "f.rejected", "to": "t.in"}])
        self.assertTrue(any("only an 'out' output" in m for m in res["validation_errors"]), res)
        res = self.run_it([src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", columns=["name"]), tgt("t")], [edge("p", "n"), {"from": "n.nope", "to": "t.in"}])
        self.assertTrue(any("has no output 'nope'" in m and "['out', 'rejected']" in m for m in res["validation_errors"]), res)

    def test_field_lists_are_still_reported_when_the_links_are_wrong(self):
        spec = {"spec_version": "1.0", "nodes": [src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", columns=["name"], rejected_rows="route"), tgt("t")],
                "edges": [edge("p", "n"), edge("n", "t")]}
        with self.assertRaises(SpecError) as cm:
            build_plan(spec, str(self.tmp))
        self.assertEqual(cm.exception.fields["n"], ["id", "name", "email", "phone"])

    def test_existing_mappings_without_the_new_nodes_are_unaffected(self):
        res = self.run_it([src("p", "p.csv", PEOPLE_TYPES), node("f", "filter", condition="id > 2"), tgt("t")], [edge("p", "f"), edge("f", "t")])
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(self.ids(), ["3", "4", "5"])


class EndToEnd(Base):
    def test_cleanse_then_key_then_load(self):
        self.files(**{"p.csv": PEOPLE})
        nodes = [src("p", "p.csv", PEOPLE_TYPES), node("n", "remove_null_rows", columns=["name", "email"], remove_when="any", rejected_rows="route"),
                 node("hk", "hash_key", output="ROW_HASH", scope="row"), node("sk", "surrogate_key", output="SK", start=1000),
                 tgt("t"), tgt("bad", "bad.csv")]
        edges = [edge("p", "n"), edge("n", "hk"), edge("hk", "sk"), edge("sk", "t"), redge("n", "bad")]
        res = self.run_it(nodes, edges)
        self.assertEqual(res["status"], "succeeded", res)
        rows = self.read()
        self.assertEqual([(r["id"], r["SK"]) for r in rows], [("1", "1000"), ("4", "1001")])   # row 4 has a name and an email: only its phone is NULL
        self.assertEqual(len(rows[0]["ROW_HASH"]), 64)
        self.assertEqual([r["id"] for r in self.read("bad.csv")], ["2", "3", "5"])
        self.assertTrue(res["balanced"], res["nodes"])
        self.assertEqual(res["node_order"][0], "p")


class SampleMapping(Base):
    def test_sample_mapping_runs_and_is_balanced(self):
        import shutil
        from pathlib import Path
        samples = Path(__file__).resolve().parent.parent / "samples"
        from tests.sample_files import stage_sources
        stage_sources(self.tmp, "customers.csv")
        from engine.runner import run_spec
        res = run_spec(json.loads((samples / "customer_keys.json").read_text()), None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)       # customer 4 has a BALANCE that is not a number
        self.assertTrue(res["balanced"], res["nodes"])
        good, bad = self.read("target_files/customers_keyed.csv"), self.read("target_files/customers_null_rows.csv")
        self.assertEqual([r["CUSTOMER_ID"] for r in good], ["1", "2", "3", "5", "7", "8"])
        self.assertEqual([r["CUSTOMER_ID"] for r in bad], ["6"])
        self.assertEqual([r["CUSTOMER_SK"] for r in good], ["1000", "1001", "1002", "1003", "1004", "1005"])
        self.assertEqual(good[0]["CUSTOMER_HASH"], hashlib.sha256(b"1:1|9:alice rao").hexdigest())
        self.assertEqual(len({r["ROW_HASH"] for r in good}), 6)
        self.assertEqual(res["nodes"]["rmnull_balance"]["details"]["rows_routed"], 1)


if __name__ == "__main__":
    unittest.main()
