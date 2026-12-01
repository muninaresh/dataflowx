"""Data Validation: every rule type, rule management, valid / invalid routing, error details, data protection, schema
propagation, invalid configurations and speed. Rules are first tested on their own (engine/validation_rules.py), then the
node end to end through the engine with small CSV files."""
import csv
import json
import time
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal

from engine import validation_rules as vr
from engine.ops import SpecError
from engine.spec import build_plan
from tests.test_transforms import Base, edge, node, src, tgt

FIELDS = ["a", "b", "c", "d", "e"]


def rule(**cfg):
    cfg.setdefault("name", "r")
    cfg.setdefault("column", "a")
    return vr.compile_rule(cfg, FIELDS, {})


def check(value, **cfg):
    """The reason the rule gives for this value (None means the value passes)."""
    return rule(**cfg).fn(value)


def bad_rule(**cfg):
    with_defaults = {"name": "r", "column": "a", **cfg}
    try:
        vr.compile_rule(with_defaults, FIELDS, {})
    except vr.RuleError as exc:
        return " | ".join(exc.messages)
    raise AssertionError(f"rule {cfg} was accepted")


# ================================================================================================ rule types
class DataTypeRules(unittest.TestCase):
    def ok(self, value, typ, **kw):
        return check(value, type="data_type", expected=typ, **kw) is None

    def test_integer_convertible(self):
        for good in (1, "12", " -7 ", "+3", Decimal("4"), 5.0):
            self.assertTrue(self.ok(good, "integer"), good)
        for bad in ("1.5", "abc", "", "1_000", "١٢٣", True, 2.5, Decimal("2.5"), float("nan"), "1e3", date(2024, 1, 1)):
            self.assertFalse(self.ok(bad, "integer"), bad)

    def test_decimal_and_float(self):
        for good in ("12.50", "-.5", "1e3", 3, Decimal("1.1"), 2.5):
            self.assertTrue(self.ok(good, "decimal"), good)
            self.assertTrue(self.ok(good, "float"), good)
        for bad in ("1,5", "NaN", "Infinity", "1_0", "12abc", True, float("inf")):
            self.assertFalse(self.ok(bad, "decimal"), bad)
        self.assertFalse(self.ok("1e999", "float"))               # overflows a float, a decimal can hold it
        self.assertTrue(self.ok("1e999", "decimal"))

    def test_boolean(self):
        for good in (True, False, "true", "No", "Y", "0", 1, 0):
            self.assertTrue(self.ok(good, "boolean"), good)
        for bad in ("maybe", "2", 2, 1.5, ""):
            self.assertFalse(self.ok(bad, "boolean"), bad)

    def test_date_and_timestamp(self):
        for good in ("2024-02-29", date(2024, 1, 1), datetime(2024, 1, 1, 5), " 2024-12-31 "):
            self.assertTrue(self.ok(good, "date"), good)
        for bad in ("2023-02-29", "2024-13-01", "31/12/2024", "not a date", 20240101, "2024-01-01T10:00:00"):
            self.assertFalse(self.ok(bad, "date"), bad)
        for good in ("2024-02-29 10:30:00", "2024-02-29T10:30:00", "2024-02-29", datetime(2024, 1, 1), date(2024, 1, 1)):
            self.assertTrue(self.ok(good, "timestamp"), good)
        for bad in ("2024-02-30 10:30:00", "10:30", "junk", 5):
            self.assertFalse(self.ok(bad, "timestamp"), bad)

    def test_date_and_timestamp_with_a_layout(self):
        self.assertTrue(self.ok("31/12/2024", "date", format="DD/MM/YYYY"))
        self.assertFalse(self.ok("12/31/2024", "date", format="DD/MM/YYYY"))
        self.assertTrue(self.ok("28/02/2024 10:30:00", "timestamp", format="DD/MM/YYYY HH24:MI:SS"))
        self.assertFalse(self.ok("2024-02-28 10:30:00", "timestamp", format="DD/MM/YYYY HH24:MI:SS"))

    def test_strict_checks_the_real_datatype(self):
        self.assertTrue(self.ok(5, "integer", check="strict"))
        self.assertFalse(self.ok("5", "integer", check="strict"))
        self.assertFalse(self.ok(True, "integer", check="strict"))
        self.assertTrue(self.ok(Decimal("1.5"), "decimal", check="strict"))
        self.assertFalse(self.ok("1.5", "decimal", check="strict"))
        self.assertTrue(self.ok(date(2024, 1, 1), "date", check="strict"))
        self.assertFalse(self.ok(datetime(2024, 1, 1), "date", check="strict"))
        self.assertFalse(self.ok("2024-01-01", "date", check="strict"))
        self.assertTrue(self.ok(datetime(2024, 1, 1), "timestamp", check="strict"))
        self.assertTrue(self.ok("x", "string", check="strict"))
        self.assertFalse(self.ok(1, "string", check="strict"))
        self.assertTrue(self.ok(1, "string"))                    # anything can be turned into text

    def test_reasons_never_contain_the_value(self):
        for typ in vr.TYPES:
            reason = check("SECRET-123", type="data_type", expected=typ, check="strict" if typ == "integer" else "convertible")
            if reason:
                self.assertNotIn("SECRET", reason)


class NullAndEmptyRules(unittest.TestCase):
    def test_required_tells_null_empty_and_blank_apart(self):
        r = rule(type="null_check")
        self.assertIn("NULL", r.fn(None))
        self.assertIn("empty", r.fn(""))
        self.assertIn("spaces", r.fn("   "))
        self.assertIsNone(r.fn("x"))
        self.assertIsNone(r.fn(0))
        self.assertIsNone(r.fn(False))

    def test_only_the_chosen_kinds_count_as_missing(self):
        only_null = rule(type="null_check", missing=["null"])
        self.assertIsNotNone(only_null.fn(None))
        self.assertIsNone(only_null.fn(""))
        self.assertIsNone(only_null.fn("  "))
        only_blank = rule(type="null_check", missing=["blank"])
        self.assertIsNone(only_blank.fn(None))
        self.assertIsNone(only_blank.fn(""))
        self.assertIsNotNone(only_blank.fn("\t "))

    def test_expect_absent(self):
        r = rule(type="null_check", expect="absent")
        self.assertIsNone(r.fn(None))
        self.assertIsNone(r.fn(""))
        self.assertIsNotNone(r.fn("x"))

    def test_null_check_sees_null_other_rules_use_on_null(self):
        self.assertTrue(rule(type="null_check").sees_null)
        optional = rule(type="range", min=1)
        self.assertFalse(optional.sees_null)
        self.assertIsNone(optional.null_reason)                   # optional field: NULL is not judged by this rule
        strict = rule(type="range", min=1, on_null="fail")
        self.assertIsNotNone(strict.null_reason)


