"""The function library: every documented example, null handling, edge cases and errors."""
import shutil
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import engine.expression as ex
from engine.expression import EvalError, ExpressionError, display, evaluate, parse
from engine.runner import run_spec


def ev(text, row=None, params=None):
    return evaluate(parse(text), row or {}, params or {})


class Documentation(unittest.TestCase):
    def test_every_example_gives_exactly_the_documented_result(self):
        checked = 0
        for name, (cat, sig, desc, example, expected) in ex.FUNCTION_DOCS.items():
            if expected is None:
                continue
            self.assertEqual(display(ev(example)), expected, f"{name}: {example}")
            checked += 1
        self.assertGreaterEqual(checked, 95)

    def test_documentation_covers_exactly_the_functions_that_exist(self):
        self.assertEqual(set(ex.FUNCTIONS), set(ex.FUNCTION_DOCS))
        self.assertGreaterEqual(len(ex.FUNCTIONS), 95)
        rows = ex.describe_functions()
        self.assertEqual({r["category"] for r in rows} - set(ex.CATEGORY_ORDER), set())
        for r in rows:
            self.assertTrue(r["signature"].startswith(r["name"] + "("), r["name"])
            self.assertTrue(r["description"].endswith((".", ")")), r["name"])

    def test_functions_with_no_expected_result_are_only_the_clock(self):
        self.assertEqual(sorted(n for n, d in ex.FUNCTION_DOCS.items() if d[4] is None), ["CURRENT_DATE", "NOW"])

    def test_arity_is_checked_when_the_mapping_is_validated(self):
        for bad in ("LEFT('a')", "PI(1)", "NVL(1)", "DECODE(1, 2)", "SQRT()", "TRANSLATE('a', 'b')", "NOW(1)"):
            with self.assertRaises(ExpressionError, msg=bad):
                parse(bad)

    def test_empty_values_propagate_through_every_ordinary_function(self):
        special = {"HASH_KEY", "CONCAT_WS", "GREATEST", "LEAST", "DECODE", "IN", "NVL", "NVL2", "COALESCE", "NULLIF", "ISNULL", "IIF", "ERROR", "ABORT", "NOW", "CURRENT_DATE", "PI"}
        for name, (lo, hi, lazy, fn) in ex.FUNCTIONS.items():
            if name in special or lo == 0:
                continue
            args = ", ".join(["NULL"] * lo)
            self.assertIsNone(ev(f"{name}({args})"), name)


