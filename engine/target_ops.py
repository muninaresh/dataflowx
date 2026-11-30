"""Target-level operation handling ("Data Driven" targets).

This module holds the *logical* contract and is shared by every connector and, later, every execution engine:

  * the operation vocabulary (INSERT, UPDATE, UPSERT, DELETE, REJECT) and the DF_* expression constants
  * parsing and validation of a target's ``operation`` configuration
  * classification of each incoming row (expression -> operation), key checks, duplicate-key policy
  * ordering of the operations inside a batch
  * an orchestrator (OperationRuntime) that applies the operations through small connector primitives,
    with row-level error isolation, bounded retries, unmatched-record policies and statistics

Design rules
  * The operation is decided AT THE TARGET. Upstream transformations never carry operation metadata, so none can be
    lost or leaked. Inside the target the operation travels next to the row (as an (operation, row) pair), never as a
    key of the row dict, so ``_df_operation`` cannot reach a target column.
  * The operation expression is an ordinary DataFlowX expression. DF_INSERT and friends are bound to their text
    values when the expression is parsed (the AST gets literal nodes); there is no second expression language.
  * Nothing here knows SQL. A connector implements the primitives listed in OperationRuntime.
"""
import time
from dataclasses import dataclass, field

from . import expression as ex

OPERATIONS = ("INSERT", "UPDATE", "UPSERT", "DELETE", "REJECT")
OP_CONSTANTS = {f"DF_{name}": name for name in OPERATIONS}
MODES = ("insert", "update", "upsert", "delete", "data_driven")
MODE_OP = {"insert": "INSERT", "update": "UPDATE", "upsert": "UPSERT", "delete": "DELETE"}
KEYED = ("UPDATE", "UPSERT", "DELETE")
UNMATCHED_POLICIES = ("reject", "ignore_warn", "count")
INVALID_POLICIES = ("reject", "fail")
DUPLICATE_POLICIES = ("reject", "first_wins", "last_wins", "connector")
ORDERINGS = ("auto", "arrival")
RESERVED_PREFIX = "_df_"
SETTINGS = {"enabled", "mode", "expression", "keys", "update_keys", "upsert_keys", "delete_keys", "update_columns",
            "update_null_values", "unmatched_update", "unmatched_delete", "invalid_operation", "duplicate_key",
            "ordering", "batch_size", "commit_interval", "max_retries"}

# row-level error codes -> category shown in the reject file and the monitor
CATEGORIES = {
    "INVALID_OPERATION": "Invalid operation",
    "MISSING_KEY": "Missing key",
    "NULL_KEY": "Null key",
    "DUPLICATE_KEY": "Duplicate key",
    "CONSTRAINT_VIOLATION": "Target constraint violation",
    "UPDATE_NOT_FOUND": "Update record not found",
    "DELETE_NOT_FOUND": "Delete record not found",
    "EXPRESSION_ERROR": "Expression evaluation failure",
    "UNSUPPORTED_OPERATION": "Unsupported connector operation",
    "DB_EXECUTION_FAILURE": "Database execution failure",
    "OPERATION_REJECT": "Rejected by the operation expression",
}

CAPABILITY_KEYS = ("insert", "update", "upsert", "delete", "data_driven", "bulk_insert", "native_upsert",
                   "transactions", "batch", "row_level_errors", "update_null_preservation")
NO_CAPABILITIES = {k: False for k in CAPABILITY_KEYS}


class OperationFailure(RuntimeError):
    """The mapping must stop (fail-fast policy, or a database failure that cannot be isolated to one row)."""


def is_active(raw):
    """config.operation is in force unless it is switched off (enabled: false keeps the user's settings but uses the old load strategy)."""
    return raw is not None and not (isinstance(raw, dict) and raw.get("enabled") is False)


def category_of(code):
    return CATEGORIES.get(code, code)


