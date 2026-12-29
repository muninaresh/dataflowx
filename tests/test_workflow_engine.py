"""M41: the workflow engine — every component, on its normal, failing and combined paths. No database needed."""
import json
import os
import pathlib
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from engine.workflow import ActivityError, Runtime, validate
from engine.workflow.catalog import COMPONENTS
from engine.workflow.driver import drive

ROOT = pathlib.Path(__file__).resolve().parents[1]


def n(i, t, **config):
    return {"id": i, "type": t, "name": i, "config": config}


def e(a, b, port="out"):
    return {"from": a, "port": port, "to": b}


def var(name, kind="integer", default=0):
    return {"name": name, "type": kind, "default": default}


def sv(i, name, expression):
    return n(i, "set_variable", assignments=[{"name": name, "expression": expression}])


def flow(nodes, edges, variables=(), parameters=()):
    return {"nodes": nodes, "edges": edges, "variables": list(variables), "parameters": list(parameters)}


def chain(*steps, variables=(), parameters=()):
    """Start -> steps... -> End, all on their 'out' port."""
    nodes = [n("start", "start"), *steps, n("end", "end", outputs=[v["name"] for v in variables])]
    return flow(nodes, [e(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])], variables, parameters)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def run(spec, params=None, execute=None, data_root=".", check=True, **kw):
    """Run to the end with a virtual clock, so Waits and retry delays take no real time."""
    if check:
        problems = validate(spec)["errors"]
        assert not problems, problems
    clock = kw.pop("clock", None) or Clock()
    rt = Runtime(spec, params, data_root=data_root, clock=clock, **kw).start()
    pause = (lambda s: setattr(clock, "now", clock.now + s)) if isinstance(clock, Clock) else time.sleep
    with ThreadPoolExecutor(8) as pool:
        drive(rt, execute or (lambda a: {"status": "succeeded"}), pool, block_on_timers=True, sleep=pause)
    rt.take_events()
    return rt


def statuses(rt):
    return {k: v["status"] for k, v in rt.summary()["nodes"].items()}


def codes(spec, **kw):
    return {i["code"] for i in validate(spec, **kw)["errors"]}


class LifecycleTests(unittest.TestCase):
    def test_start_initialises_parameters_and_end_records_outputs(self):
        spec = chain(sv("double", "total", "$amount * 2"), variables=[var("total")], parameters=[var("amount", default=5)])
        self.assertEqual(run(spec).outputs, {"total": 10})
        self.assertEqual(run(spec, {"amount": "21"}).outputs, {"total": 42})
        with self.assertRaises(ValueError):
            Runtime(spec, {"nope": 1}).start()
        with self.assertRaises(ValueError):
            Runtime(spec, {"amount": "abc"}).start()

    def test_exactly_one_start_and_at_least_one_end(self):
        self.assertIn("NO_START", codes(flow([n("end", "end")], [])))
        self.assertIn("NO_END", codes(flow([n("start", "start")], [])))
        two = flow([n("start", "start"), n("other", "start"), n("end", "end")], [e("start", "end"), e("other", "end")])
        self.assertIn("MULTIPLE_START", codes(two))

    def test_unreachable_unconnected_bad_link_and_cycle_are_reported_with_the_step(self):
        loose = flow([n("start", "start"), n("end", "end"), sv("alone", "k", "1")], [e("start", "end")], [var("k")])
        self.assertIn("alone", {i["node"] for i in validate(loose)["errors"]})
        self.assertIn("UNCONNECTED", codes(flow([n("start", "start"), n("end", "end")], [])))
        self.assertIn("BAD_CONNECTION", codes(flow([n("start", "start"), n("end", "end")], [e("start", "ghost")])))
        cyc = flow([n("start", "start"), sv("a", "k", "1"), sv("b", "k", "2"), n("end", "end")],
                   [e("start", "a"), e("a", "b"), e("b", "a"), e("b", "end")], [var("k")])
        self.assertTrue(codes(cyc) & {"CYCLE", "BAD_CONNECTION"})


