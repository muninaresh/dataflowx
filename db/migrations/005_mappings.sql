-- Mappings, their revision history, published versions and run history (design document 7.9, 12).
--   mapping_revisions : every save is a new immutable revision (nothing is overwritten)
--   mapping_versions  : a named, validated, immutable pointer to one revision ("v1", "2024-q3")
--   executions        : one row per run, pointing at the exact revision that ran
BEGIN;

CREATE TABLE mappings (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    project_id      uuid NOT NULL,
    name            text NOT NULL CHECK (length(trim(name)) > 0),
    description     text,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, project_id, name),
    FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id)
);

CREATE TABLE mapping_revisions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    mapping_id      uuid NOT NULL,
    revision        integer NOT NULL CHECK (revision > 0),
    spec            jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
    note            text,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, mapping_id, id),
    UNIQUE (mapping_id, revision),
    FOREIGN KEY (organization_id, mapping_id) REFERENCES mappings (organization_id, id)
);

CREATE TABLE mapping_versions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    mapping_id      uuid NOT NULL,
    revision_id     uuid NOT NULL,
    label           text NOT NULL CHECK (label ~ '^[A-Za-z0-9_.-]{1,32}$'),
    published_by    uuid NOT NULL REFERENCES users(id),
    published_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (mapping_id, label),
    -- the revision must belong to the same mapping and organisation
    FOREIGN KEY (organization_id, mapping_id, revision_id) REFERENCES mapping_revisions (organization_id, mapping_id, id)
);

CREATE TABLE executions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    mapping_id      uuid NOT NULL,
    revision_id     uuid NOT NULL,
    version_id      uuid,                      -- NULL when a draft revision was run
    status          text NOT NULL CHECK (status IN ('running','succeeded','succeeded_with_warnings','failed')),
    params          jsonb NOT NULL DEFAULT '{}'::jsonb,
    result          jsonb,
    started_by      uuid NOT NULL REFERENCES users(id),
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    FOREIGN KEY (organization_id, mapping_id, revision_id) REFERENCES mapping_revisions (organization_id, mapping_id, id),
    FOREIGN KEY (organization_id, version_id) REFERENCES mapping_versions (organization_id, id)
);
CREATE INDEX executions_mapping_time ON executions (organization_id, mapping_id, started_at DESC);

-- Revisions and published versions can never change or disappear (not even for administrators).
CREATE FUNCTION block_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is immutable', TG_TABLE_NAME; END $$;
CREATE TRIGGER mapping_revisions_immutable BEFORE UPDATE OR DELETE ON mapping_revisions
    FOR EACH ROW EXECUTE FUNCTION block_change();
CREATE TRIGGER mapping_revisions_no_truncate BEFORE TRUNCATE ON mapping_revisions
    FOR EACH STATEMENT EXECUTE FUNCTION block_change();
CREATE TRIGGER mapping_versions_immutable BEFORE UPDATE OR DELETE ON mapping_versions
    FOR EACH ROW EXECUTE FUNCTION block_change();
CREATE TRIGGER mapping_versions_no_truncate BEFORE TRUNCATE ON mapping_versions
    FOR EACH STATEMENT EXECUTE FUNCTION block_change();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['mappings','mapping_revisions','mapping_versions','executions'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (organization_id = current_org()) WITH CHECK (organization_id = current_org())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON mappings, executions TO dfx_app;
GRANT SELECT, INSERT ON mapping_revisions, mapping_versions TO dfx_app;

INSERT INTO schema_migrations (version) VALUES ('005_mappings');
COMMIT;
