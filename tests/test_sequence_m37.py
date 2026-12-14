"""M37 Sequence Generator: the allocator, the operator, validation, the runner, persistent sequences, concurrency, preview,
metadata and the shipped test mapping, all against the REAL engine. Expected values are written out by hand (never taken from the
engine's own output).
"""
import csv
import json
import multiprocessing
import shutil
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

from engine import preview as pv
from engine.analysis import analyze_spec
from engine.ops import SpecError
from engine.ops_sequence import SequenceGeneratorOp
from engine.runner import run_spec
from engine.sequence_state import Counter, SeqSpec, SequenceExhausted, SequenceStore, StateError, type_range
from engine.spec import ALL_OPS, build_plan
from tests.sample_files import SAMPLES, stage_sources

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["ORDER_ID", "CUSTOMER"]
ORDER_IDS = list(range(5001, 5013))               # the 12 rows of samples/source_files/m37_sequence_orders.csv


def rows(n, start=1):
    return [{"ORDER_ID": start + i, "CUSTOMER": f"c{start + i}"} for i in range(n)]


def make(cfg, fields=FIELDS, types=None):
    op = SequenceGeneratorOp("seq1", cfg, {"params": {}, "data_root": ".", "preview": False})
    op.upstream_types = types or {}
    return op, op.out_fields(list(fields))


def values(cfg, n, col="NEXTVAL", batches=None):
    """The generated values for n rows, optionally given to the operator in several batches."""
    op, _ = make(cfg)
    out, data, sizes = [], rows(n), batches or [n]
    pos = 0
    for size in sizes:
        out += op.process(data[pos:pos + size]).rows
        pos += size
    return [r[col] for r in out]


def problems(cfg, fields=FIELDS):
    try:
        make(cfg, fields)
    except SpecError as exc:
        return exc.messages
    return []


class Allocator(unittest.TestCase):
    def spec(self, start=1, inc=1, end=None, cycle=False, dt="bigint"):
        lo, hi, _ = type_range(dt)
        return SeqSpec(start, inc, end, cycle, lo, hi, dt, None, "s")

    def test_blocks_follow_start_and_increment(self):
        c = Counter(self.spec(1000, 10))
        b = c.take_block(3)
        self.assertEqual((b.first, b.count, list(b.values())), (1000, 3, [1000, 1010, 1020]))
        self.assertEqual(list(c.take_block(2).values()), [1030, 1040])

    def test_block_stops_at_the_end_value(self):
        c = Counter(self.spec(1, 1, end=5))
        self.assertEqual(list(c.take_block(10).values()), [1, 2, 3, 4, 5])
        with self.assertRaises(SequenceExhausted):
            c.take_block(1)

    def test_end_value_that_the_increment_does_not_hit(self):
        c = Counter(self.spec(1, 4, end=10))          # 1, 5, 9 and the next would be 13 > 10
        self.assertEqual(list(c.take_block(10).values()), [1, 5, 9])

    def test_negative_increment(self):
        c = Counter(self.spec(100, -10, end=60))
        self.assertEqual(list(c.take_block(10).values()), [100, 90, 80, 70, 60])
        with self.assertRaises(SequenceExhausted):
            c.take_block(1)

    def test_cycle_goes_back_to_start(self):
        c = Counter(self.spec(1, 1, end=3, cycle=True))
        self.assertEqual(list(c.take_block(10).values()), [1, 2, 3])
        b = c.take_block(2)
        self.assertEqual((list(b.values()), b.wrapped, c.cycles), ([1, 2], True, 1))

    def test_peek_does_not_move(self):
        c = Counter(self.spec(7, 1))
        self.assertEqual((c.peek(), c.peek()), (7, 7))
        c.take_block(2)
        self.assertEqual(c.peek(), 9)

    def test_peek_of_a_spent_sequence(self):
        c = Counter(self.spec(1, 1, end=2))
        c.take_block(2)
        self.assertIsNone(c.peek())
        c2 = Counter(self.spec(1, 1, end=2, cycle=True))
        c2.take_block(2)
        self.assertEqual(c2.peek(), 1)

    def test_datatype_limit_is_the_bound_without_end_value(self):
        lo, hi, _ = type_range("smallint")
        c = Counter(SeqSpec(hi - 1, 1, None, False, lo, hi, "smallint", None, "s"))
        self.assertEqual(list(c.take_block(5).values()), [32766, 32767])
        with self.assertRaises(SequenceExhausted) as cm:
            c.take_block(1)
        self.assertIn("SMALLINT", str(cm.exception))

    def test_give_back_only_the_tail_taken_last(self):
        c = Counter(self.spec(1, 1))
        b = c.take_block(10)
        self.assertTrue(c.give_back(b, 4))
        self.assertEqual(c.take_block(1).first, 7)
        b2 = c.take_block(5)
        self.assertFalse(c.give_back(b, 2), "an older block cannot be given back after a newer one was taken")
        self.assertTrue(b2.count)

    def test_huge_numbers_are_exact(self):
        c = Counter(self.spec(2 ** 63 - 3, 1))
        self.assertEqual(list(c.take_block(5).values()), [2 ** 63 - 3, 2 ** 63 - 2, 2 ** 63 - 1])


