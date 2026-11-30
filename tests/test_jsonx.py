"""The jsonx framework tested on its own (no mapping, no transformation): parser, JSON path, discovery, type inference, errors."""
import json
import re
import time
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from engine import jsonx
from engine.ops import TYPES

ORDER = {"order_id": 1001, "customer": {"name": "John", "address": {"city": "New York"}},
         "items": [{"product": "Laptop", "quantity": 1}]}


class ParserTests(unittest.TestCase):
    def test_every_json_value_kind_keeps_its_type(self):
        doc = jsonx.parse('{"s":"x","i":7,"big":123456789012345678901234567890,"d":1.50,"e":1e3,"t":true,"f":false,"n":null,"o":{},"a":[]}')
        self.assertEqual(doc, {"s": "x", "i": 7, "big": 123456789012345678901234567890, "d": Decimal("1.50"), "e": Decimal("1E+3"), "t": True, "f": False, "n": None, "o": {}, "a": []})
        self.assertIs(type(doc["i"]), int)
        self.assertIs(type(doc["t"]), bool)
        self.assertEqual(str(doc["d"]), "1.50", "a decimal keeps its written precision")

    def test_documents_that_are_not_objects(self):
        self.assertEqual(jsonx.parse("[1,[2,[3]],{}]"), [1, [2, [3]], {}])
        self.assertEqual((jsonx.parse("5"), jsonx.parse('"x"'), jsonx.parse("true"), jsonx.parse("null")), (5, "x", True, None))

    def test_key_order_is_kept(self):
        self.assertEqual(list(jsonx.parse('{"b":1,"a":2,"c":3}')), ["b", "a", "c"])

    def test_no_document(self):
        for blank in (None, "", "   \n\t "):
            self.assertIsNone(jsonx.parse(blank))
        self.assertTrue(jsonx.is_valid(""))

    def test_already_parsed_values_pass_through(self):
        d = {"a": [1]}
        self.assertIs(jsonx.parse(d), d)

    def test_bytes_and_bom(self):
        self.assertEqual(jsonx.parse('{"a":1}'.encode("utf-8")), {"a": 1})
        self.assertEqual(jsonx.parse(b"\xef\xbb\xbf" + b'{"a":1}'), {"a": 1})
        self.assertEqual(jsonx.parse("﻿[1]"), [1])
        with self.assertRaises(jsonx.JsonParseError):
            jsonx.parse(b"\xff\xfe{")

    def test_unicode_and_escapes(self):
        doc = jsonx.parse('{"a":"caf\\u00e9 \\ud83d\\ude00 \\n\\t\\"q\\" \\\\ \\/","b":"日本語 ünï","k\\u00e9y":1}')
        self.assertEqual(doc["a"], 'café 😀 \n\t"q" \\ /')
        self.assertEqual(doc["b"], "日本語 ünï")
        self.assertIn("kéy", doc)
        doc["a"].encode("utf-8")

    def test_unpaired_surrogate_is_malformed_not_a_later_crash(self):
        for bad in ('"\\ud800"', '{"a":"\\udc00x"}', '["\\ud83d"]'):
            with self.assertRaises(jsonx.JsonParseError, msg=bad):
                jsonx.parse(bad)

    def test_malformed_json_is_told_from_valid(self):
        for bad in ('{"a":1', "{'a':1}", '{"a":1,}', "[1,2", '{"a" 1}', "nope", "NaN", '{"a":Infinity}', "01", '{"a":1} x', '"unterminated'):
            self.assertFalse(jsonx.is_valid(bad), bad)
            with self.assertRaises(jsonx.JsonParseError):
                jsonx.parse(bad)
        for good in ("{}", "[]", "0", "-1.5e-3", '{"a":[{"b":null}]}'):
            self.assertTrue(jsonx.is_valid(good), good)

    def test_error_carries_code_position_and_no_data(self):
        with self.assertRaises(jsonx.JsonParseError) as cm:
            jsonx.parse('{"secret": "hunter2", oops}')
        e = cm.exception
        self.assertEqual(e.code, "JSON_MALFORMED")
        self.assertIsNotNone(e.position)
        self.assertNotIn("hunter2", str(e))

    def test_wrong_input_kind(self):
        with self.assertRaises(jsonx.JsonParseError):
            jsonx.parse(12345)

    def test_duplicate_keys_policy(self):
        self.assertEqual(jsonx.parse('{"a":1,"a":2}'), {"a": 2})
        with self.assertRaises(jsonx.JsonParseError):
            jsonx.parse('{"a":1,"a":2}', duplicate_keys="error")
        with self.assertRaises(ValueError):
            jsonx.parse("{}", duplicate_keys="first")

    def test_depth_and_size_limits(self):
        self.assertEqual(jsonx.parse("[" * 200 + "]" * 200) is not None, True)
        with self.assertRaises(jsonx.JsonParseError):
            jsonx.parse("[" * 200000 + "]" * 200000)
        with self.assertRaises(jsonx.JsonLimitError):
            jsonx.parse('{"a":1}', max_bytes=3)

    def test_huge_integer_digits_do_not_crash(self):
        with self.assertRaises(jsonx.JsonParseError):
            jsonx.parse("1" * 20000)

    def test_large_document(self):
        doc = {"rows": [{"id": i, "name": f"n{i}", "tags": ["a", "b"], "geo": {"lat": i / 7, "lon": -i}} for i in range(50000)]}
        text = json.dumps(doc)
        t0 = time.time()
        back = jsonx.parse(text)
        self.assertEqual(len(back["rows"]), 50000)
        self.assertEqual(back["rows"][49999]["id"], 49999)
        self.assertLess(time.time() - t0, 15)