class Strings(unittest.TestCase):
    def test_case_and_trim(self):
        self.assertEqual(ev("INITCAP('mary-ann o''neil  smith')"), "Mary-ann O'neil  Smith")
        self.assertEqual(ev("LTRIM('  a ')"), "a ")
        self.assertEqual(ev("RTRIM('xaxx', 'x')"), "xa")
        self.assertEqual(ev("LTRIM('abcabc', 'ab')"), "cabc")

    def test_search_and_slice(self):
        self.assertEqual(ev("INSTR('banana', 'an')"), 2)
        self.assertEqual(ev("INSTR('banana', 'an', 3)"), 4)
        self.assertEqual(ev("INSTR('banana', 'an', 1, 2)"), 4)
        self.assertEqual(ev("INSTR('banana', 'x')"), 0)
        self.assertEqual(ev("INSTR('banana', 'an', 1, 3)"), 0)
        self.assertEqual(ev("LEFT('abc', 10)"), "abc"); self.assertEqual(ev("RIGHT('abc', 10)"), "abc"); self.assertEqual(ev("RIGHT('abc', 0)"), "")
        self.assertEqual(ev("SUBSTR('abcdef', -3)"), "def"); self.assertEqual(ev("SUBSTR('abcdef', -3, 2)"), "de")
        self.assertEqual(ev("SUBSTR('abc', 0)"), "abc"); self.assertEqual(ev("SUBSTR('abc', 5)"), ""); self.assertEqual(ev("SUBSTR('abc', 2, 0)"), "")
        self.assertEqual(ev("SPLIT_PART('a,b,c', ',', 3)"), "c"); self.assertEqual(ev("SPLIT_PART('a,b', ',', 5)"), "")

    def test_building_text(self):
        self.assertEqual(ev("RPAD('abc', 2)"), "ab"); self.assertEqual(ev("RPAD('a', 4, 'xy')"), "axyx")
        self.assertEqual(ev("CONCAT_WS(', ', 'a', NULL, 'c', NULL)"), "a, c")
        self.assertIsNone(ev("CONCAT_WS(NULL, 'a', 'b')"))
        self.assertEqual(ev("CONCAT_WS('-')".replace("('-')", "('-', 'only')")), "only")
        self.assertEqual(ev("TRANSLATE('a-b_c', '-_', ' ')"), "a bc")           # characters without a replacement are removed
        self.assertEqual(ev("REVERSE('añb')"), "bña")
        self.assertEqual(ev("REPEAT('x', 0)"), "")
        self.assertEqual(ev("ASCII('')"), None); self.assertEqual(ev("CHR(ASCII('z'))"), "z")

    def test_errors_become_row_errors(self):
        for bad in ("LEFT('a', -1)", "RIGHT('a', -1)", "REPEAT('a', -1)", "REPEAT('ab', 600000)", "CHR(-1)", "CHR(55296)", "SPLIT_PART('a', '', 1)", "SPLIT_PART('a', ',', 0)",
                    "INSTR('a', 'b', 0)", "RPAD('a', 3, '')", "UPPER(5)", "LIKE('a', 5)"):
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)

    def test_like(self):
        for text, pattern, expected in [("hello", "h%o", True), ("hello", "h_llo", True), ("hello", "h_lo", False), ("", "%", True), ("", "_", False), ("abc", "%b%", True),
                                        ("abc", "abc%", True), ("ab", "abc", False), ("abcbc", "a%bc", True), ("abXbc", "a%b_", True), ("abXbc", "a%b_c", False), ("aaaa", "a%a%a%b", False), ("Hello", "hello", False),
                                        ("a%c", "a%c", True)]:
            self.assertEqual(ev(f"LIKE('{text}', '{pattern}')"), expected, (text, pattern))
        with self.assertRaises(EvalError):
            ev("LIKE(REPEAT('a', 200000), 'a%')")                                  # refused, never slow

    def test_soundex(self):
        for name, code in [("Robert", "R163"), ("Rupert", "R163"), ("Tymczak", "T522"), ("Pfister", "P236"), ("Honeyman", "H555"), ("Ashcraft", "A261"), ("A", "A000"), ("", "")]:
            self.assertEqual(ev(f"SOUNDEX('{name}')"), code, name)


class Numbers(unittest.TestCase):
    def test_rounding_family(self):
        self.assertEqual(ev("CEIL(-2.1)"), -2); self.assertEqual(ev("FLOOR(-2.1)"), -3); self.assertEqual(ev("CEIL(5)"), 5)
        self.assertEqual(ev("TRUNC(-2.789, 1)"), Decimal("-2.7")); self.assertEqual(ev("TRUNC(1234.5, -2)"), 1200); self.assertEqual(ev("TRUNC(2.9)"), 2)

    def test_power_sign_extremes(self):
        self.assertEqual(ev("POWER(2, -1)"), 0.5); self.assertEqual(ev("POWER(0, 0)"), 1); self.assertEqual(ev("POWER(-2, 3)"), -8)
        self.assertEqual(ev("SIGN(0)"), 0); self.assertEqual(ev("SIGN(2.5)"), 1)
        self.assertEqual(ev("GREATEST(1, NULL, 7, 3)"), 7); self.assertEqual(ev("LEAST(5, NULL, 2)"), 2); self.assertIsNone(ev("GREATEST(NULL, NULL)"))
        self.assertEqual(ev("GREATEST('a', 'c', 'b')"), "c")
        with self.assertRaises(EvalError):
            ev("GREATEST(1, 'a')")                                                 # numbers and text cannot be compared
        with self.assertRaises(EvalError):
            ev("POWER(10, 100000)")

    def test_maths(self):
        self.assertEqual(ev("SQRT(2.25)"), Decimal("1.5")); self.assertEqual(ev("LOG(10, 100)"), 2.0); self.assertEqual(ev("ROUND(DEGREES(PI()), 6)"), 180)
        self.assertEqual(ev("ROUND(RADIANS(180), 4)"), Decimal("3.1416"))
        for bad in ("SQRT(-1)", "LN(0)", "LOG(1, 5)", "ASIN(2)", "ACOS(2)", "EXP(100000)", "MOD(5, 0)", "LOG10(-1)"):
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)


