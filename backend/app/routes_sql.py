"""M46: SQL Editor API. Connections are the existing ones (routes_connections); passwords never leave the server."""
import csv
import io
import json
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from engine import sql_catalog, sql_session, sql_text

from .deps import Ctx, audit, current_ctx, require, tenant_tx
from .routes_connections import _short, _use

router = APIRouter(prefix="/api/v1/sql")
HISTORY_KEEP = 500


def _db_connection(ctx: Ctx, connection_id, database=None):
    require(ctx, "sql.execute")
    row, cfg = _use(ctx, connection_id)
    if row["type"] not in sql_catalog.KINDS:
        raise HTTPException(422, "the SQL Editor works with PostgreSQL and MySQL connections")
    if database:
        cfg = {**cfg, "database": database}
    return row, cfg


def _read_only(name):
    return name in {n.strip() for n in os.environ.get("DFX_SQL_READONLY_CONNECTIONS", "").split(",") if n.strip()}


def _catalog(row, cfg, fn, *args):
    try:
        return fn(row["type"], cfg, *args)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"database error: {_short(row['type'], exc, cfg)}")


@router.get("/connections/{connection_id}/tree")
def tree(connection_id: uuid.UUID, database: str | None = Query(default=None, max_length=64), schema: str | None = Query(default=None, max_length=64),
         group: str | None = Query(default=None, max_length=30), ctx: Ctx = Depends(current_ctx)):
    """No parameters: databases. database: its schemas (PostgreSQL). schema + group: the objects."""
    row, cfg = _db_connection(ctx, connection_id, database)
    if group and schema:
        return {"objects": _catalog(row, cfg, sql_catalog.objects, schema, group)}
    if database:
        return {"schemas": _catalog(row, cfg, sql_catalog.schemas), "groups": sql_catalog.KINDS[row["type"]]}
    return {"databases": _catalog(row, cfg, sql_catalog.databases), "groups": sql_catalog.KINDS[row["type"]], "current": cfg["database"]}


@router.get("/connections/{connection_id}/object")
def object_detail(connection_id: uuid.UUID, database: str = Query(max_length=64), schema: str = Query(max_length=64), name: str = Query(max_length=64),
                  group: str = Query(default="tables", max_length=30), extra: str | None = Query(default=None, max_length=1000), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _db_connection(ctx, connection_id, database)
    table_like = group in ("tables", "views", "materialized_views")
    return {"columns": _catalog(row, cfg, sql_catalog.columns, schema, name) if table_like else [],
            "indexes": _catalog(row, cfg, sql_catalog.indexes, schema, name) if table_like else [],
            "definition": _catalog(row, cfg, sql_catalog.definition, schema, name, group, extra)}


@router.get("/connections/{connection_id}/template")
def template(connection_id: uuid.UUID, action: str, database: str = Query(max_length=64), schema: str = Query(max_length=64), name: str = Query(max_length=64),
             group: str = "tables", ctx: Ctx = Depends(current_ctx)):
    row, cfg = _db_connection(ctx, connection_id, database)
    return {"sql": _catalog(row, cfg, sql_catalog.template, schema, name, action, group)}


@router.get("/connections/{connection_id}/completions")
def completions(connection_id: uuid.UUID, database: str = Query(max_length=64), schema: str = Query(max_length=64), ctx: Ctx = Depends(current_ctx)):
    row, cfg = _db_connection(ctx, connection_id, database)
    return {"tables": _catalog(row, cfg, sql_catalog.completions, schema)}


# ---------------------------------------------------------------- sessions and execution
class SessionIn(BaseModel):
    connection_id: uuid.UUID
    database: str | None = Field(default=None, max_length=64)


def _owner(ctx):
    return (str(ctx.org_id), str(ctx.user_id))


def _session(ctx, session_id):
    require(ctx, "sql.execute")
    s = sql_session.get_session(_owner(ctx), session_id)
    if not s:
        raise HTTPException(404, "the database session has ended; connect again")
    return s


def _state(s):
    return {"session_id": s.id, "connection_id": s.connection_id, "connection_name": s.name, "type": s.kind, "database": s.database,
            "read_only": s.read_only, "in_transaction": s.in_transaction(), "running": s.running}


@router.post("/sessions", status_code=201)
def connect(body: SessionIn, ctx: Ctx = Depends(current_ctx)):
    row, cfg = _db_connection(ctx, body.connection_id, body.database)
    try:
        s = sql_session.open_session(_owner(ctx), body.connection_id, row["name"], row["type"], cfg, read_only=_read_only(row["name"]))
    except sql_session.Busy as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"could not connect: {_short(row['type'], exc, cfg)}")
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, "sql.connect", "connection", row["id"], {"name": row["name"], "database": s.database})
    return _state(s)


