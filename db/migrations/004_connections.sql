-- Connections: where data lives. A connection stores settings and a secret REFERENCE only.
-- The reference must look like env:DFX_SECRET_NAME, so a raw password can never be stored here
-- and a connection can never point at a platform variable such as DATABASE_URL.
BEGIN;
CREATE TABLE connections (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    workspace_id    uuid NOT NULL,
    name            text NOT NULL CHECK (name ~ '^[A-Za-z0-9_.-]{1,64}$'),
    type            text NOT NULL CHECK (type IN ('postgres')),
    config          jsonb NOT NULL,                     -- host, port, database, user, sslmode: no secrets
    secret_ref      text CHECK (secret_ref ~ '^env:DFX_SECRET_[A-Z0-9_]{1,64}$'),
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, workspace_id, name),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces (organization_id, id)
);
ALTER TABLE connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE connections FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON connections
    USING (organization_id = current_org()) WITH CHECK (organization_id = current_org());
GRANT SELECT, INSERT, UPDATE, DELETE ON connections TO dfx_app;
INSERT INTO schema_migrations (version) VALUES ('004_connections');
COMMIT;
