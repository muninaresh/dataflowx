"""SQL execution core of the SQL Transformation (M31).

One layer serves every execution strategy, so the checks, the parameter binding and the error handling are the same everywhere:

  * `managed`   DataFlowX-managed SQL: the SQL runs in an in-process SQLite engine (Python standard library, no extra
                dependency). The incoming rows are loaded into a table and the SQL is written against it. Dialect: SQLite.
  * `database`  Database-side SQL: the SQL runs on the selected database connection (PostgreSQL, MySQL). The database does the
                work. The incoming rows are either staged in a session-private TEMPORARY table (input handling `staged`) or not
                made available at all (`none`, an explicit choice that the designer and the validation both report).

What is checked before anything runs (SqlValidationError): the text is one read-only statement, nothing in it can change data,
every `:name` placeholder has a typed value. What the database or engine reports while the SQL runs is a SqlExecutionError with a
category (connection, permission, object, syntax, timeout, execution) and a message that never contains the password.

Nothing in this module talks to the mapping, the runner or the web layer: it takes plain settings and rows and gives plain rows.
Values are NEVER put into the SQL text: they travel as bound parameters (`?` for SQLite, `%s` for PostgreSQL / MySQL).
"""
import re
import sqlite3
import time
from datetime import date, datetime
from decimal import Decimal

from . import sql_check
from .connectors import mysql as my
from .connectors import postgres as pg

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_PARAM_START = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
STAGE_BATCH = 1000
MAX_TIMEOUT_S, DEFAULT_TIMEOUT_S = 3600, 60
CATEGORIES = ("connection", "permission", "object", "syntax", "timeout", "execution")


class SqlValidationError(Exception):
    """The SQL, its parameters or its settings are not acceptable. Found WITHOUT running anything. Carries every message."""

    def __init__(self, messages):
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("; ".join(self.messages))


class SqlExecutionError(Exception):
    """The database (or the managed engine) failed while the SQL was checked against it or ran. `category` says what kind of failure."""

    def __init__(self, category, message):
        self.category, self.message = category, message
        super().__init__(message)


# ------------------------------------------------------------------------------------------------ the dialects
# key -> facts. `scan` is the quoting/comment rule set of engine/sql_check.py. `marker` is the driver's placeholder.
DIALECTS = {
    "sqlite": {"label": "SQLite SQL (DataFlowX-managed engine)", "scan": "postgres", "marker": "?", "managed": True},
    "postgres": {"label": "PostgreSQL", "scan": "postgres", "marker": "%s", "managed": False},
    "mysql": {"label": "MySQL", "scan": "mysql", "marker": "%s", "managed": False},
}
# Words that start or hide a statement that changes data or the session. Refused anywhere in the code part of the text (not inside
# quotes or comments); a word directly followed by "(" is a function call (REPLACE(...), INSERT(...) in MySQL) and is fine.
FORBIDDEN_WORDS = frozenset({"INSERT", "UPDATE", "DELETE", "MERGE", "REPLACE", "UPSERT", "TRUNCATE", "DROP", "ALTER", "CREATE", "GRANT", "REVOKE",
                             "CALL", "EXEC", "EXECUTE", "COPY", "VACUUM", "ATTACH", "DETACH", "PRAGMA", "INTO"})


def dialect_info(key):
    return DIALECTS.get(key)


def dialect_for_connection(conn_type):
    """The SQL dialect of a connection type, or None when the type has no SQL support (a file connection)."""
    return conn_type if conn_type in DATABASE_SESSIONS else None


# ------------------------------------------------------------------------------------------------ reading the text
def _code_words(sql, scan):
    """[(WORD, start, followed by '(')]: the identifier-like words of the CODE part of the text (quotes and comments are skipped)."""
    spans, cur, last = [], None, -2
    for i, c in list(sql_check._scan(sql, scan)) + [(len(sql) + 5, " ")]:
        if c.isalnum() or c in "_$":
            if cur is not None and i == last + 1:
                cur[1] = i + 1
            else:
                if cur is not None:
                    spans.append(tuple(cur))
                cur = [i, i + 1]
            last = i
        else:
            if cur is not None:
                spans.append(tuple(cur))
                cur = None
            last = i
    return [(sql[s:e].upper(), s, sql[e:].lstrip().startswith("(")) for s, e in spans]


