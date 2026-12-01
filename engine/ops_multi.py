"""Transformations that need more than one row at a time or more than one input:
Sorter and Aggregator (blocking), Joiner (two inputs), Union (several inputs).

Memory rules (design document 9.2): the Joiner holds its RIGHT input in memory (put the smaller input on the
right), the Sorter holds all its rows, the Aggregator holds one small state per group. Each stops with a clear
message when it would exceed settings.max_buffered_rows (default 5,000,000).
"""
import re
from decimal import Decimal

from . import expression as ex
from . import types as tp
from .ops import Batch, Op, ResourceLimit, SpecError

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _limit(op):
    return op.ctx.get("limit_rows", 5_000_000)


def _key(row, fields):
    """Hashable comparison key: values only match within the same kind (a number never matches text or a boolean).
    NULL anywhere means no match (None)."""
    out = []
    for f in fields:
        v = row[f]
        if v is None:
            return None
        out.append((ex._category(v), v))
    return tuple(out)


def _sort_rows(rows, keys):
    """Stable in-place sort by several keys [(field, descending, nulls_last)], last key first. Raises TypeError when a
    key mixes values that cannot be compared. Shared by the Sorter and the Window transformation."""
    for field, desc, nulls_last in reversed(keys):
        null_rank = (1 if nulls_last else -1) * (-1 if desc else 1)
        rows.sort(key=lambda r, f=field, nr=null_rank: (nr, 0) if r[f] is None else (0, r[f]), reverse=desc)


# ----------------------------------------------------------------------------- Sorter
class SorterOp(Op):
    kind = "sorter"
    shape = "blocking"

    def out_fields(self, in_fields):
        keys = self.config.get("keys")
        if not isinstance(keys, list) or not keys:
            raise self.err("config.keys must be a non-empty list of {field, order, nulls}")
        msgs, self.keys = [], []
        for k in keys:
            f, order, nulls = k.get("field"), k.get("order", "asc"), k.get("nulls", "last")
            if f not in in_fields:
                msgs.append(f"sort field {f!r} does not exist upstream")
            if order not in ("asc", "desc"):
                msgs.append(f"order for {f!r} must be 'asc' or 'desc'")
            if nulls not in ("first", "last"):
                msgs.append(f"nulls for {f!r} must be 'first' or 'last'")
            self.keys.append((f, order == "desc", nulls == "last"))
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.rows, self.details = [], {}
        return list(in_fields)

    def consume(self, rows):
        if len(self.rows) + len(rows) > _limit(self):
            raise ResourceLimit(f"[{self.id}] more than {_limit(self)} rows to sort in memory; filter earlier or raise settings.max_buffered_rows")
        self.rows.extend(rows)
        return Batch([], [], 0)

    def finish(self, batch_size):
        rows = self.rows
        try:
            _sort_rows(rows, self.keys)
        except TypeError as exc:
            raise RuntimeError(f"[{self.id}] cannot sort: a sort field mixes values that cannot be compared ({exc})")
        self.details = {"sorted_rows": len(rows)}
        self.rows = []
        for i in range(0, len(rows), batch_size):
            yield rows[i:i + batch_size]


# ----------------------------------------------------------------------------- Aggregator
_FUNCS = ("sum", "count", "count_all", "min", "max", "avg")


def _initial(fn):
    return {"count": 0, "count_all": 0, "avg": (None, 0)}.get(fn)


def _step(fn, state, v):
    """New state after one value. Raises EvalError when the value cannot be used (the row is rejected)."""
    if fn == "count_all":
        return state + 1
    if fn == "count":
        return state + (v is not None)
    if v is None:
        return state
    if fn in ("sum", "avg"):
        if ex._category(v) != "number":
            raise ex.EvalError(f"cannot {fn} a non-number {v!r}")
        if fn == "sum":
            return v if state is None else ex._arith("+", state, v)
        total, n = state
        return (v if total is None else ex._arith("+", total, v), n + 1)
    # min / max
    if state is None:
        return v
    return v if ex._compare("<" if fn == "min" else ">", v, state) else state


def _final(fn, state):
    if fn == "avg":
        total, n = state
        if n == 0:
            return None
        return total / n if isinstance(total, float) else Decimal(total) / Decimal(n)
    return state


