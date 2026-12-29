"""M48: File Watcher, Wait for File and File Exists: registration, configuration, matching, stability, path safety and the
execution lifecycle in the workflow engine with real files (the clock is controlled; nothing is mocked except one
permission error, which root cannot provoke with chmod)."""
import errno
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from engine.files import activity, match, paths, scan, watch
from engine.files.config import check
from engine.files.stability import observe
from engine.workflow import ActivityError, Runtime, validate
from engine.workflow.catalog import COMPONENTS, FILE_COMPONENTS, catalogue
from engine.workflow.model import ports_of

ROOT = Path(__file__).resolve().parents[1]
NAMES = ["m48_test_file_watcher", "m48_test_wait_for_file", "m48_test_file_exists", "m48_test_combined_file_orchestration"]


def config(kind, **over):
    return {**json.loads(json.dumps(COMPONENTS[kind][5])), **over}


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "in").mkdir()

    def write(self, rel, text="a,b\n1,2\n"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p


class Registration(Base):
    def test_three_components_in_their_own_category(self):
        cat = catalogue()
        self.assertEqual(cat["categories"][-1], {"key": "files", "label": "File Management"})
        self.assertEqual([c["type"] for c in cat["components"] if c["category"] == "files"], list(FILE_COMPONENTS))
        self.assertEqual(sum(c["orchestration"] for c in cat["components"]), 16, "the control-flow set is unchanged")

    def test_ports(self):
        self.assertEqual(ports_of({"type": "file_exists", "config": {}}), ["true", "false"])
        self.assertEqual(ports_of({"type": "file_watcher", "config": {}}), ["out"])
        self.assertEqual(ports_of({"type": "wait_for_file", "config": {}}), ["out"])
        self.assertEqual(ports_of({"type": "wait_for_file", "config": {"on_timeout": "failure_path"}}), ["out", "timeout"])

    def test_samples_are_valid_round_trip_and_match_the_designer_templates(self):
        import subprocess
        js = (ROOT / "frontend/js/workflow_templates.js").resolve().as_uri()
        out = subprocess.run(["node", "--input-type=module", "-e", f"import {{WORKFLOW_TEMPLATES as t}} from {json.dumps(js)}; process.stdout.write(JSON.stringify(t));"],
                             capture_output=True, text=True, check=True).stdout
        templates = {t["label"]: t["spec"] for t in json.loads(out).values()}
        for name in NAMES:
            spec = json.loads((ROOT / f"samples/{name}.json").read_text())
            self.assertEqual(validate(spec, file_connections=set()), {"errors": [], "warnings": []}, name)
            self.assertEqual(templates[f"Sample: {name.upper()}"], spec, name)
            self.assertEqual(json.loads(json.dumps(spec)), spec)


class Configuration(Base):
    def codes(self, kind, **over):
        return {c for c, _ in check(kind, config(kind, file_name="a.csv", **over))}

    def test_good_defaults(self):
        for kind in FILE_COMPONENTS:
            self.assertEqual(check(kind, config(kind, file_name="a.csv")), [], kind)

    def test_paths_and_names_that_are_refused(self):
        for directory in ("..", "a/../../b", "/etc", "a\\b", ".git", "x/.env"):
            self.assertIn("PATH_NOT_ALLOWED", self.codes("file_exists", directory=directory), directory)
        self.assertIn("BAD_FILE_NAME", {c for c, _ in check("file_exists", config("file_exists", file_name="sub/a.csv"))})
        self.assertIn("MISSING", {c for c, _ in check("wait_for_file", config("wait_for_file"))})

    def test_numbers_and_choices(self):
        self.assertIn("BAD_CONFIG", self.codes("wait_for_file", poll_seconds=0))
        self.assertIn("BAD_CONFIG", self.codes("wait_for_file", timeout_value=8, timeout_unit="days"))
        self.assertIn("BAD_CONFIG", self.codes("wait_for_file", timeout_value=200, timeout_unit="hours"))
        self.assertIn("BAD_CONFIG", self.codes("file_watcher", duplicate_rule="x"))
        self.assertEqual(self.codes("wait_for_file", timeout_enabled=False, timeout_value=""), set())

    def test_archive_directory(self):
        self.assertIn("MISSING", self.codes("file_watcher", archive=True))
        self.assertIn("BAD_CONFIG", self.codes("file_watcher", directory="in", archive=True, archive_directory="in"))
        self.assertIn("BAD_CONFIG", self.codes("file_watcher", directory="in", subfolders="all", archive=True, archive_directory="in/done"))
        self.assertEqual(self.codes("file_watcher", directory="in", archive=True, archive_directory="done"), set())

    def test_watcher_must_follow_start_and_appear_once(self):
        def node(i, t, **c):
            return {"id": i, "type": t, "name": i, "config": config(t, **c) if t in FILE_COMPONENTS else c}
        spec = {"nodes": [node("s", "start"), node("w", "wait_for_file", file_name="a"), node("f", "file_watcher"), node("g", "file_watcher"), node("e", "end")],
                "edges": [{"from": "s", "port": "out", "to": "w"}, {"from": "w", "port": "out", "to": "f"}, {"from": "f", "port": "out", "to": "g"},
                          {"from": "g", "port": "out", "to": "e"}], "parameters": [], "variables": []}
        codes = [e["code"] for e in validate(spec)["errors"]]
        self.assertIn("BAD_TRIGGER", codes)
        self.assertIn("MULTIPLE_WATCHERS", codes)

    def test_unknown_connection_and_undeclared_output_variable(self):
        spec = json.loads((ROOT / "samples/m48_test_file_exists.json").read_text())
        c = spec["nodes"][1]["config"]
        c["connection"], c["outputs"] = "ff_gone", [{"from": "file_path", "name": "nope"}]
        codes = {e["code"] for e in validate(spec, file_connections=set())["errors"]}
        self.assertTrue({"BAD_REFERENCE", "UNKNOWN_NAME"} <= codes, codes)


class Matching(Base):
    def test_wildcards_case_include_exclude_extensions(self):
        m = lambda **c: match.Matcher({"file_name": "BANK_*.csv", **c})
        self.assertTrue(m().matches("BANK_1.csv"))
        self.assertFalse(m().matches("bank_1.CSV"))
        self.assertTrue(m(case_sensitive=False).matches("bank_1.CSV"))
        self.assertFalse(m(wildcard=False).matches("BANK_1.csv"))
        self.assertTrue(m(include="*.txt").matches("x.txt"))
        self.assertFalse(m(exclude="*_1.*").matches("BANK_1.csv"))
        self.assertFalse(m(extensions="txt").matches("BANK_1.csv"))
        self.assertTrue(m(extensions="*.csv, txt").matches("BANK_1.csv"))

    def test_recursive_scan(self):
        for rel in ("in/a.csv", "in/one/b.csv", "in/one/two/c.csv"):
            self.write(rel)
        matcher = match.Matcher({"file_name": "*.csv"})
        names = lambda depth: sorted(scan.scan(self.root, self.root / "in", matcher, depth)[0])
        self.assertEqual(names("none"), ["a.csv"])
        self.assertEqual(names("one"), ["a.csv", "one/b.csv"])
        self.assertEqual(names("all"), ["a.csv", "one/b.csv", "one/two/c.csv"])

    def test_large_directory_is_refused_not_cut(self):
        for i in range(5):
            self.write(f"in/{i}.csv")
        with self.assertRaises(scan.TooManyEntries):
            scan.scan(self.root, self.root / "in", match.Matcher({"file_name": "*"}), max_entries=4)

    def test_links_and_secret_files_are_not_reachable(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "secret.csv").write_text("x")
        os.symlink(outside / "secret.csv", self.root / "in/link.csv")
        os.symlink(outside, self.root / "out")
        self.write("in/.env")
        self.assertEqual(scan.scan(self.root, self.root / "in", match.Matcher({"file_name": "*"}))[0], {})
        with self.assertRaises(paths.PathRefused):
            paths.resolve_directory(self.root, "out")

    def test_stability(self):
        p = self.write("in/a.csv")
        seen, ready, wait = observe({}, {"a": p.stat()}, 100, 5)
        self.assertEqual((ready, wait), ([], 5))
        seen, ready, _ = observe(seen, {"a": p.stat()}, 105, 5)
        self.assertEqual(ready, ["a"])
        p.write_text("longer than before\n")
        _, ready, _ = observe(seen, {"a": p.stat()}, 106, 5)
        self.assertEqual(ready, [])


class Checks(Base):
    def test_exists_true_false_newest_and_minimum(self):
        cfg = config("file_exists", directory="in", file_name="*.csv")
        self.assertFalse(activity.file_exists(cfg, self.root)["result"])
        old = self.write("in/old.csv")
        os.utime(old, (1, 1))
        self.write("in/new.csv")
        out = activity.file_exists(cfg, self.root)
        self.assertEqual((out["result"], out["file_path"], out["match_count"]), (True, "in/new.csv", 2))
        self.assertFalse(activity.file_exists({**cfg, "min_size": 1000}, self.root)["result"])

    def test_missing_directory(self):
        cfg = config("file_exists", directory="gone", file_name="a")
        out = activity.file_exists(cfg, self.root)
        self.assertEqual((out["result"], out["directory_exists"]), (False, False))
        with self.assertRaises(paths.FileCheckError) as c:
            activity.file_exists({**cfg, "fail_if_no_directory": True}, self.root)
        self.assertEqual(c.exception.code, "DIRECTORY_NOT_FOUND")

    def test_permission_errors_are_never_false(self):
        self.write("in/a.csv")
        cfg = config("file_exists", directory="in", file_name="a.csv")
        for target in ("os.stat", "os.scandir"):
            with mock.patch(target, side_effect=PermissionError(errno.EACCES, "denied")), mock.patch("os.path.realpath", side_effect=lambda p, **kw: str(p)):
                with self.assertRaises(paths.AccessDenied, msg=target):
                    activity.file_exists(cfg, self.root)

    def test_file_connection_folder(self):
        self.write("conn/in/a.csv")
        cfg = config("file_exists", connection="ff_x", directory="in", file_name="a.csv")
        self.assertEqual(activity.file_exists(cfg, self.root, lambda n: "conn")["file_path"], "conn/in/a.csv")
        with self.assertRaises(paths.FileCheckError) as c:
            activity.file_exists(cfg, self.root, lambda n: None)
        self.assertEqual(c.exception.code, "CONNECTION_NOT_FOUND")


class Watching(Base):
    def scan(self, cfg, state, now):
        return watch.evaluate(cfg, state, self.root, None, now)

    def test_baseline_new_stable_and_no_repeat(self):
        cfg = config("file_watcher", directory="in", stable_seconds=5)
        self.write("in/old.csv")
        first = self.scan(cfg, {}, 100)
        self.assertEqual([f["name"] for f in first["baseline"]], ["old.csv"])
        self.write("in/new.csv")
        second = self.scan(cfg, first["state"], 101)
        self.assertEqual(second["ready"], [])
        third = self.scan(cfg, second["state"], 106)
        self.assertEqual([f["name"] for f in third["ready"]], ["new.csv"])
        third["state"]["done"]["new.csv"] = [third["ready"][0]["size"], third["ready"][0]["mtime_ns"]]
        self.assertEqual(self.scan(cfg, third["state"], 200)["ready"], [])

    def test_state_survives_json_and_deleted_files_are_forgotten(self):
        cfg = config("file_watcher", directory="in", stable_seconds=5, process_existing=True)
        p = self.write("in/a.csv")
        state = json.loads(json.dumps(self.scan(cfg, {}, 100)["state"]))
        self.assertEqual(len(self.scan(cfg, state, 105)["ready"]), 1)
        p.unlink()
        self.assertEqual(self.scan(cfg, state, 106)["state"]["observed"], {})

    def test_duplicate_rules(self):
        p = self.write("in/a.csv")
        key = lambda rule: self.scan(config("file_watcher", directory="in", duplicate_rule=rule, check_stability=False, process_existing=True), {}, 1)["ready"][0]["key"]
        before = {r: key(r) for r in ("version", "content", "name")}
        os.utime(p, (5, 5))                                  # touched: same bytes
        self.assertNotEqual(key("version"), before["version"])
        self.assertEqual(key("content"), before["content"])
        self.assertEqual(key("name"), before["name"])

    def test_missing_directory_is_an_error(self):
        with self.assertRaises(paths.FileCheckError):
            self.scan(config("file_watcher", directory="gone"), {}, 1)

    def test_archive_never_overwrites_and_leaves_a_changed_file(self):
        self.write("done/a.csv", "earlier")
        p = self.write("in/a.csv", "new")
        st = p.stat()
        self.assertEqual(watch.archive_file(self.root, "in/a.csv", st.st_size, st.st_mtime_ns, "done")[0], "done/a-1.csv")
        self.assertEqual((self.root / "done/a.csv").read_text(), "earlier")
        p = self.write("in/b.csv")
        self.assertIsNone(watch.archive_file(self.root, "in/b.csv", 1, 1, "done")[0])
        self.assertTrue(p.exists())


class Lifecycle(Base):
    """The engine with real files and a controlled clock."""

    def make(self, kind, variables=(), trigger=None, clock=None, **over):
        cfg = config(kind, **{"directory": "in", "file_name": "a.csv", **over})
        node = {"id": "x", "type": kind, "name": "X", "config": cfg}
        nodes = [{"id": "s", "type": "start", "config": {}}, node, {"id": "e", "type": "end", "config": {}}]
        edges = [{"from": "s", "port": "out", "to": "x"}] + [{"from": "x", "port": p, "to": "e"} for p in ports_of(node)]
        self.spec = {"nodes": nodes, "edges": edges, "parameters": [], "variables": list(variables)}
        self.now = [1000.0]
        return Runtime(self.spec, {}, data_root=str(self.root), clock=lambda: self.now[0], trigger=trigger).start()

    def step(self, rt):
        """Run what is ready, doing the file activities the way the service does."""
        for a in rt.advance():
            try:
                fn = activity.file_exists(a["config"], self.root, now=self.now[0]) if a["type"] == "file_exists" \
                    else activity.poll_wait(a["config"], a["watch"], self.root, now=self.now[0])
                rt.complete_activity(a, fn)
            except paths.FileCheckError as exc:
                rt.complete_activity(a, None, ActivityError(exc.code, str(exc)))
        rt.advance()
        return rt

    def state(self, rt):
        return rt.summary()["nodes"]["x"]["status"]

    def test_exists_takes_one_branch_and_maps_outputs(self):
        self.write("in/a.csv")
        rt = self.step(self.make("file_exists", [{"name": "ok", "type": "boolean"}, {"name": "size", "type": "integer"}],
                                 outputs=[{"from": "file_found", "name": "ok"}, {"from": "file_size", "name": "size"}]))
        self.assertEqual((rt.status, rt.variables["ok"], rt.variables["size"]), ("succeeded", True, 8))
        self.assertEqual(rt.summary()["nodes"]["x"]["chosen"], "true")

    def test_wait_suspends_persists_and_resumes(self):
        rt = self.step(self.make("wait_for_file", stable_seconds=5))
        self.assertEqual((self.state(rt), rt.next_wake()), ("waiting", 1010.0))
        self.write("in/a.csv")
        self.now[0] = 1010
        self.step(rt)
        self.assertEqual((self.state(rt), rt.next_wake()), ("waiting", 1015.0), "seen, not yet stable")
        saved = json.loads(json.dumps(rt.to_state()))                        # the service restarts here
        rt = Runtime.from_state(self.spec, saved, data_root=str(self.root), clock=lambda: self.now[0])
        self.now[0] = 1015
        self.step(rt)
        self.assertEqual((rt.status, rt.summary()["nodes"]["x"]["output"]["wait_seconds"]), ("succeeded", 15.0))

    def test_timeout_behaviours(self):
        for how, status in (("stop", "failed"), ("continue", "succeeded_with_warnings"), ("failure_path", "succeeded")):
            rt = self.step(self.make("wait_for_file", on_timeout=how, timeout_value=4, timeout_unit="seconds"))
            self.assertEqual(rt.next_wake(), 1004.0, "never sleeps past the deadline")
            self.now[0] = 1004
            self.assertEqual(self.step(rt).status, status, how)

    def test_infinite_wait(self):
        rt = self.step(self.make("wait_for_file", timeout_enabled=False))
        self.now[0] = 10_000_000
        self.assertEqual(self.state(self.step(rt)), "waiting")

    def test_cancel_and_recover(self):
        rt = self.make("wait_for_file")
        self.assertEqual(len(rt.advance()), 1)                                # poll started, service dies
        rt = Runtime.from_state(self.spec, json.loads(json.dumps(rt.to_state())), data_root=str(self.root), clock=lambda: self.now[0])
        rt.recover()
        self.assertEqual(self.state(self.step(rt)), "waiting", "a read-only check is repeated, not failed")
        rt.cancel("Stopped by a user")
        self.assertEqual((rt.status, self.state(rt), rt.next_wake()), ("cancelled", "cancelled", None))

    def test_access_errors_are_retried_then_fail(self):
        rt = self.make("wait_for_file", access_retries=2)
        denied = ActivityError("FILE_ACCESS_DENIED", "permission denied for the directory")
        for attempt in range(3):
            acts = rt.advance()
            rt.complete_activity(acts[0], None, denied)
            self.now[0] += 10
        self.assertEqual((rt.status, rt.errors[0]["code"]), ("failed", "FILE_ACCESS_DENIED"))

    def test_disabled_steps(self):
        self.assertEqual(self.step(self.make("wait_for_file", enabled=False)).status, "succeeded")
        self.assertEqual(self.step(self.make("file_exists", enabled=False)).summary()["nodes"]["x"]["chosen"], "false")
        self.assertEqual(self.step(self.make("file_watcher", enabled=False)).status, "succeeded")

    def test_watcher_step_needs_and_uses_the_trigger(self):
        self.assertEqual(self.step(self.make("file_watcher")).errors[0]["code"], "NO_TRIGGER_EVENT")
        rt = self.step(self.make("file_watcher", [{"name": "p", "type": "string"}, {"name": "all", "type": "array"}],
                                 trigger={"file_path": "in/a.csv", "files": ["in/a.csv"], "file_count": 1},
                                 outputs=[{"from": "file_path", "name": "p"}, {"from": "files", "name": "all"}]))
        self.assertEqual((rt.status, rt.variables["p"], rt.variables["all"]), ("succeeded", "in/a.csv", ["in/a.csv"]))

    def test_variables_in_a_path_cannot_leave_the_data_folder(self):
        rt = self.step(self.make("file_exists", [{"name": "d", "type": "string", "default": "../.."}], directory="${d}"))
        self.assertEqual((rt.status, rt.errors[0]["code"]), ("failed", "PATH_NOT_ALLOWED"))


if __name__ == "__main__":
    unittest.main()
