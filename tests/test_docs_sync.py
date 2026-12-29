"""M35: README.md and NOTES.md must not drift apart again.

Why this exists: from M30 to M34 each milestone was written up in NOTES.md only (the brief said "update NOTES.md"); the README kept its M29 sections and got at most a
loose one-line pointer at the bottom. Nothing generated or overwrote the README: it was simply never part of the checklist. These checks make it part of the build.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
NOTES = (ROOT / "NOTES.md").read_text(encoding="utf-8")


def notes_versions():
    return [int(m) for m in re.findall(r"^## Version M(\d+)\b", NOTES, re.M)]


class DocsInSync(unittest.TestCase):
    def test_readme_names_the_current_version_and_it_is_the_newest_in_notes(self):
        m = re.search(r"\*\*Current version: M(\d+)\*\*", README)
        self.assertTrue(m, "README.md must contain the line '**Current version: Mnn**'")
        self.assertEqual(int(m.group(1)), max(notes_versions()), "README and the newest NOTES.md entry name different versions")

    def test_readme_says_what_is_new_in_the_newest_version(self):
        # M44: M42 was written under another heading style and left the README stale while every check passed
        newest = max(notes_versions())
        self.assertIn(f"## What's new in M{newest}\n", README)
        first = re.search(r"^## (.+)$", NOTES, re.M).group(1)
        self.assertTrue(first.startswith(f"Version M{newest}"), f"the first NOTES.md section must be '## Version M{newest}: ...', found '{first}'")

    def test_the_newest_notes_entry_is_the_first_one(self):
        v = notes_versions()
        self.assertEqual(v[0], max(v), "NOTES.md keeps the newest milestone first")

    def test_every_notes_milestone_is_in_the_readme_index_with_a_link(self):
        index = README[README.index("## Milestone index"):]
        index = index[:index.index("\n## ", 5)] if "\n## " in index[5:] else index
        for n in notes_versions():
            self.assertRegex(index, rf"\|\s*M{n}\s*\|", f"M{n} is in NOTES.md but missing from the README milestone index")
        for ref in re.findall(r"\(NOTES\.md#([^)]+)\)", README):
            self.assertTrue(ref, "empty anchor")

    def test_every_documented_file_link_exists(self):
        for target in re.findall(r"\]\(((?:docs|samples|tests|engine|frontend)/[^)#\s]+)\)", README):
            self.assertTrue((ROOT / target).exists(), f"README links to {target}, which does not exist")

    def test_readme_transformation_inventory_lists_every_palette_transformation(self):
        types = re.findall(r"^  (\w+): \{ label: \"([^\"]+)\", group: \"Transformations\"", (ROOT / "frontend/js/model.js").read_text(encoding="utf-8"), re.M)
        self.assertGreaterEqual(len(types), 20)
        inv = README[README.index("## Transformation inventory"):]
        inv = inv[:inv.index("\n## ", 5)]
        for t, label in types:
            self.assertIn(f"`{t}`", inv, f"{label} ({t}) is a palette transformation but is not in the README inventory")

    def test_no_conflicting_current_version_statements(self):
        found = set(re.findall(r"\*\*Current version: (M\d+)\*\*", README))
        self.assertEqual(len(found), 1, found)

    def test_readme_latest_release_and_notes_link_follow_the_newest_version(self):
        newest = max(notes_versions())
        self.assertIn(f"**Latest Release: M{newest}**", README)
        section = README[README.index(f"## What's new in M{newest}\n"):]
        section = section[:section.index("\n## ", 5)]
        self.assertIn(f"(NOTES.md#version-m{newest}-", section, "What's new must link to the newest NOTES.md section")

    def test_every_workflow_component_is_named_in_the_readme(self):
        # M48: a release could add steps to the palette and still leave the README silent about them
        from engine.workflow.catalog import COMPONENTS
        for key, c in COMPONENTS.items():
            self.assertIn(c[0].removesuffix(" Loop"), README, f"{key}: '{c[0]}' is in the workflow palette but not in README.md")

    def test_m48_is_documented_in_both(self):
        for name in ("file_watcher", "wait_for_file", "file_exists", "combined_file_orchestration"):
            self.assertIn(f"M48_TEST_{name.upper()}", README); self.assertIn(f"M48_TEST_{name.upper()}", NOTES)
        self.assertIn("Version M47", NOTES, "earlier milestone history is kept")

    def test_masking_is_documented_in_both(self):
        self.assertIn("Version M35", NOTES); self.assertIn("m35_masking_transformation_test", README); self.assertIn("m35_masking_transformation_test", NOTES)

    def test_sequence_generator_is_documented_in_both(self):
        self.assertIn("Version M37", NOTES); self.assertIn("m37_sequence_generator_test", README); self.assertIn("m37_sequence_generator_test", NOTES)
        self.assertIn("`sequence_generator`", README); self.assertTrue((ROOT / "docs" / "SEQUENCE_GENERATOR.md").exists())
        self.assertIn("Version M36", NOTES, "earlier milestone history is kept")

    def test_stored_procedure_is_documented_in_both(self):
        self.assertIn("Version M38", NOTES); self.assertIn("m38_stored_procedure_test", README); self.assertIn("m38_stored_procedure_test", NOTES)
        self.assertIn("`stored_procedure`", README); self.assertTrue((ROOT / "docs" / "STORED_PROCEDURE.md").exists())
        self.assertIn("Version M37", NOTES, "earlier milestone history is kept")
        self.assertIn("Oracle", README); self.assertIn("not supported", README)


if __name__ == "__main__":
    unittest.main()
