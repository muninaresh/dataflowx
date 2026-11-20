-- The role the application connects as. NOT a superuser, so row-level security applies to it.
-- The password is set by db/migrate.sh from the DFX_APP_PASSWORD environment variable.
BEGIN;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dfx_app') THEN
    CREATE ROLE dfx_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
END $$;

GRANT USAGE ON SCHEMA public TO dfx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON organizations, users, memberships, workspaces, projects, folders TO dfx_app;
GRANT SELECT, INSERT ON audit_events TO dfx_app;
GRANT USAGE ON SEQUENCE audit_events_id_seq TO dfx_app;
GRANT SELECT ON roles, role_permissions TO dfx_app;
-- Sessions can be created and revoked by the app, never deleted (expiry cleanup is a maintenance job).
GRANT SELECT, INSERT, UPDATE ON sessions TO dfx_app;

-- Organisations are tenant data too: an app connection only sees the organisation in its context.
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE organizations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON organizations
    USING (id = current_org()) WITH CHECK (id = current_org());

-- At login there is no organisation context yet, but the app must list the organisations a
-- user belongs to. This one narrow function reads across organisations for ONE user id.
-- It is SECURITY DEFINER (runs with the owner's rights, which bypass row-level security).
CREATE FUNCTION my_memberships(p_user uuid)
RETURNS TABLE (organization_id uuid, organization_name text, role_id text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT m.organization_id, o.name, m.role_id
    FROM memberships m JOIN organizations o ON o.id = m.organization_id
    WHERE m.user_id = p_user
$$;
REVOKE ALL ON FUNCTION my_memberships(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION my_memberships(uuid) TO dfx_app;

INSERT INTO schema_migrations (version) VALUES ('003_app_role');
COMMIT;
