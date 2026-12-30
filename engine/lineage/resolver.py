"""Column Lineage Resolver, Port Dependency Analyzer and Lineage Graph Builder (M28).

Starting at one target column, the resolver walks BACKWARDS along the mapping's real links. For every (node, output, column) it asks the
transformation analyzer (analyzers.py) which input columns it reads, follows each of them to the upstream node that supplies it, and
records everything as a graph of nodes (one per transformation, source, SQL override, physical table ...), ports (columns) and
edges (port-to-port). Nothing is executed and no data is read.

Reliability rules
  * every (node, output, column) is resolved once and reused, so a node reached through several branches appears once and every path to it is kept
  * a column that depends on itself (a cycle in the links) or on something that is missing becomes an explicit 'unresolved' node; nothing is invented
  * a guess (for example "this column is probably the left input's") is recorded and makes the result 'partial', never 'resolved'
"""
import sys

from ..mapplet import expand
from ..spec import ALL_OPS
from . import analyzers as A
from . import sql_deps

MAX_DEPTH = 2500



def _file_ref(cfg):
    """The file a Source reads: its path or, with Indirect loading (M29), the list file that names its data files."""
    if not isinstance(cfg, dict):
        return None
    if cfg.get("path"):
        return cfg["path"]
    return f"{cfg['list_file']} (list of files)" if cfg.get("list_file") else None

class LineageError(Exception):
    """The request cannot be answered (unknown target, not a target node ...). The message is shown to the user."""


