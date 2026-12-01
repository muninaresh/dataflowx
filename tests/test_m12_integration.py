"""M12 together: the sample mapping (Lookup -> Window -> Router) and the validation answer the designer and the API rely on."""
import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.analysis import analyze_spec
from engine.runner import run_spec

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = json.loads((ROOT / "samples" / "m12_lookup_window_router.json").read_text())


def read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


class Sample(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for f in ("orders.csv", "customers.csv"):
            shutil.copy(ROOT / "samples" / f, self.tmp / f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_sample_runs_and_every_node_balances(self):
        res = run_spec(SAMPLE, None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertTrue(res["balanced"])
        n = res["nodes"]
        self.assertEqual((n["src_orders"]["rows_out"], n["lkp_customer"]["rows_out"], n["win_orders"]["rows_out"]), (9, 9, 9))
        self.assertEqual(n["lkp_customer"]["details"], {"lookup_rows": 8, "matched": 8, "unmatched": 1, "multiple_matches": 0})
        self.assertEqual(n["rtr_size"]["details"]["groups"], {"default": 5, "large": 3, "refunded": 1})
        self.assertEqual(n["rtr_size"]["details"]["unlinked_outputs"], [])
        self.assertEqual(sum(t["rows_written"] for t in res["targets"].values()), 9)         # 3 large + 1 refunded + 5 others: no order is in two groups here

    def test_the_sample_values_are_the_hand_worked_ones(self):
        run_spec(SAMPLE, None, str(self.tmp))
        large = read(self.tmp / "out" / "m12_large.csv")
        self.assertEqual([(r["ORDER_ID"], r["CUST_NAME"]) for r in large], [("100", "alice rao"), ("104", "esha patel"), ("106", "gita menon")])
        first = large[0]
        self.assertEqual((first["ORDER_NO"], first["PREV_AMOUNT"], first["RUNNING_TOTAL"]), ("1", "", "250.00"))
        other = {r["ORDER_ID"]: r for r in read(self.tmp / "out" / "m12_other.csv")}
        self.assertEqual((other["101"]["ORDER_NO"], other["101"]["PREV_AMOUNT"], other["101"]["RUNNING_TOTAL"], other["101"]["AVG_LAST_2"]), ("2", "250.00", "349.50", "174.75"))
        self.assertEqual(other["107"]["CUST_NAME"], "(unknown customer)")                  # customer 9 does not exist
        self.assertEqual([r["ORDER_ID"] for r in read(self.tmp / "out" / "m12_refunded.csv")], ["103"])


class ValidationAnswer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for f in ("orders.csv", "customers.csv"):
            shutil.copy(ROOT / "samples" / f, self.tmp / f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_valid_mapping_reports_fields_and_the_lookup_columns(self):
        r = analyze_spec(SAMPLE, str(self.tmp))
        self.assertTrue(r["valid"], r["errors"])
        self.assertEqual(r["fields"]["lkp_customer"], ["ORDER_ID", "CUSTOMER_ID", "AMOUNT", "STATUS", "CUST_NAME", "CUST_STATUS"])
        self.assertEqual(r["fields"]["win_orders"][-4:], ["ORDER_NO", "PREV_AMOUNT", "RUNNING_TOTAL", "AVG_LAST_2"])
        self.assertEqual(r["fields"]["rtr_size"], r["fields"]["win_orders"])
        self.assertEqual(r["meta"]["lkp_customer"]["lookup_fields"], ["CUSTOMER_ID", "CUSTOMER_NAME", "STATUS", "BALANCE", "SIGNUP_DATE"])

    def test_problems_come_back_as_node_prefixed_messages_with_fields_still_known_upstream(self):
        spec = json.loads(json.dumps(SAMPLE))
        spec["nodes"][3]["config"]["groups"][0]["conditions"][0]["expr"] = "NOPE > 1"
        spec["nodes"][2]["config"]["functions"][0]["field"] = "x"
        r = analyze_spec(spec, str(self.tmp))
        self.assertFalse(r["valid"])
        self.assertIn("[rtr_size] group 'large' condition 1 uses unknown field 'NOPE'", r["errors"])
        self.assertEqual(r["fields"]["lkp_customer"][-2:], ["CUST_NAME", "CUST_STATUS"])
        self.assertEqual(r["meta"]["lkp_customer"]["source_type"], "csv")

    def test_a_node_whose_input_is_not_ready_has_unknown_fields_not_a_crash(self):
        spec = json.loads(json.dumps(SAMPLE))
        spec["edges"] = [e for e in spec["edges"] if e["to"] != "lkp_customer.in"]
        r = analyze_spec(spec, str(self.tmp))
        self.assertIsNone(r["fields"]["lkp_customer"])
        self.assertIsNone(r["fields"]["rtr_size"])
        self.assertIn("[lkp_customer] has no input connected", r["errors"])
        self.assertIn("lookup_fields", r["meta"]["lkp_customer"])

    def test_old_samples_still_validate(self):
        for name in ("customer_load.json", "orders_report.json"):
            spec = json.loads((ROOT / "samples" / name).read_text())
            self.assertTrue(analyze_spec(spec, str(ROOT / "samples"))["valid"], name)
