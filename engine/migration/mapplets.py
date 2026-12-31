"""Inline mapplet instances into their mapping, so converters only ever see plain transformations."""

def expand(mapping, ir, seen=()):
    inst, links = dict(mapping["instances"]), list(mapping["links"])
    transforms = dict(mapping["transforms"])
    for name, i in mapping["instances"].items():
        if (i["type"] or "").lower() != "mapplet":
            continue
        ref = i["ref"]
        if ref not in ir["mapplets"]:
            ref = ir.get("shortcuts", {}).get(ref, ref)
        if ref not in ir["mapplets"] or ref in seen:
            raise KeyError(f"mapplet {ref!r} is missing or refers to itself")
        sub = expand(ir["mapplets"][ref], ir, (*seen, ref))
        boundary = {n for n, x in sub["instances"].items() if x["type"] in ("Input Transformation", "Output Transformation")}
        del inst[name]
        for n, x in sub["instances"].items():
            inst[f"{name}/{n}"] = {**x, "ref": f"{ref}/{x['ref']}"}
        transforms.update({f"{ref}/{k}": v for k, v in sub["transforms"].items()})
        inner = [(f"{name}/{a}", x, f"{name}/{c}", y) for a, x, c, y in sub["links"]]
        owner = {}   # external port name -> boundary instance
        for n in boundary:
            t = sub["transforms"].get(sub["instances"][n]["ref"], {"ports": []})
            owner.update({p["name"]: f"{name}/{n}" for p in t["ports"]})
        links = [(owner.get(x, a) if a == name else a, x, owner.get(y, c) if c == name else c, y) for a, x, c, y in links] + inner
        # splice the boundary nodes out
        for n in (f"{name}/{b}" for b in boundary):
            into = {y: (a, x) for a, x, c, y in links if c == n}
            out = [(x, c, y) for a, x, c, y in links if a == n]
            links = [l for l in links if n not in (l[0], l[2])]
            links += [(*into[x], c, y) for x, c, y in out if x in into]
            del inst[n]
    return {**mapping, "instances": inst, "links": links, "transforms": transforms}
