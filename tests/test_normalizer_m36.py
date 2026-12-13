"""M36 Normalizer: the operator, its validation, metadata, lineage, preview and the shipped test mapping, all against the REAL engine.
Expected results are written out here by hand (never taken from the engine's own output)."""
import copy, csv, json, shutil, subprocess, tempfile, unittest
from pathlib import Path

from engine import preview as pv
from engine.analysis import analyze_spec
from engine.lineage import trace_column
from engine.ops import SpecError
from engine.ops_normalizer import NormalizerOp, common_type
from engine.runner import run_spec
from engine.spec import ALL_OPS, build_plan
from tests.sample_files import SAMPLES, stage_sources

ROOT = Path(__file__).resolve().parent.parent
SKILL_FIELDS = ["EMP_ID", "EMP_NAME", "SKILL_1", "SKILL_2", "SKILL_3"]
SKILLS = [(101, "John", "Java", "Python", "SQL"), (102, "David", "Python", None, None), (103, "Sarah", "Java", "SQL", None),
          (104, "Michael", None, None, None), (105, "Priya", "Python", "Java", "Scala")]


def rows_of(fields, data):
    return [dict(zip(fields, r)) for r in data]


def cols(prefix, n, **kw):
    return [{"column": f"{prefix}_{i}", "occurrence": i, **kw} for i in range(1, n + 1)]


def group(name="SKILL", prefix="SKILL", n=3, **kw):
    return {"name": name, "output": name, "type": "auto", "enabled": True, "columns": cols(prefix, n), **kw}


def make(cfg, fields=SKILL_FIELDS, types=None):
    op = NormalizerOp("n1", cfg, {"params": {}})
    op.upstream_types = types or {}
    names = op.out_fields(list(fields))
    return op, names


def run(cfg, data, fields=SKILL_FIELDS, types=None):
    op, names = make(cfg, fields, types)
    batch = op.process(rows_of(fields, data))
    return names, [tuple(r[n] for n in names) for r in batch.rows], batch


def problems(cfg, fields=SKILL_FIELDS, types=None):
    try:
        make(cfg, fields, types)
    except SpecError as exc:
        return exc.messages
    return []


class Brief(unittest.TestCase):
    """The example of the brief, section 7.3."""

    def test_expected_output_of_the_brief(self):
        names, out, batch = run({"groups": [group()], "null_handling": "skip", "empty_handling": "skip"}, SKILLS)
        self.assertEqual(names, ["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE"])
        self.assertEqual(out, [(101, "John", "Java", 1), (101, "John", "Python", 2), (101, "John", "SQL", 3), (102, "David", "Python", 1),
                               (103, "Sarah", "Java", 1), (103, "Sarah", "SQL", 2), (105, "Priya", "Python", 1), (105, "Priya", "Java", 2), (105, "Priya", "Scala", 3)])
        self.assertEqual(batch.rejected, [])
        self.assertFalse([r for r in out if r[0] == 104], "Michael (all NULL) gives no row")

    def test_phone_example_with_source_column_name(self):
        f = ["CUSTOMER_ID", "CUSTOMER_NAME", "PHONE_1", "PHONE_2", "PHONE_3"]
        data = [(101, "John", "9876543210", "9876543211", "9876543212"), (102, "David", "9123456780", None, None), (103, "Sarah", "9988776655", "9988776656", None)]
        cfg = {"groups": [group("PHONE", "PHONE", 3, output="PHONE_NUMBER")], "source_field": "PHONE_TYPE", "occurrence_field": ""}
        names, out, _ = run(cfg, data, f)
        self.assertEqual(names, ["CUSTOMER_ID", "CUSTOMER_NAME", "PHONE_NUMBER", "PHONE_TYPE"])
        self.assertEqual(out, [(101, "John", "9876543210", "PHONE_1"), (101, "John", "9876543211", "PHONE_2"), (101, "John", "9876543212", "PHONE_3"),
                               (102, "David", "9123456780", "PHONE_1"), (103, "Sarah", "9988776655", "PHONE_1"), (103, "Sarah", "9988776656", "PHONE_2")])

    def test_product_example_with_other_names(self):
        f = ["CUSTOMER_ID", "PRODUCT_1", "PRODUCT_2", "PRODUCT_3"]
        cfg = {"groups": [{"name": "PRODUCT", "output": "PRODUCT_CODE", "columns": cols("PRODUCT", 3)}], "occurrence_field": "OCCURRENCE_NUMBER"}
        names, out, _ = run(cfg, [(1, "A", "B", None)], f)
        self.assertEqual(names, ["CUSTOMER_ID", "PRODUCT_CODE", "OCCURRENCE_NUMBER"])
        self.assertEqual(out, [(1, "A", 1), (1, "B", 2)])

    def test_nothing_is_hardcoded_to_phone_or_skill(self):
        names, out, _ = run({"groups": [{"name": "Q", "output": "AMT", "columns": [{"column": "JAN"}, {"column": "FEB"}]}], "occurrence_field": "MONTH_NO"},
                            [("x", 1, 2)], ["K", "JAN", "FEB"])
        self.assertEqual((names, out), (["K", "AMT", "MONTH_NO"], [("x", 1, 1), ("x", 2, 2)]))


