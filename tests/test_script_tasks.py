"""M47: Shell / Command and Python tasks. Real sandboxed processes, no database. Needs Linux with Landlock and seccomp."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from engine.tasks import policy, sandbox
from engine.tasks.commands import parse_lines
from engine.tasks.executor import run_task
from engine.workflow import ActivityError, Runtime, validate
from engine.workflow.driver import drive

ROOT = Path(__file__).resolve().parents[1]
ENVS = policy.load_policy(str(ROOT / "config" / "task_policy.json"))
CAN_ISOLATE = bool(sandbox.landlock_abi()) and sandbox.seccomp_supported()
needs_sandbox = unittest.skipUnless(CAN_ISOLATE, "this kernel cannot isolate tasks (Landlock + seccomp)")


def shell(command="true", **kw):
    return {"environment": "standard", "command_type": "command", "command": command, "timeout_seconds": 20, **kw}


def py(code="pass", **kw):
    return {"environment": "standard", "source": "inline", "interpreter": "python3", "code": code, "timeout_seconds": 20, **kw}


def go(cfg, envs=ENVS, **kw):
    return run_task("python_task" if "source" in cfg else "shell_task", cfg, envs, **kw)


def variant(**changes):
    return {"standard": {**ENVS["standard"], **changes}}


def flow(cfg, variables=(), parameters=(), extra_nodes=(), extra_edges=()):
    kind = "python_task" if "source" in cfg else "shell_task"
    return {"nodes": [{"id": "start", "type": "start", "config": {}}, {"id": "task", "type": kind, "config": cfg},
                      {"id": "finish", "type": "end", "config": {"outputs": [v["name"] for v in variables]}}, *extra_nodes],
            "edges": [{"from": "start", "to": "task"}, {"from": "task", "to": "finish"}, *extra_edges],
            "variables": list(variables), "parameters": list(parameters)}


def run(spec, params=None, envs=ENVS, check=True):
    if check:
        errors = validate(spec, task_environments=envs)["errors"]
        assert not errors, errors
    calls = []

    def execute(a):
        calls.append(a)
        r = run_task(a["type"], a["config"], envs, inputs=a["inputs"], arguments=a["arguments"], env_values=a["env"], commands=a["commands"])
        summary = {"status": r["status"], "exit_code": r["exit_code"], "outputs": r["outputs"]}
        if r["status"] != "succeeded":
            raise ActivityError(r["error_code"], r["error_message"], summary)
        return summary

    rt = Runtime(spec, params).start()
    with ThreadPoolExecutor(4) as pool:
        drive(rt, execute, pool, block_on_timers=True, sleep=time.sleep)
    rt.calls = calls
    return rt


def codes(spec, envs=ENVS):
    return {e["code"] for e in validate(spec, task_environments=envs)["errors"]}


@needs_sandbox
class SampleWorkflow(unittest.TestCase):
    def test_the_m47_integration_workflow(self):
        spec = json.loads((ROOT / "samples/m47_shell_python_integration_test.json").read_text())
        rt = run(spec)
        self.assertEqual((rt.status, rt.reason), ("succeeded", None))
        self.assertEqual(rt.outputs, {"shell_status": "succeeded", "py_status": "succeeded", "calculated": 200, "received": "hello from WF_M47"})
        self.assertIn("M47 shell task: hello from WF_M47", rt.variables["shell_stdout"])
        self.assertIn("diagnostic", rt.variables["py_stderr"])
        self.assertEqual((rt.variables["shell_exit"], rt.variables["py_exit"]), (0, 0))

    def test_the_designer_template_is_the_sample_file(self):
        js = (ROOT / "frontend/js/workflow_templates.js").resolve().as_uri()
        out = subprocess.run(["node", "--input-type=module", "-e", f"import {{WORKFLOW_TEMPLATES as t}} from {json.dumps(js)}; process.stdout.write(JSON.stringify(t.script_tasks.spec));"],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), json.loads((ROOT / "samples/m47_shell_python_integration_test.json").read_text()))


@needs_sandbox
class NegativeCases(unittest.TestCase):
    """The twelve cases of the M47 brief, in its order."""

    def test_01_invalid_shell_command(self):
        self.assertIn("COMMAND_NOT_ALLOWED", codes(flow(shell("no_such_command"))))
        r = go(shell("ls /no/such/place/at/all"))
        self.assertEqual((r["status"], r["error_code"]), ("failed", "TASK_FAILED"))
        self.assertTrue(r["stderr"])

    def test_02_non_zero_exit_code(self):
        rt = run(flow(shell("false")))
        self.assertEqual(rt.status, "failed")
        self.assertIn("exit code 1", rt.reason)
        self.assertEqual(run(flow(shell("false", success_exit_codes="0,1"))).status, "succeeded")

    def test_03_shell_timeout(self):
        started = time.monotonic()
        r = go(shell("sleep 30", timeout_seconds=1))
        self.assertEqual((r["status"], r["error_code"]), ("timed_out", "TASK_TIMEOUT"))
        self.assertLess(time.monotonic() - started, 8)

    def test_04_invalid_python_syntax(self):
        self.assertIn("PYTHON_SYNTAX", codes(flow(py("def broken(:\n"))))
        self.assertEqual(go(py("def broken(:\n"))["status"], "refused")

    def test_05_python_runtime_exception(self):
        r = go(py("raise ValueError('boom-detail')"))
        self.assertEqual((r["status"], r["exit_code"]), ("failed", 1))
        self.assertIn("boom-detail", r["stderr"])
        self.assertIn("ValueError", r["error_message"])
        self.assertNotIn("boom-detail", r["error_message"], "output text must not reach the run log")
        self.assertNotIn("runner.py", r["stderr"])

    def test_06_python_timeout(self):
        self.assertEqual(go(py("while True: pass", timeout_seconds=1))["error_code"], "TASK_TIMEOUT")

    def test_07_missing_workflow_input(self):
        cfg = py("print(inputs['x'])", inputs=[{"name": "x", "expression": "$x", "required": True}])
        rt = run(flow(cfg, parameters=[{"name": "x", "type": "string", "default": ""}]))
        self.assertEqual(rt.status, "failed")
        self.assertIn("MISSING_INPUT", rt.reason)
        self.assertEqual(rt.calls, [], "nothing is started")
        self.assertIn("UNKNOWN_NAME", codes(flow(cfg)))

    def test_08_invalid_script_path(self):
        base = dict(source="file", script_path="nope.py")
        self.assertIn("SCRIPT_NOT_FOUND", codes(flow(py(**base))))
        for path in ("../secret.py", "/etc/passwd.py", "double.sh"):
            self.assertIn("PATH_NOT_ALLOWED", codes(flow(py(source="file", script_path=path))), path)

    def test_09_unauthorized_command(self):
        self.assertEqual(go(shell("rm -rf x"))["error_code"], "COMMAND_NOT_ALLOWED")
        self.assertEqual(go(shell(command_type="inline", command="id"))["error_code"], "COMMAND_NOT_ALLOWED")
        rt = run(flow(shell("whoami", continue_on_error=True)), check=False)
        self.assertEqual(rt.status, "failed", "continue on error never swallows a refusal")

    def test_10_unauthorized_filesystem_access(self):
        victim = tempfile.NamedTemporaryFile("w", delete=False)
        victim.write("top secret")
        victim.close()
        os.chmod(victim.name, 0o666)                 # Unix permissions alone would allow it
        self.addCleanup(os.unlink, victim.name)
        for code in (f"open({victim.name!r}).read()", f"open({victim.name!r}, 'w')", "open('/etc/passwd').read()",
                     "open('/proc/1/environ').read()", f"open({str(ROOT / 'NOTES.md')!r}).read()"):
            r = go(py(code))
            self.assertEqual(r["status"], "failed", code)
            self.assertIn("PermissionError", r["stderr"], code)
        self.assertEqual(Path(victim.name).read_text(), "top secret")
        self.assertIn("Permission denied", go(shell("cat /etc/passwd"))["stderr"])

    def test_11_retry_after_failure(self):
        rt = run(flow(shell("false", retries=2, retry_interval_seconds=0)))
        self.assertEqual((rt.status, len(rt.calls)), ("failed", 3))
        self.assertEqual([c["attempt"] for c in rt.calls], [1, 2, 3])

    def test_12_continue_on_error(self):
        status = [{"name": "st", "type": "string", "default": ""}, {"name": "code", "type": "integer", "default": None}]
        rt = run(flow(shell("false", continue_on_error=True, outputs=[{"name": "st", "from": "status"}, {"name": "code", "from": "exit_code"}]), variables=status))
        self.assertEqual(rt.status, "succeeded_with_warnings")
        self.assertEqual(rt.outputs, {"st": "failed", "code": 1})
        node = rt.summary()["nodes"]["task"]
        self.assertEqual((node["status"], node["ignored_error"]), ("completed", True))


@needs_sandbox
class Security(unittest.TestCase):
    def test_no_shell_and_no_injection(self):
        for bad in ("echo a; id", "echo a | cat", "echo `id`", "echo $(id)", "echo > x"):
            with self.assertRaises(ValueError):
                parse_lines(bad)
        rt = run(flow(shell("echo ${v}", outputs=[{"name": "out", "from": "stdout"}]), parameters=[{"name": "v", "type": "string", "default": ""}],
                      variables=[{"name": "out", "type": "string", "default": ""}]), {"v": "x; id $(id) && rm"})
        self.assertEqual(rt.outputs["out"], "x; id $(id) && rm")

    def test_runs_unprivileged_with_a_clean_environment(self):
        os.environ["DFX_SECRET_LEAKTEST"] = "must-not-appear"
        os.environ["DATABASE_URL_LEAKTEST"] = "must-not-appear"
        self.addCleanup(os.environ.pop, "DFX_SECRET_LEAKTEST")
        self.addCleanup(os.environ.pop, "DATABASE_URL_LEAKTEST")
        r = go(py("import os\nprint(os.geteuid())\nprint(dict(os.environ))"))
        self.assertNotEqual(r["stdout"].split("\n")[0], "0")
        self.assertNotIn("must-not-appear", r["stdout"])

    def test_no_network(self):
        r = go(py("import socket\nsocket.socket()"))
        self.assertIn("PermissionError", r["stderr"])

    def test_background_processes_are_killed(self):
        marker = "7311"
        go(py(f"import subprocess\nsubprocess.Popen(['/bin/sleep','{marker}'], start_new_session=True)"))
        time.sleep(0.2)
        found = [p for p in os.listdir("/proc") if p.isdigit() and _cmdline(p) == b"/bin/sleep\0" + marker.encode() + b"\0"]
        self.assertEqual(found, [])

    def test_secret_references_are_masked(self):
        os.environ["DFX_SECRET_DEMO_TOKEN"] = "s3cr3t-value-123"
        self.addCleanup(os.environ.pop, "DFX_SECRET_DEMO_TOKEN")
        cfg = py("import os, base64\nv = os.environ['TOKEN']\nprint(v, len(v)); print(base64.b64encode(v.encode()).decode())\nresult = {'leak': v}\nraise_ = 0",
                 env_refs=[{"name": "TOKEN", "ref": "DEMO_TOKEN"}])
        r = go(cfg)
        self.assertEqual(r["status"], "succeeded", r)
        self.assertNotIn("s3cr3t", json.dumps([r["stdout"], r["stderr"], r["outputs"], r["details"]]))
        self.assertIn("**** 16", r["stdout"])

    def test_a_hostile_result_file_cannot_damage_the_run_state(self):
        write = "import os\nopen(os.path.join(os.environ['HOME'], 'result.json'), 'w').write(%r)\nos._exit(%d)"
        for text in ('{"result": "a\\u0000b\\ud800"}', '{"result": NaN}', "[" * 90_000, "not json"):
            r = go(py(write % (text, 0)))
            self.assertEqual(r["status"], "succeeded", text[:30])
            json.dumps(r["outputs"], allow_nan=False).encode("utf-8")
            self.assertNotIn("\x00", r["outputs"].get("result", ""))
        r = go(py(write % ('{"error": "leaked text: hunter2"}', 1)))
        self.assertNotIn("hunter2", r["error_message"])

    def test_environment_variable_rules(self):
        self.assertIn("ENV_NOT_ALLOWED", codes(flow(py(env=[{"name": "LD_PRELOAD", "value": "x"}]))))
        self.assertIn("ENV_NOT_ALLOWED", codes(flow(py(env=[{"name": "OTHER", "value": "x"}]))))
        self.assertIn("ENV_NOT_ALLOWED", codes(flow(py(env=[{"name": "APP_PASSWORD", "value": "x"}]))))
        self.assertIn("ENV_NOT_ALLOWED", codes(flow(py(env_refs=[{"name": "T", "ref": "NOT_A_REF"}]))))

    def test_disabled_until_configured_and_per_organisation(self):
        self.assertEqual(policy.load_policy(""), {})
        self.assertIn("TASKS_DISABLED", codes(flow(shell()), envs={}))
        self.assertEqual(go(shell(), envs={})["error_code"], "TASKS_DISABLED")
        self.assertEqual(policy.for_organization(variant(organizations=["a"]), "b"), {})
        self.assertEqual(policy.for_organization(variant(organizations=[]), "b"), {})

    def test_a_root_service_account_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump({"environments": {"x": {"service_accounts": {"default": {"uid": 0, "gid": 0}}}}}, f)
            f.flush()
            with self.assertRaises(policy.PolicyError):
                policy.load_policy(f.name)

    def test_without_landlock_nothing_is_started(self):
        real = sandbox.landlock_abi
        sandbox.landlock_abi = lambda: 0
        self.addCleanup(setattr, sandbox, "landlock_abi", real)
        self.assertEqual(go(shell())["error_code"], "SANDBOX_UNAVAILABLE")

    def test_public_view_has_no_paths_or_secret_references(self):
        text = json.dumps(policy.public_view(ENVS["standard"]))
        self.assertNotIn("/bin/", text)
        self.assertNotIn("env:", text)

    def test_memory_limit(self):
        r = go(py("x = bytearray(900_000_000)"), envs=variant(memory_mb=256))
        self.assertIn("MemoryError", r["stderr"])


def _cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read()
    except OSError:
        return b""


@needs_sandbox
class Behaviour(unittest.TestCase):
    def test_output_limits_and_encoding(self):
        r = go(py("print('x' * 3_000_000)"), envs=variant(max_output_kb=4))
        self.assertEqual((r["status"], len(r["stdout"]), r["stdout_truncated"]), ("succeeded", 4096, True))
        r = go(py("import sys\nsys.stdout.buffer.write(b'caf\\xe9\\x00')", encoding="latin-1"))
        self.assertEqual(r["stdout"], "café\ufffd")
        self.assertEqual(go(py("print(1)", capture_stdout=False))["stdout"], "")

    def test_arguments_result_and_scripts(self):
        r = go(py(source="file", script_path="double.py", arguments=["21"]))
        self.assertEqual(r["outputs"]["result"], {"value": 21, "doubled": 42})
        r = go(shell(command_type="script_file", script_path="hello.sh", arguments=["a b", "$(id)"]))
        self.assertIn("argument: a b\nargument: $(id)", r["stdout"])
        r = go(py("import sys\noutputs['n'] = len(sys.argv)\nsys.exit(3)", success_exit_codes="3"))
        self.assertEqual((r["status"], r["outputs"]["n"]), ("succeeded", 1))
        self.assertEqual(go(py("result = object()"))["status"], "failed")

    def test_libraries_are_checked_never_installed(self):
        self.assertIn("POLICY_DENIED", codes(flow(py(requirements=["requests"]))))
        r = go(py(requirements=["no-such-lib-xyz"]), envs=variant(allowed_libraries=["no-such-lib-xyz"]))
        self.assertEqual(r["error_code"], "DEPENDENCY_MISSING")

    def test_working_directory_stays_inside_the_work_folder(self):
        work = tempfile.mkdtemp()
        os.chmod(work, 0o755)
        os.mkdir(os.path.join(work, "in"), 0o755)
        os.symlink("/etc", os.path.join(work, "out"))
        self.addCleanup(shutil.rmtree, work)
        envs = variant(work_root=os.path.realpath(work))
        self.assertTrue(go(shell("pwd", working_directory="in"), envs)["stdout"].strip().endswith("/in"))
        for bad in ("out", "../", "/etc", "missing"):
            self.assertEqual(go(shell("pwd", working_directory=bad), envs)["error_code"], "PATH_NOT_ALLOWED", bad)

    def test_disabled_task_is_not_run(self):
        rt = run(flow(shell("false", enabled=False)))
        self.assertEqual((rt.status, rt.calls), ("succeeded", []))
        self.assertTrue(rt.summary()["nodes"]["task"]["disabled"])

    def test_failure_path_through_catch_error(self):
        spec = flow(shell("false"), variables=[{"name": "seen", "type": "string", "default": ""}],
                    extra_nodes=[{"id": "on_error", "type": "catch", "config": {"scope": "nodes", "nodes": ["task"], "recovery": "stop_path"}},
                                 {"id": "note", "type": "set_variable", "config": {"assignments": [{"name": "seen", "expression": "$error_code"}]}}],
                    extra_edges=[{"from": "on_error", "to": "note"}])
        rt = run(spec)
        self.assertEqual((rt.status, rt.variables["seen"]), ("succeeded_with_warnings", "TASK_FAILED"))
        self.assertEqual(rt.summary()["nodes"]["finish"]["status"], "skipped")

    def test_missing_output_is_an_error(self):
        rt = run(flow(py("pass", outputs=[{"name": "n", "from": "result.total"}]), variables=[{"name": "n", "type": "integer", "default": 0}]))
        self.assertIn("OUTPUT_MISSING", rt.reason)

    def test_stop_interrupts_the_process(self):
        asked = time.monotonic() + 0.5
        r = go(shell("sleep 30"), should_stop=lambda: time.monotonic() > asked)
        self.assertEqual((r["status"], r["error_code"]), ("cancelled", "TASK_CANCELLED"))
        self.assertLess(r["duration_ms"], 5000)

    def test_an_interrupted_task_is_not_silently_repeated_after_a_restart(self):
        spec = flow(shell("true"))
        rt = Runtime(spec).start()
        self.assertEqual(len(rt.advance()), 1)
        again = Runtime.from_state(spec, rt.to_state())
        again.recover()
        again.advance()
        self.assertIn("ACTIVITY_INTERRUPTED", again.reason)
        rt = Runtime(flow(shell("true", rerun_if_interrupted=True))).start()
        rt.advance()
        again = Runtime.from_state(flow(shell("true", rerun_if_interrupted=True)), rt.to_state())
        again.recover()
        self.assertEqual(again.advance()[0]["attempt"], 2)


if __name__ == "__main__":
    unittest.main()
