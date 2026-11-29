"""MySQL source and target operators (node types mysql_source and mysql_target).

Source: reads in a READ ONLY transaction through an unbuffered (server-side streaming) cursor, batch by batch.
Target: ONE transaction per run on a transactional engine (InnoDB).
  * truncate_load empties the table with DELETE FROM (TRUNCATE would commit implicitly and could not be undone).
  * upsert is INSERT ... ON DUPLICATE KEY UPDATE; the key columns must match a PRIMARY or UNIQUE index of the table.
  * Row-level problems (duplicate key, NULL in a NOT NULL column, value too long / out of range ...) REJECT the row
    through the normal error framework (error_policy, max_errors, rejects file). Each batch runs under a savepoint:
    if it fails because of a bad row it is rolled back to the savepoint and replayed row by row.
  * Any other database error (connection lost, deadlock, permissions) fails the run and rolls the target back.
"""
from .connectors import mysql as my
from .connectors.registry import get_connection
from .ops import Batch, Op, SpecError
from .pg_ops import STRATEGIES

_SAVEPOINT = "dfx_batch"


class MySqlSource(Op):
    kind = "mysql_source"
    max_inputs = 0
    input_ports = {}
    shape = "source"

    def out_fields(self, in_fields):
        cfg = get_connection(self.ctx, self.id, self.config.get("connection"), "mysql")
        obj, query = self.config.get("object"), self.config.get("query")
        if bool(obj) == bool(query):
            raise self.err("exactly one of config.object or config.query is required")
        try:
            if obj:
                inner = f"SELECT * FROM {my.qualified(obj)}"
            else:
                inner = str(query).strip().rstrip(";").strip()
                if not inner:
                    raise ValueError("config.query is empty")
        except ValueError as exc:
            raise self.err(str(exc))
        # Always wrapped as a sub-select: one statement only, and it must be a SELECT. The newline keeps a
        # trailing "-- comment" in the user's query from swallowing the closing bracket.
        self.sql = f"SELECT * FROM ({inner}\n) AS _dfx_q"
        try:
            names = my.describe(cfg, self.sql + " LIMIT 0")
        except Exception as exc:
            raise self.err(f"cannot read source: {my.short_error(exc, cfg)}")
        if len(set(names)) != len(names):
            raise self.err("the source returns duplicate column names; alias them in the query")
        self.cfg, self.names = cfg, names
        return list(names)

    def read_batches(self, batch_size):
        try:
            conn = my.connect_ro(self.cfg)
        except Exception as exc:
            raise my.fatal(exc, self.cfg) from None
        try:
            cur = my.stream_cursor(conn)
            # No `with` / cursor.close(): closing an unbuffered cursor first drains every unread row, which is
            # wasteful when the run stops early. Closing the connection is enough.
            cur.execute(self.sql)
            while True:
                rows = cur.fetchmany(batch_size)
                if not rows:
                    break
                yield Batch([dict(zip(self.names, (my.normalize(v) for v in r))) for r in rows], [], 0, rows_in=len(rows))
        except Exception as exc:
            raise my.fatal(exc, self.cfg) from None
        finally:
            my.close_quietly(conn)


