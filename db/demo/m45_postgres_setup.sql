-- M45 TEST DATA (not production): lookup and target tables in the demo database. Re-runnable; run ./db/setup_demo.sh first.
--   docker compose exec -T postgres psql -U dataflowx -d dfx_demo < db/demo/m45_postgres_setup.sql
DROP TABLE IF EXISTS public.customer_master, public.customer_target;
CREATE TABLE public.customer_master (customer_id integer PRIMARY KEY, segment text NOT NULL);
INSERT INTO public.customer_master VALUES (1,'GOLD'), (2,'SILVER'), (4,'GOLD');
CREATE TABLE public.customer_target (customer_id integer, customer_name text, date_of_birth date, customer_age integer, segment text);
GRANT SELECT ON public.customer_master TO dfx_demo_user;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON public.customer_target TO dfx_demo_user;
