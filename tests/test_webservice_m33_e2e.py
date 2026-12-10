"""M33 part 3: ports and propagation, lineage, serialization, the shipped sample mapping end to end, Test API, the backend route, regression guards."""
import copy
import csv
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine.analysis import analyze_spec
from engine.lineage import trace_column
from engine.runner import run_spec
from engine.spec import build_plan, save_blockers
from engine.ws_test import discover, run_test
from engine.ws_http import Policy
from tests import test_webservice_m33 as W
from tests.test_webservice_m33 import cfg

setUpModule, tearDownModule = W.setUpModule, W.tearDownModule
ROOT = W.ROOT
SAMPLE = ROOT / "samples" / "m33_webservice_transformation_test.json"


def sample_spec():
    return json.loads(SAMPLE.read_text())


def workdir(test):
    root = Path(tempfile.mkdtemp())
    test.addCleanup(shutil.rmtree, root, True)
    shutil.copytree(ROOT / "samples" / "source_files", root / "source_files")
    (root / "target_files").mkdir()
    return root


def read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


class Base(unittest.TestCase):
    def setUp(self):
        W.SVC.reset()

    @property
    def svc(self):
        return W.SVC


class PortsAndSerialization(Base):
    def test_the_node_is_registered_and_has_one_input_and_one_output_port(self):
        from engine.spec import ALL_OPS
        self.assertIn("web_service", ALL_OPS)
        op_cls = ALL_OPS["web_service"]
        self.assertEqual(op_cls.shape, "unary")
        self.assertEqual(op_cls.output_ports, ("out",))

    def test_output_fields_are_the_kept_fields_plus_the_answer_fields_in_order(self):
        a = analyze_spec(sample_spec(), str(ROOT / "samples"))
        self.assertTrue(a["valid"], a["errors"])
        self.assertEqual(a["fields"]["ws_verify_post"], ["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY", "WS_RESPONSE_STATUS", "VERIFICATION_STATUS", "WS_HTTP_STATUS"])
        self.assertEqual(a["fields"]["ws_list_get"], ["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY", "LISTED_ID", "LISTED_NAME", "LISTED_TOTAL"])
        self.assertEqual(a["fields"]["expr_display_name"][-1], "CUSTOMER_DISPLAY_NAME")

    def test_datatypes_propagate(self):
        """incoming types are kept for passed-through fields; answer columns have the chosen type ("auto" is unknown); status / error fields have fixed types"""
        from engine.types import out_types
        from tests.test_webservice_m33 import make
        c = cfg("/customers/{{CUSTOMER_ID}}", columns=[{"name": "N", "path": "a", "type": "integer"}, {"name": "A", "path": "b", "type": "auto"}, {"name": "D", "path": "c", "type": "decimal"},
                                                    {"name": "OFF", "path": "d", "type": "date", "include": False}], status_field="ST", error_field="ER")
        op = make(c, fields=("CUSTOMER_ID", "AMT"))
        names = ["CUSTOMER_ID", "AMT", "N", "A", "D", "ST", "ER"]
        t = out_types(op, names, {"CUSTOMER_ID": "string", "AMT": "decimal"})
        self.assertEqual(t, {"CUSTOMER_ID": "string", "AMT": "decimal", "N": "integer", "D": "decimal", "ST": "integer", "ER": "string"})
        self.assertNotIn("A", t)
        self.assertNotIn("OFF", t)

    def test_the_spec_round_trips_through_json_and_still_builds(self):
        spec = sample_spec()
        again = json.loads(json.dumps(spec))
        self.assertEqual(again, spec)
        self.assertTrue(analyze_spec(again, str(ROOT / "samples"))["valid"])

    def test_a_downstream_node_gets_the_answer_fields_and_an_unknown_field_is_caught(self):
        spec = sample_spec()
        spec["nodes"] += [{"id": "flt", "type": "filter", "config": {"condition": "VERIFICATION_STATUS = 'VERIFIED'"}},
                          {"id": "t_flt", "type": "csv_target", "config": {"path": "target_files/m33_flt.csv", "strategy": "truncate_load", "confirm_truncate": True}}]
        spec["edges"] += [{"from": "ws_verify_post.out", "to": "flt.in"}, {"from": "flt.out", "to": "t_flt.in"}]
        a = analyze_spec(spec, str(ROOT / "samples"))
        self.assertTrue(a["valid"], a["errors"])
        self.assertIn("VERIFICATION_STATUS", a["fields"]["flt"])
        spec["nodes"][-2]["config"]["condition"] = "NOT_A_FIELD = 'x'"
        self.assertFalse(analyze_spec(spec, str(ROOT / "samples"))["valid"])

    def test_validation_messages_name_the_node(self):
        spec = sample_spec()
        spec["nodes"][1]["config"]["url"] = ""
        a = analyze_spec(spec, str(ROOT / "samples"))
        self.assertFalse(a["valid"])
        self.assertTrue(any("[ws_verify_post]" in e and "url" in e for e in a["errors"]), a["errors"])

    def test_a_node_without_an_input_link_is_reported_like_any_other_transformation(self):
        spec = sample_spec()
        spec["edges"] = [e for e in spec["edges"] if e["to"] != "ws_verify_post.in"]
        a = analyze_spec(spec, str(ROOT / "samples"))
        self.assertFalse(a["valid"])

    def test_other_transformations_still_work_in_a_chain_with_it(self):
        spec = sample_spec()
        spec["nodes"] += [{"id": "srt", "type": "sorter", "config": {"keys": [{"field": "LISTED_NAME", "order": "desc"}]}},
                          {"id": "agg", "type": "aggregator", "config": {"group_by": ["COUNTRY"], "aggregates": [{"name": "N", "function": "count", "field": "LISTED_ID"}]}},
                          {"id": "t_agg", "type": "csv_target", "config": {"path": "target_files/m33_agg.csv", "strategy": "truncate_load", "confirm_truncate": True}}]
        spec["edges"] += [{"from": "ws_list_get.out", "to": "srt.in"}, {"from": "srt.out", "to": "agg.in"}, {"from": "agg.out", "to": "t_agg.in"}]
        root = workdir(self)
        res = run_spec(spec, {"WS_BASE_URL": self.svc.url()}, str(root))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
        self.assertEqual(sorted((r["COUNTRY"], r["N"]) for r in read(root / "target_files" / "m33_agg.csv")), [("India", "1"), ("UK", "1"), ("USA", "1")])