class MySqlTarget(Op):
    kind = "mysql_target"
    is_target = True

    def out_fields(self, in_fields):
        c = self.config
        cfg = get_connection(self.ctx, self.id, c.get("connection"), "mysql")
        try:
            schema, table = my.parse_object(c.get("object"))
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
            info = my.inspect_target(cfg, schema, table)
        except Exception as exc:
            raise self.err(f"cannot inspect target table: {my.short_error(exc, cfg)}")
        columns = info["columns"]
        if not columns:
            msgs.append(f"table {schema}.{table} not found (or no privileges on it); tables are not created automatically")
        else:
            actual = {col["name"] for col in columns}
            msgs += [f"target column {t!r} does not exist in {schema}.{table}" for t in targets if t not in actual]
            engine = str(info.get("engine") or "").upper()
            if info.get("kind") == "BASE TABLE" and engine and engine not in my.TRANSACTIONAL_ENGINES:
                msgs.append(f"{schema}.{table} uses the {info['engine']} storage engine, which cannot roll back: "
                            "the target needs a transactional engine such as InnoDB")
            missing = [col["name"] for col in columns if col["name"] not in targets and not col["nullable"] and col["default"] is None
                       and "auto_increment" not in col["extra"].lower() and "generated" not in col["extra"].lower()]
            if missing:
                msgs.append(f"target column(s) {missing} are NOT NULL without a default value but nothing is mapped to them")
            if strategy == "upsert" and keys and all(k in targets for k in keys):
                if not any(sorted(cols) == sorted(keys) for cols in info["unique_keys"].values()):
                    msgs.append(f"upsert keys {keys} do not match a PRIMARY KEY or UNIQUE index of {schema}.{table}; "
                                "without one MySQL would insert duplicates instead of updating")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.cfg, self.mapping, self.strategy = cfg, mapping, strategy
        self.fq = f"{my.quote_ident(schema)}.{my.quote_ident(table)}"
        cols = ", ".join(my.quote_ident(t) for t in targets)
        sql = f"INSERT INTO {self.fq} ({cols}) VALUES ({', '.join(['%s'] * len(targets))})"
        if strategy == "upsert":
            sets = [f"{my.quote_ident(t)} = VALUES({my.quote_ident(t)})" for t in targets if t not in keys]
            if not sets:                                   # nothing to update: a no-op assignment keeps the statement valid
                sets = [f"{my.quote_ident(keys[0])} = {my.quote_ident(keys[0])}"]
            sql += " ON DUPLICATE KEY UPDATE " + ", ".join(sets)
        self.insert_sql = sql
        return list(targets)

    def begin(self):
        self.rows_written = 0
        try:
            self.conn = my.connect(self.cfg, strict=True)
        except Exception as exc:
            raise my.fatal(exc, self.cfg) from None
        try:
            if self.strategy == "truncate_load":
                with self.conn.cursor() as cur:
                    cur.execute(f"DELETE FROM {self.fq}")  # transactional: undone if the run fails (TRUNCATE is not)
        except Exception as exc:
            my.close_quietly(self.conn)
            raise my.fatal(exc, self.cfg) from None

    def process(self, rows):
        data = [[row[m["source"]] for m in self.mapping] for row in rows]
        with self.conn.cursor() as cur:
            cur.execute(f"SAVEPOINT {_SAVEPOINT}")
            try:
                cur.executemany(self.insert_sql, data)
            except Exception as exc:
                if not my.is_row_error(exc):
                    raise my.fatal(exc, self.cfg) from None   # fatal: the run fails and the target rolls back
                try:
                    cur.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")   # undo any part of the batch that was applied
                except Exception as exc2:
                    raise my.fatal(exc2, self.cfg) from None
                return self._one_by_one(cur, rows, data)
            cur.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
        self.rows_written += len(rows)
        return Batch([], [], 0, written=len(rows))

    def _one_by_one(self, cur, rows, data):
        rejected, written = [], 0
        for row, params in zip(rows, data):
            try:
                cur.execute(self.insert_sql, params)        # a failed statement undoes only itself (InnoDB)
                written += 1
            except Exception as exc:
                if not my.is_row_error(exc):
                    raise my.fatal(exc, self.cfg) from None
                code = my.error_code(exc)
                rejected.append((row, f"MYSQL_{code}" if code is not None else "MYSQL_VALUE", my.short_error(exc, self.cfg)))
        self.rows_written += written
        return Batch([], rejected, 0, written=written)

    def commit(self):
        try:
            self.conn.commit()
        except Exception as exc:
            raise my.fatal(exc, self.cfg) from None
        finally:
            my.close_quietly(self.conn)

    def rollback(self):
        conn = getattr(self, "conn", None)
        if conn is None:
            return
        try:
            conn.rollback()
        except Exception:
            pass          # the connection is already gone (that is usually why we are rolling back): the server discards the open transaction
        finally:
            my.close_quietly(conn)


MYSQL_OPS = {c.kind: c for c in (MySqlSource, MySqlTarget)}
