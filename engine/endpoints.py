"""Generic Source and Target nodes.

A mapping holds `source` and `target` nodes whose config names a CONNECTION. Before a mapping is validated or run,
each such node is turned into the concrete operator that fits the connection's type (csv_source, pg_source, mysql_target ...).
Every operator, statistic and rule therefore stays exactly as it was, and a new connection type needs only an entry in
engine/connection_types.py plus its operators; nothing here changes.

Legacy nodes (csv_source, pg_target ...) are not touched: mappings saved before this feature run as before.
"""
from .connection_types import CONNECTION_TYPES
from .connectors import files as filesconn
from .ops import SpecError

GENERIC = {"source": "source_op", "target": "target_op"}


def lower_node(node, connections, nid=None):
    """(concrete type, concrete config) for a generic node. Raises SpecError with a '[id] ...' message."""
    nid = nid or node.get("id")
    kind = node.get("type")
    cfg = dict(node.get("config") or {})
    name = cfg.get("connection")
    what = "Source" if kind == "source" else "Target"
    if not name:
        raise SpecError(f"[{nid}] {what}: select a connection")
    if connections is None:
        raise SpecError(f"[{nid}] connection {name!r}: no connections are available in this run")
    try:
        conn = connections(name)
    except KeyError:
        raise SpecError(f"[{nid}] connection {name!r} not found")
    except ValueError as exc:
        raise SpecError(f"[{nid}] connection {name!r}: {exc}")
    info = CONNECTION_TYPES.get(conn.get("type"))
    if not info:
        raise SpecError(f"[{nid}] connection {name!r} has type {conn.get('type')!r}, which has no {what.lower()} support")
    concrete = info[GENERIC[kind]]
    if info["category"] == "file":
        path = cfg.get("path")
        if not path or not str(path).strip():
            raise SpecError(f"[{nid}] {what}: select a file")
        rel = str(path).replace("\\", "/")
        if rel.startswith("/") or ".." in rel.split("/"):
            raise SpecError(f"[{nid}] {path!r} is outside the connection's folder")
        cfg["path"] = filesconn.to_data_path(conn, rel)       # the CSV operators work from the data root and refuse anything outside it
        if kind == "source":
            cfg.setdefault("delimiter", conn.get("delimiter", ","))
        cfg.pop("query", None)
        cfg.pop("object", None)
    else:
        if kind == "source" and bool(cfg.get("object")) == bool(cfg.get("query")):
            raise SpecError(f"[{nid}] Source: select a table or enter a SQL query")
        if kind == "target":
            if cfg.get("query"):
                raise SpecError(f"[{nid}] Target: a SQL query cannot be a target; select a table")
            if not cfg.get("object"):
                raise SpecError(f"[{nid}] Target: select a table")
        cfg.pop("path", None)
    return concrete, cfg


def lower_lookup_source(src, connections, nid):
    """The Lookup's source in the shape its reader needs. The standard shape is {connection, path | object, ...}: the connection's type
    decides (a file connection reads a CSV file inside its folder, a database connection a table). A source that names a `type` (saved
    before this feature) is returned unchanged. Raises SpecError with a '[id] ...' message."""
    if not isinstance(src, dict) or src.get("type") or not src.get("connection"):
        return src
    name = src["connection"]
    if connections is None:
        raise SpecError(f"[{nid}] lookup source: connection {name!r}: no connections are available in this run")
    try:
        conn = connections(name)
    except KeyError:
        raise SpecError(f"[{nid}] lookup source: connection {name!r} not found")
    except ValueError as exc:
        raise SpecError(f"[{nid}] lookup source: connection {name!r}: {exc}")
    info = CONNECTION_TYPES.get(conn.get("type"))
    if not info:
        raise SpecError(f"[{nid}] lookup source: connection {name!r} has type {conn.get('type')!r}, which a Lookup cannot read")
    out = {k: v for k, v in src.items() if k not in ("connection", "path", "object")}
    if info["category"] == "file":
        rel = str(src.get("path") or "").replace("\\", "/")
        if not rel.strip():
            raise SpecError(f"[{nid}] lookup source: select a file")
        if rel.startswith("/") or ".." in rel.split("/"):
            raise SpecError(f"[{nid}] lookup source: {rel!r} is outside the connection's folder")
        out.update(type="csv", path=filesconn.to_data_path(conn, rel))
        out.setdefault("delimiter", conn.get("delimiter", ","))
    else:
        out.update(type=conn["type"], connection=name, object=src.get("object"))
    return out


class _Unresolved:
    """Mixin: a generic node whose connection could not be resolved. It reports the reason during validation like any other problem."""

    def out_fields(self, in_fields):
        raise SpecError(self.config.get("message") or f"[{self.id}] the connection could not be resolved")


def _placeholder(kind):
    from .ops import Op

    class Unresolved(_Unresolved, Op):
        pass
    Unresolved.kind = f"__unresolved_{kind}__"
    if kind == "source":
        Unresolved.max_inputs, Unresolved.input_ports, Unresolved.shape = 0, {}, "source"
    else:
        Unresolved.is_target = True
    return Unresolved


UNRESOLVED_OPS = {"__unresolved_source__": _placeholder("source"), "__unresolved_target__": _placeholder("target")}


def lower_spec(spec, connections):
    """A copy of the spec with generic nodes replaced by concrete operators' types and settings.
    A node whose connection cannot be resolved becomes a placeholder that reports the reason when the mapping is validated."""
    if not isinstance(spec, dict) or not isinstance(spec.get("nodes"), list):
        return spec
    nodes, changed = [], False
    for n in spec["nodes"]:
        if isinstance(n, dict) and n.get("type") in GENERIC:
            changed = True
            try:
                ctype, cfg = lower_node(n, connections)
                nodes.append({**n, "type": ctype, "config": cfg})
            except SpecError as exc:
                nodes.append({**n, "type": f"__unresolved_{n['type']}__", "config": {"message": "; ".join(exc.messages) if len(exc.messages) == 1 else exc.messages[0]}})
        else:
            nodes.append(n)
    return {**spec, "nodes": nodes} if changed else spec