@router.get("/sessions/{session_id}")
def session_state(session_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    return _state(_session(ctx, session_id))


@router.delete("/sessions/{session_id}", status_code=204)
def disconnect(session_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "sql.execute")
    sql_session.close_session(_owner(ctx), session_id)


class ExecuteIn(BaseModel):
    connection_id: uuid.UUID                                   # must match the session: never run against an unintended connection
    sql: str = Field(min_length=1, max_length=1_000_000)
    mode: str = Field(default="script", pattern="^(script|current)$")
    cursor: int = Field(default=0, ge=0)
    max_rows: int = Field(default=1000, ge=1, le=sql_session.MAX_ROWS)
    timeout_seconds: int = Field(default=300, ge=1, le=3600)
    confirm: bool = False


@router.post("/sessions/{session_id}/execute")
def execute(session_id: uuid.UUID, body: ExecuteIn, ctx: Ctx = Depends(current_ctx)):
    s = _session(ctx, session_id)
    if str(body.connection_id) != s.connection_id:
        raise HTTPException(409, "this session belongs to a different connection; reconnect the tab")
    require(ctx, "asset.write")
    _use(ctx, body.connection_id)                              # the connection must still exist and be usable by this user
    statements = sql_text.split_statements(body.sql, s.kind)
    if body.mode == "current" and statements:
        statements = [sql_text.statement_at(statements, body.cursor)]
    texts = [x["sql"] for x in statements]
    if not texts:
        raise HTTPException(422, "there is no SQL statement to run")
    if len(texts) > sql_session.MAX_STATEMENTS:
        raise HTTPException(422, f"at most {sql_session.MAX_STATEMENTS} statements per run")
    if s.read_only:
        bad = [t for t in texts if not sql_text.allowed_read_only(t, s.kind)]
        if bad:
            raise HTTPException(403, f"connection {s.name} is read-only here; only queries, SHOW, EXPLAIN and DESCRIBE are allowed")
    reasons = [{"statement": sql_text.redact(t)[:300], "reason": r} for t in texts if (r := sql_text.danger(t, s.kind))]
    if reasons and not body.confirm:
        raise HTTPException(409, {"message": "confirmation required", "confirm": reasons, "connection": s.name, "database": s.database})
    try:
        results = s.execute(texts, body.max_rows, body.timeout_seconds)
    except sql_session.Busy as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"database error: {_short(s.kind, exc, s.cfg)}")
    with tenant_tx(ctx) as conn:
        for r in results:
            r["sql"] = sql_text.redact(r["sql"])[:20000]
            conn.execute("INSERT INTO sql_history (organization_id, user_id, connection_id, connection_name, database_name, statement, status, duration_ms, affected_rows, row_count, error) "
                         "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                         (ctx.org_id, ctx.user_id, s.connection_id, s.name, s.database, r["sql"], r["status"], r["duration_ms"], r["affected"],
                          r["row_count"] if r["columns"] is not None else None, sql_text.redact(r["error"])[:2000] if r["error"] else None))
        conn.execute("DELETE FROM sql_history WHERE organization_id = %s AND user_id = %s AND id <= "
                     "(SELECT id FROM sql_history WHERE organization_id = %s AND user_id = %s ORDER BY id DESC OFFSET %s LIMIT 1)",
                     (ctx.org_id, ctx.user_id, ctx.org_id, ctx.user_id, HISTORY_KEEP))
        audit(conn, ctx.org_id, ctx.user_id, "sql.execute", "connection", uuid.UUID(s.connection_id),
              {"name": s.name, "database": s.database, "statements": [sql_text.keyword(t, s.kind) for t in texts[:len(results)]][:50], "confirmed": bool(reasons)})
    return {"results": results, "total_statements": len(texts), **_state(s)}


@router.post("/sessions/{session_id}/cancel")
def cancel(session_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    s = _session(ctx, session_id)
    try:
        return {"cancelled": s.cancel()}
    except Exception as exc:
        raise HTTPException(502, f"could not cancel: {_short(s.kind, exc, s.cfg)}")


def _result(s, index):
    if not 0 <= index < len(s.results):
        raise HTTPException(404, "that result is no longer available; run the query again")
    return s.results[index]


def _sorted(rows, sort, desc):
    if sort is None or not rows or not 0 <= sort < len(rows[0]):
        return rows

    def key(row):
        v = row[sort]
        try:
            return (0, float(v), "")
        except (TypeError, ValueError):
            return (1, 0.0, str(v))
    filled = sorted((r for r in rows if r[sort] is not None), key=key, reverse=desc)
    return filled + [r for r in rows if r[sort] is None]                 # NULLs last either way


@router.get("/sessions/{session_id}/results/{index}")
def result_page(session_id: uuid.UUID, index: int, offset: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000),
                sort: int | None = None, desc: bool = False, ctx: Ctx = Depends(current_ctx)):
    """One page of an already fetched result (sorting covers the fetched rows; nothing is run again)."""
    columns, rows = _result(_session(ctx, session_id), index)
    return {"columns": columns, "rows": _sorted(rows, sort, desc)[offset:offset + limit], "total": len(rows), "offset": offset}


