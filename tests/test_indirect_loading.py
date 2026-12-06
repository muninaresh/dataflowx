"""M29: Direct and Indirect (file list) flat file loading.

Pure-Python tests on the real engine (no web framework, no database server): a temporary data root holds a file connection's folder
("in"), data files, list files and outputs; every case runs the real runner, validator or operator.
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from engine import filelist
from engine.analysis import analyze_spec
from engine.connectors import files as filesconn
from engine.endpoints import lower_node
from engine.ops import CsvSource, FileReadError, SpecError
from engine.runner import run_spec
from engine.spec import build_plan

ROOT = Path(__file__).resolve().parent.parent
HEADER = "id,name,amount"


def rows_of(prefix, n, start=1):
    return "".join(f"{prefix}{i},name{prefix}{i},{i}.5\n" for i in range(start, start + n))


class Env(unittest.TestCase):
    """A data root with the file connection ff_In (folder 'in') and an output folder."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.inp = self.root / "in"
        self.inp.mkdir()
        (self.root / "out").mkdir()
        self.conns = {"ff_In": {"type": "file", "directory": "in", "delimiter": ","},
                      "ff_Root": {"type": "file", "directory": "", "delimiter": ","}}

    # ---- helpers
    def resolve(self, name):
        if name not in self.conns:
            raise KeyError(name)
        return self.conns[name]

    def data(self, name, body=None, header=HEADER, folder=None):
        d = self.inp if folder is None else self.inp / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(header + "\n" + (body if body is not None else rows_of(Path(name).stem, 3)), encoding="utf-8")
        return d / name

    def listing(self, *names, name="files.txt", raw=None, newline="\n"):
        text = raw if raw is not None else newline.join(names) + newline
        (self.inp / name).write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        return name

    def spec(self, source_cfg, nodes=(), edges=None, conn="ff_In", settings=None):
        """source -> (transformations) -> csv target out/o.csv."""
        nodes = list(nodes)
        chain = ["src"] + [n["id"] for n in nodes] + ["tgt"]
        return {"spec_version": "1.0", "settings": settings or {},
                "nodes": [{"id": "src", "type": "source", "config": {"connection": conn, **source_cfg}}, *nodes,
                          {"id": "tgt", "type": "csv_target", "config": {"path": "out/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": edges or [{"from": a, "to": b} for a, b in zip(chain, chain[1:])]}

    def execute(self, source_cfg, **kw):
        return run_spec(self.spec(source_cfg, **kw), {}, str(self.root), connections=self.resolve)

    def indirect(self, list_file="files.txt", **extra):
        return {"load_method": "indirect", "list_file": list_file, **extra}

    def out_rows(self):
        lines = (self.root / "out" / "o.csv").read_text(encoding="utf-8").splitlines()
        return lines[0], lines[1:]

    def errors(self, source_cfg, **kw):
        r = self.execute(source_cfg, **kw)
        self.assertEqual(r["status"], "failed", r)
        return r.get("validation_errors") or [r.get("error")]


# --------------------------------------------------------------------------------------------- Direct loading (must be unchanged)
class DirectLoading(Env):
    def test_direct_generic_source_reads_one_file(self):
        self.data("c1.csv")
        r = self.execute({"path": "c1.csv", "schema": {"amount": "decimal"}})
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["nodes"]["src"]["rows_out"], 3)
        self.assertNotIn("details", r["nodes"]["src"], "a Direct source reports no file-list statistics")
        self.assertEqual(self.out_rows()[0], HEADER)

    def test_direct_lowering_is_exactly_the_m28_shape(self):
        node = {"id": "src", "type": "source", "config": {"connection": "ff_In", "path": "sub/c1.csv", "schema": {"id": "integer"}}}
        ctype, cfg = lower_node(node, self.resolve)
        self.assertEqual(ctype, "csv_source")
        self.assertEqual(cfg, {"connection": "ff_In", "path": "in/sub/c1.csv", "schema": {"id": "integer"}, "delimiter": ","})

    def test_a_node_saved_before_m29_has_no_load_method_and_loads_directly(self):
        self.data("c1.csv")
        spec = self.spec({"path": "c1.csv"})
        self.assertNotIn("load_method", spec["nodes"][0]["config"])
        self.assertEqual(run_spec(spec, {}, str(self.root), connections=self.resolve)["status"], "succeeded")

    def test_explicit_direct_ignores_leftover_list_settings(self):
        self.data("c1.csv")
        node = {"id": "src", "type": "source", "config": {"connection": "ff_In", "path": "c1.csv", "load_method": "direct",
                                                          "list_file": "x.txt", "source_directory": "d", "on_file_error": "skip"}}
        _, cfg = lower_node(node, self.resolve)
        for k in ("load_method", "list_file", "source_directory", "on_file_error", "base_directory"):
            self.assertNotIn(k, cfg)
        self.assertEqual(self.execute({"path": "c1.csv", "load_method": "direct", "list_file": "x.txt"})["status"], "succeeded")

    def test_unknown_load_method_is_refused(self):
        self.data("c1.csv")
        msgs = self.errors({"path": "c1.csv", "load_method": "wildcard"})
        self.assertTrue(any("Direct or Indirect" in m for m in msgs), msgs)

    def test_direct_still_needs_a_file(self):
        self.assertTrue(any("select a file" in m for m in self.errors({})))

    def test_file_format_settings_still_apply(self):
        (self.inp / "semi.csv").write_bytes("id;name;amount\n1;Zoë;2.5\n2;;3.5\n".encode("latin-1"))
        r = self.execute({"path": "semi.csv", "delimiter": ";", "encoding": "latin-1", "schema": {"id": "integer", "amount": "decimal"}})
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(self.out_rows()[1][0], "1,Zoë,2.5")
        self.assertEqual(self.out_rows()[1][1], "2,,3.5", "an empty cell is still NULL")

    def test_direct_row_messages_are_unchanged(self):
        self.data("c1.csv", "1,a,2.5\n2,b,oops\n3,c\n")
        r = self.execute({"path": "c1.csv", "schema": {"amount": "decimal"}})
        self.assertEqual(r["status"], "succeeded_with_warnings")
        msgs = sorted(x["message"] for x in r["rejects_sample"])
        self.assertEqual(msgs, ["line 3: amount: cannot convert 'oops' to decimal", "line 4: wrong number of columns"], "no file name is added for a Direct file")

    def test_legacy_csv_source_node_still_runs(self):
        self.data("c1.csv")
        spec = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "in/c1.csv"}},
                                                  {"id": "t", "type": "csv_target", "config": {"path": "out/o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s", "to": "t"}]}
        self.assertEqual(run_spec(spec, {}, str(self.root))["status"], "succeeded")

    def test_direct_source_does_not_use_file_list_statistics_or_warning_status(self):
        self.data("c1.csv")
        op = build_plan(self.spec({"path": "c1.csv"}), str(self.root), None, self.resolve).ops["src"]
        self.assertFalse(op.run_warning)
        self.assertFalse(hasattr(op, "details"))