class NullsAndEmpties(unittest.TestCase):
    F = ["ID", "A_1", "A_2", "A_3"]
    D = [(1, "x", None, ""), (2, None, None, None), (3, "  ", "y", "")]

    def go(self, **cfg):
        return run({"groups": [group("A", "A", 3)], **cfg}, self.D, self.F)[1]

    def test_defaults_skip_null_empty_and_blank(self):
        self.assertEqual(self.go(), [(1, "x", 1), (3, "y", 2)])

    def test_emit_null_values(self):
        self.assertEqual(self.go(null_handling="emit"), [(1, "x", 1), (1, None, 2), (2, None, 1), (2, None, 2), (2, None, 3), (3, "y", 2)])

    def test_empty_text_kept(self):
        self.assertEqual(self.go(empty_handling="keep"), [(1, "x", 1), (1, "", 3), (3, "  ", 1), (3, "y", 2), (3, "", 3)])

    def test_empty_text_as_null(self):
        self.assertEqual(self.go(empty_handling="null"), [(1, "x", 1), (1, None, 3), (3, None, 1), (3, "y", 2), (3, None, 3)])

    def test_blank_as_value(self):
        self.assertEqual(self.go(blank_handling="as_value"), [(1, "x", 1), (3, "  ", 1), (3, "y", 2)])

    def test_all_null_record_drops_or_keeps_one(self):
        self.assertFalse([r for r in self.go() if r[0] == 2])
        kept = run({"groups": [group("A", "A", 3)], "empty_record": "keep_one"}, self.D, self.F)[1]
        self.assertIn((2, None, None), kept)
        self.assertEqual(len(kept), 3)

    def test_one_populated_occurrence(self):
        self.assertEqual(run({"groups": [group("A", "A", 3)]}, [(9, None, "only", None)], self.F)[1], [(9, "only", 2)])

    def test_zero_is_a_value_not_empty(self):
        self.assertEqual(run({"groups": [group("A", "A", 2)]}, [(1, 0, False)], ["ID", "A_1", "A_2"])[1], [(1, 0, 1), (1, False, 2)])


class Occurrence(unittest.TestCase):
    F = ["ID", "A_1", "A_2", "A_3"]

    def test_position_keeps_the_configured_number(self):
        self.assertEqual(run({"groups": [group("A", "A", 3)]}, [(1, None, "b", "c")], self.F)[1], [(1, "b", 2), (1, "c", 3)])

    def test_sequence_counts_written_values(self):
        self.assertEqual(run({"groups": [group("A", "A", 3)], "occurrence_numbering": "sequence"}, [(1, None, "b", "c")], self.F)[1], [(1, "b", 1), (1, "c", 2)])

    def test_custom_numbers_and_order_by_occurrence(self):
        g = {"name": "A", "output": "A", "columns": [{"column": "A_1", "occurrence": 30}, {"column": "A_2", "occurrence": 10}, {"column": "A_3", "occurrence": 20}]}
        self.assertEqual(run({"groups": [g]}, [(1, "p", "q", "r")], self.F)[1], [(1, "q", 10), (1, "r", 20), (1, "p", 30)])

    def test_default_occurrence_is_the_position_in_the_list(self):
        g = {"name": "A", "output": "A", "columns": ["A_3", "A_1"]}
        names, out, _ = run({"groups": [g]}, [(1, "p", None, "r")], self.F)
        self.assertEqual(names, ["ID", "A_2", "A", "OCCURRENCE"])       # A_2 is not repeating here: an ordinary field
        self.assertEqual(out, [(1, None, "r", 1), (1, None, "p", 2)])

    def test_disabled_column_is_carried_over_as_an_ordinary_field(self):
        g = group("A", "A", 3)
        g["columns"][1]["enabled"] = False
        names, out, _ = run({"groups": [g]}, [(1, "p", "q", "r")], self.F)
        self.assertEqual(names, ["ID", "A_2", "A", "OCCURRENCE"])
        self.assertEqual(out, [(1, "q", "p", 1), (1, "q", "r", 3)])

    def test_maximum_configured_occurrences(self):
        n = 200
        f = ["ID"] + [f"V_{i}" for i in range(1, n + 1)]
        names, out, _ = run({"groups": [{"name": "V", "output": "V", "columns": cols("V", n)}]}, [tuple([1] + list(range(1, n + 1)))], f)
        self.assertEqual(len(out), n)
        self.assertEqual(out[-1], (1, n, n))


