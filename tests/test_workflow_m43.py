"""M43: Stop wording and races, the icon registry and the M43 sample workflows (engine only, no database)."""
import json
import re
import unittest
from pathlib import Path

from engine.workflow import ActivityError, Runtime, validate
from engine.workflow.catalog import COMPONENTS
from engine.workflow.driver import drive
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parent.parent
load = lambda name: json.loads((ROOT / "samples" / name).read_text())
CHILD_ID = "00000000-0000-0000-0000-000000000001"


def parent():
    spec = load("m43_orchestration_test.json")
    next(n for n in spec["nodes"] if n["id"] == "child")["config"]["workflow_id"] = CHILD_ID
    return spec


def run(spec, execute, params=None):
    rt = Runtime(spec, params or {}).start()
    with ThreadPoolExecutor(2) as pool:
        drive(rt, execute, pool, block_on_timers=True, sleep=lambda s: None)
    return rt


class SampleTests(unittest.TestCase):
    def test_child_must_be_chosen(self):
        codes = [e["node"] for e in validate(load("m43_orchestration_test.json"))["errors"]]
        self.assertEqual(codes, ["child"])

    def test_both_samples_validate_once_chosen(self):
        self.assertEqual(validate(parent(), workflows={CHILD_ID})["errors"], [])
        self.assertEqual(validate(load("m43_child_test.json"))["errors"], [])

    def test_child_success_maps_the_output(self):
        rt = run(parent(), lambda a: {"child_run_id": "c", "status": "succeeded", "outputs": {"rows": 1}})
        self.assertEqual((rt.status, rt.outputs), ("succeeded", {"route": "assigned", "child_rows": 1}))

    def test_child_failure_fails_the_parent(self):
        def execute(a):
            raise ActivityError("CHILD_FAILED", "child workflow failed: forced", {"child_run_id": "c"})
        rt = run(parent(), execute)
        self.assertEqual(rt.status, "failed")
        self.assertIn("CHILD_FAILED", rt.reason)

    def test_the_local_branch_calls_nothing(self):
        rt = run(parent(), lambda a: self.fail("no activity expected"), {"use_child": False})
        self.assertEqual(rt.outputs["route"], "local")


class StopRaceTests(unittest.TestCase):
    def test_stop_while_the_child_is_being_started_is_not_a_failure(self):
        def execute(a):
            raise ActivityError("CANCELLED", "the parent run is being stopped")
        rt = run(parent(), execute)
        self.assertEqual((rt.status, rt.reason), ("cancelled", "Stopped by a user"))
        self.assertEqual(rt.errors, [])

    def test_log_says_stopped_and_the_stored_status_is_unchanged(self):
        rt = Runtime(parent(), {}).start()
        rt.cancel("Stopped by a user")
        self.assertEqual(rt.status, "cancelled")
        self.assertEqual(rt.take_events()[-1]["message"], "Workflow stopped: Stopped by a user")


class IconRegistryTests(unittest.TestCase):
    def test_every_component_has_its_own_glyph(self):
        source = (ROOT / "frontend/js/workflow_icons.js").read_text()
        body = source[source.index("export const WORKFLOW_ICONS"):source.index("/** [colour, path]", source.index("export const WORKFLOW_ICONS"))]
        glyphs = dict(re.findall(r'^  (\w+): \["#[0-9A-F]{6}", "([^"]+)"\]', body, re.M))
        self.assertEqual(set(glyphs), set(COMPONENTS))
        self.assertEqual(len(set(glyphs.values())), len(glyphs))


if __name__ == "__main__":
    unittest.main()
