"""The Lookup transformation: adds fields from a second data set (the lookup source) to every incoming row.

It is a CONNECTED lookup, like Informatica's: the lookup source belongs to the node (a CSV file, or a table or query of any database connection),
it is read once when the run starts (see `cache` below), and every incoming row is looked up in it. Unless "Return All Rows" is chosen the number of rows never changes.

Configuration
    source       : {"type": "csv", "path", "delimiter"?, "encoding"?, "schema"?}              a file in the data folder
                   {"type": <connection type>, "connection", "object"?}                       a table or view of a database connection, for
                   example {"type": "postgres", ...} or {"type": "mysql", ...}. The type must be the type of the named connection;
                   every connector registered in LOOKUP_READERS below works, so a new connector only needs a reader there.
    override     : "SELECT ..."          database sources only: your own SELECT replaces the table. Runs read-only, as a sub-select.
    conditions   : [{input, operator, lookup, boolean?}]   simple conditions: an incoming field compared with a lookup column.
                   operator is one of  =  <>  (or !=)  <  <=  >  >=  IN  NOT IN  IS NULL  IS NOT NULL
                     IN / NOT IN   the lookup column holds a comma separated list ("N,S,E") and the incoming value is (not) one of its items;
                                   a lookup value that is not text is compared with =.
                     IS NULL / IS NOT NULL   test the INCOMING field; the lookup column is not used (and may be empty).
                   boolean (M30) is AND (default) or OR and joins this condition to the NEXT one; the last condition's boolean is ignored.
                   AND binds tighter than OR, as in SQL:  a AND b OR c  means  (a AND b) OR c.
    advanced_conditions : [{expr}]       expressions over both sides. Incoming fields are written IN_<name>, lookup columns LKP_<name>
                   (for example  IN_AMOUNT >= LKP_MIN_AMOUNT AND IN_AMOUNT < LKP_MAX_AMOUNT ). Every DataFlowX function can be used.
    return_fields: [{field, output?, default?, include?, type?}]  the lookup columns to add. output defaults to the column's name and must not
                   already exist upstream. default is used when nothing matches (otherwise the field is empty). include: false keeps the
                   row in the configuration but out of the output (M30). type (M30) converts the value (and the default) to that datatype.
    multiple_match : "first" (default) | "last" | "any" | "all" | "error"     which row to use when several lookup rows match, in source order;
                   "any" takes the first it finds and stops looking (fastest; no statistic of multiple matches);
                   "all" gives one output row per matching lookup row (the number of rows can grow);
                   "error" rejects the incoming row (LOOKUP_MULTIPLE_MATCH, then the mapping's error policy applies)
    no_match     : "null" (default: the added fields are empty, or their defaults) | "ignore" (the row is dropped, counted as filtered)
                   | "reject" (LOOKUP_NO_MATCH, then the error policy applies) | "error" (the run stops with an error at the first such row)
    cache        : see engine/lookup_cache.py (enabled, type, memory_mb, disk_overflow, directory, persistent, prefix, rebuild, cleanup)

Rules
  * The simple conditions are combined by their booleans, and the result AND all the advanced conditions must be true. A NULL anywhere makes a condition unknown = not matching
    (IS NULL / IS NOT NULL are never unknown).
  * Text never equals a number (set the column types of a CSV lookup in `source.schema` so ids compare as numbers).
  * Equality conditions use a hash index, so they are fast, when the simple conditions are all joined by AND. With an OR, or without any equality condition,
    every lookup row is tried for every incoming row: keep such lookups small.
  * With the default cache the lookup source is held in memory and stops with a clear message above settings.max_buffered_rows.
"""
import os
import time
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import expression as ex
from . import lookup_cache as lc
from . import sql_check
from . import types as tp
from .connectors import mysql as my
from .connectors import postgres as pg
from .connectors.registry import get_connection
from .endpoints import lower_lookup_source
from .ops import Batch, CsvSource, Op, ResourceLimit, SpecError, _coerce
from .ops_multi import _NAME, _key, _limit

