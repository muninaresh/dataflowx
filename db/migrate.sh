#!/usr/bin/env bash
# Applies pending migrations to a database and sets the application role's password.
# Usage:  ./db/migrate.sh [database]        (default: dataflowx; Docker postgres must be running)
# Env:    DFX_APP_PASSWORD  password for the dfx_app role (default is for local development only)
set -euo pipefail
cd "$(dirname "$0")/.."
DB="${1:-dataflowx}"
PW="${DFX_APP_PASSWORD:-dfx_app_dev_password}"
PSQL="docker compose exec -T postgres psql -q -U dataflowx -v ON_ERROR_STOP=1 -d $DB"

has_table=$($PSQL -tA -c "SELECT to_regclass('public.schema_migrations') IS NOT NULL")
for f in db/migrations/*.sql; do
  version=$(basename "$f" .sql)
  applied=f
  if [ "$has_table" = "t" ]; then
    applied=$($PSQL -tA -c "SELECT EXISTS (SELECT 1 FROM schema_migrations WHERE version = '$version')")
  fi
  if [ "$applied" = "t" ]; then
    echo "skip   $version (already applied)"
  else
    echo "apply  $version"
    $PSQL < "$f"
    has_table=t
  fi
done
echo "ALTER ROLE dfx_app PASSWORD :'pw';" | $PSQL -v pw="$PW"
if [ -z "${DFX_APP_PASSWORD:-}" ]; then echo "NOTE: using the development default password for dfx_app. Set DFX_APP_PASSWORD for anything real."; fi
echo "migrations up to date on database '$DB'"