class Dates(unittest.TestCase):
    def test_month_arithmetic(self):
        self.assertEqual(ev("ADD_MONTHS(TO_DATE('2024-03-31'), -1)"), date(2024, 2, 29))
        self.assertEqual(ev("ADD_MONTHS(TO_DATE('2023-03-31'), -1)"), date(2023, 2, 28))
        self.assertEqual(ev("ADD_MONTHS(TO_DATE('2024-11-15'), 3)"), date(2025, 2, 15))
        self.assertEqual(ev("ADD_MONTHS(TO_DATE('2024-01-15'), -13)"), date(2022, 12, 15))
        self.assertEqual(ev("ADD_TO_DATE(TO_DATE('2024-02-29'), 'YEAR', 1)"), date(2025, 2, 28))
        self.assertEqual(ev("ADD_TO_DATE(TO_DATE('2024-01-31'), 'QUARTER', 1)"), date(2024, 4, 30))
        self.assertEqual(ev("LAST_DAY(TO_DATE('2023-02-10'))"), date(2023, 2, 28)); self.assertEqual(ev("LAST_DAY(TO_DATE('2024-12-01'))"), date(2024, 12, 31))

    def test_adding_time(self):
        self.assertEqual(ev("ADD_TO_DATE(TO_TIMESTAMP('2024-03-31 23:30:00'), 'HOUR', 1)"), datetime(2024, 4, 1, 0, 30))
        self.assertEqual(ev("ADD_TO_DATE(TO_DATE('2024-03-31'), 'HOUR', 5)"), datetime(2024, 3, 31, 5, 0))       # a date plus hours becomes a timestamp
        self.assertEqual(ev("ADD_DAYS('2024-01-30', 3)"), date(2024, 2, 2))                                        # text dates still work
        self.assertEqual(ev("ADD_DAYS(TO_TIMESTAMP('2024-01-30 10:00:00'), 1)"), datetime(2024, 1, 31, 10, 0))   # and a timestamp keeps its time
        with self.assertRaises(EvalError):
            ev("ADD_TO_DATE(TO_DATE('2024-01-01'), 'FORTNIGHT', 1)")
        with self.assertRaises(EvalError):
            ev("ADD_TO_DATE(TO_DATE('9999-12-31'), 'DAY', 1)")

    def test_differences_are_whole_units_toward_zero(self):
        d = lambda a, b, u: ev(f"DATE_DIFF(TO_DATE('{a}'), TO_DATE('{b}'), '{u}')")
        self.assertEqual(d("2024-03-31", "2024-02-29", "MONTH"), 1); self.assertEqual(d("2024-03-15", "2024-02-29", "MONTH"), 0)
        self.assertEqual(d("2024-06-01", "2020-06-02", "YEAR"), 3); self.assertEqual(d("2020-06-02", "2024-06-01", "YEAR"), -3)
        self.assertEqual(d("2024-04-01", "2024-01-01", "QUARTER"), 1); self.assertEqual(d("2024-03-31", "2024-03-01", "WEEK"), 4)
        self.assertEqual(d("2024-03-01", "2024-03-31", "DAY"), -30)
        self.assertEqual(ev("DATE_DIFF(TO_TIMESTAMP('2024-03-31 12:00:00'), TO_TIMESTAMP('2024-03-30 18:00:00'), 'DAY')"), 0)
        self.assertEqual(ev("DATE_DIFF(TO_TIMESTAMP('2024-03-31 12:00:00'), TO_TIMESTAMP('2024-03-30 18:00:00'), 'HOUR')"), 18)

    def test_parts_and_truncation(self):
        self.assertEqual(ev("DAY_OF_WEEK(TO_DATE('2024-04-01'))"), 1); self.assertEqual(ev("WEEK_OF_YEAR(TO_DATE('2021-01-03'))"), 53)
        self.assertEqual(ev("HOUR(TO_DATE('2024-04-01'))"), 0); self.assertEqual(ev("YEAR(TO_TIMESTAMP('2024-04-01 08:09:10'))"), 2024)
        t = lambda unit: ev(f"TRUNC_DATE(TO_TIMESTAMP('2024-05-15 13:45:50'), '{unit}')")
        self.assertEqual(t("YEAR"), datetime(2024, 1, 1)); self.assertEqual(t("QUARTER"), datetime(2024, 4, 1)); self.assertEqual(t("MONTH"), datetime(2024, 5, 1))
        self.assertEqual(t("WEEK"), datetime(2024, 5, 13)); self.assertEqual(t("DAY"), datetime(2024, 5, 15)); self.assertEqual(t("HOUR"), datetime(2024, 5, 15, 13))
        self.assertEqual(t("MINUTE"), datetime(2024, 5, 15, 13, 45))
        self.assertEqual(ev("TRUNC_DATE(TO_DATE('2024-05-15'), 'WEEK')"), date(2024, 5, 13))
        for bad in ("MAKE_DATE(2024, 2, 30)", "MAKE_DATE(2024, 13, 1)", "YEAR('2024-01-01')", "TRUNC_DATE(TO_DATE('2024-01-01'), 'EON')"):
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)

    def test_the_clock_is_fixed_for_a_whole_run(self):
        start = datetime(2026, 11, 22, 9, 30, 15)
        self.assertEqual(ev("NOW()", params={"RUN_START": start}), start)
        self.assertEqual(ev("CURRENT_DATE()", params={"RUN_START": start}), date(2026, 11, 22))
        self.assertEqual(ev("$RUN_START", params={"RUN_START": start}), start)
        self.assertLess(abs((ev("NOW()") - datetime.utcnow()).total_seconds()), 5)       # without a run it reads the clock

    def test_formats(self):
        stamp = "TO_TIMESTAMP('2024-03-05 14:07:09')"
        for fmt, expected in [("YYYY-MM-DD", "2024-03-05"), ("DD/MM/YY", "05/03/24"), ("MON DD, YYYY", "Mar 05, 2024"), ("DAY, MONTH DD", "Tuesday, March 05"), ("DY", "Tue"),
                              ("HH24:MI:SS", "14:07:09"), ("HH12:MI AM", "02:07 PM"), ("hh24:mi", "14:07"), ("YYYYMMDD", "20240305"), ("DD.MM.YYYY HH24:MI", "05.03.2024 14:07")]:
            self.assertEqual(ev(f"TO_CHAR({stamp}, '{fmt}')"), expected, fmt)
        self.assertEqual(ev("TO_CHAR(TO_TIMESTAMP('2024-03-05 00:05:00'), 'HH12:MI AM')"), "12:05 AM")
        self.assertEqual(ev("TO_CHAR(TO_TIMESTAMP('2024-03-05 12:05:00'), 'HH12:MI PM')"), "12:05 PM")
        self.assertEqual(ev("TO_CHAR(12)"), "12")
        for bad in ("TO_CHAR(12, 'YYYY')", f"TO_CHAR({stamp}, 'YYYY-XX')", f"TO_CHAR({stamp}, 'HH24h')"):    # letters that are not format codes are refused, never guessed
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)

    def test_parsing(self):
        p = lambda text, fmt: ev(f"TO_TIMESTAMP('{text}', '{fmt}')")
        self.assertEqual(p("05-Mar-2024", "DD-MON-YYYY"), datetime(2024, 3, 5)); self.assertEqual(p("MARCH 5, 2024", "MONTH DD, YYYY"), datetime(2024, 3, 5))
        self.assertEqual(p("3/5/2024", "MM/DD/YYYY"), datetime(2024, 3, 5)); self.assertEqual(p("5.3.24", "DD.MM.YY"), datetime(2024, 3, 5))
        self.assertEqual(p("5.3.68", "DD.MM.YY"), datetime(2068, 3, 5)); self.assertEqual(p("5.3.69", "DD.MM.YY"), datetime(1969, 3, 5))
        self.assertEqual(p("02:30 PM 2024-03-05", "HH12:MI AM YYYY-MM-DD"), datetime(2024, 3, 5, 14, 30))
        self.assertEqual(p("12:05 AM 2024-03-05", "HH12:MI AM YYYY-MM-DD"), datetime(2024, 3, 5, 0, 5))
        self.assertEqual(p("12:05 PM 2024-03-05", "HH12:MI AM YYYY-MM-DD"), datetime(2024, 3, 5, 12, 5))
        self.assertEqual(p("Tuesday 2024-03-05", "DAY YYYY-MM-DD"), datetime(2024, 3, 5))
        self.assertEqual(ev("TO_DATE('2024-03-05T10:20:30')"), date(2024, 3, 5)); self.assertEqual(ev("TO_DATE(TO_TIMESTAMP('2024-03-05 23:59:59'))"), date(2024, 3, 5))
        self.assertTrue(ev("IS_DATE('05/03/2024', 'DD/MM/YYYY')")); self.assertFalse(ev("IS_DATE('31/02/2024', 'DD/MM/YYYY')")); self.assertFalse(ev("IS_DATE('hello')"))
        for bad in ("TO_DATE('2024-03', 'YYYY-MM')", "TO_DATE('2024', 'YYYY')", "TO_DATE('x', 'DD/MM/YYYY')", "TO_DATE('31/02/2024', 'DD/MM/YYYY')", "TO_DATE('1/1/2024', 'D/M/YYYY')",
                    "TO_DATE('05/13/2024', 'DD/MM/YYYY')", "TO_DATE('2024-03-05 25:00', 'YYYY-MM-DD HH24:MI')", "TO_DATE('abc')"):
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)

    def test_hostile_formats_are_harmless(self):
        # formats are built from a fixed set of codes: no user patterns reach the regex engine, so nothing can run away
        with self.assertRaises(EvalError):
            ev("TO_DATE('2024', '" + "(a+)+" * 10 + "')")
        with self.assertRaises(EvalError):
            ev("TO_DATE('" + "9" * 500 + "', 'YYYY-MM-DD')")
        with self.assertRaises(EvalError):
            ev("TO_CHAR(TO_DATE('2024-01-01'), '" + "Y" * 500 + "')")