# --------------------------------------------------------------------------------------------- Indirect loading
class IndirectBasics(Env):
    def test_single_file_in_the_list(self):
        self.data("customer_001.csv", rows_of("a", 4))
        self.listing("customer_001.csv")
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["nodes"]["src"]["rows_out"], 4)
        self.assertEqual(self.out_rows()[0], HEADER)

    def test_several_files_form_one_stream_in_list_order(self):
        self.data("b.csv", rows_of("b", 2))
        self.data("a.csv", rows_of("a", 3))
        self.data("c.csv", rows_of("c", 1))
        self.listing("b.csv", "a.csv", "c.csv")
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "succeeded", r)
        ids = [line.split(",")[0] for line in self.out_rows()[1]]
        self.assertEqual(ids, ["b1", "b2", "a1", "a2", "a3", "c1"], "the order of the list file is kept")
        self.assertEqual(r["nodes"]["src"]["rows_in"], 6)
        self.assertTrue(r["balanced"])

    def test_blank_lines_and_surrounding_white_space_are_ignored(self):
        self.data("a.csv", rows_of("a", 1))
        self.data("b.csv", rows_of("b", 1))
        self.listing(raw="\n\n   a.csv   \n\t\n\tb.csv\t\n\n")
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["nodes"]["src"]["details"]["files_listed"], 2)
        self.assertEqual(r["nodes"]["src"]["details"]["blank_lines_ignored"], 4)

    def test_windows_line_endings_bom_and_backslashes(self):
        self.data("a.csv", rows_of("a", 1))
        self.data("b.csv", rows_of("b", 1), folder="sub")
        self.listing(raw="\ufeffa.csv\r\nsub\\b.csv\r\n")
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual([x.split(",")[0] for x in self.out_rows()[1]], ["a1", "b1"])

    def test_relative_paths_resolve_against_the_source_directory(self):
        self.data("a.csv", rows_of("a", 2), folder="batch")
        self.data("b.csv", rows_of("b", 2), folder="batch/deeper")
        self.listing("a.csv", "deeper/b.csv", name="lists.txt")
        r = self.execute(self.indirect("lists.txt", source_directory="batch"))
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["nodes"]["src"]["rows_out"], 4)
        self.assertEqual(r["nodes"]["src"]["details"]["source_directory"], "batch")

    def test_list_file_can_live_outside_the_source_directory(self):
        self.data("a.csv", rows_of("a", 2), folder="data")
        (self.inp / "lists").mkdir()
        self.listing("a.csv", name="lists/one.lst")
        self.assertEqual(self.execute(self.indirect("lists/one.lst", source_directory="data"))["status"], "succeeded")

    def test_the_list_file_itself_is_never_read_as_data(self):
        self.data("a.csv", rows_of("a", 1))
        self.listing("a.csv", "files.txt")
        msgs = self.errors(self.indirect())
        self.assertTrue(any("list file itself" in m and "line 2" in m for m in msgs), msgs)

    def test_the_source_is_validated_and_its_columns_come_from_the_first_file(self):
        self.data("a.csv", rows_of("a", 1))
        self.listing("a.csv")
        res = analyze_spec(self.spec(self.indirect()), str(self.root), self.resolve)
        self.assertTrue(res["valid"], res)
        self.assertEqual(res["fields"]["src"], ["id", "name", "amount"])

    def test_header_only_file_is_valid_and_contributes_no_rows(self):
        self.data("a.csv", rows_of("a", 2))
        self.data("empty.csv", "")
        self.listing("empty.csv", "a.csv")
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["nodes"]["src"]["rows_out"], 2)

    def test_column_types_apply_to_every_file(self):
        self.data("a.csv", "1,x,1.25\n")
        self.data("b.csv", "2,y,2.50\n")
        self.listing("a.csv", "b.csv")
        r = self.execute(self.indirect(schema={"id": "integer", "amount": "decimal"}),
                     nodes=[{"id": "agg", "type": "aggregator", "config": {"group_by": [], "aggregates": [
                         {"name": "TOTAL", "field": "amount", "function": "sum"}, {"name": "N", "field": "id", "function": "count"}]}}])
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(self.out_rows(), ("TOTAL,N", ["3.75,2"]))

    def test_direct_and_indirect_agree_on_the_same_data(self):
        self.data("one.csv", rows_of("x", 5))
        self.listing("one.csv")
        direct = self.execute({"path": "one.csv"})
        d_rows = self.out_rows()
        indirect = self.execute(self.indirect())
        self.assertEqual(direct["status"], indirect["status"])
        self.assertEqual(d_rows, self.out_rows())