def statement_kind(sql, scan="postgres"):
    """SELECT, WITH, VALUES or TABLE: the first word of the statement (comments skipped); '' when there is none."""
    words = _code_words(sql, scan)
    return words[0][0] if words else ""


def check_statement(sql, dialect):
    """The statement without its trailing semicolon. Raises SqlValidationError (one message per problem) unless it is ONE read-only statement:
    SELECT / WITH / VALUES / TABLE, with no word that writes data or changes the schema, and no locking clause. (The database session is
    read-only as well: this check is the early, readable message; that is the enforcement.)"""
    scan = DIALECTS[dialect]["scan"]
    try:
        text = sql_check.check_select(sql, scan)
    except ValueError as exc:
        raise SqlValidationError(str(exc))
    problems, words = [], _code_words(text, scan)
    for n, (word, _, is_call) in enumerate(words):
        nxt = words[n + 1][0] if n + 1 < len(words) else ""
        if (word == "FOR" and nxt in ("UPDATE", "SHARE", "NO", "KEY")) or (word == "LOCK" and nxt == "IN"):
            problems.append("a locking clause (FOR UPDATE / FOR SHARE / LOCK IN SHARE MODE) is not allowed: the SQL runs read-only")
        elif word in FORBIDDEN_WORDS and not is_call and not (n and words[n - 1][0] == "FOR"):
            problems.append(f"the word {word} is not allowed: a SQL Transformation only reads data (it cannot change tables or the schema)")
    if problems:
        raise SqlValidationError(list(dict.fromkeys(problems)))
    return text


def references_table(sql, name, dialect):
    """True when the SQL mentions `name` (case-insensitive) as a table or column name, quoted or not: used to warn that incoming rows are never read."""
    from .lineage import sql_deps
    want = str(name).upper()
    try:
        return any(t.kind == "id" and t.val.upper() == want for t in sql_deps.tokenize(sql))
    except sql_deps.SqlParseError:
        return any(w == want for w, _, _ in _code_words(sql, DIALECTS[dialect]["scan"]))


def find_placeholders(sql, dialect):
    """[(start, end, name)] of every `:name` placeholder in the code part of the text. `::` (a PostgreSQL cast), `:=`, a colon followed by a
    digit or a space, and anything inside quotes or comments are not placeholders."""
    scan, out, skip = DIALECTS[dialect]["scan"], [], -1
    for i, c in sql_check._scan(sql, scan):
        if i <= skip or c != ":":
            continue
        if i + 1 < len(sql) and sql[i + 1] == ":":
            skip = i + 1
            continue
        m = _PARAM_START.match(sql, i + 1)
        if m and not (i > 0 and sql[i - 1] == ":"):
            out.append((i, m.end(), m.group(0)))
    return out


def placeholder_names(sql, dialect):
    return list(dict.fromkeys(n for _, _, n in find_placeholders(sql, dialect)))


def bind(sql, values, dialect):
    """(statement text with driver placeholders, [argument per placeholder, in order]). `values` is {name: python value}. Raises
    SqlValidationError for a placeholder without a value. The values go to the driver as arguments and are never part of the text."""
    marker, spots = DIALECTS[dialect]["marker"], find_placeholders(sql, dialect)
    missing = [n for n in dict.fromkeys(n for _, _, n in spots) if n not in values]
    if missing:
        raise SqlValidationError([f"the SQL uses :{n} but no parameter {n} is declared" for n in missing])
    if not spots:
        return sql, None                       # no arguments at all: the driver then leaves a literal % in the text alone
    parts, pos = [], 0
    for start, end, _ in spots:
        parts.append(sql[pos:start])
        pos = end
    parts.append(sql[pos:])
    if marker == "%s":
        parts = [p.replace("%", "%%") for p in parts]     # with arguments a driver reads every % as a marker
    out = parts[0]
    for (_, _, name), tail in zip(spots, parts[1:]):
        out += marker + tail
    return out, [adapt(values[n], dialect) for _, _, n in spots]


