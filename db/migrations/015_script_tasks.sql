-- M47 Shell / Command and Python workflow tasks. Additive only: no existing table, column or row is changed.
--   workflow_task_executions : one row per attempt of a script task, with its captured output (already secret-masked)
--   permissions              : task.execute (start runs that execute scripts), task.output.view (read their output)
BEGIN;

CREATE TABLE workflow_task_executions (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL,
    run_id           uuid NOT NULL,
    node             text NOT NULL,
    frame            text NOT NULL,
    attempt          integer NOT NULL,
    task_type        text NOT NULL CHECK (task_type IN ('shell_task','python_task')),
    task_name        text NOT NULL,
    environment      text NOT NULL,
    status           text NOT NULL CHECK (status IN ('running','succeeded','failed','timed_out','cancelled','refused','interrupted')),
    exit_code        integer,
    started_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    duration_ms      bigint,
    stdout           text,
    stderr           text,
    stdout_truncated boolean NOT NULL DEFAULT false,
    stderr_truncated boolean NOT NULL DEFAULT false,
    error_code       text,
    error_message    text,
    details          jsonb,
    FOREIGN KEY (organization_id, run_id) REFERENCES workflow_runs (organization_id, id)
);
CREATE INDEX workflow_task_executions_by_run ON workflow_task_executions (organization_id, run_id, started_at);
CREATE INDEX workflow_task_executions_recent ON workflow_task_executions (organization_id, started_at DESC);

ALTER TABLE workflow_task_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_task_executions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON workflow_task_executions USING (organization_id = current_org()) WITH CHECK (organization_id = current_org());
GRANT SELECT, INSERT, UPDATE ON workflow_task_executions TO dfx_app;

INSERT INTO role_permissions (role_id, permission) VALUES
  ('org_admin','task.execute'), ('org_admin','task.output.view'),
  ('operator','task.execute'),  ('operator','task.output.view');

INSERT INTO schema_migrations (version) VALUES ('015_script_tasks');
COMMIT;
