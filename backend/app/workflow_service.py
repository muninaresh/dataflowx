"""Executes workflow runs in the background and keeps their durable state in the database.

A run is claimed with a lease, so two processes never drive the same run. A run that only waits on timers releases its
lease and holds no thread; the scheduler picks it up again when it is due. A run whose lease expired while 'running'
(the process died) is recovered: activities that were in progress are not silently repeated (see Runtime.recover)."""
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from engine.connectors import mysql, postgres
from engine.expression import to_text
from engine.files import activity as file_activity
from engine.files.paths import FileCheckError
from engine.tasks import policy as task_policy
from engine.tasks.executor import run_task
from engine.workflow import ActivityError, Runtime
from engine.workflow.catalog import FILE_CHECKS, SCRIPT_TASKS
from engine.workflow.driver import drive

from .db import connection
from .deps import Ctx, audit, tenant_tx
from .routes_connections import make_resolver

log = logging.getLogger("dataflowx.workflow")
DATA_ROOT = os.environ.get("DATAFLOWX_DATA_ROOT", "/data")
LEASE_SECONDS = 30
INSTANCE = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"

_coordinators = ThreadPoolExecutor(max_workers=int(os.environ.get("DFX_WORKFLOW_RUNS", "8")), thread_name_prefix="wf-run")
_activities = ThreadPoolExecutor(max_workers=int(os.environ.get("DFX_WORKFLOW_ACTIVITIES", "16")), thread_name_prefix="wf-step")
_active, _lock = set(), threading.Lock()
_stop = threading.Event()
_scheduler = None


class LeaseLost(Exception):
    pass


def jsonb(value):
    return Jsonb(value, dumps=lambda o: json.dumps(o, default=to_text))


def table_lister(ctx, workspace_id):
    resolve = make_resolver(ctx, workspace_id)

    def list_tables(name, schema):
        from engine.workflow.sources import SourceError
        try:
            cfg = resolve(name)
            module = mysql if cfg.get("type") == "mysql" else postgres if cfg.get("type") == "postgres" else None
            if module is None:
                raise SourceError(f"connection {name!r} is not a database connection")
            schema = schema or (cfg.get("database") if module is mysql else "public")
            return [r["name"] if isinstance(r, dict) else r for r in module.list_objects(cfg, schema)]
        except SourceError:
            raise
        except KeyError:
            raise SourceError(f"connection {name!r} does not exist")
        except Exception as exc:
            raise SourceError(f"cannot list the tables of {name!r}: {type(exc).__name__}")
    return list_tables


def context_for(org_id, user_id) -> Ctx:
    """The starting user's CURRENT rights, checked again for every activity."""
    with connection() as conn:
        m = conn.execute("SELECT role_id FROM my_memberships(%s) WHERE organization_id = %s", (user_id, org_id)).fetchone()
        if not m:
            raise ActivityError("PERMISSION_DENIED", "the user who started the workflow is no longer a member of this organisation")
        perms = {r["permission"] for r in conn.execute("SELECT permission FROM role_permissions WHERE role_id = %s", (m["role_id"],))}
    return Ctx(user_id, "", org_id, m["role_id"], frozenset(perms))


