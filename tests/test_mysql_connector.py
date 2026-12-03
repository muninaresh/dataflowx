"""MySQL connector tests against a SIMULATED server (no MySQL, no PyMySQL needed).

The simulator (FakeServer) fakes the PyMySQL module and models what the connector relies on: connections that
fail like the real driver does (unknown host, closed port, bad password, missing database), information_schema,
transactions with commit / rollback / SAVEPOINT, a PRIMARY KEY, ON DUPLICATE KEY UPDATE, NOT NULL, VARCHAR length and
type errors (strict mode only), read-only sessions and a connection that dies mid-run.
The real engine (planner, runner, CSV source, filter, expression) runs on top of it, and results are verified by
reading the simulator's COMMITTED rows, not the engine's own report.
The real server is exercised by tests/e2e_mysql_real.py and tests/api_smoke_mysql.py.
"""
import copy, csv, datetime, decimal, json, os, re, shutil, ssl, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

from engine.connectors import mysql as my
from engine.connectors import postgres as pg
from engine.runner import run_spec
from engine.spec import build_plan
from tests.sample_files import stage_sources

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
PASSWORD = "SECRETPW-123"
CFG = {"type": "mysql", "host": "mysql.test", "port": 3306, "database": "testdb", "user": "dfx", "password": PASSWORD, "sslmode": "disable"}


# ---------------------------------------------------------------- the simulated driver
class MyErr(Exception):
    def __init__(self, errno, msg):
        super().__init__(errno, msg)

class OperationalError(MyErr): pass
class IntegrityError(MyErr): pass
class DataError(MyErr): pass
class ProgrammingError(MyErr): pass


def col(name, data_type="varchar", column_type=None, nullable=True, default=None, extra="", max_length=None):
    return {"name": name, "data_type": data_type, "column_type": column_type or data_type, "nullable": nullable,
            "default": default, "extra": extra, "max_length": max_length}


def dim_table(engine="InnoDB", unique=None, rows=None, name_len=100):
    return {"engine": engine, "kind": "BASE TABLE", "unique": {"PRIMARY": ["customer_id"]} if unique is None else unique,
            "rows": rows if rows is not None else [],
            "columns": [col("customer_id", "int", "int", nullable=False),
                        col("customer_name", "varchar", f"varchar({name_len})", nullable=False, max_length=name_len),
                        col("balance", "decimal", "decimal(12,2)"), col("tier", "varchar", "varchar(20)", max_length=20),
                        col("signup_date", "date"),
                        col("loaded_at", "timestamp", nullable=False, default="CURRENT_TIMESTAMP")]}


class FakeServer:
    host, port, password = "mysql.test", 3306, PASSWORD

    def __init__(self):
        self.tables = {"testdb.dim": dim_table()}
        self.databases = ["testdb", "other", "information_schema", "mysql", "performance_schema", "sys"]
        self.source = {"columns": ["id", "name", "balance"], "rows": []}
        self.connections, self.connect_kwargs = [], []
        self.fail_after_inserts = None      # (n, exception): the (n+1)th INSERT statement dies with that error
        self.insert_statements = 0
        self.denied_insert = False
        self.version = "8.0.36"

    # what a reader of the database would see: only committed data
    def rows(self, table="testdb.dim"):
        return [dict(r) for r in self.tables[table]["rows"]]

    def connect(self, **kw):
        self.connect_kwargs.append(kw)
        if kw["host"] != self.host:
            raise OperationalError(2005, f"Unknown MySQL server host '{kw['host']}' (-2)")
        if kw["port"] != self.port:
            raise OperationalError(2003, f"Can't connect to MySQL server on '{kw['host']}' ([Errno 111] Connection refused)")
        if kw["password"] != self.password or kw["user"] != "dfx":
            raise OperationalError(1045, f"Access denied for user '{kw['user']}'@'10.0.0.5' (using password: YES)")
        if kw["database"] not in self.databases:
            raise OperationalError(1049, f"Unknown database '{kw['database']}'")
        c = FakeConn(self, kw)
        self.connections.append(c)
        return c

    def module(self):
        m = types.ModuleType("pymysql")
        m.connect = self.connect
        cur = types.ModuleType("pymysql.cursors")
        cur.SSCursor = type("SSCursor", (), {})
        m.cursors = cur
        return {"pymysql": m, "pymysql.cursors": cur}


