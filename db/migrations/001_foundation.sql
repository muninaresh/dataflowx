-- DataFlowX M1 foundation: tenants, users, roles, projects, folders, audit.
-- Rules (design doc section 12): UUID ids, UTC timestamps, organization_id on every
-- tenant table, audit_events append-only. Plain SQL so Alembic can wrap it later.
BEGIN;

CREATE TABLE schema_migrations (
    version    text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- ---------- identity and access ----------
CREATE TABLE organizations (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name       text NOT NULL CHECK (length(trim(name)) > 0),
    slug       text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Users are a global identity (a consultant can belong to several organisations);
-- what they may do is decided by memberships, which carry organization_id.
CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text NOT NULL CHECK (email = lower(email) AND position('@' in email) > 1),
    display_name  text NOT NULL,
    password_hash text,            -- NULL for SSO-only users; never a plain password
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX users_email_uq ON users (email);

-- Global reference tables (no organization_id).
CREATE TABLE roles (
    id          text PRIMARY KEY,
    description text NOT NULL
);
CREATE TABLE role_permissions (
    role_id    text NOT NULL REFERENCES roles(id),
    permission text NOT NULL,
    PRIMARY KEY (role_id, permission)
);

CREATE TABLE memberships (
    organization_id uuid NOT NULL REFERENCES organizations(id),
    user_id         uuid NOT NULL REFERENCES users(id),
    role_id         text NOT NULL REFERENCES roles(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, user_id)
);

-- ---------- workspaces (isolated client spaces inside an organisation) ----------
-- A consulting firm is one organisation with one workspace per client. Connections,
-- secrets and run history will hang off the workspace in later milestones.
CREATE TABLE workspaces (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id),
    name            text NOT NULL CHECK (length(trim(name)) > 0),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, name)
);

-- ---------- assets: projects and folders ----------
CREATE TABLE projects (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    workspace_id    uuid NOT NULL,
    name            text NOT NULL CHECK (length(trim(name)) > 0),
    description     text,
    owner_user_id   uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, workspace_id, name),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces (organization_id, id)
);

-- Composite foreign keys make it impossible for a folder to point at a project or
-- parent folder that belongs to a different organisation.
CREATE TABLE folders (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    project_id      uuid NOT NULL,
    parent_id       uuid,
    name            text NOT NULL CHECK (length(trim(name)) > 0),
    owner_user_id   uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id),
    FOREIGN KEY (organization_id, parent_id) REFERENCES folders (organization_id, id)
);
-- Sibling names are unique (NULL parent = top level of the project).
CREATE UNIQUE INDEX folders_sibling_name_uq
    ON folders (organization_id, project_id, COALESCE(parent_id, '00000000-0000-0000-0000-000000000000'::uuid), name);

-- ---------- audit (append-only) ----------
CREATE TABLE audit_events (
    id              bigserial PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id),
    actor_user_id   uuid REFERENCES users(id),
    action          text NOT NULL,          -- e.g. project.create
    object_type     text NOT NULL,
    object_id       uuid,
    detail          jsonb NOT NULL DEFAULT '{}'::jsonb,   -- never secrets
    occurred_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_events_org_time ON audit_events (organization_id, occurred_at DESC);

CREATE FUNCTION audit_events_block_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END $$;
CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_block_change();
CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION audit_events_block_change();

-- ---------- tenant context: row-level security ----------
-- The application sets  SET LOCAL app.organization_id = '<uuid>'  at the start of each
-- request transaction. Without it, tenant tables return no rows and accept no writes.
CREATE FUNCTION current_org() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.organization_id', true), '')::uuid $$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['memberships','workspaces','projects','folders','audit_events'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
          'CREATE POLICY tenant_isolation ON %I USING (organization_id = current_org()) WITH CHECK (organization_id = current_org())', t);
    END LOOP;
END $$;

-- ---------- seed roles ----------
INSERT INTO roles (id, description) VALUES
  ('org_admin', 'Manages users, connections and everything in the organisation'),
  ('designer',  'Creates and edits projects, mappings and tasks'),
  ('operator',  'Runs tasks and monitors executions'),
  ('viewer',    'Read-only');
INSERT INTO role_permissions (role_id, permission) VALUES
  ('org_admin','admin.users'),('org_admin','asset.write'),('org_admin','asset.read'),('org_admin','run.execute'),('org_admin','run.view'),
  ('designer','asset.write'),('designer','asset.read'),('designer','run.view'),
  ('operator','asset.read'),('operator','run.execute'),('operator','run.view'),
  ('viewer','asset.read'),('viewer','run.view');

INSERT INTO schema_migrations (version) VALUES ('001_foundation');
COMMIT;
