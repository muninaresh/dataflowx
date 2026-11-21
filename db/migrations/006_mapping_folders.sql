-- Mappings can live in folders (or at the top level of a project when folder_id is NULL).
-- The composite foreign key guarantees the folder belongs to the SAME project and organisation.
BEGIN;

ALTER TABLE folders ADD CONSTRAINT folders_org_project_id_uq UNIQUE (organization_id, project_id, id);

ALTER TABLE mappings ADD COLUMN folder_id uuid;
ALTER TABLE mappings ADD CONSTRAINT mappings_folder_fk
    FOREIGN KEY (organization_id, project_id, folder_id) REFERENCES folders (organization_id, project_id, id);

-- Names were unique per project; now they are unique per folder (NULL folder = project top level).
DO $$
DECLARE c text;
BEGIN
    SELECT conname INTO c FROM pg_constraint
    WHERE conrelid = 'mappings'::regclass AND contype = 'u'
      AND (SELECT array_agg(attname ORDER BY attname) FROM pg_attribute WHERE attrelid = conrelid AND attnum = ANY (conkey))
          = ARRAY['name', 'organization_id', 'project_id']::name[];
    IF c IS NOT NULL THEN EXECUTE format('ALTER TABLE mappings DROP CONSTRAINT %I', c); END IF;
END $$;
CREATE UNIQUE INDEX mappings_name_per_folder_uq ON mappings
    (organization_id, project_id, COALESCE(folder_id, '00000000-0000-0000-0000-000000000000'::uuid), name);

INSERT INTO schema_migrations (version) VALUES ('006_mapping_folders');
COMMIT;
