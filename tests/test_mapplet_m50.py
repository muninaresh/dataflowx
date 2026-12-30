import copy
import json
import unittest
from pathlib import Path

from tests.m12_util import Base

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


class Mapplets(Base):
    def go(self, change=lambda s: None):
        spec = json.loads((SAMPLES / "m50_mapplet_customer_test.json").read_text())
        (self.tmp / "source_files").mkdir(exist_ok=True)
        (self.tmp / "source_files/m50_customers.csv").write_text((SAMPLES / "source_files/m50_customers.csv").read_text())
        change(spec)
        from engine.runner import run_spec
        return run_spec(spec, None, str(self.tmp))

    def test_two_instances_transform_and_filter(self):
        res = self.ok(self.go())
        a, b = self.read("target_files/m50_customers_1.csv"), self.read("target_files/m50_customers_2.csv")
        self.assertEqual(a, b)
        self.assertEqual([r["OUT_CUSTOMER_ID"] for r in a], ["C001", "C002", "C003", "C006", "C008", "C001"])
        self.assertEqual((a[0]["OUT_FULL_NAME"], a[0]["OUT_EMAIL"], a[0]["OUT_COUNTRY"]), ("Asha Rao", "asha.rao@example.com", "IN"))
        self.assertEqual(a[3]["OUT_EMAIL_VALID"], "N")
        self.assertEqual((res["mapplets"]["m1"]["rows_in"], res["mapplets"]["m1"]["rows_out"], res["mapplets"]["m1"]["filtered"]), (10, 6, 4))

    def test_parameters_are_per_instance(self):
        res = self.ok(self.go(lambda s: s["nodes"][4]["config"].update(params={"ACTIVE_STATUS": "INACTIVE"})))
        self.assertEqual((res["mapplets"]["m1"]["rows_out"], res["mapplets"]["m2"]["rows_out"]), (6, 1))

    def test_errors(self):
        def broken(change):
            res = self.go(change)
            self.assertEqual(res["status"], "failed")
            return " | ".join(res["validation_errors"])

        self.assertIn("missing Mapplet reference", broken(lambda s: s["mapplets"].clear()))
        self.assertIn("unknown field", broken(lambda s: s["nodes"][1]["config"]["inputs"]["in"].update(IN_EMAIL="nope")))
        definition = lambda s: s["mapplets"]["MP_Customer_Standardization@1"]
        self.assertIn("m1__flt", broken(lambda s: definition(s)["nodes"][1]["config"].update(condition="nope = 1")))
        self.assertIn("cycle", broken(lambda s: definition(s)["edges"].append({"from": "flt", "to": "exp"})))
        self.assertIn("not allowed", broken(lambda s: definition(s)["nodes"].append({"id": "x", "type": "csv_source", "config": {}})))


class Store(Mapplets.__bases__[0]):
    def setUp(self):
        super().setUp()
        self.spec = json.loads((SAMPLES / "m50_mapplet_customer_test.json").read_text())
        self.d = self.spec["mapplets"]["MP_Customer_Standardization@1"]

    def test_definition_validation(self):
        from engine.mapplet_store import validate_definition
        self.assertEqual(validate_definition(self.d), [])
        self.d["nodes"][1]["config"]["condition"] = "nope = 1"
        self.assertIn("m__flt", " ".join(validate_definition(self.d)))

    def test_pin_usage_and_upgrade(self):
        from engine.mapplet_store import pin, upgrade, used_versions
        name = "MP_Customer_Standardization"
        pinned, errors = pin(self.spec, lambda n, v: {"stored": v})
        self.assertEqual((errors, pinned["mapplets"][name + "@1"]), ([], {"stored": 1}))
        self.assertEqual(len(pin(self.spec, lambda n, v: None)[1]), 2)
        self.assertEqual(used_versions(upgrade(self.spec, name, 2), name), [2])
        self.assertEqual(used_versions(self.spec, name), [1])

    def test_preview_of_an_instance(self):
        from engine.preview import preview_node
        (self.tmp / "source_files").mkdir()
        (self.tmp / "source_files/m50_customers.csv").write_text((SAMPLES / "source_files/m50_customers.csv").read_text())
        res = preview_node(self.spec, "m1", str(self.tmp))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["outputs"][0]["row_count"], 6)


