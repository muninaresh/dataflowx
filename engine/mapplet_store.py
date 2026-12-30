"""M50: pure Mapplet rules used by the API (no database here, so they are testable on their own)."""
import copy
import csv
import tempfile
from pathlib import Path

from .ops import SpecError
from .mapplet import expand
from .preview import preview_node
from .spec import ALL_OPS, build_plan


def analyze_definition(d, data_root=None, connections=None):
    """Plan the definition between throwaway CSV sources and targets. Returns {errors, fields by internal node id}."""
    try:
        # under the data root, so data files and connections a transformation names resolve as they will in a run
        with tempfile.TemporaryDirectory(dir=data_root) as tmp:
            root = data_root or tmp
            rel = "" if root == tmp else Path(tmp).name + "/"
            nodes, outer, mapping = [], [], {}
            for g in d["inputs"]:
                names = [p["name"] for p in g["ports"]]
                (Path(tmp) / f"{g['id']}.csv").write_text(",".join(names) + "\n")
                mapping[g["id"]] = {n: n for n in names}
                nodes.append({"id": f"src_{g['id']}", "type": "csv_source", "config": {"path": f"{rel}{g['id']}.csv"}})
                outer.append({"from": f"src_{g['id']}", "to": f"m.{g['id']}"})
            for g in d["outputs"]:
                nodes.append({"id": f"tgt_{g['id']}", "type": "csv_target",
                              "config": {"path": f"{rel}o_{g['id']}.csv", "strategy": "truncate_load", "confirm_truncate": True}})
                outer.append({"from": f"m.{g['id']}", "to": f"tgt_{g['id']}"})
            nodes.append({"id": "m", "type": "mapplet", "config": {"ref": "x", "inputs": mapping}})
            spec = {"spec_version": "1.0", "nodes": nodes, "edges": outer, "mapplets": {"x": d}}
            try:
                plan = build_plan(spec, root, None, connections)
                errors, fields, types, meta = [], plan.fields, plan.types, plan.meta
            except SpecError as exc:
                errors, fields, types, meta = exc.messages, *(getattr(exc, k, {}) for k in ("fields", "types", "meta"))
    except (KeyError, TypeError, AttributeError) as exc:
        return {"errors": [f"the definition is incomplete ({type(exc).__name__}: {exc})"], "fields": {}}
    inner = lambda got: {k[3:]: v for k, v in (got or {}).items() if k.startswith("m__") and v is not None}
    return {"errors": errors, "fields": inner(fields), "types": inner(types), "meta": inner(meta)}


def preview_definition(d, node_id, rows, data_root=None, connections=None):
    """Data Preview of one internal transformation, fed by sample rows {input group: [{port: text}]}. Nothing is written to a target."""
    with tempfile.TemporaryDirectory(dir=data_root) as tmp:
        root = data_root or tmp
        rel = "" if root == tmp else Path(tmp).name + "/"
        nodes, outer, mapping = [], [], {}
        for g in d["inputs"]:
            names = [p["name"] for p in g["ports"]]
            with open(Path(tmp) / f"{g['id']}.csv", "w", newline="") as fh:
                w = csv.DictWriter(fh, names, extrasaction="ignore")
                w.writeheader()
                w.writerows((rows.get(g["id"]) or [])[:200])
            mapping[g["id"]] = {n: n for n in names}
            nodes.append({"id": f"src_{g['id']}", "type": "csv_source", "config": {"path": f"{rel}{g['id']}.csv"}})
            outer.append({"from": f"src_{g['id']}", "to": f"m.{g['id']}"})
        nodes.append({"id": "m", "type": "mapplet", "config": {"ref": "x", "inputs": mapping}})
        spec = {"spec_version": "1.0", "nodes": nodes, "edges": outer, "mapplets": {"x": d}}
        try:
            values = {p["name"]: p.get("default") for p in d.get("parameters", [])}
            flat, _ = expand(spec, values, ALL_OPS)
        except SpecError as exc:
            return {"ok": False, "validation_errors": list(exc.messages), "outputs": []}
        return preview_node(flat, f"m__{node_id}", root, connections)


def validate_definition(d, data_root=None, connections=None):
    return analyze_definition(d, data_root, connections)["errors"]


def _refs(spec):
    for n in (spec or {}).get("nodes", []):
        if n.get("type") == "mapplet":
            name, _, version = str((n.get("config") or {}).get("ref")).rpartition("@")
            yield n, name, version


def pin(spec, lookup):
    """Embed the referenced versions into the mapping. lookup(name, version) -> definition or None.
    The stored definition always replaces whatever the client sent. Returns (spec, errors)."""
    refs = list(_refs(spec))
    if not refs:
        return spec, []
    spec, errors, found = copy.deepcopy(spec), [], {}
    for n, name, version in refs:
        d = lookup(name, int(version)) if version.isdigit() else None
        if d is None:
            errors.append(f"[{n.get('id')}] missing Mapplet reference {name}@{version}")
        else:
            found[f"{name}@{version}"] = d
    spec["mapplets"] = found
    return spec, errors


def used_versions(spec, name):
    return sorted({int(v) for _, n, v in _refs(spec) if n == name and v.isdigit()})


def upgrade(spec, name, version):
    spec = copy.deepcopy(spec)
    for n, used, _ in _refs(spec):
        if used == name:
            n["config"]["ref"] = f"{name}@{version}"
    return spec
