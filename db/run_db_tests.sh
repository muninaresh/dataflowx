#!/usr/bin/env bash
# Applies migrations to a fresh throwaway database and runs the SQL checks.
# Usage (Docker running):  docker compose up -d postgres && ./db/run_db_tests.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PSQL="docker compose exec -T postgres psql -q -U dataflowx -v ON_ERROR_STOP=1"
docker compose exec -T postgres psql -q -U dataflowx -d postgres -c "DROP DATABASE IF EXISTS dfx_test" -c "CREATE DATABASE dfx_test"
docker compose exec -T postgres psql -q -U dataflowx -d postgres -c "DROP ROLE IF EXISTS dfx_app" 2>/dev/null || true
for f in db/migrations/*.sql; do echo "applying $f"; $PSQL -d dfx_test < "$f"; done
$PSQL -d dfx_test < db/tests/test_foundation.sql
