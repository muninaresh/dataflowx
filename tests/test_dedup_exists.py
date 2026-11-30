"""Deduplicate and Row Existence: retention rules, keys, NULLs, routing, validation, statistics, the four execution
strategies (checked against a brute-force semi-join) and large inputs."""
import itertools
import random
import time
import unittest

from engine.ops import SpecError
from engine.ops_dedup import DeduplicateOp, RowExistenceOp
from engine.spec import build_plan
from tests.test_transforms import Base, node, src, tgt, edge

# id, name, email, amt, ts. Two customers share id 1 and id 3, two rows have no id at all.
CUSTS = ("id,name,email,amt,ts\n"
         "1,Ann,a@x.com,10,2024-01-03\n"
         "2,Bob,b@x.com,20,2024-01-01\n"
         "1,Ann B,A@X.COM ,30,2024-01-02\n"
         "3,Cy,,5,2024-01-05\n"
         "3,Cy2,,7,2024-01-04\n"
         ",Nul,n@x.com,1,2024-01-06\n"
         ",Nul2,n2@x.com,2,2024-01-07\n")
CUST_TYPES = {"id": "integer", "amt": "integer", "ts": "date"}
# blocked customers: id 1 appears three times (multiple matches), 9 matches nobody, one NULL id
BLOCKED = "cid,reason,limit,cap\n1,fraud,15,40\n1,chargeback,5,20\n1,test,50,60\n9,other,1,2\n,unknown,1,2\n"
BLOCKED_TYPES = {"cid": "integer", "limit": "integer", "cap": "integer"}
EMPTY_BLOCKED = "cid,reason,limit,cap\n"


def redge(a, port, b, to="in"):
    return {"from": f"{a}.{port}", "to": f"{b}.{to}"}


def make(op_cls, config, fields, **ctx):
    """An operator on its own (no files): returns (operator, output fields)."""
    op = op_cls("x", config, {"params": ctx.pop("params", {}), "limit_rows": ctx.pop("limit_rows", 5_000_000), "data_root": "."})
    return op, op.out_fields(fields)


def messages(testcase, op_cls, config, fields):
    with testcase.assertRaises(SpecError) as cm:
        make(op_cls, config, fields)
    return cm.exception.messages