class IndirectDownstream(Env):
    def test_downstream_transformations_see_the_combined_records(self):
        self.data("a.csv", "1,ann,10\n2,bob,20\n")
        self.data("b.csv", "3,cy,30\n4,di,40\n")
        self.data("c.csv", "5,ed,50\n")
        self.listing("a.csv", "b.csv", "c.csv")
        nodes = [{"id": "flt", "type": "filter", "config": {"condition": "amount >= 20"}},
                 {"id": "exp", "type": "expression", "config": {"outputs": [{"name": "DOUBLE", "expr": "amount * 2", "type": "integer"}]}}]
        r = self.execute(self.indirect(schema={"id": "integer", "amount": "integer"}), nodes=nodes)
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["nodes"]["src"]["rows_out"], 5)
        self.assertEqual(r["nodes"]["flt"]["rows_out"], 4)
        header, rows = self.out_rows()
        self.assertIn("DOUBLE", header)
        self.assertEqual([x.split(",")[-1] for x in rows], ["40", "60", "80", "100"])
        self.assertTrue(r["balanced"])

    def test_aggregating_across_files(self):
        self.data("a.csv", "1,ann,10\n2,ann,20\n")
        self.data("b.csv", "3,ann,30\n4,bob,5\n")
        self.listing("a.csv", "b.csv")
        nodes = [{"id": "agg", "type": "aggregator", "config": {"group_by": ["name"], "aggregates": [{"name": "SUM_AMT", "field": "amount", "function": "sum"}]}}]
        r = self.execute(self.indirect(schema={"amount": "integer"}), nodes=nodes)
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(sorted(self.out_rows()[1]), ["ann,60", "bob,5"])

    def test_two_branches_from_one_indirect_source(self):
        self.data("a.csv", rows_of("a", 3))
        self.data("b.csv", rows_of("b", 3))
        self.listing("a.csv", "b.csv")
        spec = self.spec(self.indirect())
        spec["nodes"].append({"id": "tgt2", "type": "csv_target", "config": {"path": "out/o2.csv", "strategy": "truncate_load", "confirm_truncate": True}})
        spec["edges"] = [{"from": "src", "to": "tgt"}, {"from": "src", "to": "tgt2"}]
        r = run_spec(spec, {}, str(self.root), connections=self.resolve)
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(r["targets"]["tgt"]["rows_written"], 6)
        self.assertEqual(r["targets"]["tgt2"]["rows_written"], 6)

    def test_preview_of_a_node_after_an_indirect_source(self):
        from engine.preview import preview_node
        self.data("a.csv", rows_of("a", 2))
        self.data("b.csv", rows_of("b", 2))
        self.listing("a.csv", "b.csv")
        nodes = [{"id": "flt", "type": "filter", "config": {"condition": "id <> 'a1'"}}]
        res = preview_node(self.spec(self.indirect(), nodes=nodes), "flt", str(self.root), connections=self.resolve)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["inputs"][0]["rows"]), 4, "the rows of both files reach the node")
        self.assertEqual(len(res["outputs"][0]["rows"]), 3)


class IndirectLoggingAndStats(Env):
    def test_the_run_reports_the_list_the_files_and_the_counts(self):
        self.data("a.csv", rows_of("a", 3))
        self.data("b.csv", rows_of("b", 2))
        self.listing("a.csv", "b.csv")
        d = self.execute(self.indirect())["nodes"]["src"]["details"]
        self.assertEqual((d["load_method"], d["list_file"], d["source_directory"]), ("indirect", "files.txt", "."))
        self.assertEqual((d["files_listed"], d["files_processed"], d["files_skipped"], d["files_failed"], d["rows_read"]), (2, 2, 0, 0, 5))
        self.assertEqual([(f["name"], f["status"], f["rows_read"]) for f in d["files"]], [("a.csv", "processed", 3), ("b.csv", "processed", 2)])
        self.assertEqual(d["file_1"], "a.csv: 3 row(s) read")

    def test_per_file_counts_include_rejected_records(self):
        self.data("a.csv", "1,x,1\n2,y,oops\n")
        self.data("b.csv", "3,z,3\n4,w\n5,v,5\n")
        self.listing("a.csv", "b.csv")
        r = self.execute(self.indirect(schema={"amount": "integer"}))
        d = r["nodes"]["src"]["details"]
        self.assertEqual(r["status"], "succeeded_with_warnings")
        self.assertEqual([(f["rows_read"], f["rows_rejected"]) for f in d["files"]], [(2, 1), (3, 1)])
        self.assertEqual(d["rows_read"], 5)
        self.assertEqual((r["nodes"]["src"]["rows_in"], r["nodes"]["src"]["rows_out"], r["nodes"]["src"]["rejected"]), (5, 3, 2))
        self.assertTrue(r["balanced"])
        self.assertIn("b.csv: 3 row(s) read, 1 rejected", d["file_2"])

    def test_reject_messages_name_the_file_and_the_line(self):
        self.data("a.csv", "1,x,1\n")
        self.data("b.csv", "2,y,oops\n3,z\n")
        self.listing("a.csv", "b.csv")
        r = self.execute(self.indirect(schema={"amount": "integer"}))
        msgs = sorted(x["message"] for x in r["rejects_sample"])
        self.assertEqual(msgs, ["b.csv: line 2: amount: cannot convert 'oops' to integer", "b.csv: line 3: wrong number of columns"])
        self.assertEqual({x["code"] for x in r["rejects_sample"]}, {"TYPE_CONVERSION", "MALFORMED_ROW"})

    def test_rejects_go_to_the_rejects_file_with_the_node(self):
        self.data("a.csv", "1,x,1\n2,y,bad\n")
        self.listing("a.csv")
        r = self.execute(self.indirect(schema={"amount": "integer"}), settings={"rejects_path": "out/rejects.csv"})
        text = (self.root / "out" / "rejects.csv").read_text()
        self.assertEqual(r["rejected_total"], 1)
        self.assertIn("a.csv: line 3", text)

    def test_error_policy_fail_stops_on_a_bad_record_and_rolls_back(self):
        self.data("a.csv", "1,x,1\n")
        self.data("b.csv", "2,y,bad\n")
        self.listing("a.csv", "b.csv")
        r = self.execute(self.indirect(schema={"amount": "integer"}), settings={"error_policy": "fail"})
        self.assertEqual(r["status"], "failed")
        self.assertIn("b.csv: line 2", r["error"])
        self.assertEqual(r["targets"]["tgt"]["status"], "rolled_back")

    def test_a_large_total_is_counted_correctly(self):
        for name in ("p1.csv", "p2.csv", "p3.csv"):
            self.data(name, rows_of(name[:2], 40_000))
        self.data("last.csv", rows_of("l", 1234))
        self.listing("p1.csv", "p2.csv", "p3.csv", "last.csv")
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "succeeded", r)
        total = 3 * 40_000 + 1234
        self.assertEqual((r["nodes"]["src"]["rows_in"], r["nodes"]["tgt"]["written"], r["targets"]["tgt"]["rows_written"]), (total, total, total))
        self.assertEqual(r["nodes"]["src"]["details"]["rows_read"], total)

    def test_files_are_streamed_in_batches_with_one_file_open_at_a_time(self):
        for name in ("p1.csv", "p2.csv", "p3.csv"):
            self.data(name, rows_of(name[:2], 2500))
        self.listing("p1.csv", "p2.csv", "p3.csv")
        op = build_plan(self.spec(self.indirect()), str(self.root), None, self.resolve).ops["src"]
        fd_dir = Path("/proc/self/fd")
        sizes, most_open, base = [], 0, len(os.listdir(fd_dir)) if fd_dir.exists() else 0
        for batch in op.read_batches(1000):
            sizes.append(len(batch.rows))
            if fd_dir.exists():
                most_open = max(most_open, len(os.listdir(fd_dir)) - base)
        self.assertTrue(all(s <= 1000 for s in sizes), sizes)
        self.assertEqual(sum(sizes), 7500)
        if fd_dir.exists():
            self.assertLessEqual(most_open, 1, "at most one data file is open while records are read")
            self.assertEqual(len(os.listdir(fd_dir)) - base, 0, "every file is closed at the end")

    def test_stopping_early_releases_the_open_file(self):
        self.data("a.csv", rows_of("a", 5000))
        self.data("b.csv", rows_of("b", 5000))
        self.listing("a.csv", "b.csv")
        op = build_plan(self.spec(self.indirect()), str(self.root), None, self.resolve).ops["src"]
        fd_dir = Path("/proc/self/fd")
        base = len(os.listdir(fd_dir)) if fd_dir.exists() else 0
        gen = op.read_batches(100)
        next(gen)
        gen.close()
        if fd_dir.exists():
            self.assertEqual(len(os.listdir(fd_dir)) - base, 0)
        self.assertEqual(op.details["files"][0]["status"], "interrupted")


