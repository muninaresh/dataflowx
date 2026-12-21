"""Stored Procedure transformation (M38): everything that talks to a database about procedures. One adapter per supported database, because
the databases really differ (call syntax, OUT parameters, return values, result sets, metadata, transactions) and are not forced into one syntax.

                        PostgreSQL (psycopg 3)                        MySQL / MariaDB (PyMySQL)
  procedure call        CALL "s"."p"(%s::type, NULL::type, ...)       CALL `s`.`p`(%s, @dfx_o2, ...)
  IN values             bound (server side)                           bound (the driver escapes them client side)
  OUT / INOUT           OUT args are NULL placeholders; the values    session variables @dfx_oN (SET for INOUT), read back with
                        come back as ONE row of the CALL              SELECT @dfx_oN in the same session
  function              SELECT * FROM "s"."f"(...) : the OUT values,  SELECT `s`.`f`(...) : the return value
                        a scalar RETURN or a table (SETOF / TABLE)
  result sets           functions only (one set); a procedure         procedures: any number, in order (nextset)
                        cannot return rows
  metadata              pg_catalog (names, modes, types, TABLE cols)  information_schema.ROUTINES / PARAMETERS; result-set
                                                                      columns cannot be read from the catalog (probe call)
  statement timeout     statement_timeout (the session survives)      socket read timeout (the connection is lost: reconnects
                                                                      are only done where nothing uncommitted is lost)
  transaction           SAVEPOINT around every call                   SAVEPOINT around every call (DDL inside a procedure ends it)

Names (schema, procedure, parameter names) are checked identifiers and quoted; values never become statement text; a PostgreSQL type used for a cast
is checked by sp_meta.check_data_type. Nothing here knows the mapping, the runner or the web layer: plain settings in, plain values out.
"""
import logging
import re
import time
from dataclasses import dataclass, field

from . import sp_meta as meta
from .connectors import mysql as my
from .connectors import postgres as pg
from .sp_meta import SpExecutionError

LOG = logging.getLogger("dataflowx.storedproc")
LOG.addHandler(logging.NullHandler())

_PG_OID_TYPES = {16: "boolean", 20: "integer", 21: "integer", 23: "integer", 700: "float", 701: "float", 1700: "decimal", 1082: "date", 1114: "timestamp", 1184: "timestamp"}
_MY_TYPES = {0: "decimal", 246: "decimal", 1: "integer", 2: "integer", 3: "integer", 8: "integer", 9: "integer", 13: "integer",
             4: "float", 5: "float", 10: "date", 7: "timestamp", 12: "timestamp"}
class _DbDefault:
    """Marker value: leave the argument to the database's own DEFAULT (PostgreSQL). Not a Python value, never bound."""
    def __repr__(self):
        return "DB_DEFAULT"


DB_DEFAULT = _DbDefault()
PG_MODES = {"i": "in", "o": "out", "b": "inout", "v": "variadic", "t": "table"}


@dataclass
class Routine:
    """What is called: the identity, how, and the parameters (rows of sp_meta's vocabulary, in call order)."""
    schema: str
    name: str
    routine_type: str = "procedure"             # procedure | function
    params: list = field(default_factory=list)
    execution_mode: str = "auto"                # auto | call | select
    binding_mode: str = "position"              # position | name
    result_columns: list = field(default_factory=list)   # [(name, engine type)] of the result set that is expanded
    result_set_index: int = 1

    def mode(self):
        if self.execution_mode != "auto":
            return self.execution_mode
        return "select" if self.routine_type == "function" else "call"

    @property
    def qualified(self):
        return f"{self.schema}.{self.name}"


@dataclass
class CallResult:
    outputs: dict                               # {parameter name: value} for out / inout / return parameters
    sets: list                                  # [(columns [(name, engine type)], rows [tuple])] every result set the call returned


# ------------------------------------------------------------------------------------------------ errors
def classify(exc, dialect, cfg=None, timeout_s=None):
    """Any driver error -> SpExecutionError(category, message). The message never contains the password or a row value."""
    if isinstance(exc, SpExecutionError):
        return exc
    if dialect == "postgres":
        return _classify_pg(exc)
    return _classify_my(exc, cfg, timeout_s)


