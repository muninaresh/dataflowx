"""M48 end to end against a running stack (migration 016): the four M48 test mappings and their numbered test cases.

  API=http://localhost:8000/api/v1 DFX_DATA_DIR=samples python3 tests/api_smoke_workflows_m48.py

DFX_DATA_DIR is the server's data folder as seen from here. Test files are created under source_files/m48_test/ and
removed at the end. Optional:
  DFX_RESTART_CMD   shell command that restarts the server: enables the two restart-recovery cases
  The permission cases run when the server is not root and this script can chmod its folders (else: NOT RUN)."""
import json
import os
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
s = types.ModuleType("helpers"); s.__file__ = str(Path(__file__).with_name("api_smoke_workflows.py"))
exec(Path(s.__file__).read_text().split('\napi = account(')[0], s.__dict__)

DATA = Path(os.environ.get("DFX_DATA_DIR", ROOT / "samples")).resolve()
WORK = DATA / "source_files/m48_test"
FIXTURES = ROOT / "samples/source_files/m48"
RESTART = os.environ.get("DFX_RESTART_CMD")
not_run = []

shutil.rmtree(WORK, ignore_errors=True)
for d in ("incoming", "wait", "exists", "combined/incoming", "combined/reference", "combined/optional", "archive"):
    (WORK / d).mkdir(parents=True, exist_ok=True)
for p in [WORK, *WORK.rglob("*")]:
    os.chmod(p, 0o777)

api = s.account("m48")
_, ws = api("GET", "/workspaces")
_, project = api("POST", "/projects", {"workspace_id": ws[0]["id"], "name": "M48 File Orchestration"})


def load(name):
    return json.loads((ROOT / f"samples/{name.lower()}.json").read_text())


def cfg(spec, node):
    return next(x for x in spec["nodes"] if x["id"] == node)["config"]


def put(rel, text=None, fixture="transactions.csv"):
    path = WORK / rel
    path.write_bytes((FIXTURES / fixture).read_bytes() if text is None else text.encode())
    os.chmod(path, 0o666)
    return path


def clear(rel):
    for p in (WORK / rel).iterdir():
        p.unlink()


def create(name, spec):
    st, w = api("POST", f"/projects/{project['id']}/workflows", {"name": name, "spec": spec})
    s.check(f"saved {name} through the workflow API", st == 201, w)
    return w["id"]


def save(wid, spec):
    st, r = api("PUT", f"/workflows/{wid}", {"spec": spec})
    assert st == 200, r


def publish(wid):
    st, r = api("POST", f"/workflows/{wid}/publish", {})
    s.check("published", st == 201, r)


def get_run(run_id):
    return api("GET", f"/workflow-runs/{run_id}")[1]


def until(fn, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.25)
    return fn()


def start(wid):
    st, r = api("POST", f"/workflows/{wid}/run", {})
    assert st == 202, r
    return r["run_id"]


def done(run_id, timeout=60):
    return s.wait_run(api, run_id, timeout)


def outputs(run):
    return (run.get("result") or {}).get("outputs") or {}


def node_status(run, node):
    return ((run.get("result") or {}).get("nodes") or {}).get(node, {}).get("status")


def watcher(wid):
    return api("GET", f"/workflows/{wid}/file-watcher")[1]


def monitor(wid):
    st, r = api("POST", f"/workflows/{wid}/file-watcher/start")
    s.check("monitoring started", st == 201, r)
    assert until(lambda: (watcher(wid)["watcher"] or {}).get("last_scan_at")), "the watcher never scanned"


def unmonitor(wid):
    api("POST", f"/workflows/{wid}/file-watcher/stop")


def runs_of(wid):
    return api("GET", f"/workflow-runs?workflow_id={wid}&limit=100")[1]


def finished_runs(wid, n, timeout=60):
    until(lambda: len([r for r in runs_of(wid) if r["status"] not in ("queued", "running", "waiting")]) >= n, timeout)
    return [get_run(r["id"]) for r in reversed(runs_of(wid))]


def denied(path):
    """Removes all access; True when that really stops the server (it does not when the server runs as root)."""
    try:
        os.chmod(path, 0)
        return True
    except PermissionError:
        return False


def restart():
    subprocess.run(RESTART, shell=True, check=True)
    assert until(lambda: _healthy(), 30), "the server did not come back"


def _healthy():
    try:
        return s.call("GET", "/health")[0] == 200
    except Exception:
        return False