class MultipleGroups(unittest.TestCase):
    F = ["EMP_ID", "EMP_NAME", "SKILL_1", "SKILL_2", "CERT_1", "CERT_2"]
    D = [(1, "John", "Java", "Python", "AWS", "Azure"), (2, "Asha", "Go", None, "GCP", None), (3, "Ravi", None, None, "AWS", "Azure")]
    G = [group("SKILL", "SKILL", 2), group("CERT", "CERT", 2)]

    def test_sequential_is_the_sum_never_a_product(self):
        names, out, _ = run({"groups": self.G, "multi_group": "sequential", "group_field": "GROUP_NAME"}, self.D, self.F)
        self.assertEqual(names, ["EMP_ID", "EMP_NAME", "SKILL", "CERT", "GROUP_NAME", "OCCURRENCE"])
        self.assertEqual(out, [(1, "John", "Java", None, "SKILL", 1), (1, "John", "Python", None, "SKILL", 2), (1, "John", None, "AWS", "CERT", 1), (1, "John", None, "Azure", "CERT", 2),
                               (2, "Asha", "Go", None, "SKILL", 1), (2, "Asha", None, "GCP", "CERT", 1),
                               (3, "Ravi", None, "AWS", "CERT", 1), (3, "Ravi", None, "Azure", "CERT", 2)])
        self.assertEqual(len([r for r in out if r[0] == 1]), 4, "2 skills + 2 certs = 4 rows, not 2 x 2 = 4 by accident: employee 3 below proves it")
        self.assertEqual(len([r for r in out if r[0] == 3]), 2, "0 skills + 2 certs = 2 rows; a product would give 0")

    def test_aligned_zips_by_row_number(self):
        names, out, _ = run({"groups": self.G, "multi_group": "align", "occurrence_field": "ROW_NO"}, self.D, self.F)
        self.assertEqual(names, ["EMP_ID", "EMP_NAME", "SKILL", "CERT", "ROW_NO"])
        self.assertEqual(out, [(1, "John", "Java", "AWS", 1), (1, "John", "Python", "Azure", 2), (2, "Asha", "Go", "GCP", 1), (3, "Ravi", None, "AWS", 1), (3, "Ravi", None, "Azure", 2)])

    def test_aligned_rows_are_the_longest_group(self):
        f = ["ID", "A_1", "A_2", "A_3", "B_1"]
        _, out, _ = run({"groups": [group("A", "A", 3), group("B", "B", 1)], "multi_group": "align"}, [(1, "a1", "a2", "a3", "b1")], f)
        self.assertEqual(out, [(1, "a1", "b1", 1), (1, "a2", None, 2), (1, "a3", None, 3)])

    def test_groups_can_share_one_output_field_in_sequential_mode(self):
        names, out, _ = run({"groups": [{**group("SKILL", "SKILL", 2), "output": "ITEM"}, {**group("CERT", "CERT", 2), "output": "ITEM"}], "group_field": "KIND"}, self.D[:1], self.F)
        self.assertEqual(names, ["EMP_ID", "EMP_NAME", "ITEM", "KIND", "OCCURRENCE"])
        self.assertEqual([r[2:] for r in out], [("Java", "SKILL", 1), ("Python", "SKILL", 2), ("AWS", "CERT", 1), ("Azure", "CERT", 2)])

    def test_group_identifier_can_differ_from_the_name(self):
        g = [{**group("SKILL", "SKILL", 2), "group_id": "S"}, {**group("CERT", "CERT", 2), "group_id": "C"}]
        _, out, _ = run({"groups": g, "group_field": "K"}, self.D[:1], self.F)
        self.assertEqual([r[4] for r in out], ["S", "S", "C", "C"])

    def test_disabled_group_is_left_alone(self):
        g = [group("SKILL", "SKILL", 2), {**group("CERT", "CERT", 2), "enabled": False}]
        names, out, _ = run({"groups": g}, self.D[:1], self.F)
        self.assertEqual(names, ["EMP_ID", "EMP_NAME", "CERT_1", "CERT_2", "SKILL", "OCCURRENCE"])
        self.assertEqual(out, [(1, "John", "AWS", "Azure", "Java", 1), (1, "John", "AWS", "Azure", "Python", 2)])


