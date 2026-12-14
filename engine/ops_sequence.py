"""Sequence Generator (M37): gives every incoming record a unique, sequential number.

    EMP_ID        EMP_ID   NEXTVAL  CURRVAL        Start Value 1000, Increment By 10
    A      ->     A        1000     1000
    B             B        1010     1010
    C             C        1020     1020

Streaming operator, one input, one output; nothing is buffered. The numbers are handed out from BLOCKS reserved in a Counter
(engine/sequence_state.py), so the rule "a value is given out once" does not depend on how many threads, partitions or runs ask.

Configuration (`config`)
------------------------
sequence_name   name of the sequence (text, letters / digits / _ . -; default = the node id). It names the state of a persistent
                sequence, and appears in messages, logs and the run statistics.
description     free text, not used at run time
start_value     whole number, default 1
increment_by    whole number other than 0, default 1; negative counts down
end_value       optional whole number: the last value of the sequence. Without it the sequence runs to the limit of its datatype.
                Must lie in the direction of the increment (increment > 0: end_value >= start_value; increment < 0: end_value <= start_value)
cycle           false (default): reaching the end is an ERROR (SEQUENCE_EXHAUSTED, the run fails, targets roll back).
                true: after the end value the sequence goes back to start_value (needs an end_value). Values then repeat by design.
data_type       'smallint' | 'integer' | 'bigint' (default) | 'decimal' (with `precision` 1..38, default 18, no decimal places)
scope           'execution' (default): the sequence starts again at start_value in EVERY run; it continues across the internal batches of
                one run. 'persistent': a NAMED sequence whose position is kept between runs (see below).
block_size      persistent scope only: how many values one reservation takes from the stored sequence (default 1000, 1..1,000,000)
nextval_field   name of the output column with the new value (default NEXTVAL)
currval_field   name of the output column with the current value (default CURRVAL; '' = do not produce it)

NEXTVAL / CURRVAL
-----------------
NEXTVAL advances the sequence: every record gets the next value. CURRVAL is the CURRENT value of the sequence at that record: the
value that was last handed out, which is the record's own NEXTVAL. CURRVAL never advances the sequence (producing or reading it
consumes nothing). So both columns hold the same number in one record; CURRVAL exists so that later transformations can name the
"current key" without having to know which column advanced the sequence. (This is the Oracle / PostgreSQL meaning. It is NOT the
Informatica meaning, where CURRVAL = NEXTVAL + increment.)

Scope, state, runs
------------------
execution   every run (and every Data Preview) builds its own Counter: nothing is shared, nothing is stored, concurrent runs of the
            same mapping cannot influence each other. The internal batches of one run are slices of ONE stream: no reset between them.
persistent  the position lives in <data root>/.dfx_sequences/<name>.json, changed only under a lock. Values are reserved in blocks of
            `block_size`; when the run ends the unused tail of the last block is handed back if nobody reserved after it. Values given to
            rows of a run that FAILED stay used (gaps are allowed, duplicates never): a restart continues behind them.
            The Data Preview reads the stored position but never writes it. A stored sequence keeps its definition: changing start_value,
            increment_by, end_value, cycle or data_type of an existing name is an error until the sequence is reset.

Uniqueness and order
--------------------
Values are unique within one run (execution scope) and within one named sequence (persistent scope), except after a deliberate cycle.
Order is guaranteed for ONE user of a sequence: its rows get increasing (or decreasing) values in the order they arrive. The engine
runs a mapping as one stream (no partitions yet). Several concurrent users of one persistent sequence receive whole blocks: each one's
values are ordered, but values of different users interleave in blocks and are not globally ordered.
"""
import logging
import re
from decimal import Decimal

from .ops import Batch, Op, SpecError
from .sequence_state import (DECIMAL_MAX_PRECISION, DATA_TYPES, NAME_RE, SCOPES, Counter, SequenceExhausted, SequenceStore, SeqSpec,
                             StateError, label, shown, type_range)

LOG = logging.getLogger("dataflowx.sequence")
_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DATA_TYPE_NAMES = tuple(DATA_TYPES) + ("decimal",)
DEFAULT_BLOCK = 1000
MAX_BLOCK = 1_000_000


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


