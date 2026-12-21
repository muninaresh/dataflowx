"""Stored Procedure transformation (M38): the parts that need no database and no mapping: the vocabulary, datatype rules, value conversion,
identifier checks and the redaction of logged values. Shared by the operator (ops_storedproc.py) and the database adapters (sp_exec.py).

Vocabulary of one parameter row (`config.parameters[i]`):
  name           the database's parameter name (PostgreSQL: unnamed ones are called arg1, arg2 ...)
  direction      in | out | inout | return          (return = the value a function returns)
  data_type      the database's own type name, e.g. integer, numeric, character varying, varchar, decimal, datetime
  precision, scale, nullable   informational for the designer; `nullable` false makes a missing value an error before the database is asked
  source         where an IN / INOUT value comes from: field (an incoming field) | expression (DataFlowX expression) | constant
  value          the field name, the expression text or the constant text (typed with data_type)
  default_value  used when the mapped value is NULL (also for an unmapped parameter): text, typed with data_type
  output_field   name of the column that carries an OUT / INOUT / RETURN value downstream
  sensitive      true: the value is never written to a log, whatever the logging level
"""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

DIALECTS = {"postgres": "PostgreSQL", "mysql": "MySQL / MariaDB"}
DIRECTIONS = ("in", "out", "inout", "return")
SOURCES = ("field", "expression", "constant")
TX_MODES = ("commit_each_call", "commit_at_end", "rollback_at_end", "autocommit")
ON_ERROR = ("fail", "reject")
PARAM_LOGGING = ("off", "metadata", "values")
EXEC_MODES = ("auto", "call", "select")
BINDING_MODES = ("position", "name")
META_CHECKS = ("fail", "warn", "off")
PREVIEW_EXEC = ("rollback", "skip")
RESULT_HANDLING = ("off", "rows")
EMPTY_RESULT = ("keep", "drop")
ROUTINE_TYPES = ("procedure", "function")
MAX_TIMEOUT_S, DEFAULT_TIMEOUT_S = 3600, 60
MAX_RETRIES, MAX_RETRY_DELAY_S = 5, 60
MAX_PARAMS = 100
MAX_RESULT_COLUMNS = 200

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")
FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
# a database type spelled the way catalogs do: words, optional (p) or (p,s), optional [] ; nothing else can reach a statement (see pg_cast)
_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?: [A-Za-z][A-Za-z0-9_]*){0,3}(?:\(\d{1,3}(?:,\s?\d{1,3})?\))?(?: [A-Za-z]+(?: [A-Za-z]+)*)?(?:\[\])?$")
_SENSITIVE_NAME = re.compile(r"pass|pwd|secret|token|credential|api[_-]?key|private|ssn|card|cvv|pin$", re.I)
MAX_LOG_VALUE = 40


class SpExecutionError(Exception):
    """The database failed while the procedure's metadata was read or the procedure ran. `category` says what kind of failure:
    connection | permission | object | parameter | timeout | deadlock | execution | result."""

    def __init__(self, category, message):
        self.category, self.message = category, message
        super().__init__(message)


class SpParameterError(Exception):
    """A value for one call cannot be made: missing, or not convertible. The record is rejected (or the run stops, as on_error says)."""


def engine_type(dialect, data_type):
    """The engine datatype (string, integer, decimal, float, boolean, date, timestamp) of a database parameter / column type."""
    t = re.sub(r"\(.*?\)", "", str(data_type or "")).strip().lower()
    t = re.sub(r"\s+unsigned$|\s+zerofill$", "", t)
    if not t:
        return "string"
    if dialect == "mysql":
        if t == "tinyint" and str(data_type).lower().replace(" ", "").startswith("tinyint(1)"):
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
        return "string"
    if t in ("smallint", "integer", "bigint", "int", "int2", "int4", "int8", "smallserial", "serial", "bigserial", "oid"):
        return "integer"
    if t in ("numeric", "decimal", "money"):
        return "decimal"
    if t in ("real", "double precision", "float", "float4", "float8"):
        return "float"
    if t in ("boolean", "bool"):
        return "boolean"
    if t == "date":
        return "date"
    if t.startswith("timestamp"):
        return "timestamp"
    return "string"