class Datatypes(unittest.TestCase):
    F = ["ID", "S_1", "S_2"]

    def test_explicit_type_converts(self):
        _, out, _ = run({"groups": [{**group("S", "S", 2), "type": "integer"}]}, [(1, "90", "85")], self.F)
        self.assertEqual(out, [(1, 90, 1), (1, 85, 2)])

    def test_unconvertible_value_rejects_the_whole_input_record(self):
        _, out, batch = run({"groups": [{**group("S", "S", 2), "type": "integer"}]}, [(1, "90", "x"), (2, "5", "6")], self.F)
        self.assertEqual(out, [(2, 5, 1), (2, 6, 2)])
        self.assertEqual(len(batch.rejected), 1)
        self.assertEqual(batch.rejected[0][1], "NORMALIZER_ERROR")
        self.assertIn("S_2", batch.rejected[0][2])

    def test_unconvertible_value_can_become_null(self):
        op, _ = make({"groups": [{**group("S", "S", 2), "type": "integer"}], "on_error": "null"}, self.F)
        b = op.process(rows_of(self.F, [(1, "90", "x")]))
        self.assertEqual([r["S"] for r in b.rows], [90, None])
        self.assertEqual(op.details["values_set_to_null_after_failed_conversion"], 1)

    def test_auto_type_is_the_common_type_and_reaches_downstream(self):
        op, names = make({"groups": [group("S", "S", 2)]}, self.F, {"ID": "integer", "S_1": "integer", "S_2": "decimal"})
        self.assertEqual(op.out_type_map, {"ID": "integer", "S": "decimal", "OCCURRENCE": "integer"})

    def test_incompatible_auto_types_are_refused(self):
        msgs = problems({"groups": [group("S", "S", 2)]}, self.F, {"S_1": "integer", "S_2": "string"})
        self.assertTrue(any("do not fit together" in m and "choose an output datatype" in m for m in msgs), msgs)

    def test_incompatible_types_are_fine_with_an_explicit_type(self):
        self.assertEqual(problems({"groups": [{**group("S", "S", 2), "type": "string"}]}, self.F, {"S_1": "integer", "S_2": "string"}), [])

    def test_common_type_rule(self):
        self.assertEqual(common_type(["integer", "float"])[0], "float")
        self.assertEqual(common_type(["integer", "decimal"])[0], "decimal")
        self.assertEqual(common_type(["date", "date"])[0], "date")
        self.assertIsNone(common_type(["date", "integer"])[0])
        self.assertEqual(common_type([]), (None, None))

    def test_shared_output_with_different_types_is_refused(self):
        g = [{**group("A", "A", 2), "output": "X", "type": "integer"}, {**group("B", "B", 2), "output": "X", "type": "string"}]
        self.assertTrue(any("shared with another group" in m for m in problems({"groups": g}, ["A_1", "A_2", "B_1", "B_2"])))


