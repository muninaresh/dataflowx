"""Data Driven target operations.

Three layers:
  * pure semantics of engine/target_ops.py (expression analysis, configuration, classification, duplicates, ordering)
  * the orchestrator with a small in-memory connector (also covers the non-native upsert fallback)
  * PostgreSQL target end to end against SimDb: a SIMULATED database (savepoints, rowcounts, SQLSTATE errors,
    transaction snapshots). It checks the generated SQL and the run behaviour; it is NOT a real server.
"""
import copy, csv, json, re, tempfile, types, unittest
from pathlib import Path
from unittest import mock

from engine import target_ops as to
from engine.connectors import mysql as my
from engine.connectors import postgres as pg
from engine.runner import run_spec

CFG = {"type": "postgres", "host": "h", "port": 5432, "database": "d", "user": "u", "password": "x", "sslmode": "prefer"}
COLS = ("customer_id", "customer_name", "tier")
CAPS = {**to.NO_CAPABILITIES, "insert": True, "update": True, "upsert": True, "delete": True, "data_driven": True,
        "native_upsert": True, "transactions": True, "row_level_errors": True, "update_null_preservation": True}
MAPPING = [{"target": "customer_id", "source": "id"}, {"target": "customer_name", "source": "name"}, {"target": "tier", "source": "tier"}]
IN_FIELDS = ["id", "name", "tier", "action"]


def parse(raw, caps=CAPS, mapping=MAPPING, in_fields=IN_FIELDS):
    return to.parse_operation(raw, in_fields=in_fields, mapping=mapping, params={}, caps=caps)


def errors_of(raw, **kw):
    with unittest.TestCase().assertRaises(ValueError) as cm:
        parse(raw, **kw)
    return cm.exception.args[0]


class ExpressionTests(unittest.TestCase):
    def analyze(self, text, fields=IN_FIELDS):
        return to.analyze_expression(text, fields, {})

    def test_every_constant_binds_to_its_operation(self):
        for name, value in to.OP_CONSTANTS.items():
            ast, found, dynamic, errors = self.analyze(name)
            self.assertEqual((found, dynamic, errors), ({value}, False, []), name)

    def test_example_from_the_requirements(self):
        ast, found, dynamic, errors = self.analyze("IIF(ISNULL(id), DF_REJECT, IIF(action = 'NEW', DF_INSERT, IIF(action = 'CHANGED', DF_UPDATE, DF_REJECT)))")
        self.assertEqual(errors, [])
        self.assertEqual(found, {"REJECT", "INSERT", "UPDATE"})
        self.assertFalse(dynamic)

    def test_literal_null_number_or_text_is_rejected_at_validation(self):
        for text in ("IIF(id = 1, DF_INSERT, NULL)", "IIF(id = 1, DF_INSERT, 5)", "IIF(id = 1, DF_INSERT, 'MERGE')", "'insert'"):
            self.assertTrue(self.analyze(text)[3], text)

    def test_unknown_field_and_lower_case_constant_hint(self):
        errors = self.analyze("IIF(nope = 1, DF_INSERT, df_update)")[3]
        self.assertTrue(any("nope" in e for e in errors))
        self.assertTrue(any("upper case" in e for e in errors))

    def test_syntax_error_and_undeclared_parameter(self):
        self.assertIn("operation expression:", self.analyze("IIF(id =")[3][0])
        self.assertTrue(any("$p" in e for e in self.analyze("IIF(id = $p, DF_INSERT, DF_REJECT)")[3]))

    def test_data_dependent_result_is_allowed_but_flagged_dynamic(self):
        ast, found, dynamic, errors = self.analyze("action")
        self.assertEqual((errors, dynamic), ([], True))

    def test_coalesce_and_nullif_leaves_are_followed(self):
        self.assertEqual(self.analyze("COALESCE(NULLIF(action, 'x'), DF_DELETE)")[2], True)
        self.assertTrue(self.analyze("COALESCE(DF_DELETE, NULL)")[3])


class ConfigTests(unittest.TestCase):
    def test_modes_need_their_keys(self):
        for mode in ("update", "upsert", "delete"):
            self.assertTrue(any("needs key columns" in e for e in errors_of({"mode": mode})), mode)
        cfg, _ = parse({"mode": "insert"})
        self.assertEqual(cfg.keys, {})

    def test_composite_shared_and_specific_keys(self):
        cfg, _ = parse({"mode": "data_driven", "expression": "IIF(action='U', DF_UPDATE, DF_DELETE)", "keys": ["customer_id", "tier"], "delete_keys": ["customer_id"]})
        self.assertEqual(cfg.keys, {"UPDATE": ["customer_id", "tier"], "DELETE": ["customer_id"]})
        self.assertEqual(cfg.key_sources["UPDATE"], ["id", "tier"])
        self.assertEqual(cfg.update_cols["UPDATE"], ["customer_name"])    # keys are excluded by default

    def test_data_driven_requires_keys_only_for_operations_it_can_return(self):
        parse({"mode": "data_driven", "expression": "IIF(action='N', DF_INSERT, DF_REJECT)"})   # no keys needed
        self.assertTrue(any("Update needs key" in e for e in errors_of({"mode": "data_driven", "expression": "IIF(action='N', DF_INSERT, DF_UPDATE)"})))
        # a data dependent expression can produce anything, so every keyed operation needs keys
        self.assertEqual(sum("needs key columns" in e for e in errors_of({"mode": "data_driven", "expression": "action"})), 3)

    def test_bad_key_column_and_duplicate_key(self):
        self.assertTrue(any("'zzz'" in e for e in errors_of({"mode": "update", "keys": ["zzz"]})))
        self.assertTrue(any("more than once" in e for e in errors_of({"mode": "update", "keys": ["customer_id", "customer_id"]})))

    def test_update_columns_rules(self):
        self.assertTrue(any("cannot update key" in e for e in errors_of({"mode": "update", "keys": ["customer_id"], "update_columns": ["customer_id"]})))
        self.assertTrue(any("not among the mapped" in e for e in errors_of({"mode": "update", "keys": ["customer_id"], "update_columns": ["ghost"]})))
        only_keys = [{"target": "customer_id", "source": "id"}]
        self.assertTrue(any("no column to update" in e for e in errors_of({"mode": "upsert", "keys": ["customer_id"]}, mapping=only_keys)))
        cfg, _ = parse({"mode": "update", "keys": ["customer_id"], "update_columns": ["tier"]})
        self.assertEqual(cfg.update_cols["UPDATE"], ["tier"])

    def test_defaults_are_the_safe_ones(self):
        cfg, _ = parse({"mode": "update", "keys": ["customer_id"]})
        self.assertEqual((cfg.update_null_values, cfg.unmatched_update, cfg.invalid_operation, cfg.duplicate_key, cfg.ordering),
                         (False, "reject", "reject", "reject", "auto"))

    def test_invalid_settings(self):
        for bad in ({"mode": "merge"}, {"mode": "insert", "unmatched_update": "skip"}, {"mode": "insert", "batch_size": 0},
                    {"mode": "insert", "max_retries": 9}, {"mode": "insert", "update_null_values": "yes"}, {"mode": "insert", "typo": 1}):
            with self.assertRaises(ValueError, msg=bad):
                parse(bad)

    def test_reserved_names(self):
        mp = MAPPING + [{"target": "x", "source": "_df_operation"}]
        self.assertTrue(any("reserved" in e for e in errors_of({"mode": "insert"}, mapping=mp, in_fields=IN_FIELDS + ["_df_operation"])))
        self.assertTrue(any("operation constant" in e for e in errors_of({"mode": "data_driven", "expression": "DF_INSERT"}, in_fields=IN_FIELDS + ["DF_INSERT"])))

    def test_capabilities_are_checked(self):
        no_dd = {**CAPS, "data_driven": False}
        self.assertTrue(any("cannot do Data Driven" in e for e in errors_of({"mode": "data_driven", "expression": "DF_INSERT"}, caps=no_dd)))
        no_null = {**CAPS, "update_null_preservation": False}
        self.assertTrue(any("keep existing values" in e for e in errors_of({"mode": "update", "keys": ["customer_id"]}, caps=no_null)))
        parse({"mode": "update", "keys": ["customer_id"], "update_null_values": True}, caps=no_null)   # explicit overwrite is fine

    def test_non_native_upsert_is_labelled_not_atomic(self):
        _, warnings = parse({"mode": "upsert", "keys": ["customer_id"]}, caps={**CAPS, "native_upsert": False})
        self.assertTrue(any("NOT atomic" in w for w in warnings))
        self.assertEqual(parse({"mode": "upsert", "keys": ["customer_id"]})[1], [])

    def test_file_targets_only_insert(self):
        self.assertEqual(to.validate_file_target(None, "csv_target"), [])
        self.assertEqual(to.validate_file_target({"mode": "insert"}, "csv_target"), [])
        for mode in ("update", "upsert", "delete", "data_driven"):
            self.assertTrue(to.validate_file_target({"mode": mode}, "csv_target"), mode)


