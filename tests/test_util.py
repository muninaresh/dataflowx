import re, sys, unittest
sys.path.insert(0, "backend")
from app.util import normalize_email, slugify

class UtilTests(unittest.TestCase):
    def test_email(self):
        self.assertEqual(normalize_email("  Alice@Acme.TEST "), "alice@acme.test")
        for bad in ("", "no-at.com", "a@b", "a b@c.com", "@x.com"):
            with self.assertRaises(ValueError, msg=bad): normalize_email(bad)
    def test_slug_matches_database_rule(self):
        rule = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
        for name in ("Acme Consulting", "  !!  ", "A", "x"*200, "Zoë & Co. (India)", "--a--"):
            self.assertRegex(slugify(name), rule, msg=name)
        self.assertEqual(slugify("Acme Consulting"), "acme-consulting")

if __name__ == "__main__": unittest.main()


class SpecStructureTests(unittest.TestCase):
    def test_structure_checks(self):
        from app.util import check_spec_structure
        self.assertIsNone(check_spec_structure({"nodes": [], "edges": []}))
        for bad in (None, [], "x", {}, {"nodes": []}, {"nodes": {}, "edges": []}, {"nodes": [], "edges": "no"}):
            self.assertIsNotNone(check_spec_structure(bad), msg=str(bad))
        self.assertIn("larger", check_spec_structure({"nodes": ["x" * 600000], "edges": []}))
