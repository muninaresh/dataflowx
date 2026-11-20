#!/usr/bin/env bash
# Creates the demo database dfx_demo (role dfx_demo_user, password demo_password: development only)
# with a source table and a target table. Safe to re-run; each run resets the demo data.
set -euo pipefail
cd "$(dirname "$0")/.."
PSQL="docker compose exec -T postgres psql -q -U dataflowx -v ON_ERROR_STOP=1"
$PSQL -d postgres <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dfx_demo_user') THEN
    CREATE ROLE dfx_demo_user LOGIN PASSWORD 'demo_password' NOSUPERUSER;
  END IF;
END $$;
SQL
exists=$($PSQL -d postgres -tA -c "SELECT 1 FROM pg_database WHERE datname = 'dfx_demo'")
if [ "$exists" != "1" ]; then $PSQL -d postgres -c "CREATE DATABASE dfx_demo OWNER dfx_demo_user"; fi
$PSQL -d dfx_demo < db/demo/setup_demo.sql
echo "demo data ready: dfx_demo.public.customers_src (8 rows) and customers_dim (empty)"
