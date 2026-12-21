"""Connections: create, edit, list, delete, test, browse and preview (PostgreSQL, MySQL and file connections).
Browsing and previews run in this process for now (the 'cloud runtime'); later they run on the
runtime agent so that customer data never has to leave the customer network."""
import os
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from pydantic import BaseModel, Field, model_validator

from engine import secret_store
from engine.connection_public import public_row
from engine.connection_types import check_new_name
from engine.connectors import files as filesconn
from engine.connectors import mysql as my
from engine.connectors import postgres as pg
from engine.secrets import resolve_secret

from .deps import Ctx, audit, current_ctx, require, tenant_tx

router = APIRouter(prefix="/api/v1")
DATA_ROOT = os.environ.get("DATAFLOWX_DATA_ROOT", "/data")   # the folder file connections live under (same setting as the development run)


# One entry per supported database type: the connector module, its default port and its error formatter.
CONNECTORS = {"postgres": pg, "mysql": my}
DEFAULT_PORTS = {"postgres": 5432, "mysql": my.DEFAULT_PORT}
_SHORT = {"postgres": lambda exc, cfg: pg.short_error(exc), "mysql": my.short_error}


def _short(kind: str, exc: Exception, cfg: dict) -> str:
    return _SHORT[kind](exc, cfg)


class ConnectionSettings(BaseModel):
    """Everything that describes where the data lives. Database types carry host, port, database, user and SSL mode;
    the file type carries a folder. A password is WRITE-ONLY: it is accepted here, stored encrypted, and never returned."""
    type: Literal["postgres", "mysql", "file"] = "postgres"
    # database connections
    host: str | None = Field(default=None, max_length=253, pattern=r"^[A-Za-z0-9._-]+$")
    port: int | None = Field(default=None, ge=1, le=65535)            # default depends on the type: 5432 / 3306
    database: str | None = Field(default=None, min_length=1, max_length=64)
    user: str | None = Field(default=None, min_length=1, max_length=80)
    sslmode: Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"] | None = None
    secret_ref: str | None = Field(default=None, pattern=r"^env:DFX_SECRET_[A-Z0-9_]{1,64}$")
    password: str | None = Field(default=None, max_length=512, repr=False, exclude=True)   # never echoed, never in repr or dumps
    clear_password: bool = False                                       # on edit: remove the stored password
    # file connections
    directory: str | None = Field(default=None, max_length=200)       # relative to the server's data folder
    delimiter: str | None = Field(default=None, min_length=1, max_length=1)

    @model_validator(mode="after")
    def _by_type(self):
        if self.type == "file":
            self.directory = filesconn.normalize_directory(self.directory or "")
            self.delimiter = self.delimiter or ","
            problems = filesconn.validate_config(self.config())
            if problems:
                raise ValueError("; ".join(problems))
            if self.password or self.secret_ref:
                raise ValueError("a file connection has no password")
            return self
        for name in ("host", "database", "user"):
            if not getattr(self, name):
                raise ValueError(f"{name} is required")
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
        if self.password and self.secret_ref:
            raise ValueError("give either a password or a password reference, not both")
        return self

    def config(self) -> dict:
        if self.type == "file":
            return {"directory": self.directory or "", "delimiter": self.delimiter or ","}
        return {"host": self.host, "port": self.port, "database": self.database, "user": self.user, "sslmode": self.sslmode}


class ConnectionIn(ConnectionSettings):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")

    @model_validator(mode="after")
    def _prefix(self):
        check_new_name(self.type, self.name)       # db_ / ff_ exactly once at the start; existing legacy names are not affected
        return self


class ConnectionTest(ConnectionSettings):
    connection_id: uuid.UUID | None = None          # editing: a blank password means "use the stored one"


def _check_host(host: str | None) -> None:
    """Optional policy: DATAFLOWX_ALLOWED_DB_HOSTS=host1,host2 limits where connections may point.
    Unset (development) allows any host. Set it on any shared server."""
    allowed = os.environ.get("DATAFLOWX_ALLOWED_DB_HOSTS", "").strip()
    if host and allowed and host.lower() not in {h.strip().lower() for h in allowed.split(",") if h.strip()}:
        raise ValueError(f"host {host!r} is not in the allowed list for this server")