def _classify_pg(exc):
    state = str(getattr(exc, "sqlstate", None) or getattr(getattr(exc, "diag", None), "sqlstate", None) or "")
    text = pg.safe_db_message(exc)
    if state == "42883":
        return SpExecutionError("object", "the procedure / function does not exist, or the argument types do not match its signature (" + text + ")")
    if state in ("3F000", "42P01", "42704"):
        return SpExecutionError("object", text)
    if state == "42501":
        return SpExecutionError("permission", "permission denied: " + text)
    if state in ("57014",):
        return SpExecutionError("timeout", "the procedure was stopped because it ran longer than the execution timeout (" + text + ")")
    if state in ("40001", "40P01"):
        return SpExecutionError("deadlock", "the database reported a serialization failure / deadlock: " + text)
    if state.startswith("22") or state == "42804":
        return SpExecutionError("parameter", "a value does not fit the parameter's datatype or range: " + text)
    if state.startswith("08") or state.startswith("28") or state.startswith("57P") or exc.__class__.__name__ in ("OperationalError", "InterfaceError"):
        return SpExecutionError("connection", "database connection problem: " + text)
    if state == "P0001":
        return SpExecutionError("execution", "the procedure raised an error: " + text)
    return SpExecutionError("execution", "the procedure failed: " + text)


def _classify_my(exc, cfg, timeout_s):
    code = my.error_code(exc)
    text = my.short_error(exc, cfg)
    if code in (1305, 1049, 1046, 1146):
        return SpExecutionError("object", "the procedure / function (or its database) does not exist (" + text + ")")
    if code in (1044, 1045, 1142, 1227, 1370, 1143):
        return SpExecutionError("permission", "permission denied: " + text)
    if code in (1318, 1319, 1054):
        return SpExecutionError("object", "wrong number of arguments or unknown parameter (the saved parameters do not match the routine): " + text)
    if code in (1264, 1265, 1292, 1366, 1406, 1048, 1411):
        return SpExecutionError("parameter", "a value does not fit the parameter's datatype or range: " + text)
    if code in (1205, 1213):
        return SpExecutionError("deadlock", "the database reported a lock wait timeout / deadlock: " + text)
    if code == 3024 or code == 1317:
        return SpExecutionError("timeout", "the procedure was stopped (" + text + ")")
    if code in (2013, 2006, 2003, 2002, 2055) or exc.__class__.__name__ in ("OperationalError", "InterfaceError") and code is None:
        if timeout_s and code in (2013, 2006):
            return SpExecutionError("timeout", f"no answer from the database within the execution timeout of {timeout_s} s: the connection was dropped (" + text + ")")
        return SpExecutionError("connection", "database connection problem: " + text)
    if code == 1644 or code == 1643:
        return SpExecutionError("execution", "the procedure raised an error: " + text)
    return SpExecutionError("execution", "the procedure failed: " + text)


# ------------------------------------------------------------------------------------------------ helpers
def _need_ident(kind, value):
    if not isinstance(value, str) or not meta.IDENT.match(value):
        raise ValueError(f"{kind} {value!r} is not a plain name (letters, digits, underscore, $; at most 63 characters)")
    return value


def _qp(dialect):
    return pg.quote_ident if dialect == "postgres" else my.quote_ident


def default_schema(dialect, cfg):
    return "public" if dialect == "postgres" else (cfg or {}).get("database")


def _my_type(code):
    return _MY_TYPES.get(code, "string")


def _desc_columns(dialect, description):
    cols = []
    for d in description or []:
        name = d[0] if not hasattr(d, "name") else d.name
        code = d[1] if not hasattr(d, "type_code") else d.type_code
        cols.append((name, _PG_OID_TYPES.get(code, "string") if dialect == "postgres" else _my_type(code)))
    return cols


# ------------------------------------------------------------------------------------------------ metadata
def connect_discovery(dialect, cfg):
    return pg.connect_ro(cfg) if dialect == "postgres" else my.connect_ro(cfg)


def list_procedures(dialect, cfg, schema):
    """[{name, type, signature}] of the procedures and functions in a schema, sorted. `signature` tells overloads apart (PostgreSQL)."""
    schema = _need_ident("schema", schema or default_schema(dialect, cfg))
    conn = connect_discovery(dialect, cfg)
    try:
        with conn.cursor() as cur:
            if dialect == "postgres":
                cur.execute("SELECT p.proname, p.prokind::text, pg_get_function_identity_arguments(p.oid) FROM pg_proc p "
                            "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.prokind IN ('p','f') ORDER BY p.proname, 3", (schema,))
                return [{"name": r[0], "type": "procedure" if r[1] == "p" else "function", "signature": r[2]} for r in cur.fetchall()]
            cur.execute("SELECT ROUTINE_NAME, ROUTINE_TYPE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = %s ORDER BY ROUTINE_NAME", (schema,))
            return [{"name": r[0], "type": str(r[1]).lower(), "signature": ""} for r in cur.fetchall()]
    finally:
        _close(conn)


