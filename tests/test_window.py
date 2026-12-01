"""The Window transformation, tested end to end through the engine with small CSV files."""
from decimal import Decimal

from tests.m12_util import Base, link, node, src, tgt

EMP = ("id,dept,name,salary\n"
       "1,A,Ann,100\n2,A,Bob,200\n3,A,Cy,200\n4,A,Dee,300\n"
       "5,B,Ed,50\n6,B,Flo,\n7,B,Gus,70\n"
       "8,,Hal,10\n")
TYPES = {"id": "integer", "salary": "decimal"}


class WindowBase(Base):
    def window(self, functions, partition=("dept",), order=(("salary", "asc"),), **extra):
        self.files(**{"e.csv": EMP})
        cfg = {"functions": functions, "partition_by": list(partition), "order_by": [{"field": f, "order": o} for f, o in order], **extra}
        res = self.run_it([src("s", "e.csv", TYPES), node("w", "window", **cfg), tgt("t")], [link("s", "w"), link("w", "t")])
        return res

    def column(self, name):
        return {r["name"]: r[name] for r in self.read()}

    def errors(self, functions, **kw):
        res = self.window(functions, **kw)
        self.assertEqual(res["status"], "failed", res)
        return " | ".join(res["validation_errors"])


class RankingFunctions(WindowBase):
    def test_row_number_restarts_in_every_partition(self):
        self.ok(self.window([{"name": "rn", "function": "row_number"}]))
        rn = self.column("rn")
        self.assertEqual([rn[n] for n in ("Ann", "Bob", "Cy", "Dee")], ["1", "2", "3", "4"])
        self.assertEqual((rn["Ed"], rn["Gus"], rn["Flo"]), ("1", "2", "3"))
        self.assertEqual(rn["Hal"], "1")                                          # a partition of its own: the empty department

    def test_order_inside_partition_nulls_last_by_default(self):
        self.ok(self.window([{"name": "rn", "function": "row_number"}]))
        rn = self.column("rn")
        self.assertEqual((rn["Ed"], rn["Gus"], rn["Flo"]), ("1", "2", "3"))     # B: 50, 70, empty last

    def test_row_number_needs_no_order_by(self):
        self.ok(self.window([{"name": "rn", "function": "row_number"}], order=()))
        self.assertEqual(sorted(self.column("rn")[n] for n in ("Ann", "Bob", "Cy", "Dee")), ["1", "2", "3", "4"])

    def test_nulls_first_and_descending(self):
        self.files(**{"e.csv": EMP})
        res = self.run_it([src("s", "e.csv", TYPES), node("w", "window", partition_by=["dept"], order_by=[{"field": "salary", "order": "desc", "nulls": "first"}],
                                                          functions=[{"name": "rn", "function": "row_number"}]), tgt("t")], [link("s", "w"), link("w", "t")])
        self.ok(res)
        rn = self.column("rn")
        self.assertEqual((rn["Flo"], rn["Gus"], rn["Ed"]), ("1", "2", "3"))
        self.assertEqual((rn["Dee"], rn["Bob"], rn["Cy"], rn["Ann"]), ("1", "2", "3", "4"))   # ties (Bob, Cy) keep their arrival order

    def test_rank_leaves_gaps_and_dense_rank_does_not(self):
        self.ok(self.window([{"name": "rk", "function": "rank"}, {"name": "dr", "function": "dense_rank"}], order=[("salary", "desc")]))
        rk, dr = self.column("rk"), self.column("dr")
        self.assertEqual([rk[n] for n in ("Dee", "Bob", "Cy", "Ann")], ["1", "2", "2", "4"])
        self.assertEqual([dr[n] for n in ("Dee", "Bob", "Cy", "Ann")], ["1", "2", "2", "3"])

    def test_empty_values_are_ties_with_each_other(self):
        self.files(**{"e.csv": "id,g,v\n1,x,\n2,x,\n3,x,5\n"})
        res = self.run_it([src("s", "e.csv", {"id": "integer", "v": "integer"}), node("w", "window", partition_by=["g"], order_by=[{"field": "v"}],
                                                                                    functions=[{"name": "rk", "function": "rank"}]), tgt("t")], [link("s", "w"), link("w", "t")])
        self.ok(res)
        self.assertEqual([(r["id"], r["rk"]) for r in self.read()], [("3", "1"), ("1", "2"), ("2", "2")])   # 5 first, then the two empty values tied

    def test_no_partition_means_one_partition(self):
        self.ok(self.window([{"name": "rn", "function": "row_number"}], partition=[]))
        self.assertEqual(sorted(int(v) for v in self.column("rn").values()), list(range(1, 9)))

    def test_rows_leave_grouped_by_partition_in_order(self):
        res = self.window([{"name": "rn", "function": "row_number"}], order=[("salary", "desc")])
        self.ok(res)
        self.assertEqual([r["name"] for r in self.read()], ["Dee", "Bob", "Cy", "Ann", "Gus", "Ed", "Flo", "Hal"])
        self.assertEqual(res["nodes"]["w"]["details"], {"partitions": 3, "windowed_rows": 8})