# ----------------------------------------------------------------------------- the operation expression
def _bind(node):
    """Replace DF_* constants by their text values. Everything else is rebuilt unchanged."""
    kind = node[0]
    if kind == "field" and node[1] in OP_CONSTANTS:
        return ("lit", OP_CONSTANTS[node[1]])
    if kind == "un":
        return ("un", node[1], _bind(node[2]))
    if kind == "bin":
        return ("bin", node[1], _bind(node[2]), _bind(node[3]))
    if kind == "isnull":
        return ("isnull", _bind(node[1]), node[2])
    if kind == "call":
        return ("call", node[1], [_bind(a) for a in node[2]])
    return node


def _leaves(node, out):
    """The possible results of an expression, following the functions that merely choose between their arguments."""
    if node[0] == "call":
        name, args = node[1], node[2]
        if name == "IIF":
            _leaves(args[1], out)
            _leaves(args[2], out)
            return
        if name == "COALESCE":
            for a in args:
                _leaves(a, out)
            return
        if name == "NULLIF":
            _leaves(args[0], out)
            return
    out.append(node)


def analyze_expression(text, in_fields, params):
    """Check an operation expression. Returns (ast, operations it can return, may return other values, errors).

    Static errors: bad syntax, unknown fields or parameters, and a result that can never be an operation
    (a literal NULL, number or other text). A result that depends on data (a field or a function) is allowed and
    checked for every row at run time; ``dynamic`` tells the caller that any operation may appear."""
    errors = []
    try:
        ast = ex.parse(text)
    except ex.ExpressionError as exc:
        return None, set(), False, [f"operation expression: {exc}"]
    bound = _bind(ast)
    for name in sorted(ex.fields_in(bound) - set(in_fields)):
        hint = f" (operation constants are upper case: {', '.join(OP_CONSTANTS)})" if name.upper() in OP_CONSTANTS else ""
        errors.append(f"operation expression uses unknown field {name!r}{hint}")
    errors += [f"operation expression uses undeclared parameter ${p}" for p in sorted(ex.params_in(bound) - set(params))]
    leaves, found, dynamic = [], set(), False
    _leaves(bound, leaves)
    for leaf in leaves:
        if leaf[0] == "lit":
            v = leaf[1]
            if v is None:
                errors.append("operation expression can return NULL: a NULL operation is never treated as Insert; use DF_REJECT instead")
            elif isinstance(v, str) and v in OPERATIONS:
                found.add(v)
            else:
                errors.append(f"operation expression can return {v!r}, which is not an operation; allowed: {', '.join(OP_CONSTANTS)}")
        else:
            dynamic = True
    return bound, found, dynamic, errors


# ----------------------------------------------------------------------------- configuration
@dataclass
class OperationConfig:
    mode: str = "insert"
    expression: str = None
    ast: tuple = None
    needed: frozenset = frozenset()          # operations that can occur (decides which keys are required)
    dynamic: bool = False
    keys: dict = field(default_factory=dict)            # operation -> key TARGET columns
    key_sources: dict = field(default_factory=dict)     # operation -> the incoming fields that feed them
    update_cols: dict = field(default_factory=dict)     # operation -> TARGET columns that may change
    update_null_values: bool = False
    unmatched_update: str = "reject"
    unmatched_delete: str = "reject"
    invalid_operation: str = "reject"
    duplicate_key: str = "reject"
    ordering: str = "auto"
    batch_size: int = 1000
    commit_interval: int = 0
    max_retries: int = 2


def _names(raw, label, errors):
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        errors.append(f"operation.{label} must be a list of column names")
        return None
    dup = sorted({x for x in raw if raw.count(x) > 1})
    if dup:
        errors.append(f"operation.{label} lists {', '.join(map(repr, dup))} more than once")
    return raw


def _whole(raw, key, default, low, errors):
    v = raw.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or v < low:
        errors.append(f"operation.{key} must be a whole number of at least {low}")
        return default
    return v


