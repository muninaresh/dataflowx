"""The execution environments an administrator allows, read from the JSON file named by DFX_TASK_POLICY.

No file = script tasks cannot run. Nothing in a workflow can widen what the file says: a task only names an environment,
a command, an interpreter, a secret reference ... and each name is looked up here. check_task() is used both when a workflow
is validated and again immediately before a process is started."""
import fnmatch
import json
import os
import re
import shutil
import sys
from pathlib import Path

from .commands import parse_lines

POLICY_ENV = "DFX_TASK_POLICY"
TASK_TYPES = ("shell_task", "python_task")
ENCODINGS = ("utf-8", "latin-1", "cp1252", "utf-16", "ascii")
PRIORITIES = {"normal": 0, "low": 10, "lowest": 19}
LOG_MODES = ("always", "on_failure", "never")
MAX_CODE = 100_000
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_RESERVED = re.compile(r"^(LD_|PYTHON|DFX_|BASH_|GLIBC_)|^(PATH|HOME|TMPDIR|IFS|ENV|SHELLOPTS|BASHOPTS)$")
_SECRETISH = re.compile(r"PASSW|TOKEN|SECRET|API_?KEY|PRIVATE_?KEY|CREDENTIAL", re.I)
_REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,99})(==[A-Za-z0-9.+!_-]{1,40})?$")


class PolicyError(ValueError):
    pass


def _norm(name):
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def _environment(name, raw, base):
    def path(value):
        return None if not value else os.path.realpath(value if os.path.isabs(value) else os.path.join(base, value))

    def program(value):
        if value == "@server":
            return sys.executable
        found = value if os.path.isabs(value) else shutil.which(value)
        return found or value

    accounts = raw.get("service_accounts") or {"default": {"uid": 65534, "gid": 65534}}
    for key, a in accounts.items():
        if not isinstance(a, dict) or int(a.get("uid", 0)) <= 0 or int(a.get("gid", 0)) <= 0:
            raise PolicyError(f"environment {name!r}: service account {key!r} needs a uid and gid above 0 (root is not allowed)")
    scripts = path(raw.get("scripts_dir"))
    return {
        "name": name, "label": raw.get("label") or name, "description": raw.get("description", ""),
        "organizations": [str(o) for o in raw.get("organizations", [])],          # nothing listed = nobody
        "commands": {k: program(v) for k, v in (raw.get("commands") or {}).items()},
        "scripts_dir": scripts, "work_root": path(raw.get("work_root")), "work_root_writable": bool(raw.get("work_root_writable")),
        "interpreters": {k: program(v) for k, v in (raw.get("interpreters") or {}).items()},
        "shell": raw.get("shell") or "/bin/bash",
        "allow_inline_shell": raw.get("allow_inline_shell") is True, "allow_inline_python": raw.get("allow_inline_python") is True,
        "env_names": list(raw.get("env_names") or []), "env_refs": dict(raw.get("env_refs") or {}),
        "allowed_libraries": list(raw.get("allowed_libraries") or []),
        "max_timeout_seconds": min(int(raw.get("max_timeout_seconds", 300)), 86_400),
        "memory_mb": int(raw.get("memory_mb", 1024)), "max_file_mb": int(raw.get("max_file_mb", 50)),
        "max_processes": int(raw.get("max_processes", 256)), "max_output_kb": max(1, min(int(raw.get("max_output_kb", 256)), 1024)),
        "network": raw.get("network") is True, "service_accounts": accounts,
        "read_paths": [path(p) for p in raw.get("read_paths") or []],
        "require_landlock": raw.get("require_landlock") is not False,
    }


def load_policy(file=None):
    """{name: environment}. {} when nothing is configured; PolicyError when the file cannot be used."""
    file = file if file is not None else os.environ.get(POLICY_ENV, "")
    if not str(file).strip():
        return {}
    try:
        raw = json.loads(Path(file).read_text(encoding="utf-8"))
        base = str(Path(file).resolve().parent)
        return {str(n): _environment(str(n), e, base) for n, e in raw["environments"].items()}
    except PolicyError:
        raise
    except Exception as exc:
        raise PolicyError(f"the task policy file cannot be used ({type(exc).__name__})") from None


def for_organization(environments, org_id):
    return {n: e for n, e in environments.items() if "*" in e["organizations"] or str(org_id) in e["organizations"]}


def approved_scripts(env, suffix=None):
    base = env["scripts_dir"]
    if not base or not os.path.isdir(base):
        return []
    out = []
    for folder, _, files in os.walk(base):
        for f in files:
            if suffix is None or f.endswith(suffix):
                out.append(os.path.relpath(os.path.join(folder, f), base))
        if len(out) > 500:
            break
    return sorted(out)


