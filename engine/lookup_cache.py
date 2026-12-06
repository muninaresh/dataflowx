"""M30: the Lookup cache. Where the lookup rows are held while a run is going, and what happens when they do not fit in memory.

Settings (the `cache` object of a Lookup node; every key is optional, a node without `cache` behaves exactly as in M29: held in memory, no byte limit)
    enabled        true (default): the lookup source is read ONCE per run and every incoming row is looked up in that copy.
                   false: nothing is kept between batches; the source is read again for every batch of incoming rows (slow, but nothing stays in memory).
    type           "memory" (default) | "disk"        disk: the rows are kept in a file on disk, never in memory
    memory_mb      limit of the in-memory cache, in MB (an ESTIMATE of the size of the rows and their index); empty = no limit
    disk_overflow  true: a memory cache that grows past memory_mb moves to a file on disk instead of stopping the run. false (default): it stops the run
    directory      a folder INSIDE the server's data folder (never an absolute path, never ..); default "lookup_cache"
    persistent     true: the cache is a file that stays after the run and is reused by the next run that has the same lookup source and keys
    prefix         starts the name of the cache file (letters, digits, - and _)
    rebuild        true: ignore a persistent cache that already exists and build it again (every run while it is set)
    cleanup        "after_run" (default, temporary caches: the file is removed when the run ends) | "keep" | "expire_24h" | "expire_7d" (persistent: a cache older than that is rebuilt)

Files. A temporary cache file is named <prefix>_<node>_<random>.tmp.sqlite, so concurrent runs never share one. A persistent cache is built under a temporary name
and renamed into place in one step, so a run that reads it never sees a half-built file; two runs that build it at the same time both finish with a complete file.
The file is a SQLite database written by this module (values are stored as JSON with type tags: no pickled data is ever read back).

Not implemented (see NOTES.md): separate index and data cache sizes, per-key partial caching, invalidation of a persistent cache when the DATABASE content changes
(a file source is detected by size and modification time; for a database use Rebuild Cache or an expiry).
"""
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import uuid
import weakref
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .ops import SpecError, resolve_path

TYPES = ("memory", "disk")
CLEANUPS = ("after_run", "keep", "expire_24h", "expire_7d")
EXPIRY_SECONDS = {"expire_24h": 24 * 3600, "expire_7d": 7 * 24 * 3600}
DEFAULT_DIRECTORY = "lookup_cache"
_PREFIX = re.compile(r"^[A-Za-z0-9_-]{0,40}$")
FORMAT_VERSION = 1


def settings_from(cfg, node_id, data_root):
    """Validates the `cache` object. Returns (settings, messages); messages are plain sentences without the node id."""
    msgs = []
    s = {"enabled": True, "type": "memory", "memory_mb": None, "disk_overflow": False, "directory": None, "persistent": False, "prefix": "",
         "rebuild": False, "cleanup": "after_run", "given": cfg is not None}
    if cfg is None:
        return s, msgs
    if not isinstance(cfg, dict):
        return s, ["config.cache must be an object"]
    for key in ("enabled", "disk_overflow", "persistent", "rebuild"):
        if key in cfg:
            if not isinstance(cfg[key], bool):
                msgs.append(f"cache.{key} must be true or false")
            else:
                s[key] = cfg[key]
    if cfg.get("type") not in (None, ""):
        if cfg["type"] not in TYPES:
            msgs.append(f"cache.type must be one of {TYPES}")
        else:
            s["type"] = cfg["type"]
    mb = cfg.get("memory_mb")
    if mb not in (None, ""):
        try:
            mbv = float(mb)
            if isinstance(mb, bool) or not (0 < mbv <= 1_048_576):
                raise ValueError
            s["memory_mb"] = mbv
        except (TypeError, ValueError):
            msgs.append("cache.memory_mb must be a number of megabytes greater than 0 (or empty for no limit)")
    prefix = cfg.get("prefix")
    if prefix not in (None, ""):
        if not isinstance(prefix, str) or not _PREFIX.match(prefix):
            msgs.append("cache.prefix may only contain letters, digits, - and _ (at most 40 characters)")
        else:
            s["prefix"] = prefix
    cleanup = cfg.get("cleanup")
    if cleanup not in (None, ""):
        if cleanup not in CLEANUPS:
            msgs.append(f"cache.cleanup must be one of {CLEANUPS}")
        else:
            s["cleanup"] = cleanup
    directory = cfg.get("directory")
    if directory not in (None, ""):
        if not isinstance(directory, str) or "\x00" in directory:
            msgs.append("cache.directory must be a folder name")
        elif directory.replace("\\", "/").startswith("/") or re.match(r"^[A-Za-z]:", directory) or ".." in directory.replace("\\", "/").split("/"):
            msgs.append("cache.directory must be a folder inside the server's data folder: absolute paths and .. are not allowed")
        else:
            try:
                resolve_path(data_root, directory)
                s["directory"] = directory.replace("\\", "/").strip("/")
            except SpecError:
                msgs.append("cache.directory must be a folder inside the server's data folder")
    if not msgs:
        if s["persistent"] and not s["enabled"]:
            msgs.append("a persistent cache needs caching to be enabled")
        if s["rebuild"] and not s["persistent"]:
            msgs.append("Rebuild Cache only applies to a persistent cache")
        if s["persistent"] and s["cleanup"] == "after_run":
            s["cleanup"] = "keep"                                           # the default of a persistent cache
        elif not s["persistent"] and s["cleanup"] != "after_run":
            msgs.append(f"the cleanup policy {s['cleanup']!r} only applies to a persistent cache")
        if s["disk_overflow"] and s["type"] == "disk":
            s["disk_overflow"] = False                                      # a disk cache never uses memory: nothing can overflow
    return s, msgs