class ConversionAndChecks(unittest.TestCase):
    def test_boolean_float_cast(self):
        for text, expected in [("yes", True), ("Y", True), ("t", True), ("1", True), ("no", False), ("F", False), ("0", False)]:
            self.assertIs(ev(f"TO_BOOLEAN('{text}')"), expected, text)
        self.assertIs(ev("TO_BOOLEAN(2)"), True); self.assertIs(ev("TO_BOOLEAN(0)"), False); self.assertIs(ev("TO_BOOLEAN(TRUE)"), True)
        self.assertEqual(ev("CAST('2024-03-05', 'date')"), date(2024, 3, 5)); self.assertEqual(ev("CAST(5, 'string')"), "5"); self.assertEqual(ev("CAST('1.5', 'decimal')"), Decimal("1.5"))
        self.assertEqual(ev("CAST('2024-03-05 10:00:00', 'timestamp')"), datetime(2024, 3, 5, 10))
        for bad in ("TO_BOOLEAN('maybe')", "TO_FLOAT('x')", "CAST('x', 'integer')", "CAST('1', 'blob')"):
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)

    def test_checks(self):
        self.assertTrue(ev("IS_NUMBER('1e3')")); self.assertFalse(ev("IS_NUMBER('abc')")); self.assertFalse(ev("IS_NUMBER('NaN')")); self.assertFalse(ev("IS_NUMBER('Infinity')"))
        self.assertTrue(ev("IS_NUMBER(5)")); self.assertTrue(ev("IS_INTEGER('12')")); self.assertFalse(ev("IS_INTEGER('12.0')")); self.assertTrue(ev("IS_INTEGER(12.0)"))
        self.assertFalse(ev("IS_INTEGER(TRUE)")); self.assertTrue(ev("IS_SPACES('')")); self.assertFalse(ev("IS_SPACES(' a ')"))