# ------------------------------------------------------------------------------------------------ the mapping, indexed
class Index:
    def __init__(self, spec, connections=None, known_fields=None, known_types=None, known_port_fields=None):
        spec = spec if isinstance(spec, dict) else {}
        # M50: trace through a Mapplet's internal transformations rather than treating it as one opaque step
        spec, _ = expand(spec, {p["name"]: p.get("default") for p in spec.get("parameters") or [] if isinstance(p, dict) and p.get("name")}, ALL_OPS)
        self.nodes = {n["id"]: n for n in spec.get("nodes") or [] if isinstance(n, dict) and isinstance(n.get("id"), str)}
        self.params = {p["name"]: p for p in spec.get("parameters") or [] if isinstance(p, dict) and p.get("name")}
        self._links, self.warnings, self._conn_cache = {}, [], {}
        self.connections = connections
        self.known_fields, self.known_types, self.known_port_fields = known_fields or {}, known_types or {}, known_port_fields or {}
        self._fields_memo, self._fields_active = {}, set()
        for e in spec.get("edges") or []:
            if not isinstance(e, dict):
                continue
            a, ap = _split(e.get("from"))
            b, bp = _split(e.get("to"))
            if a not in self.nodes or b not in self.nodes:
                self.warnings.append(f"link {e.get('from')} → {e.get('to')} refers to a node that does not exist")
                continue
            if not bp:
                bp = A.IN_PORTS.get(self.nodes[b].get("type"), ("in",))[0]
            lst = self._links.setdefault((b, bp), [])
            if (a, ap or "out") not in lst:
                lst.append((a, ap or "out"))

    def links(self, nid, port):
        return list(self._links.get((nid, port), []))

    # ---- connections (never a password: only name, type and category)
    def connection(self, name):
        if not name:
            return None
        if name in self._conn_cache:
            return self._conn_cache[name]
        info = None
        if self.connections is not None:
            try:
                raw = self.connections(name)
                from ..connection_types import CONNECTION_TYPES
                t = raw.get("type")
                meta = CONNECTION_TYPES.get(t, {})
                info = {"name": name, "type": t, "type_label": meta.get("label", t), "category": meta.get("category")}
            except Exception:
                info = None
        if info is None:
            info = {"name": name, "type": None, "type_label": None, "category": None}
        self._conn_cache[name] = info
        return info

    def endpoint_summary(self, cfg):
        if not isinstance(cfg, dict):
            return None
        conn = cfg.get("connection")
        what = cfg.get("object") or _file_ref(cfg) or ("SQL query" if cfg.get("query") else None)
        return f"{conn or 'no connection'}: {what}" if what else (conn or None)

    # ---- column lists known without running anything
    def fields(self, nid, in_port="in"):
        links = self.links(nid, in_port)
        if not links:
            return None
        return self.out_fields(links[0][0], links[0][1])

    def out_fields(self, nid, port="out"):
        key = (nid, port)
        pf = self.known_port_fields.get(f"{nid}.{port}")
        if pf is not None:
            return list(pf)
        if port == "out" and self.known_fields.get(nid) is not None:
            return list(self.known_fields[nid])
        if key in self._fields_memo:
            return self._fields_memo[key]
        if key in self._fields_active:
            return None
        self._fields_active.add(key)
        try:
            val = self._static_fields(nid, port)
        except Exception:
            val = None
        finally:
            self._fields_active.discard(key)
        self._fields_memo[key] = val
        return val

    def _static_fields(self, nid, port):
        node = self.nodes.get(nid)
        if not node:
            return None
        t, c = node.get("type"), node.get("config") or {}
        if t in A.SOURCE_TYPES:
            return None                          # a CSV schema lists only the columns with a declared type: the full list needs the file or database
        if t in A.TARGET_TYPES:
            m = c.get("fields")
            return [x["target"] for x in m if isinstance(x, dict) and x.get("target")] if isinstance(m, list) and m else self.fields(nid)
        if t == "expression":
            outs = [p["name"] for p in c["ports"] if isinstance(p, dict) and p.get("output") and p.get("name")] if isinstance(c.get("ports"), list) else None
            if outs is not None:
                return outs
            base = self.fields(nid)
            return None if base is None else base + [o["name"] for o in (c.get("outputs") or []) if isinstance(o, dict) and o.get("name") and o["name"] not in base]
        if t == "aggregator":
            return list(c.get("group_by") or []) + [a["name"] for a in (c.get("aggregates") or []) if isinstance(a, dict) and a.get("name")]
        if t == "joiner":
            cols = c.get("output_columns")
            if isinstance(cols, list):
                return [(o.get("output") or o.get("name")) for o in cols if isinstance(o, dict) and o.get("include", True) and o.get("name")]
            lf, rf = self.fields(nid, "left"), self.fields(nid, "right")
            if lf is None or rf is None:
                return None
            used, out, prefix = {x.lower() for x in lf}, list(lf), c.get("right_prefix", "right_")
            for r in rf:
                n = r if r.lower() not in used else prefix + r
                used.add(n.lower())
                out.append(n)
            return out
        if t == "union":
            lk = self.links(nid, "in")
            return self.out_fields(*lk[0]) if lk else None
        if t == "lookup":
            base = self.fields(nid)
            return None if base is None else base + [r.get("output") or r.get("field") for r in (c.get("return_fields") or []) if isinstance(r, dict) and (r.get("output") or r.get("field"))]
        if t == "rank":
            base = self.fields(nid)
            return None if base is None else base + [c.get("output") or "RANK"]
        if t == "window":
            base = self.fields(nid)
            return None if base is None else base + [f["name"] for f in (c.get("functions") or []) if isinstance(f, dict) and f.get("name")]
        if t == "pivot":
            from ..ops_reshape import _derived_column
            cols = [(i.get("column") or _derived_column("NULL" if i.get("value") is None else str(i.get("value")))) for i in (c.get("pivot_values") or []) if isinstance(i, dict)]
            return list(c.get("group_by") or []) + [x for x in cols if x] + ([c["other_column"]] if c.get("other_column") else [])
        if t == "unpivot":
            base = self.fields(nid)
            keep = c.get("id_columns")
            if keep is None:
                if base is None:
                    return None
                keep = [f for f in base if f not in (c.get("columns") or [])]
            return list(keep) + [c.get("name_column", "ATTRIBUTE"), c.get("value_column", "VALUE")]
        if t in ("surrogate_key", "hash_key"):
            base = self.fields(nid)
            return None if base is None else base + [c["output"]] if c.get("output") else base
        if t == "data_validation":
            base = self.fields(nid)
            if base is None:
                return None
            meta = [v for v in (c.get("metadata") or {}).values() if isinstance(v, str) and v.strip()]
            return base + meta if port == "invalid" or c.get("invalid_rows") == "flag" or c.get("valid_metadata") else base
        if t == "stored_procedure":                         # M38: same naming rules as the operator (engine/ops_storedproc.py)
            base = self.fields(nid)
            if base is None:
                return None
            outs = [(p.get("output_field") or p.get("name")) for p in (c.get("parameters") or []) if isinstance(p, dict) and str(p.get("direction") or "in").lower() in ("out", "inout", "return")]
            res = [(x.get("output_field") or x.get("name")) for x in (c.get("result_columns") or []) if isinstance(x, dict)] if c.get("result_handling") == "rows" else []
            return base + outs + res
        if t == "sequence_generator":                       # M37: same naming rules as the operator (engine/ops_sequence.py)
            base = self.fields(nid)
            if base is None:
                return None
            nv, cv = c.get("nextval_field") or "NEXTVAL", c.get("currval_field", "CURRVAL")
            return base + [nv] + ([("CURRVAL" if cv is None else cv)] if (cv is None or cv != "") else [])
        if t == "masking":                                  # M35: same naming rules as the operator (engine/ops_masking.py)
            base = self.fields(nid)
            if base is None:
                return None
            rules = {r.get("column"): r for r in (c.get("rules") or []) if isinstance(r, dict) and r.get("enabled", True) is not False}
            out = []
            for f in base:
                r = rules.get(f)
                if r is None or (r.get("output") or f) == f:
                    out.append(f)
                else:
                    out += ([f] if c.get("keep_original") else []) + [r["output"]]
            return out
        if t == "normalizer":                               # M36: same naming rules as the operator (engine/ops_normalizer.py)
            base = self.fields(nid)
            if base is None:
                return None
            groups = [g for g in (c.get("groups") or []) if isinstance(g, dict) and g.get("enabled", True) is not False]
            used = set()
            outs = []
            for g in groups:
                for col in g.get("columns") or []:
                    cn = col if isinstance(col, str) else (col.get("column") if isinstance(col, dict) and col.get("enabled", True) is not False else None)
                    if cn:
                        used.add(cn)
                o = g.get("output") or g.get("name")
                if o and o not in outs:
                    outs.append(o)
            keep = [f for f in base if f not in used] if c.get("keep") is None else [f for f in c["keep"] if f in base]
            gen = [n for n in (c.get("group_field"), c.get("source_field"), c.get("occurrence_field", "OCCURRENCE")) if n]
            return keep + outs + gen
        if t == "row_existence":
            return self.fields(nid, "primary") if not c.get("output_columns") else list(c["output_columns"])
        if t in ("filter", "sorter", "router", "remove_null_rows", "deduplicate", "transaction_control"):
            return self.fields(nid)
        return None

    def type_of(self, nid, col):
        t = (self.known_types.get(nid) or {}).get(col)
        if t:
            return t
        node = self.nodes.get(nid) or {}
        c = node.get("config") or {}
        if node.get("type") in ("csv_source",) and isinstance(c.get("schema"), dict):
            return c["schema"].get(col)
        return None