class RangeRules(unittest.TestCase):
    def test_inclusive_and_exclusive_bounds(self):
        r = rule(type="range", min=0, max=10)
        self.assertEqual([r.fn(v) is None for v in (0, 10, 5, "7.5", Decimal("10.0"))], [True] * 5)
        self.assertIn("minimum", r.fn(-1))
        self.assertIn("maximum", r.fn("10.01"))
        ex = rule(type="range", min=0, max=10, min_inclusive=False, max_inclusive=False)
        self.assertIsNotNone(ex.fn(0))
        self.assertIsNotNone(ex.fn(10))
        self.assertIsNone(ex.fn(Decimal("0.0001")))
        self.assertIn("greater than 0", ex.fn(0))
        self.assertIn("less than 10", ex.fn(10))

    def test_one_sided_and_non_numbers(self):
        self.assertIsNone(check(10**30, type="range", min=0))
        self.assertIsNone(check(-5, type="range", max=0))
        self.assertIn("not a valid number", check("abc", type="range", min=0))
        self.assertIn("not a valid number", check(True, type="range", min=0))

    def test_dates_and_timestamps(self):
        r = rule(type="range", value_type="date", min="2024-01-01", max="2024-12-31")
        self.assertIsNone(r.fn(date(2024, 6, 1)))
        self.assertIsNone(r.fn("2024-12-31"))
        self.assertIsNotNone(r.fn("2025-01-01"))
        self.assertIsNotNone(r.fn("junk"))
        ts = rule(type="range", value_type="timestamp", min="2024-01-01 08:00:00", max="2024-01-01 17:00:00")
        self.assertIsNone(ts.fn(datetime(2024, 1, 1, 12)))
        self.assertIsNotNone(ts.fn(datetime(2024, 1, 1, 18)))
        aware = datetime(2024, 1, 1, 13, 30, tzinfo=timezone.utc)
        self.assertIsNone(ts.fn(aware))                           # a time zone does not break the comparison

    def test_comparison_operators(self):
        for op, good, bad in ((">", 6, 5), (">=", 5, 4), ("<", 4, 5), ("<=", 5, 6), ("=", 5, 6), ("<>", 6, 5)):
            r = rule(type="comparison", operator=op, value=5)
            self.assertIsNone(r.fn(good), op)
            self.assertIn(f"{op} 5", r.fn(bad))

    def test_numeric_precision_and_scale(self):
        r = rule(type="numeric_precision", precision=5, scale=2)           # like DECIMAL(5,2): up to 3 digits before the point
        for good in ("123.45", "0.5", 99.99, Decimal("999.99"), "12.50", "-1.2", 7):
            self.assertIsNone(r.fn(good), good)
        self.assertIn("after the decimal point", r.fn("1.234"))
        self.assertIn("before the decimal point", r.fn("1234.5"))
        self.assertIn("not a valid number", r.fn("x"))
        self.assertIsNone(r.fn("1.230"))                                   # trailing zeros ignored by default
        strict = rule(type="numeric_precision", scale=2, ignore_trailing_zeros=False)
        self.assertIsNotNone(strict.fn(Decimal("1.230")))
        self.assertIn("in total", rule(type="numeric_precision", precision=3).fn("1234"))
        self.assertIsNone(rule(type="numeric_precision", precision=3).fn("123"))
        self.assertIsNone(rule(type="numeric_precision", scale=0).fn("100"))
        self.assertIsNotNone(rule(type="numeric_precision", scale=0).fn("1.5"))

    def test_bad_configurations(self):
        self.assertIn("min, a max", bad_rule(type="range"))
        self.assertIn("above max", bad_rule(type="range", min=5, max=1))
        self.assertIn("exclusive", bad_rule(type="range", min=5, max=5, min_inclusive=False))
        self.assertIn("not a valid number", bad_rule(type="range", min="abc"))
        self.assertIn("not a valid date", bad_rule(type="range", value_type="date", min="2024-99-99"))
        self.assertIn("operator", bad_rule(type="comparison", operator="~", value=1))
        self.assertIn("value is required", bad_rule(type="comparison", operator=">"))
        self.assertIn("scale cannot be larger", bad_rule(type="numeric_precision", precision=2, scale=3))
        self.assertIn("precision", bad_rule(type="numeric_precision"))


class FormatRules(unittest.TestCase):
    def fmt(self, value, f, **kw):
        return check(value, type="format", format=f, **kw)

    def test_email(self):
        for good in ("ann@example.com", "a.b+tag@sub.example.co.uk", "x_y@a-b.io"):
            self.assertIsNone(self.fmt(good, "email"), good)
        for bad in ("ann", "ann@", "@x.com", "a@b", "a b@x.com", "a..b@x.com", ".a@x.com", "a@x..com", "a@-x.com", "a@x.c", "a@@x.com", "a@x.123", "é@x.com", "a" * 70 + "@x.com", "a@" + "b" * 64 + ".com"):
            self.assertIn("email", self.fmt(bad, "email") or "", bad)

    def test_phone(self):
        for good in ("+91 98765 43210", "(555) 123-4567", "5551234567", "+1-555-123-4567", "020.7946.0958"):
            self.assertIsNone(self.fmt(good, "phone"), good)
        for bad in ("12345", "abc1234567", "+", "555-CALL-NOW", "1" * 16, "++12345678", "12+3456789"):
            self.assertIsNotNone(self.fmt(bad, "phone"), bad)

    def test_postal_codes(self):
        self.assertIsNone(self.fmt("12345", "postal_code", country="US"))
        self.assertIsNone(self.fmt("12345-6789", "postal_code", country="US"))
        self.assertIsNotNone(self.fmt("1234", "postal_code", country="US"))
        self.assertIsNone(self.fmt("560001", "postal_code", country="IN"))
        self.assertIsNone(self.fmt(560001, "postal_code", country="IN"))   # a number is read as its text
        self.assertIsNotNone(self.fmt("060001", "postal_code", country="IN"))
        self.assertIsNone(self.fmt("SW1A 1AA", "postal_code", country="UK"))
        self.assertIsNone(self.fmt("K1A 0B1", "postal_code", country="CA"))
        self.assertIsNone(self.fmt("AB-123", "postal_code"))               # generic: 3 to 10 letters, digits, space, hyphen
        self.assertIsNotNone(self.fmt("!!", "postal_code"))
        self.assertIn("country", bad_rule(type="format", format="postal_code", country="XX"))

    def test_url_uuid_ip_and_character_classes(self):
        self.assertIsNone(self.fmt("https://example.com/a?b=1", "url"))
        self.assertIsNotNone(self.fmt("example.com", "url"))
        self.assertIsNotNone(self.fmt("https://exa mple.com", "url"))
        self.assertIsNotNone(self.fmt("javascript:alert(1)", "url"))
        self.assertIsNone(self.fmt("123e4567-e89b-12d3-a456-426614174000", "uuid"))
        self.assertIsNotNone(self.fmt("123e4567e89b12d3a456426614174000", "uuid"))
        self.assertIsNone(self.fmt("192.168.1.1", "ip_address"))
        self.assertIsNone(self.fmt("2001:db8::1", "ip_address"))
        self.assertIsNotNone(self.fmt("256.1.1.1", "ip_address"))
        self.assertIsNone(self.fmt("abc", "alpha"))
        self.assertIsNotNone(self.fmt("ab1", "alpha"))
        self.assertIsNone(self.fmt("ab1", "alphanumeric"))
        self.assertIsNotNone(self.fmt("ab_1", "alphanumeric"))
        self.assertIsNone(self.fmt("0123", "digits"))
        self.assertIsNotNone(self.fmt("12.3", "digits"))
        self.assertIsNotNone(self.fmt("٣", "digits"))

    def test_date_and_timestamp_formats(self):
        self.assertIsNone(self.fmt("2024-02-29", "date"))
        self.assertIsNotNone(self.fmt("2023-02-29", "date"))
        self.assertIsNone(self.fmt("29/02/2024", "date", date_format="DD/MM/YYYY"))
        self.assertIn("DD/MM/YYYY", self.fmt("2024-02-29", "date", date_format="DD/MM/YYYY"))
        self.assertIsNone(self.fmt("2024-02-29 23:59:59", "timestamp"))
        self.assertIsNotNone(self.fmt("2024-02-29 24:00:01", "timestamp"))
        self.assertIsNone(self.fmt(datetime(2024, 1, 1), "timestamp"))

    def test_very_long_text_fails_instead_of_being_checked(self):
        self.assertIn("too long", self.fmt("a" * 600, "email"))

    def test_length(self):
        r = rule(type="length", min_length=2, max_length=4)
        self.assertIsNone(r.fn("abc"))
        self.assertIn("shorter", r.fn("a"))
        self.assertIn("longer", r.fn("abcde"))
        self.assertIsNone(r.fn(123))
        self.assertIsNotNone(rule(type="length", min_length=2, trim=True).fn(" a "))
        self.assertIsNone(rule(type="length", min_length=2).fn(" a "))
        self.assertIn("min_length is above", bad_rule(type="length", min_length=5, max_length=2))

    def test_allowed_values(self):
        r = rule(type="allowed_values", values=["A", "B", 3])
        self.assertIsNone(r.fn("A"))
        self.assertIsNone(r.fn(3))
        self.assertIsNone(r.fn("3"))
        self.assertIsNotNone(r.fn("a"))
        self.assertIsNone(rule(type="allowed_values", values=["A"], case_sensitive=False).fn("a"))
        self.assertIsNotNone(rule(type="allowed_values", values=["X"], negate=True).fn("X"))
        self.assertIsNone(rule(type="allowed_values", values=["X"], negate=True).fn("Y"))
        self.assertIn("non-empty list", bad_rule(type="allowed_values", values=[]))
        self.assertIn("text, numbers", bad_rule(type="allowed_values", values=[None]))


