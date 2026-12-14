"""M37 manual check through the REAL backend (running stack, see README.md in this folder): register, save the Sequence Generator test mapping,
reload it, check the engine's validation messages through /analyze and /validate, preview, run it and compare the output files with the values
written by hand; the exhaustion mapping must fail with SEQUENCE_EXHAUSTED and write nothing; a persistent sequence continues between two runs.
Backend on 127.0.0.1:8765, data root DFX_DATA_ROOT (default /tmp/dfxdata, must hold source_files/). Writes /tmp/ids37.json and /tmp/sess.json for m37_ui.mjs."""
import csv, json, os, time, urllib.request, urllib.error
B = "http://127.0.0.1:8765/api/v1"; tok = org = None
ROOT = os.environ.get("DFX_DATA_ROOT", "/tmp/dfxdata")
HERE = os.path.dirname(__file__)
SAMPLE = os.path.join(HERE, "..", "..", "samples", "m37_sequence_generator_test.json")
EXHAUST = os.path.join(HERE, "..", "fixtures", "m37_sequence_exhaustion_test.json")
results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + (f"  :: {str(detail)[:300]}" if (detail and not ok) else ""))
def call(method, path, body=None):
    req = urllib.request.Request(B + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok, "X-Org-Id": org} if tok else {})})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or "null")
email = f"m37-{int(time.time())}@example.com"
call("POST", "/auth/register", {"org_name": "M37 Org", "email": email, "display_name": "M37", "password": "m37-test-password"})
s, r = call("POST", "/auth/login", {"email": email, "password": "m37-test-password"}); tok = r["access_token"]; o = r["organizations"][0]; org = o.get("id") or o.get("organization_id") or o.get("org_id")
json.dump({"token": tok, "org": org}, open("/tmp/sess.json", "w"))
s, ws = call("GET", "/workspaces"); wid = ws[0]["id"] if isinstance(ws, list) else ws["items"][0]["id"]
s, p = call("POST", "/projects", {"workspace_id": wid, "name": "M37 Project " + time.strftime("%H%M%S")}); pid = p["id"]
spec = json.load(open(SAMPLE)); exh = json.load(open(EXHAUST))
s, m = call("POST", f"/projects/{pid}/mappings", {"name": "M37_Sequence_Generator_Test", "spec": spec}); mid = m["id"]
check("save: the test mapping is created through the real persistence API", s in (200, 201), s)
s, m2 = call("POST", f"/projects/{pid}/mappings", {"name": "M37_Sequence_Exhaustion_Test", "spec": exh}); xid = m2["id"]
json.dump({"pid": pid, "mid": mid, "xid": xid, "wid": wid}, open("/tmp/ids37.json", "w"))
s, g = call("GET", f"/mappings/{mid}"); check("reload: the stored spec is identical to the saved one (every node and setting)", g["spec"] == spec)
s, lst = call("GET", f"/projects/{pid}/mappings"); items = lst if isinstance(lst, list) else lst.get("items", [])
check("explorer list: the mapping is listed by name", any(i.get("name") == "M37_Sequence_Generator_Test" for i in items), [i.get("name") for i in items])
s, v = call("POST", f"/mappings/{mid}/validate", {}); check("validate: the stored mapping is valid", v.get("valid") is True, v.get("errors"))

def variant(node, fn, base=spec):
    sp = json.loads(json.dumps(base)); fn([n for n in sp["nodes"] if n["id"] == node][0]["config"]); return sp
def analyze(label, fn, expect, node="seq_t1"):
    s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": variant(node, fn)}); errs = " | ".join(e for e in a.get("errors", []) if node in e)
    check(f"analyze [{label}]: {expect!r} reported", expect in errs and a.get("valid") is False, errs[:240])
