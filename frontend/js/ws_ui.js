// M33: the Web Service transformation's properties panel.
// Cards, in the order of the brief: General, Service configuration, Authentication, Headers, Query parameters, Request body, Test API (with schema
// discovery), Response, Error handling, Advanced. Same card look as the Lookup / SQL Transformation / Rank panels (lkp-card, lkp-field, lkp-table) and
// the same hooks the designer gives every panel: ctx.touch, ctx.fields("in"), ctx.onFields, ctx.incomingTypes, ctx.engineMessages, ctx.lastStats,
// ctx.parameters, and ctx.webServiceTest (the Test API request). Imported by forms.js; it must not import forms.js.
//
// Credentials: an authentication field only ever holds a secret reference (env:DFX_SECRET_NAME). What is typed in a credential box that is not a
// reference is refused on the spot and never copied into the mapping; the boxes are masked.
import { h } from "./ui.js";
import { icon } from "./components.js";
import * as L from "./ws_logic.js";

const labelled = (label, control, { role, hint, cls = "" } = {}) => h("label", { class: `lkp-field ${cls}`.trim(), "data-role": role }, h("span", { class: "lkp-label" }, label), control, hint ? h("small", { class: "lkp-hint" }, hint) : null);
const card = (cls, role, title, ic, body, extra = null) => h("section", { class: `lkp-card ${cls}`, "data-role": role, "aria-label": title },
  h("header", { class: "lkp-card-head" }, icon(ic, 16), h("h4", {}, title), extra), h("div", { class: "lkp-card-body" }, body));
const selectEl = (value, options, onChange, attrs = {}) => h("select", { value, ...attrs, on: { change: (e) => onChange(e.target.value) } }, options.map((o) => (Array.isArray(o) ? h("option", { value: o[0] }, o[1]) : h("option", { value: o }, o))));
const textEl = (value, onInput, attrs = {}, onCommit = null) => h("input", { type: "text", value: value ?? "", autocomplete: "off", spellcheck: "false", ...attrs, on: { input: (e) => onInput(e.target.value), ...(onCommit ? { change: () => onCommit() } : {}) } });
const checkEl = (checked, onChange, attrs = {}) => h("input", { type: "checkbox", checked: !!checked, ...attrs, on: { change: (e) => onChange(e.target.checked) } });
const fill = (el, ...nodes) => el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
const iconBtn = (ic, title, action, onClick, disabled = false) => h("button", { class: "lkp-iconbtn", type: "button", title, "aria-label": title, "data-action": action, disabled, on: { click: onClick } }, icon(ic, 14));
const btn = (label, action, onClick, { ic, primary = false, disabled = false, title } = {}) => h("button", { class: `btn small lkp-btn${primary ? " primary" : ""}`, type: "button", "data-action": action, disabled, title, on: { click: onClick } }, ic ? icon(ic, 14) : null, label);

const tests = new WeakMap();       // node -> {state, result, error, sample, chosen}: the last Test API of this node, kept while the panel is redrawn

