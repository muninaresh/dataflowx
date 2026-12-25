"""M42 engine behaviour: cancel / terminate with work in progress, restart from the failed step, child calls, recovery."""
import copy, json, threading, time, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from engine.workflow import ActivityError, Runtime, validate
from engine.workflow.driver import drive

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def spec(*steps, extra_edges=()):
    nodes = [{"id": "start", "type": "start"}] + [{"id": i, "type": t, "name": i, "config": c} for i, t, c in steps]
    ids = [n["id"] for n in nodes]
    edges = [{"from": a, "port": "out", "to": b} for a, b in zip(ids, ids[1:])] + list(extra_edges)
    return {"nodes": nodes, "edges": edges}


S = ("run_session", {"session_id": "s"})
TWO = spec(("a", *S), ("b", *S))


def run(rt, execute, stop=lambda: None):
    with ThreadPoolExecutor(2) as pool:
        return drive(rt, execute, pool, cancel_requested=stop)


class StopTests(unittest.TestCase):
    def _stop(self, status):
        started, release, seen, calls = threading.Event(), threading.Event(), [], []
        rt = Runtime(TWO).start()

        def execute(a):
            calls.append(a["node"]); started.set(); release.wait(5); return {"status": "success"}

        def stop():
            if not started.is_set():
                return None
            seen.append(rt.finished)
            if len(seen) > 2:
                release.set()
            return ("stop asked", status, False)
        self.assertEqual(run(rt, execute, stop), "finished")
        self.assertFalse(any(seen[:3]), "must not look finished while the mapping still runs")
        self.assertEqual(calls, ["a"], "nothing new starts")
        s = rt.summary()
        self.assertEqual((s["status"], s["nodes"]["a"]["status"], s["nodes"]["b"]["status"]), (status, "completed", "cancelled" if s["nodes"]["b"]["runs"] else s["nodes"]["b"]["status"]))
        self.assertNotEqual(s["nodes"]["b"]["status"], "completed")

    def test_cancel_waits_for_the_running_mapping(self):
        self._stop("cancelled")

    def test_terminate_waits_for_the_running_mapping(self):
        self._stop("terminated")

    def test_cancel_before_anything_runs(self):
        rt = Runtime(TWO).start()
        run(rt, lambda a: self.fail("must not run"), lambda: "no")
        self.assertEqual(rt.status, "cancelled")

    def test_open_child_run_keeps_the_parent_open(self):
        rt = Runtime(TWO).start()
        self.assertEqual(run(rt, lambda a: {}, lambda: ("x", "cancelled", True)), "suspended")
        self.assertIsNone(rt.status)


class RestartTests(unittest.TestCase):
    def failed_run(self, definition, bad):
        rt = Runtime(definition).start()

        def execute(a):
            if a["node"] == bad:
                raise ActivityError("SESSION_FAILED", "boom")
            return {}
        run(rt, execute)
        self.assertEqual(rt.status, "failed")
        return rt

    def test_only_the_failed_step_and_later_run_again(self):
        definition = spec(("a", *S), ("b", *S), ("c", *S))
        old = self.failed_run(definition, "c")
        new, plan = Runtime.resume(definition, json.loads(json.dumps(old.to_state())), execution_id="new")
        calls = []
        run(new, lambda a: calls.append(a["node"]) or {})
        self.assertEqual((new.status, calls, plan["risks"]), ("succeeded", ["c"], []))

    def test_decision_path_is_kept(self):
        definition = {"nodes": [{"id": "start", "type": "start"}, {"id": "d", "type": "decision", "config": {"condition": "1 = 1"}},
                                {"id": "yes", "type": "run_session", "config": {"session_id": "s"}}, {"id": "no", "type": "run_session", "config": {"session_id": "s"}}],
                      "edges": [{"from": "start", "port": "out", "to": "d"}, {"from": "d", "port": "true", "to": "yes"}, {"from": "d", "port": "false", "to": "no"}]}
        old = self.failed_run(definition, "yes")
        new, _ = Runtime.resume(definition, old.to_state())
        calls = []
        run(new, lambda a: calls.append(a["node"]) or {})
        self.assertEqual(calls, ["yes"])

    def test_parallel_branch_that_finished_late_is_not_repeated(self):
        definition = {"nodes": [{"id": "start", "type": "start"}, {"id": "p", "type": "parallel", "config": {"branches": 2}},
                                {"id": "slow", "type": "run_session", "config": {"session_id": "s"}}, {"id": "bad", "type": "run_session", "config": {"session_id": "s"}},
                                {"id": "m", "type": "merge"}],
                      "edges": [{"from": a, "port": p, "to": b} for a, p, b in (("start", "out", "p"), ("p", "b1", "slow"), ("p", "b2", "bad"), ("slow", "out", "m"), ("bad", "out", "m"))]}
        rt = Runtime(definition).start()

        def execute(a):
            if a["node"] == "bad":
                raise ActivityError("SESSION_FAILED", "boom")
            time.sleep(0.3); return {}
        run(rt, execute)
        new, _ = Runtime.resume(definition, rt.to_state())
        calls = []
        run(new, lambda a: calls.append(a["node"]) or {})
        self.assertEqual((new.status, calls), ("succeeded", ["bad"]))


class ChildTests(unittest.TestCase):
    def test_parent_polls_one_child_and_maps_outputs(self):
        parent = json.loads((SAMPLES / "m42_orchestration_test.json").read_text())
        parent["nodes"][3]["config"]["workflow_id"] = "w"
        self.assertEqual(validate(parent, workflows={"w"})["errors"], [])
        now, keys = [1000.0], []
        rt = Runtime(parent, clock=lambda: now[0]).start()
        activity = rt.advance()[0]
        rt.complete_activity(activity, {"pending": True, "child_run_id": "c"})
        now[0] += 5
        rt = Runtime.from_state(parent, rt.to_state(), clock=lambda: now[0])
        again = rt.advance()[0]
        self.assertEqual(again["key"], activity["key"])
        rt.recover()
        self.assertEqual(rt.advance()[0]["key"], activity["key"], "after a crash the same child is addressed")
        rt.complete_activity(again, {"outputs": {"rows": 7}, "child_run_id": "c"})
        rt.advance()
        self.assertEqual((rt.status, rt.summary()["outputs"]), ("succeeded", {"done": 3, "child_rows": 7}))

    def test_validation(self):
        parent = json.loads((SAMPLES / "m42_orchestration_test.json").read_text())
        self.assertTrue(validate(parent, workflows=set())["errors"])


if __name__ == "__main__":
    unittest.main()
