"""Connections: create, list, delete, test, browse and preview.
Browsing and previews run in this process for now (the 'cloud runtime'); later they run on the
runtime agent so that customer data never has to leave the customer network."""
import os
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from pydantic import BaseModel, Field

from engine.connectors import postgres as pg
from engine.secrets import resolve_secret

from .deps import Ctx, audit, current_ctx, require, tenant_tx

router = APIRouter(prefix="/api/v1")


class ConnectionIn(BaseModel):
    workspace_id: uuid.UUID
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    type: Literal["postgres"] = "postgres"
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9._-]+$")
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=63)
    user: str = Field(min_length=1, max_length=63)
    sslmode: Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"] = "prefer"
    secret_ref: str | None = Field(default=None, pattern=r"^env:DFX_SECRET_[A-Z0-9_]{1,64}$")


def _check_host(host: str) -> None:
    """Optional policy: DATAFLOWX_ALLOWED_DB_HOSTS=host1,host2 limits where connections may point.
    Unset (development) allows any host. Set it on any shared server."""
    allowed = os.environ.get("DATAFLOWX_ALLOWED_DB_HOSTS", "").strip()
    if allowed and host.lower() not in {h.strip().lower() for h in allowed.split(",") if h.strip()}:
        raise ValueError(f"host {host!r} is not in the allowed list for this server")


def _cfg_from_row(row) -> dict:
    cfg = dict(row["config"])
    cfg["type"] = row["type"]
    _check_host(cfg["host"])
    cfg["password"] = resolve_secret(row["secret_ref"]) if row["secret_ref"] else None
    return cfg


def make_resolver(ctx: Ctx, workspace_id):
    """Resolver handed to the engine: connection name -> settings including the resolved password.
    The password lives only in this process's memory for the duration of the run."""
    def resolve(name):
        if workspace_id is None:
            raise ValueError("this run needs workspace_id so connections can be looked up")
        with tenant_tx(ctx) as conn:
            row = conn.execute("SELECT type, config, secret_ref FROM connections "
                               "WHERE organization_id = %s AND workspace_id = %s AND name = %s",
                               (ctx.org_id, workspace_id, name)).fetchone()
        if not row:
            raise KeyError(name)
        return _cfg_from_row(row)
    return resolve


def _public(row) -> dict:
    return {k: row[k] for k in ("id", "workspace_id", "name", "type", "config", "secret_ref", "created_at")}


def _load(ctx: Ctx, connection_id: uuid.UUID) -> dict:
    with tenant_tx(ctx) as conn:
        row = conn.execute("SELECT id, workspace_id, name, type, config, secret_ref, created_at FROM connections "
                           "WHERE id = %s AND organization_id = %s", (connection_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "connection not found")
    return row


def _audit(ctx: Ctx, action: str, row, detail: dict | None = None) -> None:
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, action, "connection", row["id"], {"name": row["name"], **(detail or {})})


def _use(ctx: Ctx, connection_id: uuid.UUID):
    """Load a connection and build its settings. Called without holding a database transaction open."""
    require(ctx, "asset.write")  # designers and admins; browsing shows customer metadata and data
    row = _load(ctx, connection_id)
    try:
        return row, _cfg_from_row(row)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _remote(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"database error: {pg.short_error(exc)}")


@router.post("/connections", status_code=201)
def create_connection(body: ConnectionIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "admin.users")  # connections carry credentials references: administrators only
    try:
        _check_host(body.host)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    config = {"host": body.host, "port": body.port, "database": body.database, "user": body.user, "sslmode": body.sslmode}
    with tenant_tx(ctx) as conn:
        try:
            from psycopg.types.json import Jsonb
            row = conn.execute(
                "INSERT INTO connections (organization_id, workspace_id, name, type, config, secret_ref, created_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id, workspace_id, name, type, config, secret_ref, created_at",
                (ctx.org_id, body.workspace_id, body.name, body.type, Jsonb(config), body.secret_ref, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a connection with this name already exists in the workspace")
        except ForeignKeyViolation:
            raise HTTPException(422, "workspace not found")
        audit(conn, ctx.org_id, ctx.user_id, "connection.create", "connection", row["id"],
              {"name": body.name, "type": body.type, "host": body.host, "database": body.database})
    return _public(row)


@router.get("/connections")
def list_connections(workspace_id: uuid.UUID | None = Query(default=None), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    sql = "SELECT id, workspace_id, name, type, config, secret_ref, created_at FROM connections WHERE organization_id = %s"
    args = [ctx.org_id]
    if workspace_id:
        sql += " AND workspace_id = %s"
        args.append(workspace_id)
    with tenant_tx(ctx) as conn:
        return [_public(r) for r in conn.execute(sql + " ORDER BY name", args).fetchall()]


@router.delete("/connections/{connection_id}", status_code=204)
def delete_connection(connection_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "admin.users")
    with tenant_tx(ctx) as conn:
        row = conn.execute("DELETE FROM connections WHERE id = %s AND organization_id = %s RETURNING id, name",
                           (connection_id, ctx.org_id)).fetchone()
        if not row:
            raise HTTPException(404, "connection not found")
        audit(conn, ctx.org_id, ctx.user_id, "connection.delete", "connection", row["id"], {"name": row["name"]})


@router.post("/connections/{connection_id}/test")
def test_connection(connection_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    try:
        info = pg.test(cfg)
        result = {"ok": True, **info}
    except Exception as exc:
        result = {"ok": False, "error": pg.short_error(exc)}
    _audit(ctx, "connection.test", row, {"ok": result["ok"]})
    return result


@router.get("/connections/{connection_id}/schemas")
def schemas(connection_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    _, cfg = _use(ctx, connection_id)
    return _remote(pg.list_schemas, cfg)


@router.get("/connections/{connection_id}/objects")
def objects(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=63), ctx: Ctx = Depends(current_ctx)):
    _, cfg = _use(ctx, connection_id)
    return _remote(pg.list_objects, cfg, schema)


@router.get("/connections/{connection_id}/columns")
def columns(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=63),
            table: str = Query(min_length=1, max_length=63), ctx: Ctx = Depends(current_ctx)):
    _, cfg = _use(ctx, connection_id)
    return _remote(pg.get_columns, cfg, schema, table)


@router.get("/connections/{connection_id}/preview")
def preview(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=63),
            table: str = Query(min_length=1, max_length=63), limit: int = Query(default=20, ge=1, le=100),
            ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    names, rows = _remote(pg.preview, cfg, schema, table, limit)
    _audit(ctx, "connection.preview", row, {"object": f"{schema}.{table}", "rows": len(rows)})  # a data read: audited
    return {"columns": names, "rows": rows}