class ConditionalAndEmpty(unittest.TestCase):
    def test_decode(self):
        self.assertEqual(ev("DECODE(3, 1, 'a', 2, 'b', 'other')"), "other")
        self.assertIsNone(ev("DECODE(3, 1, 'a', 2, 'b')"))
        self.assertEqual(ev("DECODE(NULL, 1, 'a', NULL, 'empty', 'other')"), "empty")        # an empty value matches an empty value
        self.assertEqual(ev("DECODE(1, 1, 'ok', 2, ERROR('not evaluated'))"), "ok")          # only the matching result is calculated
        self.assertEqual(ev("DECODE('1', 1, 'number', '1', 'text')"), "text")                # text never equals a number
        self.assertEqual(ev("DECODE(X, 'a', 1, 'b', 2)", {"X": "b"}), 2)

    def test_in_between_nvl(self):
        self.assertTrue(ev("IN(3, 1, 2, 3)")); self.assertFalse(ev("IN(4, 1, 2, 3)")); self.assertIsNone(ev("IN(NULL, 1, 2)")); self.assertFalse(ev("IN('1', 1, 2)"))
        self.assertTrue(ev("BETWEEN(1, 1, 10)")); self.assertTrue(ev("BETWEEN(10, 1, 10)")); self.assertFalse(ev("BETWEEN(11, 1, 10)")); self.assertIsNone(ev("BETWEEN(NULL, 1, 10)"))
        self.assertTrue(ev("BETWEEN('b', 'a', 'c')"))
        self.assertEqual(ev("NVL(NULL, 5)"), 5); self.assertEqual(ev("NVL(3, 1/0)"), 3)                       # the replacement is only calculated when needed
        self.assertEqual(ev("NVL2(NULL, 'full', 'empty')"), "empty"); self.assertEqual(ev("NVL2(1, 'full', 1/0)"), "full")
        with self.assertRaises(EvalError):
            ev("BETWEEN(1, 'a', 'z')")