# ------------------------------------------------------------------------------------------------ values
def adapt(value, dialect):
    """A python value as the driver of `dialect` accepts it as an argument."""
    if dialect != "sqlite":
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _text(value):
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    return str(value)


def stage_value(value, ctype, dialect):
    """One incoming value as it is stored in the staging table: by the column's datatype; an unknown datatype is stored as text."""
    if value is None:
        return None
    sqlite = dialect == "sqlite"
    if ctype == "integer":
        return int(value)
    if ctype == "float":
        return float(value)
    if ctype == "decimal":
        return float(value) if sqlite else (value if isinstance(value, Decimal) else Decimal(str(value)))
    if ctype == "boolean":
        return int(bool(value)) if sqlite else bool(value)
    if ctype == "date":
        return (value.isoformat() if isinstance(value, date) and not isinstance(value, datetime) else _text(value)) if sqlite else value
    if ctype == "timestamp":
        return _text(value) if sqlite else value
    return _text(value)


def result_value(value, ctype):
    """A value coming out of the managed (SQLite) engine as the engine's datatype `ctype` says; unknown or unconvertible values stay as they are."""
    if value is None or not ctype:
        return value
    try:
        if ctype == "date" and isinstance(value, str):
            return date.fromisoformat(value[:10])
        if ctype == "timestamp" and isinstance(value, str):
            return datetime.fromisoformat(value)
        if ctype == "boolean" and isinstance(value, (int, float)):
            return bool(value)
        if ctype == "decimal" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return Decimal(repr(value))
        if ctype == "integer" and isinstance(value, float) and value == int(value):
            return int(value)
        if ctype == "float" and isinstance(value, int) and not isinstance(value, bool):
            return float(value)
        if ctype == "string" and not isinstance(value, str):
            return _text(value)
    except (ValueError, OverflowError, ArithmeticError):
        return value
    return value


