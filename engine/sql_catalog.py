"""M46: what the Database Explorer shows. Every catalog query is parameterised and runs on a read-only connection."""
from .connectors import mysql as my
from .connectors import postgres as pg

KINDS = {"postgres": ["tables", "views", "materialized_views", "functions", "procedures", "sequences", "indexes", "types"],
         "mysql": ["tables", "views", "procedures", "functions", "triggers", "events", "indexes"]}
LIMIT = 5000


def _rows(kind, cfg, sql, params=()):
    if kind == "postgres":
        return pg._query(cfg, sql, params or None)
    return [tuple(my._s(v) for v in r) for r in my._query(cfg, sql, params or None)]


def databases(kind, cfg):
    if kind == "postgres":
        return [r[0] for r in _rows(kind, cfg, "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn AND has_database_privilege(datname, 'CONNECT') ORDER BY 1")]
    return [r[0] for r in _rows(kind, cfg, "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA ORDER BY 1")]


def schemas(kind, cfg):
    if kind == "mysql":
        return databases(kind, cfg)
    return [r[0] for r in _rows(kind, cfg, "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%%' AND nspname <> 'information_schema' ORDER BY 1")]


_PG_REL = "SELECT c.relname, NULL FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relkind = ANY(%s) ORDER BY 1 LIMIT 5000"
_PG = {
    "functions": "SELECT p.proname, pg_get_function_identity_arguments(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.prokind IN ('f','w','a') ORDER BY 1 LIMIT 5000",
    "procedures": "SELECT p.proname, pg_get_function_identity_arguments(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.prokind = 'p' ORDER BY 1 LIMIT 5000",
    "indexes": "SELECT indexname, tablename FROM pg_indexes WHERE schemaname = %s ORDER BY 1 LIMIT 5000",
    "types": "SELECT t.typname, NULL FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace LEFT JOIN pg_class c ON c.oid = t.typrelid WHERE n.nspname = %s AND (t.typtype IN ('e','d','r') OR (t.typtype = 'c' AND c.relkind = 'c')) ORDER BY 1 LIMIT 5000",
}
_MY = {
    "tables": "SELECT TABLE_NAME, NULL FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE <> 'VIEW' ORDER BY 1 LIMIT 5000",
    "views": "SELECT TABLE_NAME, NULL FROM information_schema.VIEWS WHERE TABLE_SCHEMA = %s ORDER BY 1 LIMIT 5000",
    "procedures": "SELECT ROUTINE_NAME, NULL FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = %s AND ROUTINE_TYPE = 'PROCEDURE' ORDER BY 1 LIMIT 5000",
    "functions": "SELECT ROUTINE_NAME, NULL FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = %s AND ROUTINE_TYPE = 'FUNCTION' ORDER BY 1 LIMIT 5000",
    "triggers": "SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = %s ORDER BY 1 LIMIT 5000",
    "events": "SELECT EVENT_NAME, NULL FROM information_schema.EVENTS WHERE EVENT_SCHEMA = %s ORDER BY 1 LIMIT 5000",
    "indexes": "SELECT DISTINCT INDEX_NAME, TABLE_NAME FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = %s ORDER BY 2, 1 LIMIT 5000",
}


def objects(kind, cfg, schema, group):
    if group not in KINDS[kind]:
        raise ValueError(f"unknown object group {group!r}")
    if kind == "postgres" and group in ("tables", "views", "materialized_views", "sequences"):
        relkinds = {"tables": ["r", "p", "f"], "views": ["v"], "materialized_views": ["m"], "sequences": ["S"]}[group]
        rows = _rows(kind, cfg, _PG_REL, (schema, relkinds))
    else:
        rows = _rows(kind, cfg, (_PG if kind == "postgres" else _MY)[group], (schema,))
    return [{"name": r[0], "extra": r[1]} for r in rows]


def columns(kind, cfg, schema, table):
    if kind == "postgres":
        rows = _rows(kind, cfg, "SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull, pg_get_expr(d.adbin, d.adrelid), "
                     "COALESCE((SELECT true FROM pg_index i WHERE i.indrelid = a.attrelid AND i.indisprimary AND a.attnum = ANY(i.indkey)), false), a.attidentity, a.attgenerated "
                     "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                     "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
                     (schema, table))
        return [{"name": r[0], "type": r[1], "nullable": r[2], "default": r[3], "primary_key": r[4], "identity": r[5] or "", "generated": r[6] or ""} for r in rows]
    rows = _rows(kind, cfg, "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, COLUMN_KEY, EXTRA FROM information_schema.COLUMNS "
                 "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION", (schema, table))
    return [{"name": r[0], "type": r[1], "nullable": r[2] == "YES", "default": r[3], "primary_key": r[4] == "PRI", "identity": "",
             "generated": "s" if "GENERATED" in (r[5] or "").upper() and "DEFAULT_GENERATED" not in (r[5] or "").upper() else ""} for r in rows]


