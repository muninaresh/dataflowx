"""M45: what the Builder may know about a project. METADATA ONLY: names, columns and types. Never rows, hosts, users
or passwords. Uses the same connectors and settings the connection screens use."""
import os
import re

from engine.connectors import files as filesconn

from .deps import Ctx, tenant_tx
from .routes_connections import CONNECTORS, _cfg_from_row

DATA_ROOT = os.environ.get("DATAFLOWX_DATA_ROOT", "/data")
MAX_TABLES = 150          # per connection
FEW_TABLES = 25           # a project this small gets every table's columns
SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "mysql", "performance_schema", "sys"}


class Catalog:
    def __init__(self, ctx: Ctx, workspace_id):
        with tenant_tx(ctx) as conn:
            rows = conn.execute("SELECT name, type, config, secret_ref, secret_enc FROM connections "
                                "WHERE organization_id = %s AND workspace_id = %s ORDER BY name", (ctx.org_id, workspace_id)).fetchall()
        self.rows = {r["name"]: r for r in rows}
        self.types = {r["name"]: r["type"] for r in rows}
        self._objects, self._columns, self._cfg = {}, {}, {}

    def _config(self, name):
        if name not in self._cfg:
            self._cfg[name] = _cfg_from_row(self.rows[name])
        return self._cfg[name]

    def objects(self, name):
        """Tables ("schema.table") or files of a connection; None when it cannot be read."""
        if name not in self._objects:
            try:
                cfg = self._config(name)
                if self.types[name] == "file":
                    found = [e["path"] for e in filesconn.list_files(cfg, DATA_ROOT)["entries"] if e["kind"] == "file"]
                else:
                    api, found = CONNECTORS[self.types[name]], []
                    for schema in api.list_schemas(cfg):
                        if str(schema).lower() in SYSTEM_SCHEMAS:
                            continue
                        found += [f"{schema}.{o['name']}" for o in api.list_objects(cfg, schema)]
                        if len(found) >= MAX_TABLES:
                            break
                self._objects[name] = found[:MAX_TABLES]
            except Exception:          # unreachable or not permitted: said so to the model, never the driver's message
                self._objects[name] = None
        return self._objects[name]

    def columns(self, name, obj):
        """[(column, type)] or None."""
        if name not in self.rows or obj not in (self.objects(name) or []):
            return None
        if (name, obj) not in self._columns:
            try:
                cfg = self._config(name)
                if self.types[name] == "file":
                    header = filesconn.preview(cfg, DATA_ROOT, obj, None, 1)[0]
                    self._columns[(name, obj)] = [(c, "text") for c in header]
                else:
                    schema, table = obj.split(".", 1)
                    self._columns[(name, obj)] = [(c["name"], c["data_type"]) for c in CONNECTORS[self.types[name]].get_columns(cfg, schema, table)]
            except Exception:
                return None
        return self._columns[(name, obj)]

    def column_names(self, name, obj):
        cols = self.columns(name, obj)
        return [c for c, _ in cols] if cols else None

    def describe(self, text, wanted):
        """The connection list given to the model. Columns are included for objects the conversation seems to mention
        (word match), for those the model asked for, and for everything when there are only a few objects."""
        words = {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}
        words |= {w[:-1] for w in words if w.endswith("s")}
        out = []
        total = sum(len(self.objects(n) or []) for n in self.rows)
        for name in self.rows:
            objects = self.objects(name)
            entry = {"name": name, "type": self.types[name]}
            if objects is None:
                entry["problem"] = "its tables cannot be read right now"
            else:
                entry["objects"] = objects
                entry["columns"] = {}
                for obj in objects:
                    stem = obj.split(".")[-1].lower().rsplit(".", 1)[0]
                    mentioned = stem in text.lower() or bool(words & set(re.split(r"[_\W]+", stem)))
                    if (name, obj) in wanted or total <= FEW_TABLES or mentioned:
                        cols = self.columns(name, obj)
                        if cols:
                            entry["columns"][obj] = [f"{c}:{t}" for c, t in cols]
                        if len(entry["columns"]) >= 30:
                            break
            out.append(entry)
        return out
