"""PostgreSQL source and target operators.

Source: reads in a READ ONLY transaction through a server-side cursor, batch by batch.
Target: ONE transaction per run. truncate_load and upsert are all-or-nothing; any database
error fails the run and rolls the target back (row-level rejects at a database target need
savepoints and are a later milestone).
"""
from .connectors import postgres as pg
from .connectors.registry import get_connection
from .ops import Batch, Op, SpecError

STRATEGIES = ("append", "truncate_load", "upsert")


class PgSource(Op):
    kind = "pg_source"
    max_inputs = 0
    input_ports = {}
    shape = "source"

    def out_fields(self, in_fields):
        cfg = get_connection(self.ctx, self.id, self.config.get("connection"), "postgres")
        obj, query = self.config.get("object"), self.config.get("query")
        if bool(obj) == bool(query):
            raise self.err("exactly one of config.object or config.query is required")
        try:
            if obj:
                inner = f"SELECT * FROM {pg.qualified(obj)}"
            else:
                inner = str(query).strip().rstrip(";").strip()
                if not inner:
                    raise ValueError("config.query is empty")
        except ValueError as exc:
            raise self.err(str(exc))
        # Always wrapped as a sub-select: one statement only, and it must be a SELECT.
        self.sql = f"SELECT * FROM ({inner}) AS _dfx_q"
        try:
            names = pg.describe(cfg, self.sql + " LIMIT 0")
        except Exception as exc:
            raise self.err(f"cannot read source: {pg.short_error(exc)}")
        if len(set(names)) != len(names):
            raise self.err("the source returns duplicate column names; alias them in the query")
        self.cfg, self.names = cfg, names
        return list(names)

    def read_batches(self, batch_size):
        conn = pg.connect_ro(self.cfg)
        try:
            with conn.cursor(name="dfx_source") as cur:
                cur.execute(self.sql)
                while True:
                    rows = cur.fetchmany(batch_size)
                    if not rows:
                        break
                    yield Batch([dict(zip(self.names, (pg.normalize(v) for v in r))) for r in rows], [], 0, rows_in=len(rows))
        finally:
            conn.close()


class PgTarget(Op):
    kind = "pg_target"
    is_target = True

    def out_fields(self, in_fields):
        c = self.config
        cfg = get_connection(self.ctx, self.id, c.get("connection"), "postgres")
        try:
            schema, table = pg.parse_object(c.get("object"))
        except ValueError as exc:
            raise self.err(str(exc))
        strategy = c.get("strategy")
        if strategy not in STRATEGIES:
            raise self.err(f"config.strategy must be one of {STRATEGIES}")
        if strategy == "truncate_load" and c.get("confirm_truncate") is not True:
            raise self.err("truncate_load empties the table first: set config.confirm_truncate to true to confirm")
        mapping = c.get("fields") or [{"target": f, "source": f} for f in in_fields]
        targets = [m.get("target") for m in mapping]
        msgs = [f"mapped source field {m.get('source')!r} does not exist upstream" for m in mapping if m.get("source") not in in_fields]
        if len(set(targets)) != len(targets):
            msgs.append("duplicate target column names")
        keys = c.get("keys") or []
        if strategy == "upsert":
            if not keys:
                msgs.append("upsert needs config.keys (the unique key columns)")
            msgs += [f"key column {k!r} is not among the target columns" for k in keys if k not in targets]
        try:
            actual = {col["name"] for col in pg.get_columns(cfg, schema, table)}
        except Exception as exc:
            raise self.err(f"cannot inspect target table: {pg.short_error(exc)}")
        if not actual:
            msgs.append(f"table {schema}.{table} not found (or no privileges on it); tables are not created automatically")
        else:
            msgs += [f"target column {t!r} does not exist in {schema}.{table}" for t in targets if t not in actual]
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.cfg, self.mapping, self.strategy = cfg, mapping, strategy
        self.fq = f"{pg.quote_ident(schema)}.{pg.quote_ident(table)}"
        cols = ", ".join(pg.quote_ident(t) for t in targets)
        sql = f"INSERT INTO {self.fq} ({cols}) VALUES ({', '.join(['%s'] * len(targets))})"
        if strategy == "upsert":
            sets = [f"{pg.quote_ident(t)} = EXCLUDED.{pg.quote_ident(t)}" for t in targets if t not in keys]
            conflict = ", ".join(pg.quote_ident(k) for k in keys)
            sql += f" ON CONFLICT ({conflict}) " + (f"DO UPDATE SET {', '.join(sets)}" if sets else "DO NOTHING")
        self.insert_sql = sql
        return list(targets)

    def begin(self):
        self.rows_written = 0
        self.conn = pg.connect(self.cfg)
        if self.strategy == "truncate_load":
            with self.conn.cursor() as cur:
                cur.execute(f"TRUNCATE TABLE {self.fq}")  # transactional: undone if the run fails

    def process(self, rows):
        data = [[row[m["source"]] for m in self.mapping] for row in rows]
        with self.conn.cursor() as cur:
            cur.executemany(self.insert_sql, data)
        self.rows_written += len(rows)
        return Batch([], [], 0, written=len(rows))

    def commit(self):
        self.conn.commit()
        self.conn.close()

    def rollback(self):
        conn = getattr(self, "conn", None)
        if conn is None:
            return
        try:
            conn.rollback()
        finally:
            conn.close()


PG_OPS = {c.kind: c for c in (PgSource, PgTarget)}
