"""Pivot and Unpivot: normal, edge and error cases, run through the engine; validation messages; schema propagation."""
import json
import unittest
from decimal import Decimal

from engine.runner import run_spec
from engine.spec import build_plan
from engine.ops import SpecError
from tests.test_transforms import Base, node, src, tgt, edge

SALES = ("region,product,quarter,amount\nNorth,A,Q1,100\nNorth,A,Q2,150\nNorth,B,Q1,50\nSouth,A,Q1,70\nSouth,A,Q1,30\n"
         "South,B,Q3,40\nEast,A,,25\nWest,A,Q2,\n")
SALES_TYPES = {"amount": "decimal"}
Q = [{"value": "Q1"}, {"value": "Q2"}]
WIDE = "id,name,q1,q2,q3\n1,Ann,10,20,30\n2,Bob,5,,15\n3,Cy,,,\n"
WIDE_TYPES = {"id": "integer", "q1": "integer", "q2": "integer", "q3": "integer"}


class PivotBase(Base):
    def pivot(self, csv=SALES, types=SALES_TYPES, nodes_after=(), edges_after=(), last="p", settings=None, **config):
        self.files(**{"s.csv": csv})
        cfg = {"group_by": ["region", "product"], "pivot_key": "quarter", "value": "amount", "pivot_values": Q, "unexpected": "ignore", **config}
        nodes = [src("s", "s.csv", types), node("p", "pivot", **cfg), *nodes_after, tgt("t")]
        edges = [edge("s", "p"), *edges_after, edge(last, "t")]
        return self.run_it(nodes, edges, settings=settings)

    def table(self):
        return [tuple(r.values()) for r in self.read()]


