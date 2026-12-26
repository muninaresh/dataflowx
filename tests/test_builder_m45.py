"""M45 AI Builder core: plan compilation against the real engine validator, safety limits, workflows, provider settings.
No database or AI provider needed (flat-file connections stand in; the scenarios' data is test data)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.analysis import analyze_spec
from engine.builder import compiler, llm, prompt
from engine.builder.workflow import compile_workflow
from engine.runner import run_spec
from engine.workflow import validate

ROOT = Path(__file__).resolve().parent.parent
CONNS = {"ff_data": {"type": "file", "directory": "", "delimiter": ","}}


def step(i, kind, inputs, **config):
    return {"id": i, "type": kind, "inputs": inputs, "config": config}


def source(i, path, **schema):
    return step(i, "source", [], connection="ff_data", path=path, schema=schema)


def target(inputs, path="out.csv", **extra):
    return step("tgt", "target", inputs, connection="ff_data", path=path, **extra)


class Compile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "customer.csv").write_text("CUSTOMER_ID,NAME,REGION\n1,a,N\n2,b,S\n3,c,N\n")
        (self.dir / "account.csv").write_text("ACCOUNT_CUSTOMER,BALANCE\n1,10\n1,5\n3,7\n")

    def analyze(self, spec):
        return analyze_spec(spec, str(self.dir), CONNS.__getitem__)

    def compile(self, steps, **extra):
        return compiler.compile_mapping({"name": "m", "steps": steps}, self.analyze, **extra)

    def run_ok(self, spec):
        result = run_spec(spec, {}, str(self.dir), connections=CONNS.__getitem__)
        self.assertEqual(result["status"], "succeeded", result)

    def test_join_aggregate_and_expression_build_and_run(self):
        out = self.compile([
            source("c", "customer.csv", CUSTOMER_ID="integer"), source("a", "account.csv", ACCOUNT_CUSTOMER="integer", BALANCE="decimal"),
            step("j", "joiner", {"left": "c", "right": "a"}, join_type="inner", conditions=[{"left": "CUSTOMER_ID", "right": "ACCOUNT_CUSTOMER"}], right_prefix="r_"),
            step("e", "expression", ["j"], add=[{"name": "NAME_UP", "expr": "UPPER(NAME)"}]),
            step("g", "aggregator", ["e"], group_by=["REGION"], aggregates=[{"name": "TOTAL", "function": "sum", "field": "BALANCE"}]),
            target(["g"])])
        self.assertEqual(out["errors"], [])
        self.assertEqual(len(out["spec"]["layout"]), 6)
        self.run_ok(out["spec"])
        self.assertEqual((self.dir / "out.csv").read_text().split(), ["REGION,TOTAL", "N,22"])

    def test_modifying_keeps_ids_and_existing_positions(self):
        steps = [source("c", "customer.csv"), target(["c"])]
        first = self.compile(steps)["spec"]
        steps = [steps[0], step("s", "sorter", ["c"], keys=[{"field": "NAME", "order": "asc", "nulls": "last"}]), target(["s"])]
        out = self.compile(steps, base_spec=first)
        self.assertEqual(out["errors"], [])
        self.assertEqual([n["id"] for n in out["spec"]["nodes"]], ["c", "s", "tgt"])

    def test_validation_errors_are_reported(self):
        out = self.compile([source("c", "customer.csv"), step("f", "filter", ["c"], condition="NO_SUCH = 1"), target(["f"])])
        self.assertTrue(any("NO_SUCH" in e for e in out["errors"]), out)

    def test_code_and_unlisted_steps_are_refused(self):
        for bad in (step("x", "sql_transform", ["c"], sql="DROP TABLE t"), step("x", "web_service", ["c"]), step("x", "stored_procedure", ["c"]),
                    step("x", "lookup", ["c"], override="SELECT 1"), step("x", "pg_source", [], query="SELECT 1")):
            out = self.compile([source("c", "customer.csv"), bad, target(["x"])])
            self.assertTrue(out["errors"], bad)

    def test_paths_cannot_leave_the_connection_folder(self):
        self.assertTrue(self.compile([source("c", "customer.csv"), target(["c"], path="../../etc/x.csv")])["errors"])

    def test_replacing_data_is_flagged(self):
        out = self.compile([source("c", "customer.csv"), target(["c"], strategy="truncate_load")])
        self.assertEqual(len(out["destructive"]), 1)

    def test_target_columns_are_mapped_by_name_ignoring_case(self):
        out = compiler.compile_mapping({"name": "m", "steps": [source("c", "customer.csv"), step("tgt", "target", ["c"], connection="ff_data", object="t")]},
                                       self.analyze, lambda c, o: ["customer_id", "missing"])
        self.assertEqual(out["spec"]["nodes"][1]["config"]["fields"], [{"target": "customer_id", "source": "CUSTOMER_ID"}])
        self.assertIn("missing", out["notes"][0])


class RoundTrip(unittest.TestCase):
    def test_every_sample_mapping_survives_loading_into_the_builder(self):
        checked = 0
        for path in (ROOT / "samples").glob("*.json"):
            spec = json.loads(path.read_text(encoding="utf-8"))
            if "spec_version" not in spec:
                continue
            steps = compiler.spec_to_steps(spec)
            again = compiler.compile_mapping({"name": "m", "steps": steps}, lambda s: {"errors": [], "fields": {
                n["id"]: [p["name"] for p in (o.get("config") or {}).get("ports", []) if p.get("input")] for n, o in zip(s["nodes"], spec["nodes"])
                for _ in [0]}}, base_spec=spec)
            self.assertEqual([(n["id"], n["type"]) for n in again["spec"]["nodes"]], [(n["id"], n["type"]) for n in spec["nodes"]], path.name)
            self.assertEqual(len(again["spec"]["edges"]), len(spec["edges"]), path.name)
            for old, new in zip(spec["nodes"], again["spec"]["nodes"]):
                if old["type"] != "expression":
                    self.assertEqual(old.get("config") or {}, new["config"], f"{path.name} {old['id']}")
            checked += 1
        self.assertGreater(checked, 10)


class Workflows(unittest.TestCase):
    def test_sequential_and_parallel_stages_pass_the_workflow_validator(self):
        ids = {"a": "1", "b": "2", "c": "3", "d": "4"}
        spec, errors = compile_workflow({"stages": [["a"], ["b", "c"], [{"session": "d", "retries": 2}]]}, ids.get)
        self.assertEqual(errors, [])
        self.assertEqual(validate(spec, sessions=set(ids.values()))["errors"], [])
        self.assertIn(("parallel_2", "b2", "run_3"), [(e["from"], e["port"], e["to"]) for e in spec["edges"]])

    def test_unknown_session_is_an_error(self):
        self.assertTrue(compile_workflow({"stages": [["nope"]]}, lambda n: None)[1])


class Provider(unittest.TestCase):
    def test_not_configured_is_said_plainly(self):
        self.assertFalse(llm.status({})["configured"])
        self.assertFalse(llm.status({"DFX_AI_PROVIDER": "anthropic", "DFX_AI_MODEL": "x"})["configured"])
        self.assertTrue(llm.status({"DFX_AI_PROVIDER": "openai", "DFX_AI_MODEL": "x", "DFX_AI_BASE_URL": "http://h/v1"})["configured"])
        with self.assertRaises(llm.LLMError):
            llm.complete("s", [], env={})

    def test_status_never_contains_the_key(self):
        state = llm.status({"DFX_AI_PROVIDER": "anthropic", "DFX_AI_MODEL": "x", "DFX_AI_API_KEY": "secret-key-value"})
        self.assertNotIn("secret-key-value", json.dumps(state))

    def test_reply_shapes_are_forced(self):
        out = prompt.parse_reply('```json\n{"reply": 5, "questions": "no", "plan": {"mappings": [1, {"key": "m1"}]}}\n```')
        self.assertEqual(out["questions"], [])
        self.assertEqual(out["plan"], {"mappings": [{"key": "m1"}], "sessions": [], "workflows": []})
        with self.assertRaises(ValueError):
            prompt.parse_reply("sorry")


if __name__ == "__main__":
    unittest.main()