class NavigationFunctions(WindowBase):
    def test_lag_and_lead_with_offset_and_default(self):
        self.ok(self.window([{"name": "prev", "function": "lag", "field": "name"},
                             {"name": "prev2", "function": "lag", "field": "name", "offset": 2, "default": "none"},
                             {"name": "nxt", "function": "lead", "field": "name", "default": "end"}]))
        prev, prev2, nxt = self.column("prev"), self.column("prev2"), self.column("nxt")
        self.assertEqual((prev["Ann"], prev["Bob"], prev["Cy"], prev["Dee"]), ("", "Ann", "Bob", "Cy"))
        self.assertEqual((prev2["Ann"], prev2["Bob"], prev2["Cy"], prev2["Dee"]), ("none", "none", "Ann", "Bob"))
        self.assertEqual((nxt["Ann"], nxt["Dee"]), ("Bob", "end"))
        self.assertEqual((prev["Hal"], nxt["Hal"]), ("", "end"))                 # the partition of one row

    def test_lag_never_reaches_into_another_partition(self):
        self.ok(self.window([{"name": "prev", "function": "lag", "field": "name"}]))
        self.assertEqual(self.column("prev")["Ed"], "")                           # first of B, not Dee of A

    def test_numeric_default_stays_a_number(self):
        self.ok(self.window([{"name": "prev", "function": "lag", "field": "salary", "default": 0}, {"name": "d2", "function": "lag", "field": "salary", "default": 1.5}]))
        self.assertEqual(self.column("prev")["Ann"], "0")
        self.assertEqual(self.column("d2")["Ann"], "1.5")

    def test_first_and_last_value_cover_the_whole_partition(self):
        self.ok(self.window([{"name": "lo", "function": "first_value", "field": "name"}, {"name": "hi", "function": "last_value", "field": "name"}]))
        lo, hi = self.column("lo"), self.column("hi")
        self.assertEqual({lo[n] for n in ("Ann", "Bob", "Cy", "Dee")}, {"Ann"})
        self.assertEqual({hi[n] for n in ("Ann", "Bob", "Cy", "Dee")}, {"Dee"})   # the last of the partition, for every row
        self.assertEqual((lo["Ed"], hi["Ed"]), ("Ed", "Flo"))