def check_data_type(dialect, data_type):
    """None when the type name is acceptable, else a message. PostgreSQL parameters are cast to this text (`%s::numeric(12,2)`), so only a
    plain catalog-style type name may pass: it is the one place a name from the mapping becomes part of the statement text."""
    if not isinstance(data_type, str) or not data_type.strip():
        return "needs a data type"
    t = data_type.strip()
    if len(t) > 64 or not _TYPE.match(t):
        return f"data type {data_type!r} is not a plain type name (letters, digits, underscore, spaces; optional (precision, scale))"
    return None


def pg_cast(data_type):
    t = str(data_type).strip()
    if check_data_type("postgres", t):
        raise ValueError(f"unsafe data type {data_type!r}")
    return t


def is_sensitive(param):
    return bool(param.get("sensitive")) or bool(_SENSITIVE_NAME.search(str(param.get("name") or "")))


def loggable(param, value):
    """The text for a diagnostics line: NULL / a length marker / a short value. Sensitive parameters are never shown, whatever the level."""
    if value is None:
        return "NULL"
    if is_sensitive(param):
        return "***"
    text = str(value).replace("\n", " ")
    return text if len(text) <= MAX_LOG_VALUE else text[:MAX_LOG_VALUE] + f"... ({len(text)} characters)"


def to_param_value(value, typ, name="parameter"):
    """A value (from an incoming field, an expression, a constant or a default) as the Python value that is bound. None stays None; empty text is
    NULL for every type but string. Raises SpParameterError (the message never contains the value: it may be sensitive)."""
    if value is None:
        return None
    if isinstance(value, str) and typ != "string" and value.strip() == "":
        return None
    try:
        if typ == "string":
            return value if isinstance(value, str) else (str(value) if not isinstance(value, (date, datetime)) else value.isoformat())
        if typ == "integer":
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, int):
                return value
            if isinstance(value, (Decimal, float)):
                if value != int(value):
                    raise ValueError
                return int(value)
            return int(str(value).strip())
        if typ == "decimal":
            if isinstance(value, bool):
                raise ValueError
            d = value if isinstance(value, Decimal) else Decimal(str(value).strip())
            if not d.is_finite():
                raise ValueError
            return d
        if typ == "float":
            if isinstance(value, bool):
                raise ValueError
            return float(value)
        if typ == "boolean":
            if isinstance(value, bool):
                return value
            s = str(value).strip().lower()
            if s in ("true", "t", "1", "yes", "y"):
                return True
            if s in ("false", "f", "0", "no", "n"):
                return False
            raise ValueError
        if typ == "date":
            if isinstance(value, datetime):
                return value.date()
            return value if isinstance(value, date) else date.fromisoformat(str(value).strip()[:10])
        if typ == "timestamp":
            if isinstance(value, datetime):
                return value
            if isinstance(value, date):
                return datetime(value.year, value.month, value.day)
            return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (ValueError, InvalidOperation, OverflowError, TypeError):
        raise SpParameterError(f"{name}: a value of type {type(value).__name__} cannot be converted to {typ}") from None
    raise SpParameterError(f"{name}: unknown datatype {typ}")


def to_engine_value(v):
    """A value read from the database as a value the engine, the targets and a browser handle: bytes -> hex, UUID / JSON / time -> text."""
    import json
    import uuid
    from datetime import time, timedelta
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, (time, timedelta)):
        return str(v)
    return v


def convert_result(value, typ):
    """A database result value as the declared engine type (None stays None). A value that cannot be converted is a result-structure problem."""
    v = to_engine_value(value)
    if v is None or typ is None:
        return v
    try:
        return to_param_value(v, typ)
    except SpParameterError:
        raise SpExecutionError("result", f"a returned value of type {type(value).__name__} does not fit the declared datatype {typ}") from None


def normalize_param(p):
    """A parameter row with its defaults filled in (a copy)."""
    q = dict(p)
    q["direction"] = str(q.get("direction") or "in").lower()
    q["nullable"] = q.get("nullable") is not False
    return q
