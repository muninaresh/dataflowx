-- Standard connection management:
--  * a third connection type, 'file' (a folder of flat files under the server's data folder; no host, no password)
--  * secret_enc: the password typed in the UI, stored ENCRYPTED (Fernet, key only in the server environment).
--    It is never selected into a list or returned by the API; secret_ref (env:DFX_SECRET_...) keeps working as before.
-- Existing connections keep their names and settings: the db_ / ff_ prefix applies to NEW connections only.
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
ALTER TABLE connections ADD CONSTRAINT connections_type_check CHECK (type IN ('postgres', 'mysql', 'file'));
ALTER TABLE connections ADD COLUMN secret_enc text CHECK (secret_enc IS NULL OR secret_enc ~ '^fx1:[A-Za-z0-9_=-]+$');
ALTER TABLE connections ADD CONSTRAINT connections_one_secret CHECK (secret_enc IS NULL OR secret_ref IS NULL);
INSERT INTO schema_migrations (version) VALUES ('009_connection_standard');
COMMIT;
