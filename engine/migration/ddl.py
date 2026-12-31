"""M51: PostgreSQL tables and synthetic rows for every source, target and lookup table in PowerCenter exports.
Usage: python -m engine.migration.ddl OUT_DIR file.xml [...]"""
import pathlib, re, sys
import xml.etree.ElementTree as ET

def pg_type(t, p, s):
    t = (t or "").lower()
    p, s = int(p or 0), int(s or 0)
    if "char" in t or t in ("string", "nstring", "text", "clob", "long"):
        kind = "char" if t in ("char", "nchar") else "varchar"
        return f"{kind}({p})" if 0 < p <= 10485760 and t not in ("clob", "long", "text") else "text"
    if t in ("smallint", "small integer"): return "smallint"
    if t in ("integer", "int"): return "integer"
    if t == "bigint": return "bigint"
    if t in ("decimal", "numeric", "number(p,s)", "number", "money"): return f"numeric({p},{s})" if 0 < p <= 1000 and 0 <= s <= p else "numeric"
    if t in ("double", "float", "real"): return "double precision"
    if t == "date": return "date"
    if t == "time": return "time"
    if "timestamp" in t or t in ("datetime", "date/time"): return "timestamp"
    if "binary" in t or "blob" in t or "graphic" in t or t == "raw": return "bytea"
    return None

def collect(files):
    tables, issues = {}, []
    def table(schema, name):
        return tables.setdefault(((schema or "public").lower(), name.lower()), {})
    def add(cols, key, typ, f, origin):
        pt = pg_type(typ, f.get("PRECISION"), f.get("SCALE"))
        if not pt:
            issues.append(f"{origin}.{f.get('NAME')}: unknown type {typ!r}, created as text"); pt = "text"
        old = cols.get(key)
        if old and old["type"] != pt:
            issues.append(f"{origin}.{f.get('NAME')}: definitions disagree ({old['type']} / {pt}), kept the first")
        elif not old:
            cols[key] = {"type": pt, "pk": False, "notnull": False}
    lookups = []
    for path in files:
        root = ET.parse(path).getroot()
        for el in root.iter():
            if el.tag in ("SOURCE", "TARGET") and el.get("DATABASETYPE") != "Flat File":
                schema = el.get("OWNERNAME")
                cols = table(schema, el.get("NAME"))
                for f in el.findall(el.tag + "FIELD"):
                    key = f.get("NAME").lower()
                    add(cols, key, f.get("DATATYPE"), f, el.get("NAME"))
                    cols[key]["pk"] |= f.get("KEYTYPE") in ("PRIMARY KEY", "PRIMARY FOREIGN KEY")
                    cols[key]["notnull"] |= f.get("NULLABLE") == "NOTNULL"
            elif el.tag == "TRANSFORMATION" and el.get("TYPE") == "Lookup Procedure":
                lookups.append(el)
    for el in lookups:   # lookup tables that have no source/target definition
        props = {a.get("NAME"): a.get("VALUE") or "" for a in el.findall("TABLEATTRIBUTE")}
        name = props.get("Lookup table name", "").strip()
        if not name or "Flat File" in props.get("Source Type", ""):
            continue
        if not re.fullmatch(r"(\w+\.)?\w+", name):
            issues.append(f"lookup {el.get('NAME')}: table name {name!r} needs a manual decision"); continue
        schema, _, bare = name.rpartition(".")
        hits = [k for k in tables if k[1] == bare.lower() and (not schema or k[0] == schema.lower())]
        if hits:
            continue
        cols = table(schema, bare)
        for f in el.findall("TRANSFORMFIELD"):
            if "LOOKUP" in (f.get("PORTTYPE") or ""):
                add(cols, f.get("NAME").lower(), f.get("DATATYPE"), f, bare)
    return tables, issues

def value(kind, i):
    if kind.startswith(("varchar", "char", "text")):
        m = re.search(r"\((\d+)\)", kind)
        return f"'{str(i)[:int(m.group(1)) if m else None]}'"
    if kind.startswith("numeric("):
        p, s = map(int, re.findall(r"\d+", kind))
        return str(i) if len(str(i)) <= p - s else f"{10 ** -s if s else i % 10:.{s}f}"
    if kind == "date": return f"'2026-01-{i:02d}'"
    if kind == "timestamp": return f"'2026-01-{i:02d} 10:00:00'"
    if kind == "time": return f"'10:{i:02d}:00'"
    if kind == "bytea": return "'\\x00'"
    return str(i)

def q(name):
    return '"' + name.replace('"', '""') + '"'

def main(out, files, rows=5):
    tables, issues = collect(files)
    ddl, data = [f"CREATE SCHEMA IF NOT EXISTS {q(s)};" for s in sorted({k[0] for k in tables})], []
    for (schema, name), cols in sorted(tables.items()):
        if not cols:
            issues.append(f"{schema}.{name}: no columns found, not created"); continue
        lines = [f"  {q(c)} {d['type']}{' NOT NULL' if d['notnull'] or d['pk'] else ''}" for c, d in cols.items()]
        pk = [q(c) for c, d in cols.items() if d["pk"]]
        if pk:
            lines.append(f"  PRIMARY KEY ({', '.join(pk)})")
        full = f"{q(schema)}.{q(name)}"
        ddl.append(f"CREATE TABLE IF NOT EXISTS {full} (\n" + ",\n".join(lines) + "\n);")
        values = ",\n ".join("(" + ", ".join(value(d["type"], i) for d in cols.values()) + ")" for i in range(1, rows + 1))
        data.append(f"INSERT INTO {full} ({', '.join(map(q, cols))}) VALUES\n {values}\nON CONFLICT DO NOTHING;")
    out = pathlib.Path(out); out.mkdir(parents=True, exist_ok=True)
    (out / "01_tables.sql").write_text("\n".join(ddl) + "\n", encoding="utf-8")
    (out / "02_sample_data.sql").write_text("\n".join(data) + "\n", encoding="utf-8")
    (out / "issues.txt").write_text("\n".join(sorted(set(issues))) + "\n", encoding="utf-8")
    return len(data), len(set(issues))

if __name__ == "__main__":
    print(main(sys.argv[1], sys.argv[2:]))
