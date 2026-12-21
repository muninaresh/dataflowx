"""MySQL / MariaDB connector. The driver (PyMySQL) is imported lazily so the engine still runs
without it for file-only mappings.  Same connector contract as postgres.py (design document 6.4):
test, list_schemas, list_objects, get_columns, describe, preview, plus connect / connect_ro.

MySQL vocabulary: a "schema" IS a database, so an object is written  database.table.

Things that differ from PostgreSQL and are handled here or in mysql_ops.py:
  * TRUNCATE is DDL and commits implicitly, so truncate_load uses DELETE FROM (stays in the transaction).
  * Upsert is INSERT ... ON DUPLICATE KEY UPDATE, which only works against a PRIMARY/UNIQUE index.
  * Only transactional engines (InnoDB) can be rolled back, so other engines are refused as targets.
  * The target session runs in STRICT mode so bad data is rejected instead of silently truncated.
"""
import json
import re
import ssl
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

DEFAULT_PORT = 3306
CONNECT_TIMEOUT = 10                      # seconds; a dead host fails fast instead of hanging the UI
SSL_MODES = ("disable", "require", "verify-ca", "verify-full")
SYSTEM_SCHEMAS = ("information_schema", "mysql", "performance_schema", "sys")
TRANSACTIONAL_ENGINES = ("INNODB", "NDBCLUSTER", "NDB", "XTRADB", "TOKUDB")

_IDENT = re.compile(r"^[A-Za-z0-9_$-]{1,64}$")
_HOST = re.compile(r"^[A-Za-z0-9._-]+$")


# ---------------------------------------------------------------- identifiers
def quote_ident(name):
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("invalid identifier")
    return "`" + name.replace("`", "``") + "`"


def parse_object(obj):
    """'database.table' -> (database, table). Both parts must be plain identifiers (letters, digits, _ $ -)."""
    parts = str(obj or "").split(".")
    if len(parts) != 2 or not all(_IDENT.match(p) for p in parts):
        raise ValueError(f"object {obj!r} must look like database.table (letters, digits, underscore)")
    return parts[0], parts[1]


def qualified(obj):
    s, t = parse_object(obj)
    return f"{quote_ident(s)}.{quote_ident(t)}"


# ---------------------------------------------------------------- configuration
def validate_config(cfg):
    """Every problem with a connection's settings, as readable messages (empty list = fine).
    The password is not checked here: it comes from a secret reference and may legitimately be empty."""
    msgs = []
    host = cfg.get("host")
    if not isinstance(host, str) or not host.strip():
        msgs.append("host is required")
    elif len(host) > 253 or not _HOST.match(host):
        msgs.append("host may only contain letters, digits, '.', '_' and '-'")
    port = cfg.get("port", DEFAULT_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        msgs.append("port must be a whole number between 1 and 65535")
    db = cfg.get("database")
    if not isinstance(db, str) or not db.strip():
        msgs.append("database name is required")
    elif len(db) > 64 or "\x00" in db:
        msgs.append("database name is too long (64 characters at most)")
    user = cfg.get("user")
    if not isinstance(user, str) or not user.strip():
        msgs.append("user is required")
    elif len(user) > 80:
        msgs.append("user is too long (80 characters at most)")
    mode = cfg.get("sslmode", "disable")
    if mode not in SSL_MODES:
        msgs.append(f"sslmode must be one of {SSL_MODES}")
    return msgs


# ---------------------------------------------------------------- values
def normalize(v):
    """Make driver values safe for the engine and JSON."""
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, (time, timedelta)):          # MySQL TIME comes back as timedelta
        return str(v)
    return v


