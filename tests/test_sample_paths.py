"""Sample files live in samples/source_files/ (inputs) and samples/target_files/ (outputs).

Every shipped sample mapping names its files that way, runs against the data root without file-path errors, and older
mappings that name an input relative to the data root ("customers.csv") keep running.
"""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.analysis import analyze_spec
from engine.ops import SpecError, normalize_rel, resolve_path, resolve_source_path
from engine.runner import run_spec
from tests.sample_files import SAMPLES, SAMPLE_SOURCES, stage_sources

CSV_SAMPLES = ["customer_load", "customer_keys", "customer_validation", "customer_dedup_exists",
               "orders_report", "orders_pivot", "orders_flatten", "m12_lookup_window_router", "m32_rank_transformation_test", "m33_webservice_transformation_test", "m35_masking_transformation_test", "m36_normalizer_test_mapping", "m37_sequence_generator_test", "m40_normalizer_test_mapping"]
DB_SAMPLES = ["mysql_customer_load", "mysql_to_csv", "mysql_data_driven", "pg_customer_load", "pg_data_driven"]


def csv_paths(spec):
    """(kind, path) for every file a mapping reads or writes: source/lookup paths, target paths, the rejects file."""
    found = []
    rp = (spec.get("settings") or {}).get("rejects_path")
    if rp:
        found.append(("target", rp))
    for n in spec.get("nodes", []):
        cfg = n.get("config") or {}
        if n.get("type") == "csv_source":
            found.append(("source", cfg["path"]))
        elif n.get("type") == "csv_target":
            found.append(("target", cfg["path"]))
        elif n.get("type") == "lookup" and (cfg.get("source") or {}).get("type") == "csv":
            found.append(("source", cfg["source"]["path"]))
    return found


class ShippedFiles(unittest.TestCase):
    def test_no_sample_file_is_left_outside_the_two_folders(self):
        loose = sorted(p.name for p in SAMPLES.glob("*") if p.suffix.lower() in (".csv", ".tsv", ".txt"))
        self.assertEqual(loose, [], "move input files to samples/source_files/ and outputs to samples/target_files/")
        self.assertFalse((SAMPLES / "data").exists(), "samples/data/ is not used any more")

    def test_every_sample_mapping_uses_the_new_folders(self):
        for name in CSV_SAMPLES + DB_SAMPLES:
            spec = json.loads((SAMPLES / f"{name}.json").read_text())
            for kind, path in csv_paths(spec):
                prefix = "source_files/" if kind == "source" else "target_files/"
                self.assertTrue(path.startswith(prefix), f"{name}: {path!r} should start with {prefix}")
                self.assertNotIn("/data/", path)
                if kind == "source":
                    self.assertTrue((SAMPLES / path).is_file(), f"{name}: {path} is missing")


class SampleMappingsRun(unittest.TestCase):
    """Run each CSV sample from a temporary copy of the data root, exactly as the CLI and Docker do."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        stage_sources(self.root)
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_every_csv_sample_validates_and_runs_without_path_errors(self):
        for name in CSV_SAMPLES:
            spec = json.loads((SAMPLES / f"{name}.json").read_text())
            check = analyze_spec(spec, str(self.root))
            self.assertTrue(check["valid"], (name, check["errors"]))
            res = run_spec(spec, None, str(self.root))
            self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), (name, res.get("validation_errors"), res.get("error")))
            self.assertTrue(res["balanced"], name)
            for kind, path in csv_paths(spec):
                if kind == "target":
                    self.assertTrue((self.root / path).is_file(), f"{name}: {path} was not written")

    def test_outputs_go_to_target_files_and_nothing_is_written_to_the_old_out_folder(self):
        run_spec(json.loads((SAMPLES / "customer_load.json").read_text()), None, str(self.root))
        self.assertTrue((self.root / "target_files" / "active_customers.csv").is_file())
        self.assertTrue((self.root / "target_files" / "customer_rejects.csv").is_file())
        self.assertFalse((self.root / "out").exists())


class PathResolution(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        stage_sources(self.root, "customers.csv")
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_a_leading_samples_folder_is_the_data_root(self):
        self.assertEqual(normalize_rel("/samples/source_files/customers.csv"), "source_files/customers.csv")
        self.assertEqual(normalize_rel("/data/source_files/customers.csv"), "source_files/customers.csv")
        self.assertEqual(normalize_rel("source_files/customers.csv"), "source_files/customers.csv")
        self.assertEqual(normalize_rel("source_files\\customers.csv"), "source_files/customers.csv")
        self.assertEqual(resolve_path(self.root, "/samples/source_files/customers.csv"), (self.root / "source_files" / "customers.csv").resolve())

    def test_paths_still_cannot_escape_the_data_root(self):
        for bad in ("../x.csv", "source_files/../../x.csv", "/etc/passwd", "/samples/../../etc/passwd", "/samples/../x.csv"):
            with self.assertRaises(SpecError, msg=bad):
                resolve_path(self.root, bad)
            with self.assertRaises(SpecError, msg=bad):
                resolve_source_path(self.root, bad)

    def test_an_older_input_path_falls_back_to_source_files(self):
        self.assertEqual(resolve_source_path(self.root, "customers.csv"), (self.root / "source_files" / "customers.csv").resolve())
        (self.root / "customers.csv").write_text("A\n1\n")                 # a file at the old location still wins
        self.assertEqual(resolve_source_path(self.root, "customers.csv"), (self.root / "customers.csv").resolve())

    def test_a_missing_file_is_still_reported(self):
        spec = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/nope.csv"}}], "edges": []}
        self.assertIn("File not found: source_files/nope.csv", " ".join(analyze_spec(spec, str(self.root))["errors"]))

    def test_older_mappings_keep_running(self):
        """A mapping saved before the folders existed ("customers.csv", "out/...") gives the same rows as the new one."""
        new = json.loads((SAMPLES / "customer_load.json").read_text())
        old = copy.deepcopy(new)
        for n in old["nodes"]:
            p = n["config"].get("path", "")
            n["config"]["path"] = p.replace("source_files/", "").replace("target_files/", "out/")
        old["settings"]["rejects_path"] = old["settings"]["rejects_path"].replace("target_files/", "out/")
        r_new, r_old = run_spec(new, None, str(self.root)), run_spec(old, None, str(self.root))
        self.assertEqual((r_old["status"], r_old["balanced"]), (r_new["status"], True), r_old.get("validation_errors"))
        self.assertEqual((self.root / "out" / "active_customers.csv").read_text(), (self.root / "target_files" / "active_customers.csv").read_text())

    def test_the_slash_samples_form_runs_too(self):
        spec = json.loads((SAMPLES / "customer_load.json").read_text())
        for n in spec["nodes"]:
            if n["type"] == "csv_source":
                n["config"]["path"] = "/samples/" + n["config"]["path"]
            if n["type"] == "csv_target":
                n["config"]["path"] = "/samples/" + n["config"]["path"]
        res = run_spec(spec, None, str(self.root))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res.get("validation_errors"))
        self.assertTrue((self.root / "target_files" / "active_customers.csv").is_file())


if __name__ == "__main__":
    unittest.main()
