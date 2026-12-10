"""HTTP client of the Web Service transformation (M33). Standard library only (http.client, ssl, socket): no new dependency.

What it does, and why it is not simply urllib or a third-party client:

  * SSRF GUARD. The server makes requests to addresses a mapping designer typed, so every destination is checked first. Always refused:
    link-local (169.254.0.0/16 holds the cloud metadata services, fe80::/10), multicast, unspecified and reserved addresses. Refused unless the
    operator allows them: loopback and private ranges (10/8, 172.16/12, 192.168/16, fc00::/7, 100.64/10). Operators allow them either
    for everything (DFX_WS_ALLOW_PRIVATE=1) or for named hosts / addresses / networks (DFX_WS_ALLOWED_HOSTS=api.corp.example,10.20.0.0/16).
    The name is resolved ONCE, every answer is checked, and the connection is made to the checked address (the name is still used for the
    Host header and for TLS), so a second DNS answer cannot redirect the request (DNS rebinding).
  * TLS is always verified (system trust store, or SSL_CERT_FILE / the operator's own store). There is no switch to turn verification off.
  * REDIRECTS are not followed unless asked for, and then only for GET / HEAD, at most 5, each hop checked again; credentials are dropped when a
    redirect leaves the host.
  * BOUNDED. A timeout for the whole request, a ceiling on the response size (read in pieces, so a huge answer is never held), a ceiling on
    what a compressed answer may expand to.
  * CONNECTION REUSE. Idle keep-alive connections are kept per destination and closed when the transformation is cleaned up. A connection
    the server already closed is detected BEFORE it is used, so a POST is never sent twice by accident.
  * RETRIES follow HTTP semantics (see RetryPolicy): a request that may have been processed (POST, PATCH) is not repeated unless the mapping
    says it is safe.
  * REDACTION. Secrets never appear in an error message, a log line, a preview or a statistic: the secret values themselves are scrubbed from
    any text this module produces, and URLs are shown without credentials and without the value of sensitive query parameters.
"""
import base64
import gzip
import ipaddress
import os
import re
import select
import socket
import ssl
import threading
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

from .secrets import resolve_secret

IDEMPOTENT_METHODS = ("GET", "HEAD", "PUT", "DELETE", "OPTIONS")      # RFC 9110 section 9.2.2: repeating them has the same effect as sending them once
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
DEFAULT_RETRY_STATUSES = (408, 429, 500, 502, 503, 504)
DEFAULT_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_BYTES_CEILING = 256 * 1024 * 1024
MAX_REDIRECTS = 5
SECRET_REF = re.compile(r"^env:(DFX_SECRET_[A-Z0-9_]{1,64})$")
SECRET_REF_INSIDE = re.compile(r"env:(DFX_SECRET_[A-Z0-9_]{1,64})")
SENSITIVE_NAME = re.compile(r"(token|secret|passw|pwd|api[-_]?key|apikey|auth|signature|credential|session|cookie|^key$|[-_]key$)", re.I)
FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "upgrade", "te", "trailer", "proxy-connection", "keep-alive", "expect"}
HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}$")


class WsHttpError(Exception):
    """One failed HTTP attempt. `code` is a stable reject code; `sent` is False when the request certainly never left this machine
    (so even a POST can be repeated); `transient` says whether trying again can help (a timeout, a refused connection)."""

    def __init__(self, code, message, sent=True, transient=False):
        super().__init__(message)
        self.code, self.message, self.sent, self.transient = code, message, sent, transient


class WsConfigError(Exception):
    """A problem with the SETTINGS found while running (a secret that is not set, an address the operator forbids): it stops the run
    instead of rejecting row after row, because no row can succeed."""


