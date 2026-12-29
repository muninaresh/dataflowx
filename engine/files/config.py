"""Design-time rules for the three file components: [(code, message)]."""
from .match import listed
from .paths import FileCheckError, resolve_directory

KINDS = ("file_watcher", "wait_for_file", "file_exists")
UNITS = {"seconds": 1, "minutes": 60, "hours": 3600}
MAX_TIMEOUT = 7 * 24 * 3600
OUTPUTS = {
    "file_exists": ("file_found", "directory_exists", "file_path", "file_name", "file_extension", "file_size", "last_modified", "match_count"),
    "wait_for_file": ("file_found", "file_path", "file_name", "file_extension", "file_size", "last_modified", "detected_at", "wait_seconds", "wait_status"),
    "file_watcher": ("file_path", "file_name", "file_extension", "file_size", "last_modified", "detected_at", "file_count", "files"),
}


def _number(cfg, key, default, low, high):
    value = cfg.get(key, default)
    value = default if value in ("", None) else value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


def check(kind, cfg):
    problems = []

    def bad(message, code="BAD_CONFIG"):
        problems.append((code, message))

    def number(key, label, default, low, high):
        if _number(cfg, key, default, low, high) is None:
            bad(f"{label} must be a number from {low:g} to {high:g}.")

    def templated(value):
        return "${" in str(value or "")

    for key, label in (("directory", "the directory path"),):
        if not templated(cfg.get(key)):
            try:
                resolve_directory("/", cfg.get(key))
            except FileCheckError as exc:
                bad(f"{exc}.", exc.code)
    name = str(cfg.get("file_name") or "").strip()
    if not name and not (kind == "file_watcher" and listed(cfg.get("include"))):
        if not (kind == "file_exists" and cfg.get("check_file") is False):
            bad("enter a file name or pattern.", "MISSING")
    for pattern in [name] + listed(cfg.get("include")) + listed(cfg.get("exclude")):
        if "/" in pattern or "\\" in pattern or pattern in (".", ".."):
            bad(f"'{pattern}' must be a file name or pattern without folders; put folders in the directory path.", "BAD_FILE_NAME")
    if cfg.get("min_size") not in ("", None):
        number("min_size", "the minimum file size (bytes)", 0, 0, 1e15)
    if kind in ("wait_for_file", "file_watcher"):
        number("poll_seconds", "the polling interval (seconds)", 10, 1, 3600)
        if cfg.get("check_stability", True):
            number("stable_seconds", "the stable duration (seconds)", 10, 1, 3600)
    if kind == "wait_for_file":
        if cfg.get("on_timeout", "stop") not in ("stop", "continue", "failure_path"):
            bad("unknown timeout behaviour.")
        if cfg.get("timeout_enabled", True):
            unit = UNITS.get(cfg.get("timeout_unit", "minutes"))
            value = _number(cfg, "timeout_value", 30, 0, 1e9)
            if unit is None or value is None or not 1 <= value * unit <= MAX_TIMEOUT:
                bad("the maximum wait must be from 1 second to 7 days.")
        number("access_retries", "the number of access retries", 3, 0, 1000)
    if kind == "file_watcher":
        number("debounce_seconds", "the debounce period (seconds)", 1, 0, 60)
        number("max_hours", "the maximum monitoring duration (hours)", 0, 0, 24 * 366)
        for key, allowed, label in (("subfolders", ("none", "one", "all"), "sub-folder setting"), ("mode", ("auto", "polling"), "monitoring mode"),
                                    ("trigger_mode", ("every", "once"), "trigger setting"), ("grouping", ("per_file", "batch"), "multiple-file setting"),
                                    ("duplicate_rule", ("version", "content", "name"), "duplicate rule"), ("on_error", ("retry", "stop"), "error handling")):
            if cfg.get(key, allowed[0]) not in allowed:
                bad(f"unknown {label}.")
        if cfg.get("archive"):
            target = str(cfg.get("archive_directory") or "").strip("/")
            if not target:
                bad("enter the archive directory.", "MISSING")
            elif not templated(target):
                try:
                    resolve_directory("/", cfg.get("archive_directory"))
                except FileCheckError as exc:
                    bad(f"archive directory: {exc}.", exc.code)
                watched = str(cfg.get("directory") or "").strip("/")
                if target == watched or (cfg.get("subfolders") != "none" and target.startswith(f"{watched}/" if watched else "")):
                    bad("the archive directory must be outside what is being watched.")
    return problems
