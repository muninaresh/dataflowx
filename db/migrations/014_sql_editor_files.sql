-- M46 SQL Editor and File Explorer: saved scripts, query history and their permissions. Additive: no existing row or column changes.
BEGIN;
CREATE TABLE sql_scripts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id),
    owner_user_id   uuid NOT NULL REFERENCES users(id),
    name            text NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 100),
    connection_id   uuid,                           -- no foreign key: a script outlives its connection
    content         text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, owner_user_id, name)
);
CREATE TABLE sql_history (
    id              bigserial PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id),
    user_id         uuid NOT NULL REFERENCES users(id),
    connection_id   uuid NOT NULL,
    connection_name text NOT NULL,
    database_name   text NOT NULL,
    statement       text NOT NULL,                  -- passwords are masked before it is stored
    status          text NOT NULL CHECK (status IN ('ok','error','cancelled')),
    duration_ms     double precision NOT NULL,
    affected_rows   bigint,
    row_count       integer,
    error           text,
    executed_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sql_history_user_time ON sql_history (organization_id, user_id, id DESC);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['sql_scripts','sql_history'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (organization_id = current_org()) WITH CHECK (organization_id = current_org())', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE, DELETE ON sql_scripts TO dfx_app;
GRANT SELECT, INSERT, DELETE ON sql_history TO dfx_app;
GRANT USAGE ON SEQUENCE sql_history_id_seq TO dfx_app;
INSERT INTO role_permissions (role_id, permission) VALUES
  ('org_admin','sql.execute'),('designer','sql.execute'),
  ('org_admin','files.read'),('org_admin','files.write'),('designer','files.read'),('designer','files.write');
INSERT INTO schema_migrations (version) VALUES ('014_sql_editor_files');
COMMIT;
