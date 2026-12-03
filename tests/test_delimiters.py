"""File delimiters: comma, pipe, tab, semicolon, colon, caret, tilde and a custom character, for reading (Source) and writing (Target).
Pure-Python tests (no web framework, no database server)."""
import csv, tempfile, unittest
from pathlib import Path

from engine import delimiters
from engine.connectors import files as filesconn
from engine.endpoints import lower_node
from engine.ops import SpecError
from engine.runner import run_spec

PRESET_CHARS = {"comma": ",", "pipe": "|", "tab": "\t", "semicolon": ";", "colon": ":", "caret": "^", "tilde": "~"}
CUSTOM = ["#", "!", "@", " ", "§", "\\", "/", "*", "$"]
ROWS = [["id", "name", "note"], ["1", "Ann", "plain"], ["2", "Bob, Jr.", "has a comma"], ["3", "Cy|Dee", "has a pipe"],
        ["4", "Ed", "has;semi:colon^caret~tilde"], ["5", "Fay", 'has "quotes" inside'], ["6", "Gus", "two\nlines"]]


def write(path, rows, delim):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, delimiter=delim, lineterminator="\n").writerows(rows)


def read(path, delim):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.reader(fh, delimiter=delim))


def copy_spec(src, dst, src_delim=None, dst_delim=None, strategy="truncate_load"):
    s = {"path": src, **({} if src_delim is None else {"delimiter": src_delim})}
    t = {"path": dst, "strategy": strategy, "confirm_truncate": strategy == "truncate_load", **({} if dst_delim is None else {"delimiter": dst_delim})}
    return {"spec_version": "1.0", "nodes": [{"id": "src", "type": "csv_source", "config": s}, {"id": "tgt", "type": "csv_target", "config": t}],
            "edges": [{"from": "src", "to": "tgt"}], "layout": {}}


class Rules(unittest.TestCase):
    def test_presets_are_the_seven_requested(self):
        self.assertEqual({k: c for k, _l, c in delimiters.PRESETS}, PRESET_CHARS)
        self.assertEqual([k for k, _l, _c in delimiters.PRESETS], ["comma", "pipe", "tab", "semicolon", "colon", "caret", "tilde"])

    def test_every_preset_character_is_valid_and_unchanged(self):
        for ch in PRESET_CHARS.values():
            self.assertEqual(delimiters.normalize(ch), ch)

    def test_names_and_backslash_t_are_understood(self):
        for name, ch in PRESET_CHARS.items():
            self.assertEqual(delimiters.normalize(name), ch)
            self.assertEqual(delimiters.normalize(name.upper()), ch)
        self.assertEqual(delimiters.normalize("\\t"), "\t")

    def test_missing_means_comma(self):
        self.assertEqual(delimiters.normalize(None), ",")
        self.assertEqual(delimiters.normalize(""), ",")

    def test_custom_single_characters_are_accepted(self):
        for ch in CUSTOM:
            self.assertEqual(delimiters.normalize(ch), ch)
            self.assertEqual(delimiters.name_of(ch), "custom")

    def test_unusable_delimiters_are_refused_with_a_reason(self):
        for bad in ('"', "\n", "\r", "a", "Z", "7", "ab", "||", "tabs", 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                delimiters.normalize(bad)
        self.assertIn("quot", delimiters.problem('"'))
        self.assertIn("single character", delimiters.problem("||"))
        self.assertIsNone(delimiters.problem("|"))

    def test_name_of_maps_back(self):
        for name, ch in PRESET_CHARS.items():
            self.assertEqual(delimiters.name_of(ch), name)


class ConnectorRules(unittest.TestCase):
    def test_connection_settings_accept_every_option_and_refuse_bad_ones(self):
        for ch in list(PRESET_CHARS.values()) + CUSTOM:
            self.assertEqual(filesconn.validate_config({"directory": "", "delimiter": ch}), [], repr(ch))
        for bad in ('"', "\n", "a", "||", ""[:0] or "ab"):
            self.assertTrue(filesconn.validate_config({"directory": "", "delimiter": bad}), repr(bad))

    def test_preview_uses_the_connection_delimiter_and_an_explicit_override(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d) / "p.txt", ROWS[:3], "|")
            cfg = {"directory": "", "delimiter": "|"}
            header, rows = filesconn.preview(cfg, d, "p.txt")
            self.assertEqual(header, ROWS[0]); self.assertEqual(rows[1], ROWS[2])
            header, _ = filesconn.preview({"directory": "", "delimiter": ","}, d, "p.txt", "|")
            self.assertEqual(header, ROWS[0])
            header, _ = filesconn.preview({"directory": ""}, d, "p.txt", "pipe")      # a name is accepted too
            self.assertEqual(header, ROWS[0])
            with self.assertRaises(ValueError):
                filesconn.preview(cfg, d, "p.txt", "||")


