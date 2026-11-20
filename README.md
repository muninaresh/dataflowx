# DataFlowX (working name)

IICS-inspired visual ETL platform. Runs on Linux (free). Design document: see `docs/`.

## Status: milestone M1 (foundation) in progress

| Part | State |
|---|---|
| `engine/` expression language, spec validator, CSV source/filter/expression/CSV target, reject accounting, atomic targets | Built; 20 unit tests |
| `backend/` health and dev run through Docker | Verified on your machine (health OK, sample run OK) |
| `db/migrations` 001 foundation (organisations, client workspaces, users, roles, projects, folders, audit, row-level security), 002 sessions | Built; SQL checks pass on PostgreSQL 16 |
| `db/migrations/003_app_role.sql` non-superuser app role, organisation isolation, `my_memberships()` | Written; run the DB checks to verify |
| `backend/app/security.py` scrypt password hashing, hashed session tokens | Built; 5 unit tests |
| Auth and assets API (register, login, logout, workspaces, projects, folders, audit) | Written; verify with `tests/api_smoke.py` |
| React shell, connections, PostgreSQL connector | Next |

## Verify M1 (Docker running)

    docker compose up -d postgres
    ./db/run_db_tests.sh          # expect PASS 1 ... 13 and ALL FOUNDATION CHECKS DONE
    ./db/migrate.sh               # applies migrations to the real database, sets the app role password
    docker compose up -d --build backend
    python3 tests/api_smoke.py    # expect ALL API CHECKS PASSED

The app connects as the non-superuser role `dfx_app`; the `dataflowx` superuser is used only for
migrations and tests. Self-registration is on only because compose sets DATAFLOWX_ALLOW_REGISTRATION=true
for development. `/api/v1/dev/run` now requires login.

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