# ============================================================================ Deduplicate
class DeduplicateRun(Base):
    def dedupe(self, extra_nodes=(), extra_edges=(), csv=CUSTS, **cfg):
        self.files(**{"c.csv": csv})
        cfg.setdefault("columns", ["id"])
        nodes = [src("c", "c.csv", CUST_TYPES), node("d", "deduplicate", **cfg), tgt("t")] + list(extra_nodes)
        edges = [edge("c", "d"), edge("d", "t")] + list(extra_edges)
        return self.run_it(nodes, edges)

    def names(self, path="out.csv"):
        return [r["name"] for r in self.read(path)]

    def test_first_keeps_the_first_row_of_each_key_and_streams(self):
        res = self.dedupe()
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.names(), ["Ann", "Bob", "Cy", "Nul"])     # NULLs are equal by default: one row for the NULL key
        d = res["nodes"]["d"]
        self.assertEqual((d["rows_in"], d["rows_out"], d["filtered"], d["rejected"]), (7, 4, 3, 0))
        self.assertEqual(d["details"], {"rows_checked": 7, "rows_kept": 4, "duplicates_found": 3, "duplicate_groups": 3, "rows_routed": 0, "distinct_keys": 4})
        self.assertTrue(res["balanced"], res["nodes"])

    def test_last_keeps_the_last_row_and_the_kept_rows_stay_in_arrival_order(self):
        self.dedupe(keep="last")
        self.assertEqual(self.names(), ["Bob", "Ann B", "Cy2", "Nul2"])

    def test_min_and_max_of_a_column(self):
        res = self.dedupe(keep="min", value_column="amt")
        self.assertEqual(self.names(), ["Ann", "Bob", "Cy", "Nul"])
        self.assertTrue(res["balanced"])
        self.dedupe(keep="max", value_column="amt")
        self.assertEqual(self.names(), ["Bob", "Ann B", "Cy2", "Nul2"])

    def test_min_and_max_on_dates(self):
        self.dedupe(keep="max", value_column="ts")                 # the latest timestamp per id; kept rows stay in arrival order
        self.assertEqual(self.names(), ["Ann", "Bob", "Cy", "Nul2"])
        self.dedupe(keep="min", value_column="ts")
        self.assertEqual(self.names(), ["Bob", "Ann B", "Cy2", "Nul"])

    def test_sorted_first_and_last_with_several_sort_columns(self):
        csv = "k,a,b,n\n1,5,1,r1\n1,5,2,r2\n1,3,9,r3\n2,1,1,r4\n2,1,1,r5\n"
        self.files(**{"s.csv": csv})
        for keep, sort, expected in [
            ("sorted_first", [{"field": "a", "order": "desc"}, {"field": "b", "order": "desc"}], ["r2", "r4"]),   # highest a, then highest b; key 2 is tied: the EARLIEST wins
            ("sorted_last", [{"field": "a", "order": "desc"}, {"field": "b", "order": "desc"}], ["r3", "r5"]),    # lowest a; key 2 is tied: the LATEST wins
            ("sorted_first", [{"field": "a", "order": "asc"}, {"field": "b", "order": "asc"}], ["r3", "r4"]),
            ("sorted_last", [{"field": "a", "order": "asc"}, {"field": "b", "order": "asc"}], ["r2", "r5"]),
        ]:
            res = self.run_it([src("s", "s.csv", {"a": "integer", "b": "integer"}), node("d", "deduplicate", columns=["k"], keep=keep, sort=sort), tgt("t")],
                              [edge("s", "d"), edge("d", "t")])
            self.assertEqual(res["status"], "succeeded", res)
            self.assertEqual([r["n"] for r in self.read()], expected, (keep, sort))
            self.assertTrue(res["balanced"])

    def test_sort_nulls_first_or_last(self):
        csv = "k,v,n\n1,,r1\n1,5,r2\n1,9,r3\n"
        self.files(**{"s.csv": csv})

        def kept(**key):
            self.run_it([src("s", "s.csv", {"v": "integer"}), node("d", "deduplicate", columns=["k"], keep="sorted_first", sort=[{"field": "v", **key}]), tgt("t")],
                        [edge("s", "d"), edge("d", "t")])
            return self.read()[0]["n"]
        self.assertEqual(kept(order="asc", nulls="first"), "r1")
        self.assertEqual(kept(order="asc", nulls="last"), "r2")
        self.assertEqual(kept(order="desc", nulls="first"), "r1")       # where the NULLs go does not depend on asc / desc
        self.assertEqual(kept(order="desc", nulls="last"), "r3")

    def test_min_and_max_never_pick_a_null_unless_every_value_is_null(self):
        csv = "k,v,n\n1,,r1\n1,5,r2\n2,,r3\n2,,r4\n"
        self.files(**{"s.csv": csv})
        for keep in ("min", "max"):
            self.run_it([src("s", "s.csv", {"v": "integer"}), node("d", "deduplicate", columns=["k"], keep=keep, value_column="v"), tgt("t")], [edge("s", "d"), edge("d", "t")])
            self.assertEqual([r["n"] for r in self.read()], ["r2", "r3"], keep)       # key 2 is all NULL: the earliest row

    def test_composite_key_with_trim_and_case_insensitive_text(self):
        self.dedupe(columns=["id", "email"])
        self.assertEqual(len(self.read()), 6, "case and blanks differ, so the two id 1 rows are different keys; Cy and Cy2 share (3, NULL)")
        res = self.dedupe(columns=["id", "email"], trim=True, case_sensitive=False)
        self.assertEqual(self.names(), ["Ann", "Bob", "Cy", "Nul", "Nul2"])           # Ann B is a duplicate of Ann; NULL ids differ by email
        self.assertTrue(res["balanced"])

    def test_all_columns_and_exclude(self):
        csv = "a,b,load\n1,x,t1\n1,x,t2\n2,y,t3\n2,y,t3\n"
        self.files(**{"s.csv": csv})
        run = lambda **cfg: self.run_it([src("s", "s.csv"), node("d", "deduplicate", **cfg), tgt("t")], [edge("s", "d"), edge("d", "t")])
        run(scope="all")
        self.assertEqual([(r["a"], r["load"]) for r in self.read()], [("1", "t1"), ("1", "t2"), ("2", "t3")])      # only the last two rows are identical
        run(scope="all", exclude=["load"])
        self.assertEqual([(r["a"], r["load"]) for r in self.read()], [("1", "t1"), ("2", "t3")])

    def test_null_handling_distinct_keeps_every_row_with_a_null_key_in_order(self):
        for keep, extra in (("first", {}), ("last", {}), ("max", {"value_column": "amt"})):
            res = self.dedupe(null_handling="distinct", keep=keep, **extra)
            names = self.names()
            self.assertEqual(sorted(names), sorted({"first": ["Ann", "Bob", "Cy", "Nul", "Nul2"], "last": ["Bob", "Ann B", "Cy2", "Nul", "Nul2"],
                                                    "max": ["Bob", "Ann B", "Cy2", "Nul", "Nul2"]}[keep]), keep)
            self.assertEqual(res["nodes"]["d"]["details"]["null_key_rows"], 2)
            self.assertTrue(res["balanced"], (keep, res["nodes"]))
        self.assertEqual(self.names(), ["Bob", "Ann B", "Cy2", "Nul", "Nul2"])         # arrival order, NULL-key rows included

    def test_duplicates_can_be_routed_to_a_second_output(self):
        res = self.dedupe(extra_nodes=[tgt("td", "dups.csv")], extra_edges=[redge("d", "duplicates", "td")], keep="last", duplicate_rows="route")
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.names(), ["Bob", "Ann B", "Cy2", "Nul2"])
        self.assertEqual(sorted(self.names("dups.csv")), ["Ann", "Cy", "Nul"])
        d = res["nodes"]["d"]
        self.assertEqual((d["rows_in"], d["rows_out"], d["filtered"], d["details"]["rows_routed"]), (7, 4, 0, 3))
        self.assertEqual(res["nodes"]["td"]["written"], 3)
        self.assertTrue(res["balanced"], res["nodes"])

    def test_routing_with_first_sends_later_rows_while_streaming(self):
        res = self.dedupe(extra_nodes=[tgt("td", "dups.csv")], extra_edges=[redge("d", "duplicates", "td")], duplicate_rows="route")
        self.assertEqual(self.names("dups.csv"), ["Ann B", "Cy2", "Nul2"])
        self.assertTrue(res["balanced"])

    def test_output_columns_choose_and_order_the_fields_for_both_outputs(self):
        res = self.dedupe(extra_nodes=[tgt("td", "dups.csv")], extra_edges=[redge("d", "duplicates", "td")], keep="max", value_column="amt", duplicate_rows="route",
                          output_columns=["name", "id"])                              # amt decides the winner but does not have to leave the node
        self.assertEqual(list(self.read()[0]), ["name", "id"])
        self.assertEqual(self.names(), ["Bob", "Ann B", "Cy2", "Nul2"])
        self.assertEqual(list(self.read("dups.csv")[0]), ["name", "id"])
        self.assertEqual(res["status"], "succeeded")

    def test_empty_input_and_single_row(self):
        res = self.dedupe(csv="id,name,email,amt,ts\n")
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.read(), [])
        self.assertTrue(res["balanced"])
        for keep, extra in (("first", {}), ("last", {}), ("sorted_last", {"sort": [{"field": "amt"}]})):
            res = self.dedupe(csv="id,name,email,amt,ts\n1,Ann,a,1,2024-01-01\n", keep=keep, **extra)
            self.assertEqual(self.names(), ["Ann"], keep)
            self.assertEqual(res["nodes"]["d"]["details"]["duplicates_found"], 0)

    def test_results_are_the_same_in_every_run(self):
        first = [self.dedupe(keep="sorted_last", sort=[{"field": "ts"}]) and self.read() for _ in range(3)]
        self.assertEqual(first[0], first[1])
        self.assertEqual(first[1], first[2])

    def test_too_many_keys_stop_the_run_with_a_clear_message(self):
        for keep, extra in (("first", {}), ("last", {})):
            self.files(**{"c.csv": CUSTS})
            res = self.run_it([src("c", "c.csv", CUST_TYPES), node("d", "deduplicate", columns=["name"], keep=keep, **extra), tgt("t")], [edge("c", "d"), edge("d", "t")],
                              settings={"max_buffered_rows": 3})
            self.assertEqual(res["status"], "failed", keep)
            self.assertIn("more than 3 distinct keys", res["error"])

    def test_validation_names_the_node_and_the_problem(self):
        fields = ["id", "name", "amt"]
        cases = [
            ({}, "config.columns needs at least one field"),
            ({"columns": ["nope"]}, "columns field 'nope' does not exist upstream"),
            ({"columns": ["id", "id"]}, "lists 'id' more than once"),
            ({"columns": ["id"], "scope": "some"}, "config.scope must be"),
            ({"columns": ["id"], "exclude": ["name"]}, "config.exclude only applies to scope 'all'"),
            ({"scope": "all", "columns": ["id"]}, "scope 'all' compares every incoming field"),
            ({"scope": "all", "exclude": fields}, "every incoming field is excluded"),
            ({"columns": ["id"], "keep": "middle"}, "config.keep must be one of"),
            ({"columns": ["id"], "keep": "min"}, "config.value_column must be an incoming field"),
            ({"columns": ["id"], "keep": "max", "value_column": "zzz"}, "value_column 'zzz' does not exist upstream"),
            ({"columns": ["id"], "keep": "first", "value_column": "amt"}, "config.value_column only applies to keep 'min' and 'max'"),
            ({"columns": ["id"], "keep": "sorted_first"}, "config.sort must be a non-empty list"),
            ({"columns": ["id"], "keep": "sorted_last", "sort": [{"field": "q"}]}, "sort field 'q' does not exist upstream"),
            ({"columns": ["id"], "keep": "sorted_last", "sort": [{"field": "amt", "order": "up"}]}, "order for 'amt' must be 'asc' or 'desc'"),
            ({"columns": ["id"], "keep": "sorted_last", "sort": [{"field": "amt", "nulls": "mid"}]}, "nulls for 'amt' must be 'first' or 'last'"),
            ({"columns": ["id"], "keep": "last", "sort": [{"field": "amt"}]}, "config.sort only applies to keep 'sorted_first'"),
            ({"columns": ["id"], "null_handling": "ignore"}, "config.null_handling must be one of"),
            ({"columns": ["id"], "duplicate_rows": "reject"}, "config.duplicate_rows must be one of"),
            ({"columns": ["id"], "trim": "yes"}, "config.trim must be true or false"),
            ({"columns": ["id"], "output_columns": ["id", "zzz"]}, "output_columns field 'zzz' does not exist upstream"),
        ]
        for cfg, expected in cases:
            msgs = messages(self, DeduplicateOp, cfg, fields)
            self.assertTrue(all(m.startswith("[x] ") for m in msgs), msgs)
            self.assertTrue(any(expected in m for m in msgs), (cfg, msgs))

    def test_routing_must_match_the_links(self):
        self.files(**{"c.csv": CUSTS})
        spec = lambda mode, link: {"spec_version": "1.0", "nodes": [src("c", "c.csv"), node("d", "deduplicate", columns=["id"], duplicate_rows=mode), tgt("t"), tgt("td", "dups.csv")],
                                   "edges": [edge("c", "d"), edge("d", "t")] + ([redge("d", "duplicates", "td")] if link else [])}
        with self.assertRaises(SpecError) as cm:
            build_plan(spec("route", False), str(self.tmp))
        self.assertTrue(any("duplicate_rows is 'route': link the 'duplicates' output" in m for m in cm.exception.messages), cm.exception.messages)
        with self.assertRaises(SpecError) as cm:
            build_plan(spec("discard", True), str(self.tmp))
        self.assertTrue(any("'duplicates' output is linked but duplicate_rows is 'discard'" in m for m in cm.exception.messages), cm.exception.messages)
        plan = build_plan(spec("route", True), str(self.tmp))
        self.assertEqual(plan.fields["d"], ["id", "name", "email", "amt", "ts"])

    def test_fields_propagate_downstream(self):
        self.files(**{"c.csv": CUSTS})
        plan = build_plan({"spec_version": "1.0", "nodes": [src("c", "c.csv"), node("d", "deduplicate", columns=["id"], output_columns=["name", "id"]), tgt("t")],
                           "edges": [edge("c", "d"), edge("d", "t")]}, str(self.tmp))
        self.assertEqual(plan.fields["d"], ["name", "id"])
        self.assertEqual(plan.ops["d"].output_ports, ("out", "duplicates"))