def detect_type(value):
    """The engine datatype of one python value (None for NULL)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, Decimal):
        return "decimal"
    if isinstance(value, float):
        return "float"
    if isinstance(value, datetime):
        return "timestamp"
    if isinstance(value, date):
        return "date"
    return "string"


# ------------------------------------------------------------------------------------------------ errors
def _redact(text, cfg):
    secret = (cfg or {}).get("password")
    text = " ".join(str(text).split())
    if secret:
        text = text.replace(str(secret), "*****")
    return (text[:400] + "...") if len(text) > 400 else text


_PG_STATES = (("08", "connection"), ("28", "connection"), ("3D", "connection"), ("57014", "timeout"), ("57P", "connection"), ("42501", "permission"),
              ("42P01", "object"), ("42703", "object"), ("42883", "object"), ("3F", "object"), ("42", "syntax"), ("22", "execution"), ("25006", "permission"))
_MY_CODES = {1045: "connection", 2002: "connection", 2003: "connection", 2005: "connection", 2006: "connection", 2013: "connection", 1049: "connection",
             1044: "permission", 1142: "permission", 1143: "permission", 1227: "permission", 1290: "permission", 1792: "permission", 1064: "syntax", 1054: "object", 1146: "object",
             1305: "object", 1109: "object", 1051: "object", 3024: "timeout", 1317: "timeout", 1969: "timeout", 1205: "timeout", 1052: "syntax", 1060: "syntax", 1066: "syntax"}


def classify(exc, dialect, cfg=None):
    """A SqlExecutionError for whatever a driver raised. The message never contains the password and (PostgreSQL) never the row values."""
    if isinstance(exc, SqlExecutionError):
        return exc
    if dialect == "sqlite":
        text = " ".join(str(exc).split())
        low = text.lower()
        cat = ("timeout" if "interrupted" in low else "object" if "no such" in low else "permission" if ("not authorized" in low or "readonly" in low or "read-only" in low)
               else "syntax" if ("syntax error" in low or "incomplete input" in low or "unrecognized token" in low or "ambiguous" in low or "misuse" in low) else "execution")
        if cat == "timeout":
            text = "the query ran longer than the time limit and was stopped"
        elif cat == "permission":
            text = "the managed engine refused this statement (only reading is allowed)"
        return SqlExecutionError(cat, text)
    if dialect == "postgres":
        state = str(getattr(exc, "sqlstate", None) or "")
        cat = next((c for p, c in _PG_STATES if state.startswith(p)), "connection" if type(exc).__name__ in ("OperationalError", "InterfaceError") else "execution")
        return SqlExecutionError(cat, _redact(pg.safe_db_message(exc), cfg))
    if dialect == "mysql":
        code = my.error_code(exc)
        cat = _MY_CODES.get(code, "connection" if type(exc).__name__ in ("OperationalError", "InterfaceError") and code is None else "execution")
        return SqlExecutionError(cat, _redact(my.short_error(exc, cfg), cfg))
    return SqlExecutionError("execution", _redact(f"{type(exc).__name__}: {exc}", cfg))


# ------------------------------------------------------------------------------------------------ datatypes of the columns
_ENGINE_TO_DDL = {
    "sqlite": {"integer": "INTEGER", "decimal": "NUMERIC", "float": "REAL", "boolean": "INTEGER", "date": "TEXT", "timestamp": "TEXT", "string": "TEXT"},
    "postgres": {"integer": "BIGINT", "decimal": "NUMERIC", "float": "DOUBLE PRECISION", "boolean": "BOOLEAN", "date": "DATE", "timestamp": "TIMESTAMP", "string": "TEXT"},
    "mysql": {"integer": "BIGINT", "decimal": "DECIMAL(38,10)", "float": "DOUBLE", "boolean": "TINYINT(1)", "date": "DATE", "timestamp": "DATETIME(6)", "string": "LONGTEXT"},
}
_PG_TYPES = {16: "boolean", 20: "integer", 21: "integer", 23: "integer", 700: "float", 701: "float", 1700: "decimal", 1082: "date", 1114: "timestamp", 1184: "timestamp"}
_MY_TYPES = {0: "decimal", 246: "decimal", 1: "integer", 2: "integer", 3: "integer", 8: "integer", 9: "integer", 13: "integer", 4: "float", 5: "float",
             7: "timestamp", 12: "timestamp", 10: "date", 14: "date"}


def _quote(dialect, name):
    try:
        return my.quote_ident(name) if dialect == "mysql" else pg.quote_ident(name)      # backticks for MySQL, double quotes for PostgreSQL and SQLite
    except ValueError:
        raise SqlValidationError(f"{name!r} cannot be used as a column or table name in the staging table")


# ------------------------------------------------------------------------------------------------ sessions
class Session:
    """One connection that stages the incoming rows (optionally), then runs ONE read-only statement. Not thread-safe; close() always."""
    dialect = ""

    def __init__(self, cfg=None, timeout_s=DEFAULT_TIMEOUT_S):
        self.cfg, self.timeout_s, self.sealed = cfg or {}, timeout_s, False
        self.conn = None
        self.deadline = None

    # -- steps every session has (the subclasses fill in the driver specifics)
    def open(self):
        raise NotImplementedError

    def seal(self):
        """From now on the session can only read: called after the staging table is filled and before the user's SQL runs."""
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def _create(self, table, columns):
        raise NotImplementedError

    def _insert(self, table, names, data):
        raise NotImplementedError

    def _describe(self, wrapped, args):
        raise NotImplementedError

    def _fetch(self, text, args, batch_size):
        raise NotImplementedError

    # -- shared logic
    def stage_table(self, table, columns):
        """Create the staging table. columns: [(name, engine datatype or None)]."""
        if not IDENT.match(str(table)):
            raise SqlValidationError(f"the input table name {table!r} must be letters, digits and underscore, starting with a letter or underscore")
        try:
            self._create(table, columns)
        except Exception as exc:
            raise self._wrap(exc)
        self.table, self.columns = table, list(columns)

    def stage_rows(self, rows):
        names = [c[0] for c in self.columns]
        kinds = [c[1] for c in self.columns]
        try:
            for i in range(0, len(rows), STAGE_BATCH):
                data = [[stage_value(r.get(n), t, self.dialect) for n, t in zip(names, kinds)] for r in rows[i:i + STAGE_BATCH]]
                self._insert(self.table, names, data)
        except SqlValidationError:
            raise
        except Exception as exc:
            raise self._wrap(exc)

    def describe(self, text, args):
        """[{name, type, precision, scale, nullable}] the statement returns (nothing is fetched: it runs inside a sub-select with LIMIT 0)."""
        wrapped = f"SELECT * FROM ({text}) AS _dfx_q LIMIT 0"
        try:
            return self._describe(wrapped, args)
        except Exception as exc:
            raise self._wrap(exc)

    def run(self, text, args, batch_size, limit=None):
        """Yields (names, list of row tuples) batch by batch. With `limit`, at most limit+1 rows are read (the extra one tells the caller the result was cut)."""
        try:
            yield from self._fetch(text, args, batch_size if limit is None else min(batch_size, limit + 1), limit)
        except SqlValidationError:
            raise
        except Exception as exc:
            raise self._wrap(exc)

    def _wrap(self, exc):
        return classify(exc, self.dialect, self.cfg)