class Designer(Mapplets.__bases__[0]):
    def test_fields_and_run_for_a_designer_shaped_mapping(self):
        from engine.analysis import analyze_spec
        from engine.runner import run_spec
        spec = json.loads((SAMPLES / "m50_mapplet_customer_test.json").read_text())
        (self.tmp / "source_files").mkdir()
        (self.tmp / "source_files/m50_customers.csv").write_text((SAMPLES / "source_files/m50_customers.csv").read_text())
        spec["edges"] = [{"from": f"{e['from']}.out", "to": f"{e['to']}.in"} for e in spec["edges"]]
        res = analyze_spec(spec, str(self.tmp), None)
        self.assertEqual(res["errors"], [])
        self.assertIn("OUT_EMAIL", res["fields"]["m1"])
        self.ok(run_spec(spec, None, str(self.tmp)))


class MoreTransformations(Mapplets.__bases__[0]):
    def test_joiner_sorter_aggregator_with_two_input_groups(self):
        from engine.runner import run_spec
        self.files(**{"c.csv": "cid,region\n1,N\n2,S\n", "o.csv": "oid,amount\n1,10\n1,5\n2,7\n"})
        port = lambda n, t="string", **k: {"name": n, "type": t, **k}
        d = {"inputs": [{"id": "cust", "ports": [port("cid"), port("region")]}, {"id": "orders", "ports": [port("oid"), port("amount", "integer")]}],
             "outputs": [{"id": "out", "ports": [port("region"), port("total", "integer")]}],
             "nodes": [{"id": "j", "type": "joiner", "config": {"join_type": "inner", "conditions": [{"left": "cid", "right": "oid"}]}},
                       {"id": "a", "type": "aggregator", "config": {"group_by": ["region"], "aggregates": [{"name": "total", "function": "sum", "field": "amount"}]}},
                       {"id": "s", "type": "sorter", "config": {"keys": [{"field": "total", "order": "desc"}]}}],
             "edges": [{"from": "cust", "to": "j.left"}, {"from": "orders", "to": "j.right"}, {"from": "j", "to": "a"}, {"from": "a", "to": "s"}, {"from": "s", "to": "out"}]}
        src = lambda i, f: {"id": i, "type": "csv_source", "config": {"path": f}}
        spec = {"spec_version": "1.0", "mapplets": {"T@1": d}, "nodes": [src("c", "c.csv"), src("o", "o.csv"),
                {"id": "m", "type": "mapplet", "config": {"ref": "T@1", "inputs": {"cust": {"cid": "cid", "region": "region"}, "orders": {"oid": "oid", "amount": "amount"}}}},
                {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "c", "to": "m.cust"}, {"from": "o", "to": "m.orders"}, {"from": "m", "to": "t"}]}
        res = run_spec(spec, None, str(self.tmp))
        self.ok(res)
        self.assertEqual([(r["region"], r["total"]) for r in self.read()], [("N", "15"), ("S", "7")])
        self.assertEqual(res["nodes"]["m"]["rows_out"], 2)

    def test_definition_may_use_a_file_in_the_data_root(self):
        from engine.mapplet_store import validate_definition
        d = json.loads((SAMPLES / "m50_mapplet_customer_test.json").read_text())["mapplets"]["MP_Customer_Standardization@1"]
        self.assertEqual(validate_definition(d, str(self.tmp)), [])
        self.assertEqual(list(self.tmp.iterdir()), [])


class Lineage(unittest.TestCase):
    def test_column_is_traced_through_the_internal_logic(self):
        from engine.lineage import trace_column
        spec = json.loads((SAMPLES / "m50_mapplet_customer_test.json").read_text())
        text = json.dumps(trace_column(spec, "tgt1", "OUT_EMAIL", known_fields={"src1": ["email"]}), default=str)
        for expected in ("m1__exp", "LOWER(TRIM(IN_EMAIL))", "src1"):
            self.assertIn(expected, text)