def json_safe(v):
    v = normalize(v)
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def to_engine_type(data_type, column_type=None):
    """MySQL DATA_TYPE (+ COLUMN_TYPE, to spot tinyint(1)) -> the engine's datatype names.
    Kept in step with mysqlToEngineType in frontend/js/types.js (a shared test table checks both)."""
    t = str(data_type or "").lower()
    if not t:
        return None
    ct = str(column_type or "").lower()
    if t == "tinyint" and ct.startswith("tinyint(1)"):
        return "boolean"
    if t in ("tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year"):
        return "integer"
    if t in ("decimal", "numeric", "dec", "fixed"):
        return "decimal"
    if t in ("float", "double", "real", "double precision"):
        return "float"
    if t == "date":
        return "date"
    if t in ("datetime", "timestamp"):
        return "timestamp"
    return "string"      # char, varchar, *text, enum, set, json, time, bit, blobs, geometry ...


# ---------------------------------------------------------------- errors
ROW_ERRNOS = frozenset({1048, 1062, 1263, 1264, 1265, 1292, 1364, 1366, 1406, 1451, 1452, 1690, 3140, 3819})
_FRIENDLY = {
    1044: "access denied: this user has no privileges on the database",
    1045: "access denied: the username or password is incorrect (or this user may not connect from this host)",
    1049: "the database does not exist",
    1054: "unknown column",
    1064: "SQL syntax error",
    1142: "insufficient privileges for this operation on the table",
    1143: "insufficient privileges for this column",
    1146: "the table does not exist",
    1227: "insufficient privileges for this operation",
    2003: "cannot reach the MySQL server (server down, wrong port, or blocked by a firewall)",
    2005: "the host name could not be resolved",
    2006: "the connection to the server was lost",
    2013: "the connection to the server was lost during the operation",
}


def error_code(exc):
    a = getattr(exc, "args", ())
    return a[0] if a and isinstance(a[0], int) and not isinstance(a[0], bool) else None


def is_row_error(exc):
    """True for errors caused by one bad row (constraint, type, size): those can be rejected row by row.
    Anything else (connection lost, deadlock, permissions, syntax) is fatal for the run."""
    if error_code(exc) in ROW_ERRNOS:
        return True
    return type(exc).__name__ in ("IntegrityError", "DataError") or isinstance(exc, (TypeError, ValueError, OverflowError))


def safe_db_message(exc):
    """A row-level error text WITHOUT the data: MySQL quotes the offending value ("Duplicate entry '5' for key ..."),
    so the message is built from the error number only."""
    code = error_code(exc)
    names = {1048: "a NOT NULL column received NULL", 1062: "duplicate key value violates a unique index", 1263: "NULL or out-of-range value for a NOT NULL column",
             1264: "a value is out of range for its column", 1265: "a value was truncated", 1292: "a value has the wrong type or format for its column",
             1364: "a column without a default value received no value", 1366: "a value is not valid for its column", 1406: "a value is too long for its column",
             1451: "a foreign key prevents this change (the row is referenced)", 1452: "a foreign key requires a matching parent row",
             1690: "a numeric value is out of range", 3140: "a value is not valid JSON", 3819: "a check constraint is violated", 1205: "lock wait timeout"}
    if code in names:
        return f"{names[code]} [MySQL error {code}]"
    if code is None:
        return f"{type(exc).__name__}: the value cannot be stored in the column"
    return f"MySQL error {code}"


def redact(text, secret):
    return text.replace(secret, "*****") if secret else text


def short_error(exc, cfg=None):
    """One readable line. Passwords never appear: the configured secret is scrubbed from the text."""
    code = error_code(exc)
    text = " ".join(str(exc.args[1] if code is not None and len(exc.args) > 1 else exc).split())
    secret = (cfg or {}).get("password")
    text = redact(text, secret)
    if code is None:
        return (text[:300] + "...") if len(text) > 300 else text
    friendly = _FRIENDLY.get(code, "MySQL error")
    if code == 2003 and "timed out" in text.lower():
        friendly = f"the connection timed out after {CONNECT_TIMEOUT} seconds (host unreachable or filtered by a firewall)"
    if code == 2003 and cfg and cfg.get("host"):
        friendly += f" at {cfg['host']}:{cfg.get('port', DEFAULT_PORT)}"
    out = f"{friendly} [MySQL error {code}: {text}]"
    return (out[:300] + "...") if len(out) > 300 else out


