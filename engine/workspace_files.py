"""M46: the File Explorer's file system layer. Nothing outside the configured workspace roots can be reached.

Roots come from DFX_WORKSPACE_ROOTS ("name=/path;name2=/path2"); the default is one root, the data folder.
Paths are always relative to a root. Symbolic links that leave the root are refused. No command is ever executed."""
import hashlib
import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath

MAX_EDIT = 2 * 1024 * 1024
PREVIEW = 256 * 1024
MAX_UPLOAD = 25 * 1024 * 1024
MAX_COPY = 500 * 1024 * 1024
MAX_LIST = 5000

_HIDDEN = {".git"}                                               # never shown, never reachable
_LOCKED = {".venv", "venv", "node_modules", "__pycache__"}       # readable, never changed
_SECRET_SUFFIX = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx"}
_SECRET_NAMES = {".netrc", ".pgpass", ".my.cnf", ".htpasswd", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".npmrc", ".pypirc"}


class FileError(ValueError):
    status = 422


class Forbidden(FileError):
    status = 403


class NotFound(FileError):
    status = 404


class Conflict(FileError):
    status = 409


def roots(env=None, data_root=None):
    raw = (env if env is not None else os.environ.get("DFX_WORKSPACE_ROOTS", "")).strip()
    if not raw:
        return {"workspace": Path(data_root or os.environ.get("DATAFLOWX_DATA_ROOT", "/data"))}
    out = {}
    for part in raw.split(";"):
        name, sep, path = part.strip().partition("=")
        if sep and name.strip() and Path(path.strip()).is_absolute() and Path(path.strip()) != Path("/"):
            out[name.strip()] = Path(path.strip())
    return out


def is_secret(name):
    low = name.lower()
    if low == ".env.example":
        return False
    return (low == ".env" or low.startswith(".env.") or low.endswith(".env") or low in _SECRET_NAMES or Path(low).suffix in _SECRET_SUFFIX
            or low.startswith("credentials") or low.startswith("secrets."))


def _protection(parts):
    """'hidden', 'secret', 'locked' or None for a path inside a root."""
    low = [p.lower() for p in parts]
    if any(p in _HIDDEN for p in low):
        return "hidden"
    if any(is_secret(p) for p in parts):
        return "secret"
    if any(p in _LOCKED for p in low):
        return "locked"
    return None


