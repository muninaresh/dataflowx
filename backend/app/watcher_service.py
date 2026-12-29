"""M48: the background monitor behind File Watcher steps.

Each active watcher is scanned on its polling interval; where the watchdog package and the file system support it, a file
event only brings the next scan forward. A scan is claimed with a lease (as workflow runs are), and the event records, the
new runs and the watcher's state are written in ONE transaction: a crash leaves either all of them or none, and the unique
key on file_watch_events means one version of a file starts one run, however many processes are running."""
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from engine.files import watch
from engine.files.paths import FileCheckError, resolve_directory
from engine.files.scan import TooManyEntries, iso
from engine.workflow import ActivityError

from . import workflow_service as ws
from .db import connection
from .deps import Ctx, audit, tenant_tx

log = logging.getLogger("dataflowx.watcher")
LEASE_SECONDS = 60
MAX_PER_SCAN = 50                       # backpressure: a flood of files starts at most this many runs per scan
_pool = ThreadPoolExecutor(max_workers=int(os.environ.get("DFX_FILE_WATCHER_THREADS", "4")), thread_name_prefix="wf-watch")
_stop, _lock = threading.Event(), threading.Lock()
_busy, _dirty, _watches = set(), {}, {}
_thread = _observer = None


def _ctx(org_id, user_id=None):
    return Ctx(user_id, "", org_id, "", frozenset())


def workspace_of(conn, org_id, workflow_id):
    return conn.execute("SELECT p.workspace_id, w.deleted_at FROM workflows w JOIN projects p ON p.id = w.project_id AND "
                        "p.organization_id = w.organization_id WHERE w.id = %s AND w.organization_id = %s", (workflow_id, org_id)).fetchone()


def _claim(watcher_id, org_id, forced):
    with tenant_tx(_ctx(org_id)) as conn:
        return conn.execute(
            "UPDATE file_watchers SET lease_owner = %s, lease_until = now() + make_interval(secs => %s) "
            "WHERE id = %s AND organization_id = %s AND status = 'active' AND (lease_until IS NULL OR lease_until < now()) "
            "AND (%s OR next_scan_at <= now()) RETURNING *", (ws.INSTANCE, LEASE_SECONDS, watcher_id, org_id, forced)).fetchone()


def _finish_scan(conn, row, *, state=None, error=None, delay=None, stop=None, stats=True):
    cfg = row["config"]
    delay = float(cfg.get("poll_seconds") or 5) if delay is None else delay
    done = conn.execute(
        "UPDATE file_watchers SET state = COALESCE(%s, state), last_scan_at = CASE WHEN %s THEN now() ELSE last_scan_at END, "
        "last_error = %s, error_count = CASE WHEN %s::text IS NULL THEN 0 ELSE error_count + 1 END, next_scan_at = now() + make_interval(secs => %s), "
        "status = CASE WHEN %s::text IS NULL THEN status ELSE 'stopped' END, stopped_at = CASE WHEN %s::text IS NULL THEN NULL ELSE now() END, "
        "stop_reason = %s, lease_until = NULL, lease_owner = NULL WHERE id = %s AND organization_id = %s AND lease_owner = %s AND status = 'active'",
        (None if state is None else ws.jsonb(state), stats, error, error, max(0.2, delay), stop, stop, stop, row["id"], row["organization_id"], ws.INSTANCE))
    return done.rowcount == 1


class _Superseded(Exception):
    pass


def scan_watcher(watcher_id, org_id, forced=False, now=None):
    """One scan. Returns the ids of the runs it started."""
    row = _claim(watcher_id, org_id, forced)
    if not row:
        return []
    cfg, user = row["config"], row["started_by"]
    now = time.time() if now is None else now
    stop = None
    try:
        with tenant_tx(_ctx(org_id)) as conn:
            meta = workspace_of(conn, org_id, row["workflow_id"])
        if not meta or meta["deleted_at"]:
            stop = "the workflow was deleted"
        elif float(cfg.get("max_hours") or 0) and datetime.now(timezone.utc) - row["started_at"] >= timedelta(hours=float(cfg["max_hours"])):
            stop = "the maximum monitoring duration was reached"
        else:
            try:
                if "run.execute" not in ws.context_for(org_id, user).permissions:
                    stop = "the user who started monitoring may no longer run workflows"
            except ActivityError:
                stop = "the user who started monitoring is no longer a member of this organisation"
        if stop:
            with tenant_tx(_ctx(org_id, user)) as conn:
                _finish_scan(conn, row, stop=stop, stats=False)
            return []
        folder = lambda name: ws.file_connection_folder(org_id, meta["workspace_id"], name)
        result = watch.evaluate(cfg, row["state"], ws.DATA_ROOT, folder, now)
        return _record(row, result, now)
    except _Superseded:
        return []
    except (FileCheckError, TooManyEntries, OSError) as exc:
        message = str(exc)[:500]
        errors = row["error_count"] + 1
        with tenant_tx(_ctx(org_id, user)) as conn:
            _finish_scan(conn, row, error=message, stop=f"error: {message}" if cfg.get("on_error") == "stop" else None,
                         delay=float(cfg.get("poll_seconds") or 5) * min(2 ** (errors - 1), 16))
        if errors == 1:
            log.warning("file watcher %s: %s", watcher_id, message)
        return []
    except Exception as exc:
        log.exception("file watcher %s: scan failed", watcher_id)
        with tenant_tx(_ctx(org_id, user)) as conn:
            _finish_scan(conn, row, error=f"the scan failed ({type(exc).__name__})", delay=30)
        return []


