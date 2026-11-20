# DataFlowX (working name)

IICS-inspired visual ETL platform. Runs on Linux (free). Design document: see `docs/`.

## Status: milestone M0 + first engine slice

| Part | State |
|---|---|
| `engine/` expression language, spec validator, CSV source/filter/expression/CSV target, runner with reject accounting and atomic targets | Built and tested (20 unit tests) |
| `backend/` FastAPI health + dev run endpoint | Written, **not yet run** |
| `docker-compose.yml` PostgreSQL + backend | Written, **not yet run** |
| `db/migrations/001_foundation.sql` organisations, client workspaces, users, roles, projects, folders, audit; tenant isolation by row-level security | Built; 13 SQL checks pass on PostgreSQL 16 |
| Login API, React shell, connections | Next |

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
