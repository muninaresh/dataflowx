"""Stored Procedure (M38): calls a database stored procedure (or function) once for every incoming record and puts what comes back into the record.

    ORDER_ID  AMOUNT          call  sp_price(IN id, IN amount, OUT total)           ORDER_ID  AMOUNT  TOTAL
    5001      100       ->    one call per record, values bound as parameters  ->   5001      100     118.00

Streaming operator, one input, one output. For every record: the IN / INOUT values are taken from incoming fields, expressions or constants
(a NULL falls back to the parameter's default value), converted to the parameter's type, bound (never pasted into the statement), the routine is called,
and the OUT / INOUT / RETURN values (and optionally the rows of a result set) become columns of the output record.

Configuration (`config`) - see docs/STORED_PROCEDURE.md for the full reference
  connection        name of a database connection (PostgreSQL, MySQL / MariaDB: the connectors DataFlowX has)
  schema            schema (PostgreSQL) / database (MySQL); empty = public / the connection's database
  procedure         routine name;  signature = which overload (PostgreSQL);  routine_type = procedure | function
  parameters        rows described in sp_meta (name, direction, data_type, source, value, default_value, output_field, ...), in call order
  result_handling   off | rows;  result_columns = [{name, type}] of the set that is read;  result_set_index = which set (MySQL: 1..n; PostgreSQL: 1)
  empty_result      keep (the record continues with NULL result columns) | drop (the record is filtered out)
  timeout_seconds, on_error (fail | reject), transaction, retries, retry_delay_seconds, parameter_logging
  execution_mode (auto | call | select), binding_mode (position | name), metadata_check (fail | warn | off), preview_execution (rollback | skip)

Transactions (own connection, independent of the targets' transactions and of Transaction Control):
  commit_each_call   every call is committed when it succeeded; a failed call is rolled back alone (default)
  commit_at_end      one transaction for the run: committed after the targets committed, rolled back when the run fails
  rollback_at_end    the calls run, their effects are always rolled back (dry run; the outputs are real)
  autocommit         the procedure manages its own transactions; DataFlowX issues no commit / rollback and cannot undo anything
Data Preview never keeps a procedure's effects: it runs in a transaction that is rolled back (or is skipped: preview_execution = skip).
"""
import logging
import re
import time
from decimal import Decimal

from . import expression as ex
from . import sp_exec as X
from . import sp_meta as meta
from .ops import Batch, Op, SpecError
from .sp_meta import SpExecutionError, SpParameterError

LOG = logging.getLogger("dataflowx.storedproc")
MAX_DIAGNOSTICS = 10
MAX_ERROR_LOGS = 20
FATAL = ("object", "permission", "connection")        # every following record would fail the same way: stop instead of rejecting them all


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