def cfg_for(**raw):
    raw.setdefault("mode", "data_driven")
    raw.setdefault("expression", "action")
    raw.setdefault("keys", ["customer_id"])
    return parse(raw)[0]


def row(i, action="", name="n", tier="t"):
    return {"id": i, "name": name, "tier": tier, "action": action}


class PrepareTests(unittest.TestCase):
    def prep(self, rows, **raw):
        return to.prepare_batch(rows, cfg_for(**raw), {})

    def test_each_operation_is_routed(self):
        p = self.prep([row(1, "INSERT"), row(2, "UPDATE"), row(3, "UPSERT"), row(4, "DELETE"), row(5, "REJECT")])
        self.assertEqual({op for op, _ in p.segments}, {"INSERT", "UPDATE", "UPSERT", "DELETE"})
        self.assertEqual([r[1] for r in p.rejects], ["OPERATION_REJECT"])
        self.assertTrue(p.rejects[0][3]["deliberate"])

    def test_null_and_invalid_operations_are_rejected_never_inserted(self):
        p = self.prep([row(1, None), row(2, "MERGE"), row(3, "insert"), row(4, 7)])
        self.assertEqual(p.segments, [])
        self.assertEqual([r[1] for r in p.rejects], ["INVALID_OPERATION"] * 4)
        self.assertEqual(p.counts["invalid_operation"], 4)
        self.assertIn("NULL", p.rejects[0][2])

    def test_invalid_operation_can_fail_the_mapping(self):
        with self.assertRaises(to.OperationFailure):
            self.prep([row(1, "MERGE")], invalid_operation="fail")

    def test_expression_failure_is_a_row_error(self):
        p = self.prep([{"id": 1, "name": "a", "tier": "b", "action": "x"}], expression="IIF(id / 0 = 1, DF_INSERT, DF_REJECT)")
        self.assertEqual(p.rejects[0][1], "EXPRESSION_ERROR")
        self.assertEqual(p.counts["expression_failures"], 1)
        with self.assertRaises(to.OperationFailure):
            self.prep([row(1)], expression="IIF(id / 0 = 1, DF_INSERT, DF_REJECT)", invalid_operation="fail")

    def test_missing_and_null_keys(self):
        p = self.prep([row(None, "UPDATE"), {"name": "a", "tier": "b", "action": "DELETE"}, row(None, "INSERT")])
        self.assertEqual([r[1] for r in p.rejects], ["NULL_KEY", "MISSING_KEY"])
        self.assertEqual([op for op, _ in p.segments], ["INSERT"])        # Insert needs no key

    def test_composite_key_null_in_any_part(self):
        p = self.prep([row(1, "UPDATE", tier=None)], keys=["customer_id", "tier"])
        self.assertEqual(p.rejects[0][1], "NULL_KEY")

    def test_messages_never_contain_key_values(self):
        p = self.prep([row(424242, "UPDATE"), row(424242, "UPDATE")])
        self.assertEqual(len(p.rejects), 2)
        self.assertTrue(all("424242" not in r[2] for r in p.rejects))

    def test_duplicates_reject_all_occurrences_by_default(self):
        p = self.prep([row(1, "UPDATE"), row(2, "UPDATE"), row(1, "UPDATE")])
        self.assertEqual([r[1] for r in p.rejects], ["DUPLICATE_KEY"] * 2)
        self.assertEqual([r["id"] for r in p.segments[0][1]], [2])
        self.assertEqual(p.counts["duplicate_key"], 2)

    def test_first_and_last_wins_are_deterministic(self):
        rows = [row(1, "UPDATE", name="a"), row(1, "UPDATE", name="b"), row(1, "UPDATE", name="c")]
        first = self.prep(rows, duplicate_key="first_wins")
        last = self.prep(rows, duplicate_key="last_wins")
        self.assertEqual([r["name"] for r in first.segments[0][1]], ["a"])
        self.assertEqual([r["name"] for r in last.segments[0][1]], ["c"])
        self.assertEqual((first.ignored, last.ignored, first.rejects), (2, 2, []))
        self.assertEqual(self.prep(rows, duplicate_key="last_wins").segments, last.segments)

    def test_connector_policy_leaves_duplicates_alone(self):
        p = self.prep([row(1, "UPDATE"), row(1, "UPDATE")], duplicate_key="connector")
        self.assertEqual(len(p.segments[0][1]), 2)

    def test_duplicate_inserts_are_not_judged_here(self):
        p = self.prep([row(1, "INSERT"), row(1, "INSERT")])
        self.assertEqual((len(p.segments[0][1]), p.rejects), (2, []))

    def test_independent_operations_are_grouped(self):
        p = self.prep([row(1, "UPDATE"), row(2, "INSERT"), row(3, "UPDATE"), row(4, "DELETE")])
        self.assertEqual([(op, len(r)) for op, r in p.segments], [("INSERT", 1), ("UPDATE", 2), ("DELETE", 1)])

    def test_same_key_with_two_operations_keeps_arrival_order(self):
        p = self.prep([row(1, "INSERT"), row(2, "UPDATE"), row(1, "DELETE")])
        self.assertEqual([op for op, _ in p.segments], ["INSERT", "UPDATE", "DELETE"])
        p = self.prep([row(1, "DELETE"), row(1, "INSERT")])
        self.assertEqual([op for op, _ in p.segments], ["DELETE", "INSERT"])      # never reordered into INSERT, DELETE

    def test_arrival_ordering_can_be_forced(self):
        p = self.prep([row(1, "UPDATE"), row(2, "INSERT"), row(3, "UPDATE")], ordering="arrival")
        self.assertEqual([op for op, _ in p.segments], ["UPDATE", "INSERT", "UPDATE"])

    def test_fixed_modes_ignore_the_expression_and_the_action_field(self):
        p = to.prepare_batch([row(1, "DELETE")], parse({"mode": "update", "keys": ["customer_id"]})[0], {})
        self.assertEqual([op for op, _ in p.segments], ["UPDATE"])

    def test_operation_never_enters_the_row(self):
        rows = [row(1, "UPDATE")]
        p = self.prep(rows)
        self.assertEqual(set(p.segments[0][1][0]), set(IN_FIELDS))
        self.assertFalse(any(k.startswith("_df") for k in p.segments[0][1][0]))


