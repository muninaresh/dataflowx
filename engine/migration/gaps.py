"""M51: list EVERY construct in PowerCenter exports that DataFlowX conversion must handle.
Usage: python -m engine.migration.gaps OUT_DIR file.xml [...]"""
import csv, pathlib, re, sys, collections as C
import xml.etree.ElementTree as ET
from .. import expression as ex

READY = {"Expression", "Filter", "Source Qualifier"}
WORDS = {"AND", "OR", "NOT", "IN", "IS", "SUM", "MIN", "MAX", "FIRST"}  # aggregates are Aggregator functions
PROPS = ("Sql Query", "User Defined Join", "Source Filter", "Lookup Sql Override", "Lookup Source Filter",
         "Pre SQL", "Post SQL")

def expr_gaps(text):
    out = set()
    code = re.sub(r"'[^']*'", "''", text)
    code = re.sub(r"(--|//)[^\n\r]*", "", code)
    if code != re.sub(r"'[^']*'", "''", text): out.add("expression: comments")
    if ":LKP." in code.upper(): out.add("expression: unconnected lookup call (:LKP)")
    if ":SP." in code.upper(): out.add("expression: stored procedure call (:SP)")
    if "$$" in code: out.add("expression: mapping parameter/variable ($$)")
    if "$PM" in code.upper(): out.add("expression: built-in session variable")
    for f in re.findall(r"(?<![.\w])([A-Za-z_]\w*)\s*\(", code):
        if f.upper() not in ex.FUNCTIONS and f.upper() not in WORDS and not f.upper().startswith("LKP_"):
            out.add(f"function missing: {f.upper()}")
    for v in ("SYSDATE", "SYSTIMESTAMP", "SESSSTARTTIME"):
        if re.search(rf"\b{v}\b", code, re.I): out.add(f"built-in variable: {v}")
    return out

def scan(el):
    g = set()
    for e in el.iter():
        tag = e.tag
        if tag == "TRANSFORMATION":
            kind = e.get("TYPE")
            if kind == "Custom Transformation": kind = f"Custom: {e.get('TEMPLATENAME')}"
            if kind not in READY: g.add(f"transformation: {kind}")
            for a in e.findall("TABLEATTRIBUTE"):
                if a.get("NAME") in PROPS and (a.get("VALUE") or "").strip():
                    g.add(f"{kind}: {a.get('NAME')}")
                    if "$$" in a.get("VALUE"): g.add("SQL: mapping parameter ($$)")
        elif tag in ("MAPPINGVARIABLE", "TARGETLOADORDER"):
            if tag == "MAPPINGVARIABLE": g.add("mapping parameter/variable declared")
        elif tag == "SHORTCUT": g.add("shortcut reference")
        elif tag == "TASKINSTANCE" and e.get("TASKTYPE") not in ("Start", "Session"): g.add(f"task: {e.get('TASKTYPE')}")
        elif tag == "WORKFLOWLINK" and (e.get("CONDITION") or "").strip(): g.add("workflow: conditional link")
        elif tag == "SCHEDULEINFO" and e.get("SCHEDULETYPE") != "ONDEMAND": g.add(f"schedule: {e.get('SCHEDULETYPE')}")
        elif tag == "WORKFLOWVARIABLE" and e.get("USERDEFINED") == "YES": g.add("workflow: user variable")
        elif tag == "SESSIONCOMPONENT": g.add(f"session component: {e.get('TYPE')}")
        elif tag == "ATTRIBUTE":
            n, v = e.get("NAME") or "", (e.get("VALUE") or "").strip()
            if v and v != "NO" and re.search(r"sql|filter|truncate|parameter file|commit interval|recovery|table name|source file|output file", n, re.I):
                g.add(f"session setting: {n}")
        elif tag == "VALUEPAIR": g.add("command task: shell command")
        for key in ("EXPRESSION", "VALUE"):
            if key == "EXPRESSION" or e.get("NAME") in ("Filter Condition", "Update Strategy Expression"):
                if e.get(key): g |= expr_gaps(e.get(key))
        if tag == "GROUP" and e.get("EXPRESSION"): g.add("Router: group conditions")
    return g

def main(out, files):
    objects = {}
    for f in files:
        for folder in ET.parse(f).getroot().iter("FOLDER"):
            for el in folder:
                if el.tag in ("MAPPING", "MAPPLET", "SESSION", "WORKLET", "WORKFLOW", "TRANSFORMATION", "TASK", "SHORTCUT", "CONFIG", "SCHEDULER"):
                    key = (folder.get("NAME"), el.tag, el.get("NAME"))
                    row = objects.setdefault(key, {"gaps": set(), "files": set(), "versions": set()})
                    row["gaps"] |= scan(el)   # union across copies, so no variant is lost
                    row["files"].add(pathlib.Path(f).name)
                    row["versions"].add(ET.canonicalize(ET.tostring(el, encoding="unicode"), strip_text=True))
    out = pathlib.Path(out); out.mkdir(parents=True, exist_ok=True)
    with open(out / "objects.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["folder", "type", "name", "differing_copies", "files", "gaps"])
        for k, r in sorted(objects.items()):
            w.writerow([*k, len(r["versions"]), "; ".join(sorted(r["files"])), "; ".join(sorted(r["gaps"]))])
    total = C.Counter(g for r in objects.values() for g in r["gaps"])
    with open(out / "scenarios.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["scenario", "objects_affected", "example"])
        for g, n in total.most_common():
            w.writerow([g, n, next("/".join(k) for k, r in sorted(objects.items()) if g in r["gaps"])])
    return objects, total

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