class PivotTests(PivotBase):
    def test_sum_with_two_group_columns_and_the_output_schema(self):
        res = self.pivot()
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(list(self.read()[0]), ["region", "product", "Q1", "Q2"])
        self.assertEqual(self.table(), [("North", "A", "100", "150"), ("North", "B", "50", ""), ("South", "A", "100", ""), ("West", "A", "", "")])
        p = res["nodes"]["p"]
        self.assertEqual((p["rows_in"], p["rows_out"], p["filtered"], p["rejected"]), (8, 4, 2, 0))
        self.assertEqual((p["details"]["groups"], p["details"]["pivoted_rows"], p["details"]["pivot_columns"]), (4, 6, 2))
        self.assertTrue(res["balanced"], res["nodes"])

    def test_duplicate_pivot_keys_are_combined_by_the_function(self):
        self.pivot()
        self.assertEqual(self.read()[2]["Q1"], "100")                                 # South, A, Q1 twice: 70 + 30
        for fn, expect in [("min", "30"), ("max", "70"), ("avg", "50"), ("first", "70"), ("last", "30"), ("count", "2"), ("count_all", "2")]:
            self.pivot(function=fn)
            self.assertEqual(self.read()[2]["Q1"], expect, fn)

    def test_single_rejects_the_second_value_for_a_cell(self):
        res = self.pivot(function="single", settings={"rejects_path": "rej.csv"})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertEqual(self.read()[2]["Q1"], "70")
        self.assertEqual([(r["code"]) for r in res["rejects_sample"]], ["PIVOT_DUPLICATE"])
        self.assertIn("more than one value", res["rejects_sample"][0]["message"])
        self.assertEqual(res["nodes"]["p"]["rejected"], 1)
        self.assertTrue(res["balanced"], res["nodes"])

    def test_null_values_are_skipped_and_an_all_null_cell_stays_empty(self):
        self.pivot()
        west = self.read()[3]
        self.assertEqual((west["region"], west["Q1"], west["Q2"]), ("West", "", ""))      # West has a Q2 row, but its amount is empty
        self.pivot(function="count")
        self.assertEqual(self.table()[3], ("West", "A", "", "0"))                       # present but empty counts 0; never reached stays empty
        self.pivot(function="count_all")
        self.assertEqual(self.table()[3], ("West", "A", "", "1"))

    def test_missing_pivot_values_are_empty_or_zero(self):
        self.pivot(missing="zero")
        self.assertEqual(self.table(), [("North", "A", "100", "150"), ("North", "B", "50", "0"), ("South", "A", "100", "0"), ("West", "A", "0", "")])
        self.pivot(function="count", missing="zero")
        self.assertEqual(self.table()[1], ("North", "B", "1", "0"))

    def test_unexpected_values_are_rejected_by_default(self):
        res = self.pivot(unexpected="reject", settings={"rejects_path": "rej.csv"})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        p = res["nodes"]["p"]
        self.assertEqual((p["rejected"], p["filtered"]), (2, 0))
        self.assertEqual({r["code"] for r in res["rejects_sample"]}, {"PIVOT_VALUE_UNEXPECTED"})
        self.assertIn("'Q3'", " ".join(r["message"] for r in res["rejects_sample"]))
        self.assertEqual(p["details"]["unexpected_pivot_values"], "'Q3', None")
        self.assertEqual(p["details"]["rows_with_unexpected_pivot_value"], 2)
        self.assertTrue(res["balanced"], res["nodes"])
        self.assertEqual(self.pivot(unexpected="reject", settings={"error_policy": "fail"})["status"], "failed")

    def test_unexpected_values_can_go_to_an_other_column(self):
        res = self.pivot(unexpected="other", other_column="OTHER_Q")
        self.assertEqual(list(self.read()[0]), ["region", "product", "Q1", "Q2", "OTHER_Q"])
        self.assertEqual(self.table(), [("North", "A", "100", "150", ""), ("North", "B", "50", "", ""), ("South", "A", "100", "", ""),
                                        ("South", "B", "", "", "40"), ("East", "A", "", "", "25"), ("West", "A", "", "", "")])
        self.assertTrue(res["balanced"], res["nodes"])

    def test_empty_pivot_keys_can_get_their_own_column(self):
        res = self.pivot(pivot_values=[*Q, {"value": None, "column": "NO_QUARTER"}])
        self.assertEqual(list(self.read()[0]), ["region", "product", "Q1", "Q2", "NO_QUARTER"])
        self.assertEqual(self.table()[3], ("East", "A", "", "", "25"))
        self.assertEqual(res["nodes"]["p"]["filtered"], 1)                              # only Q3 is still unexpected

    def test_pivot_values_match_by_value_not_by_type_and_can_ignore_case(self):
        self.pivot("y,v\n2024,1\n2025,2\n2024,3\n", {"y": "integer", "v": "integer"}, group_by=[], pivot_key="y", value="v",
                   pivot_values=[{"value": "2024"}, {"value": 2025, "column": "Y2025"}])
        self.assertEqual(self.table(), [("4", "2")])                                  # text "2024" matches the number 2024
        self.assertEqual(list(self.read()[0]), ["V_2024", "Y2025"])
        self.pivot("k,v\nnorth,1\nNORTH,2\n north ,4\nsouth,8\n", {"v": "integer"}, group_by=[], pivot_key="k", value="v",
                   pivot_values=[{"value": "North", "column": "N"}, {"value": "SOUTH", "column": "S"}], case_sensitive=False, trim=True)
        self.assertEqual(self.table(), [("7", "8")])
        res = self.pivot("k,v\nnorth,1\nNorth,2\n", {"v": "integer"}, group_by=[], pivot_key="k", value="v", pivot_values=[{"value": "North", "column": "N"}])
        self.assertEqual(self.table(), [("2",)])                                      # case sensitive by default: "north" is unexpected
        self.assertEqual(res["nodes"]["p"]["filtered"], 1)

    def test_pivot_values_without_a_column_name_get_a_safe_one(self):
        self.pivot("k,v\nnew york,1\n2024-01,2\n", {"v": "integer"}, group_by=[], pivot_key="k", value="v", pivot_values=[{"value": "new york"}, {"value": "2024-01"}])
        self.assertEqual(list(self.read()[0]), ["new_york", "V_2024_01"])

    def test_a_non_number_cannot_be_summed_and_leaves_no_group_behind(self):
        res = self.pivot("g,k,v\na,x,1\nb,x,oops\na,x,2\n", {}, group_by=["g"], pivot_key="k", value="v", function="max", pivot_values=[{"value": "x"}])
        self.assertEqual(self.table(), [("a", "2"), ("b", "oops")])                   # max works on text
        res = self.pivot("g,k,v\na,x,1\nb,x,oops\na,x,2\n", {"v": "decimal"}, group_by=["g"], pivot_key="k", value="v", pivot_values=[{"value": "x"}])
        self.assertEqual((res["nodes"]["s"]["rejected"], res["nodes"]["p"]["rejected"]), (1, 0))      # 'oops' is not a decimal: the source rejects it, before the pivot sees it
        res = self.pivot("g,k,v\na,x,1\nb,x,oops\na,x,2\n", {}, group_by=["g"], pivot_key="k", value="v", pivot_values=[{"value": "x"}])
        self.assertEqual(self.table(), [])                                            # text values cannot be summed: every row is rejected
        self.assertEqual(res["nodes"]["p"]["rejected"], 3)
        self.assertEqual(res["rejected_total"], 3)

    def test_no_group_by_gives_one_total_row_even_without_data(self):
        self.pivot(group_by=[])
        self.assertEqual(self.table(), [("250", "150")])
        self.pivot("region,product,quarter,amount\n", group_by=[])
        self.assertEqual(self.table(), [("", "")])
        self.pivot("region,product,quarter,amount\n", group_by=[], function="count", missing="zero")
        self.assertEqual(self.table(), [("0", "0")])
        res = self.pivot("region,product,quarter,amount\n")
        self.assertEqual(self.table(), [])                                            # grouped input with no rows: no groups
        self.assertTrue(res["balanced"])

    def test_group_by_with_empty_values_makes_its_own_group(self):
        self.pivot("g,k,v\n,x,1\n,x,2\na,x,4\n", {"v": "integer"}, group_by=["g"], pivot_key="k", value="v", pivot_values=[{"value": "x", "column": "X"}])
        self.assertEqual(self.table(), [("", "3"), ("a", "4")])

    def test_numbers_group_by_value(self):
        self.pivot("g,k,v\n1,x,1\n1.0,x,2\n", {"g": "decimal", "v": "integer"}, group_by=["g"], pivot_key="k", value="v", pivot_values=[{"value": "x", "column": "X"}])
        self.assertEqual(len(self.read()), 1)

    def test_batches_do_not_change_the_result(self):
        self.pivot()
        whole = self.read()
        self.files(**{"s.csv": SALES})
        spec = {"spec_version": "1.0", "nodes": [src("s", "s.csv", SALES_TYPES), node("p", "pivot", group_by=["region", "product"], pivot_key="quarter", value="amount", pivot_values=Q, unexpected="ignore"), tgt("t")],
                "edges": [edge("s", "p"), edge("p", "t")]}
        run_spec(spec, None, str(self.tmp), batch_size=1)
        self.assertEqual(self.read(), whole)

    def test_large_input(self):
        rows = "\n".join(f"{i % 500},{'Q1' if i % 3 else 'Q2'},{i % 7}" for i in range(60000))
        res = self.pivot("g,k,v\n" + rows + "\n", {"g": "integer", "v": "integer"}, group_by=["g"], pivot_key="k", value="v", pivot_values=Q)
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(len(self.read()), 500)
        self.assertEqual(sum(int(r["Q1"]) + int(r["Q2"]) for r in self.read()), sum(i % 7 for i in range(60000)))
        self.assertTrue(res["balanced"])

    def test_memory_limit_counts_groups_times_columns(self):
        res = self.pivot("g,k,v\n1,Q1,1\n2,Q1,1\n3,Q1,1\n", {"v": "integer"}, group_by=["g"], pivot_key="k", value="v", settings={"max_buffered_rows": 4})
        self.assertEqual(res["status"], "failed")
        self.assertIn("pivot columns is more than 4 cells", res["error"])


