-- M50: reusable Mapplets. Versions are immutable (the application role can only add them).
BEGIN;
CREATE TABLE mapplets (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    project_id      uuid NOT NULL,
    name            text NOT NULL,
    description     text,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, project_id, name),
    FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE mapplet_versions (
    organization_id uuid NOT NULL,
    mapplet_id      uuid NOT NULL,
    version         integer NOT NULL CHECK (version > 0),
    definition      jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (mapplet_id, version),
    FOREIGN KEY (organization_id, mapplet_id) REFERENCES mapplets (organization_id, id) ON DELETE CASCADE
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['mapplets','mapplet_versions'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (organization_id = current_org()) WITH CHECK (organization_id = current_org())', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE, DELETE ON mapplets TO dfx_app;
GRANT SELECT, INSERT ON mapplet_versions TO dfx_app;
INSERT INTO schema_migrations (version) VALUES ('017_mapplets');
COMMIT;