def _record(row, result, now):
    cfg, org, user = row["config"], row["organization_id"], row["started_by"]
    state, ready, once = result["state"], result["ready"], cfg.get("trigger_mode") == "once"
    ready = ready[:1] if once and cfg.get("grouping") != "batch" else ready[:MAX_PER_SCAN]
    archive = None
    if cfg.get("archive") and cfg.get("archive_directory"):
        archive = str(cfg["archive_directory"]).strip("/")
    insert = ("INSERT INTO file_watch_events (organization_id, workflow_id, node, watcher_id, dedupe_key, path, size, mtime_ns, status, archive_dir) "
              "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (workflow_id, node, dedupe_key) DO NOTHING RETURNING id")
    base = (org, row["workflow_id"], row["node"], row["id"])
    started = []
    with tenant_tx(_ctx(org, user)) as conn:
        held = conn.execute("SELECT 1 FROM file_watchers WHERE id = %s AND organization_id = %s AND lease_owner = %s AND status = 'active' FOR UPDATE",
                            (row["id"], org, ws.INSTANCE)).fetchone()
        if not held:                                    # stopped, or taken over, while we were scanning
            raise _Superseded()
        for f in result["baseline"]:
            conn.execute(insert, (*base, f["key"], f["path"], f["size"], f["mtime_ns"], "baseline", None))
        fresh = []
        for f in ready:
            state["done"][f["name"]] = [f["size"], f["mtime_ns"]]
            event = conn.execute(insert, (*base, f["key"], f["path"], f["size"], f["mtime_ns"], "triggered", archive)).fetchone()
            if event:                                   # None: this version was handled before
                fresh.append((event["id"], f))
        groups = ([fresh] if fresh else []) if cfg.get("grouping") == "batch" else [[x] for x in fresh]
        for group in groups:
            trigger = {**group[0][1]["meta"], "detected_at": iso(now), "file_count": len(group), "files": [f["path"] for _, f in group]}
            run = conn.execute(
                "INSERT INTO workflow_runs (organization_id, workflow_id, revision_id, version_no, status, params, started_by, trigger_event) "
                "VALUES (%s,%s,%s,%s,'queued','{}'::jsonb,%s,%s) RETURNING id",
                (org, row["workflow_id"], row["revision_id"], row["version_no"], user, ws.jsonb(trigger))).fetchone()
            conn.execute("UPDATE file_watch_events SET run_id = %s WHERE id = ANY(%s) AND organization_id = %s",
                         (run["id"], [e for e, _ in group], org))
            audit(conn, org, user, "workflow.file_trigger", "workflow_run", run["id"], {"workflow_id": str(row["workflow_id"]), "files": trigger["files"][:20]})
            started.append(run["id"])
        poll = float(cfg.get("poll_seconds") or 5)
        delay = poll if result["next_in"] is None else min(poll, max(0.2, result["next_in"]))
        _finish_scan(conn, row, state=state, delay=delay, error=result["warning"],
                     stop="triggered once, as configured" if once and started else None)
    for run_id in started:
        ws.submit(run_id, org)
    return started


