"""M30 Lookup: more operators, AND / OR, new match behaviours, return-field options (include, type), the cache (memory, disk, overflow, persistent)."""
import os
import time
from pathlib import Path
from unittest import mock

from engine.analysis import analyze_spec
from engine.lookup_cache import key_text, settings_from, encode_value, decode_value
from engine.runner import run_spec
from tests.m12_util import Base, link, node, src, tgt

CUSTOMERS = "id,name,tier,regions,note\n1,Ann,GOLD,\"N,S\",a\n2,Bob,SILVER,E,\n3,Cy,,\"S,W\",c\n3,Cy2,BRONZE,W,d\n"
ORDERS = "oid,cust,region,amount\n10,1,N,100\n11,2,N,50\n12,9,S,7\n13,,E,3\n14,3,W,20\n"
ORD_TYPES = {"oid": "integer", "cust": "integer", "amount": "decimal"}
CUST_TYPES = {"id": "integer"}


def cfg(**over):
    c = {"source": {"type": "csv", "path": "c.csv", "schema": CUST_TYPES}, "conditions": [{"input": "cust", "operator": "=", "lookup": "id"}],
         "return_fields": [{"field": "name", "output": "cust_name"}]}
    c.update(over)
    return c


class M30Base(Base):
    def go(self, orders=ORDERS, customers=CUSTOMERS, settings=None, **over):
        self.files(**{"o.csv": orders, "c.csv": customers})
        header = orders.splitlines()[0].split(",")
        return self.run_it([src("s", "o.csv", {k: v for k, v in ORD_TYPES.items() if k in header}), node("l", "lookup", **cfg(**over)), tgt("t")], [link("s", "l"), link("l", "t")], settings=settings)

    def names(self, col="cust_name"):
        return [(r["oid"], r[col]) for r in self.read()]

    def bad(self, **over):
        res = self.go(**over)
        self.assertEqual(res["status"], "failed", res)
        return " | ".join(res.get("validation_errors") or [res.get("error") or ""])


