# Web Service transformation (M33)

Calls a REST service for every incoming row and adds values from the JSON answer to the row: node type `web_service`, one input port (`in`), one output
port (`out`). It is an ordinary node of the mapping graph (palette, canvas, links, save / load, validation, Data Preview, run, lineage, run statistics).

    Source -> Web Service -> Expression -> Target

Engine: `engine/ops_webservice.py` (the operator), `engine/ws_http.py` (HTTP client, address policy, retries, redaction, OAuth 2.0),
`engine/ws_template.py` (`{{ expression }}` templates, JSON bodies), `engine/ws_test.py` (Test API and schema discovery). JSON parsing, JSON paths, datatype
conversion and discovery are the existing `engine/jsonx` framework. Panel: `frontend/js/ws_ui.js`, `ws_logic.js`. Standard library only: **no new dependency**.

## Settings (`config`, `config_version` 1)

| Setting | Meaning |
|---|---|
| `method` | `GET` `POST` `PUT` `PATCH` `DELETE` |
| `url` | address template, e.g. `{{$BASE_URL}}/customers/{{CUSTOMER_ID}}`. Values that come from an incoming field are percent-encoded. The host part may use parameters but **not** incoming fields (data must not decide where a request goes) |
| `timeout_seconds` | one attempt, connecting and receiving together (default 30, 1–300) |
| `headers`, `query` | `[{name, value, enabled, omit_empty}]`; values are templates and may contain `env:DFX_SECRET_NAME` |
| `auth` | `none`, `basic`, `bearer`, `api_key`, `oauth2` (below) |
| `body` | `{format: none\|json\|form, mode: mapping\|template, fields, template}`; POST / PUT / PATCH only |
| `response` | `{records, columns[{name, path, type, include, required, default}], no_records, convert_errors, accept_status}` |
| `keep_fields`, `status_field`, `error_field` | which incoming fields pass through (default all); optional HTTP status (integer) and error text fields |
| `on_error` | `reject` (default, the run's `error_policy` decides) · `continue` (keep the row, answer fields NULL, status / error fields filled) · `fail` (stop the run) |
| `retry` | `max_retries` (0–10), `delay_seconds`, `backoff` (`fixed`/`exponential`), `max_delay_seconds`, `statuses`, `on_network`, `respect_retry_after`, `allow_non_idempotent`, `idempotency_key` |
| `concurrency` (1–10), `requests_per_second` | bounded parallelism (output order = input order) and a rate ceiling |
| `max_response_bytes` (10 MB), `max_records` (100 000) | an answer over the limit is refused, never held in memory |
| `follow_redirects`, `cache_identical_requests` | GET only. Redirects: at most 5, each address checked again, credentials dropped when the host changes |
| `preview_calls` | allow Data Preview to send POST / PUT / PATCH / DELETE |

### Placeholders
`{{ expression }}` uses the DataFlowX expression language (fields, `$PARAMETERS`, functions): `{{CUSTOMER_ID}}`, `{{ UPPER(COUNTRY) }}`, `{{$REGION}}`.
Write the two characters `{{` as `{{ '{{' }}`. A JSON template keeps types: `{"id": {{ID}}}` sends a number when ID is a number, `"Customer {{ID}}"` is text.

### Request body
*Mapping*: rows `path ← incoming field | expression | constant` (+ type, skip when empty); the paths build the document (`customer.id`, `items[0].sku`). *Template*: JSON text with
placeholders. *Form*: `application/x-www-form-urlencoded` from mapping rows. `Content-Type` and `Accept` are set for you unless you list them.

### Response
`records` is the path of an array (or object): one output row per element, the incoming fields repeated. Column paths are read from the element; a path starting with `$` is read from the
whole answer (`$.total`). Without `records` the whole answer is one record. Types: `auto string integer decimal float boolean date timestamp`.
`no_records`: `null_row` (default) / `drop` / `reject`. `accept_status: [404]` makes "not found" data instead of an error.

## Authentication and secrets
Credentials are **only** secret references `env:DFX_SECRET_NAME` (the same mechanism and the same variables as connection passwords); the administrator sets the variable on the server.
A plain-text credential is refused by the designer (never copied into the mapping), by validation, and by the server when saving or creating a mapping (HTTP 422, the value is never repeated).
Header and query rows whose name looks like a credential must be a reference too.

* `basic`: `username` (text or reference), `password` · `bearer`: `token` · `api_key`: `key_name`, `key_in` (`header`/`query`), `key_value`
* `oauth2` (client-credentials grant): `token_url`, `client_id`, `client_secret`, `scope`, `audience`, `client_auth` (`body`/`basic`). The token is requested when needed, reused until shortly before it
  expires, and requested again once after a 401. The token request goes through the same guarded client.

Secret values are scrubbed from every message, reject, statistic, preview and Test API result; URLs are shown without credentials and without sensitive query values.

## Safety
* **Address policy** (server side request forgery). Always refused: link-local (incl. cloud metadata 169.254.169.254), multicast, unspecified, reserved. Refused unless the administrator allows them:
  loopback and private ranges. Allow with `DFX_WS_ALLOWED_HOSTS=host,address,network,...` or `DFX_WS_ALLOW_PRIVATE=1` (docker-compose passes `DFX_WS_ALLOWED_HOSTS` through, empty by default).
  The name is resolved once, every answer is checked, the connection goes to the checked address (no DNS rebinding), and each redirect is checked again.
* TLS certificates and host names are **always** verified (system store / `SSL_CERT_FILE`); there is no switch to turn it off.
* **Retry safety.** GET, PUT, DELETE are repeated; POST and PATCH are not, because the service may already have processed them, unless `allow_non_idempotent` is ticked or an `idempotency_key`
  header is configured (one key per row, identical on every attempt). A request that never left the server (refused connection, DNS failure) may always be repeated. 401 on OAuth: one token refresh.
  Delay: fixed or exponential, at most `max_delay_seconds`; `Retry-After` (seconds or date) is honoured; one longer than `max_delay_seconds` ends the retrying.
* **Data Preview** calls GET services for at most 25 rows and **never sends POST / PUT / PATCH / DELETE** unless `preview_calls` is ticked (it says so in the preview warnings). Validation never sends anything. A run always sends every request.
* **Test API** (`POST /api/v1/transformations/web_service/test`, needs `asset.write`, audited as `webservice.test` with method and host only) sends one real request built from the unsaved settings and a sample row. No retries, nothing is saved; anything but GET needs `confirm_unsafe`.

## Reject codes
`WS_REQUEST` (a value for the request could not be worked out) · `WS_BLOCKED` · `WS_CONNECTION` · `WS_TIMEOUT` · `WS_TOO_LARGE` · `WS_REDIRECT` · `WS_AUTH` (401, 403, failed token request) · `WS_HTTP_<status>` ·
`WS_BAD_RESPONSE` · `WS_MISSING_FIELD` · `WS_CONVERSION` · `WS_NO_RECORDS` · `WS_TOO_MANY_RECORDS`. Messages carry the method, the address without credentials, the status and a 200-character snippet of an error answer.
A secret that is not set stops the run (no row could succeed). Statistics (`details`): requests, retries, per-class status counts (every attempt), `status_codes`, bytes, average and slowest time, answers reused, connections opened / reused, token requests.

## Try it
    python3 -m tests.mock_ws_server --port 8089                 # deterministic local service
    DFX_WS_ALLOWED_HOSTS=127.0.0.1 python3 -m engine.cli run samples/m33_webservice_transformation_test.json --data-root samples
The sample mapping `M33_WebService_Transformation_Test` (also in the app's *Create mapping → Sample*) has three branches: a POST with a dynamic payload, a GET with a nested answer where a 404 is data,
and an array answer with several output rows per input row. Its address uses the mapping parameter `WS_BASE_URL` (default `http://127.0.0.1:8089`).
In Docker the mock is not on the backend's loopback: run it on the host with `--host 0.0.0.0`, set `WS_BASE_URL=http://host.docker.internal:8089` and `DFX_WS_ALLOWED_HOSTS=host.docker.internal`.
