"""Deduplicate and Row Existence.

Deduplicate     keeps ONE row for every distinct key. The key is all fields, or the fields you choose (a composite key
                when there are several). Which row survives is a retention rule: first, last, the smallest or largest
                value of a field, or the first or last row of a sort order. NULL handling, trimming and case are
                configurable. The other rows are discarded, or sent out of a second output called "duplicates".
Row Existence   a semi-join / anti-semi-join. A primary row passes when a matching row EXISTS (or does NOT exist) in the
                reference input. A primary row is never repeated, however many reference rows match it, and no
                reference field is added to the output.

Memory rules (same as the Joiner, design document 9.2): Row Existence reads the whole reference input first, then
streams the primary input. With only "=" conditions it keeps one entry per distinct reference key (a hash set), never the
rows. Deduplicate with "first" streams and keeps one entry per distinct key; the other rules keep one row per distinct key.
Both stop with a clear message when they would exceed settings.max_buffered_rows.
"""
import operator
import re

from . import expression as ex
from .ops import Batch, Op, ResourceLimit, SpecError

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _limit(op):
    return op.ctx.get("limit_rows", 5_000_000)


def _field_list(op, label, value, in_fields, msgs, required=False, where="upstream"):
    """Validates a list of existing, distinct field names. Returns the list (empty when invalid)."""
    if value is None:
        value = []
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        msgs.append(f"config.{label} must be a list of field names")
        return []
    if required and not value:
        msgs.append(f"config.{label} needs at least one field")
    msgs += [f"{label} field {c!r} does not exist {where}" for c in value if c not in in_fields]
    dup = sorted({c for c in value if value.count(c) > 1})
    if dup:
        msgs.append(f"{label} lists {', '.join(map(repr, dup))} more than once")
    return value


def _bool_option(c, name, msgs):
    if name in c and not isinstance(c[name], bool):
        msgs.append(f"config.{name} must be true or false")


_CAT_NAMES = {"number": "numbers", "str": "text", "bool": "booleans", "date": "dates", "timestamp": "timestamps", "other": "other values"}


class _Normalizer:
    """Turns a value into something that is equal exactly when the values should count as the same.
    None stays None; every other value becomes (kind, value), so a number never equals text, a boolean or a date.
    Text can be trimmed and compared without case."""

    def __init__(self, trim, case_sensitive):
        self.trim, self.case_sensitive = trim, case_sensitive

    def __call__(self, v):
        if v is None:
            return None
        if isinstance(v, str):
            if self.trim:
                v = v.strip()
            if not self.case_sensitive:
                v = v.casefold()
            return ("str", v)
        if isinstance(v, float) and v != v:
            return ("number", "nan")                      # NaN equals NaN here, so duplicates of it are found
        return (ex._category(v), v)


# ----------------------------------------------------------------------------- Deduplicate
KEEP_RULES = ("first", "last", "min", "max", "sorted_first", "sorted_last")
NULL_MODES = ("equal", "distinct")
DUPLICATE_MODES = ("discard", "route")
SCOPES = ("columns", "all")


