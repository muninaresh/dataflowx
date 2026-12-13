"""M36 manual check through the REAL backend (running stack, see README.md in this folder): register, save the Normalizer test mapping, reload it,
check the engine's validation messages through /analyze and /validate, preview, run it and compare the output files with the expected rows.
Backend on 127.0.0.1:8765, data root DFX_DATA_ROOT (default /tmp/dfxdata, must hold samples/source_files). Writes /tmp/ids.json and /tmp/sess.json for m36_ui.mjs."""
import csv, json, os, time, urllib.request, urllib.error
B = "http://127.0.0.1:8765/api/v1"; tok = org = None
ROOT = os.environ.get("DFX_DATA_ROOT", "/tmp/dfxdata")
SAMPLE = os.path.join(os.path.dirname(__file__), "..", "..", "samples", "m36_normalizer_test_mapping.json")
results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + (f"  :: {str(detail)[:240]}" if (detail and not ok) else ""))
def call(method, path, body=None):
    req = urllib.request.Request(B + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok, "X-Org-Id": org} if tok else {})})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or "null")
email = f"m36-{int(time.time())}@example.com"
call("POST", "/auth/register", {"org_name": "M36 Org", "email": email, "display_name": "M36", "password": "m36-test-password"})
s, r = call("POST", "/auth/login", {"email": email, "password": "m36-test-password"}); tok = r["access_token"]; o = r["organizations"][0]; org = o.get("id") or o.get("organization_id") or o.get("org_id")
json.dump({"token": tok, "org": org}, open("/tmp/sess.json", "w"))
s, ws = call("GET", "/workspaces"); wid = ws[0]["id"] if isinstance(ws, list) else ws["items"][0]["id"]
s, p = call("POST", "/projects", {"workspace_id": wid, "name": "M36 Project " + time.strftime("%H%M%S")}); pid = p["id"]
spec = json.load(open(SAMPLE))
s, m = call("POST", f"/projects/{pid}/mappings", {"name": "M36_Normalizer_Test_Mapping", "spec": spec}); mid = m["id"]
check("save: the test mapping is created through the real persistence API", s in (200, 201), s)
json.dump({"pid": pid, "mid": mid, "wid": wid}, open("/tmp/ids.json", "w"))
s, g = call("GET", f"/mappings/{mid}"); check("reload: the stored spec is identical to the saved one (all six Normalizer nodes, every setting)", g["spec"] == spec)
s, lst = call("GET", f"/projects/{pid}/mappings"); items = lst if isinstance(lst, list) else lst.get("items", [])
check("explorer list: the mapping is listed by name", any(i.get("name") == "M36_Normalizer_Test_Mapping" for i in items), [i.get("name") for i in items])
s, v = call("POST", f"/mappings/{mid}/validate", {}); check("validate: the stored mapping is valid", v.get("valid") is True, v.get("errors"))

def variant(node, fn):
    sp = json.loads(json.dumps(spec)); fn([n for n in sp["nodes"] if n["id"] == node][0]["config"]); return sp
def analyze(label, fn, expect, node="nrm_t1_skills"):
    s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": variant(node, fn)}); errs = " | ".join(e for e in a.get("errors", []) if node in e)
    check(f"analyze [{label}]: {expect!r} reported", expect in errs and a.get("valid") is False, errs[:200])
