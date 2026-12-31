"""PowerCenter parameter files with scope precedence: session > worklet/workflow > folder > global."""
import re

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