analyze("increment 0", lambda c: c.update(increment_by=0), "Increment By cannot be 0")
analyze("start not a number", lambda c: c.update(start_value="abc"), "Start Value must be a whole number")
analyze("end below start", lambda c: c.update(start_value=10, end_value=5), "End Value 5 is below Start Value 10")
analyze("end above start, negative step", lambda c: c.update(start_value=5, increment_by=-1, end_value=10), "End Value 10 is above Start Value 5")
analyze("out of datatype range", lambda c: c.update(data_type="smallint", start_value=40000), "outside the range of SMALLINT")
analyze("unsupported datatype", lambda c: c.update(data_type="float"), "Data Type 'float' is not supported")
analyze("cycle without end", lambda c: c.update(cycle=True), "Cycle needs an End Value")
analyze("output name clashes with an incoming field", lambda c: c.update(nextval_field="ORDER_ID"), "same name as an incoming field")
analyze("invalid sequence name", lambda c: c.update(sequence_name="1bad"), "Sequence Name '1bad' is not valid")
sp = json.loads(json.dumps(spec)); [n for n in sp["nodes"] if n["id"] == "exp_t15"][0]["config"]["outputs"][0]["expr"] = "NEXTVAL + NOPE"
s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": sp}); check("analyze: a downstream Expression using an unknown column is reported", a.get("valid") is False and any("NOPE" in e for e in a.get("errors", [])), a.get("errors"))
s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": spec}); fl = a.get("fields", {})
check("analyze: NEXTVAL and CURRVAL are known before any run, and reach the Expression and the Target", fl.get("seq_t1") == ["ORDER_ID", "CUSTOMER", "STATUS", "AMOUNT", "NEXTVAL", "CURRVAL"] and fl.get("exp_t15", [])[-1:] == ["ORDER_KEY"] and "NEXTVAL" in fl.get("exp_t15", []), {k: fl.get(k) for k in ("seq_t1", "exp_t15")})
s, sv = call("PUT", f"/mappings/{mid}/spec", {"spec": variant("seq_t1", lambda c: c.update(increment_by=0))}); check("an invalid draft can be saved like any other transformation", s == 200, s)
s, v = call("POST", f"/mappings/{mid}/validate", {}); check("validate refuses the stored invalid draft", v.get("valid") is False)
s, r = call("POST", f"/mappings/{mid}/run", {"draft": True}); res = r.get("result") or {}
check("run refuses it, with validation errors and no data written", r.get("status") == "failed" and res.get("validation_errors"), json.dumps(res.get("validation_errors"))[:200])
s, sv = call("PUT", f"/mappings/{mid}/spec", {"spec": spec}); check("good spec saved again", s == 200)
s, pv = call("POST", f"/mappings/{mid}/preview", {"node_id": "seq_t2", "spec": spec})
out = ((pv or {}).get("outputs") or [{}])[0]
check("preview: 12 rows, NEXTVAL / CURRVAL from 1000, the same as the run", out.get("row_count") == 12 and [c["name"] for c in out.get("columns", [])][-2:] == ["NEXTVAL", "CURRVAL"] and [r_["NEXTVAL"] for r_ in out.get("rows", [])][:3] == [1000, 1001, 1002], str(pv)[:300])
s, r = call("POST", f"/mappings/{mid}/run", {"draft": True}); res = r.get("result") or {}
check("run: normal execution finishes (succeeded, nothing rejected)", r.get("status") == "succeeded" and res.get("rejected_total") == 0, f"{r.get('status')} {res.get('error')} {res.get('validation_errors')}")
check("run: the numbers balance", res.get("balanced") is True)
nodes = res.get("nodes") or {}
d = (nodes.get("seq_t2") or {}).get("details", {})
check("run: Sequence Generator statistics (t2: 12 values, 1000..1011, next 1012, completed)", (nodes.get("seq_t2") or {}).get("rows_out") == 12 and d.get("first_value") == 1000 and d.get("last_value") == 1011 and d.get("next_value") == 1012 and d.get("status") == "completed", d)
check("run: the cycle node reports its wraps as a warning", any("values repeat" in w.get("message", "") for w in res.get("warnings", [])), res.get("warnings"))
check("run: the empty source gives no value and no error", (nodes.get("seq_t6") or {}).get("details", {}).get("status") == "not_started" and (nodes.get("seq_t6") or {}).get("rows_in") == 0)
def rows(name): return list(csv.DictReader(open(os.path.join(ROOT, "target_files", name), encoding="utf-8")))
def col(name, c="NEXTVAL"): return [int(r_[c]) for r_ in rows(name)]
check("target t1: 1..12", col("m37_t1_basic.csv") == list(range(1, 13)))
check("target t2: 1000..1011", col("m37_t2_start1000.csv") == list(range(1000, 1012)))
check("target t3: 10, 15, 20 ...", col("m37_t3_increment5.csv") == [10 + 5 * i for i in range(12)])
check("target t4: 100, 90, 80 ...", col("m37_t4_negative.csv") == [100 - 10 * i for i in range(12)])
check("target t8: 1..5, 1..5, 1, 2 (cycle)", col("m37_t8_cycle.csv") == [1, 2, 3, 4, 5] * 2 + [1, 2])
check("target t9: SMALLINT ends exactly at 32767", col("m37_t9_smallint.csv") == list(range(32756, 32768)))
check("target t13: CURRVAL equals the NEXTVAL of its own row", col("m37_t13_currval.csv") == col("m37_t13_currval.csv", "CURRVAL") == [100 + 10 * i for i in range(12)])
t15 = rows("m37_t15_downstream.csv"); check("target t15: the Expression built keys from NEXTVAL", t15[0]["ORDER_KEY"] == "ORD-5001-000100" and t15[11]["ORDER_KEY"] == "ORD-5012-000111", t15[:1])
check("target t6: empty input gives a file with no rows", rows("m37_t6_empty.csv") == [])
# exhaustion
s, r = call("POST", f"/mappings/{xid}/run", {"draft": True}); res = r.get("result") or {}
check("exhaustion: the run fails with SEQUENCE_EXHAUSTED, naming the End Value", r.get("status") == "failed" and "SEQUENCE_EXHAUSTED" in str(res.get("error")) and "End Value 5" in str(res.get("error")), res.get("error"))
check("exhaustion: nothing was written (rolled back)", (res.get("targets") or {}).get("tgt_exhaust", {}).get("status") == "rolled_back" and not os.path.exists(os.path.join(ROOT, "target_files", "m37_t7_exhaustion.csv")))
# persistent: two runs continue
pers = json.loads(json.dumps(exh)); pn = [n for n in pers["nodes"] if n["id"] == "seq_exhaust"][0]["config"]
pn.clear(); pn.update(sequence_name="api_check_" + str(int(time.time())), scope="persistent", start_value=500, increment_by=5)
pers["nodes"][2]["config"]["path"] = "target_files/m37_persistent.csv"
s, m3 = call("POST", f"/projects/{pid}/mappings", {"name": "M37_Persistent_Sequence", "spec": pers}); prid = m3["id"]
s, a = call("POST", f"/mappings/{prid}/analyze", {"spec": pers}); meta = (a.get("meta") or {}).get("seq_exhaust") or {}
check("persistent: the designer is told that the sequence has not been used yet (read-only)", meta.get("stored") is False and meta.get("scope") == "persistent", meta)
s, r1 = call("POST", f"/mappings/{prid}/run", {"draft": True}); a1 = col("m37_persistent.csv")
s, r2 = call("POST", f"/mappings/{prid}/run", {"draft": True}); a2 = col("m37_persistent.csv")
check("persistent: run 1 gives 500..555, run 2 continues with 560..615", a1 == [500 + 5 * i for i in range(12)] and a2 == [560 + 5 * i for i in range(12)], (a1[:2], a2[:2]))
s, a = call("POST", f"/mappings/{prid}/analyze", {"spec": pers}); meta = (a.get("meta") or {}).get("seq_exhaust") or {}
check("persistent: the designer now sees the stored position (620)", meta.get("stored") is True and meta.get("stored_next") == 620 and meta.get("definition_matches") is True, meta)
s, pv = call("POST", f"/mappings/{prid}/preview", {"node_id": "seq_exhaust", "spec": pers}); first = ((pv.get("outputs") or [{}])[0].get("rows") or [{}])[0].get("NEXTVAL")
s, a = call("POST", f"/mappings/{prid}/analyze", {"spec": pers}); meta = (a.get("meta") or {}).get("seq_exhaust") or {}
check("persistent: a preview shows 620 and does not move the stored sequence", first == 620 and meta.get("stored_next") == 620, (first, meta))
pers2 = json.loads(json.dumps(pers)); [n for n in pers2["nodes"] if n["id"] == "seq_exhaust"][0]["config"]["increment_by"] = 7
s, r3 = call("POST", f"/mappings/{prid}/run", {"draft": True}); s, sv = call("PUT", f"/mappings/{prid}/spec", {"spec": pers2}); s, r3 = call("POST", f"/mappings/{prid}/run", {"draft": True})
check("persistent: a changed definition is refused with a clear message", r3.get("status") == "failed" and "different definition" in str((r3.get("result") or {}).get("error")), (r3.get("result") or {}).get("error"))
s, g = call("GET", f"/mappings/{mid}"); check("the mapping can still be read after the runs", s == 200)
print("passed", sum(results), "of", len(results))