OPERATORS = ("=", "<>", "!=", "<", "<=", ">", ">=", "IN", "NOT IN", "IS NULL", "IS NOT NULL")
UNARY_OPERATORS = ("IS NULL", "IS NOT NULL")
LIST_OPERATORS = ("IN", "NOT IN")
BOOLEANS = ("AND", "OR")
IN_PREFIX, LKP_PREFIX = "IN_", "LKP_"
MULTIPLE = ("first", "last", "any", "all", "error")
NO_MATCH = ("null", "ignore", "reject", "error")
RETURN_TYPES = ("string", "integer", "decimal", "float", "boolean", "date", "timestamp")


def normalize_operator(op):
    """The canonical operator for what was written (case and spacing of the words do not matter, != is <>), or None when it is not an operator."""
    if not isinstance(op, str):
        return None
    t = " ".join(op.split())
    if t[:1].isalpha():
        t = t.upper()
    return ("<>" if t == "!=" else t) if t in OPERATORS else None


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


def _item_equals(a, item):
    """Is the incoming value `a` the same as one item (text) of an IN list? Numbers are compared as numbers, everything else as written."""
    cat = ex._category(a)
    if cat == "str":
        return a == item
    if cat == "number":
        try:
            return Decimal(item) == (Decimal(repr(a)) if isinstance(a, float) else Decimal(a))
        except InvalidOperation:
            return False
    if cat == "bool":
        return item.lower() == str(a).lower()
    return hasattr(a, "isoformat") and a.isoformat() == item


def _in(a, b):
    """IN: the lookup value is a comma separated list; None when a NULL was involved."""
    if a is None or b is None:
        return None
    if isinstance(b, str):
        return any(_item_equals(a, item.strip()) for item in b.split(","))
    return _simple("=", a, b)


def _condition(c, row, lk):
    """One simple condition on one incoming row and one lookup row: True, False or None (unknown)."""
    inp, op, lkp = c
    a = row[inp]
    if op == "IS NULL":
        return a is None
    if op == "IS NOT NULL":
        return a is not None
    b = lk[lkp]
    if op in LIST_OPERATORS:
        r = _in(a, b)
        return r if r is None or op == "IN" else not r
    return _simple(op, a, b)


def _all(values):
    """AND of three-valued results: any False wins, otherwise any unknown, otherwise True."""
    unknown = False
    for v in values:
        if v is False:
            return False
        unknown = unknown or v is None
    return None if unknown else True