class AggregatorOp(Op):
    kind = "aggregator"
    shape = "blocking"

    def out_fields(self, in_fields):
        group_by = self.config.get("group_by") or []
        aggs = self.config.get("aggregates")
        if not isinstance(group_by, list) or not isinstance(aggs, list) or (not aggs and not group_by):
            raise self.err("config needs group_by and/or a non-empty aggregates list")
        msgs = [f"group_by field {g!r} does not exist upstream" for g in group_by if g not in in_fields]
        names, self.aggs = set(group_by), []
        for a in aggs:
            name, fn, f = a.get("name"), a.get("function"), a.get("field")
            if not name or not _NAME.match(str(name)):
                msgs.append(f"aggregate name {name!r} is not a valid field name"); continue
            if name in names:
                msgs.append(f"output name {name!r} is used twice")
            names.add(name)
            if fn not in _FUNCS:
                msgs.append(f"aggregate {name}: function must be one of {_FUNCS}")
            elif fn != "count_all" and f not in in_fields:
                msgs.append(f"aggregate {name}: field {f!r} does not exist upstream")
            self.aggs.append((name, fn, f))
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.group_by = list(group_by)
        self.groups, self.grouped, self.details = {}, 0, {}
        return list(group_by) + [n for n, _, _ in self.aggs]

    def consume(self, rows):
        rejected = []
        for row in rows:
            k = tuple((ex._category(row[g]), row[g]) if row[g] is not None else None for g in self.group_by)
            entry = self.groups.get(k)
            try:   # compute every new state first, so a bad value never leaves a half-updated group
                base = entry[1] if entry else [_initial(fn) for _, fn, _ in self.aggs]
                new = [_step(fn, base[i], row[f] if f is not None else None) for i, (_, fn, f) in enumerate(self.aggs)]
            except ex.EvalError as exc:
                rejected.append((row, "AGGREGATE_ERROR", str(exc)))
                continue
            if entry is None:
                if len(self.groups) >= _limit(self):
                    raise ResourceLimit(f"[{self.id}] more than {_limit(self)} groups; raise settings.max_buffered_rows")
                self.groups[k] = (tuple(row[g] for g in self.group_by), new)
            else:
                entry[1][:] = new
            self.grouped += 1
        return Batch([], rejected, 0)

    def finish(self, batch_size):
        if not self.groups and not self.group_by:       # a global aggregate of nothing is still one row (like SQL)
            self.groups[()] = ((), [_initial(fn) for _, fn, _ in self.aggs])
        out = [dict(zip(self.group_by, keys), **{n: _final(fn, st) for (n, fn, _), st in zip(self.aggs, states)})
               for keys, states in self.groups.values()]
        self.details = {"groups": len(out), "grouped_rows": self.grouped}
        self.groups = {}
        for i in range(0, len(out), batch_size):
            yield out[i:i + batch_size]

    def balanced(self, st):
        return st["rows_in"] == self.details.get("grouped_rows", -1) + st["rejected"] and st["rows_out"] == self.details.get("groups", -1)


# ----------------------------------------------------------------------------- Union
class UnionOp(Op):
    kind = "union"
    shape = "union"
    input_ports = {"in": 50}
    multi_input = True
    min_links = {"in": 2}

    def out_fields(self, inputs):
        lists = inputs["in"]
        first = lists[0]
        msgs = []
        for i, f in enumerate(lists[1:], start=2):
            missing, extra = sorted(set(first) - set(f)), sorted(set(f) - set(first))
            if missing or extra:
                msgs.append(f"input {i} has different fields than input 1 (missing: {missing or 'none'}; extra: {extra or 'none'})")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.fields = list(first)
        return list(first)

    def process(self, rows):
        return Batch([{f: r[f] for f in self.fields} for r in rows], [], 0)


# ----------------------------------------------------------------------------- Joiner
JOIN_TYPES = ("inner", "left", "right", "full")
CONDITION_MODES = ("simple", "advanced")


def _equality_keys(ast, left_names, right_names):
    """Pairs (left field, right field) from the top-level AND parts of a condition that are plain `left = right`.
    They let the Joiner look candidates up by key; the whole condition is still evaluated on every candidate pair."""
    parts, stack = [], [ast]
    while stack:
        n = stack.pop()
        if n[0] == "bin" and n[1] == "AND":
            stack.extend((n[3], n[2]))
        else:
            parts.append(n)
    keys = []
    for n in parts:
        if n[0] == "bin" and n[1] == "=" and n[2][0] == "field" and n[3][0] == "field":
            a, b = n[2][1], n[3][1]
            if a in left_names and b in right_names:
                keys.append((a, b))
            elif b in left_names and a in right_names:
                keys.append((b, a))
    return keys