def indexes(kind, cfg, schema, table):
    if kind == "postgres":
        return [{"name": r[0], "definition": r[1]} for r in _rows(kind, cfg, "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s AND tablename = %s ORDER BY 1", (schema, table))]
    rows = _rows(kind, cfg, "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY INDEX_NAME, SEQ_IN_INDEX", (schema, table))
    found = {}
    for name, non_unique, column in rows:
        found.setdefault(name, ["" if int(non_unique) else "UNIQUE ", []])[1].append(column or "(expression)")
    return [{"name": k, "definition": f"{u}({', '.join(c)})"} for k, (u, c) in found.items()]


def definition(kind, cfg, schema, name, group, extra=None):
    """The CREATE statement. PostgreSQL has no SHOW CREATE, so a table is rebuilt from the catalog."""
    if kind == "mysql":
        word = {"tables": "TABLE", "views": "VIEW", "procedures": "PROCEDURE", "functions": "FUNCTION", "triggers": "TRIGGER", "events": "EVENT"}.get(group)
        if not word:
            return ""
        rows = _rows(kind, cfg, f"SHOW CREATE {word} {my.quote_ident(schema)}.{my.quote_ident(name)}")
        if not rows:
            return ""
        col = 1 if word in ("TABLE", "VIEW") else (3 if word == "EVENT" else 2)
        return (rows[0][col] or "") + ";"
    full = f"{pg.quote_ident(schema)}.{pg.quote_ident(name)}"
    if group in ("views", "materialized_views"):
        rows = _rows(kind, cfg, "SELECT pg_get_viewdef(%s::regclass, true)", (full,))
        return f"CREATE {'MATERIALIZED ' if group == 'materialized_views' else ''}VIEW {full} AS\n{rows[0][0]}"
    if group in ("functions", "procedures"):
        rows = _rows(kind, cfg, "SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.proname = %s "
                     "AND pg_get_function_identity_arguments(p.oid) = %s AND p.prokind <> 'a'", (schema, name, extra or ""))
        return rows[0][0].rstrip() + ";" if rows else ""
    if group == "indexes":
        rows = _rows(kind, cfg, "SELECT indexdef FROM pg_indexes WHERE schemaname = %s AND indexname = %s", (schema, name))
        return rows[0][0] + ";" if rows else ""
    if group != "tables":
        return ""
    lines = []
    for c in columns(kind, cfg, schema, name):
        line = f"    {pg.quote_ident(c['name'])} {c['type']}"
        if c["identity"]:
            line += f" GENERATED {'ALWAYS' if c['identity'] == 'a' else 'BY DEFAULT'} AS IDENTITY"
        elif c["generated"]:
            line += f" GENERATED ALWAYS AS ({c['default']}) STORED"
        elif c["default"] is not None:
            line += f" DEFAULT {c['default']}"
        lines.append(line + ("" if c["nullable"] else " NOT NULL"))
    cons = _rows(kind, cfg, "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = %s::regclass AND contype <> 'n' ORDER BY contype DESC, conname", (full,))
    lines += [f"    CONSTRAINT {pg.quote_ident(n)} {d}" for n, d in cons]
    text = f"CREATE TABLE {full} (\n" + ",\n".join(lines) + "\n);"
    own = {n for n, _ in cons}
    text += "".join(f"\n{i['definition']};" for i in indexes(kind, cfg, schema, name) if i["name"] not in own)
    return text


def template(kind, cfg, schema, name, action, group="tables", extra=None):
    """SQL the user reviews and runs; nothing here is executed."""
    q = (pg if kind == "postgres" else my).quote_ident
    full = f"{q(schema)}.{q(name)}"
    if action == "create":
        return definition(kind, cfg, schema, name, group, extra)
    cols = columns(kind, cfg, schema, name)
    names = [q(c["name"]) for c in cols] or ["*"]
    keys = [q(c["name"]) for c in cols if c["primary_key"]]
    where = " AND ".join(f"{k} = NULL /* value */" for k in keys) if keys else "1 = 0 /* put your condition here */"
    if action == "select":
        return f"SELECT {', '.join(names)}\nFROM {full}\nLIMIT 100;"
    writable = [q(c["name"]) for c in cols if not c["generated"] and c["identity"] != "a"]
    if action == "insert":
        return f"INSERT INTO {full} ({', '.join(writable)})\nVALUES ({', '.join('NULL' for _ in writable)});"
    if action == "update":
        sets = ",\n    ".join(f"{c} = {c}" for c in writable if c not in keys)
        return f"UPDATE {full}\nSET {sets}\nWHERE {where};"
    if action == "delete":
        return f"DELETE FROM {full}\nWHERE {where};"
    raise ValueError(f"unknown action {action!r}")


def completions(kind, cfg, schema):
    """{table: [column]} for autocomplete."""
    rows = _rows(kind, cfg, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = %s ORDER BY table_name, ordinal_position LIMIT 8000", (schema,))
    out = {}
    for table, column in rows:
        out.setdefault(table, []).append(column)
    return out