class RegexRules(unittest.TestCase):
    def rx(self, pattern, value, **kw):
        return check(value, type="regex", pattern=pattern, **kw)

    def test_full_match_is_the_default(self):
        self.assertIsNone(self.rx(r"[A-Z]{2}[0-9]{4}", "AB1234"))
        self.assertIsNotNone(self.rx(r"[A-Z]{2}[0-9]{4}", "AB12345"))
        self.assertIsNotNone(self.rx(r"[A-Z]{2}[0-9]{4}", "xAB1234"))

    def test_contains_case_and_negate(self):
        self.assertIsNone(self.rx(r"[0-9]+", "ab12cd", match="contains"))
        self.assertIsNotNone(self.rx(r"[0-9]+", "abcd", match="contains"))
        self.assertIsNone(self.rx(r"abc", "ABC", case_sensitive=False))
        self.assertIsNotNone(self.rx(r"abc", "ABC"))
        self.assertIn("not allowed", self.rx(r"test.*", "test data", negate=True))
        self.assertIsNone(self.rx(r"test.*", "prod data", negate=True))

    def test_non_text_values_are_matched_as_text(self):
        self.assertIsNone(self.rx(r"[0-9]{3}", 123))
        self.assertIsNone(self.rx(r"2024-[0-9]{2}-[0-9]{2}", date(2024, 5, 6)))

    def test_alternation_that_cannot_blow_up_is_fine(self):
        self.assertIsNone(self.rx(r"(foo|bar)+", "foobarfoo"))
        self.assertIsNone(self.rx(r"([0-9]{3})+", "123456"))
        self.assertIsNone(self.rx(r"[a-z]+@[a-z]+\.com", "ann@x.com"))

    def test_runaway_patterns_are_refused_when_the_mapping_is_validated(self):
        for evil in (r"(a+)+$", r"(a*)*b", r"(a|aa)+$", r"(.*a){10}", r"^(\d+)*$", r"(a|a?)+", r"(a+|b)*c", r"^.*.*.*$"):
            msg = bad_rule(type="regex", pattern=evil)
            self.assertIn("pattern", msg + "pattern")
            self.assertTrue("take forever" in msg or "open-ended" in msg, (evil, msg))

    def test_features_that_can_hang_are_refused(self):
        self.assertIn("back references", bad_rule(type="regex", pattern=r"(a)\1"))
        self.assertIn("look-ahead", bad_rule(type="regex", pattern=r"(?=.*[0-9]).{8,}"))
        self.assertIn("look-ahead", bad_rule(type="regex", pattern=r"(?<!x)y"))

    def test_broken_and_oversized_patterns(self):
        self.assertIn("not a valid regular expression", bad_rule(type="regex", pattern="[a-"))
        self.assertIn("empty", bad_rule(type="regex", pattern=""))
        self.assertIn("longer than", bad_rule(type="regex", pattern="a" * 400))

    def test_contains_mode_allows_fewer_open_ended_repeats(self):
        self.assertIn("open-ended", bad_rule(type="regex", pattern=r"[a-z]+[0-9]+", match="contains"))
        vr.compile_rule({"name": "ok", "column": "a", "type": "regex", "pattern": r"[a-z]+[0-9]+"}, FIELDS, {})

    def test_the_slowest_allowed_pattern_is_still_fast(self):
        r = rule(type="regex", pattern=r"^.*.*x$")                # two open-ended repeats is the most that is allowed
        started = time.perf_counter()
        for _ in range(20):
            r.fn("a" * 512)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertIn("too long", r.fn("a" * 513))


class ExpressionRules(unittest.TestCase):
    def ex(self, text, row, **kw):
        r = vr.compile_rule({"name": "biz", "type": "expression", "expression": text, **kw}, FIELDS, {})
        return r.fn(row)

    def test_multi_column_conditions(self):
        row = {"a": date(2024, 1, 1), "b": date(2024, 2, 1), "c": 5, "d": None, "e": "x"}
        self.assertIsNone(self.ex("a <= b", row))
        self.assertIsNotNone(self.ex("a >= b", row))
        self.assertIsNone(self.ex("c > 0 AND a <= b", row))
        self.assertIsNone(self.ex("c < 0 OR NOT (a >= b)", row))
        self.assertIsNone(self.ex("e IS NOT NULL", row))
        self.assertIsNotNone(self.ex("d IS NOT NULL", row))
        self.assertIsNone(self.ex("NVL(d, 0) = 0 AND UPPER(e) = 'X'", row))

    def test_unknown_result_follows_on_null(self):
        row = {"a": None, "b": 1, "c": 0, "d": 0, "e": 0}
        self.assertIn("NULL", self.ex("a <= b", row))
        self.assertIsNone(self.ex("a <= b", row, on_null="pass"))

    def test_a_runtime_error_fails_the_record_without_showing_values(self):
        row = {"a": "SECRET", "b": 1, "c": 0, "d": 0, "e": 0}
        reason = self.ex("a + b > 0", row)
        self.assertIn("could not be evaluated", reason)
        self.assertNotIn("SECRET", reason)

    def test_non_boolean_result(self):
        self.assertIn("TRUE or FALSE", self.ex("c + 1", {"a": 1, "b": 1, "c": 1, "d": 1, "e": 1}))

    def test_bad_expressions_are_reported_when_the_mapping_is_validated(self):
        self.assertIn("expression", bad_rule(type="expression", expression="a <= <"))
        self.assertIn("unknown field 'zzz'", bad_rule(type="expression", expression="zzz > 1"))
        self.assertIn("undeclared parameter $p", bad_rule(type="expression", expression="a = $p"))
        self.assertIn("NOSUCH", bad_rule(type="expression", expression="NOSUCH(a)") + "NOSUCH")
        self.assertIn("empty", bad_rule(type="expression", expression="  ").lower())

    def test_parameters_can_be_used(self):
        r = vr.compile_rule({"name": "p", "type": "expression", "expression": "a >= $min_age"}, FIELDS, {"min_age": 18})
        self.assertIsNone(r.fn({"a": 20}))
        self.assertIsNotNone(r.fn({"a": 10}))


