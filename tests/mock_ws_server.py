"""A deterministic local REST service for the Web Service transformation (M33): used by the automated tests and by the sample mapping
`M33_WebService_Transformation_Test`, so nothing depends on the internet.

    python3 -m tests.mock_ws_server --port 8089          # runs until Ctrl+C
    from tests.mock_ws_server import MockService          # in a test: with MockService() as svc: svc.url("/customers/C1001")

Customers (the same three as samples/source_files/m33_customers.csv):
    C1001 John  India  VERIFIED        C1002 David USA  PENDING        C1003 Smith UK  VERIFIED        anything else: 404

Endpoints (every request is recorded in service.requests: method, path, query, headers, body):
    GET  /customers/{id}                 {"status":"success","customer":{customer_id, customer_name, country, verification_status}} or 404
    POST /verify                         JSON body {customer_id, customer_name, country} -> same shape; 400 when customer_id is missing, 404 when unknown
    GET  /customers?country=X            {"status":"success","data":{"items":[...]},"total":N}   (array of records)
    GET  /nulls   /sparse   /empty   /html   /badjson   /big   /gzip   /unicode
    ANY  /status/{code}                  answers that status (429 and 503 carry Retry-After: 0)
    GET  /flaky/{key}?fail=N&code=503    answers `code` for the first N calls with this key, then 200
    POST /flaky/{key}?fail=N             the same for POST (to prove a POST is not repeated by accident)
    GET  /slow?delay=S                   waits S seconds, then 200      GET /delay/{ms}   waits that many milliseconds (max_inflight records the parallelism seen)
    GET  /ratelimit?after=N              429 with Retry-After: 1 for the first N calls, then 200
    GET  /secure/basic | /secure/bearer | /secure/apikey | /secure/apikey-query | /secure/oauth    200 only with the right credential, else 401
    POST /oauth/token                    client_credentials grant: client id mock-client, secret mock-secret -> a token that is valid for `expires_in` seconds
    GET  /redirect                       302 to /customers/C1001
Credentials: basic mock-user / mock-pass; bearer mock-token-123; API key mock-key-456 (header X-API-Key, or ?api_key=).
"""
import gzip
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

