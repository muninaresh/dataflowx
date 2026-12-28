"""Runs one Shell / Command or Python task in the sandbox and reports what happened. No database, no web framework.

run_task() never raises for an expected problem: a refusal (policy, path, missing sandbox) is a Result with status 'refused'."""
import base64
import glob
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from ..secrets import resolve_secret
from . import sandbox
from .commands import parse_lines
from .policy import PRIORITIES, check_task, exit_codes, inside

HERE = Path(__file__).resolve().parent
SYSTEM_READ = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc/ld.so.cache", "/etc/localtime", "/etc/alternatives",
               "/dev/urandom", "/dev/random", "/dev/zero"] + glob.glob("/etc/python3*")      # Debian / Ubuntu keep sitecustomize there
NETWORK_READ = ["/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/ssl", "/etc/ca-certificates"]
NO_LANDLOCK_ENV = "DFX_TASK_ALLOW_NO_LANDLOCK"


def _now():
    return datetime.now(timezone.utc)


def mask(value, secrets):
    """Replace every known secret value (and its base64 form) in text, lists and objects."""
    if isinstance(value, str):
        for s in secrets:
            value = value.replace(s, "****")
        return value
    if isinstance(value, list):
        return [mask(v, secrets) for v in value]
    if isinstance(value, dict):
        return {mask(k, secrets): mask(v, secrets) for k, v in value.items()}
    return value


def _storable(value):
    """What a script returns goes into the database: no NUL characters and no unpaired surrogates."""
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_storable(v) for v in value]
    if isinstance(value, dict):
        return {_storable(k): _storable(v) for k, v in value.items()}
    return value


def _no_constants(name):
    raise ValueError(f"{name} is not allowed")


def _clean(data, encoding, secrets, limit):
    text = _storable(data.decode(encoding, errors="replace"))
    text = mask(text, secrets)                                # before cutting, so a secret is never cut in half and missed
    return (text[:limit], True) if len(text) > limit else (text, False)


def _run_process(spec, deadline, should_stop, keep):
    """One sandboxed program. keep: bytes to retain per stream (the rest is read and dropped)."""
    read_fd, write_fd = os.pipe()
    proc = subprocess.Popen([sys.executable, "-I", "-S", str(HERE / "sandbox.py"), str(write_fd)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(write_fd,), start_new_session=True, shell=False,
                            env={"PATH": "/usr/bin:/bin"}, close_fds=True)
    os.close(write_fd)
    proc.stdin.write(json.dumps(spec).encode())
    proc.stdin.close()
    out, err, dropped = bytearray(), bytearray(), {"out": False, "err": False}
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ, ("out", out))
    sel.register(proc.stderr, selectors.EVENT_READ, ("err", err))
    ended, asked_at, open_streams = None, None, 2
    while open_streams:
        for key, _ in sel.select(0.1):
            chunk = os.read(key.fileobj.fileno(), 65536)
            name, buf = key.data
            if not chunk:
                sel.unregister(key.fileobj)
                open_streams -= 1
            else:
                room = keep - len(buf)
                buf.extend(chunk[:max(room, 0)])
                dropped[name] = dropped[name] or len(chunk) > room
        if ended is None:
            if time.monotonic() >= deadline:
                ended = "timed_out"
            elif should_stop and should_stop():
                ended = "cancelled"
            if ended:
                proc.send_signal(signal.SIGTERM)             # the supervisor kills everything the task started
                asked_at = time.monotonic()
        elif time.monotonic() - asked_at > 5:
            proc.kill()
            break
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    sel.close()
    raw = os.read(read_fd, 4096)
    os.close(read_fd)
    proc.stdout.close()
    proc.stderr.close()
    try:
        report = json.loads(raw[raw.rindex(b"{"):]) if raw else {}
    except ValueError:
        report = {}
    return report, ended, out, err, dropped