class RoutingTests(unittest.TestCase):
    def decision(self, condition="$x > 10"):
        return flow([n("start", "start"), n("d", "decision", condition=condition), sv("yes", "r", "'big'"), sv("no", "r", "'small'"), n("end", "end", outputs=["r"])],
                    [e("start", "d"), e("d", "yes", "true"), e("d", "no", "false"), e("yes", "end"), e("no", "end")],
                    [var("r", "string", "")], [var("x", default=0)])

    def test_decision_takes_one_path_and_skips_the_other(self):
        big = run(self.decision(), {"x": 11})
        self.assertEqual((big.outputs["r"], statuses(big)["yes"], statuses(big)["no"]), ("big", "completed", "skipped"))
        small = run(self.decision(), {"x": 3})
        self.assertEqual((small.outputs["r"], statuses(small)["yes"]), ("small", "skipped"))

    def test_decision_without_or_with_an_invalid_condition(self):
        self.assertIn("MISSING", codes(self.decision("")))
        self.assertIn("BAD_EXPRESSION", codes(self.decision("$x >")))
        self.assertIn("UNKNOWN_NAME", codes(self.decision("$nothing > 1")))
        rt = run(self.decision("$x + 1"))
        self.assertEqual((rt.status, rt.errors[0]["code"]), ("failed", "EXPRESSION_ERROR"))

    def switch(self, **cfg):
        cfg = {"expression": "$p", "cases": [{"id": "c1", "value": "high"}, {"id": "c2", "value": "low"}], **cfg}
        return flow([n("start", "start"), n("s", "switch", **cfg), sv("a", "r", "'A'"), sv("b", "r", "'B'"), sv("c", "r", "'C'"), n("end", "end", outputs=["r"])],
                    [e("start", "s"), e("s", "a", "c1"), e("s", "b", "c2"), e("s", "c", "default"), e("a", "end"), e("b", "end"), e("c", "end")],
                    [var("r", "string", "")], [var("p", "string", "")])

    def test_switch_matches_one_case_or_the_default(self):
        self.assertEqual([run(self.switch(), {"p": p}).outputs["r"] for p in ("high", "low", "other", "HIGH")], ["A", "B", "C", "C"])
        self.assertEqual(run(self.switch(case_insensitive=True), {"p": "HIGH"}).outputs["r"], "A")

    def test_switch_needs_cases_and_refuses_duplicates(self):
        self.assertIn("NO_CASES", codes(self.switch(cases=[])))
        self.assertIn("DUPLICATE_CASE", codes(self.switch(cases=[{"id": "c1", "value": "x"}, {"id": "c2", "value": "x"}])))


def parallel(policy="fail_fast", merge="all", on_failure="fail", a=None, b=None, cancel=True, catch=()):
    a = a or n("a", "wait", duration="1")
    b = b or n("b", "wait", duration="1")
    nodes = [n("start", "start"), n("p", "parallel", branches=2, failure_policy=policy), a, b,
             n("m", "merge", policy=merge, on_failure=on_failure, cancel_remaining=cancel), n("end", "end"), *catch]
    return flow(nodes, [e("start", "p"), e("p", "a", "b1"), e("p", "b", "b2"), e("a", "m"), e("b", "m"), e("m", "end")])


class ParallelTests(unittest.TestCase):
    def test_branches_really_overlap(self):
        spec = parallel(a=n("a", "run_session", session_id="s1"), b=n("b", "run_session", session_id="s2"))
        live, peak = [0], [0]

        def execute(activity):
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            time.sleep(0.2)
            live[0] -= 1
            return {}
        rt = run(spec, execute=execute, check=False, clock=time.time)
        self.assertEqual((rt.status, peak[0]), ("succeeded", 2))

    def test_parallel_waits_take_the_longest_not_the_sum(self):
        clock = Clock()
        start = clock.now
        rt = run(parallel(a=n("a", "wait", duration="5"), b=n("b", "wait", duration="3")), clock=clock)
        self.assertEqual(rt.status, "succeeded")
        self.assertLess(clock.now - start, 6)

    def test_parallel_needs_a_merge_or_completion_per_branch(self):
        spec = parallel()
        spec["edges"] = [x for x in spec["edges"] if x != e("b", "m")]
        self.assertTrue(codes(spec) & {"UNCONNECTED", "BAD_MERGE", "NO_MERGE"})

    def test_fail_fast_cancels_the_other_branch(self):
        rt = run(parallel(a=n("a", "throw_error", code="BOOM", message="no"), b=n("b", "wait", duration="60")))
        self.assertEqual((rt.status, statuses(rt)["b"], statuses(rt)["end"]), ("failed", "cancelled", "skipped"))

    def test_wait_all_lets_the_other_branch_finish_then_fails(self):
        rt = run(parallel("wait_all", a=n("a", "throw_error", code="BOOM", message="no")))
        self.assertEqual((rt.status, statuses(rt)["b"], statuses(rt)["m"]), ("failed", "completed", "skipped"))

    def test_merge_can_continue_after_a_failed_branch(self):
        rt = run(parallel("wait_all", on_failure="continue", a=n("a", "throw_error", code="BOOM", message="no")))
        self.assertEqual((rt.status, rt.errors[0]["handled"]), ("succeeded_with_warnings", True))
        self.assertEqual(statuses(rt)["end"], "completed")

    def test_merge_any_continues_on_the_first_branch_and_cancels_the_rest(self):
        rt = run(parallel(merge="any", a=n("a", "wait", duration="1"), b=n("b", "wait", duration="60")))
        self.assertEqual((rt.status, statuses(rt)["b"]), ("succeeded", "cancelled"))

    def test_merge_any_can_leave_the_rest_running(self):
        rt = run(parallel(merge="any", cancel=False, a=n("a", "wait", duration="1"), b=n("b", "wait", duration="9")))
        self.assertEqual((rt.status, statuses(rt)["b"]), ("succeeded", "completed"))


