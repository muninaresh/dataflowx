"""M46: SQL text handling and the workspace file rules (no database or server needed)."""
import os
import tempfile
import unittest
from pathlib import Path

from engine import sql_text as t
from engine import workspace_files as wf


def texts(sql, dialect="postgres"):
    return [s["sql"] for s in t.split_statements(sql, dialect)]


class Splitting(unittest.TestCase):
    def test_semicolons_in_strings_comments_and_dollar_quotes_do_not_split(self):
        self.assertEqual(texts("select ';'; -- a;b\nselect 2 /* ; */;"), ["select ';'", "select 2 /* ; */"])
        body = "create function f() returns int as $x$ select 1; $x$ language sql"
        self.assertEqual(texts(body + ";select 1"), [body, "select 1"])

    def test_comment_only_text_has_no_statement(self):
        self.assertEqual(texts("-- nothing\n/* here; */"), [])

    def test_mysql_delimiter_backslash_and_hash(self):
        out = texts("DELIMITER //\ncreate procedure p() begin select 1; end//\nDELIMITER ;\nselect 'it\\'s;'; # c;\n", "mysql")
        self.assertEqual(out, ["create procedure p() begin select 1; end", "select 'it\\'s;'"])

    def test_postgres_begin_atomic_stays_whole(self):
        self.assertEqual(len(texts("create function f() returns int language sql begin atomic select 1; end; select 2")), 2)

    def test_current_statement(self):
        s = t.split_statements("select 1;\nselect 2;\n")
        self.assertEqual(t.statement_at(s, 3)["sql"], "select 1")
        self.assertEqual(t.statement_at(s, 12)["sql"], "select 2")
        self.assertEqual(t.statement_at(s, 20)["sql"], "select 2")


class Safety(unittest.TestCase):
    def test_destructive_statements_need_confirmation(self):
        for sql in ("drop table a", "TRUNCATE a", "delete from a", "update a set x=1", "alter table a drop column x", "-- x\n DROP schema s"):
            self.assertTrue(t.danger(sql), sql)
        for sql in ("delete from a where id=1", "select 'drop table a'", "insert into a values (1)", "update a set x=1 where id=2"):
            self.assertIsNone(t.danger(sql), sql)

    def test_read_only_allows_only_reads(self):
        for sql in ("select 1", "show tables", "explain select 1", "with a as (select 1) select * from a"):
            self.assertTrue(t.allowed_read_only(sql), sql)
        for sql in ("delete from a", "set session characteristics as transaction read write", "with d as (delete from a returning *) select * from d", "select * into b from a"):
            self.assertFalse(t.allowed_read_only(sql), sql)

    def test_passwords_are_masked(self):
        for sql in ("create role x password 'hunter2'", "CREATE USER u IDENTIFIED BY 'hunter2'", "alter user u identified with mysql_native_password by 'hunter2'", "SET PASSWORD = 'hunter2'"):
            self.assertNotIn("hunter2", t.redact(sql), sql)
        self.assertEqual(t.redact("select 'password' from a"), "select 'password' from a")


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root, self.outside = base / "ws", base / "outside"
        for d in (self.root, self.outside, self.root / ".git", self.root / ".venv"):
            d.mkdir()
        (self.outside / "secret.txt").write_text("outside")
        (self.root / ".env").write_text("KEY=1")
        (self.root / ".env.example").write_text("KEY=")
        (self.root / ".git" / "config").write_text("x")
        (self.root / ".venv" / "pyvenv.cfg").write_text("x")
        (self.root / "a.txt").write_text("one")
        os.symlink(self.outside, self.root / "link_out")
        os.symlink(self.root / ".env", self.root / "alias")
        self.ws = wf.Workspace({"workspace": self.root})

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, *args, error=wf.FileError):
        with self.assertRaises(error):
            self.ws.read("workspace", *args)

    def test_traversal_absolute_paths_and_links_are_refused(self):
        for p in ("../outside/secret.txt", "/etc/passwd", "a/../../outside/secret.txt", "link_out/secret.txt", "a\\..\\b", "x\0y"):
            self.refused(p)
        with self.assertRaises(wf.FileError):
            self.ws.write("nope", "a", "x", create=True)

    def test_secrets_git_and_environments(self):
        self.refused(".env", error=wf.Forbidden)
        self.refused("alias", error=wf.Forbidden)          # a link to a secret is a secret
        self.refused(".git/config", error=wf.NotFound)
        self.assertEqual(self.ws.read("workspace", ".env.example")["content"], "KEY=")
        self.assertEqual(self.ws.read("workspace", ".venv/pyvenv.cfg")["content"], "x")
        self.assertNotIn(".git", [e["name"] for e in self.ws.list("workspace")["entries"]])
        for call in (lambda: self.ws.delete("workspace", ".venv", True), lambda: self.ws.delete("workspace", ".env"),
                     lambda: self.ws.write("workspace", ".env", "x", create=True), lambda: self.ws.delete("workspace", ""),
                     lambda: self.ws.transfer("workspace", "a.txt", ".git/a.txt")):
            with self.assertRaises(wf.FileError):
                call()

    def test_create_save_conflict_copy_move_delete(self):
        ws, r = self.ws, "workspace"
        ws.mkdir(r, "d")
        etag = ws.write(r, "d/f.sql", "select 1", create=True)["etag"]
        with self.assertRaises(wf.Conflict):
            ws.write(r, "d/f.sql", "x", create=True)
        with self.assertRaises(wf.Conflict):
            ws.write(r, "d/f.sql", "select 2", etag="stale")
        ws.write(r, "d/f.sql", "select 2", etag=etag)
        ws.transfer(r, "d/f.sql", "d/g.sql")
        ws.transfer(r, "d/g.sql", "h.sql", move=True)
        self.assertEqual(ws.read(r, "h.sql")["content"], "select 2")
        with self.assertRaises(wf.Conflict):
            ws.transfer(r, "h.sql", "a.txt")
        with self.assertRaises(wf.Conflict):
            ws.delete(r, "d")
        ws.delete(r, "d", recursive=True)
        self.assertFalse((self.root / "d").exists())

    def test_a_folder_holding_a_secret_cannot_be_removed_as_a_whole(self):
        (self.root / "p").mkdir()
        (self.root / "p" / "server.key").write_text("k")
        with self.assertRaises(wf.Forbidden):
            self.ws.delete("workspace", "p", recursive=True)

    def test_large_and_binary_files(self):
        (self.root / "big.csv").write_bytes(b"a,b\n" * 700_000)
        big = self.ws.read("workspace", "big.csv")
        self.assertTrue(big["partial"] and big["read_only"] and len(big["content"]) <= wf.PREVIEW)
        (self.root / "bin").write_bytes(b"\0\1\2")
        self.assertTrue(self.ws.read("workspace", "bin")["binary"])

    def test_default_root_and_configured_roots(self):
        self.assertEqual(list(wf.roots("", "/data")), ["workspace"])
        self.assertEqual(list(wf.roots("a=/srv/a; bad=relative; all=/")), ["a"])