def describe(dialect, cfg, schema, name, signature=None):
    """The procedure's metadata as the designer needs it:
    {schema, name, routine_type, signature, parameters:[{name, direction, data_type, precision, scale, nullable, position, has_default}],
     result_columns:[{name, type, data_type}], result_sets_known, returns: none|scalar|record|table, notes:[text]}
    Raises ValueError (not found / ambiguous) or a driver error."""
    schema = _need_ident("schema", schema or default_schema(dialect, cfg))
    name = _need_ident("procedure", name)
    conn = connect_discovery(dialect, cfg)
    try:
        with conn.cursor() as cur:
            return _describe_pg(cur, schema, name, signature) if dialect == "postgres" else _describe_my(cur, schema, name)
    finally:
        _close(conn)


def _describe_pg(cur, schema, name, signature):
    cur.execute("SELECT p.prokind::text, p.proretset, format_type(p.prorettype, NULL), p.proargnames, p.proargmodes::text[], "
                "(SELECT array_agg(format_type(t, NULL) ORDER BY o) FROM unnest(COALESCE(p.proallargtypes, string_to_array(p.proargtypes::text, ' ')::oid[])) WITH ORDINALITY u(t, o)), "
                "p.pronargdefaults, pg_get_function_identity_arguments(p.oid), p.pronargs, t.typtype::text, t.typrelid::int "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_type t ON t.oid = p.prorettype "
                "WHERE n.nspname = %s AND p.proname = %s AND p.prokind IN ('p','f') ORDER BY 8",
                (schema, name))
    rows = cur.fetchall()
    if not rows:
        raise _not_found(cur, "postgres", schema, name)
    if signature is not None:
        rows = [r for r in rows if (r[7] or "") == signature]
        if not rows:
            raise ValueError(f"{schema}.{name} has no overload with the signature ({signature})")
    elif len(rows) > 1:
        raise ValueError(f"{schema}.{name} is overloaded ({len(rows)} versions): choose one: " + "; ".join(f"({r[7]})" for r in rows))
    kind, retset, rettype, argnames, argmodes, argtypes, ndefaults, identity, nargs, rettyptype, rettyprel = rows[0]
    argtypes = argtypes or []
    modes = argmodes or ["i"] * len(argtypes)
    names = list(argnames or [])
    notes, params, result_cols = [], [], []
    n_in = sum(1 for m in modes if m in ("i", "b", "v"))
    default_from = n_in - (ndefaults or 0)
    in_seen = 0
    for i, (t, m) in enumerate(zip(argtypes, modes)):
        nm = (names[i] if i < len(names) and names[i] else None)
        mode = PG_MODES.get(m, "in")
        if mode == "table":
            result_cols.append({"name": nm or f"column{len(result_cols) + 1}", "data_type": t, "type": meta.engine_type("postgres", t)})
            continue
        if mode == "variadic":
            notes.append(f"parameter {nm or i + 1} is VARIADIC: DataFlowX passes it as one value of its array type")
            mode = "in"
        has_default = False
        if mode in ("in", "inout"):
            has_default = in_seen >= default_from
            in_seen += 1
        params.append({"name": nm or (f"arg{i + 1}" if mode == "in" else f"out{i + 1}"), "direction": mode, "data_type": t, "precision": None, "scale": None,
                       "nullable": True, "position": len(params) + 1, "has_default": has_default})
    returns = "none"
    if kind == "f":
        out_params = [p for p in params if p["direction"] in ("out", "inout")]
        if result_cols:                                           # RETURNS TABLE (...)
            returns = "table"
        elif retset and any(p["direction"] == "out" for p in params):
            # RETURNS SETOF record with OUT parameters: the OUT parameters are the COLUMNS of every returned row, not values of one call
            for p in [p for p in params if p["direction"] == "out"]:
                result_cols.append({"name": p["name"], "data_type": p["data_type"], "type": meta.engine_type("postgres", p["data_type"])})
            params = [p for p in params if p["direction"] != "out"]
            for i, p in enumerate(params, 1):
                p["position"] = i
            returns = "table"
        elif out_params:
            returns = "record"
        elif rettyptype == "c" and rettyprel:                     # RETURNS <table / composite type> or SETOF <it>: one column per attribute
            cur.execute("SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum", (rettyprel,))
            for an, at in cur.fetchall():
                result_cols.append({"name": an, "data_type": at, "type": meta.engine_type("postgres", at)})
            returns = "table"
            notes.append(f"the function returns {'rows' if retset else 'one row'} of {rettype}: its {len(result_cols)} columns are the result set")
        elif rettype not in ("void",):
            if retset:
                returns = "table"
                result_cols.append({"name": name, "data_type": rettype, "type": meta.engine_type("postgres", rettype)})
            else:
                returns = "scalar"
                params.append({"name": name, "direction": "return", "data_type": rettype, "precision": None, "scale": None, "nullable": True,
                               "position": len(params) + 1, "has_default": False})
    elif any(p["direction"] in ("out", "inout") for p in params):
        returns = "record"
        notes.append("a PostgreSQL procedure returns its OUT / INOUT values as one row; it cannot return a result set (use a function for that)")
    return {"schema": schema, "name": name, "routine_type": "procedure" if kind == "p" else "function", "signature": identity or "", "parameters": params,
            "result_columns": result_cols, "result_sets_known": True, "returns": returns, "notes": notes}