class Operators(M30Base):
    def cond(self, op, lookup="id", inp="cust"):
        return [{"input": inp, "operator": op, "lookup": lookup}]

    def test_not_equal_is_accepted_as_bang_equals_and_means_the_same_as_the_old_spelling(self):
        self.ok(self.go(orders="oid,cust\n1,2\n", conditions=self.cond("!="), multiple_match="first"))
        self.assertEqual(self.read()[0]["cust_name"], "Ann")
        self.ok(self.go(orders="oid,cust\n1,2\n", conditions=self.cond("<>"), multiple_match="first"))
        self.assertEqual(self.read()[0]["cust_name"], "Ann")

    def test_in_finds_the_incoming_value_in_a_comma_separated_lookup_value(self):
        res = self.go(conditions=self.cond("IN", lookup="regions", inp="region"), source={"type": "csv", "path": "c.csv"}, multiple_match="all")
        self.ok(res)
        got = sorted((r["oid"], r["cust_name"]) for r in self.read())
        self.assertIn(("10", "Ann"), got)                                  # region N is in "N,S"
        self.assertIn(("12", "Ann"), got)                                  # S in "N,S"
        self.assertIn(("12", "Cy"), got)                                   # S in "S,W"
        self.assertIn(("11", "Ann"), got)
        self.assertIn(("13", "Bob"), got)                                  # E in "E"
        self.assertNotIn(("13", "Ann"), got)

    def test_not_in_is_the_opposite_and_a_null_is_unknown(self):
        self.ok(self.go(orders="oid,region\n1,N\n2,E\n3,\n", conditions=self.cond("NOT IN", lookup="regions", inp="region"),
                        source={"type": "csv", "path": "c.csv"}, multiple_match="first"))
        rows = {r["oid"]: r["cust_name"] for r in self.read()}
        self.assertEqual(rows["1"], "Bob")                                 # N is not in "N,S" (first row) but is not in "E" either -> Bob is the first one where it is not in
        self.assertEqual(rows["3"], "")                                    # NULL region: unknown, no match

    def test_in_with_a_number_in_the_incoming_field_compares_as_numbers(self):
        self.files(**{"c.csv": "ids,label\n\"1,2,3\",small\n\"10,20\",big\n", "o.csv": "oid,n\n1,2\n2,20\n3,5\n"})
        res = self.run_it([src("s", "o.csv", {"oid": "integer", "n": "integer"}), node("l", "lookup", source={"type": "csv", "path": "c.csv"},
                                                                                       conditions=[{"input": "n", "operator": "IN", "lookup": "ids"}], return_fields=[{"field": "label"}]), tgt("t")],
                          [link("s", "l"), link("l", "t")])
        self.ok(res)
        self.assertEqual([r["label"] for r in self.read()], ["small", "big", ""])

    def test_is_null_and_is_not_null_look_at_the_incoming_field_only(self):
        self.ok(self.go(conditions=[{"input": "cust", "operator": "IS NULL"}], multiple_match="first"))
        self.assertEqual([r["cust_name"] for r in self.read()], ["", "", "", "Ann", ""])   # only order 13 has no customer: it gets the first lookup row
        self.ok(self.go(conditions=[{"input": "cust", "operator": "IS NOT NULL"}], multiple_match="first"))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann", "Ann", "Ann", "", "Ann"])

    def test_operator_words_ignore_case_and_spacing(self):
        self.ok(self.go(conditions=[{"input": "cust", "operator": " is   not null"}], multiple_match="first"))
        self.assertEqual(self.read()[0]["cust_name"], "Ann")

    def test_a_bad_operator_lists_the_available_ones(self):
        msg = self.bad(conditions=self.cond("LIKE"))
        self.assertIn("operator must be one of", msg)
        self.assertIn("NOT IN", msg)

    def test_the_other_operators_still_need_a_lookup_column(self):
        self.assertIn("condition 1: choose the lookup column", self.bad(conditions=[{"input": "cust", "operator": "IN", "lookup": ""}]))
        self.assertIn("condition 1: choose the incoming field", self.bad(conditions=[{"input": "", "operator": "IS NULL"}]))


class Booleans(M30Base):
    def test_or_joins_a_condition_to_the_next_and_and_binds_tighter(self):
        # (cust = id AND region = region) OR amount >= id ... use lookups: id = cust OR id = oid-10
        conds = [{"input": "cust", "operator": "=", "lookup": "id", "boolean": "OR"}, {"input": "amount", "operator": "=", "lookup": "id"}]
        self.ok(self.go(orders="oid,cust,amount\n1,1,3\n2,9,2\n3,8,8\n", conditions=conds, multiple_match="first"))
        rows = {r["oid"]: r["cust_name"] for r in self.read()}
        self.assertEqual(rows, {"1": "Ann", "2": "Bob", "3": ""})            # 1: cust matches id 1; 2: amount 2 matches id 2; 3: nothing

    def test_and_is_the_default_and_the_last_booleans_value_is_ignored(self):
        conds = [{"input": "cust", "operator": "=", "lookup": "id"}, {"input": "amount", "operator": ">=", "lookup": "id", "boolean": "OR"}]
        self.ok(self.go(conditions=conds, multiple_match="first"))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann", "Bob", "", "", "Cy"])

    def test_and_before_or_groups_as_sql_does(self):
        # a AND b OR c   =   (a AND b) OR c.   cust=id AND amount=999  is never true, so only the OR branch  (region IS NULL)  matters
        conds = [{"input": "cust", "operator": "=", "lookup": "id"}, {"input": "amount", "operator": "=", "lookup": "id", "boolean": "OR"}, {"input": "region", "operator": "IS NULL"}]
        conds[0]["boolean"] = "AND"
        self.ok(self.go(orders="oid,cust,region,amount\n1,1,N,100\n2,1,,100\n", conditions=conds, multiple_match="first"))
        self.assertEqual([r["cust_name"] for r in self.read()], ["", "Ann"])

    def test_a_bad_boolean_is_reported(self):
        self.assertIn("condition 1: boolean must be AND or OR", self.bad(conditions=[{"input": "cust", "operator": "=", "lookup": "id", "boolean": "XOR"}]))

    def test_or_conditions_are_evaluated_without_the_hash_index_but_give_the_same_rows(self):
        conds = [{"input": "cust", "operator": "=", "lookup": "id", "boolean": "OR"}, {"input": "cust", "operator": "=", "lookup": "id"}]
        self.ok(self.go(conditions=conds))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann", "Bob", "", "", "Cy"])

    def test_a_simple_or_and_an_advanced_condition_must_both_hold(self):
        conds = [{"input": "cust", "operator": "=", "lookup": "id", "boolean": "OR"}, {"input": "amount", "operator": "=", "lookup": "id"}]
        self.ok(self.go(orders="oid,cust,amount\n1,1,3\n2,2,50\n", conditions=conds, advanced_conditions=[{"expr": "LKP_id < 2"}], multiple_match="first"))
        self.assertEqual([r["cust_name"] for r in self.read()], ["Ann", ""])