def parse_operation(raw, *, in_fields, mapping, params, caps):
    """Validate config.operation for a target whose column mapping is ``mapping`` ([{target, source}]).
    Returns (OperationConfig, warnings). Raises ValueError(list of messages) when the configuration is invalid."""
    errors, warnings = [], []
    if not isinstance(raw, dict):
        raise ValueError(["config.operation must be an object"])
    if "enabled" in raw and not isinstance(raw["enabled"], bool):
        errors.append("operation.enabled must be true or false")
    errors += [f"operation: unknown setting {k!r}; known settings: {', '.join(sorted(SETTINGS))}" for k in sorted(set(raw) - SETTINGS)]
    cfg = OperationConfig()
    mode = raw.get("mode", "insert")
    if mode not in MODES:
        raise ValueError(errors + [f"operation.mode must be one of {MODES}"])
    cfg.mode = mode
    targets = [m.get("target") for m in mapping]
    source_of = {m.get("target"): m.get("source") for m in mapping}

    for label, key, allowed in (("unmatched_update", "unmatched_update", UNMATCHED_POLICIES), ("unmatched_delete", "unmatched_delete", UNMATCHED_POLICIES),
                                ("invalid_operation", "invalid_operation", INVALID_POLICIES), ("duplicate_key", "duplicate_key", DUPLICATE_POLICIES),
                                ("ordering", "ordering", ORDERINGS)):
        v = raw.get(key, getattr(cfg, key))
        if v not in allowed:
            errors.append(f"operation.{label} must be one of {allowed}")
        else:
            setattr(cfg, key, v)
    cfg.batch_size = _whole(raw, "batch_size", 1000, 1, errors)
    cfg.commit_interval = _whole(raw, "commit_interval", 0, 0, errors)
    cfg.max_retries = _whole(raw, "max_retries", 2, 0, errors)
    if cfg.max_retries > 5:
        errors.append("operation.max_retries must be at most 5 (retries are bounded)")
    if not isinstance(raw.get("update_null_values", False), bool):
        errors.append("operation.update_null_values must be true or false")
    cfg.update_null_values = raw.get("update_null_values", False) is True

    # reserved names: internal metadata must never be a business column
    for m in mapping:
        for name in (m.get("source"), m.get("target")):
            if isinstance(name, str) and name.lower().startswith(RESERVED_PREFIX):
                errors.append(f"column {name!r}: names starting with {RESERVED_PREFIX!r} are reserved for internal operation metadata")
    if mode == "data_driven":
        errors += [f"incoming field {f!r} has the name of an operation constant: rename it upstream" for f in in_fields if f in OP_CONSTANTS]

    # which operations can occur?
    if mode == "data_driven":
        text = raw.get("expression")
        if not isinstance(text, str) or not text.strip():
            errors.append("Data Driven needs operation.expression (it decides the operation of every row)")
            needed, dynamic = set(), False
        else:
            ast, found, dynamic, problems = analyze_expression(text, in_fields, params)
            errors += problems
            cfg.expression, cfg.ast = text, ast
            needed = set(found)
            if dynamic:
                needed |= set(OPERATIONS) - {"REJECT"}
                warnings.append("the operation expression returns values read from data, not only DF_* constants: every row is checked at run time and "
                                "a value that is not an operation is handled by the Invalid Operation policy")
        cfg.dynamic = dynamic
    else:
        needed = {MODE_OP[mode]}
        if raw.get("expression"):
            warnings.append("operation.expression is ignored unless the mode is Data Driven")
    cfg.needed = frozenset(needed)

    # capabilities
    if not caps.get(mode if mode != "data_driven" else "data_driven"):
        errors.append(f"this target cannot do {mode.replace('_', ' ').title()}: its connector supports "
                      f"{', '.join(k.replace('_', ' ') for k in ('insert', 'update', 'upsert', 'delete', 'data_driven') if caps.get(k)) or 'nothing'}")
    else:
        for op in sorted(needed):
            need = op.lower()
            if op != "REJECT" and not caps.get(need):
                errors.append(f"this target's connector cannot do {op.title()}")
        if "UPSERT" in needed and not caps.get("native_upsert"):
            warnings.append("this connector has no native upsert: Upsert runs as update-then-insert, which is NOT atomic. Two runs writing the same "
                            "new key at the same moment can collide (the loser retries the update once); incoming duplicates inside a batch are handled by the duplicate-key policy")
        if not cfg.update_null_values and ({"UPDATE", "UPSERT"} & needed) and not caps.get("update_null_preservation"):
            errors.append("this connector cannot keep existing values when the incoming value is NULL: enable operation.update_null_values or use another connector")

    # keys
    shared = _names(raw.get("keys"), "keys", errors)
    for op in KEYED:
        specific = _names(raw.get(f"{op.lower()}_keys"), f"{op.lower()}_keys", errors)
        keys = specific if specific else (shared or [])
        if op in needed:
            if not keys:
                errors.append(f"{op.title()} needs key columns: set operation.{op.lower()}_keys (or operation.keys to share one list)")
            for k in keys:
                if k not in source_of:
                    errors.append(f"{op.title()} key column {k!r} is not among the mapped target columns")
            if len(set(keys)) == len(keys) and all(k in source_of for k in keys):
                cfg.keys[op] = list(keys)
                cfg.key_sources[op] = [source_of[k] for k in keys]
    # update columns
    chosen = _names(raw.get("update_columns"), "update_columns", errors)
    if chosen:
        errors += [f"update column {c!r} is not among the mapped target columns" for c in chosen if c not in source_of]
    for op in ("UPDATE", "UPSERT"):
        if op not in needed or op not in cfg.keys:
            continue
        keys = set(cfg.keys[op])
        clash = sorted(keys & set(chosen or []))
        if clash:
            errors.append(f"{op.title()} cannot update key column(s) {', '.join(map(repr, clash))}: the incoming key value is also the value used to find the row")
        cols = [c for c in (chosen if chosen else targets) if c not in keys and c in source_of]
        if not cols:
            errors.append(f"{op.title()} has no column to update: map at least one non-key column"
                          + (" (or choose update columns)" if chosen else ""))
        cfg.update_cols[op] = cols
    if not errors and cfg.commit_interval and cfg.commit_interval < cfg.batch_size:
        warnings.append("operation.commit_interval is smaller than operation.batch_size: commits happen after whole batches, never inside one")
    if errors:
        raise ValueError(errors)
    return cfg, warnings