class MySqlError(Exception):
    """A database failure with a readable, password-free message. Operators raise this for fatal errors so the run
    result never carries a raw driver message (which could echo connection details)."""


def fatal(exc, cfg=None):
    return exc if isinstance(exc, MySqlError) else MySqlError(short_error(exc, cfg))


def close_quietly(conn):
    """PyMySQL raises on a second close() and on closing a dead connection; cleanup must never hide the real error."""
    try:
        conn.close()
    except Exception:
        pass


def _driver():
    try:
        import pymysql
    except ImportError:
        raise RuntimeError("the MySQL driver is not installed on this server: pip install pymysql cryptography") from None
    return pymysql


# ---------------------------------------------------------------- connections
def _ssl_context(mode):
    if mode in (None, "disable"):
        return None
    ctx = ssl.create_default_context()
    if mode == "require":                 # encrypted, certificate not verified (same meaning as PostgreSQL 'require')
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    elif mode == "verify-ca":             # certificate must chain to a trusted CA; host name not compared
        ctx.check_hostname = False
    return ctx                            # verify-full: certificate and host name


def connect(cfg, strict=False, found_rows=False, read_timeout=None):
    """Open a connection. autocommit is OFF: callers commit or roll back explicitly.
    strict=True makes this session reject out-of-range / too-long / invalid values instead of silently changing them.
    read_timeout (seconds, M38): the connection gives up waiting for an answer after this long (a stored procedure that runs too long).
    found_rows=True makes UPDATE report the rows MATCHED instead of the rows CHANGED, so an update that writes the same
    values is not mistaken for "no matching row" (needed by the row-level operations)."""
    problems = validate_config(cfg)
    if problems:
        raise ValueError("; ".join(problems))
    pymysql = _driver()
    kwargs = dict(host=cfg["host"], port=int(cfg.get("port", DEFAULT_PORT)), user=cfg["user"],
                  password=cfg.get("password") or "", database=cfg["database"], charset="utf8mb4",
                  connect_timeout=CONNECT_TIMEOUT, autocommit=False, program_name="dataflowx")
    ctx = _ssl_context(cfg.get("sslmode", "disable"))
    if ctx is not None:
        kwargs["ssl"] = ctx
    if read_timeout:
        kwargs["read_timeout"] = read_timeout
    if found_rows:
        kwargs["client_flag"] = pymysql.constants.CLIENT.FOUND_ROWS
    conn = pymysql.connect(**kwargs)
    try:
        if strict:
            with conn.cursor() as cur:
                cur.execute("SET SESSION sql_mode = IF(@@SESSION.sql_mode = '', 'STRICT_ALL_TABLES', "
                            "CONCAT(@@SESSION.sql_mode, ',STRICT_ALL_TABLES'))")
    except Exception:
        close_quietly(conn)
        raise
    return conn


