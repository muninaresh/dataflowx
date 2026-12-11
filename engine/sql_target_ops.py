"""SQL targets with row-level operations: the parts shared by PostgreSQL and MySQL.

A dialect (pg_ops.PgTarget, mysql_ops.MySqlTarget) supplies the connection, the quoting, the upsert statement and the
error classification; everything else (statement building, savepoints, per-row Update/Delete, commit interval) is here,
on top of the connector-independent semantics of target_ops.OperationRuntime.
"""
from .target_ops import OperationRuntime, key_advice
from .txn import TxnTargetMixin

UNIT = "dfx_unit"


class SqlOperations(TxnTargetMixin, OperationRuntime):   # M34: TxnTargetMixin adds process_tc() (Transaction Control)
    # ---- dialect hooks
    def q(self, name):
        raise NotImplementedError

    def upsert_statement(self, fq, cols, marks, keys, update_cols, keep_null):
        raise NotImplementedError

    # ---- statements (parameterised; identifiers are quoted, values are never part of the text)
    def _build_operation_sql(self, cfg, targets):
        q = self.q
        cols, marks = ", ".join(q(t) for t in targets), ", ".join(["%s"] * len(targets))
        sql = {"INSERT": f"INSERT INTO {self.fq} ({cols}) VALUES ({marks})"}
        keep_null = not cfg.update_null_values            # True: an incoming NULL keeps the existing value
        if "UPSERT" in cfg.keys:
            sql["UPSERT"] = self.upsert_statement(self.fq, cols, marks, cfg.keys["UPSERT"], cfg.update_cols["UPSERT"], keep_null)
        if "UPDATE" in cfg.keys:
            sets = [f"{q(c)} = COALESCE(%s, {q(c)})" if keep_null else f"{q(c)} = %s" for c in cfg.update_cols["UPDATE"]]
            sql["UPDATE"] = f"UPDATE {self.fq} SET {', '.join(sets)} WHERE {' AND '.join(f'{q(k)} = %s' for k in cfg.keys['UPDATE'])}"
        if "DELETE" in cfg.keys:
            sql["DELETE"] = f"DELETE FROM {self.fq} WHERE {' AND '.join(f'{q(k)} = %s' for k in cfg.keys['DELETE'])}"
        self.sql = sql

    def _key_warnings(self, opcfg, nullable, unique):
        return key_advice(opcfg, nullable, unique)

    # ---- units of work (savepoints)
    def _unit(self, sql):
        with self.conn.cursor() as cur:
            cur.execute(sql)

    def op_begin_unit(self):
        self._unit(f"SAVEPOINT {UNIT}")

    def op_release_unit(self):
        self._unit(f"RELEASE SAVEPOINT {UNIT}")

    def op_abort_unit(self):
        self._unit(f"ROLLBACK TO SAVEPOINT {UNIT}")
        self._unit(f"RELEASE SAVEPOINT {UNIT}")

    # ---- primitives
    def _row_values(self, row, columns):
        return [row[self.src_of[c]] for c in columns]

    def op_insert(self, rows):
        data = [self._row_values(r, [m["target"] for m in self.mapping]) for r in rows]
        with self.conn.cursor() as cur:
            cur.executemany(self.sql["INSERT"], data)

    def op_upsert(self, rows):
        data = [self._row_values(r, [m["target"] for m in self.mapping]) for r in rows]
        with self.conn.cursor() as cur:
            cur.executemany(self.sql["UPSERT"], data)

    def _one(self, op, row):
        cfg = self.opcfg
        params = (self._row_values(row, cfg.update_cols[op]) if op == "UPDATE" else []) + [row[s] for s in cfg.key_sources[op]]
        with self.conn.cursor() as cur:
            cur.execute(self.sql[op], params)
            return cur.rowcount          # rows MATCHED (MySQL needs the FOUND_ROWS client flag for this: see connectors/mysql.connect)

    def op_update_one(self, row):
        return self._one("UPDATE", row)

    def op_delete_one(self, row):
        return self._one("DELETE", row)

    # ---- commit interval
    def op_chunk_done(self, applied):
        self._uncommitted += applied
        if self.opcfg.commit_interval and self._uncommitted >= self.opcfg.commit_interval:
            self.conn.commit()           # from here on these rows survive a later failure (reported as partially committed)
            self.early_committed_rows += self._uncommitted
            self._uncommitted = 0
            self._count("commits")