class StoredProcedureOp(Op):
    kind = "stored_procedure"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.details, self.warnings = {}, []
        self.session = None
        self.routine = None
        self._seen = self._emitted = self._rejected = self._dropped = 0
        self._calls = self._ok = self._failed = self._retried = 0
        self._ms_total = self._ms_max = 0.0
        self._sets_max = self._rows_returned = 0
        self._errors_logged = 0
        self._diag = []
        self._outcome = "not_started"
        self._checked = False
        self._skip = False
        self.out_type_map = {}

    # ------------------------------------------------------------------ validation
    def _connection(self):
        name = self.config.get("connection")
        if not name:
            raise SpecError(f"[{self.id}] Stored Procedure validation: select a database connection")
        resolver = self.ctx.get("connections")
        if resolver is None:
            raise SpecError(f"[{self.id}] connection {name!r}: no connections are available in this run")
        try:
            cfg = resolver(name)
        except KeyError:
            raise SpecError(f"[{self.id}] connection {name!r} not found")
        except ValueError as exc:
            raise SpecError(f"[{self.id}] connection {name!r}: {exc}")
        dialect = cfg.get("type")
        if dialect not in meta.DIALECTS:
            raise SpecError(f"[{self.id}] Stored Procedure validation: connection {name!r} is type {dialect!r}; stored procedures are supported on "
                            f"{', '.join(meta.DIALECTS.values())} connections")
        return name, cfg, dialect

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        try:
            _name, cfg, dialect = self._connection()
        except SpecError as exc:
            msgs += exc.messages
            cfg, dialect = None, None
        self.cfg, self.dialect = cfg, dialect

        def choice(key, allowed, default, label):
            v = c.get(key, default)
            v = default if v is None else v
            if v not in allowed:
                msgs.append(f"{label} {v!r} is not supported: choose one of {', '.join(allowed)}")
                return default
            return v

        schema = c.get("schema") or (X.default_schema(dialect, cfg) if dialect else None)
        proc = c.get("procedure")
        if isinstance(proc, str) and proc.count(".") == 1 and not proc.startswith(".") and not proc.endswith("."):      # schema.name typed in the Procedure Name box
            q_schema, _, q_name = proc.partition(".")
            if c.get("schema") and str(c.get("schema")).lower() != q_schema.lower():
                msgs.append(f"the Procedure Name {proc!r} names the schema {q_schema!r} but the Schema setting is {c.get('schema')!r}: make them agree or leave one out")
            else:
                schema, proc = q_schema, q_name
        if schema is not None and not meta.IDENT.match(str(schema)):
            msgs.append(f"Schema {schema!r} is not a plain name (letters, digits, underscore, $; at most 63 characters)")
        if not proc:
            msgs.append("select or type the Procedure Name")
        elif not isinstance(proc, str) or not meta.IDENT.match(proc):
            msgs.append(f"Procedure Name {proc!r} is not a plain name (letters, digits, underscore, $; at most 63 characters): quoted or special names are not supported")
        rtype = choice("routine_type", meta.ROUTINE_TYPES, "procedure", "Routine Type")
        self.tx = choice("transaction", meta.TX_MODES, "commit_each_call", "Transaction Handling")
        self.on_error = choice("on_error", meta.ON_ERROR, "fail", "Error Handling")
        self.plog = choice("parameter_logging", meta.PARAM_LOGGING, "off", "Parameter Logging")
        exec_mode = choice("execution_mode", meta.EXEC_MODES, "auto", "Procedure Execution Mode")
        binding = choice("binding_mode", meta.BINDING_MODES, "position", "Parameter Binding Mode")
        self.meta_check = choice("metadata_check", meta.META_CHECKS, "fail", "Metadata Check")
        self.preview_exec = choice("preview_execution", meta.PREVIEW_EXEC, "rollback", "Data Preview Execution")
        self.result_handling = choice("result_handling", meta.RESULT_HANDLING, "off", "Result Set Processing")
        self.empty_result = choice("empty_result", meta.EMPTY_RESULT, "keep", "Empty Result Set")
        timeout = c.get("timeout_seconds", meta.DEFAULT_TIMEOUT_S)
        timeout = meta.DEFAULT_TIMEOUT_S if timeout is None else timeout
        if not _whole(timeout) or not 1 <= timeout <= meta.MAX_TIMEOUT_S:
            msgs.append(f"Execution Timeout must be a whole number of seconds from 1 to {meta.MAX_TIMEOUT_S} (got {timeout!r})")
            timeout = meta.DEFAULT_TIMEOUT_S
        retries, delay = c.get("retries", 0) or 0, c.get("retry_delay_seconds", 1)
        delay = 1 if delay is None else delay
        if not _whole(retries) or not 0 <= retries <= meta.MAX_RETRIES:
            msgs.append(f"Retries must be a whole number from 0 to {meta.MAX_RETRIES} (got {retries!r})")
            retries = 0
        if not _whole(delay) or not 0 <= delay <= meta.MAX_RETRY_DELAY_S:
            msgs.append(f"Retry Delay must be a whole number of seconds from 0 to {meta.MAX_RETRY_DELAY_S} (got {delay!r})")
            delay = 1
        self.timeout, self.retries, self.retry_delay = timeout, retries, delay
        sets_index = c.get("result_set_index", 1)
        sets_index = 1 if sets_index is None else sets_index
        if not _whole(sets_index) or sets_index < 1:
            msgs.append(f"Result Set Number must be a whole number from 1 (got {sets_index!r})")
            sets_index = 1
        if dialect == "postgres":
            if sets_index > 1:
                msgs.append("PostgreSQL returns at most one result set per call: set the Result Set Number to 1")
            if exec_mode == "call" and rtype == "function":
                msgs.append("a PostgreSQL function is called with SELECT, not CALL: set the Procedure Execution Mode to auto or select")
            if exec_mode == "select" and rtype == "procedure":
                msgs.append("a PostgreSQL procedure is called with CALL, not SELECT: set the Procedure Execution Mode to auto or call")
        elif dialect == "mysql":
            if binding == "name":
                msgs.append("MySQL / MariaDB can only bind parameters by position: set the Parameter Binding Mode to position")
            if exec_mode == "select" and rtype == "procedure":
                msgs.append("a MySQL procedure is called with CALL, not SELECT: set the Procedure Execution Mode to auto or call")
            if exec_mode == "call" and rtype == "function":
                msgs.append("a MySQL function is called with SELECT, not CALL: set the Procedure Execution Mode to auto or select")
        if self.tx == "autocommit" and self.retries:
            msgs.append("Retries need a call that can be undone: with the 'autocommit' transaction mode the procedure may already have committed part of its work. Set Retries to 0 or choose another transaction mode")

        params, fields_out, types = [], [], {}
        in_set = set(in_fields or [])
        raw = c.get("parameters")
        if raw is None:
            raw = []
        if not isinstance(raw, list):
            msgs.append("Procedure Parameters must be a list")
            raw = []
        if len(raw) > meta.MAX_PARAMS:
            msgs.append(f"a procedure can have at most {meta.MAX_PARAMS} parameters here (got {len(raw)})")
            raw = raw[:meta.MAX_PARAMS]
        seen_names, seen_out, returns = set(), {}, 0
        taken = {str(f).lower() for f in (in_fields or [])}
        self._plan = []
        for i, p0 in enumerate(raw, 1):
            if not isinstance(p0, dict):
                msgs.append(f"parameter {i} is not a valid parameter row")
                continue
            p = meta.normalize_param(p0)
            nm = p.get("name")
            label = f"parameter {nm!r}" if nm else f"parameter {i}"
            if not nm or not isinstance(nm, str) or not meta.IDENT.match(nm):
                msgs.append(f"{label}: the parameter name must be a plain name (letters, digits, underscore, $)")
                continue
            if nm.lower() in seen_names:
                msgs.append(f"{label} is listed twice")
                continue
            seen_names.add(nm.lower())
            d = p["direction"]
            if d not in meta.DIRECTIONS:
                msgs.append(f"{label}: direction {d!r} is not valid: choose IN, OUT, INOUT or RETURN")
                continue
            dt_problem = meta.check_data_type(dialect or "postgres", p.get("data_type"))
            if dt_problem:
                msgs.append(f"{label}: {dt_problem}")
                continue
            etype = meta.engine_type(dialect or "postgres", p["data_type"])
            p["_etype"] = etype
            if d == "return":
                returns += 1
                if returns > 1:
                    msgs.append("a routine has only one RETURN value")
                if rtype == "procedure":
                    msgs.append(f"{label}: a procedure has no RETURN value (only functions do): change the direction or the routine type")
            if d in ("in", "inout"):
                p["_default"], p["_getter"] = None, None
                src, val = p.get("source"), p.get("value")
                if src in (None, ""):
                    p["_getter"] = None
                elif src not in meta.SOURCES:
                    msgs.append(f"{label}: input mapping {src!r} is not valid: choose field, expression or constant")
                elif src == "field":
                    if not val or val not in in_set:
                        msgs.append(f"{label}: the input mapping {val!r} is not an incoming field" + (f" (incoming: {', '.join(sorted(in_set))})" if in_set else " (connect an input)"))
                    else:
                        p["_getter"] = ("field", val)
                elif src == "constant":
                    try:
                        p["_getter"] = ("constant", meta.to_param_value(val, etype, label))
                    except SpParameterError:
                        msgs.append(f"{label}: the constant cannot be converted to {etype}")
                else:
                    try:
                        ast = ex.parse(val)
                    except ex.ExpressionError as exc:
                        msgs.append(f"{label}: expression: {exc}")
                    else:
                        missing = sorted(ex.fields_in(ast) - in_set)
                        unknown = sorted(ex.params_in(ast) - set(self.ctx.get("params") or {}))
                        if missing:
                            msgs.append(f"{label}: the expression uses unknown field(s) {', '.join(missing)}")
                        elif unknown:
                            msgs.append(f"{label}: the expression uses undeclared parameter(s) {', '.join('$' + u for u in unknown)}")
                        else:
                            p["_getter"] = ("expression", ast)
                dv = p.get("default_value")
                if dv not in (None, ""):
                    try:
                        p["_default"] = meta.to_param_value(dv, etype, label)
                    except SpParameterError:
                        msgs.append(f"{label}: the default value cannot be converted to {etype}")
                if p.get("_getter") is None and p["_default"] is None and not p["nullable"] and not p.get("has_default"):
                    msgs.append(f"required {label} has no input mapping, no default value and is not nullable: map an incoming field, enter a constant or a default value")
            if d in ("out", "inout", "return"):
                of = p.get("output_field") or nm
                if not isinstance(of, str) or not meta.FIELD.match(of):
                    msgs.append(f"{label}: the output field name {of!r} is not valid (letters, digits, _; not starting with a digit)")
                elif of.lower() in taken:
                    msgs.append(f"{label}: the output field {of!r} has the same name as another field: rename it (an incoming field, another parameter or a result column)")
                else:
                    taken.add(of.lower())
                    p["_out"] = of
                    fields_out.append(of)
                    types[of] = etype
            params.append(p)
        res_cols = []
        raw_cols = c.get("result_columns") or []
        if not isinstance(raw_cols, list):
            msgs.append("Result Columns must be a list")
            raw_cols = []
        if self.result_handling == "rows":
            if not raw_cols:
                msgs.append("Result Set Processing is on but no result columns are defined: refresh the procedure's metadata, use 'Detect result set', or add the columns by hand")
            seen_cols, seen_out = set(), set()
            for col in raw_cols[:meta.MAX_RESULT_COLUMNS]:
                cn = col.get("name") if isinstance(col, dict) else None
                ct = (col.get("type") if isinstance(col, dict) else None) or "string"
                if not cn or not isinstance(cn, str) or not meta.FIELD.match(cn):
                    msgs.append(f"result column {cn!r}: the name is not valid (letters, digits, _; not starting with a digit)")
                    continue
                if cn.lower() in seen_cols:
                    msgs.append(f"result column {cn!r} is listed twice")
                    continue
                if ct not in ("string", "integer", "decimal", "float", "boolean", "date", "timestamp"):
                    msgs.append(f"result column {cn!r}: datatype {ct!r} is not valid")
                    continue
                seen_cols.add(cn.lower())
                of = col.get("output_field") or cn
                if not isinstance(of, str) or not meta.FIELD.match(of):
                    msgs.append(f"result column {cn!r}: the output field name {of!r} is not valid (letters, digits, _; not starting with a digit)")
                    continue
                if of.lower() in taken:
                    msgs.append(f"result column {cn!r}: the output field {of!r} has the same name as an incoming field, an output parameter or another result column: give it another output field name")
                    continue
                taken.add(of.lower())
                res_cols.append((cn, ct, of))
                types[of] = ct
        if msgs:
            raise SpecError([m if m.startswith("[") else f"[{self.id}] {m}" for m in dict.fromkeys(msgs)])
        self.schema = schema
        self.proc, self.rtype = proc, rtype
        self.params_cfg = params
        self.res_cols = res_cols
        self.routine = X.Routine(schema, proc, rtype, params, exec_mode, binding, [(n, t) for n, t, _o in res_cols], sets_index)
        self.out_type_map = {**{f: t for f, t in (getattr(self, "upstream_types", None) or {}).items() if f in (in_fields or [])}, **types}
        self.names = list(in_fields) + fields_out + [of for _n, _t, of in res_cols]
        self._refresh_details("not_started")
        return list(self.names)

    # ------------------------------------------------------------------ designer facts (read only)
    def designer_meta(self):
        """What the designer shows about the routine before a run: does it exist, did its signature change since the parameters were saved."""
        if self.routine is None or self.cfg is None:
            return None
        info = {"dialect": self.dialect, "schema": self.schema, "procedure": self.proc, "transaction": self.tx}
        try:
            m = X.describe(self.dialect, self.cfg, self.schema, self.proc, self.config.get("signature") or None)
            info.update(connected=True, exists=True, routine_type=m["routine_type"], result_sets_known=m["result_sets_known"], drift=self._drift(m))
        except ValueError as exc:
            info.update(connected=True, exists=False, error=str(exc))
        except Exception as exc:
            info.update(connected=False, error=X.classify(exc, self.dialect, self.cfg).message)
        return info

    def _drift(self, m):
        """Differences between the saved parameters and the database's: a list of readable sentences (empty = the same)."""
        db = [p for p in m["parameters"] if p["direction"] != "return"]
        mine = [p for p in self.params_cfg if p["direction"] != "return"]
        out = []
        if len(db) != len(mine):
            out.append(f"the database routine has {len(db)} parameter(s), the mapping has {len(mine)}")
        for a, b in zip(db, mine):
            if a["name"].lower() != b["name"].lower():
                out.append(f"parameter {b['name']!r} is called {a['name']!r} in the database")
            elif a["direction"] != b["direction"]:
                out.append(f"parameter {b['name']!r} is {a['direction'].upper()} in the database but {b['direction'].upper()} in the mapping")
        if (m["routine_type"] == "function") != (self.rtype == "function"):
            out.append(f"the database routine is a {m['routine_type']} but the mapping calls a {self.rtype}")
        return out

    # ------------------------------------------------------------------ run
    def _open(self):
        if self.session is not None or self._skip:
            return
        preview = bool(self.ctx.get("preview"))
        if preview and (self.preview_exec == "skip" or self.tx == "autocommit"):
            self._skip = True
            self.warnings.append("Data Preview did not call the procedure: " + (
                "its preview execution is set to skip" if self.preview_exec == "skip" else "it manages its own transactions (autocommit), so a call cannot be rolled back")
                + ". The output columns are shown with NULL values.")
            self._outcome = "preview_skipped"
            return
        self._check_metadata()
        self.eff_tx = "rollback_at_end" if preview else self.tx
        try:
            self.session = X.Session(self.dialect, self.cfg, self.timeout, autocommit=(self.eff_tx == "autocommit")).open()
        except Exception as exc:
            err = X.classify(exc, self.dialect, self.cfg)
            LOG.error("storedproc node=%s mapping=%s procedure=%s status=connect_failed category=%s %s", self.id, self.ctx.get("mapping_id"), self.routine.qualified, err.category, err.message)
            raise SpExecutionError("connection", f"[{self.id}] cannot connect for {self.routine.qualified}: {err.message}") from None
        self._outcome = "running"
        LOG.info("storedproc node=%s mapping=%s procedure=%s dialect=%s transaction=%s timeout=%ss on_error=%s preview=%s params=%s", self.id, self.ctx.get("mapping_id"),
                 self.routine.qualified, self.dialect, self.eff_tx, self.timeout, self.on_error, preview, self._param_meta_text())

    def _param_meta_text(self):
        return ", ".join(f"{p['name']}:{p['direction'].upper()}:{p['data_type']}" for p in self.params_cfg)

    def _check_metadata(self):
        if self.meta_check == "off" or self._checked:
            return
        self._checked = True
        try:
            m = X.describe(self.dialect, self.cfg, self.schema, self.proc, self.config.get("signature") or None)
        except ValueError as exc:
            raise SpExecutionError("object", f"[{self.id}] {exc}") from None
        except Exception as exc:
            err = X.classify(exc, self.dialect, self.cfg)
            raise SpExecutionError(err.category, f"[{self.id}] cannot read the metadata of {self.routine.qualified}: {err.message}") from None
        drift = self._drift(m)
        if drift:
            text = f"[{self.id}] the saved parameters of {self.routine.qualified} no longer match the database: " + "; ".join(drift) + ". Refresh the procedure metadata in the designer"
            if self.meta_check == "fail":
                raise SpExecutionError("parameter", text)
            self.warnings.append(text[text.index("] ") + 2:])

    def _value(self, p, row):
        g, v = p.get("_getter"), None
        if g is not None:
            kind, what = g
            if kind == "field":
                v = row.get(what)
            elif kind == "constant":
                v = what
            else:
                try:
                    v = ex.evaluate(what, row, self.ctx.get("params") or {})
                except ex.EvalError as exc:
                    raise SpParameterError(f"parameter {p['name']}: the expression failed: {exc}") from None
        if v is not None:
            v = meta.to_param_value(v, p["_etype"], f"parameter {p['name']}")
        if v is None and p.get("_default") is not None:
            v = p["_default"]
        if v is None and g is None and p.get("has_default") and self.dialect == "postgres":
            return X.DB_DEFAULT
        if v is None and not p["nullable"]:
            raise SpParameterError(f"parameter {p['name']} is required (not nullable) but has no value for this record")
        return v

    def _values(self, row):
        return {p["name"]: self._value(p, row) for p in self.params_cfg if p["direction"] in ("in", "inout")}

    def _diag_text(self, values):
        if self.plog == "off":
            return None
        parts = []
        for p in self.params_cfg:
            if p["direction"] not in ("in", "inout"):
                parts.append(f"{p['name']}:{p['direction'].upper()}")
            elif self.plog == "metadata":
                v = values.get(p["name"])
                parts.append(f"{p['name']}:{p['direction'].upper()}:{p['data_type']}={'NULL' if v is None else 'set'}")
            else:
                parts.append(f"{p['name']}={meta.loggable(p, values.get(p['name']))}")
        return ", ".join(parts)

    def _call(self, values):
        attempts = 0
        while True:
            t0 = time.perf_counter()
            try:
                res = self.session.call(self.routine, values)
                ms = (time.perf_counter() - t0) * 1000
                self._ms_total += ms
                self._ms_max = max(self._ms_max, ms)
                return res
            except SpExecutionError as err:
                self._ms_total += (time.perf_counter() - t0) * 1000
                lost = err.category in ("connection",) or (err.category == "timeout" and self.dialect == "mysql")
                if lost and self.eff_tx == "commit_each_call":
                    try:
                        self.session.reopen()
                        lost = False
                    except Exception:
                        pass
                retryable = err.category == "deadlock" or (err.category == "connection" and self.eff_tx == "commit_each_call" and not lost)
                if retryable and attempts < self.retries:
                    attempts += 1
                    self._retried += 1
                    LOG.warning("storedproc node=%s procedure=%s retry %s/%s after %s: %s", self.id, self.routine.qualified, attempts, self.retries, err.category, err.message)
                    if self.retry_delay:
                        time.sleep(self.retry_delay)
                    continue
                if lost:
                    err.broken = True
                raise

    def _fail(self, row, code, err, rejected):
        """One record failed: reject it or stop the run, as on_error says (structural errors always stop the run)."""
        self._failed += 1
        if self._errors_logged < MAX_ERROR_LOGS:
            self._errors_logged += 1
            LOG.warning("storedproc node=%s mapping=%s procedure=%s status=failed code=%s category=%s %s", self.id, self.ctx.get("mapping_id"), self.routine.qualified,
                        code, getattr(err, "category", "parameter"), str(err))
        category = getattr(err, "category", "parameter")
        broken = getattr(err, "broken", False)
        if category in FATAL or broken or self.on_error == "fail":
            self._outcome = "failed"
            self._refresh_details("failed")
            raise SpExecutionError(category, f"[{self.id}] {self.routine.qualified}: {err}" if not str(err).startswith("[") else str(err)) from None
        rejected.append((row, code, str(err)))
        self._rejected += 1

    def process(self, rows):
        out, rejected = [], []
        if rows:
            self._open()                                      # lazily: no records, no connection (and no metadata check)
        for row in rows:
            self._seen += 1
            if self._skip:
                out.append(self._merge(row, {}, None, skipped=True))
                self._emitted += 1
                continue
            try:
                values = self._values(row)
            except SpParameterError as exc:
                self._fail(row, "SP_PARAMETER_ERROR", exc, rejected)
                continue
            self._calls += 1
            diag = self._diag_text(values)
            try:
                res = self._call(values)
            except SpExecutionError as err:
                if diag and len(self._diag) < MAX_DIAGNOSTICS:
                    self._diag.append(f"FAILED ({err.category}) {diag}")
                self._fail(row, "SP_ERROR_" + err.category.upper(), err, rejected)
                continue
            if self.eff_tx == "commit_each_call":
                try:
                    self.session.commit()
                except Exception as exc:
                    self._fail(row, "SP_ERROR_COMMIT", X.classify(exc, self.dialect, self.cfg), rejected)
                    continue
            self._ok += 1
            self._sets_max = max(self._sets_max, len(res.sets))
            if diag:
                LOG.info("storedproc node=%s procedure=%s call %s: %s", self.id, self.routine.qualified, self._calls, diag)
                if len(self._diag) < MAX_DIAGNOSTICS:
                    self._diag.append(diag)
            try:
                made = self._build(row, res)
            except SpExecutionError as err:
                self._fail(row, "SP_ERROR_RESULT", err, rejected)
                continue
            if not made:
                self._dropped += 1
            out.extend(made)
            self._emitted += len(made)
        self._refresh_details("in_progress")
        return Batch(out, rejected, self._dropped_now())

    def _dropped_now(self):
        """Records dropped by this batch (empty result + drop): handed to the runner once."""
        d = self._dropped - getattr(self, "_dropped_reported", 0)
        self._dropped_reported = self._dropped
        return d

    def _merge(self, row, outs, result_row, skipped=False):
        o = dict(row)
        for p in self.params_cfg:
            if "_out" in p:
                v = None if skipped else outs.get(p["name"])
                o[p["_out"]] = None if skipped else meta.convert_result(v, p["_etype"])
        for n, _t, of in self.res_cols:
            o[of] = None if result_row is None else result_row.get(n)
        return o

    def _build(self, row, res):
        outs = res.outputs
        if self.result_handling != "rows":
            return [self._merge(row, outs, None)]
        idx = self.routine.result_set_index
        if len(res.sets) < idx:
            data = []
        else:
            cols, rws = res.sets[idx - 1]
            names = {str(n).lower(): i for i, (n, _t) in enumerate(cols)}
            missing = [n for n, _t, _o in self.res_cols if n.lower() not in names]
            if missing:
                raise SpExecutionError("result", f"result set {idx} has the columns [{', '.join(n for n, _t in cols)}] but the mapping expects "
                                       f"[{', '.join(n for n, _t, _o in self.res_cols)}]: missing {', '.join(missing)}. Refresh the result set metadata")
            data = []
            for r in rws:
                data.append({n: meta.convert_result(r[names[n.lower()]], t) for n, t, _o in self.res_cols})
        self._rows_returned += len(data)
        if not data:
            return [self._merge(row, outs, None)] if self.empty_result == "keep" else []
        return [self._merge(row, outs, rr) for rr in data]

    # ------------------------------------------------------------------ end of the run
    def finish_run(self, success):
        """Called by the runner once, after the targets decided: commit (or roll back) what the transaction mode asks for."""
        if self.session is None:
            return
        mode = self.eff_tx
        try:
            if mode == "commit_at_end":
                if success:
                    self.session.commit()
                    self._outcome = "committed"
                else:
                    self.session.rollback()
                    self._outcome = "rolled_back"
            elif mode == "rollback_at_end":
                self.session.rollback()
                self._outcome = "rolled_back"
            elif mode == "commit_each_call":
                self.session.rollback()                       # nothing pending: every successful call was committed, a failed one rolled back
                self._outcome = "committed_per_call" if success else "committed_per_call_run_failed"
            else:
                self._outcome = "autocommit"
        except Exception as exc:
            self._outcome = "commit_failed" if success else "rollback_failed"
            self._refresh_details("failed")
            raise SpExecutionError("execution", f"[{self.id}] {self.routine.qualified}: the transaction could not be {'committed' if success else 'rolled back'}: "
                                   f"{X.classify(exc, self.dialect, self.cfg).message}") from None
        finally:
            self._refresh_details("completed" if success else "failed")

    def cleanup(self):
        try:
            if self.session is not None:
                if self._outcome in ("running", "not_started"):          # finish_run was not reached: undo what is pending
                    self.session.rollback()
                    self._outcome = "rolled_back" if self.eff_tx != "commit_each_call" else "committed_per_call_run_failed"
                self.session.close()
        except Exception as exc:
            LOG.warning("storedproc node=%s: closing the connection failed (%s)", self.id, type(exc).__name__)
        finally:
            self.session = None
            self._refresh_details("completed" if self._failed == 0 else self.details.get("status", "completed"))
            if self._calls:
                LOG.info("storedproc node=%s mapping=%s procedure=%s status=%s calls=%s ok=%s failed=%s retried=%s total_ms=%.0f outcome=%s", self.id, self.ctx.get("mapping_id"),
                         self.routine.qualified, self.details.get("status"), self._calls, self._ok, self._failed, self._retried, self._ms_total, self._outcome)

    def _refresh_details(self, status):
        d = {"procedure": self.routine.qualified if self.routine else None, "dialect": self.dialect, "routine_type": self.rtype, "transaction": getattr(self, "eff_tx", self.tx),
             "calls": self._calls, "succeeded": self._ok, "failed": self._failed, "retried": self._retried, "status": status, "outcome": self._outcome,
             "duration_ms": round(self._ms_total), "max_call_ms": round(self._ms_max), "result_sets_returned": self._sets_max, "result_rows": self._rows_returned}
        if self.ctx.get("preview"):
            d["preview"] = True
        if self._diag:
            d["diagnostics"] = list(self._diag)
        self.details = d

    def balanced(self, st):
        return st["rows_in"] == self._seen and st["rows_out"] == self._emitted and st["rejected"] == self._rejected and st["filtered"] == self._dropped


STOREDPROC_OPS = {StoredProcedureOp.kind: StoredProcedureOp}