class DeduplicateOp(Op):
    """One row per distinct key. Configuration:

      scope            "columns" (default): the fields in `columns` are the key (several fields = a composite key)
                       "all": every incoming field is the key, except those in `exclude`
      keep             first (default) | last | min | max | sorted_first | sorted_last
                       first / last   the first / last row that arrived
                       min / max      the row with the smallest / largest `value_column` (NULL never wins)
                       sorted_first / sorted_last   the first / last row of the order given by `sort`
                       Ties are broken by arrival order, so the result never depends on chance: min, max and
                       sorted_first keep the EARLIEST of equal rows, sorted_last the LATEST (a stable sort).
      null_handling    equal (default): NULLs are equal to each other, so rows with a NULL key are duplicates of each other
                       distinct: a NULL is never equal to anything, so a row with a NULL in a key field is always kept
      trim, case_sensitive   compare text without surrounding blanks / without case
      duplicate_rows   discard (default): counted as Filtered | route: sent out of the second output, "duplicates"
      output_columns   optional: the incoming fields that leave the node (default all), in the order given
    The rows kept come out in the order in which they arrived.
    """
    kind = "deduplicate"
    shape = "blocking_split"
    output_ports = ("out", "duplicates")

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        scope = c.get("scope", "columns")
        if scope not in SCOPES:
            msgs.append("config.scope must be 'columns' (the fields you choose) or 'all' (every incoming field)")
        if scope == "all":
            if c.get("columns"):
                msgs.append("scope 'all' compares every incoming field: remove config.columns, or use scope 'columns'")
            exclude = _field_list(self, "exclude", c.get("exclude"), in_fields, msgs)
            key_fields = [f for f in in_fields if f not in exclude]
            if not key_fields and not msgs:
                msgs.append("every incoming field is excluded: there is nothing to compare")
        else:
            if c.get("exclude"):
                msgs.append("config.exclude only applies to scope 'all': with scope 'columns' list just the fields that make up the key")
            key_fields = _field_list(self, "columns", c.get("columns"), in_fields, msgs, required=True)

        keep = c.get("keep", "first")
        if keep not in KEEP_RULES:
            msgs.append(f"config.keep must be one of {KEEP_RULES}")
        value_column, sort = c.get("value_column"), c.get("sort")
        sort_keys = []
        if keep in ("min", "max"):
            if value_column not in in_fields:
                msgs.append(f"config.value_column must be an incoming field: the {'smallest' if keep == 'min' else 'largest'} value of it decides which row is kept"
                            if not value_column else f"value_column {value_column!r} does not exist upstream")
            else:
                sort_keys = [(value_column, keep == "max", True)]          # NULL never counts as the smallest or largest value
            if sort:
                msgs.append("config.sort only applies to keep 'sorted_first' and 'sorted_last'")
        elif keep in ("sorted_first", "sorted_last"):
            if not isinstance(sort, list) or not sort:
                msgs.append("config.sort must be a non-empty list of {field, order, nulls}: the order that decides which row is first or last")
            else:
                for k in sort:
                    f = k.get("field") if isinstance(k, dict) else None
                    order = k.get("order", "asc") if isinstance(k, dict) else None
                    nulls = k.get("nulls", "last") if isinstance(k, dict) else None
                    if f not in in_fields:
                        msgs.append(f"sort field {f!r} does not exist upstream")
                    if order not in ("asc", "desc"):
                        msgs.append(f"order for {f!r} must be 'asc' or 'desc'")
                    if nulls not in ("first", "last"):
                        msgs.append(f"nulls for {f!r} must be 'first' or 'last'")
                    sort_keys.append((f, order == "desc", nulls == "last"))
            if value_column:
                msgs.append("config.value_column only applies to keep 'min' and 'max'")
        else:
            if value_column:
                msgs.append("config.value_column only applies to keep 'min' and 'max'")
            if sort:
                msgs.append("config.sort only applies to keep 'sorted_first' and 'sorted_last'")

        nulls = c.get("null_handling", "equal")
        if nulls not in NULL_MODES:
            msgs.append(f"config.null_handling must be one of {NULL_MODES}: 'equal' (NULLs are duplicates of each other) or 'distinct' (a row with a NULL key is never a duplicate)")
        mode = c.get("duplicate_rows", "discard")
        if mode not in DUPLICATE_MODES:
            msgs.append(f"config.duplicate_rows must be one of {DUPLICATE_MODES}")
        _bool_option(c, "trim", msgs)
        _bool_option(c, "case_sensitive", msgs)
        out_cols = _field_list(self, "output_columns", c.get("output_columns"), in_fields, msgs) or list(in_fields)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        self.scope, self.keep, self.key_fields, self.sort_keys = scope, keep, key_fields, sort_keys
        self.null_distinct, self.mode, self.out_cols = nulls == "distinct", mode, out_cols
        self.norm = _Normalizer(c.get("trim", False) is True, c.get("case_sensitive", True) is not False)
        # what a retained row must remember until the end: what leaves the node and what decides the winner
        self.needed = list(dict.fromkeys(out_cols + [k[0] for k in sort_keys]))
        self.seq = 0
        self.groups = {}              # first: key -> rows seen; other rules: key -> [arrival number, row, rows seen]
        self.unkeyed = []             # other rules, null_handling 'distinct': rows with a NULL key, held to keep the arrival order
        self.d = {"rows_checked": 0, "rows_kept": 0, "duplicates_found": 0, "duplicate_groups": 0, "rows_routed": 0, "distinct_keys": 0}
        if nulls == "distinct":
            self.d["null_key_rows"] = 0
        self.details = self.d
        return list(out_cols)

    def link_errors(self):
        linked = "duplicates" in self.linked_outputs
        if self.mode == "route" and not linked:
            return [f"[{self.id}] duplicate_rows is 'route': link the 'duplicates' output to a node, or choose 'discard'"]
        if linked and self.mode != "route":
            return [f"[{self.id}] the 'duplicates' output is linked but duplicate_rows is {self.mode!r}, so nothing would arrive there: choose 'route'"]
        return []

    def _check_room(self, held):
        if held >= _limit(self):
            raise ResourceLimit(f"[{self.id}] more than {_limit(self)} distinct keys to hold in memory: choose fewer or different key fields, or raise settings.max_buffered_rows")

    # -------------------------------------------------------------- comparing
    def _key(self, row):
        out = []
        for f in self.key_fields:
            n = self.norm(row[f])
            if n is None and self.null_distinct:
                return None                                  # never a duplicate of anything
            out.append(n)
        return tuple(out)

    def _before(self, a, b):
        """-1 when row a sorts before row b, 1 when after, 0 when equal in every sort field. NULL position does not depend on asc/desc."""
        for field, desc, nulls_last in self.sort_keys:
            x, y = a[field], b[field]
            if x is None or y is None:
                if x is None and y is None:
                    continue
                return (1 if nulls_last else -1) if x is None else (-1 if nulls_last else 1)
            if ex._category(x) != ex._category(y):
                raise TypeError(f"{field}: cannot compare {x!r} with {y!r}")
            r = -1 if x < y else (1 if x > y else 0)
            if r:
                return -r if desc else r
        return 0

    def _wins(self, new, current):
        """Does the row that just arrived replace the row held for its key?"""
        if self.keep == "last":
            return True
        r = self._before(new, current)
        return r >= 0 if self.keep == "sorted_last" else r < 0     # min, max and sorted_first keep the earliest of equal rows

    # -------------------------------------------------------------- processing
    def consume(self, rows):
        out, dups, rejected, filtered = [], [], [], 0
        d, project, first = self.d, self.out_cols, self.keep == "first"
        for row in rows:
            d["rows_checked"] += 1
            key = self._key(row)
            if key is None:                                              # NULL key with null_handling 'distinct': never a duplicate
                d["null_key_rows"] += 1
                if first:
                    d["rows_kept"] += 1
                    out.append({f: row[f] for f in project})
                else:
                    self.seq += 1
                    self._check_room(len(self.groups) + len(self.unkeyed))
                    self.unkeyed.append([self.seq, {f: row[f] for f in project}])
                continue
            if first:
                n = self.groups.get(key)
                if n is None:
                    self._check_room(len(self.groups))
                    self.groups[key] = 1
                    d["rows_kept"] += 1
                    out.append({f: row[f] for f in project})
                    continue
                self.groups[key] = n + 1
                if n == 1:
                    d["duplicate_groups"] += 1
                loser = row
            else:
                self.seq += 1
                held = self.groups.get(key)
                mine = {f: row[f] for f in self.needed}
                if held is None:
                    self._check_room(len(self.groups) + len(self.unkeyed))
                    self.groups[key] = [self.seq, mine, 1]
                    continue
                try:
                    wins = self._wins(mine, held[1])
                except TypeError as exc:
                    rejected.append((row, "DEDUP_ERROR", f"cannot compare rows of the same key: {exc}"))
                    continue
                held[2] += 1
                if held[2] == 2:
                    d["duplicate_groups"] += 1
                if wins:
                    loser, held[0], held[1] = held[1], self.seq, mine
                else:
                    loser = mine
            d["duplicates_found"] += 1
            if self.mode == "route":
                dups.append({f: loser[f] for f in project})
                d["rows_routed"] += 1
            else:
                filtered += 1
        d["distinct_keys"] = len(self.groups) if first else d["distinct_keys"]
        return Batch(out, rejected, filtered, ports={"duplicates": dups})

    def finish(self, batch_size):
        if self.keep != "first":
            self.d["distinct_keys"] = len(self.groups)
            kept = sorted([[g[0], {f: g[1][f] for f in self.out_cols}] for g in self.groups.values()] + self.unkeyed, key=lambda g: g[0])   # the order in which the kept rows arrived
            self.d["rows_kept"] += len(kept)
            out = [g[1] for g in kept]
            self.groups, self.unkeyed = {}, []
            for i in range(0, len(out), batch_size):
                yield out[i:i + batch_size]
        self.groups, self.unkeyed = {}, []

    def balanced(self, st):
        d = self.d
        return (st["rows_in"] == st["rows_out"] + st["rejected"] + st["filtered"] + d["rows_routed"]
                and d["rows_checked"] == d["rows_kept"] + d["duplicates_found"] + st["rejected"])