def _read_result(path):
    """The task wrote this file: never follow a link it may have put there, never block on a pipe."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {}
        data = json.loads(os.read(fd, 300_000) or b"{}", parse_constant=_no_constants)
        return _storable(data) if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}
    finally:
        os.close(fd)


def run_task(kind, cfg, environments, *, inputs=None, arguments=None, env_values=None, commands=None, context=None, should_stop=None):
    """environments: the ones this organisation may use. arguments / env_values / commands: already resolved from workflow values.
    Returns a dict: status succeeded | failed | timed_out | cancelled | refused, exit_code, stdout, stderr, outputs, error_code, ..."""
    started, clock = _now(), time.monotonic()
    result = {"status": "refused", "exit_code": None, "stdout": "", "stderr": "", "stdout_truncated": False, "stderr_truncated": False,
              "outputs": {}, "error_code": None, "error_message": None, "started_at": started, "details": {}}

    def done(status, code=None, message=None):
        result.update(status=status, error_code=code, error_message=message, finished_at=_now(),
                      duration_ms=int((time.monotonic() - clock) * 1000))
        return result

    problems = check_task(kind, cfg, environments)            # again, now: the policy may have changed since validation
    if problems:
        return done("refused", problems[0][0], problems[0][1])
    env = environments[cfg["environment"]]
    landlock = bool(sandbox.landlock_abi())
    if not sandbox.seccomp_supported() or (not landlock and (env["require_landlock"] or os.environ.get(NO_LANDLOCK_ENV) != "1")):
        return done("refused", "SANDBOX_UNAVAILABLE", "this server's kernel cannot isolate tasks, so the task was not started.")

    secrets, task_env = [], {}
    for row in cfg.get("env_refs") or []:
        try:
            value = resolve_secret(env["env_refs"][row["ref"]])
        except ValueError as exc:
            return done("refused", "SECRET_UNAVAILABLE", f"reference '{row['ref']}': {exc}")
        task_env[row["name"]] = value
        if len(value) >= 3:
            secrets += [value, base64.b64encode(value.encode()).decode()]
    secrets.sort(key=len, reverse=True)
    for row in (env_values if env_values is not None else cfg.get("env") or []):
        task_env[row["name"]] = str(row.get("value", ""))

    account = env["service_accounts"][cfg.get("service_account") or "default"]
    as_root = os.geteuid() == 0
    timeout = int(cfg.get("timeout_seconds", 60))
    keep = env["max_output_kb"] * 1024
    scratch = tempfile.mkdtemp(prefix="dfx-task-")
    try:
        cwd, writable = scratch, [scratch, "/dev/null"]
        readable = SYSTEM_READ + env["read_paths"] + (NETWORK_READ if env["network"] else []) + ([env["scripts_dir"]] if env["scripts_dir"] else [])
        wd = str(cfg.get("working_directory") or "")
        if wd:
            cwd = inside(env["work_root"], wd)
            if cwd is None:
                return done("refused", "PATH_NOT_ALLOWED", "that working directory is outside this environment's work folder.")
            if not os.path.isdir(cwd):
                return done("refused", "PATH_NOT_ALLOWED", f"working directory {wd!r} does not exist.")
            (writable if env["work_root_writable"] else readable).append(cwd)
        args = list(arguments if arguments is not None else cfg.get("arguments") or [])

        def write(name, content):
            path = os.path.join(scratch, name)
            with open(path, "x", encoding="utf-8") as f:
                f.write(content)
            return path

        result_file, programs = None, []
        if kind == "python_task":
            interpreter = env["interpreters"][cfg["interpreter"]]
            for p in (interpreter, os.path.realpath(interpreter)):      # a virtual environment and the Python it was made from
                prefix = os.path.dirname(os.path.dirname(p))
                if prefix not in ("", "/"):
                    readable.append(prefix)
            inline = cfg.get("source", "inline") == "inline"
            script = write("task.py", str(cfg.get("code"))) if inline else inside(env["scripts_dir"], cfg["script_path"])
            result_file = os.path.join(scratch, "result.json")
            write("runner.py", (HERE / "pyrunner.py").read_text(encoding="utf-8"))
            write("spec.json", json.dumps({"script": script, "arguments": args, "inputs": inputs or {}, "result_file": result_file,
                                           "requirements": list(cfg.get("requirements") or [])}))
            programs = [[interpreter, "-I", "-B", "-u", os.path.join(scratch, "runner.py"), os.path.join(scratch, "spec.json")]]
            result["details"] = {"interpreter": cfg["interpreter"], "source": cfg.get("source", "inline"), "script": cfg.get("script_path") if not inline else None}
        else:
            mode = cfg.get("command_type", "command")
            if mode == "command":
                lines = commands if commands is not None else parse_lines(cfg.get("command"))
                for line in lines:
                    if line[0] not in env["commands"]:
                        return done("refused", "COMMAND_NOT_ALLOWED", f"command {line[0]!r} is not on this environment's approved list.")
                    programs.append([env["commands"][line[0]], *line[1:]])
                if programs and args:
                    programs[0] += args
                result["details"] = {"command_type": mode, "commands": [mask(x[0], secrets) for x in lines]}
            else:
                script = write("task.sh", str(cfg.get("command"))) if mode == "inline" else inside(env["scripts_dir"], cfg["script_path"])
                programs = [[env["shell"], "--noprofile", "--norc", script, *args]]
                result["details"] = {"command_type": mode, "script": cfg.get("script_path") if mode == "script_file" else None}
        if not programs:
            return done("refused", "MISSING", "there is no command to run.")
        if as_root:
            for folder, _, files in os.walk(scratch):
                for p in [folder] + [os.path.join(folder, f) for f in files]:
                    os.chown(p, int(account["uid"]), int(account["gid"]))
        result["details"].update(environment=env["name"], service_account=cfg.get("service_account") or "default",
                                 run_as_uid=int(account["uid"]) if as_root else os.geteuid(), arguments=len(args),
                                 working_directory=wd or "(temporary folder)", env_names=sorted(task_env),
                                 filesystem_sandbox="landlock" if landlock else "unix permissions only", network=env["network"])
        ctx = context or {}
        base_env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": scratch, "TMPDIR": scratch, "LANG": "C.UTF-8",
                    "PYTHONIOENCODING": "utf-8", "DFX_EXECUTION_ID": str(ctx.get("execution_id", "")),
                    "DFX_WORKFLOW_NAME": str(ctx.get("workflow_name", "")), "DFX_TASK_NAME": str(ctx.get("task_name", ""))}

        ok_codes = exit_codes(cfg.get("success_exit_codes"))
        deadline = time.monotonic() + timeout
        out, err, cut = bytearray(), bytearray(), {"out": False, "err": False}
        exit_code, ended, report = None, None, {}
        for argv in programs:
            spec = {"argv": argv, "env": {**base_env, **task_env}, "cwd": cwd, "read": [p for p in readable if p], "write": writable,
                    "uid": int(account["uid"]), "gid": int(account["gid"]), "network": env["network"], "landlock": landlock,
                    "nice": PRIORITIES[cfg.get("priority", "normal")],
                    "limits": {"memory_mb": env["memory_mb"], "cpu_seconds": timeout + 5, "file_mb": env["max_file_mb"], "processes": env["max_processes"]}}
            report, ended, o, e, d = _run_process(spec, deadline, should_stop, keep * 2 + 8192 - min(len(out), len(err)))
            out += o
            err += e
            cut = {k: cut[k] or d[k] for k in cut}
            if report.get("sandbox_error"):
                return done("refused", "SANDBOX_UNAVAILABLE", mask(f"the task was not started: {report['sandbox_error']}", secrets))
            exit_code = report.get("exit_code")
            if ended or exit_code not in ok_codes:
                break
        result["exit_code"] = exit_code
        payload = _read_result(result_file) if result_file else {}
        encoding = cfg.get("encoding", "utf-8")
        for name, buf, key, capture in (("stdout", out, "out", "capture_stdout"), ("stderr", err, "err", "capture_stderr")):
            text, shortened = _clean(bytes(buf), encoding, secrets, keep)
            result[name] = text if cfg.get(capture, True) is not False else ""
            result[f"{name}_truncated"] = shortened or cut[key]
        outputs = mask(payload.get("outputs") if isinstance(payload.get("outputs"), dict) else {}, secrets)
        if payload.get("result") is not None:
            outputs["result"] = mask(payload["result"], secrets)
        outputs.update(stdout=result["stdout"].rstrip("\n"), stderr=result["stderr"].rstrip("\n"), exit_code=exit_code)
        result["outputs"] = outputs

        if ended == "timed_out":
            outputs["status"] = "timed_out"
            return done("timed_out", "TASK_TIMEOUT", f"the task did not finish within {timeout} seconds and was stopped.")
        if ended == "cancelled":
            outputs["status"] = "cancelled"
            return done("cancelled", "TASK_CANCELLED", "the task was stopped before it finished.")
        if exit_code in ok_codes:
            outputs["status"] = "succeeded"
            return done("succeeded")
        outputs["status"] = "failed"
        # messages reach the run log, which more people can read than the output: they never quote the output
        error = payload.get("error")               # written by the task: only a plain exception name may reach the run log
        error = error if isinstance(error, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", error) else None
        if error == "DEPENDENCY_MISSING":
            return done("failed", "DEPENDENCY_MISSING", "a required library is not installed for the chosen interpreter (see the task's error output).")
        if error in ("SyntaxError", "IndentationError", "TabError"):
            return done("failed", "PYTHON_SYNTAX_ERROR", "the Python script has a syntax error (see the task's error output).")
        if error:
            return done("failed", "TASK_FAILED", f"Python raised {error} (see the task's error output).")
        how = "no exit code" if exit_code is None else f"signal {-exit_code}" if exit_code < 0 else f"exit code {exit_code}"
        return done("failed", "TASK_FAILED", f"the task ended with {how}.")
    except OSError as exc:
        return done("failed", "ENVIRONMENT_ERROR", f"the execution environment could not be prepared ({type(exc).__name__}).")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
