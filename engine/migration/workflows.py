"""PowerCenter workflow -> DataFlowX orchestration. Only unconditional, linear chains of sessions; all else is reported."""
import re

def _success_only(link):
    source, condition = link[0], link[2].strip()
    return not condition or re.fullmatch(rf"\${re.escape(source)}\.Status\s*=\s*SUCCEEDED", condition, re.I) is not None

def convert_workflow(wf, ir, specs):
    kinds = dict(wf["tasks"])
    starts = [n for n, k in kinds.items() if k == "Start"]
    if len(starts) != 1:
        return None, "no single Start task"
    chain, seen = [starts[0]], {starts[0]}
    while True:
        out = [link for link in wf["links"] if link[0] == chain[-1]]
        if not out:
            break
        if len(out) > 1 or not _success_only(out[0]) or out[0][1] in seen:
            return None, "branches, link conditions or loops are not converted yet"
        chain.append(out[0][1])
        seen.add(out[0][1])
    if len(chain) != len(kinds) or len(chain) < 2:
        return None, "some tasks are not on one linear path"
    sessions = []
    for task in chain[1:]:
        if kinds.get(task) != "Session":
            return None, f"task type {kinds.get(task)} ({task}) is not converted yet"
        session = ir["sessions"].get(task)
        if not session or session["mapping"] not in specs:
            return None, f"session {task}: its mapping is missing or unsupported"
        if session.get("overrides"):
            return None, f"session {task}: has SQL, command or table overrides"
        sessions.append({"task": task, "mapping": session["mapping"]})
    return sessions, None

def workflow_spec(sessions, ids):
    nodes = [{"id": "start", "type": "start", "name": "Start"}]
    nodes += [{"id": f"s{i}", "type": "run_session", "name": s["task"], "config": {"session_id": ids[s["task"]]}}
              for i, s in enumerate(sessions)]
    nodes.append({"id": "end", "type": "end", "name": "End"})
    return {"spec_version": "1.0", "nodes": nodes,
            "edges": [{"from": a["id"], "port": "out", "to": b["id"]} for a, b in zip(nodes, nodes[1:])]}
