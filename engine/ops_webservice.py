"""The Web Service transformation (M33): calls a REST service for every incoming row and adds the answer's values to the row.

    Source -> Web Service -> Expression -> Target          (one input port `in`, one output port `out`)

Each incoming row becomes one HTTP request. The JSON answer is read with JSON paths and becomes one output row (or, when the answer holds
an array of records, one output row per record). Incoming fields can pass through next to the answer's fields. Nothing here is a second
execution framework: the node is an ordinary streaming operator of the runner (shape "unary"), its rejected rows, statistics and
`error_policy` are the runner's, and all JSON work belongs to the jsonx framework.

Configuration (config_version 1). Everything but `method` and `url` and one response column is optional.
    method            GET | POST | PUT | PATCH | DELETE
    url               address template: https://api.example.com/customers/{{CUSTOMER_ID}}   (see ws_template.py; incoming fields only after the host)
    timeout_seconds   for one attempt, connection and answer together (default 30, 1..300)
    headers           [{name, value, enabled, omit_empty}]       value is a template; may hold env:DFX_SECRET_NAME
    query             [{name, value, enabled, omit_empty}]       same
    auth              {type: none | basic | bearer | api_key | oauth2, ...}   credentials are env:DFX_SECRET_* references ONLY (plain text is refused)
        basic         username (text or reference), password (reference)
        bearer        token (reference)
        api_key       key_name, key_in (header | query), key_value (reference)
        oauth2        token_url, client_id (text or reference), client_secret (reference), scope, audience, client_auth (body | basic)  [client credentials grant]
    body              {format: none | json | form, mode: mapping | template, fields: [...], template: "..."}      POST, PUT and PATCH only
    response          {records, columns: [{name, path, type, include, required, default}], no_records, convert_errors, accept_status}
        records       path of an array (or object) in the answer: one output row per element. Empty = the whole answer is one record.
        columns       a path is read from the record; a path starting with $ is read from the whole answer ($.status)
        no_records    what an answer without a record does to its input row:  null_row (default, keep the row, answer fields NULL) | drop | reject
        convert_errors   a value that cannot be converted:  reject (default) | null
        accept_status    extra status codes treated as an answer without a body (for example [404]: "not found" is data, not an error)
    keep_fields       incoming fields that pass through (default: all)
    status_field / error_field   optional output fields: the HTTP status code (integer), and the error text when on_error is continue
    on_error          reject (default: the row goes to the rejected rows, error_policy decides) | fail (stop the run) | continue (pass the row with NULL answer fields)
    retry             {max_retries, delay_seconds, backoff, max_delay_seconds, statuses, on_network, allow_non_idempotent, idempotency_key, respect_retry_after}
    concurrency       requests in flight at once (default 1, at most 10);  requests_per_second  optional ceiling
    max_response_bytes   ceiling for one answer (default 10 MB);  max_records   ceiling for the records of one answer (default 100000)
    follow_redirects  only for GET (default false);  cache_identical_requests   reuse the answer of an identical GET within the run (default false)
    preview_calls     allow Data Preview to send POST / PUT / PATCH / DELETE requests (default false; GET is always allowed)

Reject codes: WS_REQUEST (a value for the request could not be worked out), WS_BLOCKED (address not allowed), WS_CONNECTION, WS_TIMEOUT, WS_TOO_LARGE,
WS_REDIRECT, WS_AUTH (401 / 403 and failed token requests), WS_HTTP_<status>, WS_BAD_RESPONSE (not JSON / unexpected structure), WS_MISSING_FIELD,
WS_CONVERSION, WS_NO_RECORDS, WS_TOO_MANY_RECORDS.
Settings that make every row fail (a secret that is not set) stop the run instead.

Data Preview runs this node on a sample: it sends at most `preview_max_calls` (25) requests, and only GET unless preview_calls is ticked. Validation
never sends a request. See docs/WEB_SERVICE_TRANSFORMATION.md.
"""
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import jsonx
from .ops import Batch, Op, SpecError, TYPES, cast_value
from .ws_http import (DEFAULT_MAX_RESPONSE_BYTES, DEFAULT_RETRY_STATUSES, FORBIDDEN_HEADERS, HEADER_NAME, IDEMPOTENT_METHODS, MAX_RESPONSE_BYTES_CEILING,
                      METHODS, SECRET_REF, SECRET_REF_INSIDE, SENSITIVE_NAME, HttpClient, OAuth2ClientCredentials, Policy, Redactor, RetryPolicy,
                      WsConfigError, WsHttpError, execute, redact_headers, redact_url, resolve_refs)
from .ws_template import BODY_KINDS, JsonTemplate, MappedBody, RenderError, Template, TemplateError, check_names, compile_url, dumps
from .secrets import resolve_secret

CONFIG_VERSION = 1
AUTH_TYPES = ("none", "basic", "bearer", "api_key", "oauth2")
BODY_FORMATS = ("none", "json", "form")
BODY_MODES = ("mapping", "template")
ON_ERROR = ("reject", "fail", "continue")
NO_RECORDS = ("null_row", "drop", "reject")
CONVERT_ERRORS = ("reject", "null")
BACKOFFS = ("fixed", "exponential")
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_RECORDS = 100_000
PREVIEW_MAX_CALLS = 25
MAX_REQUEST_BYTES = 10 * 1024 * 1024
MAX_SNIPPET = 200
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SECRET_QUERY_IN_URL = re.compile(r"[?&]([^=&#{}]+)=([^&#{}]+)")

CATEGORIES = {401: "authentication", 403: "authorization", 404: "not_found", 408: "timeout", 429: "rate_limited"}


def _whole(v, low, high=None):
    return isinstance(v, int) and not isinstance(v, bool) and v >= low and (high is None or v <= high)


def _number(v, low, high):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high


class WebServiceFailure(Exception):
    """on_error is 'fail': the first failed row stops the run."""


class _Rejected(Exception):
    def __init__(self, code, message, category=None, status=None):
        super().__init__(message)
        self.code, self.message, self.category, self.status = code, message, category, status


class _RateLimiter:
    def __init__(self, per_second, clock=time.monotonic, sleep=time.sleep):
        self.gap, self.clock, self.sleep, self.next, self.lock = 1.0 / per_second, clock, sleep, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = self.clock()
            at = max(now, self.next)
            self.next = at + self.gap
        if at > now:
            self.sleep(at - now)


