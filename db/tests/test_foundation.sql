-- Run as superuser on an empty database after 001. Each check prints PASS or aborts.
\set ON_ERROR_STOP on
CREATE ROLE dfx_app LOGIN NOSUPERUSER;
GRANT USAGE ON SCHEMA public TO dfx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON organizations, users, memberships, workspaces, projects, folders TO dfx_app;
GRANT SELECT, INSERT ON audit_events TO dfx_app;
GRANT USAGE ON SEQUENCE audit_events_id_seq TO dfx_app;
GRANT SELECT ON roles, role_permissions TO dfx_app;

INSERT INTO organizations (id,name,slug) VALUES
 ('aaaaaaaa-0000-0000-0000-000000000001','Acme Consulting','acme'),
 ('bbbbbbbb-0000-0000-0000-000000000002','Beta Retail','beta');
INSERT INTO users (id,email,display_name) VALUES
 ('11111111-0000-0000-0000-000000000001','alice@acme.test','Alice'),
 ('22222222-0000-0000-0000-000000000002','bob@beta.test','Bob');
INSERT INTO memberships (organization_id,user_id,role_id) VALUES
 ('aaaaaaaa-0000-0000-0000-000000000001','11111111-0000-0000-0000-000000000001','org_admin'),
 ('bbbbbbbb-0000-0000-0000-000000000002','22222222-0000-0000-0000-000000000002','org_admin');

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
\echo ALL FOUNDATION CHECKS DONE
