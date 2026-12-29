"""Lists the matching files of a directory, optionally with sub-folders. Links to folders are not followed."""
import os
import stat
from datetime import datetime, timezone

from ..workspace_files import is_secret
from .match import extension
from .paths import inside, stat_or_none, translate

MAX_ENTRIES = 50_000          # more than this is reported as an error, never silently cut: a cut list would miss files
DEPTHS = {"none": 0, "one": 1, "all": 32}


class TooManyEntries(Exception):
    pass


def scan(data_root, directory, matcher, subfolders="none", max_entries=MAX_ENTRIES):
    """({relative name: os.stat_result}, [sub-folders that could not be read])."""
    found, unreadable, seen = {}, [], 0
    todo = [(str(directory), "", 0)]
    while todo:
        path, prefix, depth = todo.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    seen += 1
                    if seen > max_entries:
                        raise TooManyEntries(f"the directory holds more than {max_entries} entries; use a narrower directory or archive processed files")
                    name = entry.name
                    if not name.isprintable() or name.lower() == ".git" or is_secret(name):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if depth < DEPTHS.get(subfolders, 0):
                            todo.append((entry.path, f"{prefix}{name}/", depth + 1))
                        continue
                    if not matcher.matches(name) or not inside(data_root, entry.path):
                        continue
                    st = stat_or_none(entry.path, "file")          # None: deleted or renamed while listing
                    if st and stat.S_ISREG(st.st_mode):
                        found[prefix + name] = st
        except OSError as exc:
            if depth == 0:
                raise translate(exc, "directory")
            unreadable.append(prefix.rstrip("/"))
    return found, unreadable


def metadata(relative_directory, name, st, detected_at):
    base = name.rsplit("/", 1)[-1]
    return {"file_found": True, "file_path": f"{relative_directory}/{name}" if relative_directory else name, "file_name": base,
            "file_extension": extension(base), "file_size": st.st_size, "last_modified": iso(st.st_mtime), "detected_at": iso(detected_at)}


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")