# ----------------------------------------------------------------------------- orchestrator with an in-memory connector
class DbError(Exception):
    def __init__(self, msg, sqlstate=None):
        super().__init__(msg)
        self.sqlstate = sqlstate
        self.diag = types.SimpleNamespace(message_primary=msg, constraint_name=None)


class Mem(to.OperationRuntime):
    """A dict-backed connector. native=False exercises the update-then-insert fallback."""
    def __init__(self, cfg, table=None, native=True, caps=None):
        self.capabilities = {**CAPS, "native_upsert": native, **(caps or {})}
        self.table, self.units, self.hook = dict(table or {}), [], None
        self._sleep = lambda s: None
        self.init_operations(cfg, {})

    def op_begin_unit(self): self.units.append(copy.deepcopy(self.table))
    def op_release_unit(self): self.units.pop()
    def op_abort_unit(self): self.table = self.units.pop()
    def _hook(self, what, row):
        if self.hook:
            self.hook(what, row)
    def op_insert(self, rows):
        for r in rows:
            self._hook("insert", r)
            if r["id"] in self.table:
                raise DbError("duplicate key", "23505")
            self.table[r["id"]] = r["name"]
    def op_upsert(self, rows):
        for r in rows:
            self._hook("upsert", r)
            self.table[r["id"]] = r["name"]
    def op_update_one(self, r):
        self._hook("update", r)
        if r["id"] not in self.table:
            return 0
        self.table[r["id"]] = r["name"]
        return 1
    def op_delete_one(self, r):
        self._hook("delete", r)
        return 1 if self.table.pop(r["id"], None) is not None else 0
    def op_classify_error(self, exc):
        s = getattr(exc, "sqlstate", None)
        if s == "23505": return "row", "DUPLICATE_KEY", str(exc)
        if s == "23514": return "row", "CONSTRAINT_VIOLATION", str(exc)
        if s == "40001": return "retryable", "DB_EXECUTION_FAILURE", str(exc)
        return "fatal", "DB_EXECUTION_FAILURE", str(exc)


class RuntimeTests(unittest.TestCase):
    def go(self, rows, table=None, native=True, caps=None, hook=None, **raw):
        t = Mem(cfg_for(**raw), table, native, caps)
        t.hook = hook
        return t, t.run_operations(rows)

    def test_update_unmatched_policies(self):
        rows = [row(1, "UPDATE", name="new"), row(2, "UPDATE", name="ghost")]
        t, b = self.go(rows, {1: "old"})
        self.assertEqual((b.written, [r[1] for r in b.rejected], b.filtered), (1, ["UPDATE_NOT_FOUND"], 0))
        self.assertEqual(t.table, {1: "new"})
        for policy in ("ignore_warn", "count"):
            t, b = self.go(rows, {1: "old"}, unmatched_update=policy)
            self.assertEqual((b.written, b.rejected, b.filtered, t.details["unmatched_update"]), (1, [], 1, 1), policy)
        self.assertTrue(t.warnings == [] )   # 'count' says nothing
        t, _ = self.go(rows, {1: "old"}, unmatched_update="ignore_warn")
        self.assertEqual(len(t.warnings), 1)

    def test_delete_unmatched_and_matching_only(self):
        t, b = self.go([row(1, "DELETE"), row(9, "DELETE")], {1: "a", 2: "b"})
        self.assertEqual((t.table, b.written, [r[1] for r in b.rejected]), ({2: "b"}, 1, ["DELETE_NOT_FOUND"]))
        self.assertEqual(t.details["unmatched_delete"], 1)

    def test_insert_duplicate_is_isolated_and_other_rows_still_load(self):
        t, b = self.go([row(1, "INSERT", name="x"), row(2, "INSERT", name="dup"), row(3, "INSERT", name="y")], {2: "existing"})
        self.assertEqual(sorted(t.table), [1, 2, 3])
        self.assertEqual(t.table[2], "existing")
        self.assertEqual((b.written, [r[1] for r in b.rejected]), (2, ["DUPLICATE_KEY"]))
        self.assertEqual(b.rejected[0][0]["id"], 2)

    def test_constraint_violation_row_is_rejected_batch_survives(self):
        def hook(what, r):
            if r["name"] == "bad":
                raise DbError("check violated", "23514")
        t, b = self.go([row(1, "INSERT", name="ok"), row(2, "INSERT", name="bad")], hook=hook)
        self.assertEqual((sorted(t.table), [r[1] for r in b.rejected]), ([1], ["CONSTRAINT_VIOLATION"]))

    def test_retryable_error_repeats_the_unit_without_double_applying(self):
        calls = []
        def hook(what, r):
            calls.append(r["id"])
            if len(calls) == 2:
                raise DbError("serialization", "40001")
        t, b = self.go([row(1, "INSERT"), row(2, "INSERT")], hook=hook)
        self.assertEqual((sorted(t.table), b.written, t.details["retries"]), ([1, 2], 2, 1))

    def test_retries_are_bounded(self):
        def hook(what, r):
            raise DbError("serialization", "40001")
        with self.assertRaises(to.OperationFailure):
            self.go([row(1, "INSERT")], hook=hook, max_retries=2)
        t = Mem(cfg_for(max_retries=2)); t.hook = hook
        with self.assertRaises(to.OperationFailure):
            t.run_operations([row(1, "INSERT")])
        self.assertEqual(t.details["retries"], 2)
        self.assertEqual(t.details["target_failures"], 1)

    def test_fatal_error_stops_and_leaves_nothing_from_the_unit(self):
        def hook(what, r):
            if r["id"] == 2:
                raise DbError("connection lost", "08006")
        t = Mem(cfg_for()); t.hook = hook
        with self.assertRaises(to.OperationFailure):
            t.run_operations([row(1, "INSERT"), row(2, "INSERT")])
        self.assertEqual(t.table, {})

    def test_connector_without_row_level_errors_fails_the_batch(self):
        t = Mem(cfg_for(), {1: "a"}, caps={"row_level_errors": False})
        with self.assertRaises(to.OperationFailure):
            t.run_operations([row(2, "INSERT"), row(1, "INSERT")])

    def test_fallback_upsert_updates_then_inserts(self):
        t, b = self.go([row(1, "UPSERT", name="u"), row(2, "UPSERT", name="i")], {1: "old"}, native=False)
        self.assertEqual((t.table, b.written), ({1: "u", 2: "i"}, 2))

    def test_fallback_upsert_survives_a_concurrent_insert(self):
        t = Mem(cfg_for(), {}, native=False)
        other, real_update = {}, t.op_update_one
        def racing_insert(rows):          # another run commits the key between our update and our insert (outside our unit of work)
            other[rows[0]["id"]] = "other"
            raise DbError("duplicate key", "23505")
        def update(r):
            if r["id"] in other:
                t.table[r["id"]] = r["name"]; return 1
            return real_update(r)
        t.op_insert, t.op_update_one = racing_insert, update
        b = t.run_operations([row(1, "UPSERT", name="mine")])
        self.assertEqual((t.table, b.written, b.rejected), ({1: "mine"}, 1, []))

    def test_never_changes_upsert_into_insert_only(self):
        t, b = self.go([row(1, "UPSERT", name="changed")], {1: "old"})
        self.assertEqual(t.table[1], "changed")

    def test_batch_size_splits_segments_and_counts_every_operation(self):
        t, b = self.go([row(i, "INSERT") for i in range(1, 8)], batch_size=3)
        self.assertEqual((b.written, t.details["inserted"]), (7, 7))
        self.assertIn("ms_insert", t.details)

    def test_every_row_is_accounted_for(self):
        rows = [row(1, "INSERT"), row(2, "UPDATE"), row(3, "DELETE"), row(4, "REJECT"), row(5, "MERGE"), row(None, "UPDATE"), row(7, "UPDATE"), row(7, "UPDATE")]
        t, b = self.go(rows, {1: "x", 2: "y"}, unmatched_update="count")
        self.assertEqual(len(rows), b.written + b.filtered + len(b.rejected))