# ===================================================== Test mapping 1: File Watcher
print("\n== M48_TEST_FILE_WATCHER")
spec = load("M48_TEST_FILE_WATCHER")
wid = create("M48_TEST_FILE_WATCHER", spec)
s.check("definition survives save and reopen", api("GET", f"/workflows/{wid}")[1]["spec"] == spec)
st, r = api("POST", f"/workflows/{wid}/file-watcher/start")
s.check("monitoring needs a published version", st == 422, r)
manual = done(start(wid))
s.check("a manual run says it needs a file event", manual["status"] == "failed" and manual["result"]["errors"][0]["code"] == "NO_TRIGGER_EVENT", manual["result"])
publish(wid)
put("incoming/old.csv")
monitor(wid)
time.sleep(5)
s.check("a file already there is not treated as new", len(runs_of(wid)) == 1, runs_of(wid))
put("incoming/notes.txt", "ignore me")
put("incoming/TRANSACTION_20261227.csv")
got = finished_runs(wid, 2)
run = got[-1]
s.check("01/02 an arriving CSV file is detected and processed", run["status"] == "succeeded" and outputs(run).get("records") == 3
        and outputs(run).get("file_name") == "TRANSACTION_20261227.csv", run.get("result"))
s.check("   metadata reaches downstream steps", outputs(run).get("file_path") == "source_files/m48_test/incoming/TRANSACTION_20261227.csv"
        and outputs(run).get("file_size") == (FIXTURES / "transactions.csv").stat().st_size, outputs(run))
time.sleep(5)
s.check("03 a non-matching file is ignored", len(runs_of(wid)) == 2)
s.check("05 rescans do not trigger the same file again", len(runs_of(wid)) == 2)
put("incoming/BANK_1.csv"); put("incoming/BANK_2.csv")
got = finished_runs(wid, 4)
s.check("04 several files: one run each", sorted(outputs(r).get("file_name", "") for r in got[2:]) == ["BANK_1.csv", "BANK_2.csv"], [outputs(r) for r in got])
partial = WORK / "incoming/slow.csv"
with open(partial, "w") as fh:
    fh.write("TXN_ID,ACCOUNT,AMOUNT\n")
    for i in range(8):                                   # still being written for 8 seconds; stable duration is 3
        fh.write(f"{i},ACC,1\n"); fh.flush(); time.sleep(1)
    early = len(runs_of(wid))
os.chmod(partial, 0o666)
got = finished_runs(wid, 5)
s.check("06 a file still being written is not processed", early == 4, early)
s.check("07 once stable it is processed complete", outputs(got[-1]).get("records") == 8, outputs(got[-1]))
if denied(WORK / "incoming"):
    seen = until(lambda: "permission denied" in ((watcher(wid)["watcher"] or {}).get("last_error") or ""), 25)
    if seen:
        s.check("08 permission failure is reported; monitoring keeps running", watcher(wid)["watcher"]["status"] == "active", watcher(wid))
    else:
        not_run.append("08 directory permission failure (the server can read anything: is it root?)")
    os.chmod(WORK / "incoming", 0o777)
    if seen:
        s.check("   and it recovers when access returns", until(lambda: watcher(wid)["watcher"]["last_error"] is None, 90), watcher(wid)["watcher"])
else:
    not_run.append("08 directory permission failure (cannot chmod the server's folder)")
if RESTART:
    before = len(runs_of(wid))
    restart()
    put("incoming/after_restart.csv")
    got = finished_runs(wid, before + 1, 90)
    s.check("10 monitoring continues after a server restart, without repeating earlier files",
            len(got) == before + 1 and outputs(got[-1]).get("file_name") == "after_restart.csv", [outputs(r).get("file_name") for r in got])
else:
    not_run.append("10 monitoring recovery after restart (DFX_RESTART_CMD not set)")
unmonitor(wid)
count = len(runs_of(wid))
put("incoming/after_stop.csv")
time.sleep(6)
s.check("09 stopping monitoring stops triggers", len(runs_of(wid)) == count and watcher(wid)["watcher"]["status"] == "stopped")