def _describe_my(cur, schema, name):
    cur.execute("SELECT ROUTINE_TYPE, DTD_IDENTIFIER FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = %s AND ROUTINE_NAME = %s", (schema, name))
    row = cur.fetchone()
    if not row:
        raise _not_found(cur, "mysql", schema, name)
    rtype, ret_dtd = str(row[0]).lower(), row[1]
    cur.execute("SELECT ORDINAL_POSITION, PARAMETER_MODE, PARAMETER_NAME, DATA_TYPE, NUMERIC_PRECISION, NUMERIC_SCALE, DTD_IDENTIFIER "
                "FROM information_schema.PARAMETERS WHERE SPECIFIC_SCHEMA = %s AND SPECIFIC_NAME = %s ORDER BY ORDINAL_POSITION", (schema, name))
    params, ret = [], None
    for pos, mode, pname, dtype, prec, scale, dtd in cur.fetchall():
        full = str(dtd or dtype)
        if pos == 0 or pname is None:
            ret = {"name": name, "direction": "return", "data_type": full, "precision": prec, "scale": scale, "nullable": True, "position": 0, "has_default": False}
            continue
        params.append({"name": pname, "direction": str(mode or "IN").lower(), "data_type": full, "precision": prec, "scale": scale, "nullable": True,
                       "position": len(params) + 1, "has_default": False})
    returns = "none"
    notes = []
    if rtype == "function":
        if ret is None and ret_dtd:
            ret = {"name": name, "direction": "return", "data_type": str(ret_dtd), "precision": None, "scale": None, "nullable": True, "position": 0, "has_default": False}
        if ret is not None:
            ret["position"] = len(params) + 1
            params.append(ret)
            returns = "scalar"
    elif any(p["direction"] in ("out", "inout") for p in params):
        returns = "record"
    if rtype == "procedure":
        notes.append("MySQL / MariaDB do not publish the result sets of a procedure: use 'Detect result set' (a test call that is rolled back) or declare the columns by hand")
    return {"schema": schema, "name": name, "routine_type": rtype, "signature": "", "parameters": params, "result_columns": [],
            "result_sets_known": rtype == "function", "returns": returns, "notes": notes}


