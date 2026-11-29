"""Connections: create, edit, list, delete, test, browse and preview (PostgreSQL and MySQL).
Browsing and previews run in this process for now (the 'cloud runtime'); later they run on the
runtime agent so that customer data never has to leave the customer network."""
import os
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from pydantic import BaseModel, Field, model_validator

from engine.connectors import mysql as my
from engine.connectors import postgres as pg
from engine.secrets import resolve_secret

from .deps import Ctx, audit, current_ctx, require, tenant_tx

router = APIRouter(prefix="/api/v1")


# One entry per supported database type: the connector module, its default port and its error formatter.
CONNECTORS = {"postgres": pg, "mysql": my}
DEFAULT_PORTS = {"postgres": 5432, "mysql": my.DEFAULT_PORT}
_SHORT = {"postgres": lambda exc, cfg: pg.short_error(exc), "mysql": my.short_error}


def _short(kind: str, exc: Exception, cfg: dict) -> str:
    return _SHORT[kind](exc, cfg)


class ConnectionSettings(BaseModel):
    """Everything that describes where the data lives (no password: only a reference to one)."""
    type: Literal["postgres", "mysql"] = "postgres"
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9._-]+$")
    port: int | None = Field(default=None, ge=1, le=65535)            # default depends on the type: 5432 / 3306
    database: str = Field(min_length=1, max_length=64)
    user: str = Field(min_length=1, max_length=80)
    sslmode: Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"] | None = None
    secret_ref: str | None = Field(default=None, pattern=r"^env:DFX_SECRET_[A-Z0-9_]{1,64}$")

    @model_validator(mode="after")
    def _by_type(self):
        if self.port is None:
            self.port = DEFAULT_PORTS[self.type]
        if self.sslmode is None:
            self.sslmode = "prefer" if self.type == "postgres" else "disable"
        if self.type == "postgres":
            if len(self.database) > 63 or len(self.user) > 63:
                raise ValueError("database and user names are limited to 63 characters for PostgreSQL")
        else:
            problems = my.validate_config(self.config())
            if problems:
                raise ValueError("; ".join(problems))
        return self

    def config(self) -> dict:
        return {"host": self.host, "port": self.port, "database": self.database, "user": self.user, "sslmode": self.sslmode}


class ConnectionIn(ConnectionSettings):
    workspace_id: uuid.UUID
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")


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


def _remote(row, cfg, op, *args):
    """Run one connector operation (list_schemas, get_columns ...) for the connection's own database type."""
    try:
        return getattr(CONNECTORS[row["type"]], op)(cfg, *args)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"database error: {_short(row['type'], exc, cfg)}")


@router.post("/connections", status_code=201)
def create_connection(body: ConnectionIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "admin.users")  # connections carry credentials references: administrators only
    try:
        _check_host(body.host)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    config = body.config()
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


@router.post("/connections/test")
def test_unsaved_connection(body: ConnectionSettings, ctx: Ctx = Depends(current_ctx)):
    """Test settings BEFORE saving them (the Create form's Test button). Nothing is stored."""
    require(ctx, "admin.users")
    try:
        _check_host(body.host)
        cfg = {**body.config(), "type": body.type, "password": resolve_secret(body.secret_ref) if body.secret_ref else None}
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    try:
        return {"ok": True, **CONNECTORS[body.type].test(cfg)}
    except Exception as exc:
        return {"ok": False, "error": _short(body.type, exc, cfg)}


@router.put("/connections/{connection_id}")
def update_connection(connection_id: uuid.UUID, body: ConnectionSettings, ctx: Ctx = Depends(current_ctx)):
    """Edit a connection's settings. Its name and type stay fixed: mappings refer to the name, and the type decides
    which operators may use it."""
    require(ctx, "admin.users")
    row = _load(ctx, connection_id)
    if body.type != row["type"]:
        raise HTTPException(422, f"the type of a connection cannot be changed (it is {row['type']!r}); create a new connection instead")
    try:
        _check_host(body.host)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    from psycopg.types.json import Jsonb
    with tenant_tx(ctx) as conn:
        new = conn.execute("UPDATE connections SET config = %s, secret_ref = %s WHERE id = %s AND organization_id = %s "
                           "RETURNING id, workspace_id, name, type, config, secret_ref, created_at",
                           (Jsonb(body.config()), body.secret_ref, connection_id, ctx.org_id)).fetchone()
        if not new:
            raise HTTPException(404, "connection not found")
        audit(conn, ctx.org_id, ctx.user_id, "connection.update", "connection", new["id"],
              {"name": new["name"], "host": body.host, "database": body.database})
    return _public(new)


@router.post("/connections/{connection_id}/test")
def test_connection(connection_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    try:
        info = CONNECTORS[row["type"]].test(cfg)
        result = {"ok": True, **info}
    except Exception as exc:
        result = {"ok": False, "error": _short(row["type"], exc, cfg)}
    _audit(ctx, "connection.test", row, {"ok": result["ok"]})
    return result


@router.get("/connections/{connection_id}/schemas")
def schemas(connection_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    return _remote(row, cfg, "list_schemas")


@router.get("/connections/{connection_id}/objects")
def objects(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=64), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    return _remote(row, cfg, "list_objects", schema)


@router.get("/connections/{connection_id}/columns")
def columns(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=64),
            table: str = Query(min_length=1, max_length=64), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    return _remote(row, cfg, "get_columns", schema, table)


@router.get("/connections/{connection_id}/preview")
def preview(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=64),
            table: str = Query(min_length=1, max_length=64), limit: int = Query(default=20, ge=1, le=100),
            ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    names, rows = _remote(row, cfg, "preview", schema, table, limit)
    _audit(ctx, "connection.preview", row, {"object": f"{schema}.{table}", "rows": len(rows)})  # a data read: audited
    return {"columns": names, "rows": rows}