class SqliteSession(Session):
    """The DataFlowX-managed engine: an in-memory SQLite database that lives only as long as the session."""
    dialect = "sqlite"
    _ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

    def open(self):
        self.conn = sqlite3.connect(":memory:", check_same_thread=True)
        self.conn.execute("PRAGMA trusted_schema = OFF")

    def _authorize(self, action, arg1, arg2, db, source):
        if action == sqlite3.SQLITE_FUNCTION and str(arg2 or arg1).lower() in ("load_extension", "readfile", "writefile", "edit"):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in self._ALLOWED else sqlite3.SQLITE_DENY

    def seal(self):
        self.conn.execute("PRAGMA query_only = ON")
        self.conn.set_authorizer(self._authorize)
        self.sealed = True

    def _arm(self):
        self.deadline = time.monotonic() + self.timeout_s
        self.conn.set_progress_handler(lambda: 1 if time.monotonic() > self.deadline else 0, 5000)

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None

    def _create(self, table, columns):
        cols = ", ".join(f"{_quote('sqlite', n)} {_ENGINE_TO_DDL['sqlite'].get(t, 'TEXT')}" for n, t in columns)
        self.conn.execute(f"CREATE TABLE {_quote('sqlite', table)} ({cols})")

    def _insert(self, table, names, data):
        cols = ", ".join(_quote("sqlite", n) for n in names)
        self.conn.executemany(f"INSERT INTO {_quote('sqlite', table)} ({cols}) VALUES ({', '.join('?' * len(names))})", data)

    def describe(self, text, args):
        """SQLite renames duplicate column names of a sub-select, so the statement itself is prepared (nothing is fetched) to see its true names."""
        try:
            self._arm()
            cur = self.conn.execute(text, args or [])
            names = [d[0] for d in cur.description]
            cur.close()
            return [{"name": n, "type": None, "precision": None, "scale": None, "nullable": None} for n in names]
        except Exception as exc:
            raise self._wrap(exc)

    def _fetch(self, text, args, batch_size, limit):
        self._arm()
        cur = self.conn.execute(text, args or [])
        names, got = [d[0] for d in cur.description], 0
        while True:
            rows = cur.fetchmany(batch_size)
            if not rows:
                return
            yield names, rows
            got += len(rows)
            if limit is not None and got > limit:
                return


