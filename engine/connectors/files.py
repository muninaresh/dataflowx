"""File connector: a folder (relative to the server's data root) holding flat files.

A file connection stores only `directory`. Every path a node or the browser uses is relative to that folder and is
refused when it would leave it (.., absolute paths, symlinks that point elsewhere).
Operations mirror the database connectors where they make sense: test, list_files, preview.
"""
import csv
from pathlib import Path

from .. import delimiters, filelist

DEFAULT_DIRECTORY = ""
FILE_EXTENSIONS = (".csv", ".tsv", ".txt", ".lst", ".list")      # .lst / .list: list files of an Indirect Source (M29)
MAX_LISTING = 1000


def validate_config(cfg):
    """Problems with a file connection's settings (empty list = fine)."""
    d = str(cfg.get("directory", "")).strip().replace("\\", "/")
    problems = []
    if d.startswith("/") or (len(d) > 1 and d[1] == ":"):
        problems.append("The folder must be relative to the server's data folder (no leading / or drive letter).")
    if any(part == ".." for part in d.split("/")):
        problems.append("The folder may not contain '..'.")
    if len(d) > 200:
        problems.append("The folder path is too long (200 characters at most).")
    if "\x00" in d:
        problems.append("The folder contains an invalid character.")
    msg = delimiters.problem(cfg.get("delimiter", ","))
    if msg:
        problems.append(f"Delimiter: {msg[0].upper()}{msg[1:]}.")
    return problems


def normalize_directory(directory):
    d = str(directory or "").strip().replace("\\", "/").strip("/")
    return "/".join(p for p in d.split("/") if p and p != ".")


def root_of(data_root, cfg):
    """The connection's folder as an absolute path inside data_root (ValueError when it escapes)."""
    root = Path(data_root).resolve()
    base = (root / normalize_directory(cfg.get("directory", ""))).resolve()
    if base != root and root not in base.parents:
        raise ValueError("the folder of this connection is outside the data folder")
    return base


def resolve(data_root, cfg, rel):
    """Absolute path of `rel` inside the connection's folder; ValueError when it would leave that folder."""
    rel = str(rel or "").replace("\\", "/")
    if "\x00" in rel:
        raise ValueError("invalid file name")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        raise ValueError("a file path must be relative to the connection's folder")
    base = root_of(data_root, cfg)
    p = (base / rel).resolve()
    if p != base and base not in p.parents:
        raise ValueError(f"{rel!r} is outside the connection's folder")
    return p


def rel_path(data_root, cfg, absolute):
    return Path(absolute).resolve().relative_to(root_of(data_root, cfg)).as_posix()


def to_data_path(cfg, rel):
    """Path for the CSV operators, which are relative to the data root: folder + file path (checked by resolve())."""
    d = normalize_directory(cfg.get("directory", ""))
    r = str(rel or "").replace("\\", "/").lstrip("/")
    return f"{d}/{r}" if d else r


def test(cfg, data_root):
    base = root_of(data_root, cfg)
    if not base.is_dir():
        raise ValueError(f"folder {normalize_directory(cfg.get('directory', '')) or '(data folder)'!r} does not exist on the server")
    count = sum(1 for p in base.iterdir() if p.is_file() and p.suffix.lower() in FILE_EXTENSIONS)
    return {"ok": True, "directory": normalize_directory(cfg.get("directory", "")) or ".", "files": count}


def list_files(cfg, data_root, sub=""):
    """Folders and flat files directly inside `sub` (relative to the connection's folder), folders first."""
    base = resolve(data_root, cfg, sub)
    if not base.is_dir():
        raise ValueError(f"folder {sub or '.'!r} not found")
    root = root_of(data_root, cfg)
    entries = []
    for p in sorted(base.iterdir(), key=lambda q: (not q.is_dir(), q.name.lower())):
        if p.name.startswith("."):
            continue
        try:
            rp = p.resolve()
            if rp != root and root not in rp.parents:        # a symlink pointing out of the folder is not shown
                continue
            if p.is_dir():
                entries.append({"name": p.name, "path": p.relative_to(root).as_posix(), "kind": "folder"})
            elif p.suffix.lower() in FILE_EXTENSIONS:
                st = p.stat()
                entries.append({"name": p.name, "path": p.relative_to(root).as_posix(), "kind": "file", "size": st.st_size})
        except OSError:
            continue
        if len(entries) >= MAX_LISTING:
            break
    here = base.relative_to(root).as_posix()
    return {"path": "" if here == "." else here, "entries": entries}


def preview(cfg, data_root, rel, delimiter=None, limit=20):
    """Header and the first rows of a flat file, as text."""
    p = resolve(data_root, cfg, rel)
    if not p.is_file():
        raise ValueError(f"file {rel!r} not found")
    delim = delimiters.normalize(delimiter or cfg.get("delimiter", ","))
    with open(p, newline="", encoding="utf-8-sig") as fh:
        rd = csv.reader(fh, delimiter=delim)
        header = next(rd, None) or []
        rows = []
        for row in rd:
            rows.append(row)
            if len(rows) >= limit:
                break
    return header, rows


def inspect_list_file(cfg, data_root, list_rel, source_dir="", encoding="utf-8-sig", limit=200):
    """What an Indirect Source would do with this list file: every listed name (in order) with whether it can be used.
    Reads names and checks that the files exist; it does not read any data. Raises ValueError with a message for the user
    when the list file or the source directory cannot be used. Used by the \"select list file\" window and by the Check button."""
    list_rel = str(list_rel or "").replace("\\", "/")
    list_path = resolve(data_root, cfg, list_rel)
    if not list_path.is_file():
        raise ValueError(f"list file {list_rel!r} not found")
    base = resolve(data_root, cfg, source_dir or "")
    if not base.is_dir():
        raise ValueError(f"source directory {str(source_dir or '.')!r} does not exist")
    listing = filelist.build_listing(list_path, base, root_of(data_root, cfg), encoding)     # ListFileError is a ValueError
    rows, ok = [], 0
    for e in listing.entries:
        msg = e.problem or (f"listed more than once (first on line {e.duplicate_of})" if e.duplicate_of else "") or filelist.access_problem(e.path)
        ok += 0 if msg else 1
        if len(rows) < limit:
            rows.append({"line": e.line, "name": e.text, "ok": not msg, "message": msg})
    return {"total": len(listing.entries), "usable": ok, "blank_lines": listing.blank_lines, "entries": rows, "truncated": len(listing.entries) > limit}


def short_error(exc, cfg=None):
    return " ".join(str(exc).split())[:300]