# ----------------------------------------------------------------------------------------------------------------------- policy
@dataclass
class Policy:
    allow_private: bool = False
    allowed_hosts: tuple = ()          # host names, addresses or networks that may be private

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        allow = str(env.get("DFX_WS_ALLOW_PRIVATE", "")).strip().lower() in ("1", "true", "yes", "on")
        hosts = tuple(h.strip().lower() for h in str(env.get("DFX_WS_ALLOWED_HOSTS", "")).split(",") if h.strip())
        return cls(allow, hosts)

    def _listed(self, host, ip):
        for entry in self.allowed_hosts:
            if entry == host.lower():
                return True
            try:
                if "/" in entry:
                    if ip in ipaddress.ip_network(entry, strict=False):
                        return True
                elif ip == ipaddress.ip_address(entry):
                    return True
            except ValueError:
                continue
        return False

    def check(self, host, ip):
        """Raises WsHttpError(WS_BLOCKED) when the request may not go to this address."""
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise WsHttpError("WS_BLOCKED", f"the address of {host} is not allowed (link-local, multicast or reserved addresses, including cloud metadata services, are always refused)", sent=False)
        private = ip.is_loopback or ip.is_private or (isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"))
        if private and not (self.allow_private or self._listed(host, ip)):
            raise WsHttpError("WS_BLOCKED", f"{host} is a private or local address and is not allowed. The administrator can allow it with DFX_WS_ALLOWED_HOSTS "
                                            f"(this host or its network) or DFX_WS_ALLOW_PRIVATE=1", sent=False)


def resolve(host, port, policy):
    """The checked addresses of a host: [(family, ip text)]. Every address the name resolves to must be allowed."""
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        found = [(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, str(ip), ip)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise WsHttpError("WS_CONNECTION", f"the name {host} cannot be resolved", sent=False, transient=True) from None
        found = [(fam, sa[0], ipaddress.ip_address(sa[0].split("%")[0])) for fam, _, _, _, sa in infos]
    if not found:
        raise WsHttpError("WS_CONNECTION", f"the name {host} has no address", sent=False, transient=True)
    for _, _, ip in found:
        policy.check(host, ip)
    return [(fam, text) for fam, text, _ in found]


# ----------------------------------------------------------------------------------------------------------------------- redaction
class Redactor:
    """Removes secret values from any text. Values shorter than 4 characters are not scrubbed (they would damage ordinary text)."""

    def __init__(self):
        self._values = set()
        self._lock = threading.Lock()

    def add(self, value):
        if isinstance(value, str) and len(value) >= 4:
            with self._lock:
                self._values.add(value)
                if value.startswith(("Bearer ", "Basic ")):
                    self._values.add(value.split(" ", 1)[1])

    def __call__(self, text):
        text = "" if text is None else str(text)
        for v in sorted(self._values, key=len, reverse=True):
            if v in text:
                text = text.replace(v, "••••")
        return text


def redact_url(url, extra_names=()):
    """The URL as it may be shown: no user/password part, the value of sensitive query parameters hidden."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "(invalid address)"
    host = parts.hostname or ""
    netloc = f"[{host}]" if ":" in host else host
    if parts.port:
        netloc += f":{parts.port}"
    pairs = [(k, "••••" if SENSITIVE_NAME.search(k) or k in extra_names else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit((parts.scheme, netloc, parts.path, urlencode(pairs, safe="•"), ""))


def redact_headers(headers, extra_names=()):
    return {k: ("••••" if SENSITIVE_NAME.search(k) or k.lower() in extra_names else v) for k, v in headers.items()}


def resolve_refs(text):
    """Replaces every env:DFX_SECRET_NAME in a header or query value by the secret. Returns (text, [secret values]).
    Raises WsConfigError (never showing a value) when the variable is not set."""
    found = []

    def one(m):
        try:
            v = resolve_secret(m.group(0))
        except ValueError as exc:
            raise WsConfigError(str(exc)) from None
        found.append(v)
        return v

    return SECRET_REF_INSIDE.sub(one, text), found


# ----------------------------------------------------------------------------------------------------------------------- connections
class _Pinned:
    """Mixin: connect to a checked address instead of looking the name up again."""
    pin_ip = None

    def _open(self):
        sock = socket.create_connection((self.pin_ip, self.port), self.timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return sock


class PinnedHTTP(_Pinned, HTTPConnection):
    def connect(self):
        self.sock = self._open()


class PinnedHTTPS(_Pinned, HTTPSConnection):
    def connect(self):
        self.sock = self._context.wrap_socket(self._open(), server_hostname=self.host)


def _is_stale(conn):
    """True when the server has closed (or sent something on) an idle connection: it must not be used again."""
    sock = getattr(conn, "sock", None)
    if sock is None:
        return True
    try:
        readable, _, _ = select.select([sock], [], [], 0)
    except (OSError, ValueError):
        return True
    return bool(readable)


@dataclass
class Response:
    status: int
    reason: str
    headers: dict                  # lower-case names
    body: bytes
    elapsed_ms: int
    url: str = ""                  # the address that answered (redacted)

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)


class HttpClient:
    """Sends single requests. Thread-safe: concurrent callers each get their own connection."""

    def __init__(self, policy=None, max_idle=4, user_agent="DataFlowX-WebService/1.0", clock=time.monotonic):
        self.policy = policy or Policy.from_env()
        self.max_idle, self.user_agent, self.clock = max_idle, user_agent, clock
        self._idle, self._lock, self._ctx = {}, threading.Lock(), None
        self.connections_opened = self.connections_reused = 0

    # ---- pool
    def _tls(self):
        if self._ctx is None:
            self._ctx = ssl.create_default_context()      # verifies the certificate chain and the host name
        return self._ctx

    def _take(self, key):
        with self._lock:
            lst = self._idle.get(key, [])
            while lst:
                conn = lst.pop()
                if not _is_stale(conn):
                    self.connections_reused += 1
                    return conn
                conn.close()
        return None

    def _give(self, key, conn):
        with self._lock:
            lst = self._idle.setdefault(key, [])
            if len(lst) < self.max_idle:
                lst.append(conn)
                return
        conn.close()

    def close(self):
        with self._lock:
            conns = [c for lst in self._idle.values() for c in lst]
            self._idle.clear()
        for c in conns:
            try:
                c.close()
            except Exception:
                pass

    def _connect(self, scheme, host, port, timeout):
        fam_ips = resolve(host, port, self.policy)
        last = None
        for _, ip in fam_ips:                                        # the first checked address that accepts the connection
            conn = (PinnedHTTPS(host, port, timeout=timeout, context=self._tls()) if scheme == "https" else PinnedHTTP(host, port, timeout=timeout))
            conn.pin_ip = ip
            try:
                conn.connect()
                self.connections_opened += 1
                return conn
            except (socket.timeout, TimeoutError):
                conn.close()
                last = WsHttpError("WS_TIMEOUT", f"connecting to {host} timed out after {timeout:g} seconds", sent=False, transient=True)
            except ssl.SSLError as exc:
                conn.close()
                raise WsHttpError("WS_CONNECTION", f"the TLS handshake with {host} failed ({exc.__class__.__name__}: {getattr(exc, 'reason', None) or 'certificate or protocol problem'})", sent=False) from None
            except OSError as exc:
                conn.close()
                last = WsHttpError("WS_CONNECTION", f"cannot connect to {host}:{port} ({exc.__class__.__name__})", sent=False, transient=True)
        raise last

    # ---- one request
    def request(self, method, url, headers=None, body=None, timeout=30.0, max_bytes=DEFAULT_MAX_RESPONSE_BYTES, follow_redirects=False, redact=None):
        """Sends one request and reads the whole (bounded) answer. Raises WsHttpError."""
        redact = redact or (lambda t: t)
        t0 = self.clock()
        deadline = t0 + timeout
        hops, headers = 0, dict(headers or {})
        while True:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise WsHttpError("WS_REQUEST", "the address must start with http:// or https:// and name a host", sent=False)
            if parts.username or parts.password:
                raise WsHttpError("WS_REQUEST", "the address must not contain a user name or password: use the Authentication settings", sent=False)
            host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            key = (parts.scheme, host.lower(), port)
            conn = self._take(key)
            if conn is None:
                conn = self._connect(parts.scheme, host, port, max(0.1, deadline - self.clock()))
            sent_headers = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip", **headers}
            try:
                conn.sock.settimeout(max(0.1, deadline - self.clock()))
                conn.putrequest(method, path, skip_host=False, skip_accept_encoding=True)
                for k, v in sent_headers.items():
                    conn.putheader(k, v)
                if body is not None:
                    conn.putheader("Content-Length", str(len(body)))
                conn.endheaders(body if body is not None else None)
                resp = conn.getresponse()
                data, keep = self._read(resp, deadline, max_bytes)
            except (socket.timeout, TimeoutError):
                conn.close()
                raise WsHttpError("WS_TIMEOUT", f"no complete answer within {timeout:g} seconds", transient=True) from None
            except WsHttpError:
                conn.close()
                raise
            except (HTTPException, OSError) as exc:
                conn.close()
                raise WsHttpError("WS_CONNECTION", f"the connection to {host} failed while the request was running ({exc.__class__.__name__})", sent=True, transient=True) from None
            hdrs = {}
            for k, v in resp.getheaders():
                hdrs[k.lower()] = f"{hdrs[k.lower()]}, {v}" if k.lower() in hdrs else v
            if keep and not resp.will_close:
                self._give(key, conn)
            else:
                conn.close()
            status = resp.status
            if status in (301, 302, 303, 307, 308) and follow_redirects and method in ("GET", "HEAD") and "location" in hdrs:
                hops += 1
                if hops > MAX_REDIRECTS:
                    raise WsHttpError("WS_REDIRECT", f"more than {MAX_REDIRECTS} redirects", sent=True)
                nxt = urljoin(url, hdrs["location"])
                if urlsplit(nxt).scheme not in ("http", "https"):
                    raise WsHttpError("WS_REDIRECT", "the service redirected to an address that is not http or https", sent=True)
                if (urlsplit(nxt).hostname or "").lower() != host.lower():       # leaving the host: credentials stay behind
                    headers = {k: v for k, v in headers.items() if not SENSITIVE_NAME.search(k)}
                    nxt = urlunsplit(urlsplit(nxt)._replace(query=""))
                url = nxt
                continue
            return Response(status, resp.reason or "", hdrs, data, int((self.clock() - t0) * 1000), redact(redact_url(url)))

    def _read(self, resp, deadline, max_bytes):
        """The answer's body, in pieces, never more than max_bytes (after decompression too). Returns (bytes, connection reusable)."""
        enc = (resp.getheader("Content-Encoding") or "").lower()
        declared = resp.getheader("Content-Length")
        if declared and declared.isdigit() and int(declared) > max_bytes and enc in ("", "identity"):
            raise WsHttpError("WS_TOO_LARGE", f"the answer is {int(declared):,} bytes, more than the limit of {max_bytes:,}", sent=True)
        chunks, size = [], 0
        while True:
            if self.clock() > deadline:
                raise socket.timeout()
            piece = resp.read(64 * 1024)
            if not piece:
                break
            size += len(piece)
            if size > max_bytes:
                raise WsHttpError("WS_TOO_LARGE", f"the answer is larger than the limit of {max_bytes:,} bytes", sent=True)
            chunks.append(piece)
        raw = b"".join(chunks)
        if enc == "gzip" or enc == "x-gzip":
            try:
                d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                out = d.decompress(raw, max_bytes + 1)
                if len(out) > max_bytes or d.unconsumed_tail:
                    raise WsHttpError("WS_TOO_LARGE", f"the uncompressed answer is larger than the limit of {max_bytes:,} bytes", sent=True)
                raw = out
            except zlib.error:
                raise WsHttpError("WS_BAD_RESPONSE", "the answer is marked as gzip but cannot be decompressed", sent=True) from None
        elif enc not in ("", "identity"):
            raise WsHttpError("WS_BAD_RESPONSE", f"the service used an unsupported content encoding ({enc[:20]})", sent=True)
        return raw, True


# ----------------------------------------------------------------------------------------------------------------------- retries
def retry_after_seconds(value, now=None):
    """Seconds to wait from a Retry-After header (a number of seconds or an HTTP date); None when absent or unreadable."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0, (when - (now or datetime.now(timezone.utc))).total_seconds())
    except (TypeError, ValueError):
        return None


@dataclass
class RetryPolicy:
    """max_retries     further attempts after the first (0 = none), at most 10
    delay          seconds before the first retry                  backoff 'fixed' (the same delay each time) or 'exponential' (doubles)
    max_delay      ceiling for one wait, and the longest Retry-After the transformation is willing to honour
    statuses       HTTP status codes that are worth another attempt (default 408, 429, 500, 502, 503, 504)
    on_network     also retry when the connection failed or timed out
    allow_non_idempotent   permit retries of POST / PATCH (the service might have processed the first request!)
    idempotency_key        a header name: one key is generated per row and sent on every attempt, which makes a repeated POST safe
    respect_retry_after    wait as long as a 429 / 503 answer's Retry-After says (within max_delay)"""
    max_retries: int = 0
    delay: float = 1.0
    backoff: str = "exponential"
    max_delay: float = 60.0
    statuses: tuple = DEFAULT_RETRY_STATUSES
    on_network: bool = True
    allow_non_idempotent: bool = False
    idempotency_key: str = ""
    respect_retry_after: bool = True

    def may_repeat(self, method, request_was_sent):
        """Whether an attempt that FAILED can be repeated for this method."""
        if not request_was_sent:                      # nothing left this machine: repeating cannot duplicate anything
            return True
        return method in IDEMPOTENT_METHODS or self.allow_non_idempotent or bool(self.idempotency_key)

    def wait_for(self, attempt, response=None):
        """Seconds to wait before attempt number attempt+1 (attempt counts from 1); None = the service asked for more than max_delay."""
        base = self.delay * (2 ** (attempt - 1)) if self.backoff == "exponential" else self.delay
        wait = min(base, self.max_delay)
        if response is not None and self.respect_retry_after:
            ra = retry_after_seconds(response.header("retry-after"))
            if ra is not None:
                if ra > self.max_delay:
                    return None
                wait = max(wait, ra)
        return wait


@dataclass
class Attempt:
    status: int = None
    error: str = None
    waited: float = 0.0


@dataclass
class Outcome:
    response: Response = None
    error: WsHttpError = None
    attempts: list = field(default_factory=list)
    gave_up: str = ""                  # why no further attempt was made, when one might have been expected


def execute(client, request, retry, sleep=time.sleep, on_401=None, redact=None):
    """Sends `request` (a callable returning a fresh (method, url, headers, body, timeout, max_bytes, follow_redirects) tuple for each attempt,
    so that tokens can be refreshed) with the retry rules. Returns an Outcome. Never raises for HTTP or network problems."""
    out, attempt, refreshed = Outcome(), 0, False
    while True:
        attempt += 1
        try:
            method, url, headers, body, timeout, max_bytes, follow = request()     # building the attempt can fail too (a token request)
            resp = client.request(method, url, headers, body, timeout, max_bytes, follow, redact)
        except WsHttpError as exc:
            method = locals().get("method") or "GET"
            out.attempts.append(Attempt(error=exc.code))
            out.error, out.response = exc, None
            retriable = (exc.transient and retry.on_network and retry.may_repeat(method, exc.sent))
            if not retriable or attempt > retry.max_retries:
                if retriable:
                    out.gave_up = "retries used up"
                elif exc.transient and retry.max_retries and not retry.may_repeat(method, exc.sent):
                    out.gave_up = f"{method} is not repeated: the service may already have processed it"
                return out
            wait = retry.wait_for(attempt)
            out.attempts[-1].waited = wait
            sleep(wait)
            continue
        out.attempts.append(Attempt(status=resp.status))
        out.response, out.error = resp, None
        if resp.status == 401 and on_401 and not refreshed:        # an expired token: get a new one and repeat once (the request was refused, not processed)
            refreshed = True
            if on_401():
                attempt -= 1
                continue
        if resp.status in retry.statuses and retry.max_retries:
            if attempt > retry.max_retries:
                out.gave_up = "retries used up"
                return out
            if not retry.may_repeat(method, True):
                out.gave_up = f"{method} is not repeated: the service may already have processed it (allow it in the retry settings, or send an idempotency key)"
                return out
            wait = retry.wait_for(attempt, resp)
            if wait is None:
                out.gave_up = f"the service asked to wait longer than the allowed {retry.max_delay:g} seconds (Retry-After)"
                return out
            out.attempts[-1].waited = wait
            sleep(wait)
            continue
        return out


# ----------------------------------------------------------------------------------------------------------------------- authentication
class OAuth2ClientCredentials:
    """OAuth 2.0 client-credentials grant. The token is fetched when first needed, kept until shortly before it expires and fetched again
    after a 401. The token endpoint is reached through the same guarded client (same address policy, same limits)."""

    def __init__(self, token_url, client_id, client_secret, scope="", audience="", client_auth="body", clock=time.time):
        self.token_url, self.client_id, self.client_secret = token_url, client_id, client_secret
        self.scope, self.audience, self.client_auth, self.clock = scope, audience, client_auth, clock
        self._token, self._expires, self._lock = None, 0.0, threading.Lock()
        self.fetches = 0

    def token(self, client, timeout, redact):
        with self._lock:
            if self._token and self.clock() < self._expires - 30:
                return self._token
            form = {"grant_type": "client_credentials"}
            headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
            if self.scope:
                form["scope"] = self.scope
            if self.audience:
                form["audience"] = self.audience
            if self.client_auth == "basic":
                headers["Authorization"] = "Basic " + base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
            else:
                form["client_id"], form["client_secret"] = self.client_id, self.client_secret
            try:
                resp = client.request("POST", self.token_url, headers, urlencode(form).encode(), timeout, 1024 * 1024, False, redact)
            except WsHttpError as exc:
                raise WsHttpError(exc.code, f"OAuth 2.0 token request failed: {exc.message}", sent=exc.sent, transient=exc.transient) from None
            self.fetches += 1
            if resp.status != 200:
                raise WsHttpError("WS_AUTH", f"OAuth 2.0 token request was refused (HTTP {resp.status}); check the token URL, client id and secret", sent=True)
            try:
                import json
                doc = json.loads(resp.body.decode("utf-8"))
                tok = doc["access_token"]
                if not isinstance(tok, str) or not tok:
                    raise ValueError
                expires = float(doc.get("expires_in", 300))
            except (ValueError, KeyError, TypeError):
                raise WsHttpError("WS_AUTH", "OAuth 2.0 token answer has no usable access_token", sent=True) from None
            if hasattr(redact, "add"):
                redact.add(tok)                       # the token itself must never appear in a message
            self._token, self._expires = tok, self.clock() + max(1.0, expires)
            return tok

    def invalidate(self):
        with self._lock:
            self._token = None