def run_session_activity(org_id, user_id, project_id, config) -> dict:
    from .routes_mappings import execute_run
    from .routes_sessions import _load, _version_row
    ctx = context_for(org_id, user_id)
    if "run.execute" not in ctx.permissions:
        raise ActivityError("PERMISSION_DENIED", "the user who started the workflow may no longer run mappings")
    try:
        session_id = uuid.UUID(str(config.get("session_id")))
        with tenant_tx(ctx) as conn:
            task = _load(conn, ctx, session_id)
            if task["project_id"] != project_id:
                raise ActivityError("SESSION_NOT_FOUND", "the session is not part of this project")
            row = _version_row(conn, ctx, task["mapping_id"], task["version_label"])
    except (ValueError, HTTPException):
        raise ActivityError("SESSION_NOT_FOUND", "the session does not exist any more")
    if not row:
        raise ActivityError("SESSION_NOT_PUBLISHED", f"the mapping of session {task['name']!r} has no published version")
    override = {k: v for k, v in (("error_policy", task["error_policy"]), ("max_errors", task["max_errors"])) if v is not None}
    out = execute_run(ctx, task["workspace_id"], task["mapping_id"], row, row["version_id"], row["label"], dict(task["params"]),
                      task_id=session_id, settings_override=override or None)
    result = out["result"]
    summary = {"execution_id": str(out["execution_id"]), "status": out["status"], "rejected_total": result.get("rejected_total")}
    if out["status"] == "failed":
        why = result.get("error") or "; ".join(result.get("validation_errors") or []) or "the run failed"
        raise ActivityError("SESSION_FAILED", f"session {task['name']!r} failed: {why}", summary)
    return summary


def file_connection_folder(org_id, workspace_id, name):
    """The folder (relative to the data folder) of a file connection of this workspace, or None."""
    with tenant_tx(Ctx(None, "", org_id, "", frozenset())) as conn:
        row = conn.execute("SELECT config FROM connections WHERE organization_id = %s AND workspace_id = %s AND name = %s AND type = 'file'",
                           (org_id, workspace_id, name)).fetchone()
    return None if row is None else (row["config"] or {}).get("directory", "")


def run_file_activity(org_id, user_id, workspace_id, activity) -> dict:
    """M48: one File Exists check or one Wait for File poll, with the starting user's CURRENT rights."""
    if "run.execute" not in context_for(org_id, user_id).permissions:
        raise ActivityError("PERMISSION_DENIED", "the user who started the workflow may no longer run workflows")
    folder = lambda name: file_connection_folder(org_id, workspace_id, name)
    try:
        if activity["type"] == "file_exists":
            return file_activity.file_exists(activity["config"], DATA_ROOT, folder)
        return file_activity.poll_wait(activity["config"], activity["watch"], DATA_ROOT, folder)
    except FileCheckError as exc:
        raise ActivityError(exc.code, str(exc))
    except Exception as exc:
        log.warning("file check failed", exc_info=True)
        raise ActivityError("FILE_CHECK_ERROR", f"the file check failed ({type(exc).__name__})")


def task_environments(org_id) -> dict:
    """The script task environments this organisation may use; {} when tasks are not configured (or the file is broken)."""
    try:
        return task_policy.for_organization(task_policy.load_policy(), org_id)
    except task_policy.PolicyError as exc:
        log.error("%s", exc)
        return {}


