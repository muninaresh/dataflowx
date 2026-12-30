"""Pipeline specification: structural validation, graph checks and field propagation."""
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import types as tp
from .endpoints import UNRESOLVED_OPS, lower_spec
from .ops import OPS, SpecError, TYPES, cast_value
from .ops_flatten import FLATTEN_OPS
from .ops_keys import KEY_OPS
from .ops_lookup import LOOKUP_OPS
from .mapplet import MappletInput, MappletOutput, expand as expand_mapplets
from .ops_masking import MASKING_OPS
from .ops_multi import MULTI_OPS
from .ops_normalizer import NORMALIZER_OPS
from .ops_quality import QUALITY_OPS
from .mysql_ops import MYSQL_OPS
from .ops_dedup import DEDUP_OPS
from .ops_rank import RANK_OPS
from .ops_reshape import RESHAPE_OPS
from .ops_router import ROUTER_OPS
from .ops_sequence import SEQUENCE_OPS
from .ops_storedproc import STOREDPROC_OPS
from .ops_sql import SQL_OPS
from .ops_txn import TXN_OPS
from .ops_webservice import WEB_SERVICE_OPS
from .ops_window import WINDOW_OPS
from .pg_ops import PG_OPS

ALL_OPS = {**OPS, **PG_OPS, **MYSQL_OPS, **MULTI_OPS, **KEY_OPS, **RESHAPE_OPS, **QUALITY_OPS, **DEDUP_OPS, **FLATTEN_OPS,
           **WINDOW_OPS, **RANK_OPS, **ROUTER_OPS, **LOOKUP_OPS, **SQL_OPS, **WEB_SERVICE_OPS, **TXN_OPS, **MASKING_OPS, **NORMALIZER_OPS, **SEQUENCE_OPS, **STOREDPROC_OPS, **UNRESOLVED_OPS,
           "mapplet_input": MappletInput, "mapplet_output": MappletOutput}
DEFAULT_LIMIT_ROWS = 5_000_000
RESERVED_PARAMS = ("RUN_START", "RUN_DATE")  # filled in by the engine for every run, usable in expressions as $RUN_START and $RUN_DATE

_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class Plan:
    ops: dict
    order: list
    parents: dict      # node -> upstream node ids (one entry per link)
    children: dict     # node -> downstream node ids (one entry per link)
    fields: dict
    params: dict
    settings: dict
    sources: list = field(default_factory=list)
    targets: list = field(default_factory=list)
    inputs: dict = field(default_factory=dict)   # node -> {port: [upstream node ids]}
    links: dict = field(default_factory=dict)    # node -> {port: [(upstream node id, its output port)]}
    outputs: dict = field(default_factory=dict)  # node -> {output port: [downstream node ids]}
    port_fields: dict = field(default_factory=dict)  # (node, output port) -> field names, only for ports whose columns differ from the node's own (e.g. Data Validation's "invalid")
    meta: dict = field(default_factory=dict)     # node -> extra facts for the designer (for example the columns of a Lookup source)
    types: dict = field(default_factory=dict)    # node -> {field: datatype} where the type is certain (see engine/types.py)
    mapplets: dict = field(default_factory=dict)  # M49: instance id -> {name, version, internal node ids}


def _name_conflicts(names):
    """Names that are the same when upper/lower case is ignored, e.g. "'CustomerID' and 'customerid'". Empty text when there are none."""
    seen, clashes = {}, []
    for n in names or []:
        key = str(n).lower()
        if key in seen:
            clashes.append(f"{seen[key]!r} and {n!r}")
        else:
            seen[key] = n
    return "; ".join(clashes)


# Errors that stop a mapping from being saved as well as from running: the designer and the save endpoint look for these phrases.
SAVE_BLOCKERS = ("data type mismatch", "column name conflict")


def save_blockers(messages):
    return [m for m in messages if any(b in m for b in SAVE_BLOCKERS)]


def _node_of(endpoint):
    return str(endpoint).split(".", 1)[0]


def _port_of(endpoint, default):
    parts = str(endpoint).split(".", 1)
    return parts[1] if len(parts) == 2 and parts[1] else default


def _resolve_params(spec, overrides, errors):
    declared, values = {}, {}
    for p in spec.get("parameters", []):
        name, typ = p.get("name"), p.get("type", "string")
        if not name or typ not in TYPES:
            errors.append(f"parameter {name!r}: needs a name and a type from {TYPES}")
            continue
        if name in RESERVED_PARAMS:
            errors.append(f"parameter name {name} is reserved: the engine sets it (the time the run started, UTC)")
            continue
        declared[name] = typ
        if "default" in p:
            try:
                values[name] = cast_value(str(p["default"]), typ)
            except ValueError as exc:
                errors.append(f"parameter {name}: default {exc}")
    for name, raw in (overrides or {}).items():
        if name not in declared:
            errors.append(f"parameter override {name!r} is not declared in the mapping")
            continue
        try:
            values[name] = cast_value(str(raw), declared[name])
        except ValueError as exc:
            errors.append(f"parameter {name}: {exc}")
    for name in declared:
        if name not in values:
            errors.append(f"parameter {name} has no default and no value was supplied")
    started = datetime.now(timezone.utc).replace(tzinfo=None)
    values["RUN_START"], values["RUN_DATE"] = started, started.date()
    return values