class FakeConn:
    def __init__(self, server, kw):
        self.server, self.kw = server, kw
        self.working, self.savepoints, self.log = None, {}, []
        self.strict = self.read_only = self.closed = self.committed = self.rolled_back = False

    def cursor(self, cls=None): return FakeCursor(self)
    def work(self):
        if self.working is None:
            self.working = {k: copy.deepcopy(t["rows"]) for k, t in self.server.tables.items()}
        return self.working
    def _alive(self):
        if self.closed: raise MyErr(0, "Already closed")
    def commit(self):
        self._alive()
        if self.working is not None:
            for k, rows in self.working.items(): self.server.tables[k]["rows"] = rows
        self.working, self.committed = None, True
    def rollback(self): self._alive(); self.working, self.rolled_back = None, True
    def close(self): self._alive(); self.closed = True          # like PyMySQL: a second close() raises


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.rows, self.description = conn, [], None
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def fetchall(self): out, self.rows = self.rows, []; return out
    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchmany(self, n): out, self.rows = self.rows[:n], self.rows[n:]; return out

    def execute(self, sql, params=None):
        c, s = self.conn, self.conn.server
        c.log.append(sql)
        self.rows, self.description = [], None
        if sql.startswith("SET SESSION sql_mode"): c.strict = True; return
        if sql.startswith("SET SESSION TRANSACTION READ ONLY"): c.read_only = True; return
        if sql.startswith("SELECT VERSION()"): self.rows = [(s.version, "dfx@%", c.kw["database"])]; return
        if "information_schema.SCHEMATA" in sql:
            self.rows = [(d,) for d in sorted(s.databases) if d not in params]; return
        if "information_schema.COLUMNS" in sql:
            t = s.tables.get(f"{params[0]}.{params[1]}")
            self.rows = [(x["name"], x["data_type"], x["column_type"], "YES" if x["nullable"] else "NO", None, None, x["max_length"], x["default"], x["extra"])
                         for x in t["columns"]] if t else []; return
        if "information_schema.TABLES" in sql and "ENGINE" in sql:
            t = s.tables.get(f"{params[0]}.{params[1]}")
            self.rows = [(t["engine"], t["kind"])] if t else []; return
        if "information_schema.TABLES" in sql:
            self.rows = [(k.split(".")[1], "VIEW" if t["kind"] == "VIEW" else "BASE TABLE") for k, t in sorted(s.tables.items()) if k.startswith(params[0] + ".")]; return
        if "information_schema.STATISTICS" in sql:
            t = s.tables.get(f"{params[0]}.{params[1]}")
            self.rows = [(n, cname) for n, cols in (t["unique"].items() if t else []) for cname in cols]; return
        if sql.startswith("SELECT * FROM (") or sql.startswith("SELECT * FROM `"):
            if "invalid_sql" in sql: raise ProgrammingError(1064, "You have an error in your SQL syntax near 'invalid_sql'")
            if sql.startswith("SELECT * FROM `") and "LIMIT" not in sql.split("`.`")[-1]:
                pass
            if " LIMIT 0" in sql: self.description = [(n,) + (None,) * 6 for n in s.source["columns"]]; return
            self.description = [(n,) + (None,) * 6 for n in s.source["columns"]]
            m = re.search(r"LIMIT (\d+)$", sql)
            self.rows = list(s.source["rows"])[: int(m.group(1))] if m else list(s.source["rows"]); return
        if sql.startswith("SAVEPOINT"): c.work(); c.savepoints[sql.split()[-1]] = copy.deepcopy(c.working); return
        if sql.startswith("ROLLBACK TO SAVEPOINT"): c.working = copy.deepcopy(c.savepoints[sql.split()[-1]]); return
        if sql.startswith("RELEASE SAVEPOINT"): c.savepoints.pop(sql.split()[-1], None); return
        if sql.startswith("DELETE FROM"):
            self.guard_write(); key = self.table_of(sql); c.work()[key] = []; return
        if sql.startswith("INSERT INTO"):
            self.insert_statement(sql, [params]); return
        raise AssertionError("simulator does not know this statement: " + sql)

    def executemany(self, sql, seq):
        self.conn.log.append(sql)
        self.insert_statement(sql, list(seq))      # one multi-row statement: all or nothing, like the real driver

    # ---- writes
    def guard_write(self):
        c, s = self.conn, self.conn.server
        if c.read_only: raise OperationalError(1792, "Cannot execute statement in a READ ONLY transaction.")
        if s.denied_insert: raise ProgrammingError(1142, "INSERT command denied to user 'dfx'@'10.0.0.5' for table 'dim'")

    @staticmethod
    def table_of(sql):
        m = re.search(r"`(\w[\w$-]*)`\.`(\w[\w$-]*)`", sql)
        return f"{m.group(1)}.{m.group(2)}"

    def insert_statement(self, sql, batch):
        c, s = self.conn, self.conn.server
        self.guard_write()
        s.insert_statements += 1
        if s.fail_after_inserts and s.insert_statements > s.fail_after_inserts[0]:
            raise s.fail_after_inserts[1]
        key = self.table_of(sql)
        t = s.tables[key]
        cols = re.findall(r"`([^`]+)`", re.search(r"\((.*?)\) VALUES", sql).group(1))
        tail = sql.split("ON DUPLICATE KEY UPDATE")[1] if "ON DUPLICATE KEY UPDATE" in sql else None
        upd = re.findall(r"`([^`]+)` = VALUES", tail) if tail else []
        rows = copy.deepcopy(c.work()[key])            # statement atomicity: applied to a copy, kept only on success
        for values in batch:
            self.insert_row(t, rows, dict(zip(cols, values)), tail is not None, upd)
        c.work()[key] = rows

    def insert_row(self, t, rows, v, on_dup, upd):
        strict = self.conn.strict
        out = {}
        for d in t["columns"]:
            n = d["name"]
            if n not in v:
                if not d["nullable"] and d["default"] is None and "auto_increment" not in d["extra"]:
                    raise OperationalError(1364, f"Field '{n}' doesn't have a default value")
                out[n] = d["default"]; continue
            x = v[n]
            if x is None:
                if not d["nullable"]: raise IntegrityError(1048, f"Column '{n}' cannot be null")
            elif d["data_type"] == "int":
                if isinstance(x, bool) or not (isinstance(x, int) or (isinstance(x, str) and re.fullmatch(r"-?\d+", x.strip()))):
                    raise OperationalError(1366, f"Incorrect integer value: '{x}' for column '{n}'")
                x = int(x)
            elif d["data_type"] == "decimal":
                try: x = decimal.Decimal(str(x))
                except decimal.InvalidOperation: raise OperationalError(1366, f"Incorrect decimal value: '{x}' for column '{n}'")
            elif d["data_type"] == "date":
                if not isinstance(x, datetime.date):
                    try: x = datetime.date.fromisoformat(str(x))
                    except ValueError: raise OperationalError(1292, f"Incorrect date value: '{x}' for column '{n}'")
            elif d["data_type"] == "varchar":
                x = str(x)
                if d["max_length"] and len(x) > d["max_length"]:
                    if strict: raise DataError(1406, f"Data too long for column '{n}'")
                    x = x[: d["max_length"]]                  # non-strict servers silently cut the value
            out[n] = x
        for idx, cols in t["unique"].items():
            clash = next((r for r in rows if all(r.get(k) == out.get(k) for k in cols)), None)
            if clash is not None:
                if not on_dup: raise IntegrityError(1062, f"Duplicate entry '{out[cols[0]]}' for key '{idx}'")
                for k in upd: clash[k] = out[k]
                return
        rows.append(out)


# ---------------------------------------------------------------- helpers
def spec(strategy="upsert", csv_name="customers.csv", settings=None, **target_extra):
    t = {"connection": "demo", "object": "testdb.dim", "strategy": strategy,
         "fields": [{"target": "customer_id", "source": "CUSTOMER_ID"}, {"target": "customer_name", "source": "NAME_UPPER"},
                    {"target": "balance", "source": "BALANCE"}, {"target": "tier", "source": "TIER"}, {"target": "signup_date", "source": "SIGNUP_DATE"}]}
    t.update(target_extra)
    if strategy == "upsert": t.setdefault("keys", ["customer_id"])
    sp = {"spec_version": "1.0", "mapping_id": "m_mysql_test",
          "parameters": [{"name": "p_status", "type": "string", "default": "ACTIVE"}, {"name": "p_min_balance", "type": "decimal", "default": "1000"}],
          "nodes": [
              {"id": "src", "type": "csv_source", "config": {"path": csv_name, "schema": {"CUSTOMER_ID": "integer", "BALANCE": "decimal", "SIGNUP_DATE": "date"}}},
              {"id": "flt", "type": "filter", "config": {"condition": "STATUS = $p_status AND BALANCE > $p_min_balance"}},
              {"id": "exp", "type": "expression", "config": {"outputs": [
                  {"name": "NAME_UPPER", "expr": "UPPER(TRIM(CUSTOMER_NAME))", "type": "string"}, {"name": "TIER", "expr": "IIF(BALANCE >= 10000, 'GOLD', 'STANDARD')"}]}},
              {"id": "tgt", "type": "mysql_target", "config": t}],
          "edges": [{"from": "src.out", "to": "flt.in"}, {"from": "flt.out", "to": "exp.in"}, {"from": "exp.out", "to": "tgt.in"}]}
    if settings: sp["settings"] = settings
    return sp