def run_script_task(org_id, user_id, run_id, workflow_name, activity, should_stop=None) -> dict:
    """M47: one Shell / Command or Python task. Recorded in workflow_task_executions before it starts and when it ends."""
    ctx = context_for(org_id, user_id)
    cfg, kind = activity["config"], activity["type"]
    allowed = "task.execute" in ctx.permissions
    with tenant_tx(ctx) as conn:
        task_id = conn.execute(
            "INSERT INTO workflow_task_executions (organization_id, run_id, node, frame, attempt, task_type, task_name, environment, status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'running') RETURNING id",
            (org_id, run_id, activity["node"], activity["frame"], activity["attempt"], kind, activity["name"][:200],
             str(cfg.get("environment") or "")[:100])).fetchone()["id"]
        audit(conn, org_id, user_id, "task.execute" if allowed else "task.refused", "workflow_task", task_id,
              {"run_id": str(run_id), "node": activity["node"], "type": kind, "environment": str(cfg.get("environment") or "")[:100],
               "definition_sha256": hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()})
    if allowed:
        try:
            r = run_task(kind, cfg, task_environments(org_id), inputs=activity["inputs"], arguments=activity["arguments"],
                         env_values=activity["env"], commands=activity["commands"], should_stop=should_stop,
                         context={"execution_id": run_id, "workflow_name": workflow_name, "task_name": activity["name"]})
        except Exception as exc:                        # a defect must not leave the row 'running'
            log.exception("script task %s could not be run", task_id)
            r = {"status": "failed", "error_code": "ACTIVITY_ERROR", "error_message": f"the task could not be run ({type(exc).__name__})."}
    else:
        r = {"status": "refused", "error_code": "PERMISSION_DENIED", "error_message": "the user who started the workflow may not run script tasks."}
    keep = cfg.get("log_output", "always")
    keep = keep == "always" or (keep == "on_failure" and r["status"] != "succeeded")
    with tenant_tx(ctx) as conn:
        conn.execute(
            "UPDATE workflow_task_executions SET status = %s, exit_code = %s, finished_at = now(), duration_ms = %s, stdout = %s, stderr = %s, "
            "stdout_truncated = %s, stderr_truncated = %s, error_code = %s, error_message = %s, details = %s WHERE id = %s AND organization_id = %s",
            (r["status"], r.get("exit_code"), r.get("duration_ms"), r.get("stdout") if keep else None, r.get("stderr") if keep else None,
             r.get("stdout_truncated", False), r.get("stderr_truncated", False), r.get("error_code"), r.get("error_message"),
             jsonb(r.get("details") or {}), task_id, org_id))
        audit(conn, org_id, user_id, "task.finished", "workflow_task", task_id, {"status": r["status"], "exit_code": r.get("exit_code")})
    summary = {"task_execution_id": str(task_id), "status": r["status"], "exit_code": r.get("exit_code"), "duration_ms": r.get("duration_ms"),
               "outputs": r.get("outputs") or {}}
    if r["status"] != "succeeded":
        raise ActivityError(r["error_code"] or "TASK_FAILED", r["error_message"] or "the task failed", summary)
    return summary


MAX_DEPTH = int(os.environ.get("DFX_WORKFLOW_MAX_DEPTH", "5"))


def call_workflow_activity(org_id, user_id, project_id, run_id, activity) -> dict:
    """Starts the child run once (unique parent_key), then reports its state on every later call."""
    ctx = context_for(org_id, user_id)
    if "run.execute" not in ctx.permissions:
        raise ActivityError("PERMISSION_DENIED", "the user who started the workflow may no longer run workflows")
    cfg, key = activity["config"], activity["key"]
    wait = cfg.get("wait", True)
    created = None
    with tenant_tx(ctx) as conn:
        child = conn.execute("SELECT id, status, result FROM workflow_runs WHERE parent_run_id = %s AND parent_key = %s AND organization_id = %s",
                             (run_id, key, org_id)).fetchone()
        if not child:
            parent = conn.execute("SELECT depth, cancel_requested FROM workflow_runs WHERE id = %s AND organization_id = %s", (run_id, org_id)).fetchone()
            if parent["cancel_requested"]:
                raise ActivityError("CANCELLED", "the parent run is being stopped")
            if parent["depth"] + 1 > MAX_DEPTH:
                raise ActivityError("CHILD_DEPTH_LIMIT", f"workflows may be nested at most {MAX_DEPTH} levels deep")
            try:
                wid = uuid.UUID(str(cfg.get("workflow_id")))
                wanted = None if cfg.get("version", "latest") == "latest" else int(cfg["version"])
            except ValueError:
                raise ActivityError("CHILD_NOT_FOUND", "the child workflow reference is not valid")
            v = conn.execute("SELECT v.version, v.revision_id, r.spec FROM workflow_versions v "
                             "JOIN workflow_revisions r ON r.id = v.revision_id "
                             "JOIN workflows w ON w.id = v.workflow_id AND w.organization_id = v.organization_id "
                             "WHERE v.workflow_id = %s AND v.organization_id = %s AND w.project_id = %s AND w.deleted_at IS NULL "
                             "AND (%s::int IS NULL OR v.version = %s) ORDER BY v.version DESC LIMIT 1",
                             (wid, org_id, project_id, wanted, wanted)).fetchone()
            if not v:
                raise ActivityError("CHILD_NOT_FOUND", "the child workflow has no such published version in this project")
            try:
                Runtime(v["spec"], activity["params"]).start()
            except Exception as exc:
                raise ActivityError("CHILD_PARAMETERS", str(exc))
            child = conn.execute(
                "INSERT INTO workflow_runs (organization_id, workflow_id, revision_id, version_no, status, params, started_by, "
                "parent_run_id, parent_node, parent_key, parent_wait, depth) VALUES (%s,%s,%s,%s,'queued',%s,%s,%s,%s,%s,%s,%s) RETURNING id, status, result",
                (org_id, wid, v["revision_id"], v["version"], jsonb(activity["params"]), user_id, run_id, activity["node"], key, wait, parent["depth"] + 1)).fetchone()
            audit(conn, org_id, user_id, "workflow.child_start", "workflow_run", child["id"], {"parent_run_id": str(run_id)})
            created = child["id"]
    if created:
        submit(created, org_id)
    out = {"child_run_id": str(child["id"]), "status": child["status"]}
    if not wait:
        return out
    if child["status"] in ("queued", "running", "waiting"):
        return {**out, "pending": True}
    result = child["result"] or {}
    if not child["status"].startswith("succeeded"):
        how = "was stopped" if child["status"] == "cancelled" else child["status"]
        raise ActivityError("CHILD_FAILED", f"child workflow {how}: {result.get('reason') or ''}", out)
    return {**out, "outputs": result.get("outputs") or {}}


