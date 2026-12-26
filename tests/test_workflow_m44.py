"""M44: the test workflow on the engine, While against Until, and the documentation files endpoint (no database)."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import HTTPException, Response

from backend.app.routes_docs import documentation
from engine.workflow import Runtime, validate
from engine.workflow.driver import drive

ROOT = Path(__file__).resolve().parent.parent
SPEC = json.loads((ROOT / "samples/m44_orchestration_test.json").read_text())
node = lambda spec, i: next(n for n in spec["nodes"] if n["id"] == i)


def chosen():
    spec = json.loads(json.dumps(SPEC))
    node(spec, "load")["config"]["session_id"] = "s1"
    return spec


def run(spec, params=None):
    calls = []
    rt = Runtime(spec, params or {}).start()
    with ThreadPoolExecutor(3) as pool:
        drive(rt, lambda a: calls.append(a) or {"status": "succeeded"}, pool, block_on_timers=True, sleep=lambda s: None)
    return rt, calls


class SampleTests(unittest.TestCase):
    def test_only_the_session_is_left_to_choose(self):
        self.assertEqual([(e["node"], e["code"]) for e in validate(SPEC)["errors"]], [("load", "MISSING")])
        self.assertEqual(validate(chosen(), sessions={"s1"})["errors"], [])

    def test_all_components_run(self):
        rt, calls = run(chosen())
        self.assertEqual(rt.status, "succeeded", rt.reason)
        self.assertEqual({k: rt.outputs[k] for k in ("route", "records", "w", "u", "extra")}, {"route": "high", "records": 3, "w": 3, "u": 2, "extra": "skipped"})
        self.assertEqual(len(calls), 1)

    def test_while_checks_first_and_until_runs_at_least_once(self):
        spec = chosen()
        node(spec, "wloop")["config"]["condition"] = "$w < 0"       # false at once: the body never runs
        node(spec, "uloop")["config"]["condition"] = "$u >= 0"      # true at once: the body still runs one time
        rt, _ = run(spec)
        self.assertEqual((rt.outputs["w"], rt.outputs["u"]), (0, 1))


class DocumentationTests(unittest.TestCase):
    def test_the_file_is_returned_as_it_is_and_not_cached(self):
        response = Response()
        self.assertEqual(documentation("readme", response, {})["text"], (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_only_the_two_documents_can_be_read(self):
        for name in ("docker-compose.yml", "../README.md", "other"):
            with self.assertRaises(HTTPException):
                documentation(name, Response(), {})


if __name__ == "__main__":
    unittest.main()
