"""M33 part 2: HTTP errors, retries, the address policy, concurrency and rate limits, Data Preview, ports, lineage, end to end, Test API, backend route."""
import csv
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from engine.analysis import analyze_spec
from engine.ops import SpecError
from engine.ops_webservice import WebServiceFailure, WebServiceOp
from engine.preview import preview_node
from engine.runner import run_spec
from engine.spec import build_plan
from engine.ws_http import HttpClient, Policy, RetryPolicy, WsHttpError, execute, resolve, retry_after_seconds, _is_stale
from engine.ws_test import discover, run_test
from tests import test_webservice_m33 as W
from tests.test_webservice_m33 import POLICY, cfg, make, rows, run_one

setUpModule, tearDownModule = W.setUpModule, W.tearDownModule
ROOT = W.ROOT


class Base(unittest.TestCase):
    def setUp(self):
        W.SVC.reset()

    @property
    def svc(self):
        return W.SVC


# ================================================================================================================ HTTP status handling
class HttpStatuses(Base):
    def test_each_status_is_a_reject_with_its_own_code_category_and_message(self):
        cases = {400: ("WS_HTTP_400", "client_error"), 401: ("WS_AUTH", "authentication"), 403: ("WS_AUTH", "authorization"), 404: ("WS_HTTP_404", "not_found"),
                 408: ("WS_HTTP_408", "timeout"), 429: ("WS_HTTP_429", "rate_limited"), 500: ("WS_HTTP_500", "server_error"), 502: ("WS_HTTP_502", "server_error"),
                 503: ("WS_HTTP_503", "server_error"), 504: ("WS_HTTP_504", "server_error")}
        for status, (code, cat) in cases.items():
            with self.subTest(status):
                _, b = run_one(cfg(f"/status/{status}"), rows("C1001"))
                self.assertEqual(b.rows, [])
                row, got, msg, extra = b.rejected[0]
                self.assertEqual((got, extra["category"], extra["operation"]), (code, cat, "GET"))
                self.assertIn(f"HTTP {status}", msg)
                self.assertIn("/status/", msg)

    def test_the_error_message_carries_a_short_snippet_of_the_answer(self):
        _, b = run_one(cfg("/customers/C9999"), rows("C9999"))
        self.assertIn("customer C9999 not found", b.rejected[0][2])

    def test_success_codes_200_201_204(self):
        for s in (200, 201, 204):
            _, b = run_one(cfg(f"/status/{s}"), rows("C1001"))
            self.assertEqual((len(b.rows), b.rejected), (1, []), s)

    def test_post_400_when_the_payload_is_wrong_and_404_for_an_unknown_customer(self):
        c = cfg("/verify", "POST", columns=[{"name": "S", "path": "customer.verification_status"}],
                body={"format": "json", "fields": [{"path": "customer_id", "kind": "field", "field": "CUSTOMER_ID", "skip_null": True}]})
        _, b = run_one(c, [{"CUSTOMER_ID": None, "CUSTOMER_NAME": "x", "COUNTRY": "y"}])
        self.assertEqual(b.rejected[0][1], "WS_HTTP_400")
        _, b = run_one(c, rows("C7777"))
        self.assertEqual(b.rejected[0][1], "WS_HTTP_404")

    def test_invalid_endpoint_refused_connection_and_unresolvable_name(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        _, b = run_one(cfg(f"http://127.0.0.1:{port}/x"), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_CONNECTION")
        _, b = run_one(cfg("http://no-such-host.invalid/x"), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_CONNECTION")
        for bad in ("ftp://x/y", "api.example.com/x", "file:///etc/passwd"):
            with self.assertRaises(SpecError):
                make(cfg(bad))

    def test_timeout_is_reported_as_ws_timeout_and_the_connection_is_dropped(self):
        op, b = run_one(cfg("/slow?delay=2", timeout_seconds=1), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_TIMEOUT")
        self.assertIn("1 seconds", b.rejected[0][2])
        _, b = run_one(cfg("/customers/C1001"), rows("C1001"))
        self.assertEqual(len(b.rows), 1)

    def test_redirects_are_not_followed_by_default_and_followed_only_for_get_on_request(self):
        _, b = run_one(cfg("/redirect"), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_REDIRECT")
        _, b = run_one(cfg("/redirect", follow_redirects=True), rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], "John")
        with self.assertRaises(SpecError):
            make(cfg("/redirect", "POST", follow_redirects=True, body={"format": "none"}))

    def test_on_error_fail_stops_the_run_and_rolls_the_target_back(self):
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "source_files").mkdir(); (tmp / "source_files" / "c.csv").write_text("CUSTOMER_ID\nC1001\nC9999\nC1002\n")
        spec = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/c.csv"}},
                {"id": "w", "type": "web_service", "config": cfg(on_error="fail")},
                {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "w.in"}, {"from": "w.out", "to": "t.in"}]}
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "failed")
        self.assertIn("WS_HTTP_404", res["error"])
        self.assertEqual(res["targets"]["t"]["status"], "rolled_back")
        self.assertFalse((tmp / "out.csv").exists())

    def test_reject_mode_follows_the_runs_error_policy(self):
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "source_files").mkdir(); (tmp / "source_files" / "c.csv").write_text("CUSTOMER_ID\nC1001\nC9999\n")
        def spec(policy):
            return {"spec_version": "1.0", "settings": {"error_policy": policy, "rejects_path": "rej.csv"}, "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/c.csv"}},
                {"id": "w", "type": "web_service", "config": cfg()}, {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "w.in"}, {"from": "w.out", "to": "t.in"}]}
        res = run_spec(spec("reject"), None, str(tmp))
        self.assertEqual((res["status"], res["rejected_total"], res["balanced"]), ("succeeded_with_warnings", 1, True))
        with open(tmp / "rej.csv", newline="") as fh:
            rec = list(csv.DictReader(fh))
        self.assertEqual((rec[0]["node"], rec[0]["code"]), ("w", "WS_HTTP_404"))
        self.assertIn("C9999", rec[0]["row_json"])
        self.assertEqual(run_spec(spec("fail"), None, str(tmp))["status"], "failed")

    def test_statistics_balance_and_count_what_happened(self):
        op, b = run_one(cfg(), rows("C1001", "C9999", "C1002"))
        d = op.d
        self.assertEqual((d["requests_sent"], d["http_2xx"], d["http_4xx"], d["rows_ok"]), (3, 2, 1, 2))
        self.assertEqual(d["status_codes"], "200×2, 404×1")
        self.assertGreater(d["bytes_received"], 0)
        self.assertTrue(op.balanced({"rows_in": 3, "rows_out": 2, "rejected": 1, "filtered": 0}))
        self.assertIn("avg_ms", d)