class Base(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.tmp = Path(tempfile.mkdtemp())
        stage_sources(self.tmp, "customers.csv")
        p = mock.patch.dict(sys.modules, self.server.module()); p.start(); self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_spec(self, sp, resolver=None, **kw):
        return run_spec(sp, kw.pop("params", None), str(self.tmp), connections=resolver or (lambda n: dict(CFG)), **kw)

    def assert_all_closed(self):
        self.assertTrue(self.server.connections and all(c.closed for c in self.server.connections), "a connection was left open")


EXPECTED = [  # customers.csv -> ACTIVE and balance > 1000, bad rows rejected by the CSV source
    {"customer_id": 1, "customer_name": "ALICE RAO", "balance": decimal.Decimal("15000.50"), "tier": "GOLD", "signup_date": datetime.date(2024, 1, 15)},
    {"customer_id": 5, "customer_name": "ESHA PATEL", "balance": decimal.Decimal("5200.75"), "tier": "STANDARD", "signup_date": datetime.date(2024, 4, 22)},
    {"customer_id": 7, "customer_name": "GITA MENON", "balance": decimal.Decimal("10000"), "tier": "GOLD", "signup_date": datetime.date(2024, 6, 18)},
]


def visible(rows):  # compare without the column the table fills in by itself
    return [{k: v for k, v in r.items() if k != "loaded_at"} for r in rows]


# ================================================================ unit: configuration, identifiers, values
class ConfigValidationTests(unittest.TestCase):
    def test_valid_config_has_no_problems(self):
        self.assertEqual(my.validate_config(CFG), [])
        self.assertEqual(my.validate_config(dict(CFG, port=3307, sslmode="verify-full")), [])

    def test_each_mandatory_field_is_reported(self):
        for field in ("host", "database", "user"):
            bad = {k: v for k, v in CFG.items() if k != field}
            msgs = my.validate_config(bad)
            self.assertTrue(any(field in m for m in msgs), (field, msgs))
            self.assertTrue(any(field in m for m in my.validate_config(dict(CFG, **{field: "  "}))), field)

    def test_bad_values(self):
        for port in (0, 65536, -1, "3306", None, True, 3.5):
            self.assertTrue(any("port" in m for m in my.validate_config(dict(CFG, port=port))), port)
        self.assertTrue(any("host" in m for m in my.validate_config(dict(CFG, host="bad host;drop"))))
        self.assertTrue(any("database" in m for m in my.validate_config(dict(CFG, database="d" * 65))))
        self.assertTrue(any("sslmode" in m for m in my.validate_config(dict(CFG, sslmode="prefer"))))

    def test_default_port_is_3306(self):
        self.assertEqual(my.validate_config({k: v for k, v in CFG.items() if k != "port"}), [])
        self.assertEqual(my.DEFAULT_PORT, 3306)

    def test_connect_refuses_invalid_config_before_touching_the_driver(self):
        with self.assertRaises(ValueError) as cm:      # PyMySQL is not even installed here: validation comes first
            my.connect(dict(CFG, port=70000))
        self.assertIn("port", str(cm.exception))


class IdentifierTests(unittest.TestCase):
    def test_quoting(self):
        self.assertEqual(my.quote_ident("we`ird"), "`we``ird`")
        self.assertEqual(my.qualified("sales.orders"), "`sales`.`orders`")
        with self.assertRaises(ValueError): my.quote_ident("")
        with self.assertRaises(ValueError): my.quote_ident("a\x00b")

    def test_objects(self):
        self.assertEqual(my.parse_object("my-db.2024_sales"), ("my-db", "2024_sales"))
        for bad in ("orders", "a.b.c", "db.t; DROP TABLE x", "db.`t`", "", None, "db.", ".t", "d" * 65 + ".t"):
            with self.assertRaises(ValueError, msg=str(bad)): my.parse_object(bad)


class ValueTests(unittest.TestCase):
    def test_normalisation(self):
        self.assertEqual(my.normalize(b"\x01\xff"), "01ff")
        self.assertEqual(my.normalize(datetime.timedelta(hours=5, minutes=3)), "5:03:00")
        self.assertEqual(my.normalize({"a": 1}), '{"a": 1}')
        self.assertIsNone(my.normalize(None))
        self.assertEqual(my.json_safe(decimal.Decimal("1.50")), "1.50")
        self.assertEqual(my.json_safe(datetime.datetime(2024, 1, 2, 3, 4)), "2024-01-02T03:04:00")

    def test_type_mapping_table(self):
        for args, want in TYPE_CASES:
            self.assertEqual(my.to_engine_type(*args), want, args)
        self.assertIsNone(my.to_engine_type(None))
        self.assertIsNone(my.to_engine_type(""))


# one table of cases, shared with the browser-side mapping test (tests/ui/types.test.js repeats the same rows)
TYPE_CASES = [
    (("tinyint", "tinyint(1)"), "boolean"), (("tinyint", "tinyint(4)"), "integer"), (("tinyint", "tinyint(1) unsigned"), "boolean"),
    (("smallint", "smallint"), "integer"), (("mediumint", None), "integer"), (("int", "int(11)"), "integer"), (("INT", None), "integer"),
    (("bigint", "bigint unsigned"), "integer"), (("year", "year"), "integer"),
    (("decimal", "decimal(12,2)"), "decimal"), (("numeric", None), "decimal"),
    (("float", None), "float"), (("double", None), "float"), (("real", None), "float"),
    (("date", "date"), "date"), (("datetime", "datetime(6)"), "timestamp"), (("timestamp", "timestamp"), "timestamp"),
    (("time", "time"), "string"), (("char", "char(3)"), "string"), (("varchar", "varchar(20)"), "string"), (("text", None), "string"),
    (("longtext", None), "string"), (("enum", "enum('a','b')"), "string"), (("set", None), "string"), (("json", None), "string"),
    (("blob", None), "string"), (("varbinary", None), "string"), (("bit", "bit(1)"), "string"), (("geometry", None), "string"),
]


# ================================================================ unit: errors and secrets
class ErrorMessageTests(unittest.TestCase):
    def check(self, errno, text, expect, cfg=None):
        msg = my.short_error(OperationalError(errno, text), cfg or CFG)
        self.assertIn(expect, msg, msg)
        self.assertNotIn(PASSWORD, msg)
        return msg

    def test_meaningful_messages(self):
        self.check(1045, "Access denied for user 'dfx'@'h' (using password: YES)", "username or password is incorrect")
        self.check(1049, "Unknown database 'nope'", "database does not exist")
        self.check(1044, "Access denied for user 'dfx'@'h' to database 'x'", "no privileges on the database")
        self.check(1142, "SELECT command denied to user 'dfx'@'h' for table 'x'", "insufficient privileges")
        self.check(1146, "Table 'testdb.x' doesn't exist", "table does not exist")
        self.check(1064, "You have an error in your SQL syntax", "syntax error")
        self.check(2005, "Unknown MySQL server host 'nohost' (-2)", "could not be resolved")
        self.check(2013, "Lost connection to MySQL server during query", "connection to the server was lost")

    def test_unreachable_and_timeout_mention_host_and_port(self):
        m = self.check(2003, "Can't connect to MySQL server on 'mysql.test' ([Errno 111] Connection refused)", "cannot reach the MySQL server")
        self.assertIn("mysql.test:3306", m)
        m = self.check(2003, "Can't connect to MySQL server on 'mysql.test' (timed out)", "timed out after 10 seconds")
        self.assertIn("mysql.test:3306", m)

    def test_password_is_scrubbed_even_if_a_driver_echoes_it(self):
        m = my.short_error(OperationalError(1045, f"Access denied (password {PASSWORD} rejected)"), CFG)
        self.assertNotIn(PASSWORD, m); self.assertIn("*****", m)
        self.assertNotIn(PASSWORD, my.short_error(RuntimeError(f"boom {PASSWORD}"), CFG))

    def test_plain_exceptions_and_length(self):
        self.assertEqual(my.short_error(ValueError("port must be a whole number")), "port must be a whole number")
        self.assertLessEqual(len(my.short_error(OperationalError(1064, "x" * 2000), CFG)), 303)

    def test_row_error_classification(self):
        for e in (IntegrityError(1062, "dup"), DataError(1406, "long"), OperationalError(1366, "bad"), OperationalError(1048, "null"), TypeError("x")):
            self.assertTrue(my.is_row_error(e), e)
        for e in (OperationalError(2013, "lost"), OperationalError(1213, "deadlock"), ProgrammingError(1142, "denied"), OperationalError(1205, "lock wait"), RuntimeError("x")):
            self.assertFalse(my.is_row_error(e), e)


# ================================================================ connection behaviour with the simulated driver
class ConnectTests(Base):
    def test_connect_arguments(self):
        conn = my.connect(CFG)
        kw = self.server.connect_kwargs[-1]
        self.assertEqual((kw["host"], kw["port"], kw["user"], kw["database"], kw["password"]), ("mysql.test", 3306, "dfx", "testdb", PASSWORD))
        self.assertEqual((kw["connect_timeout"], kw["autocommit"], kw["charset"]), (10, False, "utf8mb4"))
        self.assertNotIn("ssl", kw)
        self.assertFalse(conn.strict); conn.close()

    def test_ssl_modes(self):
        for mode, verify, hostname in (("require", ssl.CERT_NONE, False), ("verify-ca", ssl.CERT_REQUIRED, False), ("verify-full", ssl.CERT_REQUIRED, True)):
            my.connect(dict(CFG, sslmode=mode)).close()
            ctx = self.server.connect_kwargs[-1]["ssl"]
            self.assertEqual((ctx.verify_mode, ctx.check_hostname), (verify, hostname), mode)

    def test_read_only_and_strict_sessions(self):
        ro = my.connect_ro(CFG); self.assertTrue(ro.read_only)
        w = my.connect(CFG, strict=True); self.assertTrue(w.strict and not w.read_only)

    def test_test_connection_success(self):
        info = my.test(CFG)
        self.assertEqual(info, {"server_version": "8.0.36", "current_user": "dfx@%", "database": "testdb"})
        self.assert_all_closed()

    def test_negative_connection_cases(self):
        cases = [(dict(CFG, host="no-such-host"), "could not be resolved"),
                 (dict(CFG, port=3999), "cannot reach the MySQL server"),
                 (dict(CFG, password="wrong"), "username or password is incorrect"),
                 (dict(CFG, user="nobody"), "username or password is incorrect"),
                 (dict(CFG, database="missing_db"), "database does not exist")]
        for cfg, expect in cases:
            with self.assertRaises(Exception) as cm: my.test(cfg)
            msg = my.short_error(cm.exception, cfg)
            self.assertIn(expect, msg)
            self.assertNotIn(PASSWORD, msg)
        with self.assertRaises(ValueError): my.test(dict(CFG, port=0))    # invalid port never reaches the network


class DiscoveryTests(Base):
    def setUp(self):
        super().setUp()
        self.server.tables["testdb.v_dim"] = dict(dim_table(), kind="VIEW", engine=None)

    def test_schemas_hide_system_databases(self):
        self.assertEqual(my.list_schemas(CFG), ["other", "testdb"])

    def test_objects_flag_views(self):
        self.assertEqual(my.list_objects(CFG, "testdb"), [{"name": "dim", "type": "table"}, {"name": "v_dim", "type": "view"}])

    def test_columns_have_types_nullability_and_engine_types(self):
        cols = {c["name"]: c for c in my.get_columns(CFG, "testdb", "dim")}
        self.assertEqual(list(cols), ["customer_id", "customer_name", "balance", "tier", "signup_date", "loaded_at"])
        self.assertEqual((cols["customer_id"]["data_type"], cols["customer_id"]["nullable"], cols["customer_id"]["engine_type"]), ("int", False, "integer"))
        self.assertEqual((cols["balance"]["column_type"], cols["balance"]["nullable"], cols["balance"]["engine_type"]), ("decimal(12,2)", True, "decimal"))
        self.assertEqual((cols["signup_date"]["engine_type"], cols["loaded_at"]["engine_type"]), ("date", "timestamp"))
        self.assertEqual(my.get_columns(CFG, "testdb", "missing"), [])

    def test_inspect_target_in_one_connection(self):
        before = len(self.server.connections)
        info = my.inspect_target(CFG, "testdb", "dim")
        self.assertEqual(len(self.server.connections) - before, 1)
        self.assertEqual((info["engine"], info["kind"], info["unique_keys"]), ("InnoDB", "BASE TABLE", {"PRIMARY": ["customer_id"]}))

    def test_preview_and_describe(self):
        self.server.source = {"columns": ["id", "name", "balance"], "rows": [(1, "a", decimal.Decimal("1.50")), (2, "b", None), (3, "c", decimal.Decimal("3"))]}
        names, rows = my.preview(CFG, "testdb", "dim", 2)
        self.assertEqual((names, rows), (["id", "name", "balance"], [[1, "a", "1.50"], [2, "b", None]]))
        self.assertEqual(my.describe(CFG, "SELECT * FROM (SELECT 1\n) AS _dfx_q LIMIT 0"), ["id", "name", "balance"])

    def test_discovery_connections_are_read_only_and_closed(self):
        my.list_schemas(CFG); my.get_columns(CFG, "testdb", "dim")
        self.assertTrue(all(c.read_only and c.closed for c in self.server.connections))


# ================================================================ source operator
class SourceTests(Base):
    def setUp(self):
        super().setUp()
        self.server.source = {"columns": ["id", "name", "balance"], "rows": [(i, f"n{i}", decimal.Decimal(i)) for i in range(1, 6)]}

    def src_spec(self, config):
        return {"spec_version": "1.0", "mapping_id": "m", "nodes": [
            {"id": "src", "type": "mysql_source", "config": dict({"connection": "demo"}, **config)},
            {"id": "tgt", "type": "csv_target", "config": {"path": "out/rows.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
            "edges": [{"from": "src.out", "to": "tgt.in"}]}

    def test_mysql_to_csv_in_batches(self):
        res = self.run_spec(self.src_spec({"object": "testdb.dim"}), batch_size=2)
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual((res["nodes"]["src"]["rows_in"], res["nodes"]["tgt"]["written"]), (5, 5))
        self.assertTrue(res["balanced"])
        rows = list(csv.DictReader(open(self.tmp / "out" / "rows.csv")))
        self.assertEqual([r["id"] for r in rows], ["1", "2", "3", "4", "5"])
        self.assertEqual(rows[2]["balance"], "3")
        self.assert_all_closed()
        self.assertTrue(all(c.read_only for c in self.server.connections), "a source must never open a writable connection")

    def test_sql_override_is_wrapped_and_comment_safe(self):
        res = self.run_spec(self.src_spec({"query": "SELECT id, name, balance FROM t WHERE x = 1 -- trailing comment;  "}))
        self.assertEqual(res["status"], "succeeded", res)
        sent = [s for c in self.server.connections for s in c.log if s.startswith("SELECT * FROM (SELECT id")]
        self.assertTrue(sent and all(s == "SELECT * FROM (SELECT id, name, balance FROM t WHERE x = 1 -- trailing comment\n) AS _dfx_q" or s.endswith(" LIMIT 0") for s in sent), sent)
        self.assertTrue(all("\n) AS _dfx_q" in s for s in sent))

    def test_exactly_one_of_object_or_query(self):
        for cfg in ({}, {"object": "testdb.dim", "query": "SELECT 1"}, {"query": "  ;  "}):
            res = self.run_spec(self.src_spec(cfg))
            self.assertEqual(res["phase"], "validation", cfg)

    def test_invalid_sql_is_reported_before_running(self):
        res = self.run_spec(self.src_spec({"query": "SELEC invalid_sql FROM nowhere"}))
        self.assertEqual(res["phase"], "validation")
        self.assertTrue(any("cannot read source" in e and "syntax error" in e for e in res["validation_errors"]), res)

    def test_duplicate_column_names_refused(self):
        self.server.source["columns"] = ["id", "id", "x"]
        res = self.run_spec(self.src_spec({"object": "testdb.dim"}))
        self.assertTrue(any("duplicate column names" in e for e in res["validation_errors"]), res)

    def test_bad_object_name_refused(self):
        res = self.run_spec(self.src_spec({"object": "dim; DROP TABLE dim"}))
        self.assertTrue(any("must look like database.table" in e for e in res["validation_errors"]), res)

    def test_source_failure_messages_are_friendly(self):
        for cfg, expect in ((dict(CFG, password="bad"), "username or password is incorrect"), (dict(CFG, host="gone"), "could not be resolved"),
                            (dict(CFG, database="missing_db"), "database does not exist")):
            res = self.run_spec(self.src_spec({"object": "testdb.dim"}), resolver=lambda n, c=cfg: dict(c))
            self.assertTrue(any(expect in e for e in res["validation_errors"]), res)
            self.assertNotIn(PASSWORD, json.dumps(res, default=str))

    def test_streaming_uses_an_unbuffered_cursor(self):
        with mock.patch.object(my, "stream_cursor", wraps=my.stream_cursor) as sc:
            self.run_spec(self.src_spec({"object": "testdb.dim"}))
        self.assertTrue(sc.called)


# ================================================================ target operator: the sample mapping end to end
class SampleMappingTests(Base):
    def test_csv_filter_expression_to_mysql_upsert(self):
        res = self.run_spec(spec("upsert"))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)       # two CSV rows are bad (abc, not-a-date)
        n = res["nodes"]
        self.assertEqual((n["src"]["rows_in"], n["src"]["rejected"], n["flt"]["filtered"], n["tgt"]["written"]), (8, 2, 3, 3))
        self.assertTrue(res["balanced"], res)
        self.assertEqual(res["targets"]["tgt"]["status"], "committed")
        self.assertEqual(visible(self.server.rows()), EXPECTED)               # independent check of the COMMITTED table
        self.assert_all_closed()
        self.assertTrue(any(c.committed for c in self.server.connections))

    def test_run_twice_is_idempotent_for_upsert(self):
        self.run_spec(spec("upsert")); first = visible(self.server.rows())
        res = self.run_spec(spec("upsert"))
        self.assertEqual(res["nodes"]["tgt"]["written"], 3)
        self.assertEqual(visible(self.server.rows()), first)

    def test_upsert_updates_existing_rows(self):
        self.server.tables["testdb.dim"]["rows"] = [{"customer_id": 1, "customer_name": "OLD", "balance": decimal.Decimal("1"), "tier": "X", "signup_date": datetime.date(2000, 1, 1)}]
        res = self.run_spec(spec("upsert"))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(visible(self.server.rows())[0], EXPECTED[0])
        self.assertEqual(len(self.server.rows()), 3)

    def test_generated_sql(self):
        self.run_spec(spec("upsert"))
        sql = next(s for c in self.server.connections for s in c.log if s.startswith("INSERT INTO"))
        self.assertEqual(sql, "INSERT INTO `testdb`.`dim` (`customer_id`, `customer_name`, `balance`, `tier`, `signup_date`) VALUES (%s, %s, %s, %s, %s) "
                              "ON DUPLICATE KEY UPDATE `customer_name` = VALUES(`customer_name`), `balance` = VALUES(`balance`), `tier` = VALUES(`tier`), `signup_date` = VALUES(`signup_date`)")
        self.run_spec(spec("append"))
        sql = [s for c in self.server.connections for s in c.log if s.startswith("INSERT INTO")][-1]
        self.assertNotIn("ON DUPLICATE", sql)

    def test_upsert_with_only_key_columns_still_valid_sql(self):
        sp = spec("upsert"); sp["nodes"][3]["config"]["fields"] = [{"target": "customer_id", "source": "CUSTOMER_ID"}, {"target": "customer_name", "source": "NAME_UPPER"}]
        sp["nodes"][3]["config"]["keys"] = ["customer_id", "customer_name"]
        self.server.tables["testdb.dim"]["unique"] = {"uq": ["customer_id", "customer_name"]}
        res = self.run_spec(sp)
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        sql = next(s for c in self.server.connections for s in c.log if s.startswith("INSERT INTO"))
        self.assertTrue(sql.endswith("ON DUPLICATE KEY UPDATE `customer_id` = `customer_id`"), sql)

    def test_truncate_load_replaces_the_data_with_delete_not_truncate(self):
        self.server.tables["testdb.dim"]["rows"] = [{"customer_id": 99, "customer_name": "STALE", "balance": None, "tier": None, "signup_date": None}]
        res = self.run_spec(spec("truncate_load", confirm_truncate=True))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(visible(self.server.rows()), EXPECTED)
        log = [s for c in self.server.connections for s in c.log]
        self.assertIn("DELETE FROM `testdb`.`dim`", log)
        self.assertFalse(any("TRUNCATE" in s.upper() for s in log), "TRUNCATE commits implicitly in MySQL and cannot be rolled back")

    def test_target_session_is_strict_and_batches_use_savepoints(self):
        self.run_spec(spec("append"))
        writer = next(c for c in self.server.connections if any(s.startswith("INSERT") for s in c.log))
        self.assertTrue(writer.strict and not writer.read_only)
        self.assertEqual([s for s in writer.log if "SAVEPOINT" in s][:2], ["SAVEPOINT dfx_batch", "RELEASE SAVEPOINT dfx_batch"])

    def test_default_field_mapping_when_none_given(self):
        sp = spec("append"); sp["nodes"][3]["config"].pop("fields")
        res = self.run_spec(sp)          # incoming names (CUSTOMER_ID ...) don't exist in the table: must be reported, not attempted
        self.assertEqual(res["phase"], "validation")
        self.assertTrue(any("does not exist in testdb.dim" in e for e in res["validation_errors"]))
        self.assertEqual(self.server.rows(), [])


class ShippedSampleTests(Base):
    """The sample mapping files in samples/ run unchanged against the simulated server."""
    def setUp(self):
        super().setUp()
        self.server.tables["dfx_mysql_demo.customers_dim"] = self.server.tables.pop("testdb.dim")
        self.server.databases.append("dfx_mysql_demo")
        self.cfg = dict(CFG, database="dfx_mysql_demo")
        (self.tmp / "target_files").mkdir(exist_ok=True)

    def load(self, name):
        return json.loads((SAMPLES / name).read_text())

    def test_csv_to_mysql_sample(self):
        res = self.run_spec(self.load("mysql_customer_load.json"), resolver=lambda n: dict(self.cfg))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual((res["nodes"]["src"]["rows_in"], res["nodes"]["tgt"]["written"], res["rejected_total"]), (8, 3, 2))
        self.assertEqual(visible(self.server.rows("dfx_mysql_demo.customers_dim")), EXPECTED)
        self.assertEqual(len(list(csv.reader(open(self.tmp / "target_files" / "mysql_customer_rejects.csv")))), 3)   # header + the 2 bad CSV rows

    def test_mysql_to_csv_sample(self):
        self.server.source = {"columns": ["customer_id", "customer_name", "balance", "is_vip"],
                              "rows": [(1, "alice rao", decimal.Decimal("15000.50"), 1), (2, "  bob khan ", decimal.Decimal("800.00"), 0)]}
        res = self.run_spec(self.load("mysql_to_csv.json"), resolver=lambda n: dict(self.cfg))
        self.assertEqual(res["status"], "succeeded", res)
        rows = list(csv.DictReader(open(self.tmp / "target_files" / "mysql_active_customers.csv")))
        self.assertEqual([(r["customer_id"], r["balance"], r["is_vip"]) for r in rows], [("1", "15000.50", "1"), ("2", "800.00", "0")])

    def test_cli_connection_file_resolver(self):
        from engine.connectors.registry import resolver_from_file
        with mock.patch.dict(os.environ, {"DFX_SECRET_DEMO_MYSQL": "pw-from-env"}):
            cfg = resolver_from_file(str(SAMPLES / "mysql_connections.example.json"))("demo_mysql")
        self.assertEqual((cfg["type"], cfg["port"], cfg["password"], "secret_ref" in cfg), ("mysql", 3306, "pw-from-env", False))
        self.assertEqual(my.validate_config(cfg), [])


# ================================================================ target operator: row-level problems
class RejectTests(Base):
    def seed(self, *ids):
        self.server.tables["testdb.dim"]["rows"] = [{"customer_id": i, "customer_name": f"SEED{i}", "balance": None, "tier": None, "signup_date": None} for i in ids]

    def test_duplicate_key_rejects_only_that_row(self):
        self.seed(5)
        res = self.run_spec(spec("append"))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual((res["nodes"]["tgt"]["written"], res["nodes"]["tgt"]["rejected"]), (2, 1))
        self.assertTrue(res["balanced"], res)
        self.assertEqual(sorted(r["customer_id"] for r in self.server.rows()), [1, 5, 7])
        self.assertEqual(next(r for r in self.server.rows() if r["customer_id"] == 5)["customer_name"], "SEED5", "the existing row must be untouched")
        self.assertTrue(any(r["node"] == "tgt" and r["code"] == "MYSQL_1062" for r in res["rejects_sample"]), res["rejects_sample"])

    def test_rejects_are_written_to_the_rejects_file(self):
        self.seed(5)
        self.run_spec(spec("append", settings={"rejects_path": "out/rej.csv"}))
        text = (self.tmp / "out" / "rej.csv").read_text()
        self.assertIn("MYSQL_1062", text); self.assertIn("Duplicate entry", text)

    def test_error_policy_fail_rolls_everything_back(self):
        self.seed(5)
        res = self.run_spec(spec("append", settings={"error_policy": "fail"}))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["targets"]["tgt"]["status"], "rolled_back")
        self.assertEqual([r["customer_id"] for r in self.server.rows()], [5], "nothing from the failed run may be committed")

    def test_max_errors_threshold(self):
        self.seed(1, 5, 7)
        res = self.run_spec(spec("append", settings={"max_errors": 2}))     # 2 bad CSV rows + 3 duplicates > 2
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual([r["customer_id"] for r in self.server.rows()], [1, 5, 7])

    def test_null_into_not_null_column_is_rejected(self):
        (self.tmp / "nulls.csv").write_text("CUSTOMER_ID,CUSTOMER_NAME,STATUS,BALANCE,SIGNUP_DATE\n10,zed,ACTIVE,5000,2024-01-01\n11,tom,ACTIVE,6000,2024-01-02\n")
        sp = spec("append", csv_name="nulls.csv")
        sp["nodes"][2]["config"]["outputs"][0]["expr"] = "IIF(CUSTOMER_ID = 11, NULL, 'OK')"
        res = self.run_spec(sp)
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual([r["customer_id"] for r in self.server.rows()], [10])
        self.assertIn("MYSQL_1048", json.dumps(res["rejects_sample"], default=str))

    def test_nulls_are_fine_in_nullable_columns(self):
        (self.tmp / "n2.csv").write_text("CUSTOMER_ID,CUSTOMER_NAME,STATUS,BALANCE,SIGNUP_DATE\n20,amy,ACTIVE,5000,2024-01-01\n")
        sp = spec("append", csv_name="n2.csv")
        sp["nodes"][2]["config"]["outputs"][1]["expr"] = "NULL"
        res = self.run_spec(sp)
        self.assertEqual(res["status"], "succeeded", res)
        self.assertIsNone(self.server.rows()[0]["tier"])

    def test_value_too_long_is_rejected_not_truncated(self):
        self.server.tables["testdb.dim"] = dim_table(name_len=8)            # ALICE RAO (9) and GITA MENON (10) are too long, ESHA PATEL too
        res = self.run_spec(spec("append"))
        self.assertEqual(self.server.rows(), [])
        self.assertEqual(res["nodes"]["tgt"]["rejected"], 3)
        self.assertIn("MYSQL_1406", json.dumps(res["rejects_sample"], default=str))

    def test_incompatible_data_type_is_rejected(self):
        sp = spec("append"); sp["nodes"][3]["config"]["fields"][2] = {"target": "balance", "source": "TIER"}   # text into DECIMAL
        res = self.run_spec(sp)
        self.assertEqual((res["nodes"]["tgt"]["written"], res["nodes"]["tgt"]["rejected"]), (0, 3))
        self.assertIn("MYSQL_1366", json.dumps(res["rejects_sample"], default=str))
        self.assertEqual(self.server.rows(), [])


# ================================================================ target operator: validation and fatal failures
class TargetValidationTests(Base):
    def errors(self, sp, **kw):
        res = self.run_spec(sp, **kw)
        self.assertEqual(res["phase"], "validation", res)
        return res["validation_errors"]

    def test_missing_table(self):
        e = self.errors(spec("append", object="testdb.nope"))
        self.assertTrue(any("not found" in x for x in e), e)

    def test_missing_target_column(self):
        sp = spec("append"); sp["nodes"][3]["config"]["fields"].append({"target": "ghost", "source": "TIER"})
        self.assertTrue(any("'ghost' does not exist" in x for x in self.errors(sp)))

    def test_unmapped_not_null_column_is_reported(self):
        sp = spec("append"); sp["nodes"][3]["config"]["fields"] = [f for f in sp["nodes"][3]["config"]["fields"] if f["target"] != "customer_name"]
        e = self.errors(sp)
        self.assertTrue(any("NOT NULL without a default" in x and "customer_name" in x for x in e), e)
        self.assertFalse(any("loaded_at" in x for x in e), "columns with a default must not be flagged")

    def test_non_transactional_engine_is_refused(self):
        self.server.tables["testdb.dim"]["engine"] = "MyISAM"
        self.assertTrue(any("cannot roll back" in x and "MyISAM" in x for x in self.errors(spec("append"))))

    def test_upsert_keys_must_match_a_unique_index(self):
        self.server.tables["testdb.dim"]["unique"] = {}
        e = self.errors(spec("upsert"))
        self.assertTrue(any("do not match a PRIMARY KEY or UNIQUE index" in x for x in e), e)
        self.server.tables["testdb.dim"]["unique"] = {"PRIMARY": ["customer_id", "signup_date"]}
        self.assertTrue(any("do not match" in x for x in self.errors(spec("upsert"))))
        self.server.tables["testdb.dim"]["unique"] = {"uq_name": ["customer_name"]}
        self.assertTrue(any("do not match" in x for x in self.errors(spec("upsert"))))

    def test_upsert_needs_keys_that_are_target_columns(self):
        sp = spec("upsert"); del sp["nodes"][3]["config"]["keys"]
        self.assertTrue(any("needs config.keys" in x for x in self.errors(sp)))
        self.assertTrue(any("'nope'" in x for x in self.errors(spec("upsert", keys=["nope"]))))

    def test_truncate_needs_confirmation(self):
        self.assertTrue(any("confirm_truncate" in x for x in self.errors(spec("truncate_load"))))

    def test_unknown_strategy_and_bad_object(self):
        self.assertTrue(any("config.strategy" in x for x in self.errors(spec("merge"))))
        self.assertTrue(any("must look like database.table" in x for x in self.errors(spec("append", object="dim"))))

    def test_duplicate_targets_and_unknown_source_field(self):
        sp = spec("append"); sp["nodes"][3]["config"]["fields"].append({"target": "tier", "source": "TIER"})
        self.assertTrue(any("duplicate target" in x for x in self.errors(sp)))
        sp = spec("append"); sp["nodes"][3]["config"]["fields"][0]["source"] = "NOPE"
        self.assertTrue(any("'NOPE' does not exist upstream" in x for x in self.errors(sp)))

    def test_no_privileges_on_target_is_reported(self):
        self.server.tables.pop("testdb.dim")           # information_schema shows nothing the user may not see
        self.assertTrue(any("not found (or no privileges" in x for x in self.errors(spec("append"))))

    def test_connection_problems_are_clear(self):
        def missing(name): raise KeyError(name)
        def bad_secret(name): raise ValueError("secret DFX_SECRET_X is not set in the runtime environment")
        self.assertTrue(any("not found" in x for x in self.errors(spec(), resolver=missing)))
        self.assertTrue(any("is not set" in x for x in self.errors(spec(), resolver=bad_secret)))
        self.assertTrue(any("expected 'mysql'" in x for x in self.errors(spec(), resolver=lambda n: dict(CFG, type="postgres"))))
        res = run_spec(spec(), None, str(self.tmp))
        self.assertTrue(any("no connections are available" in x for x in res["validation_errors"]))

    def test_invalid_connection_settings_in_a_run(self):
        e = self.errors(spec(), resolver=lambda n: dict(CFG, port=99999))
        self.assertTrue(any("port" in x for x in e), e)
        self.assertEqual(self.server.connections, [], "an invalid port must not reach the network")

    def test_target_connection_failures_during_planning(self):
        for cfg, expect in ((dict(CFG, password="bad"), "username or password is incorrect"), (dict(CFG, host="gone"), "could not be resolved"),
                            (dict(CFG, port=1), "cannot reach the MySQL server"), (dict(CFG, database="missing_db"), "database does not exist")):
            e = self.errors(spec(), resolver=lambda n, c=cfg: dict(c))
            self.assertTrue(any(expect in x for x in e), e)
            self.assertNotIn(PASSWORD, json.dumps(e))


class FatalFailureTests(Base):
    def test_database_lost_mid_run_rolls_back_and_commits_nothing(self):
        self.server.tables["testdb.dim"]["rows"] = [{"customer_id": 99, "customer_name": "KEEP", "balance": None, "tier": None, "signup_date": None}]
        self.server.fail_after_inserts = (0, OperationalError(2013, "Lost connection to MySQL server during query"))
        res = self.run_spec(spec("truncate_load", confirm_truncate=True))
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual(res["targets"]["tgt"]["status"], "rolled_back")
        self.assertEqual([r["customer_id"] for r in self.server.rows()], [99], "the DELETE must be undone too")
        self.assertIn("connection to the server was lost", res["error"] if isinstance(res.get("error"), str) else json.dumps(res, default=str))
        self.assert_all_closed()
        self.assertFalse(any(c.committed for c in self.server.connections))

    def test_permission_denied_on_write_fails_the_run_cleanly(self):
        self.server.denied_insert = True
        res = self.run_spec(spec("append"))
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual(res["targets"]["tgt"]["status"], "rolled_back")
        self.assertIn("insufficient privileges", json.dumps(res, default=str))
        self.assertEqual(self.server.rows(), [])
        self.assert_all_closed()

    def test_failure_in_begin_closes_the_connection(self):
        self.server.denied_insert = True            # DELETE FROM is refused when truncate_load starts
        res = self.run_spec(spec("truncate_load", confirm_truncate=True))
        self.assertEqual(res["status"], "failed", res)
        self.assert_all_closed()

    def test_failure_in_second_batch_keeps_first_batch_uncommitted(self):
        self.server.fail_after_inserts = (1, OperationalError(2013, "Lost connection"))
        res = self.run_spec(spec("append"), batch_size=2)       # 3 rows -> 2 batches -> the second INSERT dies
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual(self.server.rows(), [])

    def test_failed_commit_does_not_escape_the_runner(self):
        real = FakeConn.commit
        def boom(self_): raise OperationalError(2013, "Lost connection to MySQL server during query")
        with mock.patch.object(FakeConn, "commit", boom):
            res = self.run_spec(spec("append"))
        self.assertEqual(res["status"], "failed", res)          # a double close / rollback on a dead connection must not raise out of run_spec
        self.assertEqual(self.server.rows(), [])
        self.assert_all_closed()

    def test_password_never_appears_in_any_result(self):
        for sp, kw in ((spec("upsert"), {}), (spec("append"), {"resolver": lambda n: dict(CFG, password="x")})):
            self.assertNotIn(PASSWORD, json.dumps(self.run_spec(sp, **kw), default=str))
        self.server.fail_after_inserts = (0, OperationalError(1045, f"Access denied ... {PASSWORD}"))
        self.assertNotIn(PASSWORD, json.dumps(self.run_spec(spec("append")), default=str))


class RegistrationAndIsolationTests(unittest.TestCase):
    def test_node_types_are_registered_next_to_postgres(self):
        from engine.spec import ALL_OPS
        self.assertTrue({"mysql_source", "mysql_target", "pg_source", "pg_target", "csv_source", "csv_target"} <= set(ALL_OPS))

    def test_engine_runs_without_the_driver_for_file_only_mappings(self):
        tmp = Path(tempfile.mkdtemp()); stage_sources(tmp, "customers.csv")
        sp = spec(); sp["nodes"][3] = {"id": "tgt", "type": "csv_target", "config": {"path": "out/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}
        with mock.patch.dict(sys.modules, {"pymysql": None}):
            res = run_spec(sp, None, str(tmp))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
        shutil.rmtree(tmp, True)

    def test_postgres_nodes_refuse_a_mysql_connection_and_vice_versa(self):
        sp = {"spec_version": "1.0", "mapping_id": "m", "nodes": [{"id": "s", "type": "pg_source", "config": {"connection": "c", "object": "public.t"}},
                                                                   {"id": "t", "type": "csv_target", "config": {"path": "o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
              "edges": [{"from": "s.out", "to": "t.in"}]}
        res = run_spec(sp, None, tempfile.gettempdir(), connections=lambda n: dict(CFG))
        self.assertTrue(any("expected 'postgres'" in e for e in res["validation_errors"]))

    def test_postgres_helpers_unchanged(self):
        self.assertEqual(pg.quote_ident('a"b'), '"a""b"')
        self.assertEqual(pg.parse_object("public.t"), ("public", "t"))


if __name__ == "__main__":
    unittest.main()