class WaitAndJumpTests(unittest.TestCase):
    def test_units_and_parameter_driven_duration(self):
        for unit, seconds in (("seconds", 2), ("minutes", 120), ("hours", 7200)):
            clock = Clock()
            rt = run(chain(n("w", "wait", duration="$d", unit=unit), parameters=[var("d", default=2)]), clock=clock)
            self.assertEqual(rt.status, "succeeded")
            self.assertAlmostEqual(clock.now - 1_000_000.0, seconds, delta=1)

    def test_a_wait_suspends_instead_of_holding_a_thread_and_survives_a_restart(self):
        spec, clock = chain(n("w", "wait", duration="1", unit="hours")), Clock()
        rt = Runtime(spec, clock=clock).start()
        with ThreadPoolExecutor(1) as pool:
            self.assertEqual(drive(rt, None, pool), "suspended")
            state = json.loads(json.dumps(rt.to_state()))
            clock.now += 3601
            again = Runtime.from_state(spec, state, clock=clock)
            again.recover()
            self.assertEqual(drive(again, None, pool), "finished")
        self.assertEqual(again.status, "succeeded")

    def test_bad_durations(self):
        self.assertIn("BAD_CONFIG", codes(chain(n("w", "wait", duration="-1"))))
        rt = run(chain(n("w", "wait", duration="$d"), parameters=[var("d", "string", "soon")]))
        self.assertEqual((rt.status, rt.errors[0]["code"]), ("failed", "VALUE_ERROR"))

    def test_jump_forward_skips_the_steps_in_between(self):
        spec = flow([n("start", "start"), n("d", "decision", condition="1 = 1"), n("j", "jump", target="end"), sv("s", "k", "1"), n("end", "end", outputs=["k"])],
                    [e("start", "d"), e("d", "j", "true"), e("d", "s", "false"), e("s", "end")], [var("k")])
        rt = run(spec)
        self.assertEqual((rt.status, rt.outputs["k"], statuses(rt)["s"]), ("succeeded", 0, "skipped"))

    def back(self, max_jumps):
        return flow([n("start", "start"), sv("inc", "k", "$k + 1"), n("d", "decision", condition="$k < 3"), n("j", "jump", target="inc", max_jumps=max_jumps), n("end", "end", outputs=["k"])],
                    [e("start", "inc"), e("inc", "d"), e("d", "j", "true"), e("d", "end", "false")], [var("k")])

    def test_jump_back_repeats_and_is_protected_against_looping_forever(self):
        self.assertEqual(run(self.back(10)).outputs["k"], 3)
        rt = run(self.back(1))
        self.assertEqual((rt.status, rt.errors[-1]["code"]), ("failed", "JUMP_LIMIT"))

    def test_jump_target_must_exist(self):
        self.assertIn("BAD_JUMP", codes(flow([n("start", "start"), n("j", "jump", target="ghost"), n("end", "end")], [e("start", "j")])))


def loop(kind, body, config, variables=(), after=(), body_edges=None, parameters=()):
    nodes = [n("start", "start"), n("loop", kind, **config), *body, *after, n("end", "end", outputs=[v["name"] for v in variables])]
    edges = [e("start", "loop"), e("loop", body[0]["id"], "body")]
    edges += body_edges if body_edges is not None else [e(a["id"], b["id"]) for a, b in zip(body, body[1:])]
    tail = [*after, nodes[-1]]
    edges += [e("loop", tail[0]["id"], "done")] + [e(a["id"], b["id"]) for a, b in zip(tail, tail[1:])]
    return flow(nodes, edges, variables, parameters)