def key_advice(opcfg, nullable, unique):
    """Advice, never errors. ``nullable``: {column: bool}. ``unique``: column lists covered by a unique index, or None when unknown."""
    out = []
    for op, keys in sorted(opcfg.keys.items()):
        loose = [k for k in keys if nullable.get(k)]
        if loose:
            out.append(f"{op.title()} key column(s) {', '.join(map(repr, loose))} are nullable in the target: rows with a NULL key are rejected")
        if unique is not None and not any(set(u) <= set(keys) for u in unique):
            out.append(f"{op.title()} keys ({', '.join(keys)}) are not covered by a unique index or primary key of the target: a key may match several rows"
                       + (" and Upsert will not find the existing row" if op == "UPSERT" else ""))
    return out


def validate_file_target(raw, kind):
    """File targets support Insert only: they cannot update or delete a row, and are never made to pretend they can."""
    if not is_active(raw):
        return []
    if not isinstance(raw, dict):
        return ["config.operation must be an object"]
    mode = raw.get("mode", "insert")
    if mode != "insert":
        return [f"{kind} cannot do {str(mode).replace('_', ' ').title()}: file targets support Insert only (append or replace the file). "
                f"Update, Upsert, Delete and Data Driven need a database target"]
    return []


# ----------------------------------------------------------------------------- classification
def _norm_key(row, columns):
    out = []
    for c in columns:
        v = row.get(c)
        if v is None:
            return None
        out.append((ex._category(v), v))
    return tuple(out)


def _short(v):
    text = repr(v)
    return text if len(text) <= 40 else text[:37] + "..."


@dataclass
class Prepared:
    segments: list = field(default_factory=list)   # [(operation, [rows])] in execution order
    rejects: list = field(default_factory=list)    # [(row, code, message, extras)]
    ignored: int = 0                               # rows intentionally not applied (first/last wins losers)
    counts: dict = field(default_factory=dict)


