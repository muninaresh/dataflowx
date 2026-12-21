-- Deleting a project: its own permission, held by org_admin only.
--
--   project.delete : who may delete a PROJECT (the top-level folder that holds mappings, sessions and folders).
--                    It is deliberately narrower than asset.delete (org_admin and designer, which keeps covering mappings,
--                    sessions and sub-folders): designers do not gain the right to delete a whole project, and operator and
--                    viewer never hold it. Nothing else changes: a project is only ever deleted when it is empty (see
--                    backend/app/routes_assets.py), so no cascade and no data loss are possible.
-- The application role may already DELETE FROM projects (003): nothing to grant.
BEGIN;
INSERT INTO role_permissions (role_id, permission) VALUES ('org_admin', 'project.delete') ON CONFLICT DO NOTHING;
INSERT INTO schema_migrations (version) VALUES ('011_project_delete');
COMMIT;
