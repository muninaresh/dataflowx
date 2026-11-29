-- Connections: allow the 'mysql' connection type next to 'postgres'.
-- The original CHECK (migration 004) was unnamed, so it is found by what it says rather than by name.
BEGIN;
DO $$
DECLARE c text;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
           WHERE conrelid = 'connections'::regclass AND contype = 'c'
             AND pg_get_constraintdef(oid) LIKE '%type%postgres%'
  LOOP
    EXECUTE format('ALTER TABLE connections DROP CONSTRAINT %I', c);
  END LOOP;
END $$;
ALTER TABLE connections ADD CONSTRAINT connections_type_check CHECK (type IN ('postgres', 'mysql'));
INSERT INTO schema_migrations (version) VALUES ('008_mysql_connection_type');
COMMIT;