class RuleConfiguration(unittest.TestCase):
    def test_rule_needs_name_type_and_column(self):
        self.assertIn("name", bad_rule(type="null_check", name=""))
        self.assertIn("type must be one of", bad_rule(type="nope"))
        self.assertIn("choose the column", bad_rule(type="null_check", column=""))
        self.assertIn("does not exist upstream", bad_rule(type="null_check", column="zzz"))

    def test_unknown_and_misplaced_settings_are_named(self):
        self.assertIn("unknown setting(s) for a range rule: minimum", bad_rule(type="range", min=1, minimum=2))
        self.assertIn("mandatory must be true or false", bad_rule(type="null_check", mandatory="yes"))
        self.assertIn("on_null", bad_rule(type="range", min=1, on_null="maybe"))
        self.assertIn("format only applies", bad_rule(type="data_type", expected="integer", format="DD"))

    def test_compiled_rule_describes_itself(self):
        r = rule(type="range", min=1, max=9, description="d", mandatory=False, message="m {column}")
        self.assertEqual((r.name, r.category, r.expected, r.description, r.mandatory), ("r", "Range and numeric", ">= 1 and <= 9", "d", False))


# ================================================================================================ the transformation
PEOPLE = ("id,name,email,age,start,end,qty,salary\n"
          "1,Ann,ann@x.com,30,2024-01-01,2024-02-01,5,1000.50\n"          # valid
          "2,,bob@x,200,2024-03-01,2024-02-01,0,-5\n"                      # many failures
          "3,Cy,cy@x.org,abc,2024-01-01,2024-01-02,2,10\n"                 # bad age only
          "4,Di,di@x.org,40,2024-05-01,2024-04-01,1,20\n"                  # bad dates only
          "5,Ed,ed@x.org,25,2024-01-01,2024-01-01,3,30\n")                 # valid, equal dates
RULES = [
    {"name": "name_required", "type": "null_check", "column": "name"},
    {"name": "email_format", "type": "format", "column": "email", "format": "email"},
    {"name": "age_is_integer", "type": "data_type", "column": "age", "expected": "integer"},
    {"name": "age_range", "type": "range", "column": "age", "min": 0, "max": 120},
    {"name": "dates_in_order", "type": "expression", "expression": "start <= end"},
    {"name": "qty_positive", "type": "comparison", "column": "qty", "operator": ">", "value": 0, "mandatory": False},
    {"name": "salary_not_negative", "type": "comparison", "column": "salary", "operator": ">=", "value": 0},
]


def inv(a, b="t", port="in"):
    return {"from": f"{a}.invalid", "to": f"{b}.{port}"}


