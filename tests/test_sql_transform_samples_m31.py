"""M31: the shipped SQL Transformation sample mappings.

samples/sql_transform_customers.json is EXECUTED here, through the real runner and through the command line, and its output is compared with the
expected rows. samples/pg_sql_transform_customers.json needs a PostgreSQL server (db/demo/sql_transform_demo.sql): here it is only checked for
being a well-formed mapping whose SQL is acceptable to the engine's checks.
"""
import contextlib
import csv
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from engine import cli
from engine import sql_exec as sx
from engine.analysis import analyze_spec
from engine.runner import run_spec
from engine.spec import ALL_OPS
from tests.sample_files import SAMPLES, stage_sources

EXPECTED = [
    ["CUSTOMER_ID", "FIRST_NAME", "LAST_NAME", "CITY", "SALARY", "REVISED_SALARY", "SALARY_CATEGORY"],
    ["101", "JOHN", "SMITH", "London", "50000", "55000.0", "LOW"],
    ["102", "DAVID", "BROWN", "New York", "60000", "66000.0", "MEDIUM"],
    ["103", "SARAH", "WILSON", "London", "70000", "77000.0", "HIGH"],
    ["104", "MICHAEL", "TAYLOR", "Singapore", "80000", "88000.0", "HIGH"],
    ["105", "EMMA", "THOMAS", "London", "55000", "60500.0", "MEDIUM"],
]


def load(name):
    return json.loads((SAMPLES / f"{name}.json").read_text())


class ManagedSample(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        stage_sources(self.root, "sql_customers.csv")
        self.spec = load("sql_transform_customers")
        self.out = self.root / "target_files" / "sql_customers_out.csv"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def rows(self):
        with open(self.out, newline="") as f:
            return list(csv.reader(f))

    def test_it_is_a_valid_mapping_with_the_brief_s_three_nodes(self):
        a = analyze_spec(self.spec, str(self.root))
        self.assertTrue(a["valid"], a["errors"])
        self.assertEqual([(n["id"], n["type"]) for n in self.spec["nodes"]],
                         [("SOURCE_CUSTOMERS", "csv_source"), ("SQL_TRANSFORMATION", "sql_transform"), ("TARGET_CUSTOMERS", "csv_target")])
        self.assertEqual(a["fields"]["SQL_TRANSFORMATION"], EXPECTED[0])

    def test_it_runs_and_produces_the_expected_records(self):
        res = run_spec(self.spec, None, str(self.root))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertTrue(res["balanced"])
        self.assertEqual(self.rows(), EXPECTED)
        q = res["nodes"]["SQL_TRANSFORMATION"]
        self.assertEqual((q["rows_in"], q["rows_out"]), (5, 5))
        self.assertEqual((q["details"]["execution_mode"], q["details"]["dialect"], q["details"]["rows_returned"]), ("managed", "sqlite", 5))

    def test_the_mapping_parameter_filters_through_the_bound_parameter(self):
        res = run_spec(self.spec, {"p_min_salary": "65000"}, str(self.root))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r[0] for r in self.rows()[1:]], ["103", "104"])

    def test_it_runs_from_the_command_line(self):
        path = self.root / "m.json"
        path.write_text(json.dumps(self.spec))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(["run", str(path), "--data-root", str(self.root)])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertEqual(self.rows(), EXPECTED)

    def test_the_saved_output_columns_match_what_the_sql_returns(self):
        saved = [c["name"] for c in self.spec["nodes"][1]["config"]["output_columns"]]
        self.assertEqual(saved, EXPECTED[0])

    def test_lineage_shows_salary_feeding_revised_salary(self):
        from engine.lineage import trace_column
        r = trace_column(self.spec, "TARGET_CUSTOMERS", "REVISED_SALARY")
        self.assertEqual(r["status"], "resolved")
        edges = [(e["from_node"], e["to_port"]) for e in r["edges"] if e["to_node"] == "SQL_TRANSFORMATION"]
        self.assertIn(("SOURCE_CUSTOMERS", "i:in:SALARY"), edges)


class DatabaseSample(unittest.TestCase):
    def setUp(self):
        self.spec = load("pg_sql_transform_customers")
        self.q = next(n for n in self.spec["nodes"] if n["type"] == "sql_transform")["config"]

    def test_it_is_a_well_formed_mapping(self):
        ids = {n["id"] for n in self.spec["nodes"]}
        for n in self.spec["nodes"]:
            self.assertIn(n["type"], ALL_OPS)
        for e in self.spec["edges"]:
            self.assertIn(e["from"].split(".")[0], ids)
            self.assertIn(e["to"].split(".")[0], ids)
        self.assertEqual((self.q["execution_mode"], self.q["connection"], self.q["input_mode"]), ("database", "demo_pg", "staged"))

    def test_its_sql_passes_the_engine_checks_and_every_placeholder_is_declared(self):
        text = sx.check_statement(self.q["sql"], "postgres")
        self.assertEqual(sx.placeholder_names(text, "postgres"), ["min_salary"])
        self.assertEqual([p["name"] for p in self.q["parameters"]], ["min_salary"])
        self.assertTrue(sx.references_table(text, "INPUT", "postgres"))
        self.assertIn(self.q["parameters"][0]["mapping_parameter"], [p["name"] for p in self.spec["parameters"]])

    def test_the_seed_script_creates_the_tables_the_mapping_names(self):
        seed = (Path(__file__).resolve().parent.parent / "db" / "demo" / "sql_transform_demo.sql").read_text()
        for obj in ("public.sql_customers", "public.sql_customers_out"):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {obj}", seed)
        names = {n["config"].get("object") for n in self.spec["nodes"] if n["type"] in ("pg_source", "pg_target")}
        self.assertEqual(names, {"public.sql_customers", "public.sql_customers_out"})
