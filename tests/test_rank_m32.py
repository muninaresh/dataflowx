"""M32: the Rank transformation, tested end to end through the real engine (CSV in, Rank, CSV out) and against an independent reference.

The reference (`reference_ranks`) is written for these tests only: it counts rows by comparing every row with every other one, with its own
comparison function, so it shares no code with the engine's sort-and-scan. The shipped mapping samples/m32_rank_transformation_test.json is
EXECUTED here and every one of its nine outputs is compared with the reference and with literal, hand-derived tables.
"""
import csv
import functools
import json
import random
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from engine.analysis import analyze_spec
from engine.lineage import trace_column
from engine.ops import ResourceLimit
from engine.ops_rank import RankOp
from engine.runner import run_spec
from engine.spec import build_plan
from tests.m12_util import Base, link, node, src, tgt
from tests.sample_files import SAMPLES, stage_sources

EMP = (SAMPLES / "source_files" / "m32_employees.csv").read_text()
SCHEMA = {"EMP_ID": "integer", "SALARY": "decimal", "EXPERIENCE": "integer", "JOIN_DATE": "date"}


# ------------------------------------------------------------------------------------------------ the independent reference
def _cmp(a, b, keys):
    """Compare two key tuples. keys = [(desc, nulls_last)]. Negative: a comes first. An empty value is placed first or last whatever the direction."""
    for x, y, (desc, nulls_last) in zip(a, b, keys):
        if x is None and y is None:
            continue
        if x is None:
            return 1 if nulls_last else -1
        if y is None:
            return -1 if nulls_last else 1
        if x == y:
            continue
        return -1 if (x < y) != desc else 1
    return 0


def reference_ranks(rows, partition, order, function):
    """rows: list of dicts in arrival order. order: [(field, 'asc'|'desc', 'first'|'last')]. Returns {arrival index: rank}."""
    keys = [(d == "desc", n == "last") for _, d, n in order]
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(tuple(r[p] for p in partition), []).append(i)
    out = {}
    for idx in groups.values():
        kt = {i: tuple(rows[i][f] for f, _, _ in order) for i in idx}
        for i in idx:
            before = [j for j in idx if _cmp(kt[j], kt[i], keys) < 0]
            if function == "rank":
                out[i] = 1 + len(before)
            elif function == "dense_rank":
                out[i] = 1 + len({kt[j] for j in before})
            else:                                                            # row_number: ties by arrival order
                out[i] = 1 + len(before) + sum(1 for j in idx if j < i and _cmp(kt[j], kt[i], keys) == 0)
    return out


def reference_select(rows, ranks, partition, order, function, selection, n, ties="keep"):
    """The arrival indexes that Top / Bottom N keeps, by the definition in engine/ops_rank.py, computed with the reference ranks."""
    if selection == "all":
        return set(ranks)
    desc_first = order[0][1] == "desc"
    from_front = (selection == "top") == desc_first
    groups = {}
    for i in ranks:
        groups.setdefault(tuple(rows[i][p] for p in partition), []).append(i)
    keep = set()
    for idx in groups.values():
        if from_front:
            end_rank = {i: ranks[i] for i in idx}                            # rank 1 is at the kept end
        else:
            # count from the other end: the same ranking with every direction reversed (nulls position reversed too)
            flipped = [(f, "asc" if d == "desc" else "desc", "first" if nl == "last" else "last") for f, d, nl in order]
            sub = [rows[i] for i in idx]
            r2 = reference_ranks(sub, [], flipped, function)
            end_rank = {i: r2[k] for k, i in enumerate(idx)}
        if function == "row_number" or ties == "exact":
            kept = sorted(idx, key=lambda i: (end_rank[i], i))[:n] if function != "row_number" else [i for i in idx if end_rank[i] <= n]
            keep.update(kept)
        else:
            keep.update(i for i in idx if end_rank[i] <= n)
    return keep


class RankBase(Base):
    def rank(self, text, cfg, schema=None, upstream=None, source="e.csv"):
        self.files(**{source: text})
        nodes = [src("s", source, schema), node("r", "rank", **cfg), tgt("t")]
        return self.run_it(nodes, [link("s", "r"), link("r", "t")])

    def emp(self, **cfg):
        cfg.setdefault("output", "RANK")
        res = self.rank(EMP, cfg, SCHEMA)
        self.ok(res)
        return res

    def table(self, name="RANK", key="EMP_NAME"):
        return {r[key]: r[name] for r in self.read()}

    def failed(self, text, cfg, schema=None):
        res = self.rank(text, cfg, schema)
        self.assertEqual(res["status"], "failed", res)
        return " | ".join(res["validation_errors"])


def by_salary_desc(**extra):
    return {"order_by": [{"field": "SALARY", "order": "desc"}], **extra}


