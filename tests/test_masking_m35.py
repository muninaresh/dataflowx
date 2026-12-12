"""M35: Masking transformation. Algorithms (engine/masking.py), the operator (engine/ops_masking.py), the shipped sample mapping, security rules."""
import csv
import json
import os
import re
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from engine import masking as mk
from engine.ops import SpecError
from engine.runner import run_spec
from engine.spec import build_plan
from engine import preview, lineage, cli

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
KEY_ENV = "DFX_SECRET_M35_TEST_KEY"
os.environ[KEY_ENV] = "unit-test-key-0123456789abcdef"


def spec(rules, rows_csv="A\n1\n", schema=None, **cfg):
    return {"spec_version": "1.0", "nodes": [
        {"id": "s", "type": "csv_source", "config": {"path": "source_files/t.csv", "schema": schema or {}}},
        {"id": "m", "type": "masking", "config": {"rules": rules, **cfg}},
        {"id": "t", "type": "csv_target", "config": {"path": "target_files/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
        "edges": [{"from": "s.out", "to": "m.in"}, {"from": "m.out", "to": "t.in"}]}


class Env:
    def __init__(self, csv_text):
        self.dir = tempfile.TemporaryDirectory()
        (Path(self.dir.name) / "source_files").mkdir()
        (Path(self.dir.name) / "source_files" / "t.csv").write_text(csv_text, encoding="utf-8")

    def run(self, sp):
        res = run_spec(sp, data_root=self.dir.name)
        out = Path(self.dir.name) / "target_files" / "o.csv"
        rows = list(csv.DictReader(out.open(encoding="utf-8"))) if out.exists() else []
        return res, rows


def mask_rows(rules, rows, schema=None, fields=None, **cfg):
    """Run only the operator on in-memory rows. Returns (good rows, rejected)."""
    names = fields or list(rows[0])
    sp = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "x.csv", "schema": schema or {}}},
                                          {"id": "m", "type": "masking", "config": {"rules": rules, **cfg}}], "edges": [{"from": "s.out", "to": "m.in"}]}
    from engine.ops_masking import MaskingOp
    op = MaskingOp("m", {"rules": rules, **cfg}, {"params": {}, "data_root": "."})
    op.upstream_types = schema or {}
    op.out_fields(names)
    res = op.process(rows)
    return res.rows, res.rejected, op


