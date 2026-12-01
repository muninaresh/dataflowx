"""The static SQL checks behind the Lookup override."""
import unittest

from engine.sql_check import check_select


class SqlCheck(unittest.TestCase):
    def test_a_select_passes_and_trailing_semicolons_are_removed(self):
        self.assertEqual(check_select("  SELECT 1 ;; "), "SELECT 1")
        self.assertEqual(check_select("with t as (select 1 as a) select * from t;"), "with t as (select 1 as a) select * from t")
        self.assertEqual(check_select("VALUES (1), (2)"), "VALUES (1), (2)")

    def test_semicolons_and_keywords_inside_quotes_and_comments_are_ignored(self):
        self.assertEqual(check_select("SELECT 'a;b' AS x"), "SELECT 'a;b' AS x")
        self.assertEqual(check_select('SELECT "we;ird" FROM t'), 'SELECT "we;ird" FROM t')
        self.assertEqual(check_select("SELECT 1 -- ; DROP TABLE t\n"), "SELECT 1 -- ; DROP TABLE t")
        self.assertEqual(check_select("/* DROP */ SELECT 'it''s' AS x"), "/* DROP */ SELECT 'it''s' AS x")
        self.assertEqual(check_select("SELECT $$a;b$$"), "SELECT $$a;b$$")

    def test_each_mistake_has_its_own_message(self):
        cases = {"": "empty", "   ": "empty", "-- nothing": "only comments", "DROP TABLE t": "starts with 'DROP'",
                 "UPDATE t SET a = 1": "starts with 'UPDATE'", "SELECT 1; SELECT 2": "only one statement", "SELECT 1; DROP TABLE t": "only one statement",
                 "SELECT (1": "never closed", "SELECT 1)": "closing bracket", "SELECT 'abc": "never closed", "SELECT 1 /* x": "comment is never closed",
                 "SELECT $$abc": "never closed", "(SELECT 1)": "starts with '('"}
        for sql, word in cases.items():
            with self.subTest(sql=sql):
                with self.assertRaises(ValueError) as cm:
                    check_select(sql)
                self.assertIn(word, str(cm.exception))

    def test_not_text_is_refused(self):
        with self.assertRaises(ValueError):
            check_select(None)