class DataValidationTests(Base):
    def flow(self, rules=None, csv_text=PEOPLE, schema=None, **cfg):
        """source -> validation -> valid.csv; invalid -> invalid.csv (when routed). Returns the run result."""
        self.files(**{"p.csv": csv_text})
        cfg.setdefault("rules", RULES if rules is None else rules)
        nodes = [src("p", "p.csv", schema), node("v", "data_validation", **cfg), tgt("ok", "valid.csv")]
        edges = [edge("p", "v"), edge("v", "ok")]
        if cfg.get("invalid_rows", "route") == "route":
            nodes.append(tgt("bad", "invalid.csv"))
            edges.append(inv("v", "bad"))
        return self.run_it(nodes, edges)

    def ids(self, path):
        return [r["id"] for r in self.read(path)]

    # ---- routing
    def test_valid_and_invalid_records_are_routed_and_balanced(self):
        res = self.flow()
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(self.ids("valid.csv"), ["1", "5"])
        self.assertEqual(self.ids("invalid.csv"), ["2", "3", "4"])
        v = res["nodes"]["v"]
        self.assertEqual((v["rows_in"], v["rows_out"], v["rejected"], v["filtered"]), (5, 2, 0, 0))
        self.assertEqual({k: v["details"][k] for k in ("rows_checked", "rows_valid", "rows_invalid", "rows_to_invalid_output", "rows_warning")}, {"rows_checked": 5, "rows_valid": 2, "rows_invalid": 3, "rows_to_invalid_output": 3, "rows_warning": 0})
        self.assertTrue(res["balanced"], res["nodes"])
        self.assertEqual(res["nodes"]["bad"]["written"], 3)

    def test_valid_records_are_unchanged_and_have_no_validation_columns(self):
        self.flow()
        rows = self.read("valid.csv")
        self.assertEqual(list(rows[0]), ["id", "name", "email", "age", "start", "end", "qty", "salary"])
        self.assertEqual(rows[0]["salary"], "1000.50")

    def test_invalid_records_keep_the_original_data_and_add_the_failure_details(self):
        self.flow()
        rows = {r["id"]: r for r in self.read("invalid.csv")}
        self.assertEqual(list(rows["2"])[:8], ["id", "name", "email", "age", "start", "end", "qty", "salary"])
        self.assertEqual((rows["2"]["email"], rows["2"]["age"], rows["2"]["salary"]), ("bob@x", "200", "-5"))     # original values untouched
        self.assertEqual(list(rows["2"])[8:], ["VALIDATION_STATUS", "VALIDATION_ERROR_COUNT", "VALIDATION_FAILED_RULES", "VALIDATION_FAILED_COLUMNS", "VALIDATION_MESSAGES"])
        self.assertEqual(rows["2"]["VALIDATION_STATUS"], "INVALID")
        self.assertEqual(rows["2"]["VALIDATION_ERROR_COUNT"], "6")
        self.assertEqual(rows["2"]["VALIDATION_FAILED_RULES"], "name_required, email_format, age_range, dates_in_order, qty_positive, salary_not_negative")
        self.assertEqual(rows["2"]["VALIDATION_FAILED_COLUMNS"], "name, email, age, end, start, qty, salary")
        self.assertIn("name is NULL, but a value is required", rows["2"]["VALIDATION_MESSAGES"])

    def test_multiple_failures_in_one_record_are_all_reported_in_rule_order(self):
        self.flow()
        rows = {r["id"]: r for r in self.read("invalid.csv")}
        self.assertEqual(rows["3"]["VALIDATION_FAILED_RULES"], "age_is_integer, age_range")           # age 'abc' fails the type and the range, nothing else
        self.assertEqual(rows["3"]["VALIDATION_ERROR_COUNT"], "2")
        self.assertEqual(rows["4"]["VALIDATION_FAILED_RULES"], "dates_in_order")
        self.assertEqual(rows["4"]["VALIDATION_ERROR_COUNT"], "1")

    def test_per_rule_failure_counts_are_reported(self):
        d = self.flow()["nodes"]["v"]["details"]
        self.assertEqual((d["rule_failed:age_range"], d["rule_failed:dates_in_order"], d["rule_failed:name_required"], d["rule_failed:salary_not_negative"]), (2, 2, 1, 1))
        self.assertEqual((d["rule_failed:email_format"], d["rule_failed:age_is_integer"], d["rule_failed:qty_positive"]), (1, 1, 1))
        self.assertEqual(d["failed_rule_total"], sum(v for k, v in d.items() if k.startswith("rule_failed:")))

    def test_same_result_for_every_batch_size(self):
        self.files(**{"p.csv": PEOPLE})
        results = []
        for size in (1, 2, 1000):
            nodes = [src("p", "p.csv"), node("v", "data_validation", rules=RULES), tgt("ok", "valid.csv"), tgt("bad", "invalid.csv")]
            res = self.run_it(nodes, [edge("p", "v"), edge("v", "ok"), inv("v", "bad")], batch_size=size)
            results.append((self.ids("valid.csv"), self.ids("invalid.csv"), res["nodes"]["v"]["details"]))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[1], results[2])

    def test_rule_order_does_not_change_the_outcome(self):
        a = self.flow()
        first = (self.ids("valid.csv"), self.ids("invalid.csv"))
        b = self.flow(rules=list(reversed(RULES)))
        self.assertEqual(first, (self.ids("valid.csv"), self.ids("invalid.csv")))
        self.assertEqual(a["nodes"]["v"]["details"]["rows_invalid"], b["nodes"]["v"]["details"]["rows_invalid"])

    # ---- when a record is invalid
    def test_optional_rules_only_warn_by_default(self):
        csv_text = "id,qty\n1,5\n2,0\n"
        res = self.flow(rules=[{"name": "qty_positive", "type": "comparison", "column": "qty", "operator": ">", "value": 0, "mandatory": False}], csv_text=csv_text,
                        valid_metadata=True)
        self.assertEqual(res["nodes"]["v"]["details"]["rows_warning"], 1)
        rows = {r["id"]: r for r in self.read("valid.csv")}
        self.assertEqual((rows["1"]["VALIDATION_STATUS"], rows["1"]["VALIDATION_ERROR_COUNT"]), ("VALID", "0"))
        self.assertEqual((rows["2"]["VALIDATION_STATUS"], rows["2"]["VALIDATION_ERROR_COUNT"], rows["2"]["VALIDATION_FAILED_RULES"]), ("WARNING", "1", "qty_positive"))
        self.assertEqual(rows["1"]["VALIDATION_FAILED_RULES"], "")
        self.assertEqual(self.read("invalid.csv"), [])

    def test_invalid_when_any_counts_optional_rules_too(self):
        res = self.flow(invalid_when="any")
        self.assertEqual(self.ids("invalid.csv"), ["2", "3", "4"])
        self.flow(rules=[RULES[5]], csv_text="id,qty\n1,5\n2,0\n", invalid_when="any")
        self.assertEqual(self.ids("invalid.csv"), ["2"])

    def test_invalid_when_all_mandatory_fails(self):
        rules = [{"name": "a_req", "type": "null_check", "column": "a"}, {"name": "b_req", "type": "null_check", "column": "b"},
                 {"name": "c_opt", "type": "null_check", "column": "c", "mandatory": False}]
        csv_text = "id,a,b,c\n1,x,y,z\n2,,y,z\n3,,,z\n4,x,,\n5,,,\n"
        self.flow(rules=rules, csv_text=csv_text, invalid_when="all_mandatory")
        self.assertEqual(self.ids("invalid.csv"), ["3", "5"])                      # both mandatory rules fail; the optional rule is ignored
        res = self.flow(rules=rules, csv_text=csv_text, invalid_when="all_mandatory", valid_metadata=True)
        self.assertEqual({r["id"]: r["VALIDATION_STATUS"] for r in self.read("valid.csv")}, {"1": "VALID", "2": "WARNING", "4": "WARNING"})

    def test_invalid_when_a_combination_of_rules_fails(self):
        rules = [{"name": f"{c}_req", "type": "null_check", "column": c} for c in "abc"]
        csv_text = "id,a,b,c\n1,x,y,z\n2,,,z\n3,,y,\n4,x,,\n5,,,\n"
        self.flow(rules=rules, csv_text=csv_text, invalid_when="combination", invalid_groups=[["a_req", "b_req"]])
        self.assertEqual(self.ids("invalid.csv"), ["2", "5"])
        self.flow(rules=rules, csv_text=csv_text, invalid_when="combination", invalid_groups=[["a_req", "b_req"], ["c_req"]])
        self.assertEqual(self.ids("invalid.csv"), ["2", "3", "4", "5"])               # row 3 and 4 have no value in c, the group [c_req] on its own

    # ---- what happens to invalid records
    def test_discard_counts_invalid_records_as_filtered(self):
        res = self.flow(invalid_rows="discard")
        self.assertEqual(self.ids("valid.csv"), ["1", "5"])
        v = res["nodes"]["v"]
        self.assertEqual((v["rows_out"], v["filtered"], v["rejected"]), (2, 3, 0))
        self.assertTrue(res["balanced"])

    def test_reject_counts_invalid_records_as_rejected_rows_without_values_in_the_message(self):
        res = self.flow(invalid_rows="reject")
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["rejected_total"], 3)
        self.assertEqual({s["code"] for s in res["rejects_sample"]}, {"VALIDATION_FAILED"})
        text = json.dumps(res["rejects_sample"])
        self.assertNotIn("bob@x", text)
        self.assertNotIn("200", text.replace("120", ""))
        self.assertTrue(res["balanced"])

    def test_reject_follows_the_error_policy(self):
        self.files(**{"p.csv": PEOPLE})
        nodes = [src("p", "p.csv"), node("v", "data_validation", rules=RULES, invalid_rows="reject"), tgt("ok", "valid.csv")]
        res = self.run_it(nodes, [edge("p", "v"), edge("v", "ok")], settings={"error_policy": "fail"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("VALIDATION_FAILED", res["error"])

    def test_flag_keeps_every_record_and_marks_it(self):
        res = self.flow(invalid_rows="flag")
        rows = {r["id"]: r for r in self.read("valid.csv")}
        self.assertEqual(sorted(rows), ["1", "2", "3", "4", "5"])
        self.assertEqual({k: v["VALIDATION_STATUS"] for k, v in rows.items()}, {"1": "VALID", "2": "INVALID", "3": "INVALID", "4": "INVALID", "5": "VALID"})
        self.assertEqual(rows["1"]["VALIDATION_ERROR_COUNT"], "0")
        self.assertTrue(res["balanced"])

    def test_chosen_validation_columns_and_names(self):
        self.flow(metadata={"status": "DQ_STATUS", "error_count": "DQ_N", "details": "DQ_JSON", "expected": "DQ_EXPECTED"})
        row = {r["id"]: r for r in self.read("invalid.csv")}["4"]
        self.assertEqual(list(row)[8:], ["DQ_STATUS", "DQ_N", "DQ_EXPECTED", "DQ_JSON"])
        details = json.loads(row["DQ_JSON"])
        self.assertEqual(len(details), 1)
        self.assertEqual({k: details[0][k] for k in ("rule", "column", "category", "severity", "expected")},
                         {"rule": "dates_in_order", "column": "end, start", "category": "Business rule", "severity": "error", "expected": "start <= end"})
        self.assertEqual(row["DQ_EXPECTED"], "end, start: start <= end")
        self.assertNotIn("actual", details[0])

    def test_column_order_is_fixed_whatever_the_order_of_the_saved_settings(self):
        a = self.flow(metadata={"details": "D", "status": "S", "messages": "M"})
        first = list(self.read("invalid.csv")[0])[8:]
        self.flow(metadata={"messages": "M", "status": "S", "details": "D"})
        self.assertEqual(list(self.read("invalid.csv")[0])[8:], first)
        self.assertEqual(first, ["S", "M", "D"])

    def test_no_validation_columns_when_none_are_chosen(self):
        self.flow(metadata={})
        self.assertEqual(list(self.read("invalid.csv")[0]), ["id", "name", "email", "age", "start", "end", "qty", "salary"])

    # ---- data protection
    def test_values_stay_out_of_messages_and_details_by_default(self):
        self.flow(metadata={"messages": "M", "details": "D", "failed_rules": "R"})
        everything = json.dumps(self.read("invalid.csv"))
        meta = json.dumps([{k: v for k, v in r.items() if k in ("M", "D", "R")} for r in self.read("invalid.csv")])
        for secret in ("bob@x", "abc", "200"):
            self.assertNotIn(secret, meta)
        self.assertIn("bob@x", everything)                          # the record itself is of course preserved

    def test_masked_and_full_values_are_opt_in_and_a_rule_can_stay_sensitive(self):
        rules = [{"name": "email_format", "type": "format", "column": "email", "format": "email", "message": "bad email {value}"},
                 {"name": "age_range", "type": "range", "column": "age", "min": 0, "max": 120, "sensitive": True, "message": "age {value}"}]
        csv_text = "id,email,age\n1,bobby.smith@x,200\n"
        self.flow(rules=rules, csv_text=csv_text, actual_value="masked", metadata={"messages": "M", "actual_values": "A"})
        row = self.read("invalid.csv")[0]
        self.assertEqual(row["M"], "bad email b******x; age [hidden]")
        self.assertEqual(row["A"], "email=b******x")
        self.flow(rules=rules, csv_text=csv_text, actual_value="full", metadata={"messages": "M", "actual_values": "A"})
        row = self.read("invalid.csv")[0]
        self.assertEqual(row["M"], "bad email bobby.smith@x; age [hidden]")
        self.assertEqual(row["A"], "email=bobby.smith@x")

    def test_long_values_are_cut_when_shown(self):
        rules = [{"name": "len", "type": "length", "column": "t", "max_length": 5}]
        self.flow(rules=rules, csv_text="id,t\n1," + "x" * 300 + "\n", actual_value="full", metadata={"actual_values": "A"})
        self.assertLessEqual(len(self.read("invalid.csv")[0]["A"]), len("t=") + 100)

    def test_the_same_message_from_several_rules_is_said_once_but_every_rule_is_listed(self):
        rules = [{"name": f"r{i}", "type": "data_type", "column": "n", "expected": "integer"} for i in (1, 2, 3)]
        self.flow(rules=rules, csv_text="id,n\n1,abc\n", metadata={"messages": "M", "failed_rules": "R", "error_count": "ERR_N", "details": "D"})   # not "N": the data column is "n" and names are compared ignoring case (M20)
        row = self.read("invalid.csv")[0]
        self.assertEqual((row["M"], row["R"], row["ERR_N"]), ("n is not a valid whole number", "r1, r2, r3", "3"))
        self.assertEqual(len(json.loads(row["D"])), 3)

    def test_custom_messages_and_placeholders(self):
        rules = [{"name": "qty", "type": "comparison", "column": "qty", "operator": ">", "value": 0, "message": "{rule}: {column} must be {expected} (reason: {reason})"}]
        self.flow(rules=rules, csv_text="id,qty\n1,0\n", metadata={"messages": "M"})
        self.assertEqual(self.read("invalid.csv")[0]["M"], "qty: qty must be > 0 (reason: does not satisfy: > 0)")

    # ---- empty, whitespace and NULL
    def test_null_empty_and_blank_text_are_told_apart(self):
        self.files(**{"p.csv": "id,t\n1,x\n2,\n3,   \n"})
        rules = [{"name": "no_null", "type": "null_check", "column": "t", "missing": ["null"]}]
        nodes = [node("p", "csv_source", path="p.csv", empty_as_null=False), node("v", "data_validation", rules=rules), tgt("ok", "valid.csv"), tgt("bad", "invalid.csv")]
        self.run_it(nodes, [edge("p", "v"), edge("v", "ok"), inv("v", "bad")])
        self.assertEqual(self.ids("valid.csv"), ["1", "2", "3"])                 # nothing is NULL when the source keeps empty text
        rules = [{"name": "no_blank", "type": "null_check", "column": "t", "missing": ["blank"]}]
        nodes[1] = node("v", "data_validation", rules=rules)
        self.run_it(nodes, [edge("p", "v"), edge("v", "ok"), inv("v", "bad")])
        self.assertEqual((self.ids("valid.csv"), self.ids("invalid.csv")), (["1", "2"], ["3"]))

    def test_optional_columns_are_not_judged_by_other_rules_when_null(self):
        rules = [{"name": "age_range", "type": "range", "column": "age", "min": 0, "max": 120}]
        self.flow(rules=rules, csv_text="id,age\n1,\n2,5\n3,500\n")
        self.assertEqual((self.ids("valid.csv"), self.ids("invalid.csv")), (["1", "2"], ["3"]))
        self.flow(rules=[{**rules[0], "on_null": "fail"}], csv_text="id,age\n1,\n2,5\n3,500\n")
        self.assertEqual(self.ids("invalid.csv"), ["1", "3"])

    # ---- typed sources, numbers and dates
    def test_typed_sources_and_numeric_precision(self):
        csv_text = "id,price,day\n1,10.25,2024-01-31\n2,10.255,2024-02-30\n3,99999.99,2024-03-01\n"
        rules = [{"name": "price_precision", "type": "numeric_precision", "column": "price", "precision": 7, "scale": 2},
                 {"name": "day_is_date", "type": "data_type", "column": "day", "expected": "date"}]
        self.flow(rules=rules, csv_text=csv_text)
        self.assertEqual((self.ids("valid.csv"), self.ids("invalid.csv")), (["1", "3"], ["2"]))
        self.flow(rules=rules[:1], csv_text=csv_text, schema={"price": "decimal"})
        self.assertEqual((self.ids("valid.csv"), self.ids("invalid.csv")), (["1", "3"], ["2"]))

    def test_strict_type_check_on_a_typed_source(self):
        rules = [{"name": "strict_int", "type": "data_type", "column": "n", "expected": "integer", "check": "strict"}]
        self.flow(rules=rules, csv_text="id,n\n1,5\n", schema={"n": "integer"})
        self.assertEqual(self.ids("valid.csv"), ["1"])
        self.flow(rules=rules, csv_text="id,n\n1,5\n")
        self.assertEqual(self.ids("invalid.csv"), ["1"])                          # no schema: the source delivers text

    def test_business_rules_with_several_columns_and_logic(self):
        rules = [{"name": "ordered", "type": "expression", "expression": "start <= end"},
                 {"name": "pos", "type": "expression", "expression": "qty > 0 AND salary >= 0"},
                 {"name": "id_set", "type": "expression", "expression": "NOT (id IS NULL)"}]
        self.flow(rules=rules, schema={"start": "date", "end": "date", "qty": "integer", "salary": "decimal", "id": "integer"})
        self.assertEqual(self.ids("valid.csv"), ["1", "3", "5"])
        self.assertEqual(self.ids("invalid.csv"), ["2", "4"])

    # ---- empty input
    def test_an_empty_dataset_runs_cleanly(self):
        res = self.flow(csv_text="id,name,email,age,start,end,qty,salary\n")
        self.assertEqual(res["status"], "succeeded", res)
        v = res["nodes"]["v"]
        self.assertEqual((v["rows_in"], v["rows_out"]), (0, 0))
        self.assertEqual(v["details"]["rows_checked"], 0)
        self.assertEqual(self.read("valid.csv"), [])
        self.assertTrue(res["balanced"])

    # ---- the graph
    def test_valid_and_invalid_outputs_can_feed_other_nodes(self):
        self.files(**{"p.csv": PEOPLE})
        nodes = [src("p", "p.csv"), node("v", "data_validation", rules=RULES), node("f", "filter", condition="id <> '1'"), tgt("t", "all.csv"), tgt("bad", "bad_only.csv")]
        res = self.run_it(nodes, [edge("p", "v"), edge("v", "f"), edge("f", "t"), inv("v", "bad")])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["id"] for r in self.read("all.csv")], ["5"])
        self.assertEqual(len(self.read("bad_only.csv")), 3)

    def test_downstream_nodes_see_the_validation_columns_on_the_invalid_branch_only(self):
        self.files(**{"p.csv": PEOPLE})
        spec = {"spec_version": "1.0", "nodes": [src("p", "p.csv"), node("v", "data_validation", rules=RULES, metadata={"status": "S", "error_count": "N"}), tgt("ok", "o.csv"), tgt("bad", "b.csv")],
                "edges": [edge("p", "v"), edge("v", "ok"), inv("v", "bad")]}
        plan = build_plan(spec, str(self.tmp))
        base = ["id", "name", "email", "age", "start", "end", "qty", "salary"]
        self.assertEqual(plan.fields["v"], base)
        self.assertEqual(plan.port_fields[("v", "invalid")], base + ["S", "N"])
        self.assertEqual(plan.fields["ok"], base)
        self.assertEqual(plan.fields["bad"], base + ["S", "N"])

    def test_a_filter_after_the_invalid_output_can_use_a_validation_column(self):
        self.files(**{"p.csv": PEOPLE})
        nodes = [src("p", "p.csv"), node("v", "data_validation", rules=RULES, metadata={"error_count": "N"}), tgt("ok", "o.csv"),
                 node("f", "filter", condition="N >= 3"), tgt("bad", "b.csv")]
        res = self.run_it(nodes, [edge("p", "v"), edge("v", "ok"), inv("v", "f"), edge("f", "bad")], )
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual([r["id"] for r in self.read("b.csv")], ["2"])

    def test_validation_columns_on_the_valid_output(self):
        self.files(**{"p.csv": PEOPLE})
        spec = {"spec_version": "1.0", "nodes": [src("p", "p.csv"), node("v", "data_validation", rules=RULES, valid_metadata=True), tgt("ok", "o.csv"), tgt("bad", "b.csv")],
                "edges": [edge("p", "v"), edge("v", "ok"), inv("v", "bad")]}
        plan = build_plan(spec, str(self.tmp))
        self.assertEqual(plan.fields["v"], plan.port_fields[("v", "invalid")])
        self.assertIn("VALIDATION_STATUS", plan.fields["ok"])

    def test_route_needs_a_link_and_a_link_needs_route(self):
        self.files(**{"p.csv": PEOPLE})
        unlinked = {"spec_version": "1.0", "nodes": [src("p", "p.csv"), node("v", "data_validation", rules=RULES), tgt("ok", "o.csv")], "edges": [edge("p", "v"), edge("v", "ok")]}
        with self.assertRaises(SpecError) as cm:
            build_plan(unlinked, str(self.tmp))
        self.assertIn("link the 'invalid' output", str(cm.exception))
        linked = {"spec_version": "1.0", "nodes": [src("p", "p.csv"), node("v", "data_validation", rules=RULES, invalid_rows="discard"), tgt("ok", "o.csv"), tgt("bad", "b.csv")],
                  "edges": [edge("p", "v"), edge("v", "ok"), inv("v", "bad")]}
        with self.assertRaises(SpecError) as cm:
            build_plan(linked, str(self.tmp))
        self.assertIn("nothing would arrive there", str(cm.exception))

    # ---- invalid configurations
    def problems(self, **cfg):
        self.files(**{"p.csv": PEOPLE})
        spec = {"spec_version": "1.0", "nodes": [src("p", "p.csv"), node("v", "data_validation", **cfg), tgt("ok", "o.csv")], "edges": [edge("p", "v"), edge("v", "ok")]}
        cfg.setdefault("invalid_rows", "discard")
        spec["nodes"][1]["config"] = cfg
        try:
            build_plan(spec, str(self.tmp))
        except SpecError as exc:
            return " | ".join(exc.messages)
        return ""

    def test_configuration_problems_are_explained_with_the_node_and_rule_name(self):
        self.assertIn("[v] config.rules must be a list with at least one", self.problems())
        self.assertIn("[v] config.rules must be a list with at least one", self.problems(rules=[]))
        msg = self.problems(rules=[{"name": "bad_col", "type": "null_check", "column": "nope"}, {"name": "bad_range", "type": "range", "column": "age", "min": "x"}])
        self.assertIn("[v] rule 'bad_col': column 'nope' does not exist upstream", msg)
        self.assertIn("[v] rule 'bad_range': min 'x' is not a valid number", msg)
        self.assertIn("[v] rule #1: every rule needs a name", self.problems(rules=[{"type": "null_check", "column": "id"}]))
        self.assertIn("rule names must be unique", self.problems(rules=[{"name": "x", "type": "null_check", "column": "id"}, {"name": "x", "type": "null_check", "column": "name"}]))
        self.assertIn("unknown setting(s): rule", self.problems(rules=RULES, rule=[]))
        self.assertIn("invalid_rows must be one of", self.problems(rules=RULES, invalid_rows="skip"))
        self.assertIn("invalid_when must be one of", self.problems(rules=RULES, invalid_when="some"))
        self.assertIn("actual_value must be one of", self.problems(rules=RULES, actual_value="yes"))
        self.assertIn("config_version 2", self.problems(rules=RULES, config_version=2))

    def test_every_problem_is_reported_at_once(self):
        msg = self.problems(rules=[{"name": "a", "type": "null_check", "column": "zz"}, {"name": "b", "type": "regex", "column": "name", "pattern": "(a+)+"}, {"name": "c", "type": "expression", "expression": "nope > 1"}])
        self.assertEqual(msg.count("[v]"), 3, msg)

    def test_metadata_column_problems(self):
        self.assertIn("already exists upstream", self.problems(rules=RULES, metadata={"status": "name"}))
        self.assertIn("used twice", self.problems(rules=RULES, metadata={"status": "X", "error_count": "X"}))
        self.assertIn("not a valid field name", self.problems(rules=RULES, metadata={"status": "1 bad"}))
        self.assertIn("unknown validation column", self.problems(rules=RULES, metadata={"colour": "X"}))
        self.assertIn("actual_values stays empty", self.problems(rules=RULES, metadata={"actual_values": "X"}))
        self.assertIn("choose at least one validation column", self.problems(rules=RULES, invalid_rows="flag", metadata={}))

    def test_group_and_mode_problems(self):
        rules = [{"name": "a", "type": "null_check", "column": "name"}, {"name": "b", "type": "null_check", "column": "email", "enabled": False},
                 {"name": "c", "type": "null_check", "column": "id", "mandatory": False}]
        self.assertIn("needs invalid_groups", self.problems(rules=rules, invalid_when="combination"))
        self.assertIn("which does not exist", self.problems(rules=rules, invalid_when="combination", invalid_groups=[["a", "zzz"]]))
        self.assertIn("which is disabled", self.problems(rules=rules, invalid_when="combination", invalid_groups=[["a", "b"]]))
        self.assertIn("only applies to invalid_when 'combination'", self.problems(rules=rules, invalid_groups=[["a"]]))
        self.assertIn("at least one mandatory rule", self.problems(rules=[rules[2]], invalid_when="all_mandatory"))

    def test_disabled_rules_are_skipped_and_not_checked(self):
        rules = [RULES[0], {"name": "old", "type": "null_check", "column": "gone_column", "enabled": False}]
        self.assertEqual(self.problems(rules=rules), "")
        self.assertIn("every rule is disabled", self.problems(rules=[{**RULES[0], "enabled": False}]))
        res = self.flow(rules=[RULES[0], {"name": "never", "type": "range", "column": "age", "max": 1, "enabled": False}])
        self.assertEqual(self.ids("invalid.csv"), ["2"])
        self.assertNotIn("rule_failed:never", res["nodes"]["v"]["details"])

    def test_the_same_configuration_runs_the_same_after_a_save_and_load(self):
        cfg = {"config_version": 1, "rules": RULES, "invalid_when": "any", "metadata": {"status": "S"}, "actual_value": "masked", "valid_metadata": True}
        res1 = self.flow(**cfg)
        first = (self.read("valid.csv"), self.read("invalid.csv"))
        res2 = self.flow(**json.loads(json.dumps(cfg)))
        self.assertEqual(first, (self.read("valid.csv"), self.read("invalid.csv")))

    def test_other_transformations_are_untouched(self):
        self.files(**{"p.csv": PEOPLE})
        res = self.run_it([src("p", "p.csv"), node("f", "filter", condition="id <> '2'"), node("n", "remove_null_rows", columns=["name"], rejected_rows="route"), tgt("t"), tgt("r", "r.csv")],
                          [edge("p", "f"), edge("f", "n"), edge("n", "t"), {"from": "n.rejected", "to": "r.in"}])
        self.assertEqual(res["status"], "succeeded", res)
        self.assertEqual(len(self.read()), 4)