class ForEachTests(unittest.TestCase):
    def sum_loop(self, **cfg):
        return loop("for_each", [sv("add", "total", "$total + $item + $index * 100")], {"collection": "$xs", **cfg},
                    [var("total")], parameters=[var("xs", "array", [1, 2, 3])])

    def test_item_and_index_over_an_array_sequential_and_parallel(self):
        for mode in ("sequential", "parallel"):
            rt = run(self.sum_loop(mode=mode, max_concurrency=2))
            self.assertEqual((rt.status, rt.outputs["total"], rt.summary()["nodes"]["loop"]["iterations"]), ("succeeded", 306, 3), mode)

    def test_empty_collection_goes_straight_to_done(self):
        rt = run(self.sum_loop(), {"xs": []})
        self.assertEqual((rt.status, rt.outputs["total"]), ("succeeded", 0))

    def test_not_an_array_too_long_and_invalid_settings(self):
        rt = run(self.sum_loop(max_iterations=2))
        self.assertEqual(rt.errors[0]["code"], "LOOP_LIMIT")
        bad = run(loop("for_each", [sv("add", "k", "1")], {"collection": "$k"}, [var("k")]))
        self.assertEqual(bad.errors[0]["code"], "COLLECTION_ERROR")
        self.assertTrue(codes(self.sum_loop(collection="")) & {"MISSING", "BAD_LOOP"})
        self.assertTrue(codes(self.sum_loop(mode="parallel", max_concurrency=500)) & {"BAD_LOOP", "BAD_CONFIG"})

    def test_parallel_mode_respects_maximum_concurrency(self):
        spec = loop("for_each", [n("work", "run_session", session_id="s")], {"source": "list", "items": list("abcdef"), "mode": "parallel", "max_concurrency": 3})
        live, peak = [0], [0]

        def execute(activity):
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            time.sleep(0.05)
            live[0] -= 1
            return {}
        rt = run(spec, execute=execute, check=False, clock=time.time)
        self.assertEqual(rt.status, "succeeded")
        self.assertTrue(2 <= peak[0] <= 3, peak)

    def test_files_and_records_stay_inside_the_data_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "in"))
            for name in ("a.csv", "b.csv"):
                pathlib.Path(tmp, "in", name).write_text("id,qty\n1,5\n2,7\n")
            count = loop("for_each", [sv("add", "k", "$k + 1")], {"source": "files", "pattern": "in/*.csv"}, [var("k")])
            self.assertEqual(run(count, data_root=tmp).outputs["k"], 2)
            rows = loop("for_each", [sv("add", "k", "$k + TO_INTEGER($item_qty)")], {"source": "records", "path": "in/a.csv"}, [var("k")])
            self.assertEqual(run(rows, data_root=tmp, check=False).outputs["k"], 12)
            for pattern in ("../*", "/etc/*"):
                rt = run(loop("for_each", [sv("add", "k", "$k + 1")], {"source": "files", "pattern": pattern}, [var("k")]), data_root=tmp, check=False)
                self.assertEqual((rt.outputs.get("k", 0), rt.status == "failed" or rt.outputs["k"] == 0), (0, True), pattern)

    def test_tables_come_from_the_connection_service(self):
        spec = loop("for_each", [sv("add", "names", "$names || $item")], {"source": "tables", "connection": "db"}, [var("names", "string", "")])
        rt = run(spec, list_tables=lambda connection, schema: ["t1", "t2"], check=False)
        self.assertEqual(rt.outputs["names"], "t1t2")
        self.assertEqual(run(spec, check=False).errors[0]["code"], "COLLECTION_ERROR")

    def test_nested_loops(self):
        spec = flow([n("start", "start"), n("outer", "for_each", source="list", items=["1", "2"], index_variable="i", item_variable="o"),
                     n("inner", "for_each", source="list", items=["a", "b", "c"], index_variable="j", item_variable="q"),
                     sv("add", "k", "$k + 1 + $i * 10 + $j * 0"), n("end", "end", outputs=["k"])],
                    [e("start", "outer"), e("outer", "inner", "body"), e("inner", "add", "body"), e("outer", "end", "done")], [var("k")])
        self.assertEqual(run(spec).outputs["k"], 36)