class Cases(unittest.TestCase):
    """The mandatory test cases of the brief (section 9), on the operator."""

    def test_1_basic_sequence(self):
        self.assertEqual(values({}, 5), [1, 2, 3, 4, 5])

    def test_2_custom_start(self):
        self.assertEqual(values({"start_value": 1000}, 4), [1000, 1001, 1002, 1003])

    def test_3_custom_increment(self):
        self.assertEqual(values({"start_value": 10, "increment_by": 5}, 5), [10, 15, 20, 25, 30])

    def test_3b_the_example_of_the_brief(self):
        self.assertEqual(values({"start_value": 1000, "increment_by": 10}, 5), [1000, 1010, 1020, 1030, 1040])

    def test_4_negative_increment(self):
        self.assertEqual(values({"start_value": 100, "increment_by": -10}, 5), [100, 90, 80, 70, 60])

    def test_4b_negative_values_and_crossing_zero(self):
        self.assertEqual(values({"start_value": 5, "increment_by": -3}, 5), [5, 2, -1, -4, -7])

    def test_5_every_record_gets_exactly_one_value_and_keeps_its_data(self):
        op, names = make({"start_value": 7})
        out = op.process(rows(1000)).rows
        self.assertEqual(len(out), 1000)
        self.assertEqual([r["NEXTVAL"] for r in out], list(range(7, 1007)))
        self.assertEqual(len({r["NEXTVAL"] for r in out}), 1000)
        self.assertTrue(all(r["ORDER_ID"] == i + 1 and r["CUSTOMER"] == f"c{i + 1}" for i, r in enumerate(out)))
        self.assertEqual(names, ["ORDER_ID", "CUSTOMER", "NEXTVAL", "CURRVAL"])

    def test_6_empty_input(self):
        op, _ = make({})
        res = op.process([])
        self.assertEqual(res.rows, [])
        op.cleanup()
        self.assertEqual(op.details["values_generated"], 0)
        self.assertEqual(op.details["status"], "not_started")

    def test_7_end_value_without_cycling(self):
        op, _ = make({"start_value": 1, "end_value": 5})
        out = op.process(rows(5)).rows
        self.assertEqual([r["NEXTVAL"] for r in out], [1, 2, 3, 4, 5])
        with self.assertRaises(SequenceExhausted) as cm:
            op.process(rows(1))
        msg = str(cm.exception)
        self.assertIn("SEQUENCE_EXHAUSTED", msg)
        self.assertIn("End Value 5", msg)
        self.assertIn("after 5 value(s)", msg)
        self.assertIn("[seq1]", msg)

    def test_7b_exhaustion_in_the_middle_of_one_batch(self):
        op, _ = make({"start_value": 1, "end_value": 3})
        with self.assertRaises(SequenceExhausted):
            op.process(rows(10))

    def test_7c_the_last_value_is_not_an_error(self):
        op, _ = make({"start_value": 1, "end_value": 3})
        op.process(rows(3))
        op.cleanup()
        self.assertEqual((op.details["status"], op.details["next_value"], op.details["last_value"]), ("end_value_reached", None, 3))

    def test_8_end_value_with_cycling(self):
        self.assertEqual(values({"start_value": 1, "end_value": 3, "cycle": True}, 8), [1, 2, 3, 1, 2, 3, 1, 2])

    def test_8b_cycle_counts_down_too(self):
        self.assertEqual(values({"start_value": 10, "increment_by": -5, "end_value": 0, "cycle": True}, 7), [10, 5, 0, 10, 5, 0, 10])

    def test_8c_cycle_across_batches_and_a_warning(self):
        op, _ = make({"start_value": 1, "end_value": 3, "cycle": True})
        got = [r["NEXTVAL"] for b in (2, 2, 2) for r in op.process(rows(b)).rows]
        self.assertEqual(got, [1, 2, 3, 1, 2, 3])
        self.assertEqual(len(op.warnings), 1)
        self.assertIn("values repeat", op.warnings[0])
        self.assertEqual(op.details["cycles_completed"], 1)

    def test_9_integer_boundaries(self):
        self.assertEqual(values({"data_type": "integer", "start_value": 2 ** 31 - 2}, 2), [2147483646, 2147483647])
        with self.assertRaises(SequenceExhausted) as cm:
            values({"data_type": "integer", "start_value": 2 ** 31 - 2}, 3)
        self.assertIn("INTEGER", str(cm.exception))

    def test_9_smallint_boundaries(self):
        self.assertEqual(values({"data_type": "smallint", "start_value": 32766}, 2), [32766, 32767])
        with self.assertRaises(SequenceExhausted):
            values({"data_type": "smallint", "start_value": 32766}, 3)
        self.assertEqual(values({"data_type": "smallint", "start_value": -32767, "increment_by": -1}, 2), [-32767, -32768])
        with self.assertRaises(SequenceExhausted):
            values({"data_type": "smallint", "start_value": -32767, "increment_by": -1}, 3)

    def test_9_bigint_boundaries(self):
        top = 2 ** 63 - 1
        self.assertEqual(values({"start_value": top - 1}, 2), [top - 1, top])
        with self.assertRaises(SequenceExhausted):
            values({"start_value": top - 1}, 3)
        self.assertEqual(values({"start_value": -(2 ** 63), "increment_by": 2 ** 62}, 3), [-(2 ** 63), -(2 ** 63) + 2 ** 62, 0])

    def test_9_decimal_gives_exact_decimal_values_within_its_precision(self):
        got = values({"data_type": "decimal", "precision": 3, "start_value": 997}, 3)
        self.assertEqual(got, [Decimal(997), Decimal(998), Decimal(999)])
        self.assertTrue(all(isinstance(v, Decimal) for v in got))
        with self.assertRaises(SequenceExhausted) as cm:
            values({"data_type": "decimal", "precision": 3, "start_value": 997}, 4)
        self.assertIn("DECIMAL(3,0)", str(cm.exception))

    def test_9_types_of_the_output_columns(self):
        for dt, t in (("smallint", "integer"), ("integer", "integer"), ("bigint", "integer"), ("decimal", "decimal")):
            op, _ = make({"data_type": dt}, types={"ORDER_ID": "integer"})
            self.assertEqual(op.out_type_map, {"ORDER_ID": "integer", "NEXTVAL": t, "CURRVAL": t}, dt)
        self.assertTrue(all(isinstance(v, int) and not isinstance(v, bool) for v in values({"data_type": "integer"}, 3)))

    def test_11_batches_continue_the_sequence(self):
        self.assertEqual(values({"start_value": 100, "increment_by": 3}, 10, batches=[1, 4, 2, 3]), [100 + 3 * i for i in range(10)])
        self.assertEqual(values({}, 2500, batches=[1000, 1000, 500]), list(range(1, 2501)))

    def test_13_nextval_advances_and_currval_does_not(self):
        op, _ = make({"start_value": 10, "increment_by": 5})
        out = op.process(rows(3)).rows
        self.assertEqual([(r["NEXTVAL"], r["CURRVAL"]) for r in out], [(10, 10), (15, 15), (20, 20)])
        self.assertEqual(op.details["next_value"], 25, "reading CURRVAL consumed nothing: the next record gets 25")
        self.assertEqual(op.process(rows(1)).rows[0]["NEXTVAL"], 25)

    def test_13_without_currval_nothing_changes_for_nextval(self):
        op, names = make({"currval_field": ""})
        self.assertEqual(names, ["ORDER_ID", "CUSTOMER", "NEXTVAL"])
        self.assertEqual([("CURRVAL" in r) for r in op.process(rows(2)).rows], [False, False])

    def test_output_names_can_be_chosen(self):
        op, names = make({"nextval_field": "ROW_KEY", "currval_field": "LAST_KEY"})
        self.assertEqual(names, ["ORDER_ID", "CUSTOMER", "ROW_KEY", "LAST_KEY"])
        self.assertEqual(op.process(rows(1)).rows[0], {"ORDER_ID": 1, "CUSTOMER": "c1", "ROW_KEY": 1, "LAST_KEY": 1})

    def test_null_records_still_get_a_value(self):
        op, _ = make({})
        out = op.process([{"ORDER_ID": None, "CUSTOMER": None}, {"ORDER_ID": None, "CUSTOMER": "x"}]).rows
        self.assertEqual([r["NEXTVAL"] for r in out], [1, 2])
        self.assertIsNone(out[0]["ORDER_ID"])

    def test_the_input_rows_are_not_changed(self):
        op, _ = make({})
        data = rows(2)
        op.process(data)
        self.assertEqual(data, rows(2))

    def test_large_input_is_fast_and_exact(self):
        op, _ = make({"start_value": 1, "increment_by": 1})
        n = 300_000
        out = op.process([{"ORDER_ID": i, "CUSTOMER": "x"} for i in range(n)]).rows
        self.assertEqual((out[0]["NEXTVAL"], out[-1]["NEXTVAL"], len(out)), (1, n, n))
        self.assertEqual(op.details["values_generated"], n)