def stop_children(conn, org_id, run_id, terminate):
    """Passes a cancel / terminate on to the children this run waits for. Returns how many are still open."""
    rows = conn.execute("UPDATE workflow_runs SET cancel_requested = true, terminate_requested = terminate_requested OR %s "
                        "WHERE parent_run_id = %s AND organization_id = %s AND parent_wait AND status IN ('queued','running','waiting') RETURNING id",
                        (terminate, run_id, org_id)).fetchall()
    return len(rows)


def _claim(run_id, org_id):
    ctx = Ctx(None, "", org_id, "", frozenset())
    with tenant_tx(ctx) as conn:
        before = conn.execute("SELECT status, lease_owner FROM workflow_runs WHERE id = %s AND organization_id = %s FOR UPDATE",
                              (run_id, org_id)).fetchone()
        if not before:
            return None
        row = conn.execute(
            "UPDATE workflow_runs SET lease_owner = %s, lease_until = now() + make_interval(secs => %s) "
            "WHERE id = %s AND organization_id = %s AND status IN ('queued','running','waiting') "
            "AND (lease_until IS NULL OR lease_until < now() OR lease_owner = %s) RETURNING *",
            (INSTANCE, LEASE_SECONDS, run_id, org_id, INSTANCE)).fetchone()
        if not row:
            return None
        meta = conn.execute("SELECT w.project_id, p.workspace_id, w.name, r.spec FROM workflows w "
                            "JOIN projects p ON p.id = w.project_id AND p.organization_id = w.organization_id "
                            "JOIN workflow_revisions r ON r.id = %s AND r.organization_id = w.organization_id "
                            "WHERE w.id = %s AND w.organization_id = %s", (row["revision_id"], row["workflow_id"], org_id)).fetchone()
    # still 'running' but somebody else's lease ran out: that process died
    return {**row, **meta, "crashed": before["status"] == "running" and before["lease_owner"] is not None}


