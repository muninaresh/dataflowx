"""The Rank transformation (M32): ranks the rows of each partition and can keep only the Top N or Bottom N of them.

It is a focused front end to the Window transformation (engine/ops_window.py): partitioning, ordering and the three ranking
functions are the Window's own code (WindowOp.consume / _compute and the Sorter's _sort_rows), not a second copy. What Rank adds is
the part Window does not have: Top N / Bottom N selection, one output field with a chosen datatype, and its own validation messages.

Configuration
    partition_by : [field, ...]                      rows with the same values form one partition (empty = one partition for all rows)
    order_by     : [{field, order, nulls}, ...]      ranking columns in priority order; order 'asc' | 'desc'; nulls 'first' | 'last'
                                                     (same keys as the Sorter and the Window). At least one is required.
    function     : 'rank' | 'dense_rank' | 'row_number'                      default 'rank'
    output       : name of the new rank field                                default 'RANK'
    type         : 'integer' | 'decimal' | 'float' | 'string'                default 'integer'
    selection    : 'all' | 'top' | 'bottom'                                  default 'all'
    n            : whole number >= 1, required for 'top' and 'bottom'
    ties         : 'keep' | 'exact'                                          default 'keep'  (only matters for Top / Bottom N)

Ranking functions (identical to the Window)
    rank          1, 2, 2, 4   equal ranking values share a rank, the next rank is skipped
    dense_rank    1, 2, 2, 3   equal ranking values share a rank, no gaps
    row_number    1, 2, 3, 4   every row gets its own number; equal values keep their arrival order, so results are repeatable

Rank numbers always follow the configured order (rank 1 = the row the order puts first inside its partition).
Two rows tie when ALL ranking columns are equal; an empty value is equal to another empty value.

Top N / Bottom N  (inside every partition, or over all rows when there is no partition)
    Top N     keeps the N HIGHEST rows: the end of the order where the largest values of the FIRST ranking column are.
    Bottom N  keeps the N LOWEST rows: the end where its smallest values are.
    Ascending order puts the largest values last and descending puts them first, so "Descending + Top" and "Ascending + Bottom" keep the
    rows ranked 1..N. The opposite pairings keep the rows at the other end of the order; their rank numbers are still the ones of the
    configured order (for example 8, 9, 10 of 10).
    Empty values sit where Nulls first / Nulls last puts them, so they count as the lowest values at the beginning of the order and as the
    highest at its end (ascending + nulls last = empty values are the highest).
    Ties (ties = 'keep', the default): "N" is counted with the SELECTED ranking function, from the end that is kept:
        rank        every row whose rank is <= N stays, so a tie that crosses the boundary keeps ALL its rows (more than N rows can leave)
        dense_rank  every row whose dense rank is <= N stays: N distinct values
        row_number  exactly N rows (a row number has no ties)
    ties = 'exact': never more than N rows; of rows that tie at the boundary, the ones that arrived first stay.

Statistics: partitions, ranked_rows (rows that entered the ranking), rows_excluded (rows removed by Top / Bottom N).
The node holds every row in memory (like the Sorter and the Window) and stops with a clear message above settings.max_buffered_rows.
"""
from decimal import Decimal

from .ops import SpecError
from .ops_multi import _NAME, _sort_rows
from .ops_window import WindowOp

FUNCTIONS = {"rank": "Rank", "dense_rank": "Dense Rank", "row_number": "Row Number"}
OUTPUT_TYPES = ("integer", "decimal", "float", "string")
SELECTIONS = ("all", "top", "bottom")
TIES = ("keep", "exact")


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


