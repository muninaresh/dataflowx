"""Plan -> workflow spec, using the existing components only. Session names are turned into session ids by the caller."""
import copy


def _step(entry):
    if isinstance(entry, dict):
        return str(entry.get("session") or ""), int(entry.get("retries") or 0)
    return str(entry), 0


def compile_workflow(wf, session_id):
    """session_id(name) -> id or None. -> (spec, errors)."""
    errors, nodes, edges = [], [], []

    def run_config(name, retries, extra=None):
        sid = session_id(name)
        if not sid:
            errors.append(f"session {name!r} does not exist and is not part of this plan")
        return {**(extra or {}), "session_id": sid or "", **({"retries": max(0, min(retries, 10))} if retries else {})}

    def add(nid, kind, name, config=None):
        nodes.append({"id": nid, "type": kind, "name": name, "config": config or {}})
        return nid

    def link(a, b, port="out"):
        edges.append({"from": a, "port": port, "to": b})

    if wf.get("nodes"):                       # the general form: any component; the engine's validator judges it
        for n in wf["nodes"]:
            cfg = copy.deepcopy(n.get("config") or {})
            if n.get("type") == "run_session" and "session" in cfg:
                name = cfg.pop("session")
                cfg = run_config(name, int(cfg.pop("retries", 0) or 0), cfg)
            nodes.append({**n, "config": cfg})
        edges = [dict(e) for e in wf.get("edges") or []]
    else:
        stages = [s if isinstance(s, list) else [s] for s in wf.get("stages") or []]
        if not stages or not all(stages):
            errors.append("the workflow needs at least one session")
        tail = add("start", "start", "Start")
        count = 0
        for i, stage in enumerate(stages, 1):
            runs = []
            for entry in stage:
                name, retries = _step(entry)
                count += 1
                runs.append((f"run_{count}", name, retries))
            if len(runs) > 1:
                fork = add(f"parallel_{i}", "parallel", "Parallel Paths", {"branches": len(runs), "failure_policy": "fail_fast"})
                link(tail, fork)
                join = f"merge_{i}"
                for b, (nid, name, retries) in enumerate(runs, 1):
                    add(nid, "run_session", name, run_config(name, retries))
                    link(fork, nid, f"b{b}")
                    link(nid, join)
                tail = add(join, "merge", "Merge", {"policy": "all", "on_failure": "fail", "cancel_remaining": True})
            elif runs:
                nid, name, retries = runs[0]
                add(nid, "run_session", name, run_config(name, retries))
                link(tail, nid)
                tail = nid
        link(tail, add("end", "end", "End"))
    spec = {"workflow_version": "1.0", "description": wf.get("description") or "", "parameters": wf.get("parameters") or [],
            "variables": wf.get("variables") or [], "nodes": nodes, "edges": edges, "layout": _layout(nodes, edges)}
    return spec, errors


def _layout(nodes, edges):
    depth = {n.get("id"): 0 for n in nodes}
    for _ in range(len(nodes)):
        for e in edges:
            if e.get("from") in depth and e.get("to") in depth:
                depth[e["to"]] = min(len(nodes), max(depth[e["to"]], depth[e["from"]] + 1))
    lanes, out = {}, {}
    for n in nodes:
        d = depth[n.get("id")]
        out[n.get("id")] = {"x": 60 + 260 * d, "y": 100 + 130 * lanes.get(d, 0)}
        lanes[d] = lanes.get(d, 0) + 1
    return out