class PathTests(unittest.TestCase):
    def test_the_documented_paths(self):
        doc = {"customer": {"id": 101, "address": {"city": "New York"}}, "items": [{"product": "Laptop"}, {"product": "Mouse"}]}
        self.assertEqual(jsonx.get(doc, "$.customer.id"), jsonx.Match(101, "integer", True, "$.customer.id"))
        self.assertEqual(jsonx.get(doc, "$.customer.address.city").value, "New York")
        self.assertEqual(jsonx.get(doc, "$.items[0].product").value, "Laptop")
        self.assertEqual([m.value for m in jsonx.select(doc, "$.items[*].product")], ["Laptop", "Mouse"])
        self.assertEqual([m.path for m in jsonx.select(doc, "$.items[*].product")], ["$.items[0].product", "$.items[1].product"])

    def test_value_comes_with_its_type(self):
        doc = {"s": "x", "i": 1, "d": 1.5, "b": True, "n": None, "o": {}, "a": []}
        d = json.loads(json.dumps(doc), parse_float=Decimal)
        self.assertEqual({k: jsonx.get(d, f"$.{k}").type for k in doc}, {"s": "string", "i": "integer", "d": "decimal", "b": "boolean", "n": "null", "o": "object", "a": "array"})

    def test_missing_null_and_out_of_range_are_different(self):
        doc = {"a": None, "items": [1, 2]}
        self.assertEqual(jsonx.get(doc, "$.a"), jsonx.Match(None, "null", True, "$.a"))
        self.assertEqual(jsonx.get(doc, "$.nope"), jsonx.Match(None, "missing", False, "$.nope"))
        self.assertEqual(jsonx.get(doc, "$.items[9]").found, False)
        self.assertEqual(jsonx.get(doc, "$.items[-1]").value, 2)
        self.assertEqual(jsonx.get(doc, "$.items[-3]").found, False)
        self.assertEqual(jsonx.get(doc, "$.a.b.c").found, False, "anything below a null is missing")
        self.assertTrue(jsonx.exists(doc, "$.a"))
        self.assertFalse(jsonx.exists(doc, "$.nope"))

    def test_dotted_relative_and_bracket_forms_agree(self):
        doc = {"a b": {"c.d": [10, 20]}}
        self.assertEqual(jsonx.get(doc, "$['a b']['c.d'][1]").value, 20)
        self.assertEqual(jsonx.get(doc, '$["a b"]["c.d"][0]').value, 10)
        self.assertEqual(jsonx.get({"x": {"y": 1}}, "x.y").value, 1)
        self.assertEqual(jsonx.get({"x": [{"y": 1}]}, "x[0].y").value, 1)
        self.assertEqual(jsonx.get({"x": [{"y": 1}]}, "x.0.y").value, 1, "the older dotted position form")
        self.assertEqual(jsonx.get(5, "$").value, 5)

    def test_wildcards(self):
        doc = {"items": [{"p": 1}, {"p": 2}, {"q": 9}, None], "m": {"a": 1, "b": 2}}
        self.assertEqual([m.value for m in jsonx.select(doc, "$.items[*].p")], [1, 2], "missing values are skipped, nulls are not entered")
        self.assertEqual([m.value for m in jsonx.select(doc, "$.m.*")], [1, 2])
        self.assertEqual(len(jsonx.select(doc, "$.items[*]")), 4)
        self.assertEqual(jsonx.select(doc, "$.none[*]"), [])
        self.assertEqual(jsonx.select(doc, "$.nope.x"), [])
        self.assertEqual([m.value for m in jsonx.select([[1, 2], [3]], "$[*][*]")], [1, 2, 3])

    def test_get_refuses_a_path_with_a_wildcard(self):
        with self.assertRaises(jsonx.JsonPathError):
            jsonx.get({"a": [1]}, "$.a[*]")

    def test_invalid_paths_are_refused_with_a_position(self):
        for bad in ("", "  ", "$.", "$..a", "$.a[", "$.a[1:2]", "$.a[?(@.b)]", "$.a[1,2]", "$.a[x]", "a b", "$.a.[0]", "$['a]", 5):
            with self.assertRaises(jsonx.JsonPathError, msg=repr(bad)):
                jsonx.compile_path(bad)
        with self.assertRaises(jsonx.JsonPathError) as cm:
            jsonx.compile_path("$..a")
        self.assertEqual(cm.exception.code, "JSON_PATH_INVALID")
        self.assertIn("position", str(cm.exception))

    def test_structure_errors_name_the_path_and_not_the_value(self):
        doc = {"n": 42, "secret": "hunter2", "items": [1], "o": {"k": 1}}
        for path, fragment in (("$.n.x", "has no fields"), ("$.secret.x", "has no fields"), ("$.items.x", "explode it"), ("$.o[0]", "not an array")):
            with self.assertRaises(jsonx.JsonStructureError, msg=path) as cm:
                jsonx.get(doc, path)
            self.assertIn(fragment, str(cm.exception))
            self.assertNotIn("hunter2", str(cm.exception))
            self.assertEqual(cm.exception.code, "JSON_STRUCTURE")
        self.assertFalse(jsonx.get(doc, "$.n.x", strict=False).found)
        self.assertFalse(jsonx.get(doc, "$.items.x", strict=False).found)

    def test_canonical_text_and_element_steps(self):
        self.assertEqual(str(jsonx.compile_path("a.b[0]['c d']")), "$.a.b[0]['c d']")
        self.assertEqual(jsonx.format_path(jsonx.compile_path("a.b").steps, dollar=False), "a.b")
        self.assertEqual(jsonx.element_steps("$.items[*].product"), jsonx.element_steps("items.product"))
        self.assertEqual(jsonx.element_steps("$"), ())

    def test_deep_and_large_documents(self):
        deep = cur = {}
        for _ in range(500):
            cur["n"] = {}
            cur = cur["n"]
        cur["leaf"] = "x"
        self.assertEqual(jsonx.get(deep, "$" + ".n" * 500 + ".leaf").value, "x")
        big = {"items": [{"v": i} for i in range(100000)]}
        self.assertEqual(len(jsonx.select(big, "$.items[*].v")), 100000)
        self.assertEqual(jsonx.get(big, "$.items[99999].v").value, 99999)


