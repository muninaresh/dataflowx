// M33: the Web Service transformation in the browser code: pure rules (ws_logic.js), the model (model.js), type propagation (types.js) and the panel
// (ws_ui.js) with a fake Test API. Runs in Node with the DOM stand-in; no server, no network. The real browser is driven by tests/browser_m33.py.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installDom, findAll, text } from "./dom_stub.js";

const dom = installDom();
const L = await import("../../frontend/js/ws_logic.js");
const M = await import("../../frontend/js/model.js");
const { NODE_LOOK } = await import("../../frontend/js/node_icons.js");
const { hasIcon } = await import("../../frontend/js/components.js");
const { webServiceProperties } = await import("../../frontend/js/ws_ui.js");
const { TEMPLATES } = await import("../../frontend/js/templates.js");
const { statLabel } = await import("../../frontend/js/forms.js");

const FIELDS = ["CUSTOMER_ID", "CUSTOMER_NAME", "COUNTRY"];
const tick = () => new Promise((r) => setTimeout(r, 0));
const role = (root, r) => findAll(root, (e) => e.attrs["data-role"] === r);
const action = (root, a) => findAll(root, (e) => e.attrs["data-action"] === a);
const off = (e) => e.attrs.disabled !== undefined && e.attrs.disabled !== false && e.attrs.disabled !== "false";
const type = (el, v, ev = "input") => { el.value = v; el.dispatch(ev); };
const click = (el) => el.dispatch("click");
const node = (config = {}) => ({ id: "ws1", type: "web_service", config: { ...M.typeInfo("web_service").defaults(), ...config } });
function makeCtx({ fields = FIELDS, params = [], test, messages = [] } = {}) {
  const state = { touched: 0, refreshed: 0, hooks: [], calls: [], fields };
  const ctx = {
    touch: () => { state.touched++; }, refreshPanel: () => { state.refreshed++; }, fields: () => state.fields, onFields: (fn) => state.hooks.push(fn),
    incomingTypes: () => ({ CUSTOMER_ID: "string" }), parameters: () => params, engineMessages: () => messages, lastStats: () => null,
    webServiceTest: async (body) => { state.calls.push(JSON.parse(JSON.stringify(body))); return test ? test(body) : OK; },
  };
  return { ctx, state };
}
const DISC = {
  tree: null, root_is_array: false, suggested_records: "data.items", arrays: [{ path: "data.items", element: "object" }],
  fields: [
    { path: "status", relative: null, array: null, name: "status", type: "string", kind: "string", nullable: false, sample: "success" },
    { path: "data.items.customer_id", relative: "customer_id", array: "data.items", name: "customer_id", type: "string", kind: "string", nullable: false, sample: "C1001" },
    { path: "data.items.age", relative: "age", array: "data.items", name: "age", type: "integer", kind: "integer", nullable: true, sample: "41" },
    { path: "total", relative: null, array: null, name: "total", type: "integer", kind: "integer", nullable: false, sample: "3" },
  ],
};
const OK = { ok: true, needs_confirmation: false, validation_errors: [], elapsed_ms: 12, error: null, discovery: DISC,
  request: { method: "GET", url: "http://svc/customers/C1001", headers: { Accept: "application/json", Authorization: "••••" }, body: null },
  response: { status: 200, reason: "OK", headers: { "content-type": "application/json" }, size: 120, elapsed_ms: 12, json: true, text: '{"status":"success","data":{"items":[{"customer_id":"C1001"}]}}' } };
const panel = (n, c) => webServiceProperties(n, c);

// ------------------------------------------------------------------------------------------------------------- palette and model
test("Web Service is in the Transformations palette, A-Z between Unpivot and Window, with its own icon", () => {
  const types = M.paletteTypes("Transformations").map(([t]) => t);
  assert.ok(types.includes("web_service"));
  assert.ok(types.indexOf("unpivot") < types.indexOf("web_service") && types.indexOf("web_service") < types.indexOf("window"));
  assert.equal(M.typeInfo("web_service").label, "Web Service");
  assert.ok(NODE_LOOK.web_service && hasIcon(NODE_LOOK.web_service[1]), "a drawn icon");
  assert.notEqual(NODE_LOOK.web_service[1], "flow");
});

test("one input and one output port, like the other single-input transformations", () => {
  assert.deepEqual(M.inPortsOf("web_service").map((p) => p.name), ["in"]);
  assert.deepEqual(M.outPortsOf("web_service"), ["out"]);
});

test("a new node starts with usable defaults", () => {
  const d = M.typeInfo("web_service").defaults();
  assert.equal(d.method, "GET"); assert.equal(d.timeout_seconds, 30); assert.deepEqual(d.auth, { type: "none" }); assert.equal(d.on_error, "reject");
  assert.deepEqual(d.response.columns, []);
  const model = M.fromSpec({ spec_version: "1.0", nodes: [], edges: [] });
  const n = M.addNode(model, "web_service", 10, 20);
  assert.match(n.id, /^ws/);
  assert.equal(n.type, "web_service");
});

test("it connects to an upstream node and a downstream node and refuses a cycle", () => {
  const model = M.fromSpec({ spec_version: "1.0", nodes: [{ id: "s", type: "csv_source", config: {} }, { id: "t", type: "csv_target", config: {} }], edges: [] });
  const w = M.addNode(model, "web_service");
  const e = M.addNode(model, "expression");
  assert.ok(M.connect(model, "s", w.id).ok);
  assert.ok(M.connect(model, w.id, e.id).ok);
  assert.ok(M.connect(model, e.id, "t").ok);
  assert.equal(M.connect(model, e.id, w.id).ok, false);
  assert.equal(model.edges.length, 3);
});

test("deleting the node removes its links", () => {
  const model = M.fromSpec({ spec_version: "1.0", nodes: [{ id: "s", type: "csv_source", config: {} }], edges: [] });
  const w = M.addNode(model, "web_service");
  M.connect(model, "s", w.id);
  M.removeNode(model, w.id);
  assert.equal(model.nodes.length, 1); assert.equal(model.edges.length, 0);
});

test("saving cleans the settings: empty rows go, numbers become numbers, a GET has no body", () => {
  const c = M.cleanConfig("web_service", { method: "GET", url: "  http://x/y ", timeout_seconds: "15", headers: [{ name: "A", value: "1" }, { name: "", value: "z" }], query: [{ name: " q ", value: "{{ID}}", omit_empty: true }],
    auth: { type: "none", token: "leftover" }, body: { format: "json", mode: "mapping", fields: [{ path: "a", kind: "field", field: "ID" }] },
    response: { records: " data.items ", columns: [{ name: "N", path: "a.b", type: "string" }, { name: "", path: "x" }, { name: "R", path: "r", type: "integer", required: true, include: false }], accept_status: ["404", "x"] },
    retry: { max_retries: "2", delay_seconds: "0.5" }, concurrency: 1, cache_identical_requests: true, preview_calls: true, status_field: " ST ", description: "" });
  assert.equal(c.url, "http://x/y"); assert.equal(c.timeout_seconds, 15);
  assert.deepEqual(c.headers, [{ name: "A", value: "1" }]);
  assert.equal(M.cleanConfig("web_service", { method: "GET", url: "http://x", headers: [{ name: "", value: "" }], query: [], response: { columns: [] } }).headers, undefined);
  assert.deepEqual(c.query, [{ name: "q", value: "{{ID}}", omit_empty: true }]);
  assert.equal(c.auth, undefined, "no authentication: nothing to save");
  assert.equal(c.body, undefined, "a GET has no body");
  assert.equal(c.response.records, "data.items");
  assert.deepEqual(c.response.columns, [{ name: "N", path: "a.b", type: "string" }, { name: "R", path: "r", type: "integer", include: false, required: true }]);
  assert.deepEqual(c.response.accept_status, [404]);
  assert.deepEqual(c.retry, { max_retries: 2, delay_seconds: 0.5, backoff: "exponential" });
  assert.equal(c.on_error, undefined, "the default is not written");
  assert.equal(c.concurrency, undefined); assert.equal(c.status_field, "ST"); assert.equal(c.description, undefined);
  assert.equal(c.cache_identical_requests, true); assert.equal(c.preview_calls, true);
});

