"""PowerCenter parameter files with scope precedence: session > worklet/workflow > folder > global."""
import re

def for_mapping(files, ir, mapping):
    """Values for one mapping, resolved per (workflow, session). A value that differs between runs is not returned."""
    found, clashes = {}, set()
    for sname, s in ir["sessions"].items():
        if s["mapping"] != mapping:
            continue
        flows = [(n, w) for n, w in ir["workflows"].items() if sname in dict(w["tasks"])] or [(None, None)]
        for wname, w in flows:
            ref = (s.get("paramfile") or (w or {}).get("paramfile") or "").replace("\\", "/").split("/")[-1].lower()
            for fname, text in files:
                if fname.lower() != ref:
                    continue
                folder = (w or {}).get("folder") or s.get("folder") or ""
                for k, v in resolve(parse(text), folder, wname, sname).items():
                    if k.startswith("$$") and found.setdefault(k, v) != v:
                        clashes.add(k)
    return {k: v for k, v in found.items() if k not in clashes}, clashes

def parse(text):
    sections, cur = {}, "global"
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            cur = s[1:-1].strip().lower()
            cur = "global" if cur == "global" else cur
        elif "=" in s and not s.startswith("#"):
            k, v = s.split("=", 1)
            sections.setdefault(cur, {})[k.strip()] = v.strip()
    return sections

def resolve(sections, folder, workflow=None, session=None, worklet=None):
    f = folder.lower()
    wf = f"{f}.wf:{workflow}".lower() if workflow else None
    mid = f"{wf}.wt:{worklet}".lower() if wf and worklet else None
    chain = ["global", f, session and f"{f}.{session}".lower(), session and session.lower(), wf, mid,
             session and wf and f"{mid or wf}.st:{session}".lower(), session and f"{f}.st:{session}".lower()]
    out = {}
    for name in chain:   # later entries win
        if name:
            out.update(sections.get(name, {}))
    return out
