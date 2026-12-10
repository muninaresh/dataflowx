"""M33: the Web Service transformation. Every test talks to a real HTTP server on 127.0.0.1 (tests/mock_ws_server.py): no public internet,
no fake responses. Parts: requests and templates, authentication and secrets, response processing, errors, retries, address policy,
concurrency, Data Preview, ports and lineage, end to end (the shipped sample mapping), Test API and the backend route.
"""
import copy
import csv
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from engine import jsonx
from engine.ops import SpecError
from engine.ops_webservice import WebServiceFailure, WebServiceOp
from engine.runner import run_spec
from engine.spec import build_plan
from engine.ws_http import (HttpClient, Policy, Redactor, RetryPolicy, WsConfigError, WsHttpError, execute, redact_url, resolve, retry_after_seconds)
from tests.mock_ws_server import BASIC, BEARER, API_KEY, MockService

ROOT = Path(__file__).resolve().parent.parent
POLICY = Policy(allow_private=True)
SECRET_VARS = {"DFX_SECRET_WS_TOKEN": "mock-token-123", "DFX_SECRET_WS_PASS": "mock-pass", "DFX_SECRET_WS_KEY": "mock-key-456",
               "DFX_SECRET_WS_CLIENT": "mock-client", "DFX_SECRET_WS_CSECRET": "mock-secret", "DFX_SECRET_WS_BADSECRET": "wrong-secret-value"}


def setUpModule():
    global SVC
    SVC = MockService().start()
    os.environ.update(SECRET_VARS)
    os.environ["DFX_WS_ALLOWED_HOSTS"] = "127.0.0.1"


def tearDownModule():
    SVC.stop()
    for k in SECRET_VARS:
        os.environ.pop(k, None)
    os.environ.pop("DFX_WS_ALLOWED_HOSTS", None)


def cfg(path="/customers/{{CUSTOMER_ID}}", method="GET", columns=None, **extra):
    c = {"method": method, "url": SVC.url(path) if path.startswith("/") else path,
         "response": {"columns": columns if columns is not None else [{"name": "NAME", "path": "customer.customer_name", "type": "string"}]}}
    for k, v in extra.items():
        if k == "response":
            c["response"].update(v)
        else:
            c[k] = v
    return c


def make(config, fields=("CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"), params=None, preview=False, **ctx):
    op = WebServiceOp("ws", config, {"params": dict(params or {}), "preview": preview, "limit_rows": 1000, "ws_policy": POLICY, **ctx})
    op.out_fields(list(fields))
    op.sleep = lambda s: op.slept.append(s)
    op.slept = []
    return op


def rows(*ids):
    names = {"C1001": ("John", "India"), "C1002": ("David", "USA"), "C1003": ("Smith", "UK")}
    return [{"CUSTOMER_ID": i, "CUSTOMER_NAME": names.get(i, ("X", "Y"))[0], "COUNTRY": names.get(i, ("X", "Y"))[1]} for i in ids]


def run_one(config, data, **kw):
    op = make(config, **kw)
    try:
        return op, op.process(data)
    finally:
        op.cleanup()


class Base(unittest.TestCase):
    def setUp(self):
        SVC.reset()


