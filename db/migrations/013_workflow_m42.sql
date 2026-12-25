-- M42 workflow publishing, restart lineage, child workflows and terminate. Additive: no row is changed or removed.
BEGIN;

CREATE TABLE workflow_versions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    workflow_id     uuid NOT NULL,
    version         integer NOT NULL CHECK (version > 0),
    revision_id     uuid NOT NULL,               -- revisions are immutable, so this is the snapshot
    note            text,
    published_by    uuid NOT NULL REFERENCES users(id),
    published_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workflow_id, version),
    FOREIGN KEY (organization_id, workflow_id, revision_id) REFERENCES workflow_revisions (organization_id, workflow_id, id)
);
CREATE TRIGGER workflow_versions_immutable BEFORE UPDATE OR DELETE ON workflow_versions
    FOR EACH ROW EXECUTE FUNCTION block_change();
ALTER TABLE workflow_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON workflow_versions USING (organization_id = current_org()) WITH CHECK (organization_id = current_org());
GRANT SELECT, INSERT ON workflow_versions TO dfx_app;

ALTER TABLE workflow_runs
    ADD COLUMN version_no          integer,
    ADD COLUMN terminate_requested boolean NOT NULL DEFAULT false,
    ADD COLUMN parent_run_id       uuid REFERENCES workflow_runs(id),
    ADD COLUMN parent_node         text,
    ADD COLUMN parent_key          text,
    ADD COLUMN parent_wait         boolean NOT NULL DEFAULT true,
    ADD COLUMN depth               integer NOT NULL DEFAULT 0,
    ADD COLUMN restart_of          uuid REFERENCES workflow_runs(id),
    ADD COLUMN restart_type        text CHECK (restart_type IN ('start','failed','recover')),
    ADD COLUMN restart_reason      text,
    ADD COLUMN recovery_count      integer NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX workflow_runs_child_once ON workflow_runs (parent_run_id, parent_key) WHERE parent_run_id IS NOT NULL;

ALTER TABLE workflow_runs DROP CONSTRAINT workflow_runs_status_check;
ALTER TABLE workflow_runs ADD CONSTRAINT workflow_runs_status_check CHECK
    (status IN ('queued','running','waiting','succeeded','succeeded_with_warnings','failed','cancelled','aborted','terminated'));

INSERT INTO schema_migrations (version) VALUES ('013_workflow_m42');
COMMIT;
