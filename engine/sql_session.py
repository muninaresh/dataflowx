"""M46: live database sessions of the SQL Editor (one per query tab) and statement execution.

A session holds ONE driver connection in autocommit mode: every statement commits on its own, exactly as in psql / mysql,
unless the user writes BEGIN / START TRANSACTION. Nothing is silently wrapped in a transaction.
Sessions live in this process's memory (run one backend process, as the shipped Dockerfile does)."""
import datetime as dt
import math
import threading
import time
import uuid

from .connectors import mysql as my
from .connectors import postgres as pg
from . import sql_text

IDLE_SECONDS = 30 * 60
MAX_PER_USER = 8
MAX_ROWS = 50_000
MAX_CELL = 20_000
MAX_BYTES = 25_000_000          # result text kept per run
MAX_STATEMENTS = 500

_sessions, _guard = {}, threading.Lock()


class Busy(Exception):
    pass


def cell(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if abs(v) <= 2 ** 53 else str(v)
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    v = pg.json_safe(v)
    if isinstance(v, (dt.date, dt.datetime)):
        v = v.isoformat()
    v = str(v)
    return v if len(v) <= MAX_CELL else v[:MAX_CELL] + "…(cut)"


_MYSQL_TYPES = {0: "decimal", 1: "tinyint", 2: "smallint", 3: "int", 4: "float", 5: "double", 7: "timestamp", 8: "bigint", 9: "mediumint", 10: "date",
                11: "time", 12: "datetime", 13: "year", 15: "varchar", 16: "bit", 245: "json", 246: "decimal", 247: "enum", 248: "set",
                252: "text/blob", 253: "varchar", 254: "char", 255: "geometry"}


class Session:
    def __init__(self, owner, connection_id, name, kind, cfg, database=None, read_only=False):
        cfg = dict(cfg)
        if database:
            cfg["database"] = database
        self.id, self.owner, self.connection_id, self.name, self.kind = str(uuid.uuid4()), owner, str(connection_id), name, kind
        self.cfg, self.database, self.read_only = cfg, cfg["database"], read_only
        self.lock, self.last_used, self.results, self.notices = threading.Lock(), time.monotonic(), [], []
        self.cancelled, self.running = False, False
        self.conn = self._open()

    def _open(self):
        if self.kind == "postgres":
            conn = pg.connect(self.cfg)
            conn.autocommit = True
            conn.add_notice_handler(lambda d: len(self.notices) < 100 and self.notices.append(f"{d.severity}: {d.message_primary}"))
            if self.read_only:
                conn.execute("SET default_transaction_read_only = on")
        else:
            conn = my.connect(self.cfg)
            conn.autocommit(True)
            if self.read_only:
                with conn.cursor() as cur:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
        return conn

    # ---------------------------------------------------------------- state
    def closed(self):
        return bool(self.conn.closed) if self.kind == "postgres" else not self.conn.open

    def in_transaction(self):
        if self.closed():
            return False
        if self.kind == "postgres":
            return self.conn.info.transaction_status.name in ("INTRANS", "INERROR")
        return bool(self.conn.server_status & 1)          # SERVER_STATUS_IN_TRANS

    def cancel(self):
        """Ask the server to stop the running statement. Safe to call from another thread."""
        if not self.running:
            return False
        self.cancelled = True
        if self.kind == "postgres":
            self.conn.cancel()
        else:
            other = my.connect(self.cfg)
            try:
                with other.cursor() as cur:
                    cur.execute(f"KILL QUERY {int(self.conn.thread_id())}")
            finally:
                my.close_quietly(other)
        return True

    def close(self):
        try:
            if self.running:
                self.cancel()
            self.conn.close()
        except Exception:
            pass

    # ---------------------------------------------------------------- execution
    def execute(self, statements, max_rows=1000, timeout=300):
        """Run statements in order and stop at the first error. Returns one entry per attempted statement."""
        if not self.lock.acquire(blocking=False):
            raise Busy("this tab is already running a query")
        out, timer = [], None
        try:
            if self.closed():
                self.conn = self._open()
            self.running, self.cancelled, self.results = True, False, []
            timed_out = threading.Event()
            timer = threading.Timer(timeout, lambda: (timed_out.set(), self.cancel()))
            timer.daemon = True
            timer.start()
            budget = [MAX_BYTES]
            for index, statement in enumerate(statements):
                if self.cancelled:
                    break
                self.notices.clear()
                entry = {"index": index, "sql": statement, "status": "ok", "columns": None, "row_count": 0, "truncated": False, "affected": None,
                         "error": None, "result": None}
                began, extras = time.monotonic(), []
                try:
                    run = self._run_pg if self.kind == "postgres" else self._run_mysql
                    for part, (columns, rows, total, affected) in enumerate(run(statement, max_rows, budget)):
                        e = entry if part == 0 else {**entry, "row_count": 0, "truncated": False, "result": None}
                        e.update(columns=columns, affected=affected)
                        if columns is not None:
                            e.update(row_count=len(rows), truncated=total > len(rows), result=len(self.results))
                            self.results.append((columns, rows))
                        if part:
                            extras.append(e)
                    entry_status = "ok"
                    if self.cancelled:          # MySQL SLEEP and friends return normally when killed: say what happened
                        self.notices.append("A cancel was requested while this statement ran; check that it did all of its work.")
                except Exception as exc:
                    entry_status = "cancelled" if self.cancelled else "error"
                    message = self._message(exc)
                    if timed_out.is_set():
                        message = f"stopped after the {timeout} second limit. {message}"
                    entry["error"] = message
                took = round((time.monotonic() - began) * 1000, 1)
                for e in (entry, *extras):
                    e.update(status=entry_status, duration_ms=took, messages=list(self.notices))
                    out.append(e)
                if entry_status != "ok":
                    break
            return out
        finally:
            if timer:
                timer.cancel()
            self.running, self.last_used = False, time.monotonic()
            self.lock.release()

    def _message(self, exc):
        if self.kind == "postgres":
            diag = getattr(exc, "diag", None)
            if diag is not None and diag.message_primary:
                extra = [f"{label}: {v}" for label, v in (("Detail", diag.message_detail), ("Hint", diag.message_hint)) if v]
                state = getattr(exc, "sqlstate", None)
                return " ".join([diag.message_primary + (f" (SQLSTATE {state})" if state else "")] + extra)
            return pg.short_error(exc)
        return my.short_error(exc, self.cfg)

    def _collect(self, iterator, max_rows, budget):
        rows, total = [], 0
        for row in iterator:                              # always read to the end, keep only what fits
            total += 1
            if len(rows) < max_rows and budget[0] > 0:
                values = [cell(v) for v in row]
                budget[0] -= sum(len(v) if isinstance(v, str) else 8 for v in values)
                rows.append(values)
        return rows, total

    def _pg_columns(self, description):
        def name(oid):
            info = self.conn.adapters.types.get(oid)
            return (info.name + ("[]" if oid == info.array_oid else "")) if info else f"oid {oid}"
        return [{"name": d.name, "type": name(d.type_code)} for d in description]

    def _pg_describe(self, statement):
        """Column headers of a query that returned no row. Prepares and describes it; nothing is executed again."""
        pgconn = self.conn.pgconn
        pgconn.prepare(b"", statement.encode(self.conn.info.encoding))
        d = pgconn.describe_prepared(b"")
        columns = [type("Column", (), {"name": d.fname(i).decode(self.conn.info.encoding), "type_code": d.ftype(i)}) for i in range(d.nfields)]
        return self._pg_columns(columns)

    def _run_pg(self, statement, max_rows, budget):
        if "STDIN" in sql_text.mask(statement, "postgres").upper() or "STDOUT" in sql_text.mask(statement, "postgres").upper():
            raise ValueError("COPY ... STDIN / STDOUT is not supported in the SQL Editor")
        with self.conn.cursor() as cur:
            if sql_text.returns_rows_only(statement, "postgres"):
                columns, rows, total = None, [], 0

                def stream():
                    nonlocal columns
                    for row in cur.stream(statement):
                        if columns is None:
                            columns = self._pg_columns(cur.description)
                        yield row
                rows, total = self._collect(stream(), max_rows, budget)
                if columns is None:
                    columns = self._pg_describe(statement)
                yield columns, rows, total, None
                return
            cur.execute(statement)
            if cur.description is None:
                yield None, None, 0, cur.rowcount if cur.rowcount >= 0 else None
            else:
                rows, total = self._collect(cur, max_rows, budget)
                word = sql_text.keyword(statement)
                yield self._pg_columns(cur.description), rows, total, cur.rowcount if word in ("INSERT", "UPDATE", "DELETE", "MERGE") else None

    def _run_mysql(self, statement, max_rows, budget):
        cur = my.stream_cursor(self.conn)
        try:
            cur.execute(statement)
            while True:                                   # CALL can return several result sets
                if cur.description is None:
                    yield None, None, 0, cur.rowcount if cur.rowcount >= 0 else None
                else:
                    columns = [{"name": d[0], "type": _MYSQL_TYPES.get(d[1], str(d[1]))} for d in cur.description]
                    rows, total = self._collect(iter(cur.fetchone, None), max_rows, budget)
                    yield columns, rows, total, None
                if not cur.nextset() or cur.description is None:
                    break
        finally:
            cur.close()


# ---------------------------------------------------------------- registry
def _reap():
    now = time.monotonic()
    for sid, s in list(_sessions.items()):
        if not s.running and now - s.last_used > IDLE_SECONDS:
            _sessions.pop(sid, None)
            s.close()


def open_session(owner, connection_id, name, kind, cfg, database=None, read_only=False):
    with _guard:
        _reap()
        mine = sorted((s for s in _sessions.values() if s.owner == owner), key=lambda s: s.last_used)
        if len(mine) >= MAX_PER_USER:
            idle = [s for s in mine if not s.running and not s.in_transaction()]
            if not idle:
                raise Busy(f"you already have {MAX_PER_USER} busy database sessions; disconnect one first")
            _sessions.pop(idle[0].id, None)
            idle[0].close()
    session = Session(owner, connection_id, name, kind, cfg, database, read_only)
    with _guard:
        _sessions[session.id] = session
    return session


def get_session(owner, session_id):
    with _guard:
        _reap()
        s = _sessions.get(str(session_id))
    if not s or s.owner != owner:
        return None
    s.last_used = time.monotonic()
    return s


def close_session(owner, session_id):
    with _guard:
        s = _sessions.get(str(session_id))
        if not s or s.owner != owner:
            return False
        _sessions.pop(s.id)
    s.close()
    return True