class PivotValidation(PivotBase):
    BASE = {"group_by": ["region"], "pivot_key": "quarter", "value": "amount", "pivot_values": Q}

    def check(self, text, **override):
        cfg = {**self.BASE, **override}
        cfg = {k: v for k, v in cfg.items() if v is not ...}
        self.files(**{"s.csv": SALES})
        res = self.run_it([src("s", "s.csv", SALES_TYPES), node("p", "pivot", **cfg), tgt("t")], [edge("s", "p"), edge("p", "t")])
        self.assertEqual(res["status"], "failed", override)
        self.assertTrue(any(text in m and m.startswith("[p]") for m in res["validation_errors"]), (override, res["validation_errors"]))

    def test_messages(self):
        self.check("config.pivot_key must name", pivot_key=...)
        self.check("pivot_key field 'nope' does not exist", pivot_key="nope")
        self.check("also in group_by", group_by=["quarter"])
        self.check("group_by field 'zzz' does not exist", group_by=["zzz"])
        self.check("lists 'region' more than once", group_by=["region", "region"])
        self.check("config.group_by must be a list", group_by="region")
        self.check("config.value must name the field", value=...)
        self.check("value field 'nope' does not exist", value="nope")
        self.check("config.function must be one of", function="median")
        self.check("must list the values to turn into columns", pivot_values=...)
        self.check("must list the values to turn into columns", pivot_values=[])
        self.check("must be an object like", pivot_values=["Q1"])
        self.check("must be a single text", pivot_values=[{"value": ["a"]}])
        self.check("pivot value 'Q1' is listed twice", pivot_values=[{"value": "Q1"}, {"value": "Q1", "column": "X"}])
        self.check("listed twice (ignoring upper / lower case)", pivot_values=[{"value": "Q1"}, {"value": "q1", "column": "X"}], case_sensitive=False)
        self.check("column name '1x' is not valid", pivot_values=[{"value": "Q1", "column": "1x"}])
        self.check("cannot make a column name from it", pivot_values=[{"value": "***"}])
        self.check("output column 'Q_1' is used twice", pivot_values=[{"value": "Q 1"}, {"value": "Q_1"}])
        self.check("output column 'region' is used twice", pivot_values=[{"value": "Q1", "column": "region"}])
        self.check("config.unexpected must be", unexpected="boom")
        self.check("config.other_column must be a valid new field name", unexpected="other")
        self.check("other_column 'Q1' is already used", unexpected="other", other_column="Q1")
        self.check("only applies when unexpected is 'other'", other_column="OTHER")
        self.check("config.missing must be", missing="x")
        self.check("only works with the functions sum, count and count_all", missing="zero", function="max")
        self.check("config.case_sensitive must be true or false", case_sensitive="no")
        self.check("limit is 1000 columns", pivot_values=[{"value": i, "column": f"C{i}"} for i in range(1001)])

    def test_count_all_needs_no_value_field(self):
        self.files(**{"s.csv": SALES})
        res = self.run_it([src("s", "s.csv", SALES_TYPES), node("p", "pivot", group_by=["region"], pivot_key="quarter", function="count_all", pivot_values=Q, unexpected="ignore"), tgt("t")],
                          [edge("s", "p"), edge("p", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.read()[0], {"region": "North", "Q1": "2", "Q2": "1"})

    def test_several_messages_at_once(self):
        self.files(**{"s.csv": SALES})
        res = self.run_it([src("s", "s.csv", SALES_TYPES), node("p", "pivot", group_by=["zzz"], pivot_key="nope", function="x", pivot_values=[]), tgt("t")], [edge("s", "p"), edge("p", "t")])
        self.assertGreaterEqual(len(res["validation_errors"]), 4)


class PivotSchema(PivotBase):
    def test_output_fields_flow_downstream(self):
        self.files(**{"s.csv": SALES})
        spec = {"spec_version": "1.0", "nodes": [src("s", "s.csv", SALES_TYPES), node("p", "pivot", group_by=["region"], pivot_key="quarter", value="amount", pivot_values=Q, unexpected="other", other_column="REST"),
                                                 node("e", "expression", ports=[{"name": "region", "input": True, "output": True}, {"name": "Q1", "input": True}, {"name": "Q2", "input": True}, {"name": "REST", "input": True},
                                                                 {"name": "TOTAL", "output": True, "expr": "NVL(Q1, 0) + NVL(Q2, 0) + NVL(REST, 0)"}]), tgt("t")],
                "edges": [edge("s", "p"), edge("p", "e"), edge("e", "t")]}
        plan = build_plan(spec, str(self.tmp))
        self.assertEqual(plan.fields["p"], ["region", "Q1", "Q2", "REST"])
        self.assertEqual(plan.fields["e"], ["region", "TOTAL"])

    def test_downstream_filter_expression_sorter_and_aggregator(self):
        sorter = node("o", "sorter", keys=[{"field": "TOTAL", "order": "desc"}])
        e = node("e", "expression", ports=[{"name": "region", "input": True, "output": True}, {"name": "Q1", "input": True}, {"name": "Q2", "input": True},
                                           {"name": "TOTAL", "output": True, "expr": "NVL(Q1, 0) + NVL(Q2, 0)"}])
        flt = node("f", "filter", condition="TOTAL > 0")
        res = self.pivot(group_by=["region"], nodes_after=[e, flt, sorter], edges_after=[edge("p", "e"), edge("e", "f"), edge("f", "o")], last="o")
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.table(), [("North", "300"), ("South", "100")])
        self.assertEqual(res["nodes"]["f"]["filtered"], 1)                            # West has nothing to add up
        self.assertTrue(res["balanced"], res["nodes"])

    def test_spec_round_trips_as_json(self):
        self.files(**{"s.csv": SALES})
        cfg = {"group_by": ["region"], "pivot_key": "quarter", "value": "amount", "function": "sum", "pivot_values": [{"value": "Q1", "column": "FIRST"}], "unexpected": "ignore"}
        spec = {"spec_version": "1.0", "nodes": [src("s", "s.csv", SALES_TYPES), node("p", "pivot", **cfg), tgt("t")], "edges": [edge("s", "p"), edge("p", "t")]}
        self.assertEqual(json.loads(json.dumps(spec))["nodes"][1]["config"], cfg)
        self.assertEqual(build_plan(json.loads(json.dumps(spec)), str(self.tmp)).fields["p"], ["region", "FIRST"])


class UnpivotBase(Base):
    def unpivot(self, csv=WIDE, types=WIDE_TYPES, settings=None, nodes_after=(), edges_after=(), last="u", **config):
        self.files(**{"w.csv": csv})
        cfg = {"columns": ["q1", "q2", "q3"], **config}
        nodes = [src("w", "w.csv", types), node("u", "unpivot", **cfg), *nodes_after, tgt("t")]
        return self.run_it(nodes, [edge("w", "u"), *edges_after, edge(last, "t")], settings=settings)

    def table(self):
        return [tuple(r.values()) for r in self.read()]


class UnpivotTests(UnpivotBase):
    def test_columns_become_rows_with_the_default_names(self):
        res = self.unpivot()
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(list(self.read()[0]), ["id", "name", "ATTRIBUTE", "VALUE"])
        self.assertEqual(self.table(), [("1", "Ann", "q1", "10"), ("1", "Ann", "q2", "20"), ("1", "Ann", "q3", "30"), ("2", "Bob", "q1", "5"), ("2", "Bob", "q3", "15")])
        u = res["nodes"]["u"]
        self.assertEqual((u["rows_in"], u["rows_out"], u["rejected"]), (3, 5, 0))       # more rows out than in, and still balanced
        self.assertEqual((u["details"]["values_written"], u["details"]["nulls_skipped"]), (5, 4))
        self.assertTrue(res["balanced"], res["nodes"])

    def test_null_values_can_be_included(self):
        res = self.unpivot(include_nulls=True)
        self.assertEqual(len(self.read()), 9)
        self.assertEqual(self.table()[4], ("2", "Bob", "q2", ""))
        self.assertEqual(res["nodes"]["u"]["details"]["nulls_skipped"], 0)
        self.assertTrue(res["balanced"], res["nodes"])

    def test_custom_names_and_labels(self):
        self.unpivot(name_column="QUARTER", value_column="UNITS", labels={"q1": "Quarter 1", "q3": "Quarter 3"})
        self.assertEqual(list(self.read()[0]), ["id", "name", "QUARTER", "UNITS"])
        self.assertEqual([r["QUARTER"] for r in self.read()][:3], ["Quarter 1", "q2", "Quarter 3"])

    def test_only_the_chosen_identifier_columns_are_kept(self):
        self.unpivot(id_columns=["id"])
        self.assertEqual(list(self.read()[0]), ["id", "ATTRIBUTE", "VALUE"])
        self.unpivot(columns=["q1"])
        self.assertEqual(list(self.read()[0]), ["id", "name", "q2", "q3", "ATTRIBUTE", "VALUE"])         # everything not unpivoted stays

    def test_single_column_and_all_columns(self):
        self.unpivot(columns=["q1"], id_columns=["id"])
        self.assertEqual(self.table(), [("1", "q1", "10"), ("2", "q1", "5")])
        self.unpivot("a,b\n1,x\n", {"a": "integer"}, columns=["a", "b"], value_type="string")
        self.assertEqual(self.table(), [("a", "1"), ("b", "x")])

    def test_type_conversion(self):
        self.unpivot(value_type="float")
        self.assertEqual([r["VALUE"] for r in self.read()][:3], ["10.0", "20.0", "30.0"])
        self.unpivot(value_type="decimal")
        self.assertEqual(self.read()[0]["VALUE"], "10")
        self.unpivot("id,a,b\n1,5,x\n", {"id": "integer", "a": "integer"}, columns=["a", "b"], value_type="string")
        self.assertEqual(self.table(), [("1", "a", "5"), ("1", "b", "x")])

    def test_text_columns_convert_to_numbers_or_reject_the_row(self):
        csv = "id,a,b\n1,10,20\n2,30,oops\n3,40,50\n"
        res = self.unpivot(csv, {"id": "integer"}, columns=["a", "b"], value_type="integer", settings={"rejects_path": "rej.csv"})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertEqual(self.table(), [("1", "a", "10"), ("1", "b", "20"), ("3", "a", "40"), ("3", "b", "50")])      # row 2 is rejected as a whole
        self.assertEqual(res["rejects_sample"][0]["code"], "UNPIVOT_ERROR")
        self.assertIn("column b", res["rejects_sample"][0]["message"])
        self.assertTrue(res["balanced"], res["nodes"])
        res = self.unpivot(csv, {"id": "integer"}, columns=["a", "b"], value_type="integer", convert_errors="null")
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([t for t in self.table() if t[0] == "2"], [("2", "a", "30")])                    # the failed value became empty, and empty values are left out
        self.assertEqual(res["nodes"]["u"]["details"]["values_set_to_null_after_failed_conversion"], 1)
        res = self.unpivot(csv, {"id": "integer"}, columns=["a", "b"], value_type="integer", convert_errors="null", include_nulls=True)
        self.assertIn(("2", "b", ""), self.table())

    def test_incompatible_types_are_caught_when_no_datatype_is_chosen(self):
        csv = "id,n,t\n1,5,x\n2,6,\n"
        res = self.unpivot(csv, {"id": "integer", "n": "integer"}, columns=["n", "t"], settings={"rejects_path": "rej.csv"})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertEqual(res["rejects_sample"][0]["code"], "UNPIVOT_ERROR")
        self.assertIn("holds a str value ('x') but the other values are number: choose a datatype", res["rejects_sample"][0]["message"])
        self.assertEqual(self.table(), [("2", "n", "6")])
        res = self.unpivot(csv, {"id": "integer", "n": "integer"}, columns=["n", "t"], value_type="string")
        self.assertEqual(res["status"], "succeeded", res)                                                 # the datatype setting resolves it
        self.assertEqual(self.table(), [("1", "n", "5"), ("1", "t", "x"), ("2", "n", "6")])

    def test_integers_and_decimals_are_compatible(self):
        res = self.unpivot("id,a,b\n1,5,2.50\n", {"id": "integer", "a": "integer", "b": "decimal"}, columns=["a", "b"])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.table(), [("1", "a", "5"), ("1", "b", "2.50")])

    def test_empty_input_and_rows_with_only_empty_values(self):
        res = self.unpivot("id,name,q1,q2,q3\n")
        self.assertEqual((res["status"], self.read()), ("succeeded", []))
        self.assertTrue(res["balanced"])
        res = self.unpivot("id,name,q1,q2,q3\n3,Cy,,,\n")
        self.assertEqual(self.read(), [])
        self.assertEqual((res["nodes"]["u"]["rows_in"], res["nodes"]["u"]["rows_out"]), (1, 0))
        self.assertTrue(res["balanced"], res["nodes"])

    def test_batches_do_not_change_the_result(self):
        self.unpivot()
        whole = self.read()
        spec = {"spec_version": "1.0", "nodes": [src("w", "w.csv", WIDE_TYPES), node("u", "unpivot", columns=["q1", "q2", "q3"]), tgt("t")], "edges": [edge("w", "u"), edge("u", "t")]}
        run_spec(spec, None, str(self.tmp), batch_size=1)
        self.assertEqual(self.read(), whole)

    def test_large_input_streams(self):
        rows = "\n".join(f"{i},{i},{i * 2},{i * 3}" for i in range(40000))
        res = self.unpivot("id,a,b,c\n" + rows + "\n", {"id": "integer", "a": "integer", "b": "integer", "c": "integer"}, columns=["a", "b", "c"])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(res["nodes"]["u"]["rows_out"], 120000)                       # 3 values for each of the 40000 rows: zero is a value, not empty
        self.assertTrue(res["balanced"], res["nodes"])