def archive_processed(event_id, org_id):
    """After the triggered run succeeded, move its file; after a failed run the file stays where it is."""
    with tenant_tx(_ctx(org_id)) as conn:
        e = conn.execute("SELECT e.*, r.status AS run_status, r.started_by FROM file_watch_events e JOIN workflow_runs r ON r.id = e.run_id "
                         "WHERE e.id = %s AND e.organization_id = %s AND e.status = 'triggered' FOR UPDATE OF e SKIP LOCKED", (event_id, org_id)).fetchone()
        if not e:
            return
        if not e["run_status"].startswith("succeeded"):
            status, note = "run_failed", f"the run ended {e['run_status']}: the file was left in place"
        else:
            try:
                moved, why = watch.archive_file(ws.DATA_ROOT, e["path"], e["size"], e["mtime_ns"], e["archive_dir"])
            except FileCheckError as exc:
                moved, why = None, str(exc)
            status, note = ("archived", moved) if moved else ("archive_skipped", why)
        conn.execute("UPDATE file_watch_events SET status = %s, note = %s WHERE id = %s AND organization_id = %s", (status, note, event_id, org_id))


# ---------- OS file events (optional) ----------
def _start_observer():
    global _observer
    try:
        from watchdog.observers import Observer
        _observer = Observer()
        _observer.daemon = True
        _observer.start()
    except Exception as exc:
        _observer = None
        log.info("file events are not available (%s): File Watchers use polling", type(exc).__name__)


def _sync_watches(active):
    """Subscribe to OS events for active watchers in 'auto' mode. Any failure just leaves that watcher on polling."""
    if not _observer:
        return
    for wid in [w for w in _watches if w not in active]:
        try:
            _observer.unschedule(_watches.pop(wid)[0])
        except Exception:
            pass
    for wid, org in active.items():
        if wid in _watches:
            continue
        try:
            with tenant_tx(_ctx(org)) as conn:
                row = conn.execute("SELECT workflow_id, config FROM file_watchers WHERE id = %s AND organization_id = %s", (wid, org)).fetchone()
                cfg = row["config"]
                if cfg.get("mode", "auto") != "auto":
                    continue
                meta = workspace_of(conn, org, row["workflow_id"])
            base = ws.file_connection_folder(org, meta["workspace_id"], cfg["connection"]) if cfg.get("connection") else ""
            directory, _ = resolve_directory(ws.DATA_ROOT, cfg.get("directory"), base or "")
            if not directory.is_dir():
                continue
            from watchdog.events import FileSystemEventHandler
            debounce = float(cfg.get("debounce_seconds") if cfg.get("debounce_seconds") not in ("", None) else 1)

            class Handler(FileSystemEventHandler):
                def on_any_event(self, event, wid=wid, org=org, debounce=debounce):
                    if event.event_type in ("created", "modified", "moved", "closed"):
                        with _lock:
                            _dirty[wid] = (time.monotonic() + debounce, org)

            handle = _observer.schedule(Handler(), str(directory), recursive=cfg.get("subfolders", "none") != "none")
            _watches[wid] = (handle, org)
        except Exception as exc:                        # e.g. a network mount or the inotify limit
            log.info("file watcher %s: polling only (%s)", wid, type(exc).__name__)
            _watches[wid] = (None, org)


def _submit(wid, org, forced):
    with _lock:
        if wid in _busy:
            return
        _busy.add(wid)

    def run():
        try:
            scan_watcher(wid, org, forced)
        except Exception:
            log.exception("file watcher %s", wid)
        finally:
            with _lock:
                _busy.discard(wid)
    _pool.submit(run)


def poll_once(sync=True):
    with connection() as conn:
        rows = conn.execute("SELECT watcher_id, organization_id, due FROM due_file_watchers()").fetchall()
        archives = conn.execute("SELECT event_id, organization_id FROM due_file_archives()").fetchall()
    active = {r["watcher_id"]: r["organization_id"] for r in rows}
    if sync:
        _sync_watches(active)
    with _lock:
        ready = [(w, org) for w, (at, org) in _dirty.items() if at <= time.monotonic()]
        for w, _ in ready:
            del _dirty[w]
    for w, org in ready:
        if w in active:
            _submit(w, org, True)
    for r in rows:
        if r["due"]:
            _submit(r["watcher_id"], r["organization_id"], False)
    for a in archives:
        archive_processed(a["event_id"], a["organization_id"])


def _loop():
    warned = False
    while not _stop.wait(0.5):
        try:
            poll_once()
            warned = False
        except Exception as exc:
            if not warned:
                log.warning("file watcher monitor cannot poll: %s", exc)
                warned = True


def start_monitor():
    global _thread
    if os.environ.get("DFX_FILE_WATCHER", "1") == "0" or not os.environ.get("DATABASE_URL"):
        return
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        _start_observer()
        _thread = threading.Thread(target=_loop, name="wf-watch-monitor", daemon=True)
        _thread.start()


def stop_monitor():
    global _observer
    _stop.set()
    if _observer:
        try:
            _observer.stop()
            _observer.join(timeout=5)
        except Exception:
            pass
        _observer = None
    _watches.clear()