class Lineage(Base):
    def trace(self, col):
        spec = sample_spec()
        a = analyze_spec(spec, str(ROOT / "samples"))
        return trace_column(spec, "tgt_t1_verified", col, known_fields=a["fields"], known_port_fields=a["port_fields"])

    def test_an_answer_column_depends_on_the_fields_that_build_the_request(self):
        r = self.trace("VERIFICATION_STATUS")
        self.assertEqual(r["status"], "resolved")
        ws = next(n for n in r["nodes"] if n["id"] == "ws_verify_post")
        port = next(p for p in ws["ports"] if p["dir"] == "out")
        self.assertEqual((port["kind"], port["expression"]), ("derived", "POST service answer → customer.verification_status"))
        self.assertEqual(len(port["deps"]), 4)                      # CUSTOMER_ID, CUSTOMER_NAME, COUNTRY and $WS_BASE_URL
        sources = {p["name"] for n in r["nodes"] if n["kind"] == "source" for p in n["ports"]}
        self.assertEqual(sources, {"CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"})

    def test_a_passed_through_field_stays_direct(self):
        r = self.trace("CUSTOMER_ID")
        ws = next(n for n in r["nodes"] if n["id"] == "ws_verify_post")
        self.assertEqual(next(p for p in ws["ports"] if p["dir"] == "out")["kind"], "direct")