class LookupOp(Op):
    kind = "lookup"
    shape = "unary"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self._cols = None          # columns of the lookup source once they are known
        self._source = None        # ("csv", CsvSource) or (connection type, cfg, sql, columns)
        self.details = {}
        self._store = None         # the cache: where the lookup rows are held once the run reads them
        self.multiple, self.no_match = "first", "null"
        self.cache = {"enabled": True, "given": False}
        self._cond_warnings = []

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

    def _lookup_types(self):
        """Datatypes of the lookup columns where they are certain: a file's declared schema (unlisted columns are text). A database's are not known here."""
        if self._source and self._source[0] == "csv":
            schema = self._source[1].config.get("schema") or {}
            return {c: schema.get(c, "string") for c in self._cols or []}
        return {}

    def probe(self):
        """Lets the planner learn the lookup columns (and the source's problems) even while the incoming link is missing."""
        self._source_columns()

    def designer_meta(self):
        if self._cols is None:
            return None
        info = {"lookup_fields": list(self._cols), "source_type": (self.config.get("source") or {}).get("type")}
        if self._cond_warnings:
            info["condition_warnings"] = list(self._cond_warnings)      # [{"index": 0-based condition, "message"}]: only present when there is something to say
        return info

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
        cache, cache_msgs = lc.settings_from(c.get("cache"), self.id, self.ctx["data_root"])
        msgs += cache_msgs
        if not simple and not adv:
            msgs.append("needs at least one lookup condition: compare an incoming field with a lookup column, or add an advanced condition")

        self.simple, self.advanced, booleans = [], [], []
        for i, cond in enumerate(simple, start=1):
            where = f"condition {i}"
            if not isinstance(cond, dict):
                msgs.append(f"{where} must be an object")
                continue
            inp, lkp = cond.get("input"), cond.get("lookup")
            op = normalize_operator(cond.get("operator", "="))
            bool_text = str(cond.get("boolean") or "AND").strip().upper()
            if op is None:
                msgs.append(f"{where}: operator must be one of {' '.join(OPERATORS)}")
            if bool_text not in BOOLEANS:
                msgs.append(f"{where}: boolean must be AND or OR")
            if inp not in in_fields:
                msgs.append(f"{where}: incoming field {inp!r} does not exist upstream" if inp else f"{where}: choose the incoming field")
            if op in UNARY_OPERATORS:
                lkp = None                                                     # IS NULL / IS NOT NULL look at the incoming field only
            elif lkp not in cols:
                msgs.append(f"{where}: lookup column {lkp!r} does not exist in the lookup source" if lkp else f"{where}: choose the lookup column")
            self.simple.append((inp, op, lkp))
            booleans.append(bool_text)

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
        self.returns, self.return_types = [], {}
        for i, rf in enumerate(returns, start=1):
            if not isinstance(rf, dict):
                msgs.append(f"return field {i} must be an object")
                continue
            field = rf.get("field")
            name = rf.get("output") or field
            where = f"return field {name!r}" if name else f"return field {i}"
            include = rf.get("include", True)
            if not isinstance(include, bool):
                msgs.append(f"{where}: include must be true or false")
                include = True
            rtype = rf.get("type") or None
            if rtype is not None and rtype not in RETURN_TYPES:
                msgs.append(f"{where}: type must be one of {RETURN_TYPES}")
                rtype = None
            if field not in cols:
                msgs.append(f"{where}: lookup column {field!r} does not exist in the lookup source" if field else f"{where}: choose the lookup column")
            if not name or not _NAME.match(str(name)):
                msgs.append(f"{where}: the output name must be letters, digits and underscore, not starting with a digit")
            elif include and name in taken:
                msgs.append(f"{where}: the name is already used" + (" by an incoming field: set a different output name" if name in in_fields else " by another return field"))
            elif include:
                taken.add(name)
                out.append(name)
                if rtype:
                    self.return_types[name] = rtype
            default = rf.get("default")
            if isinstance(default, (dict, list)):
                msgs.append(f"{where}: default must be a single value (text, number, true/false) or empty")
            else:
                if isinstance(default, float):
                    default = Decimal(str(default))
                if rtype and default not in (None, ""):
                    try:
                        default = _coerce(default, rtype)
                    except ex.EvalError as exc:
                        msgs.append(f"{where}: the default {rf.get('default')!r} cannot be converted to {rtype}: {exc}")
                if include:
                    self.returns.append((field, name, default, rtype))
        if returns and not self.returns and not msgs:
            msgs.append("needs at least one return field that is included in the output: tick Include on a return field")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.multiple, self.no_match, self.cache = multiple, no_match, cache

        # The simple conditions are OR-groups of AND-chains: a boolean joins its condition to the next one (the last one's is ignored).
        groups, current = [], []
        for cond, b in zip(self.simple, booleans):
            current.append(cond)
            if b == "OR":
                groups.append(current)
                current = []
        if current:
            groups.append(current)
        self.groups = groups
        indexed = len(groups) == 1                                              # a hash index only serves a plain AND chain
        self.eq = [(i, l) for i, o, l in (groups[0] if indexed else []) if o == "="]
        self.eval_groups = [[x for x in g if not (indexed and x[1] == "=")] for g in groups]
        if indexed and not self.eval_groups[0]:
            self.eval_groups = []                                               # the index decided everything
        self._use_index = bool(self.eq)
        self._warn_types(in_fields)
        self.details = {"lookup_rows": 0, "matched": 0, "unmatched": 0, "multiple_matches": 0}
        if no_match == "ignore":
            self.details["rows_ignored"] = 0
        if multiple == "all":
            self.details["rows_generated"] = 0
        self._store = None
        return list(in_fields) + out

    def _warn_types(self, in_fields):
        """Conditions between datatypes that can never be compared: reported to the designer (they are legal, they just never match / reject rows)."""
        up, lt, found = getattr(self, "upstream_types", None) or {}, self._lookup_types(), []
        for i, (inp, op, lkp) in enumerate(self.simple):
            if op in UNARY_OPERATORS or op in LIST_OPERATORS or not lkp:
                continue
            a, b = up.get(inp), lt.get(lkp)
            if a and b and not tp.compatible(a, b):
                found.append({"index": i, "message": f"{inp} is {a} but {lkp} is {b}: " + ("they never match" if op in ("=", "<>") else "they cannot be ordered, so every such row is rejected")
                              + (" (set the column type in the lookup source's schema)" if self._source and self._source[0] == "csv" else "")})
        self._cond_warnings = found

    def link_errors(self):
        return []

    # ------------------------------------------------------------------ the cache
    def _source_batches(self):
        """Lists of lookup rows, straight from the source. A row that cannot be read stops the run."""
        batches = self._source[1].read_batches(1000) if self._source[0] == "csv" else self._db_batches()
        for batch in batches:
            if batch.rejected:
                row, code, message = batch.rejected[0]
                raise RuntimeError(f"[{self.id}] the lookup source has {len(batch.rejected)} row(s) that cannot be read ({message}): "
                                   f"fix the file or give its columns the right types in the source's schema")
            yield batch.rows

    def _db_batches(self):
        kind, cfg, sql, names = self._source
        for chunk in LOOKUP_READERS[kind].chunks(cfg, sql, names):
            yield Batch(chunk, [], 0, rows_in=len(chunk))

    def _keyer(self):
        eq_cols = [l for _, l in self.eq]
        return (lambda r: _key(r, eq_cols)) if eq_cols else (lambda r: None)

    def _fill_memory(self, batches, keyer, overflow_to=None):
        """Reads the rows into memory. Past the limits (memory_mb, settings.max_buffered_rows) the rows move to a file when Disk Overflow is on,
        or `overflow_to` (a finished cache file that already has them) is used; otherwise the run stops with a message."""
        cache, limit = self.cache, _limit(self)
        max_bytes = cache["memory_mb"] * 1048576 if cache.get("memory_mb") else None
        store, total = lc.MemoryStore([l for _, l in self.eq]), 0
        for rows in batches:
            for r in rows:
                store.add(r, keyer(r))
            total += len(rows)
            if store.kind != "memory":
                continue
            too_many = total > limit
            too_big = bool(max_bytes) and store.bytes > max_bytes
            if not (too_many or too_big):
                continue
            if overflow_to is not None and cache["disk_overflow"]:
                store.close()
                self.details["cache_overflow"] = "yes"
                return overflow_to
            if cache["disk_overflow"]:
                store = self._spill(store, keyer)
                self.details["cache_overflow"] = "yes"
            elif too_many:
                raise ResourceLimit(f"[{self.id}] the lookup source has more than {limit} rows to hold in memory: filter it with a Lookup override or raise settings.max_buffered_rows"
                                    + (" (or turn on Disk Overflow in Cache & Performance)" if cache["given"] else ""))
            else:
                raise ResourceLimit(f"[{self.id}] the lookup source needs more than the {cache['memory_mb']:g} MB (estimated) given to the cache: raise Memory, turn on Disk Overflow, "
                                    f"or filter the source with a Lookup override")
        self.details["lookup_rows"] = len(store) if store.kind == "memory" else store.count
        if overflow_to is not None and store.kind == "memory":
            overflow_to.close()
        return store

    def _spill(self, memory, keyer):
        path = lc.temp_path(self.cache, self.id, self.ctx["data_root"])
        disk = lc.DiskStore(path, self._cols, [l for _, l in self.eq])
        try:
            for r in memory.rows:
                disk.add(r, keyer(r))
        except Exception:
            disk.close()
            raise
        memory.close()
        self._cache_file = path
        return disk

    def _fill_disk(self, path, keyer, delete_on_close, meta_extra=None):
        disk = lc.DiskStore(path, self._cols, [l for _, l in self.eq], delete_on_close=delete_on_close)
        total = 0
        try:
            for rows in self._source_batches():
                for r in rows:
                    disk.add(r, keyer(r))
                total += len(rows)
            disk.finish({"complete": 1, "version": lc.FORMAT_VERSION, "columns": list(self._cols), "created": time.time(), "rows": total, **(meta_extra or {})})
        except Exception:
            disk.close()
            if not delete_on_close:
                lc._remove_files(path)
            raise
        self.details["lookup_rows"] = total
        return disk

    def _fingerprint(self):
        """What a persistent cache file belongs to: the lookup source, its override, the equality keys and (for a file) its size and modification time."""
        src = self.config.get("source") or {}
        parts = {"source": src, "override": self.config.get("override") or "", "keys": [l for _, l in self.eq], "columns": self._cols}
        if self._source[0] == "csv":
            try:
                st = self._source[1]._path().stat()
                parts["file"] = [st.st_size, int(st.st_mtime)]
            except OSError:
                pass
        return lc.fingerprint(parts)

    def _persistent_store(self, keyer):
        cache, root = self.cache, self.ctx["data_root"]
        path = lc.persistent_path(cache, self.id, root, self._fingerprint())
        store, why = lc.open_persistent(path, cache, self._cols, [l for _, l in self.eq])
        state = "reused"
        if store is None:
            tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.building")
            disk = self._fill_disk(tmp, keyer, delete_on_close=False)
            rows = disk.count
            disk.release()
            os.replace(tmp, path)                                     # one step: a reader sees the old or the new file, never half of one
            lc.purge_expired(cache, self.id, root, keep_path=path)
            store, _ = lc.open_persistent(path, {**cache, "rebuild": False}, self._cols, [l for _, l in self.eq])
            if store is None:
                raise RuntimeError(f"[{self.id}] the persistent lookup cache {path.name} could not be read back after it was built")
            state = "built" if why in ("not built yet", "rebuild requested") else f"rebuilt ({why})"
        self._cache_file = path
        self.details["lookup_rows"] = store.count
        self.details["cache_file_state"] = state
        if cache["type"] == "disk":
            return store
        return self._fill_memory(self._chunks(store.scan()), keyer, overflow_to=store)

    @staticmethod
    def _chunks(it, size=1000):
        batch = []
        for r in it:
            batch.append(r)
            if len(batch) >= size:
                yield batch
                batch = []
        if batch:
            yield batch

    def _build(self):
        """Reads the lookup source into the cache the settings ask for."""
        cache, keyer = self.cache, self._keyer()
        self._cache_file = None
        if cache["persistent"]:
            store = self._persistent_store(keyer)
        elif cache["type"] == "disk":
            store = self._fill_disk(lc.temp_path(cache, self.id, self.ctx["data_root"]), keyer, delete_on_close=True)
            self._cache_file = store.path
        else:
            store = self._fill_memory(self._source_batches(), keyer)
        if cache["given"]:
            d, rel = self.details, None
            if self._cache_file is not None:
                try:
                    rel = str(self._cache_file.resolve().relative_to(Path(self.ctx["data_root"]).resolve()))
                except ValueError:
                    rel = self._cache_file.name
            where = "memory" if store.kind == "memory" else "disk file"
            if cache["persistent"]:
                where = f"persistent {where} ({d.get('cache_file_state', '')})"
            elif d.get("cache_overflow"):
                where = "memory, moved to a disk file (overflow)"
            d["cache"] = where + ("" if cache["enabled"] else ", read again for every batch")
            if store.kind == "memory":
                d["cache_memory_mb_estimate"] = round(store.bytes / 1048576, 2)
            if rel:
                d["cache_file"] = rel.replace("\\", "/")
            if not cache["enabled"]:
                d["cache_loads"] = d.get("cache_loads", 0) + 1
        self._scoped = {id(r): {LKP_PREFIX + k: v for k, v in r.items()} for r in store.rows} if (self.advanced and store.kind == "memory") else {}
        return store

    def cleanup(self):
        """Releases the cache (and deletes a temporary cache file). The runner and the preview call it when the run ends, however it ends."""
        if self._store is not None:
            self._store.close()
            self._store = None

    # ------------------------------------------------------------------ running
    def _candidates(self, row, store):
        if not self._use_index:
            return store.scan()
        key = _key(row, [i for i, _ in self.eq])
        return store.lookup(key) if key is not None else ()

    def _matches(self, row, lk, in_scope):
        if self.eval_groups:
            outcome = False
            for group in self.eval_groups:                                       # OR over the groups, AND inside each
                v = _all(_condition(x, row, lk) for x in group)
                if v is True:
                    outcome = True
                    break
                if v is None:
                    outcome = None
            if outcome is not True:
                return False
        if self.advanced:
            scope = {**in_scope, **(self._scoped.get(id(lk)) or {LKP_PREFIX + k: v for k, v in lk.items()})}
            params = self.ctx["params"]
            for ast in self.advanced:
                if ex.evaluate(ast, scope, params) is not True:
                    return False
        return True

    def _find(self, row, store):
        """Lookup rows matching this incoming row (stops early when the policy does not need more)."""
        want = {"first": 2, "last": None, "any": 1, "all": None, "error": 2}[self.multiple]   # 2 = enough to know that the match is not unique
        in_scope = {IN_PREFIX + k: v for k, v in row.items()} if self.advanced else None
        found = []
        for lk in self._candidates(row, store):
            if self._matches(row, lk, in_scope):
                found.append(lk)
                if want and len(found) >= want:
                    break
        return found

    def process(self, rows):
        if self.cache["enabled"]:
            if self._store is None:
                self._store = self._build()
            store = self._store
        else:
            store = self._build()                                                 # not cached: read again for this batch, then let it go
        try:
            return self._process(rows, store)
        finally:
            if not self.cache["enabled"]:
                store.close()

    def _out_row(self, row, chosen):
        new = dict(row)
        for field, name, default, rtype in self.returns:
            value = chosen[field] if chosen is not None else default
            if rtype and chosen is not None:
                try:
                    value = _coerce(value, rtype)
                except ex.EvalError as exc:
                    raise ex.EvalError(f"return field {name!r}: {exc}")
            new[name] = value
        return new

    def _process(self, rows, store):
        good, rejected, filtered = [], [], 0
        d = self.details
        for row in rows:
            try:
                found = self._find(row, store)
            except ex.EvalError as exc:
                rejected.append((row, "LOOKUP_ERROR", str(exc)))
                continue
            if not found:
                if self.no_match == "reject":
                    rejected.append((row, "LOOKUP_NO_MATCH", "no lookup row matches: " + self._describe(row)))
                    continue
                if self.no_match == "error":
                    raise RuntimeError(f"[{self.id}] no lookup row matches: {self._describe(row)} (the Lookup is set to report an error when no lookup row matches)")
                if self.no_match == "ignore":
                    filtered += 1
                    d["rows_ignored"] += 1
                    continue
                chosen_rows = [None]
            elif self.multiple == "error" and len(found) > 1:
                rejected.append((row, "LOOKUP_MULTIPLE_MATCH", "more than one lookup row matches: " + self._describe(row)))
                continue
            else:
                chosen_rows = found if self.multiple == "all" else [found[-1] if self.multiple == "last" else found[0]]
            try:
                made = [self._out_row(row, ch) for ch in chosen_rows]
            except ex.EvalError as exc:
                rejected.append((row, "LOOKUP_ERROR", str(exc)))
                continue
            if found:
                d["matched"] += 1
                d["multiple_matches"] += len(found) > 1
            else:
                d["unmatched"] += 1
            if "rows_generated" in d:
                d["rows_generated"] += len(made)
            good.extend(made)
        return Batch(good, rejected, filtered)

    def balanced(self, st):
        d = self.details
        if self.multiple == "all":                  # one incoming row can give several rows (or none): count the rows made, not the rows in
            return st["rows_in"] == d["matched"] + d["unmatched"] + st["rejected"] + st["filtered"] and st["rows_out"] == d["rows_generated"]
        return super().balanced(st)

    def _describe(self, row):
        parts = [f"{i}={row[i]!r}" for i, _, _ in self.simple]
        return ", ".join(parts) if parts else "the advanced conditions are not met"


LOOKUP_OPS = {LookupOp.kind: LookupOp}