class Validation(unittest.TestCase):
    def has(self, cfg, text, fields=SKILL_FIELDS, types=None):
        msgs = problems(cfg, fields, types)
        self.assertTrue(any(text in m for m in msgs), f"expected {text!r} in {msgs}")

    def test_no_group(self):
        self.has({"groups": []}, "no repeating group is configured")

    def test_groups_missing_or_not_a_list(self):
        self.has({}, "config.groups must be a list")
        self.has({"groups": "x"}, "config.groups must be a list")

    def test_group_without_columns(self):
        self.has({"groups": [{"name": "A", "output": "A", "columns": []}]}, "has no input columns")

    def test_nonexistent_column(self):
        self.has({"groups": [{"name": "A", "columns": [{"column": "NOPE"}]}]}, "'NOPE' does not exist upstream")

    def test_missing_column_can_be_ignored(self):
        names, out, _ = run({"groups": [{"name": "A", "columns": [{"column": "SKILL_1"}, {"column": "NOPE"}]}], "missing_columns": "ignore"}, SKILLS[:1])
        self.assertEqual(names, ["EMP_ID", "EMP_NAME", "SKILL_2", "SKILL_3", "A", "OCCURRENCE"])
        self.assertEqual(out, [(101, "John", "Python", "SQL", "Java", 1)])

    def test_duplicate_column_across_groups(self):
        self.has({"groups": [group("A", "SKILL", 2), group("B", "SKILL", 2)]}, "assigned to both group 'A' and group 'B'")

    def test_duplicate_column_inside_a_group(self):
        self.has({"groups": [{"name": "A", "columns": [{"column": "SKILL_1", "occurrence": 1}, {"column": "SKILL_1", "occurrence": 2}]}]}, "listed more than once")

    def test_duplicate_group_name(self):
        self.has({"groups": [group("A", "SKILL", 1), {**group("A", "SKILL", 3)}]}, "configured more than once")

    def test_invalid_names(self):
        self.has({"groups": [{"name": "1A", "columns": cols("SKILL", 2)}]}, "group name must be a valid name")
        self.has({"groups": [{"name": "A", "output": "bad name", "columns": cols("SKILL", 2)}]}, "output field 'bad name' is not a valid name")
        self.has({"groups": [group()], "occurrence_field": "x y"}, "occurrence_field 'x y' is not a valid name")

    def test_occurrence_rules(self):
        for bad in (0, -1, 1.5, "a", True):
            self.has({"groups": [{"name": "A", "columns": [{"column": "SKILL_1", "occurrence": bad}]}]}, "must be a whole number of 1 or more")
        self.has({"groups": [{"name": "A", "columns": [{"column": "SKILL_1", "occurrence": 2}, {"column": "SKILL_2", "occurrence": 2}]}]}, "occurrence numbers must be unique")

    def test_conflicting_output_names(self):
        self.has({"groups": [{"name": "A", "output": "EMP_ID", "columns": cols("SKILL", 2)}]}, "used twice in the output")
        self.has({"groups": [group()], "occurrence_field": "skill"}, "used twice in the output")        # ignoring upper / lower case
        self.has({"groups": [group()], "group_field": "OCCURRENCE"}, "used twice in the output")

    def test_aligned_groups_need_distinct_outputs_and_no_group_or_source_field(self):
        f = ["A_1", "B_1"]
        g = [{"name": "A", "output": "X", "columns": [{"column": "A_1"}]}, {"name": "B", "output": "X", "columns": [{"column": "B_1"}]}]
        self.has({"groups": g, "multi_group": "align"}, "aligned groups need different output fields", f)
        two = [group("A", "A", 1), group("B", "B", 1)]
        self.has({"groups": two, "multi_group": "align", "group_field": "G"}, "group_field cannot be used when several groups are aligned", f)
        self.has({"groups": two, "multi_group": "align", "source_field": "S"}, "source_field cannot be used when several groups are aligned", f)
        self.has({"groups": two, "multi_group": "align", "occurrence_numbering": "position"}, "'position' is not possible", f)

    def test_unknown_option_values(self):
        for key in ("multi_group", "null_handling", "empty_handling", "blank_handling", "empty_record", "missing_columns", "on_error", "occurrence_numbering"):
            self.has({"groups": [group()], key: "nonsense"}, f"config.{key} must be one of")

    def test_keep_rules(self):
        self.has({"groups": [group()], "keep": ["NOPE"]}, "kept field 'NOPE' does not exist")
        self.has({"groups": [group()], "keep": ["SKILL_1"]}, "also a repeating column")
        names, out, _ = run({"groups": [group()], "keep": ["EMP_ID"]}, SKILLS[:1])
        self.assertEqual(names, ["EMP_ID", "SKILL", "OCCURRENCE"])

    def test_every_group_disabled(self):
        self.has({"groups": [{**group(), "enabled": False}]}, "every repeating group is disabled")

    def test_all_messages_carry_the_node_id(self):
        self.assertTrue(all(m.startswith("[n1] ") for m in problems({"groups": []})))

    def test_no_group_has_to_be_named_like_the_brief(self):
        self.assertEqual(problems({"groups": [{"name": "ANYTHING_AT_ALL", "output": "X", "columns": cols("SKILL", 3)}]}), [])