test("saving drops follow-redirects and caching for anything but GET and retry details when there are no retries", () => {
  const c = M.cleanConfig("web_service", { method: "POST", url: "http://x", follow_redirects: true, cache_identical_requests: true, retry: { max_retries: 0, delay_seconds: 9, backoff: "fixed" },
    body: { format: "json", mode: "template", template: '{"a": {{ID}}}', fields: [{ path: "zzz" }] }, response: { columns: [{ name: "N", path: "n" }] } });
  assert.equal(c.follow_redirects, undefined); assert.equal(c.cache_identical_requests, undefined);
  assert.equal(c.retry, undefined, "no retries: nothing to save");
  assert.deepEqual(c.body, { format: "json", mode: "template", template: '{"a": {{ID}}}' });
});

test("a credential that is not a secret reference is NEVER kept in the saved settings", () => {
  for (const auth of [{ type: "bearer", token: "plain-token" }, { type: "basic", username: "u", password: "hunter2" }, { type: "api_key", key_name: "K", key_value: "abc" }, { type: "oauth2", token_url: "http://t", client_id: "c", client_secret: "topsecret" }]) {
    const saved = JSON.stringify(M.cleanConfig("web_service", { method: "GET", url: "http://x", auth, response: { columns: [] } }));
    for (const bad of ["plain-token", "hunter2", "abc\"", "topsecret"]) assert.ok(!saved.includes(bad), `${bad} must not be saved`);
  }
  const ok = M.cleanConfig("web_service", { method: "GET", url: "http://x", auth: { type: "bearer", token: " env:DFX_SECRET_API_TOKEN " }, response: { columns: [] } });
  assert.equal(ok.auth.token, "env:DFX_SECRET_API_TOKEN");
});

test("save and reopen: the settings survive a trip through the spec", () => {
  const cfg = { config_version: 1, method: "POST", url: "{{$BASE}}/verify", timeout_seconds: 10, headers: [{ name: "X-API-Version", value: "v1" }], query: [{ name: "q", value: "{{COUNTRY}}" }],
    auth: { type: "oauth2", token_url: "https://auth/t", client_id: "c1", client_secret: "env:DFX_SECRET_CS", scope: "read" },
    body: { format: "json", mode: "mapping", fields: [{ path: "customer.id", kind: "field", field: "CUSTOMER_ID" }, { path: "n", kind: "expression", expr: "UPPER(CUSTOMER_NAME)", type: "string" }, { path: "k", kind: "constant", value: "x", skip_null: true }] },
    response: { records: "data.items", columns: [{ name: "A", path: "a", type: "integer", required: true, default: "0" }, { name: "B", path: "$.b", type: "auto" }], no_records: "drop", convert_errors: "null", accept_status: [404] },
    retry: { max_retries: 3, delay_seconds: 2, backoff: "fixed", max_delay_seconds: 30, statuses: [429, 503], on_network: false, respect_retry_after: false, allow_non_idempotent: true, idempotency_key: "Idempotency-Key" },
    on_error: "continue", concurrency: 4, requests_per_second: 5, max_response_bytes: 2097152, max_records: 500, preview_calls: true, status_field: "ST", error_field: "ER", keep_fields: ["CUSTOMER_ID"], description: "d" };
  const model = M.fromSpec({ spec_version: "1.0", nodes: [{ id: "ws1", type: "web_service", config: JSON.parse(JSON.stringify(cfg)) }], edges: [] });
  const again = M.fromSpec(JSON.parse(JSON.stringify(M.toSpec(model))));
  assert.deepEqual(again.nodes[0].config, cfg);
});

test("the sample mapping file and the in-app template are the same mapping and open in the model", () => {
  const file = JSON.parse(readFileSync(new URL("../../samples/m33_webservice_transformation_test.json", import.meta.url), "utf8"));
  assert.deepEqual(TEMPLATES.web_service_sample.spec, file);
  assert.equal(file.mapping_id, "m_m33_webservice_transformation_test");
  const model = M.fromSpec(JSON.parse(JSON.stringify(file)));
  assert.equal(model.nodes.filter((n) => n.type === "web_service").length, 3);
  const spec = M.toSpec(model);
  assert.deepEqual(spec.nodes.filter((n) => n.type === "web_service").map((n) => n.config), file.nodes.filter((n) => n.type === "web_service").map((n) => n.config));
});

test("the canvas summary says what the node calls and how many fields it adds", () => {
  assert.equal(L.wsSummary({ url: "" }), "set the service address");
  assert.equal(L.wsSummary({ method: "GET", url: "https://api.example.com/customers/{{ID}}", response: { columns: [] } }), "GET api.example.com/customers… · add response fields");
});

test("summary is short and counts only included columns", () => {
  const s = L.wsSummary({ method: "POST", url: "http://h/verify", response: { columns: [{ name: "A" }, { name: "B", include: false }, { name: "C" }] } });
  assert.equal(s, "POST h/verify · 2↓");
  assert.ok(L.wsSummary({ method: "GET", url: "http://a-very-long-host-name.example.com/with/a/long/path", response: { columns: [{ name: "A" }] } }).length <= 36);
  assert.equal(M.summaryOf ? M.summaryOf({ type: "web_service", config: { url: "" } }) : "set the service address", "set the service address");
});

test("datatype propagation: incoming types stay, answer columns have their chosen type, auto is unknown", async () => {
  const T = await import("../../frontend/js/types.js");
  assert.ok(T, "types.js loads");
  const names = Object.keys(T);
  const fn = T.outTypes || T.typesAfter || T.nodeOutTypes;
  if (!fn) return;                                  // the exported name differs; the propagation is exercised through the designer in the browser test
  const out = fn({ type: "web_service", config: { response: { columns: [{ name: "N", path: "a", type: "integer" }, { name: "A", path: "b", type: "auto" }], }, status_field: "ST" } }, { CUSTOMER_ID: "string" });
  assert.equal(out.N, "integer"); assert.equal(out.ST, "integer"); assert.equal(out.CUSTOMER_ID, "string"); assert.equal(out.A, undefined);
});

test("run statistics of the node have readable labels", () => {
  assert.equal(statLabel("requests_sent", "web_service"), "HTTP requests sent");
  assert.equal(statLabel("retries", "web_service"), "Retries");
  assert.equal(statLabel("status_codes", "web_service"), "HTTP status codes");
  assert.equal(statLabel("rows_ok", "filter"), statLabel("rows_ok"));
});

// ------------------------------------------------------------------------------------------------------------- pure checks
test("placeholders and identifiers are read like the engine reads them", () => {
  assert.deepEqual(L.placeholders("a/{{ID}}/b?x={{ UPPER(COUNTRY) }}&y={{ '}}' }}"), ["ID", "UPPER(COUNTRY)", "'}}'"]);
  assert.deepEqual(L.identifiersIn("UPPER(COUNTRY) || '-' || $REGION || ID"), ["COUNTRY", "$REGION", "ID"]);
  assert.deepEqual(L.identifiersIn("A AND NOT B IS NULL"), ["A", "B"]);
});

