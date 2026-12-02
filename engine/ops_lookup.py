"""The Lookup transformation: adds fields from a second data set (the lookup source) to every incoming row.

It is a CONNECTED lookup, like Informatica's: the lookup source belongs to the node (a CSV file, or a table or query of any database connection),
it is read once into memory when the run starts, and every incoming row is looked up in it. The number of rows never changes.

Configuration
    source       : {"type": "csv", "path", "delimiter"?, "encoding"?, "schema"?}              a file in the data folder
                   {"type": <connection type>, "connection", "object"?}                       a table or view of a database connection, for
                   example {"type": "postgres", ...} or {"type": "mysql", ...}. The type must be the type of the named connection;
                   every connector registered in LOOKUP_READERS below works, so a new connector only needs a reader there.
    override     : "SELECT ..."          database sources only: your own SELECT replaces the table. Runs read-only, as a sub-select.
    conditions   : [{input, operator, lookup}]   simple conditions: an incoming field compared with a lookup column.
                   operator is one of =  <>  <  <=  >  >=
    advanced_conditions : [{expr}]       expressions over both sides. Incoming fields are written IN_<name>, lookup columns LKP_<name>
                   (for example  IN_AMOUNT >= LKP_MIN_AMOUNT AND IN_AMOUNT < LKP_MAX_AMOUNT ). Every DataFlowX function can be used.
    return_fields: [{field, output?, default?}]  the lookup columns to add. output defaults to the column's name and must not
                   already exist upstream. default is used when nothing matches (otherwise the field is empty).
    multiple_match : "first" (default) | "last" | "error"     which row to use when several lookup rows match, in source order;
                   "error" rejects the incoming row (LOOKUP_MULTIPLE_MATCH)
    no_match     : "null" (default: the added fields are empty, or their defaults) | "reject" (LOOKUP_NO_MATCH)

Rules
  * All conditions (simple and advanced) must be true at the same time (AND). A NULL anywhere makes a condition unknown = not matching.
  * Text never equals a number (set the column types of a CSV lookup in `source.schema` so ids compare as numbers).
  * Equality conditions use a hash index, so they are fast. Without any equality condition every lookup row is tried for every
    incoming row: keep such lookups small.
  * The lookup source is held in memory and stops with a clear message above settings.max_buffered_rows.
"""
from decimal import Decimal

from . import expression as ex
from . import sql_check
from .connectors import mysql as my
from .connectors import postgres as pg
from .connectors.registry import get_connection
from .endpoints import lower_lookup_source
from .ops import Batch, CsvSource, Op, ResourceLimit, SpecError
from .ops_multi import _NAME, _key, _limit

OPERATORS = ("=", "<>", "<", "<=", ">", ">=")
IN_PREFIX, LKP_PREFIX = "IN_", "LKP_"
MULTIPLE = ("first", "last", "error")
NO_MATCH = ("null", "reject")


class PgReader:
    """How the Lookup talks to a PostgreSQL connection. Module functions are looked up at call time (tests replace them)."""
    type, label = "postgres", "PostgreSQL"

    @staticmethod
    def qualified(obj): return pg.qualified(obj)
    @staticmethod
    def describe(cfg, sql): return pg.describe(cfg, sql)
    @staticmethod
    def error(exc, cfg): return pg.short_error(exc)

    @staticmethod
    def chunks(cfg, sql, names, size=1000):
        conn = pg.connect_ro(cfg)
        try:
            with conn.cursor(name="dfx_lookup") as cur:
                cur.execute(sql)
                while True:
                    chunk = cur.fetchmany(size)
                    if not chunk:
                        break
                    yield [dict(zip(names, (pg.normalize(v) for v in r))) for r in chunk]
        finally:
            conn.close()


