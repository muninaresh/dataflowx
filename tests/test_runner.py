import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.runner import run_spec
from tests.sample_files import stage_sources
from engine.spec import build_plan
from engine.ops import SpecError

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        stage_sources(self.tmp, "customers.csv")
        self.spec = json.loads((SAMPLES / "customer_load.json").read_text())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_it(self, spec=None, params=None, **kw):
        return run_spec(spec or self.spec, params, str(self.tmp), **kw)

    def test_sample_end_to_end_with_row_accounting(self):
        r = self.run_it()
        self.assertEqual(r["status"], "succeeded_with_warnings")
        n = r["nodes"]
        self.assertEqual((n["src_customers"]["rows_in"], n["src_customers"]["rows_out"], n["src_customers"]["rejected"]), (8, 6, 2))
        self.assertEqual((n["flt_active"]["rows_out"], n["flt_active"]["filtered"]), (3, 3))
        self.assertEqual(n["tgt_customers"]["written"], 3)
        self.assertTrue(r["balanced"])
        out = (self.tmp / "target_files/active_customers.csv").read_text().splitlines()
        self.assertEqual(out[0], "CUSTOMER_KEY,CUSTOMER_NAME,BALANCE,TIER")
        self.assertEqual(out[1], "1,ALICE RAO,15000.50,GOLD")
        self.assertEqual(len(out), 4)
        rejects = (self.tmp / "target_files/customer_rejects.csv").read_text()
        self.assertIn("TYPE_CONVERSION", rejects)
        self.assertEqual(r["targets"]["tgt_customers"]["status"], "committed")

    def test_small_batches_give_identical_results(self):
        a = self.run_it(batch_size=1000)
        out_a = (self.tmp / "target_files/active_customers.csv").read_text()
        b = self.run_it(batch_size=2)
        out_b = (self.tmp / "target_files/active_customers.csv").read_text()
        self.assertEqual(out_a, out_b)
        self.assertEqual(a["nodes"]["src_customers"]["rows_in"], b["nodes"]["src_customers"]["rows_in"])
        self.assertTrue(b["balanced"])

    def test_parameter_override(self):
        r = self.run_it(params={"p_status": "INACTIVE"})
        self.assertEqual(r["nodes"]["tgt_customers"]["written"], 1)  # only customer 3, balance 22000

    def test_layout_never_changes_results(self):
        self.run_it()
        before = (self.tmp / "target_files/active_customers.csv").read_text()
        moved = copy.deepcopy(self.spec)
        for pos in moved["layout"].values():
            pos["x"] += 500
            pos["y"] -= 40
        self.run_it(moved)
        self.assertEqual(before, (self.tmp / "target_files/active_customers.csv").read_text())

    def test_fail_policy_rolls_back_and_leaves_target_untouched(self):
        target = self.tmp / "target_files/active_customers.csv"
        target.parent.mkdir(parents=True)
        target.write_text("OLD DATA\n")
        spec = copy.deepcopy(self.spec)
        spec["settings"]["error_policy"] = "fail"
        r = self.run_it(spec)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["targets"]["tgt_customers"]["status"], "rolled_back")
        self.assertEqual(target.read_text(), "OLD DATA\n")
        self.assertEqual([p.name for p in target.parent.glob("*.dfx-tmp")], [])

    def test_error_threshold(self):
        spec = copy.deepcopy(self.spec)
        spec["settings"]["max_errors"] = 1
        r = self.run_it(spec)
        self.assertEqual(r["status"], "failed")
        self.assertIn("threshold", r["error"])

    def test_invalid_mapping_never_runs(self):
        spec = copy.deepcopy(self.spec)
        spec["nodes"][1]["config"]["condition"] = "NO_SUCH_FIELD = 1 AND FOO(2) = 3"
        r = self.run_it(spec)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["phase"], "validation")
        self.assertTrue(any("NO_SUCH_FIELD" in e or "FOO" in e for e in r["validation_errors"]))
        self.assertFalse((self.tmp / "target_files").exists())

    def test_truncate_requires_confirmation(self):
        spec = copy.deepcopy(self.spec)
        del spec["nodes"][3]["config"]["confirm_truncate"]
        r = self.run_it(spec)
        self.assertEqual(r["status"], "failed")
        self.assertTrue(any("confirm_truncate" in e for e in r["validation_errors"]))

    def test_paths_cannot_escape_data_root(self):
        spec = copy.deepcopy(self.spec)
        spec["nodes"][0]["config"]["path"] = "../../etc/passwd"
        r = self.run_it(spec)
        self.assertEqual(r["status"], "failed")
        self.assertTrue(any("outside the data root" in e for e in r["validation_errors"]))

    def test_graph_checks(self):
        spec = copy.deepcopy(self.spec)
        spec["edges"].append({"from": "tgt_customers.out", "to": "flt_active.in"})
        with self.assertRaises(SpecError):
            build_plan(spec, str(self.tmp))
        spec = copy.deepcopy(self.spec)
        spec["edges"].pop()  # target loses its input
        r = self.run_it(spec)
        self.assertEqual(r["status"], "failed")

    def test_append_strategy_adds_rows_and_checks_columns(self):
        spec = copy.deepcopy(self.spec)
        tcfg = spec["nodes"][3]["config"]
        tcfg["strategy"] = "append"
        del tcfg["confirm_truncate"]
        self.run_it(spec)
        self.run_it(spec)
        lines = (self.tmp / "target_files/active_customers.csv").read_text().splitlines()
        self.assertEqual(len(lines), 1 + 3 + 3)

    def test_malformed_rows_are_rejected_not_lost(self):
        (self.tmp / "source_files" / "customers.csv").write_text("CUSTOMER_ID,CUSTOMER_NAME,STATUS,BALANCE,SIGNUP_DATE\n"
                                                "1,a,ACTIVE,2000,2024-01-01\n"
                                                "2,b,ACTIVE\n"
                                                "3,c,ACTIVE,3000,2024-01-01,EXTRA\n")
        r = self.run_it()
        self.assertEqual(r["nodes"]["src_customers"]["rows_in"], 3)
        self.assertEqual(r["nodes"]["src_customers"]["rejected"], 2)
        self.assertTrue(r["balanced"])


if __name__ == "__main__":
    unittest.main()