class DeduplicateUnit(unittest.TestCase):
    def feed(self, op, rows, size=3):
        out, dups, filtered, rejected = [], [], 0, []
        for i in range(0, len(rows), size):
            b = op.consume(rows[i:i + size])
            out += b.rows
            dups += b.ports["duplicates"]
            filtered += b.filtered
            rejected += b.rejected
        for chunk in op.finish(1000):
            out += chunk
        return out, dups, filtered, rejected

    def test_batch_size_does_not_change_the_result(self):
        rows = [{"k": i % 7, "v": (i * 13) % 11, "n": i} for i in range(60)]
        for keep, extra in (("first", {}), ("last", {}), ("min", {"value_column": "v"}), ("max", {"value_column": "v"}),
                            ("sorted_first", {"sort": [{"field": "v", "order": "desc"}]}), ("sorted_last", {"sort": [{"field": "v"}, {"field": "n", "order": "desc"}]})):
            results = []
            for size in (1, 4, 60):
                op, _ = make(DeduplicateOp, {"columns": ["k"], "keep": keep, "duplicate_rows": "route", **extra}, ["k", "v", "n"])
                out, dups, _, _ = self.feed(op, [dict(r) for r in rows], size)
                self.assertEqual(len(out) + len(dups), 60, (keep, size))
                results.append((out, sorted(map(tuple, (d.items() for d in dups)))))
            self.assertEqual(results[0], results[1], keep)
            self.assertEqual(results[1], results[2], keep)

    def test_a_total_sort_order_gives_the_same_winner_whatever_the_input_order(self):
        rows = [{"k": i % 5, "v": i} for i in range(50)]            # v is unique, so the order of the sort is total
        winners = set()
        for seed in range(6):
            shuffled = rows[:]
            random.Random(seed).shuffle(shuffled)
            op, _ = make(DeduplicateOp, {"columns": ["k"], "keep": "sorted_first", "sort": [{"field": "v", "order": "desc"}]}, ["k", "v"])
            out, *_ = self.feed(op, shuffled)
            winners.add(frozenset((r["k"], r["v"]) for r in out))
        self.assertEqual(winners, {frozenset((k, 45 + k) for k in range(5))})

    def test_values_that_cannot_be_compared_reject_the_row_not_the_run(self):
        op, _ = make(DeduplicateOp, {"columns": ["k"], "keep": "max", "value_column": "v"}, ["k", "v"])
        out, dups, filtered, rejected = self.feed(op, [{"k": 1, "v": 5}, {"k": 1, "v": "text"}, {"k": 1, "v": 9}], size=10)
        self.assertEqual(out, [{"k": 1, "v": 9}])
        self.assertEqual([(r[1], r[0]["v"]) for r in rejected], [("DEDUP_ERROR", "text")])
        self.assertIn("cannot compare", rejected[0][2])

    def test_numbers_of_different_python_types_are_the_same_key_but_text_and_numbers_are_not(self):
        from decimal import Decimal
        op, _ = make(DeduplicateOp, {"columns": ["k"]}, ["k"])
        out, *_ = self.feed(op, [{"k": 1}, {"k": Decimal("1.00")}, {"k": 1.0}, {"k": "1"}, {"k": True}])
        self.assertEqual(out, [{"k": 1}, {"k": "1"}, {"k": True}])

    def test_large_input_is_deduplicated_quickly_and_keeps_one_entry_per_key(self):
        rows = [{"id": i % 50_000, "n": i} for i in range(400_000)]
        for keep, extra in (("first", {}), ("max", {"value_column": "n"})):
            op, _ = make(DeduplicateOp, {"columns": ["id"], "keep": keep, **extra}, ["id", "n"])
            t0 = time.time()
            out, *_ = self.feed(op, rows, size=1000)
            self.assertEqual(len(out), 50_000)
            self.assertLess(time.time() - t0, 20, f"{keep} took {time.time() - t0:.1f}s")
            self.assertEqual(op.d["distinct_keys"], 50_000)
        self.assertEqual(out[-1]["n"], 399_999)                                   # max keeps the last (largest) n of each key


