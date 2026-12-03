-- Deleting assets: a new permission, and a way to delete a mapping without breaking history.
--
--   asset.delete  : who may delete mappings, sessions and folders (org_admin and designer, the two roles that already had asset.write,
--                   so nobody who could delete a session before loses that right; operator and viewer never get it)
--   mappings.deleted_at / deleted_by : a mapping is DELETED SOFTLY. Its revisions and published versions are immutable by design
--                   (005), and every run in the history points at the exact revision that ran, so the rows must stay.
--                   A deleted mapping disappears from lists, cannot be opened, saved, published or run, and its name is free again.
--   a folder is removed for real (nothing refers to it once it is empty); deleting a mapping also detaches it from its folder
--                   so the folder can go.
BEGIN;

INSERT INTO role_permissions (role_id, permission) VALUES ('org_admin', 'asset.delete'), ('designer', 'asset.delete')
ON CONFLICT DO NOTHING;

ALTER TABLE mappings ADD COLUMN deleted_at timestamptz;
ALTER TABLE mappings ADD COLUMN deleted_by uuid REFERENCES users(id);
ALTER TABLE mappings ADD CONSTRAINT mappings_deleted_pair_ck CHECK ((deleted_at IS NULL) = (deleted_by IS NULL));

-- Names are unique per folder among the mappings that still exist: a deleted mapping's name can be used again.
DROP INDEX mappings_name_per_folder_uq;
CREATE UNIQUE INDEX mappings_name_per_folder_uq ON mappings
    (organization_id, project_id, COALESCE(folder_id, '00000000-0000-0000-0000-000000000000'::uuid), name)
    WHERE deleted_at IS NULL;

-- Listing what is left in a project or folder is the common query.
CREATE INDEX mappings_live_by_project ON mappings (organization_id, project_id) WHERE deleted_at IS NULL;

-- Backstop against a race: a session created at the very moment its mapping is deleted. FOR SHARE waits for a delete that is in
-- progress and then sees the result, so the insert is refused instead of leaving a session that points at a deleted mapping.
CREATE FUNCTION mapping_task_needs_live_mapping() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE gone timestamptz;
BEGIN
    SELECT deleted_at INTO gone FROM mappings WHERE id = NEW.mapping_id AND organization_id = NEW.organization_id FOR SHARE;
    IF gone IS NOT NULL THEN
        RAISE EXCEPTION 'mapping % has been deleted', NEW.mapping_id USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER mapping_tasks_live_mapping BEFORE INSERT OR UPDATE OF mapping_id ON mapping_tasks
    FOR EACH ROW EXECUTE FUNCTION mapping_task_needs_live_mapping();

-- The application role may already UPDATE mappings and DELETE folders and mapping_tasks (005, 003, 007): nothing else to grant.
INSERT INTO schema_migrations (version) VALUES ('010_delete_support');
COMMIT;