class IndirectListFileProblems(Env):
    def test_missing_list_file(self):
        self.data("a.csv")
        msgs = self.errors(self.indirect("nope.txt"))
        self.assertEqual(len(msgs), 1)
        self.assertIn("List file 'nope.txt'", msgs[0])
        self.assertIn("does not exist", msgs[0])

    def test_no_list_file_selected(self):
        self.assertTrue(any("select a list file" in m for m in self.errors({"load_method": "indirect"})))

    def test_empty_list_file(self):
        self.listing(raw="")
        self.assertTrue(any("contains no file names" in m for m in self.errors(self.indirect())))

    def test_list_file_with_only_blank_lines(self):
        self.listing(raw="\n   \n\t\n")
        self.assertTrue(any("contains no file names" in m for m in self.errors(self.indirect())))

    def test_list_file_that_is_a_folder(self):
        (self.inp / "lists").mkdir()
        self.assertTrue(any("not a file" in m for m in self.errors(self.indirect("lists"))))

    def test_list_file_that_is_not_text(self):
        (self.inp / "bin.txt").write_bytes(bytes([0xff, 0xfe, 0x00, 0x81, 0x9c, 0xd0]) * 20)
        msgs = self.errors(self.indirect("bin.txt"))
        self.assertTrue(any("cannot be read as utf-8-sig text" in m for m in msgs), msgs)

    def test_source_directory_that_does_not_exist(self):
        self.listing("a.csv")
        self.assertTrue(any("Source directory 'gone' does not exist" in m for m in self.errors(self.indirect(source_directory="gone"))))

    def test_too_many_names(self):
        self.listing(raw="\n".join(f"f{i}.csv" for i in range(filelist.MAX_ENTRIES + 1)))
        self.assertTrue(any("at most" in m for m in self.errors(self.indirect())))

    def test_oversized_list_file(self):
        (self.inp / "huge.txt").write_bytes(b"x" * (filelist.MAX_LIST_BYTES + 1))
        self.assertTrue(any("larger than" in m for m in self.errors(self.indirect("huge.txt"))))