class AccumulatingFunctions(WindowBase):
    def test_running_sum_restarts_per_partition_and_skips_empty(self):
        self.ok(self.window([{"name": "rs", "function": "running_sum", "field": "salary"}]))
        rs = self.column("rs")
        self.assertEqual([rs[n] for n in ("Ann", "Bob", "Cy", "Dee")], ["100", "300", "500", "800"])
        self.assertEqual((rs["Ed"], rs["Gus"], rs["Flo"]), ("50", "120", "120"))   # the empty salary adds nothing
        self.assertEqual(rs["Hal"], "10")

    def test_running_sum_of_only_empty_values_is_empty(self):
        self.files(**{"e.csv": "g,v\nx,\nx,\n"})
        res = self.run_it([src("s", "e.csv", {"v": "integer"}), node("w", "window", partition_by=["g"], order_by=[{"field": "g"}], functions=[{"name": "rs", "function": "running_sum", "field": "v"}]), tgt("t")],
                          [link("s", "w"), link("w", "t")])
        self.ok(res)
        self.assertEqual([r["rs"] for r in self.read()], ["", ""])

    def test_running_sum_is_exact_for_decimals(self):
        self.files(**{"e.csv": "g,v\nx,0.1\nx,0.2\nx,0.3\n"})
        res = self.run_it([src("s", "e.csv", {"v": "decimal"}), node("w", "window", partition_by=["g"], order_by=[{"field": "v"}], functions=[{"name": "rs", "function": "running_sum", "field": "v"}]), tgt("t")],
                          [link("s", "w"), link("w", "t")])
        self.ok(res)
        self.assertEqual([r["rs"] for r in self.read()], ["0.1", "0.3", "0.6"])

    def test_moving_average_over_preceding_and_following(self):
        self.ok(self.window([{"name": "m2", "function": "moving_avg", "field": "salary", "preceding": 1},
                             {"name": "mc", "function": "moving_avg", "field": "salary", "preceding": 1, "following": 1}]))
        m2, mc = self.column("m2"), self.column("mc")
        self.assertEqual([Decimal(m2[n]) for n in ("Ann", "Bob", "Cy", "Dee")], [Decimal(100), Decimal(150), Decimal(200), Decimal(250)])
        self.assertEqual([Decimal(mc[n]) for n in ("Ann", "Bob", "Cy", "Dee")], [Decimal(150), Decimal("166.6666666666666666666666667"), Decimal("233.3333333333333333333333333"), Decimal(250)])

    def test_moving_average_ignores_empty_values_and_can_be_empty(self):
        self.ok(self.window([{"name": "m", "function": "moving_avg", "field": "salary", "preceding": 1}]))
        m = self.column("m")
        self.assertEqual((m["Ed"], m["Gus"], m["Flo"]), ("50", "60", "70"))         # Flo's own value is empty: Gus counts alone
        self.files(**{"e.csv": "g,v\nx,\n"})
        res = self.run_it([src("s", "e.csv", {"v": "integer"}), node("w", "window", partition_by=["g"], order_by=[{"field": "g"}], functions=[{"name": "m", "function": "moving_avg", "field": "v", "preceding": 2}]), tgt("t")],
                          [link("s", "w"), link("w", "t")])
        self.ok(res)
        self.assertEqual(self.read()[0]["m"], "")

    def test_moving_average_of_floats(self):
        self.files(**{"e.csv": "g,v\nx,0.1\nx,0.2\nx,0.4\n"})
        res = self.run_it([src("s", "e.csv", {"v": "float"}), node("w", "window", partition_by=["g"], order_by=[{"field": "v"}], functions=[{"name": "m", "function": "moving_avg", "field": "v", "preceding": 2}]), tgt("t")],
                          [link("s", "w"), link("w", "t")])
        self.ok(res)
        got = [float(r["m"]) for r in self.read()]
        for a, b in zip(got, [0.1, 0.15, (0.1 + 0.2 + 0.4) / 3]):
            self.assertAlmostEqual(a, b)

    def test_a_field_that_is_all_text_cannot_be_summed(self):
        self.files(**{"e.csv": "g,v\nx,1\nx,abc\nx,3\n"})
        res = self.run_it([src("s", "e.csv"), node("w", "window", partition_by=["g"], order_by=[{"field": "g"}], functions=[{"name": "rs", "function": "running_sum", "field": "v"}]), tgt("t")],
                          [link("s", "w"), link("w", "t")])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["nodes"]["w"]["rejected"], 3)                        # without a schema every value is text
        self.assertTrue(res["balanced"])
        self.assertEqual(res["rejects_sample"][0]["code"], "WINDOW_ERROR")

    def test_one_bad_value_rejects_only_its_row(self):
        self.files(**{"e.csv": "id\n1\n2\n3\n"})
        ports = [{"name": "id", "input": True}, {"name": "v", "output": True, "expr": "IIF(id = 2, 'abc', id)"}, {"name": "g", "output": True, "expr": "'x'"}]
        res = self.run_it([src("s", "e.csv", {"id": "integer"}), node("x", "expression", ports=ports),
                           node("w", "window", partition_by=["g"], order_by=[{"field": "g"}], functions=[{"name": "rs", "function": "running_sum", "field": "v"}]), tgt("t")],
                          [link("s", "x"), link("x", "w"), link("w", "t")])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual([(r["v"], r["rs"]) for r in self.read()], [("1", "1"), ("3", "4")])
        self.assertEqual((res["nodes"]["w"]["rows_in"], res["nodes"]["w"]["rows_out"], res["nodes"]["w"]["rejected"]), (3, 2, 1))
        self.assertTrue(res["balanced"])