export function webServiceProperties(node, ctx) {
  const c = node.config, t = ctx.touch;
  const d = L.wsDefaults();
  for (const k of ["headers", "query"]) if (!Array.isArray(c[k])) c[k] = [];
  if (!c.auth || typeof c.auth !== "object") c.auth = { type: "none" };
  if (!c.body || typeof c.body !== "object") c.body = { format: "none" };
  if (!c.response || typeof c.response !== "object") c.response = clone(d.response);
  if (!Array.isArray(c.response.columns)) c.response.columns = [];
  if (!c.retry || typeof c.retry !== "object") c.retry = { max_retries: 0 };
  if (!c.method) c.method = "GET";
  if (c.timeout_seconds === undefined) c.timeout_seconds = 30;
  if (!c.on_error) c.on_error = "reject";
  const incoming = () => (ctx.fields ? ctx.fields("in") : []) || [];
  const types = () => (ctx.incomingTypes ? ctx.incomingTypes(node) : {}) || {};
  const params = () => (ctx.parameters ? ctx.parameters() : []) || [];
  const redraw = {};                      // named table redraws by key, so that a change elsewhere (the authentication type) can refresh the Headers card
  const fullFns = [];                     // redraw a card completely: only when the incoming fields change (a redraw would drop the keyboard focus)
  const lightFns = [];                    // update text that does not hold an input: the checks, the summaries, the last run
  const light = () => lightFns.forEach((fn) => fn());
  const changed = () => { t(); light(); };
  const hasBody = () => L.BODY_METHODS.includes(c.method);

  // ================================================================ A General
  const idControl = ctx.idInput || h("input", { type: "text", value: node.id, disabled: true, "data-role": "node-id" });
  const general = card("ws-general", "ws-general-card", "General", "webService", [
    labelled("Transformation name", idControl, { role: "ws-name", hint: "Appears in logs and run results." }),
    labelled("Description", h("textarea", { rows: 2, "data-role": "ws-description", placeholder: "What this service call is for (optional)", on: { input: (e) => { c.description = e.target.value; t(); } } }, c.description || "")),
  ]);

  // ================================================================ B Service configuration
  const urlInput = textEl(c.url ?? "", (v) => { c.url = v; changed(); }, { "data-role": "ws-url", placeholder: "https://api.example.com/customers/{{CUSTOMER_ID}}" });
  const insertField = h("select", { class: "ws-insert", "data-role": "ws-url-insert", "aria-label": "Insert an incoming field into the address", on: { change: (e) => {
    const v = e.target.value; if (!v) return;
    const el = urlInput, pos = el.selectionStart ?? el.value.length;
    el.value = `${el.value.slice(0, pos)}{{${v}}}${el.value.slice(el.selectionEnd ?? pos)}`; c.url = el.value; e.target.value = ""; changed();
  } } });
  const drawInsert = () => fill(insertField, h("option", { value: "" }, "Insert an incoming field…"), incoming().map((f) => h("option", { value: f }, f)));
  drawInsert(); fullFns.push(drawInsert);
  const methodSel = selectEl(c.method, L.METHODS, (v) => { c.method = v; changed(); if (ctx.refreshPanel) ctx.refreshPanel(); }, { "data-role": "ws-method" });
  const service = card("ws-service", "ws-service-card", "Service configuration", "settings", [
    h("div", { class: "ws-row2" },
      labelled("HTTP method", methodSel, { role: "ws-method-field" }),
      labelled("Request timeout (seconds)", textEl(c.timeout_seconds ?? 30, (v) => { c.timeout_seconds = v; changed(); }, { "data-role": "ws-timeout", inputmode: "numeric" }), { role: "ws-timeout-field", hint: "For one attempt: connecting and receiving the answer together (1 to 300)." })),
    labelled("Endpoint URL", h("div", { class: "ws-urlrow" }, urlInput, insertField), { role: "ws-url-field", hint: "Runtime values: {{FIELD}}, {{$PARAMETER}} or any expression, for example {{UPPER(COUNTRY)}}. Values in the path or query are encoded for you. Only parameters (not fields) may be used in the host." }),
  ]);

  // ================================================================ C Authentication
  const authBody = h("div", { class: "ws-auth" });
  const a = c.auth;                      // the credential boxes write to this object, so a change of type empties it in place and never replaces it
  const credential = (key, label, hint) => {
    const msg = h("small", { class: "lkp-hint ws-bad", "data-role": `ws-auth-${key}-msg` });
    const input = h("input", { type: "password", value: a[key] || "", autocomplete: "off", spellcheck: "false", "data-role": `ws-auth-${key}`, placeholder: "env:DFX_SECRET_NAME" });
    const toggle = h("button", { class: "lkp-iconbtn", type: "button", title: "Show / hide", "aria-label": `Show or hide ${label}`, "data-action": `ws-reveal-${key}`, on: { click: () => { input.setAttribute("type", input.getAttribute("type") === "password" ? "text" : "password"); } } }, icon("eye", 14));
    input.addEventListener("input", () => {
      const v = input.value.trim();
      if (v === "") { a[key] = ""; msg.textContent = ""; }
      else if (L.isSecretRef(v)) { a[key] = v; msg.textContent = ""; }
      else { a[key] = ""; msg.textContent = "Not saved. Enter a reference such as env:DFX_SECRET_NAME: credentials are never stored in a mapping."; }
      changed();
    });
    return h("div", { class: "lkp-field", "data-role": `ws-auth-${key}-field` }, h("span", { class: "lkp-label" }, label), h("div", { class: "ws-secretrow" }, input, toggle), msg,
      h("small", { class: "lkp-hint" }, hint || "A reference to a variable on the server (the administrator sets it). The value itself is never saved here."));
  };
  const plain = (key, label, ph, hint) => labelled(label, textEl(a[key] ?? "", (v) => { a[key] = v; changed(); }, { "data-role": `ws-auth-${key}`, placeholder: ph }), { role: `ws-auth-${key}-field`, hint });
  const drawAuth = () => {
    const kind = a.type || "none";
    const fields = [];
    if (kind === "basic") fields.push(h("div", { class: "ws-row2" }, plain("username", "User name", "service-user", "Text, or a reference such as env:DFX_SECRET_API_USER."), credential("password", "Password")));
    if (kind === "bearer") fields.push(credential("token", "Bearer token", "Sent as: Authorization: Bearer <token>."));
    if (kind === "api_key") fields.push(h("div", { class: "ws-row3" },
      plain("key_name", "Key name", "X-API-Key", "The header or query parameter that carries the key."),
      labelled("Send the key in", selectEl(a.key_in || "header", [["header", "Header"], ["query", "Query parameter"]], (v) => { a.key_in = v; changed(); }, { "data-role": "ws-auth-key_in" }), { role: "ws-auth-key_in-field" }),
      credential("key_value", "API key")));
    if (kind === "oauth2") fields.push(
      plain("token_url", "Token URL", "https://auth.example.com/oauth/token", "The service that issues access tokens (client-credentials grant). The token is requested when needed, reused until it expires and requested again after a 401."),
      h("div", { class: "ws-row2" }, plain("client_id", "Client id", "my-client", "Text, or a reference such as env:DFX_SECRET_CLIENT_ID."), credential("client_secret", "Client secret")),
      h("div", { class: "ws-row3" }, plain("scope", "Scope (optional)", "read:customers"), plain("audience", "Audience (optional)", ""),
        labelled("Send client credentials", selectEl(a.client_auth || "body", [["body", "In the request body"], ["basic", "As Basic authorization"]], (v) => { a.client_auth = v; changed(); }, { "data-role": "ws-auth-client_auth" }), { role: "ws-auth-client_auth-field" })));
    fill(authBody,
      labelled("Authentication type", selectEl(kind, L.AUTH_TYPES, (v) => { Object.keys(a).forEach((k) => delete a[k]); a.type = v; changed(); drawAuth(); if (redraw.headers) redraw.headers(); }, { "data-role": "ws-auth-type" }), { role: "ws-auth-type-field" }),
      ...fields,
      kind === "none" ? h("small", { class: "lkp-hint" }, "No credentials are sent. Add headers below if the service needs fixed, non-secret headers.") : h("small", { class: "lkp-hint ws-note", "data-role": "ws-auth-note" }, "Credentials are never saved in the mapping or shown in logs: only the reference is stored, and the server reads the value when it sends the request."));
  };
  drawAuth();
  const auth = card("ws-auth-card", "ws-auth-card", "Authentication", "shield", authBody);

  // ================================================================ D Headers / E Query parameters (the same table)
  const namedTable = (key, what, role, namePh, valuePh, datalistId) => {
    const body = h("div", { class: "ws-table-wrap" });
    const draw = () => {
      const rows = c[key].map((r, i) => {
        const off = r.enabled === false;
        const bad = L.localProblems(c, incoming(), params().map((p) => p.name)).some((m) => r.name && m.toLowerCase().includes(String(r.name).toLowerCase()));
        return h("div", { class: `lkp-tr ws-tr ws-named${off ? " off" : ""}${bad ? " has-problem" : ""}`, "data-role": `${role}-row` },
          h("div", { class: "lkp-td lkp-check" }, checkEl(!off, (v) => { r.enabled = v ? undefined : false; if (v) delete r.enabled; changed(); draw(); }, { "data-role": `${role}-enabled`, title: "Send this row", "aria-label": "Send this row" })),
          h("div", { class: "lkp-td" }, textEl(r.name ?? "", (v) => { r.name = v; changed(); }, { "data-role": `${role}-name`, placeholder: namePh, list: datalistId })),
          h("div", { class: "lkp-td" }, textEl(r.value ?? "", (v) => { r.value = v; changed(); }, { "data-role": `${role}-value`, placeholder: valuePh })),
          h("div", { class: "lkp-td lkp-check" }, checkEl(r.omit_empty === true, (v) => { r.omit_empty = v || undefined; if (!v) delete r.omit_empty; t(); }, { "data-role": `${role}-omit`, title: "Leave this row out when its value is empty", "aria-label": "Skip when empty" })),
          h("div", { class: "lkp-td lkp-act" }, iconBtn("trash", `Delete ${what}`, `${role}-delete`, () => { c[key].splice(i, 1); changed(); draw(); })));
      });
      const managed = key === "headers" && c.auth.type && c.auth.type !== "none" ? h("div", { class: "lkp-tr ws-tr ws-named ws-managed", "data-role": "ws-managed-row" },
        h("div", { class: "lkp-td lkp-check" }, icon("shield", 14)), h("div", { class: "lkp-td mono" }, c.auth.type === "api_key" ? (c.auth.key_name || "API key") : "Authorization"), h("div", { class: "lkp-td mono" }, "Runtime-managed (Authentication)"), h("div", { class: "lkp-td" }), h("div", { class: "lkp-td" })) : null;
      const auto = key === "headers" ? h("small", { class: "lkp-hint", "data-role": "ws-auto-headers" }, `Set for you when not listed: Accept: application/json${hasBody() && c.body.format === "json" ? "; Content-Type: application/json" : hasBody() && c.body.format === "form" ? "; Content-Type: application/x-www-form-urlencoded" : ""}.`) : null;
      fill(body,
        h("div", { class: "lkp-table ws-table" },
          h("div", { class: "lkp-thead ws-tr ws-named" }, ["", what === "header" ? "Header" : "Parameter", "Value", "Skip if empty", ""].map((x) => h("div", { class: "lkp-th" }, x))),
          h("div", { class: "lkp-tbody" }, managed, rows.length || managed ? rows : h("div", { class: "lkp-none" }, `No ${what}s yet.`))),
        h("div", { class: "lkp-actions" }, btn(`Add ${what}`, `${role}-add`, () => { c[key].push({ name: "", value: "" }); changed(); draw(); }, { ic: "plus" })),
        auto, h("small", { class: "lkp-hint" }, "Values may use {{FIELD}}, {{$PARAMETER}} or expressions. A secret can be inserted as env:DFX_SECRET_NAME. Credentials in plain text are refused."));
    };
    draw();
    fullFns.push(draw);
    redraw[key] = draw;
    return body;
  };
  const headers = card("ws-headers", "ws-headers-card", "Headers", "layers", [namedTable("headers", "header", "ws-header", "Header name", "Value or {{FIELD}}", "ws-header-names"),
    h("datalist", { id: "ws-header-names" }, ["Accept", "Content-Type", "X-API-Version", "X-Request-Id", "If-None-Match", "Accept-Language"].map((x) => h("option", { value: x })))]);
  const query = card("ws-query", "ws-query-card", "Query parameters", "search", namedTable("query", "query parameter", "ws-query", "Parameter", "Value or {{FIELD}}", null));

  // ================================================================ F Request body
  const bodyBody = h("div", { class: "ws-body" });
  const b = c.body;
  const drawBody = () => {
    if (!hasBody()) { fill(bodyBody, h("p", { class: "lkp-none", "data-role": "ws-body-none" }, `A ${c.method} request has no body. Choose POST, PUT or PATCH to send one.`)); return; }
    const fmt = b.format || "none";
    const parts = [labelled("Request body", selectEl(fmt, [["none", "None"], ["json", "JSON"], ["form", "Form (application/x-www-form-urlencoded)"]], (v) => {
      b.format = v; if (v === "form") b.mode = "mapping"; if (v !== "none" && !b.mode) b.mode = "mapping"; if (v !== "none" && !Array.isArray(b.fields)) b.fields = []; changed(); drawBody();
    }, { "data-role": "ws-body-format" }), { role: "ws-body-format-field" })];
    if (fmt === "json") parts.push(labelled("Build the body from", selectEl(b.mode || "mapping", [["mapping", "Field mapping (a table of body fields)"], ["template", "JSON template (type the document)"]], (v) => { b.mode = v; if (v === "template" && b.template === undefined) b.template = templateFromFields(incoming()); changed(); drawBody(); }, { "data-role": "ws-body-mode" }), { role: "ws-body-mode-field" }));
    if (fmt !== "none" && (b.mode || "mapping") === "mapping") parts.push(mappingTable(fmt === "form"));
    if (fmt === "json" && b.mode === "template") parts.push(templateEditor());
    fill(bodyBody, parts);
  };
  const templateFromFields = (fields) => `{\n${fields.map((f) => `  ${JSON.stringify(f)}: {{${f}}}`).join(",\n")}\n}`;
  const mappingTable = (flat) => {
    const have = incoming(), rows = (b.fields = Array.isArray(b.fields) ? b.fields : []);
    const sourceCell = (r) => {
      const kind = r.kind || "field";
      if (kind === "field") return have.length ? selectEl(r.field || "", [["", "(choose a field)"], ...have.map((f) => [f, f]), ...(r.field && !have.includes(r.field) ? [[r.field, `${r.field} (not available)`]] : [])], (v) => { r.field = v; if (v && !r.path) r.path = v; changed(); drawBody(); }, { "data-role": "ws-body-field" })
        : textEl(r.field ?? "", (v) => { r.field = v; t(); }, { "data-role": "ws-body-field", placeholder: "incoming field" });
      if (kind === "expression") return textEl(r.expr ?? "", (v) => { r.expr = v; changed(); }, { "data-role": "ws-body-expr", placeholder: "UPPER(COUNTRY)" });
      return textEl(r.value ?? "", (v) => { r.value = v; t(); }, { "data-role": "ws-body-const", placeholder: "constant text" });
    };
    const tbody = rows.map((r, i) => h("div", { class: "lkp-tr ws-tr ws-map", "data-role": "ws-body-row" },
      h("div", { class: "lkp-td" }, textEl(r.path ?? "", (v) => { r.path = v; changed(); }, { "data-role": "ws-body-path", placeholder: flat ? "field_name" : "customer.id" })),
      h("div", { class: "lkp-td" }, selectEl(r.kind || "field", [["field", "Incoming field"], ["expression", "Expression"], ["constant", "Constant"]], (v) => { r.kind = v; changed(); drawBody(); }, { "data-role": "ws-body-kind" })),
      h("div", { class: "lkp-td" }, sourceCell(r)),
      h("div", { class: "lkp-td" }, selectEl(r.type || "auto", L.BODY_TYPES, (v) => { r.type = v; t(); }, { "data-role": "ws-body-type" })),
      h("div", { class: "lkp-td lkp-check" }, checkEl(r.skip_null === true, (v) => { r.skip_null = v; t(); }, { "data-role": "ws-body-skipnull", title: "Leave the field out when empty", "aria-label": "Skip when empty" })),
      h("div", { class: "lkp-td lkp-act" }, iconBtn("trash", "Delete body field", "ws-body-delete", () => { rows.splice(i, 1); changed(); drawBody(); }))));
    const mapAll = () => {
      const mapped = new Set(rows.filter((r) => (r.kind || "field") === "field").map((r) => r.field));
      for (const f of have) if (!mapped.has(f)) rows.push({ path: f, kind: "field", field: f });
      changed(); drawBody();
    };
    return h("div", { class: "ws-map-wrap" },
      h("div", { class: "lkp-table ws-table" },
        h("div", { class: "lkp-thead ws-tr ws-map" }, [flat ? "Form field" : "Body field (path)", "Source", "Value", "Type", "Skip if empty", ""].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody" }, tbody.length ? tbody : h("div", { class: "lkp-none" }, "No body fields yet."))),
      h("div", { class: "lkp-actions" },
        btn("Add body field", "ws-body-add", () => { rows.push({ path: "", kind: "field", field: "" }); changed(); drawBody(); }, { ic: "plus" }),
        btn("Map all incoming fields", "ws-body-mapall", mapAll, { ic: "layers", disabled: !have.length, title: have.length ? "Add a body field for every incoming field that is not mapped yet" : "Connect this node's input first" })),
      h("small", { class: "lkp-hint" }, flat ? "Each row becomes one form field." : "A path such as customer.id builds the nested JSON document; items[0].sku fills an array. Type converts the value before it is sent."));
  };
  const templateEditor = () => {
    const ta = h("textarea", { rows: 9, class: "ws-code", "data-role": "ws-body-template", spellcheck: "false", placeholder: '{\n  "customer_id": {{CUSTOMER_ID}},\n  "label": "Customer {{CUSTOMER_NAME}}"\n}', on: { input: (e) => { b.template = e.target.value; changed(); } } }, b.template ?? "");
    const ins = h("select", { class: "ws-insert", "data-role": "ws-body-insert", "aria-label": "Insert an incoming field into the body", on: { change: (e) => {
      const v = e.target.value; if (!v) return;
      const pos = ta.selectionStart ?? ta.value.length; ta.value = `${ta.value.slice(0, pos)}{{${v}}}${ta.value.slice(ta.selectionEnd ?? pos)}`; b.template = ta.value; e.target.value = ""; changed();
    } } }, h("option", { value: "" }, "Insert an incoming field…"), incoming().map((f) => h("option", { value: f }, f)));
    return h("div", { class: "ws-template" }, ta,
      h("div", { class: "lkp-actions" }, ins, btn("Build from incoming fields", "ws-body-build", () => { b.template = templateFromFields(incoming()); changed(); drawBody(); }, { ic: "layers", disabled: !incoming().length })),
      h("small", { class: "lkp-hint" }, "A placeholder on its own keeps its type ({\"id\": {{ID}}} sends a number when ID is a number); inside a string it is text (\"Customer {{ID}}\")."));
  };
  drawBody(); fullFns.push(drawBody);
  const bodyCard = card("ws-body-card", "ws-body-card", "Request body", "file", bodyBody);

  // ================================================================ G Test API and schema discovery
  const testBox = h("div", { class: "ws-test" });
  const state = tests.get(node) || { state: "idle", sample: {}, chosen: new Set(), tab: "response" };
  tests.set(node, state);
  const runTest = async () => {
    if (!ctx.webServiceTest) { state.state = "error"; state.error = "Testing is not available here."; drawTest(); return; }
    const problems = L.localProblems(c, incoming(), params().map((p) => p.name)).filter((m) => /address|host|Authentication|header|query|body/i.test(m) && !/response field/i.test(m));
    if (problems.length) { state.state = "error"; state.error = problems[0]; state.result = null; drawTest(); return; }
    let confirm = false;
    if (c.method !== "GET") {
      confirm = typeof window !== "undefined" && window.confirm ? window.confirm(`This sends a real ${c.method} request to the service, which may change data there.\n\nSend it?`) : false;
      if (!confirm) return;
    }
    state.state = "running"; state.error = null; drawTest();
    try {
      const defaults = Object.fromEntries(params().filter((p) => p.name).map((p) => [p.name, p.default ?? ""]));
      const row = Object.fromEntries(incoming().map((f) => [f, state.sample[f] ?? ""]));      // every incoming field exists in the test row; a blank one is empty (NULL)
      state.result = await ctx.webServiceTest(L.testRequest(c, row, types(), defaults, params().map((p) => p.name), confirm));
      state.state = "done";
      const disc = state.result && state.result.discovery;
      state.chosen = new Set(disc ? disc.fields.map((f) => f.path) : []);
      state.records = disc ? disc.suggested_records : "";
    } catch (e) { state.state = "error"; state.error = e && e.message ? e.message : String(e); state.result = null; }
    drawTest();
  };
  const sampleTable = () => {
    const have = incoming();
    if (!have.length) return h("small", { class: "lkp-hint" }, "Connect this node's input to enter a test value for each incoming field. Without fields the request is sent with fixed values only.");
    return h("div", { class: "ws-samples", "data-role": "ws-samples" }, have.map((f) => h("label", { class: "lkp-field ws-sample" }, h("span", { class: "lkp-label", title: types()[f] || "" }, f), textEl(state.sample[f] ?? "", (v) => { state.sample[f] = v; }, { "data-role": "ws-sample-value", "data-field": f, placeholder: "test value" }))));
  };
  const resultView = () => {
    const r = state.result;
    if (!r) return null;
    const out = [];
    if (r.validation_errors && r.validation_errors.length) return h("ul", { class: "lkp-problems", "data-role": "ws-test-problems" }, r.validation_errors.map((m) => h("li", {}, m)));
    if (r.needs_confirmation) return h("p", { class: "ws-note", "data-role": "ws-test-confirm" }, r.error.message);
    const resp = r.response;
    if (resp) out.push(h("div", { class: "ws-statusline", "data-role": "ws-test-status" },
      h("span", { class: `ws-badge ${L.statusClass(resp.status)}`, "data-role": "ws-test-code" }, `${resp.status} ${resp.reason || ""}`.trim()),
      h("span", { class: "lkp-hint" }, L.STATUS_HELP[resp.status] || ""), h("span", { class: "lkp-spacer" }),
      h("span", { class: "lkp-hint", "data-role": "ws-test-time" }, `${r.elapsed_ms ?? resp.elapsed_ms} ms · ${resp.size.toLocaleString()} bytes`)));
    else if (r.error) out.push(h("div", { class: "ws-statusline", "data-role": "ws-test-status" }, h("span", { class: "ws-badge bad", "data-role": "ws-test-code" }, r.error.code), h("span", { class: "ws-errtext", "data-role": "ws-test-error" }, r.error.message)));
    if (resp && !r.ok && r.error) out.push(h("p", { class: "ws-errtext", "data-role": "ws-test-error" }, r.error.message));
    if (resp && resp.parse_error) out.push(h("p", { class: "ws-errtext" }, `The answer is not valid JSON: ${resp.parse_error}`));
    const tabs = h("div", { class: "ws-tabs", role: "tablist" }, [["response", "Response"], ["request", "Request sent"], ["fields", `Discovered fields${r.discovery ? ` (${r.discovery.fields.length})` : ""}`]].map(([k, label]) =>
      h("button", { class: `ws-tab${state.tab === k ? " active" : ""}`, type: "button", role: "tab", "data-action": `ws-tab-${k}`, disabled: k === "fields" && !r.discovery, on: { click: () => { state.tab = k; drawTest(); } } }, label)));
    out.push(tabs);
    if (state.tab === "request" && r.request) out.push(h("div", { class: "ws-pane", "data-role": "ws-test-request" },
      h("div", { class: "ws-req" }, h("strong", {}, r.request.method), " ", h("span", { class: "mono" }, r.request.url)),
      h("div", { class: "ws-kv" }, Object.entries(r.request.headers || {}).map(([k, v]) => h("div", { class: "ws-kvrow" }, h("span", { class: "mono ws-k" }, k), h("span", { class: "mono" }, v)))),
      r.request.body ? h("pre", { class: "ws-pre" }, L.prettyJson(r.request.body, 4000)) : h("small", { class: "lkp-hint" }, "No request body."), h("small", { class: "lkp-hint" }, "Credentials are hidden (••••).")));
    else if (state.tab === "fields" && r.discovery) out.push(discoveryView(r.discovery));
    else if (resp) out.push(h("div", { class: "ws-pane", "data-role": "ws-test-response" },
      h("div", { class: "ws-kv" }, Object.entries(resp.headers || {}).map(([k, v]) => h("div", { class: "ws-kvrow" }, h("span", { class: "mono ws-k" }, k), h("span", { class: "mono" }, v)))),
      resp.text ? h("pre", { class: "ws-pre", "data-role": "ws-test-body" }, L.prettyJson(resp.text)) : h("small", { class: "lkp-hint" }, "The answer has no body."), resp.truncated ? h("small", { class: "lkp-hint" }, "Only the first part is shown.") : null));
    return out;
  };
  const discoveryView = (disc) => {
    const arrays = disc.arrays.filter((x) => x.element === "object");
    const recSel = selectEl(state.records ?? "", [["", "No records: the answer is one record"], ...(disc.root_is_array ? [["$", "The whole answer (an array)"]] : []), ...arrays.map((x) => [x.path, `One row per element of ${x.path}`])], (v) => { state.records = v; drawTest(); }, { "data-role": "ws-disc-records" });
    const rows = disc.fields.map((f) => {
      const inArr = f.array && f.array !== state.records;
      return h("div", { class: `lkp-tr ws-tr ws-disc${inArr ? " off" : ""}`, "data-role": "ws-disc-row" },
        h("div", { class: "lkp-td lkp-check" }, checkEl(state.chosen.has(f.path), (v) => { if (v) state.chosen.add(f.path); else state.chosen.delete(f.path); }, { "data-role": "ws-disc-check", "data-path": f.path, "aria-label": `Use ${f.path}` })),
        h("div", { class: "lkp-td mono", title: f.path }, f.path), h("div", { class: "lkp-td mono" }, f.type + (f.nullable ? "?" : "")), h("div", { class: "lkp-td mono ws-sampletext", title: f.sample ?? "" }, f.sample === null || f.sample === undefined ? "null" : f.sample));
    });
    return h("div", { class: "ws-pane ws-disc-wrap", "data-role": "ws-disc" },
      labelled("Records", recSel, { hint: "Choose an array to get one output row per element. Fields inside a different array are greyed: they cannot be read with this choice." }),
      h("div", { class: "lkp-table ws-table" }, h("div", { class: "lkp-thead ws-tr ws-disc" }, ["", "Path", "Type", "Example"].map((x) => h("div", { class: "lkp-th" }, x))), h("div", { class: "lkp-tbody ws-disc-body" }, rows.length ? rows : h("div", { class: "lkp-none" }, "The answer has no fields."))),
      h("div", { class: "lkp-actions" },
        btn("Select all", "ws-disc-all", () => { state.chosen = new Set(disc.fields.filter((f) => !f.array || f.array === state.records).map((f) => f.path)); drawTest(); }),
        btn("Select none", "ws-disc-none", () => { state.chosen = new Set(); drawTest(); }),
        h("span", { class: "lkp-spacer" }),
        btn("Add selected fields to Response", "ws-disc-apply", () => applyDiscovery(disc), { ic: "check", primary: true, title: "Adds output fields to the Response section. Nothing changes until you press this." })),
      h("small", { class: "lkp-hint", "data-role": "ws-disc-hint" }, "Nothing in the mapping changes until you press “Add selected fields to Response”."));
  };
  const applyDiscovery = (disc) => {
    const usable = disc.fields.filter((f) => state.chosen.has(f.path) && (!f.array || f.array === state.records));
    if (!usable.length) { ctx.toast && ctx.toast("Select at least one field first.", "error"); state.note = "Select at least one field first."; drawTest(); return; }
    const existing = c.response.columns, taken = [...incoming(), ...existing.filter((x) => x && x.name).map((x) => x.name)];
    const proposed = L.columnsFromDiscovery(disc.fields, new Set(usable.map((f) => f.path)), state.records, taken);
    const plan = L.mergePlan(existing, proposed);
    const recChange = (c.response.records || "") !== (state.records || "") && existing.length > 0;
    if (recChange && !(typeof window !== "undefined" && window.confirm && window.confirm(`Change the Records path to “${state.records || "(none)"}”? Your ${existing.length} existing response field${existing.length === 1 ? "" : "s"} use paths relative to the current choice and may no longer match.`))) return;
    c.response.records = state.records || "";
    if (!c.response.records) delete c.response.records;
    c.response.columns = [...existing, ...proposed];
    state.note = `Added ${proposed.length} response field${proposed.length === 1 ? "" : "s"}${plan.clash.length ? ` (names that were already in use got a number)` : ""}.`;
    changed(); drawResponse(); drawTest();
  };
  const testBtn = btn("Test API", "ws-test", runTest, { ic: "play", primary: true, title: "Sends one real request built from the test values below. Nothing is saved or changed." });
  function drawTest() {
    const running = state.state === "running";
    if (running) testBtn.setAttribute("disabled", ""); else testBtn.removeAttribute("disabled");
    fill(testBox,
      h("p", { class: "lkp-hint" }, "Sends one real request to the service, built from the settings above and these test values for the incoming fields. Nothing in the mapping is changed. Credentials come from the server's environment."),
      sampleTable(),
      h("div", { class: "lkp-actions" }, testBtn, running ? h("span", { class: "ws-loading", role: "status", "data-role": "ws-test-loading" }, h("span", { class: "spinner" }), " Sending the request…") : null,
        c.method !== "GET" ? h("small", { class: "lkp-hint" }, `A ${c.method} request may change data: you are asked to confirm.`) : null),
      state.state === "error" ? h("p", { class: "ws-errtext", "data-role": "ws-test-failure", role: "alert" }, state.error) : null,
      state.note ? h("p", { class: "ws-note", "data-role": "ws-disc-note", role: "status" }, state.note) : null,
      state.state === "done" ? resultView() : null);
  }
  drawTest(); fullFns.push(drawTest);
  const test = card("ws-test-card", "ws-test-card", "Test API and response discovery", "play", testBox);

  // ================================================================ H Response
  const respBody = h("div", { class: "ws-resp" });
  const outInfo = h("small", { class: "lkp-hint", "data-role": "ws-output-info" });
  const resp = c.response;
  const drawResponse = () => {
    const cols = resp.columns;
    const rows = cols.map((col, i) => h("div", { class: `lkp-tr ws-tr ws-col${col.include === false ? " off" : ""}`, "data-role": "ws-col-row" },
      h("div", { class: "lkp-td lkp-check" }, checkEl(col.include !== false, (v) => { col.include = v ? undefined : false; if (v) delete col.include; changed(); drawResponse(); }, { "data-role": "ws-col-include", title: "Include this field in the output", "aria-label": "Include" })),
      h("div", { class: "lkp-td" }, textEl(col.name ?? "", (v) => { col.name = v; changed(); }, { "data-role": "ws-col-name", placeholder: "OUTPUT_NAME" })),
      h("div", { class: "lkp-td" }, textEl(col.path ?? "", (v) => { col.path = v; changed(); }, { "data-role": "ws-col-path", placeholder: "customer.verification_status" })),
      h("div", { class: "lkp-td" }, selectEl(col.type || "auto", L.COLUMN_TYPES, (v) => { col.type = v; changed(); }, { "data-role": "ws-col-type" })),
      h("div", { class: "lkp-td lkp-check" }, checkEl(col.required === true, (v) => { col.required = v || undefined; if (!v) delete col.required; t(); }, { "data-role": "ws-col-required", title: "Reject the row when the answer has no value for this field", "aria-label": "Required" })),
      h("div", { class: "lkp-td" }, textEl(col.default ?? "", (v) => { col.default = v; t(); }, { "data-role": "ws-col-default", placeholder: "—" })),
      h("div", { class: "lkp-td lkp-act" }, iconBtn("trash", "Delete response field", "ws-col-delete", () => { cols.splice(i, 1); changed(); drawResponse(); }))));
    const keepAll = c.keep_fields === undefined;
    fill(respBody,
      h("div", { class: "ws-row2" },
        labelled("Response format", h("select", { disabled: true, "data-role": "ws-resp-format" }, h("option", {}, "JSON")), { hint: "JSON is the supported answer format." }),
        labelled("Records (JSON path of an array)", textEl(resp.records ?? "", (v) => { resp.records = v; changed(); }, { "data-role": "ws-records", placeholder: "data.items   (empty: the answer is one record)" }), { hint: "With a path, each element of that array becomes an output row. Field paths below are then read from the element; start a path with $ to read from the whole answer ($.status)." })),
      h("div", { class: "lkp-table ws-table" },
        h("div", { class: "lkp-thead ws-tr ws-col" }, ["", "Output field", "JSON path", "Datatype", "Required", "Default", ""].map((x) => h("div", { class: "lkp-th" }, x))),
        h("div", { class: "lkp-tbody" }, rows.length ? rows : h("div", { class: "lkp-none", "data-role": "ws-col-none" }, "No response fields yet. Use Test API to discover them, or add one."))),
      h("div", { class: "lkp-actions" }, btn("Add response field", "ws-col-add", () => { cols.push({ name: "", path: "", type: "auto" }); changed(); drawResponse(); }, { ic: "plus" })),
      h("div", { class: "ws-row3" },
        labelled("When the answer has no record", selectEl(resp.no_records || "null_row", L.NO_RECORDS, (v) => { resp.no_records = v; t(); }, { "data-role": "ws-no-records" })),
        labelled("A value cannot be converted", selectEl(resp.convert_errors || "reject", L.CONVERT_ERRORS, (v) => { resp.convert_errors = v; t(); }, { "data-role": "ws-convert-errors" })),
        labelled("Treat these statuses as “no data”", textEl((resp.accept_status || []).join(", "), (v) => { resp.accept_status = v.split(/[ ,]+/).filter(Boolean).map(Number).filter((n) => Number.isInteger(n)); t(); }, { "data-role": "ws-accept-status", placeholder: "e.g. 404" }), { hint: "These answers are data, not errors." })),
      h("div", { class: "ws-row3" },
        labelled("HTTP status field (optional)", textEl(c.status_field ?? "", (v) => { c.status_field = v; changed(); }, { "data-role": "ws-status-field", placeholder: "WS_STATUS" })),
        labelled("Error text field (optional)", textEl(c.error_field ?? "", (v) => { c.error_field = v; changed(); }, { "data-role": "ws-error-field", placeholder: "WS_ERROR" }), { hint: "Filled when a failed row is kept (see Error handling)." }),
        labelled("Incoming fields", selectEl(keepAll ? "all" : "some", [["all", "Pass all through"], ["some", "Choose the fields to pass through"]], (v) => { if (v === "all") delete c.keep_fields; else c.keep_fields = incoming().slice(); changed(); drawResponse(); }, { "data-role": "ws-keep-mode" }))),
      keepAll ? null : h("div", { class: "ws-keep", "data-role": "ws-keep" }, incoming().map((f) => h("label", { class: "ws-keepitem" }, checkEl(c.keep_fields.includes(f), (v) => { c.keep_fields = v ? [...c.keep_fields, f] : c.keep_fields.filter((x) => x !== f); changed(); }, { "data-role": "ws-keep-field", "data-field": f }), f))),
      outInfo);
    fill(outInfo, outputText());
  };
  const outputText = () => {
    const names = resp.columns.filter((x) => x && x.name && x.include !== false).map((x) => x.name);
    const extra = [c.status_field, c.error_field].filter(Boolean);
    const kept = c.keep_fields === undefined ? `${incoming().length || "all"} incoming field${incoming().length === 1 ? "" : "s"}` : `${c.keep_fields.length} chosen incoming field${c.keep_fields.length === 1 ? "" : "s"}`;
    return `Output: ${kept}${names.length || extra.length ? ` + ${[...names, ...extra].join(", ")}` : ""}.`;
  };
  drawResponse(); fullFns.push(drawResponse); lightFns.push(() => fill(outInfo, outputText()));
  const response = card("ws-response", "ws-response-card", "Response", "braces", respBody);

  // ================================================================ I Error handling
  const errBody = h("div", { class: "ws-err" });
  const r = c.retry;
  const retryNote = h("p", { class: "rk-semantics", "data-role": "ws-retry-text" });
  const drawErr = () => {
    const idem = L.IDEMPOTENT.includes(c.method), n = Number(r.max_retries || 0);
    fill(errBody,
      labelled("When a request fails", selectEl(c.on_error, L.ON_ERROR, (v) => { c.on_error = v; changed(); }, { "data-role": "ws-on-error" }), { hint: "Failures: a status outside 200-299, a timeout, a connection problem, an answer that is not JSON, a required value missing." }),
      h("div", { class: "ws-row4" },
        labelled("Retry count", textEl(r.max_retries ?? 0, (v) => { r.max_retries = v; changed(); }, { "data-role": "ws-retries", inputmode: "numeric" }, () => drawErr())),
        labelled("Retry delay (seconds)", textEl(r.delay_seconds ?? 1, (v) => { r.delay_seconds = v; changed(); }, { "data-role": "ws-retry-delay", inputmode: "decimal", disabled: !n })),
        labelled("Retry policy", selectEl(r.backoff || "exponential", L.BACKOFFS, (v) => { r.backoff = v; changed(); }, { "data-role": "ws-backoff", disabled: !n })),
        labelled("Longest wait (seconds)", textEl(r.max_delay_seconds ?? 60, (v) => { r.max_delay_seconds = v; t(); }, { "data-role": "ws-max-delay", inputmode: "decimal", disabled: !n }), { hint: "Also the longest Retry-After that is honoured." })),
      labelled("Retry on these statuses", textEl((r.statuses || [408, 429, 500, 502, 503, 504]).join(", "), (v) => { r.statuses = v.split(/[ ,]+/).filter(Boolean).map(Number).filter((x) => Number.isInteger(x)); t(); }, { "data-role": "ws-retry-statuses", disabled: !n })),
      h("div", { class: "ws-checks" },
        h("label", { class: "ws-keepitem" }, checkEl(r.respect_retry_after !== false, (v) => { r.respect_retry_after = v; t(); }, { "data-role": "ws-retry-after", disabled: !n }), "Respect Retry-After (429 / 503)"),
        h("label", { class: "ws-keepitem" }, checkEl(r.on_network !== false, (v) => { r.on_network = v; t(); }, { "data-role": "ws-retry-network", disabled: !n }), "Retry timeouts and connection failures"),
        h("label", { class: "ws-keepitem" }, checkEl(r.allow_non_idempotent === true, (v) => { r.allow_non_idempotent = v; changed(); }, { "data-role": "ws-retry-nonidem", disabled: !n || idem }), "Retry non-idempotent requests (POST, PATCH)")),
      idem ? null : labelled("Idempotency key header (optional)", textEl(r.idempotency_key ?? "", (v) => { r.idempotency_key = v; changed(); }, { "data-role": "ws-idem-key", placeholder: "Idempotency-Key", disabled: !n }), { hint: "A fresh key per row, the same on every attempt: lets the service ignore a repeat, which makes retrying a POST safe." }),
      retryNote);
    fill(retryNote, L.retryText(c));
  };
  drawErr(); lightFns.push(() => fill(retryNote, L.retryText(c)));
  const errors = card("ws-errors", "ws-errors-card", "Error handling", "shield", errBody);

  // ================================================================ J Advanced
  const advBody = h("div", { class: "ws-adv" });
  const num = (key, label, ph, hint, role) => labelled(label, textEl(c[key] ?? "", (v) => { if (v.trim() === "") delete c[key]; else c[key] = v; t(); }, { "data-role": role, placeholder: ph, inputmode: "decimal" }), { hint });
  const drawAdv = () => fill(advBody,
    h("div", { class: "ws-row4" },
      num("concurrency", "Requests at once", "1", "1 to 10. Rows are still delivered in order.", "ws-concurrency"),
      num("requests_per_second", "Requests per second", "no limit", "A ceiling for all requests of this node.", "ws-rps"),
      labelled("Largest answer (MB)", textEl(c.max_response_bytes ? Math.round((c.max_response_bytes / 1048576) * 100) / 100 : "", (v) => { const n = Number(v); if (v.trim() === "") delete c.max_response_bytes; else c.max_response_bytes = Number.isFinite(n) ? Math.round(n * 1048576) : v; t(); }, { "data-role": "ws-max-mb", placeholder: "10", inputmode: "decimal" }), { hint: "A larger answer is refused, not held in memory." }),
      num("max_records", "Most records per answer", "100000", "", "ws-max-records")),
    h("div", { class: "ws-checks" },
      h("label", { class: "ws-keepitem" }, checkEl(c.follow_redirects === true, (v) => { c.follow_redirects = v; t(); }, { "data-role": "ws-redirects", disabled: c.method !== "GET" }), "Follow redirects (GET only, at most 5, every address is checked again)"),
      h("label", { class: "ws-keepitem" }, checkEl(c.cache_identical_requests === true, (v) => { c.cache_identical_requests = v; t(); }, { "data-role": "ws-cache", disabled: c.method !== "GET" }), "Reuse the answer of an identical GET request within the run"),
      h("label", { class: "ws-keepitem" }, checkEl(c.preview_calls === true, (v) => { c.preview_calls = v; t(); }, { "data-role": "ws-preview-calls", disabled: c.method === "GET" }), "Allow Data Preview to call this service (it sends at most 25 requests)")),
    h("small", { class: "lkp-hint" }, "Data Preview always calls a GET service for the first 25 rows; other methods only when the last box is ticked. A run always sends every request. TLS certificates are always verified. Addresses on private networks or loopback are refused unless the administrator allows them (DFX_WS_ALLOWED_HOSTS)."));
  drawAdv();
  const advanced = card("ws-advanced", "ws-advanced-card", "Advanced", "sliders", advBody);

  // ================================================================ checks and last run
  const problems = h("ul", { class: "lkp-problems", "data-role": "ws-problems" });
  const drawProblems = () => {
    const own = L.localProblems(c, incoming(), params().map((p) => p.name));
    const engine = (ctx.engineMessages ? ctx.engineMessages(node) : []).map((m) => String(m).replace(/^\[[^\]]+\]\s*/, ""));
    const all = [...own, ...engine.filter((m) => !own.some((o) => o.toLowerCase().includes(m.toLowerCase().slice(0, 30))))];
    fill(problems, [...new Set(all)].map((m) => h("li", {}, m)));
    problems.hidden = all.length === 0;
  };
  drawProblems(); lightFns.push(drawProblems);
  const stats = h("div", { class: "rk-stats", "data-role": "ws-stats" });
  const drawStats = () => {
    const st = ctx.lastStats ? ctx.lastStats(node) : null, x = st && st.details;
    fill(stats, x ? h("small", { class: "lkp-hint" }, `Last run: ${x.requests_sent ?? 0} request${x.requests_sent === 1 ? "" : "s"} (${x.retries ?? 0} retr${x.retries === 1 ? "y" : "ies"}), HTTP ${x.status_codes || "—"}, ${x.rows_generated ?? st.rows_out ?? 0} rows out, ${st.rejected ?? 0} rejected, average ${x.avg_ms ?? 0} ms.`) : null);
  };
  drawStats(); lightFns.push(drawStats);

  let seen = JSON.stringify([incoming(), types()]);
  if (ctx.onFields) ctx.onFields(() => { const now = JSON.stringify([incoming(), types()]); if (now !== seen) { seen = now; fullFns.forEach((fn) => fn()); } light(); });
  return h("div", { class: "ws", "data-role": "ws-panel" }, general, service, auth, headers, query, bodyCard, test, response, errors, advanced, problems, stats);
}

const clone = (x) => JSON.parse(JSON.stringify(x));
