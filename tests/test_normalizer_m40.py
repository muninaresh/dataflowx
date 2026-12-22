"""M40: the Normalizer test mapping (samples/m40_normalizer_test_mapping.json) run through the REAL engine.
M40 changes the designer only; these pin the engine behaviour the panel presents. Every expected row is written out here by hand."""
import copy, csv, json, shutil, tempfile, unittest
from pathlib import Path

from engine import preview as pv
from engine.analysis import analyze_spec
from engine.runner import run_spec
from tests.sample_files import SAMPLES

SPEC = json.loads((SAMPLES / "m40_normalizer_test_mapping.json").read_text())
HEAD = "STUDENT_ID|NAME|SCORE|ATTEMPT"
MAIN = [f"{i}|{n}|{s}|{k}" for i, n, scores in ((101, "John", (85, 90, 78)), (102, "Smith", (72, 88, 95)), (103, "David", (91, 84, 89))) for k, s in enumerate(scores, 1)]


def lines(text):
    return text.split()


EXPECTED = {
    "t01_scores": [HEAD] + MAIN,
    "t02_null_emit": [HEAD] + lines("201|Nia|80|1 201|Nia||2 201|Nia|70|3 202|Omar||1 202|Omar|60|2 202|Omar|65|3 203|Pia||1 203|Pia||2 203|Pia||3 204|Raj|50|1 204|Raj||2 204|Raj|55|3"),
    "t03_keep_text": [HEAD, "201|Nia|80|1", "201|Nia||2", "201|Nia|70|3", "202|Omar|   |1", "202|Omar|60|2", "202|Omar|65|3", "203|Pia||1", "203|Pia||2", "203|Pia||3",
                      "204|Raj|50|1", "204|Raj|abc|2", "204|Raj|55|3"],
    "t04_empty_null": [HEAD] + lines("201|Nia|80|1 201|Nia||2 201|Nia|70|3 202|Omar||1 202|Omar|60|2 202|Omar|65|3 203|Pia||1 203|Pia||2 203|Pia||3 204|Raj|50|1 204|Raj|abc|2 204|Raj|55|3"),
    "t05_reject": [HEAD] + lines("201|Nia|80|1 201|Nia|70|3 202|Omar|60|2 202|Omar|65|3"),
    "t06_missing_ignore": [HEAD] + MAIN,
    "t07_sequential": ["STUDENT_ID|NAME|SCORE|LAB|GROUP_NAME|FROM_COLUMN|ATTEMPT"] + lines(
        "301|Ana|11||SCORE|SCORE_1|1 301|Ana|12||SCORE|SCORE_2|2 301|Ana|13||SCORE|SCORE_3|3 301|Ana||21|LAB|LAB_1|1 301|Ana||22|LAB|LAB_2|2 302|Ben|14||SCORE|SCORE_1|1 302|Ben||23|LAB|LAB_1|1"),
    "t08_aligned": ["STUDENT_ID|NAME|SCORE|LAB|ATTEMPT"] + lines("301|Ana|11|21|1 301|Ana|12|22|2 301|Ana|13||3 302|Ben|14|23|1"),
    "t09_disabled": ["STUDENT_ID|NAME|SCORE_2|LAB_1|LAB_2|SCORE|ATTEMPT"] + lines("301|Ana|12|21|22|11|1 301|Ana|12|21|22|13|3 302|Ben||23||14|1"),
    "t10_excluded": ["STUDENT_ID|SCORE|ATTEMPT"] + [f"{r.split('|')[0]}|{r.split('|')[2]}|{r.split('|')[3]}" for r in MAIN],
    "t11_reordered": [HEAD] + lines("101|John|78|1 101|John|85|2 101|John|90|3 102|Smith|95|1 102|Smith|72|2 102|Smith|88|3 103|David|89|1 103|David|91|2 103|David|84|3"),
    "t12_position": [HEAD] + lines("201|Nia|80|10 201|Nia|70|30 202|Omar|60|20 202|Omar|65|30 204|Raj|50|10 204|Raj|abc|20 204|Raj|55|30"),
    "t13_sequence": [HEAD] + lines("201|Nia|80|1 201|Nia|70|2 202|Omar|60|1 202|Omar|65|2 204|Raj|50|1 204|Raj|abc|2 204|Raj|55|3"),
}


class Mapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp()) / "data"
        shutil.copytree(SAMPLES, cls.tmp)
        cls.result = run_spec(copy.deepcopy(SPEC), data_root=str(cls.tmp))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp.parent, ignore_errors=True)

    def output(self, name):
        with open(self.tmp / "target_files" / f"m40_{name}.csv", encoding="utf-8", newline="") as f:
            return ["|".join(r) for r in csv.reader(f)]

    def test_every_scenario_writes_exactly_the_expected_rows(self):
        self.assertEqual(sorted(n["id"][4:] for n in SPEC["nodes"] if n["type"] == "normalizer"), sorted(EXPECTED))
        for name, rows in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(self.output(name), rows)

    def test_the_run_balances_and_rejects_only_the_bad_record(self):
        self.assertEqual((self.result["status"], self.result["rejected_total"], self.result["balanced"]), ("succeeded_with_warnings", 1, True))
        rejects = (self.tmp / "target_files" / "m40_rejects.csv").read_text(encoding="utf-8")
        self.assertIn("nrm_t05_reject,NORMALIZER_ERROR", rejects)
        self.assertIn("Raj", rejects)

    def test_records_without_output_are_counted(self):
        self.assertEqual(self.result["nodes"]["nrm_t05_reject"]["details"]["records_without_output"], 1)

    def test_data_preview_gives_the_run_rows(self):
        p = pv.preview_node(copy.deepcopy(SPEC), "nrm_t01_scores", data_root=str(SAMPLES))
        out = p["outputs"][0]
        self.assertEqual(out["row_count"], 9)
        self.assertEqual([c["name"] for c in out["columns"]], HEAD.split("|"))


class DuplicateAssignments(unittest.TestCase):
    """Scenario 11: these are design errors, so they cannot live in a runnable mapping."""

    def errors(self, change):
        spec = copy.deepcopy(SPEC)
        change(next(n for n in spec["nodes"] if n["id"] == "nrm_t07_sequential")["config"])
        return " | ".join(analyze_spec(spec, str(SAMPLES))["errors"])

    def test_column_in_two_groups(self):
        self.assertIn("assigned to both group", self.errors(lambda c: c["groups"][1]["columns"].append({"column": "SCORE_1", "occurrence": 3, "enabled": True})))

    def test_column_twice_in_one_group(self):
        self.assertIn("listed more than once", self.errors(lambda c: c["groups"][0]["columns"].append({"column": "SCORE_1", "occurrence": 4, "enabled": True})))

    def test_missing_column_is_an_error_by_default(self):
        self.assertIn("does not exist upstream", self.errors(lambda c: c["groups"][0]["columns"].append({"column": "NOPE", "occurrence": 4, "enabled": True})))


if __name__ == "__main__":
    unittest.main()