class WindowValidation(WindowBase):
    def test_functions_are_required(self):
        self.assertIn("at least one window function", self.errors([]))

    def test_functions_that_need_an_order_say_so(self):
        for fn in ("rank", "dense_rank"):
            self.assertIn("needs an ORDER BY", self.errors([{"name": "x", "function": fn}], order=()))
        self.assertIn("needs an ORDER BY", self.errors([{"name": "x", "function": "lag", "field": "name"}], order=()))
        self.assertIn("needs an ORDER BY", self.errors([{"name": "x", "function": "running_sum", "field": "salary"}], order=()))

    def test_unknown_fields_are_named(self):
        self.assertIn("partition field 'nope'", self.errors([{"name": "x", "function": "row_number"}], partition=["nope"]))
        self.assertIn("order field 'nope'", self.errors([{"name": "x", "function": "row_number"}], order=[("nope", "asc")]))
        msg = self.errors([{"name": "x", "function": "lag", "field": "nope"}])
        self.assertIn("function 'x'", msg)
        self.assertIn("'nope' does not", msg)

    def test_a_field_is_required_where_the_function_reads_one(self):
        self.assertIn("needs an input field", self.errors([{"name": "x", "function": "first_value"}]))

    def test_output_names_must_be_new_valid_and_unique(self):
        self.assertIn("already used by an incoming field", self.errors([{"name": "salary", "function": "row_number"}]))
        self.assertIn("already used", self.errors([{"name": "a", "function": "row_number"}, {"name": "a", "function": "rank"}]))
        self.assertIn("output name must be letters", self.errors([{"name": "1x", "function": "row_number"}]))
        self.assertIn("output name must be letters", self.errors([{"function": "row_number"}]))

    def test_unknown_function_lists_the_choices(self):
        msg = self.errors([{"name": "x", "function": "ntile"}])
        self.assertIn("function must be one of", msg)
        self.assertIn("row_number", msg)

    def test_parameters_are_checked(self):
        self.assertIn("offset must be a whole number", self.errors([{"name": "x", "function": "lag", "field": "name", "offset": 0}]))
        self.assertIn("offset must be a whole number", self.errors([{"name": "x", "function": "lead", "field": "name", "offset": "2"}]))
        self.assertIn("preceding is required", self.errors([{"name": "x", "function": "moving_avg", "field": "salary"}]))
        self.assertIn("preceding is required", self.errors([{"name": "x", "function": "moving_avg", "field": "salary", "preceding": -1}]))
        self.assertIn("following must be", self.errors([{"name": "x", "function": "moving_avg", "field": "salary", "preceding": 1, "following": -2}]))
        self.assertIn("default must be a single value", self.errors([{"name": "x", "function": "lag", "field": "name", "default": [1]}]))

    def test_every_problem_is_reported_at_once(self):
        res = self.window([{"name": "x", "function": "lag", "field": "nope", "offset": 0}], partition=["bad"])
        self.assertGreaterEqual(len(res["validation_errors"]), 3)
        self.assertTrue(all(m.startswith("[w] ") for m in res["validation_errors"]))

    def test_order_options_are_checked(self):
        self.files(**{"e.csv": EMP})
        res = self.run_it([src("s", "e.csv", TYPES), node("w", "window", order_by=[{"field": "salary", "order": "up", "nulls": "middle"}], functions=[{"name": "x", "function": "row_number"}]), tgt("t")],
                          [link("s", "w"), link("w", "t")])
        text = " | ".join(res["validation_errors"])
        self.assertIn("must be 'asc' or 'desc'", text)
        self.assertIn("must be 'first' or 'last'", text)

    def test_output_fields_are_the_input_fields_then_the_new_ones(self):
        res = self.window([{"name": "rn", "function": "row_number"}, {"name": "rk", "function": "rank"}])
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(list(self.read()[0]), ["id", "dept", "name", "salary", "rn", "rk"])

    def test_memory_limit_is_explained(self):
        self.files(**{"e.csv": EMP})
        res = self.run_it([src("s", "e.csv", TYPES), node("w", "window", partition_by=["dept"], functions=[{"name": "rn", "function": "row_number"}]), tgt("t")],
                          [link("s", "w"), link("w", "t")], settings={"max_buffered_rows": 3})
        self.assertEqual(res["status"], "failed")
        self.assertIn("rows to hold for the window", res["error"])

    def test_downstream_nodes_can_use_the_new_fields(self):
        self.files(**{"e.csv": EMP})
        res = self.run_it([src("s", "e.csv", TYPES), node("w", "window", partition_by=["dept"], order_by=[{"field": "salary", "order": "desc"}], functions=[{"name": "rn", "function": "row_number"}]),
                           node("f", "filter", condition="rn = 1"), tgt("t")], [link("s", "w"), link("w", "f"), link("f", "t")])
        self.ok(res)
        self.assertEqual(sorted(r["name"] for r in self.read()), ["Dee", "Gus", "Hal"])   # the top earner of each partition
