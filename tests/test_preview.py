"""Transformation Data Preview (engine/preview.py): what goes into and comes out of one node, on a sample, read-only.
Pure-Python tests (no web framework, no database server)."""
import copy, csv, json, os, re, shutil, tempfile, unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest import mock

from engine import preview as pv
from engine.ops import SpecError
from engine.runner import run_spec
from engine.spec import ALL_OPS, build_plan
from tests.sample_files import SAMPLES, stage_sources

ROOT = Path(__file__).resolve().parent.parent
CSV_SAMPLES = ["customer_load", "customer_keys", "customer_validation", "customer_dedup_exists",
               "orders_report", "orders_pivot", "orders_flatten", "m12_lookup_window_router"]


def load(name):
    return json.loads((SAMPLES / f"{name}.json").read_text())


def files_under(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_file())


def simple(nodes, edges, **extra):
    return {"spec_version": "1.0", "nodes": nodes, "edges": edges, "layout": {}, **extra}


class Staged(unittest.TestCase):
    """A temporary data root holding the sample input files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        stage_sources(self.root)

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class ValueHelpers(unittest.TestCase):
    def test_cells_are_json_safe_and_keep_exact_values(self):
        self.assertEqual([pv.cell(v) for v in (None, True, 7, 1.5, "x")], [None, True, 7, 1.5, "x"])
        self.assertEqual(pv.cell(Decimal("15000.50")), "15000.50", "an exact decimal stays exact (as text)")
        self.assertEqual(pv.cell(date(2024, 3, 1)), "2024-03-01")
        self.assertEqual(pv.cell(datetime(2024, 3, 1, 10, 5, 0)), "2024-03-01 10:05:00")
        self.assertEqual(pv.cell(float("nan")), "nan")
        self.assertEqual(pv.cell(2 ** 70), str(2 ** 70), "an integer a browser cannot hold exactly becomes text")
        self.assertTrue(pv.cell(b"\x00\x01").startswith("0x0001"))
        long = pv.cell("x" * 5000)
        self.assertEqual(len(long), pv.MAX_CELL_CHARS)
        self.assertTrue(long.endswith("…"))
        json.dumps([pv.cell(v) for v in (Decimal("1.1"), date.today(), datetime.now(), b"ab", {"a": 1})])

    def test_datatypes_are_read_from_the_values(self):
        self.assertEqual([pv.datatype_of(v) for v in (None, True, 3, Decimal(1), 1.5, datetime.now(), date.today(), "t")],
                         [None, "boolean", "integer", "decimal", "float", "timestamp", "date", "string"])

    def test_limits_fall_back_to_defaults_for_nonsense(self):
        self.assertEqual(pv.clamp(10, 1, 200, 50), 10)
        self.assertEqual((pv.clamp(0, 1, 200, 50), pv.clamp(999, 1, 200, 50)), (1, 200))
        self.assertEqual([pv.clamp(v, 1, 200, 50) for v in (None, "7", True, 2.5)], [50, 50, 50, 50])


class EveryNodeOfEverySample(unittest.TestCase):
    """The same answer shape for every kind of node (the tab is one screen for all of them)."""
    KEYS = {"ok", "node", "type", "role", "validation_errors", "error", "inputs", "outputs", "stats", "rejected", "details", "warnings", "sample", "notes"}

    def each_node(self):
        for name in CSV_SAMPLES:
            spec = load(name)
            for n in spec["nodes"]:
                yield name, spec, n

    def test_every_node_previews_with_the_same_shape(self):
        seen = set()
        for name, spec, n in self.each_node():
            r = pv.preview_node(spec, n["id"], str(SAMPLES))
            self.assertEqual(set(r), self.KEYS, (name, n["id"]))
            self.assertTrue(r["ok"], (name, n["id"], r["validation_errors"], r["error"]))
            json.dumps(r)                                            # plain data: the API can send it as is
            seen.add(n["type"])
            for side in r["inputs"] + r["outputs"]:
                self.assertEqual(set(side), {"port", "label", "from", "from_port", "columns", "rows", "row_count", "shown", "available"})
                self.assertLessEqual(len(side["rows"]), pv.DEFAULT_ROWS)
                self.assertEqual(side["shown"], len(side["rows"]))
                names = [c["name"] for c in side["columns"]]
                for row in side["rows"]:
                    self.assertEqual(set(row), set(names), (name, n["id"], side["label"]))
        # every operator that needs no database is covered by the shipped samples
        self.assertEqual(seen, {"csv_source", "csv_target", "filter", "expression", "joiner", "aggregator", "sorter", "deduplicate", "row_existence",
                                "remove_null_rows", "hash_key", "surrogate_key", "data_validation", "flatten", "pivot", "unpivot", "lookup", "window", "router"})

    def test_rows_add_up_at_every_node(self):
        for name, spec, n in self.each_node():
            r = pv.preview_node(spec, n["id"], str(SAMPLES))
            st = r["stats"]
            if r["role"] != "source":
                self.assertEqual(sum(i["row_count"] for i in r["inputs"]), st["rows_in"], (name, n["id"]))
            if r["role"] == "transformation":
                self.assertEqual(sum(o["row_count"] for o in r["outputs"]), st["rows_out"], (name, n["id"]))
                if n["type"] not in ("flatten", "pivot", "unpivot", "aggregator", "joiner", "lookup", "deduplicate", "row_existence"):   # these change the row count by design
                    self.assertEqual(st["rows_in"], st["rows_out"] + st["rejected"] + st["filtered"], (name, n["id"], st))

    def test_roles(self):
        spec = load("orders_report")
        roles = {n["id"]: pv.preview_node(spec, n["id"], str(SAMPLES))["role"] for n in spec["nodes"]}
        self.assertEqual(roles["src_orders"], "source")
        self.assertEqual(roles["tgt_totals"], "target")
        self.assertEqual({roles[k] for k in ("flt_paid", "join_customers", "agg_totals", "srt_totals")}, {"transformation"})

    def test_ports_follow_the_node(self):
        def ports(name, nid):
            r = pv.preview_node(load(name), nid, str(SAMPLES))
            return [i["label"] for i in r["inputs"]], [o["label"] for o in r["outputs"]]
        self.assertEqual(ports("orders_report", "join_customers"), (["left", "right"], ["out"]))
        self.assertEqual(ports("customer_validation", "dv_customers"), (["in"], ["out", "invalid"]))
        self.assertEqual(ports("customer_dedup_exists", "dedup_latest"), (["in"], ["out", "duplicates"]))
        self.assertEqual(ports("customer_dedup_exists", "exists_not_blocked"), (["primary", "reference"], ["out"]))
        self.assertEqual(ports("customer_keys", "rmnull_balance"), (["in"], ["out", "rejected"]))
        self.assertEqual(ports("m12_lookup_window_router", "rtr_size"), (["in"], ["default", "large", "refunded"]))
        self.assertEqual(ports("orders_report", "src_orders"), ([], ["out"]))

    def test_what_comes_out_is_what_the_configuration_says(self):
        spec = load("customer_load")
        r = pv.preview_node(spec, "flt_active", str(SAMPLES))
        self.assertEqual({row["STATUS"] for row in r["outputs"][0]["rows"]}, {"ACTIVE"})
        self.assertEqual(r["stats"]["filtered"], r["inputs"][0]["row_count"] - r["outputs"][0]["row_count"])
        changed = copy.deepcopy(spec)
        next(n for n in changed["nodes"] if n["id"] == "flt_active")["config"]["condition"] = "STATUS = 'INACTIVE'"
        r2 = pv.preview_node(changed, "flt_active", str(SAMPLES))
        self.assertEqual({row["STATUS"] for row in r2["outputs"][0]["rows"]}, {"INACTIVE"})
        self.assertNotEqual(r["outputs"][0]["row_count"], r2["outputs"][0]["row_count"])

    def test_columns_carry_datatypes(self):
        r = pv.preview_node(load("customer_load"), "src_customers", str(SAMPLES))
        types = {c["name"]: c["type"] for c in r["outputs"][0]["columns"]}
        self.assertEqual(types["CUSTOMER_ID"], "integer")
        self.assertEqual(types["BALANCE"], "decimal")
        self.assertEqual(types["SIGNUP_DATE"], "date")

    def test_rejected_rows_are_listed_with_the_reason(self):
        r = pv.preview_node(load("customer_load"), "src_customers", str(SAMPLES))
        self.assertEqual(r["rejected"]["count"], 2)
        self.assertTrue({x["code"] for x in r["rejected"]["rows"]} <= {"TYPE_CONVERSION", "MALFORMED_ROW"}, r["rejected"])
        self.assertTrue(all(x["message"] and isinstance(x["row"], dict) for x in r["rejected"]["rows"]))
        self.assertEqual(r["stats"]["rejected"], 2)



class ErrorPolicy(Staged):
    def test_error_policy_fail_stops_a_run_but_not_a_preview(self):
        spec = load("customer_load")
        spec["settings"] = {**spec.get("settings", {}), "error_policy": "fail"}
        self.assertEqual(run_spec(spec, {}, str(self.root))["status"], "failed", "the policy really does stop a run on a rejected row")
        r = pv.preview_node(spec, "src_customers", str(self.root))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["rejected"]["count"], 2, "the preview lists the rejects instead")


class PreviewMatchesARun(Staged):
    """The preview of a target shows what a run writes into it."""

    def norm_preview(self, v):
        return "" if v is None else str(v)

    def test_every_target_of_every_sample_receives_what_the_run_writes(self):
        checked = 0
        for name in CSV_SAMPLES:
            spec = load(name)
            for sub in self.root.glob("target_files"):
                shutil.rmtree(sub)
            result = run_spec(spec, {}, str(self.root))
            self.assertIn(result["status"], ("succeeded", "succeeded_with_warnings"), (name, result))
            for n in spec["nodes"]:
                if n["type"] != "csv_target":
                    continue
                r = pv.preview_node(spec, n["id"], str(self.root), rows=pv.MAX_ROWS)
                self.assertTrue(r["ok"], (name, n["id"], r["validation_errors"]))
                written = r["outputs"][0]
                with open(self.root / n["config"]["path"], newline="", encoding="utf-8") as fh:
                    got = list(csv.DictReader(fh, delimiter=n["config"].get("delimiter", ",")))
                self.assertEqual([c["name"] for c in written["columns"]], list(got[0].keys()) if got else [c["name"] for c in written["columns"]], (name, n["id"]))
                self.assertEqual(written["row_count"], len(got), (name, n["id"]))
                self.assertEqual(result["nodes"][n["id"]]["written"], written["row_count"], (name, n["id"]))
                for row, line in zip(written["rows"], got):
                    for col, text in line.items():
                        self.assertEqual(self.norm_preview(row[col]).replace("True", "true").replace("False", "false"), text.replace("True", "true").replace("False", "false"), (name, n["id"], col))
                checked += 1
        self.assertGreaterEqual(checked, 12)

    def test_node_statistics_equal_the_runs_statistics(self):
        spec = load("orders_report")
        result = run_spec(spec, {}, str(self.root))
        for n in spec["nodes"]:
            if n["type"] == "csv_target":
                continue
            st = pv.preview_node(spec, n["id"], str(self.root))["stats"]
            run_st = result["nodes"][n["id"]]
            for k in ("rows_in", "rows_out", "rejected", "filtered"):
                self.assertEqual(st[k], run_st[k], (n["id"], k))


class ReadOnly(Staged):
    def test_nothing_is_written_anywhere(self):
        for name in CSV_SAMPLES:
            spec = load(name)
            spec["settings"] = {**spec.get("settings", {}), "rejects_path": "target_files/rejects.csv"}
            before = files_under(self.root)
            for n in spec["nodes"]:
                pv.preview_node(spec, n["id"], str(self.root))
            self.assertEqual(files_under(self.root), before, name)
        self.assertFalse((self.root / "target_files").exists())

    def test_an_existing_target_file_is_left_untouched(self):
        target = self.write("target_files/out.csv", "keep,me\n1,2\n")
        spec = simple([{"id": "s", "type": "csv_source", "config": {"path": "source_files/customers.csv"}},
                       {"id": "t", "type": "csv_target", "config": {"path": "target_files/out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                      [{"from": "s.out", "to": "t.in"}])
        r = pv.preview_node(spec, "t", str(self.root))
        self.assertTrue(r["ok"])
        self.assertEqual(target.read_text(), "keep,me\n1,2\n")
        self.assertEqual([p for p in files_under(self.root) if p.endswith(".dfx-tmp")], [])

    def test_the_target_is_never_started(self):
        spec = load("customer_load")
        with mock.patch.object(ALL_OPS["csv_target"], "begin", side_effect=AssertionError("begin called")), \
             mock.patch.object(ALL_OPS["csv_target"], "process", side_effect=AssertionError("process called")), \
             mock.patch.object(ALL_OPS["csv_target"], "commit", side_effect=AssertionError("commit called")):
            self.assertTrue(pv.preview_node(spec, "tgt_customers", str(self.root))["ok"])
            self.assertTrue(pv.preview_node(spec, "flt_active", str(self.root))["ok"])

    def test_the_draft_spec_is_not_modified(self):
        spec = load("orders_report")
        before = json.dumps(spec, sort_keys=True)
        for n in spec["nodes"]:
            pv.preview_node(spec, n["id"], str(self.root))
        self.assertEqual(json.dumps(spec, sort_keys=True), before)

    def test_a_path_outside_the_data_root_is_refused(self):
        spec = simple([{"id": "s", "type": "csv_source", "config": {"path": "../outside.csv"}}, {"id": "t", "type": "csv_target", "config": {"path": "o.csv", "strategy": "append"}}],
                      [{"from": "s.out", "to": "t.in"}])
        r = pv.preview_node(spec, "s", str(self.root))
        self.assertFalse(r["ok"])
        self.assertTrue(any("outside the data root" in m for m in r["validation_errors"]), r["validation_errors"])


class UnfinishedMappings(Staged):
    def spec(self):
        return simple([{"id": "s", "type": "csv_source", "config": {"path": "source_files/customers.csv", "schema": {"CUSTOMER_ID": "integer"}}},
                       {"id": "f", "type": "filter", "config": {"condition": "CUSTOMER_ID > 1"}}],
                      [{"from": "s.out", "to": "f.in"}])

    def test_a_node_can_be_previewed_without_a_target_downstream(self):
        r = pv.preview_node(self.spec(), "f", str(self.root))
        self.assertTrue(r["ok"], r["validation_errors"])
        self.assertGreater(r["outputs"][0]["row_count"], 0)
        # ...while Validate still insists on a complete mapping (nothing changed for runs)
        with self.assertRaises(SpecError) as ctx:
            build_plan(self.spec(), str(self.root))
        self.assertTrue(any("has no downstream node" in m for m in ctx.exception.messages) or any("at least one target" in m for m in ctx.exception.messages))

    def test_an_unconnected_node_says_so(self):
        spec = self.spec()
        spec["edges"] = []
        r = pv.preview_node(spec, "f", str(self.root))
        self.assertFalse(r["ok"])
        self.assertEqual(r["validation_errors"], ["[f] has no input connected"])
        self.assertEqual((r["inputs"], r["outputs"]), ([], []))

    def test_broken_settings_report_the_engines_message(self):
        spec = self.spec()
        spec["nodes"][1]["config"]["condition"] = "NO_SUCH_FIELD > 1"
        r = pv.preview_node(spec, "f", str(self.root))
        self.assertFalse(r["ok"])
        self.assertTrue(r["validation_errors"] and r["validation_errors"][0].startswith("[f]"), r["validation_errors"])

    def test_a_problem_in_an_unrelated_branch_does_not_block_this_one(self):
        spec = self.spec()
        spec["nodes"].append({"id": "broken", "type": "filter", "config": {"condition": "NOPE > 1"}})
        spec["nodes"].append({"id": "s2", "type": "csv_source", "config": {"path": "source_files/does_not_exist.csv"}})
        spec["edges"].append({"from": "s2.out", "to": "broken.in"})
        self.assertTrue(pv.preview_node(spec, "f", str(self.root))["ok"])
        self.assertFalse(pv.preview_node(spec, "broken", str(self.root))["ok"])

    def test_a_problem_upstream_blocks_the_node_and_names_the_culprit(self):
        spec = self.spec()
        spec["nodes"][0]["config"]["path"] = "source_files/nope.csv"
        r = pv.preview_node(spec, "f", str(self.root))
        self.assertFalse(r["ok"])
        self.assertTrue(any(m.startswith("[s]") and "File not found" in m for m in r["validation_errors"]), r["validation_errors"])

    def test_unknown_node_and_bad_documents(self):
        self.assertIn("not in the mapping", pv.preview_node(self.spec(), "ghost", str(self.root))["validation_errors"][0])
        for bad in (None, [], {"nodes": []}, {"nodes": [], "edges": None}):
            self.assertFalse(pv.preview_node(bad, "x", str(self.root))["ok"])

    def test_a_target_without_an_input(self):
        spec = simple([{"id": "t", "type": "csv_target", "config": {"path": "o.csv", "strategy": "append"}}], [])
        r = pv.preview_node(spec, "t", str(self.root))
        self.assertFalse(r["ok"])
        self.assertIn("has no input connected", r["validation_errors"][0])

    def test_a_target_with_wrong_settings_still_shows_what_reaches_it(self):
        spec = self.spec()
        spec["nodes"].append({"id": "t", "type": "csv_target", "config": {"path": "target_files/o.csv", "strategy": "truncate_load"}})   # forgot confirm_truncate
        spec["edges"].append({"from": "f.out", "to": "t.in"})
        r = pv.preview_node(spec, "t", str(self.root))
        self.assertTrue(r["ok"], r["validation_errors"])
        self.assertGreater(r["inputs"][0]["row_count"], 0)
        self.assertEqual(r["outputs"], [])
        self.assertTrue(any("confirm_truncate" in w for w in r["warnings"]), r["warnings"])

    def test_target_field_mapping_decides_the_written_columns(self):
        spec = self.spec()
        spec["nodes"].append({"id": "t", "type": "csv_target", "config": {"path": "target_files/o.csv", "strategy": "append",
                              "fields": [{"target": "KEY", "source": "CUSTOMER_ID"}, {"target": "WHO", "source": "CUSTOMER_NAME"}]}})
        spec["edges"].append({"from": "f.out", "to": "t.in"})
        r = pv.preview_node(spec, "t", str(self.root))
        self.assertEqual([c["name"] for c in r["outputs"][0]["columns"]], ["KEY", "WHO"])
        self.assertEqual(set(r["outputs"][0]["rows"][0]), {"KEY", "WHO"})
        self.assertIn("STATUS", [c["name"] for c in r["inputs"][0]["columns"]], "the input side still shows every column that arrives")
        self.assertEqual(r["notes"], ["target_not_written"])


class Sampling(Staged):
    def spec(self, source="source_files/orders.csv"):
        return simple([{"id": "s", "type": "csv_source", "config": {"path": source}},
                       {"id": "srt", "type": "sorter", "config": {"keys": [{"field": "ORDER_ID", "order": "desc"}]}}],
                      [{"from": "s.out", "to": "srt.in"}])

    def test_only_the_first_rows_of_a_source_are_read(self):
        total = pv.preview_node(self.spec(), "s", str(self.root))["outputs"][0]["row_count"]
        self.assertGreater(total, 3)
        r = pv.preview_node(self.spec(), "srt", str(self.root), sample_rows=3)
        self.assertEqual(r["inputs"][0]["row_count"], 3)
        self.assertEqual(r["sample"]["limited_sources"], ["s"])
        self.assertEqual(r["sample"]["source_rows"], 3)
        full = pv.preview_node(self.spec(), "srt", str(self.root))
        self.assertEqual(full["sample"]["limited_sources"], [], "a source that fits in the sample is not 'limited'")
        self.assertEqual(full["inputs"][0]["row_count"], total)

    def test_a_source_with_exactly_the_sample_size_is_not_limited(self):
        total = pv.preview_node(self.spec(), "s", str(self.root))["outputs"][0]["row_count"]
        self.assertEqual(pv.preview_node(self.spec(), "s", str(self.root), sample_rows=total)["sample"]["limited_sources"], [])
        self.assertEqual(pv.preview_node(self.spec(), "s", str(self.root), sample_rows=total - 1)["sample"]["limited_sources"], ["s"])

    def test_rows_shown_is_a_window_on_the_rows_found(self):
        self.write("source_files/many.csv", "id\n" + "\n".join(str(i) for i in range(1, 501)) + "\n")
        spec = self.spec("source_files/many.csv")
        spec["nodes"][1]["config"]["keys"] = [{"field": "id", "order": "desc"}]
        spec["nodes"][0]["config"]["schema"] = {"id": "integer"}
        r = pv.preview_node(spec, "srt", str(self.root), rows=10)
        out = r["outputs"][0]
        self.assertEqual((out["row_count"], out["shown"], len(out["rows"])), (500, 10, 10))
        self.assertEqual([x["id"] for x in out["rows"]], list(range(500, 490, -1)), "the sort ran over every sampled row, then the first rows are shown")
        self.assertEqual(len(pv.preview_node(spec, "srt", str(self.root), rows=10 ** 6)["outputs"][0]["rows"]), pv.MAX_ROWS)

    def test_a_node_stops_cleanly_when_an_operator_fails(self):
        spec = self.spec()
        with mock.patch.object(ALL_OPS["sorter"], "consume", side_effect=RuntimeError("disk full")):
            r = pv.preview_node(spec, "srt", str(self.root))
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], {"node": "srt", "message": "RuntimeError: disk full"})
        self.assertGreater(r["inputs"][0]["row_count"], 0, "the rows worked out before the failure are still shown")
        self.assertEqual(r["outputs"][0]["available"], False)

    def test_a_failure_upstream_is_named(self):
        spec = self.spec()
        spec["nodes"].append({"id": "f2", "type": "filter", "config": {"condition": "ORDER_ID > 0"}})
        spec["nodes"][1]["config"]["keys"] = [{"field": "ORDER_ID", "order": "asc"}]
        spec["edges"] = [{"from": "s.out", "to": "srt.in"}, {"from": "srt.out", "to": "f2.in"}]
        with mock.patch.object(ALL_OPS["sorter"], "consume", side_effect=RuntimeError("boom")):
            r = pv.preview_node(spec, "f2", str(self.root))
        self.assertEqual(r["error"]["node"], "srt")
        self.assertFalse(r["inputs"][0]["available"])

    def test_the_time_limit_stops_a_slow_preview(self):
        ticks = iter(range(0, 10 ** 6, 100))
        with mock.patch.object(pv.time, "monotonic", side_effect=lambda: next(ticks)):
            r = pv.preview_node(self.spec(), "srt", str(self.root), time_limit_s=1)
        self.assertFalse(r["ok"])
        self.assertIn("took too long", r["error"]["message"])

    def test_rows_held_between_nodes_are_bounded(self):
        with mock.patch.object(pv, "MAX_HELD_ROWS", 2):
            r = pv.preview_node(self.spec(), "srt", str(self.root))
        self.assertFalse(r["ok"])
        self.assertIn("rows leave this node", r["error"]["message"])


class MoreNodeKinds(Staged):
    def test_union_shows_every_input(self):
        spec = simple([{"id": "a", "type": "csv_source", "config": {"path": "source_files/customers.csv"}},
                       {"id": "b", "type": "csv_source", "config": {"path": "source_files/customers.csv"}},
                       {"id": "u", "type": "union", "config": {}}],
                      [{"from": "a.out", "to": "u.in"}, {"from": "b.out", "to": "u.in"}])
        r = pv.preview_node(spec, "u", str(self.root))
        self.assertTrue(r["ok"], r["validation_errors"])
        self.assertEqual([i["label"] for i in r["inputs"]], ["in 1", "in 2"])
        self.assertEqual(r["outputs"][0]["row_count"], sum(i["row_count"] for i in r["inputs"]))
        self.assertEqual(r["stats"]["rows_in"], r["outputs"][0]["row_count"])

    def test_router_groups_and_unlinked_outputs_are_all_shown(self):
        spec = load("m12_lookup_window_router")
        r = pv.preview_node(spec, "rtr_size", str(self.root))
        self.assertEqual({o["port"] for o in r["outputs"]}, {"default", "large", "refunded"})
        self.assertEqual(r["details"]["groups"], {o["port"]: o["row_count"] for o in r["outputs"]}, "the router's own statistics agree with the rows shown")
        # an output nobody is linked to is previewed too
        spec["edges"] = [e for e in spec["edges"] if not e["from"].endswith("large")]
        spec["nodes"] = [n for n in spec["nodes"] if n["id"] != "tgt_large"]
        again = pv.preview_node(spec, "rtr_size", str(self.root))
        self.assertEqual({o["port"]: o["row_count"] for o in again["outputs"]}, {o["port"]: o["row_count"] for o in r["outputs"]})

    def test_routing_modes_preview_without_a_link(self):
        """Route modes need a link to the second output when the mapping is validated; a preview of an unfinished node does not."""
        spec = load("customer_dedup_exists")
        dedup = next(n for n in spec["nodes"] if n["id"] == "dedup_latest")
        dedup["config"]["duplicate_rows"] = "route"
        spec["edges"] = [e for e in spec["edges"] if e["from"] != "dedup_latest.duplicates"]
        spec["nodes"] = [n for n in spec["nodes"] if n["id"] != "tgt_duplicates"]
        r = pv.preview_node(spec, "dedup_latest", str(self.root))
        self.assertTrue(r["ok"], r["validation_errors"])
        self.assertEqual(next(o for o in r["outputs"] if o["port"] == "duplicates")["row_count"], 2)

    def test_data_validation_invalid_output_has_its_own_columns(self):
        spec = load("customer_validation")
        node = next(n for n in spec["nodes"] if n["id"] == "dv_customers")
        node["config"]["invalid_rows"] = "route"
        r = pv.preview_node(spec, "dv_customers", str(self.root))
        invalid = next(o for o in r["outputs"] if o["port"] == "invalid")
        self.assertGreater(invalid["row_count"], 0)
        self.assertEqual(set(invalid["rows"][0]), {c["name"] for c in invalid["columns"]})

    def test_flatten_that_makes_many_rows_per_row(self):
        r = pv.preview_node(load("orders_flatten"), "flat_orders", str(self.root))
        self.assertTrue(r["ok"], r["validation_errors"])
        self.assertGreaterEqual(r["outputs"][0]["row_count"], r["inputs"][0]["row_count"] - r["rejected"]["count"])

    def test_parameters_are_available_to_expressions(self):
        spec = simple([{"id": "s", "type": "csv_source", "config": {"path": "source_files/customers.csv"}},
                       {"id": "f", "type": "filter", "config": {"condition": "STATUS = $p_status"}}],
                      [{"from": "s.out", "to": "f.in"}], parameters=[{"name": "p_status", "type": "string", "default": "ACTIVE"}])
        a = pv.preview_node(spec, "f", str(self.root))
        b = pv.preview_node(spec, "f", str(self.root), params={"p_status": "INACTIVE"})
        self.assertEqual({r["STATUS"] for r in a["outputs"][0]["rows"]}, {"ACTIVE"})
        self.assertEqual({r["STATUS"] for r in b["outputs"][0]["rows"]}, {"INACTIVE"})

    def test_legacy_database_nodes_report_their_connection_problem_instead_of_crashing(self):
        spec = simple([{"id": "p", "type": "pg_source", "config": {"connection": "nope", "object": "public.t"}},
                       {"id": "t", "type": "csv_target", "config": {"path": "o.csv", "strategy": "append"}}], [{"from": "p.out", "to": "t.in"}])
        r = pv.preview_node(spec, "p", str(self.root), connections=lambda name: (_ for _ in ()).throw(KeyError(name)))
        self.assertFalse(r["ok"])
        self.assertTrue(r["validation_errors"])


class Delimiters(Staged):
    CHARS = {"comma": ",", "pipe": "|", "tab": "\t", "semicolon": ";", "colon": ":", "caret": "^", "tilde": "~", "custom #": "#"}
    ROWS = [["id", "name", "note"], ["1", "Ann", "plain"], ["2", "Bob, Jr.", "has a comma"], ["3", "Cy|Dee", "has a pipe"],
            ["4", "Ed", "has;semi:colon^caret~tilde#hash"], ["5", "Fay", 'has "quotes" inside'], ["6", "Gus", "two\nlines"]]

    def write_rows(self, rel, delim):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, delimiter=delim, lineterminator="\n").writerows(self.ROWS)

    def spec(self, src_cfg, tgt_cfg=None):
        return simple([{"id": "s", "type": "csv_source", "config": {"path": "d.txt", "schema": {"id": "integer"}, **src_cfg}},
                       {"id": "f", "type": "filter", "config": {"condition": "id > 0"}},
                       {"id": "t", "type": "csv_target", "config": {"path": "out.txt", "strategy": "truncate_load", "confirm_truncate": True, **(tgt_cfg or {})}}],
                      [{"from": "s.out", "to": "f.in"}, {"from": "f.out", "to": "t.in"}])

    def test_every_delimiter_reads_back_the_same_values_in_the_preview(self):
        for label, ch in self.CHARS.items():
            self.write_rows("d.txt", ch)
            for node in ("s", "f", "t"):
                r = pv.preview_node(self.spec({"delimiter": ch}), node, str(self.root))
                self.assertTrue(r["ok"], (label, node, r["validation_errors"]))
                side = r["outputs"][0]
                self.assertEqual([c["name"] for c in side["columns"]], ["id", "name", "note"], (label, node))
                self.assertEqual([[str(row["id"]), row["name"], row["note"]] for row in side["rows"]], self.ROWS[1:], (label, node))

    def test_delimiter_names_and_the_default(self):
        self.write_rows("d.txt", "|")
        self.assertEqual(pv.preview_node(self.spec({"delimiter": "pipe"}), "s", str(self.root))["outputs"][0]["row_count"], 6)
        self.write_rows("d.txt", ",")
        self.assertEqual(pv.preview_node(self.spec({}), "s", str(self.root))["outputs"][0]["row_count"], 6, "no delimiter = comma, as before")

    def test_the_wrong_delimiter_is_visible_not_silent(self):
        self.write_rows("d.txt", "|")
        r = pv.preview_node(self.spec({"delimiter": ",", "schema": {}}), "s", str(self.root))
        self.assertEqual([c["name"] for c in r["outputs"][0]["columns"]], ["id|name|note"], "the whole header is one column: it is plain to see that the delimiter is wrong")

    def test_invalid_delimiter_is_reported_like_validation_does(self):
        for bad in ("ab", "a", "1", '"', "||"):
            r = pv.preview_node(self.spec({"delimiter": bad}), "s", str(self.root))
            self.assertFalse(r["ok"], bad)
            self.assertTrue(any("delimiter" in m.lower() for m in r["validation_errors"]), (bad, r["validation_errors"]))

    def test_the_target_delimiter_does_not_change_the_rows_it_would_write(self):
        self.write_rows("d.txt", "|")
        a = pv.preview_node(self.spec({"delimiter": "|"}, {"delimiter": "|"}), "t", str(self.root))
        b = pv.preview_node(self.spec({"delimiter": "|"}, {"delimiter": "\t"}), "t", str(self.root))
        self.assertEqual(a["outputs"][0]["rows"], b["outputs"][0]["rows"])
        bad = pv.preview_node(self.spec({"delimiter": "|"}, {"delimiter": "ab"}), "t", str(self.root))
        self.assertTrue(bad["ok"] and bad["inputs"][0]["row_count"] == 6 and any("delimiter" in w for w in bad["warnings"]), bad)

    def test_standard_source_uses_the_connections_delimiter(self):
        self.write_rows("in/d.txt", "|")
        before = files_under(self.root)
        conns = {"ff_In": {"type": "file", "directory": "in", "delimiter": "|"}, "ff_Out": {"type": "file", "directory": "out"}}
        spec = simple([{"id": "s", "type": "source", "config": {"connection": "ff_In", "path": "d.txt", "schema": {"id": "integer"}}},
                       {"id": "t", "type": "target", "config": {"connection": "ff_Out", "path": "o.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                      [{"from": "s.out", "to": "t.in"}])
        r = pv.preview_node(spec, "s", str(self.root), connections=lambda n: conns[n])
        self.assertTrue(r["ok"], r["validation_errors"])
        self.assertEqual([[str(x["id"]), x["name"], x["note"]] for x in r["outputs"][0]["rows"]], self.ROWS[1:])
        t = pv.preview_node(spec, "t", str(self.root), connections=lambda n: conns[n])
        self.assertEqual(t["role"], "target")
        self.assertEqual(t["inputs"][0]["row_count"], 6)
        self.assertEqual(files_under(self.root), before, "nothing written for a standard target either")

    def test_standard_nodes_with_a_missing_connection_say_what_to_do(self):
        spec = simple([{"id": "s", "type": "source", "config": {}}, {"id": "t", "type": "target", "config": {}}], [{"from": "s.out", "to": "t.in"}])
        r = pv.preview_node(spec, "s", str(self.root), connections=lambda n: {})
        self.assertFalse(r["ok"])
        self.assertTrue(any("select a connection" in m for m in r["validation_errors"]), r["validation_errors"])


class WiringStaysConsistent(unittest.TestCase):
    """The pieces that cannot run here (the web framework and PostgreSQL are not installed in the build environment) are checked as text."""

    def test_the_endpoint_needs_the_same_permission_as_a_draft_run_and_is_audited(self):
        src = (ROOT / "backend/app/routes_mappings.py").read_text()
        block = src[src.index('@router.post("/mappings/{mapping_id}/preview")'):src.index('@router.get("/functions")')]
        self.assertIn('require(ctx, "asset.write")', block)
        self.assertIn("preview_node(", block)
        self.assertIn('"mapping.preview"', block)
        self.assertNotIn("_revision(", block, "a preview uses the draft sent by the designer, not a stored revision")
        self.assertIn("MAX_SAMPLE_ROWS", src)

    def test_the_designer_asks_for_the_same_things_the_api_accepts(self):
        js = (ROOT / "frontend/js/designer.js").read_text()
        self.assertIn("/mappings/${mappingId}/preview", js)
        self.assertIn("node_id: nodeId", js)
        pjs = (ROOT / "frontend/js/preview.js").read_text()
        choices = [int(x) for x in re.search(r"SAMPLE_CHOICES = \[([^\]]*)\]", pjs).group(1).replace("_", "").split(",")]
        self.assertTrue(all(1 <= c <= pv.MAX_SAMPLE_ROWS for c in choices), choices)
        self.assertEqual(int(re.search(r"SHOWN_ROWS = (\d+)", pjs).group(1)), pv.DEFAULT_ROWS)

    def test_partial_plans_do_not_loosen_runs_or_validation(self):
        for name in CSV_SAMPLES:
            spec = load(name)
            plan = build_plan(spec, str(SAMPLES))                    # a complete mapping is accepted exactly as before
            self.assertTrue(plan.targets and plan.sources)
            self.assertTrue(plan.types, "the plan now also reports datatypes")
            cut = copy.deepcopy(spec)
            cut["nodes"] = [n for n in cut["nodes"] if not n["type"].endswith("_target")]
            cut["edges"] = [e for e in cut["edges"] if e["to"].split(".")[0] in {n["id"] for n in cut["nodes"]}]
            with self.assertRaises(SpecError, msg=name):
                build_plan(cut, str(SAMPLES))
            build_plan(cut, str(SAMPLES), partial=True)              # but a preview accepts it


if __name__ == "__main__":
    unittest.main()
