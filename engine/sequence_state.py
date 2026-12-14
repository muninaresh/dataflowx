"""Sequence allocation and sequence state (M37), shared by the Sequence Generator operator (engine/ops_sequence.py).

Two separate things live here, on purpose:

  SeqSpec   the CONFIGURATION of a sequence (start, increment, end, cycle, datatype range). Immutable.
  Counter   the RUNTIME STATE of one sequence: where the next value is, how often it wrapped. Thread-safe.
  SequenceStore  named sequences whose state outlives one run (scope "persistent"), kept in a small JSON file per sequence.

Nothing here is a module-level counter: a Counter belongs to ONE operator instance (one run), a store file belongs to ONE
named sequence. Two runs that share nothing share no state; two runs that share a persistent name share exactly that file,
and every change of it happens under a lock.

Allocation works in BLOCKS (an arithmetic progression: first, count, step), never value by value:
  * a block is taken from the counter under its lock, so two threads / partitions / runs can never receive the same value;
  * the operator then hands the values of its block to rows without any lock (fast for large data sets);
  * values are never handed out twice: uniqueness holds between concurrent users of one counter. ORDER between them does not:
    each one receives whole blocks, so the rows of two concurrent users interleave in blocks (see docs/SEQUENCE_GENERATOR.md).
"""
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

try:                                    # POSIX: lock the state file against other PROCESSES as well as other threads
    import fcntl
except ImportError:                     # pragma: no cover (Windows): the thread lock still protects one process
    fcntl = None

# datatype -> (smallest value, largest value, engine type of the output column)
DATA_TYPES = {
    "smallint": (-2 ** 15, 2 ** 15 - 1, "integer"),
    "integer": (-2 ** 31, 2 ** 31 - 1, "integer"),
    "bigint": (-2 ** 63, 2 ** 63 - 1, "integer"),
}
DECIMAL_MAX_PRECISION = 38
SCOPES = ("execution", "persistent")
STATE_DIR = ".dfx_sequences"
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
JS_SAFE = 2 ** 53 - 1                   # larger whole numbers lose digits in a browser (JSON numbers): details show them as text


def type_range(data_type, precision=None):
    """(smallest, largest, engine type) of a sequence datatype. `decimal` uses its precision (digits, no scale)."""
    if data_type == "decimal":
        p = precision if precision is not None else 18
        return -(10 ** p - 1), 10 ** p - 1, "decimal"
    return DATA_TYPES[data_type]


def label(data_type, precision=None):
    return f"DECIMAL({precision if precision is not None else 18},0)" if data_type == "decimal" else data_type.upper()


def shown(n):
    """A value for the run statistics / designer: exact. Whole numbers a browser cannot hold exactly become text."""
    return n if n is None or abs(n) <= JS_SAFE else str(n)


class SequenceExhausted(Exception):
    """The sequence has no value left and Cycle is off (or an increment would leave the datatype)."""


class StateError(Exception):
    """The stored state of a persistent sequence cannot be used (different definition, unreadable file)."""


@dataclass(frozen=True)
class SeqSpec:
    start: int
    increment: int
    end: object            # None = no End Value: the sequence runs to the limit of its datatype
    cycle: bool
    lo: int                # datatype limits
    hi: int
    data_type: str = "bigint"
    precision: object = None
    name: str = ""

    @property
    def bound(self):
        """The last value the sequence may produce in the direction of its increment."""
        if self.end is not None:
            return self.end
        return self.hi if self.increment > 0 else self.lo

    @property
    def bound_is_datatype(self):
        return self.end is None

    def remaining(self, position):
        """How many values are left from `position` (inclusive) up to the bound. <= 0 when `position` is already beyond it."""
        if self.increment > 0:
            return (self.bound - position) // self.increment + 1 if position <= self.bound else 0
        return (position - self.bound) // (-self.increment) + 1 if position >= self.bound else 0

    def exhausted_message(self, issued=None):
        n = f" after {issued} value(s)" if issued is not None else ""
        who = f"Sequence {self.name!r}" if self.name else "The sequence"
        if self.bound_is_datatype:
            return (f"{who} is exhausted{n}: the next value would leave the range of {label(self.data_type, self.precision)} "
                    f"(limit {self.bound}). Use a larger datatype, a different Start Value or Increment By, or enable Cycle with an End Value")
        return (f"{who} is exhausted{n}: the End Value {self.end} was reached and Cycle is disabled. "
                f"Raise the End Value, enable Cycle (values then repeat) or generate fewer values")

    def signature(self):
        """What identifies the DEFINITION of a persistent sequence: if any of it changes, the stored position no longer means the same."""
        return {"start_value": self.start, "increment_by": self.increment, "end_value": self.end, "cycle": self.cycle,
                "data_type": self.data_type, "precision": self.precision}      # the names of the settings, so messages can quote them


@dataclass
class Block:
    first: int
    count: int
    step: int
    wrapped: bool = False          # the block starts a new cycle (the sequence went back to its Start Value)

    @property
    def last(self):
        return self.first + (self.count - 1) * self.step

    @property
    def after(self):
        """The position just behind the block."""
        return self.first + self.count * self.step

    def values(self, n=None):
        n = self.count if n is None else n
        return range(self.first, self.first + n * self.step, self.step)