# ============================================================================ Row Existence
def run_exists(testcase, primary_csv=CUSTS, reference_csv=BLOCKED, extra_nodes=(), extra_edges=(), ptypes=CUST_TYPES, rtypes=BLOCKED_TYPES, settings=None, **cfg):
    testcase.files(**{"c.csv": primary_csv, "b.csv": reference_csv})
    nodes = [src("c", "c.csv", ptypes), src("b", "b.csv", rtypes), node("x", "row_existence", **cfg), tgt("t")] + list(extra_nodes)
    edges = [edge("c", "x", "primary"), edge("b", "x", "reference"), edge("x", "t")] + list(extra_edges)
    return testcase.run_it(nodes, edges, settings)


class RowExistenceRun(Base):
    def ids(self):
        return [r["name"] for r in self.read()]

    def test_exists_returns_each_primary_row_once_even_with_many_matches(self):
        res = run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids(), ["Ann", "Ann B"])                          # id 1 has THREE blocked rows but each customer comes out once
        x = res["nodes"]["x"]
        self.assertEqual((x["rows_in"], x["rows_out"], x["filtered"], x["rejected"]), (7 + 5, 2, 5, 0))
        self.assertEqual(x["details"]["strategy"], "hash_set")
        self.assertEqual((x["details"]["matched"], x["details"]["unmatched"], x["details"]["reference_keys"]), (2, 5, 2))   # keys 1 and 9; the NULL key is not stored
        self.assertTrue(res["balanced"], res["nodes"])

    def test_not_exists_returns_the_unmatched_rows_including_null_keys(self):
        res = run_exists(self, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(self.ids(), ["Bob", "Cy", "Cy2", "Nul", "Nul2"])        # NULL matches nothing, so those customers are not blocked
        self.assertEqual(res["nodes"]["x"]["rows_out"], 5)
        self.assertTrue(res["balanced"])

    def test_exists_and_not_exists_split_the_primary_input_exactly(self):
        a = run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}])
        got = self.ids()
        run_exists(self, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(sorted(got + self.ids()), sorted(["Ann", "Bob", "Ann B", "Cy", "Cy2", "Nul", "Nul2"]))
        self.assertEqual(a["status"], "succeeded")

    def test_null_matches_null_when_asked(self):
        run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}], null_handling="match")
        self.assertEqual(self.ids(), ["Ann", "Ann B", "Nul", "Nul2"])
        res = run_exists(self, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}], null_handling="match")
        self.assertEqual(self.ids(), ["Bob", "Cy", "Cy2"])
        self.assertEqual(res["nodes"]["x"]["details"]["reference_keys"], 3)      # 1, 9 and NULL

    def test_composite_keys(self):
        primary = "id,region,name\n1,N,a\n1,S,b\n2,N,c\n"
        reference = "rid,rregion\n1,N\n2,S\n"
        res = run_exists(self, primary, reference, ptypes={"id": "integer"}, rtypes={"rid": "integer"}, mode="exists",
                         conditions=[{"primary": "id", "reference": "rid"}, {"primary": "region", "reference": "rregion"}])
        self.assertEqual(self.ids(), ["a"])
        self.assertEqual(res["nodes"]["x"]["details"]["strategy"], "hash_set")
        run_exists(self, primary, reference, ptypes={"id": "integer"}, rtypes={"rid": "integer"}, mode="not_exists",
                   conditions=[{"primary": "id", "reference": "rid"}, {"primary": "region", "reference": "rregion"}])
        self.assertEqual(self.ids(), ["b", "c"])

    def test_empty_reference_dataset(self):
        empty = EMPTY_BLOCKED
        res = run_exists(self, reference_csv=empty, mode="exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(self.read(), [])
        self.assertTrue(res["balanced"])
        res = run_exists(self, reference_csv=empty, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(len(self.read()), 7)
        self.assertEqual(res["nodes"]["x"]["rows_out"], 7)
        for extra in ({"expression": "REF_cid = id"}, {"conditions": [{"primary": "amt", "reference": "limit", "operator": ">"}]}):
            cfg = {"mode": "not_exists", "conditions": [{"primary": "id", "reference": "cid"}], **extra}
            run_exists(self, reference_csv=empty, **cfg)
            self.assertEqual(len(self.read()), 7, cfg)

    def test_empty_primary_dataset(self):
        for mode in ("exists", "not_exists"):
            res = run_exists(self, primary_csv="id,name,email,amt,ts\n", mode=mode, conditions=[{"primary": "id", "reference": "cid"}])
            self.assertEqual(res["status"], "succeeded", res)
            self.assertEqual(self.read(), [])
            self.assertTrue(res["balanced"])

    def test_both_inputs_empty(self):
        res = run_exists(self, primary_csv="id,name,email,amt,ts\n", reference_csv=EMPTY_BLOCKED, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertTrue(res["balanced"])

    def test_extra_condition_uses_a_hash_bucket(self):
        # blocked only when the customer's amount exceeds the limit of one of that customer's blocked rows (limits 15, 5, 50)
        res = run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}, {"primary": "amt", "reference": "limit", "operator": ">"}])
        self.assertEqual(self.ids(), ["Ann", "Ann B"])                          # 10 > 5 and 30 > 15: each comes out once although two reference rows match Ann B
        self.assertEqual(res["nodes"]["x"]["details"]["strategy"], "hash_bucket")
        self.assertTrue(res["balanced"])
        # both extra conditions must hold for the SAME reference row: Ann B (30) is above limit and cap only of the chargeback row (5, 20)
        run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}, {"primary": "amt", "reference": "limit", "operator": ">"}, {"primary": "amt", "reference": "cap", "operator": ">"}])
        self.assertEqual(self.ids(), ["Ann B"])
        run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}, {"primary": "amt", "reference": "limit", "operator": ">="}, {"primary": "amt", "reference": "cap", "operator": "<="}])
        self.assertEqual(self.ids(), ["Ann", "Ann B"])

    def test_or_logic_matches_on_either_condition(self):
        primary = "id,email,name\n1,a@x,a\n2,b@x,b\n3,c@x,c\n4,,d\n"
        reference = "rid,remail\n1,zz\n8,c@x\n,\n"
        res = run_exists(self, primary, reference, ptypes={"id": "integer"}, rtypes={"rid": "integer"}, mode="exists", logic="or",
                         conditions=[{"primary": "id", "reference": "rid"}, {"primary": "email", "reference": "remail"}])
        self.assertEqual(self.ids(), ["a", "c"])
        self.assertEqual(res["nodes"]["x"]["details"]["strategy"], "multi_hash")
        run_exists(self, primary, reference, ptypes={"id": "integer"}, rtypes={"rid": "integer"}, mode="not_exists", logic="or",
                   conditions=[{"primary": "id", "reference": "rid"}, {"primary": "email", "reference": "remail"}])
        self.assertEqual(self.ids(), ["b", "d"])

    def test_and_logic_needs_every_condition(self):
        primary = "id,email,name\n1,a@x,a\n2,b@x,b\n"
        reference = "rid,remail\n1,a@x\n2,other\n"
        run_exists(self, primary, reference, ptypes={"id": "integer"}, rtypes={"rid": "integer"}, mode="exists", logic="and",
                   conditions=[{"primary": "id", "reference": "rid"}, {"primary": "email", "reference": "remail"}])
        self.assertEqual(self.ids(), ["a"])

    def test_without_an_equality_condition_the_scan_strategy_is_used(self):
        res = run_exists(self, mode="exists", conditions=[{"primary": "amt", "reference": "limit", "operator": ">"}])
        self.assertEqual(res["nodes"]["x"]["details"]["strategy"], "scan")
        self.assertEqual(self.ids(), ["Ann", "Bob", "Ann B", "Cy", "Cy2", "Nul2"])         # above the smallest limit (1): only Nul, whose amount is 1, is not
        self.assertTrue(res["balanced"])

    def test_advanced_expression_sees_reference_fields_through_the_prefix(self):
        res = run_exists(self, mode="exists", expression="id = REF_cid AND amt >= REF_limit")
        self.assertEqual(self.ids(), ["Ann", "Ann B"])
        self.assertEqual(res["nodes"]["x"]["details"]["strategy"], "scan")
        run_exists(self, mode="not_exists", expression="id = REF_cid AND amt > REF_limit * 2")
        self.assertEqual(self.ids(), ["Ann", "Bob", "Cy", "Cy2", "Nul", "Nul2"])               # Ann B (30) is more than twice the limit 5 of the chargeback row, so it is blocked

    def test_expression_together_with_conditions_both_must_hold(self):
        res = run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}], expression="amt > REF_limit AND REF_reason <> 'test'")
        self.assertEqual(self.ids(), ["Ann", "Ann B"])
        self.assertEqual(res["nodes"]["x"]["details"]["strategy"], "hash_bucket")
        run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}], expression="REF_reason = 'chargeback' AND amt > 20")
        self.assertEqual(self.ids(), ["Ann B"])

    def test_custom_prefix_and_parameters_in_the_expression(self):
        self.files(**{"c.csv": CUSTS, "b.csv": BLOCKED})
        spec = {"spec_version": "1.0", "parameters": [{"name": "p_min", "type": "integer", "default": "20"}],
                "nodes": [src("c", "c.csv", CUST_TYPES), src("b", "b.csv", BLOCKED_TYPES), node("x", "row_existence", mode="exists", conditions=[{"primary": "id", "reference": "cid"}],
                                                                                                reference_prefix="B_", expression="amt >= $p_min AND B_reason <> 'test'"), tgt("t")],
                "edges": [edge("c", "x", "primary"), edge("b", "x", "reference"), edge("x", "t")]}
        from engine.runner import run_spec
        res = run_spec(spec, None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids(), ["Ann B"])

    def test_text_matching_can_ignore_blanks_and_case(self):
        primary = "email,name\na@x.com,a\n A@X.COM ,b\nz@x.com,c\n"
        reference = "blocked\na@x.com\n"
        run_exists(self, primary, reference, ptypes=None, rtypes=None, mode="exists", conditions=[{"primary": "email", "reference": "blocked"}])
        self.assertEqual(self.ids(), ["a"])
        run_exists(self, primary, reference, ptypes=None, rtypes=None, mode="exists", conditions=[{"primary": "email", "reference": "blocked"}], trim=True, case_sensitive=False)
        self.assertEqual(self.ids(), ["a", "b"])

    def test_output_columns_come_from_the_primary_input_only(self):
        res = run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}], output_columns=["name", "id"])
        self.assertEqual(list(self.read()[0]), ["name", "id"])
        plan_fields = res["nodes"]["x"]
        self.assertEqual(plan_fields["rows_out"], 2)
        res = run_exists(self, mode="exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(list(self.read()[0]), ["id", "name", "email", "amt", "ts"])            # nothing from the reference input leaks into the output

    def test_matching_text_against_numbers_is_reported_not_silently_empty(self):
        res = run_exists(self, rtypes={}, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}])     # cid is read as text, id as a number
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        x = res["nodes"]["x"]
        self.assertEqual((x["rows_out"], x["rejected"]), (2, 5))                                 # 5 rows have an id and cannot be compared; the 2 NULL ids match nothing, so they pass
        self.assertEqual(x["details"]["unmatched"], 2)
        self.assertTrue(any(s["code"] == "TYPE_MISMATCH" and "holds numbers but reference field cid holds text" in s["message"] for s in res["rejects_sample"]), res["rejects_sample"])
        self.assertTrue(res["balanced"], res["nodes"])
        res = run_exists(self, rtypes={}, mode="not_exists", conditions=[{"primary": "id", "reference": "cid"}], settings={"error_policy": "fail"})
        self.assertEqual(res["status"], "failed")

    def test_numbers_of_different_kinds_are_compatible(self):
        res = run_exists(self, rtypes={"cid": "decimal"}, mode="exists", conditions=[{"primary": "id", "reference": "cid"}])
        self.assertEqual(self.ids(), ["Ann", "Ann B"])
        self.assertEqual(res["status"], "succeeded")

    def test_reference_larger_than_the_limit_stops_the_run(self):
        for cfg in ({"conditions": [{"primary": "id", "reference": "cid"}]}, {"conditions": [{"primary": "id", "reference": "cid"}, {"primary": "amt", "reference": "limit", "operator": ">"}]},
                    {"expression": "id = REF_cid"}, {"logic": "or", "conditions": [{"primary": "id", "reference": "cid"}, {"primary": "name", "reference": "reason"}]}):
            res = run_exists(self, mode="exists", settings={"max_buffered_rows": 1}, **cfg)       # the hash set counts DISTINCT keys: 1 and 9 are two
            self.assertEqual(res["status"], "failed", cfg)
            self.assertIn("the reference input has more than 1", res["error"])

    def test_both_inputs_must_be_linked(self):
        self.files(**{"c.csv": CUSTS})
        spec = {"spec_version": "1.0", "nodes": [src("c", "c.csv"), node("x", "row_existence", conditions=[{"primary": "id", "reference": "cid"}]), tgt("t")],
                "edges": [edge("c", "x", "primary"), edge("x", "t")]}
        with self.assertRaises(SpecError) as cm:
            build_plan(spec, str(self.tmp))
        self.assertIn("[x] needs an input on port 'reference'", cm.exception.messages)

    def test_fields_propagate_and_errors_name_the_node(self):
        self.files(**{"c.csv": CUSTS, "b.csv": BLOCKED})
        mk = lambda **cfg: {"spec_version": "1.0", "nodes": [src("c", "c.csv"), src("b", "b.csv"), node("x", "row_existence", **cfg), tgt("t")],
                            "edges": [edge("c", "x", "primary"), edge("b", "x", "reference"), edge("x", "t")]}
        plan = build_plan(mk(conditions=[{"primary": "id", "reference": "cid"}], output_columns=["name"]), str(self.tmp))
        self.assertEqual(plan.fields["x"], ["name"])
        with self.assertRaises(SpecError) as cm:
            build_plan(mk(conditions=[{"primary": "cid", "reference": "id"}]), str(self.tmp))
        self.assertEqual(cm.exception.messages, ["[x] condition 1: field 'cid' does not exist on the primary input", "[x] condition 1: field 'id' does not exist on the reference input"])
        self.assertEqual(cm.exception.fields["c"], ["id", "name", "email", "amt", "ts"])            # the designer still gets the fields of the valid nodes


