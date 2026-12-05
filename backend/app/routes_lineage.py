"""Data Lineage (M28): which columns feed a target column, from the mapping's saved metadata.

Nothing here runs a mapping. The lineage engine (engine/lineage) reads the saved spec; when the person may also validate (asset.write) the
engine's field propagation is used to learn the column lists of sources and datatypes, which is a schema lookup like the designer's own
validation, never a read of data. Viewers (asset.read) get the same answer from the spec alone.
"""
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from engine.lineage import LineageError, targets_of, trace_column
from engine.ops import SpecError
from engine.spec import build_plan

from .deps import Ctx, current_ctx, require, tenant_tx
from .routes_connections import make_resolver
from .routes_mappings import DATA_ROOT, _mapping, _revision

router = APIRouter(prefix="/api/v1")


class LineageIn(BaseModel):
    target_node: str = Field(min_length=1, max_length=100)
    target_column: str = Field(min_length=1, max_length=200)
    revision: int | None = Field(default=None, ge=1)         # default: the latest saved revision
    live: bool = True                                        # also learn source columns and datatypes from the connections (needs asset.write)


def _connection_types(ctx, workspace_id):
    """connection name -> {type}. Only the type: no setting and no secret is read."""
    with tenant_tx(ctx) as conn:
        rows = conn.execute("SELECT name, type FROM connections WHERE organization_id = %s AND workspace_id = %s", (ctx.org_id, workspace_id)).fetchall()
    by = {r["name"]: r["type"] for r in rows}

    def lookup(name):
        if name not in by:
            raise KeyError(name)
        return {"type": by[name]}
    return lookup, by


def _live(ctx, workspace_id, spec):
    """Column lists and datatypes the engine can work out for this spec (connections are asked for their table columns, never for rows)."""
    try:
        plan = build_plan(spec, DATA_ROOT, None, make_resolver(ctx, workspace_id))
        fields, ports, types = plan.fields, plan.port_fields, plan.types
    except SpecError as exc:
        fields, ports, types = getattr(exc, "fields", {}), getattr(exc, "port_fields", {}), getattr(exc, "types", {})
    except Exception:                                    # a connection that cannot be reached must not break the lineage
        return {}, {}, {}, False
    return ({k: v for k, v in (fields or {}).items() if v is not None}, {f"{n}.{p}": v for (n, p), v in (ports or {}).items()}, types or {}, True)


def _inputs(ctx, mapping_id, revision, live):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        rev = _revision(conn, ctx, mapping_id, revision)
    spec = rev["spec"] if isinstance(rev["spec"], dict) else {}
    lookup, by = _connection_types(ctx, m["workspace_id"])
    kf, kp, kt, used = {}, {}, {}, False
    if live and "asset.write" in ctx.permissions:
        kf, kp, kt, used = _live(ctx, m["workspace_id"], spec)
    return m, rev, spec, lookup, by, kf, kp, kt, used


@router.get("/lineage/catalog")
def lineage_catalog(workspace_id: uuid.UUID | None = Query(default=None), ctx: Ctx = Depends(current_ctx)):
    """Projects → folders (any depth) → mappings, in one answer, for the Folder and Mapping pickers. Each entry is one place a mapping can live:
    the top level of a project, or one folder; `path` is the readable location ('Project / Folder / Sub')."""
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        sql = "SELECT id, workspace_id, name FROM projects WHERE organization_id = %s"
        args = [ctx.org_id]
        if workspace_id:
            sql += " AND workspace_id = %s"
            args.append(workspace_id)
        projects = conn.execute(sql + " ORDER BY name", args).fetchall()
        ids = [p["id"] for p in projects]
        folders = conn.execute("SELECT id, project_id, parent_id, name FROM folders WHERE organization_id = %s AND project_id = ANY(%s) ORDER BY name", (ctx.org_id, ids)).fetchall() if ids else []
        maps = conn.execute(
            "SELECT m.id, m.project_id, m.folder_id, m.name, "
            "(SELECT max(revision) FROM mapping_revisions r WHERE r.mapping_id = m.id AND r.organization_id = m.organization_id) AS latest_revision "
            "FROM mappings m WHERE m.organization_id = %s AND m.project_id = ANY(%s) AND m.deleted_at IS NULL ORDER BY m.name", (ctx.org_id, ids)).fetchall() if ids else []
    by_place = {}
    for m in maps:
        by_place.setdefault((m["project_id"], m["folder_id"]), []).append({"id": m["id"], "name": m["name"], "latest_revision": m["latest_revision"]})
    out = []
    for p in projects:
        out.append({"key": f"{p['id']}:", "project_id": p["id"], "project_name": p["name"], "folder_id": None, "name": p["name"], "path": p["name"], "depth": 0,
                    "mappings": by_place.get((p["id"], None), [])})
        kids = {}
        for f in (f for f in folders if f["project_id"] == p["id"]):
            kids.setdefault(f["parent_id"], []).append(f)

        def walk(parent, path, depth, seen):
            for f in kids.get(parent, []):
                if f["id"] in seen:                                  # a damaged tree must not loop forever
                    continue
                here = f"{path} / {f['name']}"
                out.append({"key": f"{p['id']}:{f['id']}", "project_id": p["id"], "project_name": p["name"], "folder_id": f["id"], "name": f["name"], "path": here, "depth": depth,
                            "mappings": by_place.get((p["id"], f["id"]), [])})
                walk(f["id"], here, depth + 1, seen | {f["id"]})
        walk(None, p["name"], 1, set())
    return {"places": out}


@router.get("/mappings/{mapping_id}/lineage/targets")
def lineage_targets(mapping_id: uuid.UUID, revision: int | None = Query(default=None, ge=1), live: bool = True, ctx: Ctx = Depends(current_ctx)):
    """The target instances of a mapping and their columns (name, datatype where known, the incoming field each is loaded from)."""
    m, rev, spec, lookup, by, kf, kp, kt, used = _inputs(ctx, mapping_id, revision, live)
    return {"mapping": {"id": m["id"], "name": m["name"], "project_id": m["project_id"], "folder_id": m["folder_id"], "revision": rev["revision"]},
            "targets": targets_of(spec, lookup, kf, kt, kp), "live": used}


@router.post("/mappings/{mapping_id}/lineage")
def column_lineage(mapping_id: uuid.UUID, body: LineageIn, ctx: Ctx = Depends(current_ctx)):
    """The complete column-level lineage of one target column of a saved revision: nodes, ports, edges, ordered steps, source columns, explanation."""
    m, rev, spec, lookup, by, kf, kp, kt, used = _inputs(ctx, mapping_id, body.revision, body.live)
    try:
        lin = trace_column(spec, body.target_node, body.target_column, lookup, kf, kt, kp, version=rev["revision"], conn_types=by)
    except LineageError as exc:
        raise HTTPException(422, str(exc))
    return {**lin, "mapping": {"id": m["id"], "name": m["name"], "project_id": m["project_id"], "folder_id": m["folder_id"], "revision": rev["revision"]}, "live": used}