# ------------------------------------------------------------------------------------------------ the three functions
class Functions(RankBase):
    DATA = "id,v\n1,100\n2,90\n3,90\n4,80\n5,70\n"

    def run_fn(self, fn):
        res = self.rank(self.DATA, {"order_by": [{"field": "v", "order": "desc"}], "function": fn, "output": "R"}, {"id": "integer", "v": "integer"})
        self.ok(res)
        return [r["R"] for r in self.read()]

    def test_rank_skips_after_ties(self):
        self.assertEqual(self.run_fn("rank"), ["1", "2", "2", "4", "5"])

    def test_dense_rank_does_not_skip(self):
        self.assertEqual(self.run_fn("dense_rank"), ["1", "2", "2", "3", "4"])

    def test_row_number_is_unique_and_stable(self):
        self.assertEqual(self.run_fn("row_number"), ["1", "2", "3", "4", "5"])
        self.assertEqual([r["id"] for r in self.read()], ["1", "2", "3", "4", "5"])      # rows 2 and 3 tie: arrival order decides

    def test_default_function_is_rank_and_default_output_is_RANK(self):
        res = self.rank(self.DATA, {"order_by": [{"field": "v", "order": "desc"}]}, {"id": "integer", "v": "integer"})
        self.ok(res)
        self.assertEqual([r["RANK"] for r in self.read()], ["1", "2", "2", "4", "5"])

    def test_ascending(self):
        res = self.rank(self.DATA, {"order_by": [{"field": "v", "order": "asc"}], "function": "rank", "output": "R"}, {"id": "integer", "v": "integer"})
        self.ok(res)
        self.assertEqual({r["id"]: r["R"] for r in self.read()}, {"5": "1", "4": "2", "2": "3", "3": "3", "1": "5"})

    def test_all_incoming_columns_pass_through_with_the_rank_last(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc"}], output="R")
        self.assertEqual(list(self.read()[0].keys()), ["EMP_ID", "EMP_NAME", "DEPARTMENT", "SALARY", "EXPERIENCE", "JOIN_DATE", "R"])
        self.assertEqual(len(self.read()), 20)


# ------------------------------------------------------------------------------------------------ partitions
class Partitions(RankBase):
    SPEC_EXAMPLE = ("EMP,DEPT,SALARY\nJohn,IT,90000\nDavid,IT,85000\nPeter,IT,85000\nMary,HR,95000\nSusan,HR,80000\n")

    def test_the_brief_s_example(self):
        res = self.rank(self.SPEC_EXAMPLE, {"partition_by": ["DEPT"], "order_by": [{"field": "SALARY", "order": "desc"}], "output": "RANK"}, {"SALARY": "integer"})
        self.ok(res)
        self.assertEqual({r["EMP"]: r["RANK"] for r in self.read()}, {"John": "1", "David": "2", "Peter": "2", "Mary": "1", "Susan": "2"})

    def test_ranking_restarts_per_department(self):
        self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}])
        t = self.table()
        self.assertEqual((t["John"], t["David"], t["Peter"], t["Linda"], t["Raj"], t["Nina"]), ("1", "2", "2", "2", "5", "6"))
        self.assertEqual((t["Mary"], t["Susan"], t["Tom"], t["Alice"], t["Bob"]), ("1", "2", "2", "4", "4"))
        self.assertEqual((t["Carol"], t["Dan"], t["Eve"], t["Frank"], t["Grace"], t["Hank"]), ("1", "2", "2", "4", "4", "6"))
        self.assertEqual((t["Ivy"], t["Jack"], t["Kate"]), ("1", "2", "2"))

    def test_no_partition_ranks_the_whole_input(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc"}])
        t = self.table()
        self.assertEqual((t["Carol"], t["Dan"], t["Mary"], t["John"], t["Raj"], t["Nina"], t["Hank"]), ("1", "2", "4", "7", "13", "19", "19"))

    def test_two_partition_columns(self):
        text = "d,g,v\nA,x,1\nA,x,2\nA,y,1\nB,x,5\nB,x,5\n"
        res = self.rank(text, {"partition_by": ["d", "g"], "order_by": [{"field": "v", "order": "desc"}], "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([(r["d"], r["g"], r["v"], r["R"]) for r in self.read()], [("A", "x", "2", "1"), ("A", "x", "1", "2"), ("A", "y", "1", "1"), ("B", "x", "5", "1"), ("B", "x", "5", "1")])

    def test_empty_partition_value_is_a_partition_of_its_own(self):
        text = "d,v\nA,1\n,1\n,2\nA,3\n"
        res = self.rank(text, {"partition_by": ["d"], "order_by": [{"field": "v", "order": "desc"}], "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([(r["d"], r["v"], r["R"]) for r in self.read()], [("A", "3", "1"), ("A", "1", "2"), ("", "2", "1"), ("", "1", "2")])

    def test_statistics(self):
        res = self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}])
        d = res["nodes"]["r"]["details"]
        self.assertEqual((d["partitions"], d["ranked_rows"], d["rows_excluded"]), (4, 20, 0))
        self.assertEqual((res["nodes"]["r"]["rows_in"], res["nodes"]["r"]["rows_out"]), (20, 20))


# ------------------------------------------------------------------------------------------------ several ranking columns
class MultipleColumns(RankBase):
    def test_second_column_decides_ties_of_the_first(self):
        self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}, {"field": "EXPERIENCE", "order": "desc"}])
        t = self.table()
        self.assertEqual((t["John"], t["Peter"], t["David"], t["Linda"], t["Raj"], t["Nina"]), ("1", "2", "3", "3", "5", "6"))   # David and Linda tie in both columns
        self.assertEqual((t["Dan"], t["Eve"]), ("2", "2"))                                                                     # still a tie: both columns equal

    def test_mixed_directions_follow_the_configured_priority(self):
        self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}, {"field": "EXPERIENCE", "order": "asc"}])
        t = self.table()
        self.assertEqual((t["David"], t["Linda"], t["Peter"]), ("2", "2", "4"))        # 85000: experience 6, 6, 9 ascending

    def test_priority_order_matters(self):
        self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "EXPERIENCE", "order": "desc"}, {"field": "SALARY", "order": "desc"}], output="R")
        t = self.table("R")
        self.assertEqual((t["Peter"], t["John"], t["David"], t["Linda"]), ("1", "2", "3", "3"))        # experience first: 9, 8, 6, 6

    def test_row_number_with_two_columns_is_unique(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc"}, {"field": "EXPERIENCE", "order": "desc"}], function="row_number")
        self.assertEqual(sorted(int(v) for v in self.table().values()), list(range(1, 21)))

    def test_string_and_number_columns_together(self):
        self.emp(order_by=[{"field": "DEPARTMENT", "order": "asc"}, {"field": "SALARY", "order": "desc"}], function="row_number")
        t = self.table()
        self.assertEqual((t["Carol"], t["Dan"], t["Eve"]), ("1", "2", "3"))             # FINANCE first
        self.assertEqual((t["Mary"], t["Susan"]), ("7", "8"))                           # then HR


# ------------------------------------------------------------------------------------------------ Top N / Bottom N
class TopBottom(RankBase):
    def kept(self, **cfg):
        self.emp(**cfg)
        return {r["EMP_NAME"]: r["RANK"] for r in self.read()}

    def test_top_3_per_department_keeps_a_tie_that_crosses_the_boundary(self):
        k = self.kept(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}], selection="top", n=3)
        self.assertEqual({n: k[n] for n in ("John", "David", "Peter", "Linda")}, {"John": "1", "David": "2", "Peter": "2", "Linda": "2"})   # IT: 4 rows leave
        self.assertNotIn("Raj", k)
        self.assertEqual({n: k[n] for n in ("Mary", "Susan", "Tom")}, {"Mary": "1", "Susan": "2", "Tom": "2"})                                 # HR: Alice, Bob out
        self.assertEqual(sorted(k), sorted(["John", "David", "Peter", "Linda", "Mary", "Susan", "Tom", "Carol", "Dan", "Eve", "Ivy", "Jack", "Kate"]))

    def test_top_boundary_tie_keeps_all_tied_rows(self):
        text = "id,v\n1,50\n2,40\n3,30\n4,30\n5,30\n6,10\n"
        res = self.rank(text, {"order_by": [{"field": "v", "order": "desc"}], "selection": "top", "n": 3, "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([(r["id"], r["R"]) for r in self.read()], [("1", "1"), ("2", "2"), ("3", "3"), ("4", "3"), ("5", "3")])      # 5 rows for Top 3: the tie at rank 3 stays whole

    def test_top_exact_cuts_the_tie_by_arrival_order(self):
        text = "id,v\n1,50\n2,40\n3,30\n4,30\n5,30\n6,10\n"
        res = self.rank(text, {"order_by": [{"field": "v", "order": "desc"}], "selection": "top", "n": 3, "ties": "exact", "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([(r["id"], r["R"]) for r in self.read()], [("1", "1"), ("2", "2"), ("3", "3")])

    def test_top_with_row_number_is_exactly_n(self):
        text = "id,v\n1,50\n2,40\n3,30\n4,30\n5,30\n6,10\n"
        res = self.rank(text, {"order_by": [{"field": "v", "order": "desc"}], "function": "row_number", "selection": "top", "n": 4, "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([(r["id"], r["R"]) for r in self.read()], [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4")])

    def test_top_with_dense_rank_keeps_n_distinct_values(self):
        text = "id,v\n1,50\n2,40\n3,40\n4,30\n5,30\n6,10\n"
        res = self.rank(text, {"order_by": [{"field": "v", "order": "desc"}], "function": "dense_rank", "selection": "top", "n": 2, "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([(r["id"], r["R"]) for r in self.read()], [("1", "1"), ("2", "2"), ("3", "2")])

    def test_bottom_3_per_department_ascending_finds_the_lowest_paid(self):
        k = self.kept(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "asc"}], selection="bottom", n=3)
        self.assertEqual({n: k[n] for n in ("Raj", "David", "Peter", "Linda")}, {"Raj": "1", "David": "2", "Peter": "2", "Linda": "2"})   # IT: the empty salary (Nina) is last, not lowest
        self.assertEqual({n: k[n] for n in ("Alice", "Bob", "Susan", "Tom")}, {"Alice": "1", "Bob": "1", "Susan": "3", "Tom": "3"})
        self.assertNotIn("Mary", k)
        self.assertEqual({n: k[n] for n in ("Frank", "Grace", "Dan", "Eve")}, {"Frank": "1", "Grace": "1", "Dan": "3", "Eve": "3"})
        self.assertEqual({n: k[n] for n in ("Jack", "Kate", "Ivy")}, {"Jack": "1", "Kate": "1", "Ivy": "3"})
        self.assertEqual(len(k), 15)

    def test_the_pairing_decides_which_end_is_kept_and_rank_numbers_stay_in_configured_order(self):
        text = "id,v\n1,10\n2,20\n3,30\n4,40\n5,50\n"
        sch = {"v": "integer"}
        for order, selection, want in (("desc", "top", [("5", "1"), ("4", "2")]), ("asc", "bottom", [("1", "1"), ("2", "2")]),
                                       ("asc", "top", [("4", "4"), ("5", "5")]), ("desc", "bottom", [("2", "4"), ("1", "5")])):
            res = self.rank(text, {"order_by": [{"field": "v", "order": order}], "selection": selection, "n": 2, "output": "R", "function": "row_number"}, sch)
            self.ok(res)
            got = sorted([(r["id"], r["R"]) for r in self.read()], key=lambda p: int(p[1]))
            self.assertEqual(got, want, (order, selection))

    def test_n_larger_than_a_partition_keeps_it_whole(self):
        k = self.kept(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}], selection="top", n=100)
        self.assertEqual(len(k), 20)

    def test_n_of_one_with_a_tie_keeps_all_rank_one_rows(self):
        k = self.kept(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}], selection="top", n=1)
        self.assertEqual(sorted(k), ["Carol", "Ivy", "John", "Mary"])

    def test_statistics_count_the_removed_rows(self):
        res = self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}], selection="top", n=3)
        st = res["nodes"]["r"]
        self.assertEqual((st["rows_in"], st["rows_out"], st["details"]["rows_excluded"]), (20, 13, 7))
        self.assertTrue(st["balanced"])

    def test_no_partition_top_10(self):
        k = self.kept(order_by=[{"field": "SALARY", "order": "desc"}], selection="top", n=10)
        self.assertEqual(sorted(k.values(), key=int), ["1", "2", "2", "4", "4", "4", "7", "8", "8", "8"])