CUSTOMERS = {
    "C1001": {"customer_id": "C1001", "customer_name": "John", "country": "India", "verification_status": "VERIFIED"},
    "C1002": {"customer_id": "C1002", "customer_name": "David", "country": "USA", "verification_status": "PENDING"},
    "C1003": {"customer_id": "C1003", "customer_name": "Smith", "country": "UK", "verification_status": "VERIFIED"},
}
BASIC = "Basic bW9jay11c2VyOm1vY2stcGFzcw=="          # mock-user:mock-pass
BEARER, API_KEY = "Bearer mock-token-123", "mock-key-456"
OAUTH_CLIENT, OAUTH_SECRET = "mock-client", "mock-secret"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---------------------------------------------------------------- plumbing
    def _send(self, status, body=None, headers=None, raw=None, ctype="application/json"):
        data = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
        self.send_response(status)
        if status not in (204, 304):
            self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _handle(self):
        svc = self.server.service
        parts = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            doc = json.loads(raw) if raw and "json" in (self.headers.get("Content-Type") or "") else None
        except ValueError:
            doc = None
        with svc.lock:
            svc.requests.append({"method": self.command, "path": parts.path, "query": q, "headers": {k.lower(): v for k, v in self.headers.items()},
                                 "body": raw.decode("utf-8", "replace"), "json": doc})
        path = parts.path
        if path.startswith("/status/"):
            code = int(path.split("/")[2])
            extra = {"Retry-After": "0"} if code in (429, 503) else {}
            return self._send(code, None if code in (204, 304) else {"status": "error", "code": code, "message": f"mock answer {code}"}, extra)
        if path.startswith("/flaky/"):
            key = path.split("/")[2]
            with svc.lock:
                svc.counters[key] = svc.counters.get(key, 0) + 1
                seen = svc.counters[key]
            if seen <= int(q.get("fail", "1")):
                code = int(q.get("code", "503"))
                return self._send(code, {"status": "error", "attempt": seen}, {"Retry-After": "0"} if code in (429, 503) else {})
            return self._send(200, {"status": "success", "attempt": seen, "customer": CUSTOMERS["C1001"]})
        if path == "/ratelimit":
            with svc.lock:
                svc.counters["ratelimit"] = svc.counters.get("ratelimit", 0) + 1
                seen = svc.counters["ratelimit"]
            if seen <= int(q.get("after", "1")):
                return self._send(429, {"status": "error", "message": "slow down"}, {"Retry-After": q.get("retry_after", "1")})
            return self._send(200, {"status": "success", "calls": seen})
        if path == "/slow" or path.startswith("/delay/"):
            secs = float(q.get("delay", "1")) if path == "/slow" else int(path.split("/")[2]) / 1000.0
            with svc.lock:
                svc.inflight += 1
                svc.max_inflight = max(svc.max_inflight, svc.inflight)
            try:
                time.sleep(secs)
            finally:
                with svc.lock:
                    svc.inflight -= 1
            return self._send(200, {"status": "success", "v": path.split("/")[-1]})
        if path == "/redirect-metadata":
            return self._send(302, None, {"Location": "http://169.254.169.254/latest/meta-data/"})
        if path == "/redirect-other-host":
            return self._send(302, None, {"Location": f"http://localhost:{svc.port}/customers/C1001"})
        if path == "/redirect":
            return self._send(302, None, {"Location": "/customers/C1001"})
        if path.startswith("/secure/"):
            kind, ok = path.split("/")[2], False
            h = self.headers
            if kind == "basic":
                ok = h.get("Authorization") == BASIC
            elif kind == "bearer":
                ok = h.get("Authorization") == BEARER
            elif kind == "apikey":
                ok = h.get("X-API-Key") == API_KEY
            elif kind == "apikey-query":
                ok = q.get("api_key") == API_KEY
            elif kind == "oauth":
                tok = (h.get("Authorization") or "").replace("Bearer ", "")
                with svc.lock:
                    ok = tok in svc.tokens and svc.tokens[tok] > time.time()
            return self._send(200, {"status": "success", "customer": CUSTOMERS["C1001"]}) if ok else self._send(401, {"status": "error", "message": "unauthorized"}, {"WWW-Authenticate": "Bearer"})
        if path == "/oauth/token" and self.command == "POST":
            form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            cid, sec = form.get("client_id"), form.get("client_secret")
            if (self.headers.get("Authorization") or "").startswith("Basic "):
                import base64
                cid, _, sec = base64.b64decode(self.headers["Authorization"][6:]).decode().partition(":")
            if form.get("grant_type") != "client_credentials" or cid != OAUTH_CLIENT or sec != OAUTH_SECRET:
                return self._send(401, {"error": "invalid_client"})
            with svc.lock:
                svc.counters["tokens"] = svc.counters.get("tokens", 0) + 1
                tok = f"oauth-token-{svc.counters['tokens']}"
                life = svc.token_life
                svc.tokens[tok] = time.time() + life
            return self._send(200, {"access_token": tok, "token_type": "Bearer", "expires_in": life})
        if path.startswith("/customers/") and self.command == "GET":
            cid = path.split("/")[2]
            c = CUSTOMERS.get(cid)
            return self._send(200, {"status": "success", "customer": c}) if c else self._send(404, {"status": "error", "message": f"customer {cid} not found"})
        if path == "/customers" and self.command == "GET":
            items = [c for c in CUSTOMERS.values() if not q.get("country") or c["country"] == q["country"]]
            return self._send(200, {"status": "success", "data": {"items": items}, "total": len(items)})
        if path == "/verify" and self.command == "POST":
            if not isinstance(doc, dict) or not doc.get("customer_id"):
                return self._send(400, {"status": "error", "message": "customer_id is required"})
            c = CUSTOMERS.get(doc["customer_id"])
            return self._send(200, {"status": "success", "customer": c}) if c else self._send(404, {"status": "error", "message": "unknown customer"})
        if path == "/flaky-post":
            return self._send(200, {"status": "success"})
        if path == "/nulls":
            return self._send(200, {"status": "success", "customer": {"customer_id": "C1", "customer_name": None, "country": None, "verification_status": None}})
        if path == "/sparse":
            return self._send(200, {"status": "success", "customer": {"customer_id": "C9"}})
        if path == "/empty":
            return self._send(204)
        if path == "/html":
            return self._send(200, raw=b"<html><body>maintenance</body></html>", ctype="text/html")
        if path == "/badjson":
            return self._send(200, raw=b'{"status": "success", ')
        if path == "/big":
            return self._send(200, raw=json.dumps({"blob": "x" * int(q.get("size", 2_000_000))}).encode())
        if path == "/gzip":
            return self._send(200, raw=gzip.compress(json.dumps({"status": "success", "customer": CUSTOMERS["C1002"]}).encode()), headers={"Content-Encoding": "gzip"})
        if path == "/unicode":
            return self._send(200, raw=json.dumps({"status": "success", "customer": {"customer_name": "Zoë – 李雷", "country": "España"}}, ensure_ascii=False).encode("utf-8"))
        if path == "/types":
            return self._send(200, {"i": 42, "d": 12.50, "b": True, "s": "text", "t": "2026-01-02T03:04:05", "dt": "2026-01-02", "big": 12345678901234567890, "arr": [1, 2], "obj": {"a": 1}})
        if path == "/echo":
            return self._send(200, {"status": "success", "method": self.command, "query": q, "body": doc, "headers": {k.lower(): v for k, v in self.headers.items()}})
        return self._send(404, {"status": "error", "message": "no such endpoint"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _handle


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):      # a client that hangs up early (an oversized answer was refused) is not an error of the mock
        import sys
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class MockService:
    def __init__(self, host="127.0.0.1", port=0, token_life=3600):
        self.requests, self.counters, self.tokens, self.lock, self.token_life = [], {}, {}, threading.Lock(), token_life
        self.inflight = self.max_inflight = 0
        self.httpd = _Server((host, port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.service = self
        self.thread = None

    @property
    def port(self):
        return self.httpd.server_address[1]

    def url(self, path=""):
        return f"http://127.0.0.1:{self.port}{path}"

    def start(self):
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def reset(self):
        with self.lock:
            self.requests.clear()
            self.counters.clear()
            self.tokens.clear()
            self.inflight = self.max_inflight = 0

    def calls(self, path_prefix=""):
        with self.lock:
            return [r for r in self.requests if r["path"].startswith(path_prefix)]

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8089)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    svc = MockService(a.host, a.port).start()
    print(f"mock service on http://{a.host}:{svc.port}  (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        svc.stop()
