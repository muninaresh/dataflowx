"""Column-level data lineage (M28): static, metadata-driven, never runs a mapping.

    trace_column(spec, target_node, target_column, ...) -> structured lineage (nodes, ports, edges, steps, explanation)
    targets_of(spec, ...)                               -> the target instances and columns of a mapping

Modules: sql_deps (SQL Dependency Parser) · expr_deps (Expression Dependency Parser) · analyzers (Transformation Lineage Analyzers and
Port Dependency rules) · resolver (Column Lineage Resolver, graph pieces) · graph (Lineage Graph Builder) · explain (Explanation Generator).
"""
import hashlib
import json
import threading
from collections import OrderedDict

from .explain import explain
from .graph import build_lineage, list_targets
from .resolver import LineageError

__all__ = ["trace_column", "targets_of", "LineageError", "cache_info", "clear_cache"]

CACHE_SIZE = 128
_cache, _lock, _stats = OrderedDict(), threading.Lock(), {"hits": 0, "misses": 0}


def fingerprint(spec, extra=None):
    """A stable identifier of a mapping's content: it changes whenever the mapping changes, so a cached result can never be stale."""
    raw = json.dumps([spec, extra], sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def trace_column(spec, target_node, target_column, connections=None, known_fields=None, known_types=None, known_port_fields=None, version=None, conn_types=None):
    """The complete lineage of one target column. `version` (a revision number, say) and `conn_types` (connection name -> type) only take part
    in the cache key. Results are cached per mapping content; the returned dict carries cache={hit, key}."""
    key = (fingerprint(spec, [conn_types, known_fields, known_types, known_port_fields]), target_node, target_column)
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            _stats["hits"] += 1
    if hit is not None:
        return {**hit, "cache": {"hit": True, "key": key[0][:12], "version": version}}
    lin = build_lineage(spec, target_node, target_column, connections, known_fields, known_types, known_port_fields)
    lin["explanation"] = explain(lin)
    with _lock:
        _stats["misses"] += 1
        _cache[key] = lin
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return {**lin, "cache": {"hit": False, "key": key[0][:12], "version": version}}


def targets_of(spec, connections=None, known_fields=None, known_types=None, known_port_fields=None):
    return list_targets(spec, connections, known_fields, known_types, known_port_fields)


def cache_info():
    with _lock:
        return {"size": len(_cache), **_stats}


def clear_cache():
    with _lock:
        _cache.clear()
        _stats.update(hits=0, misses=0)