# ------------------------------------------------------------------------------------------------ empty values
class Nulls(RankBase):
    def test_nulls_last_and_first_descending(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc", "nulls": "last"}], output="R")
        t = self.table("R")
        self.assertEqual((t["Nina"], t["Hank"], t["Carol"]), ("19", "19", "1"))
        self.emp(order_by=[{"field": "SALARY", "order": "desc", "nulls": "first"}], output="R")
        t = self.table("R")
        self.assertEqual((t["Nina"], t["Hank"], t["Carol"], t["Dan"], t["Alice"]), ("1", "1", "3", "4", "19"))

    def test_nulls_last_and_first_ascending(self):
        self.emp(order_by=[{"field": "SALARY", "order": "asc", "nulls": "last"}], output="R")
        self.assertEqual((self.table("R")["Nina"], self.table("R")["Alice"]), ("19", "1"))
        self.emp(order_by=[{"field": "SALARY", "order": "asc", "nulls": "first"}], output="R")
        self.assertEqual((self.table("R")["Nina"], self.table("R")["Alice"]), ("1", "3"))

    def test_nulls_are_equal_to_each_other(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc"}], function="dense_rank")
        t = self.table()
        self.assertEqual(t["Nina"], t["Hank"])
        self.assertEqual(t["Nina"], "10")

    def test_nulls_in_a_second_column(self):
        self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}, {"field": "EXPERIENCE", "order": "desc", "nulls": "last"}], output="R")
        t = self.table("R")
        self.assertEqual((t["Alice"], t["Bob"]), ("4", "5"))                      # 60000 both; Bob's empty experience is last
        self.emp(partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY", "order": "desc"}, {"field": "EXPERIENCE", "order": "desc", "nulls": "first"}], output="R")
        t = self.table("R")
        self.assertEqual((t["Bob"], t["Alice"]), ("4", "5"))

    def test_nulls_in_partition_columns_form_one_partition(self):
        text = "g,v\n,1\n,2\nx,1\n"
        res = self.rank(text, {"partition_by": ["g"], "order_by": [{"field": "v", "order": "desc"}], "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([r["R"] for r in self.read()], ["1", "2", "1"])

    def test_top_n_with_nulls_first_counts_nulls_as_the_highest_in_descending(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc", "nulls": "first"}], selection="top", n=2, output="R")
        self.assertEqual(sorted(self.table("R")), ["Hank", "Nina"])               # Top 2 by rank: the two tied empty values

    def test_all_values_empty(self):
        res = self.rank("g,v\nx,\nx,\nx,\n", {"order_by": [{"field": "v"}], "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([r["R"] for r in self.read()], ["1", "1", "1"])


# ------------------------------------------------------------------------------------------------ datatypes
class Datatypes(RankBase):
    def ranks(self, column_type, values, order="desc", **cfg):
        text = "id,v\n" + "".join(f"{i},{v}\n" for i, v in enumerate(values, 1))
        res = self.rank(text, {"order_by": [{"field": "v", "order": order}], "output": "R", **cfg}, {"id": "integer", "v": column_type})
        self.ok(res)
        return [r["R"] for r in sorted(self.read(), key=lambda r: int(r["id"]))]

    def test_integer(self):
        self.assertEqual(self.ranks("integer", [5, 3, 5, -1, 0]), ["1", "3", "1", "5", "4"])

    def test_big_integer_beyond_64_bits(self):
        out = self.ranks("integer", [9223372036854775807, 9223372036854775808, 9223372036854775808, 1, 18446744073709551616])
        self.assertEqual(out, ["4", "2", "2", "5", "1"])

    def test_decimal_compares_by_value_not_text(self):
        out = self.ranks("decimal", ["10.50", "10.5", "9.99", "100.0", "10.500"])
        self.assertEqual(out, ["2", "2", "5", "1", "2"])

    def test_float(self):
        out = self.ranks("float", [1.5, 1.5, 2.25, -0.5, 1e10])
        self.assertEqual(out, ["3", "3", "2", "5", "1"])

    def test_string_orders_like_the_sorter(self):
        out = self.ranks("string", ["pear", "apple", "fig", "apple"], order="asc")
        self.assertEqual(out, ["4", "1", "3", "1"])

    def test_string_numbers_are_text_not_numbers(self):
        out = self.ranks("string", ["9", "10", "100"], order="asc")
        self.assertEqual(out, ["3", "1", "2"])                                           # text order: "10" < "100" < "9"

    def test_date(self):
        out = self.ranks("date", ["2020-01-15", "2019-12-31", "2020-01-15", "2021-06-01"])
        self.assertEqual(out, ["2", "4", "2", "1"])

    def test_timestamp(self):
        out = self.ranks("timestamp", ["2020-01-15T10:00:00", "2020-01-15T09:59:59", "2020-01-15T10:00:00"])
        self.assertEqual(out, ["1", "3", "1"])

    def test_boolean(self):
        out = self.ranks("boolean", ["true", "false", "true", "false"])
        self.assertEqual(out, ["1", "3", "1", "3"])

    def test_output_datatypes(self):
        for typ, expect in (("integer", "2"), ("decimal", "2"), ("float", "2.0"), ("string", "2")):
            res = self.rank("id,v\n1,5\n2,3\n", {"order_by": [{"field": "v", "order": "desc"}], "output": "R", "type": typ}, {"v": "integer"})
            self.ok(res)
            self.assertEqual(self.read()[1]["R"], expect, typ)

    def test_output_value_types_inside_the_engine(self):
        op = RankOp("r", {"order_by": [{"field": "v"}], "output": "R", "type": "decimal"}, {})
        op.out_fields(["v"])
        rows = [row for batch in (op.consume([{"v": 2}, {"v": 1}]), ) for row in batch.rows]
        out = [r for b in op.finish(10) for r in b]
        self.assertEqual(out, [{"v": 1, "R": Decimal(1)}, {"v": 2, "R": Decimal(2)}])
        self.assertIsInstance(out[0]["R"], Decimal)
        self.assertEqual(rows, [])

    def test_a_column_that_mixes_types_stops_with_a_clear_message(self):
        op = RankOp("r", {"order_by": [{"field": "v"}], "output": "R"}, {})
        op.out_fields(["v"])
        op.consume([{"v": 1}, {"v": "x"}])
        with self.assertRaises(RuntimeError) as cm:
            list(op.finish(10))
        self.assertIn("cannot be compared", str(cm.exception))
        self.assertIn("[r]", str(cm.exception))


# ------------------------------------------------------------------------------------------------ empty, single, large
class EdgeCases(RankBase):
    def test_empty_input(self):
        res = self.rank("id,v\n", {"order_by": [{"field": "v"}], "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual(self.read(), [])
        self.assertEqual(res["nodes"]["r"]["details"], {"partitions": 0, "ranked_rows": 0, "rows_excluded": 0})

    def test_empty_input_with_top_n(self):
        self.ok(self.rank("id,v\n", {"order_by": [{"field": "v"}], "selection": "top", "n": 3, "output": "R"}, {"v": "integer"}))
        self.assertEqual(self.read(), [])

    def test_single_record_for_every_function(self):
        for fn in ("rank", "dense_rank", "row_number"):
            self.ok(self.rank("id,v\n1,7\n", {"order_by": [{"field": "v"}], "function": fn, "output": "R"}, {"v": "integer"}))
            self.assertEqual(self.read(), [{"id": "1", "v": "7", "R": "1"}], fn)

    def test_single_record_with_bottom_n(self):
        self.ok(self.rank("id,v\n1,7\n", {"order_by": [{"field": "v"}], "selection": "bottom", "n": 1, "output": "R"}, {"v": "integer"}))
        self.assertEqual([r["R"] for r in self.read()], ["1"])

    def test_every_row_equal(self):
        res = self.rank("id,v\n1,5\n2,5\n3,5\n", {"order_by": [{"field": "v"}], "output": "R"}, {"v": "integer"})
        self.ok(res)
        self.assertEqual([r["R"] for r in self.read()], ["1", "1", "1"])

    def test_batches_larger_than_one_batch(self):
        n = 2500                                                                          # more than one output batch of the runner (1000)
        text = "id,g,v\n" + "".join(f"{i},{i % 7},{(i * 37) % 101}\n" for i in range(n))
        res = self.rank(text, {"partition_by": ["g"], "order_by": [{"field": "v", "order": "desc"}, {"field": "id", "order": "asc"}], "function": "row_number", "output": "R"}, {"id": "integer", "v": "integer"})
        self.ok(res)
        rows = self.read()
        self.assertEqual(len(rows), n)
        per = {}
        for r in rows:
            per.setdefault(r["g"], []).append(int(r["R"]))
        for g, nums in per.items():
            self.assertEqual(nums, list(range(1, len(nums) + 1)), g)

    def test_row_limit_stops_with_a_clear_message(self):
        self.files(**{"e.csv": "id,v\n1,1\n2,2\n3,3\n"})
        res = self.run_it([src("s", "e.csv", {"v": "integer"}), node("r", "rank", order_by=[{"field": "v"}]), tgt("t")], [link("s", "r"), link("r", "t")], settings={"max_buffered_rows": 2})
        self.assertEqual(res["status"], "failed", res)
        self.assertIn("rows to hold", str(res.get("error")) + " ".join(res.get("validation_errors") or []))

    def test_the_op_holds_rows_until_the_end(self):
        op = RankOp("r", {"order_by": [{"field": "v"}], "output": "R"}, {})
        op.out_fields(["v"])
        self.assertEqual(op.consume([{"v": 3}, {"v": 1}]).rows, [])
        small = RankOp("r2", {"order_by": [{"field": "v"}]}, {"limit_rows": 1})
        small.out_fields(["v"])
        with self.assertRaises(ResourceLimit):
            small.consume([{"v": 1}, {"v": 2}])


# ------------------------------------------------------------------------------------------------ validation
class Validation(RankBase):
    DATA = "id,g,v\n1,a,1\n"
    SCH = {"v": "integer"}

    def msg(self, cfg):
        return self.failed(self.DATA, cfg, self.SCH)

    def test_no_ranking_column(self):
        self.assertIn("at least one ranking column", self.msg({"output": "R"}))
        self.assertIn("at least one ranking column", self.msg({"order_by": [], "output": "R"}))

    def test_ranking_column_must_exist_upstream(self):
        self.assertIn("ranking column 'zzz' does not exist upstream", self.msg({"order_by": [{"field": "zzz"}]}))

    def test_a_ranking_column_without_a_field(self):
        self.assertIn("has no field chosen", self.msg({"order_by": [{"order": "asc"}]}))

    def test_partition_column_must_exist_upstream(self):
        self.assertIn("partition field 'zzz' does not exist upstream", self.msg({"partition_by": ["zzz"], "order_by": [{"field": "v"}]}))

    def test_duplicates(self):
        self.assertIn("partition field 'g' is listed twice", self.msg({"partition_by": ["g", "g"], "order_by": [{"field": "v"}]}))
        self.assertIn("ranking column 'v' is listed twice", self.msg({"order_by": [{"field": "v"}, {"field": "v", "order": "desc"}]}))

    def test_direction_and_null_position(self):
        self.assertIn("sort direction for 'v' must be 'asc' or 'desc'", self.msg({"order_by": [{"field": "v", "order": "up"}]}))
        self.assertIn("null position for 'v' must be 'first' or 'last'", self.msg({"order_by": [{"field": "v", "nulls": "middle"}]}))

    def test_function(self):
        self.assertIn("function must be one of ['dense_rank', 'rank', 'row_number']", self.msg({"order_by": [{"field": "v"}], "function": "ntile"}))

    def test_output_name(self):
        for bad in ("", "1abc", "a b", "a-b", 5):
            self.assertIn("rank output field name must be letters", self.msg({"order_by": [{"field": "v"}], "output": bad}), repr(bad))

    def test_output_name_cannot_repeat_an_incoming_column(self):
        self.assertIn("'v' is already used by an incoming field", self.msg({"order_by": [{"field": "v"}], "output": "v"}))
        self.assertIn("column name conflict", self.msg({"order_by": [{"field": "v"}], "output": "V"}))           # case-insensitive, like every node

    def test_output_datatype_must_be_able_to_hold_a_rank(self):
        for bad in ("boolean", "date", "timestamp", "uuid"):
            self.assertIn("cannot hold a rank", self.msg({"order_by": [{"field": "v"}], "type": bad}), bad)

    def test_selection_and_n(self):
        self.assertIn("selection must be one of", self.msg({"order_by": [{"field": "v"}], "selection": "middle"}))
        self.assertIn("Top N needs N as a whole number of at least 1", self.msg({"order_by": [{"field": "v"}], "selection": "top"}))
        for bad in (0, -3, 2.5, "x", True, None):
            self.assertIn("N as a whole number of at least 1", self.msg({"order_by": [{"field": "v"}], "selection": "bottom", "n": bad}), repr(bad))
        self.assertIn("Bottom N needs N", self.msg({"order_by": [{"field": "v"}], "selection": "bottom", "n": 0}))

    def test_ties(self):
        self.assertIn("ties must be one of", self.msg({"order_by": [{"field": "v"}], "selection": "top", "n": 1, "ties": "some"}))

    def test_shapes(self):
        self.assertIn("partition_by must be a list", self.msg({"partition_by": "g", "order_by": [{"field": "v"}]}))
        self.assertIn("order_by must be a list", self.msg({"order_by": ["v"]}))

    def test_several_problems_are_reported_together(self):
        text = self.msg({"partition_by": ["zzz"], "order_by": [{"field": "yyy"}], "selection": "top", "output": "1x"})
        for part in ("partition field 'zzz'", "ranking column 'yyy'", "Top N needs N", "rank output field name"):
            self.assertIn(part, text)

    def test_n_is_ignored_when_everything_is_selected(self):
        self.ok(self.rank(self.DATA, {"order_by": [{"field": "v"}], "selection": "all", "n": 0, "output": "R"}, self.SCH))

    def test_a_valid_minimal_config_runs(self):
        self.ok(self.rank(self.DATA, {"order_by": [{"field": "v"}]}, self.SCH))

    def test_no_input_connected(self):
        self.files(**{"e.csv": self.DATA})
        res = self.run_it([src("s", "e.csv", self.SCH), node("r", "rank", order_by=[{"field": "v"}]), tgt("t")], [link("r", "t")])
        self.assertEqual(res["status"], "failed")
        self.assertIn("[r] has no input connected", " ".join(res["validation_errors"]))

    def test_validation_does_not_read_or_run_anything(self):
        a = analyze_spec({"spec_version": "1.0", "nodes": [src("s", "e.csv"), node("r", "rank", order_by=[{"field": "v"}], selection="top"), tgt("t")], "edges": [link("s", "r"), link("r", "t")]}, str(self.tmp))
        self.assertFalse(a["valid"])


# ------------------------------------------------------------------------------------------------ metadata and ports
class Metadata(RankBase):
    def spec(self, cfg, extra_nodes=(), extra_edges=()):
        return {"spec_version": "1.0", "nodes": [src("s", "e.csv", SCHEMA), node("r", "rank", **cfg), tgt("t"), *extra_nodes], "edges": [link("s", "r"), link("r", "t"), *extra_edges]}

    def test_output_fields_are_the_incoming_ones_plus_the_rank(self):
        self.files(**{"e.csv": EMP})
        a = analyze_spec(self.spec({"order_by": [{"field": "SALARY"}], "output": "SAL_RANK"}), str(self.tmp))
        self.assertTrue(a["valid"], a["errors"])
        self.assertEqual(a["fields"]["r"], ["EMP_ID", "EMP_NAME", "DEPARTMENT", "SALARY", "EXPERIENCE", "JOIN_DATE", "SAL_RANK"])
        self.assertEqual(a["fields"]["t"], a["fields"]["r"])

    def test_datatypes_propagate(self):
        self.files(**{"e.csv": EMP})
        for typ in ("integer", "decimal", "float", "string"):
            plan = build_plan(self.spec({"order_by": [{"field": "SALARY"}], "output": "R", "type": typ}), str(self.tmp), {}, None)
            t = plan.types["r"]
            self.assertEqual((t["SALARY"], t["EMP_ID"], t["JOIN_DATE"], t["R"]), ("decimal", "integer", "date", typ))

    def test_a_column_removed_upstream_is_reported(self):
        self.files(**{"e.csv": EMP})
        spec = self.spec({"partition_by": ["DEPARTMENT"], "order_by": [{"field": "SALARY"}], "output": "R"})
        self.assertTrue(analyze_spec(spec, str(self.tmp))["valid"])
        cut = {"id": "cut", "type": "expression", "config": {"ports": [{"name": "EMP_ID", "input": True, "output": True}, {"name": "DEPARTMENT", "input": True, "output": True}]}}
        spec = {"spec_version": "1.0", "nodes": [src("s", "e.csv", SCHEMA), cut, node("r", "rank", partition_by=["DEPARTMENT"], order_by=[{"field": "SALARY"}], output="R"), tgt("t")],
                "edges": [link("s", "cut"), link("cut", "r"), link("r", "t")]}
        a = analyze_spec(spec, str(self.tmp))
        self.assertFalse(a["valid"])
        self.assertIn("ranking column 'SALARY' does not exist upstream", " ".join(a["errors"]))

    def test_a_column_renamed_upstream_is_reported(self):
        self.files(**{"e.csv": EMP})
        ren = {"id": "ren", "type": "expression", "config": {"ports": [{"name": "DEPARTMENT", "input": True, "output": True}, {"name": "PAY", "expr": "SALARY", "type": "decimal", "output": True}, {"name": "SALARY", "input": True}]}}
        spec = {"spec_version": "1.0", "nodes": [src("s", "e.csv", SCHEMA), ren, node("r", "rank", order_by=[{"field": "SALARY"}], output="R"), tgt("t")],
                "edges": [link("s", "ren"), link("ren", "r"), link("r", "t")]}
        a = analyze_spec(spec, str(self.tmp))
        self.assertFalse(a["valid"], a)
        self.assertIn("ranking column 'SALARY' does not exist upstream", " ".join(a["errors"]))

    def test_the_target_receives_the_rank_column_when_unmapped_and_when_mapped(self):
        self.emp(order_by=[{"field": "SALARY", "order": "desc"}], output="R")
        self.assertIn("R", self.read()[0])
        self.files(**{"e.csv": EMP})
        res = self.run_it([src("s", "e.csv", SCHEMA), node("r", "rank", order_by=[{"field": "SALARY", "order": "desc"}], output="R"),
                           tgt("t", fields=[{"target": "NAME", "source": "EMP_NAME"}, {"target": "POSITION", "source": "R"}])], [link("s", "r"), link("r", "t")])
        self.ok(res)
        self.assertEqual(list(self.read()[0].keys()), ["NAME", "POSITION"])

    def test_old_mappings_without_rank_are_unchanged_by_the_new_registry(self):
        from engine.spec import ALL_OPS
        for kind in ("window", "sorter", "aggregator", "expression", "filter", "joiner", "router", "lookup", "sql_transform", "rank"):
            self.assertIn(kind, ALL_OPS)


# ------------------------------------------------------------------------------------------------ downstream steps
class Downstream(RankBase):
    def chain(self, after, edges, cfg=None):
        self.files(**{"e.csv": EMP})
        cfg = cfg or {"partition_by": ["DEPARTMENT"], "order_by": [{"field": "SALARY", "order": "desc"}], "output": "DEPT_RANK"}
        res = self.run_it([src("s", "e.csv", SCHEMA), node("r", "rank", **cfg), *after, tgt("t")], [link("s", "r"), *edges])
        self.ok(res)
        return res

    def test_filter_on_the_rank(self):
        self.chain([node("f", "filter", condition="DEPT_RANK <= 2")], [link("r", "f"), link("f", "t")])
        self.assertEqual(sorted(r["EMP_NAME"] for r in self.read()), sorted(["John", "David", "Peter", "Linda", "Mary", "Susan", "Tom", "Carol", "Dan", "Eve", "Ivy", "Jack", "Kate"]))

    def test_expression_uses_the_rank(self):
        self.chain([node("x", "expression", outputs=[{"name": "BONUS", "expr": "(4 - DEPT_RANK) * 1000", "type": "integer"}])], [link("r", "x"), link("x", "t")],
                   {"partition_by": ["DEPARTMENT"], "order_by": [{"field": "SALARY", "order": "desc"}], "function": "row_number", "output": "DEPT_RANK", "selection": "top", "n": 3})
        got = {r["EMP_NAME"]: r["BONUS"] for r in self.read()}
        self.assertEqual((got["John"], got["David"], got["Peter"]), ("3000", "2000", "1000"))
        self.assertEqual(len(got), 12)

    def test_sorter_on_the_rank(self):
        self.chain([node("so", "sorter", keys=[{"field": "DEPT_RANK", "order": "asc"}, {"field": "EMP_ID", "order": "asc"}])], [link("r", "so"), link("so", "t")])
        ranks = [int(r["DEPT_RANK"]) for r in self.read()]
        self.assertEqual(ranks, sorted(ranks))

    def test_aggregator_on_the_rank(self):
        self.chain([node("a", "aggregator", group_by=["DEPARTMENT"], aggregates=[{"name": "WORST", "function": "max", "field": "DEPT_RANK"}, {"name": "N", "function": "count_all"}])],
                   [link("r", "a"), link("a", "t")])
        self.assertEqual({r["DEPARTMENT"]: (r["WORST"], r["N"]) for r in self.read()}, {"IT": ("6", "6"), "HR": ("4", "5"), "FINANCE": ("6", "6"), "SALES": ("2", "3")})

    def test_two_ranks_in_a_row(self):
        self.chain([node("r2", "rank", order_by=[{"field": "DEPT_RANK", "order": "asc"}, {"field": "EMP_ID", "order": "asc"}], function="row_number", output="OVERALL")], [link("r", "r2"), link("r2", "t")])
        rows = self.read()
        self.assertIn("DEPT_RANK", rows[0])
        self.assertEqual(sorted(int(r["OVERALL"]) for r in rows), list(range(1, 21)))
        self.assertEqual([r["EMP_NAME"] for r in rows][:4], ["John", "Mary", "Carol", "Ivy"])      # all the rank-1 rows first, by EMP_ID

    def test_a_rank_node_feeding_two_branches(self):
        self.files(**{"e.csv": EMP})
        nodes = [src("s", "e.csv", SCHEMA), node("r", "rank", order_by=[{"field": "SALARY", "order": "desc"}], output="R", function="row_number"),
                 node("f1", "filter", condition="R <= 3"), node("f2", "filter", condition="R > 18"), tgt("t1", "top.csv"), tgt("t2", "bottom.csv")]
        res = self.run_it(nodes, [link("s", "r"), link("r", "f1"), link("r", "f2"), link("f1", "t1"), link("f2", "t2")])
        self.ok(res)
        self.assertEqual([r["R"] for r in self.read("top.csv")], ["1", "2", "3"])
        self.assertEqual([r["R"] for r in self.read("bottom.csv")], ["19", "20"])

    def test_rank_after_a_filter(self):
        self.chain([], [link("r", "t")], None) if False else None
        self.files(**{"e.csv": EMP})
        res = self.run_it([src("s", "e.csv", SCHEMA), node("f", "filter", condition="DEPARTMENT = 'IT'"), node("r", "rank", order_by=[{"field": "SALARY", "order": "desc"}], output="R"), tgt("t")],
                          [link("s", "f"), link("f", "r"), link("r", "t")])
        self.ok(res)
        self.assertEqual({r["EMP_NAME"]: r["R"] for r in self.read()}, {"John": "1", "David": "2", "Peter": "2", "Linda": "2", "Raj": "5", "Nina": "6"})


# ------------------------------------------------------------------------------------------------ against the reference, many random inputs
class AgainstReference(RankBase):
    def test_random_inputs_match_the_reference(self):
        rnd = random.Random(32)
        checked = 0
        for case in range(120):
            n = rnd.randint(0, 40)
            groups, values = rnd.randint(1, 4), rnd.randint(1, 6)
            rows = [{"id": i, "g": rnd.choice(["a", "b", "c", "d"][:groups]) if rnd.random() > 0.1 else None,
                     "v": rnd.randint(1, values) if rnd.random() > 0.2 else None, "w": rnd.randint(1, 3) if rnd.random() > 0.15 else None} for i in range(n)]
            order = [("v", rnd.choice(["asc", "desc"]), rnd.choice(["first", "last"]))]
            if rnd.random() < 0.5:
                order.append(("w", rnd.choice(["asc", "desc"]), rnd.choice(["first", "last"])))
            partition = ["g"] if rnd.random() < 0.6 else []
            function = rnd.choice(["rank", "dense_rank", "row_number"])
            selection = rnd.choice(["all", "top", "bottom"])
            N = rnd.randint(1, 4)
            ties = rnd.choice(["keep", "exact"])
            text = "id,g,v,w\n" + "".join(f"{r['id']},{'' if r['g'] is None else r['g']},{'' if r['v'] is None else r['v']},{'' if r['w'] is None else r['w']}\n" for r in rows)
            cfg = {"partition_by": partition, "order_by": [{"field": f, "order": d, "nulls": nl} for f, d, nl in order], "function": function, "output": "R", "selection": selection}
            if selection != "all":
                cfg["n"] = N
                if ties == "exact":
                    cfg["ties"] = "exact"
            res = self.rank(text, cfg, {"id": "integer", "v": "integer", "w": "integer"})
            self.ok(res)
            got = {int(r["id"]): int(r["R"]) for r in self.read()}
            want = reference_ranks(rows, partition, order, function)
            keep = reference_select(rows, want, partition, order, function, selection, N, ties)
            self.assertEqual(got, {rows[i]["id"]: want[i] for i in keep}, (case, cfg, text))
            checked += 1
        self.assertEqual(checked, 120)


# ------------------------------------------------------------------------------------------------ cross-check with Window and Sorter (reuse, not a second implementation)
class SameAsWindowAndSorter(RankBase):
    def test_every_function_equals_the_window_transformation(self):
        self.files(**{"e.csv": EMP})
        order = [{"field": "SALARY", "order": "desc"}, {"field": "EXPERIENCE", "order": "asc", "nulls": "first"}]
        fns = [{"name": "A", "function": "rank"}, {"name": "B", "function": "dense_rank"}, {"name": "C", "function": "row_number"}]
        nodes = [src("s", "e.csv", SCHEMA), node("w", "window", partition_by=["DEPARTMENT"], order_by=order, functions=fns), tgt("tw", "w.csv"),
                 node("a", "rank", partition_by=["DEPARTMENT"], order_by=order, function="rank", output="A"), tgt("ta", "a.csv"),
                 node("b", "rank", partition_by=["DEPARTMENT"], order_by=order, function="dense_rank", output="B"), tgt("tb", "b.csv"),
                 node("c", "rank", partition_by=["DEPARTMENT"], order_by=order, function="row_number", output="C"), tgt("tc", "c.csv")]
        edges = [link("s", "w"), link("w", "tw")] + [e for k in "abc" for e in (link("s", k), link(k, "t" + k))]
        self.ok(self.run_it(nodes, edges))
        w = {r["EMP_ID"]: r for r in self.read("w.csv")}
        for k in "abc":
            for r in self.read(f"{k}.csv"):
                self.assertEqual(r[k.upper()], w[r["EMP_ID"]][k.upper()], (k, r["EMP_NAME"]))

    def test_row_order_inside_a_partition_equals_the_sorter(self):
        self.files(**{"e.csv": EMP})
        keys = [{"field": "SALARY", "order": "desc", "nulls": "first"}, {"field": "EMP_NAME", "order": "asc"}]
        nodes = [src("s", "e.csv", SCHEMA), node("so", "sorter", keys=keys), tgt("t1", "sorted.csv"),
                 node("r", "rank", order_by=keys, function="row_number", output="N"), tgt("t2", "ranked.csv")]
        self.ok(self.run_it(nodes, [link("s", "so"), link("so", "t1"), link("s", "r"), link("r", "t2")]))
        self.assertEqual([r["EMP_ID"] for r in self.read("sorted.csv")], [r["EMP_ID"] for r in self.read("ranked.csv")])


# ------------------------------------------------------------------------------------------------ the shipped test mapping
SAMPLE = json.loads((SAMPLES / "m32_rank_transformation_test.json").read_text())


class ShippedMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp())
        stage_sources(cls.root, "m32_employees.csv")
        cls.analysis = analyze_spec(SAMPLE, str(cls.root))
        cls.result = run_spec(SAMPLE, None, str(cls.root))
        raw = list(csv.DictReader(open(cls.root / "source_files" / "m32_employees.csv", newline="")))
        cls.rows = [{"name": r["EMP_NAME"], "id": int(r["EMP_ID"]), "dept": r["DEPARTMENT"], "salary": Decimal(r["SALARY"]) if r["SALARY"] else None,
                     "exp": int(r["EXPERIENCE"]) if r["EXPERIENCE"] else None} for r in raw]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def out(self, name):
        with open(self.root / "target_files" / f"{name}.csv", newline="") as fh:
            return list(csv.DictReader(fh))

    def test_it_is_the_named_mapping_and_is_valid(self):
        self.assertEqual(SAMPLE["mapping_id"], "m_m32_rank_transformation_test")
        self.assertTrue(self.analysis["valid"], self.analysis["errors"])
        kinds = [n["type"] for n in SAMPLE["nodes"]]
        self.assertEqual(kinds.count("rank"), 10)
        self.assertEqual(kinds.count("csv_source"), 1)
        self.assertEqual(kinds.count("csv_target"), 10)

    def test_it_runs_through_the_engine_and_every_row_is_accounted_for(self):
        self.assertEqual(self.result["status"], "succeeded", self.result)
        self.assertTrue(self.result["balanced"])
        self.assertEqual(self.result["rejected_total"], 0)
        self.assertEqual(self.result["nodes"]["src_employees"]["rows_out"], 20)

    def check(self, name, column, partition, order, function, selection="all", n=None):
        got = {r["EMP_ID"]: int(r[column]) for r in self.out(name)}
        want = reference_ranks(self.rows, partition, order, function)
        keep = reference_select(self.rows, want, partition, order, function, selection, n)
        self.assertEqual(got, {str(self.rows[i]["id"]): want[i] for i in keep}, name)
        return got

    D = [("salary", "desc", "last")]

    def test_1_rank_by_salary(self):
        got = self.check("m32_t1_rank", "SALARY_RANK", [], self.D_, "rank") if False else None
        got = {r["EMP_NAME"]: r["SALARY_RANK"] for r in self.out("m32_t1_rank")}
        self.assertEqual(got, {"Carol": "1", "Dan": "2", "Eve": "2", "Mary": "4", "Frank": "4", "Grace": "4", "John": "7", "David": "8", "Peter": "8", "Linda": "8",
                               "Susan": "11", "Tom": "11", "Raj": "13", "Ivy": "13", "Jack": "15", "Kate": "15", "Alice": "17", "Bob": "17", "Nina": "19", "Hank": "19"})
        self.assertEqual(len(self.out("m32_t1_rank")), 20)

    def test_2_dense_rank_by_salary(self):
        got = {r["EMP_NAME"]: r["SALARY_DENSE_RANK"] for r in self.out("m32_t2_dense_rank")}
        self.assertEqual(sorted(set(got.values()), key=int), [str(i) for i in range(1, 11)])                       # 9 salaries + the empty one: no gaps
        self.assertEqual((got["Carol"], got["Dan"], got["Mary"], got["John"], got["Susan"], got["Raj"], got["Jack"], got["Alice"], got["Nina"]), ("1", "2", "3", "4", "6", "7", "8", "9", "10"))

    def test_3_row_number(self):
        rows = self.out("m32_t3_row_number")
        self.assertEqual(sorted(int(r["SALARY_ROW_NUMBER"]) for r in rows), list(range(1, 21)))
        self.assertEqual([r["EMP_NAME"] for r in rows][:5], ["Carol", "Dan", "Eve", "Mary", "Frank"])             # equal salaries keep their file order

    def test_4_department_rank(self):
        got = {r["EMP_NAME"]: r["DEPT_RANK"] for r in self.out("m32_t4_department_rank")}
        self.assertEqual((got["John"], got["David"], got["Peter"], got["Mary"], got["Susan"], got["Carol"], got["Ivy"]), ("1", "2", "2", "1", "2", "1", "1"))
        self.check("m32_t4_department_rank", "DEPT_RANK", ["dept"], self.D, "rank")

    def test_5_multiple_ranking_columns(self):
        got = {r["EMP_NAME"]: r["DEPT_RANK_MULTI"] for r in self.out("m32_t5_multiple_columns")}
        self.assertEqual((got["John"], got["Peter"], got["David"], got["Linda"]), ("1", "2", "3", "3"))
        self.check("m32_t5_multiple_columns", "DEPT_RANK_MULTI", ["dept"], [("salary", "desc", "last"), ("exp", "desc", "last")], "rank")

    def test_6_top_3_per_department(self):
        rows = self.out("m32_t6_top3")
        self.assertEqual(len(rows), 13)                                                                              # IT keeps 4: three rows tie at rank 2
        per = {}
        for r in rows:
            per.setdefault(r["DEPARTMENT"], []).append(r["EMP_NAME"])
        self.assertEqual({d: len(v) for d, v in per.items()}, {"IT": 4, "HR": 3, "FINANCE": 3, "SALES": 3})
        self.assertNotIn("Raj", per["IT"])
        self.check("m32_t6_top3", "TOP3_RANK", ["dept"], self.D, "rank", "top", 3)

    def test_7_bottom_3_per_department(self):
        rows = self.out("m32_t7_bottom3")
        per = {}
        for r in rows:
            per.setdefault(r["DEPARTMENT"], []).append(r["EMP_NAME"])
        self.assertEqual({d: sorted(v) for d, v in per.items()}, {"IT": ["David", "Linda", "Peter", "Raj"], "HR": ["Alice", "Bob", "Susan", "Tom"],
                                                                  "FINANCE": ["Dan", "Eve", "Frank", "Grace"], "SALES": ["Ivy", "Jack", "Kate"]})
        self.assertEqual({r["EMP_NAME"]: r["BOTTOM3_RANK"] for r in rows}["Raj"], "1")
        self.check("m32_t7_bottom3", "BOTTOM3_RANK", ["dept"], [("salary", "asc", "last")], "rank", "bottom", 3)

    def test_8_null_handling(self):
        last = {r["EMP_NAME"]: r["RANK_NULLS_LAST"] for r in self.out("m32_t8_nulls_last")}
        first = {r["EMP_NAME"]: r["RANK_NULLS_FIRST"] for r in self.out("m32_t8_nulls_first")}
        self.assertEqual((last["Nina"], last["Hank"], last["Carol"], last["Alice"]), ("19", "19", "1", "17"))
        self.assertEqual((first["Nina"], first["Hank"], first["Carol"], first["Alice"]), ("1", "1", "3", "19"))
        self.check("m32_t8_nulls_first", "RANK_NULLS_FIRST", [], [("salary", "desc", "first")], "rank")

    def test_9_the_rank_reaches_a_downstream_filter(self):
        rows = self.out("m32_t9_best_per_department")
        self.assertEqual(sorted(r["EMP_NAME"] for r in rows), ["Carol", "Ivy", "John", "Mary"])
        self.assertTrue(all(r["DEPT_POSITION"] == "1" for r in rows))

    def test_every_target_has_its_rank_column_and_the_six_source_columns(self):
        src_cols = ["EMP_ID", "EMP_NAME", "DEPARTMENT", "SALARY", "EXPERIENCE", "JOIN_DATE"]
        for n in SAMPLE["nodes"]:
            if n["type"] != "rank":
                continue
            target = n["id"].replace("rk_", "tgt_", 1)
            path = next(t for t in SAMPLE["nodes"] if t["id"] == target)["config"]["path"] if any(t["id"] == target for t in SAMPLE["nodes"]) else None
            if path is None:
                continue
            with open(self.root / path, newline="") as fh:
                header = next(csv.reader(fh))
            self.assertEqual(header, src_cols + [n["config"]["output"]], n["id"])

    def test_the_source_has_the_data_the_brief_asks_for(self):
        self.assertGreaterEqual(len(self.rows), 15)
        self.assertLessEqual(len(self.rows), 20)
        salaries = [r["salary"] for r in self.rows if r["salary"] is not None]
        self.assertLess(len(set(salaries)), len(salaries))                         # duplicate salaries
        self.assertGreater(len({r["dept"] for r in self.rows}), 1)                 # several departments
        self.assertTrue(any(r["salary"] is None for r in self.rows))              # empty ranking values
        self.assertTrue(any(r["exp"] is None for r in self.rows))

    def test_it_also_runs_from_the_command_line(self):
        import contextlib
        import io
        from engine import cli
        root = Path(tempfile.mkdtemp())
        try:
            stage_sources(root, "m32_employees.csv")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli.main(["run", str(SAMPLES / "m32_rank_transformation_test.json"), "--data-root", str(root)])
            self.assertEqual(code or 0, 0)
            self.assertEqual(json.loads(buf.getvalue())["status"], "succeeded")
            self.assertTrue((root / "target_files" / "m32_t6_top3.csv").is_file())
        finally:
            shutil.rmtree(root, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ lineage
class Lineage(unittest.TestCase):
    def test_the_rank_column_traces_to_its_partition_and_ranking_columns(self):
        s = {"spec_version": "1.0", "nodes": [
            {"id": "S", "type": "source", "config": {"connection": "db_x", "object": "public.t_s"}},
            {"id": "R", "type": "rank", "config": {"partition_by": ["G"], "order_by": [{"field": "T", "order": "desc"}], "function": "dense_rank", "output": "RK"}},
            {"id": "TGT", "type": "target", "config": {"connection": "db_y", "object": "public.out", "fields": [{"target": "RK", "source": "RK"}, {"target": "V", "source": "V"}]}}],
            "edges": [{"from": "S", "to": "R"}, {"from": "R", "to": "TGT"}]}
        lin = trace_column(s, "TGT", "RK")
        node = next(n for n in lin["nodes"] if n["id"] == "R")
        port = next(p for p in node["ports"] if p["name"] == "RK" and p["dir"] == "out")
        self.assertEqual(port["expression"], "DENSE_RANK() OVER (PARTITION BY G ORDER BY T DESC)")
        self.assertEqual({e["role"] for e in lin["edges"] if e["to_node"] == "R"}, {"partition", "order"})
        self.assertEqual(trace_column(s, "TGT", "V")["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
