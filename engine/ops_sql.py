"""SQL Transformation operator (M31): the user's own SELECT inside a mapping.

  kind          sql_transform          shape blocking (all incoming rows are collected, then the SQL runs once, then the result streams on)
  input         one `in` port          the incoming rows; the SQL can read them as a table (config.input_table, default INPUT)
  output        one `out` port         one row per row the SQL returns; the output columns are what the SQL returns

Settings (all optional except the SQL):
  sql              the statement: ONE read-only SELECT / WITH / VALUES. Values go in as `:name` parameters, never as text.
  execution_mode   "database" (default): the SQL runs on `connection` (PostgreSQL or MySQL), the database does the work.
                   "managed": the SQL runs in DataFlowX's own SQLite engine over the incoming rows (no connection needed).
  connection       name of an existing DataFlowX database connection (database mode). The dialect is the connection's type.
  input_mode       "auto" (default): the incoming rows are made available to the SQL only when the SQL names the input table;
                   "staged": always (a session-private TEMPORARY table in the database, or the managed engine's own table);
                   "none": never. When the incoming rows are not made available the operator says so (a warning); it never pretends.
  input_table      the name the incoming rows have inside the SQL (default INPUT).
  parameters       [{name, type, value | mapping_parameter}] one per `:name` used in the SQL.
  timeout_seconds  the query is stopped after this long (default 60).   preview_limit  rows a Data Preview / Test SQL keeps (default 100).
  output_columns   [{name, type, precision, scale, nullable}] saved copy of the output schema ("Refresh metadata"): the names must still
                   be what the SQL returns; the types are used where the database cannot tell (the managed engine).
  description      free text.

Validation errors are worded "SQL validation: ..." (found by reading the text and the settings) or "database error during SQL check
(category): ..." (the database or the managed engine refused the SQL when it was checked against it). Failures while the mapping runs
are SqlExecutionError "SQL execution failed (category): ...". Both carry the node id.
"""
import re
import time

from . import sql_exec as sx
from .ops import TYPES, Batch, Op, ResourceLimit, SpecError, cast_value

MODES = ("database", "managed")
INPUT_MODES = ("auto", "staged", "none")
DEFAULT_INPUT_TABLE = "INPUT"
DEFAULT_PREVIEW_LIMIT, MAX_PREVIEW_LIMIT = 100, 1000
PREVIEW_TIMEOUT_S = 30
MAX_COLUMNS = 500
_PLAIN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_UNNAMED = re.compile(r"^(\?column\?|\?)$")

LIMITATIONS = {
    "managed": [
        "Runs in DataFlowX's own SQLite engine: only the incoming rows are visible (as the input table). Tables of other databases are not.",
        "Write the SQL in SQLite dialect (CTEs, window functions, CASE and subqueries are supported).",
        "Decimal numbers are calculated in floating point: use ROUND(...) or database mode where exact decimals matter.",
    ],
    "database": [
        "The database does the work; only the result rows come back. The dialect is the connection's own: SQL is never translated between databases.",
        "The incoming rows are visible to the SQL only when they are staged (a session-private TEMPORARY table, needs the privilege to create one).",
        "The statement runs in a read-only session: statements that change data are refused.",
    ],
}


