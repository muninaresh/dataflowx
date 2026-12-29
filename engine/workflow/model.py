"""The saved workflow definition and the structure derived from it.

Spec:  {"workflow_version": "1.0",
        "parameters": [{"name", "type", "default"}], "variables": [{"name", "type", "default"}],
        "nodes": [{"id", "type", "name"?, "config": {}}], "edges": [{"from", "port", "to"}], "layout": {id: {"x","y"}}}

Loops and error handlers own a REGION: the steps reachable from a loop's "body" port (or a Catch Error's "out"
port). A region is executed as a unit (one instance per iteration), so loops need no cycles in the graph."""
from .catalog import COMPONENTS, LOOPS, MAX_BRANCHES


class WorkflowError(Exception):
    pass


def ports_of(node):
    """Output port names of a node, from its type and configuration."""
    spec = COMPONENTS.get(node.get("type"))
    if not spec:
        return []
    out, cfg = spec[4], node.get("config") or {}
    if node.get("type") == "wait_for_file" and cfg.get("on_timeout") == "failure_path":
        return ["out", "timeout"]
    if out == "cases":
        return [str(c.get("id")) for c in cfg.get("cases") or [] if isinstance(c, dict) and c.get("id")] + ["default"]
    if out == "branches":
        try:
            n = int(cfg.get("branches", 2))
        except (TypeError, ValueError):
            n = 2
        return [f"b{i}" for i in range(1, max(2, min(n, MAX_BRANCHES)) + 1)]
    return list(out)