class RunnerAndPlan(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        stage_sources(self.tmp, "m36_normalizer_skills.csv")

    def spec(self, cfg, n=None):
        return {"spec_version": "1.0", "mapping_id": "t", "settings": {"error_policy": "reject", "rejects_path": "target_files/rej.csv"},
                "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/m36_normalizer_skills.csv", "schema": {"EMP_ID": "integer"}}},
                          {"id": "n", "type": "normalizer", "config": cfg},
                          {"id": "t", "type": "csv_target", "config": {"path": "target_files/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "n.in"}, {"from": "n.out", "to": "t.in"}]}

    def test_run_counts_are_balanced_and_reported(self):
        r = run_spec(self.spec({"groups": [group()]}), data_root=str(self.tmp))
        self.assertEqual(r["status"], "succeeded")
        st = r["nodes"]["n"]
        self.assertEqual((st["rows_in"], st["rows_out"], st["rejected"]), (5, 9, 0))
        self.assertEqual(st["details"], {"values_written": 9, "values_skipped": 6, "records_without_output": 1})
        self.assertTrue(st["balanced"] and r["balanced"])
        self.assertEqual(r["targets"]["t"]["rows_written"], 9)

    def test_small_batches_give_the_same_result(self):
        r = run_spec(self.spec({"groups": [group()]}), data_root=str(self.tmp), batch_size=1)
        self.assertEqual(r["nodes"]["n"]["rows_out"], 9)
        self.assertTrue(r["balanced"])

    def test_invalid_configuration_stops_the_run_before_it_starts(self):
        r = run_spec(self.spec({"groups": []}), data_root=str(self.tmp))
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["phase"], "validation")
        self.assertTrue(any("no repeating group is configured" in m for m in r["validation_errors"]), r["validation_errors"])
        self.assertFalse((self.tmp / "target_files" / "o.csv").exists(), "nothing was written")

    def test_plan_has_the_fields_and_types_for_downstream_nodes(self):
        plan = build_plan(self.spec({"groups": [group()]}), str(self.tmp))
        self.assertEqual(plan.fields["n"], ["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE"])
        self.assertEqual(plan.types["n"], {"EMP_ID": "integer", "EMP_NAME": "string", "SKILL": "string", "OCCURRENCE": "integer"})

    def test_downstream_expression_can_use_the_generated_fields_and_a_wrong_one_is_reported(self):
        spec = self.spec({"groups": [group()]})
        spec["nodes"].insert(2, {"id": "e", "type": "expression", "config": {"outputs": [{"name": "X", "expr": "SKILL || '-' || OCCURRENCE", "type": "string"}]}})
        spec["edges"] = [{"from": "s.out", "to": "n.in"}, {"from": "n.out", "to": "e.in"}, {"from": "e.out", "to": "t.in"}]
        self.assertTrue(analyze_spec(spec, str(self.tmp))["valid"])
        spec["nodes"][2]["config"]["outputs"][0]["expr"] = "SKILL_1"       # a repeating column no longer exists after the Normalizer
        res = analyze_spec(spec, str(self.tmp))
        self.assertFalse(res["valid"])
        self.assertTrue(any("SKILL_1" in m for m in res["errors"]), res["errors"])

    def test_an_unlinked_normalizer_node_with_missing_input_is_reported_not_crashed(self):
        spec = self.spec({"groups": [group()]})
        spec["edges"] = [{"from": "n.out", "to": "t.in"}]
        res = analyze_spec(spec, str(self.tmp))
        self.assertFalse(res["valid"])

    def test_large_input_streams(self):
        op, _ = make({"groups": [group()]})
        total = 0
        for start in range(0, 100_000, 1000):
            b = op.process([dict(zip(SKILL_FIELDS, (i, "n", "a", None, "c"))) for i in range(start, start + 1000)])
            total += len(b.rows)
        self.assertEqual(total, 200_000)
        self.assertEqual(op.rows_done, 100_000)
        self.assertTrue(op.balanced({"rows_in": 100_000, "rows_out": 200_000, "rejected": 0}))


class Preview(unittest.TestCase):
    def test_preview_uses_the_same_semantics_as_the_run(self):
        spec = json.loads((SAMPLES / "m36_normalizer_test_mapping.json").read_text())
        p = pv.preview_node(spec, "nrm_t1_skills", data_root=str(SAMPLES))
        self.assertTrue(p["ok"], p)
        out = p["outputs"][0]
        self.assertEqual([c["name"] for c in out["columns"]], ["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE"])
        self.assertEqual(out["row_count"], 9)
        self.assertEqual([(r["EMP_ID"], r["SKILL"], r["OCCURRENCE"]) for r in out["rows"]][:4], [(101, "Java", 1), (101, "Python", 2), (101, "SQL", 3), (102, "Python", 1)])
        self.assertEqual(p["inputs"][0]["row_count"], 5)


class Lineage(unittest.TestCase):
    def test_output_value_is_derived_from_the_repeating_columns(self):
        spec = json.loads((SAMPLES / "m36_normalizer_test_mapping.json").read_text())
        lin = trace_column(spec, "tgt_t3_sequential", "CERT")
        froms = {e["from_port"] for e in lin["edges"] if e["to_node"] == "nrm_t3_sequential"}
        self.assertEqual(froms, {"o:out:CERT_1", "o:out:CERT_2"})

    def test_kept_field_passes_through(self):
        spec = json.loads((SAMPLES / "m36_normalizer_test_mapping.json").read_text())
        lin = trace_column(spec, "tgt_t1_skills", "EMP_NAME")
        self.assertEqual([n["id"] for n in lin["nodes"]], ["src_skills", "nrm_t1_skills", "tgt_t1_skills"])


class ShippedTestMapping(unittest.TestCase):
    """samples/m36_normalizer_test_mapping.json run for real; every output file compared with the expected rows written here."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        stage_sources(cls.tmp)
        spec = json.loads((SAMPLES / "m36_normalizer_test_mapping.json").read_text())
        cls.result = run_spec(spec, data_root=str(cls.tmp))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def out(self, name):
        with open(self.tmp / "target_files" / f"m36_{name}.csv", newline="") as fh:
            return list(csv.reader(fh))

    def test_run_finished_with_one_intended_reject(self):
        self.assertIn(self.result["status"], ("succeeded", "succeeded_with_warnings"))
        self.assertEqual(self.result["rejected_total"], 1)
        self.assertTrue(self.result["balanced"])

    def test_t1_brief(self):
        self.assertEqual(self.out("t1_skills"), [["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE"], ["101", "John", "Java", "1"], ["101", "John", "Python", "2"], ["101", "John", "SQL", "3"],
            ["102", "David", "Python", "1"], ["103", "Sarah", "Java", "1"], ["103", "Sarah", "SQL", "2"], ["105", "Priya", "Python", "1"], ["105", "Priya", "Java", "2"], ["105", "Priya", "Scala", "3"]])

    def test_t1b_downstream_expression_sees_the_generated_fields(self):
        rows = self.out("t1b_expression")
        self.assertEqual(rows[0], ["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE", "SKILL_LENGTH"])
        self.assertEqual([r[4] for r in rows[1:]], ["4", "6", "3", "6", "4", "3", "6", "4", "5"])

    def test_t2_phones(self):
        self.assertEqual(self.out("t2_phones"), [["CUSTOMER_ID", "CUSTOMER_NAME", "PHONE_NUMBER", "PHONE_TYPE"], ["101", "John", "9876543210", "PHONE_1"], ["101", "John", "9876543211", "PHONE_2"],
            ["101", "John", "9876543212", "PHONE_3"], ["102", "David", "9123456780", "PHONE_1"], ["103", "Sarah", "9988776655", "PHONE_1"], ["103", "Sarah", "9988776656", "PHONE_2"]])

    def test_t3_sequential_groups(self):
        self.assertEqual(self.out("t3_sequential"), [["EMP_ID", "EMP_NAME", "SKILL", "CERT", "GROUP_NAME", "OCCURRENCE"], ["1", "John", "Java", "", "SKILL", "1"], ["1", "John", "Python", "", "SKILL", "2"],
            ["1", "John", "", "AWS", "CERT", "1"], ["1", "John", "", "Azure", "CERT", "2"], ["2", "Asha", "Go", "", "SKILL", "1"], ["2", "Asha", "", "GCP", "CERT", "1"],
            ["3", "Ravi", "", "AWS", "CERT", "1"], ["3", "Ravi", "", "Azure", "CERT", "2"]])

    def test_t4_aligned_groups(self):
        self.assertEqual(self.out("t4_align"), [["EMP_ID", "EMP_NAME", "SKILL", "CERT", "ROW_NO"], ["1", "John", "Java", "AWS", "1"], ["1", "John", "Python", "Azure", "2"],
            ["2", "Asha", "Go", "GCP", "1"], ["3", "Ravi", "", "AWS", "1"], ["3", "Ravi", "", "Azure", "2"]])

    def test_t5_conversion_error_rejects_bob_only(self):
        self.assertEqual(self.out("t5_scores"), [["STUDENT_ID", "NAME", "SCORE", "ATTEMPT"], ["1", "Amy", "90", "1"], ["1", "Amy", "85", "2"], ["1", "Amy", "77", "3"], ["3", "Cy", "55", "1"]])
        with open(self.tmp / "target_files" / "m36_rejects.csv", newline="") as fh:
            rej = list(csv.DictReader(fh))
        self.assertEqual([(r["node"], r["code"]) for r in rej], [("nrm_t5_scores", "NORMALIZER_ERROR")])
        self.assertIn("Bob", rej[0]["row_json"])

    def test_t6_empty_text_is_kept_and_every_record_still_gives_rows(self):
        rows = self.out("t6_keep_empty")
        self.assertEqual(len(rows) - 1, 15)
        self.assertEqual([r[0] for r in rows[1:] if r[0] == "104"], ["104"] * 3)
        self.assertEqual([r[4] for r in rows[1:] if r[0] == "102"], ["6", "0", "0"], "the empty text has length 0 (a NULL would give an empty length)")


class DesignerModelRoundTrip(unittest.TestCase):
    """The canvas model (JavaScript) builds, saves, reloads and cleans a Normalizer node; the Python engine runs what it saved. Skipped without Node.js."""

    BUILD = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0', mapping_id: 'built_m36', settings: { error_policy: 'reject' } }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source', 60, 60), n = M.addNode(m, 'normalizer', 320, 60), e = M.addNode(m, 'expression', 580, 60), t = M.addNode(m, 'csv_target', 840, 60);
s.config = { path: 'source_files/m36_normalizer_skills.csv', schema: { EMP_ID: 'integer' } };
n.config = { ...n.config, groups: [{ name: 'SKILL', output: '', type: 'auto', enabled: true, columns: [{ column: 'SKILL_1', occurrence: '1' }, { column: 'SKILL_2' }, { column: '' }, { column: 'SKILL_3', occurrence: '3' }] }],
  group_field: '', source_field: '', description: '  ', keep_all: false };
e.config = { outputs: [{ name: 'LEN', expr: 'LENGTH(SKILL)', type: 'integer' }] };
t.config = { path: 'target_files/m36_model_out.csv', strategy: 'truncate_load', confirm_truncate: true };
for (const [a, b] of [[s, n], [n, e], [e, t]]) { const r = M.connect(m, a.id, b.id); if (!r.ok) throw new Error(r.reason); }
const spec = M.toSpec(m);
const again = M.toSpec(M.fromSpec(JSON.parse(JSON.stringify(spec))));
console.log(JSON.stringify({ spec, same: JSON.stringify(again) === JSON.stringify(spec), summary: M.summary(M.getNode(m, n.id)), id: n.id }));
"""

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_built_saved_reloaded_and_run(self):
        out = subprocess.run(["node", "--input-type=module", "-e", self.BUILD], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        res = json.loads(out.stdout)
        self.assertTrue(res["same"], "save -> load -> save gives the same mapping")
        self.assertTrue(res["id"].startswith("nrm"))
        cfg = next(n for n in res["spec"]["nodes"] if n["type"] == "normalizer")["config"]
        self.assertEqual(cfg["groups"][0]["columns"], [{"column": "SKILL_1", "occurrence": 1, "enabled": True}, {"column": "SKILL_2", "occurrence": 2, "enabled": True}, {"column": "SKILL_3", "occurrence": 3, "enabled": True}])
        self.assertEqual(cfg["groups"][0]["output"], "SKILL", "an empty output name becomes the group name")
        for gone in ("group_field", "source_field", "description", "keep_all"):
            self.assertNotIn(gone, cfg)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        stage_sources(tmp, "m36_normalizer_skills.csv")
        r = run_spec(res["spec"], data_root=str(tmp))
        self.assertEqual(r["nodes"][res["id"]]["rows_out"], 9)
        with open(tmp / "target_files" / "m36_model_out.csv", newline="") as fh:
            self.assertEqual(len(list(csv.reader(fh))) - 1, 9)


if __name__ == "__main__":
    unittest.main()
