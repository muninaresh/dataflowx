"""Transformation operators for the DataFlowX engine (slice 0: CSV in, CSV out).

Every operator follows the same contract (design document, section 7.5):
  out_fields(in_fields) -> list of output field names; raises SpecError if misconfigured
  process(rows)         -> Batch(rows, rejected, filtered)
Sources implement read_batches(); targets implement begin/process/commit/rollback.
"""
import csv
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import delimiters
from . import expression as ex
from . import target_ops

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# A CSV cell can hold a whole JSON document (read by Flatten / Explode). Python stops at 128 KB per cell by default.
csv.field_size_limit(64 * 1024 * 1024)
TYPES = ("string", "integer", "decimal", "float", "boolean", "date", "timestamp")


class SpecError(Exception):
    """The mapping specification is invalid. Carries every message found."""

    def __init__(self, messages):
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("; ".join(self.messages))


@dataclass
class Batch:
    rows: list
    rejected: list = field(default_factory=list)  # (row dict, code, message)
    filtered: int = 0
    rows_in: int = None  # sources set this; the runner sets it for other nodes
    written: int = 0     # targets set this
    ports: dict = field(default_factory=dict)  # rows for the other named outputs of a "split" operator, e.g. {"rejected": [...]}


SOURCE_DIR = "source_files"   # input files live in <data root>/source_files/
TARGET_DIR = "target_files"   # output files live in <data root>/target_files/
_ROOT_ALIASES = ("samples", "data")   # "/samples/source_files/x.csv" is the same file as "source_files/x.csv"


def normalize_rel(rel):
    """A mapping path as a path relative to the data root.
    A path written with a leading slash and the name of the data folder ("/samples/source_files/customers.csv") means the same file
    as "source_files/customers.csv": the data root IS that folder. Anything else is returned unchanged (and still checked by resolve_path)."""
    s = str(rel).replace("\\", "/")
    if s.startswith("/"):
        parts = [p for p in s.split("/") if p]
        if len(parts) > 1 and parts[0] in _ROOT_ALIASES:
            return "/".join(parts[1:])
    return s


def resolve_path(data_root, rel):
    """Resolve a path and refuse anything that escapes the data root."""
    root = Path(data_root).resolve()
    p = (root / normalize_rel(rel)).resolve()
    if p != root and root not in p.parents:
        raise SpecError(f"Path {rel!r} is outside the data root")
    return p


def resolve_source_path(data_root, rel):
    """Like resolve_path, for a file that is READ. A mapping saved before the sample folders existed names its file relative to the
    data root ("customers.csv"); when that file is not there but the same name exists in source_files/, that file is used."""
    p = resolve_path(data_root, rel)
    if not p.exists():
        root = Path(data_root).resolve()
        legacy = (root / SOURCE_DIR / normalize_rel(rel)).resolve()
        if root in legacy.parents and legacy.is_file():
            return legacy
    return p


def cast_value(text, typ):
    """Convert text to a typed value. Raises ValueError when impossible."""
    if text is None:
        return None
    if typ == "string":
        return text
    t = text.strip()
    try:
        if typ == "integer":
            return int(t)
        if typ == "decimal":
            return Decimal(t)
        if typ == "float":
            return float(t)
        if typ == "boolean":
            low = t.lower()
            if low in ("true", "1", "yes", "y"):
                return True
            if low in ("false", "0", "no", "n"):
                return False
            raise ValueError("not a boolean")
        if typ == "date":
            return date.fromisoformat(t)
        if typ == "timestamp":
            return datetime.fromisoformat(t)
    except (ValueError, InvalidOperation):
        raise ValueError(f"cannot convert {text!r} to {typ}")
    raise ValueError(f"unknown type {typ}")