class SampleMappingEndToEnd(Base):
    def run_sample(self, mutate=None):
        spec = sample_spec()
        if mutate:
            mutate(spec)
        root = workdir(self)
        res = run_spec(spec, {"WS_BASE_URL": self.svc.url()}, str(root))
        return res, root

    def test_source_to_target_with_the_expected_rows(self):
        res, root = self.run_sample()
        self.assertEqual((res["status"], res["balanced"], res["rejected_total"]), ("succeeded", True, 0), res)
        t1 = read(root / "target_files" / "m33_t1_customers_verified.csv")
        self.assertEqual(t1, [
            {"CUSTOMER_ID": "C1001", "CUSTOMER_NAME": "John", "COUNTRY": "India", "VERIFICATION_STATUS": "VERIFIED", "CUSTOMER_DISPLAY_NAME": "John (VERIFIED)"},
            {"CUSTOMER_ID": "C1002", "CUSTOMER_NAME": "David", "COUNTRY": "USA", "VERIFICATION_STATUS": "PENDING", "CUSTOMER_DISPLAY_NAME": "David (PENDING)"},
            {"CUSTOMER_ID": "C1003", "CUSTOMER_NAME": "Smith", "COUNTRY": "UK", "VERIFICATION_STATUS": "VERIFIED", "CUSTOMER_DISPLAY_NAME": "Smith (VERIFIED)"}])
        t2 = read(root / "target_files" / "m33_t2_customer_lookup.csv")
        self.assertEqual([(r["CUSTOMER_ID"], r["SVC_NAME"], r["SVC_VERIFICATION"]) for r in t2], [("C1001", "John", "VERIFIED"), ("C1002", "David", "PENDING"), ("C1003", "Smith", "VERIFIED")])
        t3 = read(root / "target_files" / "m33_t3_customers_by_country.csv")
        self.assertEqual([(r["CUSTOMER_ID"], r["LISTED_ID"], r["LISTED_TOTAL"]) for r in t3], [("C1001", "C1001", "1"), ("C1002", "C1002", "1"), ("C1003", "C1003", "1")])

    def test_the_real_requests_were_made_with_the_dynamic_payload(self):
        self.run_sample()
        posts = [r["json"] for r in self.svc.calls("/verify")]
        self.assertEqual(posts, [{"customer_id": "C1001", "customer_name": "John", "country": "India"}, {"customer_id": "C1002", "customer_name": "David", "country": "USA"},
                                 {"customer_id": "C1003", "customer_name": "Smith", "country": "UK"}])
        self.assertTrue(all(r["headers"]["x-api-version"] == "v1" and r["headers"]["idempotency-key"] for r in self.svc.calls("/verify")))
        self.assertEqual([r["query"]["country"] for r in self.svc.calls("/customers") if r["path"] == "/customers"], ["India", "USA", "UK"])

    def test_the_run_statistics_of_the_node(self):
        res, _ = self.run_sample()
        n = res["nodes"]["ws_verify_post"]
        self.assertEqual((n["rows_in"], n["rows_out"], n["rejected"]), (3, 3, 0))
        self.assertEqual((n["details"]["requests_sent"], n["details"]["http_2xx"], n["details"]["status_codes"]), (3, 3, "200×3"))

    def test_an_unknown_customer_is_rejected_in_the_post_branch_and_is_data_in_the_get_branch(self):
        def add(spec):
            (Path(spec.get("_root", ".")))
        root = workdir(self)
        with open(root / "source_files" / "m33_customers.csv", "a") as fh:
            fh.write("C9999,Nobody,Nowhere\n")
        res = run_spec(sample_spec(), {"WS_BASE_URL": self.svc.url()}, str(root))
        self.assertEqual(res["status"], "succeeded_with_warnings")
        rej = read(root / "target_files" / "m33_rejects.csv")
        self.assertEqual([(r["node"], r["code"]) for r in rej], [("ws_verify_post", "WS_HTTP_404")])
        t2 = read(root / "target_files" / "m33_t2_customer_lookup.csv")
        self.assertEqual(t2[-1]["SVC_VERIFICATION"], "UNKNOWN")                       # accept_status [404] + default
        t3 = read(root / "target_files" / "m33_t3_customers_by_country.csv")
        self.assertEqual(t3[-1]["LISTED_ID"], "")                                    # no record: the row is kept
        self.assertTrue(res["balanced"])

    def test_the_service_being_down_rejects_rows_with_retries_then_the_run_ends_with_warnings(self):
        root = workdir(self)
        res = run_spec(sample_spec(), {"WS_BASE_URL": "http://127.0.0.1:9"}, str(root))
        n = res["nodes"]["ws_verify_post"]
        self.assertEqual((n["rows_out"], n["rejected"]), (0, 3))
        self.assertEqual(n["details"]["network_errors"], 9)                          # 3 rows x (1 try + 2 retries)
        self.assertEqual(n["details"]["retries"], 6)
        rej = read(root / "target_files" / "m33_rejects.csv")
        self.assertTrue(all(r["code"] == "WS_CONNECTION" for r in rej))

    def test_error_policy_fail_stops_the_whole_run(self):
        def m(spec):
            spec["settings"]["error_policy"] = "fail"
        root = workdir(self)
        with open(root / "source_files" / "m33_customers.csv", "a") as fh:
            fh.write("C9999,Nobody,Nowhere\n")
        spec = sample_spec(); m(spec)
        res = run_spec(spec, {"WS_BASE_URL": self.svc.url()}, str(root))
        self.assertEqual(res["status"], "failed")

    def test_the_command_line_runs_it(self):
        import subprocess, sys
        root = workdir(self)
        env = dict(os.environ, DFX_WS_ALLOWED_HOSTS="127.0.0.1")
        out = subprocess.run([sys.executable, "-m", "engine.cli", "run", str(SAMPLE), "--data-root", str(root), "--param", f"WS_BASE_URL={self.svc.url()}"],
                             cwd=ROOT, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((root / "target_files" / "m33_t1_customers_verified.csv").exists())

    def test_the_in_app_template_is_the_same_mapping(self):
        text = (ROOT / "frontend" / "js" / "templates.js").read_text()
        start = text.index("web_service_sample:")
        body = text[text.index("spec: ", start) + 6:]
        end = body.index("\n} },")
        self.assertEqual(json.loads(body[:end + 2]), sample_spec())


class TestApiEngine(Base):
    P = Policy(allow_private=True)

    def test_get_shows_status_response_request_and_discovered_fields(self):
        r = run_test({"method": "GET", "url": self.svc.url("/customers/{{CUSTOMER_ID}}")}, {"CUSTOMER_ID": "C1001"}, policy=self.P)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["response"]["status"], 200)
        self.assertTrue(r["response"]["json"])
        self.assertIn("verification_status", r["response"]["text"])
        self.assertEqual(r["request"]["url"], self.svc.url("/customers/C1001"))
        paths = {f["path"]: f for f in r["discovery"]["fields"]}
        self.assertEqual(paths["customer.verification_status"]["sample"], "VERIFIED")
        self.assertEqual(paths["status"]["type"], "string")
        self.assertEqual(r["discovery"]["suggested_records"], "")
        self.assertEqual(len(self.svc.calls("/customers")), 1)

    def test_arrays_are_discovered_with_relative_paths(self):
        r = run_test({"method": "GET", "url": self.svc.url("/customers")}, {}, policy=self.P)
        d = r["discovery"]
        self.assertEqual(d["suggested_records"], "data.items")
        f = next(x for x in d["fields"] if x["path"] == "data.items.customer_id")
        self.assertEqual((f["array"], f["relative"]), ("data.items", "customer_id"))
        self.assertIsNone(next(x for x in d["fields"] if x["path"] == "total")["array"])

    def test_error_statuses_are_reported_not_raised(self):
        for status in (400, 401, 404, 429, 500):
            r = run_test({"method": "GET", "url": self.svc.url(f"/status/{status}")}, {}, policy=self.P)
            self.assertFalse(r["ok"])
            self.assertEqual((r["response"]["status"], r["error"]["code"]), (status, f"WS_HTTP_{status}"))
        r = run_test({"method": "GET", "url": self.svc.url("/html")}, {}, policy=self.P)
        self.assertTrue(r["ok"])
        self.assertFalse(r["response"]["json"])
        self.assertIsNone(r["discovery"])

    def test_the_test_never_retries(self):
        run_test({"method": "GET", "url": self.svc.url("/status/503"), "retry": {"max_retries": 5, "delay_seconds": 0}}, {}, policy=self.P)
        self.assertEqual(len(self.svc.calls("/status/503")), 1)

    def test_a_request_that_may_change_data_needs_confirmation_and_sends_nothing_without_it(self):
        c = {"method": "POST", "url": self.svc.url("/verify"), "body": {"format": "json", "fields": [{"path": "customer_id", "kind": "field", "field": "CUSTOMER_ID"}]}}
        r = run_test(c, {"CUSTOMER_ID": "C1001"}, policy=self.P)
        self.assertTrue(r["needs_confirmation"])
        self.assertEqual(self.svc.requests, [])
        r = run_test(c, {"CUSTOMER_ID": "C1001"}, confirm_unsafe=True, policy=self.P)
        self.assertTrue(r["ok"])
        self.assertEqual(self.svc.calls("/verify")[0]["json"], {"customer_id": "C1001"})
        self.assertEqual(json.loads(r["request"]["body"]), {"customer_id": "C1001"})

    def test_typed_test_values(self):
        c = {"method": "POST", "url": self.svc.url("/echo"), "body": {"format": "json", "fields": [{"path": "n", "kind": "field", "field": "N"}]}}
        run_test(c, {"N": "42"}, field_types={"N": "integer"}, confirm_unsafe=True, policy=self.P)
        self.assertEqual(self.svc.calls("/echo")[0]["json"], {"n": 42})
        r = run_test(c, {"N": "abc"}, field_types={"N": "integer"}, confirm_unsafe=True, policy=self.P)
        self.assertTrue(r["validation_errors"])

    def test_configuration_problems_come_back_as_messages_and_nothing_is_sent(self):
        r = run_test({"method": "GET", "url": ""}, {}, policy=self.P)
        self.assertTrue(r["validation_errors"])
        r = run_test({"method": "GET", "url": self.svc.url("/customers/{{NOPE}}")}, {"CUSTOMER_ID": "1"}, policy=self.P)
        self.assertIn("NOPE", " ".join(r["validation_errors"]))
        r = run_test({"method": "TRACE", "url": self.svc.url("/")}, {}, policy=self.P)
        self.assertTrue(r["validation_errors"])
        self.assertEqual(self.svc.requests, [])

    def test_the_address_policy_applies_to_the_test(self):
        r = run_test({"method": "GET", "url": "http://169.254.169.254/latest/meta-data/"}, {})
        self.assertEqual(r["error"]["code"], "WS_BLOCKED")
        r = run_test({"method": "GET", "url": self.svc.url("/customers/C1001")}, {}, policy=Policy())
        self.assertEqual(r["error"]["code"], "WS_BLOCKED")
        self.assertEqual(self.svc.requests, [])

    def test_secrets_are_used_but_never_returned(self):
        c = {"method": "GET", "url": self.svc.url("/secure/bearer"), "auth": {"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"}}
        r = run_test(c, {}, policy=self.P)
        self.assertTrue(r["ok"])
        blob = json.dumps(r)
        self.assertNotIn("mock-token-123", blob)
        self.assertEqual(r["request"]["headers"]["Authorization"], "••••")
        c = {"method": "GET", "url": self.svc.url("/secure/apikey-query"), "auth": {"type": "api_key", "key_name": "api_key", "key_in": "query", "key_value": "env:DFX_SECRET_WS_KEY"}}
        r = run_test(c, {}, policy=self.P)
        self.assertTrue(r["ok"])
        self.assertNotIn("mock-key-456", json.dumps(r))

    def test_an_answer_that_echoes_a_secret_is_scrubbed(self):
        c = {"method": "GET", "url": self.svc.url("/echo"), "auth": {"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"}}
        r = run_test(c, {}, policy=self.P)
        self.assertNotIn("mock-token-123", r["response"]["text"])

    def test_timeout_and_connection_failures_are_described(self):
        r = run_test({"method": "GET", "url": self.svc.url("/slow?delay=3"), "timeout_seconds": 1}, {}, policy=self.P)
        self.assertEqual(r["error"]["code"], "WS_TIMEOUT")
        r = run_test({"method": "GET", "url": "http://127.0.0.1:9/x"}, {}, policy=self.P)
        self.assertEqual(r["error"]["code"], "WS_CONNECTION")

    def test_the_response_columns_are_not_needed_to_test(self):
        r = run_test({"method": "GET", "url": self.svc.url("/customers/C1001"), "response": {"columns": []}}, {}, policy=self.P)
        self.assertTrue(r["ok"])

    def test_discover_handles_scalars_arrays_and_nested_arrays(self):
        self.assertEqual(discover(5)["fields"], [])
        d = discover([{"a": 1, "tags": ["x"], "o": {"b": None}}, {"a": 2}])
        self.assertTrue(d["root_is_array"])
        self.assertEqual(d["suggested_records"], "$")
        names = {f["path"] for f in d["fields"]}
        self.assertIn("$.a", names)
        self.assertTrue(any(f["kind"] == "array" for f in d["fields"]))