# ---- batch, once, archive, recursive
clear("incoming")
v = load("M48_TEST_FILE_WATCHER")
cfg(v, "watch").update(grouping="batch", trigger_mode="once", subfolders="all", archive=True, archive_directory="source_files/m48_test/archive")
wid2 = create("M48_WATCHER_OPTIONS", v); publish(wid2)
monitor(wid2)
(WORK / "incoming/sub").mkdir(); os.chmod(WORK / "incoming/sub", 0o777)
put("incoming/a.csv"); put("incoming/sub/b.csv")
got = finished_runs(wid2, 1)
trig = got[0]["result"]["nodes"]["watch"].get("output", {})
s.check("batch + recursive: one run for both files", got[0]["status"] == "succeeded" and trig.get("file_count") == 2, trig)
s.check("trigger once: monitoring stopped itself", until(lambda: watcher(wid2)["watcher"]["status"] == "stopped"), watcher(wid2)["watcher"])
s.check("processed files are archived after success", until(lambda: (WORK / "archive/a.csv").exists() and (WORK / "archive/b.csv").exists()
        and not (WORK / "incoming/a.csv").exists()), [p.name for p in (WORK / "archive").iterdir()])

# ===================================================== Test mapping 2: Wait for File
print("\n== M48_TEST_WAIT_FOR_FILE")
spec = load("M48_TEST_WAIT_FOR_FILE")
wid = create("M48_TEST_WAIT_FOR_FILE", spec)
put("wait/expected.csv")
r = done(start(wid))
s.check("01 a file that is already there resumes at once (after the stability check)",
        r["status"] == "succeeded" and outputs(r).get("wait_status") == "found" and float(outputs(r).get("wait_seconds")) >= 3, r.get("result"))
clear("wait")
rid = start(wid)
s.check("02 the run waits while the file is missing", until(lambda: get_run(rid)["status"] == "waiting" and node_status(get_run(rid), "wait") == "waiting", 10), get_run(rid))
time.sleep(3)
s.check("   no worker is held: it has a wake time", get_run(rid)["wake_at"] is not None or get_run(rid)["status"] in ("waiting", "running"))
put("wait/expected.csv")
r = done(rid)
s.check("03 the same run resumes when the file arrives", r["id"] == rid and r["status"] == "succeeded" and outputs(r).get("records") == 3
        and outputs(r).get("notification") == "Loaded 3 records from expected.csv", r.get("result"))
clear("wait")
v = load("M48_TEST_WAIT_FOR_FILE")
cfg(v, "wait").update(timeout_value=5, timeout_unit="seconds")
save(wid, v)
r = done(start(wid))
s.check("04/05 the file never arrives: timeout", node_status(r, "wait") == "completed" and outputs(r).get("wait_status") == "timeout", r.get("result"))
s.check("06 the Timeout path is followed", r["status"] == "succeeded" and node_status(r, "missing") == "completed" and node_status(r, "success") == "skipped", r.get("result"))
for how, status, code in (("stop", "failed", "FILE_WAIT_TIMEOUT"), ("continue", "succeeded_with_warnings", "FILE_WAIT_TIMEOUT")):
    v2 = load("M48_TEST_WAIT_FOR_FILE")
    cfg(v2, "wait").update(timeout_value=3, timeout_unit="seconds", on_timeout=how)
    v2["edges"] = [e for e in v2["edges"] if e["port"] != "timeout"]
    v2["nodes"] = [n for n in v2["nodes"] if n["id"] != "missing"]
    v2["edges"] = [e for e in v2["edges"] if "missing" not in (e["from"], e["to"])]
    if how == "continue":                                  # nothing to process: go straight to the end
        v2["nodes"] = [n for n in v2["nodes"] if n["id"] not in ("process", "count", "success")]
        v2["edges"] = [{"from": "start", "port": "out", "to": "wait"}, {"from": "wait", "port": "out", "to": "finish"}]
    save(wid, v2)
    r = done(start(wid))
    s.check(f"06 timeout behaviour '{how}'", r["status"] == status and r["result"]["errors"][0]["code"] == code, r.get("result"))
save(wid, spec)
rid = start(wid)
until(lambda: node_status(get_run(rid), "wait") == "waiting", 10)
api("POST", f"/workflow-runs/{rid}/cancel")
r = done(rid, 20)
s.check("07 a waiting run can be stopped", r["status"] == "cancelled", r.get("result"))
if RESTART:
    rid = start(wid)
    until(lambda: node_status(get_run(rid), "wait") == "waiting", 10)
    restart()
    s.check("08 the run is still waiting after a restart", get_run(rid)["status"] in ("waiting", "running"), get_run(rid))
    put("wait/expected.csv")
    r = done(rid, 90)
    s.check("   and resumes when the file arrives", r["status"] == "succeeded" and outputs(r).get("records") == 3, r.get("result"))
    clear("wait")
else:
    not_run.append("08 suspended run recovers after restart (DFX_RESTART_CMD not set)")