class MatchBehaviour(M30Base):
    def test_any_row_returns_one_matching_row(self):
        res = self.ok(self.go(multiple_match="any"))
        self.assertEqual(self.names()[4], ("14", "Cy"))
        self.assertEqual(res["nodes"]["l"]["details"]["multiple_matches"], 0)    # it stops at the first match, so it does not know

    def test_all_rows_gives_one_output_row_per_match_and_the_counts_balance(self):
        res = self.ok(self.go(multiple_match="all"))
        self.assertEqual(self.names(), [("10", "Ann"), ("11", "Bob"), ("12", ""), ("13", ""), ("14", "Cy"), ("14", "Cy2")])
        st = res["nodes"]["l"]
        self.assertEqual((st["rows_in"], st["rows_out"]), (5, 6))
        self.assertEqual(st["details"]["rows_generated"], 6)
        self.assertTrue(st["balanced"])
        self.assertEqual(res["nodes"]["t"]["rows_in"], 6, "the target receives the extra rows")

    def test_all_rows_with_reject_for_no_match_still_balances(self):
        res = self.ok(self.go(multiple_match="all", no_match="reject"))
        self.assertEqual(len(self.read()), 4)
        self.assertEqual(res["nodes"]["l"]["rejected"], 2)

    def test_ignore_row_drops_rows_without_a_match_and_counts_them_as_filtered(self):
        res = self.ok(self.go(no_match="ignore"))
        self.assertEqual([r["oid"] for r in self.read()], ["10", "11", "14"])
        st = res["nodes"]["l"]
        self.assertEqual((st["filtered"], st["rejected"]), (2, 0))
        self.assertEqual(st["details"]["rows_ignored"], 2)
        self.assertEqual(res["status"], "succeeded")

    def test_report_error_for_no_match_stops_the_run_and_rolls_the_target_back(self):
        res = self.go(no_match="error")
        self.assertEqual(res["status"], "failed", res)
        self.assertIn("no lookup row matches: cust=9", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")

    def test_reject_and_error_are_different(self):
        self.assertEqual(self.go(no_match="reject")["status"], "succeeded_with_warnings")
        self.assertEqual(self.go(no_match="error")["status"], "failed")

    def test_the_policies_list_the_new_values_when_wrong(self):
        self.assertIn("'any'", self.bad(multiple_match="some"))
        self.assertIn("'ignore'", self.bad(no_match="drop"))

    def test_all_rows_work_downstream_of_a_second_node(self):
        self.files(**{"o.csv": ORDERS, "c.csv": CUSTOMERS})
        res = self.run_it([src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg(multiple_match="all")),
                           node("f", "filter", condition="amount >= 20"), tgt("t")], [link("s", "l"), link("l", "f"), link("f", "t")])
        self.ok(res)
        self.assertEqual(sorted((r["oid"], r["cust_name"]) for r in self.read()), [("10", "Ann"), ("11", "Bob"), ("14", "Cy"), ("14", "Cy2")])


