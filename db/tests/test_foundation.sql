-- Run as superuser on an empty database after all migrations (the app role comes from 003). Each check prints PASS or aborts.
\set ON_ERROR_STOP on
INSERT INTO organizations (id,name,slug) VALUES
 ('aaaaaaaa-0000-0000-0000-000000000001','Acme Consulting','acme'),
 ('bbbbbbbb-0000-0000-0000-000000000002','Beta Retail','beta');
INSERT INTO users (id,email,display_name) VALUES
 ('11111111-0000-0000-0000-000000000001','alice@acme.test','Alice'),
 ('22222222-0000-0000-0000-000000000002','bob@beta.test','Bob');
INSERT INTO memberships (organization_id,user_id,role_id) VALUES
 ('aaaaaaaa-0000-0000-0000-000000000001','11111111-0000-0000-0000-000000000001','org_admin'),
 ('bbbbbbbb-0000-0000-0000-000000000002','22222222-0000-0000-0000-000000000002','org_admin'),
 ('bbbbbbbb-0000-0000-0000-000000000002','11111111-0000-0000-0000-000000000001','viewer');

INSERT INTO workspaces (id,organization_id,name) VALUES
 ('c0000000-0000-0000-0000-0000000000c1','aaaaaaaa-0000-0000-0000-000000000001','Client: Shop A'),
 ('c0000000-0000-0000-0000-0000000000c2','aaaaaaaa-0000-0000-0000-000000000001','Client: Shop B'),
 ('c0000000-0000-0000-0000-0000000000c3','bbbbbbbb-0000-0000-0000-000000000002','Default');

SET ROLE dfx_app;