def _bump(d, k, n=1):
    d[k] = d.get(k, 0) + n


def prepare_batch(rows, cfg, params):
    """Decide the operation of every row, validate it, apply the duplicate-key policy and order the work.
    Pure function of (rows, configuration): the same input always gives the same segments."""
    prep, items = Prepared(), []
    c = prep.counts

    def reject(row, code, message, op):
        prep.rejects.append((row, code, message, {"operation": op, "category": category_of(code)}))

    for row in rows:
        if cfg.mode == "data_driven":
            try:
                raw = ex.evaluate(cfg.ast, row, params)
            except ex.EvalError as exc:
                _bump(c, "expression_failures")
                if cfg.invalid_operation == "fail":
                    raise OperationFailure(f"operation expression failed: {exc} (invalid_operation policy is 'fail')")
                reject(row, "EXPRESSION_ERROR", f"operation expression failed: {exc}", None)
                continue
            if raw is None:
                op, why = None, "the operation expression returned NULL (a NULL operation is never treated as Insert)"
            elif isinstance(raw, str) and raw in OPERATIONS:
                op, why = raw, None
            else:
                op, why = None, f"the operation expression returned {_short(raw)}, which is not an operation"
            if op is None:
                _bump(c, "invalid_operation")
                if cfg.invalid_operation == "fail":
                    raise OperationFailure(f"{why} (invalid_operation policy is 'fail')")
                reject(row, "INVALID_OPERATION", why, None)
                continue
        else:
            op = MODE_OP[cfg.mode]
        if op == "REJECT":
            _bump(c, "operation_rejects")
            prep.rejects.append((row, "OPERATION_REJECT", "row rejected by the operation expression (DF_REJECT)",
                                 {"operation": "REJECT", "category": category_of("OPERATION_REJECT"), "deliberate": True}))
            continue
        if op in KEYED:
            problem = None
            for name in cfg.key_sources[op]:
                if name not in row:
                    problem = ("MISSING_KEY", f"key field {name!r} is missing from the row")
                    break
                if row[name] is None:
                    problem = ("NULL_KEY", f"key field {name!r} is NULL")
                    break
            if problem:
                _bump(c, "missing_key" if problem[0] == "MISSING_KEY" else "null_key")
                reject(row, problem[0], f"{op.title()}: {problem[1]}", op)
                continue
        items.append((op, row))

    if cfg.duplicate_key != "connector":
        groups = {}
        for i, (op, row) in enumerate(items):
            if op in KEYED:
                groups.setdefault((op, _norm_key(row, cfg.key_sources[op])), []).append(i)
        drop = set()
        for (op, _), idx in groups.items():
            if len(idx) < 2:
                continue
            cols = ", ".join(cfg.keys[op])
            if cfg.duplicate_key == "reject":      # ambiguous: no row is chosen arbitrarily, every occurrence is rejected
                for i in idx:
                    reject(items[i][1], "DUPLICATE_KEY", f"{op.title()}: the key ({cols}) occurs {len(idx)} times in this batch", op)
                drop.update(idx)
                _bump(c, "duplicate_key", len(idx))
            else:                                   # the winner is chosen by arrival order within the batch
                losers = idx[1:] if cfg.duplicate_key == "first_wins" else idx[:-1]
                drop.update(losers)
                prep.ignored += len(losers)
                _bump(c, "duplicate_key", len(losers))
        items = [it for i, it in enumerate(items) if i not in drop]
    prep.segments = plan_segments(items, cfg)
    return prep