# ================================================================================================================ requests
class RequestConstruction(Base):
    def test_get_sends_the_method_path_and_default_accept(self):
        op, b = run_one(cfg(), rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], "John")
        r = SVC.calls("/customers")[0]
        self.assertEqual((r["method"], r["path"]), ("GET", "/customers/C1001"))
        self.assertEqual(r["headers"]["accept"], "application/json")
        self.assertNotIn("content-type", r["headers"])

    def test_every_method_is_sent_as_itself(self):
        for m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            with self.subTest(m):
                SVC.reset()
                c = cfg("/echo", m, columns=[{"name": "M", "path": "method"}])
                if m in ("POST", "PUT", "PATCH"):
                    c["body"] = {"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]}
                _, b = run_one(c, rows("C1001"))
                self.assertEqual(b.rows[0]["M"], m)
                self.assertEqual(SVC.calls("/echo")[0]["method"], m)

    def test_path_values_are_percent_encoded_and_cannot_add_segments(self):
        run_one(cfg("/echo?x=1", columns=[{"name": "M", "path": "method"}]), rows("C1001"))
        d = rows("a/b c?d#e")
        run_one(cfg("/customers/{{CUSTOMER_ID}}"), d)
        self.assertEqual(SVC.calls("/customers")[0]["path"], "/customers/a%2Fb%20c%3Fd%23e")

    def test_query_parameters_are_encoded_and_merged_with_the_address_query(self):
        c = cfg("/echo?fixed=1", columns=[{"name": "Q", "path": "query.region"}], query=[{"name": "region", "value": "{{COUNTRY}}"}, {"name": "status", "value": "ACTIVE"}])
        _, b = run_one(c, [{"CUSTOMER_ID": "1", "CUSTOMER_NAME": "n", "COUNTRY": "New Delhi & co"}])
        q = SVC.calls("/echo")[0]["query"]
        self.assertEqual((q["fixed"], q["region"], q["status"]), ("1", "New Delhi & co", "ACTIVE"))
        self.assertEqual(b.rows[0]["Q"], "New Delhi & co")

    def test_headers_dynamic_values_disabled_rows_and_omit_empty(self):
        c = cfg("/echo", columns=[{"name": "V", "path": "headers.x-api-version"}], headers=[
            {"name": "X-API-Version", "value": "v1"}, {"name": "X-Customer", "value": "{{CUSTOMER_ID}}-{{ UPPER(COUNTRY) }}"},
            {"name": "X-Off", "value": "no", "enabled": False}, {"name": "X-Maybe", "value": "{{CUSTOMER_NAME}}", "omit_empty": True}])
        run_one(c, [{"CUSTOMER_ID": "C1", "CUSTOMER_NAME": None, "COUNTRY": "in"}])
        h = SVC.calls("/echo")[0]["headers"]
        self.assertEqual((h["x-api-version"], h["x-customer"]), ("v1", "C1-IN"))
        self.assertNotIn("x-off", h)
        self.assertNotIn("x-maybe", h)

    def test_a_header_value_with_a_line_break_is_rejected_not_sent(self):
        c = cfg("/echo", columns=[{"name": "V", "path": "method"}], headers=[{"name": "X-Name", "value": "{{CUSTOMER_NAME}}"}])
        _, b = run_one(c, [{"CUSTOMER_ID": "1", "CUSTOMER_NAME": "a\r\nX-Injected: 1", "COUNTRY": "x"}])
        self.assertEqual(len(b.rejected), 1)
        self.assertEqual(b.rejected[0][1], "WS_REQUEST")
        self.assertEqual(SVC.calls("/echo"), [])

    def test_mapping_parameters_and_expressions_work_in_the_address(self):
        c = cfg("{{$BASE}}/customers/{{ CUSTOMER_ID }}")
        _, b = run_one(c, rows("C1002"), params={"BASE": SVC.url()})
        self.assertEqual(b.rows[0]["NAME"], "David")

    def test_json_body_from_a_mapping_is_typed_nested_and_content_type_is_set(self):
        c = cfg("/echo", "POST", columns=[{"name": "B", "path": "body"}], body={"format": "json", "mode": "mapping", "fields": [
            {"path": "customer.id", "kind": "field", "field": "CUSTOMER_ID"}, {"path": "customer.name", "kind": "expression", "expr": "UPPER(CUSTOMER_NAME)"},
            {"path": "tags[1]", "kind": "constant", "value": "x"}, {"path": "n", "kind": "field", "field": "CUSTOMER_ID", "type": "string"},
            {"path": "skipme", "kind": "field", "field": "COUNTRY", "skip_null": True}]})
        _, b = run_one(c, [{"CUSTOMER_ID": 7, "CUSTOMER_NAME": "john", "COUNTRY": None}])
        r = SVC.calls("/echo")[0]
        self.assertEqual(r["headers"]["content-type"], "application/json")
        self.assertEqual(r["json"], {"customer": {"id": 7, "name": "JOHN"}, "tags": [None, "x"], "n": "7"})
        self.assertIsInstance(r["json"]["customer"]["id"], int)

    def test_json_template_keeps_types_for_bare_placeholders_and_text_inside_strings(self):
        tpl = '{"id": {{ID}}, "label": "Customer {{NAME}}", "as_text": "{{ID}}", "none": {{MISSING_OK}}, "country": {{ $FIXED }}}'
        c = cfg("/echo", "PUT", columns=[{"name": "B", "path": "body"}], body={"format": "json", "mode": "template", "template": tpl})
        op = WebServiceOp("ws", c, {"params": {"FIXED": "IN"}, "limit_rows": 10, "ws_policy": POLICY})
        with self.assertRaises(SpecError) as e:
            op.out_fields(["ID", "NAME"])
        self.assertTrue(any("MISSING_OK" in m for m in e.exception.messages))
        tpl = tpl.replace("{{MISSING_OK}}", "null")
        c["body"]["template"] = tpl
        op = WebServiceOp("ws", c, {"params": {"FIXED": "IN"}, "limit_rows": 10, "ws_policy": POLICY})
        op.out_fields(["ID", "NAME"])
        op.process([{"ID": 5, "NAME": "Zed"}])
        op.cleanup()
        self.assertEqual(SVC.calls("/echo")[0]["json"], {"id": 5, "label": "Customer Zed", "as_text": "5", "none": None, "country": "IN"})

    def test_form_body(self):
        c = cfg("/echo", "POST", columns=[{"name": "S", "path": "method"}], body={"format": "form", "fields": [
            {"path": "name", "kind": "field", "field": "CUSTOMER_NAME"}, {"path": "country", "kind": "field", "field": "COUNTRY"}]})
        run_one(c, [{"CUSTOMER_ID": "1", "CUSTOMER_NAME": "A B", "COUNTRY": "x&y"}])
        r = SVC.calls("/echo")[0]
        self.assertEqual(r["headers"]["content-type"], "application/x-www-form-urlencoded")
        self.assertEqual(r["body"], "name=A%20B&country=x%26y")

    def test_user_content_type_is_respected(self):
        c = cfg("/echo", "POST", columns=[{"name": "S", "path": "method"}], headers=[{"name": "Content-Type", "value": "application/vnd.api+json"}],
                body={"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]})
        run_one(c, rows("C1001"))
        self.assertEqual(SVC.calls("/echo")[0]["headers"]["content-type"], "application/vnd.api+json")

    def test_a_get_with_a_body_setting_is_refused_with_a_message(self):
        with self.assertRaises(SpecError) as e:
            make(cfg(body={"format": "json", "fields": [{"path": "a", "kind": "constant", "value": "1"}]}))
        self.assertIn("GET request has no body", " ".join(e.exception.messages))

    def test_one_call_per_row_and_a_row_with_no_value_for_the_path_is_still_called(self):
        _, b = run_one(cfg(), rows("C1001", "C1002", "C1003"))
        self.assertEqual([r["NAME"] for r in b.rows], ["John", "David", "Smith"])
        self.assertEqual(len(SVC.calls("/customers")), 3)

    def test_host_cannot_come_from_an_incoming_field(self):
        with self.assertRaises(SpecError) as e:
            make(cfg("http://{{CUSTOMER_NAME}}/x"))
        self.assertIn("host", " ".join(e.exception.messages))
        with self.assertRaises(SpecError):
            make(cfg("http://127.0.0.1:{{CUSTOMER_ID}}/x"))

    def test_unknown_field_and_parameter_are_reported_with_the_node_id(self):
        with self.assertRaises(SpecError) as e:
            make(cfg("/customers/{{NOPE}}?r={{$GONE}}"))
        text = " ".join(e.exception.messages)
        self.assertIn("[ws]", text)
        self.assertIn("NOPE", text)
        self.assertIn("$GONE", text)

    def test_credentials_in_the_address_are_refused(self):
        for url in ("http://user:pw@127.0.0.1/x", SVC.url("/x?api_key=abc123"), SVC.url("/x?t=env:DFX_SECRET_WS_TOKEN")):
            with self.subTest(url):
                with self.assertRaises(SpecError):
                    make(cfg(url))


# ================================================================================================================ authentication
class Authentication(Base):
    def go(self, path, auth, **extra):
        return run_one(cfg(path, auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}], **extra), rows("C1001"))

    def test_none_gets_401_from_a_secured_endpoint(self):
        _, b = self.go("/secure/basic", {"type": "none"})
        self.assertEqual(b.rejected[0][1], "WS_AUTH")
        self.assertIn("401", b.rejected[0][2])

    def test_basic(self):
        _, b = self.go("/secure/basic", {"type": "basic", "username": "mock-user", "password": "env:DFX_SECRET_WS_PASS"})
        self.assertEqual(b.rows[0]["NAME"], "John")
        self.assertEqual(SVC.calls("/secure")[0]["headers"]["authorization"], BASIC)

    def test_basic_username_may_be_a_reference_too(self):
        os.environ["DFX_SECRET_WS_USER"] = "mock-user"
        self.addCleanup(os.environ.pop, "DFX_SECRET_WS_USER", None)
        _, b = self.go("/secure/basic", {"type": "basic", "username": "env:DFX_SECRET_WS_USER", "password": "env:DFX_SECRET_WS_PASS"})
        self.assertEqual(b.rows[0]["NAME"], "John")

    def test_bearer(self):
        _, b = self.go("/secure/bearer", {"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"})
        self.assertEqual(b.rows[0]["NAME"], "John")
        self.assertEqual(SVC.calls("/secure")[0]["headers"]["authorization"], BEARER)

    def test_api_key_in_a_header_and_in_the_query(self):
        _, b = self.go("/secure/apikey", {"type": "api_key", "key_name": "X-API-Key", "key_in": "header", "key_value": "env:DFX_SECRET_WS_KEY"})
        self.assertEqual(b.rows[0]["NAME"], "John")
        SVC.reset()
        _, b = self.go("/secure/apikey-query", {"type": "api_key", "key_name": "api_key", "key_in": "query", "key_value": "env:DFX_SECRET_WS_KEY"})
        self.assertEqual(b.rows[0]["NAME"], "John")
        self.assertEqual(SVC.calls("/secure")[0]["query"]["api_key"], API_KEY)

    def test_a_wrong_secret_is_a_401_reject_and_the_value_is_not_in_the_message(self):
        _, b = self.go("/secure/bearer", {"type": "bearer", "token": "env:DFX_SECRET_WS_BADSECRET"})
        self.assertEqual(b.rejected[0][1], "WS_AUTH")
        self.assertNotIn("wrong-secret-value", json.dumps(b.rejected, default=str))

    def test_oauth2_client_credentials_fetches_once_and_reuses_the_token(self):
        auth = {"type": "oauth2", "token_url": SVC.url("/oauth/token"), "client_id": "env:DFX_SECRET_WS_CLIENT", "client_secret": "env:DFX_SECRET_WS_CSECRET", "scope": "read"}
        op, b = run_one(cfg("/secure/oauth", auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}]), rows("C1001", "C1002", "C1003"))
        self.assertEqual([r["NAME"] for r in b.rows], ["John"] * 3)
        self.assertEqual(op.d["token_requests"], 1)
        self.assertEqual(len(SVC.calls("/oauth/token")), 1)
        form = SVC.calls("/oauth/token")[0]["body"]
        self.assertIn("grant_type=client_credentials", form)
        self.assertIn("scope=read", form)

    def test_oauth2_with_basic_client_authentication(self):
        auth = {"type": "oauth2", "token_url": SVC.url("/oauth/token"), "client_id": "mock-client", "client_secret": "env:DFX_SECRET_WS_CSECRET", "client_auth": "basic"}
        _, b = run_one(cfg("/secure/oauth", auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}]), rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], "John")
        self.assertNotIn("client_secret", SVC.calls("/oauth/token")[0]["body"])

    def test_oauth2_refreshes_the_token_after_a_401(self):
        auth = {"type": "oauth2", "token_url": SVC.url("/oauth/token"), "client_id": "mock-client", "client_secret": "env:DFX_SECRET_WS_CSECRET"}
        op = make(cfg("/secure/oauth", auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}]))
        b1 = op.process(rows("C1001"))
        with SVC.lock:
            SVC.tokens.clear()                      # the service forgets every token: the next call gets 401, the node asks for a new token once and repeats
        b2 = op.process(rows("C1002"))
        op.cleanup()
        self.assertEqual((b1.rows[0]["NAME"], b2.rows[0]["NAME"]), ("John", "John"))
        self.assertEqual(op.d["token_requests"], 2)
        self.assertEqual(b2.rejected, [])

    def test_oauth2_with_a_wrong_client_secret_is_an_auth_error_without_the_secret(self):
        auth = {"type": "oauth2", "token_url": SVC.url("/oauth/token"), "client_id": "mock-client", "client_secret": "env:DFX_SECRET_WS_BADSECRET"}
        _, b = run_one(cfg("/secure/oauth", auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}]), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_AUTH")
        self.assertNotIn("wrong-secret-value", json.dumps(b.rejected))

    def test_oauth2_token_expiry_triggers_a_new_token(self):
        auth = {"type": "oauth2", "token_url": SVC.url("/oauth/token"), "client_id": "mock-client", "client_secret": "env:DFX_SECRET_WS_CSECRET"}
        op = make(cfg("/secure/oauth", auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}]))
        op.process(rows("C1001"))
        op._oauth.clock = lambda: time.time() + 100000      # far in the future: the cached token is expired
        with SVC.lock:
            SVC.tokens.clear()
        b = op.process(rows("C1002"))
        op.cleanup()
        self.assertEqual(b.rows[0]["NAME"], "John")
        self.assertEqual(op.d["token_requests"], 2)

    def test_a_secret_that_is_not_set_stops_the_run_with_a_clear_message(self):
        with self.assertRaises(WsConfigError) as e:
            run_one(cfg("/secure/bearer", auth={"type": "bearer", "token": "env:DFX_SECRET_NOT_SET_ANYWHERE"}), rows("C1001"))
        self.assertIn("DFX_SECRET_NOT_SET_ANYWHERE", str(e.exception))

    def test_plaintext_credentials_are_refused_without_echoing_them(self):
        for auth in ({"type": "bearer", "token": "abc-plain-token"}, {"type": "basic", "username": "u", "password": "plainpw"},
                     {"type": "api_key", "key_name": "X-K", "key_value": "plainkey123"}, {"type": "oauth2", "token_url": SVC.url("/t"), "client_id": "c", "client_secret": "plainsecret"},
                     {"type": "bearer", "token": "env:lowercase_not_allowed"}, {"type": "bearer", "token": "env:PATH"}):
            with self.subTest(auth):
                with self.assertRaises(SpecError) as e:
                    make(cfg(auth=auth))
                text = " ".join(e.exception.messages)
                self.assertIn("secret reference", text)
                for v in ("abc-plain-token", "plainpw", "plainkey123", "plainsecret"):
                    self.assertNotIn(v, text)

    def test_only_dfx_secret_variables_can_be_referenced(self):
        with self.assertRaises(SpecError):
            make(cfg(auth={"type": "bearer", "token": "env:DATABASE_URL"}))

    def test_a_credential_in_a_header_or_query_row_must_be_a_reference(self):
        for kw in ({"headers": [{"name": "Authorization", "value": "Bearer abcdef"}]}, {"headers": [{"name": "X-Api-Key", "value": "k1234"}]},
                   {"query": [{"name": "api_key", "value": "k1234"}]}, {"query": [{"name": "access_token", "value": "zzz"}]}):
            with self.subTest(kw):
                with self.assertRaises(SpecError) as e:
                    make(cfg(**kw))
                self.assertIn("plain text", " ".join(e.exception.messages))
        make(cfg(headers=[{"name": "Authorization", "value": "Bearer env:DFX_SECRET_WS_TOKEN"}]))      # a reference inside a header value is fine
        make(cfg(headers=[{"name": "Authorization", "value": "Bearer {{CUSTOMER_ID}}"}]))               # and so is data

    def test_a_secret_reference_inside_a_header_is_resolved_when_sent(self):
        c = cfg("/secure/bearer", headers=[{"name": "Authorization", "value": "Bearer env:DFX_SECRET_WS_TOKEN"}], columns=[{"name": "NAME", "path": "customer.customer_name"}])
        _, b = run_one(c, rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], "John")

    def test_authorization_header_row_conflicts_with_authentication(self):
        with self.assertRaises(SpecError) as e:
            make(cfg(auth={"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"}, headers=[{"name": "Authorization", "value": "env:DFX_SECRET_WS_TOKEN"}]))
        self.assertIn("twice", " ".join(e.exception.messages))

    def test_secrets_never_reach_messages_details_or_the_reject_file(self):
        secrets = ("mock-token-123", "mock-pass", "mock-key-456", "mock-secret", "bW9jay11c2VyOm1vY2stcGFzcw==")
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "source_files").mkdir()
        (tmp / "source_files" / "c.csv").write_text("CUSTOMER_ID\nC9999\nC1001\n")
        for kind, auth, path in (("bearer", {"type": "bearer", "token": "env:DFX_SECRET_WS_TOKEN"}, "/secure/bearer/{{CUSTOMER_ID}}"),
                                 ("basic", {"type": "basic", "username": "mock-user", "password": "env:DFX_SECRET_WS_PASS"}, "/secure/basic/{{CUSTOMER_ID}}"),
                                 ("apikey-query", {"type": "api_key", "key_name": "api_key", "key_in": "query", "key_value": "env:DFX_SECRET_WS_KEY"}, "/status/401/{{CUSTOMER_ID}}")):
            spec = {"spec_version": "1.0", "settings": {"rejects_path": "rej.csv"}, "nodes": [
                {"id": "s", "type": "csv_source", "config": {"path": "source_files/c.csv"}},
                {"id": "w", "type": "web_service", "config": cfg(path, auth=auth, columns=[{"name": "NAME", "path": "customer.customer_name"}])},
                {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
                "edges": [{"from": "s.out", "to": "w.in"}, {"from": "w.out", "to": "t.in"}]}
            res = run_spec(spec, None, str(tmp))
            blob = json.dumps(res, default=str) + (tmp / "rej.csv").read_text()
            for s in secrets:
                self.assertNotIn(s, blob, f"{kind}: {s}")

    def test_redactor_and_url_redaction(self):
        r = Redactor()
        r.add("supersecretvalue")
        r.add("ab")                       # too short to scrub safely
        self.assertEqual(r("x supersecretvalue y ab"), "x •••• y ab")
        u = redact_url("https://user:pw@h.example:8443/p?api_key=K1&q=hello&access_token=T")
        self.assertNotIn("pw", u)
        self.assertNotIn("K1", u)
        self.assertNotIn("=T", u)
        self.assertIn("q=hello", u)
        self.assertIn("h.example:8443", u)


# ================================================================================================================ response processing
class ResponseProcessing(Base):
    def test_nested_extraction_and_types(self):
        cols = [{"name": "I", "path": "i", "type": "integer"}, {"name": "D", "path": "d", "type": "decimal"}, {"name": "B", "path": "b", "type": "boolean"},
                {"name": "S", "path": "s", "type": "string"}, {"name": "T", "path": "t", "type": "timestamp"}, {"name": "DT", "path": "dt", "type": "date"},
                {"name": "BIG", "path": "big", "type": "integer"}, {"name": "OBJ", "path": "obj", "type": "string"}, {"name": "ARR", "path": "arr", "type": "string"},
                {"name": "OBJA", "path": "obj.a", "type": "auto"}, {"name": "F", "path": "d", "type": "float"}]
        _, b = run_one(cfg("/types", columns=cols), rows("C1001"))
        r = b.rows[0]
        from datetime import date, datetime
        from decimal import Decimal
        self.assertEqual((r["I"], r["D"], r["B"], r["S"]), (42, Decimal("12.5"), True, "text"))
        self.assertEqual((r["T"], r["DT"]), (datetime(2026, 1, 2, 3, 4, 5), date(2026, 1, 2)))
        self.assertEqual(r["BIG"], 12345678901234567890)
        self.assertEqual((r["OBJ"], r["ARR"], r["OBJA"], r["F"]), ('{"a":1}', "[1,2]", 1, 12.5))

    def test_the_brief_example_status_and_nested_customer(self):
        cols = [{"name": "status", "path": "status"}, {"name": "customer_id", "path": "customer.customer_id"}, {"name": "customer_name", "path": "customer.customer_name"},
                {"name": "country", "path": "customer.country"}, {"name": "VERIFICATION_STATUS", "path": "customer.verification_status"}]
        op = make(cfg("/customers/{{ID}}", columns=cols), fields=["ID"])
        b = op.process([{"ID": "C1001"}])
        op.cleanup()
        self.assertEqual(b.rows, [{"ID": "C1001", "status": "success", "customer_id": "C1001", "customer_name": "John", "country": "India", "VERIFICATION_STATUS": "VERIFIED"}])

    def test_missing_fields_are_null_defaults_apply_and_required_rejects(self):
        cols = [{"name": "ID", "path": "customer.customer_id"}, {"name": "NAME", "path": "customer.customer_name"},
                {"name": "NAME_D", "path": "customer.customer_name", "default": "n/a"}]
        _, b = run_one(cfg("/sparse", columns=cols), rows("C1001"))
        self.assertEqual((b.rows[0]["ID"], b.rows[0]["NAME"], b.rows[0]["NAME_D"]), ("C9", None, "n/a"))
        _, b = run_one(cfg("/sparse", columns=cols + [{"name": "REQ", "path": "customer.country", "required": True}]), rows("C1001"))
        self.assertEqual((b.rows, b.rejected[0][1]), ([], "WS_MISSING_FIELD"))

    def test_null_values_stay_null_and_required_rejects_them_too(self):
        cols = [{"name": "N", "path": "customer.customer_name"}, {"name": "C", "path": "customer.country", "type": "string"}]
        _, b = run_one(cfg("/nulls", columns=cols), rows("C1001"))
        self.assertEqual((b.rows[0]["N"], b.rows[0]["C"]), (None, None))
        _, b = run_one(cfg("/nulls", columns=[{"name": "N", "path": "customer.customer_name", "required": True}]), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_MISSING_FIELD")

    def test_array_answers_give_one_row_per_element_with_the_input_fields_repeated(self):
        cols = [{"name": "LID", "path": "customer_id"}, {"name": "TOTAL", "path": "$.total", "type": "integer"}]
        op = make(cfg("/customers", columns=cols, response={"records": "data.items"}), fields=["K"])
        b = op.process([{"K": "all"}])
        op.cleanup()
        self.assertEqual([(r["K"], r["LID"], r["TOTAL"]) for r in b.rows], [("all", "C1001", 3), ("all", "C1002", 3), ("all", "C1003", 3)])
        self.assertTrue(op.balanced({"rows_in": 1, "rows_out": 3, "rejected": 0, "filtered": 0}))

    def test_records_path_may_end_in_a_wildcard_and_a_single_object_is_one_record(self):
        cols = [{"name": "LID", "path": "customer_id"}]
        _, b = run_one(cfg("/customers?country=UK", columns=cols, response={"records": "$.data.items[*]"}), rows("C1001"))
        self.assertEqual([r["LID"] for r in b.rows], ["C1003"])
        _, b = run_one(cfg("/customers/C1001", columns=[{"name": "N", "path": "customer_name"}], response={"records": "customer"}), rows("C1001"))
        self.assertEqual(b.rows[0]["N"], "John")

    def test_no_records_policies(self):
        cols = [{"name": "LID", "path": "customer_id"}]
        url = "/customers?country=Nowhere"
        _, b = run_one(cfg(url, columns=cols, response={"records": "data.items"}), rows("C1001"))
        self.assertEqual(b.rows, [{"CUSTOMER_ID": "C1001", "CUSTOMER_NAME": "John", "COUNTRY": "India", "LID": None}])
        op, b = run_one(cfg(url, columns=cols, response={"records": "data.items", "no_records": "drop"}), rows("C1001"))
        self.assertEqual((b.rows, b.rejected), ([], []))
        self.assertTrue(op.balanced({"rows_in": 1, "rows_out": 0, "rejected": 0, "filtered": 0}))
        _, b = run_one(cfg(url, columns=cols, response={"records": "data.items", "no_records": "reject"}), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_NO_RECORDS")

    def test_204_and_empty_answers_follow_the_no_records_policy(self):
        _, b = run_one(cfg("/empty"), rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], None)
        _, b = run_one(cfg("/status/204"), rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], None)
        _, b = run_one(cfg("/empty", response={"no_records": "reject"}), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_NO_RECORDS")

    def test_201_is_success(self):
        _, b = run_one(cfg("/status/201"), rows("C1001"))
        self.assertEqual((len(b.rows), b.rejected), (1, []))

    def test_conversion_errors_reject_or_become_null(self):
        cols = [{"name": "X", "path": "s", "type": "integer"}]
        _, b = run_one(cfg("/types", columns=cols), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_CONVERSION")
        op, b = run_one(cfg("/types", columns=cols, response={"convert_errors": "null"}), rows("C1001"))
        self.assertEqual(b.rows[0]["X"], None)
        self.assertEqual(op.d["values_set_to_null"], 1)
        _, b = run_one(cfg("/types", columns=[{"name": "X", "path": "obj", "type": "integer"}]), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_CONVERSION")

    def test_html_and_malformed_json_are_bad_responses_without_the_body_in_the_message(self):
        for path in ("/html", "/badjson"):
            with self.subTest(path):
                _, b = run_one(cfg(path), rows("C1001"))
                self.assertEqual(b.rejected[0][1], "WS_BAD_RESPONSE")
                self.assertNotIn("maintenance", b.rejected[0][2])

    def test_gzip_and_unicode(self):
        _, b = run_one(cfg("/gzip"), rows("C1001"))
        self.assertEqual(b.rows[0]["NAME"], "David")
        _, b = run_one(cfg("/unicode", columns=[{"name": "N", "path": "customer.customer_name"}, {"name": "C", "path": "customer.country"}]), rows("C1001"))
        self.assertEqual((b.rows[0]["N"], b.rows[0]["C"]), ("Zoë – 李雷", "España"))

    def test_a_response_larger_than_the_limit_is_refused_and_not_held(self):
        _, b = run_one(cfg("/big?size=3000000", max_response_bytes=1024 * 1024), rows("C1001"))
        self.assertEqual(b.rejected[0][1], "WS_TOO_LARGE")

    def test_a_404_can_be_data_with_accept_status(self):
        cols = [{"name": "NAME", "path": "customer.customer_name", "default": "unknown"}]
        _, b = run_one(cfg(columns=cols, response={"accept_status": [404]}), rows("C9999"))
        self.assertEqual((b.rows[0]["NAME"], b.rejected), ("unknown", []))

    def test_status_and_error_fields_and_continue_mode(self):
        c = cfg(on_error="continue", status_field="WS_STATUS", error_field="WS_ERROR")
        op, b = run_one(c, rows("C1001", "C9999"))
        self.assertEqual([(r["NAME"], r["WS_STATUS"]) for r in b.rows], [("John", 200), (None, 404)])
        self.assertIsNone(b.rows[0]["WS_ERROR"])
        self.assertIn("WS_HTTP_404", b.rows[1]["WS_ERROR"])
        self.assertEqual(b.rejected, [])
        self.assertEqual(op.d["rows_continued"], 1)

    def test_pass_through_selection_and_name_conflicts(self):
        op = make(cfg(keep_fields=["CUSTOMER_ID"]))
        self.assertEqual(op.out_names, ["NAME"])
        self.assertEqual(op.process(rows("C1001")).rows, [{"CUSTOMER_ID": "C1001", "NAME": "John"}])
        for c in (cfg(columns=[{"name": "customer_id", "path": "customer.customer_id"}]), cfg(status_field="NAME"),
                  cfg(columns=[{"name": "A", "path": "a"}, {"name": "a", "path": "b"}]), cfg(keep_fields=["NOPE"])):
            with self.subTest(c):
                with self.assertRaises(SpecError):
                    make(c)

    def test_column_validation_messages(self):
        bad = [{"name": "1bad", "path": "a"}, {"name": "ok", "path": "a[*]"}, {"name": "ok2", "path": "a", "type": "nope"}, {"name": "ok3", "path": "a..b"}, {"name": "d", "path": "a", "type": "integer", "default": "x"}]
        for col in bad:
            with self.subTest(col):
                with self.assertRaises(SpecError):
                    make(cfg(columns=[col]))
        with self.assertRaises(SpecError):
            make(cfg(columns=[]))
        with self.assertRaises(SpecError):
            make(cfg(columns=[{"name": "A", "path": "a", "include": False}]))


if __name__ == "__main__":
    unittest.main()
