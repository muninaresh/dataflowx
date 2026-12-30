"""M50 Mapplets: definitions with immutable versions, usage, guarded delete, explicit upgrade."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from engine.mapplet_store import analyze_definition, preview_definition, upgrade, used_versions, validate_definition

from .deps import Ctx, audit, current_ctx, require, tenant_tx
from .routes_assets import _project_or_404
from .routes_connections import make_resolver
from .routes_mappings import DATA_ROOT, SpecIn, _mapping, _revision, save_spec

router = APIRouter(prefix="/api/v1")


class MappletIn(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
    description: str | None = Field(default=None, max_length=500)
    definition: dict


class UpgradeIn(BaseModel):
    version: int = Field(ge=1)


def _get(conn, ctx, mapplet_id, lock=False):
    row = conn.execute("SELECT id, project_id, name, description, created_by, created_at, updated_at FROM mapplets "
                       "WHERE id = %s AND organization_id = %s" + (" FOR UPDATE" if lock else ""), (mapplet_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "Mapplet not found")
    return row


def _usage(conn, ctx, m):
    rows = conn.execute("SELECT DISTINCT ON (x.id) x.id, x.name, r.spec FROM mappings x "
                        "JOIN mapping_revisions r ON r.mapping_id = x.id AND r.organization_id = x.organization_id "
                        "WHERE x.project_id = %s AND x.organization_id = %s AND x.deleted_at IS NULL ORDER BY x.id, r.revision DESC",
                        (m["project_id"], ctx.org_id)).fetchall()
    found = [{"mapping_id": r["id"], "name": r["name"], "versions": used_versions(r["spec"], m["name"])} for r in rows]
    return [f for f in found if f["versions"]]


def _resolver(conn, ctx, project_id):
    row = conn.execute("SELECT workspace_id FROM projects WHERE id = %s AND organization_id = %s", (project_id, ctx.org_id)).fetchone()
    return make_resolver(ctx, row["workspace_id"])


def _add_version(conn, ctx, mapplet_id, name, definition):
    version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 AS v FROM mapplet_versions WHERE mapplet_id = %s", (mapplet_id,)).fetchone()["v"]
    definition = {**definition, "name": name, "version": version}
    project_id = _get(conn, ctx, mapplet_id)["project_id"]
    problems = validate_definition(definition, DATA_ROOT, _resolver(conn, ctx, project_id))
    if problems:
        raise HTTPException(422, {"message": "the Mapplet is not valid", "errors": problems})
    conn.execute("INSERT INTO mapplet_versions (organization_id, mapplet_id, version, definition, created_by) VALUES (%s,%s,%s,%s,%s)",
                 (ctx.org_id, mapplet_id, version, Jsonb(definition), ctx.user_id))
    return version


class AnalyzeDefinitionIn(BaseModel):
    definition: dict


@router.post("/projects/{project_id}/mapplets-analyze")
def analyze_mapplet(project_id: uuid.UUID, body: AnalyzeDefinitionIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        resolver = _resolver(conn, ctx, project_id)
    return analyze_definition(body.definition, DATA_ROOT, resolver)


class PreviewDefinitionIn(BaseModel):
    definition: dict
    node_id: str
    rows: dict = {}


@router.post("/projects/{project_id}/mapplets-preview")
def preview_mapplet(project_id: uuid.UUID, body: PreviewDefinitionIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")   # an internal SQL or web service step really runs
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        resolver = _resolver(conn, ctx, project_id)
    return preview_definition(body.definition, body.node_id, body.rows, DATA_ROOT, resolver)


@router.get("/projects/{project_id}/mapplets")
def list_mapplets(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        rows = conn.execute("SELECT DISTINCT ON (p.id) p.id, p.name, p.description, p.updated_at, v.version, v.definition FROM mapplets p "
                            "JOIN mapplet_versions v ON v.mapplet_id = p.id WHERE p.project_id = %s AND p.organization_id = %s "
                            "ORDER BY p.id, v.version DESC", (project_id, ctx.org_id)).fetchall()
        return [{**r, "usage_count": len(_usage(conn, ctx, {**r, "project_id": project_id}))} for r in rows]


@router.post("/projects/{project_id}/mapplets", status_code=201)
def create_mapplet(project_id: uuid.UUID, body: MappletIn, ctx: Ctx = Depends(current_ctx)):
    """Also used to duplicate: GET a definition and post it under a new name."""
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        try:
            row = conn.execute("INSERT INTO mapplets (organization_id, project_id, name, description, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                               (ctx.org_id, project_id, body.name, body.description, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a Mapplet with this name already exists in this project")
        version = _add_version(conn, ctx, row["id"], body.name, body.definition)
        audit(conn, ctx.org_id, ctx.user_id, "mapplet.create", "mapplet", row["id"], {"name": body.name})
    return {"id": row["id"], "version": version}


@router.get("/mapplets/{mapplet_id}")
def get_mapplet(mapplet_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        m = _get(conn, ctx, mapplet_id)
        versions = conn.execute("SELECT version, definition, created_by, created_at FROM mapplet_versions WHERE mapplet_id = %s ORDER BY version DESC",
                                (mapplet_id,)).fetchall()
        return {**m, "versions": versions, "used_by": _usage(conn, ctx, m)}


@router.put("/mapplets/{mapplet_id}")
def save_mapplet(mapplet_id: uuid.UUID, body: MappletIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        m = _get(conn, ctx, mapplet_id, lock=True)
        if body.name != m["name"]:
            raise HTTPException(422, "a Mapplet cannot be renamed; duplicate it instead")
        version = _add_version(conn, ctx, mapplet_id, m["name"], body.definition)
        conn.execute("UPDATE mapplets SET description = %s, updated_at = now() WHERE id = %s", (body.description, mapplet_id))
        audit(conn, ctx.org_id, ctx.user_id, "mapplet.save", "mapplet", mapplet_id, {"version": version})
        return {"version": version, "used_by": _usage(conn, ctx, m)}   # impact: these keep their pinned version


@router.delete("/mapplets/{mapplet_id}", status_code=204)
def delete_mapplet(mapplet_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        m = _get(conn, ctx, mapplet_id, lock=True)
        used = _usage(conn, ctx, m)
        if used:
            raise HTTPException(409, {"message": "the Mapplet is used by mappings", "used_by": [{**u, "mapping_id": str(u["mapping_id"])} for u in used]})
        conn.execute("DELETE FROM mapplets WHERE id = %s AND organization_id = %s", (mapplet_id, ctx.org_id))
        audit(conn, ctx.org_id, ctx.user_id, "mapplet.delete", "mapplet", mapplet_id, {"name": m["name"]})


@router.post("/mappings/{mapping_id}/mapplets/{mapplet_id}/upgrade")
def upgrade_mapping(mapping_id: uuid.UUID, mapplet_id: uuid.UUID, body: UpgradeIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        mapping, m = _mapping(conn, ctx, mapping_id), _get(conn, ctx, mapplet_id)
        if mapping["project_id"] != m["project_id"]:
            raise HTTPException(422, "the Mapplet belongs to another project")
        latest = _revision(conn, ctx, mapping_id)
    spec = upgrade(latest["spec"], m["name"], body.version)
    return save_spec(mapping_id, SpecIn(spec=spec, base_revision=latest["revision"], note=f"{m['name']} -> v{body.version}"), ctx)