@router.get("/sessions/{session_id}/results/{index}/export")
def export(session_id: uuid.UUID, index: int, format: str = Query(default="csv", pattern="^(csv|json)$"), sort: int | None = None, desc: bool = False,
           ctx: Ctx = Depends(current_ctx)):
    s = _session(ctx, session_id)
    columns, rows = _result(s, index)
    rows = _sorted(rows, sort, desc)
    names = [c["name"] for c in columns]
    if format == "json":
        keys, seen = [], {}
        for n in names:                                         # duplicate column names must not overwrite each other
            seen[n] = seen.get(n, 0) + 1
            keys.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
        text, mime = json.dumps([dict(zip(keys, r)) for r in rows], ensure_ascii=False, indent=1), "application/json"
    else:
        def safe(v):          # a text cell starting like a formula is not executed by a spreadsheet
            if isinstance(v, str) and v[:1] in "=+-@\t\r":
                try:
                    float(v)
                except ValueError:
                    return "'" + v
            return "" if v is None else v
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([safe(n) for n in names])
        w.writerows([[safe(v) for v in r] for r in rows])
        text, mime = buf.getvalue(), "text/csv"
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, "sql.export", "connection", uuid.UUID(s.connection_id), {"name": s.name, "rows": len(rows), "format": format})
    return Response(text, media_type=f"{mime}; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="result.{format}"'})


# ---------------------------------------------------------------- history and saved scripts (each user sees their own)
@router.get("/history")
def history(q: str = Query(default="", max_length=200), connection_id: uuid.UUID | None = None, status: str | None = Query(default=None, pattern="^(ok|error|cancelled)$"),
            limit: int = Query(default=100, ge=1, le=500), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "sql.execute")
    sql = "SELECT * FROM sql_history WHERE organization_id = %s AND user_id = %s"
    args = [ctx.org_id, ctx.user_id]
    if q:
        sql += " AND position(lower(%s) in lower(statement)) > 0"
        args.append(q)
    if connection_id:
        sql, args = sql + " AND connection_id = %s", args + [connection_id]
    if status:
        sql, args = sql + " AND status = %s", args + [status]
    with tenant_tx(ctx) as conn:
        return conn.execute(sql + " ORDER BY id DESC LIMIT %s", args + [limit]).fetchall()


class ScriptIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    content: str = Field(max_length=1_000_000)
    connection_id: uuid.UUID | None = None
    overwrite: bool = False


@router.get("/scripts")
def scripts(ctx: Ctx = Depends(current_ctx)):
    require(ctx, "sql.execute")
    with tenant_tx(ctx) as conn:
        return conn.execute("SELECT id, name, connection_id, content, updated_at FROM sql_scripts WHERE organization_id = %s AND owner_user_id = %s ORDER BY name",
                            (ctx.org_id, ctx.user_id)).fetchall()


@router.post("/scripts")
def save_script(body: ScriptIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "sql.execute")
    with tenant_tx(ctx) as conn:
        old = conn.execute("SELECT id FROM sql_scripts WHERE organization_id = %s AND owner_user_id = %s AND name = %s",
                           (ctx.org_id, ctx.user_id, body.name.strip())).fetchone()
        if old and not body.overwrite:
            raise HTTPException(409, "you already have a script with this name")
        content = sql_text.redact(body.content)
        row = conn.execute("INSERT INTO sql_scripts (organization_id, owner_user_id, name, connection_id, content) VALUES (%s,%s,%s,%s,%s) "
                           "ON CONFLICT (organization_id, owner_user_id, name) DO UPDATE SET content = EXCLUDED.content, connection_id = EXCLUDED.connection_id, updated_at = now() "
                           "RETURNING id, name, updated_at", (ctx.org_id, ctx.user_id, body.name.strip(), body.connection_id, content)).fetchone()
    return {**row, "redacted": content != body.content}


@router.delete("/scripts/{script_id}", status_code=204)
def delete_script(script_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "sql.execute")
    with tenant_tx(ctx) as conn:
        if not conn.execute("DELETE FROM sql_scripts WHERE id = %s AND organization_id = %s AND owner_user_id = %s RETURNING id",
                            (script_id, ctx.org_id, ctx.user_id)).fetchone():
            raise HTTPException(404, "script not found")