def _not_found(cur, dialect, schema, name):
    """A ValueError that says WHERE the database looked and what it found instead (another schema, a similar name), so 'not found' can be diagnosed."""
    base = f"procedure or function {schema}.{name} was not found"
    try:
        if dialect == "postgres":
            cur.execute("SELECT current_database(), current_user")
            db, user = cur.fetchone()
            cur.execute("SELECT n.nspname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE p.proname = %s AND p.prokind IN ('p','f') ORDER BY 1", (name,))
            elsewhere = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.prokind IN ('p','f') AND p.proname ILIKE %s ORDER BY 1 LIMIT 5",
                        (schema, "%" + name[:12].replace("%", "").replace("_", "\\_") + "%"))
            similar = [r[0] for r in cur.fetchall()]
        else:
            cur.execute("SELECT DATABASE(), CURRENT_USER()")
            db, user = cur.fetchone()
            cur.execute("SELECT ROUTINE_SCHEMA FROM information_schema.ROUTINES WHERE ROUTINE_NAME = %s ORDER BY 1", (name,))
            elsewhere = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT ROUTINE_NAME FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = %s AND ROUTINE_NAME LIKE %s ORDER BY 1 LIMIT 5", (schema, "%" + name[:12] + "%"))
            similar = [r[0] for r in cur.fetchall()]
    except Exception:
        return ValueError(base + " (or this user cannot see it)")
    msg = f"{base} in database {db!r} (connected as {user!r})."
    if elsewhere:
        msg += f" A routine with that name exists in schema(s): {', '.join(elsewhere)}: set the Schema accordingly."
    elif similar:
        msg += f" Similar names in {schema}: {', '.join(similar)}."
    else:
        msg += " No routine with that name exists in any schema of this database: create it (see samples/sql/) or check that the connection points at the right database."
    return ValueError(msg)


def _close(conn):
    try:
        conn.close()
    except Exception:
        pass


# ------------------------------------------------------------------------------------------------ the call
def build_pg_call(r, values):
    """(statement text, bound values) for one PostgreSQL call. `values` = {param name: python value} for in / inout parameters."""
    schema, name = _need_ident("schema", r.schema), _need_ident("procedure", r.name)
    mode, args, bound = r.mode(), [], []
    for p in r.params:
        d = p["direction"]
        if d == "return":
            continue
        cast = meta.pg_cast(p["data_type"])
        if d == "out" and mode == "select":
            continue                                           # a function's OUT values are its result, not arguments
        if d == "out":
            expr = f"NULL::{cast}"
        elif values.get(p["name"]) is DB_DEFAULT:
            expr = "DEFAULT"
        else:
            expr = f"%s::{cast}"
            bound.append(values.get(p["name"]))
        args.append(f"{pg.quote_ident(_need_ident('parameter', p['name']))} => {expr}" if r.binding_mode == "name" else expr)
    target = f"{pg.quote_ident(schema)}.{pg.quote_ident(name)}({', '.join(args)})"
    return (f"CALL {target}" if mode == "call" else f"SELECT * FROM {target}"), bound


def build_my_call(r, values):
    """(list of (statement, bound values) to run before, the CALL / SELECT text, its bound values, [(variable, out param name)]) for MySQL."""
    schema, name = _need_ident("schema", r.schema), _need_ident("procedure", r.name)
    mode, args, bound, pre, outvars = r.mode(), [], [], [], []
    for i, p in enumerate(r.params, 1):
        d = p["direction"]
        if d == "return":
            continue
        if d == "in":
            v = values.get(p["name"])
            args.append("%s")
            bound.append(None if v is DB_DEFAULT else v)
        else:                                                  # out / inout: a session variable named by us, never by the user
            var = f"@dfx_o{i}"
            if d == "inout":
                v = values.get(p["name"])
                pre.append((f"SET {var} = %s", [None if v is DB_DEFAULT else v]))
            else:
                pre.append((f"SET {var} = NULL", []))
            args.append(var)
            outvars.append((var, p["name"]))
    target = f"{my.quote_ident(schema)}.{my.quote_ident(name)}"
    if mode == "call":
        return pre, f"CALL {target}({', '.join(args)})", bound, outvars
    return pre, f"SELECT {target}({', '.join(args)})", bound, outvars


