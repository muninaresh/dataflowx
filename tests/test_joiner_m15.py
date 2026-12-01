"""M15: Joiner datatype validation, advanced condition, output columns, and case-insensitive column name conflicts."""
import unittest

from engine.spec import build_plan, save_blockers
from engine.ops import SpecError
from tests.test_transforms import Base, src, tgt, node, edge

CUST = {"id": "integer", "name": "string", "limit": "decimal"}
ORD = {"order_id": "integer", "cust": "integer", "amount": "decimal"}
FILES = {"c.csv": "id,name,limit\n1,Ann,50\n2,Bob,5\n3,Cy,100\n", "o.csv": "order_id,cust,amount\n10,1,20\n11,1,5\n12,2,30\n13,9,1\n"}


class JoinerM15(Base):
    def run_join(self, cfg, nodes_extra=(), extra_edges=(), cust=CUST, orders=ORD):
        self.files(**FILES)
        return self.run_it([src("c", "c.csv", cust), src("o", "o.csv", orders), node("j", "joiner", **cfg), *nodes_extra, tgt("t")],
                           [edge("c", "j", "left"), edge("o", "j", "right"), *(extra_edges or [edge("j", "t")])])

    def errors(self, res):
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual(res["phase"], "validation", res)
        return res["validation_errors"]

    # ---- 1. datatype validation
    def test_mismatched_types_name_both_columns_and_block_the_run(self):
        errs = self.errors(self.run_join({"conditions": [{"left": "name", "right": "cust"}]}))
        self.assertEqual(len(errs), 1)
        self.assertIn("data type mismatch", errs[0])
        self.assertIn("'name' is string", errs[0])
        self.assertIn("'cust' is integer", errs[0])
        self.assertEqual(save_blockers(errs), errs)

    def test_number_types_are_compatible_with_each_other(self):
        res = self.run_join({"conditions": [{"left": "id", "right": "cust"}]}, orders={**ORD, "cust": "decimal"})
        self.assertEqual(res["status"], "succeeded", res)

    def test_a_column_of_unknown_type_is_never_reported(self):
        # an expression output without a declared type has no known type: nothing can be said about it
        self.files(**FILES)
        calc = node("e", "expression", ports=[{"name": "cust", "input": True, "output": True}, {"name": "X", "output": True, "expr": "cust + 1"}])
        res = self.run_it([src("c", "c.csv", CUST), src("o", "o.csv", ORD), calc, node("j", "joiner", conditions=[{"left": "name", "right": "X"}]), tgt("t")],
                          [edge("o", "e"), edge("c", "j", "left"), edge("e", "j", "right"), edge("j", "t")])
        self.assertEqual(res["status"], "succeeded", res)

    # ---- 2. advanced condition
    def test_advanced_condition_with_and_or_and_brackets(self):
        res = self.run_join({"join_type": "inner", "condition_mode": "advanced", "right_prefix": "o_",
                             "condition": "id = cust AND (amount > 10 OR name = 'Bob')"})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(sorted((r["name"], r["order_id"]) for r in self.read()), [("Ann", "10"), ("Bob", "12")])
        self.assertTrue(res["balanced"])

    def test_advanced_condition_can_join_on_a_range_without_any_equality(self):
        res = self.run_join({"join_type": "inner", "condition_mode": "advanced", "condition": "amount > limit"})
        self.assertEqual(res["status"], "succeeded", res)
        # amount > limit: 20>50 no, 5>50 no, 30>50 no, 1>50 no ... and against Bob (5): 20, 30 qualify
        self.assertEqual(sorted((r["name"], r["order_id"]) for r in self.read()), [("Bob", "10"), ("Bob", "12")])

    def test_advanced_left_join_keeps_unmatched_rows_and_stays_balanced(self):
        res = self.run_join({"join_type": "left", "condition_mode": "advanced", "condition": "id = cust AND amount > 10"})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(sorted((r["name"], r["order_id"]) for r in self.read()), [("Ann", "10"), ("Bob", "12"), ("Cy", "")])
        self.assertTrue(res["balanced"])

    def test_advanced_full_join_emits_unmatched_right_rows(self):
        res = self.run_join({"join_type": "full", "condition_mode": "advanced", "condition": "id = cust"})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(len(self.read()), 5)       # 3 matches + Cy + order 13
        self.assertTrue(res["balanced"])

    def test_advanced_uses_the_prefixed_name_for_a_colliding_right_column(self):
        self.files(**{"l.csv": "k,v\n1,a\n2,b\n", "r.csv": "k,v\n1,x\n2,y\n"})
        res = self.run_it([src("l", "l.csv", {"k": "integer"}), src("r", "r.csv", {"k": "integer"}),
                           node("j", "joiner", condition_mode="advanced", condition="k = right_k AND v <> right_v"), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(len(self.read()), 2)

    def test_advanced_condition_problems_are_reported(self):
        self.assertTrue(any("advanced condition" in e for e in self.errors(self.run_join({"condition_mode": "advanced", "condition": "id = = cust"}))))
        errs = self.errors(self.run_join({"condition_mode": "advanced", "condition": "ID = cust"}))
        self.assertTrue(any("unknown column 'ID'" in e and "did you mean 'id'" in e for e in errs), errs)
        errs = self.errors(self.run_join({"condition_mode": "advanced", "condition": "name = cust"}))
        self.assertTrue(any("data type mismatch" in e and "'name'" in e and "'cust'" in e for e in errs), errs)
        errs = self.errors(self.run_join({"condition_mode": "advanced", "condition": "id + cust"}))
        self.assertTrue(any("must give true or false" in e for e in errs), errs)
        errs = self.errors(self.run_join({"condition_mode": "advanced", "condition": "id AND cust"}))
        self.assertTrue(any("AND needs true/false" in e for e in errs), errs)
        self.assertTrue(any("empty" in e.lower() for e in self.errors(self.run_join({"condition_mode": "advanced", "condition": ""}))))
        self.assertTrue(any("condition_mode" in e for e in self.errors(self.run_join({"condition_mode": "wild", "conditions": [{"left": "id", "right": "cust"}]}))))

    def test_simple_mode_stays_the_default_and_ignores_a_leftover_advanced_text(self):
        res = self.run_join({"conditions": [{"left": "id", "right": "cust"}], "condition": "this is not valid ((("})
        self.assertEqual(res["status"], "succeeded", res)

    # ---- 4. output columns
    def test_only_the_selected_columns_leave_the_joiner_and_they_can_be_renamed(self):
        cols = [{"side": "left", "name": "id"}, {"side": "left", "name": "name", "output": "customer"}, {"side": "left", "name": "limit", "include": False},
                {"side": "right", "name": "order_id"}, {"side": "right", "name": "cust", "include": False}, {"side": "right", "name": "amount", "output": "total"}]
        res = self.run_join({"conditions": [{"left": "id", "right": "cust"}], "output_columns": cols})
        self.assertEqual(res["status"], "succeeded", res)
        rows = self.read()
        self.assertEqual(list(rows[0]), ["id", "customer", "order_id", "total"])
        plan = build_plan({"spec_version": "1.0", "nodes": [src("c", "c.csv", CUST), src("o", "o.csv", ORD), node("j", "joiner", conditions=[{"left": "id", "right": "cust"}], output_columns=cols), tgt("t")],
                           "edges": [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")]}, str(self.tmp))
        self.assertEqual(plan.fields["j"], ["id", "customer", "order_id", "total"])

    def test_an_excluded_column_is_not_available_downstream(self):
        cols = [{"side": "left", "name": "id"}, {"side": "right", "name": "amount"}]
        flt = node("f", "filter", condition="cust > 1")
        errs = self.errors(self.run_join({"conditions": [{"left": "id", "right": "cust"}], "output_columns": cols}, [flt], [edge("j", "f"), edge("f", "t")]))
        self.assertTrue(any("[f]" in e and "'cust'" in e for e in errs), errs)

    def test_the_condition_may_use_a_column_that_is_not_in_the_output(self):
        res = self.run_join({"condition_mode": "advanced", "condition": "id = cust", "output_columns": [{"side": "left", "name": "name"}, {"side": "right", "name": "amount"}]})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(list(self.read()[0]), ["name", "amount"])

    def test_duplicate_output_names_are_found_ignoring_case(self):
        self.files(**{"l.csv": "CustomerID,v\n1,a\n", "r.csv": "customerid,w\n1,x\n"})
        cols = [{"side": "left", "name": "CustomerID"}, {"side": "right", "name": "customerid"}]
        res = self.run_it([src("l", "l.csv"), src("r", "r.csv"), node("j", "joiner", conditions=[{"left": "CustomerID", "right": "customerid"}], output_columns=cols), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        errs = self.errors(res)
        self.assertTrue(any("column name conflict" in e and "'CustomerID'" in e and "'customerid'" in e for e in errs), errs)
        self.assertEqual(save_blockers(errs), errs)
        cols[1]["output"] = "order_customer"
        ok = self.run_it([src("l", "l.csv"), src("r", "r.csv"), node("j", "joiner", conditions=[{"left": "CustomerID", "right": "customerid"}], output_columns=cols), tgt("t")],
                         [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual(ok["status"], "succeeded", ok)

    def test_output_column_problems(self):
        base = {"conditions": [{"left": "id", "right": "cust"}]}
        errs = self.errors(self.run_join({**base, "output_columns": [{"side": "left", "name": "gone"}]}))
        self.assertTrue(any("'gone' does not exist on the left input" in e for e in errs), errs)
        errs = self.errors(self.run_join({**base, "output_columns": [{"side": "left", "name": "id", "include": False}]}))
        self.assertTrue(any("no output columns are selected" in e for e in errs), errs)
        errs = self.errors(self.run_join({**base, "output_columns": [{"side": "left", "name": "id", "output": "bad name"}]}))
        self.assertTrue(any("not valid" in e for e in errs), errs)
        errs = self.errors(self.run_join({**base, "output_columns": "all"}))
        self.assertTrue(any("must be a list" in e for e in errs), errs)
        # a column that was removed upstream but is already unticked is not a problem
        ok = self.run_join({**base, "output_columns": [{"side": "left", "name": "id"}, {"side": "left", "name": "gone", "include": False}]})
        self.assertEqual(ok["status"], "succeeded", ok)

    def test_without_output_columns_nothing_changes(self):
        res = self.run_join({"conditions": [{"left": "id", "right": "cust"}]})
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(list(self.read()[0]), ["id", "name", "limit", "order_id", "cust", "amount"])

    def test_default_naming_prefixes_names_that_differ_only_by_case(self):
        self.files(**{"l.csv": "CustomerID,v\n1,a\n", "r.csv": "customerid,w\n1,x\n"})
        res = self.run_it([src("l", "l.csv"), src("r", "r.csv"), node("j", "joiner", conditions=[{"left": "CustomerID", "right": "customerid"}]), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(list(self.read()[0]), ["CustomerID", "v", "right_customerid", "w"])

    # ---- 3. column names compared ignoring case, in every transformation
    def test_a_file_with_headers_that_differ_only_by_case_is_a_name_conflict(self):
        self.files(**{"d.csv": "CustomerID,customerid,x\n1,2,3\n"})
        res = self.run_it([src("s", "d.csv"), tgt("t")], [edge("s", "t")])
        errs = self.errors(res)
        self.assertTrue(any("[s]" in e and ("column name conflict" in e or "duplicate" in e) for e in errs), errs)

    def test_expression_ports_that_differ_only_by_case_conflict(self):
        self.files(**{"d.csv": "a\n1\n"})
        ports = [{"name": "a", "input": True, "output": True}, {"name": "A", "output": True, "expr": "a + 1"}]
        errs = self.errors(self.run_it([src("s", "d.csv", {"a": "integer"}), node("e", "expression", ports=ports), tgt("t")], [edge("s", "e"), edge("e", "t")]))
        self.assertTrue(any("[e]" in e and "column name conflict" in e and "'a'" in e and "'A'" in e for e in errs), errs)
        self.assertTrue(save_blockers(errs))

    def test_a_variable_cannot_reuse_a_port_name_in_another_case(self):
        self.files(**{"d.csv": "a\n1\n"})
        ports = [{"name": "a", "input": True, "output": True}, {"name": "TMP", "variable": True, "expr": "a"}, {"name": "tmp", "output": True, "expr": "TMP"}]
        errs = self.errors(self.run_it([src("s", "d.csv", {"a": "integer"}), node("e", "expression", ports=ports), tgt("t")], [edge("s", "e"), edge("e", "t")]))
        self.assertTrue(any("column name conflict" in e for e in errs), errs)

    def test_aggregator_result_names_are_compared_ignoring_case(self):
        self.files(**{"d.csv": "g,v\nx,1\n"})
        agg = node("a", "aggregator", group_by=["g"], aggregates=[{"name": "G", "function": "count_all"}])
        errs = self.errors(self.run_it([src("s", "d.csv", {"v": "integer"}), agg, tgt("t")], [edge("s", "a"), edge("a", "t")]))
        self.assertTrue(any("[a]" in e and "column name conflict" in e for e in errs), errs)

    def test_a_conflict_does_not_hide_the_field_list_the_designer_needs(self):
        self.files(**{"d.csv": "CustomerID,customerid\n1,2\n"})
        with self.assertRaises(SpecError) as cm:
            build_plan({"spec_version": "1.0", "nodes": [src("s", "d.csv"), tgt("t")], "edges": [edge("s", "t")]}, str(self.tmp))
        self.assertEqual(cm.exception.fields["s"], ["CustomerID", "customerid"])


class BrowserAndEngineAgree(unittest.TestCase):
    def test_the_designer_blocks_on_the_same_phrases_as_the_engine(self):
        from pathlib import Path
        from engine.spec import SAVE_BLOCKERS
        js = (Path(__file__).resolve().parents[1] / "frontend" / "js" / "model.js").read_text()
        for phrase in SAVE_BLOCKERS:
            self.assertIn(f'"{phrase}"', js)


if __name__ == "__main__":
    unittest.main()


class NewerTransformations(Base):
    def test_types_pass_through_deduplicate_and_row_existence(self):
        self.files(**{"l.csv": "k,v\n1,a\n", "r.csv": "k,w\n1,x\n", "ref.csv": "k\n1\n"})
        nodes = [src("l", "l.csv", {"k": "string"}), src("ref", "ref.csv"), src("r", "r.csv", {"k": "integer"}),
                 node("d", "deduplicate", scope="columns", columns=["k"], keep="first"),
                 node("x", "row_existence", mode="exists", conditions=[{"primary": "k", "reference": "k"}]),
                 node("j", "joiner", conditions=[{"left": "k", "right": "k"}], right_prefix="r_"), tgt("t")]
        edges = [edge("l", "d"), edge("d", "x", "primary"), edge("ref", "x", "reference"), edge("x", "j", "left"), edge("r", "j", "right"), edge("j", "t")]
        res = self.run_it(nodes, edges)
        self.assertEqual(res["status"], "failed", res)
        self.assertTrue(any("data type mismatch" in e and "'k' is string" in e and "'k' is integer" in e for e in res["validation_errors"]), res)
