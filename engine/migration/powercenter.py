"""Parse PowerCenter XML exports into a source-independent IR. Merges several files; CRYPT/password attributes are never read."""
import xml.etree.ElementTree as ET

KINDS = {"SOURCE": "sources", "TARGET": "targets", "MAPPING": "mappings", "MAPPLET": "mapplets",
         "SESSION": "sessions", "WORKLET": "worklets", "WORKFLOW": "workflows", "TRANSFORMATION": "reusable"}

def _ports(el, tag):
    return [{"name": f.get("NAME"), "type": f.get("DATATYPE"), "porttype": f.get("PORTTYPE", ""),
             "expr": f.get("EXPRESSION"),
             "group": f.get("EXPRESSIONTYPE") == "GROUPBY", "sortkey": f.get("ISSORTKEY") == "YES",
             "desc": f.get("SORTDIRECTION") == "DESCENDING"} for f in el.findall(tag)]

def _attrs(el):
    return {a.get("NAME"): a.get("VALUE") for a in el.findall("TABLEATTRIBUTE")}

def _paramfile(el):
    return next((a.get("VALUE").strip() for a in el.findall("ATTRIBUTE")
                 if a.get("NAME", "").lower() == "parameter filename" and (a.get("VALUE") or "").strip()), "")

def _transform(el):
    return {"name": el.get("NAME"), "type": el.get("TYPE"), "ports": _ports(el, "TRANSFORMFIELD"), "props": _attrs(el)}

def parse_exports(documents):
    ir = {k: {} for k in KINDS.values()}
    ir["warnings"] = []
    ir["shortcuts"] = {}
    for name, text in documents:
        if "<!ENTITY" in text:
            raise ValueError(f"{name}: XML entity declarations are not allowed")
        try:
            root = ET.fromstring(text.encode())
        except ET.ParseError as exc:
            raise ValueError(f"{name}: invalid XML ({exc})")
        if root.tag != "POWERMART":
            raise ValueError(f"{name}: not a PowerCenter export (root is {root.tag})")
        for folder in root.iter("FOLDER"):
            for el in folder:
                if el.tag == "SHORTCUT":
                    ir["shortcuts"][el.get("NAME")] = el.get("REFOBJECTNAME")
                kind = KINDS.get(el.tag)
                if not kind:
                    continue
                key = el.get("NAME")
                obj = {"name": key, "folder": folder.get("NAME"), "file": name}
                if el.tag in ("SOURCE", "TARGET"):
                    tag = "SOURCEFIELD" if el.tag == "SOURCE" else "TARGETFIELD"
                    obj.update(ports=_ports(el, tag), database=el.get("DATABASETYPE"))
                elif el.tag == "TRANSFORMATION":
                    obj.update(_transform(el))
                elif el.tag in ("MAPPING", "MAPPLET"):
                    obj["transforms"] = {t.get("NAME"): _transform(t) for t in el.findall("TRANSFORMATION")}
                    obj["instances"] = {i.get("NAME"): {"ref": i.get("TRANSFORMATION_NAME") or i.get("NAME"), "type": i.get("TRANSFORMATION_TYPE")}
                                        for i in el.findall("INSTANCE")}
                    obj["links"] = [(c.get("FROMINSTANCE"), c.get("FROMFIELD"), c.get("TOINSTANCE"), c.get("TOFIELD"))
                                    for c in el.findall("CONNECTOR")]
                    obj["variables"] = [{"name": v.get("NAME"), "type": v.get("DATATYPE"), "default": v.get("DEFAULTVALUE"),
                                         "isparam": v.get("ISPARAM")} for v in el.findall("MAPPINGVARIABLE")]
                elif el.tag == "SESSION":
                    obj["mapping"] = el.get("MAPPINGNAME")
                    obj["paramfile"] = _paramfile(el)
                    obj["overrides"] = any((a.get("VALUE") or "").strip() and any(w in a.get("NAME", "").lower() for w in ("sql", "table name", "source filter"))
                                           for a in el.iter("ATTRIBUTE")) or el.find(".//SESSIONCOMPONENT") is not None
                else:
                    for s in el.findall("SESSION"):   # non-reusable sessions live inside the workflow
                        ir["sessions"][s.get("NAME")] = {"folder": folder.get("NAME"), "paramfile": _paramfile(s), "name": s.get("NAME"), "mapping": s.get("MAPPINGNAME"),
                            "overrides": any((a.get("VALUE") or "").strip() and "sql" in a.get("NAME", "").lower() for a in s.iter("ATTRIBUTE"))
                                         or s.find(".//SESSIONCOMPONENT") is not None}
                    obj["paramfile"] = _paramfile(el)
                    obj["tasks"] = [(t.get("TASKNAME"), t.get("TASKTYPE")) for t in el.findall("TASKINSTANCE")]
                    obj["links"] = [(l.get("FROMTASK"), l.get("TOTASK"), l.get("CONDITION") or "") for l in el.findall("WORKFLOWLINK")]
                if key in ir[kind]:
                    ir["warnings"].append(f"duplicate {el.tag} {key!r} in {name}: the later definition is used")
                ir[kind][key] = obj
    return ir

def missing_dependencies(ir):
    out = []
    for s in ir["sessions"].values():
        if s["mapping"] not in ir["mappings"]:
            out.append(f"session {s['name']}: mapping {s['mapping']!r} not imported")
    for w in [*ir["workflows"].values(), *ir["worklets"].values()]:
        for task, kind in w["tasks"]:
            pool = {"Session": "sessions", "Worklet": "worklets"}.get(kind)
            if pool and task not in ir[pool]:
                out.append(f"{w['name']}: {kind} {task!r} not imported")
    return out