class JoinerOp(Op):
    kind = "joiner"
    shape = "join"
    input_ports = {"left": 1, "right": 1}
    multi_input = True
    upstream_types = None          # {"left": [types], "right": [types]}; the graph builder fills it in before out_fields() runs

    def _output_plan(self, left, right, msgs):
        """[(side, input field, output name)] for every column that leaves the node."""
        c = self.config
        prefix = c.get("right_prefix", "right_")
        cols = c.get("output_columns")
        if cols is None:                                    # not customised: every field; a right field whose name is already used gets the prefix
            used, plan = {f.lower() for f in left}, [("left", f, f) for f in left]
            for r in right:
                name = r if r.lower() not in used else f"{prefix}{r}"
                if name.lower() in used:
                    msgs.append(f"output field {name!r} appears twice (column name conflict): set config.right_prefix to something that makes the names unique")
                used.add(name.lower())
                plan.append(("right", r, name))
            return plan
        if not isinstance(cols, list):
            msgs.append("config.output_columns must be a list of {side, name, output, include}")
            return []
        plan = []
        for i, col in enumerate(cols, start=1):
            if not isinstance(col, dict) or col.get("side") not in ("left", "right") or not isinstance(col.get("name"), str):
                msgs.append(f"output column {i} needs a side ('left' or 'right') and a name")
                continue
            side, name = col["side"], col["name"]
            if (left if side == "left" else right).count(name) == 0:
                if col.get("include", True):
                    msgs.append(f"output column {name!r} does not exist on the {side} input any more: remove it or reconnect the input")
                continue
            if not col.get("include", True):
                continue
            out = col.get("output") or name
            if not _NAME.match(str(out)):
                msgs.append(f"output column name {out!r} is not valid (letters, digits and underscore, not starting with a digit)")
            plan.append((side, name, out))
        if not plan and not msgs:
            msgs.append("no output columns are selected: tick at least one, or nothing leaves this node")
        seen = {}
        for side, name, out in plan:
            other = seen.get(out.lower())
            if other:
                msgs.append(f"column name conflict in the output columns: {other[1]!r} ({other[0]} input) and {out!r} ({side} input) are the same name "
                            f"(names are compared ignoring upper/lower case): rename one of them")
            else:
                seen[out.lower()] = (side, out)
        return plan

    def out_fields(self, inputs):
        left, right = inputs["left"][0], inputs["right"][0]
        ltypes = ((self.upstream_types or {}).get("left") or [{}])[0]
        rtypes = ((self.upstream_types or {}).get("right") or [{}])[0]
        c = self.config
        jt, conds, mode = c.get("join_type", "inner"), c.get("conditions"), c.get("condition_mode", "simple")
        msgs = []
        if jt not in JOIN_TYPES:
            msgs.append(f"join_type must be one of {JOIN_TYPES}")
        if mode not in CONDITION_MODES:
            msgs.append(f"condition_mode must be one of {CONDITION_MODES}")
            mode = "simple"
        self.mode, self.cond_ast, self.cond_keys = mode, None, []
        # the names an advanced condition can use: every left field, and every right field under the name it has next to the left ones
        prefix = c.get("right_prefix", "right_")
        used, self.right_in_scope = {f.lower() for f in left}, []
        for r in right:
            name = r if r.lower() not in used else f"{prefix}{r}"
            used.add(name.lower())
            self.right_in_scope.append((r, name))
        if mode == "simple":
            if not isinstance(conds, list) or not conds:
                msgs.append("config.conditions must list at least one {left, right} pair")
                conds = []
            for cond in conds:
                lf, rf = cond.get("left"), cond.get("right")
                if lf not in left:
                    msgs.append(f"condition field {lf!r} does not exist on the left input")
                if rf not in right:
                    msgs.append(f"condition field {rf!r} does not exist on the right input")
                if lf in left and rf in right and not tp.compatible(ltypes.get(lf), rtypes.get(rf)):
                    msgs.append(f"data type mismatch in the join condition: left field {lf!r} is {ltypes[lf]} but right field {rf!r} is {rtypes[rf]}. "
                                f"Choose columns of the same type (all number types can be joined with each other)")
        else:
            self._check_advanced(c.get("condition"), left, right, ltypes, rtypes, msgs)
        plan = self._output_plan(left, right, msgs)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.join_type, self.left_fields, self.right_fields = jt, list(left), list(right)
        self.out_plan = plan
        self.right_map = [(r, o) for side, r, o in plan if side == "right"]
        self.out_type_map = {o: (ltypes if side == "left" else rtypes).get(n) for side, n, o in plan if (ltypes if side == "left" else rtypes).get(n)}
        self.lkeys, self.rkeys = ([x["left"] for x in conds], [x["right"] for x in conds]) if mode == "simple" else ([a for a, _ in self.cond_keys], [b for _, b in self.cond_keys])
        self.table, self.build_rows, self._unkeyed = {}, 0, []
        self.d = {"left_in": 0, "right_in": 0, "left_matched": 0, "left_unmatched": 0, "left_rejected": 0, "right_matched": 0, "right_unmatched": 0, "pairs": 0}
        self.details = self.d
        return [o for _, _, o in plan]

    def _check_advanced(self, text, left, right, ltypes, rtypes, msgs):
        try:
            ast = ex.parse(text)
        except ex.ExpressionError as exc:
            msgs.append(f"advanced condition: {exc}")
            return
        scope_types = dict(ltypes)
        for r, name in self.right_in_scope:
            if rtypes.get(r):
                scope_types[name] = rtypes[r]
        scope = set(left) | {name for _, name in self.right_in_scope}
        lowered = {n.lower(): n for n in scope}
        mine = []
        for f in sorted(ex.fields_in(ast) - scope):
            hint = f" (did you mean {lowered[f.lower()]!r}?)" if f.lower() in lowered else ""
            mine.append(f"advanced condition uses unknown column {f!r}{hint}")
        mine += [f"advanced condition uses undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(self.ctx["params"]))]
        if not mine:
            problems, _ = tp.check_condition(ast, scope_types, self.ctx["params"])
            mine += [f"{m} (in the advanced join condition)" for m in problems]
        msgs += mine
        if not mine:
            self.cond_ast = ast
            self.cond_keys = _equality_keys(ast, set(left), {name for _, name in self.right_in_scope})
            # the lookup key of a right field is the field's own name in the right rows
            back = {name: r for r, name in self.right_in_scope}
            self.cond_keys = [(a, back[b]) for a, b in self.cond_keys]

    def consume_right(self, rows):
        if self.build_rows + len(rows) > _limit(self):
            raise ResourceLimit(f"[{self.id}] the right input has more than {_limit(self)} rows to hold in memory: put the smaller input on the right, or raise settings.max_buffered_rows")
        self.build_rows += len(rows)
        self.d["right_in"] += len(rows)
        for row in rows:
            k = _key(row, self.rkeys) if self.rkeys else ()
            entry = [row, False]
            if k is None:
                self._unkeyed.append(entry)         # a NULL key can never match
            else:
                self.table.setdefault(k, []).append(entry)

    def _combine(self, left_row, right_row):
        out = {}
        for side, name, o in self.out_plan:
            src = left_row if side == "left" else right_row
            out[o] = src[name] if src is not None else None
        return out

    def _candidates(self, row):
        k = _key(row, self.lkeys) if self.lkeys else ()
        return self.table.get(k) if k is not None else None

    def _all_entries(self):
        for entries in self.table.values():
            yield from entries

    def _advanced_matches(self, row):
        """Right entries for which the whole condition is true for this left row. Raises EvalError for a row it cannot judge."""
        entries = self._candidates(row) if self.lkeys else list(self._all_entries())
        found = []
        for entry in entries or ():
            scope = dict(row)
            for r, name in self.right_in_scope:
                scope[name] = entry[0][r]
            if ex.evaluate(self.cond_ast, scope, self.ctx["params"]) is True:
                found.append(entry)
        return found

    def process_left(self, rows):
        out, dropped, rejected = [], 0, []
        keep_unmatched = self.join_type in ("left", "full")
        for row in rows:
            self.d["left_in"] += 1
            if self.mode == "advanced":
                try:
                    matches = self._advanced_matches(row)
                except ex.EvalError as exc:
                    self.d["left_rejected"] += 1
                    rejected.append((row, "JOIN_CONDITION_ERROR", str(exc)))
                    continue
            else:
                matches = self._candidates(row)
            if matches:
                self.d["left_matched"] += 1
                for entry in matches:
                    if not entry[1]:
                        entry[1] = True
                        self.d["right_matched"] += 1
                    out.append(self._combine(row, entry[0]))
                    self.d["pairs"] += 1
            else:
                self.d["left_unmatched"] += 1
                if keep_unmatched:
                    out.append(self._combine(row, None))
                else:
                    dropped += 1
        return Batch(out, rejected, dropped)

    def finish(self, batch_size):
        emit = self.join_type in ("right", "full")
        out = []
        for entries in list(self.table.values()) + [self._unkeyed]:
            for row, matched in entries:
                if not matched:
                    self.d["right_unmatched"] += 1
                    if emit:
                        out.append(self._combine(None, row))
        self.table, self._unkeyed = {}, []
        for i in range(0, len(out), batch_size):
            yield out[i:i + batch_size]

    def balanced(self, st):
        d = self.d
        emitted = d["pairs"] + (d["left_unmatched"] if self.join_type in ("left", "full") else 0) + (d["right_unmatched"] if self.join_type in ("right", "full") else 0)
        return (d["left_in"] == d["left_matched"] + d["left_unmatched"] + d["left_rejected"] and d["right_in"] == d["right_matched"] + d["right_unmatched"]
                and st["rows_out"] == emitted and st["rows_in"] == d["left_in"] + d["right_in"])


MULTI_OPS = {c.kind: c for c in (SorterOp, AggregatorOp, UnionOp, JoinerOp)}