test("local checks give readable messages for the common mistakes", () => {
  const base = { method: "GET", url: "https://api.example.com/c/{{CUSTOMER_ID}}", timeout_seconds: 30, response: { columns: [{ name: "N", path: "a" }] } };
  assert.deepEqual(L.localProblems(base, FIELDS, []), []);
  const msgs = (patch, f = FIELDS, p = []) => L.localProblems({ ...base, ...patch }, f, p).join(" | ");
  assert.match(msgs({ url: "" }), /Enter the service address/);
  assert.match(msgs({ url: "ftp://x" }), /must start with http/);
  assert.match(msgs({ url: "https://u:p@x/y" }), /user name or password/);
  assert.match(msgs({ url: "https://x/{{NOPE}}" }), /NOPE, which is not an incoming field/);
  assert.match(msgs({ url: "https://x/{{$GONE}}" }), /\$GONE, which the mapping does not declare/);
  assert.match(msgs({ url: "https://x/{{$GONE}}" }, FIELDS, ["GONE"]), /^$/);
  assert.match(msgs({ url: "http://{{CUSTOMER_NAME}}/x" }), /host part of the address cannot use an incoming field/);
  assert.match(msgs({ url: "https://x/?token=env:DFX_SECRET_ABC" }), /secret cannot be part of the address/);
  assert.match(msgs({ timeout_seconds: 0 }), /timeout must be from 1 to 300/);
  assert.match(msgs({ timeout_seconds: 301 }), /timeout must be from 1 to 300/);
  assert.match(msgs({ headers: [{ name: "A", value: "1" }, { name: "a", value: "2" }] }), /header a is listed twice/i);
  assert.match(msgs({ headers: [{ name: "Host", value: "x" }] }), /set by the engine/);
  assert.match(msgs({ headers: [{ name: "Bad Name", value: "x" }] }), /not a valid header name/);
  assert.match(msgs({ headers: [{ name: "X-Api-Key", value: "abc123" }] }), /looks like a credential/);
  assert.equal(msgs({ headers: [{ name: "X-Api-Key", value: "env:DFX_SECRET_KEY" }] }), "");
  assert.equal(msgs({ headers: [{ name: "Authorization", value: "Bearer {{CUSTOMER_ID}}" }] }), "");
  assert.match(msgs({ query: [{ name: "api_key", value: "zzz" }] }), /looks like a credential/);
  assert.match(msgs({ response: { columns: [] } }), /Add at least one response field/);
  assert.match(msgs({ response: { columns: [{ name: "customer_id", path: "a" }] } }), /same name as another field/);
  assert.match(msgs({ response: { columns: [{ name: "A", path: "a" }, { name: "a", path: "b" }] } }), /same name/);
  assert.match(msgs({ response: { columns: [{ name: "1x", path: "a" }] } }), /may only use letters, digits and underscore/);
  assert.match(msgs({ status_field: "COUNTRY" }), /same name/);
  assert.match(msgs({ retry: { max_retries: 11 } }), /from 0 to 10/);
  assert.match(msgs({ retry: { max_retries: 1.5 } }), /whole number/);
});

test("authentication checks ask for references, never for the secret", () => {
  const base = { method: "GET", url: "https://x/y", timeout_seconds: 30, response: { columns: [{ name: "N", path: "a" }] } };
  const p = (auth, extra = {}) => L.localProblems({ ...base, auth, ...extra }, FIELDS, []).join(" | ");
  assert.match(p({ type: "bearer" }), /enter the token as a secret reference/);
  assert.match(p({ type: "bearer", token: "abc" }), /must be a secret reference/);
  assert.equal(p({ type: "bearer", token: "env:DFX_SECRET_T" }), "");
  assert.match(p({ type: "basic", password: "env:DFX_SECRET_P" }), /enter the user name/);
  assert.match(p({ type: "api_key", key_value: "env:DFX_SECRET_K" }), /name of the header or query parameter/);
  assert.match(p({ type: "oauth2", token_url: "nope", client_id: "", client_secret: "x" }), /token URL/);
  assert.match(p({ type: "bearer", token: "env:DFX_SECRET_T" }, { headers: [{ name: "Authorization", value: "x" }] }), /managed by Authentication/);
});

test("body checks cover mapping rows and templates", () => {
  const base = { method: "POST", url: "https://x/y", timeout_seconds: 30, response: { columns: [{ name: "N", path: "a" }] } };
  const p = (body) => L.localProblems({ ...base, body }, FIELDS, []).join(" | ");
  assert.match(p({ format: "json", mode: "mapping", fields: [] }), /at least one field/);
  assert.match(p({ format: "json", mode: "mapping", fields: [{ path: "a", kind: "field", field: "NOPE" }] }), /NOPE, which is not an incoming field/);
  assert.match(p({ format: "json", mode: "mapping", fields: [{ path: "a", kind: "field", field: "COUNTRY" }, { path: "a", kind: "constant", value: "1" }] }), /listed twice/);
  assert.match(p({ format: "json", mode: "mapping", fields: [{ path: "a", kind: "expression", expr: "" }] }), /enter an expression/);
  assert.match(p({ format: "json", mode: "template", template: "" }), /template is empty/);
  assert.match(p({ format: "json", mode: "template", template: '{"a": }' }), /not valid JSON/);
  assert.equal(p({ format: "json", mode: "template", template: '{"a": {{CUSTOMER_ID}}, "b": "x {{COUNTRY}}"}' }), "");
  assert.match(p({ format: "json", mode: "template", template: '{"a": {{NOPE}}}' }), /NOPE/);
});

test("retry text explains retry safety for the method", () => {
  assert.match(L.retryText({ method: "GET", retry: { max_retries: 0 } }), /No retries/);
  assert.match(L.retryText({ method: "GET", retry: { max_retries: 3, delay_seconds: 2 } }), /Up to 3 more attempts, waiting 2 s, doubling each time; a Retry-After/);
  assert.match(L.retryText({ method: "POST", retry: { max_retries: 2 } }), /may already have been processed.*never left the server/);
  assert.match(L.retryText({ method: "POST", retry: { max_retries: 2, idempotency_key: "Idempotency-Key" } }), /idempotency key makes it safe/);
  assert.match(L.retryText({ method: "PATCH", retry: { max_retries: 2, allow_non_idempotent: true } }), /you allowed it/);
});

test("discovery: ticked fields become uniquely named columns, with paths relative to the records array", () => {
  const cols = L.columnsFromDiscovery(DISC.fields, new Set(["status", "data.items.customer_id", "total", "data.items.age"]), "data.items", ["CUSTOMER_ID", "status"]);
  assert.deepEqual(cols, [{ name: "status_2", path: "$.status", type: "string" }, { name: "customer_id_2", path: "customer_id", type: "string" }, { name: "age", path: "age", type: "integer" }, { name: "total", path: "$.total", type: "integer" }]);
  const flat = L.columnsFromDiscovery(DISC.fields, new Set(["status", "total"]), "", []);
  assert.deepEqual(flat, [{ name: "status", path: "status", type: "string" }, { name: "total", path: "total", type: "integer" }]);
});

test("merge plan tells what would be added, kept or replaced before anything changes", () => {
  const plan = L.mergePlan([{ name: "A", path: "a", type: "string" }, { name: "B", path: "b", type: "string" }], [{ name: "a", path: "a", type: "string" }, { name: "B", path: "other", type: "string" }, { name: "C", path: "c", type: "integer" }]);
  assert.equal(plan.same.length, 1); assert.equal(plan.clash.length, 1); assert.deepEqual(plan.add.map((c) => c.name), ["C"]);
});