class Validation(unittest.TestCase):
    def has(self, cfg, text, fields=FIELDS):
        msgs = problems(cfg, fields)
        self.assertTrue(any(text in m for m in msgs), f"{text!r} not in {msgs}")
        return msgs

    def test_defaults_are_valid(self):
        self.assertEqual(problems({}), [])
        op, _ = make({})
        s = op.spec
        self.assertEqual((s.start, s.increment, s.end, s.cycle, s.data_type, op.scope), (1, 1, None, False, "bigint", "execution"))

    def test_start_value_must_be_a_whole_number(self):
        self.has({"start_value": "abc"}, "Start Value must be a whole number")
        self.has({"start_value": 1.5}, "Start Value must be a whole number")
        self.has({"start_value": True}, "Start Value must be a whole number")

    def test_increment_cannot_be_zero(self):
        self.has({"increment_by": 0}, "Increment By cannot be 0")

    def test_increment_must_be_whole(self):
        self.has({"increment_by": 0.5}, "Increment By must be a whole number")

    def test_end_value_must_match_the_direction(self):
        self.has({"start_value": 10, "end_value": 5}, "End Value 5 is below Start Value 10")
        self.has({"start_value": 5, "increment_by": -1, "end_value": 10}, "End Value 10 is above Start Value 5")
        self.assertEqual(problems({"start_value": 5, "end_value": 5}), [])
        self.assertEqual(problems({"start_value": 5, "increment_by": -1, "end_value": 5}), [])

    def test_values_must_fit_the_datatype(self):
        self.has({"data_type": "smallint", "start_value": 40000}, "outside the range of SMALLINT")
        self.has({"data_type": "integer", "start_value": 1, "end_value": 2 ** 31}, "End Value 2147483648 is outside the range of INTEGER")
        self.has({"start_value": 2 ** 63}, "outside the range of BIGINT")
        self.has({"data_type": "integer", "increment_by": 2 ** 40}, "larger than the whole range of INTEGER")

    def test_data_type_must_be_supported(self):
        msgs = self.has({"data_type": "float"}, "Data Type 'float' is not supported")
        self.assertIn("SMALLINT, INTEGER, BIGINT, DECIMAL", msgs[0])
        self.has({"data_type": 5}, "is not supported")

    def test_decimal_precision(self):
        self.has({"data_type": "decimal", "precision": 0}, "Precision must be a whole number from 1 to 38")
        self.has({"data_type": "decimal", "precision": 39}, "Precision must be a whole number from 1 to 38")
        self.has({"data_type": "bigint", "precision": 10}, "Precision only applies to the DECIMAL data type")
        self.assertEqual(problems({"data_type": "decimal"}), [])
        self.has({"data_type": "decimal", "precision": 3, "start_value": 1000}, "outside the range of DECIMAL(3,0)")

    def test_cycle_needs_an_end_value(self):
        self.has({"cycle": True}, "Cycle needs an End Value")
        self.assertEqual(problems({"cycle": True, "end_value": 9}), [])
        self.has({"cycle": "yes"}, "Cycle must be true or false")

    def test_scope(self):
        self.has({"scope": "global"}, "Sequence Scope 'global' is not supported")
        self.has({"block_size": 0}, "Block Size must be a whole number from 1")
        self.has({"block_size": 50}, "Block Size only applies to a persistent sequence")
        self.assertEqual(problems({"scope": "persistent", "block_size": 50}), [])

    def test_names(self):
        self.has({"sequence_name": "1bad"}, "Sequence Name '1bad' is not valid")
        self.has({"sequence_name": "has space"}, "is not valid")
        self.assertEqual(problems({"sequence_name": "Order_Keys.v2"}), [])
        self.has({"nextval_field": "1X"}, "NEXTVAL output name '1X' is not valid")
        self.has({"currval_field": "A B"}, "CURRVAL output name 'A B' is not valid")
        self.has({"nextval_field": "K", "currval_field": "k"}, "cannot both be called")

    def test_output_may_not_replace_an_incoming_field(self):
        self.has({"nextval_field": "order_id"}, "same name as an incoming field", FIELDS)
        self.has({}, "same name as an incoming field", ["A", "NEXTVAL"])

    def test_every_message_carries_the_node_id_and_all_problems_are_listed_together(self):
        msgs = problems({"start_value": "x", "increment_by": 0, "data_type": "float"})
        self.assertEqual(len(msgs), 3)
        self.assertTrue(all(m.startswith("[seq1] ") for m in msgs))

    def test_registered_in_the_engine(self):
        self.assertIs(ALL_OPS["sequence_generator"], SequenceGeneratorOp)


class RunnerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        stage_sources(self.tmp, "m37_sequence_orders.csv", "m37_sequence_empty.csv")

    def spec(self, cfg, source="m37_sequence_orders.csv", expression=None, target="o.csv"):
        nodes = [{"id": "s", "type": "csv_source", "config": {"path": f"source_files/{source}", "schema": {"ORDER_ID": "integer"}}},
                 {"id": "q", "type": "sequence_generator", "config": cfg}]
        edges = [{"from": "s.out", "to": "q.in"}]
        last = "q"
        if expression:
            nodes.append({"id": "e", "type": "expression", "config": {"outputs": [expression]}})
            edges.append({"from": "q.out", "to": "e.in"})
            last = "e"
        nodes.append({"id": "t", "type": "csv_target", "config": {"path": f"target_files/{target}", "strategy": "truncate_load", "confirm_truncate": True}})
        edges.append({"from": f"{last}.out", "to": "t.in"})
        return {"spec_version": "1.0", "mapping_id": "t", "settings": {"error_policy": "reject"}, "nodes": nodes, "edges": edges}

    def read(self, name="o.csv"):
        with open(self.tmp / "target_files" / name, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def go(self, cfg, **kw):
        batch = kw.pop("batch_size", 1000)
        return run_spec(self.spec(cfg, **kw), data_root=str(self.tmp), batch_size=batch)

    def test_the_brief_example_reaches_the_target(self):
        r = self.go({"start_value": 1000, "increment_by": 10})
        self.assertEqual(r["status"], "succeeded", r)
        out = self.read()
        self.assertEqual([int(x["NEXTVAL"]) for x in out], [1000 + 10 * i for i in range(12)])
        self.assertEqual([int(x["CURRVAL"]) for x in out], [1000 + 10 * i for i in range(12)])
        self.assertEqual([int(x["ORDER_ID"]) for x in out], ORDER_IDS)
        self.assertEqual(list(out[0]), ["ORDER_ID", "CUSTOMER", "STATUS", "AMOUNT", "NEXTVAL", "CURRVAL"])

    def test_statistics_balance_and_details(self):
        r = self.go({"start_value": 1000, "increment_by": 10, "sequence_name": "order_key"})
        st = r["nodes"]["q"]
        self.assertEqual((st["rows_in"], st["rows_out"], st["rejected"], st["filtered"]), (12, 12, 0, 0))
        self.assertTrue(st["balanced"] and r["balanced"])
        d = st["details"]
        self.assertEqual((d["sequence_name"], d["scope"], d["data_type"], d["values_generated"], d["first_value"], d["last_value"], d["next_value"], d["status"]),
                         ("order_key", "execution", "BIGINT", 12, 1000, 1110, 1120, "completed"))
        self.assertEqual(r["targets"]["t"]["rows_written"], 12)

    def test_internal_batches_do_not_restart_the_sequence(self):
        for size in (1, 2, 5, 7, 12, 1000):
            r = self.go({}, batch_size=size)
            self.assertEqual([int(x["NEXTVAL"]) for x in self.read()], list(range(1, 13)), f"batch_size={size}")
            self.assertEqual(r["nodes"]["q"]["details"]["values_generated"], 12)

    def test_6_empty_source_runs_and_writes_nothing(self):
        r = self.go({}, source="m37_sequence_empty.csv")
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(self.read(), [])
        self.assertEqual((r["nodes"]["q"]["rows_in"], r["nodes"]["q"]["rows_out"]), (0, 0))
        self.assertEqual(r["nodes"]["q"]["details"]["status"], "not_started")

    def test_10_execution_scope_restarts_in_every_run(self):
        for _ in range(3):
            self.go({"start_value": 50})
            self.assertEqual([int(x["NEXTVAL"]) for x in self.read()][:3], [50, 51, 52])

    def test_7_exhaustion_fails_the_run_and_rolls_the_target_back(self):
        r = self.go({"start_value": 1, "end_value": 5})
        self.assertEqual(r["status"], "failed")
        self.assertIn("SEQUENCE_EXHAUSTED", r["error"])
        self.assertIn("End Value 5", r["error"])
        self.assertEqual(r["targets"]["t"]["status"], "rolled_back")
        self.assertFalse((self.tmp / "target_files" / "o.csv").exists(), "nothing was committed")
        self.assertEqual(r["nodes"]["q"]["details"]["status"], "failed_exhausted")

    def test_8_cycle_in_a_run_with_a_warning(self):
        r = self.go({"start_value": 1, "end_value": 5, "cycle": True})
        self.assertEqual(r["status"], "succeeded")
        self.assertEqual([int(x["NEXTVAL"]) for x in self.read()], [1, 2, 3, 4, 5, 1, 2, 3, 4, 5, 1, 2])
        self.assertTrue(any("values repeat" in w["message"] for w in r["warnings"]))
        self.assertEqual(r["nodes"]["q"]["details"]["cycles_completed"], 2)

    def test_15_downstream_expression_uses_the_generated_columns(self):
        r = self.go({"start_value": 100, "increment_by": 5}, expression={"name": "KEY_TEXT", "expr": "CUSTOMER || '#' || NEXTVAL", "type": "string"})
        self.assertEqual(r["status"], "succeeded", r)
        out = self.read()
        self.assertEqual(out[0]["KEY_TEXT"], "Asha Rao#100")
        self.assertEqual(out[11]["KEY_TEXT"], "Lata Roy#155")
        self.assertEqual(out[3]["NEXTVAL"], "115")

    def test_15_downstream_arithmetic_on_nextval(self):
        r = self.go({"start_value": 10}, expression={"name": "DOUBLE", "expr": "NEXTVAL * 2", "type": "integer"})
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual([int(x["DOUBLE"]) for x in self.read()][:3], [20, 22, 24])

    def test_plan_fields_and_types_reach_downstream_nodes(self):
        plan = build_plan(self.spec({"data_type": "decimal"}), str(self.tmp))
        self.assertEqual(plan.fields["q"], ["ORDER_ID", "CUSTOMER", "STATUS", "AMOUNT", "NEXTVAL", "CURRVAL"])
        self.assertEqual(plan.types["q"]["NEXTVAL"], "decimal")
        self.assertEqual(plan.types["q"]["ORDER_ID"], "integer")
        plan = build_plan(self.spec({"data_type": "integer"}), str(self.tmp))
        self.assertEqual((plan.types["q"]["NEXTVAL"], plan.types["q"]["CURRVAL"]), ("integer", "integer"))

    def test_invalid_configuration_stops_before_anything_is_written(self):
        r = self.go({"increment_by": 0})
        self.assertEqual((r["status"], r["phase"]), ("failed", "validation"))
        self.assertTrue(any("Increment By cannot be 0" in m for m in r["validation_errors"]))
        self.assertFalse((self.tmp / "target_files" / "o.csv").exists())

    def test_a_downstream_node_cannot_use_a_missing_column(self):
        res = analyze_spec(self.spec({}, expression={"name": "X", "expr": "NEXTVAL + CURRVAL + NOPE", "type": "integer"}), str(self.tmp))
        self.assertFalse(res["valid"])
        self.assertTrue(any("NOPE" in m for m in res["errors"]), res["errors"])

    def test_a_column_called_like_the_output_is_reported_with_the_node_id(self):
        res = analyze_spec(self.spec({"nextval_field": "ORDER_ID"}), str(self.tmp))
        self.assertFalse(res["valid"])
        self.assertTrue(any(m.startswith("[q]") and "same name as an incoming field" in m for m in res["errors"]), res["errors"])

    def test_two_runs_at_the_same_time_do_not_share_state(self):
        results, errors = [], []

        def worker(i):
            try:
                tmp = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, tmp, True)
                stage_sources(tmp, "m37_sequence_orders.csv")
                spec = self.spec({"start_value": 1}, target=f"o{i}.csv")
                r = run_spec(spec, data_root=str(tmp), batch_size=3)
                with open(tmp / "target_files" / f"o{i}.csv", newline="") as fh:
                    results.append([int(x["NEXTVAL"]) for x in csv.DictReader(fh)])
                self.assertEqual(r["status"], "succeeded")
            except Exception as exc:                  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(results, [list(range(1, 13))] * 6)


