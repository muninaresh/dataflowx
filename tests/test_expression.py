import unittest
from decimal import Decimal

from engine.expression import EvalError, ExpressionError, evaluate, fields_in, params_in, parse


def ev(text, row=None, params=None):
    return evaluate(parse(text), row or {}, params or {})


class ExpressionTests(unittest.TestCase):
    def test_precedence_and_arithmetic(self):
        self.assertEqual(ev("1 + 2 * 3"), 7)
        self.assertEqual(ev("(1 + 2) * 3"), 9)
        self.assertEqual(ev("10 / 4"), Decimal("2.5"))
        self.assertEqual(ev("-A + 1", {"A": 5}), -4)

    def test_strings_and_functions(self):
        self.assertEqual(ev("UPPER(TRIM(S))", {"S": "  hi "}), "HI")
        self.assertEqual(ev("SUBSTR('abcdef', 2, 3)"), "bcd")
        self.assertEqual(ev("'x' || 5"), "x5")
        self.assertEqual(ev("LPAD('7', 3, '0')"), "007")
        self.assertEqual(ev("ROUND(2.675, 2)"), Decimal("2.68"))
        self.assertEqual(ev("ADD_DAYS('2024-01-30', 3).".rstrip(".")).isoformat(), "2024-02-02")

    def test_null_semantics(self):
        row = {"N": None, "A": 5}
        self.assertIsNone(ev("N = 1", row))
        self.assertTrue(ev("N IS NULL", row))
        self.assertTrue(ev("A IS NOT NULL", row))
        self.assertIsNone(ev("A > 3 AND N = 1", row))
        self.assertFalse(ev("A < 3 AND N = 1", row))
        self.assertTrue(ev("A > 3 OR N = 1", row))
        self.assertEqual(ev("COALESCE(N, 7)", row), 7)
        self.assertIsNone(ev("UPPER(N)", row))
        self.assertIsNone(ev("NULLIF(A, 5)", row))

    def test_iif_is_lazy(self):
        # the unused branch would divide by zero; it must not be evaluated
        self.assertEqual(ev("IIF(A > 0, 'ok', 1 / 0)", {"A": 1}), "ok")

    def test_params_and_introspection(self):
        ast = parse("STATUS = $p AND BALANCE > 5")
        self.assertEqual(fields_in(ast), {"STATUS", "BALANCE"})
        self.assertEqual(params_in(ast), {"p"})
        self.assertTrue(evaluate(ast, {"STATUS": "A", "BALANCE": 9}, {"p": "A"}))

    def test_parse_errors_are_caught_at_validation(self):
        for bad in ("", "1 +", "FOO(1)", "UPPER()", "A = = 1", "(1", "1 2", "'unterminated"):
            with self.assertRaises(ExpressionError, msg=bad):
                parse(bad)

    def test_row_level_errors(self):
        with self.assertRaises(EvalError):
            ev("1 / 0")
        with self.assertRaises(EvalError):
            ev("'a' = 1")
        with self.assertRaises(EvalError):
            ev("TO_INTEGER('abc')")
        with self.assertRaises(EvalError):
            ev("MISSING_FIELD + 1")

    def test_no_python_eval_escape(self):
        # attribute access and dunder tricks are just invalid syntax here
        for bad in ("__import__('os')", "A.__class__", "[1,2]"):
            with self.assertRaises((ExpressionError, EvalError)):
                ev(bad, {"A": 1})


if __name__ == "__main__":
    unittest.main()