class IndirectFileProblems(Env):
    def test_every_problem_is_reported_in_one_validation(self):
        self.data("a.csv")
        (self.inp / "folder.csv").mkdir()
        self.listing("a.csv", "missing.csv", "folder.csv", "a.csv", "*.csv")
        msgs = self.errors(self.indirect())
        joined = "\n".join(msgs)
        self.assertEqual(len(msgs), 4, msgs)
        self.assertIn("line 2 ('missing.csv'): the file does not exist", joined)
        self.assertIn("line 3 ('folder.csv'): this is a folder, not a file", joined)
        self.assertIn("line 4 ('a.csv'): listed more than once (first on line 1)", joined)
        self.assertIn("line 5 ('*.csv'): wildcard patterns are not supported yet", joined)

    def test_nothing_is_loaded_when_the_mapping_is_invalid(self):
        self.data("a.csv")
        self.listing("a.csv", "missing.csv")
        r = self.execute(self.indirect())
        self.assertEqual(r["phase"], "validation")
        self.assertFalse((self.root / "out" / "o.csv").exists())

    def test_duplicate_entries_under_different_spellings(self):
        self.data("a.csv")
        self.data("b.csv", folder="sub")
        self.listing("sub/b.csv", "./sub/b.csv", "sub/../a.csv", "sub\\b.csv")
        msgs = self.errors(self.indirect())
        self.assertTrue(any("line 2" in m and "more than once (first on line 1)" in m for m in msgs), msgs)
        self.assertTrue(any("line 4" in m and "more than once (first on line 1)" in m for m in msgs), msgs)
        self.assertTrue(any("line 3" in m and "'..'" in m for m in msgs), msgs)

    def test_unreadable_file(self):
        if os.geteuid() == 0:
            self.skipTest("root can read every file")
        p = self.data("locked.csv")
        os.chmod(p, 0)
        self.addCleanup(os.chmod, p, 0o644)
        self.listing("locked.csv")
        self.assertTrue(any("no permission" in m for m in self.errors(self.indirect())))

    def test_invalid_file_format_binary_data(self):
        (self.inp / "bin.csv").write_bytes(bytes(range(128, 256)) * 10)
        self.listing("bin.csv")
        msgs = self.errors(self.indirect())
        self.assertTrue(any("bin.csv" in m and "not valid utf-8-sig text" in m for m in msgs), msgs)

    def test_file_without_a_header_row(self):
        (self.inp / "blank.csv").write_text("")
        self.listing("blank.csv")
        self.assertTrue(any("blank.csv" in m and "no header row" in m for m in self.errors(self.indirect())))

    def test_file_with_duplicate_column_names(self):
        self.data("dup.csv", "1,2,3\n", header="id,id,amount")
        self.listing("dup.csv")
        self.assertTrue(any("duplicate column names" in m for m in self.errors(self.indirect())))

    def test_a_listed_name_that_is_a_directory_in_a_sub_path(self):
        (self.inp / "d").mkdir()
        self.listing("d")
        self.assertTrue(any("this is a folder" in m for m in self.errors(self.indirect())))

    def test_schema_field_missing_from_the_header_is_reported_once(self):
        self.data("a.csv")
        self.data("b.csv")
        self.listing("a.csv", "b.csv")
        msgs = self.errors(self.indirect(schema={"nope": "integer"}))
        self.assertEqual(len(msgs), 1, msgs)
        self.assertIn("schema field 'nope' is not in the file header (columns come from a.csv)", msgs[0])


class IndirectSchemaConsistency(Env):
    def setUp(self):
        super().setUp()
        self.data("a.csv")
        self.listing_for = lambda *n: self.listing(*n)

    def assert_incompatible(self, fragment, header, body="1,2,3\n", **cfg):
        self.data("other.csv", body, header=header)
        self.listing("a.csv", "other.csv")
        msgs = self.errors(self.indirect(**cfg))
        self.assertEqual(len(msgs), 1, msgs)
        self.assertIn("line 2 ('other.csv')", msgs[0])
        self.assertIn("the columns differ from the first file", msgs[0])
        self.assertIn(fragment, msgs[0])

    def test_missing_column(self):
        self.assert_incompatible("missing: 'amount'", "id,name", "1,2\n")

    def test_additional_column(self):
        self.assert_incompatible("additional: 'extra'", "id,name,amount,extra", "1,2,3,4\n")

    def test_different_column_count_is_stated(self):
        self.assert_incompatible("it has 2 column(s), the first file has 3", "id,name", "1,2\n")

    def test_renamed_column(self):
        self.assert_incompatible("missing: 'amount'; additional: 'total'", "id,name,total")

    def test_same_columns_in_a_different_order_is_refused_not_guessed(self):
        self.assert_incompatible("different order", "amount,name,id")

    def test_names_that_differ_only_by_case_are_different(self):
        self.assert_incompatible("missing: 'id'; additional: 'ID'", "ID,name,amount")

    def test_wrong_delimiter_gives_a_hint(self):
        self.assert_incompatible("Check the delimiter", "id;name;amount", "1;2;3\n")

    def test_skip_policy_leaves_the_incompatible_file_out_and_reports_it(self):
        self.data("other.csv", "1,2\n", header="id,name")
        self.data("c.csv", rows_of("c", 2))
        self.listing("a.csv", "other.csv", "c.csv")
        r = self.execute(self.indirect(on_file_error="skip"))
        d = r["nodes"]["src"]["details"]
        self.assertEqual(r["status"], "succeeded_with_warnings")
        self.assertEqual((d["files_listed"], d["files_processed"], d["files_skipped"]), (3, 2, 1))
        self.assertEqual(r["nodes"]["src"]["rows_out"], 5)
        self.assertIn("other.csv: skipped", d["file_2"])
        self.assertEqual(d["files"][1]["status"], "skipped")
        self.assertTrue(any("other.csv" in w["message"] and "was skipped" in w["message"] for w in r["warnings"]), r["warnings"])

    def test_the_first_usable_file_decides_the_columns_when_earlier_ones_are_skipped(self):
        self.data("good.csv", "1,2\n", header="id,name")
        self.listing("missing.csv", "good.csv", "a.csv")
        r = self.execute(self.indirect(on_file_error="skip"))
        self.assertEqual(r["status"], "succeeded_with_warnings", r)
        self.assertEqual(self.out_rows()[0], "id,name")
        self.assertEqual(r["nodes"]["src"]["details"]["files_skipped"], 2)

    def test_type_incompatibility_is_a_record_level_reject(self):
        self.data("t.csv", "x,y,not-a-number\n")
        self.listing("a.csv", "t.csv")
        r = self.execute(self.indirect(schema={"amount": "decimal"}))
        self.assertEqual(r["status"], "succeeded_with_warnings")
        self.assertEqual(r["rejects_sample"][0]["message"], "t.csv: line 2: amount: cannot convert 'not-a-number' to decimal")

    def test_an_encoding_that_does_not_fit_every_file(self):
        (self.inp / "latin.csv").write_bytes((HEADER + "\n1,Zo\xeb,2\n").encode("latin-1"))
        self.listing("a.csv", "latin.csv")
        msgs = self.errors(self.indirect())
        self.assertTrue(any("latin.csv" in m and "not valid utf-8-sig text" in m for m in msgs), msgs)

    def test_whole_file_encoding_setting_applies_to_the_list_and_the_data(self):
        (self.inp / "latin.csv").write_bytes((HEADER + "\n1,Zo\xeb,2\n").encode("latin-1"))
        self.listing("latin.csv")
        r = self.execute(self.indirect(encoding="latin-1"))
        self.assertEqual(r["status"], "succeeded", r)
        self.assertEqual(self.out_rows()[1], ["1,Zoë,2"])


