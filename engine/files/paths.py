"""Where the file components may look: inside the server's data folder only.

A location is a directory relative to the data folder, or relative to a file connection's folder. Absolute paths, '..',
and links that lead outside are refused. "Missing" and "not permitted" are always told apart: os.stat is used directly
because Path.exists() answers False for a permission error on some Python versions."""
import errno
import os
import stat
from pathlib import Path, PurePosixPath

from ..workspace_files import is_secret


class FileCheckError(Exception):
    code = "FILE_CHECK_ERROR"

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code or self.code


class PathRefused(FileCheckError):
    code = "PATH_NOT_ALLOWED"


class AccessDenied(FileCheckError):
    code = "FILE_ACCESS_DENIED"


class SourceUnavailable(FileCheckError):
    """The folder cannot be read for a reason other than permissions (a lost network mount, an I/O error)."""
    code = "FILE_SYSTEM_ERROR"


_MISSING = (errno.ENOENT, errno.ENOTDIR)


def _refuse_parts(text, what):
    text = str(text or "").strip()
    if "\x00" in text or "\\" in text or len(text) > 500:
        raise PathRefused(f"the {what} contains characters that are not allowed")
    if text.startswith("/"):
        raise PathRefused(f"the {what} must be relative to the data folder or connection, not an absolute path")
    parts = PurePosixPath(text).parts
    if ".." in parts:
        raise PathRefused(f"the {what} may not contain '..'")
    if any(p.lower() == ".git" or is_secret(p) for p in parts):
        raise PathRefused(f"the {what} points at a protected folder")
    return parts


def resolve_directory(data_root, directory, base=""):
    """(absolute path, path relative to the data folder) of a configured directory. It does not have to exist."""
    root = Path(data_root).resolve()
    parts = _refuse_parts(base, "connection folder") + _refuse_parts(directory, "directory path")
    target = root.joinpath(*parts)
    real = Path(os.path.realpath(target))
    if real != root and root not in real.parents:
        raise PathRefused("that directory leads outside the data folder")
    return real, PurePosixPath(*parts).as_posix() if parts else ""


def inside(data_root, path):
    """True when a file (following links) stays inside the data folder."""
    root = Path(data_root).resolve()
    real = Path(os.path.realpath(path))
    return real == root or root in real.parents


def stat_or_none(path, what="path"):
    """os.stat, with None for 'does not exist' only."""
    try:
        return os.stat(path)
    except OSError as exc:
        if exc.errno in _MISSING:
            return None
        raise translate(exc, what)


def translate(exc, what):
    if exc.errno in (errno.EACCES, errno.EPERM):
        return AccessDenied(f"permission denied for the {what}")
    return SourceUnavailable(f"the {what} cannot be read ({errno.errorcode.get(exc.errno, type(exc).__name__)})")


def is_directory(path):
    st = stat_or_none(path, "directory")
    return bool(st) and stat.S_ISDIR(st.st_mode)


def check_readable(path):
    """Opens the file and reads one byte. False when it vanished; AccessDenied when it may not be read."""
    try:
        with open(path, "rb") as fh:
            fh.read(1)
        return True
    except OSError as exc:
        if exc.errno in _MISSING:
            return False
        raise translate(exc, "file")
