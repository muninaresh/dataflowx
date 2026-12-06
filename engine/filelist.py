"""Indirect flat file loading (M29): reading a LIST FILE and turning its lines into safe, ordered data-file paths.

A list file is a plain text manifest: one data file name per line. The names are resolved against a SOURCE DIRECTORY.
This module only deals with the manifest and with paths. It never parses a data file (the existing CSV reader does that),
and it has no web framework or database dependency, so every rule below is unit-tested on its own.

Rules (the security model is the one of file connections, engine/connectors/files.py):
  * one name per line; blank lines are ignored; leading/trailing white space is trimmed; a UTF-8 byte order mark is ignored
  * both \\ and / separate folders; names are relative to the source directory
  * an absolute path (/x, C:\\x, \\\\server\\share), a '..' segment or a NUL character is refused: the file connections never allow them
  * a name must stay inside the source directory after symbolic links are followed (and inside the connection's folder)
  * wildcard characters (* ? [ ]) are refused for now (reserved for a later milestone)
  * the same file listed twice (also under different spellings: a.csv, ./a.csv, sub/../a.csv) is reported, with both line numbers
  * the list file itself is never a data file
  * the order of the list is kept
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

MAX_LIST_BYTES = 8 * 1024 * 1024     # a manifest larger than this is not a manifest
MAX_ENTRIES = 10_000                 # data files per Source; each one is opened once while the mapping is validated
MAX_NAME_LENGTH = 400
WILDCARDS = "*?[]"


class ListFileError(ValueError):
    """The list file itself cannot be used (missing, unreadable, empty, too large, wrong encoding)."""


@dataclass
class Entry:
    """One line of the list file."""
    line: int                 # 1-based line number in the list file
    text: str                 # the name as written (trimmed)
    rel: str = ""             # normalised name: forward slashes, relative to the source directory
    path: Path = None         # absolute path, when the name is acceptable
    problem: str = ""         # why the name cannot be used (empty = acceptable so far)
    duplicate_of: int = 0     # line number of the first entry that names the same file


@dataclass
class Listing:
    list_path: Path
    source_dir: Path
    entries: list = field(default_factory=list)
    blank_lines: int = 0


def normalize_name(raw):
    """Trimmed name with forward slashes; '' when nothing is left."""
    return str(raw or "").strip().replace("\\", "/")


def name_problem(name, wildcards=True):
    """Why a (normalised) name is not acceptable on its own, or '' when it is. Pure text rules, no file system access.
    wildcards=False skips the wildcard rule (used for the list file's own path, which is chosen in a browser, not typed in a list)."""
    if not name:
        return "the name is empty"
    if "\x00" in name:
        return "the name contains an invalid character"
    if len(name) > MAX_NAME_LENGTH:
        return f"the name is longer than {MAX_NAME_LENGTH} characters"
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return "absolute paths are not allowed; use a path relative to the source directory"
    if any(part == ".." for part in name.split("/")):
        return "the path leaves the source directory ('..' is not allowed)"
    if wildcards and any(ch in name for ch in WILDCARDS):
        return "wildcard patterns are not supported yet; list each file name"
    return ""


def _inside(path, base):
    return path == base or base in path.parents


def read_list_file(list_path, encoding="utf-8-sig"):
    """The raw lines of a list file as [(line number, trimmed text)] without the blank lines, plus the number of blank lines.
    Raises ListFileError with a message for the user."""
    p = Path(list_path)
    try:
        if not p.is_file():
            raise ListFileError("the list file does not exist" if not p.exists() else "the list file is not a file")
        size = p.stat().st_size
        if size > MAX_LIST_BYTES:
            raise ListFileError(f"the list file is larger than {MAX_LIST_BYTES // (1024 * 1024)} MB; a list file names data files, it does not hold data")
        with open(p, newline="", encoding=encoding) as fh:
            text = fh.read()
    except ListFileError:
        raise
    except UnicodeDecodeError:
        raise ListFileError(f"the list file cannot be read as {encoding} text (is it a text file?)")
    except PermissionError:
        raise ListFileError("the list file cannot be read (no permission)")
    except OSError as exc:
        raise ListFileError(f"the list file cannot be read ({exc.strerror or type(exc).__name__})")
    lines, blank = [], 0
    for i, raw in enumerate(text.splitlines(), start=1):
        t = raw.strip()
        if t:
            lines.append((i, t))
        else:
            blank += 1
    return lines, blank


def build_listing(list_path, source_dir, boundary, encoding="utf-8-sig"):
    """Read the list file and resolve every name against `source_dir`.

    `source_dir` and `boundary` are absolute paths (the caller has already checked them against the data root).
    `boundary` is the folder nothing may leave (the file connection's folder, or the data root); `source_dir` must be inside it.
    Returns a Listing whose entries are in list order. An entry that cannot be used has `.problem` set; a repeated file has
    `.duplicate_of`. Whole-list problems raise ListFileError (missing, unreadable, empty, too many names)."""
    lines, blank = read_list_file(list_path, encoding)
    if not lines:
        raise ListFileError("the list file contains no file names")
    if len(lines) > MAX_ENTRIES:
        raise ListFileError(f"the list file names {len(lines):,} files; at most {MAX_ENTRIES:,} are allowed in one Source")
    list_real = Path(list_path).resolve()
    base = Path(source_dir).resolve()
    limit = Path(boundary).resolve()
    listing = Listing(list_path=list_real, source_dir=base, blank_lines=blank)
    first_seen = {}
    for line, text in lines:
        e = Entry(line=line, text=text, rel=normalize_name(text))
        e.problem = name_problem(e.rel)
        if not e.problem:
            try:
                p = (base / e.rel).resolve()
            except (OSError, RuntimeError, ValueError):
                p = None
                e.problem = "the path is not valid"
            if p is not None and not e.problem:
                if not _inside(p, base) or not _inside(p, limit):
                    e.problem = "the path resolves to a location outside the source directory"
                elif p == list_real:
                    e.problem = "this is the list file itself, not a data file"
                else:
                    e.path = p
                    if p in first_seen:
                        e.duplicate_of = first_seen[p]
                    else:
                        first_seen[p] = line
        listing.entries.append(e)
    return listing


def access_problem(path):
    """Why an existing path cannot be read as a data file, or '' when it can. Does not read the content."""
    try:
        if not path.exists():
            return "the file does not exist"
        if path.is_dir():
            return "this is a folder, not a file"
        if not path.is_file():
            return "this is not a regular file"
        if not os.access(path, os.R_OK):
            return "the file cannot be read (no permission)"
    except OSError as exc:
        return f"the file cannot be accessed ({exc.strerror or type(exc).__name__})"
    return ""


def header_difference(reference, header):
    """A sentence describing how `header` differs from `reference` (the columns of the first file), or '' when they are the same."""
    if list(header) == list(reference):
        return ""
    missing = [c for c in reference if c not in header]
    extra = [c for c in header if c not in reference]
    parts = []
    if len(header) != len(reference):
        parts.append(f"it has {len(header)} column(s), the first file has {len(reference)}")
    if missing:
        parts.append("missing: " + ", ".join(repr(c) for c in missing[:8]) + (" …" if len(missing) > 8 else ""))
    if extra:
        parts.append("additional: " + ", ".join(repr(c) for c in extra[:8]) + (" …" if len(extra) > 8 else ""))
    if not missing and not extra:
        parts.append("the columns are the same but in a different order")
    hint = " Check the delimiter." if len(header) == 1 and len(reference) > 1 else ""
    return "the columns differ from the first file (" + "; ".join(parts) + ")." + hint
