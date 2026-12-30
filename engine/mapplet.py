"""M49 Mapplets: a reusable group of transformations, expanded into ordinary operators before planning.

spec["mapplets"] = {"Name@1": {"name", "version", "parameters": [{name,type,default}],
                    "inputs": [{"id", "ports": [{name,type,required,nullable,default}]}],
                    "outputs": [{"id", "ports": [{name,from,type,nullable}]}], "nodes": [...], "edges": [...]}}
Parent node: {"id": "m1", "type": "mapplet", "config": {"ref": "Name@1", "inputs": {group: {port: field}}, "params": {}}}
Every instance gets its own operators (ids "m1__node"), so instances share no state."""
from .ops import Op, Batch, SpecError, TYPES, cast_value


def _convert(row, name, value, port):
    if value is None:
        value = port.get("default")
    if value is None:
        if port.get("nullable", True):
            return None
        raise ValueError(f"{name} must not be null")
    return cast_value(str(value), port.get("type", "string"))


class _Boundary(Op):
    def _check_ports(self):
        ports = self.config["ports"]
        names = [str(p.get("name") or "") for p in ports]
        if not names or "" in names or len({n.lower() for n in names}) != len(names):
            raise self.err("ports need unique, non-empty names")
        bad = [p["name"] for p in ports if p.get("type", "string") not in TYPES]
        if bad:
            raise self.err(f"ports {bad} have an unknown datatype; use one of {TYPES}")
        return names

    def process(self, rows):
        keep, rejected = [], []
        for row in rows:
            try:
                keep.append({p["name"]: _convert(row, p["name"], row.get(self.source_of(p)), p) for p in self.config["ports"]})
            except ValueError as exc:
                rejected.append((row, "MAPPLET_PORT", str(exc)))
        return Batch(keep, rejected)


class MappletInput(_Boundary):
    kind = "mapplet_input"

    def source_of(self, port):
        return self.config["map"].get(port["name"])

    def out_fields(self, in_fields):
        names = self._check_ports()
        mapping = self.config["map"]
        msgs = [f"unknown input port {k!r}" for k in mapping if k not in names]
        msgs += [f"input port {k!r} is mapped to unknown field {v!r}" for k, v in mapping.items() if v not in in_fields]
        msgs += [f"required input port {p['name']!r} is not mapped" for p in self.config["ports"]
                 if p.get("required") and p["name"] not in mapping and p.get("default") is None]
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        return names


class MappletOutput(_Boundary):
    kind = "mapplet_output"

    def source_of(self, port):
        return port.get("from") or port["name"]

    def out_fields(self, in_fields):
        names = self._check_ports()
        missing = [p["name"] for p in self.config["ports"] if self.source_of(p) not in in_fields]
        if missing:
            raise self.err(f"output ports {missing} are not fed by any internal field")
        return names


def expand(spec, params, all_ops):
    """Return (flat spec, {instance: info}); internal nodes carry "_params". Raises SpecError."""
    if not any(n.get("type") == "mapplet" for n in spec.get("nodes") or []):
        return spec, {}
    nodes, edges, info, ends, errors = [], [], {}, {}, []
    for n in spec["nodes"]:
        if n.get("type") != "mapplet":
            nodes.append(n)
            continue
        m, cfg = n.get("id"), n.get("config") or {}
        d = (spec.get("mapplets") or {}).get(cfg.get("ref"))
        if not d:
            errors.append(f"[{m}] missing Mapplet reference {cfg.get('ref')!r}")
            continue
        local, given = dict(params), cfg.get("params") or {}
        declared = {p["name"]: p for p in d.get("parameters", [])}
        errors += [f"[{m}] unknown Mapplet parameter {k!r}" for k in given if k not in declared]
        for name, p in declared.items():
            raw = given.get(name, p.get("default"))
            try:
                if isinstance(raw, str) and raw.startswith("$"):
                    local[name] = params[raw[1:]]
                elif raw is None:
                    raise ValueError("has no value")
                else:
                    local[name] = cast_value(str(raw), p.get("type", "string"))
            except (ValueError, KeyError) as exc:
                errors.append(f"[{m}] parameter {name}: {exc}")
        inner = []
        for g in d.get("inputs", []):
            inner.append({"id": g["id"], "type": "mapplet_input",
                          "config": {"ports": g["ports"], "map": (cfg.get("inputs") or {}).get(g["id"], {})}})
        for g in d.get("outputs", []):
            inner.append({"id": g["id"], "type": "mapplet_output", "config": {"ports": g["ports"]}})
        for x in d.get("nodes", []):
            op = all_ops.get(x.get("type"))
            if not op or not op.input_ports or op.is_target or x["type"] in ("transaction_control", "mapplet"):
                errors.append(f"[{m}] {x.get('type')!r} ({x.get('id')}) is not allowed inside a Mapplet")
            inner.append(x)
        if not d.get("inputs") or not d.get("outputs"):
            errors.append(f"[{m}] a Mapplet needs at least one input group and one output group")
            continue

        def inside(endpoint):
            return f"{m}__{endpoint}"

        for x in inner:
            nodes.append({**x, "id": inside(x["id"]), "_params": local})
        edges += [{"from": inside(e["from"]), "to": inside(e["to"])} for e in d.get("edges", [])]
        ends[m] = ({g["id"] for g in d["inputs"]}, {g["id"] for g in d["outputs"]})
        info[m] = {"name": d.get("name"), "version": d.get("version"), "nodes": [inside(x["id"]) for x in inner]}
    for e in spec.get("edges") or []:
        new = dict(e)
        for side, which in (("from", 1), ("to", 0)):
            node, _, port = str(e.get(side)).partition(".")
            if node not in ends:
                continue
            groups = ends[node][which]
            if port in ("", "in" if side == "to" else "out") and port not in groups and len(groups) == 1:
                port = next(iter(groups))
            if port not in groups:
                errors.append(f"[{node}] has no Mapplet {'output' if which else 'input'} group {port!r}")
            new[side] = f"{node}__{port}.{'out' if side == 'from' else 'in'}"
        edges.append(new)
    ids = [x.get("id") for x in nodes]
    errors += [f"node id {i!r} collides with a Mapplet's internal id" for i in {i for i in ids if ids.count(i) > 1}]
    if errors:
        raise SpecError(errors)
    return {**spec, "nodes": nodes, "edges": edges}, info
