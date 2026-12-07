-- M31 demo tables for the database-side SQL Transformation sample (samples/pg_sql_transform_customers.json). Safe to re-run: it resets both tables.
-- Run it after setup_demo.sql:   psql -d dfx_demo -f db/demo/sql_transform_demo.sql
CREATE TABLE IF NOT EXISTS public.sql_customers (
    customer_id integer PRIMARY KEY,
    first_name  text NOT NULL,
    last_name   text NOT NULL,
    city        text NOT NULL,
    salary      numeric(12,2) NOT NULL
);
TRUNCATE public.sql_customers;
INSERT INTO public.sql_customers (customer_id, first_name, last_name, city, salary) VALUES
 (101, 'John',    'Smith',  'London',    50000),
 (102, 'David',   'Brown',  'New York',  60000),
 (103, 'Sarah',   'Wilson', 'London',    70000),
 (104, 'Michael', 'Taylor', 'Singapore', 80000),
 (105, 'Emma',    'Thomas', 'London',    55000);

CREATE TABLE IF NOT EXISTS public.sql_customers_out (
    customer_id     integer PRIMARY KEY,
    first_name      text,
    last_name       text,
    city            text,
    salary          numeric(12,2),
    revised_salary  numeric(14,3),
    salary_category text
);
TRUNCATE public.sql_customers_out;

-- The demo user only reads the source and writes the result table. The SQL Transformation also needs the TEMP privilege (granted to PUBLIC by default)
-- because it stages the incoming rows in a session-private temporary table.
GRANT SELECT ON public.sql_customers TO dfx_demo_user;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON public.sql_customers_out TO dfx_demo_user;
