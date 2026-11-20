"""Looks up a named connection for a node, with clear validation errors."""
import json

from ..ops import SpecError
from ..secrets import resolve_secret


def get_connection(ctx, node_id, name, expected_type):
    if not name:
        raise SpecError(f"[{node_id}] config.connection is required")
    resolver = ctx.get("connections")
    if resolver is None:
        raise SpecError(f"[{node_id}] connection {name!r}: no connections are available in this run")
    try:
        cfg = resolver(name)
    except KeyError:
        raise SpecError(f"[{node_id}] connection {name!r} not found")
    except ValueError as exc:
        raise SpecError(f"[{node_id}] connection {name!r}: {exc}")
    if cfg.get("type") != expected_type:
        raise SpecError(f"[{node_id}] connection {name!r} is type {cfg.get('type')!r}, expected {expected_type!r}")
    return cfg


def resolver_from_file(path):
    """For the command line: a JSON file mapping name -> connection settings (with secret_ref)."""
    with open(path, encoding="utf-8") as fh:
        table = json.load(fh)

    def resolve(name):
        if name not in table:
            raise KeyError(name)
        cfg = dict(table[name])
        ref = cfg.pop("secret_ref", None)
        cfg["password"] = resolve_secret(ref) if ref else None
        return cfg
    return resolve