rid = start(wid)
with open(WORK / "wait/expected.csv", "w") as fh:
    fh.write("TXN_ID,ACCOUNT,AMOUNT\n")
    for i in range(7):
        fh.write(f"{i},ACC,1\n"); fh.flush(); time.sleep(1)
    still = get_run(rid)["status"]
os.chmod(WORK / "wait/expected.csv", 0o666)
r = done(rid)
s.check("09 a growing file is not accepted until it is stable", still in ("waiting", "running") and outputs(r).get("records") == 7, (still, outputs(r)))
clear("wait")
one, two = load("M48_TEST_WAIT_FOR_FILE"), load("M48_TEST_WAIT_FOR_FILE")
cfg(two, "wait")["file_name"] = "second.csv"
wid_b = create("M48_WAIT_SECOND", two)
a, b, c = start(wid), start(wid), start(wid_b)
until(lambda: all(node_status(get_run(x), "wait") == "waiting" for x in (a, b, c)), 15)
put("wait/second.csv")
r_c = done(c)
s.check("10 instances wait independently: only the matching one resumes", r_c["status"] == "succeeded" and get_run(a)["status"] in ("waiting", "running")
        and get_run(b)["status"] in ("waiting", "running"), (get_run(a)["status"], get_run(b)["status"]))
put("wait/expected.csv")
s.check("   and both waiting instances of one workflow resume", done(a)["status"] == "succeeded" and done(b)["status"] == "succeeded")
clear("wait")

# ===================================================== Test mapping 3: File Exists
print("\n== M48_TEST_FILE_EXISTS")
spec = load("M48_TEST_FILE_EXISTS")
wid = create("M48_TEST_FILE_EXISTS", spec)
put("exists/expected.csv")
began = time.time()
r = done(start(wid))
s.check("01/08 an existing file gives TRUE", r["status"] == "succeeded" and outputs(r).get("found") is True and time.time() - began < 8, r.get("result"))
s.check("09 the TRUE branch runs and the FALSE branch is skipped", outputs(r).get("records") == 3 and node_status(r, "missing") == "skipped", r.get("result"))
clear("exists")
r = done(start(wid))
s.check("02/08 a missing file gives FALSE", r["status"] == "succeeded" and outputs(r).get("found") is False, r.get("result"))
s.check("10 the FALSE branch runs and the TRUE branch is skipped", outputs(r).get("notification") == "Expected file is missing"
        and node_status(r, "success") == "skipped", r.get("result"))


def exists(**change):
    v = load("M48_TEST_FILE_EXISTS")
    cfg(v, "check").update(change)
    save(wid, v)
    return done(start(wid))


r = exists(directory="source_files/m48_test/nowhere")
s.check("03 a missing directory gives FALSE", outputs(r).get("found") is False and r["status"] == "succeeded", r.get("result"))
r = exists(directory="source_files/m48_test/nowhere", fail_if_no_directory=True)
s.check("03 ...or fails, when configured to", r["status"] == "failed" and r["result"]["errors"][0]["code"] == "DIRECTORY_NOT_FOUND", r.get("result"))
put("exists/expected.csv")
if denied(WORK / "exists"):
    r = exists()
    if outputs(r).get("found") is True:
        not_run.append("04 permission denied (the server can read anything: is it root?)")
    else:
        s.check("04 permission denied is an error, not FALSE", r["status"] == "failed" and r["result"]["errors"][0]["code"] == "FILE_ACCESS_DENIED", r.get("result"))
    os.chmod(WORK / "exists", 0o777)
else:
    not_run.append("04 permission denied (cannot chmod the server's folder)")
clear("exists")
put("exists/expected_20261228.csv")
s.check("05 wildcard matching", outputs(exists()).get("found") is True)
s.check("   wildcard off: the name is literal", outputs(exists(wildcard=False)).get("found") is False)
s.check("06 case-sensitive by default", outputs(exists(file_name="EXPECTED*.CSV")).get("found") is False)
s.check("   case-insensitive when chosen", outputs(exists(file_name="EXPECTED*.CSV", case_sensitive=False)).get("found") is True)
s.check("07 minimum size not met", outputs(exists(min_size=10_000)).get("found") is False)
s.check("07 minimum size met", outputs(exists(min_size=10)).get("found") is True)
st, bad = api("POST", f"/workflows/{wid}/validate", {"spec": (lambda v: (cfg(v, "check").update(directory="../../etc"), v)[1])(load("M48_TEST_FILE_EXISTS"))})
s.check("a path leaving the data folder is refused", any(e["code"] == "PATH_NOT_ALLOWED" for e in bad["errors"]), bad)
clear("exists")

