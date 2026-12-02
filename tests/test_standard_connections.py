"""Standard connection management: naming rules, encrypted passwords, file connections, generic Source / Target nodes.
Pure-Python tests (no web framework, no database server)."""
import json, os, re, tempfile, unittest
from pathlib import Path

from cryptography.fernet import Fernet

from engine import connection_types as ct
from engine import secret_store
from engine.connection_public import public_row
from engine.connectors import files as filesconn
from engine.endpoints import lower_node, lower_spec
from engine.ops import SpecError
from engine.runner import run_spec

ROOT = Path(__file__).resolve().parent.parent
KEY = Fernet.generate_key().decode()


class NamingTests(unittest.TestCase):
    def test_prefix_is_applied_by_type(self):
        self.assertEqual(ct.apply_prefix("postgres", "PostgreSQL_Prod"), "db_PostgreSQL_Prod")
        self.assertEqual(ct.apply_prefix("mysql", "Dev"), "db_Dev")
        self.assertEqual(ct.apply_prefix("file", "Customer_Data"), "ff_Customer_Data")
        self.assertEqual(ct.prefix_for("file"), "ff_")

    def test_prefix_cannot_be_duplicated(self):
        for typed in ("db_Prod", "DB_Prod", "db_db_Prod", " db_Prod "):
            self.assertEqual(ct.apply_prefix("postgres", typed), "db_Prod", typed)
        self.assertEqual(ct.apply_prefix("file", "ff_ff_Orders_Input"), "ff_Orders_Input")

    def test_bad_names_are_refused_with_a_message(self):
        for bad in ("", "   ", "db_", "has space", "-lead", "a/b", "x" * 80):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ct.apply_prefix("postgres", bad)

    def test_server_requires_the_prefix_exactly_once(self):
        self.assertEqual(ct.check_new_name("postgres", "db_PostgreSQL_Prod"), "db_PostgreSQL_Prod")
        for bad in ("PostgreSQL_Prod", "ff_Orders", "db_db_Prod", "db_"):
            with self.assertRaises(ValueError, msg=bad):
                ct.check_new_name("postgres", bad)
        with self.assertRaises(ValueError):
            ct.check_new_name("file", "db_Orders")

    def test_strip_prefix_keeps_legacy_names_whole(self):
        self.assertEqual(ct.strip_prefix("postgres", "db_Prod"), "Prod")
        self.assertEqual(ct.strip_prefix("postgres", "demo_pg"), "demo_pg")

    def test_registry_is_consistent(self):
        for t, info in ct.CONNECTION_TYPES.items():
            self.assertIn(info["category"], ct.CATEGORIES)
            self.assertTrue(info["source_op"] and info["target_op"])
        with self.assertRaises(ValueError):
            ct.category_of("oracle")

    def test_browser_and_server_registries_agree(self):
        js = (ROOT / "frontend/js/connections.js").read_text()
        for cat, info in ct.CATEGORIES.items():
            self.assertRegex(js, rf'value: "{cat}", label: "{info["label"]}", prefix: "{re.escape(info["prefix"])}"')
        for t, info in ct.CONNECTION_TYPES.items():
            self.assertRegex(js, rf'\["{t}", "{re.escape(info["label"])}", "{info["category"]}"\]')
        ep = (ROOT / "frontend/js/endpoint.js").read_text()
        for t, info in ct.CONNECTION_TYPES.items():
            self.assertIn(f'{t}: {{ source: "{info["source_op"]}", target: "{info["target_op"]}" }}', ep)


class SecretStoreTests(unittest.TestCase):
    def test_round_trip_and_ciphertext_hides_the_password(self):
        token = secret_store.encrypt("S3cret-pw!", KEY)
        self.assertTrue(token.startswith("fx1:"))
        self.assertNotIn("S3cret", token)
        self.assertEqual(secret_store.decrypt(token, KEY), "S3cret-pw!")
        self.assertNotEqual(token, secret_store.encrypt("S3cret-pw!", KEY), "each encryption is salted")

    def test_no_key_means_no_storage_and_the_message_is_safe(self):
        with self.assertRaises(secret_store.SecretStoreError) as cm:
            secret_store.encrypt("pw", "")
        self.assertIn("DATAFLOWX_SECRET_KEY", str(cm.exception))
        self.assertFalse(secret_store.is_configured(""))
        self.assertTrue(secret_store.is_configured(KEY))

    def test_wrong_or_invalid_key(self):
        token = secret_store.encrypt("pw", KEY)
        with self.assertRaises(secret_store.SecretStoreError) as cm:
            secret_store.decrypt(token, Fernet.generate_key().decode())
        self.assertNotIn("pw", str(cm.exception).replace("password", ""))
        with self.assertRaises(secret_store.SecretStoreError):
            secret_store.encrypt("pw", "not-a-key")
        with self.assertRaises(secret_store.SecretStoreError):
            secret_store.decrypt("plaintext", KEY)

    def test_key_rotation(self):
        old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        token = secret_store.encrypt("pw", old)
        self.assertEqual(secret_store.decrypt(token, f"{new},{old}"), "pw", "the old key still decrypts after rotating")
        self.assertEqual(secret_store.decrypt(secret_store.encrypt("pw", f"{new},{old}"), new), "pw", "new data uses the first key")

    def test_empty_and_oversized_passwords_refused(self):
        for bad in ("", "x" * 513, None):
            with self.assertRaises(secret_store.SecretStoreError):
                secret_store.encrypt(bad, KEY)