-- 1. no tenant context => nothing visible, nothing writable
SELECT count(*) = 0 AS pass_no_context_sees_nothing FROM projects \gset
\if :pass_no_context_sees_nothing \echo PASS 1 no context: no rows \else \echo FAIL 1 \quit \endif
DO $$ BEGIN
  BEGIN
    INSERT INTO projects (organization_id,workspace_id,name,owner_user_id)
      VALUES ('aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','x','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 2 insert without context succeeded';
  EXCEPTION WHEN insufficient_privilege THEN RAISE NOTICE 'PASS 2 insert without context blocked';
  END;
END $$;

-- 3. Acme creates a project, folder tree and audit row
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
INSERT INTO projects (id,organization_id,workspace_id,name,owner_user_id) VALUES
 ('a0000000-0000-0000-0000-0000000000a1','aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','Customer Load','11111111-0000-0000-0000-000000000001');
INSERT INTO folders (id,organization_id,project_id,parent_id,name,owner_user_id) VALUES
 ('f0000000-0000-0000-0000-0000000000f1','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1',NULL,'Mappings','11111111-0000-0000-0000-000000000001'),
 ('f0000000-0000-0000-0000-0000000000f2','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','f0000000-0000-0000-0000-0000000000f1','Daily','11111111-0000-0000-0000-000000000001');
INSERT INTO audit_events (organization_id,actor_user_id,action,object_type,object_id)
 VALUES ('aaaaaaaa-0000-0000-0000-000000000001','11111111-0000-0000-0000-000000000001','project.create','project','a0000000-0000-0000-0000-0000000000a1');
COMMIT;
\echo PASS 3 Acme created project, folders, audit row

-- 4. Beta cannot see Acme's data
BEGIN;
SET LOCAL app.organization_id = 'bbbbbbbb-0000-0000-0000-000000000002';
SELECT (SELECT count(*) FROM projects)=0 AND (SELECT count(*) FROM folders)=0 AND (SELECT count(*) FROM audit_events)=0 AS ok \gset
\if :ok \echo PASS 4 other organisation sees no projects, folders or audit rows \else \echo FAIL 4 \quit \endif
-- 5. Beta cannot write rows into Acme
DO $$ BEGIN
  BEGIN
    INSERT INTO projects (organization_id,workspace_id,name,owner_user_id)
      VALUES ('aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','sneaky','22222222-0000-0000-0000-000000000002');
    RAISE EXCEPTION 'FAIL 5 cross-org insert succeeded';
  EXCEPTION WHEN insufficient_privilege THEN RAISE NOTICE 'PASS 5 cross-org insert blocked';
  END;
END $$;
-- 6. Beta cannot attach a folder to Acme's project (composite FK), even for its own org id
DO $$ BEGIN
  BEGIN
    INSERT INTO folders (organization_id,project_id,name,owner_user_id)
      VALUES ('bbbbbbbb-0000-0000-0000-000000000002','a0000000-0000-0000-0000-0000000000a1','x','22222222-0000-0000-0000-000000000002');
    RAISE EXCEPTION 'FAIL 6 folder attached to foreign project';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 6 foreign project blocked by composite FK';
  END;
END $$;
ROLLBACK;

-- 6b. Beta cannot put a project into Acme's workspace (composite FK)
BEGIN;
SET LOCAL app.organization_id = 'bbbbbbbb-0000-0000-0000-000000000002';
DO $$ BEGIN
  BEGIN
    INSERT INTO projects (organization_id,workspace_id,name,owner_user_id)
      VALUES ('bbbbbbbb-0000-0000-0000-000000000002','c0000000-0000-0000-0000-0000000000c1','p','22222222-0000-0000-0000-000000000002');
    RAISE EXCEPTION 'FAIL 6b project placed in foreign workspace';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 6b foreign workspace blocked by composite FK';
  END;
END $$;
ROLLBACK;

-- 6c. same project name allowed in two client workspaces of one organisation, not twice in one
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
INSERT INTO projects (organization_id,workspace_id,name,owner_user_id)
  VALUES ('aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c2','Customer Load','11111111-0000-0000-0000-000000000001');
DO $$ BEGIN
  BEGIN
    INSERT INTO projects (organization_id,workspace_id,name,owner_user_id)
      VALUES ('aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','Customer Load','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 6c duplicate name in one workspace';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 6c same name ok across workspaces, blocked within one';
  END;
END $$;
ROLLBACK;

-- 7. duplicate sibling folder names rejected, including at top level (NULL parent)
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
DO $$ BEGIN
  BEGIN
    INSERT INTO folders (organization_id,project_id,parent_id,name,owner_user_id) VALUES
     ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1',NULL,'Mappings','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 7 duplicate top-level folder accepted';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 7 duplicate sibling name blocked';
  END;
END $$;
-- 8. audit is append-only, even for the org's own rows
DO $$ BEGIN
  BEGIN
    UPDATE audit_events SET action='tampered';
    RAISE EXCEPTION 'FAIL 8 audit update allowed';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM LIKE 'FAIL%' THEN RAISE; END IF;
    RAISE NOTICE 'PASS 8 audit update blocked (%)', SQLERRM;
  END;
END $$;
DO $$ BEGIN
  BEGIN
    DELETE FROM audit_events;
    RAISE EXCEPTION 'FAIL 9 audit delete allowed';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM LIKE 'FAIL%' THEN RAISE; END IF;
    RAISE NOTICE 'PASS 9 audit delete blocked (%)', SQLERRM;
  END;
END $$;
ROLLBACK;

-- 10. email must be lower case and unique
RESET ROLE;
DO $$ BEGIN
  BEGIN INSERT INTO users (email,display_name) VALUES ('Alice@Acme.test','dup'); RAISE EXCEPTION 'FAIL 10a';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS 10a mixed-case email rejected'; END;
  BEGIN INSERT INTO users (email,display_name) VALUES ('alice@acme.test','dup'); RAISE EXCEPTION 'FAIL 10b';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 10b duplicate email rejected'; END;
END $$;

-- 11. organisations are tenant data too
SET ROLE dfx_app;
SELECT count(*) = 0 AS ok FROM organizations \gset
\if :ok \echo PASS 11a no context: no organisations visible \else \echo FAIL 11a \quit \endif
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
SELECT count(*) = 1 AND min(slug) = 'acme' AS ok FROM organizations \gset
\if :ok \echo PASS 11b only the own organisation is visible \else \echo FAIL 11b \quit \endif
ROLLBACK;

-- 12. memberships: direct reads blocked without context; the narrow function lists one user's organisations
SELECT count(*) = 0 AS ok FROM memberships \gset
\if :ok \echo PASS 12a memberships invisible without context \else \echo FAIL 12a \quit \endif
SELECT count(*) = 2 AND bool_or(role_id = 'viewer') AND bool_or(role_id = 'org_admin') AS ok
  FROM my_memberships('11111111-0000-0000-0000-000000000001') \gset
\if :ok \echo PASS 12b my_memberships lists both organisations with roles \else \echo FAIL 12b \quit \endif
SELECT count(*) = 0 AS ok FROM my_memberships('99999999-0000-0000-0000-000000000009') \gset
\if :ok \echo PASS 12c unknown user has no memberships \else \echo FAIL 12c \quit \endif

-- 13. sessions can be created and revoked but not deleted
DO $$ BEGIN
  INSERT INTO sessions (user_id, token_hash, expires_at)
    VALUES ('11111111-0000-0000-0000-000000000001', repeat('a', 64), now() + interval '1 hour');
  UPDATE sessions SET revoked_at = now() WHERE token_hash = repeat('a', 64);
  BEGIN
    DELETE FROM sessions;
    RAISE EXCEPTION 'FAIL 13 session delete allowed';
  EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'PASS 13 sessions can be created and revoked, not deleted';
  END;
END $$;
RESET ROLE;

-- 14. connections: tenant isolation and the secret-reference rule
INSERT INTO connections (id, organization_id, workspace_id, name, type, config, secret_ref, created_by) VALUES
 ('d0000000-0000-0000-0000-0000000000d1','aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1',
  'demo_pg','postgres','{"host":"x"}','env:DFX_SECRET_DEMO','11111111-0000-0000-0000-000000000001');
SET ROLE dfx_app;
BEGIN;
SET LOCAL app.organization_id = 'bbbbbbbb-0000-0000-0000-000000000002';
SELECT count(*) = 0 AS ok FROM connections \gset
\if :ok \echo PASS 14a other organisation cannot see the connection \else \echo FAIL 14a \quit \endif
ROLLBACK;
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
SELECT count(*) = 1 AS ok FROM connections \gset
\if :ok \echo PASS 14b owner organisation sees its connection \else \echo FAIL 14b \quit \endif
ROLLBACK;
RESET ROLE;
DO $$ BEGIN
  BEGIN
    INSERT INTO connections (organization_id, workspace_id, name, type, config, secret_ref, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','bad1','postgres','{}','hunter2','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 14c raw password accepted';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS 14c raw password in secret_ref rejected'; END;
  BEGIN
    INSERT INTO connections (organization_id, workspace_id, name, type, config, secret_ref, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','bad2','postgres','{}','env:DATABASE_URL','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 14d platform variable accepted';
  EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS 14d reference outside DFX_SECRET_ prefix rejected'; END;
  BEGIN
    INSERT INTO connections (organization_id, workspace_id, name, type, config, secret_ref, created_by)
    VALUES ('bbbbbbbb-0000-0000-0000-000000000002','c0000000-0000-0000-0000-0000000000c1','bad3','postgres','{}',NULL,'11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 14e cross-organisation workspace accepted';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 14e workspace of another organisation rejected'; END;
END $$;

-- 15. mappings: revisions and versions are immutable, tenant isolated, and cannot cross mappings
INSERT INTO mappings (id, organization_id, project_id, name, created_by) VALUES
 ('e0000000-0000-0000-0000-0000000000e1','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','map one','11111111-0000-0000-0000-000000000001'),
 ('e0000000-0000-0000-0000-0000000000e2','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','map two','11111111-0000-0000-0000-000000000001');
INSERT INTO mapping_revisions (id, organization_id, mapping_id, revision, spec, created_by) VALUES
 ('e1000000-0000-0000-0000-000000000001','aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e1',1,'{"nodes":[]}','11111111-0000-0000-0000-000000000001'),
 ('e1000000-0000-0000-0000-000000000002','aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e1',2,'{"nodes":[1]}','11111111-0000-0000-0000-000000000001'),
 ('e1000000-0000-0000-0000-000000000003','aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e2',1,'{"nodes":[]}','11111111-0000-0000-0000-000000000001');
INSERT INTO mapping_versions (id, organization_id, mapping_id, revision_id, label, published_by) VALUES
 ('e2000000-0000-0000-0000-000000000001','aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e1','e1000000-0000-0000-0000-000000000002','v1','11111111-0000-0000-0000-000000000001');
SET ROLE dfx_app;
BEGIN;
SET LOCAL app.organization_id = 'bbbbbbbb-0000-0000-0000-000000000002';
SELECT (SELECT count(*) FROM mappings) + (SELECT count(*) FROM mapping_revisions) + (SELECT count(*) FROM mapping_versions) + (SELECT count(*) FROM executions) = 0 AS ok \gset
\if :ok \echo PASS 15a other organisation sees no mappings, revisions, versions or executions \else \echo FAIL 15a \quit \endif
ROLLBACK;
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
SELECT (SELECT count(*) FROM mappings) = 2 AND (SELECT count(*) FROM mapping_revisions) = 3 AS ok \gset
\if :ok \echo PASS 15b owner organisation sees its mappings and revisions \else \echo FAIL 15b \quit \endif
ROLLBACK;
RESET ROLE;
DO $$ BEGIN
  BEGIN UPDATE mapping_revisions SET note = 'tamper'; RAISE EXCEPTION 'FAIL 15c revision updated';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM LIKE 'FAIL%' THEN RAISE; END IF; RAISE NOTICE 'PASS 15c revisions cannot be changed (%)', SQLERRM; END;
  BEGIN DELETE FROM mapping_versions; RAISE EXCEPTION 'FAIL 15d version deleted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM LIKE 'FAIL%' THEN RAISE; END IF; RAISE NOTICE 'PASS 15d published versions cannot be deleted (%)', SQLERRM; END;
  BEGIN
    INSERT INTO mapping_versions (organization_id, mapping_id, revision_id, label, published_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e1','e1000000-0000-0000-0000-000000000003','v9','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 15e version pointing at another mapping revision accepted';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 15e a version cannot point at another mapping''s revision'; END;
  BEGIN
    INSERT INTO mapping_versions (organization_id, mapping_id, revision_id, label, published_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e1','e1000000-0000-0000-0000-000000000001','v1','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 15f duplicate label accepted';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 15f duplicate version label rejected'; END;
END $$;

-- 16. mappings in folders: same project only, names unique per folder
INSERT INTO projects (id, organization_id, workspace_id, name, owner_user_id) VALUES
 ('a0000000-0000-0000-0000-0000000000a2','aaaaaaaa-0000-0000-0000-000000000001','c0000000-0000-0000-0000-0000000000c1','second project','11111111-0000-0000-0000-000000000001');
INSERT INTO folders (id, organization_id, project_id, name, owner_user_id) VALUES
 ('f1000000-0000-0000-0000-0000000000f1','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','folder in first','11111111-0000-0000-0000-000000000001'),
 ('f2000000-0000-0000-0000-0000000000f2','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a2','folder in second','11111111-0000-0000-0000-000000000001');
DO $$ BEGIN
  INSERT INTO mappings (organization_id, project_id, folder_id, name, created_by)
  VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','f1000000-0000-0000-0000-0000000000f1','map one','11111111-0000-0000-0000-000000000001');
  RAISE NOTICE 'PASS 16a same name allowed in a folder and at the top level of the project';
  BEGIN
    INSERT INTO mappings (organization_id, project_id, folder_id, name, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','f2000000-0000-0000-0000-0000000000f2','bad','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 16b folder of another project accepted';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 16b a mapping cannot use another project''s folder'; END;
  BEGIN
    INSERT INTO mappings (organization_id, project_id, folder_id, name, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','f1000000-0000-0000-0000-0000000000f1','map one','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 16c duplicate name in a folder accepted';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 16c duplicate name in the same folder rejected'; END;
  BEGIN
    INSERT INTO mappings (organization_id, project_id, name, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','map one','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 16d duplicate name at project top level accepted';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 16d duplicate name at the project top level rejected'; END;
END $$;

-- 17. sessions (mapping_tasks): same project, existing version, tenant isolation, history survives deletion
INSERT INTO mapping_tasks (id, organization_id, project_id, name, mapping_id, version_label, params, created_by) VALUES
 ('b1000000-0000-0000-0000-0000000000b1','aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','nightly run',
  'e0000000-0000-0000-0000-0000000000e1','v1','{"p_status":"ACTIVE"}','11111111-0000-0000-0000-000000000001');
SET ROLE dfx_app;
BEGIN;
SET LOCAL app.organization_id = 'bbbbbbbb-0000-0000-0000-000000000002';
SELECT count(*) = 0 AS ok FROM mapping_tasks \gset
\if :ok \echo PASS 17a other organisation cannot see the session \else \echo FAIL 17a \quit \endif
ROLLBACK;
BEGIN;
SET LOCAL app.organization_id = 'aaaaaaaa-0000-0000-0000-000000000001';
SELECT count(*) = 1 AS ok FROM mapping_tasks \gset
\if :ok \echo PASS 17b owner organisation sees its session \else \echo FAIL 17b \quit \endif
ROLLBACK;
RESET ROLE;
DO $$ BEGIN
  BEGIN
    INSERT INTO mapping_tasks (organization_id, project_id, name, mapping_id, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a2','wrong project','e0000000-0000-0000-0000-0000000000e1','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 17c mapping of another project accepted';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 17c a session cannot use a mapping from another project'; END;
  BEGIN
    INSERT INTO mapping_tasks (organization_id, project_id, name, mapping_id, version_label, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','no such version','e0000000-0000-0000-0000-0000000000e1','v404','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 17d unknown version accepted';
  EXCEPTION WHEN foreign_key_violation THEN RAISE NOTICE 'PASS 17d a pinned version must exist for that mapping'; END;
  BEGIN
    INSERT INTO mapping_tasks (organization_id, project_id, name, mapping_id, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','nightly run','e0000000-0000-0000-0000-0000000000e1','11111111-0000-0000-0000-000000000001');
    RAISE EXCEPTION 'FAIL 17e duplicate session name accepted';
  EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'PASS 17e duplicate session name rejected'; END;
  BEGIN
    INSERT INTO mapping_tasks (organization_id, project_id, name, mapping_id, created_by)
    VALUES ('aaaaaaaa-0000-0000-0000-000000000001','a0000000-0000-0000-0000-0000000000a1','unpinned','e0000000-0000-0000-0000-0000000000e1','11111111-0000-0000-0000-000000000001');
    RAISE NOTICE 'PASS 17f a session without a pinned version is allowed (runs the latest published)';
  END;
END $$;
INSERT INTO executions (id, organization_id, mapping_id, revision_id, version_id, task_id, status, started_by) VALUES
 ('b2000000-0000-0000-0000-0000000000b2','aaaaaaaa-0000-0000-0000-000000000001','e0000000-0000-0000-0000-0000000000e1','e1000000-0000-0000-0000-000000000002',
  'e2000000-0000-0000-0000-000000000001','b1000000-0000-0000-0000-0000000000b1','succeeded','11111111-0000-0000-0000-000000000001');
DELETE FROM mapping_tasks WHERE id = 'b1000000-0000-0000-0000-0000000000b1';
SELECT count(*) = 1 AS ok FROM executions WHERE id = 'b2000000-0000-0000-0000-0000000000b2' AND task_id IS NULL \gset
\if :ok \echo PASS 17g deleting a session keeps the run history \else \echo FAIL 17g \quit \endif
\echo ALL FOUNDATION CHECKS DONE