# ================================================================================================================ retries
class Retries(Base):
    def test_a_flaky_get_succeeds_after_retries_and_waits_with_exponential_backoff(self):
        c = cfg("/flaky/a1?fail=2", columns=[{"name": "A", "path": "attempt", "type": "integer"}], retry={"max_retries": 3, "delay_seconds": 1, "respect_retry_after": False})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(b.rows[0]["A"], 3)
        self.assertEqual(op.slept, [1.0, 2.0])
        self.assertEqual((op.d["requests_sent"], op.d["retries"]), (3, 2))

    def test_fixed_backoff_and_the_wait_ceiling(self):
        c = cfg("/flaky/a2?fail=3", columns=[{"name": "A", "path": "attempt"}], retry={"max_retries": 3, "delay_seconds": 5, "backoff": "fixed", "respect_retry_after": False})
        op, _ = run_one(c, rows("C1001"))
        self.assertEqual(op.slept, [5.0, 5.0, 5.0])
        c = cfg("/flaky/a3?fail=3", columns=[{"name": "A", "path": "attempt"}], retry={"max_retries": 3, "delay_seconds": 10, "max_delay_seconds": 15, "respect_retry_after": False})
        op, _ = run_one(c, rows("C1001"))
        self.assertEqual(op.slept, [10.0, 15.0, 15.0])

    def test_retries_are_bounded_and_the_message_says_how_many_attempts(self):
        op, b = run_one(cfg("/status/503", retry={"max_retries": 2, "delay_seconds": 0, "respect_retry_after": False}), rows("C1001"))
        self.assertEqual(len(self.svc.calls("/status/503")), 3)
        self.assertIn("after 3 attempts", b.rejected[0][2])
        self.assertEqual(b.rejected[0][1], "WS_HTTP_503")

    def test_a_non_retryable_status_is_not_retried(self):
        run_one(cfg("/status/400", retry={"max_retries": 5, "delay_seconds": 0}), rows("C1001"))
        run_one(cfg("/status/404", retry={"max_retries": 5, "delay_seconds": 0}), rows("C1001"))
        self.assertEqual(len(self.svc.calls("/status")), 2)

    def test_a_configurable_status_list(self):
        c = cfg("/flaky/a4?fail=1&code=409", columns=[{"name": "A", "path": "attempt"}], retry={"max_retries": 1, "delay_seconds": 0, "statuses": [409]})
        _, b = run_one(c, rows("C1001"))
        self.assertEqual(len(b.rows), 1)

    def test_429_with_retry_after_is_respected(self):
        c = cfg("/ratelimit?after=1&retry_after=3", columns=[{"name": "C", "path": "calls", "type": "integer"}], retry={"max_retries": 2, "delay_seconds": 0.5})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(b.rows[0]["C"], 2)
        self.assertEqual(op.slept, [3.0])                     # the larger of the backoff (0.5) and the service's Retry-After (3)

    def test_retry_after_longer_than_the_ceiling_is_not_waited_for(self):
        c = cfg("/ratelimit?after=5&retry_after=600", retry={"max_retries": 3, "delay_seconds": 1, "max_delay_seconds": 30})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(op.slept, [])
        self.assertIn("longer than the allowed", b.rejected[0][2])
        self.assertEqual(len(self.svc.calls("/ratelimit")), 1)

    def test_retry_after_parsing(self):
        self.assertEqual(retry_after_seconds("7"), 7)
        self.assertIsNone(retry_after_seconds(""))
        self.assertIsNone(retry_after_seconds("garbage"))
        self.assertEqual(retry_after_seconds("Wed, 21 Oct 2015 07:28:00 GMT"), 0)
        from datetime import datetime, timezone
        self.assertEqual(retry_after_seconds("Wed, 21 Oct 2015 07:28:10 GMT", datetime(2015, 10, 21, 7, 28, 0, tzinfo=timezone.utc)), 10)

    # ---- retry safety
    def test_a_post_is_not_retried_by_default_even_when_retries_are_configured(self):
        c = cfg("/flaky/p1?fail=2", "POST", columns=[{"name": "A", "path": "attempt"}], retry={"max_retries": 3, "delay_seconds": 0, "respect_retry_after": False},
                body={"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(len(self.svc.calls("/flaky")), 1)
        self.assertEqual(b.rejected[0][1], "WS_HTTP_503")
        self.assertIn("not repeated", b.rejected[0][2])
        self.assertTrue(any("non-idempotent" in w or "may already have been processed" in w for w in op.warnings))

    def test_a_post_is_retried_when_explicitly_allowed(self):
        c = cfg("/flaky/p2?fail=2", "POST", columns=[{"name": "A", "path": "attempt", "type": "integer"}], retry={"max_retries": 3, "delay_seconds": 0, "allow_non_idempotent": True},
                body={"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]})
        _, b = run_one(c, rows("C1001"))
        self.assertEqual(b.rows[0]["A"], 3)

    def test_an_idempotency_key_makes_a_post_retryable_and_is_the_same_on_every_attempt(self):
        c = cfg("/flaky/p3?fail=2", "POST", columns=[{"name": "A", "path": "attempt", "type": "integer"}], retry={"max_retries": 3, "delay_seconds": 0, "idempotency_key": "Idempotency-Key"},
                body={"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]})
        _, b = run_one(c, rows("C1001", "C1002"))
        keys = [r["headers"]["idempotency-key"] for r in self.svc.calls("/flaky")]
        self.assertEqual(len(keys), 4)                       # the first row needed three attempts, the second answered at once
        self.assertEqual(len(set(keys[:3])), 1, "the same key on every attempt of one row")
        self.assertNotEqual(keys[0], keys[3], "a different key for the next row")
        self.assertEqual(b.rows[0]["A"], 3)

    def test_a_post_whose_connection_never_opened_is_safe_to_retry(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        c = cfg(f"http://127.0.0.1:{port}/x", "POST", retry={"max_retries": 2, "delay_seconds": 0.1}, body={"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(op.slept, [0.1, 0.2])                 # refused connection: nothing was sent, so a POST may be repeated
        self.assertEqual(b.rejected[0][1], "WS_CONNECTION")

    def test_put_and_delete_are_idempotent_and_retried(self):
        for m in ("PUT", "DELETE"):
            self.svc.reset()
            c = cfg(f"/flaky/{m}1?fail=1", m, columns=[{"name": "A", "path": "attempt"}], retry={"max_retries": 2, "delay_seconds": 0})
            if m == "PUT":
                c["body"] = {"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]}
            _, b = run_one(c, rows("C1001"))
            self.assertEqual(len(b.rows), 1, m)

    def test_network_retry_can_be_switched_off(self):
        c = cfg("/slow?delay=2", timeout_seconds=1, retry={"max_retries": 2, "delay_seconds": 0, "on_network": False})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(len(self.svc.calls("/slow")), 1)

    def test_a_timeout_on_a_get_is_retried(self):
        c = cfg("/slow?delay=2", timeout_seconds=1, retry={"max_retries": 1, "delay_seconds": 0})
        op, b = run_one(c, rows("C1001"))
        self.assertEqual(len(self.svc.calls("/slow")), 2)
        self.assertEqual(b.rejected[0][1], "WS_TIMEOUT")

    def test_retry_validation(self):
        for r in ({"max_retries": 11}, {"max_retries": -1}, {"max_retries": 1.5}, {"delay_seconds": -1}, {"backoff": "random"}, {"statuses": ["x"]}, {"idempotency_key": "bad key!"}):
            with self.subTest(r):
                with self.assertRaises(SpecError):
                    make(cfg(retry=r))

    def test_retry_policy_unit(self):
        p = RetryPolicy(max_retries=3, delay=2, backoff="exponential", max_delay=7)
        self.assertEqual([p.wait_for(i) for i in (1, 2, 3)], [2, 4, 7])
        self.assertTrue(p.may_repeat("GET", True))
        self.assertFalse(p.may_repeat("POST", True))
        self.assertTrue(p.may_repeat("POST", False))
        self.assertTrue(RetryPolicy(allow_non_idempotent=True).may_repeat("PATCH", True))


# ================================================================================================================ address policy
class AddressPolicy(Base):
    def test_cloud_metadata_and_link_local_are_always_refused(self):
        for host in ("169.254.169.254", "169.254.1.1", "[fe80::1]", "0.0.0.0", "224.0.0.1"):
            with self.subTest(host):
                for pol in (Policy(), Policy(allow_private=True), Policy(allowed_hosts=("169.254.169.254", "169.254.0.0/16"))):
                    c = HttpClient(pol)
                    with self.assertRaises(WsHttpError) as e:
                        c.request("GET", f"http://{host}/latest/meta-data", timeout=2)
                    self.assertEqual(e.exception.code, "WS_BLOCKED")
                    self.assertFalse(e.exception.sent)

    def test_loopback_and_private_are_refused_by_default_and_allowed_by_policy(self):
        for host in ("127.0.0.1", "10.1.2.3", "172.16.5.5", "192.168.1.1", "100.64.0.1", "[::1]"):
            with self.subTest(host):
                with self.assertRaises(WsHttpError) as e:
                    HttpClient(Policy()).request("GET", f"http://{host}:9/x", timeout=1)
                self.assertEqual(e.exception.code, "WS_BLOCKED")
        r = HttpClient(Policy(allowed_hosts=("127.0.0.1",))).request("GET", self.svc.url("/customers/C1001"), timeout=3)
        self.assertEqual(r.status, 200)
        r = HttpClient(Policy(allowed_hosts=("127.0.0.0/8",))).request("GET", self.svc.url("/customers/C1001"), timeout=3)
        self.assertEqual(r.status, 200)
        with self.assertRaises(WsHttpError):
            HttpClient(Policy(allowed_hosts=("10.0.0.0/8",))).request("GET", self.svc.url("/customers/C1001"), timeout=3)

    def test_policy_reads_the_environment(self):
        p = Policy.from_env({"DFX_WS_ALLOW_PRIVATE": "1", "DFX_WS_ALLOWED_HOSTS": "A.example, 10.0.0.0/8"})
        self.assertTrue(p.allow_private)
        self.assertEqual(p.allowed_hosts, ("a.example", "10.0.0.0/8"))
        self.assertFalse(Policy.from_env({}).allow_private)

    def test_every_dns_answer_is_checked_and_the_connection_goes_to_the_checked_address(self):
        import unittest.mock as um
        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        mixed = public + [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]
        with um.patch("socket.getaddrinfo", return_value=public):
            self.assertEqual(resolve("example.test", 80, Policy()), [(socket.AF_INET, "93.184.216.34")])
        with um.patch("socket.getaddrinfo", return_value=mixed):
            with self.assertRaises(WsHttpError):
                resolve("example.test", 80, Policy())            # one bad answer among good ones is enough to refuse
        # the connection is made to the resolved, checked address: a name that resolves to loopback reaches the mock although the URL says "localhost.test"
        with um.patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", self.svc.port))]):
            r = HttpClient(Policy(allowed_hosts=("localhost.test",))).request("GET", f"http://localhost.test:{self.svc.port}/customers/C1001", timeout=3)
        self.assertEqual(r.status, 200)
        self.assertEqual(self.svc.calls("/customers")[0]["headers"]["host"], f"localhost.test:{self.svc.port}")

    def test_credentials_follow_a_redirect_on_the_same_host_but_not_to_another_host(self):
        c = HttpClient(Policy(allowed_hosts=("127.0.0.1", "localhost")))
        r = c.request("GET", self.svc.url("/redirect"), {"Authorization": "Bearer t0k3n", "X-Api-Key": "k"}, follow_redirects=True, timeout=3)
        self.assertEqual(r.status, 200)
        same = self.svc.calls("/customers/C1001")[-1]["headers"]
        self.assertEqual((same.get("authorization"), same.get("x-api-key")), ("Bearer t0k3n", "k"))
        self.svc.reset()
        r = c.request("GET", self.svc.url("/redirect-other-host"), {"Authorization": "Bearer t0k3n", "X-Api-Key": "k", "Accept": "application/json"}, follow_redirects=True, timeout=3)
        self.assertEqual(r.status, 200)
        other = self.svc.calls("/customers/C1001")[-1]["headers"]
        self.assertNotIn("authorization", other)
        self.assertNotIn("x-api-key", other)
        self.assertEqual(other.get("accept"), "application/json")

    def test_a_redirect_to_a_refused_address_is_refused(self):
        c = HttpClient(Policy(allowed_hosts=("127.0.0.1",)))
        with self.assertRaises(WsHttpError) as e:                      # every hop is checked again: the second address is the metadata service
            c.request("GET", self.svc.url("/redirect-metadata"), follow_redirects=True, timeout=3)
        self.assertEqual(e.exception.code, "WS_BLOCKED")

    def test_the_policy_applies_inside_a_run_and_the_message_says_what_to_do(self):
        op = WebServiceOp("ws", cfg(), {"params": {}, "limit_rows": 10, "ws_policy": Policy()})
        op.out_fields(["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"])
        b = op.process(rows("C1001")); op.cleanup()
        self.assertEqual(b.rejected[0][1], "WS_BLOCKED")
        self.assertIn("DFX_WS_ALLOWED_HOSTS", b.rejected[0][2])

    def test_stale_connections_are_detected_before_use(self):
        a, b = socket.socketpair()
        class C: sock = a
        self.assertFalse(_is_stale(C()))
        b.close()
        self.assertTrue(_is_stale(C()))
        a.close()


# ================================================================================================================ TLS (a real HTTPS server, a throw-away certificate)
class Tls(unittest.TestCase):
    """The pinned HTTPS connection connects to the checked address but must verify the certificate against the NAME in the URL."""

    @classmethod
    def setUpClass(cls):
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.x509.oid import NameOID
            import datetime, ipaddress as ipa
        except ImportError:
            raise unittest.SkipTest("the cryptography package is not installed")
        import ssl
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False).sign(key, hashes.SHA256()))
        cls.dir = tempfile.mkdtemp()
        cls.cert_file = os.path.join(cls.dir, "cert.pem")
        key_file = os.path.join(cls.dir, "key.pem")
        open(cls.cert_file, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
        open(key_file, "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def do_GET(self):
                body = b'{"secure": true, "host": "%s"}' % (self.headers.get("Host") or "").encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); sctx.load_cert_chain(cls.cert_file, key_file)
        cls.httpd.socket = sctx.wrap_socket(cls.httpd.socket, server_side=True)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.ssl = ssl

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close(); shutil.rmtree(cls.dir, True)

    def client(self, trust=True):
        c = HttpClient(Policy(allowed_hosts=("127.0.0.1",)))
        if trust:
            c._ctx = self.ssl.create_default_context(cafile=self.cert_file)
        return c

    def test_a_trusted_certificate_for_the_name_in_the_url_works_and_the_host_header_is_the_name(self):
        r = self.client().request("GET", f"https://localhost:{self.port}/x", timeout=5)
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(r.body)["host"], f"localhost:{self.port}")

    def test_an_untrusted_certificate_is_refused(self):
        with self.assertRaises(WsHttpError) as e:
            self.client(trust=False).request("GET", f"https://localhost:{self.port}/x", timeout=5)
        self.assertEqual(e.exception.code, "WS_CONNECTION")
        self.assertIn("TLS", e.exception.message)
        self.assertFalse(e.exception.sent)

    def test_a_certificate_for_another_name_is_refused_even_though_the_address_is_the_same(self):
        with self.assertRaises(WsHttpError) as e:                   # the certificate says "localhost"; the URL says 127.0.0.1
            self.client().request("GET", f"https://127.0.0.1:{self.port}/x", timeout=5)
        self.assertIn("TLS", e.exception.message)

    def test_https_through_a_run_and_connections_are_reused(self):
        op = WebServiceOp("ws", cfg(f"https://localhost:{self.port}/x", columns=[{"name": "S", "path": "secure", "type": "boolean"}]), {"params": {}, "limit_rows": 10,
                          "ws_policy": Policy(allowed_hosts=("127.0.0.1",)), "ws_client": self.client()})
        op.out_fields(["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"])
        b = op.process(rows("C1001", "C1002", "C1003")); op.cleanup()
        self.assertEqual([r["S"] for r in b.rows], [True, True, True])
        self.assertEqual(op.client.connections_opened, 1)
        self.assertEqual(op.client.connections_reused, 2)

    def test_there_is_no_way_to_switch_certificate_checking_off(self):
        import inspect, engine.ws_http as m, engine.ops_webservice as o
        for module in (m, o):
            src = inspect.getsource(module)
            for bad in ("CERT_NONE", "check_hostname = False", "_create_unverified_context", "verify_tls", "insecure"):
                self.assertNotIn(bad, src, f"{module.__name__} must not contain {bad}")


# ================================================================================================================ pooling, concurrency, rate
class Throughput(Base):
    def test_connections_are_reused_and_closed_at_the_end(self):
        op, b = run_one(cfg(), rows("C1001", "C1002", "C1003", "C1001", "C1002"))
        self.assertEqual(len(b.rows), 5)
        self.assertEqual((op.d["connections_opened"], op.d["connections_reused"]), (1, 4))
        self.assertIsNone(op.client)

    def test_concurrency_is_bounded_and_the_output_order_is_the_input_order(self):
        c = cfg("/delay/{{CUSTOMER_ID}}", columns=[{"name": "V", "path": "v"}], concurrency=3)
        data = [{"CUSTOMER_ID": str(ms), "CUSTOMER_NAME": "n", "COUNTRY": "c"} for ms in (300, 200, 100, 0, 250, 50)]
        t0 = time.time()
        op, b = run_one(c, data)
        self.assertEqual([r["V"] for r in b.rows], ["300", "200", "100", "0", "250", "50"])
        self.assertEqual(self.svc.max_inflight, 3)
        self.assertLess(time.time() - t0, 0.9)             # one at a time would take 0.9 s plus overhead
        self.assertEqual(op._pool, None)

    def test_the_default_is_one_request_at_a_time(self):
        data = [{"CUSTOMER_ID": "40", "CUSTOMER_NAME": "n", "COUNTRY": "c"}] * 4
        run_one(cfg("/delay/{{CUSTOMER_ID}}", columns=[{"name": "V", "path": "v"}]), data)
        self.assertEqual(self.svc.max_inflight, 1)

    def test_concurrency_limits_are_validated(self):
        for v in (0, 11, "3", 1.5, True):
            with self.assertRaises(SpecError):
                make(cfg(concurrency=v))

    def test_a_failure_with_concurrency_still_rejects_only_that_row(self):
        op, b = run_one(cfg(concurrency=4), rows("C1001", "C9999", "C1002", "C1003"))
        self.assertEqual([r["NAME"] for r in b.rows], ["John", "David", "Smith"])
        self.assertEqual(len(b.rejected), 1)

    def test_a_fatal_failure_with_concurrency_stops_and_releases_the_threads(self):
        op = make(cfg(on_error="fail", concurrency=4))
        with self.assertRaises(WebServiceFailure):
            op.process(rows("C1001", "C9999", "C1002", "C1003"))
        op.cleanup()
        self.assertIsNone(op._pool)

    def test_requests_per_second_spaces_the_calls(self):
        slept = []
        op = make(cfg(requests_per_second=2))
        fake = [0.0]
        op._limiter.clock = lambda: fake[0]
        op._limiter.sleep = lambda s: (slept.append(round(s, 3)), fake.__setitem__(0, fake[0] + s))
        op.process(rows("C1001", "C1002", "C1003", "C1001"))
        op.cleanup()
        self.assertEqual(slept, [0.5, 0.5, 0.5])

    def test_identical_get_requests_are_answered_once_when_asked(self):
        op, b = run_one(cfg(cache_identical_requests=True), rows("C1001", "C1001", "C1002", "C1001"))
        self.assertEqual([r["NAME"] for r in b.rows], ["John", "John", "David", "John"])
        self.assertEqual(len(self.svc.calls("/customers")), 2)
        self.assertEqual(op.d["cache_hits"], 2)
        op, b = run_one(cfg(), rows("C1001", "C1001"))
        self.assertEqual(len(self.svc.calls("/customers")), 4)

    def test_batches_of_many_rows(self):
        data = [{"CUSTOMER_ID": "C1001", "CUSTOMER_NAME": "n", "COUNTRY": "c"}] * 300
        op, b = run_one(cfg(cache_identical_requests=True, concurrency=4), data)
        self.assertEqual((len(b.rows), op.d["requests_sent"]), (300, 1))


# ================================================================================================================ Data Preview safety
class PreviewSafety(Base):
    def spec(self, method="GET", n=60, **extra):
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "source_files").mkdir()
        (tmp / "source_files" / "c.csv").write_text("CUSTOMER_ID\n" + "\n".join("C1001" for _ in range(n)) + "\n")
        c = cfg("/customers/{{CUSTOMER_ID}}" if method == "GET" else "/verify", method, **extra)
        if method != "GET":
            c["body"] = {"format": "json", "fields": [{"path": "customer_id", "kind": "field", "field": "CUSTOMER_ID"}]}
        spec = {"spec_version": "1.0", "nodes": [{"id": "s", "type": "csv_source", "config": {"path": "source_files/c.csv"}}, {"id": "w", "type": "web_service", "config": c},
                {"id": "f", "type": "filter", "config": {"condition": "CUSTOMER_ID = 'C1001'"}},
                {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "w.in"}, {"from": "w.out", "to": "f.in"}, {"from": "f.out", "to": "t.in"}]}
        return spec, str(tmp)

    def test_preview_of_a_get_service_sends_at_most_25_requests_and_says_so(self):
        spec, root = self.spec("GET", 60)
        res = preview_node(spec, "w", root, None, {}, rows=10, sample_rows=60)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(self.svc.calls("/customers")), 25)
        self.assertEqual(res["stats"]["rows_out"], 25)
        self.assertTrue(any("first 25 rows" in str(w) for w in res["warnings"]), res["warnings"])

    def test_previewing_a_node_after_the_service_calls_it_too_but_never_writes(self):
        spec, root = self.spec("GET", 8)
        res = preview_node(spec, "f", root, None, {}, rows=10, sample_rows=60)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(self.svc.calls("/customers")), 8)
        self.assertFalse((Path(root) / "out.csv").exists())

    def test_a_post_is_not_sent_by_data_preview_unless_the_node_allows_it(self):
        spec, root = self.spec("POST", 5, columns=[{"name": "S", "path": "customer.verification_status"}])
        res = preview_node(spec, "w", root, None, {}, rows=10, sample_rows=10)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.svc.calls("/verify"), [])
        self.assertEqual(res["stats"]["rows_out"], 5)
        self.assertTrue(any("does not send POST" in str(w) for w in res["warnings"]))
        spec["nodes"][1]["config"]["preview_calls"] = True
        res = preview_node(spec, "w", root, None, {}, rows=10, sample_rows=10)
        self.assertEqual(len(self.svc.calls("/verify")), 5)

    def test_delete_is_never_sent_by_preview_without_the_flag(self):
        spec, root = self.spec("GET", 3)
        spec["nodes"][1]["config"]["method"] = "DELETE"
        res = preview_node(spec, "w", root, None, {}, rows=10, sample_rows=10)
        self.assertEqual(self.svc.calls("/customers"), [])

    def test_validation_alone_never_sends_a_request(self):
        spec, root = self.spec("GET", 3)
        build_plan(spec, root)
        self.assertEqual(self.svc.requests, [])
        from engine.analysis import analyze_spec
        analyze_spec(spec, root)
        self.assertEqual(self.svc.requests, [])

    def test_a_run_always_sends_every_request_even_for_post(self):
        spec, root = self.spec("POST", 5, columns=[{"name": "S", "path": "customer.verification_status"}])
        res = run_spec(spec, None, root)
        self.assertEqual((res["status"], len(self.svc.calls("/verify"))), ("succeeded", 5))


if __name__ == "__main__":
    unittest.main()
