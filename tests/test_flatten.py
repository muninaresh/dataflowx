"""Flatten / Explode: nested objects, arrays, empty / null handling, combining arrays, malformed JSON, naming, schema inference, performance."""
import csv
import io
import json
import time
import unittest

from engine import jsonx
from engine.ops import SpecError
from engine.spec import build_plan
from tests.test_transforms import Base, edge, node, src, tgt


def csv_text(rows, header=("id", "doc")):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow([r[0], r[1] if isinstance(r[1], str) or r[1] is None else json.dumps(r[1])])
    return buf.getvalue()


def cols(*paths, **types):
    return [{"path": p, **({"type": types[p]} if p in types else {})} for p in paths]


class FlattenBase(Base):
    def flatten(self, docs, config, **kw):
        """Run docs (list of JSON values or raw text) through Flatten. config gets source=doc. Returns (result, output rows)."""
        self.files(**{"in.csv": csv_text([(i + 1, d) for i, d in enumerate(docs)])})
        cfg = {"source": "doc", **config}
        res = self.run_it([src("s", "in.csv", {"id": "integer"}), node("f", "flatten", **cfg), tgt("t")], [edge("s", "f"), edge("f", "t")], **kw)
        return res, (self.read() if res["status"] != "failed" else [])

    def errors_for(self, config, extra_fields=None):
        self.files(**{"in.csv": csv_text([(1, {})])})
        res = self.run_it([src("s", "in.csv"), node("f", "flatten", **{"source": "doc", **config}), tgt("t")], [edge("s", "f"), edge("f", "t")])
        self.assertEqual(res["status"], "failed", res)
        return res["validation_errors"]


class NestedObjectTests(FlattenBase):
    DOC = {"customer": {"id": 101, "name": "John", "address": {"city": "New York", "country": "USA"}}}

    def test_requirement_example_flattens_to_four_columns(self):
        res, rows = self.flatten([self.DOC], {"columns": cols("customer.id", "customer.name", "customer.address.city", "customer.address.country")})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(rows, [{"id": "1", "doc": json.dumps(self.DOC), "customer_id": "101", "customer_name": "John",
                                 "customer_address_city": "New York", "customer_address_country": "USA"}])
        self.assertTrue(res["balanced"])

    def test_delimiter_prefix_and_rename(self):
        res, rows = self.flatten([self.DOC], {"delimiter": ".", "prefix": "c", "keep_fields": ["id"],
                                              "columns": [{"path": "customer.address.city"}, {"path": "customer.name", "name": "who"}]})
        self.assertEqual(rows, [{"id": "1", "c.customer.address.city": "New York", "who": "John"}])

    def test_deeply_nested_ten_levels(self):
        deep = cur = {}
        for i in range(10):
            cur["n"] = {}
            cur = cur["n"]
        cur["leaf"] = "bottom"
        path = ".".join(["n"] * 10 + ["leaf"])
        res, rows = self.flatten([deep], {"keep_fields": [], "columns": [{"path": path, "name": "leaf"}]})
        self.assertEqual(rows, [{"leaf": "bottom"}])

    def test_root_selects_a_nested_object(self):
        res, rows = self.flatten([self.DOC], {"root": "customer", "keep_fields": ["id"], "columns": cols("id", "address.city")[:0] + [{"path": "name"}, {"path": "address.city", "name": "city"}]})
        self.assertEqual(rows, [{"id": "1", "name": "John", "city": "New York"}])

    def test_missing_and_null_paths_give_null(self):
        res, rows = self.flatten([{"customer": None}, {"other": 1}], {"keep_fields": ["id"], "columns": cols("customer.id", "customer.address.city")})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(rows, [{"id": "1", "customer_id": "", "customer_address_city": ""}, {"id": "2", "customer_id": "", "customer_address_city": ""}])

    def test_types_are_preserved_or_converted(self):
        doc = {"i": 7, "d": 1.50, "b": True, "s": "x", "n": None, "t": "2024-03-31", "obj": {"a": 1}, "num_text": "12"}
        self.files(**{"in.csv": csv_text([(1, doc)])})
        spec_cols = [{"path": "i", "type": "integer"}, {"path": "d", "type": "decimal"}, {"path": "b", "type": "boolean"}, {"path": "t", "type": "date"},
                     {"path": "obj"}, {"path": "num_text", "type": "integer", "name": "num"}, {"path": "n", "type": "string"}]
        plan = build_plan({"spec_version": "1.0", "nodes": [src("s", "in.csv"), node("f", "flatten", source="doc", keep_fields=[], columns=spec_cols), tgt("t")],
                           "edges": [edge("s", "f"), edge("f", "t")]}, str(self.tmp))
        op = plan.ops["f"]
        out = op.process([{"id": 1, "doc": json.dumps(doc)}]).rows[0]
        from datetime import date
        from decimal import Decimal
        self.assertEqual(out, {"i": 7, "d": Decimal("1.50"), "b": True, "t": date(2024, 3, 31), "obj": '{"a":1}', "num": 12, "n": None})
        self.assertIsInstance(out["i"], int)

    def test_value_that_cannot_convert_rejects_the_record(self):
        res, rows = self.flatten([{"a": "x"}, {"a": 5}], {"keep_fields": ["id"], "columns": [{"path": "a", "type": "integer"}]})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertEqual(rows, [{"id": "2", "a": "5"}])
        self.assertEqual(res["rejects_sample"][0]["code"], "JSON_TYPE")

    def test_on_error_null_blanks_only_the_bad_value(self):
        res, rows = self.flatten([{"a": "x", "b": 1}], {"keep_fields": [], "on_error": "null", "columns": [{"path": "a", "type": "integer"}, {"path": "b"}]})
        self.assertEqual(rows, [{"a": "", "b": "1"}])
        self.assertEqual(res["nodes"]["f"]["details"]["values_set_to_null"], 1)