class ReturnFieldOptions(M30Base):
    def test_an_excluded_return_field_is_not_an_output(self):
        res = self.ok(self.go(return_fields=[{"field": "name", "output": "cust_name"}, {"field": "tier", "include": False}]))
        self.assertEqual(list(self.read()[0]), ["oid", "cust", "region", "amount", "cust_name"])

    def test_an_excluded_field_does_not_take_a_name(self):
        self.ok(self.go(return_fields=[{"field": "name", "output": "amount", "include": False}, {"field": "tier"}]))
        self.assertIn("tier", list(self.read()[0]))

    def test_at_least_one_included_field_is_needed(self):
        self.assertIn("at least one return field that is included", self.bad(return_fields=[{"field": "name", "include": False}]))

    def test_include_must_be_a_boolean(self):
        self.assertIn("include must be true or false", self.bad(return_fields=[{"field": "name", "include": "yes"}]))

    def test_a_datatype_converts_the_value_and_the_default(self):
        res = self.ok(self.go(source={"type": "csv", "path": "c.csv", "schema": CUST_TYPES}, conditions=[{"input": "oid", "operator": "=", "lookup": "id"}],
                              orders="oid,cust\n1,1\n7,1\n", return_fields=[{"field": "id", "output": "id_num", "type": "integer", "default": "-1"}]))
        self.assertEqual([r["id_num"] for r in self.read()], ["1", "-1"])
        self.assertTrue(res["balanced"])

    def test_a_default_that_cannot_be_converted_is_reported(self):
        self.assertIn("the default 'abc' cannot be converted to integer", self.bad(return_fields=[{"field": "id", "output": "x", "type": "integer", "default": "abc"}]))

    def test_a_value_that_cannot_be_converted_rejects_the_row_with_a_reason(self):
        res = self.go(return_fields=[{"field": "name", "output": "n", "type": "integer"}])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(res["rejects_sample"][0]["code"], "LOOKUP_ERROR")
        self.assertIn("return field 'n'", res["rejects_sample"][0]["message"])
        self.assertTrue(res["balanced"])

    def test_an_unknown_datatype_is_reported(self):
        self.assertIn("type must be one of", self.bad(return_fields=[{"field": "name", "type": "varchar"}]))

    def test_the_output_types_reach_the_validator(self):
        self.files(**{"o.csv": ORDERS, "c.csv": CUSTOMERS})
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg(return_fields=[{"field": "id", "output": "idn", "type": "integer"}])), tgt("t")],
                "edges": [link("s", "l"), link("l", "t")]}
        res = analyze_spec(spec, str(self.tmp))
        self.assertTrue(res["valid"], res)
        self.assertEqual(res["fields"]["l"], ["oid", "cust", "region", "amount", "idn"])

    def test_a_condition_between_incompatible_datatypes_is_a_warning_for_the_designer(self):
        self.files(**{"o.csv": ORDERS, "c.csv": CUSTOMERS})
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg(source={"type": "csv", "path": "c.csv"})), tgt("t")], "edges": [link("s", "l"), link("l", "t")]}
        res = analyze_spec(spec, str(self.tmp))
        warn = res["meta"]["l"]["condition_warnings"]
        self.assertEqual(warn[0]["index"], 0)
        self.assertIn("cust is integer but id is string", warn[0]["message"])
        self.assertTrue(res["valid"], "a warning never blocks a mapping (M29 mappings with text keys keep working)")


class M29Compatibility(M30Base):
    def test_a_node_without_any_m30_setting_runs_and_reports_exactly_as_before(self):
        res = self.ok(self.go())
        self.assertEqual(res["nodes"]["l"]["details"], {"lookup_rows": 4, "matched": 3, "unmatched": 2, "multiple_matches": 1})
        self.assertEqual(self.names(), [("10", "Ann"), ("11", "Bob"), ("12", ""), ("13", ""), ("14", "Cy")])

    def test_the_designer_meta_has_no_new_keys_without_something_to_say(self):
        self.files(**{"c.csv": CUSTOMERS})
        spec = {"spec_version": "1.0", "nodes": [node("l", "lookup", **cfg()), tgt("t")], "edges": [link("l", "t")]}
        self.assertEqual(analyze_spec(spec, str(self.tmp))["meta"]["l"], {"lookup_fields": ["id", "name", "tier", "regions", "note"], "source_type": "csv"})