class WhileUntilTests(unittest.TestCase):
    def counting(self, kind, condition, **cfg):
        return loop(kind, [sv("inc", "k", "$k + 1")], {"condition": condition, **cfg}, [var("k")])

    def test_while_checks_first_and_until_checks_after(self):
        self.assertEqual(run(self.counting("while", "$k < 4")).outputs["k"], 4)
        self.assertEqual(run(self.counting("while", "$k < 0")).outputs["k"], 0)
        self.assertEqual(run(self.counting("until", "$k >= 4")).outputs["k"], 4)
        self.assertEqual(run(self.counting("until", "1 = 1")).outputs["k"], 1)
        self.assertEqual(run(self.counting("until", "1 = 1", check="before")).outputs["k"], 0)

    def test_maximum_iterations_protects_against_endless_loops(self):
        for kind, condition in (("while", "1 = 1"), ("until", "1 = 0")):
            rt = run(self.counting(kind, condition, max_iterations=5))
            self.assertEqual((rt.status, rt.errors[0]["code"], rt.variables["k"]), ("failed", "LOOP_LIMIT", 5), kind)

    def test_invalid_loop_configuration(self):
        self.assertTrue(codes(self.counting("while", "")) & {"MISSING", "BAD_LOOP"})
        self.assertTrue(codes(self.counting("until", "$k >")) & {"BAD_EXPRESSION"})
        self.assertTrue(codes(self.counting("while", "$k < 1", max_iterations=0)) & {"BAD_LOOP", "BAD_CONFIG"})

    def test_long_loops_keep_the_saved_state_small(self):
        rt = run(self.counting("while", "$k < 500", max_iterations=1000))
        self.assertEqual(rt.outputs["k"], 500)
        self.assertLess(len(json.dumps(rt.to_state())), 30_000)


class BreakContinueTests(unittest.TestCase):
    def body(self, kind):
        return flow([n("start", "start"), n("loop", "for_each", source="list", items=list("abcde")), n("d", "decision", condition="$index = 2"),
                     n("x", kind), sv("add", "k", "$k + 1"), n("end", "end", outputs=["k"])],
                    [e("start", "loop"), e("loop", "d", "body"), e("d", "x", "true"), e("d", "add", "false"), e("loop", "end", "done")], [var("k")])

    def test_break_leaves_and_continue_skips_one_iteration(self):
        self.assertEqual(run(self.body("break")).outputs["k"], 2)
        self.assertEqual(run(self.body("continue")).outputs["k"], 4)

    def test_they_apply_to_the_nearest_loop_only(self):
        spec = flow([n("start", "start"), n("outer", "for_each", source="list", items=["1", "2"], index_variable="i"),
                     n("inner", "while", condition="1 = 1", index_variable="j"), n("d", "decision", condition="$j = 2"), n("br", "break"),
                     sv("add", "k", "$k + 1"), sv("after", "o", "$o + 1"), n("end", "end", outputs=["k", "o"])],
                    [e("start", "outer"), e("outer", "inner", "body"), e("inner", "d", "body"), e("d", "br", "true"), e("d", "add", "false"),
                     e("inner", "after", "done"), e("outer", "end", "done")], [var("k"), var("o")])
        self.assertEqual(run(spec).outputs, {"k": 4, "o": 2})

    def test_outside_a_loop_is_refused(self):
        for kind in ("break", "continue"):
            self.assertIn("OUTSIDE_LOOP", codes(flow([n("start", "start"), n("x", kind), n("end", "end")], [e("start", "x")])))


class TerminateTests(unittest.TestCase):
    def test_each_status_with_its_reason(self):
        for status in ("succeeded", "failed", "cancelled", "aborted"):
            spec = flow([n("start", "start"), n("t", "terminate", status=status, reason="because ${why}"), n("end", "end")],
                        [e("start", "t")], parameters=[var("why", "string", "so")])
            rt = run(spec, check=False)
            self.assertEqual((rt.status, rt.reason), (status, "because so"))

    def test_terminate_stops_branches_and_loops(self):
        spec = parallel(a=n("a", "terminate", status="aborted", reason="stop"), b=n("b", "wait", duration="60"))
        rt = run(spec, check=False)
        self.assertEqual((rt.status, statuses(rt)["b"], statuses(rt)["end"]), ("aborted", "aborted", "skipped"))
        inloop = run(loop("while", [n("t", "terminate", status="failed", reason="x")], {"condition": "1 = 1"}))
        self.assertEqual(inloop.status, "failed")