class TypeTests(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual([jsonx.kind_of(v) for v in (None, True, 1, 1.5, Decimal("1"), "x", {}, [])], ["null", "boolean", "integer", "decimal", "decimal", "string", "object", "array"])
        self.assertEqual(jsonx.kind_of(True), "boolean", "a boolean is never an integer")

    def test_kinds_map_to_engine_types(self):
        self.assertEqual(jsonx.ENGINE_TYPES, TYPES, "the framework uses the engine's own datatype list")
        for kind in jsonx.KINDS:
            self.assertIn(jsonx.engine_type(kind), TYPES)
        self.assertEqual([jsonx.engine_type(k) for k in ("integer", "decimal", "boolean", "string", "object", "array", "null")], ["integer", "decimal", "boolean", "string", "string", "string", "string"])

    def test_promotion_rules(self):
        self.assertEqual(jsonx.promote({"integer", "decimal"}), "decimal")
        self.assertEqual(jsonx.promote({"integer", "null"}), "integer")
        self.assertEqual(jsonx.promote({"null"}), "null")
        self.assertEqual(jsonx.promote(set()), "null")
        for conflict in ({"string", "integer"}, {"boolean", "integer"}, {"object", "array"}, {"string", "object"}, {"decimal", "boolean"}):
            self.assertIsNone(jsonx.promote(conflict), conflict)

    def test_inference_nullable_and_conflict(self):
        r = jsonx.infer_values([1, None, 3])
        self.assertEqual((r.kind, r.type, r.nullable, r.conflict), ("integer", "integer", True, False))
        r = jsonx.infer_values([1, 2.5])
        self.assertEqual((r.type, r.nullable, r.conflict), ("decimal", False, False))
        r = jsonx.infer_values([None, None])
        self.assertEqual((r.kind, r.type, r.nullable), ("null", "string", True))
        r = jsonx.infer_values(["a", 1, None])
        self.assertEqual((r.kind, r.type, r.nullable, r.conflict), ("mixed", "string", True, True))
        self.assertEqual(r.kinds, ("null", "integer", "string"))

    def test_conflict_policy_error(self):
        with self.assertRaises(jsonx.SchemaConflictError) as cm:
            jsonx.infer_values(["a", 1], on_conflict="error", path="$.f")
        self.assertEqual(cm.exception.code, "JSON_SCHEMA_CONFLICT")
        self.assertIn("$.f", str(cm.exception))
        with self.assertRaises(ValueError):
            jsonx.TypeInferer("guess")

    def test_conversion_keeps_and_converts_types(self):
        c = jsonx.convert
        self.assertEqual((c(7, "integer"), c(Decimal("7"), "integer"), c("12", "integer"), c(True, "boolean"), c("yes", "boolean")), (7, 7, 12, True, True))
        self.assertEqual((c(1, "decimal"), c(Decimal("1.50"), "decimal"), c(1.5, "decimal"), c("2.5", "decimal"), c(Decimal("2.5"), "float")), (Decimal(1), Decimal("1.50"), Decimal("1.5"), Decimal("2.5"), 2.5))
        self.assertEqual((c("2024-03-31", "date"), c("2024-03-31T10:00:00", "timestamp")), (date(2024, 3, 31), datetime(2024, 3, 31, 10)))
        self.assertEqual((c(True, "string"), c(Decimal("1.50"), "string"), c({"a": Decimal("1.5")}, "string"), c([1, "x"], None)), ("true", "1.50", '{"a":1.5}', '[1,"x"]'))
        self.assertEqual((c(None, "integer"), c(5, "auto"), c("x", None)), (None, 5, "x"))

    def test_bad_conversions_say_what_but_not_the_value(self):
        for value, typ in (("secret-abc", "integer"), (1.5, "integer"), (True, "integer"), ({"a": 1}, "integer"), ("x", "boolean"), (1, "boolean"), ("not a date", "date"), (True, "decimal"), ("secret", "float"), ([1], "decimal")):
            with self.assertRaises(jsonx.JsonTypeError, msg=(value, typ)) as cm:
                jsonx.convert(value, typ)
            self.assertNotIn("secret", str(cm.exception))
            self.assertEqual(cm.exception.code, "JSON_TYPE")
        with self.assertRaises(jsonx.JsonTypeError):
            jsonx.convert("x", "money")


class DiscoveryTests(unittest.TestCase):
    def test_documented_example(self):
        s = jsonx.discover([ORDER])
        lines = [(r["depth"], r["path"], r["kind"]) for r in s.outline()]
        self.assertEqual(lines, [(1, "order_id", "integer"), (1, "customer", "object"), (2, "customer.name", "string"), (2, "customer.address", "object"),
                                 (3, "customer.address.city", "string"), (1, "items", "array"), (2, "items.product", "string"), (2, "items.quantity", "integer")])
        self.assertEqual(s.find("$.items[*].quantity").type, "integer")
        self.assertEqual(s.find("customer.address.city").jsonpath, "$.customer.address.city")
        self.assertEqual([a.path for a in s.arrays()], ["items"])

    def test_metadata_is_serialisable_and_versioned(self):
        d = jsonx.discover([ORDER]).to_dict()
        self.assertEqual(d["schema_version"], jsonx.SCHEMA_VERSION)
        self.assertEqual(json.loads(json.dumps(d)), d)
        self.assertEqual(d["root"]["children"][2]["element"]["children"][1]["type"], "integer")

    def test_merging_samples_promotes_and_marks_nullable(self):
        s = jsonx.discover([{"a": 1, "b": 1, "c": 1, "only_first": 1}, {"a": 2.5, "b": "x", "c": None}, '{"a": 3, "c": 4}'])
        f = {x.name: x for x, _ in s.walk() if x.name != "$"}
        self.assertEqual((f["a"].type, f["a"].nullable, f["a"].conflict), ("decimal", False, False))
        self.assertEqual((f["b"].kind, f["b"].type, f["b"].conflict, f["b"].nullable), ("mixed", "string", True, True), "missing in one sample: nullable")
        self.assertEqual((f["c"].type, f["c"].nullable), ("integer", True))
        self.assertTrue(f["only_first"].nullable)
        self.assertEqual(s.documents, 3)

    def test_conflict_policy_error_names_the_path(self):
        with self.assertRaises(jsonx.SchemaConflictError) as cm:
            jsonx.discover([{"a": 1}, {"a": "x"}], on_conflict="error")
        self.assertIn("a", str(cm.exception))

    def test_arrays_primitive_object_nested_and_empty(self):
        s = jsonx.discover([{"p": [1, 2, 3], "o": [{"x": 1}, {"x": 2, "y": "k"}], "n": [[1, 2], [3]], "e": [], "m": [1, "a"], "z": {}}])
        f = {x.path: x for x, _ in s.walk()}
        self.assertEqual((f["p"].element.kind, f["p"].element.type), ("integer", "integer"))
        self.assertEqual([c.name for c in f["o"].element.children], ["x", "y"])
        self.assertTrue(f["o.y"].nullable, "missing from one element")
        self.assertEqual(f["n"].element.kind, "array")
        self.assertEqual(f["n"].element.element.type, "integer")
        self.assertEqual((f["e"].element.kind, f["e"].element.count), ("null", 0), "an array that was only seen empty: its elements are unknown")
        self.assertEqual((f["m"].element.kind, f["m"].element.conflict), ("mixed", True))
        self.assertEqual((f["z"].kind, f["z"].children), ("object", []))

    def test_object_versus_scalar_is_a_conflict_not_a_crash(self):
        s = jsonx.discover([{"a": {"b": 1}}, {"a": "text"}])
        a = s.find("a")
        self.assertEqual((a.kind, a.conflict, a.type, a.children), ("mixed", True, "string", []))

    def test_root_documents(self):
        s = jsonx.discover([[{"p": 1}, {"p": 2}]])
        self.assertEqual([(r["path"], r["type"]) for r in s.outline()], [("$", "string"), ("$.p", "integer")], "type is the engine datatype (a container is JSON text)")
        self.assertEqual([r["kind"] for r in s.outline()], ["array", "integer"])
        s = jsonx.discover([{"data": {"x": 1}}], root="$.data")
        self.assertEqual([r["path"] for r in s.outline()], ["x"], "paths are relative to the root that was described")
        self.assertEqual(s.root_path, "$.data")
        self.assertEqual(jsonx.discover(["5"]).root.kind, "integer")

    def test_unreadable_samples_are_reported_without_their_content(self):
        s = jsonx.discover(['{"secret":"hunter2", oops', {"a": 1}, {"b": 1}, ""], root="a")
        self.assertEqual(s.documents, 2, "the second reads; the third has nothing at a (read as null); the blank is no document")
        self.assertEqual(len(s.errors), 1)
        self.assertEqual(len(jsonx.discover(["[1]"], root="a").errors), 1, "a document of the wrong shape for the root is reported")
        self.assertIn("sample 1", s.errors[0])
        self.assertNotIn("hunter2", s.errors[0])
        self.assertTrue(jsonx.discover([]).errors)
        with self.assertRaises(jsonx.JsonPathError):
            jsonx.discover([{}], root="$..x")

    def test_bounds(self):
        deep = {"a": {"b": {"c": {"d": 1}}}}
        s = jsonx.discover([deep], max_depth=2)
        c = s.find("a.b")
        self.assertEqual((c.kind, c.opaque, c.children), ("object", True, []))
        self.assertEqual(jsonx.discover([{"xs": list(range(5000))}], max_items=10).find("xs").truncated, True)
        with self.assertRaises(jsonx.JsonLimitError):
            jsonx.discover([{f"f{i}": i for i in range(50)}], max_fields=10)

    def test_very_deep_document_is_bounded_not_a_recursion_error(self):
        text = '{"a":' * 150 + "1" + "}" * 150
        s = jsonx.discover([text])
        self.assertTrue(s.root.children)
        self.assertTrue(any(f.opaque for f, _ in s.walk()))

    def test_large_inputs(self):
        docs = [{"id": i, "tags": ["a"] * 20, "items": [{"sku": f"s{j}", "qty": j} for j in range(30)]} for i in range(2000)]
        t0 = time.time()
        s = jsonx.discover(docs)
        self.assertEqual(s.documents, 2000)
        self.assertEqual(s.find("items.qty").type, "integer")
        one_big = {"rows": [{"a": i, "b": {"c": str(i)}} for i in range(200000)]}
        s2 = jsonx.discover([one_big], max_items=1000)
        self.assertEqual(s2.find("rows.b.c").type, "string")
        self.assertLess(time.time() - t0, 30)

    def test_unicode_keys_and_names(self):
        s = jsonx.discover(['{"naïve": {"日本": 1}, "a b": 2, "x.y": 3}'])
        paths = [r["path"] for r in s.outline()]
        self.assertIn("naïve.日本", paths)
        self.assertIn("$['a b']", paths)
        self.assertIn("$['x.y']", paths)
        cols = s.columns()["columns"]
        self.assertEqual([c["name"] for c in cols], ["naïve_日本", "a b", "x.y"])
        # a path with an odd key is still readable by the same framework
        doc = jsonx.parse('{"x.y": 3}')
        self.assertEqual(jsonx.get(doc, [c["path"] for c in cols][2]).value, 3)

    def test_flat_columns_view(self):
        s = jsonx.discover([ORDER | {"tags": ["a"]}])
        none = s.columns()
        self.assertEqual([c["name"] for c in none["columns"]], ["order_id", "customer_name", "customer_address_city"])
        self.assertEqual({a["path"]: (a["element"], a["exploded"]) for a in none["arrays"]}, {"items": ("object", False), "tags": ("primitive", False)})
        on = s.columns(explode=["$.items[*]", "tags"])
        self.assertEqual([(c["name"], c["type"]) for c in on["columns"]][-3:], [("items_product", "string"), ("items_quantity", "integer"), ("tags", "string")])
        self.assertEqual([c["name"] for c in s.columns(delimiter=".", prefix="p")["columns"]][:2], ["p.order_id", "p.customer.name"])
        self.assertEqual([c["name"] for c in jsonx.discover([{"a": {"b": 1}, "a_b": 2}]).columns()["columns"]], ["a_b", "a_b_2"])

    def test_every_suggested_column_path_reads_its_value(self):
        s = jsonx.discover([ORDER])
        for c in s.columns()["columns"]:
            self.assertTrue(jsonx.get(ORDER, c["path"]).found, c["path"])

    def test_designer_view_shape(self):
        v = jsonx.designer_view([ORDER], explode=["items"])
        self.assertEqual(set(v), {"tree", "columns", "arrays", "errors", "documents"})
        self.assertEqual(v["tree"]["kind"], "object")
        items = [c for c in v["tree"]["children"] if c["name"] == "items"][0]
        self.assertEqual((items["kind"], items["element"]["kind"], items["element"]["children"][1]["type"]), ("array", "object", "integer"))
        json.dumps(v)


class ErrorTests(unittest.TestCase):
    def test_codes_are_stable_and_distinct(self):
        codes = {c.code for c in (jsonx.JsonParseError, jsonx.JsonPathError, jsonx.JsonStructureError, jsonx.JsonTypeError, jsonx.JsonLimitError, jsonx.SchemaConflictError)}
        self.assertEqual(codes, {"JSON_MALFORMED", "JSON_PATH_INVALID", "JSON_STRUCTURE", "JSON_TYPE", "JSON_LIMIT", "JSON_SCHEMA_CONFLICT"})
        for c in (jsonx.JsonParseError, jsonx.JsonPathError, jsonx.JsonStructureError, jsonx.JsonTypeError, jsonx.JsonLimitError, jsonx.SchemaConflictError):
            self.assertTrue(issubclass(c, jsonx.JsonError))

    def test_context_is_added_once_and_shown(self):
        e = jsonx.JsonTypeError("a text value cannot be converted to integer")
        e.with_context(path="column qty", record="order 7")
        e.with_context(path="other", record="other")
        self.assertEqual(str(e), "a text value cannot be converted to integer (at column qty) [record order 7]")

    def test_reject_triple_is_what_the_runner_expects(self):
        row = {"id": 1}
        self.assertEqual(jsonx.to_reject(row, jsonx.JsonParseError("not valid JSON")), (row, "JSON_MALFORMED", "not valid JSON"))

    def test_no_framework_message_contains_data_values(self):
        secret = "S3CR3T-VALUE"
        doc = {"a": secret, "n": 5, "arr": [secret]}
        probes = [lambda: jsonx.parse('{"a": "%s", bad}' % secret), lambda: jsonx.get(doc, "$.a.b"), lambda: jsonx.get(doc, "$.arr.b"), lambda: jsonx.get(doc, "$.a[0]"),
                  lambda: jsonx.convert(secret, "integer"), lambda: jsonx.convert({"k": secret}, "integer"), lambda: jsonx.parse(12345),
                  lambda: jsonx.discover([{"f": secret}, {"f": 1}], on_conflict="error")]
        for probe in probes:
            with self.assertRaises(jsonx.JsonError) as cm:
                probe()
            self.assertNotIn(secret, str(cm.exception))


class ArchitectureTests(unittest.TestCase):
    """The framework stays independent: it must not know about transformations, the runner, the backend or the UI."""
    PKG = Path(jsonx.__file__).parent

    def imports(self, name):
        text = (self.PKG / name).read_text()
        return set(re.findall(r"^(?:from|import)\s+([.\w]+)", text, re.M))

    def test_modules_do_not_import_transformations_runner_or_web_code(self):
        for f in self.PKG.glob("*.py"):
            for imp in self.imports(f.name):
                self.assertFalse(re.search(r"ops_|runner|spec|backend|expression", imp), f"{f.name} imports {imp}")

    def test_only_types_touches_the_engine(self):
        for f in self.PKG.glob("*.py"):
            engine = [i for i in self.imports(f.name) if i.startswith("..")]
            self.assertEqual(engine, ["..ops"] if f.name == "types.py" else [], f.name)

    def test_the_single_place_that_parses_json_text(self):
        for f in Path(self.PKG.parent).glob("ops*.py"):                 # the transformations
            self.assertNotIn("json.loads", f.read_text(), f"{f.name} parses JSON itself: use jsonx.parse")
        users = [f.name for f in self.PKG.glob("*.py") if "json.loads" in f.read_text()]
        self.assertEqual(users, ["parser.py"])


if __name__ == "__main__":
    unittest.main()
