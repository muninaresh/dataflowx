"""One filesystem check for a File Exists step or one poll of a Wait for File step. No sleeping, no database."""
import time

from . import match, paths, scan
from .stability import observe


def _location(cfg, data_root, connection_folder):
    base = ""
    if cfg.get("connection"):
        base = connection_folder(cfg["connection"]) if connection_folder else None
        if base is None:
            raise paths.FileCheckError(f"the file connection {cfg['connection']!r} does not exist", "CONNECTION_NOT_FOUND")
    return paths.resolve_directory(data_root, cfg.get("directory"), base)


def _min_size(cfg):
    return float(cfg.get("min_size") or 0)


def file_exists(cfg, data_root, connection_folder=None, now=None):
    now = time.time() if now is None else now
    directory, relative = _location(cfg, data_root, connection_folder)
    out = {"result": False, "file_found": False, "directory_exists": paths.is_directory(directory), "match_count": 0, "file_path": None,
           "file_name": None, "file_extension": None, "file_size": None, "last_modified": None, "detected_at": scan.iso(now), "reason": None}
    if not out["directory_exists"]:
        if cfg.get("fail_if_no_directory"):
            raise paths.FileCheckError(f"the directory {relative or '.'!r} does not exist", "DIRECTORY_NOT_FOUND")
        return {**out, "reason": "the directory does not exist"}
    if cfg.get("check_file", True) is False:          # only the directory is being checked
        return {**out, "result": True, "reason": "the directory exists"}
    found, _ = scan.scan(data_root, directory, match.Matcher(cfg))
    good = {n: s for n, s in found.items() if s.st_size >= _min_size(cfg)}
    if cfg.get("check_accessible", True):
        good = {n: s for n, s in good.items() if paths.check_readable(directory / n)}
    out["match_count"] = len(good)
    if not good:
        return {**out, "reason": "a matching file is smaller than the minimum size" if found else "no file matches"}
    name = max(good, key=lambda n: (good[n].st_mtime_ns, n))          # the newest
    return {**out, **scan.metadata(relative, name, good[name], now), "result": True}


def poll_wait(cfg, watch, data_root, connection_folder=None, now=None):
    """{"ready": bool, "watch": observations, "next_in": seconds hint, "meta": {...} | None, "seen": n}."""
    now = time.time() if now is None else now
    directory, relative = _location(cfg, data_root, connection_folder)
    out = {"ready": False, "watch": {}, "next_in": None, "meta": None, "seen": 0}
    if not paths.is_directory(directory):
        return out                                    # not there yet: that is what waiting is for
    found, _ = scan.scan(data_root, directory, match.Matcher(cfg))
    out["seen"] = len(found)
    found = {n: s for n, s in found.items() if s.st_size >= _min_size(cfg)}
    required = float(cfg.get("stable_seconds") or 10) if cfg.get("check_stability", True) else 0
    out["watch"], stable, out["next_in"] = observe(watch, found, now, required)
    for name in stable:
        if not cfg.get("check_accessible", True) or paths.check_readable(directory / name):
            out["ready"], out["meta"] = True, scan.metadata(relative, name, found[name], now)
            break
    return out