class WebServiceOp(Op):
    kind = "web_service"

    # ================================================================================================ validation / compilation
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        params = self.ctx.get("params", {})
        self.preview = bool(self.ctx.get("preview"))
        self.warnings = []
        if c.get("config_version", CONFIG_VERSION) != CONFIG_VERSION:
            msgs.append(f"config.config_version {c.get('config_version')!r} is not supported by this engine (it reads version {CONFIG_VERSION})")

        method = c.get("method", "GET")
        if method not in METHODS:
            msgs.append(f"config.method must be one of {METHODS}")
        url_text = c.get("url")
        self.url_t = None
        if not isinstance(url_text, str) or not url_text.strip():
            msgs.append("config.url is required: the address of the service, for example https://api.example.com/customers/{{CUSTOMER_ID}}")
        else:
            url_text = url_text.strip()
            try:
                self.url_t = compile_url(url_text)
                check_names(self.url_t, in_fields, params, "the address", msgs)
            except TemplateError as exc:
                msgs.append(f"the address: {exc}")
            lit = "".join(v if k == "lit" else "{{}}" for k, v, _ in (self.url_t.parts if self.url_t else []))
            if not re.match(r"^(https?://|\{\{)", lit, re.I):
                msgs.append("the address must start with http:// or https://")
            if "env:DFX_SECRET_" in url_text:
                msgs.append("the address cannot contain a secret reference: put the credential in Authentication, a header or a query parameter, where it is kept out of logs")
            if re.match(r"^https?://[^/?#]*@", lit, re.I):
                msgs.append("the address must not contain a user name or password: use the Authentication section")
            if "#" in lit:
                msgs.append("the address must not contain a # fragment")
            for name, value in _SECRET_QUERY_IN_URL.findall(lit):
                if SENSITIVE_NAME.search(name) and value:
                    msgs.append(f"the address contains a value for {name!r} in plain text: credentials are never stored in a mapping; "
                                f"move it to a query parameter and use a secret reference (env:DFX_SECRET_NAME)")

        timeout = c.get("timeout_seconds", DEFAULT_TIMEOUT)
        if not _number(timeout, 1, 300):
            msgs.append("config.timeout_seconds must be a number from 1 to 300")
            timeout = DEFAULT_TIMEOUT

        # ---- headers and query parameters
        self.header_t, self.query_t = [], []
        self._named_templates("headers", c.get("headers"), in_fields, params, msgs, self.header_t, header=True)
        self._named_templates("query", c.get("query"), in_fields, params, msgs, self.query_t, header=False)

        # ---- authentication
        self._auth(c.get("auth"), msgs)
        if self.auth_type != "none":
            taken = {n.lower() for n, _, _ in self.header_t}
            if "authorization" in taken and self.auth_type in ("basic", "bearer", "oauth2"):
                msgs.append("the Authorization header is set twice: Authentication already manages it; remove the header row")
            if self.auth_type == "api_key" and self.auth_key_in == "header" and (self.auth_key_name or "").lower() in taken:
                msgs.append(f"the header {self.auth_key_name!r} is set twice: Authentication already manages it; remove the header row")
            if self.auth_type == "api_key" and self.auth_key_in == "query" and (self.auth_key_name or "") in {n for n, _, _ in self.query_t}:
                msgs.append(f"the query parameter {self.auth_key_name!r} is set twice: Authentication already manages it; remove the row")

        # ---- body
        self._body(c.get("body"), method, in_fields, params, msgs)

        # ---- response
        columns = self._response(c.get("response"), msgs)

        # ---- pass-through and extra fields
        keep = c.get("keep_fields")
        if keep is None:
            kept = list(in_fields)
        elif isinstance(keep, list) and all(isinstance(x, str) for x in keep):
            kept = [f for f in keep if f in in_fields]
            msgs += [f"keep_fields lists {f!r}, which does not exist upstream" for f in dict.fromkeys(keep) if f not in in_fields]
            if len(set(keep)) != len(keep):
                msgs.append("keep_fields lists a field more than once")
        else:
            msgs.append("config.keep_fields must be a list of field names (leave it out to keep every incoming field)")
            kept = list(in_fields)
        self.status_field, self.error_field = c.get("status_field") or None, c.get("error_field") or None
        extra = []
        for key, name in (("status_field", self.status_field), ("error_field", self.error_field)):
            if name is None:
                continue
            if not isinstance(name, str) or not _NAME.match(name):
                msgs.append(f"config.{key} must be a field name (letters, digits and underscore, not starting with a digit)")
            else:
                extra.append(name)
        generated = [col["name"] for col in columns if col["include"]] + extra
        seen, taken = set(), {k.lower() for k in kept}
        for name in generated:
            if name.lower() in taken or name.lower() in seen:
                where = "an incoming field that is kept" if name.lower() in taken else "another output field"
                msgs.append(f"output field {name!r} has the same name as {where}: rename it, untick Include, or drop the incoming field from keep_fields")
            seen.add(name.lower())
        if not generated and not msgs:
            msgs.append("no output fields: add response columns, or tick Include on at least one of them")

        # ---- behaviour
        self.on_error = c.get("on_error", "reject")
        if self.on_error not in ON_ERROR:
            msgs.append(f"config.on_error must be one of {ON_ERROR}")
        self.retry = self._retry(c.get("retry"), method, msgs)
        self.concurrency = c.get("concurrency", 1)
        if not _whole(self.concurrency, 1, 10):
            msgs.append("config.concurrency must be a whole number from 1 to 10")
            self.concurrency = 1
        rps = c.get("requests_per_second")
        if rps is not None and not _number(rps, 0.01, 1000):
            msgs.append("config.requests_per_second must be a number from 0.01 to 1000 (leave it out for no ceiling)")
            rps = None
        self.max_bytes = c.get("max_response_bytes", DEFAULT_MAX_RESPONSE_BYTES)
        if not _whole(self.max_bytes, 1024, MAX_RESPONSE_BYTES_CEILING):
            msgs.append(f"config.max_response_bytes must be a whole number from 1024 to {MAX_RESPONSE_BYTES_CEILING}")
            self.max_bytes = DEFAULT_MAX_RESPONSE_BYTES
        self.max_records = c.get("max_records", DEFAULT_MAX_RECORDS)
        if not _whole(self.max_records, 1, 10_000_000):
            msgs.append("config.max_records must be a whole number from 1 to 10000000")
            self.max_records = DEFAULT_MAX_RECORDS
        for key in ("follow_redirects", "cache_identical_requests", "preview_calls"):
            if key in c and not isinstance(c[key], bool):
                msgs.append(f"config.{key} must be true or false")
        self.follow = c.get("follow_redirects") is True
        self.cache_on = c.get("cache_identical_requests") is True
        if self.follow and method != "GET":
            msgs.append("config.follow_redirects only applies to GET")
        if self.cache_on and method != "GET":
            msgs.append("config.cache_identical_requests only applies to GET")

        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in dict.fromkeys(msgs)])

        # ---- compiled form used while running
        self.method, self.timeout = method, float(timeout)
        self.keep, self.cols = kept, [col for col in columns if col["include"]]
        self.out_names = generated
        self.policy = self.ctx.get("ws_policy") or Policy.from_env()
        self.redact = Redactor()
        self.client = None
        self._lock = threading.RLock()            # re-entrant: building the OAuth provider reads secrets while holding it
        self._pool = None
        self._limiter = _RateLimiter(rps, sleep=self._sleep) if rps else None
        self._cache = {}
        self._inflight = {}
        self._oauth = None
        self._secret_cache = {}
        self.sleep = time.sleep
        self.preview_calls = c.get("preview_calls") is True
        self.preview_budget = PREVIEW_MAX_CALLS
        self.d = {"rows_ok": 0, "rows_generated": 0, "requests_sent": 0, "retries": 0, "cache_hits": 0, "rows_called": 0, "http_2xx": 0, "http_3xx": 0,
                  "http_4xx": 0, "http_5xx": 0, "network_errors": 0, "records_in_answers": 0, "rows_without_records": 0, "null_elements": 0, "missing_values": 0,
                  "values_set_to_null": 0, "bytes_received": 0, "total_ms": 0, "slowest_ms": 0, "rows_continued": 0, "not_called_in_preview": 0,
                  "connections_opened": 0, "connections_reused": 0, "token_requests": 0, "retry_waited_s": 0.0}
        self.details = self.d
        self.status_counts = {}
        if self.retry.max_retries and method not in IDEMPOTENT_METHODS and not (self.retry.allow_non_idempotent or self.retry.idempotency_key):
            self.warnings.append(f"Retries are set, but {method} may already have been processed when an attempt fails, so only a request that never left this machine is repeated. "
                                 f"Tick “Retry non-idempotent requests”, or send an Idempotency-Key, to retry it.")
        return kept + generated

    # ---- pieces of validation
    def _named_templates(self, key, rows, in_fields, params, msgs, out, header):
        if rows is None:
            return
        if not isinstance(rows, list):
            msgs.append(f"config.{key} must be a list of {{name, value}}")
            return
        seen = set()
        what = "header" if header else "query parameter"
        for i, r in enumerate(rows, 1):
            if not isinstance(r, dict):
                msgs.append(f"{what} #{i} must be an object {{name, value}}")
                continue
            if r.get("enabled") is False:
                continue
            name, value = r.get("name"), r.get("value", "")
            if not isinstance(name, str) or not name.strip():
                if value not in ("", None):
                    msgs.append(f"{what} #{i} has a value but no name")
                continue
            name = name.strip()
            if header and (not HEADER_NAME.match(name) or name.lower() in FORBIDDEN_HEADERS):
                msgs.append(f"header {name!r} is not allowed" + (" (the engine sets it)" if name.lower() in FORBIDDEN_HEADERS else " (not a valid header name)"))
                continue
            if name.lower() in seen:
                msgs.append(f"{what} {name!r} is listed twice")
                continue
            seen.add(name.lower())
            if value is None:
                value = ""
            if not isinstance(value, (str, int, float, bool)):
                msgs.append(f"{what} {name!r}: the value must be text")
                continue
            value = str(value) if not isinstance(value, bool) else str(value).lower()
            try:
                t = Template(value)
            except TemplateError as exc:
                msgs.append(f"{what} {name!r}: {exc}")
                continue
            check_names(t, in_fields, params, f"{what} {name!r}", msgs)
            if re.search(r"\benv:", value) and not SECRET_REF_INSIDE.search(value):
                msgs.append(f"{what} {name!r}: “env:” must be followed by a secret name such as env:DFX_SECRET_API_TOKEN")
            if SENSITIVE_NAME.search(name):
                literal = "".join(v for k, v, _ in t.parts if k == "lit")
                literal = SECRET_REF_INSIDE.sub("", literal).replace("Bearer", "").replace("Basic", "").strip()
                if literal and not any(k == "expr" for k, _, _ in t.parts):
                    msgs.append(f"{what} {name!r} holds a credential in plain text: credentials are never stored in a mapping. Use a secret reference such as env:DFX_SECRET_NAME")
            out.append((name, t, r.get("omit_empty") is True))

    def _auth(self, a, msgs):
        self.auth_type, self.auth_key_in, self.auth_key_name = "none", "header", None
        self.auth = {}
        if a is None:
            return
        if not isinstance(a, dict):
            msgs.append("config.auth must be an object")
            return
        t = a.get("type", "none")
        if t not in AUTH_TYPES:
            msgs.append(f"config.auth.type must be one of {AUTH_TYPES}")
            return
        self.auth_type = t

        def secret(key, label):
            v = a.get(key)
            if not isinstance(v, str) or not v.strip():
                msgs.append(f"authentication: {label} is required (a secret reference such as env:DFX_SECRET_API_TOKEN)")
            elif not SECRET_REF.match(v.strip()):
                msgs.append(f"authentication: {label} must be a secret reference such as env:DFX_SECRET_NAME. Credentials are never stored in a mapping; "
                            f"the administrator sets the variable on the server")
            else:
                self.auth[key] = v.strip()

        def plain_or_ref(key, label):
            v = a.get(key)
            if not isinstance(v, str) or not v.strip():
                msgs.append(f"authentication: {label} is required")
            elif v.strip().startswith("env:") and not SECRET_REF.match(v.strip()):
                msgs.append(f"authentication: {label}: “env:” must be followed by a secret name such as env:DFX_SECRET_NAME")
            else:
                self.auth[key] = v.strip()

        if t == "basic":
            plain_or_ref("username", "the user name")
            secret("password", "the password")
        elif t == "bearer":
            secret("token", "the token")
        elif t == "api_key":
            name = a.get("key_name")
            if not isinstance(name, str) or not HEADER_NAME.match(name.strip() if isinstance(name, str) else ""):
                msgs.append("authentication: the API key name is required (the header or query parameter that carries the key)")
            else:
                self.auth_key_name = name.strip()
            self.auth_key_in = a.get("key_in", "header")
            if self.auth_key_in not in ("header", "query"):
                msgs.append("authentication: the API key goes in a header or in the query")
                self.auth_key_in = "header"
            if self.auth_key_name and self.auth_key_in == "header" and self.auth_key_name.lower() in FORBIDDEN_HEADERS:
                msgs.append(f"authentication: {self.auth_key_name!r} cannot be used as the API key header")
            secret("key_value", "the API key")
        elif t == "oauth2":
            url = a.get("token_url")
            if not isinstance(url, str) or not re.match(r"^https?://[^/?#@\s]+", url.strip() if isinstance(url, str) else "", re.I) or "{{" in url:
                msgs.append("authentication: the token URL must be an http(s) address without placeholders")
            else:
                self.auth["token_url"] = url.strip()
            plain_or_ref("client_id", "the client id")
            secret("client_secret", "the client secret")
            if a.get("client_auth", "body") not in ("body", "basic"):
                msgs.append("authentication: client authentication is 'body' or 'basic'")
            for k in ("scope", "audience"):
                if a.get(k) is not None and not isinstance(a.get(k), str):
                    msgs.append(f"authentication: {k} must be text")
            self.auth.update(scope=(a.get("scope") or "").strip(), audience=(a.get("audience") or "").strip(), client_auth=a.get("client_auth", "body"))

    def _body(self, b, method, in_fields, params, msgs):
        self.body_kind, self.body_obj = "none", None
        if b is None:
            return
        if not isinstance(b, dict):
            msgs.append("config.body must be an object")
            return
        fmt = b.get("format", "none")
        if fmt not in BODY_FORMATS:
            msgs.append(f"config.body.format must be one of {BODY_FORMATS}")
            return
        if fmt == "none":
            return
        if method not in ("POST", "PUT", "PATCH"):
            msgs.append(f"a {method} request has no body: set the request body to None (only POST, PUT and PATCH send one)")
            return
        mode = b.get("mode", "mapping")
        if mode not in BODY_MODES or (fmt == "form" and mode != "mapping"):
            msgs.append(f"config.body.mode must be one of {BODY_MODES if fmt == 'json' else ('mapping',)}")
            return
        self.body_kind = fmt
        if mode == "mapping":
            rows = b.get("fields")
            if not isinstance(rows, list) or not rows:
                msgs.append("the request body needs at least one field: add a row, or choose Body: None")
                return
            self.body_obj = MappedBody(rows, in_fields, params, msgs, flat=(fmt == "form"))
        else:
            text = b.get("template")
            if not isinstance(text, str) or not text.strip():
                msgs.append("the request body template is empty")
                return
            try:
                jt = JsonTemplate(text)
            except TemplateError as exc:
                msgs.append(f"request body: {exc}")
                return
            for f in sorted(jt.fields - set(in_fields)):
                msgs.append(f"request body uses unknown field {f!r}")
            for p in sorted(jt.params - set(params)):
                msgs.append(f"request body uses undeclared parameter ${p}")
            self.body_obj = jt

    def _response(self, r, msgs):
        self.records_steps, self.no_records, self.convert_errors, self.accept_status = None, "null_row", "reject", ()
        if not isinstance(r, dict):
            msgs.append("config.response is required: it lists the answer's values to read, as columns [{name, path, type}]")
            return []
        fmt = r.get("format", "json")
        if fmt != "json":
            msgs.append("config.response.format must be 'json' (JSON is the only supported answer format)")
        rec = r.get("records", "")
        if rec not in ("", None, "$"):
            try:
                cp = jsonx.compile_path(rec)
                if not cp.is_definite and not (cp.steps and isinstance(cp.steps[-1], jsonx.Wildcard) and all(not isinstance(s, jsonx.Wildcard) for s in cp.steps[:-1])):
                    raise jsonx.JsonPathError("the records path may contain [*] only at its end")
                self.records_steps = tuple(s for s in cp.steps if not isinstance(s, jsonx.Wildcard))
            except jsonx.JsonPathError as exc:
                msgs.append(f"config.response.records {exc.message}")
        elif rec == "$":
            self.records_steps = ()
        self.no_records = r.get("no_records", "null_row")
        if self.no_records not in NO_RECORDS:
            msgs.append(f"config.response.no_records must be one of {NO_RECORDS}")
        self.convert_errors = r.get("convert_errors", "reject")
        if self.convert_errors not in CONVERT_ERRORS:
            msgs.append(f"config.response.convert_errors must be one of {CONVERT_ERRORS}")
        acc = r.get("accept_status", [])
        if not isinstance(acc, list) or not all(_whole(x, 100, 599) and not 200 <= x < 300 for x in acc):
            msgs.append("config.response.accept_status must be a list of HTTP status codes outside 200-299, for example [404]")
            acc = []
        self.accept_status = tuple(acc)
        raw = r.get("columns")
        if not isinstance(raw, list) or not raw:
            msgs.append("config.response.columns must list the values to read: [{name, path, type}] (use Test API to discover them)")
            return []
        out = []
        for i, col in enumerate(raw, 1):
            if not isinstance(col, dict):
                msgs.append(f"response column #{i} must be an object with a name and a path")
                continue
            name, path = col.get("name"), col.get("path", "")
            if not isinstance(name, str) or not _NAME.match(name):
                msgs.append(f"response column #{i}: the name {name!r} must be letters, digits and underscore, not starting with a digit")
                continue
            if not isinstance(path, str):
                msgs.append(f"response column {name!r}: the path must be text")
                continue
            absolute = path.strip().startswith("$") and path.strip() != ""
            try:
                cp = jsonx.compile_path(path.strip() if path.strip() else "$")
            except jsonx.JsonPathError as exc:
                msgs.append(f"response column {name!r}: path {exc.message}")
                continue
            if not cp.is_definite:
                msgs.append(f"response column {name!r}: the path must name one value (no [*]); to get one row per array element set “Records”")
                continue
            typ = col.get("type", "auto")
            if typ not in jsonx.COLUMN_TYPES:
                msgs.append(f"response column {name!r}: type {typ!r} is not one of {jsonx.COLUMN_TYPES}")
                continue
            for flag in ("include", "required"):
                if flag in col and not isinstance(col[flag], bool):
                    msgs.append(f"response column {name!r}: {flag} must be true or false")
            default = col.get("default")
            if default not in (None, ""):
                try:
                    default = cast_value(str(default), typ if typ != "auto" else "string")
                except ValueError as exc:
                    msgs.append(f"response column {name!r}: default {exc}")
                    default = None
            else:
                default = None
            out.append({"name": name, "path": path, "steps": cp.steps, "absolute": absolute and self.records_steps is not None, "type": typ,
                        "include": col.get("include", True) is not False, "required": col.get("required") is True, "default": default})
        return out

    def _retry(self, r, method, msgs):
        r = {} if r is None else r
        if not isinstance(r, dict):
            msgs.append("config.retry must be an object")
            return RetryPolicy()
        p = RetryPolicy()
        p.max_retries = r.get("max_retries", 0)
        if not _whole(p.max_retries, 0, 10):
            msgs.append("config.retry.max_retries must be a whole number from 0 to 10")
            p.max_retries = 0
        p.delay = r.get("delay_seconds", 1)
        if not _number(p.delay, 0, 3600):
            msgs.append("config.retry.delay_seconds must be a number from 0 to 3600")
            p.delay = 1.0
        p.backoff = r.get("backoff", "exponential")
        if p.backoff not in BACKOFFS:
            msgs.append(f"config.retry.backoff must be one of {BACKOFFS}")
            p.backoff = "exponential"
        p.max_delay = r.get("max_delay_seconds", 60)
        if not _number(p.max_delay, 0, 3600):
            msgs.append("config.retry.max_delay_seconds must be a number from 0 to 3600")
            p.max_delay = 60.0
        st = r.get("statuses", list(DEFAULT_RETRY_STATUSES))
        if not isinstance(st, list) or not all(_whole(x, 100, 599) for x in st):
            msgs.append("config.retry.statuses must be a list of HTTP status codes")
            st = list(DEFAULT_RETRY_STATUSES)
        p.statuses = tuple(st)
        for key in ("on_network", "allow_non_idempotent", "respect_retry_after"):
            if key in r and not isinstance(r[key], bool):
                msgs.append(f"config.retry.{key} must be true or false")
        p.on_network = r.get("on_network", True) is not False
        p.allow_non_idempotent = r.get("allow_non_idempotent") is True
        p.respect_retry_after = r.get("respect_retry_after", True) is not False
        key = r.get("idempotency_key") or ""
        if key and (not isinstance(key, str) or not HEADER_NAME.match(key)):
            msgs.append("config.retry.idempotency_key must be a header name such as Idempotency-Key")
            key = ""
        if key and method in IDEMPOTENT_METHODS:
            key = ""
        p.idempotency_key = key
        p.delay, p.max_delay = float(p.delay), float(p.max_delay)
        return p

    # ================================================================================================ running
    def _sleep(self, seconds):
        self.sleep(seconds)

    def _http(self):
        with self._lock:
            if self.client is None:
                self.client = self.ctx.get("ws_client") or HttpClient(self.policy, max_idle=max(2, self.concurrency))
            return self.client

    def _count(self, **kw):
        with self._lock:
            for k, v in kw.items():
                self.d[k] += v

    def _secret(self, ref):
        with self._lock:
            if ref in self._secret_cache:
                return self._secret_cache[ref]
        try:
            v = resolve_secret(ref)
        except ValueError as exc:
            raise WsConfigError(f"[{self.id}] {exc}") from None
        self.redact.add(v)
        with self._lock:
            self._secret_cache[ref] = v
        return v

    def _text_secrets(self, text):
        if "env:DFX_SECRET_" not in text:
            return text
        try:
            out, found = resolve_refs(text)
        except WsConfigError as exc:
            raise WsConfigError(f"[{self.id}] {exc}") from None
        for f in found:
            self.redact.add(f)
        return out

    def _auth_headers(self, client):
        """(headers, query pairs) of the authentication, for one attempt."""
        t = self.auth_type
        if t == "none":
            return {}, []
        if t == "basic":
            import base64
            user = self._text_secrets(self.auth["username"]) if self.auth["username"].startswith("env:") else self.auth["username"]
            raw = f"{user}:{self._secret(self.auth['password'])}"
            tok = base64.b64encode(raw.encode("utf-8")).decode()
            self.redact.add(tok)
            return {"Authorization": f"Basic {tok}"}, []
        if t == "bearer":
            return {"Authorization": f"Bearer {self._secret(self.auth['token'])}"}, []
        if t == "api_key":
            v = self._secret(self.auth["key_value"])
            return ({self.auth_key_name: v}, []) if self.auth_key_in == "header" else ({}, [(self.auth_key_name, v)])
        with self._lock:
            if self._oauth is None:
                cid = self._text_secrets(self.auth["client_id"]) if self.auth["client_id"].startswith("env:") else self.auth["client_id"]
                self._oauth = OAuth2ClientCredentials(self.auth["token_url"], cid, self._secret(self.auth["client_secret"]), self.auth.get("scope", ""),
                                                      self.auth.get("audience", ""), self.auth.get("client_auth", "body"))
        before = self._oauth.fetches
        token = self._oauth.token(client, self.timeout, self.redact)
        if self._oauth.fetches != before:
            self._count(token_requests=self._oauth.fetches - before)
        return {"Authorization": f"Bearer {token}"}, []

    def _prepare(self, row):
        """Everything about the request that does not change between attempts: (url without credentials, headers, body bytes, sensitive query names)."""
        params = self.ctx.get("params", {})
        try:
            url = self.url_t.text(row, params, encode_data=True)
            pairs = []
            for name, t, omit in self.query_t:
                v = self._text_secrets(t.text(row, params))
                if v == "" and omit:
                    continue
                pairs.append((name, v))
            headers = {}
            for name, t, omit in self.header_t:
                v = self._text_secrets(t.text(row, params))
                if v == "" and omit:
                    continue
                if "\r" in v or "\n" in v:
                    raise RenderError(f"the value of header {name!r} contains a line break")
                try:
                    v.encode("latin-1")
                except UnicodeEncodeError:
                    raise RenderError(f"the value of header {name!r} contains characters that cannot be sent in a header") from None
                headers[name] = v
            body = None
            if self.body_kind != "none":
                doc = self.body_obj.render(row, params)
                if self.body_kind == "json":
                    body = dumps(doc).encode("utf-8")
                    ctype = "application/json"
                else:
                    from urllib.parse import quote, urlencode
                    body = urlencode(doc, quote_via=quote).encode("ascii")
                    ctype = "application/x-www-form-urlencoded"
                if len(body) > MAX_REQUEST_BYTES:
                    raise RenderError(f"the request body is larger than {MAX_REQUEST_BYTES:,} bytes")
                if not any(k.lower() == "content-type" for k in headers):
                    headers["Content-Type"] = ctype
            if not any(k.lower() == "accept" for k in headers):
                headers["Accept"] = "application/json"
            if self.retry.idempotency_key:
                headers[self.retry.idempotency_key] = str(uuid.uuid4())      # one key per row, the same on every attempt
        except RenderError as exc:
            raise _Rejected("WS_REQUEST", f"the request could not be built: {exc}") from None
        return url, pairs, headers, body

    def _final_url(self, url, pairs, extra):
        allp = list(pairs) + list(extra)
        if not allp:
            return url
        from urllib.parse import quote, urlencode
        q = urlencode(allp, quote_via=quote)
        return url + ("&" if "?" in url else "?") + q

    def _snippet(self, resp):
        try:
            text = resp.body[:MAX_SNIPPET * 4].decode("utf-8", "replace")
        except Exception:
            return ""
        text = re.sub(r"\s+", " ", text).strip()
        return self.redact(text[:MAX_SNIPPET] + ("…" if len(text) > MAX_SNIPPET else ""))

    def _decode(self, resp):
        ctype = resp.header("content-type", "") or ""
        m = re.search(r"charset=([\w\-]+)", ctype, re.I)
        enc = m.group(1) if m else "utf-8"
        try:
            return resp.body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            raise _Rejected("WS_BAD_RESPONSE", f"the answer cannot be read as {enc} text") from None

    def _call(self, row):
        """The parsed answer for one input row: (document or None, http status). Raises _Rejected, WsConfigError.
        With cache_identical_requests an identical GET is sent once: a second row (even on another thread) waits for the first answer."""
        url, pairs, headers, body = self._prepare(row)
        if not self.cache_on:
            return self._send(url, pairs, headers, body, None)
        key = (self.method, url, tuple(pairs), tuple(sorted(headers.items())))
        while True:
            with self._lock:
                if key in self._cache:
                    self.d["cache_hits"] += 1
                    return self._cache[key]
                waiting = self._inflight.get(key)
                if waiting is None:
                    self._inflight[key] = threading.Event()
                    break
            waiting.wait()                       # another row is asking for the same thing right now
        try:
            return self._send(url, pairs, headers, body, key)
        finally:
            with self._lock:
                self._inflight.pop(key).set()

    def _send(self, url, pairs, headers, body, key):
        client = self._http()
        shown = redact_url(self._final_url(url, pairs, []))
        auth_pairs_names = {self.auth_key_name} if self.auth_type == "api_key" and self.auth_key_in == "query" else set()

        def attempt():
            if self._limiter:
                self._limiter.wait()
            ah, aq = self._auth_headers(client)
            hdrs = {**headers, **ah}
            return (self.method, self._final_url(url, pairs, aq), hdrs, body, self.timeout, self.max_bytes, self.follow)

        def refresh():
            if self.auth_type == "oauth2" and self._oauth:
                self._oauth.invalidate()
                return True
            return False

        t0 = time.monotonic()
        outcome = execute(client, attempt, self.retry, sleep=self._sleep, on_401=refresh if self.auth_type == "oauth2" else None, redact=self.redact)
        tries = len(outcome.attempts)
        waited = sum(a.waited for a in outcome.attempts)
        self._count(requests_sent=tries, retries=max(0, tries - 1), retry_waited_s=waited, rows_called=1)
        with self._lock:                               # every ATTEMPT is counted (a retried 503 is still a 503 the service gave), not only the last one
            for a in outcome.attempts:
                if a.error:
                    self.d["network_errors"] += 1
                elif a.status is not None:
                    counter = f"http_{a.status // 100}xx"
                    self.d[counter] = self.d.get(counter, 0) + 1
                    self.status_counts[a.status] = self.status_counts.get(a.status, 0) + 1
        if outcome.error is not None:
            exc = outcome.error
            msg = f"{self.method} {shown}: {self.redact(exc.message)}"
            if tries > 1:
                msg += f" (after {tries} attempts)"
            if outcome.gave_up and outcome.gave_up != "retries used up":
                msg += f" ({outcome.gave_up})"
            cat = "timeout" if exc.code == "WS_TIMEOUT" else "blocked" if exc.code == "WS_BLOCKED" else "network"
            raise _Rejected("WS_AUTH" if exc.code == "WS_AUTH" else exc.code, msg, cat)
        resp = outcome.response
        st = resp.status
        ms = resp.elapsed_ms
        with self._lock:
            self.d["bytes_received"] += len(resp.body)
            self.d["total_ms"] += ms
            self.d["slowest_ms"] = max(self.d["slowest_ms"], ms)
        if not (200 <= st < 300 or st in self.accept_status):
            code = "WS_AUTH" if st in (401, 403) else f"WS_HTTP_{st}"
            msg = f"{self.method} {shown}: HTTP {st} {resp.reason}".rstrip()
            snip = self._snippet(resp)
            if snip:
                msg += f" — {snip}"
            if tries > 1:
                msg += f" (after {tries} attempts)"
            if outcome.gave_up and outcome.gave_up != "retries used up":
                msg += f" ({outcome.gave_up})"
            if st in (301, 302, 303, 307, 308) and not self.follow:
                code = "WS_REDIRECT"
                msg = f"{self.method} {shown}: the service redirected the request (HTTP {st}); redirects are not followed unless “Follow redirects” is ticked (GET only)"
            raise _Rejected(code, msg, CATEGORIES.get(st, "server_error" if st >= 500 else "client_error" if st >= 400 else "redirect"), st)
        doc = None
        if st not in self.accept_status and st not in (204, 205) and resp.body.strip():
            text = self._decode(resp)
            try:
                doc = jsonx.parse(text)
            except jsonx.JsonError as exc:
                ctype = (resp.header("content-type", "") or "unknown").split(";")[0][:60]
                raise _Rejected("WS_BAD_RESPONSE", f"{self.method} {shown}: the answer is not valid JSON ({ctype}; {exc.message})", "bad_response", st) from None
        elif st in self.accept_status:
            doc = None
        result = (doc, st)
        if key is not None:
            with self._lock:
                if len(self._cache) < 5000:
                    self._cache[key] = result
        return result

    # ---- reading the answer
    def _records(self, doc):
        if self.records_steps is None:
            return [doc]
        try:
            node = jsonx.resolve_steps(doc, self.records_steps) if self.records_steps else doc
        except jsonx.JsonStructureError as exc:
            raise _Rejected("WS_BAD_RESPONSE", f"the answer does not have the expected structure at the records path ({exc.message})", "bad_response") from None
        if node is jsonx.MISSING or node is None:
            return []
        if isinstance(node, list):
            if len(node) > self.max_records:
                raise _Rejected("WS_TOO_MANY_RECORDS", f"the answer holds {len(node):,} records, more than the limit of {self.max_records:,}", "bad_response")
            return node
        if isinstance(node, dict):
            return [node]
        raise _Rejected("WS_BAD_RESPONSE", "the records path points to a value that is neither an array nor an object", "bad_response")

    def _value(self, doc, rec, col):
        node = doc if col["absolute"] else rec
        try:
            v = jsonx.resolve_steps(node, col["steps"]) if node is not None else jsonx.MISSING
        except jsonx.JsonStructureError as exc:
            raise _Rejected("WS_BAD_RESPONSE", f"column {col['name']}: the answer does not have the expected structure ({exc.message})", "bad_response") from None
        if v is jsonx.MISSING or v is None:
            self._count(missing_values=1)
            if col["default"] is not None:
                return col["default"]
            if col["required"]:
                raise _Rejected("WS_MISSING_FIELD", f"the answer has no value for the required column {col['name']} ({col['path'] or '$'})", "bad_response")
            return None
        try:
            return jsonx.convert(v, col["type"])
        except jsonx.JsonTypeError as exc:
            if self.convert_errors == "null":
                self._count(values_set_to_null=1)
                return None
            raise _Rejected("WS_CONVERSION", f"column {col['name']}: {exc.message}", "bad_response") from None

    def _output_rows(self, row, doc, status):
        """All output rows for one input row, or _Rejected."""
        base = {f: row[f] for f in self.keep}
        if self.status_field:
            base[self.status_field] = status
        if self.error_field:
            base[self.error_field] = None
        empty = {c["name"]: c["default"] for c in self.cols}          # a record that is not there: every value is "missing", so the defaults apply
        if doc is None:
            recs = []
        else:
            recs = self._records(doc)
        out, nulls = [], 0
        for rec in recs:
            if rec is None and self.records_steps is not None:
                nulls += 1
                continue
            new = dict(base)
            for col in self.cols:
                new[col["name"]] = self._value(doc, rec, col)
            out.append(new)
        if nulls:
            self._count(null_elements=nulls)
        if not out:
            self._count(rows_without_records=1)
            if self.no_records == "reject":
                raise _Rejected("WS_NO_RECORDS", "the answer holds no record", "bad_response", status)
            if self.no_records == "null_row":
                out = [{**base, **empty}]
        return out

    def _failed_row(self, row, err):
        base = {f: row[f] for f in self.keep}
        base.update({c["name"]: None for c in self.cols})
        if self.status_field:
            base[self.status_field] = err.status
        if self.error_field:
            base[self.error_field] = f"{err.code}: {err.message}"
        return base

    def _one(self, row):
        """('rows', [rows]) | ('reject', _Rejected). WsConfigError and WebServiceFailure propagate."""
        try:
            doc, status = self._call(row)
            return "rows", self._output_rows(row, doc, status)
        except _Rejected as err:
            if self.on_error == "fail":
                raise WebServiceFailure(f"[{self.id}] {err.code}: {err.message} (on_error is 'fail')") from None
            return "reject", err

    def _executor(self):
        with self._lock:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix=f"ws-{self.id}")
            return self._pool

    def process(self, rows):
        outs, rejected, filtered, ok, generated = [], [], 0, 0, 0
        todo = list(rows)
        results = {}
        if self.preview:                                    # Data Preview: bounded and never a surprise to the service
            callable_rows = []
            for i, row in enumerate(todo):
                if self.method != "GET" and not self.preview_calls:
                    results[i] = ("skipped", None)
                elif self.preview_budget <= 0:
                    results[i] = ("capped", None)
                else:
                    self.preview_budget -= 1
                    callable_rows.append(i)
            if any(v[0] == "skipped" for v in results.values()) and not any("Data Preview" in w for w in self.warnings):
                self.warnings.append(f"Data Preview does not send {self.method} requests (they may change data), so the answer fields are empty here. "
                                     f"Tick “Allow Data Preview to call this service” to send them; a run always sends them.")
            if any(v[0] == "capped" for v in results.values()) and not any("calls the service for the first" in w for w in self.warnings):
                self.warnings.append(f"Data Preview calls the service for the first {PREVIEW_MAX_CALLS} rows only; the later rows are left out of this preview.")
            idx = callable_rows
        else:
            idx = list(range(len(todo)))
        if self.concurrency > 1 and len(idx) > 1:
            futures = [(i, self._executor().submit(self._one, todo[i])) for i in idx]
            try:
                for i, f in futures:
                    results[i] = f.result()
            except BaseException:
                for _, f in futures:
                    f.cancel()
                raise
        else:
            for i in idx:
                results[i] = self._one(todo[i])
        for i, row in enumerate(todo):
            kind, val = results[i]
            if kind == "rows":
                ok += 1
                generated += len(val)
                outs.extend(val)
            elif kind == "skipped":
                ok += 1
                generated += 1
                self._count(not_called_in_preview=1)
                outs.append(self._failed_row(row, _Rejected("WS_NOT_CALLED", "not called in Data Preview")) if self.error_field else
                            self._failed_row(row, _Rejected("WS_NOT_CALLED", "")))
            elif kind == "capped":
                filtered += 1
                self._count(not_called_in_preview=1)
            elif self.on_error == "continue":
                ok += 1
                generated += 1
                self._count(rows_continued=1)
                outs.append(self._failed_row(row, val))
            else:
                rejected.append((row, val.code, val.message, {"category": val.category or "error", "operation": self.method}))
        with self._lock:
            self.d["rows_ok"] += ok
            self.d["rows_generated"] += generated
        return Batch(outs, rejected, filtered)

    def balanced(self, st):
        d = self.d
        return st["rows_in"] == d["rows_ok"] + st["rejected"] + st["filtered"] and st["rows_out"] == d["rows_generated"]

    def cleanup(self):
        """Closes connections and the worker threads (the runner and Data Preview call this however the work ended)."""
        with self._lock:
            pool, self._pool = self._pool, None
            client = self.client if self.client is not None and not self.ctx.get("ws_client") else None
        if pool:
            pool.shutdown(wait=True, cancel_futures=True)
        if client:
            with self._lock:
                self.d["connections_opened"] = client.connections_opened
                self.d["connections_reused"] = client.connections_reused
            client.close()
            self.client = None
        self.d["avg_ms"] = int(self.d["total_ms"] / self.d["requests_sent"]) if self.d["requests_sent"] else 0
        self.d["status_codes"] = ", ".join(f"{k}×{v}" for k, v in sorted(self.status_counts.items()))
        self.d["retry_waited_s"] = round(self.d["retry_waited_s"], 3)

    # ================================================================================================ Test API (designer)
    def test_call(self, row):
        """One real request for the Test API button: no retries, no cache, no pooling afterwards. Returns plain data for the UI."""
        self.retry.max_retries, self.cache_on = 0, False
        t0 = time.monotonic()
        info = {"ok": False, "request": None, "response": None, "error": None}
        try:
            url, pairs, headers, body = self._prepare(row)
            client = self._http()
            ah, aq = self._auth_headers(client)
            sent_headers = {**headers, **ah}
            final = self._final_url(url, pairs, aq)
            info["request"] = {"method": self.method, "url": self.redact(redact_url(final)), "headers": {k: self.redact(v) for k, v in redact_headers(sent_headers).items()},
                               "body": self.redact(body.decode("utf-8", "replace")[:20000]) if body is not None else None}
            resp = client.request(self.method, final, sent_headers, body, self.timeout, self.max_bytes, self.follow, self.redact)
        except _Rejected as err:
            info["error"] = {"code": err.code, "message": err.message}
            return info
        except WsHttpError as exc:
            info["error"] = {"code": exc.code, "message": self.redact(exc.message)}
            return info
        except WsConfigError as exc:
            info["error"] = {"code": "WS_CONFIG", "message": str(exc)}
            return info
        finally:
            self.cleanup()
        info["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
        text = ""
        if resp.body:
            try:
                text = self._decode(resp)
            except _Rejected:
                text = resp.body.decode("utf-8", "replace")
        shown_headers = {k: self.redact(v) for k, v in redact_headers(resp.headers).items() if k in ("content-type", "content-length", "retry-after", "date", "server", "x-request-id", "cache-control")}
        info["response"] = {"status": resp.status, "reason": resp.reason, "headers": shown_headers, "size": len(resp.body), "elapsed_ms": resp.elapsed_ms}
        ok_status = 200 <= resp.status < 300 or resp.status in self.accept_status
        doc, parsed = None, False
        if text.strip():
            try:
                doc, parsed = jsonx.parse(text), True
            except jsonx.JsonError as exc:
                info["response"]["parse_error"] = exc.message
        info["response"]["json"] = parsed
        shown = self.redact(text)
        info["response"]["truncated"] = len(shown) > 200_000
        info["response"]["text"] = shown[:200_000]
        info["ok"] = ok_status
        if not ok_status:
            info["error"] = {"code": f"WS_HTTP_{resp.status}", "message": f"HTTP {resp.status} {resp.reason}".rstrip()}
        if parsed:
            info["doc"] = doc
        return info


def credential_problems(spec):
    """A message when a saved web service node holds a credential in plain text, else None. Needs no graph (it runs on every save, before anything
    is stored), never repeats the value, and is only about credentials: everything else about the node is the validation's job.
    Plain text is refused in: the secret fields of Authentication (password, token, API key, client secret), the value of a header or query
    parameter whose name says it is a credential, and the address itself (a user:password part, or a credential in its query)."""
    for node in (spec.get("nodes") if isinstance(spec, dict) else None) or []:
        if not isinstance(node, dict) or node.get("type") != "web_service":
            continue
        c, nid = node.get("config") if isinstance(node.get("config"), dict) else {}, node.get("id")
        a = c.get("auth") if isinstance(c.get("auth"), dict) else {}
        for key in ("password", "token", "key_value", "client_secret"):
            v = a.get(key)
            if v not in (None, "") and not (isinstance(v, str) and SECRET_REF.match(v.strip())):
                return (f"node {nid}: the {key.replace('_', ' ')} of Authentication is not a secret reference. Credentials are never stored in a mapping: "
                        f"enter a reference such as env:DFX_SECRET_NAME and let the administrator set that variable on the server")
        for what, rows in (("header", c.get("headers")), ("query parameter", c.get("query"))):
            for r in rows if isinstance(rows, list) else []:
                if not isinstance(r, dict) or r.get("enabled") is False or not isinstance(r.get("name"), str) or not SENSITIVE_NAME.search(r["name"]):
                    continue
                v = str(r.get("value") or "")
                literal = SECRET_REF_INSIDE.sub("", re.sub(r"\{\{.*?\}\}", "", v)).replace("Bearer", "").replace("Basic", "").strip()
                if literal and "{{" not in v:
                    return (f"node {nid}: the {what} {r['name']!r} holds a credential in plain text. Credentials are never stored in a mapping: "
                            f"use a secret reference such as env:DFX_SECRET_NAME")
        url = c.get("url") if isinstance(c.get("url"), str) else ""
        lit = re.sub(r"\{\{.*?\}\}", "{{}}", url)
        if re.match(r"^https?://[^/?#]*@", lit, re.I) or any(SENSITIVE_NAME.search(n) and v for n, v in _SECRET_QUERY_IN_URL.findall(lit)) or "env:DFX_SECRET_" in url:
            return f"node {nid}: the address contains a credential. Credentials are never stored in a mapping: use the Authentication section or a secret reference in a header or query parameter"
    return None


def request_inputs(config):
    """(incoming fields, mapping parameters) that the request of a saved web service config uses. Best effort: a part that cannot be read is skipped
    (the lineage analyzer must not fail on a half-edited mapping)."""
    fields, params, c = set(), set(), config or {}

    def add(obj):
        fields.update(obj.fields)
        params.update(obj.params)

    for text in [c.get("url")] + [r.get("value") for key in ("headers", "query") for r in (c.get(key) or []) if isinstance(r, dict) and r.get("enabled") is not False]:
        if isinstance(text, str):
            try:
                add(Template(text))
            except TemplateError:
                pass
    b = c.get("body") if isinstance(c.get("body"), dict) else {}
    if b.get("format") in ("json", "form"):
        if b.get("mode", "mapping") == "template" and isinstance(b.get("template"), str):
            try:
                add(JsonTemplate(b["template"]))
            except TemplateError:
                pass
        else:
            from . import expression as ex
            for r in b.get("fields") or []:
                if not isinstance(r, dict):
                    continue
                if r.get("kind", "field") == "field" and r.get("field"):
                    fields.add(r["field"])
                elif r.get("kind") == "expression":
                    try:
                        ast = ex.parse(r.get("expr"))
                        fields.update(ex.fields_in(ast))
                        params.update(ex.params_in(ast))
                    except ex.ExpressionError:
                        pass
    return fields, params


WEB_SERVICE_OPS = {WebServiceOp.kind: WebServiceOp}
