"""Joiner, Aggregator, Sorter, Union and branching, tested end to end through the engine with small CSV files."""
import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.runner import run_spec
from engine.spec import build_plan
from engine.ops import SpecError

CUSTOMERS = "id,name,region\n1,Ann,N\n2,Bob,S\n3,Cy,N\n4,Di,\n"
ORDERS = "order_id,cust,amount\n10,1,100.50\n11,1,20.00\n12,2,5.00\n13,9,7.00\n14,,3.00\n"
CUST_TYPES = {"id": "integer"}
ORDER_TYPES = {"order_id": "integer", "cust": "integer", "amount": "decimal"}


def src(nid, path, schema=None):
    return {"id": nid, "type": "csv_source", "config": {"path": path, **({"schema": schema} if schema else {})}}


def tgt(nid, path="out.csv", fields=None):
    return {"id": nid, "type": "csv_target", "config": {"path": path, "strategy": "truncate_load", "confirm_truncate": True, **({"fields": fields} if fields else {})}}


def node(nid, kind, **config):
    return {"id": nid, "type": kind, "config": config}


def edge(a, b, port="in"):
    return {"from": f"{a}.out", "to": f"{b}.{port}"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def files(self, **named):
        for name, text in named.items():
            (self.tmp / name).write_text(text)

    def run_it(self, nodes, edges, settings=None, **kw):
        spec = {"spec_version": "1.0", "nodes": nodes, "edges": edges, **({"settings": settings} if settings else {})}
        return run_spec(spec, None, str(self.tmp), **kw)

    def read(self, path="out.csv"):
        with open(self.tmp / path, newline="") as fh:
            return list(csv.DictReader(fh))


class JoinerTests(Base):
    def join(self, jt, **extra):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        cfg = {"join_type": jt, "conditions": [{"left": "id", "right": "cust"}], **extra}
        res = self.run_it([src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("j", "joiner", **cfg), tgt("t")],
                          [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")])
        return res

    def test_inner_join(self):
        res = self.join("inner")
        self.assertEqual(res["status"], "succeeded", res)
        rows = self.read()
        self.assertEqual([(r["name"], r["order_id"]) for r in rows], [("Ann", "10"), ("Ann", "11"), ("Bob", "12")])
        j = res["nodes"]["j"]
        self.assertEqual((j["rows_in"], j["rows_out"], j["filtered"]), (4 + 5, 3, 2))      # Cy and Di have no orders
        self.assertEqual(j["details"]["pairs"], 3)
        self.assertTrue(res["balanced"], res["nodes"])

    def test_left_join_keeps_unmatched_left_rows_with_empty_right_fields(self):
        res = self.join("left")
        rows = self.read()
        self.assertEqual(len(rows), 5)
        cy = [r for r in rows if r["name"] == "Cy"][0]
        self.assertEqual((cy["order_id"], cy["amount"]), ("", ""))
        self.assertTrue(res["balanced"])

    def test_right_join_keeps_unmatched_right_rows_including_null_keys(self):
        res = self.join("right")
        rows = self.read()
        self.assertEqual(len(rows), 5)
        orphans = [r for r in rows if r["name"] == ""]
        self.assertEqual(sorted(r["order_id"] for r in orphans), ["13", "14"])     # order 14 has a NULL key: never matches
        self.assertTrue(res["balanced"])

    def test_full_join(self):
        res = self.join("full")
        self.assertEqual(len(self.read()), 7)
        self.assertEqual(res["nodes"]["j"]["details"]["left_unmatched"], 2)
        self.assertEqual(res["nodes"]["j"]["details"]["right_unmatched"], 2)
        self.assertTrue(res["balanced"])

    def test_null_keys_never_match_each_other(self):
        self.files(**{"l.csv": "k,v\n,1\n2,2\n", "r.csv": "k,w\n,9\n2,8\n"})
        res = self.run_it([src("l", "l.csv"), src("r", "r.csv"), node("j", "joiner", join_type="inner", conditions=[{"left": "k", "right": "k"}], right_prefix="r_"), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual([(r["k"], r["v"], r["w"]) for r in self.read()], [("2", "2", "8")])    # only the colliding key column gets the prefix (r_k)
        self.assertTrue(res["balanced"])

    def test_name_collisions_get_a_prefix_or_an_error(self):
        self.files(**{"c.csv": CUSTOMERS})
        nodes = [src("a", "c.csv", CUST_TYPES), src("b", "c.csv", CUST_TYPES), node("j", "joiner", join_type="inner", conditions=[{"left": "id", "right": "id"}]), tgt("t")]
        edges = [edge("a", "j", "left"), edge("b", "j", "right"), edge("j", "t")]
        res = self.run_it(nodes, edges)
        self.assertEqual(res["status"], "succeeded", res)
        with open(self.tmp / "out.csv") as fh:
            self.assertEqual(fh.readline().strip(), "id,name,region,right_id,right_name,right_region")
        nodes[2]["config"]["right_prefix"] = ""
        bad = self.run_it(nodes, edges)
        self.assertEqual(bad["phase"], "validation")
        self.assertTrue(any("appears twice" in e for e in bad["validation_errors"]))

    def test_all_conditions_must_match(self):
        self.files(**{"l.csv": "a,b,v\n1,x,L1\n1,y,L2\n", "r.csv": "a,b,w\n1,y,R1\n2,x,R2\n"})
        res = self.run_it([src("l", "l.csv"), src("r", "r.csv"), node("j", "joiner", conditions=[{"left": "a", "right": "a"}, {"left": "b", "right": "b"}], right_prefix="r_"), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual([(r["v"], r["w"]) for r in self.read()], [("L2", "R1")])

    def test_text_and_number_columns_cannot_be_joined(self):
        # before M15 this ran and matched nothing; now the mismatch is a validation error that names both columns and their types
        self.files(**{"l.csv": "k\n1\n", "r.csv": "k,w\n1,x\n"})
        res = self.run_it([src("l", "l.csv", {"k": "string"}), src("r", "r.csv", {"k": "integer"}), node("j", "joiner", conditions=[{"left": "k", "right": "k"}], right_prefix="r_"), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["phase"], "validation")
        self.assertTrue(any("data type mismatch" in e and "'k' is string" in e and "'k' is integer" in e for e in res["validation_errors"]), res)

    def test_one_to_many_and_many_to_many_multiply_rows(self):
        self.files(**{"l.csv": "k,v\n1,a\n1,b\n", "r.csv": "k,w\n1,x\n1,y\n1,z\n"})
        res = self.run_it([src("l", "l.csv"), src("r", "r.csv"), node("j", "joiner", conditions=[{"left": "k", "right": "k"}], right_prefix="r_"), tgt("t")],
                          [edge("l", "j", "left"), edge("r", "j", "right"), edge("j", "t")])
        self.assertEqual(len(self.read()), 6)
        self.assertTrue(res["balanced"])

    def test_right_input_is_read_completely_before_the_left_even_through_a_sorter(self):
        # the right input passes through a blocking sorter; the join must still wait for it
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        res = self.run_it([src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("s", "sorter", keys=[{"field": "amount", "order": "desc"}]),
                           node("j", "joiner", conditions=[{"left": "id", "right": "cust"}]), tgt("t")],
                          [edge("c", "j", "left"), edge("o", "s"), edge("s", "j", "right"), edge("j", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["order_id"] for r in self.read()], ["10", "11", "12"])
        self.assertTrue(res["balanced"])

    def test_right_side_memory_limit_is_a_clear_failure(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        res = self.run_it([src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("j", "joiner", conditions=[{"left": "id", "right": "cust"}]), tgt("t")],
                          [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")], settings={"max_buffered_rows": 3})
        self.assertEqual(res["status"], "failed")
        self.assertIn("put the smaller input on the right", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")

    def test_joiner_validation(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        base = [src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), tgt("t")]
        cond = [{"left": "id", "right": "cust"}]
        r = self.run_it(base + [node("j", "joiner", conditions=cond)], [edge("c", "j", "left"), edge("j", "t")])
        self.assertTrue(any("port 'right'" in e for e in r["validation_errors"]), r)
        r = self.run_it(base + [node("j", "joiner", conditions=cond)], [edge("c", "j", "left"), edge("o", "j", "middle"), edge("j", "t")])
        self.assertTrue(any("no input port 'middle'" in e for e in r["validation_errors"]), r)
        r = self.run_it(base + [node("j", "joiner", join_type="sideways", conditions=[{"left": "nope", "right": "nope2"}])],
                        [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")])
        text = " ".join(r["validation_errors"])
        self.assertIn("join_type", text); self.assertIn("'nope' does not exist on the left", text); self.assertIn("'nope2' does not exist on the right", text)
        r = self.run_it(base + [node("j", "joiner")], [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")])
        self.assertTrue(any("conditions" in e for e in r["validation_errors"]), r)
        two = base + [src("o2", "o.csv", ORDER_TYPES), node("j", "joiner", conditions=cond)]
        r = self.run_it(two, [edge("c", "j", "left"), edge("o", "j", "right"), edge("o2", "j", "right"), edge("j", "t")])
        self.assertTrue(any("accepts 1 link" in e for e in r["validation_errors"]), r)

    def test_field_propagation_through_a_join(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        spec = {"spec_version": "1.0", "nodes": [src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("j", "joiner", conditions=[{"left": "id", "right": "cust"}]), tgt("t")],
                "edges": [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")]}
        plan = build_plan(spec, str(self.tmp))
        self.assertEqual(plan.fields["j"], ["id", "name", "region", "order_id", "cust", "amount"])


class AggregatorTests(Base):
    def test_group_sum_count_min_max_avg_after_a_join(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        aggs = [{"name": "total", "function": "sum", "field": "amount"}, {"name": "n", "function": "count_all"},
                {"name": "top", "function": "max", "field": "amount"}, {"name": "mean", "function": "avg", "field": "amount"}]
        res = self.run_it([src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("j", "joiner", conditions=[{"left": "id", "right": "cust"}]),
                           node("a", "aggregator", group_by=["region"], aggregates=aggs), tgt("t")],
                          [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "a"), edge("a", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.read(), [{"region": "N", "total": "120.50", "n": "2", "top": "100.50", "mean": "60.25"},
                                       {"region": "S", "total": "5.00", "n": "1", "top": "5.00", "mean": "5.00"}])   # groups in order of first appearance
        a = res["nodes"]["a"]
        self.assertEqual((a["rows_in"], a["rows_out"]), (3, 2))
        self.assertEqual(a["details"], {"groups": 2, "grouped_rows": 3})
        self.assertTrue(res["balanced"])

    def test_nulls_are_ignored_by_functions_and_form_their_own_group(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        aggs = [{"name": "total", "function": "sum", "field": "amount"}, {"name": "counted", "function": "count", "field": "amount"}, {"name": "n", "function": "count_all"}]
        res = self.run_it([src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("j", "joiner", join_type="left", conditions=[{"left": "id", "right": "cust"}]),
                           node("a", "aggregator", group_by=["region"], aggregates=aggs), tgt("t")],
                          [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "a"), edge("a", "t")])
        rows = {r["region"]: r for r in self.read()}
        self.assertEqual(rows["N"], {"region": "N", "total": "120.50", "counted": "2", "n": "3"})    # Cy has no order: counted, but amount is NULL
        self.assertEqual(rows[""], {"region": "", "total": "", "counted": "0", "n": "1"})           # Di: NULL region is a group; sum of nothing is NULL
        self.assertTrue(res["balanced"])

    def test_global_aggregate_even_of_nothing_gives_one_row(self):
        self.files(**{"e.csv": "x\n", "f.csv": "x\n1\n2\n3\n"})
        aggs = [{"name": "n", "function": "count_all"}, {"name": "s", "function": "sum", "field": "x"}]
        self.run_it([src("s", "e.csv", {"x": "integer"}), node("a", "aggregator", aggregates=aggs), tgt("t")], [edge("s", "a"), edge("a", "t")])
        self.assertEqual(self.read(), [{"n": "0", "s": ""}])
        self.run_it([src("s", "f.csv", {"x": "integer"}), node("a", "aggregator", aggregates=aggs), tgt("t")], [edge("s", "a"), edge("a", "t")])
        self.assertEqual(self.read(), [{"n": "3", "s": "6"}])

    def test_unusable_values_reject_the_row_and_never_half_update_a_group(self):
        self.files(**{"f.csv": "id\n1\n2\n3\n4\n"})
        nodes = [src("s", "f.csv", {"id": "integer"}), node("e", "expression", outputs=[{"name": "v", "expr": "IIF(id = 1, 'x', id)"}]),
                 node("a", "aggregator", aggregates=[{"name": "lowest", "function": "min", "field": "v"}, {"name": "n", "function": "count_all"}]), tgt("t")]
        res = self.run_it(nodes, [edge("s", "e"), edge("e", "a"), edge("a", "t")])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(self.read(), [{"lowest": "x", "n": "1"}])               # rows 2-4 could not be compared with 'x': rejected, and count_all did not move for them
        self.assertEqual(res["nodes"]["a"]["rejected"], 3)
        self.assertEqual(res["rejects_sample"][0]["code"], "AGGREGATE_ERROR")
        self.assertTrue(res["balanced"])
        res = self.run_it([src("s", "f.csv"), node("a", "aggregator", aggregates=[{"name": "s", "function": "sum", "field": "id"}]), tgt("t")], [edge("s", "a"), edge("a", "t")])
        self.assertEqual(res["nodes"]["a"]["rejected"], 4)                       # text cannot be summed

    def test_validation(self):
        self.files(**{"f.csv": "id\n1\n"})
        base = lambda cfg: self.run_it([src("s", "f.csv"), node("a", "aggregator", **cfg), tgt("t")], [edge("s", "a"), edge("a", "t")])
        self.assertTrue(any("needs group_by and/or" in e for e in base({})["validation_errors"]))
        text = " ".join(base({"group_by": ["zzz"], "aggregates": [{"name": "x y", "function": "sum", "field": "id"}, {"name": "n", "function": "median", "field": "id"},
                                                                  {"name": "m", "function": "sum", "field": "nope"}, {"name": "zzz", "function": "count_all"}]})["validation_errors"])
        for part in ("'zzz' does not exist", "not a valid field name", "function must be one of", "'nope' does not exist", "used twice"):
            self.assertIn(part, text)

    def test_many_groups_beyond_the_limit_fail_clearly(self):
        self.files(**{"f.csv": "id\n1\n2\n3\n4\n"})
        res = self.run_it([src("s", "f.csv"), node("a", "aggregator", group_by=["id"], aggregates=[{"name": "n", "function": "count_all"}]), tgt("t")],
                          [edge("s", "a"), edge("a", "t")], settings={"max_buffered_rows": 2})
        self.assertEqual(res["status"], "failed")
        self.assertIn("groups", res["error"])


class SorterTests(Base):
    def sort(self, keys, settings=None):
        self.files(**{"c.csv": CUSTOMERS})
        res = self.run_it([src("c", "c.csv", CUST_TYPES), node("s", "sorter", keys=keys), tgt("t")], [edge("c", "s"), edge("s", "t")], settings=settings)
        return res, [r["name"] for r in self.read()] if res["status"] != "failed" else None

    def test_multi_key_and_null_placement(self):
        _, names = self.sort([{"field": "region"}, {"field": "name", "order": "desc"}])
        self.assertEqual(names, ["Cy", "Ann", "Bob", "Di"])                      # N (Cy, Ann), S, then NULL last
        _, names = self.sort([{"field": "region", "nulls": "first"}, {"field": "name", "order": "desc"}])
        self.assertEqual(names, ["Di", "Cy", "Ann", "Bob"])
        _, names = self.sort([{"field": "region", "order": "desc"}, {"field": "name", "order": "desc"}])
        self.assertEqual(names, ["Bob", "Cy", "Ann", "Di"])                      # nulls stay last when descending
        _, names = self.sort([{"field": "region", "order": "desc", "nulls": "first"}])
        self.assertEqual(names[0], "Di")

    def test_sort_is_stable_and_accounted_for(self):
        res, names = self.sort([{"field": "region"}])
        self.assertEqual(names, ["Ann", "Cy", "Bob", "Di"])                      # equal keys keep their original order
        s = res["nodes"]["s"]
        self.assertEqual((s["rows_in"], s["rows_out"]), (4, 4))
        self.assertTrue(res["balanced"])

    def test_mixed_types_fail_clearly_and_the_target_is_rolled_back(self):
        self.files(**{"f.csv": "id\n1\n2\n"})
        res = self.run_it([src("s", "f.csv", {"id": "integer"}), node("e", "expression", outputs=[{"name": "v", "expr": "IIF(id = 1, 'x', id)"}]),
                           node("o", "sorter", keys=[{"field": "v"}]), tgt("t")], [edge("s", "e"), edge("e", "o"), edge("o", "t")])
        self.assertEqual(res["status"], "failed")
        self.assertIn("cannot sort", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")

    def test_limit_validation(self):
        res, _ = self.sort([{"field": "region"}], settings={"max_buffered_rows": 2})
        self.assertEqual(res["status"], "failed"); self.assertIn("rows to sort in memory", res["error"])
        res, _ = self.sort([{"field": "nope", "order": "up", "nulls": "maybe"}])
        text = " ".join(res["validation_errors"])
        self.assertIn("'nope' does not exist", text); self.assertIn("'asc' or 'desc'", text); self.assertIn("'first' or 'last'", text)
        res, _ = self.sort([])
        self.assertTrue(any("keys" in e for e in res["validation_errors"]))
        res, _ = self.sort([{"field": "id"}], settings={"max_buffered_rows": 0})
        self.assertTrue(any("max_buffered_rows" in e for e in res["validation_errors"]))


class UnionTests(Base):
    def test_union_aligns_fields_by_name(self):
        self.files(**{"a.csv": "id,name\n1,Ann\n", "b.csv": "name,id\nBob,2\n", "c.csv": "id,name\n3,Cy\n4,Di\n"})
        res = self.run_it([src("a", "a.csv"), src("b", "b.csv"), src("c", "c.csv"), node("u", "union"), tgt("t")],
                          [edge("a", "u"), edge("b", "u"), edge("c", "u"), edge("u", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([(r["id"], r["name"]) for r in self.read()], [("1", "Ann"), ("2", "Bob"), ("3", "Cy"), ("4", "Di")])
        self.assertEqual((res["nodes"]["u"]["rows_in"], res["nodes"]["u"]["rows_out"]), (4, 4))
        self.assertTrue(res["balanced"])

    def test_union_validation(self):
        self.files(**{"a.csv": "id,name\n1,Ann\n", "b.csv": "id,city\n2,X\n"})
        r = self.run_it([src("a", "a.csv"), node("u", "union"), tgt("t")], [edge("a", "u"), edge("u", "t")])
        self.assertTrue(any("at least 2 inputs" in e for e in r["validation_errors"]), r)
        r = self.run_it([src("a", "a.csv"), src("b", "b.csv"), node("u", "union"), tgt("t")], [edge("a", "u"), edge("b", "u"), edge("u", "t")])
        text = " ".join(r["validation_errors"])
        self.assertIn("missing: ['name']", text); self.assertIn("extra: ['city']", text)


class BranchingTests(Base):
    def test_one_source_feeding_two_targets(self):
        self.files(**{"c.csv": CUSTOMERS})
        res = self.run_it([src("c", "c.csv", CUST_TYPES), node("f1", "filter", condition="region = 'N'"), node("f2", "filter", condition="region = 'S'"),
                           tgt("t1", "north.csv"), tgt("t2", "south.csv")],
                          [edge("c", "f1"), edge("c", "f2"), edge("f1", "t1"), edge("f2", "t2")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["name"] for r in self.read("north.csv")], ["Ann", "Cy"])
        self.assertEqual([r["name"] for r in self.read("south.csv")], ["Bob"])
        self.assertTrue(res["balanced"])

    def test_branch_that_waits_forces_buffering_and_is_bounded(self):
        self.files(**{"c.csv": "id\n" + "\n".join(str(i) for i in range(1, 21)) + "\n"})
        nodes = [src("c", "c.csv", CUST_TYPES), node("s", "sorter", keys=[{"field": "id", "order": "desc"}]), node("f", "filter", condition="id > 0"), tgt("t1", "sorted.csv"), tgt("t2", "plain.csv")]
        edges = [edge("c", "s"), edge("c", "f"), edge("s", "t1"), edge("f", "t2")]
        ok = self.run_it(nodes, edges, batch_size=5)
        self.assertEqual(ok["status"], "succeeded", ok)
        self.assertEqual([r["id"] for r in self.read("sorted.csv")][:3], ["20", "19", "18"])
        self.assertEqual(len(self.read("plain.csv")), 20)
        # an aggregate holds almost nothing itself, but while it reads everything the other branch must wait
        waiting = [src("c", "c.csv", CUST_TYPES), node("a", "aggregator", aggregates=[{"name": "n", "function": "count_all"}]), node("f", "filter", condition="id > 0"), tgt("t1", "count.csv"), tgt("t2", "plain.csv")]
        wedges = [edge("c", "a"), edge("c", "f"), edge("a", "t1"), edge("f", "t2")]
        self.assertEqual(self.run_it(waiting, wedges, batch_size=5)["status"], "succeeded")
        self.assertEqual(self.read("count.csv"), [{"n": "20"}])
        tight = self.run_it(waiting, wedges, settings={"max_buffered_rows": 6}, batch_size=5)
        self.assertEqual(tight["status"], "failed")
        self.assertIn("feeds several branches", tight["error"])
        self.assertEqual(tight["targets"]["t1"]["status"], "rolled_back")

    def test_diamond_source_to_both_sides_of_a_join(self):
        self.files(**{"c.csv": CUSTOMERS})
        res = self.run_it([src("c", "c.csv", CUST_TYPES), node("a", "filter", condition="id < 3"), node("b", "filter", condition="id > 1"),
                           node("j", "joiner", conditions=[{"left": "id", "right": "id"}]), tgt("t")],
                          [edge("c", "a"), edge("c", "b"), edge("a", "j", "left"), edge("b", "j", "right"), edge("j", "t")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([(r["id"], r["right_id"]) for r in self.read()], [("2", "2")])
        self.assertTrue(res["balanced"])

    def test_results_record_the_flow_order_and_old_behaviour_is_unchanged(self):
        self.files(**{"c.csv": CUSTOMERS})
        res = self.run_it([src("c", "c.csv", CUST_TYPES), node("f", "filter", condition="id > 1"), tgt("t")], [edge("c", "f"), edge("f", "t")])
        self.assertEqual(res["node_order"], ["c", "f", "t"])
        self.assertEqual(len(self.read()), 3)

    def test_ports_must_be_valid(self):
        self.files(**{"c.csv": CUSTOMERS})
        r = self.run_it([src("c", "c.csv"), node("f", "filter", condition="1 = 1"), tgt("t")], [{"from": "c.out", "to": "f.left"}, edge("f", "t")])
        self.assertTrue(any("no input port 'left'" in e for e in r["validation_errors"]), r)
        r = self.run_it([src("c", "c.csv"), tgt("t")], [{"from": "c.result", "to": "t.in"}])
        self.assertTrue(any("only an 'out' output" in e for e in r["validation_errors"]), r)
        r = self.run_it([src("c", "c.csv"), src("d", "c.csv"), tgt("t")], [edge("c", "t"), edge("d", "t")])
        self.assertTrue(any("accepts 1 link" in e for e in r["validation_errors"]), r)


class SampleTests(Base):
    def test_orders_report_sample_matches_the_hand_worked_figures(self):
        import json
        root = Path(__file__).resolve().parent.parent / "samples"
        from tests.sample_files import stage_sources
        stage_sources(self.tmp, "customers.csv", "orders.csv")
        res = run_spec(json.loads((root / "orders_report.json").read_text()), None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)          # two customer rows are rejected at the source
        self.assertEqual([(r["CUSTOMER"], r["TOTAL_PAID"], r["ORDERS"]) for r in self.read("target_files/customer_totals.csv")],
                         [("GITA MENON", "980.00", "1"), ("ALICE RAO", "349.50", "2"), ("ESHA PATEL", "326.00", "2"), ("BOB KHAN", "40.00", "1")])
        j = res["nodes"]["join_customers"]
        self.assertEqual((j["filtered"], j["rows_out"]), (2, 6))                   # orders of customer 9 (unknown) and 4 (rejected) have no match
        self.assertTrue(res["balanced"], res["nodes"])
        self.assertEqual(res["node_order"][0], "src_orders")


if __name__ == "__main__":
    unittest.main()


class DesignerSupportTests(Base):
    def test_every_function_is_documented_and_nothing_extra(self):
        from engine.expression import FUNCTIONS, FUNCTION_DOCS, CATEGORY_ORDER, describe_functions
        self.assertEqual(set(FUNCTIONS), set(FUNCTION_DOCS))
        rows = describe_functions()
        self.assertEqual(len(rows), len(FUNCTIONS))
        for r in rows:
            self.assertIn(r["category"], CATEGORY_ORDER)
            self.assertTrue(r["signature"].startswith(r["name"] + "("), r)
            self.assertTrue(r["description"] and r["example"], r)
        self.assertEqual([r["category"] for r in rows], sorted((r["category"] for r in rows), key=CATEGORY_ORDER.index))

    def test_documented_examples_that_are_plain_values_really_evaluate_that_way(self):
        from engine.expression import evaluate, parse
        for expr, expected in [("UPPER('abc')", "ABC"), ("LOWER('ABC')", "abc"), ("TRIM('  hi ')", "hi"), ("LENGTH('abc')", 3), ("SUBSTR('abcdef', 2, 3)", "bcd"),
                               ("REPLACE('a-b', '-', '/')", "a/b"), ("LPAD('7', 3, '0')", "007"), ("ABS(-5)", 5), ("MOD(10, 3)", 1), ("TO_INTEGER('42')", 42), ("TO_CHAR(42)", "42")]:
            self.assertEqual(evaluate(parse(expr), {}), expected, expr)
        self.assertEqual(str(evaluate(parse("ROUND(2.675, 2)"), {})), "2.68")

    def test_fields_survive_errors_elsewhere_in_the_mapping(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        # the joiner is half finished (no conditions yet) and the target has no path: fields upstream must still be known
        spec = {"spec_version": "1.0", "nodes": [src("c", "c.csv", CUST_TYPES), src("o", "o.csv", ORDER_TYPES), node("j", "joiner"), {"id": "t", "type": "csv_target", "config": {}}],
                "edges": [edge("c", "j", "left"), edge("o", "j", "right"), edge("j", "t")]}
        with self.assertRaises(SpecError) as caught:
            build_plan(spec, str(self.tmp))
        f = caught.exception.fields
        self.assertEqual(f["c"], ["id", "name", "region"])
        self.assertEqual(f["o"], ["order_id", "cust", "amount"])
        self.assertIsNone(f["j"])
        self.assertTrue(any("conditions" in m for m in caught.exception.messages))

    def test_malformed_settings_give_a_message_not_a_crash(self):
        self.files(**{"c.csv": CUSTOMERS, "o.csv": ORDERS})
        bad = [node("j", "joiner", conditions="not a list", join_type="inner"), node("a", "aggregator", group_by="x", aggregates=[1, 2]), node("s", "sorter", keys=["a"])]
        for n in bad:
            ports = {"joiner": [edge("c", n["id"], "left"), edge("o", n["id"], "right")]}.get(n["type"], [edge("c", n["id"])])
            spec = {"spec_version": "1.0", "nodes": [src("c", "c.csv"), src("o", "o.csv"), n, tgt("t")], "edges": ports + [edge(n["id"], "t")]}
            res = run_spec(spec, None, str(self.tmp))
            self.assertEqual(res["status"], "failed", n["type"])
            self.assertEqual(res["phase"], "validation", n["type"])
            self.assertTrue(res["validation_errors"], n["type"])