class SequenceGeneratorOp(Op):
    kind = "sequence_generator"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.upstream_types, self.out_type_map = {}, {}
        self.details, self.spec = {}, None
        self.counter = self.store = None
        self._block = None          # the block the rows are being served from
        self._used = 0              # how many values of it were handed out
        self._issued = 0
        self._first = self._last = None
        self._blocks = 0
        self._failed = False
        self._rows_done = 0
        self.warnings = []

    # ------------------------------------------------------------------ validation
    def out_fields(self, in_fields):
        c, msgs = self.config, []

        def whole(key, default, label_):
            v = c.get(key, default)
            if v is None:
                return default
            if not _whole(v):
                msgs.append(f"{label_} must be a whole number (got {v!r})")
                return None
            return v

        name = c.get("sequence_name", self.id)
        if name in (None, ""):
            name = self.id
        if not isinstance(name, str) or not NAME_RE.match(name):
            msgs.append(f"Sequence Name {name!r} is not valid: start with a letter, then letters, digits, _ . - (at most 64 characters)")
        dt = c.get("data_type", "bigint")
        dt = dt.lower() if isinstance(dt, str) else dt
        if dt not in DATA_TYPE_NAMES:
            msgs.append(f"Data Type {c.get('data_type')!r} is not supported: choose one of {', '.join(t.upper() for t in DATA_TYPE_NAMES)}")
            dt = None
        precision = c.get("precision")
        if dt == "decimal":
            if precision is None:
                precision = 18
            if not _whole(precision) or not 1 <= precision <= DECIMAL_MAX_PRECISION:
                msgs.append(f"Precision must be a whole number from 1 to {DECIMAL_MAX_PRECISION} for DECIMAL (got {precision!r})")
                precision = None
        elif precision is not None and dt:
            msgs.append(f"Precision only applies to the DECIMAL data type, not {dt.upper()}: remove it or choose DECIMAL")
            precision = None
        scope = c.get("scope", "execution")
        if scope not in SCOPES:
            msgs.append(f"Sequence Scope {scope!r} is not supported: choose 'execution' (restart in every run) or 'persistent' (continue between runs)")
        block = c.get("block_size", DEFAULT_BLOCK)
        if block is None:
            block = DEFAULT_BLOCK
        if not _whole(block) or not 1 <= block <= MAX_BLOCK:
            msgs.append(f"Block Size must be a whole number from 1 to {MAX_BLOCK:,} (got {block!r})")
            block = DEFAULT_BLOCK
        elif c.get("block_size") not in (None, DEFAULT_BLOCK) and scope == "execution":
            msgs.append("Block Size only applies to a persistent sequence: remove it or set the scope to 'persistent'")

        start, inc, end = whole("start_value", 1, "Start Value"), whole("increment_by", 1, "Increment By"), whole("end_value", None, "End Value")
        cycle = c.get("cycle", False)
        if not isinstance(cycle, bool):
            msgs.append(f"Cycle must be true or false (got {cycle!r})")
            cycle = False
        if inc == 0:
            msgs.append("Increment By cannot be 0: every record needs a different value")
        lo = hi = None
        if dt and (dt != "decimal" or precision):
            lo, hi, _ = type_range(dt, precision)
            for lab, v in (("Start Value", start), ("End Value", end)):
                if v is not None and not lo <= v <= hi:
                    msgs.append(f"{lab} {v} is outside the range of {label(dt, precision)} ({lo} to {hi}): choose a larger datatype or a smaller value")
            if inc is not None and inc != 0 and not -(hi - lo) <= inc <= hi - lo:
                msgs.append(f"Increment By {inc} is larger than the whole range of {label(dt, precision)}")
        if start is not None and inc not in (None, 0) and end is not None:
            if inc > 0 and end < start:
                msgs.append(f"End Value {end} is below Start Value {start} but Increment By is positive ({inc}): the sequence could not produce even its first value. "
                            f"Raise the End Value, or use a negative Increment By to count down")
            elif inc < 0 and end > start:
                msgs.append(f"End Value {end} is above Start Value {start} but Increment By is negative ({inc}): the sequence could not produce even its first value. "
                            f"Lower the End Value, or use a positive Increment By to count up")
        if cycle and end is None:
            msgs.append("Cycle needs an End Value: without one the sequence only ends at the limit of its datatype, so there is no boundary to restart from")
        nv, cv = c.get("nextval_field", "NEXTVAL"), c.get("currval_field", "CURRVAL")
        nv = "NEXTVAL" if nv is None else nv
        cv = "CURRVAL" if cv is None else cv
        if not isinstance(nv, str) or not _FIELD.match(nv):
            msgs.append(f"the NEXTVAL output name {nv!r} is not valid: letters, digits and _, not starting with a digit")
        if not isinstance(cv, str) or (cv != "" and not _FIELD.match(cv)):
            msgs.append(f"the CURRVAL output name {cv!r} is not valid: letters, digits and _, not starting with a digit (empty = no CURRVAL output)")
        taken = {str(f).lower() for f in (in_fields or [])}
        for lab, n in (("NEXTVAL", nv), ("CURRVAL", cv)):
            if isinstance(n, str) and n and n.lower() in taken:
                msgs.append(f"the {lab} output {n!r} has the same name as an incoming field: rename the output (the sequence value would replace the incoming column)")
        if isinstance(nv, str) and isinstance(cv, str) and cv and nv.lower() == cv.lower():
            msgs.append(f"NEXTVAL and CURRVAL cannot both be called {nv!r}: give them different names")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in dict.fromkeys(msgs)])

        lo, hi, out_type = type_range(dt, precision)
        self.spec = SeqSpec(start, inc, end, cycle, lo, hi, dt, precision, name)
        self.scope, self.block_size = scope, block
        self.nv, self.cv = nv, cv
        self.out_type = out_type
        self.out_type_map = {nv: out_type, **({cv: out_type} if cv else {})}
        self.out_type_map.update({f: t for f, t in (self.upstream_types or {}).items() if f in (in_fields or [])})
        self.names = list(in_fields) + [nv] + ([cv] if cv else [])
        self.details = self._details("not_started")
        return list(self.names)

    # ------------------------------------------------------------------ designer facts
    def designer_meta(self):
        """What the designer may show about the sequence BEFORE a run: only the stored state of a persistent sequence (read, never written)."""
        if self.spec is None:
            return None
        info = {"scope": self.scope, "name": self.spec.name, "data_type": label(self.spec.data_type, self.spec.precision),
                "range": [shown(self.spec.lo), shown(self.spec.hi)]}
        if self.scope == "persistent":
            try:
                state = SequenceStore(self.ctx["data_root"]).read(self.spec.name)
                info["stored"] = state is not None
                if state is not None:
                    c = Counter(self.spec, state["next"], state["cycles"])
                    info.update(stored_next=shown(c.peek()), stored_cycles=state["cycles"], stored_updated=state.get("updated"),
                                definition_matches=state["signature"] == self.spec.signature())
            except StateError as exc:
                info["state_error"] = str(exc)
        return info

    # ------------------------------------------------------------------ run state
    def _open(self):
        """Create the counter lazily, at the first record: validation and an empty input never touch a stored sequence."""
        if self.counter is not None:
            return
        if self.scope == "persistent":
            self.store = SequenceStore(self.ctx["data_root"])
            self._writes = not self.ctx.get("preview")
            if not self._writes:                       # Data Preview: start where the stored sequence is, store nothing
                self.counter, self.store = self.store.peek(self.spec), None
        else:
            self.counter = Counter(self.spec)
        LOG.info("sequence %r (node %s): start=%s increment=%s end=%s cycle=%s type=%s scope=%s", self.spec.name, self.id, self.spec.start,
                 self.spec.increment, self.spec.end, self.spec.cycle, label(self.spec.data_type, self.spec.precision), self.scope)

    def _next_block(self, rows_left):
        self._open()
        try:
            if self.store is not None:
                self._block, cycles = self.store.take_block(self.spec, self.block_size)
                self.cycles_seen = cycles
            else:
                self._block = self.counter.take_block(rows_left)
        except SequenceExhausted:
            self._failed = True
            msg = self.spec.exhausted_message(self._issued)
            LOG.error("sequence %r (node %s): %s", self.spec.name, self.id, msg)
            raise SequenceExhausted(f"[{self.id}] SEQUENCE_EXHAUSTED: {msg}") from None
        except StateError as exc:
            self._failed = True
            LOG.error("sequence %r (node %s): %s", self.spec.name, self.id, exc)
            raise StateError(f"[{self.id}] {exc}") from None
        self._used, self._blocks = 0, self._blocks + 1
        if self._block.wrapped:
            msg = (f"sequence {self.spec.name!r} went back to its Start Value {self.spec.start} after reaching the End Value {self.spec.end}: "
                   f"values repeat from here (Cycle is enabled)")
            LOG.warning("node %s: %s", self.id, msg)
            if not self.warnings:
                self.warnings.append(msg[0].upper() + msg[1:])
        LOG.debug("sequence %r (node %s): block %s..%s (%s values)", self.spec.name, self.id, self._block.first, self._block.last, self._block.count)

    def process(self, rows):
        out, n, i = [], len(rows), 0
        nv, cv, dec = self.nv, self.cv, self.out_type == "decimal"
        while i < n:
            if self._block is None or self._used >= self._block.count:
                self._next_block(n - i)
            b = self._block
            m = min(n - i, b.count - self._used)
            first = b.first + self._used * b.step
            vals = range(first, first + m * b.step, b.step)
            if self._first is None:
                self._first = first
            for k, v in enumerate(vals):
                row = dict(rows[i + k])
                if dec:
                    v = Decimal(v)
                row[nv] = v
                if cv:
                    row[cv] = v
                out.append(row)
            self._last = first + (m - 1) * b.step
            self._used += m
            self._issued += m
            i += m
        self._rows_done += n
        self.details = self._details("in_progress")
        return Batch(out, [], 0)

    def cleanup(self):
        """End of the run, however it ended: give the unused tail of the last block back and publish the final statistics."""
        try:
            if self.store is not None and self._block is not None:
                unused = self._block.count - self._used
                if unused and self.store.give_back(self.spec, self._block, unused):
                    LOG.debug("sequence %r (node %s): %s unused value(s) given back", self.spec.name, self.id, unused)
        except Exception as exc:                       # never hide the real outcome of the run
            LOG.warning("sequence %r (node %s): unused values could not be given back (%s: %s)", self.spec.name, self.id, type(exc).__name__, exc)
        status = "failed_exhausted" if self._failed else ("not_started" if not self._issued else "completed")
        self.details = self._details(status, final=True)
        if self._issued or self._failed:
            LOG.info("sequence %r (node %s): %s value(s) generated, first=%s last=%s status=%s", self.spec.name, self.id, self._issued,
                     self._first, self._last, status)

    def _stored_next(self):
        """The next value of the stored (persistent) sequence as it is now, or None (spent, unreadable)."""
        try:
            state = self.store.read(self.spec.name)
            return Counter(self.spec, state["next"], state["cycles"]).peek() if state else self.spec.start
        except StateError:
            return None

    def _next_value(self, final):
        """The value the NEXT record would receive. None = the sequence is spent (no Cycle) or the value is not known."""
        if self._block is not None and self._used < self._block.count:
            return self._block.first + self._used * self._block.step
        if self.store is None:
            return self.counter.peek() if self.counter is not None else None
        return self._stored_next() if final else None

    def _details(self, status, final=False):
        d = {"sequence_name": self.spec.name, "scope": self.scope, "data_type": label(self.spec.data_type, self.spec.precision),
             "start_value": shown(self.spec.start), "increment_by": shown(self.spec.increment),
             "end_value": shown(self.spec.end), "cycle": self.spec.cycle, "values_generated": self._issued, "status": status}
        if self._issued:
            d.update(first_value=shown(self._first), last_value=shown(self._last))
        if self._issued or final:
            nxt = self._next_value(final)
            d["next_value"] = shown(nxt)
            if status == "completed" and nxt is None and not self.spec.cycle:
                d["status"] = "end_value_reached"          # the last value was handed out: the next record would raise SEQUENCE_EXHAUSTED
        if self.scope == "persistent":
            d["blocks_reserved"], d["block_size"] = self._blocks, self.block_size
            if getattr(self, "cycles_seen", 0):
                d["cycles_completed"] = self.cycles_seen
        elif self.counter is not None:
            d["cycles_completed"] = self.counter.cycles
        return d

    def balanced(self, st):
        return st["rows_in"] == self._rows_done and st["rows_out"] == self._issued and st["rejected"] == 0 and st["filtered"] == 0


SEQUENCE_OPS = {SequenceGeneratorOp.kind: SequenceGeneratorOp}
