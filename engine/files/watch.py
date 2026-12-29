"""One scan of a File Watcher: what is new and ready. Pure apart from reading the file system; the caller stores the state."""
import hashlib
import os
import shutil
from pathlib import Path

from . import match, paths, scan
from .stability import observe


def evaluate(cfg, state, data_root, connection_folder=None, now=0.0):
    """Returns {"state", "ready": [files], "present": {name: st} on the first scan, "relative", "warning", "next_in"}."""
    from .activity import _location
    directory, relative = _location(cfg, data_root, connection_folder)
    if not paths.is_directory(directory):
        raise paths.FileCheckError(f"the watched directory {relative or '.'!r} does not exist", "DIRECTORY_NOT_FOUND")
    found, unreadable = scan.scan(data_root, directory, match.Matcher(cfg), cfg.get("subfolders", "none"))
    # archived files must not be picked up again
    archive = str(cfg.get("archive_directory") or "").strip("/")
    if cfg.get("archive") and archive:
        found = {n: s for n, s in found.items() if not f"{relative}/{n}".lstrip("/").startswith(archive + "/")}
    state = dict(state or {})
    out = {"relative": relative, "directory": directory, "ready": [], "baseline": [], "next_in": None,
           "warning": f"cannot read sub-folder(s): {', '.join(unreadable[:5])}" if unreadable else None}
    done = {n: v for n, v in (state.get("done") or {}).items() if n in found}
    if not state.get("initialized"):
        state["initialized"] = True
        if not cfg.get("process_existing"):
            out["baseline"] = [_file(relative, directory, n, s, cfg) for n, s in found.items()]
            done = {n: [s.st_size, s.st_mtime_ns] for n, s in found.items()}
    minimum = float(cfg.get("min_size") or 0)
    pending = {n: s for n, s in found.items() if s.st_size >= minimum and done.get(n) != [s.st_size, s.st_mtime_ns]}
    required = float(cfg.get("stable_seconds") or 10) if cfg.get("check_stability", True) else 0
    observed, stable, out["next_in"] = observe(state.get("observed"), pending, now, required)
    for name in stable:
        try:
            if not paths.check_readable(directory / name):
                continue
            out["ready"].append(_file(relative, directory, name, pending[name], cfg, now))
        except paths.FileCheckError as exc:
            out["warning"] = f"{name}: {exc}"
    state.update(observed=observed, done=done)
    out["state"] = state
    return out


def _file(relative, directory, name, st, cfg, now=0.0):
    rule = cfg.get("duplicate_rule", "version")
    path = f"{relative}/{name}" if relative else name
    if rule == "name":
        key = f"name|{path}"
    elif rule == "content":
        try:
            with open(directory / name, "rb") as fh:
                key = f"content|{path}|{hashlib.file_digest(fh, 'sha256').hexdigest()}"
        except OSError:
            key = f"version|{path}|{st.st_size}|{st.st_mtime_ns}"
    else:
        key = f"version|{path}|{st.st_size}|{st.st_mtime_ns}"
    return {"name": name, "path": path, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "key": key, "meta": scan.metadata(relative, name, st, now)}


def archive_file(data_root, path, size, mtime_ns, archive_dir):
    """Moves a processed file into the archive folder, never overwriting. (moved to | None, why not)."""
    source, _ = paths.resolve_directory(data_root, path)
    st = paths.stat_or_none(source, "file")
    if st is None:
        return None, "the file is no longer there"
    if (st.st_size, st.st_mtime_ns) != (size, mtime_ns):
        return None, "the file changed after it was detected and was left in place"
    target_dir, _ = paths.resolve_directory(data_root, archive_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        stem, suffix, n = Path(source).stem, Path(source).suffix, 0
        while True:
            target = target_dir / (Path(source).name if n == 0 else f"{stem}-{n}{suffix}")
            try:                                                   # a hard link fails if the name is taken: no overwrite race
                os.link(source, target)
                os.unlink(source)
                break
            except FileExistsError:
                n += 1
            except OSError:                                        # another file system, or one without hard links
                if target.exists():
                    n += 1
                    continue
                shutil.move(str(source), str(target))
                break
    except OSError as exc:
        return None, str(paths.translate(exc, "archive directory"))
    return target.relative_to(Path(data_root).resolve()).as_posix(), None