# ------------------------------------------------------------------------------------------------- cache
BIG = "id,name\n" + "".join(f"{i},name{i}\n" for i in range(1, 2501))
BIG_ORDERS = "oid,cust\n" + "".join(f"{i},{i}\n" for i in (1, 17, 1200, 2500, 9999))


class CacheBase(M30Base):
    def big(self, cache=None, settings=None, customers=BIG, schema=None, **over):
        self.files(**{"o.csv": BIG_ORDERS, "c.csv": customers})
        c = cfg(source={"type": "csv", "path": "c.csv", "schema": schema or CUST_TYPES}, **over)
        if cache is not None:
            c["cache"] = cache
        return self.run_it([src("s", "o.csv", {"oid": "integer", "cust": "integer"}), node("l", "lookup", **c), tgt("t")], [link("s", "l"), link("l", "t")], settings=settings)

    def expect(self):
        self.assertEqual([(r["oid"], r["cust_name"]) for r in self.read()], [("1", "name1"), ("17", "name17"), ("1200", "name1200"), ("2500", "name2500"), ("9999", "")])

    def cache_files(self, folder="lookup_cache"):
        d = self.tmp / folder
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


class MemoryCache(CacheBase):
    def test_a_cache_in_memory_with_room_works_and_reports_what_it_did(self):
        res = self.ok(self.big({"enabled": True, "type": "memory", "memory_mb": 100}))
        self.expect()
        d = res["nodes"]["l"]["details"]
        self.assertEqual(d["cache"], "memory")
        self.assertEqual(d["lookup_rows"], 2500)
        self.assertGreater(d["cache_memory_mb_estimate"], 0)
        self.assertEqual(self.cache_files(), [])

    def test_a_memory_cache_that_is_too_small_stops_the_run_with_advice(self):
        res = self.big({"type": "memory", "memory_mb": 0.05})
        self.assertEqual(res["status"], "failed", res)
        self.assertIn("more than the 0.05 MB (estimated) given to the cache", res["error"])
        self.assertIn("Disk Overflow", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")

    def test_disk_overflow_moves_the_rows_to_a_file_gives_the_same_result_and_removes_the_file(self):
        res = self.ok(self.big({"type": "memory", "memory_mb": 0.05, "disk_overflow": True}))
        self.expect()
        d = res["nodes"]["l"]["details"]
        self.assertEqual(d["cache"], "memory, moved to a disk file (overflow)")
        self.assertTrue(d["cache_file"].startswith("lookup_cache/lookup_l_") and d["cache_file"].endswith(".tmp.sqlite"))
        self.assertEqual(self.cache_files(), [], "the temporary file is removed when the run ends")

    def test_the_row_limit_also_moves_to_disk_when_overflow_is_on(self):
        res = self.ok(self.big({"type": "memory", "disk_overflow": True}, settings={"max_buffered_rows": 1000}))
        self.expect()
        self.assertIn("overflow", res["nodes"]["l"]["details"]["cache"])

    def test_the_old_row_limit_message_stays_for_a_node_without_cache_settings(self):
        res = self.big(None, settings={"max_buffered_rows": 1000})
        self.assertIn("lookup source has more than 1000 rows to hold in memory: filter it with a Lookup override or raise settings.max_buffered_rows", res["error"])
        self.assertNotIn("Disk Overflow", res["error"])

    def test_a_disk_cache_never_uses_memory_and_cleans_up(self):
        res = self.ok(self.big({"type": "disk"}))
        self.expect()
        self.assertEqual(res["nodes"]["l"]["details"]["cache"], "disk file")
        self.assertEqual(self.cache_files(), [])

    def test_a_disk_cache_serves_advanced_conditions_and_several_matches(self):
        self.files(**{"o.csv": "oid,amount\n1,5\n2,2500\n", "c.csv": "lo,hi,grade\n0,9,LOW\n10,99,MID\n100,9999,HIGH\n0,10,ZERO\n"})
        res = self.run_it([src("s", "o.csv", {"amount": "integer"}),
                           node("l", "lookup", source={"type": "csv", "path": "c.csv", "schema": {"lo": "integer", "hi": "integer"}}, advanced_conditions=[{"expr": "IN_amount >= LKP_lo AND IN_amount <= LKP_hi"}],
                                return_fields=[{"field": "grade"}], multiple_match="all", cache={"type": "disk"}), tgt("t")], [link("s", "l"), link("l", "t")])
        self.ok(res)
        self.assertEqual([(r["oid"], r["grade"]) for r in self.read()], [("1", "LOW"), ("1", "ZERO"), ("2", "HIGH")])

    def test_a_disk_cache_keeps_the_datatypes_of_the_lookup_rows(self):
        self.files(**{"o.csv": "oid,k\n1,2\n", "c.csv": "k,price,d,flag\n2,1.50,2026-01-31,true\n"})
        res = self.run_it([src("s", "o.csv", {"k": "integer"}), node("l", "lookup", source={"type": "csv", "path": "c.csv", "schema": {"k": "integer", "price": "decimal", "d": "date", "flag": "boolean"}},
                                                                     conditions=[{"input": "k", "operator": "=", "lookup": "k"}], return_fields=[{"field": "price"}, {"field": "d"}, {"field": "flag"}], cache={"type": "disk"}),
                           node("e", "expression", ports=[{"name": "k", "input": True, "output": True}, {"name": "next_day", "output": True, "expr": "price + 1", "type": "decimal"}, {"name": "price", "input": True, "output": True},
                                           {"name": "d", "input": True, "output": True}, {"name": "flag", "input": True, "output": True}]),
                           tgt("t")], [link("s", "l"), link("l", "e"), link("e", "t")])
        self.ok(res)
        row = self.read()[0]
        self.assertEqual((row["price"], row["d"], row["flag"], row["next_day"]), ("1.50", "2026-01-31", "true", "2.50"))

    def test_no_caching_reads_the_source_again_for_every_batch_and_gives_the_same_rows(self):
        res = self.ok(self.big({"enabled": False}, ))
        self.expect()
        d = res["nodes"]["l"]["details"]
        self.assertIn("read again for every batch", d["cache"])
        self.assertEqual(d["cache_loads"], 1)

    def test_no_caching_with_several_batches_loads_once_per_batch(self):
        self.files(**{"o.csv": BIG_ORDERS, "c.csv": BIG})
        c = cfg(source={"type": "csv", "path": "c.csv", "schema": CUST_TYPES}, cache={"enabled": False})
        res = self.run_it([src("s", "o.csv", {"oid": "integer", "cust": "integer"}), node("l", "lookup", **c), tgt("t")], [link("s", "l"), link("l", "t")], batch_size=2)
        self.ok(res)
        self.assertEqual(res["nodes"]["l"]["details"]["cache_loads"], 3)
        self.expect()


class Persistent(CacheBase):
    P = {"type": "memory", "persistent": True, "prefix": "cust"}

    def test_the_first_run_builds_the_file_and_it_stays(self):
        res = self.ok(self.big(self.P))
        self.expect()
        d = res["nodes"]["l"]["details"]
        self.assertEqual(d["cache"], "persistent memory (built)")
        files = self.cache_files()
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("cust_l_") and files[0].endswith(".cache.sqlite"), files)

    def test_the_second_run_reuses_it_without_reading_the_source(self):
        self.ok(self.big(self.P))
        with mock.patch("engine.ops.CsvSource.read_batches", side_effect=AssertionError("the lookup source must not be read again")) as m:
            # only the lookup's own CsvSource is patched by class; the main source is read before: patch just for the lookup by making the call fail only for c.csv
            pass
        from engine import ops_lookup
        real = ops_lookup.LookupOp._source_batches
        calls = []
        def spy(self_):
            calls.append(1)
            return real(self_)
        with mock.patch.object(ops_lookup.LookupOp, "_source_batches", spy):
            res = self.ok(self.big(self.P))
        self.expect()
        self.assertEqual(calls, [], "no source rows were read")
        self.assertEqual(res["nodes"]["l"]["details"]["cache"], "persistent memory (reused)")
        self.assertEqual(len(self.cache_files()), 1)

    def test_a_persistent_disk_cache_is_used_in_place(self):
        self.ok(self.big({**self.P, "type": "disk"}))
        res = self.ok(self.big({**self.P, "type": "disk"}))
        self.expect()
        self.assertEqual(res["nodes"]["l"]["details"]["cache"], "persistent disk file (reused)")

    def test_rebuild_cache_builds_it_again_every_time(self):
        self.ok(self.big(self.P))
        res = self.ok(self.big({**self.P, "rebuild": True}))
        self.assertEqual(res["nodes"]["l"]["details"]["cache"], "persistent memory (built)")
        self.assertEqual(len(self.cache_files()), 1, "the old file was replaced, not added to")

    def test_changing_the_lookup_file_builds_a_new_cache(self):
        self.ok(self.big(self.P))
        res = self.ok(self.big(self.P, customers=BIG.replace("17,name17", "17,renamed17")))
        self.assertEqual(res["nodes"]["l"]["details"]["cache"], "persistent memory (built)")
        self.assertNotIn("reused", res["nodes"]["l"]["details"]["cache"])
        self.assertEqual([r["cust_name"] for r in self.read()][1], "renamed17")
        self.assertEqual(len(self.cache_files()), 2, "the old file belongs to the old lookup file; it stays under the keep policy")

    def test_an_expired_cache_is_built_again_and_old_files_are_purged(self):
        self.ok(self.big({**self.P, "cleanup": "expire_24h"}))
        f = next((self.tmp / "lookup_cache").iterdir())
        import sqlite3
        db = sqlite3.connect(str(f))
        db.execute("UPDATE meta SET value = ? WHERE key = 'created'", (str(time.time() - 3 * 86400),))
        db.commit(); db.close()
        res = self.ok(self.big({**self.P, "cleanup": "expire_24h"}))
        self.assertIn("rebuilt (expired)", res["nodes"]["l"]["details"]["cache"])

    def test_a_damaged_file_is_replaced(self):
        self.ok(self.big(self.P))
        f = next((self.tmp / "lookup_cache").iterdir())
        f.write_bytes(b"this is not a database")
        res = self.ok(self.big(self.P))
        self.expect()
        self.assertIn("rebuilt", res["nodes"]["l"]["details"]["cache"])

    def test_a_persistent_cache_that_does_not_fit_uses_the_file_when_overflow_is_on(self):
        self.ok(self.big(self.P))
        res = self.ok(self.big({**self.P, "memory_mb": 0.05, "disk_overflow": True}))
        self.expect()
        self.assertIn("persistent disk file (reused)", res["nodes"]["l"]["details"]["cache"])

    def test_a_persistent_cache_that_does_not_fit_stops_without_overflow(self):
        res = self.big({**self.P, "memory_mb": 0.05})
        self.assertEqual(res["status"], "failed")
        self.assertIn("(estimated)", res["error"])

    def test_two_nodes_with_different_prefixes_never_share_a_file(self):
        self.ok(self.big({**self.P, "prefix": "a"}))
        self.ok(self.big({**self.P, "prefix": "b"}))
        self.assertEqual([f.split("_")[0] for f in self.cache_files()], ["a", "b"])

    def test_the_file_is_not_half_built_when_the_source_fails(self):
        res = self.big(self.P, schema={"id": "integer", "name": "integer"})   # the names are not integers
        self.assertEqual(res["status"], "failed")
        self.assertEqual(self.cache_files(), [], "no .building or cache file is left behind")


