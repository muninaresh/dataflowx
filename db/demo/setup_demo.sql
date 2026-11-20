-- Demo source and target tables for trying the PostgreSQL connector. Safe to re-run: it resets both.
CREATE TABLE IF NOT EXISTS public.customers_src (
    customer_id   integer PRIMARY KEY,
    customer_name text NOT NULL,
    status        text NOT NULL,
    balance       numeric(12,2),
    signup_date   date NOT NULL,
    updated_at    timestamp NOT NULL DEFAULT now()
);
TRUNCATE public.customers_src;
INSERT INTO public.customers_src (customer_id, customer_name, status, balance, signup_date) VALUES
 (1, 'alice rao',     'ACTIVE',   15000.50, '2024-01-15'),
 (2, '  bob khan ',   'ACTIVE',     800.00, '2024-02-01'),
 (3, 'carol dsouza',  'INACTIVE', 22000.00, '2023-11-30'),
 (4, 'dinesh kumar',  'ACTIVE',    3000.00, '2024-03-10'),
 (5, 'esha patel',    'ACTIVE',    5200.75, '2024-04-22'),
 (6, 'farhan ali',    'ACTIVE',        NULL, '2024-05-05'),
 (7, 'gita menon',    'ACTIVE',   10000.00, '2024-06-18'),
 (8, 'hari om',       'ACTIVE',    1200.00, '2024-07-01');

CREATE TABLE IF NOT EXISTS public.customers_dim (
    customer_id   integer PRIMARY KEY,
    customer_name text NOT NULL,
    balance       numeric(12,2),
    tier          text,
    loaded_at     timestamp NOT NULL DEFAULT now()
);
TRUNCATE public.customers_dim;

GRANT SELECT ON public.customers_src TO dfx_demo_user;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON public.customers_dim TO dfx_demo_user;