def _drive_run(run_id, org_id):
    try:
        row = _claim(run_id, org_id)
        if not row:
            return
        ctx = Ctx(row["started_by"], "", org_id, "", frozenset())
        kw = {"execution_id": str(run_id), "data_root": DATA_ROOT, "list_tables": table_lister(ctx, row["workspace_id"]), "trigger": row.get("trigger_event")}
        if row["state"] is None:
            rt = Runtime(row["spec"], row["params"], **kw)
        else:
            rt = Runtime.from_state(row["spec"], row["state"], **kw)
        _run(ctx, row, rt)
    except LeaseLost:
        log.warning("workflow run %s: lease lost, another process continues it", run_id)
    except Exception as exc:
        log.exception("workflow run %s failed in the service", run_id)
        _mark_broken(run_id, org_id, f"{type(exc).__name__}: {exc}")
    finally:
        with _lock:
            _active.discard(run_id)


def _mark_broken(run_id, org_id, message):
    """A defect in the service or an unreadable state must not leave a run 'running' forever."""
    try:
        with tenant_tx(Ctx(None, "", org_id, "", frozenset())) as conn:
            conn.execute("UPDATE workflow_runs SET status = 'failed', result = %s, finished_at = now(), lease_until = NULL, lease_owner = NULL "
                         "WHERE id = %s AND organization_id = %s AND status IN ('queued','running','waiting')",
                         (jsonb({"status": "failed", "reason": f"INTERNAL_ERROR: {message}"[:500], "nodes": {}, "errors": [], "outputs": {}, "variables": {}}), run_id, org_id))
    except Exception:
        log.exception("could not record the failure of workflow run %s", run_id)