class IndirectSkipPolicy(Env):
    def test_skipping_missing_and_duplicate_files(self):
        self.data("a.csv", rows_of("a", 2))
        self.data("b.csv", rows_of("b", 2))
        self.listing("a.csv", "gone.csv", "b.csv", "a.csv")
        r = self.execute(self.indirect(on_file_error="skip"))
        d = r["nodes"]["src"]["details"]
        self.assertEqual(r["status"], "succeeded_with_warnings")
        self.assertEqual((d["files_listed"], d["files_processed"], d["files_skipped"], d["files_failed"], d["rows_read"]), (4, 2, 2, 0, 4))
        self.assertEqual([f["status"] for f in d["files"]], ["processed", "skipped", "processed", "skipped"])
        self.assertIn("the file does not exist", d["files"][1]["error"])
        self.assertIn("listed more than once", d["files"][3]["error"])
        self.assertEqual(len(r["warnings"]), 2)

    def test_skipping_never_hides_that_nothing_was_usable(self):
        self.listing("gone.csv", "also_gone.csv")
        msgs = self.errors(self.indirect(on_file_error="skip"))
        self.assertTrue(any("none of the 2 listed file(s) can be used" in m for m in msgs), msgs)

    def test_skipping_does_not_excuse_an_unusable_list_file(self):
        self.assertTrue(any("does not exist" in m for m in self.errors(self.indirect("nope.txt", on_file_error="skip"))))

    def test_traversal_is_still_an_error_under_skip_when_nothing_else_is_usable(self):
        self.listing("../secret.csv")
        self.assertTrue(self.errors(self.indirect(on_file_error="skip")))

    def test_invalid_policy_value(self):
        self.listing("a.csv")
        self.assertTrue(any("Stop the run or Skip the file" in m for m in self.errors(self.indirect(on_file_error="ignore"))))

    def test_a_run_with_no_skipped_files_is_not_a_warning(self):
        self.data("a.csv")
        self.listing("a.csv")
        self.assertEqual(self.execute(self.indirect(on_file_error="skip"))["status"], "succeeded")