class Algorithms(unittest.TestCase):
    def test_full(self):
        self.assertEqual(mk.full("John Smith", {}, None), "XXXXXXXXXX")
        self.assertEqual(mk.full("ab", {"char": "#", "length_mode": "fixed", "fixed_length": 5}, None), "#####")

    def test_partial(self):
        self.assertEqual(mk.partial("9876543210", {"keep_suffix": 4}, None), "XXXXXX3210")
        self.assertEqual(mk.partial("9876543210", {"keep_prefix": 2, "keep_suffix": 2, "char": "*"}, None), "98******10")
        self.assertEqual(mk.partial("123", {"keep_suffix": 4}, None), "XXX")          # too short: hide all, never show

    def test_char_replace(self):
        self.assertEqual(mk.char_replace("Hyderabad", {"char": "#", "target": "letters"}, None), "#########")
        self.assertEqual(mk.char_replace("AB-12 x", {"char": "*", "target": "digits"}, None), "AB-** x")
        self.assertEqual(mk.char_replace("a-b/c", {"char": "X", "target": "listed", "chars": "-/"}, None), "aXbXc")
        self.assertEqual(mk.char_replace("a-b/c", {"char": "X", "target": "except_listed", "chars": "-/"}, None), "X-X/X")
        self.assertEqual(mk.char_replace("aAbB", {"char": "X", "target": "listed", "chars": "a", "case_sensitive": False}, None), "XXbB")
        self.assertEqual(mk.char_replace("aAbB", {"char": "X", "target": "listed", "chars": "a"}, None), "XAbB")

    def test_random_integer_keeps_digits_and_differs(self):
        rng = mk.Randomness().for_value("c", 1)
        for v in (7, 10001, -4321, 999999999):
            for _ in range(50):
                out = mk.apply_changed("random", v, {}, rng, "integer")
                self.assertEqual(len(str(abs(out))), len(str(abs(v)))); self.assertNotEqual(out, v)
                self.assertEqual(out < 0, v < 0)
        self.assertTrue(all(5 <= mk.random_value(1, {"min": 5, "max": 7}, rng, "integer") <= 7 for _ in range(100)))

    def test_random_decimal_scale_and_bounds(self):
        rng = mk.Randomness().for_value("c", 1)
        for _ in range(50):
            out = mk.random_value(Decimal("125000.50"), {}, rng, "decimal")
            self.assertEqual(out.as_tuple().exponent, -2); self.assertEqual(len(str(int(out))), 6)
            b = mk.random_value(Decimal("1"), {"min": 10, "max": 20, "scale": 1}, rng, "decimal")
            self.assertTrue(Decimal(10) <= b <= Decimal(20) and b.as_tuple().exponent == -1)

    def test_random_date_within_bounds(self):
        rng = mk.Randomness().for_value("c", 1)
        for _ in range(100):
            d = mk.random_value(date(1990, 5, 15), {"min_date": "1960-01-01", "max_date": "1960-01-10"}, rng, "date")
            self.assertTrue(date(1960, 1, 1) <= d <= date(1960, 1, 10)); self.assertIs(type(d), date)
            ts = mk.random_value(datetime(1990, 5, 15, 1), {"min_date": "1960-01-01", "max_date": "1960-01-02"}, rng, "timestamp")
            self.assertIsInstance(ts, datetime)

    def test_random_text_charset_and_length(self):
        rng = mk.Randomness().for_value("c", "x")
        self.assertRegex(mk.random_value("abcdef", {"charset": "digits"}, rng, "string"), r"^\d{6}$")
        self.assertRegex(mk.random_value("abcdef", {"charset": "uppercase", "length_mode": "fixed", "fixed_length": 3}, rng, "string"), r"^[A-Z]{3}$")
        self.assertRegex(mk.random_value("a", {"charset": "custom", "custom_chars": "AB", "length_mode": "range", "min_length": 4, "max_length": 6}, rng, "string"), r"^[AB]{4,6}$")

    def test_format_preserving(self):
        rng = mk.Randomness().for_value("c", 1)
        e = mk.format_preserving("john.smith@gmail.com", {"format": "email"}, rng)
        self.assertRegex(e, r"^user\d{6}@example\.com$")
        self.assertTrue(mk.format_preserving("a@b.org", {"format": "email", "keep_domain": True}, rng).endswith("@b.org"))
        self.assertRegex(mk.format_preserving("+91 98765-43210", {"format": "phone"}, rng), r"^\+\d\d \d{5}-\d{5}$")
        p = mk.format_preserving("9876543210", {"format": "phone", "keep_suffix": 4}, rng); self.assertTrue(p.endswith("3210") and p[0] != "0" and len(p) == 10)
        self.assertRegex(mk.format_preserving("ABC-123456", {"format": "alphanumeric"}, rng), r"^[A-Z]{3}-\d{6}$")
        self.assertRegex(mk.format_preserving("1990-05-15", {"format": "date"}, rng), r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(mk.format_preserving("15/05/1990", {"format": "date", "date_format": "%d/%m/%Y"}, rng), r"^\d\d/\d\d/\d{4}$")
        d = mk.format_preserving(date(1990, 5, 15), {"format": "date", "max_shift_days": 3}, rng)
        self.assertTrue(0 < abs((d - date(1990, 5, 15)).days) <= 3)
        n = mk.format_preserving(Decimal("125000.50"), {"format": "numeric"}, rng, "decimal")
        self.assertIsInstance(n, Decimal); self.assertEqual(n.as_tuple().exponent, -2); self.assertEqual(len(str(int(n))), 6)
        self.assertIsInstance(mk.format_preserving(10001, {}, rng, "integer"), int)

    def test_format_errors_have_no_value(self):
        rng = mk.Randomness().for_value("c", 1)
        for bad, fmt in (("SECRET-not-mail", "email"), ("SECRET-not-date", "date")):
            with self.assertRaises(mk.MaskError) as cm:
                mk.format_preserving(bad, {"format": fmt}, rng)
            self.assertNotIn("SECRET", str(cm.exception))

    def test_deterministic_is_repeatable_keyed_and_column_scoped(self):
        a, b = mk.Randomness(b"k" * 20), mk.Randomness(b"k" * 20)
        other = mk.Randomness(b"z" * 20)
        f = lambda r, col: mk.apply("random", "john", {"charset": "alphanumeric", "length_mode": "fixed", "fixed_length": 20}, r.for_value(col, "john"), "string")
        self.assertEqual(f(a, "NAME"), f(b, "NAME"))
        self.assertNotEqual(f(a, "NAME"), f(other, "NAME"))
        self.assertNotEqual(f(a, "NAME"), f(a, "CITY"))
        self.assertNotEqual(f(mk.Randomness(), "NAME"), f(mk.Randomness(), "NAME"))   # non-deterministic differs
        with self.assertRaises(ValueError):
            mk.Randomness(b"short")

    def test_check_params(self):
        self.assertTrue(mk.check_params("partial", {}))                                    # nothing retained
        self.assertTrue(mk.check_params("partial", {"keep_suffix": -1}))
        self.assertTrue(mk.check_params("constant", {}))
        self.assertTrue(mk.check_params("constant", {"value": "abc"}, "integer"))
        self.assertFalse(mk.check_params("constant", {"value": "12.50"}, "decimal"))
        self.assertTrue(mk.check_params("full", {"char": "XY"}))
        self.assertTrue(mk.check_params("random", {"min": 9, "max": 1}))
        self.assertTrue(mk.check_params("random", {"min_date": "2000-01-01", "max_date": "1999-01-01"}))
        self.assertTrue(mk.check_params("random", {"charset": "custom"}))
        self.assertTrue(mk.check_params("full", {"keep_prefix": 3}), "a setting of another technique is reported, not ignored")
        self.assertTrue(mk.check_params("format_preserving", {"format": "nope"}))
        self.assertTrue(mk.check_params("char_replace", {"target": "listed"}))
        self.assertFalse(mk.check_params("null", {}))


class Operator(unittest.TestCase):
    def test_columns_order_types_and_in_place(self):
        rows = [{"ID": 1, "NAME": "John", "CITY": "Rome"}]
        good, rej, op = mask_rows([{"column": "NAME", "technique": "full"}], rows, {"ID": "integer", "NAME": "string", "CITY": "string"})
        self.assertEqual(list(good[0]), ["ID", "NAME", "CITY"]); self.assertEqual(good[0]["NAME"], "XXXX"); self.assertEqual(good[0]["CITY"], "Rome")
        self.assertEqual(op.out_type_map, {"ID": "integer", "NAME": "string", "CITY": "string"})

    def test_new_output_replaces_original_by_default_and_keep_original_option(self):
        rows = [{"A": "secret", "B": 2}]
        good, _, _ = mask_rows([{"column": "A", "technique": "full", "output": "A_M"}], rows)
        self.assertEqual(list(good[0]), ["A_M", "B"]); self.assertNotIn("secret", json.dumps(good))
        good, _, _ = mask_rows([{"column": "A", "technique": "full", "output": "A_M"}], rows, keep_original=True)
        self.assertEqual(list(good[0]), ["A", "A_M", "B"])

    def test_null_empty_handling(self):
        rows = [{"A": None, "B": ""}, {"A": "x", "B": "y"}]
        rules = [{"column": "A", "technique": "constant", "value": "C"}, {"column": "B", "technique": "random", "charset": "digits", "length_mode": "fixed", "fixed_length": 4}]
        good, _, _ = mask_rows(rules, rows)
        self.assertEqual((good[0]["A"], good[0]["B"]), (None, ""))
        good, _, _ = mask_rows(rules, rows, null_handling="mask", empty_handling="mask")
        self.assertEqual(good[0]["A"], "C"); self.assertRegex(good[0]["B"], r"^\d{4}$")
        good, _, _ = mask_rows([{"column": "A", "technique": "partial", "keep_suffix": 2}], rows, null_handling="mask", empty_handling="mask")
        self.assertIsNone(good[0]["A"])                                                # nothing to mask: stays NULL

    def test_null_technique_and_constant_typed(self):
        rows = [{"A": 5, "B": Decimal("9.99"), "C": date(2000, 1, 1)}]
        types = {"A": "integer", "B": "decimal", "C": "date"}
        good, _, op = mask_rows([{"column": "A", "technique": "null"}, {"column": "B", "technique": "constant", "value": "0.00"}, {"column": "C", "technique": "constant", "value": "1900-01-01"}], rows, types)
        self.assertEqual(good[0], {"A": None, "B": Decimal("0.00"), "C": date(1900, 1, 1)})
        self.assertEqual(op.out_type_map, {"A": "integer", "B": "decimal", "C": "date"})

    def test_text_technique_on_number_gives_string(self):
        good, _, op = mask_rows([{"column": "N", "technique": "partial", "keep_suffix": 2}], [{"N": 123456}], {"N": "integer"})
        self.assertEqual(good[0]["N"], "XXXX56"); self.assertEqual(op.out_type_map["N"], "string")

    def test_rule_condition_and_unknown_policy(self):
        rows = [{"C": "IN", "S": "secret1"}, {"C": "US", "S": "secret2"}, {"C": None, "S": "secret3"}]
        rule = [{"column": "S", "technique": "full", "condition": "C = 'IN'"}]
        good, _, _ = mask_rows(rule, rows)
        self.assertEqual([r["S"] for r in good], ["XXXXXXX", "secret2", "XXXXXXX"])     # unknown -> masked (safe default)
        good, _, _ = mask_rows(rule, rows, unknown_condition="keep")
        self.assertEqual([r["S"] for r in good], ["XXXXXXX", "secret2", "secret3"])

    def test_conditional_branches_and_otherwise(self):
        rule = [{"column": "ID", "technique": "conditional", "branches": [
            {"condition": "C = 'IN'", "technique": "partial", "keep_suffix": 2}, {"condition": "C = 'UK'", "technique": "constant", "value": "UK-ID"}],
            "otherwise": {"technique": "char_replace", "char": "*", "target": "digits"}}]
        good, _, _ = mask_rows(rule, [{"C": "IN", "ID": "AB1234"}, {"C": "UK", "ID": "ZZ99"}, {"C": "US", "ID": "US-55"}])
        self.assertEqual([r["ID"] for r in good], ["XXXX34", "UK-ID", "US-**"])
        keep = [{"column": "ID", "technique": "conditional", "branches": [{"condition": "C = 'IN'", "technique": "full"}]}]
        good, _, _ = mask_rows(keep, [{"C": "US", "ID": "visible"}])
        self.assertEqual(good[0]["ID"], "visible")                                      # no otherwise: kept, by explicit design

    def test_errors_reject_without_values(self):
        rows = [{"E": "SECRET-ONE", "ID": 1}, {"E": "ok@mail.com", "ID": 2}]
        good, rej, _ = mask_rows([{"column": "E", "technique": "format_preserving", "format": "email"}], rows)
        self.assertEqual(len(good), 1); self.assertEqual(len(rej), 1)
        row, code, msg = rej[0]
        self.assertEqual(code, "MASK_ERROR"); self.assertNotIn("SECRET", msg); self.assertEqual(row["E"], "***"); self.assertEqual(row["ID"], 1)
        good, rej, op = mask_rows([{"column": "E", "technique": "format_preserving", "format": "email"}], rows, on_error="null")
        self.assertEqual((len(good), good[0]["E"], op.details["mask_errors"]), (2, None, 1))

    def test_condition_error_is_generic(self):
        good, rej, _ = mask_rows([{"column": "S", "technique": "full", "condition": "TO_INTEGER(S) > 1"}], [{"S": "SECRET-text"}], on_error="null")
        self.assertEqual(len(rej), 1); self.assertNotIn("SECRET", rej[0][2]); self.assertNotIn("SECRET", json.dumps(rej[0][0]))

    def test_never_equals_original(self):
        good, _, _ = mask_rows([{"column": "D", "technique": "format_preserving", "format": "numeric"}], [{"D": "5"}] * 200)
        self.assertTrue(all(r["D"] != "5" for r in good))

    def test_details_have_no_values(self):
        _, _, op = mask_rows([{"column": "A", "technique": "full"}], [{"A": "SECRET"}])
        self.assertNotIn("SECRET", json.dumps(op.details)); self.assertEqual(op.details["masked_values"], 1)


class Validation(unittest.TestCase):
    def bad(self, rules, fields=("A", "B"), schema=None, **cfg):
        from engine.ops_masking import MaskingOp
        op = MaskingOp("m", {"rules": rules, **cfg}, {"params": {}})
        op.upstream_types = schema or {}
        with self.assertRaises(SpecError) as cm:
            op.out_fields(list(fields))
        return " | ".join(cm.exception.messages)

    def test_messages(self):
        self.assertIn("at least one enabled", self.bad([]))
        self.assertIn("at least one enabled", self.bad([{"column": "A", "technique": "full", "enabled": False}]))
        self.assertIn("does not exist upstream", self.bad([{"column": "Z", "technique": "full"}]))
        self.assertIn("already has a rule", self.bad([{"column": "A", "technique": "full"}, {"column": "A", "technique": "null"}]))
        self.assertIn("technique must be one of", self.bad([{"column": "A", "technique": "scramble"}]))
        self.assertIn("replacement value is required", self.bad([{"column": "A", "technique": "constant"}]))
        self.assertIn("not a valid integer", self.bad([{"column": "A", "technique": "constant", "value": "abc"}], schema={"A": "integer"}))
        self.assertIn("at least one character to retain", self.bad([{"column": "A", "technique": "partial"}]))
        self.assertIn("does not apply", self.bad([{"column": "A", "technique": "full", "keep_suffix": 2}]))
        self.assertIn("unknown field", self.bad([{"column": "A", "technique": "full", "condition": "NOPE = 1"}]))
        self.assertIn("condition", self.bad([{"column": "A", "technique": "full", "condition": "A = ("}]))
        self.assertIn("already exists upstream", self.bad([{"column": "A", "technique": "full", "output": "B"}]))
        self.assertIn("used by another rule", self.bad([{"column": "A", "technique": "full", "output": "X"}, {"column": "B", "technique": "full", "output": "X"}]))
        self.assertIn("valid name", self.bad([{"column": "A", "technique": "full", "output": "1 bad"}]))
        self.assertIn("at least one branch", self.bad([{"column": "A", "technique": "conditional"}]))
        self.assertIn("a condition is required", self.bad([{"column": "A", "technique": "conditional", "branches": [{"technique": "full"}]}]))
        self.assertIn("writes text", self.bad([{"column": "A", "technique": "full", "output_type": "integer"}], schema={"A": "integer"}))
        self.assertIn("data type mismatch", self.bad([{"column": "A", "technique": "full", "condition": "A > 'x'"}], schema={"A": "integer"}))
        self.assertIn("mode must be one of", self.bad([{"column": "A", "technique": "full"}], mode="x"))

    def test_deterministic_key_rules(self):
        r = [{"column": "A", "technique": "full"}]
        self.assertIn("needs a key", self.bad(r, mode="deterministic"))
        self.assertIn("never stored", self.bad(r, mode="deterministic", key_ref="my-literal-secret-value-123"))
        self.assertIn("is not set", self.bad(r, mode="deterministic", key_ref="env:DFX_SECRET_NOT_THERE_XYZ"))
        self.assertIn("only applies to deterministic", self.bad(r, key_ref=f"env:{KEY_ENV}"))
        os.environ["DFX_SECRET_M35_SHORT"] = "short"
        self.assertIn("too short", self.bad(r, mode="deterministic", key_ref="env:DFX_SECRET_M35_SHORT"))

    def test_deterministic_end_to_end(self):
        r = [{"column": "A", "technique": "random", "charset": "alphanumeric", "length_mode": "fixed", "fixed_length": 12}]
        g1, _, _ = mask_rows(r, [{"A": "x"}, {"A": "x"}, {"A": "y"}], mode="deterministic", key_ref=f"env:{KEY_ENV}")
        g2, _, _ = mask_rows(r, [{"A": "x"}], mode="deterministic", key_ref=f"env:{KEY_ENV}")
        self.assertEqual(g1[0]["A"], g1[1]["A"]); self.assertEqual(g1[0]["A"], g2[0]["A"]); self.assertNotEqual(g1[0]["A"], g1[2]["A"])


class MappingLevel(unittest.TestCase):
    def test_runs_in_a_mapping_and_balances(self):
        env = Env("A,B\nhello,1\n,2\nworld,3\n")
        res, rows = env.run(spec([{"column": "A", "technique": "full"}], schema={"B": "integer"}))
        self.assertEqual(res["status"], "succeeded"); self.assertTrue(res["balanced"])
        self.assertEqual([r["A"] for r in rows], ["XXXXX", "", "XXXXX"]); self.assertEqual([r["B"] for r in rows], ["1", "2", "3"])

    def test_downstream_expression_sees_masked_output_and_types(self):
        env = Env("A\nsecret\n")
        sp = spec([{"column": "A", "technique": "partial", "keep_suffix": 2, "output": "A_M"}])
        sp["nodes"].insert(2, {"id": "e", "type": "expression", "config": {"outputs": [{"name": "L", "expr": "LENGTH(A_M)", "type": "integer"}]}})
        sp["edges"] = [{"from": "s.out", "to": "m.in"}, {"from": "m.out", "to": "e.in"}, {"from": "e.out", "to": "t.in"}]
        res, rows = env.run(sp)
        self.assertEqual(res["status"], "succeeded"); self.assertEqual(rows, [{"A_M": "XXXXet", "L": "6"}])
        sp["nodes"][2]["config"]["outputs"][0]["expr"] = "LENGTH(A)"       # the original column is gone downstream
        res, _ = env.run(sp)
        self.assertEqual(res["status"], "failed"); self.assertIn("unknown field", " ".join(res["validation_errors"]))

    def test_rejects_file_and_samples_never_contain_originals(self):
        env = Env("E\nTOPSECRET-bad\nok@x.com\n")
        sp = spec([{"column": "E", "technique": "format_preserving", "format": "email"}])
        sp["settings"] = {"error_policy": "reject", "rejects_path": "target_files/rej.csv"}
        res, rows = env.run(sp)
        self.assertEqual(res["rejected_total"], 1)
        blob = (Path(env.dir.name) / "target_files" / "rej.csv").read_text() + json.dumps(res)
        self.assertNotIn("TOPSECRET", blob)

    def test_error_policy_fail_message_has_no_value(self):
        env = Env("E\nTOPSECRET-bad\n")
        sp = spec([{"column": "E", "technique": "format_preserving", "format": "email"}]); sp["settings"] = {"error_policy": "fail"}
        res, _ = env.run(sp)
        self.assertNotIn("TOPSECRET", json.dumps(res))

    def test_config_holds_no_input_data(self):
        sample = json.loads((SAMPLES / "m35_masking_transformation_test.json").read_text())
        text = json.dumps([n["config"] for n in sample["nodes"] if n["type"] == "masking"])
        for line in list(csv.reader((SAMPLES / "source_files" / "m35_masking_customers.csv").open()))[1:]:
            for v in line[1:9]:
                if len(v) > 4:
                    self.assertNotIn(v, text)

    def test_preview_hides_input_values_and_types_flow(self):
        sample = json.loads((SAMPLES / "m35_masking_transformation_test.json").read_text())
        r = preview.preview_node(sample, "msk_t1_all_techniques", data_root=str(SAMPLES))
        self.assertTrue(r["ok"])
        self.assertNotIn("john.smith", json.dumps(r["inputs"])); self.assertNotIn("John Smith", json.dumps(r["inputs"]))
        self.assertNotIn("John Smith", json.dumps(r["outputs"]))
        down = preview.preview_node(sample, "exp_t1_check", data_root=str(SAMPLES))
        self.assertNotIn("John Smith", json.dumps(down["inputs"]))

    def test_lineage(self):
        sample = json.loads((SAMPLES / "m35_masking_transformation_test.json").read_text())
        out = lineage.trace_column(sample, "tgt_t2_output_columns", "MASKED_NAME")
        self.assertEqual(out["status"], "resolved"); self.assertIn("irreversibly masked", " ".join(x["text"] for x in out["explanation"]))
        self.assertIn("CUSTOMER_NAME", " ".join(x["text"] for x in out["explanation"]))

    def test_cli_runs_sample(self):
        with tempfile.TemporaryDirectory() as d:
            import shutil
            shutil.copytree(SAMPLES / "source_files", Path(d) / "source_files")
            self.assertEqual(cli.main(["run", str(SAMPLES / "m35_masking_transformation_test.json"), "--data-root", d]), 0)   # exit code 0: the run finished (scenario t5 rejects two rows on purpose)


class SampleMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        import shutil
        shutil.copytree(SAMPLES / "source_files", Path(cls.dir.name) / "source_files")
        cls.sp = json.loads((SAMPLES / "m35_masking_transformation_test.json").read_text())
        cls.res = run_spec(cls.sp, data_root=cls.dir.name)

    def out(self, name):
        return list(csv.DictReader((Path(self.dir.name) / "target_files" / name).open(encoding="utf-8")))

    def test_run(self):
        self.assertEqual(self.res["status"], "succeeded_with_warnings"); self.assertTrue(self.res["balanced"]); self.assertEqual(self.res["rejected_total"], 2)

    def test_t1_every_technique(self):
        rows, src = self.out("m35_t1_all_techniques.csv"), list(csv.DictReader((SAMPLES / "source_files" / "m35_masking_customers.csv").open()))
        self.assertEqual(len(rows), 6)
        r = rows[0]
        self.assertTrue(900000 <= int(r["CUSTOMER_ID"]) <= 999999); self.assertEqual(r["CUSTOMER_NAME"], "X" * 10)
        self.assertRegex(r["EMAIL"], r"^user\d{6}@example\.com$"); self.assertEqual(r["PHONE_NUMBER"], "XXXXXX3210"); self.assertEqual(r["ACCOUNT_NUMBER"], "XXXXXXXX9012")
        self.assertEqual(r["SALARY"], "50000.00"); self.assertTrue("1960-01-01" <= r["DATE_OF_BIRTH"] <= "2000-12-31"); self.assertEqual(r["CITY"], "#" * 9)
        self.assertRegex(r["NATIONAL_ID"], r"^[A-Z]{3}\d{9}$")                       # India branch: format preserving
        self.assertRegex(rows[2]["NATIONAL_ID"], r"^USA\*{9}$")                        # otherwise branch: digits replaced
        self.assertEqual(r["NAME_LENGTH"], "10"); self.assertEqual(r["EMAIL_DOMAIN"], "example.com"); self.assertEqual(r["PHONE_VISIBLE"], "3210")
        self.assertEqual(rows[5]["CUSTOMER_NAME"], ""); self.assertEqual(rows[5]["EMAIL"], "")      # NULL stays NULL
        blob = "\n".join(Path(self.dir.name, "target_files", "m35_t1_all_techniques.csv").read_text().splitlines()[1:])
        for s in src:
            for col in ("CUSTOMER_NAME", "EMAIL", "PHONE_NUMBER", "ACCOUNT_NUMBER", "CITY", "NATIONAL_ID"):
                if s[col]:
                    self.assertNotIn(s[col], blob, f"original {col} reached the target")

    def test_t2_outputs_replace_columns(self):
        rows = self.out("m35_t2_output_columns.csv")
        self.assertEqual(list(rows[0]), ["CUSTOMER_ID", "MASKED_NAME", "EMAIL", "MASKED_PHONE", "ACCOUNT_NUMBER", "MASKED_SALARY", "DATE_OF_BIRTH", "CITY", "NATIONAL_ID", "COUNTRY"])
        self.assertTrue(30000 <= Decimal(rows[0]["MASKED_SALARY"]) <= 90000)

    def test_t3_null_and_empty(self):
        rows = self.out("m35_t3_nulls.csv")
        self.assertTrue(all(r["CUSTOMER_NAME"] == "ANONYMOUS" and r["REMARKS"] == "REDACTED" for r in rows))
        self.assertRegex(rows[5]["CITY"], r"^[A-Z]{6}$"); self.assertTrue(all(r["EMAIL"] == "" for r in rows))

    def test_t4_conditional(self):
        rows = self.out("m35_t4_conditional.csv")
        self.assertEqual(rows[0]["PHONE_NUMBER"], "XXXXXX3210"); self.assertEqual(rows[2]["PHONE_NUMBER"], "4155550134")
        self.assertEqual(rows[0]["SALARY"], "0.00"); self.assertEqual(rows[1]["SALARY"], "0.00"); self.assertEqual(rows[3]["SALARY"], "87500.00")

    def test_t5_errors(self):
        rows = self.out("m35_t5_errors.csv")
        self.assertEqual([r["ID"] for r in rows], ["1", "4"])
        rej = (Path(self.dir.name) / "target_files" / "m35_rejects.csv").read_text()
        for secret in ("not-an-email", "31/02/2000", "another@mail.org"):
            self.assertNotIn(secret, rej)


if __name__ == "__main__":
    unittest.main()