class UnpivotValidation(UnpivotBase):
    def check(self, text, **override):
        cfg = {"columns": ["q1", "q2"], **override}
        cfg = {k: v for k, v in cfg.items() if v is not ...}
        self.files(**{"w.csv": WIDE})
        res = self.run_it([src("w", "w.csv", WIDE_TYPES), node("u", "unpivot", **cfg), tgt("t")], [edge("w", "u"), edge("u", "t")])
        self.assertEqual(res["status"], "failed", override)
        self.assertTrue(any(text in m and m.startswith("[u]") for m in res["validation_errors"]), (override, res["validation_errors"]))

    def test_messages(self):
        self.check("config.columns needs at least one field", columns=...)
        self.check("config.columns needs at least one field", columns=[])
        self.check("columns field 'nope' does not exist upstream", columns=["nope"])
        self.check("lists 'q1' more than once", columns=["q1", "q1"])
        self.check("config.columns must be a list of field names", columns="q1")
        self.check("id_columns field 'zzz' does not exist", id_columns=["zzz"])
        self.check("cannot be both unpivoted and an identifier field", id_columns=["q1"])
        self.check("name_column must be a valid field name", name_column="1bad")
        self.check("value_column must be a valid field name", value_column="")
        self.check("name_column 'id' is already one of the fields that stay", name_column="id")
        self.check("value_column 'name' is already one of the fields that stay", value_column="name")
        self.check("name_column and value_column must be different", name_column="X", value_column="X")
        self.check("config.value_type must be 'auto'", value_type="number")
        self.check("config.convert_errors must be", convert_errors="skip")
        self.check("config.include_nulls must be true or false", include_nulls="yes")
        self.check("config.labels must map", labels=["q1"])
        self.check("labels names 'q3', which is not one of the unpivoted columns", labels={"q3": "x"})
        self.check("would hold 'same' for more than one column", labels={"q1": "same", "q2": "same"})
        self.check("would hold 'q2' for more than one column", labels={"q1": "q2"})

    def test_a_name_may_reuse_an_unpivoted_column_name(self):
        res = self.unpivot(name_column="q1", value_column="q2", columns=["q3"], id_columns=["id"])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(list(self.read()[0]), ["id", "q1", "q2"])