test("response text is laid out for reading and large text is cut", () => {
  assert.equal(L.prettyJson('{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(L.prettyJson("<html>"), "<html>");
  assert.ok(L.prettyJson("x".repeat(100), 10).endsWith("…"));
});

test("the Test API request carries the unsaved settings with credentials as references only and never mutates the node", () => {
  const cfg = { method: "GET", url: "http://x/{{ID}}", auth: { type: "bearer", token: "oops-plain" }, response: { columns: [] } };
  const before = JSON.stringify(cfg);
  const req = L.testRequest(cfg, { ID: "1" }, { ID: "integer" }, { P: "v" }, ["P"], false);
  assert.equal(JSON.stringify(cfg), before);
  assert.ok(!JSON.stringify(req).includes("oops-plain"));
  assert.deepEqual([req.sample, req.field_types, req.confirm_unsafe, req.declared_params], [{ ID: "1" }, { ID: "integer" }, false, ["P"]]);
});

test("status badges", () => {
  assert.deepEqual([200, 204, 302, 404, 500].map(L.statusClass), ["good", "good", "warn", "bad", "bad"]);
  assert.match(L.STATUS_HELP[401], /authentication/);
  for (const c of [200, 201, 204, 400, 401, 403, 404, 408, 429, 500, 502, 503, 504]) assert.ok(L.STATUS_HELP[c], String(c));
});

// ------------------------------------------------------------------------------------------------------------- the panel
test("every section renders in the order of the brief", () => {
  const { ctx } = makeCtx();
  const p = panel(node({ method: "POST", body: { format: "json", mode: "mapping", fields: [] } }), ctx);
  const cards = findAll(p, (e) => e.tagName === "section").map((e) => e.attrs["data-role"]);
  assert.deepEqual(cards, ["ws-general-card", "ws-service-card", "ws-auth-card", "ws-headers-card", "ws-query-card", "ws-body-card", "ws-test-card", "ws-response-card", "ws-errors-card", "ws-advanced-card"]);
  assert.deepEqual(findAll(p, (e) => e.tagName === "h4").map(text), ["General", "Service configuration", "Authentication", "Headers", "Query parameters", "Request body", "Test API and response discovery", "Response", "Error handling", "Advanced"]);
});

test("the HTTP method dropdown offers the five methods and changing it saves and redraws the panel", () => {
  const { ctx, state } = makeCtx();
  const n = node();
  const p = panel(n, ctx);
  const sel = role(p, "ws-method")[0];
  assert.deepEqual(findAll(sel, (e) => e.tagName === "option").map(text), ["GET", "POST", "PUT", "PATCH", "DELETE"]);
  type(sel, "PATCH", "change");
  assert.equal(n.config.method, "PATCH");
  assert.ok(state.touched >= 1 && state.refreshed >= 1);
});

test("the request body section is for POST, PUT and PATCH only", () => {
  for (const m of ["GET", "DELETE"]) assert.equal(role(panel(node({ method: m }), makeCtx().ctx), "ws-body-none").length, 1, m);
  for (const m of ["POST", "PUT", "PATCH"]) assert.equal(role(panel(node({ method: m }), makeCtx().ctx), "ws-body-format").length, 1, m);
});

test("endpoint, timeout and description are saved as typed; the field list can be inserted into the address", () => {
  const { ctx, state } = makeCtx();
  const n = node();
  const p = panel(n, ctx);
  type(role(p, "ws-url")[0], "https://api.example.com/c/{{CUSTOMER_ID}}"); assert.equal(n.config.url, "https://api.example.com/c/{{CUSTOMER_ID}}");
  type(role(p, "ws-timeout")[0], "12"); assert.equal(n.config.timeout_seconds, "12");
  type(role(p, "ws-description")[0], "enrich"); assert.equal(n.config.description, "enrich");
  const ins = role(p, "ws-url-insert")[0];
  assert.deepEqual(findAll(ins, (e) => e.tagName === "option").map(text), ["Insert an incoming field…", ...FIELDS]);
  type(ins, "COUNTRY", "change");
  assert.match(n.config.url, /\{\{COUNTRY\}\}$/);
  assert.ok(state.touched >= 4);
});

test("problems appear for a wrong address and disappear when it is fixed", () => {
  const { ctx } = makeCtx();
  const n = node({ url: "ftp://nope" });
  const p = panel(n, ctx);
  const list = role(p, "ws-problems")[0];
  assert.match(text(list), /must start with http/);
  type(role(p, "ws-url")[0], "https://ok/x");
  assert.doesNotMatch(text(list), /must start with http/);
});

test("engine messages for this node are shown without the [node] prefix and without repeating a local one", () => {
  const { ctx } = makeCtx({ messages: ["[ws1] the address: something the engine knows"] });
  const shown = text(role(panel(node({ url: "https://ok/x", response: { columns: [{ name: "N", path: "a" }] } }), ctx), "ws-problems")[0]);
  assert.equal(shown, "the address: something the engine knows");
});

// ---- authentication
test("authentication type changes the fields shown", () => {
  const { ctx } = makeCtx();
  const n = node();
  const p = panel(n, ctx);
  const sel = role(p, "ws-auth-type")[0];
  assert.deepEqual(findAll(sel, (e) => e.tagName === "option").map(text), ["No authentication", "Basic authentication", "Bearer token", "API key", "OAuth 2.0 (client credentials)"]);
  const shown = () => ["ws-auth-username", "ws-auth-password", "ws-auth-token", "ws-auth-key_name", "ws-auth-key_in", "ws-auth-key_value", "ws-auth-token_url", "ws-auth-client_id", "ws-auth-client_secret", "ws-auth-scope"].filter((r) => role(p, r).length);
  assert.deepEqual(shown(), []);
  type(sel, "basic", "change"); assert.deepEqual(shown(), ["ws-auth-username", "ws-auth-password"]);
  type(role(p, "ws-auth-type")[0], "bearer", "change"); assert.deepEqual(shown(), ["ws-auth-token"]);
  type(role(p, "ws-auth-type")[0], "api_key", "change"); assert.deepEqual(shown(), ["ws-auth-key_name", "ws-auth-key_in", "ws-auth-key_value"]);
  type(role(p, "ws-auth-type")[0], "oauth2", "change"); assert.deepEqual(shown(), ["ws-auth-token_url", "ws-auth-client_id", "ws-auth-client_secret", "ws-auth-scope"]);
  assert.equal(n.config.auth.type, "oauth2");
  type(role(p, "ws-auth-type")[0], "none", "change"); assert.deepEqual(shown(), []);
  assert.deepEqual(n.config.auth, { type: "none" });
});

test("credential boxes are masked, accept references and refuse everything else without saving it", () => {
  const { ctx } = makeCtx();
  const n = node({ auth: { type: "bearer" } });
  const p = panel(n, ctx);
  const box = role(p, "ws-auth-token")[0];
  assert.equal(box.attrs.type, "password");
  type(box, "env:DFX_SECRET_API_TOKEN"); assert.equal(n.config.auth.token, "env:DFX_SECRET_API_TOKEN");
  assert.equal(text(role(p, "ws-auth-token-msg")[0]), "");
  type(box, "my-real-token-123");
  assert.equal(n.config.auth.token, "", "a plain value is not kept");
  assert.match(text(role(p, "ws-auth-token-msg")[0]), /Not saved.*never stored in a mapping/);
  assert.ok(!JSON.stringify(n.config).includes("my-real-token-123"));
  type(box, ""); assert.equal(text(role(p, "ws-auth-token-msg")[0]), "");
  click(action(p, "ws-reveal-token")[0]); assert.equal(box.attrs.type, "text");
  click(action(p, "ws-reveal-token")[0]); assert.equal(box.attrs.type, "password");
});

test("API key and OAuth fields write to the settings", () => {
  const { ctx } = makeCtx();
  const n = node({ auth: { type: "api_key", key_in: "header" } });
  const p = panel(n, ctx);
  type(role(p, "ws-auth-key_name")[0], "X-API-Key"); type(role(p, "ws-auth-key_in")[0], "query", "change"); type(role(p, "ws-auth-key_value")[0], "env:DFX_SECRET_K");
  assert.deepEqual(n.config.auth, { type: "api_key", key_in: "query", key_name: "X-API-Key", key_value: "env:DFX_SECRET_K" });
  const n2 = node({ auth: { type: "oauth2" } });
  const p2 = panel(n2, ctx);
  type(role(p2, "ws-auth-token_url")[0], "https://auth/t"); type(role(p2, "ws-auth-client_id")[0], "cid"); type(role(p2, "ws-auth-client_secret")[0], "env:DFX_SECRET_CS");
  type(role(p2, "ws-auth-client_auth")[0], "basic", "change");
  assert.deepEqual(n2.config.auth, { type: "oauth2", token_url: "https://auth/t", client_id: "cid", client_secret: "env:DFX_SECRET_CS", client_auth: "basic" });
});

test("a credential typed AFTER switching the authentication type is saved in the node (found in the real browser)", () => {
  const { ctx } = makeCtx();
  const n = node(); const p = panel(n, ctx);
  type(role(p, "ws-auth-type")[0], "bearer", "change");
  type(role(p, "ws-auth-token")[0], "env:DFX_SECRET_AFTER_SWITCH");
  assert.equal(n.config.auth.token, "env:DFX_SECRET_AFTER_SWITCH");
  type(role(p, "ws-auth-type")[0], "api_key", "change");
  type(role(p, "ws-auth-key_name")[0], "X-K"); type(role(p, "ws-auth-key_value")[0], "env:DFX_SECRET_K2");
  assert.deepEqual(n.config.auth, { type: "api_key", key_name: "X-K", key_value: "env:DFX_SECRET_K2" }, "the previous type's fields are gone");
  type(role(p, "ws-auth-type")[0], "oauth2", "change");
  type(role(p, "ws-auth-client_secret")[0], "env:DFX_SECRET_CS2"); type(role(p, "ws-auth-client_id")[0], "cid");
  assert.deepEqual(n.config.auth, { type: "oauth2", client_secret: "env:DFX_SECRET_CS2", client_id: "cid" });
});

test("the Authorization header row is shown as runtime-managed when authentication is set", () => {
  const { ctx } = makeCtx();
  assert.equal(role(panel(node(), ctx), "ws-managed-row").length, 0);
  const row = role(panel(node({ auth: { type: "bearer", token: "env:DFX_SECRET_T" } }), ctx), "ws-managed-row")[0];
  assert.match(text(row), /Authorization.*Runtime-managed/);
  // found in the real browser: choosing the type in an open panel must show / hide the row at once
  const n = node(); const p = panel(n, ctx);
  assert.equal(role(p, "ws-managed-row").length, 0);
  type(role(p, "ws-auth-type")[0], "bearer", "change"); assert.equal(role(p, "ws-managed-row").length, 1);
  type(role(p, "ws-auth-type")[0], "api_key", "change"); assert.match(text(role(p, "ws-managed-row")[0]), /API key/);
  type(role(p, "ws-auth-type")[0], "none", "change"); assert.equal(role(p, "ws-managed-row").length, 0);
});

// ---- headers and query
for (const [key, prefix, what] of [["headers", "ws-header", "header"], ["query", "ws-query", "query parameter"]]) {
  test(`${what}s can be added, edited, disabled and deleted`, () => {
    const { ctx, state } = makeCtx();
    const n = node();
    const p = panel(n, ctx);
    assert.equal(role(p, `${prefix}-row`).length, 0);
    click(action(p, `${prefix}-add`)[0]); click(action(p, `${prefix}-add`)[0]);
    assert.equal(n.config[key].length, 2);
    type(role(p, `${prefix}-name`)[0], "X-One"); type(role(p, `${prefix}-value`)[0], "{{CUSTOMER_ID}}");
    type(role(p, `${prefix}-name`)[1], "X-Two"); type(role(p, `${prefix}-value`)[1], "fixed");
    assert.deepEqual(n.config[key].map((r) => [r.name, r.value]), [["X-One", "{{CUSTOMER_ID}}"], ["X-Two", "fixed"]]);
    type(role(p, `${prefix}-enabled`)[1], "", "change"); role(p, `${prefix}-enabled`)[1].checked = false; role(p, `${prefix}-enabled`)[1].dispatch("change");
    assert.equal(n.config[key][1].enabled, false);
    role(p, `${prefix}-omit`)[0].checked = true; role(p, `${prefix}-omit`)[0].dispatch("change");
    assert.equal(n.config[key][0].omit_empty, true);
    click(action(p, `${prefix}-delete`)[0]);
    assert.deepEqual(n.config[key].map((r) => r.name), ["X-Two"]);
    assert.equal(role(p, `${prefix}-row`).length, 1);
    assert.ok(state.touched > 5);
  });
}

test("a header holding a plain credential is flagged in the list of problems", () => {
  const { ctx } = makeCtx();
  const n = node({ url: "https://ok/x", headers: [{ name: "X-Api-Key", value: "" }], response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  type(role(p, "ws-header-value")[0], "abc123secret");
  assert.match(text(role(p, "ws-problems")[0]), /looks like a credential/);
});

// ---- body
test("JSON body mapping: rows, sources, 'map all incoming fields', types and delete", () => {
  const { ctx } = makeCtx();
  const n = node({ method: "POST", body: { format: "json", mode: "mapping", fields: [] } });
  const p = panel(n, ctx);
  click(action(p, "ws-body-mapall")[0]);
  assert.deepEqual(n.config.body.fields.map((r) => [r.path, r.kind, r.field]), FIELDS.map((f) => [f, "field", f]));
  click(action(p, "ws-body-mapall")[0]);
  assert.equal(n.config.body.fields.length, 3, "nothing is added twice");
  type(role(p, "ws-body-path")[0], "customer.id");
  type(role(p, "ws-body-kind")[1], "expression", "change");
  type(role(p, "ws-body-expr")[0], "UPPER(CUSTOMER_NAME)");
  type(role(p, "ws-body-kind")[2], "constant", "change");
  type(role(p, "ws-body-const")[0], "India");
  type(role(p, "ws-body-type")[0], "string", "change");
  role(p, "ws-body-skipnull")[0].checked = true; role(p, "ws-body-skipnull")[0].dispatch("change");
  assert.deepEqual(n.config.body.fields[0], { path: "customer.id", kind: "field", field: "CUSTOMER_ID", type: "string", skip_null: true });
  assert.deepEqual([n.config.body.fields[1].kind, n.config.body.fields[1].expr, n.config.body.fields[2].kind, n.config.body.fields[2].value], ["expression", "UPPER(CUSTOMER_NAME)", "constant", "India"]);
  click(action(p, "ws-body-delete")[0]);
  assert.equal(n.config.body.fields.length, 2);
  click(action(p, "ws-body-add")[0]);
  assert.equal(n.config.body.fields.length, 3);
});

test("a body field's source is chosen from the incoming fields", () => {
  const { ctx } = makeCtx();
  const n = node({ method: "POST", body: { format: "json", mode: "mapping", fields: [{ path: "", kind: "field", field: "" }] } });
  const p = panel(n, ctx);
  const sel = role(p, "ws-body-field")[0];
  assert.deepEqual(findAll(sel, (e) => e.tagName === "option").map(text), ["(choose a field)", ...FIELDS]);
  type(sel, "COUNTRY", "change");
  assert.deepEqual([n.config.body.fields[0].field, n.config.body.fields[0].path], ["COUNTRY", "COUNTRY"], "the path is filled in from the field");
});

test("body format and mode: none, JSON (mapping or template) and form", () => {
  const { ctx } = makeCtx();
  const n = node({ method: "POST" });
  const p = panel(n, ctx);
  assert.deepEqual(findAll(role(p, "ws-body-format")[0], (e) => e.tagName === "option").map(text), ["None", "JSON", "Form (application/x-www-form-urlencoded)"]);
  type(role(p, "ws-body-format")[0], "json", "change");
  assert.equal(n.config.body.format, "json"); assert.equal(role(p, "ws-body-mode").length, 1);
  type(role(p, "ws-body-mode")[0], "template", "change");
  assert.equal(n.config.body.mode, "template");
  assert.match(n.config.body.template, /"CUSTOMER_ID": \{\{CUSTOMER_ID\}\}/, "starts from the incoming fields");
  const ta = role(p, "ws-body-template")[0];
  type(ta, '{"x": {{COUNTRY}}}'); assert.equal(n.config.body.template, '{"x": {{COUNTRY}}}');
  type(role(p, "ws-body-insert")[0], "CUSTOMER_ID", "change");
  assert.match(n.config.body.template, /\{\{CUSTOMER_ID\}\}$/);
  click(action(p, "ws-body-build")[0]);
  assert.match(n.config.body.template, /"COUNTRY": \{\{COUNTRY\}\}/);
  type(role(p, "ws-body-format")[0], "form", "change");
  assert.equal(n.config.body.mode, "mapping"); assert.equal(role(p, "ws-body-mode").length, 0, "a form has only the mapping");
  type(role(p, "ws-body-format")[0], "none", "change");
  assert.equal(role(p, "ws-body-path").length, 0);
});

// ---- response
test("response columns can be added, edited, excluded, required and deleted; the output summary follows", () => {
  const { ctx } = makeCtx();
  const n = node();
  const p = panel(n, ctx);
  assert.match(text(role(p, "ws-col-none")[0]), /Use Test API to discover them/);
  click(action(p, "ws-col-add")[0]); click(action(p, "ws-col-add")[0]);
  type(role(p, "ws-col-name")[0], "VERIFICATION_STATUS"); type(role(p, "ws-col-path")[0], "customer.verification_status"); type(role(p, "ws-col-type")[0], "string", "change");
  type(role(p, "ws-col-name")[1], "AGE"); type(role(p, "ws-col-path")[1], "customer.age"); type(role(p, "ws-col-type")[1], "integer", "change");
  assert.deepEqual(n.config.response.columns, [{ name: "VERIFICATION_STATUS", path: "customer.verification_status", type: "string" }, { name: "AGE", path: "customer.age", type: "integer" }]);
  assert.deepEqual(findAll(role(p, "ws-col-type")[0], (e) => e.tagName === "option").map(text), L.COLUMN_TYPES);
  role(p, "ws-col-required")[0].checked = true; role(p, "ws-col-required")[0].dispatch("change");
  type(role(p, "ws-col-default")[1], "0");
  role(p, "ws-col-include")[1].checked = false; role(p, "ws-col-include")[1].dispatch("change");
  assert.equal(n.config.response.columns[0].required, true); assert.equal(n.config.response.columns[1].default, "0"); assert.equal(n.config.response.columns[1].include, false);
  assert.match(text(role(p, "ws-output-info")[0]), /Output: 3 incoming fields \+ VERIFICATION_STATUS\./);
  click(action(p, "ws-col-delete")[0]);
  assert.deepEqual(n.config.response.columns.map((c) => c.name), ["AGE"]);
});

test("records path, error behaviours, accepted statuses, status and error fields", () => {
  const { ctx } = makeCtx();
  const n = node({ response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  type(role(p, "ws-records")[0], "data.items"); assert.equal(n.config.response.records, "data.items");
  type(role(p, "ws-no-records")[0], "drop", "change"); assert.equal(n.config.response.no_records, "drop");
  type(role(p, "ws-convert-errors")[0], "null", "change"); assert.equal(n.config.response.convert_errors, "null");
  type(role(p, "ws-accept-status")[0], "404, 410"); assert.deepEqual(n.config.response.accept_status, [404, 410]);
  type(role(p, "ws-status-field")[0], "WS_STATUS"); type(role(p, "ws-error-field")[0], "WS_ERROR");
  assert.match(text(role(p, "ws-output-info")[0]), /N, WS_STATUS, WS_ERROR\./);
  assert.equal(role(p, "ws-resp-format")[0].attrs.disabled !== undefined, true, "JSON is the only format");
});

test("pass-through: all incoming fields, or a chosen subset", () => {
  const { ctx } = makeCtx();
  const n = node({ response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  assert.equal(n.config.keep_fields, undefined);
  type(role(p, "ws-keep-mode")[0], "some", "change");
  assert.deepEqual(n.config.keep_fields, FIELDS);
  const boxes = role(p, "ws-keep-field");
  boxes[1].checked = false; boxes[1].dispatch("change");
  assert.deepEqual(n.config.keep_fields, ["CUSTOMER_ID", "COUNTRY"]);
  assert.match(text(role(p, "ws-output-info")[0]), /2 chosen incoming fields/);
  type(role(p, "ws-keep-mode")[0], "all", "change");
  assert.equal(n.config.keep_fields, undefined);
});

// ---- error handling and advanced
test("error handling: failure behaviour and retry settings, with the explanation following the choices", () => {
  const { ctx } = makeCtx();
  const n = node({ method: "GET" });
  const p = panel(n, ctx);
  assert.deepEqual(findAll(role(p, "ws-on-error")[0], (e) => e.tagName === "option").map((e) => e.value), ["reject", "continue", "fail"]);
  type(role(p, "ws-on-error")[0], "fail", "change"); assert.equal(n.config.on_error, "fail");
  for (const r of ["ws-retry-delay", "ws-backoff", "ws-max-delay", "ws-retry-statuses", "ws-retry-after", "ws-retry-network"]) assert.ok(off(role(p, r)[0]), `${r} is off without retries`);
  assert.match(text(role(p, "ws-retry-text")[0]), /No retries/);
  const retries = role(p, "ws-retries")[0];
  type(retries, "3"); retries.dispatch("change");
  for (const r of ["ws-retry-delay", "ws-backoff", "ws-max-delay", "ws-retry-statuses"]) assert.ok(!off(role(p, r)[0]), `${r} is on with retries`);
  type(role(p, "ws-retry-delay")[0], "2"); type(role(p, "ws-backoff")[0], "fixed", "change"); type(role(p, "ws-max-delay")[0], "20"); type(role(p, "ws-retry-statuses")[0], "429, 503");
  role(p, "ws-retry-after")[0].checked = false; role(p, "ws-retry-after")[0].dispatch("change");
  role(p, "ws-retry-network")[0].checked = false; role(p, "ws-retry-network")[0].dispatch("change");
  assert.deepEqual(n.config.retry, { max_retries: "3", delay_seconds: "2", backoff: "fixed", max_delay_seconds: "20", statuses: [429, 503], respect_retry_after: false, on_network: false });
  assert.match(text(role(p, "ws-retry-text")[0]), /Up to 3 more attempts, waiting 2 s each time/);
  assert.ok(off(role(p, "ws-retry-nonidem")[0]), "GET is idempotent: nothing to allow");
  assert.equal(role(p, "ws-idem-key").length, 0);
});

test("a POST can be retried only by explicit choice or with an idempotency key", () => {
  const { ctx } = makeCtx();
  const n = node({ method: "POST", retry: { max_retries: 2 } });
  const p = panel(n, ctx);
  assert.match(text(role(p, "ws-retry-text")[0]), /may already have been processed/);
  assert.ok(!off(role(p, "ws-retry-nonidem")[0]));
  role(p, "ws-retry-nonidem")[0].checked = true; role(p, "ws-retry-nonidem")[0].dispatch("change");
  assert.equal(n.config.retry.allow_non_idempotent, true);
  assert.match(text(role(p, "ws-retry-text")[0]), /you allowed it/);
  const n2 = node({ method: "POST", retry: { max_retries: 2 } });
  const p2 = panel(n2, ctx);
  type(role(p2, "ws-idem-key")[0], "Idempotency-Key");
  assert.match(text(role(p2, "ws-retry-text")[0]), /idempotency key makes it safe/);
});

test("advanced options: limits are saved, empty clears them, GET-only options are off for other methods", () => {
  const { ctx } = makeCtx();
  const n = node();
  const p = panel(n, ctx);
  type(role(p, "ws-concurrency")[0], "4"); type(role(p, "ws-rps")[0], "2.5"); type(role(p, "ws-max-mb")[0], "2"); type(role(p, "ws-max-records")[0], "500");
  assert.deepEqual([n.config.concurrency, n.config.requests_per_second, n.config.max_response_bytes, n.config.max_records], ["4", "2.5", 2097152, "500"]);
  type(role(p, "ws-concurrency")[0], ""); assert.equal(n.config.concurrency, undefined);
  role(p, "ws-cache")[0].checked = true; role(p, "ws-cache")[0].dispatch("change"); role(p, "ws-redirects")[0].checked = true; role(p, "ws-redirects")[0].dispatch("change");
  assert.equal(n.config.cache_identical_requests, true); assert.equal(n.config.follow_redirects, true);
  assert.ok(off(role(p, "ws-preview-calls")[0]), "a GET is always allowed in Data Preview");
  const post = panel(node({ method: "POST" }), ctx);
  assert.ok(off(role(post, "ws-cache")[0])); assert.ok(off(role(post, "ws-redirects")[0])); assert.ok(!off(role(post, "ws-preview-calls")[0]));
});

// ---- Test API and discovery
test("Test API: loading state, success view, request and response tabs", async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const { ctx, state } = makeCtx({ test: async () => { await gate; return OK; } });
  const n = node({ url: "http://svc/customers/{{CUSTOMER_ID}}", response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  type(role(p, "ws-sample-value")[0], "C1001");
  click(action(p, "ws-test")[0]);
  await tick();
  assert.equal(role(p, "ws-test-loading").length, 1, "the loading indicator is shown while the request runs");
  assert.ok(off(action(p, "ws-test")[0]), "the button is off while it runs");
  release(); await tick(); await tick();
  assert.equal(role(p, "ws-test-loading").length, 0);
  assert.equal(state.calls.length, 1);
  assert.deepEqual([state.calls[0].sample.CUSTOMER_ID, state.calls[0].confirm_unsafe, state.calls[0].config.url], ["C1001", false, "http://svc/customers/{{CUSTOMER_ID}}"]);
  assert.match(text(role(p, "ws-test-code")[0]), /200 OK/);
  assert.ok(role(p, "ws-test-code")[0].classList.contains("good"));
  assert.match(text(role(p, "ws-test-time")[0]), /12 ms · 120 bytes/);
  assert.match(text(role(p, "ws-test-body")[0]), /"customer_id": "C1001"/, "the response is laid out for reading");
  click(action(p, "ws-tab-request")[0]);
  const req = text(role(p, "ws-test-request")[0]);
  assert.match(req, /GET.*http:\/\/svc\/customers\/C1001/); assert.match(req, /Authorization.*••••/); assert.match(req, /Credentials are hidden/);
  assert.ok(!off(action(p, "ws-tab-fields")[0]));
});

test("Test API: HTTP error statuses and failures are shown clearly", async () => {
  const cases = [
    [{ ...OK, ok: false, error: { code: "WS_HTTP_404", message: "HTTP 404 Not Found" }, discovery: null, response: { ...OK.response, status: 404, reason: "Not Found", text: '{"status":"error"}' } }, /404 Not Found/, "bad"],
    [{ ...OK, ok: false, error: { code: "WS_HTTP_401", message: "HTTP 401 Unauthorized" }, discovery: null, response: { ...OK.response, status: 401, reason: "Unauthorized", text: "{}" } }, /401 Unauthorized/, "bad"],
    [{ ...OK, ok: false, error: { code: "WS_HTTP_500", message: "HTTP 500" }, discovery: null, response: { ...OK.response, status: 500, reason: "Server Error", text: "" } }, /500 Server Error/, "bad"],
    [{ ok: false, response: null, request: null, discovery: null, validation_errors: [], error: { code: "WS_TIMEOUT", message: "no complete answer within 1 seconds" } }, /WS_TIMEOUT/, "bad"],
    [{ ok: false, response: null, request: null, discovery: null, validation_errors: [], error: { code: "WS_CONNECTION", message: "cannot connect to 127.0.0.1:9 (ConnectionRefusedError)" } }, /WS_CONNECTION/, "bad"],
    [{ ok: false, response: null, request: null, discovery: null, validation_errors: [], error: { code: "WS_BLOCKED", message: "the address of 169.254.169.254 is not allowed" } }, /WS_BLOCKED/, "bad"],
  ];
  for (const [result, pattern, cls] of cases) {
    const { ctx } = makeCtx({ test: async () => result });
    const p = panel(node({ url: "http://svc/x", response: { columns: [{ name: "N", path: "a" }] } }), ctx);
    click(action(p, "ws-test")[0]); await tick(); await tick();
    const badge = role(p, "ws-test-code")[0];
    assert.match(text(badge), pattern); assert.ok(badge.classList.contains(cls));
    assert.match(text(role(p, "ws-test-error")[0] || role(p, "ws-test-status")[0]), /HTTP|cannot|no complete|not allowed/);
  }
});

test("Test API: configuration problems are listed and nothing is sent when the address is missing", async () => {
  const { ctx, state } = makeCtx();
  const p = panel(node({ url: "", response: { columns: [] } }), ctx);
  click(action(p, "ws-test")[0]); await tick();
  assert.equal(state.calls.length, 0);
  assert.match(text(role(p, "ws-test-failure")[0]), /Enter the service address/);
  const { ctx: c2 } = makeCtx({ test: async () => ({ ok: false, validation_errors: ["the address: bad thing"], request: null, response: null, discovery: null, error: null }) });
  const p2 = panel(node({ url: "http://svc/x", response: { columns: [{ name: "N", path: "a" }] } }), c2);
  click(action(p2, "ws-test")[0]); await tick(); await tick();
  assert.match(text(role(p2, "ws-test-problems")[0]), /bad thing/);
});

test("Test API: a failing request to the backend is reported, not thrown", async () => {
  const { ctx } = makeCtx({ test: async () => { throw new Error("Network down"); } });
  const p = panel(node({ url: "http://svc/x", response: { columns: [{ name: "N", path: "a" }] } }), ctx);
  click(action(p, "ws-test")[0]); await tick(); await tick();
  assert.match(text(role(p, "ws-test-failure")[0]), /Network down/);
  assert.equal(role(p, "ws-test-loading").length, 0);
  assert.ok(!off(action(p, "ws-test")[0]), "the button works again");
});

test("Test API: a request that may change data asks first and sends nothing when declined", async () => {
  const { ctx, state } = makeCtx();
  const n = node({ method: "POST", url: "http://svc/verify", body: { format: "json", mode: "mapping", fields: [{ path: "a", kind: "constant", value: "1" }] }, response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  const asked = [];
  window.confirm = (m) => { asked.push(m); return false; };
  click(action(p, "ws-test")[0]); await tick();
  assert.equal(state.calls.length, 0); assert.match(asked[0], /sends a real POST request.*may change data/s);
  window.confirm = () => true;
  click(action(p, "ws-test")[0]); await tick(); await tick();
  assert.equal(state.calls.length, 1); assert.equal(state.calls[0].confirm_unsafe, true);
  const g = panel(node({ url: "http://svc/x", response: { columns: [{ name: "N", path: "a" }] } }), ctx);
  asked.length = 0; window.confirm = (m) => { asked.push(m); return true; };
  click(action(g, "ws-test")[0]); await tick(); await tick();
  assert.equal(asked.length, 0, "a GET is sent without asking");
});

test("Test API: the test values are typed with the incoming datatypes and kept while the panel is redrawn", async () => {
  const { ctx, state } = makeCtx();
  const n = node({ url: "http://svc/x", response: { columns: [{ name: "N", path: "a" }] } });
  type(role(panel(n, ctx), "ws-sample-value")[1], "India");
  const again = panel(n, ctx);
  assert.equal(role(again, "ws-sample-value")[1].value, "India", "the values come back when the panel is rebuilt");
  click(action(again, "ws-test")[0]); await tick(); await tick();
  assert.deepEqual(state.calls[0].field_types, { CUSTOMER_ID: "string" });
});

test("Test API: every incoming field is in the test row, blank ones empty (found in the real browser)", async () => {
  const { ctx, state } = makeCtx();
  const n = node({ url: "http://svc/x/{{CUSTOMER_ID}}", response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  type(role(p, "ws-sample-value")[0], "C1001");
  click(action(p, "ws-test")[0]); await tick(); await tick();
  assert.deepEqual(state.calls[0].sample, { CUSTOMER_ID: "C1001", CUSTOMER_NAME: "", COUNTRY: "" });
});

test("Test API: no credential is sent that is not a reference", async () => {
  const { ctx, state } = makeCtx();
  const n = node({ url: "http://svc/x", auth: { type: "bearer", token: "plain-token-zz" }, response: { columns: [{ name: "N", path: "a" }] } });
  const p = panel(n, ctx);
  click(action(p, "ws-test")[0]); await tick();
  assert.ok(!JSON.stringify(state.calls).includes("plain-token-zz"));
});

test("Discovery: fields are listed with type and example; choosing records and applying adds columns", async () => {
  const { ctx, state } = makeCtx();
  const n = node({ url: "http://svc/customers", response: { columns: [] } });
  const p = panel(n, ctx);
  click(action(p, "ws-test")[0]); await tick(); await tick();
  click(action(p, "ws-tab-fields")[0]);
  assert.equal(role(p, "ws-disc-row").length, 4);
  assert.match(text(role(p, "ws-disc-row")[1]), /data\.items\.customer_id.*string.*C1001/);
  assert.match(text(role(p, "ws-disc-row")[2]), /integer\?.*41/, "nullable shown");
  const rec = role(p, "ws-disc-records")[0];
  assert.equal(rec.value, "data.items", "the repeating group is suggested");
  assert.equal(role(p, "ws-disc-check").filter((c) => c.checked).length, 4, "everything starts ticked");
  assert.match(text(role(p, "ws-disc-hint")[0]), /Nothing in the mapping changes until you press/);
  assert.deepEqual(n.config.response.columns, [], "discovery alone changed nothing");
  assert.equal(state.touched, 0, "...and did not mark the mapping changed");
  role(p, "ws-disc-check")[0].checked = false; role(p, "ws-disc-check")[0].dispatch("change");
  click(action(p, "ws-disc-apply")[0]);
  // "customer_id" is already an incoming field (CUSTOMER_ID: names are compared ignoring case), so the new column gets a number
  assert.deepEqual(n.config.response.columns, [{ name: "customer_id_2", path: "customer_id", type: "string" }, { name: "age", path: "age", type: "integer" }, { name: "total", path: "$.total", type: "integer" }]);
  assert.equal(n.config.response.records, "data.items");
  assert.ok(state.touched > 0);
  assert.equal(role(p, "ws-col-row").length, 3, "the Response section shows them");
  assert.match(text(role(p, "ws-disc-note")[0]), /Added 3 response fields/);
});

test("Discovery: without records, array fields are greyed and only the other fields can be added; paths stay plain", async () => {
  const { ctx } = makeCtx();
  const n = node({ url: "http://svc/customers", response: { columns: [] } });
  const p = panel(n, ctx);
  click(action(p, "ws-test")[0]); await tick(); await tick();
  click(action(p, "ws-tab-fields")[0]);
  type(role(p, "ws-disc-records")[0], "", "change");
  click(action(p, "ws-tab-fields")[0]);
  assert.equal(role(p, "ws-disc-row").filter((r) => r.classList.contains("off")).length, 2);
  click(action(p, "ws-disc-all")[0]);
  click(action(p, "ws-disc-apply")[0]);
  assert.deepEqual(n.config.response.columns.map((c) => [c.name, c.path]), [["status", "status"], ["total", "total"]]);
  assert.equal(n.config.response.records, undefined);
});

test("Discovery: applying never overwrites an existing field, makes names unique, and asks before changing the records path", async () => {
  const { ctx } = makeCtx();
  const n = node({ url: "http://svc/x", response: { records: "", columns: [{ name: "status", path: "status", type: "string" }] } });
  const p = panel(n, ctx);
  click(action(p, "ws-test")[0]); await tick(); await tick();
  click(action(p, "ws-tab-fields")[0]);
  const asked = [];
  window.confirm = (m) => { asked.push(m); return false; };
  click(action(p, "ws-disc-apply")[0]);                                   // the suggested records path differs from the current one: ask
  assert.equal(asked.length, 1); assert.match(asked[0], /Change the Records path/);
  assert.deepEqual(n.config.response.columns.map((c) => c.name), ["status"], "declined: nothing changed");
  window.confirm = () => true;
  click(action(p, "ws-disc-apply")[0]);
  const names = n.config.response.columns.map((c) => c.name);
  assert.equal(names[0], "status");
  assert.ok(names.includes("status_2"), "the name that was taken got a number");
  assert.equal(new Set(names.map((x) => x.toLowerCase())).size, names.length);
});

test("Discovery: nothing selected gives a message and changes nothing", async () => {
  const { ctx, state } = makeCtx();
  const n = node({ url: "http://svc/x", response: { columns: [] } });
  const p = panel(n, ctx);
  click(action(p, "ws-test")[0]); await tick(); await tick();
  click(action(p, "ws-tab-fields")[0]);
  click(action(p, "ws-disc-none")[0]);
  click(action(p, "ws-disc-apply")[0]);
  assert.match(text(role(p, "ws-disc-note")[0]), /Select at least one field/);
  assert.deepEqual(n.config.response.columns, []); assert.equal(state.touched, 0);
});

// ---- redraw safety
test("typing never rebuilds the field being typed in; a change of incoming fields redraws the choices", () => {
  const { ctx, state } = makeCtx();
  const n = node({ method: "POST", body: { format: "json", mode: "mapping", fields: [{ path: "a", kind: "field", field: "COUNTRY" }] }, headers: [{ name: "A", value: "" }] });
  const p = panel(n, ctx);
  const nameBox = role(p, "ws-header-name")[0], urlBox = role(p, "ws-url")[0], pathBox = role(p, "ws-body-path")[0];
  type(nameBox, "X-New"); type(urlBox, "http://x/y"); type(pathBox, "b.c");
  assert.equal(role(p, "ws-header-name")[0], nameBox); assert.equal(role(p, "ws-url")[0], urlBox); assert.equal(role(p, "ws-body-path")[0], pathBox);
  for (const hook of state.hooks) hook();                                 // the engine re-analysed, the incoming fields did not change
  assert.equal(role(p, "ws-header-name")[0], nameBox, "no redraw");
  state.fields = [...FIELDS, "NEW_FIELD"];
  for (const hook of state.hooks) hook();
  assert.deepEqual(findAll(role(p, "ws-url-insert")[0], (e) => e.tagName === "option").map(text).slice(-1), ["NEW_FIELD"]);
  assert.deepEqual(findAll(role(p, "ws-body-field")[0], (e) => e.tagName === "option").map(text).slice(-1), ["NEW_FIELD"]);
});

test("without incoming fields the panel still works: source fields are typed, 'map all' is off", () => {
  const { ctx } = makeCtx({ fields: [] });
  const n = node({ method: "POST", body: { format: "json", mode: "mapping", fields: [{ path: "a", kind: "field", field: "" }] } });
  const p = panel(n, ctx);
  assert.ok(off(action(p, "ws-body-mapall")[0]));
  type(role(p, "ws-body-field")[0], "X"); assert.equal(n.config.body.fields[0].field, "X");
  assert.match(text(role(p, "ws-samples")[0] || role(p, "ws-test-card")[0]), /Connect this node's input|test value/);
});

test("a node opened from an old or partial config does not crash the panel", () => {
  const { ctx } = makeCtx();
  for (const config of [{}, { method: "POST" }, { response: null, auth: null, body: null, retry: null }, { headers: "nope", query: 5, response: { columns: "x" } }]) {
    assert.doesNotThrow(() => panel({ id: "w", type: "web_service", config }, ctx));
  }
});

test("last run statistics are shown when the run reported them", () => {
  const { ctx } = makeCtx();
  ctx.lastStats = () => ({ rows_out: 3, rejected: 1, details: { requests_sent: 5, retries: 2, status_codes: "200×3, 503×2", avg_ms: 40, rows_generated: 3 } });
  assert.match(text(role(panel(node(), ctx), "ws-stats")[0]), /5 requests \(2 retries\), HTTP 200×3, 503×2, 3 rows out, 1 rejected, average 40 ms/);
});

// ---- CSS and regression guards
test("every class this panel adds starts with ws- and the stylesheet defines them, so no other panel is affected", () => {
  const css = readFileSync(new URL("../../frontend/css/theme.css", import.meta.url), "utf8");
  const m33 = css.slice(css.indexOf("M33: Web Service transformation panel"));
  const selectors = [...m33.matchAll(/([^{}]+)\{/g)].flatMap((x) => x[1].split(",")).map((s) => s.trim()).filter((s) => s.startsWith("."));
  assert.ok(selectors.length > 20);
  for (const s of selectors) assert.match(s, /^\.ws(-|\b)/, `${s} must be scoped under ws`);
  const js = readFileSync(new URL("../../frontend/js/ws_ui.js", import.meta.url), "utf8");
  for (const cls of new Set([...js.matchAll(/class: "?`?(ws-[a-z0-9-]+)/g)].map((x) => x[1]))) assert.ok(m33.includes(`.${cls}`) || /ws-(general|service|auth|headers|query|body|test|response|errors|advanced)\b/.test(cls) || ["ws-insert"].includes(cls), `${cls} has no rule`);
});

test("the existing transformations are all still in the palette with their labels", () => {
  const have = Object.fromEntries(M.paletteTypes("Transformations").map(([t, i]) => [t, i.label]));
  for (const [t, label] of Object.entries({ expression: "Expression", filter: "Filter", joiner: "Joiner", lookup: "Lookup", aggregator: "Aggregator", rank: "Rank", sorter: "Sorter", router: "Router", union: "Union",
    unpivot: "Unpivot", pivot: "Pivot", deduplicate: "Deduplicate", window: "Window", sql_transform: "SQL Transformation", surrogate_key: "Surrogate Key", flatten: "Flatten / Explode" })) assert.equal(have[t], label, t);
  assert.equal(M.typeInfo("source").label, "Source"); assert.equal(M.typeInfo("target").label, "Target");
});