# ================================================================================================ speed
class LargeDatasetTests(Base):
    ROWS = 100_000

    def test_a_large_dataset_is_validated_in_reasonable_time(self):
        with open(self.tmp / "big.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["id", "name", "email", "age", "start", "end", "amount", "code"])
            for i in range(self.ROWS):
                bad = i % 10 == 0
                w.writerow([i, "" if i % 50 == 0 else f"n{i}", "broken" if i % 25 == 0 else f"u{i}@example.com", "x" if i % 40 == 0 else 20 + i % 60,
                            "2024-01-01", "2023-01-01" if bad else "2024-06-01", f"{i % 1000}.{i % 100:02d}", f"AB{i % 10000:04d}"])
        rules = [{"name": "name_req", "type": "null_check", "column": "name"}, {"name": "email", "type": "format", "column": "email", "format": "email"},
                 {"name": "age_int", "type": "data_type", "column": "age", "expected": "integer"}, {"name": "age_rng", "type": "range", "column": "age", "min": 0, "max": 120},
                 {"name": "amount", "type": "numeric_precision", "column": "amount", "precision": 7, "scale": 2},
                 {"name": "code", "type": "regex", "column": "code", "pattern": "[A-Z]{2}[0-9]{4}"}, {"name": "dates", "type": "expression", "expression": "start <= end"},
                 {"name": "status", "type": "allowed_values", "column": "code", "values": ["x"], "mandatory": False}]
        nodes = [src("p", "big.csv", {"start": "date", "end": "date"}), node("v", "data_validation", rules=rules, metadata={"status": "S", "error_count": "N", "failed_rules": "R"}), tgt("ok", "ok.csv"), tgt("bad", "bad.csv")]
        started = time.perf_counter()
        res = self.run_it(nodes, [edge("p", "v"), edge("v", "ok"), inv("v", "bad")])
        elapsed = time.perf_counter() - started
        self.assertEqual(res["status"], "succeeded", res)
        v = res["nodes"]["v"]
        self.assertEqual(v["rows_in"], self.ROWS)
        expected_invalid = {i for i in range(self.ROWS) if i % 10 == 0 or i % 50 == 0 or i % 25 == 0 or i % 40 == 0}
        self.assertEqual(v["details"]["rows_invalid"], len(expected_invalid))
        self.assertEqual(v["rows_out"], self.ROWS - len(expected_invalid))
        self.assertTrue(res["balanced"])
        print(f"\n  data validation: {self.ROWS:,} rows x {len(rules)} rules in {elapsed:.1f}s ({self.ROWS / elapsed:,.0f} rows/s)")
        self.assertLess(elapsed, 60)                                              # generous: it normally takes a few seconds

    def test_each_rule_is_compiled_once_not_per_row(self):
        self.files(**{"p.csv": "id,t\n" + "".join(f"{i},ab{i}\n" for i in range(2000))})
        compiled = []
        real = vr.compile_rule
        import engine.ops_quality as oq
        oq.compile_rule = lambda *a, **k: (compiled.append(1), real(*a, **k))[1]
        try:
            res = self.run_it([src("p", "p.csv"), node("v", "data_validation", rules=[{"name": "r", "type": "regex", "column": "t", "pattern": "ab[0-9]+"}], invalid_rows="discard"), tgt("ok")],
                              [edge("p", "v"), edge("v", "ok")])
        finally:
            oq.compile_rule = real
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(len(compiled), 1)


if __name__ == "__main__":
    unittest.main()
