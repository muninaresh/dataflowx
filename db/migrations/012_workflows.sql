-- M41 Workflow orchestration. Additive only: no existing table, column or row is changed.
--   workflows           : a named orchestration in a project (soft-deleted, like mappings, because run history points at it)
--   workflow_revisions  : every save is a new immutable revision; a run records the exact revision it executed
--   workflow_runs       : one row per run; 'state' is the whole durable execution state, so a waiting run survives a restart
--   workflow_run_events : the append-only execution log
BEGIN;

CREATE TABLE workflows (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    project_id      uuid NOT NULL,
    folder_id       uuid,
    name            text NOT NULL CHECK (length(trim(name)) > 0),
    description     text,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    deleted_at      timestamptz,
    deleted_by      uuid REFERENCES users(id),
    CHECK ((deleted_at IS NULL) = (deleted_by IS NULL)),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id),
    FOREIGN KEY (organization_id, project_id, folder_id) REFERENCES folders (organization_id, project_id, id)
);
CREATE UNIQUE INDEX workflows_name_per_folder_uq ON workflows
    (organization_id, project_id, COALESCE(folder_id, '00000000-0000-0000-0000-000000000000'::uuid), name) WHERE deleted_at IS NULL;

CREATE TABLE workflow_revisions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    workflow_id     uuid NOT NULL,
    revision        integer NOT NULL CHECK (revision > 0),
    spec            jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
    note            text,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, workflow_id, id),
    UNIQUE (workflow_id, revision),
    FOREIGN KEY (organization_id, workflow_id) REFERENCES workflows (organization_id, id)
);
CREATE TRIGGER workflow_revisions_immutable BEFORE UPDATE OR DELETE ON workflow_revisions
    FOR EACH ROW EXECUTE FUNCTION block_change();

CREATE TABLE workflow_runs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL,
    workflow_id      uuid NOT NULL,
    revision_id      uuid NOT NULL,
    status           text NOT NULL CHECK (status IN ('queued','running','waiting','succeeded','succeeded_with_warnings','failed','cancelled','aborted')),
    params           jsonb NOT NULL DEFAULT '{}'::jsonb,
    state            jsonb,
    result           jsonb,
    cancel_requested boolean NOT NULL DEFAULT false,
    wake_at          timestamptz,
    lease_owner      text,
    lease_until      timestamptz,
    started_by       uuid NOT NULL REFERENCES users(id),
    started_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, workflow_id, revision_id) REFERENCES workflow_revisions (organization_id, workflow_id, id)
);
CREATE INDEX workflow_runs_by_workflow ON workflow_runs (organization_id, workflow_id, started_at DESC);
CREATE INDEX workflow_runs_open ON workflow_runs (status) WHERE status IN ('queued','running','waiting');

CREATE TABLE workflow_run_events (
    organization_id uuid NOT NULL,
    run_id          uuid NOT NULL,
    seq             integer NOT NULL,
    at              timestamptz NOT NULL,
    frame           text,
    node            text,
    event           text NOT NULL,
    level           text NOT NULL,
    message         text NOT NULL,
    data            jsonb,
    PRIMARY KEY (run_id, seq),
    FOREIGN KEY (organization_id, run_id) REFERENCES workflow_runs (organization_id, id)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['workflows','workflow_revisions','workflow_runs','workflow_run_events'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (organization_id = current_org()) WITH CHECK (organization_id = current_org())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON workflows, workflow_runs TO dfx_app;
GRANT SELECT, INSERT ON workflow_revisions, workflow_run_events TO dfx_app;

-- The background worker has no organisation context until it knows which runs need attention. This one narrow function
-- returns only ids (no workflow content) of runs that are due; everything else is then read under row-level security.
CREATE FUNCTION due_workflow_runs()
RETURNS TABLE (run_id uuid, organization_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT r.id, r.organization_id FROM workflow_runs r
    WHERE r.status IN ('queued','running','waiting')
      AND (r.lease_until IS NULL OR r.lease_until < now())
      AND (r.status <> 'waiting' OR r.wake_at <= now() OR r.cancel_requested)
    ORDER BY r.started_at
    LIMIT 100
$$;
REVOKE ALL ON FUNCTION due_workflow_runs() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION due_workflow_runs() TO dfx_app;

INSERT INTO schema_migrations (version) VALUES ('012_workflows');
COMMIT;