def public_view(env):
    """What the designer may know: names only, never server paths or secret references."""
    return {"name": env["name"], "label": env["label"], "description": env["description"], "commands": sorted(env["commands"]),
            "interpreters": sorted(env["interpreters"]), "allow_inline_shell": env["allow_inline_shell"],
            "allow_inline_python": env["allow_inline_python"], "libraries": sorted(env["allowed_libraries"]),
            "env_refs": sorted(env["env_refs"]), "env_names": env["env_names"], "service_accounts": sorted(env["service_accounts"]),
            "max_timeout_seconds": env["max_timeout_seconds"], "network": env["network"],
            "shell_scripts": approved_scripts(env, ".sh"), "python_scripts": approved_scripts(env, ".py")}


def inside(base, relative):
    """The real path of `relative` below `base`, or None when it is absolute, contains .. or a link leads outside."""
    rel = str(relative or "")
    if not base or "\x00" in rel or os.path.isabs(rel) or ".." in Path(rel).parts:
        return None
    real = os.path.realpath(os.path.join(base, rel))
    return real if real == base or real.startswith(base.rstrip("/") + "/") else None


def exit_codes(text):
    try:
        codes = {int(x) for x in str(text if text not in (None, "") else "0").split(",") if x.strip() != ""}
    except ValueError:
        codes = set()
    if not codes or any(not 0 <= c <= 255 for c in codes):
        raise ValueError("success exit codes must be numbers from 0 to 255, separated by commas")
    return codes