class PublicViewTests(unittest.TestCase):
    ROW = {"id": "1", "workspace_id": "w", "name": "db_X", "type": "postgres", "config": {"host": "h"}, "secret_ref": None,
           "created_at": "t", "has_password": True, "secret_enc": "fx1:AAAA", "password": "leak", "created_by": "u"}

    def test_whitelist_never_exposes_secrets(self):
        out = public_row(self.ROW)
        self.assertTrue(out["has_password"])
        self.assertEqual(out["category"], "database")
        text = json.dumps(out)
        for forbidden in ("secret_enc", "fx1:", "leak", "created_by"):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("password", {k for k in out if k != "has_password"})

    def test_has_password_false_without_secret(self):
        self.assertFalse(public_row({**self.ROW, "has_password": False})["has_password"])

    def test_route_layer_uses_the_whitelist_and_never_selects_ciphertext_into_lists(self):
        src = (ROOT / "backend/app/routes_connections.py").read_text()
        self.assertIn("(secret_enc IS NOT NULL) AS has_password", src)
        self.assertIn("exclude=True", src, "the password field is excluded from any model dump")
        self.assertIn("RequestValidationError", (ROOT / "backend/app/main.py").read_text(), "422 responses must not echo submitted values")


class FileConnectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "customers" / "sub").mkdir(parents=True)
        (self.root / "customers" / "a.csv").write_text("id,name\n1,x\n2,y\n")
        (self.root / "customers" / "notes.pdf").write_text("no")
        (self.root / "customers" / "sub" / "b.csv").write_text("id\n9\n")
        (self.root / "secret.csv").write_text("id\n1\n")
        self.cfg = {"directory": "customers", "delimiter": ","}

    def test_listing_shows_folders_first_and_only_flat_files(self):
        r = filesconn.list_files(self.cfg, self.root)
        self.assertEqual([(e["name"], e["kind"]) for e in r["entries"]], [("sub", "folder"), ("a.csv", "file")])
        self.assertEqual(filesconn.list_files(self.cfg, self.root, "sub")["entries"][0]["path"], "sub/b.csv")

    def test_cannot_leave_the_connection_folder(self):
        for bad in ("..", "../secret.csv", "sub/../../secret.csv", "/etc/passwd", "C:/x"):
            with self.assertRaises(ValueError, msg=bad):
                filesconn.list_files(self.cfg, self.root, bad)
            with self.assertRaises(ValueError, msg=bad):
                filesconn.preview(self.cfg, self.root, bad)

    def test_symlink_out_of_the_folder_is_hidden_and_refused(self):
        try:
            os.symlink(self.root / "secret.csv", self.root / "customers" / "link.csv")
        except OSError:
            self.skipTest("symlinks unavailable")
        names = [e["name"] for e in filesconn.list_files(self.cfg, self.root)["entries"]]
        self.assertNotIn("link.csv", names)
        with self.assertRaises(ValueError):
            filesconn.preview(self.cfg, self.root, "link.csv")

    def test_preview_and_test(self):
        header, rows = filesconn.preview(self.cfg, self.root, "a.csv")
        self.assertEqual((header, rows), (["id", "name"], [["1", "x"], ["2", "y"]]))
        self.assertEqual(filesconn.test(self.cfg, self.root)["files"], 1)
        with self.assertRaises(ValueError):
            filesconn.test({"directory": "missing"}, self.root)

    def test_config_validation(self):
        self.assertEqual(filesconn.validate_config(self.cfg), [])
        for bad in ({"directory": "/abs"}, {"directory": "a/../b"}, {"directory": "C:\\x"}, {"directory": "ok", "delimiter": ",,"}):
            self.assertTrue(filesconn.validate_config(bad), bad)
        self.assertEqual(filesconn.to_data_path({"directory": "customers/"}, "sub/b.csv"), "customers/sub/b.csv")
        self.assertEqual(filesconn.to_data_path({"directory": ""}, "a.csv"), "a.csv")


class GenericEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "in").mkdir()
        (self.root / "in" / "c.csv").write_text("id,name\n1,a\n2,b\n3,c\n")
        self.conns = {"ff_In": {"type": "file", "directory": "in", "delimiter": ","}, "ff_Out": {"type": "file", "directory": "out"},
                      "db_PG": {"type": "postgres", "host": "h", "database": "d", "user": "u"}, "db_My": {"type": "mysql", "host": "h", "database": "d", "user": "u"}}
        def resolve(name):
            return self.conns[name]
        self.resolve = resolve

    def spec(self, src, tgt):
        return {"spec_version": "1.0", "nodes": [{"id": "s", "type": "source", "config": src}, {"id": "t", "type": "target", "config": tgt}],
                "edges": [{"from": "s.out", "to": "t.in"}]}

    def test_file_to_file_runs_end_to_end(self):
        spec = self.spec({"connection": "ff_In", "path": "c.csv"}, {"connection": "ff_Out", "path": "copy.csv", "strategy": "truncate_load", "confirm_truncate": True})
        r = run_spec(spec, {}, str(self.root), connections=self.resolve)
        self.assertEqual(r["status"], "succeeded", r.get("validation_errors"))
        self.assertEqual(r["nodes"]["t"]["written"], 3)
        self.assertEqual((self.root / "out" / "copy.csv").read_text().splitlines()[0], "id,name")
        self.assertEqual(r["nodes"]["s"]["type"], "csv_source", "statistics name the operator that ran")

    def test_connection_type_decides_the_operator(self):
        cases = [("source", "db_PG", {"object": "public.t"}, "pg_source"), ("source", "db_PG", {"query": "select 1"}, "pg_source"),
                 ("source", "db_My", {"object": "d.t"}, "mysql_source"), ("target", "db_PG", {"object": "public.t"}, "pg_target"),
                 ("target", "db_My", {"object": "d.t"}, "mysql_target"), ("source", "ff_In", {"path": "c.csv"}, "csv_source"),
                 ("target", "ff_Out", {"path": "o.csv"}, "csv_target")]
        for kind, conn, extra, expected in cases:
            t, cfg = lower_node({"id": "n", "type": kind, "config": {"connection": conn, **extra}}, self.resolve)
            self.assertEqual(t, expected, (kind, conn))
        t, cfg = lower_node({"id": "n", "type": "source", "config": {"connection": "ff_In", "path": "sub/c.csv"}}, self.resolve)
        self.assertEqual((cfg["path"], cfg["delimiter"]), ("in/sub/c.csv", ","))

    def test_clear_errors_for_incomplete_nodes(self):
        def errors(src, tgt=None):
            r = run_spec(self.spec(src, tgt or {"connection": "ff_Out", "path": "o.csv"}), {}, str(self.root), connections=self.resolve)
            return r.get("validation_errors", [])
        self.assertTrue(any("select a connection" in e for e in errors({})))
        self.assertTrue(any("'nope' not found" in e for e in errors({"connection": "nope", "path": "c.csv"})))
        self.assertTrue(any("select a file" in e for e in errors({"connection": "ff_In"})))
        self.assertTrue(any("select a table or enter a SQL query" in e for e in errors({"connection": "db_PG"})))
        self.assertTrue(any("select a table or enter a SQL query" in e for e in errors({"connection": "db_PG", "object": "a.b", "query": "select 1"})))
        self.assertTrue(any("cannot be a target" in e for e in errors({"connection": "ff_In", "path": "c.csv"}, {"connection": "db_PG", "query": "select 1", "object": "a.b"})))
        self.assertTrue(any("select a table" in e for e in errors({"connection": "ff_In", "path": "c.csv"}, {"connection": "db_PG"})))

    def test_paths_cannot_escape_the_connection_folder(self):
        for bad in ("../x.csv", "/etc/passwd", "a/../../x.csv"):
            r = run_spec(self.spec({"connection": "ff_In", "path": bad}, {"connection": "ff_Out", "path": "o.csv"}), {}, str(self.root), connections=self.resolve)
            self.assertEqual(r["status"], "failed", bad)
            self.assertTrue(any("outside" in e for e in r["validation_errors"]), bad)

    def test_no_connection_resolver_is_reported_not_crashed(self):
        r = run_spec(self.spec({"connection": "ff_In", "path": "c.csv"}, {"connection": "ff_Out", "path": "o.csv"}), {}, str(self.root))
        self.assertEqual(r["status"], "failed")
        self.assertTrue(any("no connections are available" in e for e in r["validation_errors"]))

    def test_legacy_nodes_still_run_unchanged(self):
        spec = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "in/c.csv"}},
                {"id": "t", "type": "csv_target", "config": {"path": "legacy_out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "t.in"}]}
        self.assertEqual(run_spec(spec, {}, str(self.root))["status"], "succeeded")
        self.assertIs(lower_spec(spec, None), spec, "a spec without standard nodes is returned untouched")

    def test_saved_spec_is_not_modified_by_running(self):
        spec = self.spec({"connection": "ff_In", "path": "c.csv"}, {"connection": "ff_Out", "path": "o.csv", "strategy": "truncate_load", "confirm_truncate": True})
        before = json.dumps(spec, sort_keys=True)
        run_spec(spec, {}, str(self.root), connections=self.resolve)
        self.assertEqual(json.dumps(spec, sort_keys=True), before)

    def test_downstream_transformations_see_the_columns(self):
        spec = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "source", "config": {"connection": "ff_In", "path": "c.csv", "schema": {"id": "integer"}}},
                {"id": "f", "type": "filter", "config": {"condition": "id > 1"}},
                {"id": "t", "type": "target", "config": {"connection": "ff_Out", "path": "f.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "f.in"}, {"from": "f.out", "to": "t.in"}]}
        r = run_spec(spec, {}, str(self.root), connections=self.resolve)
        self.assertEqual((r["status"], r["nodes"]["t"]["written"]), ("succeeded", 2), r.get("validation_errors"))


class LookupThroughConnectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ref").mkdir()
        (self.root / "ref" / "cust.csv").write_text("id,name\n1,Ann\n2,Bob\n")
        (self.root / "orders.csv").write_text("oid,cust\n10,1\n11,2\n12,9\n")
        self.conns = {"ff_Ref": {"type": "file", "directory": "ref", "delimiter": ","}, "ff_Root": {"type": "file", "directory": ""}}

    def run_lookup(self, source, conns=True):
        spec = {"spec_version": "1.0", "nodes": [
            {"id": "s", "type": "csv_source", "config": {"path": "orders.csv", "schema": {"oid": "integer", "cust": "integer"}}},
            {"id": "l", "type": "lookup", "config": {"source": source, "conditions": [{"input": "cust", "operator": "=", "lookup": "id"}], "return_fields": [{"field": "name", "output": "cust_name"}]}},
            {"id": "t", "type": "csv_target", "config": {"path": "out/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
            "edges": [{"from": "s.out", "to": "l.in"}, {"from": "l.out", "to": "t.in"}]}
        return run_spec(spec, {}, str(self.root), connections=(lambda n: self.conns[n]) if conns else None)

    def test_standard_source_shape_reads_the_file_inside_the_connection_folder(self):
        r = self.run_lookup({"connection": "ff_Ref", "path": "cust.csv", "schema": {"id": "integer"}})
        self.assertEqual(r["status"], "succeeded", r.get("validation_errors"))
        self.assertEqual(r["nodes"]["l"]["details"]["matched"], 2)
        rows = (self.root / "out" / "o.csv").read_text().splitlines()
        self.assertIn("10,1,Ann", rows)

    def test_older_explicit_type_shape_still_works(self):
        r = self.run_lookup({"type": "csv", "path": "ref/cust.csv", "schema": {"id": "integer"}}, conns=False)
        self.assertEqual(r["status"], "succeeded", r.get("validation_errors"))

    def test_clear_messages(self):
        def errs(src, conns=True):
            return " | ".join(self.run_lookup(src, conns).get("validation_errors", []))
        self.assertIn("select a file", errs({"connection": "ff_Ref"}))
        self.assertIn("'nope' not found", errs({"connection": "nope", "path": "x.csv"}))
        self.assertIn("outside the connection's folder", errs({"connection": "ff_Ref", "path": "../orders.csv"}))
        self.assertIn("no connections are available", errs({"connection": "ff_Ref", "path": "cust.csv"}, conns=False))


class MigrationTests(unittest.TestCase):
    def test_migration_adds_file_type_and_encrypted_column(self):
        sql = (ROOT / "db/migrations/009_connection_standard.sql").read_text()
        self.assertIn("'file'", sql)
        self.assertIn("secret_enc", sql)
        self.assertIn("connections_one_secret", sql)
        self.assertNotIn("DROP COLUMN", sql)


if __name__ == "__main__":
    unittest.main()