class SourceAndTarget(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_copy(self, src_delim, dst_delim, **kw):
        res = run_spec(copy_spec("in.txt", "out/out.txt", src_delim, dst_delim, **kw), {}, str(self.dir))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
        return res

    def test_source_reads_every_delimiter(self):
        for ch in list(PRESET_CHARS.values()) + CUSTOM:
            with self.subTest(delimiter=ch):
                write(self.dir / "in.txt", ROWS, ch)
                res = self.run_copy(ch, ",")
                self.assertEqual(res["nodes"]["src"]["rows_out"], len(ROWS) - 1)
                self.assertEqual(res["rejected_total"], 0)
                self.assertEqual(read(self.dir / "out/out.txt", ","), ROWS)

    def test_target_writes_every_delimiter_and_quotes_what_needs_it(self):
        write(self.dir / "in.txt", ROWS, ",")
        for ch in list(PRESET_CHARS.values()) + CUSTOM:
            with self.subTest(delimiter=ch):
                self.run_copy(",", ch)
                self.assertEqual(read(self.dir / "out/out.txt", ch), ROWS)            # reads back to exactly the same data
                first = (self.dir / "out/out.txt").read_text(encoding="utf-8").splitlines()[0]
                self.assertEqual(first, ch.join(ROWS[0]))                                # the header line really uses the delimiter

    def test_convert_between_every_pair_of_presets(self):
        for a in PRESET_CHARS.values():
            for b in PRESET_CHARS.values():
                with self.subTest(source=a, target=b):
                    write(self.dir / "in.txt", ROWS, a)
                    self.run_copy(a, b)
                    self.assertEqual(read(self.dir / "out/out.txt", b), ROWS)

    def test_names_work_in_a_mapping_written_by_hand(self):
        write(self.dir / "in.txt", ROWS, "|")
        self.run_copy("pipe", "tab")
        self.assertEqual(read(self.dir / "out/out.txt", "\t"), ROWS)

    def test_reading_with_the_wrong_delimiter_is_visible_not_silent(self):
        write(self.dir / "in.txt", ROWS, "|")
        res = run_spec(copy_spec("in.txt", "out/out.txt", ",", ","), {}, str(self.dir))
        # the whole header is one column, and the rows that contain a comma are rejected: the run says so instead of looking clean
        self.assertEqual(res["status"], "succeeded_with_warnings")
        self.assertGreaterEqual(res["rejected_total"], 1)
        self.assertEqual(read(self.dir / "out/out.txt", ",")[0], ["id|name|note"])

    def test_append_requires_the_same_delimiter_and_keeps_the_file_consistent(self):
        write(self.dir / "in.txt", ROWS, ",")
        self.run_copy(",", "|")
        self.run_copy(",", "|", strategy="append")
        self.assertEqual(read(self.dir / "out/out.txt", "|"), ROWS + ROWS[1:])
        res = run_spec(copy_spec("in.txt", "out/out.txt", ",", ";", strategy="append"), {}, str(self.dir))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(read(self.dir / "out/out.txt", "|"), ROWS + ROWS[1:], "a refused append leaves the file as it was")

    def test_a_bad_delimiter_is_reported_when_the_mapping_is_validated(self):
        write(self.dir / "in.txt", ROWS, ",")
        for src, dst in (("ab", ","), (",", "ab"), (",", '"'), ("x", ",")):
            res = run_spec(copy_spec("in.txt", "out/out.txt", src, dst), {}, str(self.dir))
            self.assertEqual(res["status"], "failed", (src, dst))
            self.assertIn("delimiter", " ".join(res["validation_errors"]).lower())

    def test_mappings_saved_before_delimiters_were_selectable_behave_as_before(self):
        write(self.dir / "in.txt", ROWS, ",")
        res = run_spec(copy_spec("in.txt", "out/out.txt"), {}, str(self.dir))       # no delimiter anywhere: comma in, comma out
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(read(self.dir / "out/out.txt", ","), ROWS)
        self.assertEqual((self.dir / "out/out.txt").read_text(encoding="utf-8").splitlines()[0], "id,name,note")

    def test_a_target_without_a_delimiter_stays_comma_even_on_a_pipe_connection(self):
        """Saved mappings must not change what they write when a connection's delimiter is a pipe."""
        conns = lambda name: {"type": "file", "directory": "", "delimiter": "|"}
        ctype, cfg = lower_node({"id": "t", "type": "target", "config": {"connection": "ff_x", "path": "o.txt", "strategy": "truncate_load", "confirm_truncate": True}}, conns)
        self.assertEqual(ctype, "csv_target"); self.assertNotIn("delimiter", cfg)
        ctype, cfg = lower_node({"id": "s", "type": "source", "config": {"connection": "ff_x", "path": "i.txt"}}, conns)
        self.assertEqual(cfg["delimiter"], "|")           # a source without its own setting still follows the connection (unchanged behaviour)

    def test_standard_source_and_target_use_their_own_delimiters(self):
        write(self.dir / "in.txt", ROWS, "^")
        conns = lambda name: {"type": "file", "directory": "", "delimiter": ","}
        spec = {"spec_version": "1.0", "nodes": [
            {"id": "src", "type": "source", "config": {"connection": "ff_x", "path": "in.txt", "delimiter": "^"}},
            {"id": "tgt", "type": "target", "config": {"connection": "ff_x", "path": "out/o.txt", "strategy": "truncate_load", "confirm_truncate": True, "delimiter": "~"}}],
            "edges": [{"from": "src", "to": "tgt"}], "layout": {}}
        res = run_spec(spec, {}, str(self.dir), connections=conns)
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(read(self.dir / "out/o.txt", "~"), ROWS)

    def test_tsv_and_txt_extensions_are_just_files_the_delimiter_decides(self):
        write(self.dir / "in.tsv", ROWS, "\t")
        res = run_spec(copy_spec("in.tsv", "out/out.tsv", "tab", "\t"), {}, str(self.dir))
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(read(self.dir / "out/out.tsv", "\t"), ROWS)

    def test_utf8_bom_header_and_unicode_survive_every_preset(self):
        rows = [["id", "名前"], ["1", "Zoë"]]
        for ch in PRESET_CHARS.values():
            with open(self.dir / "in.txt", "w", newline="", encoding="utf-8-sig") as fh:
                csv.writer(fh, delimiter=ch, lineterminator="\n").writerows(rows)
            self.run_copy(ch, ch)
            self.assertEqual(read(self.dir / "out/out.txt", ch), rows)


if __name__ == "__main__":
    unittest.main()