def check_task(kind, cfg, environments):
    """[(code, message)]. environments=None: only check what does not depend on the server's policy."""
    out = []
    bad = lambda code, message: out.append((code, message))
    rows = lambda key: [r for r in cfg.get(key) or [] if isinstance(r, dict)]
    for key, lo, hi, default, what in (("retries", 0, 10, 0, "retry count"), ("retry_interval_seconds", 0, 3600, 30, "retry interval"),
                                       ("timeout_seconds", 1, 86_400, 60, "execution timeout")):
        try:
            if not lo <= int(str(cfg.get(key, default))) <= hi:
                raise ValueError
        except (TypeError, ValueError):
            bad("BAD_CONFIG", f"the {what} must be a whole number from {lo} to {hi}.")
    try:
        exit_codes(cfg.get("success_exit_codes"))
    except ValueError as exc:
        bad("BAD_CONFIG", f"{exc}.")
    for key, allowed, default in (("encoding", ENCODINGS, "utf-8"), ("priority", PRIORITIES, "normal"), ("log_output", LOG_MODES, "always")):
        if cfg.get(key, default) not in allowed:
            bad("BAD_CONFIG", f"unknown {key.replace('_', ' ')} setting.")
    args = cfg.get("arguments") or []
    if not isinstance(args, list) or len(args) > 100 or any(not isinstance(a, str) or "\x00" in a or len(a) > 4000 for a in args):
        bad("BAD_CONFIG", "arguments must be a list of at most 100 text values.")
        args = []
    names = []
    for row in rows("env") + rows("env_refs"):
        name = str(row.get("name") or "")
        names.append(name)
        if not _ENV_NAME.match(name) or _RESERVED.search(name):
            bad("ENV_NOT_ALLOWED", f"environment variable name {name!r} is not valid or is reserved.")
    if len(names) != len(set(names)):
        bad("BAD_CONFIG", "an environment variable is set twice.")
    for row in rows("env"):
        if _SECRETISH.search(str(row.get("name") or "")):
            bad("ENV_NOT_ALLOWED", f"'{row.get('name')}' looks like a secret: use an environment variable reference, not a value.")

    command_lines, path, suffix = [], None, None
    if kind == "shell_task":
        mode = cfg.get("command_type", "command")
        if mode not in ("command", "script_file", "inline"):
            bad("BAD_CONFIG", "unknown command type.")
        elif mode == "script_file":
            path, suffix = str(cfg.get("script_path") or ""), ".sh"
        elif not str(cfg.get("command") or "").strip():
            bad("MISSING", "enter the command." if mode == "command" else "enter the script.")
        elif len(str(cfg["command"])) > MAX_CODE:
            bad("BAD_CONFIG", "the script is too long.")
        elif mode == "command":
            try:
                command_lines = parse_lines(cfg["command"])
            except ValueError as exc:
                bad("BAD_COMMAND", f"{exc}")
            if len(command_lines) > 1 and args:
                bad("BAD_CONFIG", "execution arguments can only be used with a single command line.")
    else:
        source = cfg.get("source", "inline")
        if source == "file":
            path, suffix = str(cfg.get("script_path") or ""), ".py"
        elif source != "inline":
            bad("BAD_CONFIG", "unknown Python source.")
        else:
            code = str(cfg.get("code") or "")
            if not code.strip():
                bad("MISSING", "enter the Python code.")
            elif len(code) > MAX_CODE:
                bad("BAD_CONFIG", "the Python code is too long.")
            else:
                try:
                    compile(code, "<task>", "exec")        # parses only; nothing is executed
                except SyntaxError as exc:
                    bad("PYTHON_SYNTAX", f"Python syntax error on line {exc.lineno}: {exc.msg}.")
                except (ValueError, RecursionError, MemoryError) as exc:
                    bad("PYTHON_SYNTAX", f"the Python code cannot be parsed ({type(exc).__name__}).")
        seen = set()
        for row in rows("inputs"):
            name = str(row.get("name") or "")
            if not _ENV_NAME.match(name) or name in seen:
                bad("BAD_CONFIG", f"input name {name!r} is empty, repeated or not valid.")
            seen.add(name)
        for req in cfg.get("requirements") or []:
            if not _REQUIREMENT.match(str(req)):
                bad("BAD_CONFIG", f"library {req!r} must be a package name, optionally name==version.")
    if path is not None:
        if not path.strip():
            bad("MISSING", "enter the script file path.")
        elif os.path.isabs(path) or ".." in Path(path).parts:
            bad("PATH_NOT_ALLOWED", "the script path must be relative to the environment's approved scripts folder, without '..'.")
        elif not path.endswith(suffix):
            bad("PATH_NOT_ALLOWED", f"the script must be a {suffix} file.")
    wd = str(cfg.get("working_directory") or "")
    if wd and (os.path.isabs(wd) or ".." in Path(wd).parts):
        bad("PATH_NOT_ALLOWED", "the working directory must be a relative path without '..'.")
    if environments is None:
        return out

    # ---- against the server's policy
    name = str(cfg.get("environment") or "")
    if not environments:
        bad("TASKS_DISABLED", "script tasks are not enabled on this server (no execution environment is allowed for this organisation).")
        return out
    env = environments.get(name)
    if not env:
        bad("POLICY_DENIED", "choose an execution environment." if not name else f"execution environment {name!r} is not available.")
        return out
    try:
        if int(str(cfg.get("timeout_seconds", 60))) > env["max_timeout_seconds"]:
            bad("POLICY_DENIED", f"the timeout is above this environment's maximum of {env['max_timeout_seconds']} seconds.")
    except (TypeError, ValueError):
        pass
    if (cfg.get("service_account") or "default") not in env["service_accounts"]:
        bad("POLICY_DENIED", "that service account is not allowed in this environment.")
    for line in command_lines:
        if line[0] not in env["commands"]:
            bad("COMMAND_NOT_ALLOWED", f"command {line[0]!r} is not on this environment's approved list.")
    if kind == "shell_task" and cfg.get("command_type") == "inline" and not env["allow_inline_shell"]:
        bad("COMMAND_NOT_ALLOWED", "inline shell scripts are not allowed in this environment.")
    if kind == "python_task":
        interpreter = cfg.get("interpreter") or ""
        if interpreter not in env["interpreters"]:
            bad("POLICY_DENIED", "choose an approved Python interpreter." if not interpreter else f"Python interpreter {interpreter!r} is not approved.")
        if cfg.get("source", "inline") == "inline" and not env["allow_inline_python"]:
            bad("COMMAND_NOT_ALLOWED", "inline Python code is not allowed in this environment; use an approved script file.")
        allowed = {_norm(x) for x in env["allowed_libraries"]}
        for req in cfg.get("requirements") or []:
            m = _REQUIREMENT.match(str(req))
            if m and _norm(m.group(1)) not in allowed:
                bad("POLICY_DENIED", f"library {m.group(1)!r} is not on this environment's allowed list.")
    if path and suffix and not any(c == "PATH_NOT_ALLOWED" for c, _ in out):
        real = inside(env["scripts_dir"], path)
        if real is None:
            bad("PATH_NOT_ALLOWED", "that script path is outside the approved scripts folder.")
        elif not os.path.isfile(real):
            bad("SCRIPT_NOT_FOUND", f"there is no approved script {path!r}.")
    for row in rows("env"):
        if not any(fnmatch.fnmatchcase(str(row.get("name")), p) for p in env["env_names"]):
            bad("ENV_NOT_ALLOWED", f"environment variable '{row.get('name')}' is not allowed in this environment.")
    for row in rows("env_refs"):
        if row.get("ref") not in env["env_refs"]:
            bad("ENV_NOT_ALLOWED", f"'{row.get('ref')}' is not an environment variable reference of this environment.")
    return out