class Counter:
    """The runtime state of one sequence inside one run (or one shared group of partitions). Every method holds the lock."""

    def __init__(self, spec, position=None, cycles=0):
        self.spec = spec
        self.position = spec.start if position is None else position    # the next value to hand out (when values remain)
        self.cycles = cycles                                             # completed returns to the Start Value
        self._lock = threading.Lock()

    def take_block(self, want):
        """Reserve up to `want` consecutive values; returns a Block (at least 1 value). Raises SequenceExhausted."""
        if want < 1:
            raise ValueError("want must be at least 1")
        with self._lock:
            spec, wrapped = self.spec, False
            rem = spec.remaining(self.position)
            if rem <= 0:
                if not spec.cycle:
                    raise SequenceExhausted(spec.exhausted_message())
                self.position, wrapped = spec.start, True
                self.cycles += 1
                rem = spec.remaining(self.position)
            m = min(want, rem)
            block = Block(self.position, m, spec.increment, wrapped)
            self.position += m * spec.increment
            return block

    def give_back(self, block, unused):
        """Return the last `unused` values of the block that was taken most recently. True when it was possible."""
        with self._lock:
            if unused <= 0 or self.position != block.after:
                return False
            self.position -= unused * self.spec.increment
            return True

    def peek(self):
        """The value the next row would receive, or None when the sequence is spent and cannot cycle. Does not change anything."""
        with self._lock:
            if self.spec.remaining(self.position) > 0:
                return self.position
            return self.spec.start if self.spec.cycle else None


class SequenceStore:
    """Named, persistent sequences: one JSON file per sequence under <data root>/.dfx_sequences/.

    The state is {name, signature of the definition, next, cycles, updated}. Every read-modify-write happens under a thread lock AND
    an exclusive file lock (flock), so concurrent runs, whether threads of the backend or separate processes, never receive the same block.
    The file is written to a temporary file and moved into place, so a crash cannot leave half a file.
    """
    _threads = {}
    _threads_guard = threading.Lock()

    def __init__(self, data_root):
        self.dir = Path(data_root) / STATE_DIR

    # -- paths and locks
    def path(self, name):
        return self.dir / (name.lower() + ".json")

    def _thread_lock(self, name):
        key = str(self.path(name))
        with self._threads_guard:
            return self._threads.setdefault(key, threading.Lock())

    class _Locked:
        def __init__(self, store, name, write):
            self.store, self.name, self.write, self.fd = store, name, write, None

        def __enter__(self):
            self.tlock = self.store._thread_lock(self.name)
            self.tlock.acquire()
            try:
                if self.write:
                    self.store.dir.mkdir(parents=True, exist_ok=True)
                    self.fd = open(str(self.store.path(self.name)) + ".lock", "a+")
                    if fcntl:
                        fcntl.flock(self.fd, fcntl.LOCK_EX)
            except Exception:
                self.tlock.release()
                raise
            return self

        def __exit__(self, *exc):
            try:
                if self.fd:
                    if fcntl:
                        fcntl.flock(self.fd, fcntl.LOCK_UN)
                    self.fd.close()
            finally:
                self.tlock.release()

    # -- reading
    def read(self, name):
        """The stored state dict, or None when the sequence has never been used. Raises StateError for an unreadable file."""
        p = self.path(name)
        try:
            with open(p, encoding="utf-8") as fh:
                state = json.load(fh)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise StateError(f"the stored state of sequence {name!r} ({p.name}) cannot be read: {exc}") from None
        if not isinstance(state, dict) or not isinstance(state.get("next"), int) or not isinstance(state.get("signature"), dict):
            raise StateError(f"the stored state of sequence {name!r} ({p.name}) is not a valid sequence state")
        return state

    def _check_definition(self, spec, state):
        if state is not None and state["signature"] != spec.signature():
            old, new = state["signature"], spec.signature()
            diff = ", ".join(f"{k}: stored {old.get(k)!r}, configured {new[k]!r}" for k in new if old.get(k) != new[k])
            raise StateError(f"persistent sequence {spec.name!r} already exists with a different definition ({diff}). "
                             f"A named sequence keeps its definition so that its values stay unique: use the original settings, "
                             f"choose another Sequence Name, or reset the sequence (SequenceStore.reset)")

    def peek(self, spec):
        """A Counter that starts where the stored sequence is, WITHOUT storing anything (Data Preview, validation, the designer)."""
        state = self.read(spec.name)
        self._check_definition(spec, state)
        return Counter(spec, state["next"] if state else None, state["cycles"] if state else 0)

    # -- allocating
    def take_block(self, spec, want):
        """Reserve a block of the persistent sequence and store the new position. Returns (Block, cycles)."""
        with self._Locked(self, spec.name, True):
            state = self.read(spec.name)
            self._check_definition(spec, state)
            c = Counter(spec, state["next"] if state else None, state["cycles"] if state else 0)
            block = c.take_block(want)
            self._write(spec, c.position, c.cycles)
            return block, c.cycles

    def give_back(self, spec, block, unused):
        """Hand back the unused tail of the block taken last, but only if nobody allocated after it (otherwise the values stay a gap:
        giving them back would hand them to a second user later than a third one already moved on)."""
        if unused <= 0:
            return False
        with self._Locked(self, spec.name, True):
            state = self.read(spec.name)
            if state is None or state["next"] != block.after or state["signature"] != spec.signature():
                return False
            self._write(spec, state["next"] - unused * spec.increment, state["cycles"])
            return True

    def reset(self, name):
        """Delete the stored state: the sequence starts again at its Start Value. Explicit, never a side effect of a run."""
        with self._Locked(self, name, True):
            try:
                self.path(name).unlink()
                return True
            except FileNotFoundError:
                return False

    def _write(self, spec, position, cycles):
        state = {"name": spec.name, "signature": spec.signature(), "next": position, "cycles": cycles,
                 "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path(spec.name))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