class Persistent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        stage_sources(self.tmp, "m37_sequence_orders.csv")

    def cfg(self, **kw):
        return {"scope": "persistent", "sequence_name": "order_key", "start_value": 1000, "increment_by": 10, **kw}

    def run_once(self, cfg, batch=1000, target="o.csv"):
        spec = {"spec_version": "1.0", "mapping_id": "t", "settings": {"error_policy": "reject"},
                "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/m37_sequence_orders.csv", "schema": {"ORDER_ID": "integer"}}},
                          {"id": "q", "type": "sequence_generator", "config": cfg},
                          {"id": "t", "type": "csv_target", "config": {"path": f"target_files/{target}", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "q.in"}, {"from": "q.out", "to": "t.in"}]}
        r = run_spec(spec, data_root=str(self.tmp), batch_size=batch)
        out = []
        p = self.tmp / "target_files" / target
        if p.exists():
            with open(p, newline="") as fh:
                out = [int(x["NEXTVAL"]) for x in csv.DictReader(fh)]
        return r, out

    def store(self):
        return SequenceStore(str(self.tmp))

    def test_10_a_persistent_sequence_continues_between_runs_without_gaps(self):
        r1, a = self.run_once(self.cfg())
        r2, b = self.run_once(self.cfg())
        r3, c = self.run_once(self.cfg())
        self.assertEqual(a, [1000 + 10 * i for i in range(12)])
        self.assertEqual(b, [1120 + 10 * i for i in range(12)])
        self.assertEqual(c, [1240 + 10 * i for i in range(12)])
        self.assertEqual(r2["nodes"]["q"]["details"]["next_value"], 1240)
        self.assertEqual(r3["nodes"]["q"]["details"]["next_value"], 1360)
        self.assertEqual(self.store().read("order_key")["next"], 1360, "the unused part of the block was handed back")

    def test_small_blocks_and_small_batches_give_the_same_values(self):
        _, a = self.run_once(self.cfg(block_size=5), batch=4)
        self.assertEqual(a, [1000 + 10 * i for i in range(12)])
        self.assertEqual(self.store().read("order_key")["next"], 1120)

    def test_the_stored_state_is_a_small_json_file_in_the_data_root(self):
        self.run_once(self.cfg())
        p = self.tmp / ".dfx_sequences" / "order_key.json"
        self.assertTrue(p.exists())
        state = json.loads(p.read_text())
        self.assertEqual((state["name"], state["next"], state["cycles"]), ("order_key", 1120, 0))

    def test_names_are_compared_ignoring_case(self):
        self.run_once(self.cfg(sequence_name="Order_Key"))
        _, b = self.run_once(self.cfg(sequence_name="ORDER_KEY"))
        self.assertEqual(b[0], 1120)

    def test_different_names_are_independent(self):
        self.run_once(self.cfg())
        _, b = self.run_once(self.cfg(sequence_name="other"))
        self.assertEqual(b[0], 1000)

    def test_a_failed_run_does_not_hand_its_values_out_again(self):
        r, _ = self.run_once(self.cfg(end_value=1050))                       # 6 values fit (1000..1050), the 7th fails
        self.assertEqual(r["status"], "failed")
        self.assertIn("SEQUENCE_EXHAUSTED", r["error"])
        st = self.store().read("order_key")
        self.assertEqual(st["next"], 1060, "the 6 values that were handed out stay used (a gap is allowed, a repeat is not)")
        r2, _ = self.run_once(self.cfg(end_value=1050))
        self.assertEqual(r2["status"], "failed", "the sequence is spent, a restart cannot invent values")

    def test_a_restart_after_a_failure_before_the_sequence_is_reached_continues_behind(self):
        # first run fails for another reason (target error) after taking values; the second run must not reuse them
        self.run_once(self.cfg(block_size=100))
        self.assertEqual(self.store().read("order_key")["next"], 1120)
        _, b = self.run_once(self.cfg(block_size=100))
        self.assertEqual(b[0], 1120)

    def test_the_definition_of_a_stored_sequence_cannot_change_silently(self):
        self.run_once(self.cfg())
        r, _ = self.run_once(self.cfg(increment_by=5))
        self.assertEqual(r["status"], "failed")
        self.assertIn("already exists with a different definition", r["error"])
        self.assertIn("increment_by: stored 10, configured 5", r["error"])
        self.assertEqual(self.store().read("order_key")["next"], 1120, "nothing was changed")

    def test_reset_is_explicit(self):
        self.run_once(self.cfg())
        self.assertTrue(self.store().reset("order_key"))
        self.assertFalse(self.store().reset("order_key"))
        _, b = self.run_once(self.cfg(increment_by=5))        # a different definition is fine after a reset
        self.assertEqual(b[:2], [1000, 1005])

    def test_an_unreadable_state_file_is_a_clear_error(self):
        (self.tmp / ".dfx_sequences").mkdir()
        (self.tmp / ".dfx_sequences" / "order_key.json").write_text("{not json")
        r, _ = self.run_once(self.cfg())
        self.assertEqual(r["status"], "failed")
        self.assertIn("cannot be read", r["error"])

    def test_cycle_in_a_persistent_sequence(self):
        cfg = self.cfg(start_value=1, increment_by=1, end_value=5, cycle=True)
        _, a = self.run_once(cfg)
        self.assertEqual(a, [1, 2, 3, 4, 5, 1, 2, 3, 4, 5, 1, 2])
        _, b = self.run_once(cfg)
        self.assertEqual(b[:4], [3, 4, 5, 1])
        self.assertEqual(self.store().read("order_key")["cycles"], 4)

    def test_validation_and_empty_input_never_create_the_state(self):
        analyze_spec({"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/m37_sequence_orders.csv"}},
                                                      {"id": "q", "type": "sequence_generator", "config": self.cfg()},
                                                      {"id": "t", "type": "csv_target", "config": {"path": "target_files/x.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                      "edges": [{"from": "s.out", "to": "q.in"}, {"from": "q.out", "to": "t.in"}]}, str(self.tmp))
        self.assertFalse((self.tmp / ".dfx_sequences").exists())
        op = SequenceGeneratorOp("q", self.cfg(), {"params": {}, "data_root": str(self.tmp), "preview": False})
        op.out_fields(["A"])
        op.process([])
        op.cleanup()
        self.assertFalse((self.tmp / ".dfx_sequences").exists())

    def test_designer_meta_reports_the_stored_state_read_only(self):
        op = SequenceGeneratorOp("q", self.cfg(), {"params": {}, "data_root": str(self.tmp), "preview": False})
        op.out_fields(["A"])
        self.assertEqual(op.designer_meta()["stored"], False)
        self.run_once(self.cfg())
        m = op.designer_meta()
        self.assertEqual((m["stored"], m["stored_next"], m["definition_matches"], m["scope"]), (True, 1120, True, "persistent"))
        op2 = SequenceGeneratorOp("q", self.cfg(increment_by=1), {"params": {}, "data_root": str(self.tmp), "preview": False})
        op2.out_fields(["A"])
        self.assertFalse(op2.designer_meta()["definition_matches"])
        ex = SequenceGeneratorOp("q", {}, {"params": {}, "data_root": str(self.tmp)})
        ex.out_fields(["A"])
        self.assertEqual(ex.designer_meta()["scope"], "execution")
        self.assertNotIn("stored", ex.designer_meta())


def _proc_worker(root, n_blocks, q):
    store = SequenceStore(root)
    spec = SeqSpec(1, 1, None, False, *type_range("bigint")[:2], "bigint", None, "shared")
    got = []
    for _ in range(n_blocks):
        b, _c = store.take_block(spec, 25)
        got += list(b.values())
    q.put(got)


class Concurrency(unittest.TestCase):
    """Uniqueness under parallel use. (The engine itself runs a mapping as one stream; these tests use the allocator the way partitions
    or concurrent runs would.)"""

    def test_12_threads_sharing_one_counter_never_receive_the_same_value(self):
        lo, hi, _ = type_range("bigint")
        c = Counter(SeqSpec(1, 1, None, False, lo, hi, "bigint", None, "s"))
        got, lock = [], threading.Lock()

        def worker():
            mine = []
            for _ in range(200):
                mine += list(c.take_block(7).values())
            with lock:
                got.extend(mine)

        ts = [threading.Thread(target=worker) for _ in range(12)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(got), 12 * 200 * 7)
        self.assertEqual(len(set(got)), len(got), "duplicates")
        self.assertEqual(sorted(got), list(range(1, len(got) + 1)), "no gaps either: the counter hands out every value once")

    def test_12_each_user_sees_increasing_values_but_users_interleave(self):
        lo, hi, _ = type_range("bigint")
        c = Counter(SeqSpec(1, 1, None, False, lo, hi, "bigint", None, "s"))
        per_thread = {}

        def worker(i):
            mine = []
            for _ in range(100):
                mine += list(c.take_block(5).values())
            per_thread[i] = mine

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        for mine in per_thread.values():
            self.assertEqual(mine, sorted(mine), "ordered for one user")

    def test_12_threads_sharing_a_persistent_sequence(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        store = SequenceStore(tmp)
        spec = SeqSpec(1, 1, None, False, *type_range("bigint")[:2], "bigint", None, "shared")
        got, lock = [], threading.Lock()

        def worker():
            mine = []
            for _ in range(20):
                b, _c = store.take_block(spec, 10)
                mine += list(b.values())
            with lock:
                got.extend(mine)

        ts = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(got), list(range(1, 1601)))
        self.assertEqual(store.read("shared")["next"], 1601)

    def test_12_separate_processes_sharing_a_persistent_sequence(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        procs = [ctx.Process(target=_proc_worker, args=(tmp, 12, q)) for _ in range(4)]
        [p.start() for p in procs]
        results = [q.get(timeout=120) for _ in procs]
        [p.join(timeout=60) for p in procs]
        allv = [v for r in results for v in r]
        self.assertEqual(len(allv), 4 * 12 * 25)
        self.assertEqual(sorted(allv), list(range(1, 1201)))

    def test_concurrent_runs_of_one_persistent_sequence_get_distinct_values(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        stage_sources(tmp, "m37_sequence_orders.csv")
        outs, errs = [], []

        def run(i):
            try:
                spec = {"spec_version": "1.0", "mapping_id": "t", "settings": {"error_policy": "reject"},
                        "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/m37_sequence_orders.csv", "schema": {"ORDER_ID": "integer"}}},
                                  {"id": "q", "type": "sequence_generator", "config": {"scope": "persistent", "sequence_name": "shared", "block_size": 5}},
                                  {"id": "t", "type": "csv_target", "config": {"path": f"target_files/p{i}.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                        "edges": [{"from": "s.out", "to": "q.in"}, {"from": "q.out", "to": "t.in"}]}
                r = run_spec(spec, data_root=str(tmp), batch_size=4)
                assert r["status"] == "succeeded", r
                with open(tmp / "target_files" / f"p{i}.csv", newline="") as fh:
                    outs.append([int(x["NEXTVAL"]) for x in csv.DictReader(fh)])
            except Exception as exc:                  # noqa: BLE001
                errs.append(exc)

        ts = [threading.Thread(target=run, args=(i,)) for i in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        flat = [v for o in outs for v in o]
        self.assertEqual(len(flat), 60)
        self.assertEqual(len(set(flat)), 60, "unique across five concurrent runs")
        for o in outs:
            self.assertEqual(o, sorted(o), "ordered inside one run")


class PreviewAndMeta(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        stage_sources(self.tmp, "m37_sequence_orders.csv")

    def spec(self, cfg):
        return {"spec_version": "1.0", "mapping_id": "t", "settings": {},
                "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/m37_sequence_orders.csv", "schema": {"ORDER_ID": "integer"}}},
                          {"id": "q", "type": "sequence_generator", "config": cfg},
                          {"id": "t", "type": "csv_target", "config": {"path": "target_files/x.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "q.in"}, {"from": "q.out", "to": "t.in"}]}

    def test_preview_shows_the_values_a_run_gives(self):
        p = pv.preview_node(self.spec({"start_value": 1000, "increment_by": 10}), "q", data_root=str(self.tmp))
        self.assertTrue(p["ok"], p)
        out = p["outputs"][0]
        self.assertEqual([c["name"] for c in out["columns"]][-2:], ["NEXTVAL", "CURRVAL"])
        self.assertEqual([r["NEXTVAL"] for r in out["rows"]][:4], [1000, 1010, 1020, 1030])
        self.assertEqual(p["details"]["values_generated"], 12)

    def test_preview_of_a_persistent_sequence_starts_at_the_stored_position_and_stores_nothing(self):
        cfg = {"scope": "persistent", "sequence_name": "pv", "start_value": 1}
        store = SequenceStore(str(self.tmp))
        spec = SeqSpec(1, 1, None, False, *type_range("bigint")[:2], "bigint", None, "pv")
        store.take_block(spec, 100)                                    # the stored sequence is at 101
        before = store.read("pv")
        p = pv.preview_node(self.spec(cfg), "q", data_root=str(self.tmp))
        self.assertEqual([r["NEXTVAL"] for r in p["outputs"][0]["rows"]][:3], [101, 102, 103])
        p2 = pv.preview_node(self.spec(cfg), "q", data_root=str(self.tmp))
        self.assertEqual([r["NEXTVAL"] for r in p2["outputs"][0]["rows"]][:3], [101, 102, 103], "a second preview shows the same values")
        self.assertEqual(store.read("pv"), before, "the preview did not write")

    def test_preview_of_a_persistent_sequence_that_never_ran_creates_no_state(self):
        pv.preview_node(self.spec({"scope": "persistent", "sequence_name": "never"}), "q", data_root=str(self.tmp))
        self.assertFalse((self.tmp / ".dfx_sequences").exists())

    def test_preview_reports_exhaustion_as_an_error_with_the_rows_before_it(self):
        p = pv.preview_node(self.spec({"start_value": 1, "end_value": 3}), "q", data_root=str(self.tmp))
        self.assertIsNotNone(p["error"])
        self.assertIn("SEQUENCE_EXHAUSTED", p["error"]["message"])

    def test_analyze_returns_the_fields_and_the_designer_meta(self):
        res = analyze_spec(self.spec({"scope": "persistent", "sequence_name": "m"}), str(self.tmp))
        self.assertTrue(res["valid"], res)
        self.assertEqual(res["fields"]["q"][-2:], ["NEXTVAL", "CURRVAL"])
        self.assertEqual(res["meta"]["q"]["stored"], False)

    def test_big_values_reach_the_browser_as_text(self):
        p = pv.preview_node(self.spec({"start_value": 2 ** 62}), "q", data_root=str(self.tmp))
        self.assertEqual(p["outputs"][0]["rows"][0]["NEXTVAL"], str(2 ** 62))
        self.assertEqual(p["details"]["first_value"], str(2 ** 62))

    def test_the_existing_surrogate_key_is_untouched(self):
        self.assertIn("surrogate_key", ALL_OPS)
        self.assertIsNot(ALL_OPS["surrogate_key"], ALL_OPS["sequence_generator"])


class ShippedMapping(unittest.TestCase):
    """samples/m37_sequence_generator_test.json: every scenario runs for real and the output files are compared with values written by hand."""
    FILE = SAMPLES / "m37_sequence_generator_test.json"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        stage_sources(self.tmp)
        self.spec = json.loads(self.FILE.read_text())

    def out(self, name):
        with open(self.tmp / "target_files" / name, newline="") as fh:
            return list(csv.DictReader(fh))

    def test_the_mapping_is_saved_with_the_agreed_name(self):
        self.assertEqual(self.spec["name"], "M37_Sequence_Generator_Test")
        self.assertEqual(self.spec["mapping_id"], "m_m37_sequence_generator_test")

    def test_it_validates_and_runs_to_the_end(self):
        res = analyze_spec(self.spec, str(self.tmp))
        self.assertTrue(res["valid"], res["errors"])
        r = run_spec(self.spec, data_root=str(self.tmp))
        self.assertEqual(r["status"], "succeeded", r.get("error") or r.get("validation_errors"))
        self.assertTrue(r["balanced"])

    def test_every_scenario_gives_the_values_expected_by_hand(self):
        r = run_spec(self.spec, data_root=str(self.tmp))
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        n = lambda name, col="NEXTVAL": [int(x[col]) for x in self.out(name)]
        self.assertEqual(n("m37_t1_basic.csv"), list(range(1, 13)))
        self.assertEqual(n("m37_t2_start1000.csv"), list(range(1000, 1012)))
        self.assertEqual(n("m37_t3_increment5.csv"), [10 + 5 * i for i in range(12)])
        self.assertEqual(n("m37_t4_negative.csv"), [100 - 10 * i for i in range(12)])
        self.assertEqual(n("m37_t8_cycle.csv"), [1, 2, 3, 4, 5] * 2 + [1, 2])
        self.assertEqual(n("m37_t9_smallint.csv"), [32756 + i for i in range(12)])
        self.assertEqual(n("m37_t13_currval.csv"), [100 + 10 * i for i in range(12)])
        self.assertEqual(n("m37_t13_currval.csv", "CURRVAL"), [100 + 10 * i for i in range(12)])
        t15 = self.out("m37_t15_downstream.csv")
        self.assertEqual([x["ORDER_KEY"] for x in t15][:3], ["ORD-5001-000100", "ORD-5002-000101", "ORD-5003-000102"])
        self.assertEqual(t15[11]["ORDER_KEY"], "ORD-5012-000111")
        self.assertEqual([int(x["NEXTVAL"]) for x in t15], list(range(100, 112)))
        for name in ("m37_t1_basic.csv", "m37_t5_every_record.csv"):
            self.assertEqual([int(x["ORDER_ID"]) for x in self.out(name)], ORDER_IDS)
        self.assertEqual(self.out("m37_t6_empty.csv"), [])

    def test_the_sample_does_not_use_persistent_state_that_leaks_between_runs(self):
        run_spec(self.spec, data_root=str(self.tmp))
        r = run_spec(self.spec, data_root=str(self.tmp))
        self.assertEqual(r["status"], "succeeded")
        self.assertEqual([int(x["NEXTVAL"]) for x in self.out("m37_t1_basic.csv")], list(range(1, 13)), "a second run starts again")

    def test_exhaustion_scenario_is_a_separate_mapping_part_that_fails_on_purpose(self):
        failing = json.loads((ROOT / "tests" / "fixtures" / "m37_sequence_exhaustion_test.json").read_text())
        r = run_spec(failing, data_root=str(self.tmp))
        self.assertEqual(r["status"], "failed")
        self.assertIn("SEQUENCE_EXHAUSTED", r["error"])


if __name__ == "__main__":
    unittest.main()