def _split(endpoint):
    s = str(endpoint or "")
    a, _, b = s.partition(".")
    return a, b or None


def out_id(outport, col):
    return f"o:{outport}:{col}"


def in_id(inport, col):
    return f"i:{inport}:{col}"


# ------------------------------------------------------------------------------------------------ the graph
class Builder:
    def __init__(self, ix):
        self.ix = ix
        self.nodes, self.edges, self.memo, self.stack, self.order = {}, {}, {}, set(), []
        self.assumptions, self.warnings = [], list(ix.warnings)

    # ---- graph pieces
    def gnode(self, gid, kind, name, type_=None, label=None, designer=None, props=None):
        n = self.nodes.get(gid)
        if n is None:
            n = {"id": gid, "kind": kind, "type": type_ or kind, "type_label": label or A.TYPE_LABELS.get(type_ or kind, (type_ or kind).replace("_", " ").title()),
                 "name": name, "designer_node": designer, "ports": [], "props": props or {}, "status": None, "layer": 0}
            self.nodes[gid] = n
        return n

    def port(self, n, pid, name, direction, **kw):
        for p in n["ports"]:
            if p["id"] == pid:
                for k, v in kw.items():
                    if v is not None and p.get(k) in (None, [], {}):
                        p[k] = v
                return p
        p = {"id": pid, "name": name, "dir": direction, "datatype": None, "kind": None, "expression": None, "status": None, "selected": False, "deps": [], "roles": [],
             "description": None, "props": {}, "notes": [], "origin": None, "on_value_path": False}
        p.update({k: v for k, v in kw.items() if v is not None})
        n["ports"].append(p)
        return p

    def edge(self, frm, to_gid, to_pid, role, label=None):
        key = (frm[0], frm[1], to_gid, to_pid, role)
        if key not in self.edges:
            self.edges[key] = {"id": f"e{len(self.edges) + 1}", "from_node": frm[0], "from_port": frm[1], "to_node": to_gid, "to_port": to_pid, "role": role,
                               "label": label or A.ROLE_LABELS.get(role, role), "context": role != A.VALUE}
        return self.edges[key]

    def unresolved(self, gid, label, message, kind="unresolved"):
        n = self.gnode(gid, kind, label, kind, label="Unresolved")
        n["props"]["reason"] = message
        p = self.port(n, out_id("out", "?"), "?", "out", kind="unresolved", status="unresolved", unresolved=message, description=message)
        p["unresolved"] = message
        if (gid, p["id"]) not in [x for x in self.order]:
            self.order.append((gid, p["id"]))
        return (gid, p["id"])

    # ---- the walk
    def trace(self, nid, outport, col, depth=0):
        key = (nid, outport, col)
        if key in self.memo:
            return self.memo[key]
        node = self.ix.nodes.get(nid)
        if node is None:
            return self.unresolved(f"missing:{nid}", nid, f"the mapping refers to a node named {nid}, which does not exist")
        if key in self.stack:
            ref = self.unresolved(f"cycle:{nid}:{col}", f"cycle at {nid}", f"{nid}.{col} depends on itself through the mapping's links: the links form a cycle, so this column cannot be traced further")
            self.warnings.append(f"a cycle was found at {nid} (column {col})")
            return ref
        if depth > MAX_DEPTH:
            return self.unresolved(f"deep:{nid}:{col}", f"{nid}", f"the dependency chain is longer than {MAX_DEPTH} steps")
        self.stack.add(key)
        try:
            return self._trace(node, key, depth)
        finally:
            self.stack.discard(key)

    def _trace(self, node, key, depth):
        nid, outport, col = key
        t = node.get("type")
        c = A.analyze_column(self.ix, node, outport, col)
        kind = "source" if t in A.SOURCE_TYPES else "target" if t in A.TARGET_TYPES else "transformation"
        gn = self.gnode(nid, kind, nid, t, designer=nid)
        if not gn["props"]:
            gn["props"] = A.node_props(self.ix, node)
        pid = out_id(outport, col)
        dtype = (c.props or {}).get("datatype") or self.ix.type_of(nid, col)
        p = self.port(gn, pid, col, "out", outport=outport, kind=c.kind, expression=c.expression, datatype=dtype, description=c.description, origin=c.origin)
        p["props"] = dict(c.props or {})
        p["notes"] = list(c.notes)
        if c.unresolved:
            p["unresolved"] = c.unresolved
        if c.assumed:
            p["assumed"] = c.assumed
            self.assumptions.append(f"{nid}.{col}: {c.assumed}")
        p["_ups"] = []
        ref = (nid, pid)
        if c.unresolved:
            self.memo[key] = ref
            self.order.append(ref)
            return ref
        if c.origin == "source" and t in A.SOURCE_TYPES:
            self._source_column(node, gn, p, col)
        for d in c.deps:
            self._follow(node, gn, p, d, depth)
        self.memo[key] = ref
        self.order.append(ref)
        return ref

    def _follow(self, node, gn, p, d, depth):
        nid = node["id"]
        if d.in_port == "$":
            ref = self._param(d.column)
            ip = self.port(gn, in_id("$", d.column), "$" + d.column, "in", inport="$")
        elif d.in_port == "lookup":
            ref = self._endpoint(f"{nid}#lkp", "lookup_source", f"{nid} lookup source", (node.get("config") or {}).get("source") or {}, (node.get("config") or {}).get("override"), d.column, nid)
            ip = self.port(gn, in_id("lookup", d.column), f"lookup.{d.column}", "in", inport="lookup")
        else:
            links = self.ix.links(nid, d.in_port)
            ip = self.port(gn, in_id(d.in_port, d.column), d.column, "in", inport=d.in_port)
            if not links:
                msg = f"input '{d.in_port}' of {nid} is not connected, so {d.column} has no upstream source"
                ref = self.unresolved(f"open:{nid}:{d.in_port}", f"{nid} (open input)", msg)
                self.edge(ref, nid, ip["id"], d.role)
                p["_ups"].append((d.role, ref))
                self._dep(p, ip["id"], d.role)
                return
            for fn, fp in links:
                ref = self.trace(fn, fp, d.column, depth + 1)
                self.edge(ref, nid, ip["id"], d.role)
                p["_ups"].append((d.role, ref))
            self._dep(p, ip["id"], d.role)
            return
        self.edge(ref, nid, ip["id"], d.role)
        p["_ups"].append((d.role, ref))
        self._dep(p, ip["id"], d.role)

    @staticmethod
    def _dep(p, ipid, role):
        if not any(x["port"] == ipid and x["role"] == role for x in p["deps"]):
            p["deps"].append({"port": ipid, "role": role})

    # ---- parameters and system variables
    def _param(self, name):
        sys_vars = {"RUN_START": "timestamp", "RUN_DATE": "date"}
        if name in sys_vars:
            n = self.gnode(f"sys:{name}", "system", f"${name}", "system", label="System variable", props={"description": "Set by the engine for every run (UTC)", "datatype": sys_vars[name]})
            pt = self.port(n, out_id("out", name), name, "out", kind="system", origin="system", datatype=sys_vars[name], status="resolved", description="a system variable")
            self.order.append((n["id"], pt["id"])) if (n["id"], pt["id"]) not in self.order else None
            return (n["id"], pt["id"])
        prm = self.ix.params.get(name)
        n = self.gnode(f"param:{name}", "parameter", f"${name}", "parameter", label="Mapping parameter",
                       props={"default": prm.get("default") if prm else None, "datatype": prm.get("type") if prm else None, "declared": bool(prm)})
        pt = self.port(n, out_id("out", name), name, "out", kind="parameter", origin="constant" if prm else None, datatype=prm.get("type") if prm else None,
                       status="resolved" if prm else "unresolved", description="a mapping-level parameter" if prm else "an undeclared parameter")
        if not prm:
            pt["unresolved"] = f"the parameter ${name} is not declared in the mapping"
        if (n["id"], pt["id"]) not in self.order:
            self.order.append((n["id"], pt["id"]))
        return (n["id"], pt["id"])

    # ---- sources, lookup sources, SQL overrides and physical tables
    def _source_column(self, node, gn, p, col):
        cfg = node.get("config") or {}
        ref = self._endpoint(node["id"], gn["kind"], node["id"], cfg, None, col, node["id"], port=p, gnode_=gn)
        return ref

    def _endpoint(self, gid, kind, label, cfg, override, col, owner, port=None, gnode_=None):
        """The node that supplies `col` of a source / lookup source: the node itself for a table or file, or the chain
        physical table(s) → SQL node → this node for a query. Returns the (node id, port id) to connect from."""
        ix = self.ix
        cfg = cfg if isinstance(cfg, dict) else {}
        conn = ix.connection(cfg.get("connection"))
        query = override if isinstance(override, str) and override.strip() else cfg.get("query")
        mode = "query" if query else "table" if cfg.get("object") else "file" if _file_ref(cfg) else None
        node_type = (ix.nodes.get(owner) or {}).get("type") if kind == "source" else "lookup_source"
        gn = gnode_ or self.gnode(gid, kind, label, node_type, label="Lookup source" if kind == "lookup_source" else None, designer=owner)
        if conn and conn.get("category") == "file" and mode is None and _file_ref(cfg):
            mode = "file"
        if not gn["props"]:
            gn["props"] = {"mode": mode, "connection": conn, "object": cfg.get("object"), "path": _file_ref(cfg), "query": query}
        if kind == "lookup_source":
            gn["props"].setdefault("lookup_node", owner)
        if port is not None:
            op = port
        else:
            op = self.port(gn, out_id("out", col), col, "out", outport="out", kind="source")
            op["_ups"] = []
        where = cfg.get("object") or _file_ref(cfg) or ("SQL override" if mode == "query" else "no table or file selected")
        op["physical"] = {"connection": (conn or {}).get("name") or cfg.get("connection"), "connection_type": (conn or {}).get("type_label"), "mode": mode, "object": cfg.get("object"),
                          "path": _file_ref(cfg), "column": col}
        if mode is None:
            op["notes"].append("the source has no table, file or query selected yet: the column is a source column by name only")
            self.assumptions.append(f"{label}: the source is not fully configured (no table, file or query)")
            op["assumed"] = "the source is not fully configured"
        if mode != "query":
            op["origin"] = "source"
            op["description"] = op.get("description") or f"column {col} of {where}"
            ref = (gn["id"], op["id"])
            if port is None:
                self.order.append(ref) if ref not in self.order else None
            return ref
        # ---- SQL override: trace the output column into the SQL text
        op["origin"] = None                     # not a physical column by itself: it is whatever the query makes of physical columns
        lin = sql_deps.column_lineage(query, col)
        sql_id = f"{gid}#sql"
        sq = self.gnode(sql_id, "sql", f"SQL override · {label}", "sql", label="Source override SQL" if kind == "source" else "Lookup override SQL", designer=owner,
                        props={"sql": query, "connection": conn, "owner": label})
        alias = lin.get("alias") or col
        so = self.port(sq, out_id("out", alias), alias, "out", outport="out", kind=lin.get("kind"), expression=lin.get("expression"),
                       description="output column of the SQL query")
        so["_ups"] = []
        so["props"] = {"chain": lin.get("chain") or [], "flags": lin.get("flags") or []}
        sq["props"].update(select_expression=lin.get("select_text"), tables=lin.get("tables") or [], clauses=lin.get("context") or [], unresolved=lin.get("unresolved") or [],
                           parse_error=lin.get("error"), column_chain=lin.get("chain") or [])
        if not lin.get("ok"):
            so["unresolved"] = lin.get("error") or "the SQL could not be parsed"
            so["status"] = "unresolved"
        else:
            for pc in lin["columns"]:
                self._phys(sq, so, conn, pc, A.VALUE)
            for ctx in lin["context"]:
                role = {"join": "join", "where": "condition", "group_by": "group", "having": "condition"}.get(ctx["clause"], "condition")
                for pc in ctx["columns"]:
                    self._phys(sq, so, conn, pc, role)
            if lin["unresolved"]:
                so["notes"].extend(lin["unresolved"])
                if not lin["columns"] and lin.get("kind") != "constant":
                    so["unresolved"] = lin["unresolved"][0]
                elif any(c.get("assumed") for c in lin["columns"]) or lin["unresolved"]:
                    so["assumed"] = "; ".join(lin["unresolved"][:2])
                    self.assumptions.append(f"{label} SQL: {so['assumed']}")
            if lin.get("kind") == "constant" and not lin["columns"]:
                so["origin"] = "constant"
            elif not lin["columns"] and not so.get("unresolved"):
                so["origin"] = "generated"
        sref = (sq["id"], so["id"])
        self.order.append(sref) if sref not in self.order else None
        ip = self.port(gn, in_id("in", alias), alias, "in", inport="in")
        self.edge(sref, gn["id"], ip["id"], A.VALUE, "SQL output")
        self._dep(op, ip["id"], A.VALUE)
        op.setdefault("_ups", []).append((A.VALUE, sref))
        if op.get("kind") in (None, "source"):
            op["kind"] = lin.get("kind") if lin.get("kind") not in (None, "unknown") else "direct"
        op["expression"] = lin.get("expression") or op.get("expression")
        op["description"] = f"SQL output column {alias} of the {'source' if kind == 'source' else 'lookup'} override query"
        ref = (gn["id"], op["id"])
        if port is None:
            self.order.append(ref) if ref not in self.order else None
        return ref

    def _phys(self, sq, so, conn, pc, role):
        table = pc["table"]
        tid = f"tbl:{(conn or {}).get('name') or ''}:{table.lower()}"
        tn = self.gnode(tid, "table", table, "table", label="Source table", props={"connection": conn, "table": table})
        tp = self.port(tn, out_id("out", pc["column"]), pc["column"], "out", outport="out", kind="source", origin="source", status="resolved",
                       description=f"physical column {table}.{pc['column']}")
        tp["physical"] = {"connection": (conn or {}).get("name"), "mode": "table", "object": table, "column": pc["column"]}
        if pc.get("assumed"):
            tp["assumed"] = "the table was inferred because the query does not qualify the column"
            tp["status"] = "partial"
        if (tn["id"], tp["id"]) not in self.order:
            self.order.append((tn["id"], tp["id"]))
        ip = self.port(sq, in_id("in", f"{table}.{pc['column']}"), f"{table}.{pc['column']}", "in", inport="in", datatype=None)
        self.edge((tn["id"], tp["id"]), sq["id"], ip["id"], role)
        self._dep(so, ip["id"], role)
        so["_ups"].append((role, (tn["id"], tp["id"])))
