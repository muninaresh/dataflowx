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
from .sql_target_ops import SqlOperations
from .target_ops import is_active, parse_operation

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


MYSQL_CAPABILITIES = {"insert": True, "update": True, "upsert": True, "delete": True, "data_driven": True,
                      "bulk_insert": True, "native_upsert": True,      # INSERT ... ON DUPLICATE KEY UPDATE
                      "transactions": True, "batch": True,
                      "row_level_errors": True,                         # through savepoints (InnoDB)
                      "update_null_preservation": True}                 # COALESCE(incoming, existing)


class MySqlTarget(SqlOperations, Op):
    """Without config.operation: the original target. With config.operation the shared row-level handling of
    engine/target_ops.py drives it (see engine/sql_target_ops.py); only the MySQL specifics are here.
    Keys are matched with the column's collation: with a case-insensitive collation 'a' and 'A' are the same key."""
    kind = "mysql_target"
    is_target = True
    capabilities = MYSQL_CAPABILITIES
    opcfg = None
    early_committed_rows = 0

    def out_fields(self, in_fields):
        c = self.config
        cfg = get_connection(self.ctx, self.id, c.get("connection"), "mysql")
        try:
            schema, table = my.parse_object(c.get("object"))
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
            if strategy == "upsert" and keys and all(k in targets for k in keys) and not has_op:
                if not any(sorted(cols) == sorted(keys) for cols in info["unique_keys"].values()):
                    msgs.append(f"upsert keys {keys} do not match a PRIMARY KEY or UNIQUE index of {schema}.{table}; "
                                "without one MySQL would insert duplicates instead of updating")
        opcfg, warnings = None, []
        if has_op:
            try:
                opcfg, warnings = parse_operation(c["operation"], in_fields=in_fields, mapping=mapping, params=self.ctx["params"], caps=self.capabilities)
            except ValueError as exc:
                msgs += list(exc.args[0])
            if opcfg is not None and columns:
                if strategy == "truncate_load" and opcfg.mode != "insert":
                    msgs.append("truncate_load empties the table first, so it only makes sense with the Insert operation")
                if strategy == "truncate_load" and opcfg.commit_interval:
                    msgs.append("operation.commit_interval cannot be combined with truncate_load: the truncate must stay undoable until the run succeeds")
                uniques = list(info["unique_keys"].values())
                if "UPSERT" in opcfg.keys and not any(sorted(u) == sorted(opcfg.keys["UPSERT"]) for u in uniques):
                    msgs.append(f"upsert keys {opcfg.keys['UPSERT']} do not match a PRIMARY KEY or UNIQUE index of {schema}.{table}; "
                                "without one MySQL would insert duplicates instead of updating")
                elif "UPSERT" in opcfg.keys and len(uniques) > 1:
                    warnings.append("the table has several unique indexes: MySQL's upsert matches ANY of them, so a row can be updated through a different "
                                    "unique index than the configured keys")
                warnings += self._key_warnings(opcfg, {col["name"]: col["nullable"] for col in columns}, uniques)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.cfg, self.mapping, self.strategy = cfg, mapping, strategy
        self.src_of = {m["target"]: m["source"] for m in mapping}
        self.fq = f"{my.quote_ident(schema)}.{my.quote_ident(table)}"
        cols = ", ".join(my.quote_ident(t) for t in targets)
        sql = f"INSERT INTO {self.fq} ({cols}) VALUES ({', '.join(['%s'] * len(targets))})"
        if strategy == "upsert":
            sets = [f"{my.quote_ident(t)} = VALUES({my.quote_ident(t)})" for t in targets if t not in keys]
            if not sets:                                   # nothing to update: a no-op assignment keeps the statement valid
                sets = [f"{my.quote_ident(keys[0])} = {my.quote_ident(keys[0])}"]
            sql += " ON DUPLICATE KEY UPDATE " + ", ".join(sets)
        self.insert_sql = sql
        self.opcfg = opcfg
        if opcfg is not None:
            self.plan_warnings = list(warnings)
            self._build_operation_sql(opcfg, targets)
            self.init_operations(opcfg, self.ctx["params"])
        return list(targets)

    def q(self, name):
        return my.quote_ident(name)

    def upsert_statement(self, fq, cols, marks, keys, update_cols, keep_null):
        q = self.q
        keep = (lambda c: f"{q(c)} = COALESCE(VALUES({q(c)}), {q(c)})") if keep_null else (lambda c: f"{q(c)} = VALUES({q(c)})")
        return f"INSERT INTO {fq} ({cols}) VALUES ({marks}) ON DUPLICATE KEY UPDATE {', '.join(keep(c) for c in update_cols)}"

    def begin(self):
        self.rows_written, self._uncommitted, self.early_committed_rows = 0, 0, 0
        if self.opcfg is not None:
            self.init_operations(self.opcfg, self.ctx["params"])
        try:
            self.conn = my.connect(self.cfg, strict=True, found_rows=self.opcfg is not None)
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
        if self.opcfg is not None:
            batch = self.run_operations(rows)
            self.rows_written += batch.written
            return batch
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
            if self.opcfg is not None:
                self._count("commits")
        except Exception as exc:
            raise my.fatal(exc, self.cfg) from None
        finally:
            my.close_quietly(self.conn)

    def op_classify_error(self, exc):
        code = my.error_code(exc)
        message = my.safe_db_message(exc)
        if code == 1205:                      # lock wait timeout: only the statement was rolled back, so repeating the unit is safe
            return "retryable", "DB_EXECUTION_FAILURE", message     # (a deadlock, 1213, rolls back the WHOLE transaction: that is fatal)
        if code == 1062:
            return "row", "DUPLICATE_KEY", message
        if code in (1048, 1263, 1364, 1451, 1452, 3819):
            return "row", "CONSTRAINT_VIOLATION", message
        if my.is_row_error(exc):
            return "row", "DB_EXECUTION_FAILURE", message
        return "fatal", "DB_EXECUTION_FAILURE", message

    def rollback(self):
        conn = getattr(self, "conn", None)
        if conn is None:
            return
        try:
            conn.rollback()
            if self.opcfg is not None:
                self._count("rollbacks")
        except Exception:
            pass          # the connection is already gone (that is usually why we are rolling back): the server discards the open transaction
        finally:
            my.close_quietly(conn)


MYSQL_OPS = {c.kind: c for c in (MySqlSource, MySqlTarget)}
