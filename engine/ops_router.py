"""The Router transformation: sends each row to one or more output groups, like Informatica's Router.

Configuration
    groups : [{name, match, conditions: [{expr}, ...]}, ...]    user-defined groups, in order
    mode   : "all_matches" (default) | "first_match"

Rules
  * The DEFAULT group exists automatically (its output is named "default") and cannot be removed or renamed.
    It receives every row that matches no user group.
  * Each user group has one or more conditions, each an ordinary DataFlowX expression (every function is available).
    match = "all" (default): the row must satisfy every condition (AND);  match = "any": at least one (OR).
    A condition that is NULL (unknown) counts as not satisfied, exactly as in a Filter.
  * mode "all_matches": a row goes to EVERY group whose conditions it satisfies (so it can be in several outputs).
    mode "first_match": a row goes only to the first group (in list order) that it satisfies.
  * A row that satisfies no user group goes to the default group. No row is ever lost, unless the output it is sent to is not
    linked to anything (then it is dropped on purpose; the run result says which outputs were not linked).
  * A row whose condition cannot be calculated (for example a text compared with a number) is rejected (ROUTER_ERROR),
    it goes to no group.
  * Group names are the names of the outputs: letters, digits and underscore, unique (ignoring capitals); "default" and "out" are reserved.
  * Every output carries all the incoming fields unchanged.
"""
import re

from . import expression as ex
from .ops import Batch, Op, SpecError

DEFAULT_GROUP = "default"
RESERVED = (DEFAULT_GROUP, "out")
MODES = ("all_matches", "first_match")
MATCHES = ("all", "any")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def valid_group_names(config):
    """Output names of a router with this configuration: 'default' first, then every user group with a usable, unique name."""
    names, seen = [DEFAULT_GROUP], {DEFAULT_GROUP}
    groups = (config or {}).get("groups")
    for g in groups if isinstance(groups, list) else []:
        name = g.get("name") if isinstance(g, dict) else None
        if isinstance(name, str) and _NAME.match(name) and name.lower() not in seen and name.lower() not in RESERVED:
            names.append(name)
            seen.add(name.lower())
    return names


class RouterOp(Op):
    kind = "router"
    shape = "split"            # several named outputs, driven by the runner's split mechanism
    ports_are_outputs = True   # there is no "out": every group's rows count as this node's rows_out

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.output_ports = tuple(valid_group_names(self.config))   # known before validation, so links can be checked
        self.counts = {p: 0 for p in self.output_ports}
        self.routed = 0

    @property
    def details(self):
        return {"groups": dict(self.counts), "routed_rows": self.routed,
                "unlinked_outputs": [p for p in self.output_ports if p not in self.linked_outputs]}

    # ------------------------------------------------------------------ validation
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        mode = c.get("mode", "all_matches")
        if mode not in MODES:
            msgs.append(f"mode must be one of {MODES}")
        groups = c.get("groups", [])
        if not isinstance(groups, list):
            raise self.err("config.groups must be a list of {name, match, conditions}")
        params, seen, compiled = self.ctx["params"], {}, []
        for i, g in enumerate(groups, start=1):
            if not isinstance(g, dict):
                msgs.append(f"group {i} must be an object")
                continue
            name = g.get("name")
            tag = f"group {name!r}" if name else f"group {i}"
            if not isinstance(name, str) or not _NAME.match(name or ""):
                msgs.append(f"{tag}: the name must be letters, digits and underscore, not starting with a digit")
            elif name.lower() in RESERVED:
                msgs.append(f"{tag}: {name!r} is reserved (the default group is created automatically)")
            elif name.lower() in seen:
                msgs.append(f"{tag}: the name is already used by another group (names are compared ignoring capitals)")
            else:
                seen[name.lower()] = True
            match = g.get("match", "all")
            if match not in MATCHES:
                msgs.append(f"{tag}: match must be 'all' (every condition) or 'any' (at least one)")
            conds = g.get("conditions")
            if not isinstance(conds, list) or not conds:
                msgs.append(f"{tag}: needs at least one condition: click its condition to add one")
                continue
            asts = []
            for j, cond in enumerate(conds, start=1):
                text = cond.get("expr") if isinstance(cond, dict) else None
                where = f"{tag} condition {j}"
                try:
                    ast = ex.parse(text)
                except ex.ExpressionError as exc:
                    msgs.append(f"{where}: {exc}")
                    continue
                msgs += [f"{where} uses unknown field {f!r}" for f in sorted(ex.fields_in(ast) - set(in_fields))]
                msgs += [f"{where} uses undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(params))]
                asts.append(ast)
            compiled.append((name, match, asts))
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.mode, self.compiled = mode, compiled
        self.counts = {p: 0 for p in self.output_ports}
        self.routed = 0
        return list(in_fields)

    # ------------------------------------------------------------------ running
    def _matches(self, row, match, asts):
        params = self.ctx["params"]
        if match == "any":
            return any(ex.evaluate(a, row, params) is True for a in asts)
        return all(ex.evaluate(a, row, params) is True for a in asts)

    def process(self, rows):
        """Every group's rows come back in Batch.ports ({group: rows}, every output present, possibly empty); Batch.rows stays empty."""
        out = {p: [] for p in self.output_ports}
        rejected = []
        for row in rows:
            try:
                hit = []
                for name, match, asts in self.compiled:
                    if self._matches(row, match, asts):
                        hit.append(name)
                        if self.mode == "first_match":
                            break
            except ex.EvalError as exc:
                rejected.append((row, "ROUTER_ERROR", str(exc)))
                continue
            targets = hit or [DEFAULT_GROUP]
            for k, name in enumerate(targets):
                out[name].append(row if k == 0 else dict(row))   # every group gets its own copy of a row that is routed twice
                self.counts[name] += 1
            self.routed += 1
        return Batch([], rejected, 0, ports=out)

    def balanced(self, st):
        return st["rows_in"] == self.routed + st["rejected"] and st["rows_out"] == sum(self.counts.values())


ROUTER_OPS = {RouterOp.kind: RouterOp}