class ErrorHandlingTests(unittest.TestCase):
    def spec(self, recovery="resume", handler=None, **catch):
        handler = handler or sv("rec", "r", "$error_code || ':' || $error_message || '@' || $error_node || '#' || $execution_id")
        nodes = [n("start", "start"), n("boom", "throw_error", code="NO_STOCK", message="No stock for ${sku}"), sv("after", "k", "1"), n("end", "end", outputs=["r", "k"]),
                 n("c", "catch", recovery=recovery, **catch), handler]
        return flow(nodes, [e("start", "boom"), e("boom", "after"), e("after", "end"), e("c", handler["id"])],
                    [var("r", "string", ""), var("k")], [var("sku", "string", "A-100")])

    def test_unhandled_error_fails_with_code_and_dynamic_message(self):
        rt = run(chain(n("boom", "throw_error", code="NO_STOCK", message="No stock for ${sku}"), parameters=[var("sku", "string", "A-100")]))
        self.assertEqual((rt.status, rt.reason, rt.errors[0]["handled"]), ("failed", "NO_STOCK: No stock for A-100", False))

    def test_catch_receives_details_and_resumes(self):
        rt = run(self.spec(), execution_id="run-7")
        self.assertEqual(rt.status, "succeeded_with_warnings")
        self.assertEqual(rt.outputs, {"r": "NO_STOCK:No stock for A-100@boom#run-7", "k": 1})

    def test_stop_path_and_fail_recovery(self):
        stop = run(self.spec("stop_path"))
        self.assertEqual((stop.status, statuses(stop)["after"]), ("succeeded_with_warnings", "skipped"))
        fail = run(self.spec("fail"))
        self.assertEqual((fail.status, statuses(fail)["rec"]), ("failed", "completed"))

    def test_code_filters_and_scopes(self):
        self.assertEqual(run(self.spec(codes=["NO_*"])).status, "succeeded_with_warnings")
        self.assertEqual(run(self.spec(codes=["OTHER"])).status, "failed")
        self.assertEqual(run(self.spec(scope="nodes", nodes=["boom"])).status, "succeeded_with_warnings")
        self.assertEqual(run(self.spec(scope="nodes", nodes=["after"])).status, "failed")
        self.assertTrue(codes(self.spec(scope="nodes", nodes=["ghost"])) & {"BAD_REFERENCE", "BAD_SCOPE"})

    def test_an_error_inside_the_handler_is_not_caught_by_itself(self):
        rt = run(self.spec(handler=n("again", "throw_error", code="SECOND", message="x")))
        self.assertEqual((rt.status, rt.errors[-1]["code"]), ("failed", "SECOND"))

    def test_a_warning_says_when_errors_are_unhandled(self):
        check = validate(chain(n("boom", "throw_error", code="X", message="y")))
        self.assertEqual(check["errors"], [])
        self.assertIn("UNHANDLED_ERROR", {w["code"] for w in check["warnings"]})

    def test_throw_error_needs_a_code(self):
        self.assertTrue(codes(chain(n("boom", "throw_error", code="", message="y"))) & {"MISSING", "BAD_CONFIG"})

    def test_error_in_a_loop_body_stops_the_loop_or_not_depending_on_the_handler_scope(self):
        spec = loop("for_each", [n("d", "decision", condition="$index = 1"), n("boom", "throw_error", code="ROW", message="bad"), sv("add", "k", "$k + 1")],
                    {"source": "list", "items": ["a", "b", "c"]}, [var("k")], body_edges=[e("d", "boom", "true"), e("d", "add", "false")])
        self.assertEqual(run(spec, check=False).status, "failed")
        spec["nodes"] += [n("c", "catch", recovery="resume"), sv("note", "k", "$k + 100")]
        spec["edges"] += [e("c", "note")]
        around = run(spec, check=False)          # whole-workflow handler: like try/catch around the loop
        self.assertEqual((around.status, around.outputs["k"]), ("succeeded_with_warnings", 101))
        spec["nodes"][-2]["config"].update(scope="nodes", nodes=["boom"])
        inside = run(spec, check=False)          # handler naming the step: handled inside the iteration, the loop goes on
        self.assertEqual((inside.status, inside.outputs["k"]), ("succeeded_with_warnings", 102))


class ActivityTests(unittest.TestCase):
    def test_retries_then_success_and_permission_errors_are_not_retried(self):
        spec = chain(n("s", "run_session", session_id="x", retries=2, retry_interval_seconds=5))
        calls = []

        def flaky(activity):
            calls.append(1)
            if len(calls) < 3:
                raise ActivityError("SESSION_FAILED", "not yet")
            return {"status": "succeeded"}
        self.assertEqual((run(spec, execute=flaky, check=False).status, len(calls)), ("succeeded", 3))
        calls.clear()

        def denied(activity):
            calls.append(1)
            raise ActivityError("PERMISSION_DENIED", "no")
        self.assertEqual((run(spec, execute=denied, check=False).status, len(calls)), ("failed", 1))

    def test_an_unexpected_exception_becomes_an_error_of_the_step(self):
        rt = run(chain(n("s", "run_session", session_id="x")), execute=lambda a: 1 / 0, check=False)
        self.assertEqual((rt.status, rt.errors[0]["code"]), ("failed", "ACTIVITY_ERROR"))

    def test_after_a_crash_a_running_session_is_not_repeated_unless_allowed(self):
        for rerun, expected in ((False, "failed"), (True, "succeeded")):
            spec = chain(n("s", "run_session", session_id="x", rerun_if_interrupted=rerun))
            rt = Runtime(spec).start()
            self.assertEqual(len(rt.advance()), 1)                      # started, then the process "dies"
            again = Runtime.from_state(spec, json.loads(json.dumps(rt.to_state())))
            again.recover()
            with ThreadPoolExecutor(1) as pool:
                drive(again, lambda a: {}, pool)
            self.assertEqual(again.status, expected)
            if not rerun:
                self.assertEqual(again.errors[0]["code"], "ACTIVITY_INTERRUPTED")