def _run(ctx, row, rt):
    run_id, org_id = row["id"], ctx.org_id
    if row["state"] is None:
        rt.start()
    elif row["crashed"]:
        rt._log(None, None, "workflow_recovered", "Recovered after the worker stopped unexpectedly", level="warn")
        rt.recover()
        with tenant_tx(ctx) as conn:
            conn.execute("UPDATE workflow_task_executions SET status = 'interrupted', finished_at = now(), error_code = 'ACTIVITY_INTERRUPTED', "
                         "error_message = 'the service stopped while this task was running' WHERE run_id = %s AND organization_id = %s AND status = 'running'",
                         (run_id, org_id))
            conn.execute("UPDATE workflow_runs SET recovery_count = recovery_count + 1 WHERE id = %s AND organization_id = %s", (run_id, org_id))
            audit(conn, org_id, row["started_by"], "workflow.recover", "workflow_run", run_id, {})
    clock = {"beat": time.monotonic(), "cancel_checked": 0.0, "cancel": None, "interrupted": False}

    def cancel_requested():
        now = time.monotonic()
        if now - clock["cancel_checked"] >= 0.5:
            clock["cancel_checked"] = now
            with tenant_tx(ctx) as conn:
                r = conn.execute("SELECT cancel_requested, terminate_requested FROM workflow_runs WHERE id = %s AND organization_id = %s", (run_id, org_id)).fetchone()
                if now - clock["beat"] > LEASE_SECONDS / 3:          # heartbeat during long activities
                    conn.execute("UPDATE workflow_runs SET lease_until = now() + make_interval(secs => %s) WHERE id = %s AND lease_owner = %s",
                                 (LEASE_SECONDS, run_id, INSTANCE))
                    clock["beat"] = now
                if r["cancel_requested"]:
                    terminate = r["terminate_requested"]
                    open_children = stop_children(conn, org_id, run_id, terminate)
                    reason = "Terminated by a user" if terminate else "Stopped by a user"
                    if terminate and clock["interrupted"]:
                        reason += "; a mapping that was already running could not be interrupted and ran to its end"
                    clock["cancel"] = (reason, "terminated" if terminate else "cancelled", bool(open_children))
        return clock["cancel"]

    def save(runtime, release=False):
        summary = runtime.summary()
        if runtime.finished:
            status, release = runtime.status, True
        elif release:
            status = "waiting"
        else:
            status = "running"
        wake = runtime.next_wake()
        wake_at = datetime.fromtimestamp(wake, timezone.utc) if wake is not None else None
        events = runtime.take_events()
        with tenant_tx(ctx) as conn:
            done = conn.execute(
                "UPDATE workflow_runs SET status = %s, state = %s, result = %s, wake_at = %s, lease_owner = %s, "
                "lease_until = CASE WHEN %s THEN NULL ELSE now() + make_interval(secs => %s) END, "
                "finished_at = CASE WHEN %s THEN COALESCE(finished_at, now()) END WHERE id = %s AND organization_id = %s AND lease_owner = %s",
                (status, jsonb(runtime.to_state()), jsonb(summary), wake_at, None if release else INSTANCE, release, LEASE_SECONDS,
                 runtime.finished, run_id, org_id, INSTANCE))
            if done.rowcount != 1:
                raise LeaseLost()
            if events:
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO workflow_run_events (organization_id, run_id, seq, at, frame, node, event, level, message, data) "
                                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (run_id, seq) DO NOTHING",
                                    [(org_id, run_id, e["seq"], e["at"], e["frame"], e["node"], e["event"], e["level"], e["message"],
                                      jsonb(e["data"]) if e["data"] is not None else None) for e in events])
            if runtime.finished:
                audit(conn, org_id, row["started_by"], "workflow.run", "workflow_run", run_id,
                      {"workflow_id": str(row["workflow_id"]), "status": status})

    def stopper(activity):
        """A script task (unlike a mapping) can be interrupted: on Terminate, or when its own step was cancelled."""
        def should_stop():
            cancel = clock["cancel"]
            if cancel and cancel[1] == "terminated":
                return True
            frame = rt.frames.get(activity["frame"])
            return rt.finished or not frame or frame["nodes"][activity["node"]]["status"] != "running"
        return should_stop

    def execute(activity):
        if activity["type"] in FILE_CHECKS:
            return run_file_activity(org_id, row["started_by"], row["workspace_id"], activity)
        if activity["type"] in SCRIPT_TASKS:
            return run_script_task(org_id, row["started_by"], run_id, row["name"], activity, stopper(activity))
        if activity["type"] == "call_workflow":
            return call_workflow_activity(org_id, row["started_by"], row["project_id"], run_id, activity)
        clock["interrupted"] = True               # a mapping cannot be stopped part way
        return run_session_activity(org_id, row["started_by"], row["project_id"], activity["config"])

    saved = {"seq": None}

    def save_step(runtime):
        if not runtime.finished and runtime.seq != saved["seq"]:     # only when something happened
            saved["seq"] = runtime.seq
            save(runtime)

    outcome = drive(rt, execute, _activities, save=save_step, cancel_requested=cancel_requested)
    save(rt, release=outcome == "suspended")


def submit(run_id, org_id):
    with _lock:
        if run_id in _active or _stop.is_set():
            return
        _active.add(run_id)
    _coordinators.submit(_drive_run, run_id, org_id)


def poll_once():
    with connection() as conn:
        due = conn.execute("SELECT run_id, organization_id FROM due_workflow_runs()").fetchall()
    for r in due:
        submit(r["run_id"], r["organization_id"])


def _loop():
    warned = False
    while not _stop.wait(0.5):
        try:
            poll_once()
            warned = False
        except Exception as exc:                   # database not ready or not migrated yet: keep trying, say it once
            if not warned:
                log.warning("workflow scheduler cannot poll: %s", exc)
                warned = True


def start_scheduler():
    global _scheduler
    if os.environ.get("DFX_WORKFLOW_WORKER", "1") == "0" or not os.environ.get("DATABASE_URL"):
        return
    if _scheduler is None or not _scheduler.is_alive():
        _stop.clear()
        _scheduler = threading.Thread(target=_loop, name="wf-scheduler", daemon=True)
        _scheduler.start()


def stop_scheduler():
    _stop.set()
