"""M48: start, stop and look at the File Watcher of a workflow. Monitoring always runs a PUBLISHED version."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from .deps import Ctx, audit, current_ctx, require, tenant_tx
from .routes_workflows import _published, _require_task_execute, _validation, _workflow

router = APIRouter(prefix="/api/v1")
_COLS = ("id, node, version_no, status, config, started_by, started_at, stopped_at, stop_reason, last_scan_at, last_error, error_count, "
         "(status = 'active' AND COALESCE(last_scan_at, started_at) < now() - make_interval(secs => "
         "GREATEST(60, 3 * 16 * COALESCE(NULLIF(config->>'poll_seconds','')::numeric, 5))::double precision)) AS stale")


@router.get("/workflows/{workflow_id}/file-watcher")
def watcher_status(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.view")
    with tenant_tx(ctx) as conn:
        _workflow(conn, ctx, workflow_id)
        row = conn.execute("SELECT " + _COLS + " FROM file_watchers WHERE workflow_id = %s AND organization_id = %s "
                           "ORDER BY started_at DESC LIMIT 1", (workflow_id, ctx.org_id)).fetchone()
        events = conn.execute("SELECT path, size, detected_at, status, run_id, note FROM file_watch_events WHERE workflow_id = %s AND "
                              "organization_id = %s AND status <> 'baseline' ORDER BY detected_at DESC LIMIT 20", (workflow_id, ctx.org_id)).fetchall()
    return {"watcher": row, "events": events}


@router.post("/workflows/{workflow_id}/file-watcher/start", status_code=201)
def start_watcher(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.execute")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        try:
            version = _published(conn, ctx, workflow_id)
        except HTTPException:
            raise HTTPException(422, "publish the workflow before monitoring starts: the watcher runs the published version")
        nodes = [n for n in version["spec"].get("nodes", []) if n.get("type") == "file_watcher"]
        if not nodes:
            raise HTTPException(422, "the published version has no File Watcher step")
        node, config = nodes[0]["id"], nodes[0].get("config") or {}
        if config.get("enabled") is False:
            raise HTTPException(422, "the File Watcher is disabled in the published version")
        _require_task_execute(ctx, version["spec"])
        check = _validation(conn, ctx, w, version["spec"])
        if check["errors"]:
            raise HTTPException(422, {"message": "the published version is not valid", "errors": [e["message"] for e in check["errors"]]})
        try:
            row = conn.execute(
                "INSERT INTO file_watchers (organization_id, workflow_id, node, version_no, revision_id, config, started_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id, status, version_no",
                (ctx.org_id, workflow_id, node, version["version"], version["id"], Jsonb(config), ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "this workflow is already being monitored: stop it first")
        audit(conn, ctx.org_id, ctx.user_id, "file_watcher.start", "workflow", workflow_id, {"version": version["version"]})
    return row


@router.post("/workflows/{workflow_id}/file-watcher/stop")
def stop_watcher(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """No further files are picked up. Runs already started continue."""
    require(ctx, "run.execute")
    with tenant_tx(ctx) as conn:
        _workflow(conn, ctx, workflow_id)
        row = conn.execute("UPDATE file_watchers SET status = 'stopped', stopped_at = now(), stop_reason = 'stopped by a user', lease_until = NULL, "
                           "lease_owner = NULL WHERE workflow_id = %s AND organization_id = %s AND status = 'active' RETURNING id, status",
                           (workflow_id, ctx.org_id)).fetchone()
        if not row:
            raise HTTPException(409, "this workflow is not being monitored")
        audit(conn, ctx.org_id, ctx.user_id, "file_watcher.stop", "workflow", workflow_id, {})
    return row