def plan_segments(items, cfg):
    """Order of execution. Arrival order is always correct. When every keyed operation in the batch uses the same
    key columns and no key is used by two different operations, the operations touch different rows, so they are
    grouped by operation (INSERT, UPDATE, UPSERT, DELETE) and each group runs as one batch."""
    if not items:
        return []
    present = {op for op, _ in items}
    keyed = present & set(KEYED)
    if len(present) > 1 and cfg.ordering == "auto" and keyed and len({tuple(cfg.keys[op]) for op in keyed}) == 1:
        sources = cfg.key_sources[next(iter(keyed))]
        seen, clash = {}, False
        for op, row in items:
            k = _norm_key(row, sources)
            if k is not None and seen.setdefault(k, op) != op:
                clash = True
                break
        if not clash:
            return [(op, [r for o, r in items if o == op]) for op in ("INSERT", "UPDATE", "UPSERT", "DELETE") if op in present]
    runs = []
    for op, row in items:
        if runs and runs[-1][0] == op:
            runs[-1][1].append(row)
        else:
            runs.append((op, [row]))
    return runs


# ----------------------------------------------------------------------------- orchestration
@dataclass
class SegmentResult:
    applied: list = field(default_factory=list)
    unmatched: list = field(default_factory=list)
    rejected: list = field(default_factory=list)   # (row, code, message)
    multi_match: int = 0