# ----------------------------------------------------------------------------------------------- values <-> text
def _canon_number(v):
    d = Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
    if d.is_nan() or d.is_infinite():
        return str(d)
    d = d.normalize()
    return "0" if d == 0 else format(d, "f")


def key_text(key):
    """A text form of a lookup key (the tuple of (kind, value) pairs from ops_multi._key) that is equal for equal keys: 1, 1.0 and Decimal('1.00') agree."""
    out = []
    for kind, v in key:
        if kind == "number":
            out.append([kind, _canon_number(v)])
        elif kind in ("date", "timestamp"):
            out.append([kind, v.isoformat()])
        else:
            out.append([kind, v if isinstance(v, (str, bool)) else str(v)])
    return json.dumps(out, separators=(",", ":"))


def encode_value(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return ["f", repr(v)]
    if isinstance(v, Decimal):
        return ["n", str(v)]
    if isinstance(v, datetime):
        return ["t", v.isoformat()]
    if isinstance(v, date):
        return ["d", v.isoformat()]
    return ["s", str(v)]


def decode_value(v):
    if not isinstance(v, list):
        return v
    tag, text = v
    if tag == "f":
        return float(text)
    if tag == "n":
        return Decimal(text)
    if tag == "t":
        return datetime.fromisoformat(text)
    if tag == "d":
        return date.fromisoformat(text)
    return text


def estimate_bytes(row):
    """A deliberately rough size of one row in memory plus its share of the index (Python does not report exact sizes)."""
    return sys.getsizeof(row) + sum(sys.getsizeof(v) for v in row.values()) + 120


# ----------------------------------------------------------------------------------------------- stores
class MemoryStore:
    kind = "memory"

    def __init__(self, eq_cols):
        self.eq_cols, self.rows, self.index, self.bytes = eq_cols, [], ({} if eq_cols else None), 0

    def __len__(self):
        return len(self.rows)

    def add(self, row, key):
        self.rows.append(row)
        self.bytes += estimate_bytes(row)
        if self.index is not None and key is not None:                  # a NULL key can never match
            self.index.setdefault(key, []).append(row)

    def finish(self):
        pass

    def lookup(self, key):
        return self.index.get(key, ()) if key is not None else ()

    def scan(self):
        return self.rows

    def close(self):
        self.rows, self.index = [], None


def _remove_files(path):
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.remove(str(path) + suffix)
        except OSError:
            pass


class DiskStore:
    """The lookup rows in a SQLite file: ordered by arrival (the source's order), found by a text key when there is an equality condition."""
    kind = "disk"

    def __init__(self, path, columns, eq_cols, create=True, delete_on_close=True, readonly=False):
        self.path, self.columns, self.eq_cols, self.count = Path(path), list(columns), eq_cols, 0
        self.delete_on_close = delete_on_close
        if readonly:
            self.db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        else:
            self.db = sqlite3.connect(str(self.path), check_same_thread=False)
            self.db.execute("PRAGMA journal_mode=OFF")
            self.db.execute("PRAGMA synchronous=OFF")
        if create:
            self.db.execute("CREATE TABLE rows (id INTEGER PRIMARY KEY, k TEXT, data TEXT NOT NULL)")
            self.db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        self._pending = 0
        self._finalizer = weakref.finalize(self, DiskStore._dispose, self.db, str(self.path), delete_on_close)

    @staticmethod
    def _dispose(db, path, delete):
        try:
            db.close()
        except Exception:
            pass
        if delete:
            _remove_files(path)

    def __len__(self):
        return self.count

    def add(self, row, key):
        data = json.dumps([encode_value(row[c]) for c in self.columns], separators=(",", ":"))
        self.db.execute("INSERT INTO rows (k, data) VALUES (?, ?)", (key_text(key) if key is not None else None, data))
        self.count += 1
        self._pending += 1
        if self._pending >= 5000:
            self.db.commit(); self._pending = 0

    def finish(self, meta=None):
        for k, v in (meta or {}).items():
            self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (k, json.dumps(v)))
        if self.eq_cols:
            self.db.execute("CREATE INDEX IF NOT EXISTS rows_k ON rows (k)")
        self.db.commit(); self._pending = 0

    def _row(self, data):
        return dict(zip(self.columns, (decode_value(v) for v in json.loads(data))))

    def lookup(self, key):
        if key is None:
            return ()
        cur = self.db.execute("SELECT data FROM rows WHERE k = ? ORDER BY id", (key_text(key),))
        return [self._row(d) for (d,) in cur.fetchall()]

    def scan(self):
        cur = self.db.execute("SELECT data FROM rows ORDER BY id")
        for (d,) in cur:
            yield self._row(d)

    def meta(self):
        return {k: json.loads(v) for k, v in self.db.execute("SELECT key, value FROM meta")}

    def release(self):
        """Closes the file but keeps it on disk (a finished persistent cache is renamed into place afterwards)."""
        try:
            self.db.commit()
        finally:
            self._finalizer.detach()
            self.db.close()

    def close(self):
        self._finalizer()