class RowExistenceValidation(unittest.TestCase):
    P, R = ["id", "name", "REF_clash"], ["cid", "clash", "limit"]

    def msgs(self, cfg):
        with self.assertRaises(SpecError) as cm:
            make(RowExistenceOp, cfg, {"primary": [self.P], "reference": [self.R]}, params={"p": 1})
        self.assertTrue(all(m.startswith("[x] ") for m in cm.exception.messages), cm.exception.messages)
        return cm.exception.messages

    def test_each_problem_has_a_clear_message(self):
        ok = {"conditions": [{"primary": "id", "reference": "cid"}]}
        cases = [
            ({}, "add at least one condition, or an advanced condition expression"),
            ({**ok, "mode": "maybe"}, "config.mode must be one of"),
            ({**ok, "logic": "xor"}, "config.logic must be one of"),
            ({**ok, "null_handling": "ignore"}, "config.null_handling must be one of"),
            ({**ok, "trim": 1}, "config.trim must be true or false"),
            ({"conditions": "id=cid"}, "config.conditions must be a list"),
            ({"conditions": ["id"]}, "condition 1 must be"),
            ({"conditions": [{"primary": "nope", "reference": "cid"}]}, "condition 1: field 'nope' does not exist on the primary input"),
            ({"conditions": [{"primary": "id", "reference": "nope"}]}, "condition 1: field 'nope' does not exist on the reference input"),
            ({"conditions": [{"primary": "id", "reference": "cid", "operator": "like"}]}, "condition 1: operator must be one of"),
            ({**ok, "expression": "id = ("}, "expression: "),
            ({**ok, "expression": "REF_zzz = 1"}, "expression uses unknown field 'REF_zzz'"),
            ({**ok, "expression": "id = $nope"}, "expression uses undeclared parameter $nope"),
            ({**ok, "expression": "id = REF_cid", "reference_prefix": "1x"}, "config.reference_prefix must be a name"),
            ({**ok, "expression": "id = REF_cid", "reference_prefix": ""}, "config.reference_prefix must be a name"),
            ({**ok, "expression": "id = REF_cid"}, "primary field 'REF_clash' has the same name as reference field 'clash'"),
            ({**ok, "output_columns": ["cid"]}, "output_columns field 'cid' does not exist on the primary input"),
        ]
        for cfg, expected in cases:
            msgs = self.msgs(cfg)
            self.assertTrue(any(expected in m for m in msgs), (cfg, msgs))

    def test_a_valid_configuration_reports_its_strategy(self):
        for cfg, strategy in [({"conditions": [{"primary": "id", "reference": "cid"}]}, "hash_set"),
                              ({"conditions": [{"primary": "id", "reference": "cid"}], "logic": "or"}, "hash_set"),          # one condition: and / or make no difference
                              ({"conditions": [{"primary": "id", "reference": "cid", "operator": "="}, {"primary": "name", "reference": "clash"}], "logic": "or"}, "multi_hash"),
                              ({"conditions": [{"primary": "id", "reference": "cid"}, {"primary": "id", "reference": "limit", "operator": "<"}]}, "hash_bucket"),
                              ({"conditions": [{"primary": "id", "reference": "cid"}, {"primary": "id", "reference": "limit", "operator": "<"}], "logic": "or"}, "scan"),
                              ({"conditions": [{"primary": "id", "reference": "limit", "operator": "<>"}]}, "scan"),
                              ({"expression": "id = REF_cid"}, "scan"),
                              ({"conditions": [{"primary": "id", "reference": "cid"}], "expression": "id < REF_limit"}, "hash_bucket")]:
            op, out = make(RowExistenceOp, cfg, {"primary": [["id", "name"]], "reference": [self.R]})
            self.assertEqual(op.strategy, strategy, cfg)
            self.assertEqual(out, ["id", "name"])


