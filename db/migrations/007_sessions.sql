-- Sessions (called mapping tasks in IICS): a mapping plus how to run it. Stored in mapping_tasks because
-- the name "sessions" is already used for login sessions.
--   version_label NULL  = always run the latest published version
--   version_label 'v1'  = pinned to that published version
BEGIN;

ALTER TABLE mappings ADD CONSTRAINT mappings_org_project_id_uq UNIQUE (organization_id, project_id, id);

CREATE TABLE mapping_tasks (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    project_id      uuid NOT NULL,
    folder_id       uuid,
    name            text NOT NULL CHECK (length(trim(name)) > 0),
    description     text,
    mapping_id      uuid NOT NULL,
    version_label   text,
    params          jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(params) = 'object'),
    error_policy    text CHECK (error_policy IN ('reject', 'fail')),
    max_errors      integer CHECK (max_errors >= 0),
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id),
    FOREIGN KEY (organization_id, project_id, folder_id) REFERENCES folders (organization_id, project_id, id),
    -- the mapping must be in the same project and organisation
    FOREIGN KEY (organization_id, project_id, mapping_id) REFERENCES mappings (organization_id, project_id, id),
    -- a pinned version must exist for that mapping (not checked when NULL)
    FOREIGN KEY (mapping_id, version_label) REFERENCES mapping_versions (mapping_id, label)
);
CREATE UNIQUE INDEX mapping_tasks_name_per_folder_uq ON mapping_tasks
    (organization_id, project_id, COALESCE(folder_id, '00000000-0000-0000-0000-000000000000'::uuid), name);

ALTER TABLE mapping_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE mapping_tasks FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON mapping_tasks
    USING (organization_id = current_org()) WITH CHECK (organization_id = current_org());
GRANT SELECT, INSERT, UPDATE, DELETE ON mapping_tasks TO dfx_app;

-- Runs remember which session started them; deleting a session keeps the run history.
ALTER TABLE executions ADD COLUMN task_id uuid;
ALTER TABLE executions ADD CONSTRAINT executions_task_fk
    FOREIGN KEY (organization_id, task_id) REFERENCES mapping_tasks (organization_id, id) ON DELETE SET NULL (task_id);

INSERT INTO schema_migrations (version) VALUES ('007_sessions');
COMMIT;