class OperationRuntime:
    """Mixin for target operators. A connector provides:

        capabilities                      dict, see CAPABILITY_KEYS
        op_begin_unit() / op_release_unit() / op_abort_unit()
                                          a unit of work that can be undone (a savepoint); no-ops when transactions are False
        op_insert(rows)                   insert every row, raise on the first error
        op_upsert(rows)                   native upsert of every row (only when capabilities["native_upsert"])
        op_update_one(row) -> int         rows changed (0 = no matching target row)
        op_delete_one(row) -> int         rows removed
        op_classify_error(exc)            -> (kind, code, message); kind: "row" (this row is bad), "retryable", "fatal"
        op_chunk_done(applied)             optional: called after each chunk (a connector commits here when commit_interval is reached)
    """
    _sleep = staticmethod(time.sleep)
    extended_rejects = property(lambda self: getattr(self, "opcfg", None) is not None)   # the runner then writes operation/category/run id/timestamp

    def init_operations(self, cfg, params):
        self.opcfg, self.op_params = cfg, params
        self.warnings = list(getattr(self, "plan_warnings", []))
        self.details = {"operation_mode": cfg.mode, "inserted": 0, "updated": 0, "upserted": 0, "deleted": 0,
                        "operation_rejects": 0, "invalid_operation": 0, "missing_key": 0, "null_key": 0, "duplicate_key": 0,
                        "unmatched_update": 0, "unmatched_delete": 0, "multiple_target_matches": 0,
                        "expression_failures": 0, "target_failures": 0, "retries": 0, "commits": 0, "rollbacks": 0}
        self._notes = set()

    def _count(self, key, n=1):
        self.details[key] = self.details.get(key, 0) + n

    def run_operations(self, rows):
        from .ops import Batch
        cfg = self.opcfg
        prep = prepare_batch(rows, cfg, self.op_params)
        for k, v in prep.counts.items():
            self._count(k, v)
        rejected = [(r, code, msg, extras) for r, code, msg, extras in prep.rejects]
        ignored, applied = prep.ignored, 0
        for op, seg in prep.segments:
            for i in range(0, len(seg), cfg.batch_size):
                started = time.perf_counter()
                res = self._apply_segment(op, seg[i:i + cfg.batch_size])
                self._count(f"ms_{op.lower()}", int((time.perf_counter() - started) * 1000))
                applied += len(res.applied)
                self.op_chunk_done(len(res.applied))      # the connector may commit here (commit interval)
                self._count({"INSERT": "inserted", "UPDATE": "updated", "UPSERT": "upserted", "DELETE": "deleted"}[op], len(res.applied))
                for row, code, msg in res.rejected:
                    rejected.append((row, code, msg, {"operation": op, "category": category_of(code)}))
                if res.multi_match:
                    self._count("multiple_target_matches", res.multi_match)
                    self._note("multi", f"{op.title()}: some keys matched more than one target row: the key is not unique in the target")
                if res.unmatched:
                    policy = cfg.unmatched_update if op == "UPDATE" else cfg.unmatched_delete
                    self._count("unmatched_update" if op == "UPDATE" else "unmatched_delete", len(res.unmatched))
                    if policy == "reject":
                        code = "UPDATE_NOT_FOUND" if op == "UPDATE" else "DELETE_NOT_FOUND"
                        cols = ", ".join(cfg.keys[op])
                        rejected += [(r, code, f"{op.title()}: no target row matches the key ({cols})", {"operation": op, "category": category_of(code)})
                                     for r in res.unmatched]
                    else:
                        ignored += len(res.unmatched)
                        if policy == "ignore_warn":
                            self._note(f"unmatched_{op}", f"{op.title()}: rows without a matching target row were ignored (see the unmatched counts)")
        return Batch([], rejected, ignored, written=applied)

    def op_chunk_done(self, applied):
        """Called after every chunk of at most batch_size rows. Connectors that support a commit interval override it."""

    def _note(self, key, message):
        if key not in self._notes:
            self._notes.add(key)
            self.warnings.append(message)

    # ---- one segment (rows with the same operation)
    def _apply_segment(self, op, rows):
        caps, attempt = self.capabilities, 0
        while True:
            self.op_begin_unit()
            try:
                result = self._apply_rows(op, rows)
                self.op_release_unit()
                return result
            except Exception as exc:
                self.op_abort_unit()
                kind, code, message = self.op_classify_error(exc)
                if kind == "retryable" and attempt < self.opcfg.max_retries:
                    attempt += 1
                    self._count("retries")
                    self._sleep(min(0.05 * 2 ** attempt, 1.0))
                    continue          # the whole unit was undone, so repeating it cannot apply anything twice
                if kind == "row" and caps.get("row_level_errors"):
                    if len(rows) == 1:
                        self._count("target_failures")
                        single = SegmentResult()
                        single.rejected.append((rows[0], code, message))
                        return single
                    return self._isolate(op, rows)
                self._count("target_failures")
                raise OperationFailure(f"{op.title()} failed: {message}") from exc

    def _isolate(self, op, rows):
        """A batch hit a bad row: undo it and apply the rows one at a time, so only the bad rows are rejected."""
        out = SegmentResult()
        for row in rows:
            attempt = 0
            while True:
                self.op_begin_unit()
                try:
                    one = self._apply_rows(op, [row])
                    self.op_release_unit()
                    out.applied += one.applied
                    out.unmatched += one.unmatched
                    out.multi_match += one.multi_match
                    break
                except Exception as exc:
                    self.op_abort_unit()
                    kind, code, message = self.op_classify_error(exc)
                    if kind == "retryable" and attempt < self.opcfg.max_retries:
                        attempt += 1
                        self._count("retries")
                        self._sleep(min(0.05 * 2 ** attempt, 1.0))
                        continue
                    if kind == "row":
                        self._count("target_failures")
                        out.rejected.append((row, code, message))
                        break
                    self._count("target_failures")
                    raise OperationFailure(f"{op.title()} failed: {message}") from exc
        return out

    def _apply_rows(self, op, rows):
        res = SegmentResult()
        if op == "INSERT":
            self.op_insert(rows)
            res.applied = list(rows)
        elif op == "UPSERT":
            if self.capabilities.get("native_upsert"):
                self.op_upsert(rows)
                res.applied = list(rows)
            else:
                for row in rows:                       # update first, insert what was not found (documented as non-atomic)
                    if self.op_update_one(row) > 0:
                        res.applied.append(row)
                        continue
                    self.op_begin_unit()               # nested: a failed insert must not undo the rows already applied
                    try:
                        self.op_insert([row])
                        self.op_release_unit()
                    except Exception as exc:
                        self.op_abort_unit()
                        if self.op_classify_error(exc)[1] != "DUPLICATE_KEY":
                            raise
                        if self.op_update_one(row) == 0:   # a concurrent run inserted the key first: update it, once
                            raise
                    res.applied.append(row)
        else:
            step = self.op_update_one if op == "UPDATE" else self.op_delete_one
            for row in rows:
                n = step(row)
                if n == 0:
                    res.unmatched.append(row)
                else:
                    res.applied.append(row)
                    if n > 1:
                        res.multi_match += 1
        return res