def _coerce(value, typ):
    """Coerce an expression result to a declared output type (None stays None)."""
    if value is None or typ is None:
        return value
    if typ == "string":
        return ex.to_text(value)
    if typ == "integer":
        return ex.FUNCTIONS["TO_INTEGER"][3](value)
    if typ == "decimal":
        return ex.FUNCTIONS["TO_DECIMAL"][3](value)
    if typ == "float":
        return float(ex.FUNCTIONS["TO_DECIMAL"][3](value))
    if typ == "date":
        return ex.FUNCTIONS["TO_DATE"][3](value)
    if typ == "timestamp":
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(ex.to_text(value).strip())
        except ValueError:
            raise ex.EvalError(f"cannot convert {value!r} to timestamp")
    if typ == "boolean":
        if isinstance(value, bool):
            return value
        try:
            return cast_value(ex.to_text(value), "boolean")
        except ValueError as exc:
            raise ex.EvalError(str(exc))
    raise ex.EvalError(f"unknown type {typ}")


class ResourceLimit(Exception):
    """A step would need more memory than the configured limit (settings.max_buffered_rows)."""


class Op:
    kind = ""
    max_inputs = 1  # kept for older code; the graph uses input_ports
    input_ports = {"in": 1}  # port name -> maximum number of links; sources have none
    multi_input = False      # True: out_fields receives {port: [fields of each link]}
    shape = "unary"          # how the runner drives it: source, unary, union, blocking, join, split, blocking_split
    join_ports = ("left", "right")  # a "join" operator: (the input that is streamed, the input that is read completely and held first)
    is_target = False
    output_ports = ("out",)  # a "split" operator has more than one, e.g. ("out", "rejected"); rows for the others come back in Batch.ports
    linked_outputs = frozenset()  # output ports that have a link; the graph builder fills it in before out_fields() runs
    ports_are_outputs = False     # True: the rows in Batch.ports count as this node's rows_out (the Router has no "out" output)
    extra_fields = {}             # {port: field names} for an output port whose columns differ from the node's main ("out") fields; out_fields() may set it

    def link_errors(self):
        """Problems between this node's settings and the links leaving it (checked once the graph is known). Returns messages."""
        return []

    def balanced(self, st):
        """Every row is accounted for: in = out + rejected + filtered (+ written for targets)."""
        return st["rows_in"] == st["rows_out"] + st["rejected"] + st["filtered"] + st["written"]

    def __init__(self, node_id, config, ctx):
        self.id, self.config, self.ctx = node_id, config or {}, ctx

    def err(self, msg):
        return SpecError(f"[{self.id}] {msg}")

    def out_fields(self, in_fields):
        raise NotImplementedError

    def process(self, rows):
        raise NotImplementedError


class CsvSource(Op):
    kind = "csv_source"
    max_inputs = 0
    input_ports = {}
    shape = "source"

    def _path(self):
        if "path" not in self.config:
            raise self.err("config.path is required")
        return resolve_source_path(self.ctx["data_root"], self.config["path"])

    def _delimiter(self):
        try:
            return delimiters.normalize(self.config.get("delimiter"))
        except ValueError as exc:
            raise self.err(f"config.delimiter: {exc}")

    def out_fields(self, in_fields):
        path = self._path()
        delim = self._delimiter()
        if not path.is_file():
            raise self.err(f"File not found: {self.config['path']}")
        with open(path, newline="", encoding=self.config.get("encoding", "utf-8-sig")) as fh:
            header = next(csv.reader(fh, delimiter=delim), None)
        if not header:
            raise self.err("File has no header row")
        if len(set(header)) != len(header):
            raise self.err("Header contains duplicate column names")
        schema = self.config.get("schema", {})
        problems = [f"schema field {f!r} is not in the file header" for f in schema if f not in header]
        problems += [f"schema type {t!r} for {f!r} is not one of {TYPES}" for f, t in schema.items() if t not in TYPES]
        if problems:
            raise SpecError([f"[{self.id}] {p}" for p in problems])
        self.header = header
        return list(header)

    def read_batches(self, batch_size):
        path, schema = self._path(), self.config.get("schema", {})
        empty_null = self.config.get("empty_as_null", True)
        enc, delim = self.config.get("encoding", "utf-8-sig"), self._delimiter()
        with open(path, newline="", encoding=enc) as fh:
            reader = csv.DictReader(fh, delimiter=delim)
            good, bad, count = [], [], 0
            for raw in reader:
                count += 1
                where = f"line {reader.line_num}"
                if None in raw or any(v is None for v in raw.values()):
                    bad.append(({k: v for k, v in raw.items() if k is not None},
                                "MALFORMED_ROW", f"{where}: wrong number of columns"))
                else:
                    row, failed = {}, None
                    for name, text in raw.items():
                        if empty_null and text.strip() == "":
                            row[name] = None
                            continue
                        try:
                            row[name] = cast_value(text, schema.get(name, "string"))
                        except ValueError as exc:
                            failed = f"{where}: {name}: {exc}"
                            break
                    if failed:
                        bad.append((dict(raw), "TYPE_CONVERSION", failed))
                    else:
                        good.append(row)
                if count % batch_size == 0:
                    yield Batch(good, bad, 0, rows_in=batch_size)
                    good, bad = [], []
            remainder = count % batch_size
            if good or bad or remainder:
                yield Batch(good, bad, 0, rows_in=remainder or len(good) + len(bad))