class UnpivotSchema(UnpivotBase):
    def test_output_fields_and_downstream_use(self):
        self.files(**{"w.csv": WIDE})
        spec = {"spec_version": "1.0", "nodes": [src("w", "w.csv", WIDE_TYPES), node("u", "unpivot", columns=["q1", "q2", "q3"], name_column="QTR", value_column="UNITS", id_columns=["id"]),
                                                 node("f", "filter", condition="UNITS > 10"), tgt("t")], "edges": [edge("w", "u"), edge("u", "f"), edge("f", "t")]}
        plan = build_plan(spec, str(self.tmp))
        self.assertEqual(plan.fields["u"], ["id", "QTR", "UNITS"])
        self.assertEqual(plan.fields["f"], ["id", "QTR", "UNITS"])
        spec["nodes"][2]["config"]["condition"] = "q1 > 10"                    # the unpivoted column is gone downstream
        with self.assertRaises(SpecError) as cm:
            build_plan(spec, str(self.tmp))
        self.assertIn("q1", " ".join(cm.exception.messages))

    def test_downstream_expression_and_aggregator(self):
        agg = node("a", "aggregator", group_by=["id"], aggregates=[{"name": "TOTAL", "function": "sum", "field": "VALUE"}])
        res = self.unpivot(nodes_after=[agg], edges_after=[edge("u", "a")], last="a")
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.table(), [("1", "60"), ("2", "20")])
        self.assertTrue(res["balanced"], res["nodes"])


