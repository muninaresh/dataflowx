"""PostgreSQL connector. The driver (psycopg 3) is imported lazily so the engine still runs
without it for file-only mappings.  Connector contract: design document section 6.4."""
import json
import re
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")


def quote_ident(name):
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("invalid identifier")
    return '"' + name.replace('"', '""') + '"'


def parse_object(obj):
    """'schema.table' -> (schema, table). Both parts must be plain identifiers."""
    parts = str(obj or "").split(".")
    if len(parts) != 2 or not all(_IDENT.match(p) for p in parts):
        raise ValueError(f"object {obj!r} must look like schema.table (letters, digits, underscore)")
    return parts[0], parts[1]


def qualified(obj):
    s, t = parse_object(obj)
    return f"{quote_ident(s)}.{quote_ident(t)}"


def normalize(v):
    """Make driver values safe for the engine and JSON."""
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, (time, timedelta)):
        return str(v)
    return v


def json_safe(v):
    v = normalize(v)
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def short_error(exc):
    text = " ".join(str(exc).split())
    return (text[:300] + "...") if len(text) > 300 else text


def connect(cfg):
    import psycopg
    return psycopg.connect(
        host=cfg["host"], port=int(cfg.get("port", 5432)), dbname=cfg["database"], user=cfg["user"],
        password=cfg.get("password"), sslmode=cfg.get("sslmode", "prefer"), connect_timeout=10,
        application_name="dataflowx")


def connect_ro(cfg):
    conn = connect(cfg)
    conn.read_only = True  # defence in depth: reads can never modify data
    return conn


def _query(cfg, sql, params=None):
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def test(cfg):
    row = _query(cfg, "SELECT version(), current_user, current_database()")[0]
    return {"server_version": row[0].split(",")[0], "current_user": row[1], "database": row[2]}


def list_schemas(cfg):
    rows = _query(cfg, "SELECT schema_name FROM information_schema.schemata "
                       "WHERE schema_name NOT IN ('pg_catalog','information_schema') "
                       "AND schema_name NOT LIKE 'pg_toast%%' AND schema_name NOT LIKE 'pg_temp%%' ORDER BY schema_name")
    return [r[0] for r in rows]


def list_objects(cfg, schema):
    rows = _query(cfg, "SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = %s ORDER BY table_name", (schema,))
    return [{"name": r[0], "type": "view" if r[1] == "VIEW" else "table"} for r in rows]


def get_columns(cfg, schema, table):
    rows = _query(cfg, "SELECT column_name, data_type, is_nullable, numeric_precision, numeric_scale "
                       "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
                  (schema, table))
    return [{"name": r[0], "data_type": r[1], "nullable": r[2] == "YES", "precision": r[3], "scale": r[4]} for r in rows]


def get_unique_column_sets(cfg, schema, table):
    """Column lists covered by a unique index or primary key (partial indexes excluded), or None when it cannot be read.
    Used only for warnings: a failure here never blocks a mapping."""
    try:
        rows = _query(cfg, "SELECT array_agg(a.attname::text ORDER BY k.ord) FROM pg_index i "
                           "JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                           "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) "
                           "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
                           "WHERE n.nspname = %s AND c.relname = %s AND i.indisunique AND i.indpred IS NULL GROUP BY i.indexrelid",
                      (schema, table))
        return [list(r[0]) for r in rows if r and r[0]]
    except Exception:
        return None


def safe_db_message(exc):
    """A database error text without the row values: the server's 'detail' line (which quotes data) is left out."""
    diag = getattr(exc, "diag", None)
    primary = getattr(diag, "message_primary", None)
    constraint = getattr(diag, "constraint_name", None)
    if primary:
        return primary + (f" (constraint {constraint})" if constraint and constraint not in primary else "")
    return short_error(exc)


def describe(cfg, sql):
    """Column names a query would return (runs it with LIMIT 0 inside a read-only transaction)."""
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [d.name for d in cur.description]
    finally:
        conn.close()


_OID_TYPES = {16: "boolean", 20: "integer", 21: "integer", 23: "integer", 700: "float", 701: "float", 1700: "decimal",
              1082: "date", 1114: "timestamp", 1184: "timestamp"}


def describe_types(cfg, sql):
    """{column: datatype} a query would return, for the datatype checks only (the engine's own names; anything else is text)."""
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return {d.name: _OID_TYPES.get(d.type_code, "string") for d in cur.description}
    finally:
        conn.close()


def preview(cfg, schema, table, limit):
    sql = f"SELECT * FROM {quote_ident(schema)}.{quote_ident(table)} LIMIT {int(limit)}"
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            names = [d.name for d in cur.description]
            rows = [[json_safe(v) for v in r] for r in cur.fetchall()]
            return names, rows
    finally:
        conn.close()


# ---- M38: stored procedures (the work is in engine/sp_exec.py; these are the entry points the connection routes use like list_schemas) ----
def list_procedures(cfg, schema=None):
    from .. import sp_exec
    return sp_exec.list_procedures("postgres", cfg, schema)


def get_procedure(cfg, schema, name, signature=None):
    from .. import sp_exec
    return sp_exec.describe("postgres", cfg, schema, name, signature)


def probe_procedure(cfg, schema, name, routine_type, parameters, values, execution_mode="auto", timeout_seconds=30):
    """A test call (rolled back) to learn the result-set columns; see sp_exec.probe."""
    from .. import sp_exec, sp_meta
    params = []
    for p in parameters:
        q = sp_meta.normalize_param(p)
        problem = sp_meta.check_data_type("postgres", q.get("data_type"))
        if problem:
            raise ValueError(f"parameter {q.get('name')!r}: {problem}")
        params.append(q)
    typed = {}
    for q in params:
        if q["direction"] in ("in", "inout"):
            typed[q["name"]] = sp_meta.to_param_value((values or {}).get(q["name"]), sp_meta.engine_type("postgres", q["data_type"]), f"parameter {q['name']}")
    r = sp_exec.Routine(schema or sp_exec.default_schema("postgres", cfg), name, routine_type or "procedure", params, execution_mode or "auto")
    return sp_exec.probe("postgres", cfg, r, typed, timeout_seconds)