def build_plan(spec, data_root, overrides=None, connections=None, partial=False):
    """Validate a spec and return a Plan, or raise SpecError listing every problem.

    partial=True is for the Data Preview, which looks at ONE node of a mapping that may still be unfinished: the checks that only
    matter for a complete mapping are skipped (every branch ends in a target, there is a target, outputs are linked as their settings
    say). Everything that decides whether the node's own rows can be worked out (settings, fields, expressions, connections, inputs)
    is checked exactly as for a run."""
    errors = []
    if not isinstance(spec, dict):
        raise SpecError("Specification must be a JSON object")
    early = []
    spec, mapplets = expand_mapplets(spec, _resolve_params(spec, overrides, early), ALL_OPS)   # M49
    spec = lower_spec(spec, connections)       # generic Source / Target nodes become the operator that fits their connection's type
    if spec.get("spec_version") != "1.0":
        errors.append("spec_version must be '1.0'")
    nodes, edges = spec.get("nodes"), spec.get("edges")
    if not isinstance(nodes, list) or not nodes:
        raise SpecError(errors + ["nodes must be a non-empty list"])
    if not isinstance(edges, list):
        raise SpecError(errors + ["edges must be a list"])

    params = _resolve_params(spec, overrides, errors)
    settings = spec.get("settings", {})
    if settings.get("error_policy", "reject") not in ("reject", "fail"):
        errors.append("settings.error_policy must be 'reject' or 'fail'")
    limit = settings.get("max_buffered_rows", DEFAULT_LIMIT_ROWS)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        errors.append("settings.max_buffered_rows must be a whole number of at least 1")
        limit = DEFAULT_LIMIT_ROWS
    ctx = {"data_root": data_root, "params": params, "connections": connections, "limit_rows": limit, "preview": bool(partial),
           "mapping_id": spec.get("mapping_id"), "mapping_name": spec.get("name")}   # M38: the identifiers a log line can carry. M31: "preview" lets the SQL Transformation cap its result

    ops = {}
    for n in nodes:
        nid, ntype = n.get("id"), n.get("type")
        if not nid or not _ID.match(str(nid)):
            errors.append(f"node id {nid!r} is missing or invalid (letters, digits, underscore)")
            continue
        if nid in ops:
            errors.append(f"duplicate node id {nid!r}")
            continue
        if ntype not in ALL_OPS:
            errors.append(f"[{nid}] unknown node type {ntype!r}; available: {sorted(ALL_OPS)}")
            continue
        ops[nid] = ALL_OPS[ntype](nid, n.get("config"), {**ctx, "params": n["_params"]} if "_params" in n else ctx)

    parents = {nid: [] for nid in ops}
    children = {nid: [] for nid in ops}
    inputs = {nid: {} for nid in ops}
    links = {nid: {} for nid in ops}
    outputs = {nid: {} for nid in ops}
    for e in edges:
        a, b = _node_of(e.get("from")), _node_of(e.get("to"))
        if a not in ops or b not in ops:
            errors.append(f"edge {e.get('from')!r} -> {e.get('to')!r} refers to an unknown node")
            continue
        if a == b:
            errors.append(f"edge connects node {a!r} to itself")
            continue
        from_port = _port_of(e.get("from"), "out")
        if ops[a].is_target:
            errors.append(f"[{a}] is a target: it has no output to link from")
            continue
        if from_port not in ops[a].output_ports:
            outs = list(ops[a].output_ports)
            errors.append(f"[{a}] has only an 'out' output, not {from_port!r}" if outs == ["out"]
                          else f"[{a}] has no output {from_port!r}; its outputs are {outs}")
            continue
        ports = ops[b].input_ports
        default_port = next(iter(ports)) if len(ports) == 1 else None
        port = _port_of(e.get("to"), default_port)
        if port not in ports:
            errors.append(f"[{b}] has no input port {port!r}" + (f"; its inputs are {sorted(ports)}" if ports else " (it takes no input)"))
            continue
        inputs[b].setdefault(port, []).append(a)
        links[b].setdefault(port, []).append((a, from_port))
        outputs[a].setdefault(from_port, []).append(b)
        children[a].append(b)
        parents[b].append(a)

    for nid, op in ops.items():
        for port, maximum in op.input_ports.items():
            n = len(inputs[nid].get(port, []))
            needed = getattr(op, "min_links", {}).get(port, 1)
            if n > maximum:
                errors.append(f"[{nid}] {op.kind} accepts {maximum} link(s) on input {port!r}, found {n}")
            elif n < needed:
                errors.append(f"[{nid}] has no input connected" if len(op.input_ports) == 1 and needed == 1
                              else f"[{nid}] needs {'an input' if needed == 1 else f'at least {needed} inputs'} on port {port!r}")
        op.linked_outputs = frozenset(outputs[nid])
        if partial:
            continue
        if not op.is_target and not children[nid]:
            errors.append(f"[{nid}] has no downstream node; every branch must end in a target")
        elif not op.is_target and "out" in op.output_ports and "out" not in outputs[nid]:
            errors.append(f"[{nid}] its 'out' output is not linked; every branch must end in a target")

    # topological order (Kahn); a leftover node means a cycle
    indeg = {nid: len(set(parents[nid])) for nid in ops}
    queue = [nid for nid, d in indeg.items() if d == 0]
    order = []
    while queue:
        cur = queue.pop(0)
        order.append(cur)
        for c in set(children[cur]):
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
    if len(order) != len(ops):
        errors.append("the mapping contains a cycle")

    sources = [n for n in ops if not ops[n].input_ports]
    targets = [n for n in ops if ops[n].is_target]
    if not sources and not partial:
        errors.append("the mapping needs at least one source")
    if not targets and not partial:
        errors.append("the mapping needs at least one target")

    # field propagation: the validator is the source of truth for field metadata
    fields, port_fields, types, meta = {}, {}, {}, {}

    def probe(op):
        """Operators that read their own source (the Lookup) can report its columns and problems even when their input is missing."""
        fn = getattr(op, "probe", None)
        if fn:
            try:
                fn()
            except SpecError as exc:
                errors.extend(exc.messages)
            except Exception as exc:
                errors.append(f"[{op.id}] the settings are not valid ({type(exc).__name__}: {exc})")

    def collect_meta(nid, op):
        fn = getattr(op, "designer_meta", None)
        info = fn() if fn else None
        if info:
            meta[nid] = info

    def fields_at(link):
        """Field names arriving through one link (upstream node, its output port): an output port may have its own columns."""
        a, port = link
        return port_fields.get((a, port), fields.get(a)) if port != "out" else fields.get(a)

    def types_at(link):
        """Datatypes of those fields, where known (see engine/types.py)."""
        a, port = link
        t = types.get(a) or {}
        names = port_fields.get((a, port)) if port != "out" else None
        return {n: t[n] for n in names if n in t} if names is not None else t

    if len(order) == len(ops):
        for nid in order:
            op = ops[nid]
            if not op.input_ports:
                in_fields, up_types = None, {}
            elif op.multi_input:
                per_port = {p: [fields_at(x) for x in links[nid].get(p, [])] for p in op.input_ports}
                if any(f is None for lst in per_port.values() for f in lst) or any(not lst for lst in per_port.values()):
                    fields[nid] = None  # an input is missing or invalid: already reported
                    probe(op)
                    collect_meta(nid, op)
                    continue
                in_fields = per_port
                up_types = {p: [types_at(x) for x in links[nid].get(p, [])] for p in op.input_ports}
            else:
                ups = links[nid].get("in", [])
                if not ups or fields_at(ups[0]) is None:
                    fields[nid] = None
                    probe(op)
                    collect_meta(nid, op)
                    continue
                in_fields = fields_at(ups[0])
                up_types = types_at(ups[0])
            op.upstream_types = up_types
            try:
                fields[nid] = op.out_fields(in_fields)
                for port, names in (op.extra_fields or {}).items():
                    port_fields[(nid, port)] = list(names)
                types[nid] = tp.out_types(op, fields[nid], up_types)
                clash = _name_conflicts(fields[nid])
                if clash:
                    errors.append(f"[{nid}] column name conflict: {clash} (column names are compared ignoring upper/lower case; rename one of them)")
            except SpecError as exc:
                errors.extend(exc.messages)
                fields[nid] = None
            except Exception as exc:  # a half-edited or malformed configuration must give a message, not a crash
                errors.append(f"[{nid}] the settings are not valid ({type(exc).__name__}: {exc})")
                fields[nid] = None
            collect_meta(nid, op)

    for nid in order:
        if fields.get(nid) is not None and not partial:
            errors.extend(ops[nid].link_errors())
            graph_check = getattr(ops[nid], "graph_errors", None)     # M34: Transaction Control checks what follows it
            if graph_check:
                errors.extend(graph_check(ops, outputs))

    if settings.get("rejects_path"):
        try:
            from .ops import resolve_path
            resolve_path(data_root, settings["rejects_path"])
        except SpecError as exc:
            errors.extend(exc.messages)

    for mid, m in mapplets.items():   # M49: the designer asks the instance node for its output columns
        for i in m["nodes"]:
            if i in ops and ops[i].kind == "mapplet_output":
                fields[mid], types[mid] = fields.get(i), types.get(i) or {}

    if errors:
        failure = SpecError(errors)
        failure.fields = fields  # what could still be worked out; the designer uses it to offer field names while you edit
        failure.port_fields = port_fields
        failure.meta = meta
        raise failure
    return Plan(ops, order, parents, children, fields, params, settings, sources, targets, inputs, links, outputs, port_fields, meta, types, mapplets)
