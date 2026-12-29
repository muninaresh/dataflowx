-- M48 File orchestration. Additive only: no existing row is changed; one nullable column is added to workflow_runs.
--   workflow_runs.trigger_event : the file metadata of the event that started a run (NULL for every other run)
--   file_watchers               : one activation of a File Watcher step; 'state' holds the file observations between scans
--   file_watch_events           : every file a watcher has dealt with; the unique key is what prevents a second trigger
BEGIN;

ALTER TABLE workflow_runs ADD COLUMN trigger_event jsonb;

CREATE TABLE file_watchers (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    workflow_id     uuid NOT NULL,
    node            text NOT NULL,
    version_no      integer NOT NULL,
    revision_id     uuid NOT NULL,
    config          jsonb NOT NULL,
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active','stopped')),
    state           jsonb NOT NULL DEFAULT '{}'::jsonb,
    started_by      uuid NOT NULL REFERENCES users(id),
    started_at      timestamptz NOT NULL DEFAULT now(),
    stopped_at      timestamptz,
    stop_reason     text,
    next_scan_at    timestamptz NOT NULL DEFAULT now(),
    last_scan_at    timestamptz,
    last_error      text,
    error_count     integer NOT NULL DEFAULT 0,
    lease_owner     text,
    lease_until     timestamptz,
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, workflow_id, revision_id) REFERENCES workflow_revisions (organization_id, workflow_id, id)
);
CREATE UNIQUE INDEX file_watchers_one_active ON file_watchers (workflow_id) WHERE status = 'active';

CREATE TABLE file_watch_events (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL,
    workflow_id     uuid NOT NULL,
    node            text NOT NULL,
    watcher_id      uuid NOT NULL,
    dedupe_key      text NOT NULL,
    path            text NOT NULL,
    size            bigint NOT NULL,
    mtime_ns        bigint NOT NULL,
    detected_at     timestamptz NOT NULL DEFAULT now(),
    status          text NOT NULL CHECK (status IN ('baseline','triggered','archived','archive_skipped','run_failed')),
    run_id          uuid,
    archive_dir     text,
    note            text,
    UNIQUE (workflow_id, node, dedupe_key),
    FOREIGN KEY (organization_id, watcher_id) REFERENCES file_watchers (organization_id, id),
    FOREIGN KEY (organization_id, run_id) REFERENCES workflow_runs (organization_id, id)
);
CREATE INDEX file_watch_events_recent ON file_watch_events (organization_id, workflow_id, detected_at DESC);
CREATE INDEX file_watch_events_to_archive ON file_watch_events (organization_id, run_id) WHERE status = 'triggered' AND archive_dir IS NOT NULL;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['file_watchers','file_watch_events'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (organization_id = current_org()) WITH CHECK (organization_id = current_org())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON file_watchers, file_watch_events TO dfx_app;

-- Like due_workflow_runs(): the background monitor learns only ids here; everything else is read under row-level security.
CREATE FUNCTION due_file_watchers()
RETURNS TABLE (watcher_id uuid, organization_id uuid, due boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT w.id, w.organization_id, w.next_scan_at <= now() AND (w.lease_until IS NULL OR w.lease_until < now())
    FROM file_watchers w WHERE w.status = 'active' ORDER BY w.next_scan_at LIMIT 500
$$;
CREATE FUNCTION due_file_archives()
RETURNS TABLE (event_id uuid, organization_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT e.id, e.organization_id FROM file_watch_events e
    JOIN workflow_runs r ON r.id = e.run_id AND r.organization_id = e.organization_id
    WHERE e.status = 'triggered' AND e.archive_dir IS NOT NULL AND r.status NOT IN ('queued','running','waiting')
    ORDER BY e.detected_at LIMIT 100
$$;
REVOKE ALL ON FUNCTION due_file_watchers() FROM PUBLIC;
REVOKE ALL ON FUNCTION due_file_archives() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION due_file_watchers(), due_file_archives() TO dfx_app;

INSERT INTO schema_migrations (version) VALUES ('016_file_orchestration');
COMMIT;