analyze("no group", lambda c: c.update(groups=[]), "no repeating group is configured")
analyze("group without columns", lambda c: c["groups"][0].update(columns=[]), "has no input columns")
analyze("unknown input column", lambda c: c["groups"][0]["columns"].append({"column": "NOPE", "occurrence": 4, "enabled": True}), "does not exist upstream")
analyze("duplicate occurrence", lambda c: c["groups"][0]["columns"][1].update(occurrence=1), "occurrence numbers must be unique")
analyze("invalid output name", lambda c: c["groups"][0].update(output="bad name"), "is not a valid name")
analyze("output clashes with a kept field", lambda c: c["groups"][0].update(output="EMP_NAME"), "used twice in the output")
analyze("column in two groups", lambda c: c["groups"].append({"name": "B", "output": "B", "type": "auto", "enabled": True, "columns": [{"column": "SKILL_1", "occurrence": 1, "enabled": True}]}), "assigned to both group")
analyze("aligned with group field", lambda c: (c["groups"].append({"name": "B", "output": "B", "type": "auto", "enabled": True, "columns": [{"column": "EMP_NAME", "occurrence": 1, "enabled": True}]}), c.update(multi_group="align", group_field="G")), "cannot be used when several groups are aligned")
# a downstream node that uses a column the Normalizer removed
sp = json.loads(json.dumps(spec)); [n for n in sp["nodes"] if n["id"] == "exp_t1b_check"][0]["config"]["outputs"][0]["expr"] = "LENGTH(SKILL_1)"
s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": sp}); check("analyze: a downstream Expression using a repeating column (gone after the Normalizer) is reported", a.get("valid") is False and any("SKILL_1" in e for e in a.get("errors", [])), a.get("errors"))
s, a = call("POST", f"/mappings/{mid}/analyze", {"spec": spec}); fl = a.get("fields", {})
check("analyze: output fields of the Normalizer are known before any run (t1, t3)", fl.get("nrm_t1_skills") == ["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE"] and fl.get("nrm_t3_sequential") == ["EMP_ID", "EMP_NAME", "SKILL", "CERT", "GROUP_NAME", "OCCURRENCE"], {k: fl.get(k) for k in ("nrm_t1_skills", "nrm_t3_sequential")})
s, sv = call("PUT", f"/mappings/{mid}/spec", {"spec": variant("nrm_t1_skills", lambda c: c.update(groups=[]))}); check("an invalid draft can be saved like any other transformation", s == 200, s)
s, v = call("POST", f"/mappings/{mid}/validate", {}); check("validate refuses the stored invalid draft", v.get("valid") is False)
s, r = call("POST", f"/mappings/{mid}/run", {"draft": True}); res = r.get("result") or {}
check("run refuses it, with validation errors and no data written", r.get("status") == "failed" and res.get("validation_errors"), json.dumps(res.get("validation_errors"))[:200])
s, sv = call("PUT", f"/mappings/{mid}/spec", {"spec": spec}); check("good spec saved again", s == 200)
s, pv = call("POST", f"/mappings/{mid}/preview", {"node_id": "nrm_t1_skills", "spec": spec})
out = ((pv or {}).get("outputs") or [{}])[0]
check("preview: 9 rows, the same columns and rows as the run", out.get("row_count") == 9 and [c["name"] for c in out.get("columns", [])] == ["EMP_ID", "EMP_NAME", "SKILL", "OCCURRENCE"], str(pv)[:200])
s, r = call("POST", f"/mappings/{mid}/run", {"draft": True}); res = r.get("result") or {}
check("run: normal execution workflow finishes (succeeded with the 1 intended reject)", r.get("status") in ("succeeded_with_warnings", "succeeded") and res.get("rejected_total") == 1, f"{r.get('status')} rejected={res.get('rejected_total')} balanced={res.get('balanced')}")
check("run: the numbers balance", res.get("balanced") is True)
nodes = res.get("nodes") or {}
check("run: Normalizer statistics (t1: 5 records in, 9 rows out, 6 values skipped, 1 record without a row)", (nodes.get("nrm_t1_skills") or {}).get("rows_in") == 5 and nodes["nrm_t1_skills"].get("rows_out") == 9 and nodes["nrm_t1_skills"].get("details", {}).get("values_skipped") == 6 and nodes["nrm_t1_skills"]["details"].get("records_without_output") == 1, nodes.get("nrm_t1_skills"))
def rows(name): return list(csv.reader(open(os.path.join(ROOT, "target_files", name), encoding="utf-8")))
t1 = rows("m36_t1_skills.csv")
check("target t1: exactly the 9 expected rows, Michael (104) has none", t1 == [["EMP_ID","EMP_NAME","SKILL","OCCURRENCE"],["101","John","Java","1"],["101","John","Python","2"],["101","John","SQL","3"],["102","David","Python","1"],["103","Sarah","Java","1"],["103","Sarah","SQL","2"],["105","Priya","Python","1"],["105","Priya","Java","2"],["105","Priya","Scala","3"]], t1)
check("target t1b: the downstream Expression saw the generated fields", [r[4] for r in rows("m36_t1b_expression.csv")[1:]] == ["4","6","3","6","4","3","6","4","5"])
check("target t2: phones with PHONE_TYPE", len(rows("m36_t2_phones.csv")) == 7 and rows("m36_t2_phones.csv")[1] == ["101","John","9876543210","PHONE_1"])
check("target t3: sequential groups, 8 rows", len(rows("m36_t3_sequential.csv")) == 9)
check("target t4: aligned groups, 5 rows", len(rows("m36_t4_align.csv")) == 6)
check("target t5: Bob's record rejected, 4 rows written", len(rows("m36_t5_scores.csv")) == 5)
rej = open(os.path.join(ROOT, "target_files", "m36_rejects.csv"), encoding="utf-8").read()
check("reject file: one NORMALIZER_ERROR for Bob", rej.count("NORMALIZER_ERROR") == 1 and "Bob" in rej, rej[:200])
s, lin = call("GET", f"/mappings/{mid}"); check("the mapping can still be read after the run", s == 200)
print("passed", sum(results), "of", len(results))
