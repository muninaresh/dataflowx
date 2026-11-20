# DataFlowX (working name)

IICS-inspired visual ETL platform. Runs on Linux (free). Design document: see `docs/`.

## Status: M1 foundation verified; M2a connections in progress

| Part | State |
|---|---|
| `engine/` expressions, validator, CSV and PostgreSQL source/target, reject accounting, atomic targets | Built; 43 unit tests (PostgreSQL operators tested against a simulated database) |
| `db/migrations` 001 to 003 foundation, sessions, app role | **Verified** on PostgreSQL 16 (13 SQL checks) |
| Auth, workspaces, projects, folders, audit API | **Verified** (31 API checks, including cross-tenant attempts) |
| `db/migrations/004_connections.sql`, connections API (create, list, delete, test, browse, preview) | Written; verify with the steps below |
| PostgreSQL source and target running against a real database | Written; verify with `tests/api_smoke_pg.py` |
| React shell | Next |

## Verify M2a (Docker running)

    docker compose up -d postgres
    ./db/run_db_tests.sh            # expect PASS 1 ... 14e and ALL FOUNDATION CHECKS DONE
    ./db/migrate.sh                 # applies migration 004 to the real database
    ./db/setup_demo.sh              # demo database with a source and a target table
    docker compose up -d --build backend
    python3 tests/api_smoke.py      # M1 checks, still expected to pass
    python3 tests/api_smoke_pg.py   # expect ALL PG CHECKS PASSED

Run `./db/setup_demo.sh` again before repeating `api_smoke_pg.py`; it resets the demo data.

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
