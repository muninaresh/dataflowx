"""PostgreSQL source and target operators.

Source: reads in a READ ONLY transaction through a server-side cursor, batch by batch.
Target: ONE transaction per run. truncate_load and upsert are all-or-nothing; any database
error fails the run and rolls the target back (row-level rejects at a database target need
savepoints and are a later milestone).
"""
from .connectors import postgres as pg
from .connectors.registry import get_connection
from .ops import Batch, Op, SpecError
from .sql_target_ops import SqlOperations
from .target_ops import is_active, parse_operation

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
        try:                                    # only for the datatype checks: if it cannot be read, the types are simply unknown
            self.types = pg.describe_types(cfg, self.sql + " LIMIT 0")
        except Exception:
            self.types = {}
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


PG_CAPABILITIES = {"insert": True, "update": True, "upsert": True, "delete": True, "data_driven": True,
                   "bulk_insert": True, "native_upsert": True,      # INSERT ... ON CONFLICT
                   "transactions": True, "batch": True,
                   "row_level_errors": True,                         # through savepoints: a bad row is isolated and rejected
                   "update_null_preservation": True}                 # COALESCE(incoming, existing)


class PgTarget(SqlOperations, Op):
    """Without config.operation this is the original target (append / truncate_load / upsert, one transaction per run,
    any database error fails the run). With config.operation the row-level operation handling of engine/target_ops.py
    drives it; only the primitives below are PostgreSQL specific."""
    kind = "pg_target"
    is_target = True
    capabilities = PG_CAPABILITIES
    opcfg = None
    early_committed_rows = 0

    def out_fields(self, in_fields):
        c = self.config
        cfg = get_connection(self.ctx, self.id, c.get("connection"), "postgres")
        try:
            schema, table = pg.parse_object(c.get("object"))
        except ValueError as exc:
            raise self.err(str(exc))
        has_op = is_active(c.get("operation"))
        strategy = c.get("strategy") or ("append" if has_op else None)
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
        if strategy == "upsert" and not has_op:
            if not keys:
                msgs.append("upsert needs config.keys (the unique key columns)")
            msgs += [f"key column {k!r} is not among the target columns" for k in keys if k not in targets]
        if has_op and strategy == "upsert":
            msgs.append("config.strategy 'upsert' cannot be combined with config.operation: choose the operation mode (Upsert, Data Driven ...) instead")
        try:
            cols = pg.get_columns(cfg, schema, table)
            actual = {col["name"] for col in cols}
        except Exception as exc:
            raise self.err(f"cannot inspect target table: {pg.short_error(exc)}")
        if not actual:
            msgs.append(f"table {schema}.{table} not found (or no privileges on it); tables are not created automatically")
        else:
            msgs += [f"target column {t!r} does not exist in {schema}.{table}" for t in targets if t not in actual]
        opcfg, warnings = None, []
        if has_op:
            try:
                opcfg, warnings = parse_operation(c["operation"], in_fields=in_fields, mapping=mapping, params=self.ctx["params"], caps=self.capabilities)
            except ValueError as exc:
                msgs += list(exc.args[0])
            if opcfg is not None:
                if strategy == "truncate_load" and opcfg.mode != "insert":
                    msgs.append("truncate_load empties the table first, so it only makes sense with the Insert operation")
                if strategy == "truncate_load" and opcfg.commit_interval:
                    msgs.append("operation.commit_interval cannot be combined with truncate_load: the truncate must stay undoable until the run succeeds")
                if actual:
                    warnings += self._key_warnings(opcfg, {col['name']: col.get('nullable') for col in cols}, pg.get_unique_column_sets(cfg, schema, table) or None)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.cfg, self.mapping, self.strategy = cfg, mapping, strategy
        self.src_of = {m["target"]: m["source"] for m in mapping}
        self.fq = f"{pg.quote_ident(schema)}.{pg.quote_ident(table)}"
        cols_sql = ", ".join(pg.quote_ident(t) for t in targets)
        sql = f"INSERT INTO {self.fq} ({cols_sql}) VALUES ({', '.join(['%s'] * len(targets))})"
        if strategy == "upsert":
            sets = [f"{pg.quote_ident(t)} = EXCLUDED.{pg.quote_ident(t)}" for t in targets if t not in keys]
            conflict = ", ".join(pg.quote_ident(k) for k in keys)
            sql += f" ON CONFLICT ({conflict}) " + (f"DO UPDATE SET {', '.join(sets)}" if sets else "DO NOTHING")
        self.insert_sql = sql
        self.opcfg = opcfg
        if opcfg is not None:
            self.plan_warnings = list(warnings)
            self._build_operation_sql(opcfg, targets)
            self.init_operations(opcfg, self.ctx["params"])
        return list(targets)

    def q(self, name):
        return pg.quote_ident(name)

    def upsert_statement(self, fq, cols, marks, keys, update_cols, keep_null):
        q = self.q
        keep = (lambda c: f"{q(c)} = COALESCE(EXCLUDED.{q(c)}, _t.{q(c)})") if keep_null else (lambda c: f"{q(c)} = EXCLUDED.{q(c)}")
        return (f"INSERT INTO {fq} AS _t ({cols}) VALUES ({marks}) ON CONFLICT ({', '.join(q(k) for k in keys)}) "
                f"DO UPDATE SET {', '.join(keep(c) for c in update_cols)}")

    # ---- run
    def begin(self):
        self.rows_written, self._uncommitted, self.early_committed_rows = 0, 0, 0
        if self.opcfg is not None:
            self.init_operations(self.opcfg, self.ctx["params"])
        self.conn = pg.connect(self.cfg)
        if self.strategy == "truncate_load":
            with self.conn.cursor() as cur:
                cur.execute(f"TRUNCATE TABLE {self.fq}")  # transactional: undone if the run fails

    def process(self, rows):
        if self.opcfg is None:
            data = [[row[m["source"]] for m in self.mapping] for row in rows]
            with self.conn.cursor() as cur:
                cur.executemany(self.insert_sql, data)
            self.rows_written += len(rows)
            return Batch([], [], 0, written=len(rows))
        batch = self.run_operations(rows)
        self.rows_written += batch.written
        return batch

    def commit(self):
        self.conn.commit()
        self.conn.close()
        if self.opcfg is not None:
            self._count("commits")

    def rollback(self):
        conn = getattr(self, "conn", None)
        if conn is None:
            return
        try:
            conn.rollback()
            if self.opcfg is not None:
                self._count("rollbacks")
        finally:
            conn.close()

    # ---- primitives: see SqlOperations; only the error classification is PostgreSQL specific
    def op_classify_error(self, exc):
        state = str(getattr(exc, "sqlstate", None) or "")
        message = pg.safe_db_message(exc)
        if state in ("40001", "40P01"):      # serialization failure, deadlock: the unit was undone, so repeating it is safe
            return "retryable", "DB_EXECUTION_FAILURE", message
        if state == "23505":
            return "row", "DUPLICATE_KEY", message
        if state.startswith("23"):
            return "row", "CONSTRAINT_VIOLATION", message
        if state.startswith("22"):
            return "row", "DB_EXECUTION_FAILURE", message
        return "fatal", "DB_EXECUTION_FAILURE", message


PG_OPS = {c.kind: c for c in (PgSource, PgTarget)}