class RowExistenceAgainstBruteForce(unittest.TestCase):
    """The hash strategies must return exactly what a plain nested loop returns, for every operator, logic, NULL mode and mode."""

    def brute(self, primary, reference, conds, logic, null_match, want, expr=None):
        def cond(p, r, op):
            a, b = p[0], r[0]
            if a is None or b is None:
                return null_match and op == "=" and a is None and b is None
            return {"=": a == b, "<>": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
        out = []
        for row in primary:
            found = any((any if logic == "or" else all)(cond(row[p], ref[r], op) for p, r, op in conds) for ref in reference)
            if found == want:
                out.append(row)
        return out

    def test_random_data_agrees_with_the_nested_loop(self):
        rnd = random.Random(7)
        val = lambda: rnd.choice([None, 1, 2, 3, 4])
        checked = 0
        for trial in range(150):
            primary = [{"a": val(), "b": val(), "n": i} for i in range(rnd.randint(0, 25))]
            reference = [{"x": val(), "y": val()} for _ in range(rnd.randint(0, 12))]
            n = rnd.randint(1, 3)
            conds = [(rnd.choice("ab"), rnd.choice("xy"), rnd.choice(["=", "=", "<>", "<", "<=", ">", ">="])) for _ in range(n)]
            logic, null_match, want = rnd.choice(["and", "or"]), rnd.random() < .5, rnd.random() < .5
            cfg = {"mode": "exists" if want else "not_exists", "logic": logic, "null_handling": "match" if null_match else "no_match",
                   "conditions": [{"primary": p, "reference": r, "operator": op} for p, r, op in conds]}
            op, _ = make(RowExistenceOp, cfg, {"primary": [["a", "b", "n"]], "reference": [["x", "y"]]})
            op.consume_right([dict(r) for r in reference])
            out = []
            for i in range(0, len(primary), 7):
                b = op.process_left([dict(r) for r in primary[i:i + 7]])
                self.assertEqual(b.rejected, [])
                out += b.rows
            expected = self.brute([{k: (v,) for k, v in r.items()} for r in primary], [{k: (v,) for k, v in r.items()} for r in reference],
                                  [(p, r, o) for p, r, o in conds], logic, null_match, want)
            self.assertEqual([r["n"] for r in out], [r["n"][0] for r in expected], (op.strategy, cfg))
            checked += 1
            list(op.finish(100))
        self.assertEqual(checked, 150)

    def test_every_strategy_was_exercised_by_the_random_data(self):
        seen = set()
        rnd = random.Random(7)
        for _ in range(150):
            n = rnd.randint(1, 3)
            conds = [{"primary": rnd.choice("ab"), "reference": rnd.choice("xy"), "operator": rnd.choice(["=", "=", "<>", "<", "<=", ">", ">="])} for _ in range(n)]
            op, _ = make(RowExistenceOp, {"conditions": conds, "logic": rnd.choice(["and", "or"])}, {"primary": [["a", "b"]], "reference": [["x", "y"]]})
            seen.add(op.strategy)
        self.assertEqual(seen, {"hash_set", "hash_bucket", "multi_hash", "scan"})


class RowExistencePerformance(unittest.TestCase):
    def test_large_inputs_with_the_hash_strategy(self):
        reference = [{"cid": i * 3, "n": i} for i in range(200_000)]               # 200,000 rows, every third number
        for _ in range(2):
            reference += [{"cid": i * 3, "n": i} for i in range(0, 200_000, 2)]      # and many repeated keys
        op, _ = make(RowExistenceOp, {"mode": "exists", "conditions": [{"primary": "id", "reference": "cid"}]}, {"primary": [["id", "v"]], "reference": [["cid", "n"]]})
        t0 = time.time()
        for i in range(0, len(reference), 1000):
            op.consume_right(reference[i:i + 1000])
        self.assertEqual(len(op.keys), 200_000)                                    # one entry per distinct key, not per row
        primary = [{"id": i, "v": i} for i in range(1_000_000)]
        passed = 0
        for i in range(0, len(primary), 1000):
            passed += len(op.process_left(primary[i:i + 1000]).rows)
        self.assertEqual(passed, 200_000)                                          # 0, 3, ... 599,997 are all below 1,000,000: each passes once
        self.assertLess(time.time() - t0, 30, f"took {time.time() - t0:.1f}s")

    def test_bucket_strategy_only_examines_rows_with_the_same_key(self):
        reference = [{"cid": i % 1000, "limit": i} for i in range(20_000)]           # 1,000 keys with 20 reference rows each
        op, _ = make(RowExistenceOp, {"conditions": [{"primary": "id", "reference": "cid"}, {"primary": "amt", "reference": "limit", "operator": ">"}]},
                     {"primary": [["id", "amt"]], "reference": [["cid", "limit"]]})
        for i in range(0, len(reference), 1000):
            op.consume_right(reference[i:i + 1000])
        calls, original = [0], op._cond_true

        def counting(*args):
            calls[0] += 1
            return original(*args)
        op._cond_true = counting
        rows = [{"id": i % 1000, "amt": i % 150} for i in range(20_000)]
        out = sum(len(op.process_left(rows[i:i + 1000]).rows) for i in range(0, len(rows), 1000))
        self.assertEqual(op.strategy, "hash_bucket")
        self.assertGreater(out, 0)
        self.assertLessEqual(calls[0], 20_000 * 20)                                  # at most the 20 rows of the same key per primary row, never all 20,000
        self.assertLess(calls[0], 20_000 * 20_000 / 100)


class WithDataValidation(unittest.TestCase):
    """Data Validation's invalid output has extra columns; the two new nodes must see them like any other node does."""

    def test_nodes_after_the_invalid_output_see_its_validation_columns(self):
        import json
        import shutil
        import tempfile
        from pathlib import Path
        from engine.runner import run_spec
        root = Path(__file__).resolve().parent.parent
        spec = json.load(open(root / "samples" / "customer_validation.json"))
        spec["nodes"] = [n for n in spec["nodes"] if n["id"] != "tgt_invalid"] + [
            {"id": "dd", "type": "deduplicate", "config": {"columns": ["VALIDATION_FAILED_RULES"], "keep": "first"}},
            {"id": "ex", "type": "row_existence", "config": {"mode": "exists", "conditions": [{"primary": "VALIDATION_STATUS", "reference": "VALIDATION_STATUS"}]}},   # wrong on purpose: see below
            {"id": "tgt_dd", "type": "csv_target", "config": {"path": "out/dv_dedup.csv", "strategy": "truncate_load", "confirm_truncate": True}},
            {"id": "tgt_ex", "type": "csv_target", "config": {"path": "out/dv_exists.csv", "strategy": "truncate_load", "confirm_truncate": True}}]
        spec["edges"] = [e for e in spec["edges"] if e["from"] != "dv_customers.invalid"] + [
            {"from": "dv_customers.invalid", "to": "dd.in"}, {"from": "dd.out", "to": "tgt_dd.in"},
            {"from": "dv_customers.invalid", "to": "ex.primary"}, {"from": "dv_customers.out", "to": "ex.reference"}, {"from": "ex.out", "to": "tgt_ex.in"}]
        tmp = Path(tempfile.mkdtemp())
        for f in root.joinpath("samples").glob("*.csv"):
            shutil.copy(f, tmp / f.name)
        try:
            refused = run_spec(spec, None, str(tmp))                                    # the VALID output has no validation columns (unless flag mode / valid_metadata)
            self.assertEqual(refused["status"], "failed")
            self.assertEqual(refused["validation_errors"], ["[ex] condition 1: field 'VALIDATION_STATUS' does not exist on the reference input"])
            [n for n in spec["nodes"] if n["id"] == "ex"][0]["config"]["conditions"] = [{"primary": "CUSTOMER_ID", "reference": "CUSTOMER_ID"}]
            res = run_spec(spec, None, str(tmp))
            self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
            self.assertTrue(res["balanced"], res["nodes"])
            header = (tmp / "out" / "dv_dedup.csv").read_text().splitlines()[0].split(",")
            self.assertIn("VALIDATION_FAILED_RULES", header)                         # the invalid output's own columns reach Deduplicate
            self.assertEqual(res["nodes"]["dd"]["details"]["duplicates_found"] + res["nodes"]["dd"]["rows_out"], res["nodes"]["dd"]["rows_in"])
            self.assertIn("VALIDATION_STATUS", (tmp / "out" / "dv_exists.csv").read_text().splitlines()[0])
            self.assertEqual(res["nodes"]["ex"]["details"]["strategy"], "hash_set")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