_COLS = "id, workspace_id, name, type, config, secret_ref, (secret_enc IS NOT NULL) AS has_password, created_at"


def _cfg_from_row(row) -> dict:
    """The settings the engine and connectors use, including the resolved password. It lives only in this process's
    memory for the duration of the call: it is never returned to a client, logged or audited."""
    cfg = dict(row["config"])
    cfg["type"] = row["type"]
    if row["type"] == "file":
        return cfg
    _check_host(cfg.get("host"))
    if row.get("secret_enc"):
        try:
            cfg["password"] = secret_store.decrypt(row["secret_enc"])
        except secret_store.SecretStoreError as exc:
            raise ValueError(str(exc))
    else:
        cfg["password"] = resolve_secret(row["secret_ref"]) if row["secret_ref"] else None
    return cfg


def make_resolver(ctx: Ctx, workspace_id):
    """Resolver handed to the engine: connection name -> settings including the resolved password.
    The password lives only in this process's memory for the duration of the run."""
    def resolve(name):
        if workspace_id is None:
            raise ValueError("this run needs workspace_id so connections can be looked up")
        with tenant_tx(ctx) as conn:
            row = conn.execute("SELECT type, config, secret_ref, secret_enc FROM connections "
                               "WHERE organization_id = %s AND workspace_id = %s AND name = %s",
                               (ctx.org_id, workspace_id, name)).fetchone()
        if not row:
            raise KeyError(name)
        return _cfg_from_row(row)
    return resolve


def _public(row) -> dict:
    return public_row(row)


def _load(ctx: Ctx, connection_id: uuid.UUID, with_secret: bool = False) -> dict:
    cols = _COLS + (", secret_enc" if with_secret else "")
    with tenant_tx(ctx) as conn:
        row = conn.execute(f"SELECT {cols} FROM connections WHERE id = %s AND organization_id = %s",
                           (connection_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "connection not found")
    return row


def _audit(ctx: Ctx, action: str, row, detail: dict | None = None) -> None:
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, action, "connection", row["id"], {"name": row["name"], **(detail or {})})


def _use(ctx: Ctx, connection_id: uuid.UUID):
    """Load a connection and build its settings. Called without holding a database transaction open."""
    require(ctx, "asset.write")  # designers and admins; browsing shows customer metadata and data
    row = _load(ctx, connection_id, with_secret=True)
    try:
        return row, _cfg_from_row(row)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _remote(row, cfg, op, *args):
    """Run one connector operation (list_schemas, get_columns ...) for the connection's own database type."""
    if row["type"] == "file":
        raise HTTPException(422, "this operation is for database connections; use the file endpoints")
    try:
        return getattr(CONNECTORS[row["type"]], op)(cfg, *args)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"database error: {_short(row['type'], exc, cfg)}")


def _encrypt_or_422(password: str) -> str:
    try:
        return secret_store.encrypt(password)
    except secret_store.SecretStoreError as exc:
        raise HTTPException(422, str(exc))