def connect_ro(cfg):
    conn = connect(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")   # defence in depth: reads can never modify data
    except Exception:
        close_quietly(conn)
        raise
    return conn


def stream_cursor(conn):
    """Unbuffered cursor: rows are pulled from the server batch by batch instead of loaded into memory."""
    _driver()
    import pymysql.cursors
    return conn.cursor(pymysql.cursors.SSCursor)


def _s(v):
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else v


def _query(cfg, sql, params=None):
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        close_quietly(conn)


# ---------------------------------------------------------------- the connector contract
def test(cfg):
    """A real round trip: connects, authenticates and runs a statement, so a success means the connection is usable."""
    row = _query(cfg, "SELECT VERSION(), CURRENT_USER(), DATABASE()")[0]
    return {"server_version": _s(row[0]), "current_user": _s(row[1]), "database": _s(row[2])}


def list_schemas(cfg):
    marks = ", ".join(["%s"] * len(SYSTEM_SCHEMAS))
    rows = _query(cfg, f"SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME NOT IN ({marks}) ORDER BY SCHEMA_NAME",
                  SYSTEM_SCHEMAS)
    return [_s(r[0]) for r in rows]


def list_objects(cfg, schema):
    rows = _query(cfg, "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s ORDER BY TABLE_NAME", (schema,))
    return [{"name": _s(r[0]), "type": "view" if "VIEW" in str(_s(r[1])).upper() else "table"} for r in rows]


_COLUMNS_SQL = ("SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, IS_NULLABLE, NUMERIC_PRECISION, NUMERIC_SCALE, "
                "CHARACTER_MAXIMUM_LENGTH, COLUMN_DEFAULT, EXTRA FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION")


def _column(r):
    dt, ct = _s(r[1]), _s(r[2])
    return {"name": _s(r[0]), "data_type": dt, "column_type": ct, "nullable": _s(r[3]) == "YES",
            "precision": r[4], "scale": r[5], "max_length": r[6], "default": _s(r[7]), "extra": _s(r[8]) or "",
            "engine_type": to_engine_type(dt, ct)}


def get_columns(cfg, schema, table):
    return [_column(r) for r in _query(cfg, _COLUMNS_SQL, (schema, table))]


def inspect_target(cfg, schema, table):
    """Everything the target needs to validate a mapping, over ONE connection:
    columns, storage engine / kind, and the unique indexes (name -> ordered column list)."""
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(_COLUMNS_SQL, (schema, table))
            columns = [_column(r) for r in cur.fetchall()]
            cur.execute("SELECT ENGINE, TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s", (schema, table))
            row = cur.fetchone()
            engine, kind = (_s(row[0]), _s(row[1])) if row else (None, None)
            cur.execute("SELECT INDEX_NAME, COLUMN_NAME FROM information_schema.STATISTICS "
                        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND NON_UNIQUE = 0 ORDER BY INDEX_NAME, SEQ_IN_INDEX", (schema, table))
            unique = {}
            for name, col in cur.fetchall():
                unique.setdefault(_s(name), []).append(_s(col))
            return {"columns": columns, "engine": engine, "kind": kind, "unique_keys": unique}
    finally:
        close_quietly(conn)


def describe(cfg, sql):
    """Column names a query would return (callers add LIMIT 0; runs inside a read-only transaction)."""
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [d[0] for d in cur.description]      # PyMySQL descriptions are plain tuples
    finally:
        close_quietly(conn)


def preview(cfg, schema, table, limit):
    sql = f"SELECT * FROM {quote_ident(schema)}.{quote_ident(table)} LIMIT {int(limit)}"
    conn = connect_ro(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            names = [d[0] for d in cur.description]
            rows = [[json_safe(v) for v in r] for r in cur.fetchall()]
            return names, rows
    finally:
        close_quietly(conn)


# ---- M38: stored procedures (the work is in engine/sp_exec.py; these are the entry points the connection routes use like list_schemas) ----
def list_procedures(cfg, schema=None):
    from .. import sp_exec
    return sp_exec.list_procedures("mysql", cfg, schema)


def get_procedure(cfg, schema, name, signature=None):
    from .. import sp_exec
    return sp_exec.describe("mysql", cfg, schema, name, signature)


def probe_procedure(cfg, schema, name, routine_type, parameters, values, execution_mode="auto", timeout_seconds=30):
    """A test call (rolled back) to learn the result-set columns; see sp_exec.probe."""
    from .. import sp_exec, sp_meta
    params = []
    for p in parameters:
        q = sp_meta.normalize_param(p)
        problem = sp_meta.check_data_type("mysql", q.get("data_type"))
        if problem:
            raise ValueError(f"parameter {q.get('name')!r}: {problem}")
        params.append(q)
    typed = {}
    for q in params:
        if q["direction"] in ("in", "inout"):
            typed[q["name"]] = sp_meta.to_param_value((values or {}).get(q["name"]), sp_meta.engine_type("mysql", q["data_type"]), f"parameter {q['name']}")
    r = sp_exec.Routine(schema or sp_exec.default_schema("mysql", cfg), name, routine_type or "procedure", params, execution_mode or "auto")
    return sp_exec.probe("mysql", cfg, r, typed, timeout_seconds)