class ExplodeTests(FlattenBase):
    ORDER = {"order_id": 1001, "customer": "John", "items": [{"product": "Laptop", "quantity": 1}, {"product": "Mouse", "quantity": 2}]}

    def test_requirement_example_array_of_objects(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": [], "explode": [{"path": "items"}],
                                                "columns": cols("order_id", "customer", "items.product", "items.quantity") and
                                                [{"path": "order_id"}, {"path": "customer"}, {"path": "items.product", "name": "product"}, {"path": "items.quantity", "name": "quantity"}]})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(rows, [{"order_id": "1001", "customer": "John", "product": "Laptop", "quantity": "1"},
                                {"order_id": "1001", "customer": "John", "product": "Mouse", "quantity": "2"}])
        self.assertEqual((res["nodes"]["f"]["rows_in"], res["nodes"]["f"]["rows_out"]), (1, 2))
        self.assertTrue(res["balanced"])

    def test_parent_columns_are_kept_on_every_row(self):
        res, rows = self.flatten([self.ORDER], {"explode": [{"path": "items", "index_field": "pos"}], "columns": [{"path": "items.product", "name": "product"}]})
        self.assertEqual([(r["id"], r["product"], r["pos"]) for r in rows], [("1", "Laptop", "0"), ("1", "Mouse", "1")])

    def test_array_of_primitives(self):
        res, rows = self.flatten([{"tags": ["a", "b", "c"]}, {"tags": [1, 2]}], {"keep_fields": ["id"], "explode": [{"path": "tags"}], "columns": [{"path": "tags", "name": "tag"}]})
        self.assertEqual([(r["id"], r["tag"]) for r in rows], [("1", "a"), ("1", "b"), ("1", "c"), ("2", "1"), ("2", "2")])

    def test_array_inside_nested_object(self):
        doc = {"order": {"lines": [{"sku": "A"}, {"sku": "B"}]}}
        res, rows = self.flatten([doc], {"keep_fields": ["id"], "explode": [{"path": "order.lines"}], "columns": [{"path": "order.lines.sku", "name": "sku"}]})
        self.assertEqual([r["sku"] for r in rows], ["A", "B"])

    def test_root_that_is_an_array_uses_dollar(self):
        res, rows = self.flatten([[{"p": 1}, {"p": 2}]], {"keep_fields": ["id"], "explode": [{"path": "$"}], "columns": [{"path": "$.p", "name": "p"}]})
        self.assertEqual([r["p"] for r in rows], ["1", "2"])

    def test_array_elements_that_are_objects_can_be_kept_as_json_text(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": [], "explode": [{"path": "items"}], "columns": [{"path": "items", "name": "item"}]})
        self.assertEqual([json.loads(r["item"]) for r in rows], self.ORDER["items"])

    def test_unselected_element_fields_are_left_out(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": [], "explode": [{"path": "items"}], "columns": [{"path": "items.product"}, {"path": "items.quantity", "include": False}]})
        self.assertEqual(list(rows[0]), ["items_product"])

    def test_missing_explode_declaration_gives_a_clear_row_error(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": ["id"], "columns": [{"path": "items.product"}]})
        self.assertEqual(rows, [])
        self.assertEqual(res["rejects_sample"][0]["code"], "JSON_STRUCTURE")
        self.assertIn("explode it", res["rejects_sample"][0]["message"])

    def test_position_index_reads_one_element_without_exploding(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": ["id"], "columns": [{"path": "items.1.product", "name": "second"}]})
        self.assertEqual(rows, [{"id": "1", "second": "Mouse"}])

    def test_explode_target_that_is_not_an_array_is_a_structure_error(self):
        res, rows = self.flatten([{"items": {"a": 1}}], {"explode": [{"path": "items"}], "columns": [{"path": "items.a"}]})
        self.assertEqual(res["rejects_sample"][0]["code"], "JSON_STRUCTURE")


class EmptyNullTests(FlattenBase):
    DOCS = [{"k": 1, "xs": [1, 2]}, {"k": 2, "xs": []}, {"k": 3, "xs": None}, {"k": 4}]

    def run_with(self, **spec):
        res, rows = self.flatten(self.DOCS, {"keep_fields": [], "explode": [{"path": "xs", **spec}], "columns": [{"path": "k"}, {"path": "xs", "name": "x"}]})
        return res, [(r["k"], r["x"]) for r in rows]

    def test_empty_and_null_arrays_drop_the_record_by_default(self):
        res, rows = self.run_with()
        self.assertEqual(rows, [("1", "1"), ("1", "2")])
        d = res["nodes"]["f"]["details"]
        self.assertEqual((d["empty_arrays"], d["null_arrays"], d["records_without_rows"]), (1, 2, 3))
        self.assertTrue(res["balanced"], res["nodes"]["f"])

    def test_keep_preserves_the_parent_with_null_element_values(self):
        res, rows = self.run_with(on_empty="keep", on_null="keep")
        self.assertEqual(rows, [("1", "1"), ("1", "2"), ("2", ""), ("3", ""), ("4", "")])
        self.assertTrue(res["balanced"])

    def test_empty_and_null_can_be_treated_differently(self):
        res, rows = self.run_with(on_empty="keep", on_null="drop")
        self.assertEqual([r[0] for r in rows], ["1", "1", "2"])

    def test_null_elements_kept_or_skipped(self):
        docs = [{"xs": [1, None, 3]}]
        _, rows = self.flatten(docs, {"keep_fields": [], "explode": [{"path": "xs"}], "columns": [{"path": "xs", "name": "x"}]})
        self.assertEqual([r["x"] for r in rows], ["1", "", "3"])
        _, rows = self.flatten(docs, {"keep_fields": [], "null_elements": "skip", "explode": [{"path": "xs"}], "columns": [{"path": "xs", "name": "x"}]})
        self.assertEqual([r["x"] for r in rows], ["1", "3"])

    def test_array_with_only_null_elements_that_are_skipped_counts_as_empty(self):
        _, rows = self.flatten([{"xs": [None]}], {"keep_fields": ["id"], "null_elements": "skip", "explode": [{"path": "xs", "on_empty": "keep"}], "columns": [{"path": "xs", "name": "x"}]})
        self.assertEqual(rows, [{"id": "1", "x": ""}])

    def test_null_object_elements_give_null_columns(self):
        _, rows = self.flatten([{"xs": [{"a": 1}, None]}], {"keep_fields": [], "explode": [{"path": "xs"}], "columns": [{"path": "xs.a", "name": "a"}]})
        self.assertEqual([r["a"] for r in rows], ["1", ""])


class MultipleArrayTests(FlattenBase):
    DOC = {"id": "o", "items": [{"sku": "A", "tags": ["x", "y"]}, {"sku": "B", "tags": []}, {"sku": "C", "tags": ["z"]}],
           "colors": ["red", "blue"]}

    def test_several_arrays_need_an_explicit_combine(self):
        errs = self.errors_for({"columns": cols("a"), "explode": [{"path": "items"}, {"path": "colors"}]})
        self.assertTrue(any("config.combine must say how" in e for e in errs), errs)

    def test_hierarchical_expands_nested_arrays_in_order(self):
        _, rows = self.flatten([self.DOC], {"keep_fields": [], "combine": "hierarchical", "explode": [{"path": "items"}, {"path": "items.tags", "on_empty": "keep"}],
                                            "columns": [{"path": "items.sku", "name": "sku"}, {"path": "items.tags", "name": "tag"}]})
        self.assertEqual([(r["sku"], r["tag"]) for r in rows], [("A", "x"), ("A", "y"), ("B", ""), ("C", "z")])

    def test_hierarchical_drops_parent_element_when_inner_array_is_empty_and_policy_is_drop(self):
        _, rows = self.flatten([self.DOC], {"keep_fields": [], "combine": "hierarchical", "explode": [{"path": "items"}, {"path": "items.tags"}],
                                            "columns": [{"path": "items.sku", "name": "sku"}, {"path": "items.tags", "name": "tag"}]})
        self.assertEqual([(r["sku"], r["tag"]) for r in rows], [("A", "x"), ("A", "y"), ("C", "z")])

    def test_sequential_flattening_with_two_nodes(self):
        self.files(**{"in.csv": csv_text([(1, self.DOC)])})
        first = node("f1", "flatten", source="doc", keep_fields=["id"], explode=[{"path": "items"}], columns=[{"path": "items.sku", "name": "sku"}, {"path": "items", "name": "item"}])
        second = node("f2", "flatten", source="item", keep_fields=["id", "sku"], explode=[{"path": "tags"}], columns=[{"path": "tags", "name": "tag"}])
        res = self.run_it([src("s", "in.csv"), first, second, tgt("t")], [edge("s", "f1"), edge("f1", "f2"), edge("f2", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([(r["sku"], r["tag"]) for r in self.read()], [("A", "x"), ("A", "y"), ("C", "z")])

    def test_cartesian_is_explicit_and_multiplies(self):
        _, rows = self.flatten([self.DOC], {"keep_fields": [], "combine": "cartesian", "explode": [{"path": "items"}, {"path": "colors"}],
                                            "columns": [{"path": "items.sku", "name": "sku"}, {"path": "colors", "name": "color"}]})
        self.assertEqual(len(rows), 6)
        self.assertEqual({(r["sku"], r["color"]) for r in rows}, {(s, c) for s in "ABC" for c in ("red", "blue")})

    def test_zip_matches_by_position_and_pads(self):
        _, rows = self.flatten([self.DOC], {"keep_fields": [], "combine": "zip", "explode": [{"path": "items"}, {"path": "colors"}],
                                            "columns": [{"path": "items.sku", "name": "sku"}, {"path": "colors", "name": "color"}]})
        self.assertEqual([(r["sku"], r["color"]) for r in rows], [("A", "red"), ("B", "blue"), ("C", "")])

    def test_cartesian_with_an_empty_array_keeps_or_drops_the_record(self):
        doc = {"a": [1, 2], "b": []}
        base = {"keep_fields": ["id"], "combine": "cartesian", "columns": [{"path": "a", "name": "a"}, {"path": "b", "name": "b"}]}
        _, rows = self.flatten([doc], {**base, "explode": [{"path": "a"}, {"path": "b"}]})
        self.assertEqual(rows, [])
        _, rows = self.flatten([doc], {**base, "explode": [{"path": "a"}, {"path": "b", "on_empty": "keep"}]})
        self.assertEqual([(r["a"], r["b"]) for r in rows], [("1", ""), ("2", "")])

    def test_combine_rules_are_validated(self):
        errs = self.errors_for({"columns": cols("a"), "combine": "cartesian", "explode": [{"path": "items"}, {"path": "items.tags"}]})
        self.assertTrue(any("use combine 'hierarchical'" in e for e in errs), errs)
        errs = self.errors_for({"columns": cols("a"), "combine": "hierarchical", "explode": [{"path": "items"}, {"path": "colors"}]})
        self.assertTrue(any("must lie inside the array before it" in e for e in errs), errs)

    def test_cartesian_blow_up_is_stopped_per_record(self):
        doc = {"a": list(range(100)), "b": list(range(100))}
        res, rows = self.flatten([doc, {"a": [1], "b": [2]}], {"keep_fields": ["id"], "combine": "cartesian", "max_rows_per_record": 5000,
                                                              "explode": [{"path": "a"}, {"path": "b"}], "columns": [{"path": "a", "name": "a"}]})
        self.assertEqual(res["rejects_sample"][0]["code"], "JSON_LIMIT")
        self.assertEqual(len(rows), 1)


class MalformedTests(FlattenBase):
    DOCS = ['{"a": 1', "[1,2]", '{"a": 2}', "not json", None, "", '{"a": NaN}', "5"]

    def test_default_rejects_bad_records_and_keeps_good_ones(self):
        res, rows = self.flatten(self.DOCS, {"keep_fields": ["id"], "columns": [{"path": "a"}]})
        self.assertEqual([(r["id"], r["a"]) for r in rows], [("3", "2"), ("5", ""), ("6", "")])
        self.assertEqual(res["status"], "succeeded_with_warnings")
        codes = sorted({s["code"] for s in res["rejects_sample"]})
        self.assertEqual(codes, ["JSON_MALFORMED", "JSON_STRUCTURE"])
        self.assertEqual(res["rejected_total"], 5)
        self.assertTrue(res["balanced"])

    def test_skip_counts_as_filtered(self):
        res, rows = self.flatten(self.DOCS, {"keep_fields": ["id"], "on_error": "skip", "columns": [{"path": "a"}]})
        self.assertEqual(res["rejected_total"], 0)
        self.assertEqual(res["nodes"]["f"]["filtered"], 5)
        self.assertEqual(len(rows), 3)
        self.assertTrue(res["balanced"])

    def test_null_keeps_one_row_with_null_columns(self):
        res, rows = self.flatten(self.DOCS, {"keep_fields": ["id"], "on_error": "null", "columns": [{"path": "a"}]})
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0], {"id": "1", "a": ""})
        self.assertTrue(res["balanced"])

    def test_error_policy_fail_stops_the_run(self):
        self.files(**{"in.csv": csv_text([(1, "{bad")])})
        res = self.run_it([src("s", "in.csv"), node("f", "flatten", source="doc", columns=[{"path": "a"}]), tgt("t")], [edge("s", "f"), edge("f", "t")], settings={"error_policy": "fail"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("JSON_MALFORMED", res["error"])

    def test_a_failing_record_produces_none_of_its_rows(self):
        doc = {"xs": [{"n": 1}, {"n": 2}, {"n": "boom"}]}
        res, rows = self.flatten([doc], {"keep_fields": ["id"], "explode": [{"path": "xs"}], "columns": [{"path": "xs.n", "type": "integer"}]})
        self.assertEqual(rows, [])
        self.assertEqual(res["rejected_total"], 1)

    def test_parsed_values_are_accepted_as_they_are(self):
        plan = build_plan({"spec_version": "1.0", "nodes": [src("s", self._tmpfile()), node("f", "flatten", source="doc", keep_fields=[], columns=[{"path": "a"}]), tgt("t")],
                           "edges": [edge("s", "f"), edge("f", "t")]}, str(self.tmp))
        self.assertEqual(plan.ops["f"].process([{"id": 1, "doc": {"a": 9}}]).rows, [{"a": 9}])

    def _tmpfile(self):
        self.files(**{"x.csv": "id,doc\n1,{}\n"})
        return "x.csv"


class SchemaAndNamingTests(FlattenBase):
    def test_output_fields_are_known_before_running_and_propagate_downstream(self):
        self.files(**{"in.csv": csv_text([(1, {"a": 1})])})
        spec = {"spec_version": "1.0", "nodes": [src("s", "in.csv"), node("f", "flatten", source="doc", keep_fields=["id"], columns=cols("a", "b.c")),
                                                 node("e", "filter", condition="a_x > 0") , tgt("t")], "edges": [edge("s", "f"), edge("f", "e"), edge("e", "t")]}
        with self.assertRaises(SpecError) as cm:
            build_plan(spec, str(self.tmp))
        self.assertTrue(any("unknown field 'a_x'" in m for m in cm.exception.messages))
        self.assertEqual(cm.exception.fields["f"], ["id", "a", "b_c"])

    def test_duplicate_output_names_are_refused(self):
        errs = self.errors_for({"keep_fields": ["id"], "columns": [{"path": "a"}, {"path": "b", "name": "a"}, {"path": "x", "name": "id"}]})
        self.assertTrue(any("'a' has the same name as another output column" in e for e in errs), errs)
        self.assertTrue(any("'id' has the same name as an incoming field that is kept" in e for e in errs), errs)

    def test_derived_names_that_collide_are_refused_too(self):
        errs = self.errors_for({"keep_fields": [], "columns": [{"path": "a.b"}, {"path": "a_b"}]})
        self.assertTrue(any("'a_b'" in e for e in errs), errs)

    def test_excluded_columns_do_not_count_for_duplicates_or_output(self):
        res, rows = self.flatten([{"a": 1}], {"keep_fields": ["id"], "columns": [{"path": "a"}, {"path": "b", "name": "a", "include": False}]})
        self.assertEqual(rows, [{"id": "1", "a": "1"}])

    def test_validation_messages_name_the_node_and_the_problem(self):
        errs = self.errors_for({"source": "nope", "delimiter": "  ", "root": "a..b", "columns": [{"path": "a", "type": "money"}], "on_error": "explode",
                                "explode": [{"path": ""}, {"path": "x", "on_empty": "maybe"}], "config_version": 9})
        text = "\n".join(errs)
        for needle in ("config_version 9", "config.source 'nope'", "config.root recursive descent", "config.delimiter", "type 'money'", "config.on_error", "explode #1 path a path cannot be empty", "on_empty must be"):
            self.assertIn(needle, text)
        self.assertTrue(all(e.startswith("[f]") for e in errs))

    def test_no_columns_or_all_excluded_is_refused(self):
        self.assertTrue(any("config.columns must list" in e for e in self.errors_for({})))
        self.assertTrue(any("no output columns" in e for e in self.errors_for({"columns": [{"path": "a", "include": False}]})))

    def test_keep_fields_must_exist(self):
        self.assertTrue(any("keep_fields lists 'zzz'" in e for e in self.errors_for({"keep_fields": ["zzz"], "columns": cols("a")})))

    def test_a_node_without_input_or_with_bad_json_in_config_gives_messages_not_crashes(self):
        for cfg in ({"columns": "a"}, {"columns": [1]}, {"explode": "x", "columns": cols("a")}, {"explode": [3], "columns": cols("a")}, {"keep_fields": "id", "columns": cols("a")}):
            self.assertTrue(self.errors_for(cfg), cfg)


class FrameworkIntegrationTests(FlattenBase):
    ORDER = {"order_id": 1001, "customer": {"name": "John", "address": {"city": "New York"}},
             "items": [{"product": "Laptop", "quantity": 1}, {"product": "Mouse", "quantity": 2}], "note": {"a b": "odd", "x.y": 7}}

    def test_jsonpath_syntax_in_the_configuration(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": [], "root": "$", "explode": [{"path": "$.items[*]"}],
                                                "columns": [{"path": "$.order_id"}, {"path": "$.customer.address.city", "name": "city"},
                                                            {"path": "$.items[*].product", "name": "product"}, {"path": "items.quantity", "name": "qty"},
                                                            {"path": "$.note['a b']", "name": "odd"}, {"path": "$.note[\"x.y\"]", "name": "dotted", "type": "integer"}]})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([(r["order_id"], r["city"], r["product"], r["qty"], r["odd"], r["dotted"]) for r in rows],
                         [("1001", "New York", "Laptop", "1", "odd", "7"), ("1001", "New York", "Mouse", "2", "odd", "7")])

    def test_negative_and_literal_positions_without_exploding(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": [], "columns": [{"path": "$.items[-1].product", "name": "last"}, {"path": "$.items[0].quantity", "name": "q", "type": "integer"}]})
        self.assertEqual(rows, [{"last": "Mouse", "q": "1"}])

    def test_root_may_be_a_jsonpath(self):
        res, rows = self.flatten([self.ORDER], {"keep_fields": [], "root": "$.customer", "columns": [{"path": "name"}, {"path": "$.address.city"}]})
        self.assertEqual(rows, [{"name": "John", "address_city": "New York"}])

    def test_discovered_columns_run_unchanged_and_agree_with_the_structure(self):
        view = jsonx.designer_view([self.ORDER], explode=["items"])
        res, rows = self.flatten([self.ORDER], {"keep_fields": ["id"], "explode": [{"path": "items"}], "columns": view["columns"]})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows[0]) - {"id"}, {c["name"] for c in view["columns"]})
        res, rows = self.flatten([self.ORDER], {"keep_fields": ["id"], "explode": [{"path": "$.items[*]"}], "columns": view["columns"]})
        self.assertEqual(len(rows), 2, "the same array written as a JSONPath")

    def test_bad_path_in_the_configuration_is_a_validation_message_from_the_framework(self):
        errs = self.errors_for({"columns": [{"path": "$..a"}, {"path": "a[1:2]"}], "explode": [{"path": "x["}], "root": "$.a?"})
        text = "\n".join(errs)
        for needle in ("recursive descent", "filters, slices and unions", "never closed"):
            self.assertIn(needle, text)

    def test_reject_messages_use_framework_codes_and_carry_no_data(self):
        secret = "S3CR3T"
        cases = {"JSON_STRUCTURE": ({"a": secret}, [{"path": "a.b"}]),
                 "JSON_TYPE": ({"a": secret}, [{"path": "a", "type": "integer", "name": "ai"}]),
                 "JSON_MALFORMED": ('{"leak": "%s", bad' % secret, [{"path": "a"}])}
        for code, (doc, columns) in cases.items():
            res, rows = self.flatten([doc], {"keep_fields": ["id"], "columns": columns})
            self.assertEqual(rows, [], code)
            self.assertEqual([r["code"] for r in res["rejects_sample"]], [code])
            self.assertNotIn(secret, json.dumps(res["rejects_sample"]), code)
        res, rows = self.flatten([{"items": [secret]}], {"keep_fields": ["id"], "explode": [{"path": "items"}], "columns": [{"path": "items.x"}]})
        self.assertEqual([r["code"] for r in res["rejects_sample"]], ["JSON_STRUCTURE"])
        self.assertNotIn(secret, json.dumps(res["rejects_sample"]))

    def test_rejects_file_has_the_framework_code(self):
        res, rows = self.flatten(["{broken"], {"keep_fields": ["id"], "columns": [{"path": "a"}]}, settings={"rejects_path": "rej.csv"})
        self.assertEqual(self.read("rej.csv")[0]["code"], "JSON_MALFORMED")


class InferenceTests(unittest.TestCase):
    def test_tree_columns_and_arrays_from_samples(self):
        doc = {"order_id": 1, "customer": {"name": "J", "address": {"city": "NY"}}, "items": [{"product": "L", "quantity": 1}, {"product": "M", "quantity": 2.5}], "tags": ["a"]}
        r = jsonx.designer_view([json.dumps(doc)])
        self.assertEqual([(c["path"], c["type"]) for c in r["columns"]], [("order_id", "integer"), ("customer.name", "string"), ("customer.address.city", "string")])
        self.assertEqual({a["path"]: (a["element"], a["exploded"]) for a in r["arrays"]}, {"items": ("object", False), "tags": ("primitive", False)})
        r = jsonx.designer_view([doc], explode=["items"])
        self.assertIn(("items.quantity", "decimal"), [(c["path"], c["type"]) for c in r["columns"]])
        self.assertEqual([c["name"] for c in r["columns"]][-2:], ["items_product", "items_quantity"])

    def test_names_follow_delimiter_prefix_and_stay_unique(self):
        r = jsonx.designer_view([{"a": {"b": 1}, "a_b": 2}], delimiter="_", prefix="p")
        self.assertEqual([c["name"] for c in r["columns"]], ["p_a_b", "p_a_b_2"])
        self.assertEqual([c["name"] for c in jsonx.designer_view([{"a": {"b": 1}}], delimiter=".")["columns"]], ["a.b"])

    def test_samples_are_merged_and_conflicting_types_become_text(self):
        r = jsonx.designer_view([{"a": 1, "b": 1, "c": None}, {"a": 2.5, "b": "x", "c": None, "d": True}])
        self.assertEqual({c["path"]: c["type"] for c in r["columns"]}, {"a": "decimal", "b": "string", "c": "string", "d": "boolean"})

    def test_root_and_array_documents(self):
        r = jsonx.designer_view([{"data": {"x": 1}}], root="data")
        self.assertEqual([c["path"] for c in r["columns"]], ["x"])
        r = jsonx.designer_view([[{"p": 1}]], explode=["$"])
        self.assertEqual([(c["path"], c["name"]) for c in r["columns"]], [("$.p", "p")])

    def test_unreadable_samples_are_reported(self):
        r = jsonx.designer_view(["{oops", {"a": 1}])
        self.assertEqual(len(r["errors"]), 1)
        self.assertEqual(r["documents"], 1)
        self.assertTrue(jsonx.designer_view([])["errors"])

    def test_depth_limit_keeps_deeper_structure_as_json_text(self):
        r = jsonx.designer_view([{"a": {"b": {"c": 1}}}], max_depth=2)
        self.assertEqual([(c["path"], c["type"]) for c in r["columns"]], [("a.b", "string")])

    def test_inferred_columns_run_through_the_operator(self):
        doc = {"order_id": 1, "items": [{"product": "L"}, {"product": "M"}]}
        r = jsonx.designer_view([doc], explode=["items"])
        from tests.test_flatten import _run_columns
        self.assertEqual(_run_columns(doc, r["columns"], [{"path": "items"}]), 2)


def _run_columns(doc, columns, explode):
    import shutil
    import tempfile
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp())
    try:
        (tmp / "in.csv").write_text(csv_text([(1, doc)]))
        plan = build_plan({"spec_version": "1.0", "nodes": [src("s", "in.csv"), node("f", "flatten", source="doc", columns=columns, explode=explode), tgt("t")],
                           "edges": [edge("s", "f"), edge("f", "t")]}, str(tmp))
        return len(plan.ops["f"].process([{"id": 1, "doc": json.dumps(doc)}]).rows)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class ExecutionAndPerformanceTests(FlattenBase):
    def test_large_array_streams_in_pieces_and_is_correct(self):
        n = 200_000
        big = {"id": "big", "xs": [{"v": i} for i in range(n)]}
        self.files(**{"in.csv": csv_text([(1, big), (2, {"xs": [{"v": -1}]})])})
        t0 = time.time()
        res = self.run_it([src("s", "in.csv"), node("f", "flatten", source="doc", keep_fields=["id"], explode=[{"path": "xs"}], columns=[{"path": "xs.v", "type": "integer", "name": "v"}]), tgt("t")],
                          [edge("s", "f"), edge("f", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(res["nodes"]["f"]["rows_out"], n + 1)
        self.assertEqual(res["targets"]["t"]["rows_written"], n + 1)
        self.assertTrue(res["balanced"])
        self.assertLess(time.time() - t0, 60)

    def test_many_records_across_batches_keep_counts_balanced(self):
        docs = [{"xs": list(range(i % 5))} for i in range(2500)]
        res, rows = self.flatten(docs, {"keep_fields": ["id"], "explode": [{"path": "xs", "on_empty": "keep"}], "columns": [{"path": "xs", "name": "x"}]}, batch_size=500)
        self.assertEqual(len(rows), sum(max(1, i % 5) for i in range(2500)))
        self.assertTrue(res["balanced"], res["nodes"]["f"])
        self.assertEqual(res["nodes"]["f"]["rows_in"], 2500)

    def test_batch_size_does_not_change_the_result(self):
        docs = [{"xs": [{"a": i}, {"a": i + 1}]} for i in range(30)]
        cfg = {"keep_fields": ["id"], "explode": [{"path": "xs"}], "columns": [{"path": "xs.a", "name": "a"}]}
        outputs = [self.flatten(docs, cfg, batch_size=b)[1] for b in (1, 7, 1000)]
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[1], outputs[2])

    def test_downstream_expression_and_two_branches_work(self):
        self.files(**{"in.csv": csv_text([(1, {"xs": [1, 2, 3]})])})
        f = node("f", "flatten", source="doc", keep_fields=["id"], explode=[{"path": "xs"}], columns=[{"path": "xs", "type": "integer", "name": "x"}])
        flt = node("g", "filter", condition="x >= 2")
        res = self.run_it([src("s", "in.csv"), f, flt, tgt("t"), tgt("t2", "all.csv")], [edge("s", "f"), edge("f", "g"), edge("g", "t"), edge("f", "t2")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["x"] for r in self.read()], ["2", "3"])
        self.assertEqual([r["x"] for r in self.read("all.csv")], ["1", "2", "3"])

    def test_existing_node_types_are_unaffected(self):
        from engine.spec import ALL_OPS
        self.assertTrue({"csv_source", "filter", "expression", "joiner", "aggregator", "sorter", "union", "hash_key", "surrogate_key", "remove_null_rows", "csv_target", "flatten"} <= set(ALL_OPS))


if __name__ == "__main__":
    unittest.main()