# ----------------------------------------------------------------------------- PostgreSQL target against a simulated database
class SimDb:
    """A simulated table keyed by customer_id. Connections work on a snapshot that commit() publishes."""
    def __init__(self, rows=None):
        self.table = {k: list(v) for k, v in (rows or {}).items()}
        self.connections, self.hook = [], None


class MyErr(Exception):
    """Looks like a PyMySQL error: args = (errno, message)."""
    def __init__(self, errno, msg):
        super().__init__(errno, msg)


SQLSTATE_TO_ERRNO = {"23505": 1062, "23514": 3819, "40001": 1205, "08006": 2013}


class SimConn:
    def __init__(self, db, dialect="pg"):
        self.dialect = dialect
        self.db, self.work, self.saves, self.log = db, {k: list(v) for k, v in db.table.items()}, [], []
        self.committed = self.rolled_back = self.closed = False
        self.commits = 0
        self.read_only = False
        db.connections.append(self)
    def cursor(self, name=None): return SimCursor(self)
    def commit(self): self.db.table = {k: list(v) for k, v in self.work.items()}; self.commits += 1; self.committed = True
    def rollback(self): self.rolled_back = True
    def close(self): self.closed = True


class SimCursor:
    def __init__(self, conn):
        self.c, self.rowcount, self.description = conn, -1, None
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def executemany(self, sql, seq):
        for params in list(seq):
            self.execute(sql, params)
    def execute(self, sql, params=None):
        c, params = self.c, list(params or [])
        c.log.append((sql, params))
        try:
            if c.db.hook:
                c.db.hook(sql, params)
            self._statement(c, sql, params)
        except DbError as exc:
            if c.dialect == "mysql":                         # the same failure, as the MySQL driver would raise it
                raise MyErr(SQLSTATE_TO_ERRNO[exc.sqlstate], str(exc))
            raise

    def _statement(self, c, sql, params):
        if sql.startswith("SAVEPOINT"):
            c.saves.append({k: list(v) for k, v in c.work.items()}); return
        if sql.startswith("RELEASE"):
            c.saves.pop(); return
        if sql.startswith("ROLLBACK TO"):
            c.work = {k: list(v) for k, v in c.saves[-1].items()}; return
        if sql.startswith("TRUNCATE"):
            c.work = {}; return
        if sql.startswith("INSERT"):
            cols = re.findall(r'["`](\w+)["`]', sql.split(" VALUES")[0].split("(", 1)[1])
            data = dict(zip(cols, params))
            key = data["customer_id"]
            if key in c.work:
                if "ON CONFLICT" not in sql and "ON DUPLICATE KEY" not in sql:
                    raise DbError("duplicate key value violates unique constraint", "23505")
                for col, how in re.findall(r'["`](\w+)["`] = (COALESCE|EXCLUDED|VALUES)', re.split("DO UPDATE SET |ON DUPLICATE KEY UPDATE ", sql)[1]):
                    if data[col] is None and how == "COALESCE":
                        continue
                    c.work[key][COLS.index(col) - 1] = data[col]
            else:
                c.work[key] = [data["customer_name"], data["tier"]]
            self.rowcount = 1
            return
        if sql.startswith("UPDATE"):
            sets = re.findall(r'["`](\w+)["`] = ', sql.split(" SET ")[1].split(" WHERE ")[0])
            vals, key = params[:len(sets)], params[len(sets):][0]
            if key not in c.work:
                self.rowcount = 0; return
            for col, v in zip(sets, vals):
                if v is None and "COALESCE" in sql:
                    continue
                c.work[key][COLS.index(col) - 1] = v
            self.rowcount = 1
            return
        if sql.startswith("DELETE"):
            self.rowcount = 1 if c.work.pop(params[0], None) is not None else 0
            return
        raise AssertionError(f"unexpected SQL: {sql}")