class Definition:
    def __init__(self, spec):
        if not isinstance(spec, dict) or not isinstance(spec.get("nodes"), list) or not isinstance(spec.get("edges"), list):
            raise WorkflowError("a workflow needs 'nodes' and 'edges' lists")
        self.spec = spec
        self.nodes, self.duplicates = {}, []
        for n in spec["nodes"]:
            if not isinstance(n, dict) or not isinstance(n.get("id"), str):
                raise WorkflowError("every node needs a text 'id'")
            if n["id"] in self.nodes:
                self.duplicates.append(n["id"])
            self.nodes[n["id"]] = {"id": n["id"], "type": n.get("type"), "name": n.get("name") or n["id"],
                                   "config": n.get("config") if isinstance(n.get("config"), dict) else {}}
        self.edges, self.bad_edges = [], []
        for e in spec["edges"]:
            a, p, b = (e.get("from"), e.get("port") or "out", e.get("to")) if isinstance(e, dict) else (None, None, None)
            if a in self.nodes and b in self.nodes:
                self.edges.append((a, p, b))
            else:
                self.bad_edges.append(e)
        self.out_edges = {i: [] for i in self.nodes}
        self.in_edges = {i: [] for i in self.nodes}
        for e in self.edges:
            self.out_edges[e[0]].append(e)
            self.in_edges[e[2]].append(e)
        self.parameters = [p for p in spec.get("parameters") or [] if isinstance(p, dict)]
        self.variables = [v for v in spec.get("variables") or [] if isinstance(v, dict)]
        self._regions()
        self._jumps()

    def type(self, nid):
        return self.nodes[nid]["type"]

    def config(self, nid):
        return self.nodes[nid]["config"]

    def reach(self, starts, allowed=None, stop=()):
        """Nodes reachable from the given ones (including them) over drawn edges."""
        seen, todo = set(), [s for s in starts]
        while todo:
            n = todo.pop()
            if n in seen or (allowed is not None and n not in allowed):
                continue
            seen.add(n)
            if n in stop:
                continue
            todo.extend(e[2] for e in self.out_edges[n])
        return seen

    def body_port(self, nid):
        return "body" if self.type(nid) in LOOPS else "out" if self.type(nid) == "catch" else None

    def _regions(self):
        owned = {}
        for nid in self.nodes:
            port = self.body_port(nid)
            if port:
                owned[nid] = self.reach([e[2] for e in self.out_edges[nid] if e[1] == port]) - {nid}
        self.owned = owned
        self.region = {}
        self.overlaps = []
        for nid in self.nodes:
            owners = sorted((o for o, members in owned.items() if nid in members), key=lambda o: (len(owned[o]), o))
            self.region[nid] = owners[0] if owners else None
            for inner, outer in zip(owners, owners[1:]):
                if inner not in owned[outer]:
                    self.overlaps.append((nid, inner, outer))

    def members(self, owner):
        """The steps of one region that are executed by following edges (Catch Error nodes are triggered by errors instead)."""
        return [n for n in self.nodes if self.region[n] == owner and self.type(n) != "catch"]

    def entries(self, owner):
        if owner is None:
            return [n for n in self.nodes if self.type(n) == "start"]
        port = self.body_port(owner)
        return [e[2] for e in self.out_edges[owner] if e[1] == port]

    def catch_level(self, cid):
        """The region whose errors a Catch Error node handles: the region of the steps it names, else the main flow."""
        cfg = self.config(cid)
        if cfg.get("scope") == "nodes":
            levels = [self.region[n] for n in cfg.get("nodes") or [] if n in self.nodes]
            if levels:
                return levels[0]
        return None

    def loop_of(self, nid):
        """The loop a Break / Continue placed at nid would act on (None outside loops)."""
        owner, seen = self.region[nid], set()
        while owner is not None and owner not in seen:
            seen.add(owner)
            if self.type(owner) in LOOPS:
                return owner
            owner = self.catch_level(owner)
        return None

    def _jumps(self):
        """A forward Jump behaves like an extra edge to its target; a backward one (target leads to the jump) rewinds."""
        self.jump_edges, self.back_jumps = {}, {}
        for nid, n in self.nodes.items():
            target = n["config"].get("target")
            if n["type"] != "jump" or target not in self.nodes:
                continue
            if nid in self.reach([target]):
                self.back_jumps[nid] = target
            else:
                edge = (nid, "jump", target)
                self.jump_edges[nid] = edge
        self.all_in = {i: list(v) for i, v in self.in_edges.items()}
        self.all_out = {i: list(v) for i, v in self.out_edges.items()}
        for nid, edge in self.jump_edges.items():
            self.all_out[nid].append(edge)
            self.all_in[edge[2]].append(edge)

    def downstream(self, start):
        """start and everything after it, following edges and forward jumps."""
        seen, todo = set(), [start]
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo.extend(e[2] for e in self.all_out[n])
        return seen

    def upstream(self, nid):
        seen, todo = set(), [e[0] for e in self.all_in[nid]]
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo.extend(e[0] for e in self.all_in[n])
        return seen

    def _from_ports(self, pid):
        """For each port of a Parallel step its first steps, and how many ports reach each Merge."""
        starts = {port: [e[2] for e in self.out_edges[pid] if e[1] == port] for port in ports_of(self.nodes[pid])}
        reached = {}
        for first in starts.values():
            seen, todo = set(), list(first)
            while todo:
                n = todo.pop()
                if n not in seen:
                    seen.add(n)
                    todo.extend(e[2] for e in self.all_out[n])
            for n in seen:
                if self.type(n) == "merge":
                    reached[n] = reached.get(n, 0) + 1
        return starts, reached

    def _until(self, first, joins):
        found, todo = set(), list(first)
        while todo:
            n = todo.pop()
            if n not in found and n not in joins:
                found.add(n)
                todo.extend(e[2] for e in self.all_out[n])
        return found

    def parallel_branches(self, pid):
        """{port: steps of that branch}. A branch ends at a Merge that joins it with another branch of this step;
        a Merge of a nested Parallel lies inside one branch only, so the branch continues through it."""
        starts, reached = self._from_ports(pid)
        joins = {n for n, count in reached.items() if count > 1}
        return {port: self._until(first, joins) for port, first in starts.items()}

    def parallel_scope(self, pid):
        """Steps during which other branches of this Parallel step may still be running: everything before the Merge
        that joins them all."""
        starts, reached = self._from_ports(pid)
        joins = {n for n, count in reached.items() if count == len(starts)}
        return self._until([n for first in starts.values() for n in first], joins)