class MyReader:
    """How the Lookup talks to a MySQL / MariaDB connection."""
    type, label = "mysql", "MySQL"

    @staticmethod
    def qualified(obj): return my.qualified(obj)
    @staticmethod
    def describe(cfg, sql): return my.describe(cfg, sql)
    @staticmethod
    def error(exc, cfg): return my.short_error(exc, cfg)

    @staticmethod
    def chunks(cfg, sql, names, size=1000):
        try:
            conn = my.connect_ro(cfg)
        except Exception as exc:
            raise my.fatal(exc, cfg) from None
        try:
            cur = my.stream_cursor(conn)
            cur.execute(sql)
            while True:
                chunk = cur.fetchmany(size)
                if not chunk:
                    break
                yield [dict(zip(names, (my.normalize(v) for v in r))) for r in chunk]
        except Exception as exc:
            raise my.fatal(exc, cfg) from None
        finally:
            my.close_quietly(conn)


# connection type -> reader. Register a new connector here (qualified / describe / error / chunks) and the Lookup can use it.
LOOKUP_READERS = {PgReader.type: PgReader, MyReader.type: MyReader}
SOURCE_TYPES = ("csv",) + tuple(LOOKUP_READERS)
CSV_KEYS = ("path", "delimiter", "encoding", "schema", "empty_as_null")


def _strip(msg, node_id):
    prefix = f"[{node_id}] "
    return msg[len(prefix):] if msg.startswith(prefix) else msg


def _simple(op, a, b):
    """One simple condition. None = unknown (a NULL was involved). Different kinds never match (= false, <> true); ordering them is an error."""
    if a is None or b is None:
        return None
    if ex._category(a) != ex._category(b):
        if op == "=":
            return False
        if op == "<>":
            return True
        raise ex.EvalError(f"cannot compare {a!r} with {b!r} using {op}: a number, text and date cannot be ordered against each other")
    return ex._compare(op, a, b)