class RankOp(WindowOp):
    kind = "rank"
    shape = "blocking"

    # ------------------------------------------------------------------ validation
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        part, order = c.get("partition_by") or [], c.get("order_by") or []
        if not isinstance(part, list) or any(not isinstance(p, str) for p in part):
            raise self.err("config.partition_by must be a list of field names")
        if not isinstance(order, list) or any(not isinstance(k, dict) for k in order):
            raise self.err("config.order_by must be a list of {field, order, nulls}")

        function = c.get("function", "rank")
        output = c.get("output", "RANK")
        typ = c.get("type", "integer")
        selection = c.get("selection", "all")
        ties = c.get("ties", "keep")
        n = c.get("n")

        seen = set()
        for p in part:
            if p not in in_fields:
                msgs.append(f"partition field {p!r} does not exist upstream")
            if p in seen:
                msgs.append(f"partition field {p!r} is listed twice")
            seen.add(p)
        if not order:
            msgs.append("Rank needs at least one ranking column: add a field to order by")
        keys, seen = [], set()
        for k in order:
            f, direction, nulls = k.get("field"), k.get("order", "asc"), k.get("nulls", "last")
            if not f:
                msgs.append("a ranking column has no field chosen")
            elif f not in in_fields:
                msgs.append(f"ranking column {f!r} does not exist upstream")
            if f in seen:
                msgs.append(f"ranking column {f!r} is listed twice")
            seen.add(f)
            if direction not in ("asc", "desc"):
                msgs.append(f"sort direction for {f!r} must be 'asc' or 'desc'")
            if nulls not in ("first", "last"):
                msgs.append(f"null position for {f!r} must be 'first' or 'last'")
            keys.append((f, direction == "desc", nulls == "last"))

        if function not in FUNCTIONS:
            msgs.append(f"function must be one of {sorted(FUNCTIONS)}, not {function!r}")
        if not isinstance(output, str) or not _NAME.match(output):
            msgs.append("the rank output field name must be letters, digits and underscore, not starting with a digit")
        elif output in in_fields:
            msgs.append(f"the rank output field name {output!r} is already used by an incoming field: choose another name")
        if typ not in OUTPUT_TYPES:
            msgs.append(f"output datatype {typ!r} cannot hold a rank: choose one of {list(OUTPUT_TYPES)}")
        if selection not in SELECTIONS:
            msgs.append(f"selection must be one of {list(SELECTIONS)}, not {selection!r}")
        elif selection != "all" and not _whole(n):
            msgs.append(f"{'Top' if selection == 'top' else 'Bottom'} N needs N as a whole number of at least 1" + (f", not {n!r}" if n is not None else ""))
        if ties not in TIES:
            msgs.append(f"ties must be one of {list(TIES)}, not {ties!r}")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        # the state WindowOp.consume / _compute work with
        self.part, self.keys = list(part), keys
        self.steps = [{"name": output, "function": function, "field": None}]
        self.out_names, self.order_fields, self.numeric_fields = [output], [k[0] for k in keys], []
        self.groups, self.held, self.details = {}, 0, {}
        self.function, self.output, self.out_type = function, output, typ
        self.selection, self.n, self.ties = selection, n, ties
        return list(in_fields) + [output]

    # ------------------------------------------------------------------ running (consume() is the Window's)
    def _cast(self, number):
        t = self.out_type
        return number if t == "integer" else Decimal(number) if t == "decimal" else float(number) if t == "float" else str(number)

    def _kept(self, keys):
        """Positions (in the sorted partition) of the rows that stay. Counting starts at the kept end; inside a run of tied rows the
        one that arrived first counts first, whichever end is kept."""
        n = len(keys)
        if self.selection == "all" or n == 0:
            return list(range(n))
        runs, start = [], 0
        for i in range(1, n + 1):
            if i == n or keys[i] != keys[i - 1]:
                runs.append(list(range(start, i)))
                start = i
        from_front = (self.selection == "top") == self.keys[0][1]       # descending puts the largest values first
        if not from_front:
            runs.reverse()
        keep, seen, dense = [], 0, 0
        for run in runs:
            rank, dense = seen + 1, dense + 1
            if self.function == "row_number" or self.ties == "exact":
                keep.extend(run[:max(0, self.n - seen)])
            elif (rank if self.function == "rank" else dense) <= self.n:
                keep.extend(run)
            else:
                break
            seen += len(run)
            if seen >= self.n and (self.function == "row_number" or self.ties == "exact"):
                break
        return sorted(keep)

    def finish(self, batch_size):
        buf, partitions, ranked, excluded = [], 0, 0, 0
        for key in list(self.groups):
            rows = self.groups.pop(key)
            partitions += 1
            try:
                _sort_rows(rows, self.keys)
            except TypeError as exc:
                raise RuntimeError(f"[{self.id}] cannot rank a partition: a ranking column mixes values that cannot be compared ({exc})")
            ranks = self._compute(rows)
            kept = self._kept([tuple(r[f] for f in self.order_fields) for r in rows])
            ranked += len(rows)
            excluded += len(rows) - len(kept)
            for i in kept:
                buf.append({**rows[i], self.output: self._cast(ranks[i][self.output])})
            while len(buf) >= batch_size:
                yield buf[:batch_size]
                buf = buf[batch_size:]
        self.details = {"partitions": partitions, "ranked_rows": ranked, "rows_excluded": excluded}
        if buf:
            yield buf

    def balanced(self, st):
        d = self.details
        return st["rows_in"] == st["rejected"] + d.get("ranked_rows", -1) and st["rows_out"] == d.get("ranked_rows", -2) - d.get("rows_excluded", 0)


RANK_OPS = {RankOp.kind: RankOp}
