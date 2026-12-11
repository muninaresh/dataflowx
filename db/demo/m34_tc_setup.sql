-- M34 Transaction Control test targets (database dfx_demo). Safe to re-run: drops and recreates the six empty tables.
DROP TABLE IF EXISTS public.m34_t1_commit_before;
CREATE TABLE public.m34_t1_commit_before (id integer PRIMARY KEY, department text, status text, amount numeric, validation_status text);
GRANT ALL ON public.m34_t1_commit_before TO dfx_demo_user;
DROP TABLE IF EXISTS public.m34_t2_commit_after;
CREATE TABLE public.m34_t2_commit_after (id integer PRIMARY KEY, department text, status text, amount numeric, validation_status text);
GRANT ALL ON public.m34_t2_commit_after TO dfx_demo_user;
DROP TABLE IF EXISTS public.m34_t3_rollback_before;
CREATE TABLE public.m34_t3_rollback_before (id integer PRIMARY KEY, department text, status text, amount numeric, validation_status text);
GRANT ALL ON public.m34_t3_rollback_before TO dfx_demo_user;
DROP TABLE IF EXISTS public.m34_t4_rollback_after;
CREATE TABLE public.m34_t4_rollback_after (id integer PRIMARY KEY, department text, status text, amount numeric, validation_status text);
GRANT ALL ON public.m34_t4_rollback_after TO dfx_demo_user;
DROP TABLE IF EXISTS public.m34_t5_continue;
CREATE TABLE public.m34_t5_continue (id integer PRIMARY KEY, department text, status text, amount numeric, validation_status text);
GRANT ALL ON public.m34_t5_continue TO dfx_demo_user;
DROP TABLE IF EXISTS public.m34_t6_conditional;
CREATE TABLE public.m34_t6_conditional (id integer PRIMARY KEY, department text, status text, amount numeric, validation_status text);
GRANT ALL ON public.m34_t6_conditional TO dfx_demo_user;
