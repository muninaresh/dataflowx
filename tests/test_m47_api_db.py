"""M47 permissions, audit and output access, through the real API and PostgreSQL. Runs when DATABASE_URL (migrated through 015)
and DFX_SUPER_DSN (to change a test user's role) are set."""
import json
import os
import time
import unittest
import uuid
from pathlib import Path

from engine.tasks import sandbox

ROOT = Path(__file__).resolve().parents[1]
ENABLED = bool(os.environ.get("DATABASE_URL") and os.environ.get("DFX_SUPER_DSN")) and bool(sandbox.landlock_abi())


@unittest.skipUnless(ENABLED, "needs DATABASE_URL, DFX_SUPER_DSN and a kernel that can isolate tasks")
class ScriptTaskAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from backend.app.main import app
        cls.old = {k: os.environ.get(k) for k in ("DFX_TASK_POLICY", "DATAFLOWX_ALLOW_REGISTRATION")}
        os.environ["DFX_TASK_POLICY"] = str(ROOT / "config/task_policy.json")
        os.environ["DATAFLOWX_ALLOW_REGISTRATION"] = "true"
        cls.c = TestClient(app)
        email = f"m47-{uuid.uuid4().hex[:8]}@test.example"
        reg = cls.c.post("/api/v1/auth/register", json={"org_name": "M47 " + email, "email": email, "display_name": "T", "password": "m47-test-password"}).json()
        token = cls.c.post("/api/v1/auth/login", json={"email": email, "password": "m47-test-password"}).json()["access_token"]
        cls.org, cls.user = reg["organization_id"], reg["user_id"]
        cls.h = {"Authorization": f"Bearer {token}", "X-Org-Id": cls.org}
        project = cls.c.post("/api/v1/projects", headers=cls.h, json={"workspace_id": reg["workspace_id"], "name": "P"}).json()["id"]
        spec = json.loads((ROOT / "samples/m47_shell_python_integration_test.json").read_text())
        cls.wid = cls.c.post(f"/api/v1/projects/{project}/workflows", headers=cls.h, json={"name": "W", "spec": spec}).json()["id"]

    @classmethod
    def tearDownClass(cls):
        for k, v in cls.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def sql(self, text, *args):
        import psycopg
        with psycopg.connect(os.environ["DFX_SUPER_DSN"]) as conn:
            cur = conn.execute(text, args)
            return cur.fetchall() if cur.description else None

    def role(self, name):
        self.sql("UPDATE memberships SET role_id = %s WHERE organization_id = %s AND user_id = %s", name, self.org, self.user)

    def wait(self, run_id):
        from backend.app import workflow_service
        for _ in range(200):
            workflow_service.submit(uuid.UUID(run_id), uuid.UUID(self.org))
            got = self.c.get(f"/api/v1/workflow-runs/{run_id}", headers=self.h).json()
            if got["status"] not in ("queued", "running", "waiting"):
                return got
            time.sleep(0.1)
        self.fail("the run did not finish")

    def finish(self):
        run = self.c.post(f"/api/v1/workflows/{self.wid}/run", headers=self.h, json={})
        self.assertEqual(run.status_code, 202, run.text)
        return self.wait(run.json()["run_id"])

    def test_permissions_audit_and_output_access(self):
        self.role("org_admin")
        run = self.finish()
        self.assertEqual(run["status"], "succeeded", run["result"])
        task = self.c.get(f"/api/v1/task-executions?run_id={run['id']}", headers=self.h).json()[0]
        self.assertNotIn("stdout", task, "the list never carries output")
        full = self.c.get(f"/api/v1/task-executions/{task['id']}", headers=self.h).json()
        self.assertFalse(full["output_hidden"])
        self.assertTrue(full["stdout"])

        for role, may_start in (("viewer", False), ("designer", False), ("operator", True)):
            self.role(role)
            r = self.c.post(f"/api/v1/workflows/{self.wid}/run", headers=self.h, json={})
            self.assertEqual(r.status_code == 202, may_start, (role, r.text))
            if may_start:
                self.assertEqual(self.wait(r.json()["run_id"])["status"], "succeeded")
            seen = self.c.get(f"/api/v1/task-executions/{task['id']}", headers=self.h).json()
            self.assertEqual(seen["output_hidden"], role != "operator", role)
            if role != "operator":
                self.assertEqual((seen["stdout"], seen["stderr"], seen["details"]), (None, None, None))

        actions = {a for (a,) in self.sql("SELECT DISTINCT action FROM audit_events WHERE organization_id = %s", self.org)}
        self.assertTrue({"task.execute", "task.finished", "task.output.view"} <= actions, actions)
        audit = json.dumps([d for (d,) in self.sql("SELECT detail FROM audit_events WHERE organization_id = %s AND action LIKE 'task.%%'", self.org)])
        self.assertNotIn("Welcome", audit, "neither code nor output is written to the audit trail")

    def test_task_execute_is_checked_again_before_each_task(self):
        self.role("org_admin")
        self.sql("DELETE FROM role_permissions WHERE role_id = 'org_admin' AND permission = 'task.execute'")
        try:
            from backend.app import workflow_service
            from engine.workflow import ActivityError
            run_id = self.sql("SELECT id FROM workflow_runs WHERE organization_id = %s LIMIT 1", self.org)
            if not run_id:
                self.skipTest("no run yet")
            activity = {"config": {"environment": "standard"}, "type": "shell_task", "node": "shell", "frame": "f1", "attempt": 1, "name": "S"}
            with self.assertRaises(ActivityError) as caught:
                workflow_service.run_script_task(uuid.UUID(self.org), uuid.UUID(self.user), run_id[0][0], "W", activity)
            self.assertEqual(caught.exception.code, "PERMISSION_DENIED")
        finally:
            self.sql("INSERT INTO role_permissions (role_id, permission) VALUES ('org_admin', 'task.execute')")


if __name__ == "__main__":
    unittest.main()