class PostgresSession(Session):
    dialect = "postgres"

    def open(self):
        self.conn = pg.connect(self.cfg)
        with self.conn.cursor() as cur:       # applies to this transaction only (the session never commits)
            cur.execute("SELECT set_config('statement_timeout', %s, true)", (str(int(self.timeout_s * 1000)),))

    def seal(self):
        with self.conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
        self.sealed = True

    def close(self):
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.rollback()                # nothing was committed: the temporary table goes away with the transaction
            finally:
                conn.close()

    # PostgreSQL folds an unquoted name to lower case, so the staging table is created under the lower-cased name: `FROM INPUT` and `FROM input` both find it.
    # (Column names are kept exactly as they arrive: a column called CUSTOMER_ID has to be written "CUSTOMER_ID" in PostgreSQL SQL.)
    def _create(self, table, columns):
        cols = ", ".join(f"{_quote('postgres', n)} {_ENGINE_TO_DDL['postgres'].get(t, 'TEXT')}" for n, t in columns)
        with self.conn.cursor() as cur:
            cur.execute(f"CREATE TEMPORARY TABLE {_quote('postgres', table.lower())} ({cols}) ON COMMIT DROP")

    def _insert(self, table, names, data):
        cols = ", ".join(_quote("postgres", n) for n in names)
        with self.conn.cursor() as cur:
            cur.executemany(f"INSERT INTO {_quote('postgres', table.lower())} ({cols}) VALUES ({', '.join(['%s'] * len(names))})", data)

    def _meta(self, d):
        t = _PG_TYPES.get(d.type_code)
        return {"name": d.name, "type": t or "string", "precision": getattr(d, "precision", None) if t == "decimal" else None,
                "scale": getattr(d, "scale", None) if t == "decimal" else None, "nullable": None}

    def _describe(self, wrapped, args):
        with self.conn.cursor() as cur:
            cur.execute(wrapped, args)
            return [self._meta(d) for d in cur.description]

    def _fetch(self, text, args, batch_size, limit):
        got = 0
        with self.conn.cursor(name="dfx_sql") as cur:          # server-side cursor: rows are pulled batch by batch
            cur.execute(text, args)
            names = None
            while True:
                rows = cur.fetchmany(batch_size)
                if not rows:
                    return
                names = names or [d.name for d in cur.description]
                yield names, [tuple(pg.normalize(v) for v in r) for r in rows]
                got += len(rows)
                if limit is not None and got > limit:
                    return


class MySqlSession(Session):
    dialect = "mysql"

    def open(self):
        self.conn = my.connect(self.cfg)

    def seal(self):
        with self.conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute(f"SET SESSION MAX_EXECUTION_TIME = {int(self.timeout_s * 1000)}")
        self.sealed = True

    def close(self):
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
            my.close_quietly(conn)

    def _create(self, table, columns):
        cols = ", ".join(f"{_quote('mysql', n)} {_ENGINE_TO_DDL['mysql'].get(t, 'LONGTEXT')}" for n, t in columns)
        with self.conn.cursor() as cur:
            cur.execute(f"CREATE TEMPORARY TABLE {_quote('mysql', table)} ({cols})")

    def _insert(self, table, names, data):
        cols = ", ".join(_quote("mysql", n) for n in names)
        with self.conn.cursor() as cur:
            cur.executemany(f"INSERT INTO {_quote('mysql', table)} ({cols}) VALUES ({', '.join(['%s'] * len(names))})", data)

    def _describe(self, wrapped, args):
        with self.conn.cursor() as cur:
            cur.execute(wrapped, args)
            out = []
            for d in cur.description:                 # (name, type_code, display_size, internal_size, precision, scale, null_ok)
                t = _MY_TYPES.get(d[1])
                out.append({"name": d[0], "type": t or "string", "precision": d[4] if t == "decimal" else None, "scale": d[5] if t == "decimal" else None,
                            "nullable": None if d[6] is None else bool(d[6])})
            return out

    def _fetch(self, text, args, batch_size, limit):
        got = 0
        with my.stream_cursor(self.conn) as cur:
            cur.execute(text, args)
            names = [d[0] for d in cur.description]
            while True:
                rows = cur.fetchmany(batch_size)
                if not rows:
                    return
                yield names, [tuple(my.normalize(v) for v in r) for r in rows]
                got += len(rows)
                if limit is not None and got > limit:
                    return


# connection type -> session class: a new database connector is one entry here (plus its dialect in DIALECTS)
DATABASE_SESSIONS = {"postgres": PostgresSession, "mysql": MySqlSession}
MANAGED = "sqlite"


def make_session(dialect, cfg=None, timeout_s=DEFAULT_TIMEOUT_S):
    cls = SqliteSession if dialect == MANAGED else DATABASE_SESSIONS.get(dialect)
    if cls is None:
        raise SqlValidationError(f"the SQL dialect {dialect!r} is not supported (supported: {', '.join(sorted(DATABASE_SESSIONS))} on a connection, and the managed SQLite engine)")
    return cls(cfg, timeout_s)