class IndirectSecurity(Env):
    def setUp(self):
        super().setUp()
        self.data("a.csv")
        (self.root / "secret.csv").write_text(HEADER + "\n1,2,3\n")
        self.outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.outside, True)
        (self.outside / "x.csv").write_text(HEADER + "\n9,9,9\n")

    def refused(self, name, fragment):
        self.listing("a.csv", name)
        msgs = self.errors(self.indirect())
        self.assertTrue(any("line 2" in m and fragment in m for m in msgs), (name, msgs))
        self.assertFalse((self.root / "out" / "o.csv").exists())

    def test_parent_directory_references(self):
        for name in ("../secret.csv", "..\\secret.csv", "sub/../../secret.csv", "a/../../secret.csv"):
            self.refused(name, "'..'")

    def test_absolute_paths_are_not_allowed(self):
        for name in ("/etc/passwd", f"{self.root}/secret.csv", "C:\\Windows\\win.ini", "c:/x.csv", "\\\\server\\share\\x.csv", "//server/share/x.csv"):
            self.refused(name, "absolute paths are not allowed")

    def test_nul_character(self):
        self.refused("a\x00.csv", "invalid character")

    def test_a_symbolic_link_leaving_the_source_directory(self):
        try:
            os.symlink(self.outside / "x.csv", self.inp / "link.csv")
            os.symlink(self.outside, self.inp / "linkdir")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        self.refused("link.csv", "outside the source directory")
        self.refused("linkdir/x.csv", "outside the source directory")

    def test_a_symbolic_link_to_a_file_outside_the_connection_but_inside_the_data_root(self):
        try:
            os.symlink(self.root / "secret.csv", self.inp / "tricky.csv")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        self.refused("tricky.csv", "outside the source directory")

    def test_a_symbolic_link_that_stays_inside_is_fine(self):
        try:
            os.symlink(self.inp / "a.csv", self.inp / "alias.csv")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        self.listing("alias.csv")
        self.assertEqual(self.execute(self.indirect())["status"], "succeeded")

    def test_source_directory_may_not_leave_the_connection_folder(self):
        self.listing("a.csv")
        for bad in ("..", "../in", "sub/../..", "/etc", "C:\\x"):
            msgs = self.errors(self.indirect(source_directory=bad))
            self.assertTrue(any("source directory" in m.lower() for m in msgs), (bad, msgs))

    def test_list_file_may_not_leave_the_connection_folder(self):
        for bad in ("../secret.csv", "/etc/passwd", "..\\secret.csv", "C:\\x.txt"):
            msgs = self.errors(self.indirect(bad))
            self.assertTrue(any("list file" in m.lower() for m in msgs), (bad, msgs))

    def test_a_list_file_symlink_pointing_outside_the_connection_is_refused(self):
        try:
            (self.root / "elsewhere.txt").write_text("a.csv\n")
            os.symlink(self.root / "elsewhere.txt", self.inp / "linked_list.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        self.assertTrue(any("outside the connection's folder" in m for m in self.errors(self.indirect("linked_list.txt"))))

    def test_operator_enforces_the_boundary_even_without_the_lowering(self):
        """A hand-written csv_source node (no connection) cannot be pointed at a place outside the data root or its base_directory."""
        self.listing("a.csv")
        base = {"load_method": "indirect", "list_file": "in/files.txt", "source_directory": "in", "base_directory": "in"}
        for patch in ({"list_file": "../x.txt"}, {"source_directory": "../"}, {"list_file": "secret.csv"}, {"source_directory": "."}):
            op = CsvSource("s", {**base, **patch}, {"data_root": str(self.root)})
            with self.assertRaises(SpecError, msg=str(patch)):
                op.out_fields(None)

    def test_a_connection_at_the_data_root_may_use_sub_folders_but_not_leave_the_root(self):
        self.listing("a.csv", name="files.txt")
        shutil.move(str(self.inp / "files.txt"), str(self.root / "files.txt"))
        shutil.copy(str(self.inp / "a.csv"), str(self.root / "a.csv"))
        r = self.execute(self.indirect(), conn="ff_Root")
        self.assertEqual(r["status"], "succeeded", r)
        self.assertTrue(self.errors(self.indirect(source_directory=".."), conn="ff_Root"))


class IndirectLowering(Env):
    def node(self, **cfg):
        return {"id": "src", "type": "source", "config": {"connection": "ff_In", **cfg}}

    def test_paths_become_data_root_relative_and_the_connection_folder_is_the_boundary(self):
        ctype, cfg = lower_node(self.node(load_method="indirect", list_file="lists\\one.txt", source_directory="batch/", schema={"id": "integer"}), self.resolve)
        self.assertEqual(ctype, "csv_source")
        self.assertEqual((cfg["load_method"], cfg["list_file"], cfg["source_directory"], cfg["base_directory"], cfg["on_file_error"]),
                         ("indirect", "in/lists/one.txt", "in/batch", "in", "fail"))
        self.assertNotIn("path", cfg)
        self.assertEqual(cfg["delimiter"], ",")
        self.assertEqual(cfg["schema"], {"id": "integer"})

    def test_an_empty_source_directory_means_the_connection_folder(self):
        _, cfg = lower_node(self.node(load_method="indirect", list_file="l.txt"), self.resolve)
        self.assertEqual(cfg["source_directory"], "in")

    def test_a_stale_direct_path_is_not_passed_on(self):
        _, cfg = lower_node(self.node(load_method="indirect", list_file="l.txt", path="old.csv"), self.resolve)
        self.assertNotIn("path", cfg)

    def test_database_keys_are_dropped_like_for_direct(self):
        _, cfg = lower_node(self.node(load_method="indirect", list_file="l.txt", object="public.t", query="SELECT 1"), self.resolve)
        self.assertNotIn("object", cfg)
        self.assertNotIn("query", cfg)

    def test_indirect_needs_a_list_file(self):
        with self.assertRaises(SpecError) as cm:
            lower_node(self.node(load_method="indirect"), self.resolve)
        self.assertIn("select a list file", str(cm.exception))

    def test_unsafe_paths_are_refused_at_lowering(self):
        for key, bad in (("list_file", "/abs.txt"), ("list_file", "../x.txt"), ("source_directory", "../x"), ("source_directory", "C:/x")):
            cfg = {"load_method": "indirect", "list_file": "l.txt", key: bad}
            with self.assertRaises(SpecError, msg=f"{key}={bad}"):
                lower_node(self.node(**cfg), self.resolve)

    def test_a_target_ignores_the_load_method(self):
        node = {"id": "t", "type": "target", "config": {"connection": "ff_In", "path": "o.csv", "load_method": "indirect", "list_file": "x.txt"}}
        ctype, cfg = lower_node(node, self.resolve)
        self.assertEqual(ctype, "csv_target")
        self.assertNotIn("load_method", cfg)
        self.assertNotIn("list_file", cfg)

    def test_lowering_does_not_change_the_saved_node(self):
        node = self.node(load_method="indirect", list_file="l.txt")
        before = json.dumps(node, sort_keys=True)
        lower_node(node, self.resolve)
        self.assertEqual(json.dumps(node, sort_keys=True), before)

    def test_unknown_connection_still_reports_a_clear_message(self):
        node = {"id": "src", "type": "source", "config": {"connection": "ff_Missing", "load_method": "indirect", "list_file": "l.txt"}}
        with self.assertRaises(SpecError) as cm:
            lower_node(node, self.resolve)
        self.assertIn("not found", str(cm.exception))


class IndirectRunTimeFailures(Env):
    """A file that was fine at validation but is not when it is read: the run stops with the file's name and every target is rolled back."""

    def plan_op(self):
        return build_plan(self.spec(self.indirect()), str(self.root), None, self.resolve).ops["src"]

    def test_a_file_changed_after_validation(self):
        self.data("a.csv", rows_of("a", 2))
        p = self.data("b.csv", rows_of("b", 2))
        self.listing("a.csv", "b.csv")
        op = self.plan_op()
        p.write_text("other,columns\n1,2\n")
        with self.assertRaises(FileReadError) as cm:
            list(op.read_batches(100))
        self.assertIn("b.csv", str(cm.exception))
        self.assertIn("the columns differ from the first file", str(cm.exception))
        d = op.details
        self.assertEqual((d["files_processed"], d["files_failed"]), (1, 1))
        self.assertEqual(d["files"][1]["status"], "failed")
        self.assertIn("b.csv: failed", d["file_2"])

    def test_a_file_that_disappears(self):
        self.data("a.csv")
        p = self.data("b.csv")
        self.listing("a.csv", "b.csv")
        op = self.plan_op()
        p.unlink()
        with self.assertRaises(FileReadError) as cm:
            list(op.read_batches(100))
        self.assertIn("b.csv", str(cm.exception))

    def test_bad_encoding_in_the_middle_of_a_file(self):
        self.data("a.csv", rows_of("a", 2))
        p = self.data("b.csv", rows_of("b", 2))
        self.listing("a.csv", "b.csv")
        op = self.plan_op()
        p.write_bytes(HEADER.encode() + b"\n1,\xff\xfe,2\n")
        with self.assertRaises(FileReadError) as cm:
            list(op.read_batches(100))
        self.assertIn("not valid utf-8-sig text", str(cm.exception))

    def test_the_whole_run_fails_and_rolls_back(self):
        a = self.data("a.csv", rows_of("a", 2))
        b = self.data("b.csv", rows_of("b", 2))
        self.listing("a.csv", "b.csv")
        import engine.ops as ops_module
        original = ops_module.CsvSource._records

        def tamper(op, path, label="", expect=None):
            if path.name == "b.csv":
                path.write_text("x,y\n1,2\n")                     # b.csv changes just before it is opened
            return original(op, path, label, expect)
        ops_module.CsvSource._records = tamper
        self.addCleanup(setattr, ops_module.CsvSource, "_records", original)
        r = self.execute(self.indirect())
        self.assertEqual(r["status"], "failed")
        self.assertIn("FileReadError", r["error"])
        self.assertIn("b.csv", r["error"])
        self.assertEqual(r["targets"]["tgt"]["status"], "rolled_back")
        self.assertEqual(r["nodes"]["src"]["details"]["files_failed"], 1)


class ListFileModule(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "a.csv").write_text("x\n1\n")

    def list(self, text):
        (self.d / "l.txt").write_text(text)
        return filelist.build_listing(self.d / "l.txt", self.d, self.d)

    def test_names_and_line_numbers(self):
        lst = self.list("\n a.csv \n\nb.csv\n")
        self.assertEqual([(e.line, e.text) for e in lst.entries], [(2, "a.csv"), (4, "b.csv")])
        self.assertEqual(lst.blank_lines, 2)

    def test_name_rules(self):
        for bad in ("", "/x", "C:\\x", "a/../b", "..", "a*.csv", "a?.csv", "x" * 500, "a\x00b"):
            self.assertTrue(filelist.name_problem(filelist.normalize_name(bad)), repr(bad))
        for good in ("a.csv", "sub/a.csv", "sub\\a.csv", "a b.csv", "a.b.c.csv", "./a.csv"):
            self.assertEqual(filelist.name_problem(filelist.normalize_name(good)), "", good)

    def test_duplicates_are_found_through_different_spellings(self):
        lst = self.list("a.csv\n./a.csv\nsub/../a.csv\n")
        self.assertEqual([e.duplicate_of for e in lst.entries], [0, 1, 0])

    def test_header_difference_texts(self):
        self.assertEqual(filelist.header_difference(["a", "b"], ["a", "b"]), "")
        self.assertIn("different order", filelist.header_difference(["a", "b"], ["b", "a"]))
        self.assertIn("missing: 'b'", filelist.header_difference(["a", "b"], ["a"]))
        self.assertIn("Check the delimiter", filelist.header_difference(["a", "b"], ["a;b"]))

    def test_access_problem(self):
        self.assertEqual(filelist.access_problem(self.d / "a.csv"), "")
        self.assertIn("does not exist", filelist.access_problem(self.d / "nope"))
        self.assertIn("folder", filelist.access_problem(self.d))


class ListFileInspection(Env):
    """filesconn.inspect_list_file: what the 'select list file' window and the Check button show."""

    def cfg(self):
        return self.conns["ff_In"]

    def test_reports_each_listed_name(self):
        self.data("a.csv")
        self.listing("a.csv", "", "gone.csv", "a.csv")
        r = filesconn.inspect_list_file(self.cfg(), str(self.root), "files.txt")
        self.assertEqual((r["total"], r["usable"], r["blank_lines"]), (3, 1, 1))
        self.assertEqual([(e["line"], e["ok"]) for e in r["entries"]], [(1, True), (3, False), (4, False)])
        self.assertIn("does not exist", r["entries"][1]["message"])
        self.assertIn("more than once", r["entries"][2]["message"])

    def test_refuses_unsafe_and_missing_inputs(self):
        self.listing("a.csv")
        for args in (("../secret.txt",), ("/etc/passwd",), ("nope.txt",), ("files.txt", "gone"), ("files.txt", "..")):
            with self.assertRaises(ValueError, msg=str(args)):
                filesconn.inspect_list_file(self.cfg(), str(self.root), *args)

    def test_limit_marks_truncation(self):
        self.listing(raw="\n".join(f"f{i}.csv" for i in range(30)))
        r = filesconn.inspect_list_file(self.cfg(), str(self.root), "files.txt", limit=10)
        self.assertEqual((r["total"], len(r["entries"]), r["truncated"]), (30, 10, True))

    def test_list_files_are_offered_by_the_file_browser(self):
        (self.inp / "x.lst").write_text("a\n")
        (self.inp / "y.list").write_text("a\n")
        (self.inp / "z.bin").write_text("a\n")
        names = [e["name"] for e in filesconn.list_files(self.cfg(), str(self.root))["entries"]]
        self.assertIn("x.lst", names)
        self.assertIn("y.list", names)
        self.assertNotIn("z.bin", names)


class SampleMapping(unittest.TestCase):
    def test_the_shipped_indirect_sample_runs(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copytree(ROOT / "samples" / "source_files", root / "source_files")
        spec = json.loads((ROOT / "samples" / "customer_indirect_load.json").read_text())
        check = analyze_spec(spec, str(root))
        self.assertTrue(check["valid"], check)
        res = run_spec(spec, None, str(root))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["nodes"]["src_customers"]["rows_in"], 8)
        self.assertEqual(res["nodes"]["src_customers"]["rejected"], 1)
        self.assertEqual(res["rejects_sample"][0]["message"], "customer_002.csv: line 4: BALANCE: cannot convert 'not-a-number' to decimal")
        self.assertEqual(res["targets"]["tgt_customers"]["rows_written"], 5)
        self.assertTrue(res["balanced"])


class LineageAndOtherReaders(Env):
    def test_lineage_names_the_list_file(self):
        from engine.lineage import trace_column
        self.data("a.csv")
        self.listing("a.csv")
        spec = self.spec(self.indirect(schema={"id": "integer"}))
        spec["nodes"][-1]["config"]["fields"] = [{"target": "ID", "source": "id"}]
        res = trace_column(spec, "tgt", "ID", self.resolve) if _accepts(trace_column, 4) else trace_column(spec, "tgt", "ID")
        text = json.dumps(res, default=str)
        self.assertIn("files.txt (list of files)", text)

    def test_the_lookup_still_reads_a_single_csv(self):
        from engine.ops_lookup import LOOKUP_OPS
        self.assertIn("lookup", LOOKUP_OPS)


def _accepts(fn, n):
    import inspect
    return len([p for p in inspect.signature(fn).parameters.values() if p.default is p.empty]) >= n


if __name__ == "__main__":
    unittest.main()
