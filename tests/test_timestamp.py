import unittest
from datetime import date, datetime, timezone
from engine.expression import EvalError, evaluate, parse
from engine.ops import cast_value
from engine.expression import to_text

class TimestampTests(unittest.TestCase):
    def test_cast_and_text(self):
        v = cast_value("2024-03-10 12:30:00", "timestamp")
        self.assertEqual(v, datetime(2024, 3, 10, 12, 30))
        self.assertEqual(to_text(v), "2024-03-10 12:30:00")
        with self.assertRaises(ValueError): cast_value("nope", "timestamp")
    def test_compare_and_functions(self):
        row = {"T": datetime(2024, 3, 10, 12, 30), "D": date(2024, 3, 10)}
        self.assertEqual(evaluate(parse("TO_DATE(T)"), row), date(2024, 3, 10))
        self.assertTrue(evaluate(parse("T = T"), row))
        with self.assertRaises(EvalError): evaluate(parse("T = D"), row)   # timestamp vs date: explicit conversion needed
    def test_naive_vs_aware_is_a_row_error_not_a_crash(self):
        row = {"A": datetime(2024, 1, 1), "B": datetime(2024, 1, 1, tzinfo=timezone.utc)}
        with self.assertRaises(EvalError): evaluate(parse("A < B"), row)

if __name__ == "__main__": unittest.main()
