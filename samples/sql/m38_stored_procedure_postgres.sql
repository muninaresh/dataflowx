-- M38 Stored Procedure transformation: test objects for PostgreSQL 11+ (run as a user that may create a schema; re-runnable).
-- The business scenario of the brief (sp_process_customer_account) plus the small procedures the automated tests use.
CREATE SCHEMA IF NOT EXISTS dfx_sp;

CREATE TABLE IF NOT EXISTS dfx_sp.customer_account_log (
    log_id            bigserial PRIMARY KEY,
    customer_id       integer,
    process_status    text,
    account_reference text,
    account_status    text,
    processed_at      timestamp NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dfx_sp.log_entries (entry_id bigserial PRIMARY KEY, msg text, logged_at timestamp NOT NULL DEFAULT now());
CREATE SEQUENCE IF NOT EXISTS dfx_sp.flaky_seq;

-- the business rule, in one place: used by the procedure (OUT parameters) and by the function (result set)
CREATE OR REPLACE FUNCTION dfx_sp.account_decision(p_id integer, p_name text, p_type text, p_balance numeric)
RETURNS TABLE (status text, message text, ref text, account_status text) LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF p_id IS NULL OR p_id <= 0 THEN
        RETURN QUERY SELECT 'REJECTED'::text, 'Invalid customer id'::text, NULL::text, 'REJECTED'::text; RETURN;
    END IF;
    IF p_name IS NULL OR btrim(p_name) = '' THEN
        RETURN QUERY SELECT 'REJECTED'::text, 'Customer name is required'::text, NULL::text, 'REJECTED'::text; RETURN;
    END IF;
    IF p_type IS NULL OR upper(p_type) NOT IN ('SAVINGS', 'CURRENT', 'PREMIUM') THEN
        RETURN QUERY SELECT 'REJECTED'::text, ('Unknown account type ' || coalesce(p_type, 'NULL'))::text, NULL::text, 'REJECTED'::text; RETURN;
    END IF;
    IF p_balance IS NULL OR p_balance < 0 THEN
        RETURN QUERY SELECT 'REJECTED'::text, 'Balance cannot be negative'::text, NULL::text, 'REJECTED'::text; RETURN;
    END IF;
    IF upper(p_type) = 'PREMIUM' AND p_balance < 10000 THEN
        RETURN QUERY SELECT 'REVIEW'::text, 'Premium accounts need a balance of at least 10000'::text,
            ('ACC-PRE-' || lpad(p_id::text, 6, '0'))::text, 'PENDING'::text; RETURN;
    END IF;
    RETURN QUERY SELECT 'OK'::text, 'Account processed'::text,
        ('ACC-' || left(upper(p_type), 3) || '-' || lpad(p_id::text, 6, '0'))::text, 'ACTIVE'::text;
END $$;

-- IN x4, OUT x3 (a PostgreSQL procedure returns its OUT values as one row)
CREATE OR REPLACE PROCEDURE dfx_sp.sp_process_customer_account(
    IN in_customer_id integer, IN in_customer_name text, IN in_account_type text, IN in_account_balance numeric,
    OUT out_process_status text, OUT out_process_message text, OUT out_account_reference text)
LANGUAGE plpgsql AS $$
DECLARE d record;
BEGIN
    SELECT * INTO d FROM dfx_sp.account_decision(in_customer_id, in_customer_name, in_account_type, in_account_balance);
    out_process_status := d.status; out_process_message := d.message; out_account_reference := d.ref;
    INSERT INTO dfx_sp.customer_account_log (customer_id, process_status, account_reference, account_status)
    VALUES (in_customer_id, d.status, d.ref, d.account_status);
END $$;

-- the same business rule as a function that RETURNS A RESULT SET (a PostgreSQL procedure cannot return rows)
CREATE OR REPLACE FUNCTION dfx_sp.fn_customer_account_result(in_customer_id integer, in_customer_name text, in_account_type text, in_account_balance numeric)
RETURNS TABLE (customer_id integer, customer_name text, account_reference text, account_status text, processed_timestamp timestamp)
LANGUAGE sql AS $$
    SELECT in_customer_id, in_customer_name, d.ref, d.account_status, now()::timestamp FROM dfx_sp.account_decision(in_customer_id, in_customer_name, in_account_type, in_account_balance) d;
$$;

-- INOUT
CREATE OR REPLACE PROCEDURE dfx_sp.sp_adjust_balance(INOUT p_balance numeric, IN p_delta numeric) LANGUAGE plpgsql AS $$
BEGIN p_balance := coalesce(p_balance, 0) + coalesce(p_delta, 0); END $$;

-- return value
CREATE OR REPLACE FUNCTION dfx_sp.fn_add_tax(p_amount numeric, p_rate numeric) RETURNS numeric LANGUAGE sql IMMUTABLE AS $$ SELECT round(p_amount * (1 + p_rate / 100), 2) $$;

-- OUT values from a function
CREATE OR REPLACE FUNCTION dfx_sp.fn_split_name(p_full text, OUT first_name text, OUT last_name text) LANGUAGE sql IMMUTABLE AS $$
    SELECT split_part(p_full, ' ', 1), nullif(trim(substr(p_full, length(split_part(p_full, ' ', 1)) + 1)), '') $$;

-- overloads (the designer must ask which one)
CREATE OR REPLACE FUNCTION dfx_sp.fn_over(p integer) RETURNS integer LANGUAGE sql AS $$ SELECT p + 1 $$;
CREATE OR REPLACE FUNCTION dfx_sp.fn_over(p text) RETURNS text LANGUAGE sql AS $$ SELECT p || '!' $$;

-- writes a row (to see commit / rollback of the transaction modes)
CREATE OR REPLACE PROCEDURE dfx_sp.sp_write_log(IN p_msg text) LANGUAGE plpgsql AS $$
BEGIN INSERT INTO dfx_sp.log_entries (msg) VALUES (p_msg); END $$;

-- errors and time
CREATE OR REPLACE PROCEDURE dfx_sp.sp_fail_if_negative(IN p_value integer) LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO dfx_sp.log_entries (msg) VALUES ('before-fail ' || coalesce(p_value::text, 'NULL'));
    IF p_value < 0 THEN RAISE EXCEPTION 'negative value not allowed'; END IF;
END $$;
CREATE OR REPLACE PROCEDURE dfx_sp.sp_sleep(IN p_seconds numeric) LANGUAGE plpgsql AS $$
BEGIN PERFORM pg_sleep(p_seconds); END $$;

-- fails with a serialization failure on every odd call (the sequence is not rolled back), succeeds on the retry
CREATE OR REPLACE PROCEDURE dfx_sp.sp_flaky(IN p_key text) LANGUAGE plpgsql AS $$
BEGIN
    IF nextval('dfx_sp.flaky_seq') % 2 = 1 THEN RAISE EXCEPTION USING ERRCODE = '40001', MESSAGE = 'simulated serialization failure'; END IF;
    INSERT INTO dfx_sp.log_entries (msg) VALUES ('flaky ok ' || p_key);
END $$;

-- manages its own transaction (only possible outside a transaction block: execution mode "autocommit")
CREATE OR REPLACE PROCEDURE dfx_sp.sp_log_and_commit(IN p_msg text) LANGUAGE plpgsql AS $$
BEGIN INSERT INTO dfx_sp.log_entries (msg) VALUES (p_msg); COMMIT; END $$;

CREATE OR REPLACE PROCEDURE dfx_sp.sp_no_args() LANGUAGE plpgsql AS $$ BEGIN INSERT INTO dfx_sp.log_entries (msg) VALUES ('no-args'); END $$;

-- a procedure that only its owner may run (the tests connect as a second user to see a real "permission denied")
CREATE OR REPLACE PROCEDURE dfx_sp.sp_restricted() LANGUAGE plpgsql AS $$ BEGIN INSERT INTO dfx_sp.log_entries (msg) VALUES ('restricted'); END $$;
REVOKE ALL ON PROCEDURE dfx_sp.sp_restricted() FROM PUBLIC;

-- a function without rows (an empty result set)
CREATE OR REPLACE FUNCTION dfx_sp.fn_no_rows(p integer) RETURNS TABLE (n integer) LANGUAGE sql AS $$ SELECT p WHERE p > 100 $$;

-- PostgreSQL function shapes DataFlowX discovers and calls (SELECT * FROM f(...)); the tests check each one
CREATE TABLE IF NOT EXISTS dfx_sp.shape_acct (id integer, name text, bal numeric(12,2));
DELETE FROM dfx_sp.shape_acct;
INSERT INTO dfx_sp.shape_acct VALUES (1, 'a', 10.50), (2, 'b', 20.00), (3, 'c', 30.25);
CREATE OR REPLACE FUNCTION dfx_sp.fn_setof_table(p integer) RETURNS SETOF dfx_sp.shape_acct LANGUAGE sql AS $$ SELECT * FROM dfx_sp.shape_acct WHERE id <= p ORDER BY id $$;
CREATE OR REPLACE FUNCTION dfx_sp.fn_composite(p integer) RETURNS dfx_sp.shape_acct LANGUAGE sql AS $$ SELECT * FROM dfx_sp.shape_acct WHERE id = p $$;
CREATE OR REPLACE FUNCTION dfx_sp.fn_setof_out(p integer, OUT a integer, OUT b text) RETURNS SETOF record LANGUAGE sql AS $$ SELECT i, 'r' || i FROM generate_series(1, p) i $$;
CREATE OR REPLACE FUNCTION dfx_sp.fn_setof_scalar(p integer) RETURNS SETOF integer LANGUAGE sql AS $$ SELECT generate_series(1, p) $$;
