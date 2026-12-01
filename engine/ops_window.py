"""The Window transformation: analytic functions over partitions of rows (like SQL's  fn() OVER (PARTITION BY .. ORDER BY ..)).

Configuration
    partition_by : [field, ...]                       rows with the same values form one partition (empty = one partition for all rows)
    order_by     : [{field, order, nulls}, ...]       order inside each partition (same keys as the Sorter)
    functions    : [{name, function, field?, ...}]    each adds one output field named `name`

Functions (the "function" value) and what each needs:
    row_number    1, 2, 3 ... inside the partition                                         (ORDER BY optional)
    rank          same rank for ties, gaps after ties (1, 1, 3)                            ORDER BY needed
    dense_rank    same rank for ties, no gaps (1, 1, 2)                                    ORDER BY needed
    lag / lead    value of `field` from `offset` rows before / after (default 1);          ORDER BY needed
                  `default` is used when there is no such row (otherwise empty)
    first_value   value of `field` in the first row of the partition                      ORDER BY needed
    last_value    value of `field` in the last row of the partition (the WHOLE partition,  ORDER BY needed
                  not "up to the current row" as the SQL default frame would give)
    running_sum   sum of `field` from the first row of the partition up to this row         ORDER BY needed
    moving_avg    average of `field` over `preceding` rows before, this row and             ORDER BY needed
                  `following` rows after (default 0); empty values are ignored

Rules
  * Ties (rank, dense_rank) are rows whose ORDER BY values are all equal.  An empty value is its own value.
  * running_sum and moving_avg ignore empty values; a non-number is rejected (WINDOW_ERROR), the row does not enter the window.
  * Rows leave GROUPED BY PARTITION (partitions in the order they first appear), in ORDER BY order inside each one.
    Rows with equal ORDER BY values keep their arrival order, so results are repeatable.
  * The node holds every row in memory (like the Sorter) and stops with a clear message above settings.max_buffered_rows.
"""
from decimal import Decimal

from . import expression as ex
from .ops import Batch, Op, ResourceLimit, SpecError
from .ops_multi import _NAME, _final, _limit, _sort_rows

# function -> (needs an input field, needs ORDER BY, label)
FUNCTIONS = {
    "row_number": (False, False, "ROW_NUMBER"),
    "rank": (False, True, "RANK"),
    "dense_rank": (False, True, "DENSE_RANK"),
    "lag": (True, True, "LAG"),
    "lead": (True, True, "LEAD"),
    "first_value": (True, True, "FIRST_VALUE"),
    "last_value": (True, True, "LAST_VALUE"),
    "running_sum": (True, True, "Running SUM"),
    "moving_avg": (True, True, "Moving AVG"),
}
NUMERIC = ("running_sum", "moving_avg")


def _whole(v, minimum):
    return isinstance(v, int) and not isinstance(v, bool) and v >= minimum