class FilterOp(Op):
    kind = "filter"

    def out_fields(self, in_fields):
        try:
            self.ast = ex.parse(self.config.get("condition"))
        except ex.ExpressionError as exc:
            raise self.err(f"condition: {exc}")
        missing = sorted(ex.fields_in(self.ast) - set(in_fields))
        unknown = sorted(ex.params_in(self.ast) - set(self.ctx["params"]))
        msgs = [f"condition uses unknown field {f!r}" for f in missing]
        msgs += [f"condition uses undeclared parameter ${p}" for p in unknown]
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        return list(in_fields)

    def process(self, rows):
        keep, rejected, filtered = [], [], 0
        for row in rows:
            try:
                verdict = ex.evaluate(self.ast, row, self.ctx["params"])
            except ex.EvalError as exc:
                rejected.append((row, "FILTER_ERROR", str(exc)))
                continue
            if verdict is True:
                keep.append(row)
            else:  # False or NULL (unknown) both exclude the row
                filtered += 1
        return Batch(keep, rejected, filtered)


class ExpressionOp(Op):
    """Calculates fields. Two configuration styles are understood:

    ports (current): an explicit list of ports, each flagged input, output and/or variable (like Informatica).
        input + output, no expression  -> passes the incoming value through
        input only                     -> readable by expressions, not passed on
        output + expression            -> a computed field that leaves the node
        variable + expression          -> an internal helper: later ports can use it, it never leaves the node
      Expressions may use input ports and any port ABOVE them in the list. Only output ports leave the node.
    outputs (older mappings): every incoming field passes through and each output is added. Still supported so that
      saved and published mappings keep running.
    """
    kind = "expression"

    def out_fields(self, in_fields):
        if "ports" in self.config:
            return self._port_fields(in_fields)
        return self._legacy_fields(in_fields)

    # ----------------------------------------------------------- ports
    def _port_fields(self, in_fields):
        self.mode = "ports"
        ports = self.config.get("ports")
        if not isinstance(ports, list):
            raise self.err("config.ports must be a list of ports")
        msgs, seen = [], set()
        flags = []
        for p in ports:
            if not isinstance(p, dict) or not p.get("name") or not isinstance(p.get("name"), str):
                msgs.append("every port needs a name")
                flags.append(None)
                continue
            flags.append((p["name"], bool(p.get("input")), bool(p.get("output")), bool(p.get("variable")), p))
        inputs = [f[0] for f in flags if f and f[1] and not f[3]]
        for f in flags:
            if not f:
                continue
            name, inp, out, var, p = f
            if name in seen:
                msgs.append(f"port {name!r} is defined twice")
            else:
                twin = next((x for x in seen if x.lower() == name.lower()), None)
                if twin:
                    msgs.append(f"column name conflict: ports {twin!r} and {name!r} are the same name (names are compared ignoring upper/lower case; rename one of them)")
            seen.add(name)
            if var and (inp or out):
                msgs.append(f"port {name!r} is a variable, so it cannot also be input or output: expose it through an output port")
            elif not (inp or out or var):
                msgs.append(f"port {name!r}: tick Input, Output or Variable")
            if inp and not var:
                if name not in in_fields:
                    msgs.append(f"input port {name!r} is not an incoming field")
                if p.get("expr"):
                    msgs.append(f"input port {name!r} cannot have an expression: untick Input to calculate it")
            elif (out or var) and not p.get("expr"):
                msgs.append(f"{'variable' if var else 'output'} port {name!r} needs an expression")
            if (out or var) and not inp:
                if not _NAME_RE.match(name):
                    msgs.append(f"port name {name!r} is not valid (letters, digits and underscore, not starting with a digit)")
                if p.get("type") is not None and p["type"] not in TYPES:
                    msgs.append(f"port {name}: type {p['type']!r} is not one of {TYPES}")
        available, later, self.steps = set(inputs), {f[0] for f in flags if f and (f[2] or f[3]) and not f[1]}, []
        for f in flags:
            if not f:
                continue
            name, inp, out, var, p = f
            if not (out or var) or inp or not p.get("expr"):
                continue
            try:
                ast = ex.parse(p["expr"])
            except ex.ExpressionError as exc:
                msgs.append(f"port {name}: {exc}")
                later.discard(name)
                continue
            for used in sorted(ex.fields_in(ast) - available):
                if used == name:
                    msgs.append(f"port {name} cannot use itself: a variable does not remember the previous row")
                elif used in later:
                    msgs.append(f"port {name} uses {used!r} before it is defined: move {used!r} above it")
                else:
                    msgs.append(f"port {name} uses unknown field {used!r}: add it as an input port")
            later.discard(name)
            msgs += [f"port {name} uses undeclared parameter ${x}" for x in sorted(ex.params_in(ast) - set(self.ctx["params"]))]
            self.steps.append((name, ast, p.get("type")))
            available.add(name)
        if not any(f and f[2] for f in flags):
            msgs.append("no output ports: tick Output on at least one port, or nothing leaves this node")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.inputs = inputs
        self.out_names = [f[0] for f in flags if f[2]]
        return list(self.out_names)

    def _port_process(self, rows):
        good, rejected = [], []
        for row in rows:
            scope = {n: row[n] for n in self.inputs}
            try:
                for name, ast, typ in self.steps:
                    scope[name] = _coerce(ex.evaluate(ast, scope, self.ctx["params"]), typ)
            except ex.EvalError as exc:
                rejected.append((row, "EXPRESSION_ERROR", f"{name}: {exc}"))
                continue
            good.append({n: scope[n] for n in self.out_names})
        return Batch(good, rejected, 0)

    # ----------------------------------------------------------- older style
    def _legacy_fields(self, in_fields):
        self.mode = "legacy"
        outputs = self.config.get("outputs")
        if not isinstance(outputs, list) or not outputs:
            raise self.err("config.ports (or the older config.outputs) must be a non-empty list")
        available, fields, self.compiled, msgs = set(in_fields), list(in_fields), [], []
        for out in outputs:
            name = out.get("name")
            if not name or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(name)):
                msgs.append(f"output name {name!r} is not a valid field name")
                continue
            typ = out.get("type")
            if typ is not None and typ not in TYPES:
                msgs.append(f"output {name}: type {typ!r} is not one of {TYPES}")
            try:
                ast = ex.parse(out.get("expr"))
            except ex.ExpressionError as exc:
                msgs.append(f"output {name}: {exc}")
                continue
            msgs += [f"output {name}: unknown field {f!r}" for f in sorted(ex.fields_in(ast) - available)]
            msgs += [f"output {name}: undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(self.ctx['params']))]
            self.compiled.append((name, ast, typ))
            available.add(name)
            if name not in fields:
                fields.append(name)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        return fields

    def _legacy_process(self, rows):
        good, rejected = [], []
        for row in rows:
            new = dict(row)
            try:
                for name, ast, typ in self.compiled:
                    new[name] = _coerce(ex.evaluate(ast, new, self.ctx["params"]), typ)
            except ex.EvalError as exc:
                rejected.append((row, "EXPRESSION_ERROR", f"{name}: {exc}"))
                continue
            good.append(new)
        return Batch(good, rejected, 0)

    def process(self, rows):
        return self._port_process(rows) if self.mode == "ports" else self._legacy_process(rows)


class CsvTarget(Op):
    kind = "csv_target"
    is_target = True
    # A file can only be appended to or replaced: no update, upsert, delete or data driven operations.
    capabilities = {**target_ops.NO_CAPABILITIES, "insert": True, "bulk_insert": True, "batch": True, "transactions": True}  # transactions: temp file, then an atomic replace

    def out_fields(self, in_fields):
        cfg = self.config
        if "path" not in cfg:
            raise self.err("config.path is required")
        strategy = cfg.get("strategy")
        if strategy not in ("append", "truncate_load"):
            raise self.err("config.strategy must be 'append' or 'truncate_load'")
        if strategy == "truncate_load" and cfg.get("confirm_truncate") is not True:
            raise self.err("truncate_load replaces existing data: set config.confirm_truncate to true to confirm")
        mapping = cfg.get("fields") or [{"target": f, "source": f} for f in in_fields]
        msgs = [f"mapped source field {m.get('source')!r} does not exist upstream" for m in mapping if m.get("source") not in in_fields]
        targets = [m.get("target") for m in mapping]
        if len(set(targets)) != len(targets):
            msgs.append("duplicate target column names")
        msgs += target_ops.validate_file_target(cfg.get("operation"), self.kind)
        try:
            self.delimiter = delimiters.normalize(cfg.get("delimiter"))     # absent = comma, as in mappings saved before delimiters were selectable
        except ValueError as exc:
            msgs.append(f"config.delimiter: {exc}")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.mapping = mapping
        self.columns = targets
        self.target_path = resolve_path(self.ctx["data_root"], cfg["path"])
        return list(targets)

    def begin(self):
        self.target_path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.target_path.parent, suffix=".dfx-tmp")
        self.tmp = name
        self.fh = os.fdopen(fd, "w", newline="", encoding="utf-8")
        self.writer = csv.writer(self.fh, delimiter=self.delimiter, lineterminator="\n")
        self.writer.writerow(self.columns)
        self.rows_written = 0

    def process(self, rows):
        for row in rows:
            self.writer.writerow([ex.to_text(row[m["source"]]) for m in self.mapping])
        self.rows_written += len(rows)
        return Batch([], [], 0, written=len(rows))

    def commit(self):
        self.fh.close()
        if self.config["strategy"] == "truncate_load" or not self.target_path.exists() or self.target_path.stat().st_size == 0:
            os.replace(self.tmp, self.target_path)
            return
        with open(self.target_path, newline="", encoding="utf-8") as fh:
            existing = next(csv.reader(fh, delimiter=self.delimiter), None)
        if existing != self.columns:
            self.rollback()
            raise RuntimeError(f"[{self.id}] append refused: existing file columns {existing} differ from {self.columns}")
        with open(self.tmp, newline="", encoding="utf-8") as src, open(self.target_path, "a", newline="", encoding="utf-8") as dst:
            next(src)  # skip header of the temp file
            for line in src:
                dst.write(line)
        os.remove(self.tmp)

    def rollback(self):
        try:
            self.fh.close()
        except Exception:
            pass
        if getattr(self, "tmp", None) and os.path.exists(self.tmp):
            os.remove(self.tmp)


OPS = {c.kind: c for c in (CsvSource, FilterOp, ExpressionOp, CsvTarget)}