class Workspace:
    def __init__(self, root_map):
        self.roots = root_map

    def resolve(self, root, rel, write=False, must_exist=True):
        base = self.roots.get(root)
        if base is None or not base.is_dir():
            raise NotFound("that workspace folder is not configured on this server")
        base = base.resolve()
        rel = str(rel or "").strip("/") if not str(rel or "").startswith("/") else None
        if rel is None or "\x00" in rel or "\\" in rel or len(rel) > 1000:
            raise Forbidden("the path must be relative to the workspace folder")
        parts = PurePosixPath(rel).parts
        if any(p in ("..", ".") or len(p) > 255 for p in parts):
            raise Forbidden("the path may not contain '..'")
        target = base.joinpath(*parts)
        real = target.resolve()
        if real != base and base not in real.parents:
            raise Forbidden("that path leads outside the workspace folder")
        kinds = {_protection(parts), _protection(real.relative_to(base).parts)}       # the name used AND what a link really points to
        if "hidden" in kinds:
            raise NotFound("not found")
        if "secret" in kinds:
            raise Forbidden("this is a secrets or credentials file; the File Explorer does not open or change it")
        if write and "locked" in kinds:
            raise Forbidden("virtual environment and package folders are read-only here")
        if must_exist and not target.exists():
            raise NotFound("not found")
        return target

    def info(self, root, path):
        base = self.roots[root].resolve()
        rel = path.relative_to(base).as_posix() if path != base else ""
        st = path.lstat()
        folder = path.is_dir() and not path.is_symlink()
        protection = _protection(PurePosixPath(rel).parts)
        if path.is_symlink():
            protection = protection or "locked"
        return {"name": path.name if rel else root, "path": rel, "type": "folder" if folder else "file", "extension": "" if folder else path.suffix.lower().lstrip("."),
                "size": None if folder else st.st_size, "modified": st.st_mtime, "read_only": protection == "locked", "restricted": protection == "secret"}

    def list(self, root, rel=""):
        folder = self.resolve(root, rel)
        if not folder.is_dir():
            raise FileError("that is not a folder")
        entries = [self.info(root, p) for p in folder.iterdir() if p.name.lower() not in _HIDDEN]
        entries.sort(key=lambda e: (e["type"] != "folder", e["name"].lower()))
        return {"entries": entries[:MAX_LIST], "truncated": len(entries) > MAX_LIST}

    def search(self, root, query, limit=200):
        base, needle, out, seen = self.resolve(root, "").resolve(), query.lower(), [], 0
        for folder, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = [d for d in dirs if d.lower() not in _HIDDEN and d.lower() not in _LOCKED]
            for name in dirs + files:
                seen += 1
                if needle in name.lower():
                    out.append(self.info(root, Path(folder) / name))
                if len(out) >= limit or seen > 100_000:
                    return {"entries": out, "truncated": True}
        return {"entries": out, "truncated": False}

    def read(self, root, rel):
        path = self.resolve(root, rel)
        if not path.is_file():
            raise FileError("that is not a file")
        size = path.stat().st_size
        data = path.read_bytes() if size <= MAX_EDIT else path.open("rb").read(PREVIEW)
        meta = self.info(root, self.roots[root].resolve() / path.resolve().relative_to(self.roots[root].resolve()))
        meta.update(path=rel.strip("/"), name=path.name, size=size, partial=size > MAX_EDIT, binary=False, content="", etag=None)
        if b"\x00" in data[:8192]:
            return {**meta, "binary": True}
        try:
            text = data.decode("utf-8") if not meta["partial"] else data.decode("utf-8", "ignore")
        except UnicodeDecodeError:
            return {**meta, "binary": True}
        meta["content"] = text
        meta["read_only"] = meta["read_only"] or meta["partial"]
        if not meta["partial"]:
            meta["etag"] = hashlib.sha256(data).hexdigest()
        return meta

    def write(self, root, rel, content, etag=None, create=False):
        """create=True: the file must not exist. Otherwise etag must match what is on disk (no silent overwrite of someone's change)."""
        path = self.resolve(root, rel, write=True, must_exist=not create)
        data = content.encode("utf-8")
        if len(data) > MAX_EDIT:
            raise FileError("the file is larger than the 2 MB editing limit")
        if create and path.exists():
            raise Conflict("a file or folder with that name already exists")
        if not create:
            if not path.is_file():
                raise FileError("that is not a file")
            if path.stat().st_size > MAX_EDIT or hashlib.sha256(path.read_bytes()).hexdigest() != etag:
                raise Conflict("the file changed on the server since you opened it; reload it or use Save As")
        self._put(path, data)
        return {"etag": hashlib.sha256(data).hexdigest(), "size": len(data)}

    def _put(self, path, data):
        if not path.parent.is_dir():
            raise NotFound("the folder does not exist")
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".dfx-tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def upload(self, root, rel, data, overwrite=False):
        path = self.resolve(root, rel, write=True, must_exist=False)
        if len(data) > MAX_UPLOAD:
            raise FileError("uploads are limited to 25 MB")
        if path.is_dir() or (path.exists() and not overwrite):
            raise Conflict("a file or folder with that name already exists")
        self._put(path, data)

    def mkdir(self, root, rel):
        path = self.resolve(root, rel, write=True, must_exist=False)
        if path.exists():
            raise Conflict("a file or folder with that name already exists")
        if not path.parent.is_dir():
            raise NotFound("the parent folder does not exist")
        path.mkdir()

    def _guard_tree(self, path):
        """A folder that holds protected content is not deleted, moved or copied as a whole."""
        if not path.is_dir():
            return 0 if path.is_symlink() else path.stat().st_size
        total = 0
        for folder, dirs, files in os.walk(path, followlinks=False):
            for name in dirs + files:
                p = Path(folder) / name
                if _protection((name,)) or p.is_symlink():
                    raise Forbidden(f"the folder contains a protected item ({name}); it cannot be handled as a whole")
                if p.is_file():
                    total += p.stat().st_size
        return total

    def delete(self, root, rel, recursive=False):
        path = self.resolve(root, rel, write=True)
        if not str(rel).strip("/"):
            raise Forbidden("the workspace folder itself cannot be deleted")
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            self._guard_tree(path)
            if any(path.iterdir()) and not recursive:
                raise Conflict("the folder is not empty")
            shutil.rmtree(path)
        else:
            path.unlink()

    def transfer(self, root, rel, to, move=False):
        """Copy, or move / rename. Never overwrites."""
        src = self.resolve(root, rel, write=move)
        dst = self.resolve(root, to, write=True, must_exist=False)
        if not str(rel).strip("/"):
            raise Forbidden("the workspace folder itself cannot be moved or copied")
        if dst.exists():
            raise Conflict("the destination already exists")
        if not dst.parent.is_dir():
            raise NotFound("the destination folder does not exist")
        if src.is_symlink():
            raise Forbidden("links cannot be moved or copied")
        if src.is_dir() and (dst == src or src in dst.parents):
            raise FileError("a folder cannot be placed inside itself")
        if self._guard_tree(src) > MAX_COPY:
            raise FileError("that is too large to copy or move here")
        if move:
            shutil.move(src, dst)
        elif src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