class SqlTransformOp(Op):
    kind = "sql_transform"
    shape = "blocking"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.details, self.warnings = {}, []
        self.types, self.names, self.col_meta = {}, None, None
        self.mode = self.dialect = self.input_table = self.sql_text = self.statement = None
        self.use_input = False
        self.input_handling = "unknown"
        self.session = None
        self.preview = bool(ctx.get("preview"))
        self._meta = {}
        self.values, self.in_cols, self.timeout, self.limit = {}, [], sx.DEFAULT_TIMEOUT_S, None

    # ------------------------------------------------------------------ helpers
    def _msg(self, kind, text):
        return f"[{self.id}] {kind}: {text}"

    def _number(self, key, default, low, high, label, problems):
        v = self.config.get(key)
        if v is None or v == "":
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float, str)) or not re.fullmatch(r"\d+", str(v).strip().split(".")[0] if isinstance(v, str) else str(int(v) if float(v).is_integer() else -1)):
            problems.append(f"{label} must be a whole number between {low} and {high}")
            return default
        n = int(float(v))
        if not low <= n <= high:
            problems.append(f"{label} must be between {low} and {high}")
            return default
        return n

    def _connection(self):
        """(connection name, its settings, dialect). Raises SpecError. The settings carry the resolved password: they stay in this object and are never put in a message."""
        name = self.config.get("connection")
        if not name:
            raise SpecError(self._msg("SQL validation", "select a database connection (or choose the managed engine)"))
        resolver = self.ctx.get("connections")
        if resolver is None:
            raise SpecError(f"[{self.id}] connection {name!r}: no connections are available in this run")
        try:
            cfg = resolver(name)
        except KeyError:
            raise SpecError(f"[{self.id}] connection {name!r} not found")
        except ValueError as exc:
            raise SpecError(f"[{self.id}] connection {name!r}: {exc}")
        dialect = sx.dialect_for_connection(cfg.get("type"))
        if dialect is None:
            raise SpecError(self._msg("SQL validation", f"connection {name!r} is type {cfg.get('type')!r}, which has no SQL support (supported: {', '.join(sorted(sx.DATABASE_SESSIONS))})"))
        return name, cfg, dialect

    def _parameters(self, problems):
        """{name: typed python value} for every declared parameter. A value comes from `value` (text, converted to the type) or from a mapping parameter."""
        out, decl = {}, self.config.get("parameters")
        if decl is None:
            return out
        if not isinstance(decl, list):
            problems.append("parameters must be a list of {name, type, value | mapping_parameter}")
            return out
        seen = set()
        for i, p in enumerate(decl, 1):
            if not isinstance(p, dict):
                problems.append(f"parameter {i}: must be an object {{name, type, value}}")
                continue
            name, typ = p.get("name"), p.get("type") or "string"
            if not isinstance(name, str) or not _PLAIN.match(name):
                problems.append(f"parameter {i}: the name {name!r} must be letters, digits and underscore, starting with a letter or underscore")
                continue
            if name in seen:
                problems.append(f"parameter {name} is declared twice")
                continue
            seen.add(name)
            if typ not in TYPES:
                problems.append(f"parameter {name}: the type must be one of {', '.join(TYPES)}")
                continue
            ref = p.get("mapping_parameter")
            if ref:
                if ref not in (self.ctx.get("params") or {}):
                    problems.append(f"parameter {name}: the mapping parameter {ref!r} is not declared in the mapping")
                    continue
                raw = self.ctx["params"][ref]
            elif p.get("value") is not None and p.get("value") != "":
                raw = p["value"]
            elif p.get("value") == "" and typ == "string":
                raw = ""
            else:
                problems.append(f"parameter {name}: no value (enter a value or choose a mapping parameter)")
                continue
            try:
                out[name] = cast_value(raw if typ == "string" and isinstance(raw, str) else str(raw), typ)
            except ValueError as exc:
                problems.append(f"parameter {name}: {exc}")
        return out

    def _saved_columns(self, problems):
        """The saved output schema: {name: {type, precision, scale, nullable}} in order (a list of names too)."""
        saved = self.config.get("output_columns")
        if saved is None:
            return []
        if not isinstance(saved, list):
            problems.append("output_columns must be a list of {name, type, precision, scale, nullable}")
            return []
        out = []
        for i, c in enumerate(saved, 1):
            if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not c["name"]:
                problems.append(f"saved output column {i}: needs a name")
                continue
            t = c.get("type")
            if t not in (None, "") and t not in TYPES:
                problems.append(f"saved output column {c['name']}: the type must be one of {', '.join(TYPES)}")
                continue
            for key in ("precision", "scale"):
                v = c.get(key)
                if v not in (None, "") and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
                    problems.append(f"saved output column {c['name']}: {key} must be a whole number of 0 or more")
            out.append({"name": c["name"], "type": t or None, "precision": c.get("precision"), "scale": c.get("scale"), "nullable": c.get("nullable")})
        return out

    # ------------------------------------------------------------------ validation
    def designer_meta(self):
        return dict(self._meta) or None

    def out_fields(self, in_fields):
        cfg, problems, self.warnings = self.config, [], []
        self._meta = {"limitations": []}
        mode = cfg.get("execution_mode") or "database"
        if mode not in MODES:
            raise SpecError(self._msg("SQL validation", f"execution_mode must be 'database' or 'managed', not {mode!r}"))
        self.mode = mode
        self._meta.update(execution_mode=mode, limitations=list(LIMITATIONS[mode]))
        in_mode = cfg.get("input_mode") or "auto"
        if in_mode not in INPUT_MODES:
            problems.append(f"input_mode must be one of {', '.join(INPUT_MODES)}")
            in_mode = "auto"
        table = cfg.get("input_table") or DEFAULT_INPUT_TABLE
        if not isinstance(table, str) or not sx.IDENT.match(table):
            problems.append(f"input_table {table!r} must be letters, digits and underscore, starting with a letter or underscore")
            table = DEFAULT_INPUT_TABLE
        self.input_table = table
        self.timeout = self._number("timeout_seconds", sx.DEFAULT_TIMEOUT_S, 1, sx.MAX_TIMEOUT_S, "timeout_seconds", problems)
        self.limit = self._number("preview_limit", DEFAULT_PREVIEW_LIMIT, 1, MAX_PREVIEW_LIMIT, "preview_limit", problems)
        self._meta.update(timeout_seconds=self.timeout, preview_limit=self.limit, input_table=table)

        # the connection and the dialect
        conn_name, conn_cfg, dialect = None, None, sx.MANAGED
        if mode == "database":
            try:
                conn_name, conn_cfg, dialect = self._connection()
            except SpecError as exc:
                problems.extend(exc.messages)
                dialect = None
        self.dialect, self.conn_name, self.conn_cfg = dialect, conn_name, conn_cfg
        if dialect:
            self._meta.update(dialect=dialect, dialect_label=sx.DIALECTS[dialect]["label"], connection=conn_name)

        # the text
        text = None
        if dialect:
            try:
                text = sx.check_statement(cfg.get("sql"), dialect)
            except sx.SqlValidationError as exc:
                problems.extend(self._msg("SQL validation", m) for m in exc.messages)
        elif cfg.get("sql") is None or not str(cfg.get("sql")).strip():
            problems.append(self._msg("SQL validation", "the SQL is empty: write a SELECT statement"))

        # the parameters
        pproblems = []
        self.values = self._parameters(pproblems)
        problems.extend(self._msg("SQL validation", m) for m in pproblems)
        if text and dialect:
            used = sx.placeholder_names(text, dialect)
            problems.extend(self._msg("SQL validation", f"the SQL uses :{n} but no parameter {n} is declared") for n in used if n not in self.values and n not in
                            {(p or {}).get("name") for p in (cfg.get("parameters") or []) if isinstance(p, dict)})
            self.warnings += [f"[{self.id}] parameter {n} is declared but the SQL never uses :{n}" for n in self.values if n not in used]
            self._meta["parameters_used"] = used
        self.statement = sx.statement_kind(text, sx.DIALECTS[dialect]["scan"]) if text and dialect else None
        self._meta["statement"] = self.statement

        # the incoming rows
        self.in_cols = [(n, (getattr(self, "upstream_types", None) or {}).get(n)) for n in in_fields]
        mentions = bool(text and dialect and sx.references_table(text, table, dialect))
        self.use_input = in_mode == "staged" or (in_mode == "auto" and mentions)
        self.input_handling = "staged" if self.use_input else "not_used"
        self._meta.update(input_handling=self.input_handling, input_mode=in_mode, input_columns=[{"name": n, "type": t} for n, t in self.in_cols])
        if text and dialect and not self.use_input:
            self.warnings.append(f"[{self.id}] the incoming rows are NOT available to the SQL ({'input handling is none' if in_mode == 'none' else 'the SQL never mentions ' + table}): "
                                 f"they are read from upstream but not sent to the {'database' if mode == 'database' else 'engine'}. Name {table} in the SQL to use them.")
        if text and dialect and in_mode == "staged" and not mentions:
            self.warnings.append(f"[{self.id}] the incoming rows are staged but the SQL never mentions {table}")
        saved = self._saved_columns(pproblems2 := [])
        problems.extend(self._msg("SQL validation", m) for m in pproblems2)
        if problems:
            raise SpecError(problems)

        # ask the engine / the database what the SQL returns (nothing is fetched; the statement is checked against the real objects)
        self.sql_text = text
        self.text, self.args = sx.bind(text, self.values, dialect)
        found = self._describe()
        names = [c["name"] for c in found]
        bad = [n for n in names if not isinstance(n, str) or not n.strip() or _UNNAMED.match(n)]
        if bad:
            raise SpecError(self._msg("SQL validation", "the SQL returns a column without a name: give every calculated column an alias (expression AS name)"))
        lower, dupes = {}, []
        for n in names:
            lower.setdefault(n.lower(), []).append(n)
        dupes = [v for v in lower.values() if len(v) > 1]
        if dupes:
            raise SpecError(self._msg("SQL validation", "output schema is not valid: the SQL returns the same column name twice (" + "; ".join(" and ".join(repr(x) for x in d) for d in dupes) + "): alias them"))
        if not names:
            raise SpecError(self._msg("SQL validation", "output schema is not valid: the SQL returns no columns"))
        if len(names) > MAX_COLUMNS:
            raise SpecError(self._msg("SQL validation", f"output schema is not valid: the SQL returns {len(names)} columns (at most {MAX_COLUMNS})"))
        self._meta["discovered_columns"] = [dict(c) for c in found]          # what the SQL returns now, even when the saved copy is out of date (the designer merges them)
        if saved and [s["name"] for s in saved] != names:
            raise SpecError(self._msg("SQL validation", "output schema is out of date: the SQL returns " + ", ".join(names) + " but the saved output columns are "
                                      + ", ".join(s["name"] for s in saved) + " (use Refresh metadata)"))
        odd = [n for n in names if not _PLAIN.match(n)]
        if odd:
            self.warnings.append(f"[{self.id}] output column(s) {', '.join(repr(n) for n in odd[:5])} are not plain names (letters, digits, underscore): give them an alias to use them in expressions")
        by_saved = {s["name"]: s for s in saved}
        self.col_meta = []
        for c in found:
            keep = by_saved.get(c["name"]) or {}
            t = keep.get("type") or c.get("type")
            self.col_meta.append({"name": c["name"], "type": t, "precision": keep.get("precision") if keep.get("precision") is not None else c.get("precision"),
                                  "scale": keep.get("scale") if keep.get("scale") is not None else c.get("scale"),
                                  "nullable": keep.get("nullable") if keep.get("nullable") is not None else c.get("nullable"),
                                  "source": "saved" if keep.get("type") else ("database" if c.get("type") else "unknown")})
        self.names = names
        self.types = {c["name"]: c["type"] for c in self.col_meta if c["type"]}
        self._meta["output_columns"] = [dict(c) for c in self.col_meta]
        self._meta["warnings"] = list(self.warnings)
        return list(names)

    def _describe(self):
        """The columns the SQL returns, asked of the real engine / database, in a throw-away session. Raises SpecError."""
        session = None
        try:
            session = sx.make_session(self.dialect, self.conn_cfg, min(self.timeout, PREVIEW_TIMEOUT_S))
            session.open()
            if self.use_input:
                session.stage_table(self.input_table, self.in_cols)
            session.seal()
            return session.describe(self.text, self.args)
        except sx.SqlValidationError as exc:
            raise SpecError([self._msg("SQL validation", m) for m in exc.messages])
        except sx.SqlExecutionError as exc:
            where = "database" if self.mode == "database" else "managed SQL engine"
            raise SpecError(f"[{self.id}] {where} error during SQL check ({exc.category}): {exc.message}")
        except Exception as exc:                                # a driver problem that was not classified: still a clear message, never a crash or a password
            err = sx.classify(exc, self.dialect, self.conn_cfg)
            raise SpecError(f"[{self.id}] database error during SQL check ({err.category}): {err.message}")
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass

    # ------------------------------------------------------------------ running
    def _start(self):
        if self.session is not None:
            return
        self.details = {"execution_mode": self.mode, "dialect": self.dialect, "connection": self.conn_name, "input_handling": self.input_handling,
                        "input_table": self.input_table if self.use_input else None, "input_rows": 0, "rows_returned": 0, "statement": self.statement,
                        "timeout_seconds": self.timeout, "parameters_bound": len(self.values), "staging_ms": 0, "duration_ms": 0}
        self.details = {k: v for k, v in self.details.items() if v is not None}
        timeout = min(self.timeout, PREVIEW_TIMEOUT_S) if self.preview else self.timeout
        self.session = sx.make_session(self.dialect, self.conn_cfg, timeout)
        try:
            t0 = time.monotonic()
            self.session.open()
            if self.use_input:
                self.session.stage_table(self.input_table, self.in_cols)
            self.details["staging_ms"] += int((time.monotonic() - t0) * 1000)
        except Exception as exc:
            self.cleanup()
            raise self._fail(exc)

    def _fail(self, exc):
        err = exc if isinstance(exc, sx.SqlExecutionError) else (sx.classify(exc, self.dialect, self.conn_cfg) if not isinstance(exc, sx.SqlValidationError)
                                                                  else sx.SqlExecutionError("execution", "; ".join(exc.messages)))
        return sx.SqlExecutionError(err.category, f"[{self.id}] SQL execution failed ({err.category}): {err.message}")

    def consume(self, rows):
        self._start()
        self.details["input_rows"] += len(rows)
        if self.use_input:
            if self.mode == "managed" and self.details["input_rows"] > self.ctx["limit_rows"]:
                self.cleanup()
                raise ResourceLimit(f"[{self.id}] more than {self.ctx['limit_rows']} incoming rows for the managed SQL engine (it holds them in memory); "
                                    "filter earlier, use database mode, or raise settings.max_buffered_rows")
            t0 = time.monotonic()
            try:
                self.session.stage_rows(rows)
            except Exception as exc:
                self.cleanup()
                raise self._fail(exc)
            self.details["staging_ms"] += int((time.monotonic() - t0) * 1000)
        return Batch([], [], 0)

    def finish(self, batch_size):
        self._start()
        limit = self.limit if self.preview else None
        t0, returned = time.monotonic(), 0
        try:
            try:
                self.session.seal()
                text, args = sx.bind(self.sql_text, self.values, self.dialect)
                for names, rows in self.session.run(text, args, batch_size, limit):
                    if names != self.names:
                        raise sx.SqlExecutionError("execution", "the SQL now returns different columns than when it was validated (" + ", ".join(map(str, names)) + "); validate the mapping again")
                    if limit is not None and returned + len(rows) > limit:
                        rows = rows[:max(0, limit - returned)]
                        self.details["truncated"] = True
                    out = self._rows(names, rows)
                    returned += len(out)
                    if out:
                        yield out
                    if self.details.get("truncated"):
                        break
            except Exception as exc:
                raise self._fail(exc)
        finally:
            self.details["rows_returned"] = returned
            self.details["duration_ms"] = int((time.monotonic() - t0) * 1000)
            self.cleanup()

    def _rows(self, names, rows):
        if self.dialect == sx.MANAGED and self.types:
            kinds = [self.types.get(n) for n in names]
            return [dict(zip(names, (sx.result_value(v, k) for v, k in zip(r, kinds)))) for r in rows]
        return [dict(zip(names, r)) for r in rows]

    def cleanup(self):
        session, self.session = self.session, None
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    def balanced(self, st):
        return st["rows_in"] == self.details.get("input_rows", -1) and st["rows_out"] == self.details.get("rows_returned", -2)


SQL_OPS = {SqlTransformOp.kind: SqlTransformOp}