class Session:
    """One connection that makes the calls of one run. Not thread-safe. open() / call() / commit() / rollback() / close()."""

    def __init__(self, dialect, cfg, timeout_s=meta.DEFAULT_TIMEOUT_S, autocommit=False):
        self.dialect, self.cfg, self.timeout_s, self.autocommit = dialect, cfg, timeout_s, autocommit
        self.conn = None
        self.calls = 0

    # -- connection
    def open(self):
        if self.dialect == "postgres":
            self.conn = pg.connect(self.cfg)
            self.conn.autocommit = True                       # SET is transactional in PostgreSQL: set the timeout outside any transaction
            with self.conn.cursor() as cur:
                cur.execute(f"SET statement_timeout = {int(self.timeout_s * 1000)}")
            self.conn.autocommit = bool(self.autocommit)
        else:
            self.conn = my.connect(self.cfg, read_timeout=self.timeout_s)
            if self.autocommit:
                self.conn.autocommit(True)
        return self

    def reopen(self):
        self.close()
        return self.open()

    def close(self):
        if self.conn is not None:
            _close(self.conn)
        self.conn = None

    def commit(self):
        if self.conn is not None and not self.autocommit:
            self.conn.commit()

    def rollback(self):
        if self.conn is not None and not self.autocommit:
            try:
                self.conn.rollback()
            except Exception:
                pass

    # -- savepoints: a failed call is undone alone, earlier calls of the open transaction stay
    def _sp(self, cur, text):
        try:
            cur.execute(text)
            return True
        except Exception:
            return False

    def call(self, r, values):
        """Make one call. Returns CallResult. Raises SpExecutionError (the failed call is rolled back to its savepoint unless the procedure manages its own transactions)."""
        if self.conn is None:
            raise SpExecutionError("connection", "there is no database connection")
        self.calls += 1
        cur = self.conn.cursor()
        sp = False
        try:
            if not self.autocommit:
                sp = self._sp(cur, "SAVEPOINT dfx_sp")
            try:
                res = self._call_pg(cur, r, values) if self.dialect == "postgres" else self._call_my(cur, r, values)
            except Exception as exc:
                if sp:
                    self._sp(cur, "ROLLBACK TO SAVEPOINT dfx_sp")
                    self._sp(cur, "RELEASE SAVEPOINT dfx_sp")
                raise classify(exc, self.dialect, self.cfg, self.timeout_s) from None
            if sp:
                self._sp(cur, "RELEASE SAVEPOINT dfx_sp")
            return res
        finally:
            try:
                cur.close()
            except Exception:
                pass

    def _call_pg(self, cur, r, values):
        text, bound = build_pg_call(r, values)
        cur.execute(text, bound)
        outs = [p for p in r.params if p["direction"] in ("out", "inout")]
        rets = [p for p in r.params if p["direction"] == "return"]
        sets = []
        if cur.description is None:
            return CallResult({}, sets)
        cols = _desc_columns("postgres", cur.description)
        rows = cur.fetchall()
        if r.mode() == "call":                                # CALL: one row with the OUT / INOUT values, no result set
            row = rows[0] if rows else ()
            return CallResult({p["name"]: row[i] if i < len(row) else None for i, p in enumerate(outs)}, sets)
        if outs and not r.result_columns:                      # a function with OUT parameters: the one row is the OUT values
            row = rows[0] if rows else ()
            return CallResult({p["name"]: row[i] if i < len(row) else None for i, p in enumerate(outs)}, sets)
        if rets and not r.result_columns:                      # scalar function
            return CallResult({rets[0]["name"]: rows[0][0] if rows else None}, sets)
        return CallResult({}, [(cols, rows)])                  # table function: the rows are the result set

    def _call_my(self, cur, r, values):
        pre, text, bound, outvars = build_my_call(r, values)
        for stmt, args in pre:
            cur.execute(stmt, args)
        cur.execute(text, bound)
        sets, outputs = [], {}
        if r.mode() == "select":
            row = cur.fetchone()
            rets = [p for p in r.params if p["direction"] == "return"]
            if rets:
                outputs[rets[0]["name"]] = row[0] if row else None
            return CallResult(outputs, sets)
        while True:
            if cur.description:
                sets.append((_desc_columns("mysql", cur.description), list(cur.fetchall())))
            if not cur.nextset():
                break
        if outvars:
            cur.execute("SELECT " + ", ".join(var for var, _n in outvars))
            row = cur.fetchone() or ()
            for i, (_var, pname) in enumerate(outvars):
                outputs[pname] = row[i] if i < len(row) else None
        return CallResult(outputs, sets)


# ------------------------------------------------------------------------------------------------ probe
def probe(dialect, cfg, r, values, timeout_s=30):
    """A TEST CALL for finding a procedure's result-set columns: the procedure runs once with the given values inside a transaction that is
    rolled back (always), and only the shape comes back: {result_sets: [{columns: [{name, type}], row_count}], out_parameters: [names], rolled_back: true}.
    Not for procedures that commit by themselves or change things outside the transaction (DDL, sequences, files): the caller says so."""
    sess = Session(dialect, cfg, timeout_s, autocommit=False).open()
    try:
        res = sess.call(r, values)
        return {"result_sets": [{"columns": [{"name": n, "type": t} for n, t in cols], "row_count": len(rows)} for cols, rows in res.sets],
                "out_parameters": sorted(res.outputs), "rolled_back": True}
    finally:
        sess.rollback()
        sess.close()
