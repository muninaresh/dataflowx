"""M35 manual check through the REAL backend (needs the running stack, see README.md in this folder): register, save the Masking test mapping,
reload it, check the engine's validation messages through /analyze and /validate, run it and look at the output files.
Paths assume backend on 127.0.0.1:8765 and the data root in DFX_DATA_ROOT (default /tmp/dfxdata). Writes /tmp/ids.json and /tmp/sess.json for m35_ui.mjs."""
import csv, json, os, time, urllib.request, urllib.error
B = "http://127.0.0.1:8765/api/v1"; tok = org = None
ROOT = os.environ.get("DFX_DATA_ROOT", "/tmp/dfxdata")
SAMPLE = os.path.join(os.path.dirname(__file__), "..", "..", "samples", "m35_masking_transformation_test.json")
results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + (f"  :: {str(detail)[:200]}" if detail else ""))
def call(method, path, body=None):
    req = urllib.request.Request(B + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok, "X-Org-Id": org} if tok else {})})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or "null")
email = f"m35-{int(time.time())}@example.com"
call("POST", "/auth/register", {"org_name": "M35 Org", "email": email, "display_name": "M35", "password": "m35-test-password"})
s, r = call("POST", "/auth/login", {"email": email, "password": "m35-test-password"}); tok = r["access_token"]; o = r["organizations"][0]; org = o.get("id") or o.get("organization_id") or o.get("org_id")
json.dump({"token": tok, "org": org}, open("/tmp/sess.json", "w"))
s, ws = call("GET", "/workspaces"); wid = ws[0]["id"] if isinstance(ws, list) else ws["items"][0]["id"]
s, p = call("POST", "/projects", {"workspace_id": wid, "name": "M35 Project " + time.strftime("%H%M%S")}); pid = p["id"]
spec = json.load(open(SAMPLE))
s, m = call("POST", f"/projects/{pid}/mappings", {"name": "M35_MASKING_TRANSFORMATION_TEST", "spec": spec}); mid = m["id"]
check("save: the test mapping is created through the real persistence API", s in (200, 201), s)
json.dump({"pid": pid, "mid": mid, "wid": wid}, open("/tmp/ids.json", "w"))
s, g = call("GET", f"/mappings/{mid}"); check("reload: the stored spec is identical to the saved one (all five Masking nodes, every rule)", g["spec"] == spec)
s, lst = call("GET", f"/projects/{pid}/mappings"); items = lst if isinstance(lst, list) else lst.get("items", [])
check("explorer list: the mapping is listed by name", any(i.get("name") == "M35_MASKING_TRANSFORMATION_TEST" for i in items), [i.get("name") for i in items])
s, v = call("POST", f"/mappings/{mid}/validate", {}); check("validate: the stored mapping is valid", v.get("valid") is True, v.get("errors"))
def variant(fn):
    sp = json.loads(json.dumps(spec)); fn([n for n in sp["nodes"] if n["id"] == "msk_t1_all_techniques"][0]["config"]); return sp
def analyze(label, fn, expect):
    s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": variant(fn)}); errs = " | ".join(e for e in a.get("errors", []) if "msk_t1" in e)
    check(f"analyze [{label}]: {expect!r} reported", expect in errs and a.get("valid") is False, errs[:160])
analyze("unknown column", lambda c: c["rules"].append({"column": "NOPE", "technique": "full"}), "does not exist upstream")
analyze("duplicate rule", lambda c: c["rules"].append({"column": "EMAIL", "technique": "null"}), "already has a rule")
analyze("constant without value", lambda c: c["rules"][5].pop("value"), "replacement value is required")
analyze("partial retaining nothing", lambda c: c["rules"][3].update(keep_suffix=0), "at least one character to retain")
analyze("bad condition", lambda c: c["rules"][8]["branches"][0].update(condition="COUNTRY = ("), "condition")
analyze("unknown field in condition", lambda c: c["rules"][8]["branches"][0].update(condition="NOPE = 1"), "unknown field")
analyze("type mismatch in condition", lambda c: c["rules"][8]["branches"][0].update(condition="CUSTOMER_ID = 'x'"), "data type mismatch")
analyze("deterministic without key", lambda c: c.update(mode="deterministic"), "needs a key")
analyze("literal secret as key", lambda c: c.update(mode="deterministic", key_ref="this-is-the-secret-itself-123"), "never stored")
analyze("setting of another technique", lambda c: c["rules"][1].update(keep_suffix=2), "does not apply")
analyze("output name clash", lambda c: c["rules"][1].update(output="EMAIL"), "already exists upstream")
s, sv = call("PUT", f"/mappings/{mid}/spec", {"spec": variant(lambda c: c["rules"].append({"column": "NOPE", "technique": "full"}))}); check("an invalid draft can be saved like any other transformation", s == 200, s)
s, v = call("POST", f"/mappings/{mid}/validate", {}); check("validate refuses the stored invalid draft", v.get("valid") is False)
s, r = call("POST", f"/mappings/{mid}/run", {"draft": True}); res = r.get("result") or {}
check("run refuses it, with validation errors and no data written", r.get("status") == "failed" and res.get("validation_errors"), json.dumps(res.get("validation_errors"))[:160])
s, sv = call("PUT", f"/mappings/{mid}/spec", {"spec": spec}); check("good spec saved again", s == 200)
s, r = call("POST", f"/mappings/{mid}/run", {"draft": True})
res = r.get("result") or {}
check("run: normal execution workflow finishes (succeeded with the 2 intended rejects)", r.get("status") == "succeeded_with_warnings" and res.get("rejected_total") == 2, f"{r.get('status')} rejected={res.get('rejected_total')} balanced={res.get('balanced')}")
check("run: the numbers balance", res.get("balanced") is True)
st = r.get("node_stats") or r.get("stats") or {}
blob = json.dumps(r)
for secret in ("john.smith", "John Smith", "9876543210", "123456789012", "ABC123456789", "not-an-email", "another@mail.org"):
    check(f"run result and log contain no original value ({secret!r})", secret not in blob)
def rows(name): return list(csv.DictReader(open(os.path.join(ROOT, "target_files", name), encoding="utf-8")))
t1 = rows("m35_t1_all_techniques.csv")
check("target t1: 6 rows; name fully masked; phone/account keep 4 digits; salary constant; city symbol", len(t1) == 6 and t1[0]["CUSTOMER_NAME"] == "X" * 10 and t1[0]["PHONE_NUMBER"] == "XXXXXX3210" and t1[0]["ACCOUNT_NUMBER"] == "XXXXXXXX9012" and t1[0]["SALARY"] == "50000.00" and t1[0]["CITY"] == "#" * 9, t1[0])
check("target t1: email keeps a valid structure; downstream Expression saw the masked values", t1[0]["EMAIL"].endswith("@example.com") and t1[0]["NAME_LENGTH"] == "10" and t1[0]["PHONE_VISIBLE"] == "3210")
check("target t1: NULL row stays NULL (no value invented)", t1[5]["CUSTOMER_NAME"] == "" and t1[5]["EMAIL"] == "")
rej = open(os.path.join(ROOT, "target_files", "m35_rejects.csv"), encoding="utf-8").read()
check("reject file: 2 rows, every masked column hidden, no original value", rej.count("MASK_ERROR") == 2 and "not-an-email" not in rej and "31/02/2000" not in rej, rej[:200])
s, lin = call("GET", f"/mappings/{mid}") ; print("passed", sum(results), "of", len(results))