@router.post("/connections", status_code=201)
def create_connection(body: ConnectionIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "admin.users")  # connections carry credentials: administrators only
    try:
        _check_host(body.host)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    secret_enc = _encrypt_or_422(body.password) if body.password else None
    config = body.config()
    with tenant_tx(ctx) as conn:
        try:
            from psycopg.types.json import Jsonb
            row = conn.execute(
                "INSERT INTO connections (organization_id, workspace_id, name, type, config, secret_ref, secret_enc, created_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING " + _COLS,
                (ctx.org_id, body.workspace_id, body.name, body.type, Jsonb(config), body.secret_ref, secret_enc, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a connection with this name already exists in the workspace")
        except ForeignKeyViolation:
            raise HTTPException(422, "workspace not found")
        detail = {"name": body.name, "type": body.type}                  # never the password, its ciphertext or the reference's value
        detail.update({"directory": config["directory"]} if body.type == "file" else {"host": body.host, "database": body.database})
        audit(conn, ctx.org_id, ctx.user_id, "connection.create", "connection", row["id"], detail)
    return _public(row)


@router.get("/connections")
def list_connections(workspace_id: uuid.UUID | None = Query(default=None), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    sql = f"SELECT {_COLS} FROM connections WHERE organization_id = %s"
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


def _test_cfg(body: ConnectionTest, ctx: Ctx) -> dict:
    """Settings for a Test before saving. While editing, a blank password uses the stored one (it is never sent to the browser)."""
    _check_host(body.host)
    cfg = {**body.config(), "type": body.type}
    if body.type == "file":
        return cfg
    if body.password:
        cfg["password"] = body.password
    elif body.secret_ref:
        cfg["password"] = resolve_secret(body.secret_ref)
    elif body.connection_id and not body.clear_password:
        row = _load(ctx, body.connection_id, with_secret=True)
        if row["type"] != body.type:
            raise ValueError("the connection being edited has a different type")
        cfg["password"] = _cfg_from_row(row).get("password")
    else:
        cfg["password"] = None
    return cfg


@router.post("/connections/test")
def test_unsaved_connection(body: ConnectionTest, ctx: Ctx = Depends(current_ctx)):
    """Test settings BEFORE saving them (the form's Test button). Nothing is stored."""
    require(ctx, "admin.users")
    try:
        cfg = _test_cfg(body, ctx)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _run_test(body.type, cfg)


def _run_test(kind: str, cfg: dict) -> dict:
    try:
        if kind == "file":
            return {"ok": True, **filesconn.test(cfg, DATA_ROOT)}
        return {"ok": True, **CONNECTORS[kind].test(cfg)}
    except Exception as exc:
        return {"ok": False, "error": filesconn.short_error(exc) if kind == "file" else _short(kind, exc, cfg)}


@router.put("/connections/{connection_id}")
def update_connection(connection_id: uuid.UUID, body: ConnectionSettings, ctx: Ctx = Depends(current_ctx)):
    """Edit a connection's settings. Its name and type stay fixed: mappings refer to the name, and the type decides
    which operators may use it. The stored password is never revealed and is kept unless a new one is given."""
    require(ctx, "admin.users")
    row = _load(ctx, connection_id, with_secret=True)
    if body.type != row["type"]:
        raise HTTPException(422, f"the type of a connection cannot be changed (it is {row['type']!r}); create a new connection instead")
    try:
        _check_host(body.host)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    new_ref, new_enc = row["secret_ref"], row.get("secret_enc")
    if body.type != "file":
        if "secret_ref" in body.model_fields_set:
            new_ref = body.secret_ref
        if body.password:
            new_enc, new_ref = _encrypt_or_422(body.password), None
        elif body.clear_password:
            new_enc = None
        elif new_ref and new_ref != row["secret_ref"]:
            new_enc = None                                              # switched to a reference: one source of the password only
    from psycopg.types.json import Jsonb
    with tenant_tx(ctx) as conn:
        new = conn.execute("UPDATE connections SET config = %s, secret_ref = %s, secret_enc = %s WHERE id = %s AND organization_id = %s "
                           "RETURNING " + _COLS,
                           (Jsonb(body.config()), new_ref, new_enc, connection_id, ctx.org_id)).fetchone()
        if not new:
            raise HTTPException(404, "connection not found")
        detail = {"name": new["name"], "password_changed": bool(body.password), "password_cleared": bool(body.clear_password and not body.password)}
        detail.update({"directory": body.config()["directory"]} if body.type == "file" else {"host": body.host, "database": body.database})
        audit(conn, ctx.org_id, ctx.user_id, "connection.update", "connection", new["id"], detail)
    return _public(new)


@router.post("/connections/{connection_id}/test")
def test_connection(connection_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    result = _run_test(row["type"], cfg)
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


# ---- M38: stored procedures (browse, read parameters, detect result sets) ----
@router.get("/connections/{connection_id}/procedures")
def procedures(connection_id: uuid.UUID, schema: str | None = Query(default=None, max_length=64), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    return _remote(row, cfg, "list_procedures", schema)


@router.get("/connections/{connection_id}/procedure")
def procedure_metadata(connection_id: uuid.UUID, name: str = Query(min_length=1, max_length=64), schema: str | None = Query(default=None, max_length=64),
                       signature: str | None = Query(default=None, max_length=500), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    return _remote(row, cfg, "get_procedure", schema, name, signature)


class ProcedureProbe(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    schema_name: str | None = Field(default=None, alias="schema", max_length=64)
    routine_type: str = "procedure"
    parameters: list[dict] = Field(default_factory=list, max_length=100)
    values: dict = Field(default_factory=dict)
    execution_mode: str = "auto"
    timeout_seconds: int = Field(default=30, ge=1, le=300)


@router.post("/connections/{connection_id}/procedure/probe")
def procedure_probe(connection_id: uuid.UUID, body: ProcedureProbe, ctx: Ctx = Depends(current_ctx)):
    """Runs the procedure ONCE with the given sample values inside a transaction that is always rolled back, and returns only the shape of what came
    back (result-set columns, OUT parameter names), never a value. For databases that do not publish result-set columns (MySQL / MariaDB)."""
    row, cfg = _use(ctx, connection_id)
    return _remote(row, cfg, "probe_procedure", body.schema_name, body.name, body.routine_type, body.parameters, body.values, body.execution_mode, body.timeout_seconds)


@router.get("/connections/{connection_id}/preview")
def preview(connection_id: uuid.UUID, schema: str = Query(min_length=1, max_length=64),
            table: str = Query(min_length=1, max_length=64), limit: int = Query(default=20, ge=1, le=100),
            ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    names, rows = _remote(row, cfg, "preview", schema, table, limit)
    _audit(ctx, "connection.preview", row, {"object": f"{schema}.{table}", "rows": len(rows)})  # a data read: audited
    return {"columns": names, "rows": rows}


# ---------- file connections: browse and preview (the "select a file" window) ----------

@router.get("/connections/{connection_id}/files")
def list_files(connection_id: uuid.UUID, path: str = Query(default="", max_length=400), ctx: Ctx = Depends(current_ctx)):
    """Folders and flat files inside a file connection's folder. `path` is relative to that folder and can never leave it."""
    row, cfg = _use(ctx, connection_id)
    if row["type"] != "file":
        raise HTTPException(422, "this is not a file connection")
    try:
        return filesconn.list_files(cfg, DATA_ROOT, path)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/connections/{connection_id}/file-preview")
def file_preview(connection_id: uuid.UUID, path: str = Query(min_length=1, max_length=400),
                 delimiter: str | None = Query(default=None, min_length=1, max_length=1),
                 limit: int = Query(default=10, ge=1, le=100), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _use(ctx, connection_id)
    if row["type"] != "file":
        raise HTTPException(422, "this is not a file connection")
    try:
        header, rows = filesconn.preview(cfg, DATA_ROOT, path, delimiter, limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except (OSError, UnicodeDecodeError) as exc:
        raise HTTPException(422, f"the file cannot be read as text: {type(exc).__name__}")
    _audit(ctx, "connection.preview", row, {"object": path, "rows": len(rows)})
    return {"columns": header, "rows": rows}


@router.get("/connections/{connection_id}/list-file-check")
def list_file_check(connection_id: uuid.UUID, path: str = Query(min_length=1, max_length=400),
                    source_directory: str = Query(default="", max_length=400),
                    encoding: str = Query(default="utf-8-sig", max_length=20), ctx: Ctx = Depends(current_ctx)):
    """M29: the names in a list file (Indirect loading) and whether each file can be used. Reads the list file only, never a data file."""
    row, cfg = _use(ctx, connection_id)
    if row["type"] != "file":
        raise HTTPException(422, "this is not a file connection")
    try:
        "x".encode(encoding)                                   # an unknown encoding name is a clear 422, not a server error
        result = filesconn.inspect_list_file(cfg, DATA_ROOT, path, source_directory, encoding)
    except (ValueError, LookupError) as exc:
        raise HTTPException(422, filesconn.short_error(exc))
    _audit(ctx, "connection.preview", row, {"object": path, "rows": result["total"]})
    return result