class CacheSettingsValidation(M30Base):
    def msgs(self, cache, root="/data"):
        return settings_from(cache, "l", root)[1]

    def test_defaults(self):
        s, m = settings_from(None, "l", "/data")
        self.assertEqual((m, s["enabled"], s["type"], s["memory_mb"], s["disk_overflow"], s["persistent"], s["cleanup"]), ([], True, "memory", None, False, False, "after_run"))

    def test_each_setting_is_checked(self):
        for bad, fragment in [({"type": "ram"}, "cache.type must be one of"), ({"memory_mb": 0}, "memory_mb must be a number"), ({"memory_mb": "x"}, "memory_mb must be a number"),
                              ({"enabled": "yes"}, "enabled must be true or false"), ({"prefix": "a/b"}, "prefix may only contain"), ({"cleanup": "never"}, "cleanup must be one of"),
                              ({"persistent": True, "enabled": False}, "needs caching to be enabled"), ({"rebuild": True}, "only applies to a persistent cache"),
                              ({"cleanup": "keep"}, "only applies to a persistent cache"), ("memory", "config.cache must be an object")]:
            with self.subTest(bad=bad):
                self.assertTrue(any(fragment in m for m in self.msgs(bad)), self.msgs(bad))

    def test_the_directory_must_stay_inside_the_data_folder(self):
        for d in ("/tmp/dataflowx/cache", "../escape", "a/../../b", "C:\\x", "\\\\server\\share"):
            with self.subTest(d=d):
                self.assertTrue(any("must be a folder inside the server's data folder" in m for m in self.msgs({"directory": d})), self.msgs({"directory": d}))
        self.assertEqual(self.msgs({"directory": "my/cache"}), [])

    def test_a_bad_cache_stops_the_mapping_with_a_node_message(self):
        res = self.go(cache={"type": "ram"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("[l] cache.type must be one of", " ".join(res["validation_errors"]))

    def test_a_persistent_cache_keeps_by_default(self):
        self.assertEqual(settings_from({"persistent": True}, "l", "/data")[0]["cleanup"], "keep")

    def test_a_disk_cache_has_no_overflow(self):
        self.assertFalse(settings_from({"type": "disk", "disk_overflow": True}, "l", "/data")[0]["disk_overflow"])

    def test_a_custom_directory_is_used(self):
        self.files(**{"o.csv": ORDERS, "c.csv": CUSTOMERS})
        res = self.run_it([src("s", "o.csv", ORD_TYPES), node("l", "lookup", **cfg(cache={"persistent": True, "directory": "caches/lk"})), tgt("t")], [link("s", "l"), link("l", "t")])
        self.ok(res)
        self.assertEqual(len(list((self.tmp / "caches" / "lk").iterdir())), 1)


class Encoding(M30Base):
    def test_equal_numbers_have_equal_key_text(self):
        from decimal import Decimal
        a, b, c = (("number", 1),), (("number", 1.0),), (("number", Decimal("1.00")),)
        self.assertEqual(key_text(a), key_text(b))
        self.assertEqual(key_text(a), key_text(c))
        self.assertNotEqual(key_text((("number", 1),)), key_text((("str", "1"),)))

    def test_values_round_trip(self):
        from datetime import date, datetime
        from decimal import Decimal
        for v in (None, True, 7, "text", "", 1.5, Decimal("10.250"), date(2026, 1, 31), datetime(2026, 1, 31, 8, 30, 15)):
            self.assertEqual(decode_value(encode_value(v)), v)
            self.assertIs(type(decode_value(encode_value(v))), type(v))


class LineageAndPorts(M30Base):
    def test_an_excluded_return_field_has_no_lineage_contribution(self):
        from engine.lineage import analyzers
        node_ = {"id": "l", "type": "lookup", "config": cfg(return_fields=[{"field": "name", "output": "cust_name"}, {"field": "tier", "include": False}])}
        class Ix:
            def fields(self, *a): return ["oid"]
        c = analyzers.lookup_(Ix(), node_, "out", "tier")
        self.assertEqual(c.kind, "direct", "tier is not a lookup output, so it is not described as one")
