"""M38 test helper: the database setup of the Stored Procedure tests. The configuration comes from DFX_M38_PG / DFX_M38_MYSQL (JSON with
host, port, database, user, password); a database that cannot be reached means those tests are SKIPPED, never faked."""
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SQL = ROOT / "samples" / "sql"
PG = {"host": "127.0.0.1", "port": 5433, "database": "dfx_sp_test", "user": "dfx_sp", "password": "dfxpass", "type": "postgres"}
MY = {"host": "127.0.0.1", "port": 3307, "database": "dfx_sp_test", "user": "dfx", "password": "dfxpass", "type": "mysql"}
PG.update(json.loads(os.environ.get("DFX_M38_PG", "{}")))
MY.update(json.loads(os.environ.get("DFX_M38_MYSQL", "{}")))


def pg_available():
    try:
        from engine.connectors import postgres as pg
        pg.connect(PG).close()
        return True
    except Exception:
        return False


def mysql_available():
    try:
        from engine.connectors import mysql as my
        my.connect(MY).close()
        return True
    except Exception:
        return False


def load_pg():
    from engine.connectors import postgres as pg
    conn = pg.connect(PG)
    try:
        conn.autocommit = True
        conn.execute((SQL / "m38_stored_procedure_postgres.sql").read_text())
    finally:
        conn.close()


def split_mysql(text):
    """Statements of a mysql-client script that uses DELIMITER."""
    out, delim, buf = [], ";", []
    for line in text.splitlines():
        m = re.match(r"^\s*DELIMITER\s+(\S+)\s*$", line, re.I)
        if m:
            delim = m.group(1)
            continue
        if line.strip().startswith("--") and not buf:
            continue
        buf.append(line)
        if line.rstrip().endswith(delim):
            stmt = "\n".join(buf).rstrip()
            out.append(stmt[: -len(delim)].strip())
            buf = []
    if "".join(buf).strip():
        out.append("\n".join(buf).strip())
    return [s for s in out if s]


def load_mysql():
    from engine.connectors import mysql as my
    conn = my.connect(MY)
    try:
        with conn.cursor() as cur:
            for stmt in split_mysql((SQL / "m38_stored_procedure_mysql.sql").read_text()):
                cur.execute(stmt)
        conn.commit()
    finally:
        conn.close()


def query(dialect, sql, args=None):
    from engine.connectors import mysql as my
    from engine.connectors import postgres as pg
    conn = (pg if dialect == "postgres" else my).connect(PG if dialect == "postgres" else MY)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return list(cur.fetchall()) if cur.description else []
    finally:
        conn.close()


def execute(dialect, sql, args=None):
    from engine.connectors import mysql as my
    from engine.connectors import postgres as pg
    conn = (pg if dialect == "postgres" else my).connect(PG if dialect == "postgres" else MY)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
        conn.commit()
    finally:
        conn.close()

# a second user that may connect and look but not execute (tests of "permission denied"); created by the setup notes in docs/STORED_PROCEDURE.md
PG_LIMITED = dict(PG, user="dfx_noexec", password="dfxpass")
MY_LIMITED = dict(MY, user="dfx_noexec", password="dfxpass")
PG_LIMITED.update(json.loads(os.environ.get("DFX_M38_PG_LIMITED", "{}")))
MY_LIMITED.update(json.loads(os.environ.get("DFX_M38_MYSQL_LIMITED", "{}")))


def can_connect(dialect, cfg):
    try:
        from engine.connectors import mysql as my
        from engine.connectors import postgres as pg
        (pg if dialect == "postgres" else my).connect(cfg).close()
        return True
    except Exception:
        return False