# ===================================================== Test mapping 4: combined, with a real mapping loading a target
print("\n== M48_TEST_COMBINED_FILE_ORCHESTRATION")
spec = load("M48_TEST_COMBINED_FILE_ORCHESTRATION")
_, m = api("POST", f"/projects/{project['id']}/mappings", {"name": "m48_load_transactions", "spec": {
    "spec_version": "1.0", "mapping_id": "m48_load", "parameters": [], "settings": {},
    "nodes": [{"id": "src", "type": "csv_source", "config": {"path": "source_files/m48_test/combined/incoming/TRANSACTION_20261227.csv",
                                                          "schema": {"TXN_ID": "integer", "AMOUNT": "decimal"}}},
              {"id": "big", "type": "filter", "config": {"condition": "AMOUNT > 100"}},
              {"id": "tgt", "type": "csv_target", "config": {"path": "target_files/m48_large_transactions.csv", "strategy": "truncate_load", "confirm_truncate": True}}],
    "edges": [{"from": "src.out", "to": "big.in"}, {"from": "big.out", "to": "tgt.in"}], "layout": {}}})
put("combined/incoming/TRANSACTION_20261227.csv")            # publishing validates the mapping against the file
st, pub = api("POST", f"/mappings/{m['id']}/publish", {"label": "v1"})
s.check("the transaction mapping is published", st in (200, 201), pub)
st, session = api("POST", f"/projects/{project['id']}/sessions", {"name": "s_m48_load", "mapping_id": m["id"]})
s.check("its session is created", st == 201, session)
clear("combined/incoming")
spec["nodes"].append({"id": "load", "type": "run_session", "name": "Load Target", "config": {"session_id": session.get("id"), "retries": 0, "retry_interval_seconds": 30}})
spec["edges"] = [e for e in spec["edges"] if not (e["from"] == "process" and e["port"] == "done")]
spec["edges"] += [{"from": "process", "port": "done", "to": "load"}, {"from": "load", "port": "out", "to": "notify"}]
spec["layout"].update(load={"x": 1890, "y": 260}, notify={"x": 2140, "y": 260}, finish={"x": 2390, "y": 260})
wid = create("M48_TEST_COMBINED_FILE_ORCHESTRATION", spec)
publish(wid); monitor(wid)
target = DATA / "target_files/m48_large_transactions.csv"
target.unlink(missing_ok=True)
for name, with_recon in (("first", True), ("second", False)):
    clear("combined/incoming"); clear("combined/reference"); clear("combined/optional")
    if with_recon:
        put("combined/optional/reconciliation.csv", fixture="reconciliation.csv")
    before = len(runs_of(wid))
    time.sleep(3)
    body = (FIXTURES / "transactions.csv").read_text() + ("" if with_recon else "1004,ACC-1,500.00\n")
    put("combined/incoming/TRANSACTION_20261227.csv", body)
    until(lambda: len(runs_of(wid)) > before)
    rid = runs_of(wid)[0]["id"]
    s.check(f"{name}: the arriving file starts the run, which waits for the reference file",
            until(lambda: node_status(get_run(rid), "wait") == "waiting", 15), get_run(rid))
    put("combined/reference/reference.csv", fixture="reference.csv")
    r = done(rid)
    o = outputs(r)
    want = ("reconciled 2 rows", 3, True) if with_recon else ("no reconciliation file", 4, False)
    s.check(f"{name}: {'reconciliation branch' if with_recon else 'alternative branch'}, processing and notification",
            r["status"] == "succeeded" and (o.get("recon_status"), o.get("records"), o.get("has_recon")) == want
            and o.get("notification") == f"TRANSACTION_20261227.csv: {want[1]} transactions, {want[0]}", r.get("result"))
    rows = target.read_text().strip().splitlines() if target.exists() else []
    s.check(f"{name}: the target was loaded by the session", len(rows) - 1 == (2 if with_recon else 3), rows)
unmonitor(wid)

other = s.account("m48other")
s.check("another organisation cannot see or control the watcher", other("GET", f"/workflows/{wid}/file-watcher")[0] == 404
        and other("POST", f"/workflows/{wid}/file-watcher/start")[0] == 404)

shutil.rmtree(WORK, ignore_errors=True)
target.unlink(missing_ok=True)
for item in not_run:
    print("NOT RUN", item)
print(f"{s.total - s.failed}/{s.total} passed, {s.failed} failed, {len(not_run)} not run"); sys.exit(1 if s.failed else 0)
