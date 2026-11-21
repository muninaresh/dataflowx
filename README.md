# DataFlowX (working name)

IICS-inspired visual ETL platform. Runs on Linux (free). Design document: see `docs/`.

## Status: M2a verified; M2b (saved mappings) written

| Part | State |
|---|---|
| `engine/` expressions, validator, CSV and PostgreSQL source/target, reject accounting, atomic targets | Built; 44 unit tests |
| Migrations 001 to 004, auth, projects, connections API, PostgreSQL source/target on a real database | **Verified** on your machine (SQL checks, 31 API checks, PG checks) |
| `005_mappings.sql` revisions, immutable published versions, run history | Written; verify with the steps below |
| Mappings API: save revisions, validate, publish, run, history | Written; verify with `tests/api_smoke_mappings.py` |
| Browser UI and canvas designer | Next |

## Verify M2b (Docker running)

    docker compose up -d postgres
    ./db/run_db_tests.sh                    # expect PASS up to 15f and ALL FOUNDATION CHECKS DONE
    ./db/migrate.sh                         # applies migration 005
    docker compose up -d --build backend
    python3 tests/api_smoke_mappings.py     # expect ALL MAPPING CHECKS PASSED
    python3 tests/api_smoke.py              # earlier checks still pass

## Mappings in one paragraph

Every save of a mapping is a new revision; nothing is overwritten. A mapping that validates can be
published under a label ("v1"); a published version never changes. A normal run executes the latest
published version; `draft: true` runs the newest revision instead. Each run is recorded with the
exact revision that executed, its parameters and its full result (row counts per node, rejects).

## Connections and secrets

A connection stores host, port, database and user, plus a secret REFERENCE such as
`env:DFX_SECRET_DEMO_PG`. The password itself is an environment variable of the process that
connects (see `docker-compose.yml`). Only variables starting with `DFX_SECRET_` can be referenced.
Set `DATAFLOWX_ALLOWED_DB_HOSTS=host1,host2` on any shared server to limit where connections may point.
Mappings refer to connections by name: `{"type": "pg_source", "config": {"connection": "demo_pg", "object": "public.customers_src"}}`.
Target strategies: `append`, `truncate_load` (needs `confirm_truncate: true`), `upsert` (needs `keys`).
A database target is loaded in one transaction: any database error fails the run and rolls it back.

## Run the engine (no Docker needed; Python 3.12)

    python3 -m unittest discover -s tests -t .
    python3 -m engine.cli validate samples/customer_load.json
    python3 -m engine.cli run samples/customer_load.json
    python3 -m engine.cli run samples/customer_load.json --param p_status=INACTIVE

Output appears in `samples/out/` (target file and rejected rows).

## Windows 11 setup (Linux via WSL2, free)

1. PowerShell as administrator: `wsl --install -d Ubuntu`, then restart.
2. Open "Ubuntu" from the Start menu and create a Linux user.
3. In Ubuntu: `sudo apt update && sudo apt install -y python3 python3-venv git`
4. Install Docker Desktop for Windows; Settings > Resources > WSL integration > enable Ubuntu.
5. Keep the project inside Linux (`~/dataflowx`), not under /mnt/c (much faster).
6. Unzip here, then `docker compose up --build` and open http://localhost:8000/api/v1/health


## Database checks (needs Docker)

    docker compose up -d postgres
    ./db/run_db_tests.sh

Expect PASS lines 1 to 10b and ALL FOUNDATION CHECKS DONE.