class Encoding(unittest.TestCase):
    def test_fingerprints_and_base64(self):
        self.assertEqual(ev("MD5('')"), "d41d8cd98f00b204e9800998ecf8427e")
        self.assertEqual(ev("SHA256('')"), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        import hashlib
        self.assertEqual(ev("CRC32('')"), 0)
        self.assertEqual(ev("MD5('é')"), hashlib.md5("é".encode("utf-8")).hexdigest())                      # text is hashed as UTF-8
        self.assertEqual(ev("BASE64_DECODE(BASE64_ENCODE('héllo wörld ✓'))"), "héllo wörld ✓")
        for bad in ("BASE64_DECODE('not base64!')", "BASE64_DECODE('/w==')", "MD5(5)"):
            with self.assertRaises(EvalError, msg=bad):
                ev(bad)


class InsideARun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "in.csv").write_text("id,amount,name\n1,10,ann\n2,-5,bob\n3,0,cy\n4,20,di\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_it(self, outputs, settings=None):
        spec = {"spec_version": "1.0", "settings": settings or {}, "nodes": [
            {"id": "s", "type": "csv_source", "config": {"path": "in.csv", "schema": {"id": "integer", "amount": "integer"}}},
            {"id": "e", "type": "expression", "config": {"outputs": outputs}},
            {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
            "edges": [{"from": "s.out", "to": "e.in"}, {"from": "e.out", "to": "t.in"}]}
        return run_spec(spec, None, str(self.tmp))

    def test_error_rejects_just_that_row_with_your_message(self):
        res = self.run_it([{"name": "checked", "expr": "IIF(amount < 0, ERROR('negative amount for ' || name), amount)"}])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["nodes"]["e"]["rejected"], 1)
        self.assertIn("negative amount for bob", res["rejects_sample"][0]["message"])
        self.assertEqual(res["nodes"]["t"]["written"], 3)
        self.assertTrue(res["balanced"])

    def test_abort_stops_the_run_and_rolls_the_target_back(self):
        (self.tmp / "out.csv").write_text("OLD\n")
        res = self.run_it([{"name": "checked", "expr": "IIF(amount = 0, ABORT('zero amount found: stop'), amount)"}])
        self.assertEqual(res["status"], "failed")
        self.assertIn("zero amount found: stop", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")
        self.assertEqual((self.tmp / "out.csv").read_text(), "OLD\n")

    def test_arithmetic_trouble_in_a_function_rejects_the_row_instead_of_crashing(self):
        res = self.run_it([{"name": "m", "expr": "MOD(10, amount)"}])               # amount is 0 on one row
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["nodes"]["e"]["rejected"], 1)
        self.assertEqual(res["nodes"]["t"]["written"], 3)

    def test_run_start_is_the_same_for_every_row_and_available_as_a_parameter(self):
        res = self.run_it([{"name": "started", "expr": "NOW()"}, {"name": "same", "expr": "NOW() = $RUN_START"}, {"name": "day", "expr": "$RUN_DATE"}])
        self.assertEqual(res["status"], "succeeded", res)
        import csv
        rows = list(csv.DictReader(open(self.tmp / "out.csv")))
        self.assertEqual(len({r["started"] for r in rows}), 1)
        self.assertEqual({r["same"] for r in rows}, {"true"})
        self.assertEqual(rows[0]["day"], rows[0]["started"][:10])

    def test_declaring_a_parameter_with_a_reserved_name_is_refused(self):
        spec = {"spec_version": "1.0", "parameters": [{"name": "RUN_START", "type": "string", "default": "x"}],
                "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "in.csv"}}, {"id": "t", "type": "csv_target", "config": {"path": "o.csv", "strategy": "append"}}],
                "edges": [{"from": "s.out", "to": "t.in"}]}
        from engine.spec import build_plan
        from engine.ops import SpecError
        with self.assertRaises(SpecError) as caught:
            build_plan(spec, str(self.tmp))
        self.assertTrue(any("RUN_START" in m and "reserved" in m for m in caught.exception.messages))


if __name__ == "__main__":
    unittest.main()