# ----------------------------------------------------------------------------------------------- files
def cache_directory(settings, data_root):
    return resolve_path(data_root, settings["directory"] or DEFAULT_DIRECTORY)


def _safe(text):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(text))[:60]


def _stem(settings, node_id):
    return f"{settings['prefix'] or 'lookup'}_{_safe(node_id)}"


def temp_path(settings, node_id, data_root):
    d = cache_directory(settings, data_root)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_stem(settings, node_id)}_{uuid.uuid4().hex}.tmp.sqlite"


def fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def persistent_path(settings, node_id, data_root, fp):
    d = cache_directory(settings, data_root)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_stem(settings, node_id)}_{fp}.cache.sqlite"


def open_persistent(path, settings, columns, eq_cols):
    """A usable persistent cache file as a DiskStore, or (None, reason). Never raises for a missing, old or damaged file: the caller builds it again."""
    if not Path(path).is_file():
        return None, "not built yet"
    if settings["rebuild"]:
        return None, "rebuild requested"
    try:
        store = DiskStore(path, columns, eq_cols, create=False, delete_on_close=False, readonly=True)
        meta = store.meta()
    except sqlite3.Error:
        return None, "unreadable"
    if meta.get("complete") != 1 or meta.get("version") != FORMAT_VERSION or meta.get("columns") != list(columns):
        store.close()
        return None, "incomplete or from another version"
    expiry = EXPIRY_SECONDS.get(settings["cleanup"])
    if expiry and time.time() - float(meta.get("created", 0)) > expiry:
        store.close()
        return None, "expired"
    store.count = int(meta.get("rows", 0))
    return store, "reused"


def purge_expired(settings, node_id, data_root, keep_path=None):
    """Removes older cache files of this node (other fingerprints: the source or keys changed) once their policy window has passed."""
    expiry = EXPIRY_SECONDS.get(settings["cleanup"])
    if not expiry:
        return
    d, stem = cache_directory(settings, data_root), _stem(settings, node_id) + "_"
    for f in d.glob(f"{stem}*.cache.sqlite"):
        try:
            if f != keep_path and time.time() - f.stat().st_mtime > expiry:
                _remove_files(f)
        except OSError:
            pass