def source_csv(tmp, rows):
    p = Path(tmp) / "in.csv"
    with open(p, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "name", "tier", "action"])
        w.writerows(rows)
    return p


def spec(operation, settings=None, node_type="pg_target", obj="public.dim", **target):
    t = {"connection": "demo", "object": obj, "fields": [{"target": "customer_id", "source": "id"}, {"target": "customer_name", "source": "name"}, {"target": "tier", "source": "tier"}],
         "operation": operation}
    t.update(target)
    return {"spec_version": "1.0", "mapping_id": "m", "settings": settings or {},
            "nodes": [{"id": "src", "type": "csv_source", "config": {"path": "in.csv", "schema": {"id": "integer"}}},
                      {"id": "tgt", "type": node_type, "config": t}],
            "edges": [{"from": "src.out", "to": "tgt.in"}]}


class PgEndToEnd(unittest.TestCase):
    NODE, OBJECT, CONN = "pg_target", "public.dim", dict(CFG)
    dialect_name = "PostgreSQL"

    def patches(self, db, columns, unique):
        import contextlib
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(pg, "connect", lambda cfg: SimConn(db)))
        stack.enter_context(mock.patch.object(pg, "get_columns", lambda *a: columns))
        stack.enter_context(mock.patch.object(pg, "get_unique_column_sets", lambda *a: unique))
        return stack

    def run_it(self, csv_rows, operation, table=None, hook=None, settings=None, **target):
        tmp = tempfile.mkdtemp()
        source_csv(tmp, csv_rows)
        db = SimDb(table)
        db.hook = hook
        columns = [{"name": n, "data_type": "text", "nullable": n != "customer_id", "precision": None, "scale": None} for n in COLS]
        with self.patches(db, columns, [["customer_id"]]), mock.patch.object(to.OperationRuntime, "_sleep", staticmethod(lambda s: None)):
            res = run_spec(spec(operation, settings, self.NODE, self.OBJECT, **target), None, tmp, connections=lambda n: dict(self.CONN))
        return res, db, tmp

    def test_data_driven_example_end_to_end(self):
        expr = "IIF(ISNULL(id), DF_REJECT, IIF(action = 'NEW', DF_INSERT, IIF(action = 'CHANGED', DF_UPDATE, DF_REJECT)))"
        res, db, _ = self.run_it([[1, "one", "a", "NEW"], [2, "two2", "b", "CHANGED"], [3, "x", "c", "WHATEVER"], ["", "nokey", "d", "NEW"]],
                                 {"mode": "data_driven", "expression": expr, "keys": ["customer_id"]}, {2: ["two", "b"]})
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(db.table, {1: ["one", "a"], 2: ["two2", "b"]})
        d = res["nodes"]["tgt"]
        self.assertEqual((d["rows_in"], d["written"], d["rejected"]), (4, 2, 2))
        self.assertTrue(res["balanced"])
        det = d["details"]
        self.assertEqual((det["inserted"], det["updated"], det["operation_rejects"], det["commits"]), (1, 1, 2, 1))
        self.assertEqual(res["targets"]["tgt"], {"status": "committed", "rows_written": 2})

    def test_operation_metadata_never_reaches_the_database(self):
        res, db, _ = self.run_it([[1, "one", "a", "NEW"]], {"mode": "data_driven", "expression": "IIF(action='NEW', DF_INSERT, DF_REJECT)"})
        sqls = [s for c in db.connections for s, _ in c.log]
        self.assertTrue(any(s.startswith("INSERT") for s in sqls))
        self.assertFalse(any("_df" in s.lower() or "action" in s for s in sqls))
        inserts = [p for c in db.connections for s, p in c.log if s.startswith("INSERT")]
        self.assertEqual(inserts, [[1, "one", "a"]])

    def test_sql_is_parameterised_and_identifiers_quoted(self):
        res, db, _ = self.run_it([[1, "o'; DROP TABLE dim;--", "a", "x"]], {"mode": "upsert", "keys": ["customer_id"]})
        sql = [s for c in db.connections for s, _ in c.log if "ON CONFLICT" in s][0]
        self.assertEqual(sql, 'INSERT INTO "public"."dim" AS _t ("customer_id", "customer_name", "tier") VALUES (%s, %s, %s) ON CONFLICT ("customer_id") '
                              'DO UPDATE SET "customer_name" = COALESCE(EXCLUDED."customer_name", _t."customer_name"), "tier" = COALESCE(EXCLUDED."tier", _t."tier")')
        self.assertEqual(db.table[1][0], "o'; DROP TABLE dim;--")

    def test_update_sql_composite_keys(self):
        res, db, _ = self.run_it([[1, "n", "a", ""]], {"mode": "update", "keys": ["customer_id", "tier"]}, {1: ["old", "a"]})
        sql = [s for c in db.connections for s, _ in c.log if s.startswith("UPDATE")][0]
        self.assertEqual(sql, 'UPDATE "public"."dim" SET "customer_name" = COALESCE(%s, "customer_name") WHERE "customer_id" = %s AND "tier" = %s')
        self.assertEqual(db.table, {1: ["n", "a"]})

    def test_null_values_do_not_overwrite_unless_enabled(self):
        csv_rows = [[1, "", "newtier", ""]]
        res, db, _ = self.run_it(csv_rows, {"mode": "update", "keys": ["customer_id"]}, {1: ["keep", "old"]})
        self.assertEqual(db.table, {1: ["keep", "newtier"]})
        res, db, _ = self.run_it(csv_rows, {"mode": "update", "keys": ["customer_id"], "update_null_values": True}, {1: ["keep", "old"]})
        self.assertEqual(db.table, {1: [None, "newtier"]})
        sql = [s for c in db.connections for s, _ in c.log if s.startswith("UPDATE")][0]
        self.assertNotIn("COALESCE", sql)
        res, db, _ = self.run_it(csv_rows, {"mode": "upsert", "keys": ["customer_id"]}, {1: ["keep", "old"]})
        self.assertEqual(db.table, {1: ["keep", "newtier"]})

    def test_update_columns_limit_what_changes(self):
        res, db, _ = self.run_it([[1, "n", "t", ""]], {"mode": "update", "keys": ["customer_id"], "update_columns": ["tier"]}, {1: ["old", "old"]})
        self.assertEqual(db.table, {1: ["old", "t"]})

    def test_insert_mode_reports_duplicates_through_the_reject_framework(self):
        res, db, tmp = self.run_it([[1, "a", "t", ""], [2, "dup", "t", ""], [3, "c", "t", ""]], {"mode": "insert"}, {2: ["keep", "k"]},
                                   settings={"rejects_path": "rej.csv"})
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertEqual(sorted(db.table), [1, 2, 3])
        self.assertEqual(db.table[2], ["keep", "k"])
        with open(Path(tmp) / "rej.csv") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["node"], r["code"], r["operation"], r["category"]), ("tgt", "DUPLICATE_KEY", "INSERT", "Duplicate key"))
        self.assertTrue(r["run_id"] and r["timestamp"])
        self.assertEqual(json.loads(r["row_json"])["id"], 2)
        self.assertTrue(r["message"].startswith("duplicate key value violates"), r["message"])
        self.assertNotIn("'2'", r["message"])                                                  # the server's detail line (which quotes data) is never kept

    def test_unmatched_update_rejected_by_default(self):
        res, db, _ = self.run_it([[1, "a", "t", ""], [9, "ghost", "t", ""]], {"mode": "update", "keys": ["customer_id"]}, {1: ["o", "o"]})
        self.assertEqual(res["rejects_sample"][0]["code"], "UPDATE_NOT_FOUND")
        self.assertEqual(res["nodes"]["tgt"]["details"]["unmatched_update"], 1)
        res, db, _ = self.run_it([[1, "a", "t", ""], [9, "ghost", "t", ""]], {"mode": "update", "keys": ["customer_id"], "unmatched_update": "count"}, {1: ["o", "o"]})
        self.assertEqual((res["status"], res["rejected_total"], res["nodes"]["tgt"]["filtered"]), ("succeeded", 0, 1))
        self.assertTrue(res["balanced"])

    def test_delete_deletes_only_matching_keys(self):
        res, db, _ = self.run_it([[1, "x", "x", ""], [9, "x", "x", ""]], {"mode": "delete", "keys": ["customer_id"], "unmatched_delete": "ignore_warn"}, {1: ["a", "a"], 2: ["b", "b"]})
        self.assertEqual(db.table, {2: ["b", "b"]})
        self.assertEqual(res["nodes"]["tgt"]["details"]["deleted"], 1)
        self.assertTrue(any("ignored" in w["message"] for w in res["warnings"]))

    def test_duplicate_keys_in_a_batch_are_rejected_before_the_database(self):
        res, db, _ = self.run_it([[1, "a", "t", ""], [1, "b", "t", ""], [2, "c", "t", ""]], {"mode": "update", "keys": ["customer_id"]}, {1: ["o", "o"], 2: ["o", "o"]})
        self.assertEqual(db.table, {1: ["o", "o"], 2: ["c", "t"]})
        self.assertEqual(res["nodes"]["tgt"]["details"]["duplicate_key"], 2)

    def test_rollback_on_database_failure_and_no_commit(self):
        def hook(sql, params):
            if sql.startswith("INSERT") and params and params[0] == 2:
                raise DbError("connection lost", "08006")
        res, db, _ = self.run_it([[1, "a", "t", ""], [2, "b", "t", ""]], {"mode": "insert"}, hook=hook)
        self.assertEqual(res["status"], "failed")
        self.assertIn("Insert failed", res["error"])
        self.assertEqual(db.table, {})
        self.assertEqual(res["targets"]["tgt"]["status"], "rolled_back")
        self.assertTrue(all(c.closed for c in db.connections))
        self.assertTrue(any(c.rolled_back and not c.committed for c in db.connections))

    def test_commit_interval_partial_commit_is_reported_honestly(self):
        def hook(sql, params):
            if sql.startswith("INSERT") and params and params[0] == 5:
                raise DbError("connection lost", "08006")
        rows = [[i, "n", "t", ""] for i in range(1, 7)]
        res, db, _ = self.run_it(rows, {"mode": "insert", "batch_size": 2, "commit_interval": 2}, hook=hook)
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["targets"]["tgt"]["status"], "partially_committed")
        self.assertEqual(sorted(db.table), [1, 2, 3, 4])       # the batches committed before the failure are permanent

    def test_commit_interval_success_counts_commits(self):
        res, db, _ = self.run_it([[i, "n", "t", ""] for i in range(1, 6)], {"mode": "insert", "batch_size": 2, "commit_interval": 2})
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(sorted(db.table), [1, 2, 3, 4, 5])
        self.assertEqual(res["nodes"]["tgt"]["details"]["commits"], 3)       # after rows 2 and 4, then the final commit

    def test_serialization_failure_is_retried_once_and_succeeds(self):
        seen = []
        def hook(sql, params):
            if sql.startswith("INSERT") and not seen:
                seen.append(1)
                raise DbError("could not serialize", "40001")
        res, db, _ = self.run_it([[1, "a", "t", ""]], {"mode": "insert"}, hook=hook)
        self.assertEqual((res["status"], sorted(db.table), res["nodes"]["tgt"]["details"]["retries"]), ("succeeded", [1], 1))

    def test_fail_fast_on_invalid_operation(self):
        res, db, _ = self.run_it([[1, "a", "t", "MERGE"]], {"mode": "data_driven", "expression": "action", "keys": ["customer_id"], "invalid_operation": "fail"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("invalid_operation policy is 'fail'", res["error"])
        self.assertEqual(db.table, {})

    def test_deliberate_rejects_do_not_trip_the_error_policy(self):
        expr = "IIF(action = 'SKIP', DF_REJECT, DF_INSERT)"
        res, db, _ = self.run_it([[1, "a", "t", "SKIP"], [2, "b", "t", "GO"]], {"mode": "data_driven", "expression": expr}, settings={"error_policy": "fail", "max_errors": 0})
        self.assertEqual((res["status"], res["rejected_total"], sorted(db.table)), ("succeeded_with_warnings", 1, [2]))
        res, db, _ = self.run_it([[1, "a", "t", "x"]], {"mode": "data_driven", "expression": "action", "keys": ["customer_id"]}, settings={"error_policy": "fail"})
        self.assertEqual(res["status"], "failed")          # an invalid operation IS an error

    def test_error_threshold_counts_real_errors(self):
        res, db, _ = self.run_it([[i, "a", "t", "x"] for i in range(1, 5)], {"mode": "data_driven", "expression": "action", "keys": ["customer_id"]}, settings={"max_errors": 2})
        self.assertEqual(res["status"], "failed")
        self.assertIn("Error threshold", res["error"])

    def test_validation_blocks_bad_configurations_before_anything_runs(self):
        res, db, _ = self.run_it([[1, "a", "t", ""]], {"mode": "update", "keys": ["nope"]})
        self.assertEqual(res["status"], "failed")
        self.assertEqual(db.connections, [])
        self.assertTrue(any("nope" in e for e in res["validation_errors"]))
        res, _, _ = self.run_it([[1, "a", "t", ""]], {"mode": "insert"}, strategy="upsert")
        self.assertTrue(any("cannot be combined" in e for e in res["validation_errors"]))
        res, _, _ = self.run_it([[1, "a", "t", ""]], {"mode": "update", "keys": ["customer_id"]}, strategy="truncate_load", confirm_truncate=True)
        self.assertTrue(any("truncate_load" in e for e in res["validation_errors"]))

    def test_key_advice_is_reported_as_warnings_not_errors(self):
        res, db, _ = self.run_it([[1, "a", "t", ""]], {"mode": "update", "keys": ["customer_name"]}, {1: ["a", "t"]})
        msgs = [w["message"] for w in res["warnings"]]
        self.assertTrue(any("nullable" in m for m in msgs))
        self.assertTrue(any("unique index" in m for m in msgs))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"))

    def test_legacy_mapping_without_operation_is_untouched(self):
        sp = spec({"mode": "insert"}, strategy="upsert", keys=["customer_id"])
        del sp["nodes"][1]["config"]["operation"]
        tmp = tempfile.mkdtemp(); source_csv(tmp, [[1, "a", "t", ""]])
        db = SimDb()
        columns = [{"name": n, "data_type": "text", "nullable": True, "precision": None, "scale": None} for n in COLS]
        with mock.patch.object(pg, "connect", lambda cfg: SimConn(db)), mock.patch.object(pg, "get_columns", lambda *a: columns):
            res = run_spec(sp, None, tmp, connections=lambda n: dict(CFG))
        self.assertEqual(res["status"], "succeeded", res)
        sql = [s for c in db.connections for s, _ in c.log if s.startswith("INSERT")][0]
        self.assertTrue(sql.endswith('DO UPDATE SET "customer_name" = EXCLUDED."customer_name", "tier" = EXCLUDED."tier"'))
        self.assertNotIn("operation", json.dumps(res["nodes"]["tgt"].get("details", {})))
        self.assertEqual(res["warnings"], [])

    def test_switched_off_operation_uses_the_load_strategy_and_keeps_its_settings(self):
        res, db, _ = self.run_it([[1, "a", "t", ""]], {"mode": "update", "keys": ["nope"], "enabled": False}, strategy="append")
        self.assertEqual(res["status"], "succeeded", res)     # invalid settings are ignored while switched off
        self.assertEqual(db.table, {1: ["a", "t"]})
        self.assertNotIn("operation_mode", res["nodes"]["tgt"].get("details", {}))
        res, _, _ = self.run_it([[1, "a", "t", ""]], {"mode": "insert", "enabled": "no"})
        self.assertTrue(any("enabled must be true or false" in e for e in res["validation_errors"]))

    def test_reject_file_keeps_its_four_columns_without_operations(self):
        tmp = tempfile.mkdtemp()
        (Path(tmp) / "in.csv").write_text("id,name\n1,a\nx,b\n")
        sp = {"spec_version": "1.0", "mapping_id": "m", "settings": {"rejects_path": "rej.csv"},
              "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "in.csv", "schema": {"id": "integer"}}},
                        {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
              "edges": [{"from": "s.out", "to": "t.in"}]}
        res = run_spec(sp, None, tmp)
        with open(Path(tmp) / "rej.csv") as fh:
            self.assertEqual(fh.readline().strip(), "node,code,message,row_json")


class MySqlEndToEnd(PgEndToEnd):
    """The same scenarios against a simulated MySQL (backtick quoting, ON DUPLICATE KEY UPDATE, errno based errors)."""
    NODE, OBJECT, CONN = "mysql_target", "testdb.dim", {"type": "mysql", "host": "h", "port": 3306, "database": "testdb", "user": "u", "password": "x", "sslmode": "disable"}
    unique_keys = {"PRIMARY": ["customer_id"]}
    connect_flags = []

    def patches(self, db, columns, unique):
        import contextlib
        stack = contextlib.ExitStack()
        cols = [{"name": c["name"], "data_type": "varchar", "column_type": "varchar(50)", "nullable": c["nullable"], "default": None, "extra": "", "max_length": 50} for c in columns]
        info = {"columns": cols, "engine": "InnoDB", "kind": "BASE TABLE", "unique_keys": dict(self.unique_keys)}
        self.connect_flags = []
        def connect(cfg, strict=False, found_rows=False):
            self.connect_flags.append((strict, found_rows))
            return SimConn(db, "mysql")
        stack.enter_context(mock.patch.object(my, "connect", connect))
        stack.enter_context(mock.patch.object(my, "inspect_target", lambda *a: info))
        return stack

    def test_operations_ask_for_matched_rows_legacy_does_not(self):
        self.run_it([[1, "a", "t", ""]], {"mode": "update", "keys": ["customer_id"]}, {1: ["o", "o"]})
        self.assertEqual(self.connect_flags, [(True, True)])
        self.run_it([[1, "a", "t", ""]], {"mode": "insert", "enabled": False}, strategy="append")
        self.assertEqual(self.connect_flags, [(True, False)])

    def test_sql_is_parameterised_and_identifiers_quoted(self):
        res, db, _ = self.run_it([[1, "o'; DROP TABLE dim;--", "a", "x"]], {"mode": "upsert", "keys": ["customer_id"]})
        sql = [s for c in db.connections for s, _ in c.log if "ON DUPLICATE KEY" in s][0]
        self.assertEqual(sql, "INSERT INTO `testdb`.`dim` (`customer_id`, `customer_name`, `tier`) VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE "
                              "`customer_name` = COALESCE(VALUES(`customer_name`), `customer_name`), `tier` = COALESCE(VALUES(`tier`), `tier`)")
        self.assertEqual(db.table[1][0], "o'; DROP TABLE dim;--")
        res, db, _ = self.run_it([[1, "n", "t", ""]], {"mode": "upsert", "keys": ["customer_id"], "update_null_values": True})
        self.assertTrue(any(s.endswith("`customer_name` = VALUES(`customer_name`), `tier` = VALUES(`tier`)") for c in db.connections for s, _ in c.log))

    def test_update_and_delete_sql(self):
        res, db, _ = self.run_it([[1, "n", "a", ""]], {"mode": "update", "keys": ["customer_id", "tier"]}, {1: ["old", "a"]})
        sql = [s for c in db.connections for s, _ in c.log if s.startswith("UPDATE")][0]
        self.assertEqual(sql, "UPDATE `testdb`.`dim` SET `customer_name` = COALESCE(%s, `customer_name`) WHERE `customer_id` = %s AND `tier` = %s")
        res, db, _ = self.run_it([[1, "n", "a", ""]], {"mode": "delete", "keys": ["customer_id"]}, {1: ["old", "a"]})
        self.assertIn("DELETE FROM `testdb`.`dim` WHERE `customer_id` = %s", [s for c in db.connections for s, _ in c.log])
        self.assertEqual(db.table, {})

    def test_upsert_keys_must_match_a_unique_index(self):
        res, _, _ = self.run_it([[1, "a", "t", ""]], {"mode": "upsert", "keys": ["customer_name"]})
        self.assertTrue(any("PRIMARY KEY or UNIQUE index" in e for e in res["validation_errors"]), res)

    def test_several_unique_indexes_get_a_warning(self):
        type(self).unique_keys = {"PRIMARY": ["customer_id"], "by_name": ["customer_name"]}
        try:
            res, _, _ = self.run_it([[1, "a", "t", ""]], {"mode": "upsert", "keys": ["customer_id"]})
        finally:
            type(self).unique_keys = {"PRIMARY": ["customer_id"]}
        self.assertTrue(any("ANY of them" in w["message"] for w in res["warnings"]), res["warnings"])

    def test_deadlock_is_fatal_but_lock_wait_timeout_is_retried(self):
        seen = []
        def timeout_once(sql, params):
            if sql.startswith("INSERT") and not seen:
                seen.append(1)
                raise MyErr(1205, "Lock wait timeout exceeded")
        res, db, _ = self.run_it([[1, "a", "t", ""]], {"mode": "insert"}, hook=timeout_once)
        self.assertEqual((res["status"], res["nodes"]["tgt"]["details"]["retries"]), ("succeeded", 1))
        def deadlock(sql, params):
            if sql.startswith("INSERT"):
                raise MyErr(1213, "Deadlock found when trying to get lock; try restarting transaction")
        res, db, _ = self.run_it([[1, "a", "t", ""]], {"mode": "insert"}, hook=deadlock)
        self.assertEqual((res["status"], res["nodes"]["tgt"]["details"]["retries"]), ("failed", 0))   # the whole transaction is gone: never replayed
        self.assertEqual(db.table, {})

    def test_messages_never_quote_data(self):
        text = my.safe_db_message(MyErr(1062, "Duplicate entry 'secret-value' for key 'PRIMARY'"))
        self.assertNotIn("secret-value", text)
        self.assertIn("1062", text)
        self.assertNotIn("secret", my.safe_db_message(ValueError("secret")))

    @unittest.skip("the PostgreSQL legacy path is covered by the PostgreSQL class")
    def test_legacy_mapping_without_operation_is_untouched(self): ...
    @unittest.skip("not database specific")
    def test_reject_file_keeps_its_four_columns_without_operations(self): ...
    @unittest.skip("PostgreSQL SQL text: see test_update_and_delete_sql")
    def test_update_sql_composite_keys(self): ...


class WithOtherTransformations(unittest.TestCase):
    """An operation target downstream of the Data Validation node (its valid rows feed the target, its invalid rows go elsewhere)."""
    SAMPLES = Path(__file__).resolve().parent.parent / "samples"
    patches = PgEndToEnd.patches

    def test_validation_then_data_driven_target(self):
        sample = json.loads((self.SAMPLES / "customer_validation.json").read_text())
        dv = [n for n in sample["nodes"] if n["type"] == "data_validation"][0]
        tmp = tempfile.mkdtemp()
        (Path(tmp) / "customers.csv").write_text((self.SAMPLES / "customers.csv").read_text())
        sp = {"spec_version": "1.0", "mapping_id": "m", "settings": {},
              "nodes": [{"id": "src", "type": "csv_source", "config": {"path": "customers.csv"}}, dv,
                        {"id": "tgt", "type": "pg_target", "config": {"connection": "demo", "object": "public.dim", "strategy": "append",
                         "fields": [{"target": "customer_id", "source": "CUSTOMER_ID"}, {"target": "customer_name", "source": "CUSTOMER_NAME"}, {"target": "tier", "source": "STATUS"}],
                         "operation": {"mode": "data_driven", "keys": ["customer_id"], "unmatched_delete": "count",
                                       "expression": "IIF(STATUS = 'ACTIVE', DF_UPSERT, IIF(STATUS = 'INACTIVE', DF_DELETE, DF_REJECT))"}}},
                        {"id": "bad", "type": "csv_target", "config": {"path": "bad.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
              "edges": [{"from": "src.out", "to": dv["id"] + ".in"}, {"from": dv["id"] + ".out", "to": "tgt.in"}, {"from": dv["id"] + ".invalid", "to": "bad.in"}]}
        db = SimDb({999: ["stays", "x"]})
        columns = [{"name": n, "data_type": "text", "nullable": n != "customer_id", "precision": None, "scale": None} for n in COLS]
        with self.patches(db, columns, [["customer_id"]]):
            res = run_spec(sp, None, tmp, connections=lambda n: dict(CFG))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
        self.assertTrue(res["balanced"])
        d = res["nodes"]["tgt"]
        self.assertEqual(d["rows_in"], d["written"] + d["filtered"] + d["rejected"])
        self.assertEqual(db.table[999], ["stays", "x"])
        self.assertTrue(all(v[1] == "ACTIVE" for k, v in db.table.items() if k != 999))
        self.assertEqual(res["targets"]["tgt"]["status"], "committed")


class FileTargetTests(unittest.TestCase):
    def build(self, operation):
        tmp = tempfile.mkdtemp(); (Path(tmp) / "in.csv").write_text("id,name\n1,a\n")
        cfg = {"path": "out.csv", "strategy": "append"}
        if operation is not None:
            cfg["operation"] = operation
        return run_spec({"spec_version": "1.0", "mapping_id": "m",
                         "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "in.csv"}}, {"id": "t", "type": "csv_target", "config": cfg}],
                         "edges": [{"from": "s.out", "to": "t.in"}]}, None, tmp), tmp

    def test_update_delete_upsert_data_driven_are_rejected_at_validation(self):
        for mode in ("update", "upsert", "delete", "data_driven"):
            res, tmp = self.build({"mode": mode})
            self.assertEqual(res["status"], "failed", mode)
            self.assertTrue(any("file targets support Insert only" in e for e in res["validation_errors"]), mode)
            self.assertFalse((Path(tmp) / "out.csv").exists())

    def test_insert_mode_and_no_operation_still_work(self):
        for op in (None, {"mode": "insert"}):
            res, tmp = self.build(op)
            self.assertEqual(res["status"], "succeeded", res)
            self.assertEqual((Path(tmp) / "out.csv").read_text().splitlines(), ["id,name", "1,a"])

    def test_capabilities_are_declared(self):
        from engine.ops import CsvTarget
        from engine.pg_ops import PgTarget
        from engine.mysql_ops import MySqlTarget
        self.assertEqual(MySqlTarget.capabilities, PgTarget.capabilities)
        self.assertEqual({k for k, v in CsvTarget.capabilities.items() if v} & {"update", "upsert", "delete", "data_driven"}, set())
        self.assertTrue(all(PgTarget.capabilities[k] for k in ("insert", "update", "upsert", "delete", "data_driven", "native_upsert", "transactions")))
        self.assertEqual(set(PgTarget.capabilities), set(to.CAPABILITY_KEYS))


if __name__ == "__main__":
    unittest.main()