class RoundTrip(Base):
    def test_unpivot_then_pivot_restores_the_table(self):
        self.files(**{"w.csv": WIDE})
        nodes = [src("w", "w.csv", WIDE_TYPES), node("u", "unpivot", columns=["q1", "q2", "q3"], include_nulls=True),
                 node("p", "pivot", group_by=["id", "name"], pivot_key="ATTRIBUTE", value="VALUE", function="single",
                      pivot_values=[{"value": "q1"}, {"value": "q2"}, {"value": "q3"}]), tgt("t")]
        res = self.run_it(nodes, [edge("w", "u"), edge("u", "p"), edge("p", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([tuple(r.values()) for r in self.read()], [("1", "Ann", "10", "20", "30"), ("2", "Bob", "5", "", "15"), ("3", "Cy", "", "", "")])
        self.assertTrue(res["balanced"], res["nodes"])

    def test_pivot_then_unpivot(self):
        self.files(**{"s.csv": SALES})
        nodes = [src("s", "s.csv", SALES_TYPES), node("p", "pivot", group_by=["region"], pivot_key="quarter", value="amount", pivot_values=Q, unexpected="ignore"),
                 node("u", "unpivot", columns=["Q1", "Q2"], name_column="QUARTER", value_column="AMOUNT"), tgt("t")]
        res = self.run_it(nodes, [edge("s", "p"), edge("p", "u"), edge("u", "t")])
        self.assertEqual([tuple(r.values()) for r in self.read()], [("North", "Q1", "150"), ("North", "Q2", "150"), ("South", "Q1", "100")])
        self.assertTrue(res["balanced"], res["nodes"])


if __name__ == "__main__":
    unittest.main()


class SampleMapping(Base):
    def test_pivot_sample_runs_and_is_balanced(self):
        import shutil
        from pathlib import Path
        samples = Path(__file__).resolve().parent.parent / "samples"
        from tests.sample_files import stage_sources
        stage_sources(self.tmp, "orders.csv")
        from engine.runner import run_spec
        res = run_spec(json.loads((samples / "orders_pivot.json").read_text()), None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertTrue(res["balanced"], res["nodes"])
        wide, long_ = self.read("target_files/orders_by_status.csv"), self.read("target_files/orders_long.csv")
        self.assertEqual(len(wide), 7)
        self.assertEqual(len(long_), 14)
        self.assertEqual(next(r for r in wide if r["CUSTOMER_ID"] == "1")["PAID_AMOUNT"], "349.50")