class LookupOp(Op):
    kind = "lookup"
    shape = "unary"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self._cols = None          # columns of the lookup source once they are known
        self._source = None        # ("csv", CsvSource) or (connection type, cfg, sql, columns)
        self.details = {}
        self._rows = None

    # ------------------------------------------------------------------ the lookup source
    def _source_columns(self):
        """Validates the source (and the override) and returns its column names. Cached; raises SpecError with a plain message."""
        if self._cols is not None:
            return self._cols
        src = self.config.get("source")
        if not isinstance(src, dict):
            raise self.err("config.source is required: choose a connection and a file or table")
        src = lower_lookup_source(src, self.ctx.get("connections"), self.id)   # the standard {connection, path | object} shape
        kind = src.get("type")
        override = self.config.get("override")
        if kind not in SOURCE_TYPES:
            raise self.err(f"source.type must be one of {SOURCE_TYPES}")
        if kind == "csv":
            if override not in (None, ""):
                raise self.err("a Lookup override is SQL, so it only works with a database lookup source: remove the override or choose a database connection")
            csv_src = CsvSource(self.id, {k: src[k] for k in CSV_KEYS if k in src}, self.ctx)
            try:
                cols = csv_src.out_fields(None)
            except SpecError as exc:
                raise SpecError([f"[{self.id}] lookup source: {_strip(m, self.id)}" for m in exc.messages])
            self._source = ("csv", csv_src)
        else:
            reader = LOOKUP_READERS[kind]
            cfg = get_connection(self.ctx, self.id, src.get("connection"), reader.type)
            obj = src.get("object")
            if override not in (None, "") and not isinstance(override, str):
                raise self.err("the Lookup override must be text (a SELECT statement)")
            if isinstance(override, str) and override.strip():
                try:
                    inner = sql_check.check_select(override, dialect=reader.type)
                except ValueError as exc:
                    raise self.err(f"lookup override: {exc}")
                label = "lookup override"
            else:
                try:
                    inner = f"SELECT * FROM {reader.qualified(obj)}"
                except ValueError as exc:
                    raise self.err(f"lookup source: {exc}" if obj else "lookup source: choose a table (schema.table) or write a Lookup override")
                label = "lookup source"
            sql = f"SELECT * FROM (\n{inner}\n) AS _dfx_lkp"          # the new line keeps a trailing -- comment from swallowing the bracket
            try:
                cols = reader.describe(cfg, sql + " LIMIT 0")
            except Exception as exc:
                raise self.err(f"{label}: the database rejected the query: {reader.error(exc, cfg)}")
            if len(set(cols)) != len(cols):
                raise self.err(f"{label}: the query returns duplicate column names; give them aliases (SELECT a AS x, ...)")
            self._source = (kind, cfg, sql, cols)
        self._cols = list(cols)
        return self._cols

    def probe(self):
        """Lets the planner learn the lookup columns (and the source's problems) even while the incoming link is missing."""
        self._source_columns()

    def designer_meta(self):
        if self._cols is None:
            return None
        return {"lookup_fields": list(self._cols), "source_type": (self.config.get("source") or {}).get("type")}

    # ------------------------------------------------------------------ validation
    def out_fields(self, in_fields):
        cols = self._source_columns()
        c, msgs = self.config, []
        simple, adv, returns = c.get("conditions") or [], c.get("advanced_conditions") or [], c.get("return_fields")
        for label, value in (("conditions", simple), ("advanced_conditions", adv)):
            if not isinstance(value, list):
                raise self.err(f"config.{label} must be a list")
        multiple, no_match = c.get("multiple_match", "first"), c.get("no_match", "null")
        if multiple not in MULTIPLE:
            msgs.append(f"multiple_match must be one of {MULTIPLE}")
        if no_match not in NO_MATCH:
            msgs.append(f"no_match must be one of {NO_MATCH}")
        if not simple and not adv:
            msgs.append("needs at least one lookup condition: compare an incoming field with a lookup column, or add an advanced condition")

        self.simple, self.advanced = [], []
        for i, cond in enumerate(simple, start=1):
            where = f"condition {i}"
            if not isinstance(cond, dict):
                msgs.append(f"{where} must be an object")
                continue
            inp, op, lkp = cond.get("input"), cond.get("operator", "="), cond.get("lookup")
            if op not in OPERATORS:
                msgs.append(f"{where}: operator must be one of {' '.join(OPERATORS)}")
            if inp not in in_fields:
                msgs.append(f"{where}: incoming field {inp!r} does not exist upstream" if inp else f"{where}: choose the incoming field")
            if lkp not in cols:
                msgs.append(f"{where}: lookup column {lkp!r} does not exist in the lookup source" if lkp else f"{where}: choose the lookup column")
            self.simple.append((inp, op, lkp))

        known = {IN_PREFIX + f for f in in_fields} | {LKP_PREFIX + f for f in cols}
        for i, cond in enumerate(adv, start=1):
            where = f"advanced condition {i}"
            try:
                ast = ex.parse(cond.get("expr") if isinstance(cond, dict) else None)
            except ex.ExpressionError as exc:
                msgs.append(f"{where}: {exc}")
                continue
            for f in sorted(ex.fields_in(ast) - known):
                hint = ""
                if f in in_fields or f in cols:
                    hint = f": write {IN_PREFIX}{f} for the incoming field or {LKP_PREFIX}{f} for the lookup column"
                msgs.append(f"{where} uses unknown field {f!r}{hint}")
            msgs += [f"{where} uses undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(self.ctx["params"]))]
            self.advanced.append(ast)

        out, taken = [], set(in_fields)
        if not isinstance(returns, list) or not returns:
            msgs.append("needs at least one return field: choose the lookup columns to add")
            returns = []
        self.returns = []
        for i, rf in enumerate(returns, start=1):
            if not isinstance(rf, dict):
                msgs.append(f"return field {i} must be an object")
                continue
            field = rf.get("field")
            name = rf.get("output") or field
            where = f"return field {name!r}" if name else f"return field {i}"
            if field not in cols:
                msgs.append(f"{where}: lookup column {field!r} does not exist in the lookup source" if field else f"{where}: choose the lookup column")
            if not name or not _NAME.match(str(name)):
                msgs.append(f"{where}: the output name must be letters, digits and underscore, not starting with a digit")
            elif name in taken:
                msgs.append(f"{where}: the name is already used" + (" by an incoming field: set a different output name" if name in in_fields else " by another return field"))
            else:
                taken.add(name)
                out.append(name)
            default = rf.get("default")
            if isinstance(default, (dict, list)):
                msgs.append(f"{where}: default must be a single value (text, number, true/false) or empty")
            self.returns.append((field, name, Decimal(str(default)) if isinstance(default, float) else default))
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.multiple, self.no_match = multiple, no_match
        self.eq = [(i, l) for i, o, l in self.simple if o == "="]
        self.rest = [(i, o, l) for i, o, l in self.simple if o != "="]
        self.details = {"lookup_rows": 0, "matched": 0, "unmatched": 0, "multiple_matches": 0}
        self._rows = None
        return list(in_fields) + out

    # ------------------------------------------------------------------ running
    def _load(self):
        if self._rows is not None:
            return
        rows, limit = [], _limit(self)
        if self._source[0] == "csv":
            batches = self._source[1].read_batches(1000)
        else:
            batches = self._db_batches()
        for batch in batches:
            if batch.rejected:
                row, code, message = batch.rejected[0]
                raise RuntimeError(f"[{self.id}] the lookup source has {len(batch.rejected)} row(s) that cannot be read ({message}): "
                                   f"fix the file or give its columns the right types in the source's schema")
            rows.extend(batch.rows)
            if len(rows) > limit:
                raise ResourceLimit(f"[{self.id}] the lookup source has more than {limit} rows to hold in memory: filter it with a Lookup override or raise settings.max_buffered_rows")
        self.details["lookup_rows"] = len(rows)
        self._index = None
        if self.eq:
            lcols = [l for _, l in self.eq]
            index = {}
            for r in rows:
                k = _key(r, lcols)
                if k is not None:                       # a NULL key can never match
                    index.setdefault(k, []).append(r)
            self._index = index
        self._rows = rows
        self._scoped = {id(r): {LKP_PREFIX + k: v for k, v in r.items()} for r in rows} if self.advanced else {}

    def _db_batches(self):
        kind, cfg, sql, names = self._source
        for chunk in LOOKUP_READERS[kind].chunks(cfg, sql, names):
            yield Batch(chunk, [], 0, rows_in=len(chunk))

    def _candidates(self, row):
        if self._index is None:
            return self._rows
        key = _key(row, [i for i, _ in self.eq])
        return self._index.get(key, ()) if key is not None else ()

    def _matches(self, row, lk, in_scope):
        for inp, op, lkp in self.rest:
            if _simple(op, row[inp], lk[lkp]) is not True:
                return False
        if self.advanced:
            scope = {**in_scope, **self._scoped[id(lk)]}
            params = self.ctx["params"]
            for ast in self.advanced:
                if ex.evaluate(ast, scope, params) is not True:
                    return False
        return True

    def _find(self, row):
        """Lookup rows matching this incoming row (stops early when the policy does not need more)."""
        want = {"first": 2, "last": None, "error": 2}[self.multiple]   # 2 = enough to know that the match is not unique
        in_scope = {IN_PREFIX + k: v for k, v in row.items()} if self.advanced else None
        found = []
        for lk in self._candidates(row):
            if self._matches(row, lk, in_scope):
                found.append(lk)
                if want and len(found) >= want:
                    break
        return found

    def process(self, rows):
        self._load()
        good, rejected = [], []
        d = self.details
        for row in rows:
            try:
                found = self._find(row)
            except ex.EvalError as exc:
                rejected.append((row, "LOOKUP_ERROR", str(exc)))
                continue
            if not found:
                if self.no_match == "reject":
                    rejected.append((row, "LOOKUP_NO_MATCH", "no lookup row matches: " + self._describe(row)))
                    continue
                d["unmatched"] += 1
                chosen = None
            elif self.multiple == "error" and len(found) > 1:
                rejected.append((row, "LOOKUP_MULTIPLE_MATCH", "more than one lookup row matches: " + self._describe(row)))
                continue
            else:
                chosen = found[-1] if self.multiple == "last" else found[0]
                d["matched"] += 1
                d["multiple_matches"] += len(found) > 1
            new = dict(row)
            for field, name, default in self.returns:
                new[name] = chosen[field] if chosen is not None else default
            good.append(new)
        return Batch(good, rejected, 0)

    def _describe(self, row):
        parts = [f"{i}={row[i]!r}" for i, _, _ in self.simple]
        return ", ".join(parts) if parts else "the advanced conditions are not met"


LOOKUP_OPS = {LookupOp.kind: LookupOp}