class BackendRoute(Base):
    def setUp(self):
        super().setUp()
        try:
            from fastapi.testclient import TestClient
            from backend.app import routes_mappings as rm
            from backend.app.main import app
            from backend.app.deps import current_ctx
        except Exception as exc:
            self.skipTest(f"the backend packages are not installed ({exc.__class__.__name__})")
        self.rm, self.app, self.current_ctx = rm, app, current_ctx
        self.client = TestClient(app)
        self.audits = []

    def _ctx(self, perms):
        class Ctx:
            org_id, user_id, permissions = "o1", "u1", set(perms)
        return Ctx()

    def _call(self, body, perms=("asset.write",)):
        ctx = self._ctx(perms)
        self.app.dependency_overrides[self.current_ctx] = lambda: ctx
        class Tx:
            def __enter__(s): return object()
            def __exit__(s, *a): return False
        with mock.patch.object(self.rm, "tenant_tx", lambda c: Tx()), mock.patch.object(self.rm, "audit", lambda *a, **k: self.audits.append(a)), \
             mock.patch.object(self.rm, "require", lambda c, p: (_ for _ in ()).throw(self.rm.HTTPException(403, "no")) if p not in c.permissions else None), \
             mock.patch("engine.ws_http.Policy.from_env", return_value=Policy(allow_private=True)):
            r = self.client.post("/api/v1/transformations/web_service/test", json=body)
        self.app.dependency_overrides.clear()
        return r

    def test_the_route_returns_the_test_and_audits_method_and_host_only(self):
        r = self._call({"config": {"method": "GET", "url": self.svc.url("/customers/{{CUSTOMER_ID}}")}, "sample": {"CUSTOMER_ID": "C1001"}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        detail = self.audits[0][-1]
        self.assertEqual((self.audits[0][3], detail["method"], detail["host"], detail["status"]), ("webservice.test", "GET", "127.0.0.1", 200))
        self.assertNotIn("C1001", json.dumps(detail))

    def test_a_viewer_without_write_permission_is_refused(self):
        r = self._call({"config": {"method": "GET", "url": self.svc.url("/x")}}, perms=())
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.svc.requests, [])

    def test_post_needs_confirm_unsafe_over_the_api_too(self):
        body = {"config": {"method": "POST", "url": self.svc.url("/verify"), "body": {"format": "json", "fields": [{"path": "customer_id", "kind": "constant", "value": "C1001"}]}}}
        self.assertTrue(self._call(body).json()["needs_confirmation"])
        self.assertEqual(self.svc.requests, [])
        body["confirm_unsafe"] = True
        self.assertTrue(self._call(body).json()["ok"])

    def test_a_malformed_body_is_a_422(self):
        self.assertEqual(self._call({"config": "nope"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