# ----------------------------------------------------------------------------- Row Existence
MODES = ("exists", "not_exists")
LOGIC = ("and", "or")
OPERATORS = ("=", "<>", "<", "<=", ">", ">=")
_COMPARE = {"=": operator.eq, "<>": operator.ne, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
ROW_NULL_MODES = ("no_match", "match")


class _Pair:
    """The scope an advanced condition sees: primary fields by their own name, reference fields with the prefix."""
    __slots__ = ("p", "r", "prefix", "cut")

    def __init__(self, p, r, prefix):
        self.p, self.r, self.prefix, self.cut = p, r, prefix, len(prefix)

    def __contains__(self, name):
        if name.startswith(self.prefix) and name[self.cut:] in self.r:
            return True
        return name in self.p

    def __getitem__(self, name):
        if name.startswith(self.prefix) and name[self.cut:] in self.r:
            return self.r[name[self.cut:]]
        return self.p[name]


class RowExistenceOp(Op):
    """Passes the primary rows that have (exists) or do not have (not_exists) a matching reference row.

      conditions       [{primary, reference, operator}] one primary field against one reference field; operator is
                       = (default), <>, <, <=, > or >=
      logic            and (default) | or: how the conditions combine
      expression       optional advanced condition. Primary fields are used by name, reference fields with the prefix
                       (REF_ by default): `REF_END_DATE >= START_DATE`. With conditions too, both must hold.
      null_handling    no_match (default): a NULL matches nothing, not even another NULL (like SQL; so with not_exists
                       a row with a NULL key passes). match: with "=", NULL matches NULL
      trim, case_sensitive   compare text without surrounding blanks / without case
      output_columns   optional: the primary fields that leave the node (default all). Reference fields never do.
    How it is executed, chosen from the settings (the run statistics show it as `strategy`):
      hash_set      every condition is "=" and they are combined with AND: a set of the distinct reference keys
      hash_bucket   an "=" condition plus others or an expression: reference rows grouped by the "=" key; only the
                    rows with the same key are examined
      multi_hash    only "=" conditions combined with OR: one set of keys per condition
      scan          anything else (no "=" condition to hash on, or OR with an expression): every primary row is checked
                    against every reference row, which is slow for large inputs
    """
    kind = "row_existence"
    shape = "join"
    input_ports = {"primary": 1, "reference": 1}
    join_ports = ("primary", "reference")
    multi_input = True

    def out_fields(self, inputs):
        primary, reference = inputs["primary"][0], inputs["reference"][0]
        c, msgs = self.config, []
        mode = c.get("mode", "exists")
        if mode not in MODES:
            msgs.append(f"config.mode must be one of {MODES}")
        logic = c.get("logic", "and")
        if logic not in LOGIC:
            msgs.append(f"config.logic must be one of {LOGIC}")
        nulls = c.get("null_handling", "no_match")
        if nulls not in ROW_NULL_MODES:
            msgs.append(f"config.null_handling must be one of {ROW_NULL_MODES}: 'no_match' (a NULL matches nothing) or 'match' (NULL matches NULL)")
        _bool_option(c, "trim", msgs)
        _bool_option(c, "case_sensitive", msgs)
        prefix = c.get("reference_prefix", "REF_")
        if not isinstance(prefix, str) or not _NAME.match(prefix):
            msgs.append("config.reference_prefix must be a name made of letters, digits and underscore, such as REF_ (the default)")
            prefix = "REF_"

        raw = c.get("conditions") or []
        conds = []
        if not isinstance(raw, list):
            msgs.append("config.conditions must be a list of {primary, reference} pairs")
            raw = []
        for i, cond in enumerate(raw, start=1):
            if not isinstance(cond, dict):
                msgs.append(f"condition {i} must be {{primary, reference, operator}}")
                continue
            p, r, op = cond.get("primary"), cond.get("reference"), cond.get("operator", "=")
            if p not in primary:
                msgs.append(f"condition {i}: field {p!r} does not exist on the primary input")
            if r not in reference:
                msgs.append(f"condition {i}: field {r!r} does not exist on the reference input")
            if op not in OPERATORS:
                msgs.append(f"condition {i}: operator must be one of {OPERATORS}")
            conds.append((p, r, op))

        text = c.get("expression")
        ast, ref_used = None, set()
        if text is not None and not isinstance(text, str):
            msgs.append("config.expression must be text")
        elif text and text.strip():
            try:
                ast = ex.parse(text)
            except ex.ExpressionError as exc:
                msgs.append(f"expression: {exc}")
            if ast is not None:
                clash = sorted(f for f in primary if f.startswith(prefix) and f[len(prefix):] in reference)
                msgs += [f"primary field {f!r} has the same name as reference field {f[len(prefix):]!r} seen through the prefix {prefix!r}: set config.reference_prefix to something else" for f in clash]
                known = set(primary) | {prefix + f for f in reference}
                for used in sorted(ex.fields_in(ast) - known):
                    msgs.append(f"expression uses unknown field {used!r}: use primary fields by name and reference fields as {prefix}<name>")
                msgs += [f"expression uses undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(self.ctx["params"]))]
                ref_used = {f[len(prefix):] for f in ex.fields_in(ast) if f.startswith(prefix) and f[len(prefix):] in reference and f not in primary}
        if not conds and ast is None and not msgs:
            msgs.append("add at least one condition, or an advanced condition expression: without one nothing can be compared")
        out_cols = _field_list(self, "output_columns", c.get("output_columns"), primary, msgs, where="on the primary input") or list(primary)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        self.mode, self.logic, self.null_match = mode, logic, nulls == "match"
        self.conds, self.ast, self.prefix, self.out_cols = conds, ast, prefix, out_cols
        self.norm = _Normalizer(c.get("trim", False) is True, c.get("case_sensitive", True) is not False)
        self.fold = self.norm if (self.norm.trim or not self.norm.case_sensitive) else None     # text is only rewritten when asked
        self.fns = {id(x): _COMPARE[x[2]] for x in conds}
        eq = [i for i, (_, _, op) in enumerate(conds) if op == "="]
        and_like = logic == "and" or len(conds) <= 1
        if and_like and eq and len(eq) == len(conds) and ast is None:
            self.strategy = "hash_set"
        elif and_like and eq:
            self.strategy = "hash_bucket"
        elif logic == "or" and len(conds) > 1 and len(eq) == len(conds) and ast is None:
            self.strategy = "multi_hash"
        else:
            self.strategy = "scan"
        self.eq = eq
        self.hash_p = [conds[i][0] for i in eq]
        self.hash_r = [conds[i][1] for i in eq]
        self.rest = [conds[i] for i in range(len(conds)) if i not in eq] if self.strategy == "hash_bucket" else list(conds)
        # reference fields a stored row must keep: the ones the conditions and the expression read
        self.ref_keep = list(dict.fromkeys([r for _, r, _ in conds] + sorted(ref_used)))
        self.keys, self.sets, self.buckets, self.refs = set(), [set() for _ in conds], {}, []
        self.stored = 0
        self.ref_cats = {r: set() for _, r, _ in conds}
        self.d = {"primary_in": 0, "reference_in": 0, "matched": 0, "unmatched": 0, "reference_keys": 0, "strategy": self.strategy}
        self.details = self.d
        return list(out_cols)

    # -------------------------------------------------------------- reference side
    def _key(self, row, cols):
        out = []
        for col in cols:
            n = self.norm(row[col])
            if n is None and not self.null_match:
                return None                                  # a NULL cannot match
            out.append(n)
        return tuple(out)

    def _store(self, collection_size):
        if collection_size >= _limit(self):
            raise ResourceLimit(f"[{self.id}] the reference input has more than {_limit(self)} {'distinct keys' if self.strategy in ('hash_set', 'multi_hash') else 'rows'} to hold in memory: "
                                "filter it earlier, use fewer conditions, or raise settings.max_buffered_rows")

    def consume_right(self, rows):
        d, strategy, cats = self.d, self.strategy, self.ref_cats
        for row in rows:
            d["reference_in"] += 1
            for _, r, _ in self.conds:
                v = row[r]
                if v is not None:
                    cats[r].add(ex._category(v))
            if strategy == "hash_set":
                k = self._key(row, self.hash_r)
                if k is not None and k not in self.keys:
                    self._store(len(self.keys))
                    self.keys.add(k)
            elif strategy == "hash_bucket":
                k = self._key(row, self.hash_r)
                if k is not None:
                    self._store(self.stored)
                    self.stored += 1
                    self.buckets.setdefault(k, []).append({f: row[f] for f in self.ref_keep})
            elif strategy == "multi_hash":
                for i, (_, r, _) in enumerate(self.conds):
                    n = self.norm(row[r])
                    if n is None and not self.null_match:
                        continue
                    if n not in self.sets[i]:
                        self._store(sum(len(s) for s in self.sets))
                        self.sets[i].add(n)
            else:
                self._store(self.stored)
                self.stored += 1
                self.refs.append({f: row[f] for f in self.ref_keep})

    # -------------------------------------------------------------- primary side
    def _cond_true(self, cond, p, r):
        """One comparison between a primary and a reference row. By now the types are known to be compatible (_type_problem),
        so plain Python comparison is exact: this is the inner loop of the bucket and scan strategies, so it stays small."""
        pc, rc, op = cond
        a, b = p[pc], r[rc]
        if a is None or b is None:
            return self.null_match and op == "=" and a is None and b is None
        if self.fold is not None:
            if a.__class__ is str:
                a = self.fold(a)[1]
            if b.__class__ is str:
                b = self.fold(b)[1]
        try:
            return self.fns[id(cond)](a, b)
        except TypeError as exc:                              # for example a timestamp with and without time zone
            raise ex.EvalError(f"Cannot compare {a!r} with {b!r}: {exc}")

    def _extra_true(self, conds, p, r):
        """The conditions not covered by the hash key, then the expression. Every one of them must hold (or, for logic 'or', any condition)."""
        if conds:
            if self.logic == "or" and self.strategy == "scan":
                for x in conds:
                    if self._cond_true(x, p, r):
                        break
                else:
                    return False
            else:
                for x in conds:
                    if not self._cond_true(x, p, r):
                        return False
        if self.ast is not None:
            return ex.evaluate(self.ast, _Pair(p, r, self.prefix), self.ctx["params"]) is True
        return True

    def _matches(self, row):
        s = self.strategy
        if s == "hash_set":
            k = self._key(row, self.hash_p)
            return k is not None and k in self.keys
        if s == "hash_bucket":
            k = self._key(row, self.hash_p)
            if k is None:
                return False
            return any(self._extra_true(self.rest, row, ref) for ref in self.buckets.get(k, ()))
        if s == "multi_hash":
            for i, (p, _, _) in enumerate(self.conds):
                n = self.norm(row[p])
                if (n is not None or self.null_match) and n in self.sets[i]:
                    return True
            return False
        return any(self._extra_true(self.rest, row, ref) for ref in self.refs)

    def _type_problem(self, row):
        for p, r, _ in self.conds:
            v = row[p]
            cats = self.ref_cats[r]
            if v is not None and cats and ex._category(v) not in cats:
                return (f"{p} holds {_CAT_NAMES[ex._category(v)]} but reference field {r} holds {' and '.join(_CAT_NAMES[x] for x in sorted(cats))}: "
                        "they can never match. Convert one of them upstream (for example in an Expression node with TO_INTEGER or TO_CHAR)")
        return None

    def process_left(self, rows):
        keep, rejected, filtered = [], [], 0
        d, want = self.d, self.mode == "exists"
        for row in rows:
            d["primary_in"] += 1
            problem = self._type_problem(row) if self.conds else None
            if problem:
                rejected.append((row, "TYPE_MISMATCH", problem))
                continue
            try:
                found = self._matches(row)
            except ex.EvalError as exc:
                rejected.append((row, "EXISTENCE_ERROR", str(exc)))
                continue
            d["matched" if found else "unmatched"] += 1
            if found == want:
                keep.append({f: row[f] for f in self.out_cols})
            else:
                filtered += 1
        return Batch(keep, rejected, filtered)

    def finish(self, batch_size):
        self.d["reference_keys"] = len(self.keys) if self.strategy == "hash_set" else len(self.buckets) if self.strategy == "hash_bucket" \
            else sum(len(s) for s in self.sets) if self.strategy == "multi_hash" else len(self.refs)
        self.keys, self.sets, self.buckets, self.refs = set(), [set() for _ in self.conds], {}, []
        return iter(())

    def balanced(self, st):
        d = self.d
        return (st["rows_in"] == d["primary_in"] + d["reference_in"]
                and d["primary_in"] == st["rows_out"] + st["filtered"] + st["rejected"]
                and d["primary_in"] == d["matched"] + d["unmatched"] + st["rejected"])


DEDUP_OPS = {c.kind: c for c in (DeduplicateOp, RowExistenceOp)}