class WindowOp(Op):
    kind = "window"
    shape = "blocking"

    # ------------------------------------------------------------------ validation
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        part = c.get("partition_by") or []
        order = c.get("order_by") or []
        funcs = c.get("functions")
        if not isinstance(part, list) or any(not isinstance(p, str) for p in part):
            raise self.err("config.partition_by must be a list of field names")
        if not isinstance(order, list) or any(not isinstance(k, dict) for k in order):
            raise self.err("config.order_by must be a list of {field, order, nulls}")
        if not isinstance(funcs, list) or not funcs:
            raise self.err("config.functions must be a non-empty list of {name, function, ...}: add at least one window function")

        seen_part = set()
        for p in part:
            if p not in in_fields:
                msgs.append(f"partition field {p!r} does not exist upstream")
            if p in seen_part:
                msgs.append(f"partition field {p!r} is listed twice")
            seen_part.add(p)
        keys = []
        for k in order:
            f, direction, nulls = k.get("field"), k.get("order", "asc"), k.get("nulls", "last")
            if f not in in_fields:
                msgs.append(f"order field {f!r} does not exist upstream")
            if direction not in ("asc", "desc"):
                msgs.append(f"order for {f!r} must be 'asc' or 'desc'")
            if nulls not in ("first", "last"):
                msgs.append(f"nulls for {f!r} must be 'first' or 'last'")
            keys.append((f, direction == "desc", nulls == "last"))

        names, steps, out_names = set(in_fields), [], []
        for i, fn in enumerate(funcs, start=1):
            if not isinstance(fn, dict):
                msgs.append(f"function {i} must be an object")
                continue
            name, kind, field = fn.get("name"), fn.get("function"), fn.get("field")
            tag = f"function {name!r}" if name else f"function {i}"
            if not name or not _NAME.match(str(name)):
                msgs.append(f"{tag}: the output name must be letters, digits and underscore, not starting with a digit")
            elif name in names:
                msgs.append(f"{tag}: the output name is already used" + (" by an incoming field: choose another name" if name in in_fields else ""))
            else:
                names.add(name)
            if kind not in FUNCTIONS:
                msgs.append(f"{tag}: function must be one of {sorted(FUNCTIONS)}")
                continue
            needs_field, needs_order, label = FUNCTIONS[kind]
            if needs_order and not keys:
                msgs.append(f"{tag} ({label}) needs an ORDER BY: add at least one order field")
            if needs_field and field not in in_fields:
                msgs.append(f"{tag} ({label}) needs an input field that exists upstream" + (f", {field!r} does not" if field else ""))
            step = {"name": name, "function": kind, "field": field if needs_field else None}
            if kind in ("lag", "lead"):
                offset = fn.get("offset", 1)
                if not _whole(offset, 1):
                    msgs.append(f"{tag}: offset must be a whole number of at least 1")
                default = fn.get("default")
                if isinstance(default, (dict, list)):
                    msgs.append(f"{tag}: default must be a single value (text, number, true/false) or empty")
                if isinstance(default, float):
                    default = Decimal(str(default))
                step.update(offset=offset, default=default)
            elif kind == "moving_avg":
                pre, fol = fn.get("preceding"), fn.get("following", 0)
                if not _whole(pre, 0):
                    msgs.append(f"{tag}: preceding is required: a whole number of at least 0 (rows before the current row)")
                if not _whole(fol, 0):
                    msgs.append(f"{tag}: following must be a whole number of at least 0 (rows after the current row)")
                step.update(preceding=pre, following=fol)
            steps.append(step)
            if name:
                out_names.append(name)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.part, self.keys, self.steps, self.out_names = list(part), keys, steps, out_names
        self.order_fields = [k[0] for k in keys]
        self.numeric_fields = sorted({s["field"] for s in steps if s["function"] in NUMERIC})
        self.groups, self.held, self.details = {}, 0, {}
        return list(in_fields) + out_names

    # ------------------------------------------------------------------ running
    def consume(self, rows):
        if self.held + len(rows) > _limit(self):
            raise ResourceLimit(f"[{self.id}] more than {_limit(self)} rows to hold for the window; filter earlier or raise settings.max_buffered_rows")
        rejected = []
        for row in rows:
            bad = next(((f, row[f]) for f in self.numeric_fields if row[f] is not None and ex._category(row[f]) != "number"), None)
            if bad:
                rejected.append((row, "WINDOW_ERROR", f"{bad[0]}: cannot sum or average a non-number {bad[1]!r}"))
                continue
            key = tuple((ex._category(row[p]), row[p]) if row[p] is not None else None for p in self.part)
            self.groups.setdefault(key, []).append(row)
            self.held += 1
        return Batch([], rejected, 0)

    def finish(self, batch_size):
        buf, partitions, rows_done = [], 0, 0
        for key in list(self.groups):
            rows = self.groups.pop(key)
            partitions += 1
            if self.keys:
                try:
                    _sort_rows(rows, self.keys)
                except TypeError as exc:
                    raise RuntimeError(f"[{self.id}] cannot order a partition: an order field mixes values that cannot be compared ({exc})")
            extras = self._compute(rows)
            rows_done += len(rows)
            for row, extra in zip(rows, extras):
                buf.append({**row, **extra})
            while len(buf) >= batch_size:
                yield buf[:batch_size]
                buf = buf[batch_size:]
        self.details = {"partitions": partitions, "windowed_rows": rows_done}
        if buf:
            yield buf

    def _compute(self, rows):
        n = len(rows)
        keys = [tuple(r[f] for f in self.order_fields) for r in rows]
        extras = [dict() for _ in range(n)]
        for st in self.steps:
            name, kind, f = st["name"], st["function"], st["field"]
            if kind == "row_number":
                vals = list(range(1, n + 1))
            elif kind in ("rank", "dense_rank"):
                vals, rank, dense = [], 0, 0
                for i in range(n):
                    if i == 0 or keys[i] != keys[i - 1]:
                        rank, dense = i + 1, dense + 1
                    vals.append(rank if kind == "rank" else dense)
            elif kind in ("lag", "lead"):
                step = -st["offset"] if kind == "lag" else st["offset"]
                vals = [rows[i + step][f] if 0 <= i + step < n else st["default"] for i in range(n)]
            elif kind == "first_value":
                vals = [rows[0][f]] * n
            elif kind == "last_value":
                vals = [rows[-1][f]] * n
            elif kind == "running_sum":
                vals, total = [], None
                for r in rows:
                    v = r[f]
                    if v is not None:
                        total = v if total is None else ex._arith("+", total, v)
                    vals.append(total)
            else:
                vals = self._moving_avg(rows, f, st["preceding"], st["following"])
            for extra, v in zip(extras, vals):
                extra[name] = v
        return extras

    @staticmethod
    def _moving_avg(rows, f, preceding, following):
        n = len(rows)
        values = [r[f] for r in rows]
        floaty = any(isinstance(v, float) for v in values)
        if floaty:                                              # float sums drift when subtracted: add each frame directly
            out = []
            for i in range(n):
                frame = [v for v in values[max(0, i - preceding): i + following + 1] if v is not None]
                out.append(sum(float(v) for v in frame) / len(frame) if frame else None)
            return out
        sums, counts = [0], [0]                                 # prefix sums: any frame in O(1), exact for integers and decimals
        for v in values:
            sums.append(sums[-1] if v is None else ex._arith("+", sums[-1], v))
            counts.append(counts[-1] + (v is not None))
        out = []
        for i in range(n):
            lo, hi = max(0, i - preceding), min(n, i + following + 1)
            cnt = counts[hi] - counts[lo]
            out.append(_final("avg", (ex._arith("-", sums[hi], sums[lo]), cnt)) if cnt else None)
        return out

    def balanced(self, st):
        return st["rows_in"] == st["rejected"] + self.details.get("windowed_rows", -1) and st["rows_out"] == self.details.get("windowed_rows", -2)


WINDOW_OPS = {WindowOp.kind: WindowOp}
