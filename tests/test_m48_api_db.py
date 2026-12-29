"""M48 through the real API, watcher service, workflow worker and PostgreSQL: deduplication under concurrency, atomic
recording, permissions, tenant isolation and the schema. Runs when DATABASE_URL (migrated through 016) and DFX_SUPER_DSN are set."""
import json
import os
import shutil
import threading
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENABLED = bool(os.environ.get("DATABASE_URL") and os.environ.get("DFX_SUPER_DSN"))


@unittest.skipUnless(ENABLED, "needs DATABASE_URL and DFX_SUPER_DSN")
class FileWatcherService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from backend.app import watcher_service, workflow_service
        from backend.app.main import app
        cls.ws, cls.watcher = workflow_service, watcher_service
        cls.data = Path(workflow_service.DATA_ROOT)
        cls.old = os.environ.get("DATAFLOWX_ALLOW_REGISTRATION")
        os.environ["DATAFLOWX_ALLOW_REGISTRATION"] = "true"
        cls.c = TestClient(app)                                   # no lifespan: the background threads stay off
        cls.h, cls.org, cls.user, cls.workspace = cls.account()
        cls.project = cls.c.post("/api/v1/projects", headers=cls.h, json={"workspace_id": cls.workspace, "name": "M48"}).json()["id"]

    @classmethod
    def account(cls):
        email = f"m48-{uuid.uuid4().hex[:8]}@test.example"
        reg = cls.c.post("/api/v1/auth/register", json={"org_name": "M48 " + email, "email": email, "display_name": "T", "password": "m48-test-password"}).json()
        token = cls.c.post("/api/v1/auth/login", json={"email": email, "password": "m48-test-password"}).json()["access_token"]
        return {"Authorization": f"Bearer {token}", "X-Org-Id": reg["organization_id"]}, reg["organization_id"], reg["user_id"], reg["workspace_id"]

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("DATAFLOWX_ALLOW_REGISTRATION", None) if cls.old is None else os.environ.__setitem__("DATAFLOWX_ALLOW_REGISTRATION", cls.old)

    def setUp(self):
        self.rel = f"m48_db_{uuid.uuid4().hex[:8]}"
        self.dir = self.data / self.rel
        (self.dir / "in").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def sql(self, text, *args):
        import psycopg
        with psycopg.connect(os.environ["DFX_SUPER_DSN"]) as conn:
            cur = conn.execute(text, args)
            return cur.fetchall() if cur.description else None

    def workflow(self, start=True, **over):
        spec = json.loads((ROOT / "samples/m48_test_file_watcher.json").read_text())
        spec["nodes"][1]["config"].update(directory=f"{self.rel}/in", check_stability=False, process_existing=True, **over)
        wid = self.c.post(f"/api/v1/projects/{self.project}/workflows", headers=self.h, json={"name": self.rel + uuid.uuid4().hex[:4], "spec": spec}).json()["id"]
        self.assertEqual(self.c.post(f"/api/v1/workflows/{wid}/publish", headers=self.h, json={}).status_code, 201)
        self.addCleanup(self.c.post, f"/api/v1/workflows/{wid}/file-watcher/stop", headers=self.h)
        if not start:
            return wid, None
        r = self.c.post(f"/api/v1/workflows/{wid}/file-watcher/start", headers=self.h)
        self.assertEqual(r.status_code, 201, r.text)
        return wid, uuid.UUID(r.json()["id"])

    def scan(self, watcher_id):
        return self.watcher.scan_watcher(watcher_id, uuid.UUID(self.org), forced=True)

    def finish(self, run_id):
        for _ in range(200):
            self.ws.submit(run_id, uuid.UUID(self.org))
            got = self.c.get(f"/api/v1/workflow-runs/{run_id}", headers=self.h).json()
            if got["status"] not in ("queued", "running", "waiting"):
                return got
            time.sleep(0.05)
        self.fail("the run did not finish")

    def runs(self, wid):
        return self.c.get(f"/api/v1/workflow-runs?workflow_id={wid}&limit=200", headers=self.h).json()

    def test_many_concurrent_scans_start_one_run_per_file(self):
        wid, w = self.workflow()
        for i in range(20):
            (self.dir / f"in/{i}.csv").write_text("a\n1\n")
        started = []
        threads = [threading.Thread(target=lambda: started.extend(self.scan(w))) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        started += self.scan(w)
        self.assertEqual((len(started), len(set(started)), len(self.runs(wid))), (20, 20, 20))
        for run_id in started:
            self.assertEqual(self.finish(run_id)["status"], "succeeded")

    def test_high_volume_is_taken_in_slices(self):
        wid, w = self.workflow(grouping="batch")
        for i in range(120):
            (self.dir / f"in/{i:03}.csv").write_text("a\n1\n")
        sizes = []
        for _ in range(4):
            for run_id in self.scan(w):
                sizes.append(self.c.get(f"/api/v1/workflow-runs/{run_id}", headers=self.h).json())
        self.assertEqual(len(sizes), 3, "50 + 50 + 20 files")
        self.assertEqual(self.sql("SELECT count(*) FROM file_watch_events WHERE workflow_id = %s", wid)[0][0], 120)

    def test_stop_and_start_again_does_not_repeat_a_file(self):
        wid, w = self.workflow()
        (self.dir / "in/a.csv").write_text("a\n1\n")
        self.assertEqual(len(self.scan(w)), 1)
        self.c.post(f"/api/v1/workflows/{wid}/file-watcher/stop", headers=self.h)
        self.assertEqual(self.scan(w), [], "a stopped watcher does nothing")
        again = self.c.post(f"/api/v1/workflows/{wid}/file-watcher/start", headers=self.h).json()
        self.assertEqual(self.scan(uuid.UUID(again["id"])), [])
        self.assertEqual(len(self.runs(wid)), 1)

    def test_a_crash_while_recording_leaves_nothing_behind(self):
        from unittest import mock
        wid, w = self.workflow()
        (self.dir / "in/a.csv").write_text("a\n1\n")
        with mock.patch.object(self.watcher, "audit", side_effect=RuntimeError("boom")), self.assertLogs("dataflowx.watcher", "ERROR"):
            self.assertEqual(self.scan(w), [])
        self.assertEqual((self.runs(wid), self.sql("SELECT count(*) FROM file_watch_events WHERE workflow_id = %s", wid)[0][0]), ([], 0))
        self.assertEqual(len(self.scan(w)), 1, "the file is still picked up")

    def test_a_dead_process_lease_expires(self):
        wid, w = self.workflow()
        (self.dir / "in/a.csv").write_text("a\n1\n")
        self.sql("UPDATE file_watchers SET lease_owner = 'dead', lease_until = now() + interval '1 hour' WHERE id = %s", w)
        self.assertEqual(self.scan(w), [])
        self.sql("UPDATE file_watchers SET lease_until = now() - interval '1 second' WHERE id = %s", w)
        self.assertEqual(len(self.scan(w)), 1)

    def test_limits_on_time_and_permission(self):
        wid, w = self.workflow(max_hours=1)
        self.sql("UPDATE file_watchers SET started_at = now() - interval '2 hours' WHERE id = %s", w)
        self.scan(w)
        got = self.c.get(f"/api/v1/workflows/{wid}/file-watcher", headers=self.h).json()["watcher"]
        self.assertEqual((got["status"], got["stop_reason"]), ("stopped", "the maximum monitoring duration was reached"))
        wid, w = self.workflow()
        self.sql("UPDATE memberships SET role_id = 'viewer' WHERE organization_id = %s AND user_id = %s", self.org, self.user)
        try:
            (self.dir / "in/a.csv").write_text("a\n1\n")
            self.assertEqual(self.scan(w), [])
            self.assertEqual(self.c.post(f"/api/v1/workflows/{wid}/file-watcher/start", headers=self.h).status_code, 403)
            self.assertIn("may no longer run", self.c.get(f"/api/v1/workflows/{wid}/file-watcher", headers=self.h).json()["watcher"]["stop_reason"])
        finally:
            self.sql("UPDATE memberships SET role_id = 'org_admin' WHERE organization_id = %s AND user_id = %s", self.org, self.user)

    def test_one_active_watcher_and_on_error_stop(self):
        wid, w = self.workflow(on_error="stop")
        self.assertEqual(self.c.post(f"/api/v1/workflows/{wid}/file-watcher/start", headers=self.h).status_code, 409)
        shutil.rmtree(self.dir / "in")
        self.scan(w)
        got = self.c.get(f"/api/v1/workflows/{wid}/file-watcher", headers=self.h).json()["watcher"]
        self.assertEqual(got["status"], "stopped")
        self.assertIn("does not exist", got["stop_reason"])

    def test_tenant_isolation(self):
        wid, _ = self.workflow()
        other = self.account()[0]
        for method, path in (("get", ""), ("post", "/start"), ("post", "/stop")):
            self.assertEqual(getattr(self.c, method)(f"/api/v1/workflows/{wid}/file-watcher{path}", headers=other).status_code, 404)
        rows = self.sql("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname IN ('file_watchers','file_watch_events') ORDER BY 1")
        self.assertEqual([r[1:] for r in rows], [(True, True)] * 2)

    def test_file_connection_location(self):
        r = self.c.post("/api/v1/connections", headers=self.h, json={"workspace_id": self.workspace, "name": f"ff_{self.rel}", "type": "file", "directory": self.rel})
        self.assertEqual(r.status_code, 201, r.text)
        (self.dir / "in/a.csv").write_text("a\n1\n")
        spec = json.loads((ROOT / "samples/m48_test_file_exists.json").read_text())
        spec["nodes"][1]["config"].update(connection=f"ff_{self.rel}", directory="in", file_name="a.csv")
        wid = self.c.post(f"/api/v1/projects/{self.project}/workflows", headers=self.h, json={"name": self.rel, "spec": spec}).json()["id"]
        run = self.c.post(f"/api/v1/workflows/{wid}/run", headers=self.h, json={}).json()
        done = self.finish(uuid.UUID(run["run_id"]))
        self.assertEqual(done["result"]["outputs"]["file_path"], f"{self.rel}/in/a.csv", done["result"])


if __name__ == "__main__":
    unittest.main()