class CancellationAndStateTests(unittest.TestCase):
    def test_cancel_stops_waiting_steps_and_is_final(self):
        spec = parallel(a=n("a", "wait", duration="60"), b=n("b", "wait", duration="60"))
        rt = Runtime(spec).start()
        rt.advance()
        self.assertEqual(statuses(rt)["a"], "waiting")
        rt.cancel()
        rt.advance()
        self.assertEqual((rt.status, statuses(rt)["a"], statuses(rt)["b"], statuses(rt)["end"]), ("cancelled", "cancelled", "cancelled", "skipped"))
        rt.cancel("again")
        self.assertEqual(rt.reason, "Cancelled by a user")

    def test_log_names_the_branch_and_iteration_and_is_numbered(self):
        rt = run(loop("for_each", [sv("add", "k", "1")], {"source": "list", "items": ["a", "b"]}, [var("k")]))
        self.assertEqual([x["seq"] for x in rt.events], list(range(1, len(rt.events) + 1)))
        self.assertIn("main/loop[1]", {x["frame"] for x in rt.events})

    def test_the_same_definition_gives_the_same_log(self):
        spec = parallel()
        a, b = run(spec), run(spec)
        self.assertEqual([(x["node"], x["event"]) for x in a.events], [(x["node"], x["event"]) for x in b.events])


class ReviewRegressionTests(unittest.TestCase):
    """Defects found by the independent review of M41."""

    def test_a_late_result_after_its_iteration_was_closed_is_ignored(self):
        spec = flow([n("start", "start"), n("loop", "for_each", source="list", items=[str(i) for i in range(30)]), n("p", "parallel"),
                     n("s", "run_session", session_id="x"), n("w", "wait", duration="0"), n("m", "merge", policy="any"), n("end", "end")],
                    [e("start", "loop"), e("loop", "p", "body"), e("p", "s", "b1"), e("p", "w", "b2"), e("s", "m"), e("w", "m"), e("loop", "end", "done")])

        def slow(activity):
            time.sleep(0.05)
            return {}
        self.assertEqual(run(spec, execute=slow, check=False, clock=time.time).status, "succeeded")

    def test_merge_any_accepting_failures(self):
        boom = n("a", "throw_error", code="X", message="m")
        for b in ("0", "1"):
            rt = run(parallel("wait_all", merge="any", on_failure="continue", cancel=False, a=boom, b=n("b", "wait", duration=b)))
            self.assertEqual((rt.status, statuses(rt)["end"]), ("succeeded_with_warnings", "completed"))
        rt = run(parallel("wait_all", merge="any", a=boom))
        self.assertEqual((rt.status, statuses(rt)["end"]), ("failed", "skipped"))

    def nested(self, outer, inner_tail, b1):
        nodes = [n("start", "start"), n("p", "parallel", failure_policy=outer.pop("failure_policy", "fail_fast")), *b1,
                 n("q", "parallel"), n("c", "wait", duration="0"), n("d", "wait", duration="0"), n("inner", "merge"), *inner_tail,
                 n("outer", "merge", **outer), n("end", "end", outputs=["k"])]
        edges = [e("start", "p"), e("p", b1[0]["id"], "b1"), e("p", "q", "b2"), e("q", "c", "b1"), e("q", "d", "b2"), e("c", "inner"), e("d", "inner")]
        for chain_ in ([*b1, nodes[-2]], [n("inner", "merge"), *inner_tail, nodes[-2]]):
            edges += [e(x["id"], y["id"]) for x, y in zip(chain_, chain_[1:])]
        edges.append(e("outer", "end"))
        return flow(nodes, edges, [var("k")])

    def test_merge_any_cancels_what_follows_an_inner_merge(self):
        spec = self.nested({"policy": "any"}, [n("long", "wait", duration="100"), sv("late", "k", "1")], [n("a", "wait", duration="1")])
        rt = run(spec)
        self.assertEqual((rt.status, rt.outputs["k"], statuses(rt)["long"], statuses(rt)["late"]), ("succeeded", 0, "cancelled", "cancelled"))

    def test_wait_all_still_applies_after_an_inner_merge(self):
        spec = self.nested({"failure_policy": "wait_all", "on_failure": "continue"}, [n("boom", "throw_error", code="X", message="m")],
                           [n("a", "wait", duration="10"), sv("kept", "k", "1")])
        rt = run(spec)
        self.assertEqual((rt.status, rt.outputs["k"]), ("succeeded_with_warnings", 1))

    def test_a_long_loop_can_be_cancelled(self):
        spec = loop("while", [sv("inc", "k", "$k + 1")], {"condition": "$k < 10000", "max_iterations": 10000}, [var("k")])
        asked = []

        def cancel():
            asked.append(1)
            return "Cancelled by a user" if len(asked) > 2 else None
        rt = Runtime(spec).start()
        with ThreadPoolExecutor(1) as pool:
            drive(rt, None, pool, cancel_requested=cancel)
        self.assertEqual(rt.status, "cancelled")
        self.assertLess(rt.variables["k"], 2000)

    def test_user_data_that_looks_like_saved_type_tags_is_unchanged(self):
        value = [{"$dec": "abc"}, {"$ts": "2020-01-01T00:00:00"}, {"$date": "x"}, {"$lit": {"a": 1}}]
        spec = chain(n("w", "wait", duration="0"), parameters=[var("xs", "array", [])])
        rt = Runtime(spec, {"xs": value}).start()
        again = Runtime.from_state(spec, json.loads(json.dumps(rt.to_state())))
        self.assertEqual(again.variables["xs"], value)

    def test_arithmetic_overflow_and_oversized_text_are_catchable_errors(self):
        for expression, kind in (("TO_DECIMAL('1e999999999') * 2", "decimal"), ("CHR(0)", "string")):
            spec = chain(sv("x", "v", expression), variables=[var("v", kind, None)])
            rt = run(spec, check=False)
            self.assertIn((rt.status, rt.errors[0]["code"]), [("failed", "EXPRESSION_ERROR"), ("failed", "VALUE_ERROR")], expression)


class SampleWorkflowTests(unittest.TestCase):
    """The shipped test workflows (NOTES.md, Version M41) behave as documented, and the designer's templates are the same files."""

    def sample(self, name):
        return json.loads((ROOT / "samples" / f"m41_orchestration_{name}_test.json").read_text())

    def test_integration_workflow(self):
        rt = run(self.sample("integration"), data_root=str(ROOT / "samples"), clock=time.time)
        self.assertEqual(rt.status, "succeeded_with_warnings")
        expected = {"route": "bulk", "lane": "fast", "customer_check": "passed", "stock_check": "passed", "files_done": 2, "counter": 3,
                    "attempts": 2, "manual_step_ran": False, "recovered_code": "ORDER_REVIEW", "recovered_message": "Order total 1500 needs review after 2 attempts"}
        self.assertEqual({k: rt.outputs[k] for k in expected}, expected)
        self.assertEqual({k for k, v in statuses(rt).items() if v == "skipped"}, {"lane_normal", "lane_slow", "manual_step", "standard"})

    def test_the_integration_and_abort_samples_use_all_sixteen_components(self):
        used = {x["type"] for name in ("integration", "abort", "failure") for x in self.sample(name)["nodes"]}
        self.assertEqual(set(COMPONENTS) - used - {"run_session", "call_workflow", "shell_task", "python_task", "file_watcher", "wait_for_file", "file_exists"}, set())

    def test_abort_and_failure_workflows(self):
        abort = run(self.sample("abort"), execution_id="E1")
        self.assertEqual((abort.status, abort.reason), ("aborted", "Guard condition hit in E1"))
        self.assertEqual(statuses(abort)["late_step"], "skipped")
        failure = run(self.sample("failure"))
        self.assertEqual((failure.status, failure.reason), ("failed", 'NO_STOCK: No stock for A-100'))

    def test_designer_templates_match_the_sample_files(self):
        js = (ROOT / "frontend/js/workflow_templates.js").resolve().as_uri()
        out = subprocess.run(["node", "--input-type=module", "-e", f"import {{WORKFLOW_TEMPLATES as t}} from {json.dumps(js)}; process.stdout.write(JSON.stringify(t));"],
                             capture_output=True, text=True, check=True).stdout
        templates = json.loads(out)
        for name in ("integration", "abort", "failure"):
            self.assertEqual(templates[name]["spec"], self.sample(name), name)
        self.assertEqual(validate(templates["blank"]["spec"])["errors"], [])


if __name__ == "__main__":
    unittest.main()
