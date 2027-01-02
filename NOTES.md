# DataFlowX – implementation notes

## Version M52: Migration Studio (PowerCenter), first release

Partial implementation. Parameter values are resolved per workflow and session from the referenced parameter file and fill lookup table names and parameter defaults. A link conditioned on `$task.Status = SUCCEEDED` is treated as a success link. The page adds a zoomable flow diagram and a per-browser assessment history. Not built: target version and mode options, shell script and stored procedure conversion, automated logic comparison, SQL override conversion, branching workflows and command tasks. The page has not been tested in a browser. Later M52 work: Sorter and simple Aggregator conversion, all blockers listed per mapping, and a fix for Source Qualifiers wrongly refused because of their tracing level.
Also: SQL override becomes an extract-file source, skipped fields and side-by-side lookups convert, separate uploads with NA. Handoff: `docs/MIGRATION_STUDIO.md`.

## Version M50: Mapplets

**Status: feature complete for use in mappings; not yet verified against PostgreSQL, so not tagged.**

### What it does
A Mapplet is a reusable group of transformations. Build it in the visual designer, then add it to any mapping from the palette. Each instance has its own input mapping and parameter values and stays on the version it was saved with until you change it.

### Architecture
`engine/mapplet.py` expands each instance into ordinary operators before planning (ids `<instance>__<node>`), so no transformation is re-implemented. A mapping carries the definitions it uses in `spec["mapplets"]`; the server replaces them with the stored versions on create and save.

### Screens
- **Mapplets** (`#/mapplets`): list, search, create, duplicate, used-by, delete.
- **Designer** (`#/mapplet/<id>`): same layout and property forms as the mapping designer; input/output groups, ports, parameters, links, zoom, validation, data preview from typed sample rows.
- **Mapping designer:** palette entries, input mapping per group, parameters, version picker.

### Engine, API and database
- Lineage traces through internal transformations. Runs report figures per instance and per internal node.
- `backend/app/routes_mapplets.py`: create, read, save (new version), delete (refused while used), upgrade, analyze, preview.
- Migration `017_mapplets.sql`: `mapplets`, `mapplet_versions` (immutable). Deleting a project also deletes its Mapplets.

### Files
Added: `engine/mapplet.py`, `engine/mapplet_store.py`, `backend/app/routes_mapplets.py`, `backend/app/mapplet_db.py`, `db/migrations/017_mapplets.sql`, `frontend/js/mapplet_editor.js`, `mapplets_page.js`, `mapplets_designer.js`, `mapplets_logic.js`, `tests/test_mapplet_m50.py`, `tests/ui/m50.test.js`, `tests/browser/m50_ui.py`, `samples/m50_mapplet_customer_test.json`, `samples/source_files/m50_customers.csv`.
Modified: `engine/spec.py`, `runner.py`, `preview.py`, `types.py`, `lineage/resolver.py`, `lineage/analyzers.py`, `backend/app/main.py`, `routes_mappings.py`, `frontend/js/app.js`, `model.js`, `designer.js`, `forms.js`.

### Upgrade
Run `db/migrate.sh`, restart the backend, hard-refresh the browser.

### Test mapping and results
`M50_MAPLET_CUSTOMER_TEST` runs `MP_Customer_Standardization` as two instances: each 10 rows in, 6 out, 4 filtered, 0 rejected. Rows with an invalid email or duplicate ID are kept (flagged `OUT_EMAIL_VALID=N` for the former). Test counts are recorded below.

Python: 2,155 run, 150 skipped, 1 failure (`orders_json.csv`, present before this release) and 1 import error (FastAPI not installed). One lookup cache test is intermittent, also on the original code. UI: 767 passed. Browser test with a stand-in API: passed.

### Known limitations
- Migration and API routes have never run against PostgreSQL or FastAPI.
- No dedicated monitoring view.
- With several output groups, downstream field lists show only the last group's fields. Preview of an instance shows its first output group.
- No nesting; no sources, targets or Transaction Control inside a Mapplet.
- Run inside a Mapplet in tests: Expression, Filter, Joiner, Aggregator, Sorter. Other transformations open in the designer but are not run-tested. Lookup against a real database is untested.

### Future work
Monitoring view, more run tests per transformation, field lists per output group.

## Version M48: File Orchestration Components

**M48 – File Orchestration Components.** **Date:** 29 December 2026. **Base:** M47.

### 1. Release Overview

Three workflow steps under a new **File Management** category: File Watcher, Wait for File and File Exists. They extend the M41 to M47 engine, worker, designer, file connections and permissions. Upgrade: `./db/migrate.sh` (adds `016_file_orchestration`), then `docker compose up -d --build backend`.

**README synchronisation.** The Documentation page reads `README.md` and `NOTES.md` from the server. Two things can leave it behind. (1) The README is edited by hand, and until now `tests/test_docs_sync.py` did not check that a new workflow step is mentioned there; it now also checks every palette component, the "Latest Release" line and the "What's new" link. (2) With Docker, both files are mounted individually and copied into the image; after replacing them, run `docker compose up -d --build backend` so the container does not keep the old copies (not reproduced here: no Docker).

### 2. New Components Implemented

| | File Watcher `file_watcher` | Wait for File `wait_for_file` | File Exists `file_exists` |
|---|---|---|---|
| Lifecycle | background monitoring | suspended activity | immediate check |
| Starts a run | yes | no | no |
| Outputs | `out` | `out`, plus `timeout` when so configured | `true`, `false` |
| Time limit | maximum monitoring hours (0 = none) | 1 second to 7 days, or none | none |

### 3. File Watcher Implementation Details

- **Where it sits:** directly after Start, at most one per workflow (`BAD_TRIGGER`, `MULTIPLE_WATCHERS`). A manual run fails with `NO_TRIGGER_EVENT`.
- **Activation:** Publish, then Start monitoring. The watcher keeps the published version and settings it was started with. One active watcher per workflow.
- **Matching:** name or wildcard, additional include patterns, exclude patterns (default `*.tmp, *.part`), extension filter, case sensitivity; this folder, one level of sub-folders, or all levels.
- **Monitoring:** polling on an interval (1 to 3600 s). In *auto* mode the `watchdog` package brings the next scan forward after a file event (debounced); if events are unavailable it polls.
- **Readiness:** size and modification time unchanged for the stable duration; optional minimum size; the file must open for reading.
- **Events:** every file or once; one run per file or one for all files ready together; files already present are ignored unless chosen.
- **Duplicates:** by name + size + modification time (default), by content hash, or by name only. A unique key in `file_watch_events` enforces it across processes and restarts.
- **Archiving:** optional; after the triggered run succeeds. Never overwrites (a number is added). After a failed run, or if the file changed, it stays where it is.
- **Errors:** an unreadable or missing directory is shown on the panel; retry with backoff (up to 16 × the interval) or stop.
- **Flood control:** at most 50 files are taken per scan; a directory with more than 50,000 entries is reported as an error, not cut.
- **Monitoring stops** when a user stops it, after "once", at the maximum duration, when the workflow is deleted, or when the user who started it loses `run.execute` or membership.
- **Metadata** (output variables): `file_path`, `file_name`, `file_extension`, `file_size`, `last_modified`, `detected_at`, `file_count`, `files`.

### 4. Wait for File Implementation Details

- The run goes to `waiting` with a wake time stored in the database and holds no worker between checks. It survives a restart and can be stopped.
- Readiness: existence, optional stability, minimum size and "can be opened".
- Timeout: fail the step (`FILE_WAIT_TIMEOUT`, catchable), continue (run ends *With warnings*), or take the **Timeout** path. "Maximum wait duration" and "timeout duration" are one setting; turning **Time out** off waits without limit.
- Permission and file system errors are retried a configured number of times (default 3), then fail the step.
- `${variable}` may be used in the directory and file name; the path rules apply to the result.
- Outputs: `file_found`, `file_path`, `file_name`, `file_extension`, `file_size`, `last_modified`, `detected_at`, `wait_seconds`, `wait_status` (`found` or `timeout`).

### 5. File Exists Implementation Details

- One check, no waiting. TRUE when a matching file passes the chosen validations (minimum size, extension, readability); with several matches the newest is reported.
- A missing directory gives FALSE, or fails when **Fail if the directory does not exist** is set. "Check that the file exists" off checks only the directory.
- A permission or file system error fails the step; it is never FALSE.
- A disabled File Exists takes the False path.
- Outputs: `file_found`, `directory_exists`, `file_path`, `file_name`, `file_extension`, `file_size`, `last_modified`, `match_count`.

### 6. Frontend Changes

File Management category with three icons; search, drag and drop, canvas labels (True / False, Found / Timeout); grouped property sections with inline validation; output-to-variable mapping; Description and Enabled; **Duplicate** button for Wait for File and File Exists (a watcher cannot be duplicated: one per workflow); Live monitoring section with Start, Stop, status, last error and recent files; four sample templates.

### 7. Backend Changes

New package `engine/files/` (path rules, matching, scanning, stability, checks, watcher evaluation). `backend/app/watcher_service.py` runs the monitor: a lease per watcher, and event records, queued runs and watcher state written in one transaction. The engine gained the three step types and a `trigger` input. New dependency: `watchdog>=4`.

### 8. API Changes

| Method and path (under `/api/v1`) | Permission |
|---|---|
| `GET /workflows/{id}/file-watcher` | run.view |
| `POST /workflows/{id}/file-watcher/start` | run.execute (and task.execute when the workflow has script tasks) |
| `POST /workflows/{id}/file-watcher/stop` | run.execute |

`GET /workflow-components` now includes the three steps and the `files` category. Workflow validation checks them.

### 9. Database / Persistence Changes

`db/migrations/016_file_orchestration.sql`, additive: column `workflow_runs.trigger_event` (NULL for existing rows); tables `file_watchers` and `file_watch_events` with forced row-level security; functions `due_file_watchers()` and `due_file_archives()`. Workflow definitions use the existing format. `file_watch_events` is not pruned.

### 10. Workflow Execution Changes

`runtime.py`: Wait for File suspends and wakes through the existing `waiting` / wake-time mechanism; an interrupted file check is simply run again after a restart; restart from a failed step keeps the chosen port and the original trigger event. Existing step types behave as before.

### 11. File Connection Integration

The existing **file** connection type is used: its directory, inside the data folder, becomes the base of the step's directory path. No new connection type and no new credentials. Remote file systems (SFTP, S3, cloud storage) are not supported.

### 12. Error Handling Changes

Codes: `PATH_NOT_ALLOWED`, `FILE_ACCESS_DENIED`, `FILE_SYSTEM_ERROR`, `DIRECTORY_NOT_FOUND`, `CONNECTION_NOT_FOUND`, `FILE_WAIT_TIMEOUT`, `NO_TRIGGER_EVENT`, `FILE_CHECK_ERROR`, `VALUE_ERROR`. They work with Catch Error. **Send Notification was not implemented:** DataFlowX has no notification service. Put a step on the Timeout, False or error path.

### 13. Security and Reliability Improvements

- Paths are relative to the data folder; absolute paths, `..`, backslashes, links leading outside, `.git` and secret-like files are refused, before and after variables are filled in.
- Each check uses the starting user's current permissions; the watcher re-checks them on every scan.
- Watcher start, stop and each triggered run are audited. No credentials are read or shown.
- The data folder is shared by all organisations of a server (unchanged platform limitation).

### 14. Test Mappings Created

| Mapping (`samples/`) | Flow | Result |
|---|---|---|
| `M48_TEST_FILE_WATCHER` | Watcher → metadata capture → process records → log | cases 1 to 10 passed |
| `M48_TEST_WAIT_FOR_FILE` | Wait → process records → success, or timeout path | cases 1 to 10 passed |
| `M48_TEST_FILE_EXISTS` | Exists → TRUE: process; FALSE: missing-file step | cases 1 to 10 passed |
| `M48_TEST_COMBINED_FILE_ORCHESTRATION` | Watcher → wait for reference → optional reconciliation → processing → target load → notification | passed with and without the reconciliation file |

`tests/api_smoke_workflows_m48.py` saves each through the workflow API, runs it in isolated folders under `source_files/m48_test/` and removes them. "Notification" steps are Set Variable steps. The Run Session (target load) of the combined mapping is added by the script, because a session belongs to a project; the shipped JSON does not contain it, and the loaded file name is fixed in that session.

### 15. Backend Test Results

`pytest tests` with PostgreSQL 16: 2016 passed, 1 failed, 1 error, 136 skipped. M47 before the change: 1972 passed, 1 failed, 1 error, 136 skipped. The failure (`test_sample_paths`, a stray `samples/orders_json.csv`) and the error (`test_m46_api_db::test_file_scenario`) are present in M47. New: `test_file_components.py` (32), `test_m48_api_db.py` (9), 3 checks in `test_docs_sync.py`.

### 16. Frontend Test Results

`node --test tests/ui/*.test.js`: 764 / 764 (751 before; 13 new in `tests/ui/workflow_m48.test.js`).

### 17. Integration Test Results

`api_smoke_workflows_m48.py` against a running server as a non-root user with PostgreSQL, including real server restarts: 67 passed, 0 failed, 0 not run.

### 18. UI Testing Results

`tests/browser/m48_ui.py`, Chrome at 1912 × 927: 67 / 67. Palette, search, drag and drop, the three panels (no overlap, clipped text, truncated or empty drop-downs, missing or duplicated fields or sideways overflow), scrolling, validation, save, reopen, edit, duplicate, delete, branches, statuses, live monitoring, no console errors other than the missing favicon (also in M47), no server errors. Fixed during testing: the event status in Live monitoring wrapped mid-word. Only Chrome was used; other desktop widths are covered only by the m41 script (1280 and 1920, no sideways scroll).

### 19. Regression Testing Results

| Suite | M47 | M48 |
|---|---|---|
| `api_smoke*.py` other than M48 (24 scripts) | see below | identical counts |
| Browser m41 / m43 / m44 / m47 | 48/48, 15/16, 30/32, 47/48 | identical |

Failing identically on both in this environment: smoke scripts `builder` (no AI provider), `m12`, `m33`, `mysql` (no MySQL), `pg` (demo data not set up), `reshape`; in the browser, the missing favicon (m43, m44, m47) and one stale README check in m44. Changed tests, because the palette grew: `test_workflow_engine.py` (the sixteen control-flow check leaves out the file steps), `ui/workflow_designer.test.js` (category list), `browser/m41_ui.py` (8 categories), `browser/m43_ui.py` (24 icons).

**Not run:** Docker / Compose, Windows / WSL2, network mounts, MySQL, the 136 skipped Python tests, browser scripts m34 to m40 and m46.

### 20. Files Created

`engine/files/` (`__init__.py`, `paths.py`, `match.py`, `scan.py`, `stability.py`, `config.py`, `activity.py`, `watch.py`), `backend/app/watcher_service.py`, `backend/app/routes_file_watchers.py`, `db/migrations/016_file_orchestration.sql`, `frontend/js/file_ui.js`, `samples/m48_test_*.json` (4), `samples/source_files/m48/` (3 CSV files), `tests/test_file_components.py`, `tests/test_m48_api_db.py`, `tests/api_smoke_workflows_m48.py`, `tests/ui/workflow_m48.test.js`, `tests/browser/m48_ui.py`.

### 21. Files Modified

`engine/workflow/` (`catalog.py`, `model.py`, `runtime.py`, `validate.py`), `backend/app/` (`main.py`, `routes_workflows.py`, `workflow_service.py`), `backend/requirements.txt`, `frontend/js/` (`workflow_designer.js`, `workflow_props.js`, `workflow_model.js`, `workflow_icons.js`, `workflow_templates.js`), `frontend/css/workflow.css`, `.gitignore`, `README.md`, `NOTES.md`, `docs/WORKFLOWS.md`, `tests/test_docs_sync.py`, and the four tests named in section 19.

### 22. Known Limitations

- No notification sending, no remote file systems, no time-based scheduling.
- A Run Session cannot receive the detected file path, so a triggered mapping reads a path fixed in the mapping.
- A new published version is picked up only after monitoring is stopped and started.
- After a failed run the same unchanged file is not triggered again; restart the run, or touch or re-deliver the file.
- Stability is a heuristic: a writer that pauses longer than the stable duration looks finished. Prefer writing to a temporary name and renaming.
- File events may not arrive on network or Docker host mounts (unverified); polling still applies.
- `file_watch_events` has no retention policy.

### 23. Future Enhancements

Notification activity; passing file paths into session parameters; SFTP and object-storage connections; per-organisation data folders; event retention; "reprocess" action for a detected file.

## Version M47: Shell / Command Task and Python Task

**Date:** 28 December 2026. **Base:** M46.

### Summary

Two new workflow activities run approved operating-system commands, scripts and Python code in a sandbox. They use the existing engine, worker, queue, permissions, secret references and audit trail. They are disabled until `DFX_TASK_POLICY` names an allowlist file. Operator guide: [docs/SCRIPT_TASKS.md](docs/SCRIPT_TASKS.md).

### Implemented and tested

- **Shell / Command Task:** approved commands (one per line, `shell=False`, operators rejected, values substituted after splitting), approved `.sh` files, inline bash where the policy allows it; arguments, working directory, environment variables and secret references.
- **Python Task:** inline code or approved `.py` files; interpreter / virtual environment choice; arguments; inputs from workflow expressions; `outputs` and `result` mapped to variables; syntax check at validation; required libraries checked.
- **Both:** enable / disable, timeout, retry count and interval, continue on error, success exit codes, stdout / stderr capture with a size cap, output encoding, keep-output setting, lower-only priority, service account.
- **Designer:** palette entries with icons under Activities; drag, move, connect, delete, save and reopen; sample template.
- **Properties panel:** sections General, Command / Python configuration, Execution settings, Input and output, Environment variables, Advanced settings; required markers, inline messages; CodeMirror editor (the bundle added in M46) with a plain textarea fallback. Fixed during the work: Backspace in the code editor would have deleted the selected step.
- **Runtime:** activity types `shell_task` / `python_task`; retries, continue-on-error (run ends *With warnings*), Catch Error failure paths, restart from failed step, `interrupted` handling after a service restart; Terminate kills the process.
- **Backend / API:** `GET /api/v1/task-environments` (names only), `GET /api/v1/task-executions` (`run_id`, `project_id`, `status`), `GET /api/v1/task-executions/{id}`. Workflow validation checks tasks against the policy; run and restart need `task.execute`.
- **Database:** migration `015_script_tasks.sql` adds table `workflow_task_executions` (row-level security) and permissions `task.execute`, `task.output.view` for `org_admin` and `operator`. No existing table or row changes.
- **Security:** allowlist policy per organisation; no shell for commands; clean environment; unprivileged user; Landlock; seccomp (no network); resource limits; process clean-up; secret masking; messages in the run log never quote output; hostile result files are sanitised; audit actions `task.execute`, `task.refused`, `task.finished`, `task.output.view`.
- **Monitor:** task table on the workflow Run tab and in Run history (workspace and project); details window with workflow, task, type, ids, status, times, duration, environment, exit code, retry count, error, stdout, stderr; large output shown in part with "Show all".

### New files

`engine/tasks/` (`policy.py`, `commands.py`, `executor.py`, `sandbox.py`, `pyrunner.py`, `check.py`), `config/task_policy.json`, `config/task_scripts/` (`hello.sh`, `double.py`), `db/migrations/015_script_tasks.sql`, `frontend/js/task_ui.js`, `frontend/js/task_monitor.js`, `samples/m47_shell_python_integration_test.json`, `docs/SCRIPT_TASKS.md`, tests listed below.

### Modified files

`engine/workflow/` (`catalog.py`, `runtime.py`, `validate.py`), `backend/app/` (`workflow_service.py`, `routes_workflows.py`), `backend/Dockerfile` and `docker-compose.yml` (config folder, `DFX_TASK_POLICY`), `frontend/js/` (`workflow_designer.js`, `workflow_props.js`, `workflow_model.js`, `workflow_icons.js`, `workflow_templates.js`, `pages.js`), `frontend/css/workflow.css`, `docs/WORKFLOWS.md`, `README.md`, `NOTES.md`.

Two existing tests were updated because the palette grew: `tests/test_workflow_engine.py` (the sixteen control-flow check also leaves out the two new activities) and `tests/browser/m43_ui.py` (21 icons, was 19).

### New tests

`tests/test_script_tasks.py` (35), `tests/test_m47_api_db.py` (2), `tests/api_smoke_workflows_m47.py` (29 checks), `tests/ui/workflow_m47.test.js` (6), `tests/browser/m47_ui.py` (48 checks).

### Test mapping

`WF_M47_SHELL_PYTHON_INTEGRATION_TEST`: Start (parameters `test_message`, `input_value`) → Shell Task (`echo`, `pwd`, `date -u`) → Python Task (doubles the input, returns JSON) → Result Validation (Decision over status, exit codes, value, message, stdout, stderr) → End, or Throw Error. Executed through the engine, the HTTP API with PostgreSQL, and the browser: **succeeded**, `calculated = 200`, message returned unchanged.

Negative cases 1 to 12 (invalid command, non-zero exit, shell timeout, Python syntax, Python exception, Python timeout, missing input, invalid script path, unauthorised command, unauthorised file access, retry, continue on error) pass in both `test_script_tasks.py` and the API script.

### Test results (actually run)

Environment: Ubuntu 24.04, kernel 6.18 (Landlock ABI 7), Python 3.12, Node 22, PostgreSQL 16, MariaDB (M46 browser test only), Chromium 1912 × 927.

| Suite | M46 | M47 |
|---|---|---|
| Python (`pytest tests`, with PostgreSQL) | 1935 passed, 1 failed, 1 error, 136 skipped | 1972 passed, 1 failed, 1 error, 136 skipped |
| Script task tests, also run as a non-root user | - | 35 passed |
| JavaScript (`node --test`) | 745 passed | 751 passed |
| M47 API script / browser run | - | 29/29, 48/48 |
| Browser m41 / m43 / m44 / m46 | 48/48, 16/16, 31/32, 76/76 | 48/48, 16/16, 31/32, 76/76 |
| `api_smoke_*` scripts | see below | identical to M46 |

**Failures that were already present in M46** (same before and after): `test_sample_paths` (a stray `samples/orders_json.csv`), an error in `test_m46_api_db::test_file_scenario`, one check in browser `m44`, and `api_smoke_builder` (no AI provider), `_m12` (3), `_m33` (2), `_pg` (8, demo secret not set), `_reshape` (1).

### Implemented but not fully tested

- The Docker image and `docker-compose.yml` changes: no Docker was available. Landlock under Docker's seccomp profile and on WSL2 is unverified; run `python -m engine.tasks.check`.
- aarch64 seccomp numbers (only x86_64 was run). Kernels with Landlock ABI below 6.
- The `require_landlock: false` fallback.

### Not run

MySQL smoke and end-to-end scripts, the `.mjs` browser tests, browser tests m37 to m39, the Python tests skipped for lack of their databases.

### Known limitations

- Process isolation inside the backend container, not a separate runner, container or VM.
- Memory limit is per process, not per task; no cgroups. Tasks of one environment share a user id. With Landlock ABI below 6, a task could signal other processes of its user.
- Network access is all or nothing per environment. No package installation or per-task virtual environments.
- No separate approval or authoring permission for inline code. No retention policy for stored output.
- Output is not streamed while the task runs. Masking does not catch transformed secrets.
- Syntax is checked with the server's Python, which may differ from the chosen interpreter.
- A failure path is a Catch Error step, not a second output port.
- The designer has no copy / duplicate for any step (unchanged).
- The editor indents by 2 spaces. While editing, Chromium may log a blocked inline style (the M46 editor alone does the same); text is unaffected.

### Outstanding

Verify on the Docker / WSL2 target; consider a separate runner container with cgroup limits and no route to the database.

## Version M46: Database SQL Editor & File Explorer

Baseline M45. Two new pages, **SQL Editor** (`#/sql`) and **File Explorer** (`#/files`). No existing feature was removed or redesigned.

### Upgrade
Run `./db/migrate.sh` (adds `014_sql_editor_files`), then `docker compose up -d --build backend`.

### New frontend
- `frontend/js/sql_page.js`, `files_page.js`, `workbench.js` (shared editor, tabs, splitters, context menu, dialogs), `workbench_logic.js` (pure logic), `frontend/css/workbench.css`.
- Changed: `app.js` (two routes and navigation entries), `index.html` (stylesheet), `pages.js` (`currentWorkspace` is now exported).

### New backend
- `backend/app/routes_sql.py`, `routes_files.py` (registered in `main.py`).
- `engine/sql_text.py` (statement splitting, destructive check, password masking), `sql_session.py` (sessions, execution, cancel), `sql_catalog.py` (explorer and SQL templates), `workspace_files.py` (file rules).

### API
- `/api/v1/sql/`: `connections/{id}/tree`, `object`, `template`, `completions`; `sessions` (create, get, delete), `sessions/{id}/execute`, `cancel`, `results/{n}`, `results/{n}/export`; `history`; `scripts` (list, save, delete).
- `/api/v1/files/`: `roots`, `list`, `search`, `content` (get, put), `folder`, `copy`, `move`, `delete`, `upload`, `download`.

### Connection integration
The existing connection records, encryption, host allow-list and `POST /connections/{id}/test` are reused. No second connection model and no new database driver. Passwords are never sent to the browser. Connections are still created on the Connections page.

### Database schema and permissions
Migration 014 adds `sql_scripts` and `sql_history` (row-level security) and the permissions `sql.execute`, `files.read`, `files.write` for `org_admin` and `designer`. Viewers and operators get none. **Designers can therefore run any SQL the connection's database user may run**, including DDL. To restrict this, delete the `designer` / `sql.execute` row in `role_permissions`.

### SQL execution (PostgreSQL and MySQL)
- One server-side session per query tab, in autocommit mode: nothing is wrapped in a transaction unless you write `BEGIN`. An open transaction is shown with Commit and Rollback.
- Scripts run statement by statement and stop at the first error. MySQL `DELIMITER`, PostgreSQL dollar quotes and `BEGIN ATOMIC` are understood.
- DROP, TRUNCATE, ALTER ... DROP, DELETE/UPDATE without WHERE, REVOKE and REPLACE need confirmation that names the connection. The check reads the SQL text: it cannot see what a function or procedure does.
- Limits: 1,000 rows kept by default (up to 50,000), 25 MB of result text, 500 statements, 300 s per run, 8 sessions per user, 30 minutes idle.
- Cancel uses the PostgreSQL cancel request or MySQL `KILL QUERY`.
- History (latest 500 per user) and saved scripts are private to each user; passwords written in SQL are masked.

### Editor, explorer and results
- CodeMirror 6: highlighting, line numbers, folding, bracket matching, autocomplete (keywords, tables, columns), comment toggle, find and replace, SQL formatting. Shortcuts: Ctrl+Enter, Ctrl+Shift+Enter, Ctrl+S, Ctrl+F, Ctrl+H, Ctrl+Space, Ctrl+/.
- Explorer: databases, schemas (PostgreSQL), tables, views, materialized views, functions, procedures, sequences, indexes, types, triggers, events (as each database has them); context menus and object properties.
- Grid: types, row numbers, sort, column resize, 200-row pages, cell-range and row copy, CSV and JSON export (CSV formula text is neutralised).

### File Explorer and File Editor
- Folder tree, breadcrumbs, search by name, type filter, sorting; create, rename, copy, move, delete, upload, download, copy path.
- Editor tabs, Save / Save As (a change made on the server since opening is not overwritten), CSV and Markdown preview, JSON format and validation, XML validation. Line endings are kept.
- Editing up to 2 MB; larger files show a read-only first 256 KB; uploads up to 25 MB.

### File security
- Only the configured roots (`DFX_WORKSPACE_ROOTS`, default the data folder). `..`, absolute paths and links leaving a root are refused. No shell commands.
- `.git` is invisible; `.env`, key and credential files cannot be opened or changed; `.venv`, `venv`, `node_modules`, `__pycache__` are read-only.
- **The files are on the server's disk, not per organisation.** Every organisation's admins and designers can change them unless `DFX_WORKSPACE_ORG_IDS` is set. Set it (and turn off self-registration) on any shared server.
- With Docker the data folder is `./samples`, so deleting there deletes the files on your machine.

### Configuration
`DFX_WORKSPACE_ROOTS`, `DFX_WORKSPACE_ORG_IDS`, `DFX_SQL_READONLY_CONNECTIONS` (comma-separated connection names that allow only queries, SHOW, EXPLAIN, DESCRIBE). Added to `docker-compose.yml`.

### New dependency
CodeMirror 6 (MIT), bundled into `frontend/js/vendor/codemirror.js` (about 0.7 MB, licence and versions beside it), loaded only by the two new pages. Monaco was not used: the app has no build step and a strict Content-Security-Policy. The editor is mounted in a shadow root so the policy stays unchanged. No new Python package.

### Test mapping
`M46_SQL_Editor_FileExplorer_Validation`: `samples/m46_sql_editor_file_explorer_validation.json` with files in `samples/m46_validation/`. Run: 4 rows in, 4 written. The database scenario is `tests/test_m46_api_db.py`.

### Tests executed
| Run | Result |
|---|---|
| `test_m46_units.py`, `test_m46_api_db.py` (PostgreSQL 16, MySQL 8.0.46) | all passed |
| Python suite, database tests of M46 on, M34/M38 databases off | 1941 passed, 131 skipped, 1 failed (also fails on M45) |
| Python suite with M34/M38 databases, M45 and M46 compared | M46 fails the same 5 tests that always fail on M45: 1 stray sample file, 4 MySQL tests in `test_txn_m34.py`. No new failure |
| JavaScript suite (`tests/ui`) | 745 passed. `render.test.js` test 80 is intermittent, on M45 too |
| Browser (`tests/browser/m46_ui.py`, Chromium): SQL Editor on both databases, File Explorer, 1912x927, 1600x900, 1366x768, 800x700, older pages open | 76 of 76 passed, no policy violations |

### Partially implemented
- **Edit Data** produces an UPDATE script; there is no editable grid.
- Create/drop database or schema is a prepared script you run, not a form.
- Results are held in server memory and paged from there (not a database cursor); sort and export cover the fetched rows only.
- Autocomplete covers one schema (`public` in PostgreSQL, the current database in MySQL).
- Code formatting is for SQL and JSON only; YAML is not validated.
- Connection status is shown for the current tab, not in the connection list.

### Not implemented / not tested
Excel export, editable grid, file content search, folder download. Not tested: the Docker image, MariaDB, MySQL 8.4, SSL modes, browsers other than Chromium, load, the older `tests/api_smoke*.py` and `tests/browser/m34`-`m44` scripts.

### Known limitations
- Sessions live in the backend process: run one process (as the Dockerfile does); a restart ends them.
- Unsaved SQL drafts are kept in the browser's local storage as plain text. Unsaved file edits last only until the page is reloaded (the browser warns).
- Use a least-privilege database user: a PostgreSQL superuser connection can run operating system commands through SQL (`COPY ... PROGRAM`).

## Version M45: AI Agent platform, Builder module

**Added:** AI Agent page (Builder active; Analyser and Fixer disabled). Natural-language requests become real mappings, sessions and workflows with preview and approval.
**Files:** `engine/builder/` (provider, prompt, mapping and workflow compilers), `backend/app/routes_agent.py`, `builder_service.py`, `builder_context.py`, `frontend/js/agent.js`, `agent_logic.js`, `frontend/css/agent.css`; small edits to `main.py`, `app.js`, `index.html`, `docker-compose.yml`.
**API:** `GET /agent/status`, `POST /projects/{id}/agent/chat`, `POST /projects/{id}/agent/build`. No migration, no new dependency.
**Tests:** `tests/test_builder_m45.py`, `tests/ui/m45.test.js`, `tests/api_smoke_builder.py` (with a scripted stand-in provider; no real AI model was tested).
**Limits and setup:** [docs/AI_BUILDER.md](docs/AI_BUILDER.md).

## Version M44: Workflow Canvas Layout, Go To Connections and Session Selector

**Previous version:** M43. **Implemented:** 26 December 2026.

### Release overview
Branching and loop components show their outputs on the right, Go To draws its own connection, Run Session picks a published session by folder, and the application has a Documentation page. No migration, no new component, no change to the engine or to saved workflow formats.

### Branching and loop components
One geometry function (`nodeSize` / `portOffset` in `frontend/js/workflow_model.js`) places the outputs of all six. Each output is on the right edge with its name inside the box; the step is 256 px wide and grows by 28 px per output.
- **Parallel Paths:** "Branch 1" to "Branch N", 2 to 10 as before, set in Properties.
- **Switch Case:** each case shows its value, or "Case N" while empty; "Default" is last. Add and remove work as before.
- **Decision (If-Else):** "True" and "False".
- **For Each Loop:** "Loop" (body) and "Done" (after the loop).
- **While Loop:** "Loop" and "Done"; condition checked before each pass, as before.
- **Until Loop:** "Loop" and "Done"; runs until the condition is true, as before.

Saved port ids (`b1`, `c1`, `default`, `true`, `body`, `done`...) are unchanged. Because these steps are larger, a layout saved earlier is opened with covered steps moved right or down; this is stored only if you save. Tidy uses the new sizes and orders branches from top to bottom.

### Go To / Jump To
Choosing a target draws a blue dashed arrow to it. The arrow is derived from `config.target`, which the engine already follows, so there is one connection per Go To, it moves when the choice changes and it cannot be duplicated. Steps in another loop or handler are listed but disabled; choosing a target runs the server validation at once (parallel branches, backward jump without a Decision or Switch). Deleting the target clears the choice and says so.

### Run Session
**Choose a Published Session** opens the same folder selector as Call Workflow (breadcrumb, subfolders, Cancel / Select Session). A session is "published" when the mapping version it would run exists (its pinned version, else the latest). Only those are listed. The step stores `session_id` (what runs), plus `session_name`, `folder_id`, `folder_path` for display. A deleted or unpublished session is reported on the step.

### Documentation page
New sidebar item showing README.md and NOTES.md, read on every request and not cached. Before M44 the application had no README or documentation view. Separately, the M42 release left README.md at "Current version: M41": its NOTES heading did not use the `## Version M<n>` form that `tests/test_docs_sync.py` checks. M43 corrected that; M44 adds a test that the README has a "What's new" section for the newest version.

### Frontend changes
`workflow_model.js`, `workflow_designer.js`, `workflow_props.js`, `workflow_picker.js` (now serves both selectors), `workflow.css`, `app.js`, `index.html`.

### Backend and API changes
- `GET /projects/{id}/sessions` also returns `published_label` (null = not published).
- Validation adds the warning `UNPUBLISHED_SESSION`. It is a warning so that existing workflows still start.
- New `GET /api/v1/documentation/readme|notes` (signed-in users; fixed file list; `Cache-Control: no-store`).
- `backend/Dockerfile` copies README.md and NOTES.md; `docker-compose.yml` mounts them.

### Database changes
None.

### Files created
`backend/app/routes_docs.py`, `frontend/js/markdown.js`, `frontend/js/docs_page.js`, `frontend/css/docs.css`, `samples/m44_orchestration_test.json`, `tests/api_smoke_workflows_m44.py`, `tests/browser/m44_ui.py`, `tests/ui/workflow_m44.test.js`, `tests/test_workflow_m44.py`.

### Files modified
`frontend/js/workflow_model.js`, `workflow_designer.js`, `workflow_props.js`, `workflow_picker.js`, `app.js`, `frontend/css/workflow.css`, `frontend/index.html`, `backend/app/main.py`, `routes_sessions.py`, `routes_workflows.py`, `backend/Dockerfile`, `docker-compose.yml`, `tests/test_docs_sync.py`, `README.md`, `NOTES.md`, `docs/WORKFLOWS.md`.

### New test cases
Test workflow **M44_Workflow_Orchestration_Enhancements_Test** (`samples/m44_orchestration_test.json`): Parallel Paths (3), Switch (3 cases and Default), Decision, For Each, While, Until, Go To and Run Session. The live script creates it in a new project with a session two folders deep. To use it by hand, create it in a test project and choose a session in the Run Session step.

### Regression testing results
PostgreSQL 16, Chromium at 1912 x 927.
- UI (`node --test tests/ui/*.test.js`): 732 / 732 (727 before, 5 new).
- Python (`pytest tests`): 1,908 passed, 131 skipped, 1 failed (in a run without the intermittent failure below). The failure, `test_no_sample_file_is_left_outside_the_two_folders`, is the same on M42 and M43. `test_lookup_m30.py` `Persistent` tests also fail intermittently, as before.
- Live workflow checks: M44 20/20, M43 27/27, M42 22/22, M41 56/56.
- Browser: M44 32/32, M43 16/16, M41 48/48.
- Other API smoke scripts passed except `m12`, `m33`, `mysql`, `pg` and `reshape`, which fail with the same checks on unchanged M43 in this environment (`mysql` and `pg` report that their demo database secrets are not set).
- Issues found and fixed while testing: the arrow definition displaced the canvas view group (caught by an M41 UI test); two interface texts still said outputs are underneath.
- Not run: the 131 skipped tests, MySQL / MariaDB, Docker Compose, and the older browser scripts before M41.

### Known limitations
- Connection lines are curves without obstacle routing: a long or backward line can pass over other steps.
- A step outside the six (Go To, Catch and single-output steps) keeps its size.
- Release notes are long; the Documentation page renders the Markdown these two files use, not all of Markdown.
- Links from the documents to source files are shown as text.

## Version M43: Workflow Orchestration Enhancements

**Previous version:** M42. **Implemented:** 26 December 2026. No migration, no new API endpoint, no new status value, no new workflow component.

### What was wrong
- **Call Workflow:** the list of published workflows was read once, when the designer opened. A child published afterwards was missing until a reload, a failed read showed as an empty list, and there were no folders. Execution itself worked (M42 live checks passed on the unchanged code).
- **Run history:** listed mapping runs only; workflow runs were visible only inside the designer.
- **Icons:** generic glyphs at 16 px in the palette; Call Workflow and Decision used the same one.

### Implemented and tested
| Change | Files |
|---|---|
| Cancel run renamed **Stop**; same request (`POST /workflow-runs/{id}/cancel`). Disabled "Stopping…" while it takes effect; a refused Stop reloads the run | `frontend/js/workflow_designer.js` |
| "Stopping" / "Stopped" / "Pending" shown from the stored `status` + `cancel_requested`; "Cancelled" is kept for runs ended by a Terminate / Abort step | `frontend/js/run_status.js` (new), `components.js` |
| Stop arriving while a child is being started ends the run cancelled, not failed; log and reason say "stopped" | `engine/workflow/runtime.py`, `backend/app/workflow_service.py` |
| A child that was stopped by itself fails the parent with "child workflow was stopped" (code `CHILD_FAILED` unchanged) | `backend/app/workflow_service.py` |
| One icon registry, a distinct glyph for each of the 19 components: 30 px palette, 32 px canvas, 26 px properties header, 20 px version view. Node size is unchanged. The catalogue's `icon` field is kept but the screens no longer draw it | `frontend/js/workflow_icons.js` (new), `workflow_designer.js`, `workflow_props.js`, `frontend/css/workflow.css` |
| **Workflow runs** card on both Run history pages: status, filter, times, duration, revision, version, execution ID, failure reason, link to the run. Reloads every 2 s only while a listed run is open | `frontend/js/pages.js` |
| Address `#/workflow/{id}/run/{runId}` opens a run | `frontend/js/app.js`, `workflow_designer.js` |
| Published workflow selector: project folders (nested), breadcrumb, description, version choice, loaded each time it opens, with error and retry | `frontend/js/workflow_picker.js` (new), `workflow_props.js`, `workflow_designer.js` |
| The step stores `workflow_id` (what runs) plus `workflow_name`, `folder_id`, `folder_path` (for display, as at selection) and `version`. Older definitions with only `workflow_id` work unchanged; a deleted child is reported on the step | `workflow_props.js`, `workflow_model.js` |
| Validation refuses a pinned version that was never published | `backend/app/routes_workflows.py` |
| `GET /workflow-runs` also returns `reason`, `workflow_deleted`; the workflow list returns `last_cancel_requested`; child entries return `cancel_requested` | `backend/app/routes_workflows.py` |

Child-parent linking, output mapping, circular-call and depth checks are the M42 implementation, unchanged.

### Tests and test workflow
- Test workflow: `samples/m43_orchestration_test.json` with child `samples/m43_child_test.json` (Start, Assignment, Decision, Call Workflow or a local branch). Create both, publish the child, then choose it in the Call Workflow step. The live test replaces the local branch with a Run Session of a real mapping.
- Added: `tests/test_workflow_m43.py`, `tests/api_smoke_workflows_m43.py`, `tests/browser/m43_ui.py`; six tests in `tests/ui/workflow_m42.test.js`.
- Changed: the M42 UI test "Call Workflow offers published workflows..." now opens the selector instead of reading a drop-down.

Results (PostgreSQL 16, Chromium at 1912 x 927): UI 727/727; Python 1,902 passed, 131 skipped, 1 failed (`test_no_sample_file_is_left_outside_the_two_folders`, which fails the same way on unchanged M42); tests in `test_lookup_m30.py` `Persistent` also fail intermittently (7 of 40 runs of that file on unchanged M42; Lookup code is not changed by M43); live M43 27/27, M42 22/22, M41 56/56; sessions, mappings, delete, project delete and base API smoke checks passed (project delete skips 3); browser M43 16/16, M41 48/48.

### Not verified
- The 131 skipped Python tests, MySQL / MariaDB, and the other browser scripts in `tests/browser/` were not run.
- Docker Compose was not used; the backend ran directly against a local PostgreSQL.

### Limitations
- Stop cannot interrupt a mapping that has started; the run shows "Stopping" until it ends.
- Run history shows the latest 50 workflow runs.
- Call Workflow is limited to published workflows of the same project.
- Seen, not changed: the Content-Security-Policy refuses inline `style` attributes, which `node_icons.js` (mapping designer) uses for its tint.

### Upgrade
    docker compose up -d --build backend

## M42 – Workflow orchestration enhancements

### Added
- **Publishing:** Publish in the designer creates version N, a read-only pointer to an immutable revision. Run can use the latest draft (as before), the latest published version or a given version. A run keeps the version it started with.
- **Restart:** "from start" runs everything again; "from failed step" keeps completed steps. Both create a new run linked to the original, on the same revision. Repeating work (a loop with completed iterations, an interrupted mapping, a child workflow) needs confirmation.
- **Recovery:** runs whose worker stopped are picked up automatically and counted. A mapping that was running is not repeated (`ACTIVITY_INTERRUPTED`); "Recover workflow" runs it again after confirmation.
- **Call Workflow step:** calls a published workflow of the same project, waits or not, with parameter and output mapping. One child per call, even after a crash. Circular calls are refused at validation and publish; depth limit `DFX_WORKFLOW_MAX_DEPTH` (5).
- **Cancel / Terminate:** the run stays open (shown as cancelling / terminating) until running mappings have stopped. Both are passed to children the run waits for. Terminate ends with status `terminated`.

### Database, API, UI
- Migration `013_workflow_m42.sql`: table `workflow_versions`; new nullable / defaulted columns on `workflow_runs`; status `terminated`.
- New: `POST /workflows/{id}/publish`, `GET /workflows/{id}/versions[/{n}]`, `POST /workflow-runs/{id}/restart`, `POST /workflow-runs/{id}/terminate`. Changed: `run` accepts `version`; run detail returns `actions`, `phase`, `failed_steps`, `children`.
- Designer: Publish, version selector and history, run actions, child runs, Call Workflow settings.

### Tests
`tests/test_workflow_m42.py`, `tests/ui/workflow_m42.test.js`, `tests/api_smoke_workflows_m42.py`; samples `samples/m42_orchestration_test.json` and `m42_child_test.json` (their steps stand in for mappings with Set Variable and Wait). One M41 test was changed to exclude the new component from its component list.

Results (PostgreSQL 16): M42 end to end 22/22; M41 end to end 56/56; UI 721/721; Python 1,894 passed, 131 skipped; `test_no_sample_file_is_left_outside_the_two_folders` fails as it does on unchanged M41, and `test_a_damaged_file_is_replaced` fails in some runs, before and after M42. Backend kill and restart mid-run: one child, no repeated step. Not run: Docker, a real browser, MySQL.

### Limitations
- Terminate cannot interrupt a mapping that has started; the run says so and ends after it.
- For Each over records reads delimited files only. Database query results are not supported (future source type).
- Restart cannot check that data written by completed steps still exists, and child runs are restarted only through their parent.
- Restart from failed step keeps variable values as they were when the run failed.
- A crash-recovered or restarted loop repeats as described above. Cancel does not reach children started without waiting.
- No scheduling, pause, or retries on the Call Workflow step.

### Upgrade
    ./db/migrate.sh
    docker compose up -d --build backend

## Version M41: Workflow orchestration components

**Previous version:** M40. **Implemented:** 23 and 24 December 2026.

### Overview
M40 had no workflow engine or Workflow Designer ("Workflows" was a disabled placeholder), so M41 adds both as a new subsystem beside mappings and sessions: a designer, a validator, a background execution engine, storage and an API. A workflow can run published mappings through the existing session execution path. Reference: [docs/WORKFLOWS.md](docs/WORKFLOWS.md).

### The 16 components
| # | Component | Status | Notes |
|---|---|---|---|
| 1 | Start | **Implemented and tested** | Single entry point; parameters and variables initialised |
| 2 | End | **Implemented and tested** | Completion and recorded outputs |
| 3 | Decision / If-Else | **Implemented and tested** | True / False paths from an expression |
| 4 | Switch / Case | **Implemented and tested** | Cases and default, evaluated once, duplicates refused |
| 5 | Parallel Paths | **Implemented and tested** | 2 to 10 concurrent branches; fail fast or wait all |
| 6 | Merge / Join | **Implemented and tested** | All or any; failed and cancelled branches handled |
| 7 | Wait / Delay | **Implemented and tested** | Seconds, minutes, hours; expression; persisted, holds no worker |
| 8 | Jump / Go To | **Implemented and tested** | Forward and backward with a jump limit |
| 9 | For Each | **Implemented and tested** | Arrays, lists, files, file records, tables; sequential or parallel; nested |
| 10 | While | **Implemented and tested** | Checked before each iteration; maximum iterations |
| 11 | Until | **Implemented and tested** | Checked after (default) or before; maximum iterations |
| 12 | Break | **Implemented and tested** | Nearest loop |
| 13 | Continue | **Implemented and tested** | Nearest loop |
| 14 | Terminate / Abort | **Implemented and tested** | succeeded, failed, cancelled, aborted with a reason |
| 15 | Throw Error | **Implemented and tested** | Code and dynamic message |
| 16 | Catch Error | **Implemented and tested** | Scope, code filters, resume / stop path / fail; error details |

Two supporting steps were added beyond the sixteen, both implemented and tested: **Set Variable** and **Run Session**.

### Frontend
- Workflows area in a project (list, folders, create empty or from a sample, delete, status filter).
- Designer (`#/workflow/:id`): palette in categories with search and collapse, drag and drop or click, connectors, branch / loop / handler / error / termination styling, loop and handler boundaries, zoom, pan, fit, tidy, resizable properties panel with sections, Workflow tab (parameters, variables), Validation tab (click goes to the step), Run tab (parameters, cancel, status on the canvas, errors, outputs, log, recent runs).
- New status labels Waiting and Aborted. The "Workflows: not built yet" placeholder is gone.

### Backend
- `backend/app/routes_workflows.py`, `workflow_service.py` (worker with leases; the scheduler starts with the application). Application version 0.7.0.
- Deleting a session that a workflow uses is refused (409). Project and folder deletion now count workflows as dependencies.

### Execution engine (`engine/workflow/`)
Durable state machine: each connection is resolved once per frame (main flow, iteration, handler) as taken, skipped or failed, so joins are deterministic. Run Session steps run on a thread pool; Waits and retry delays suspend the run. Long loops hand control back every 500 steps so that cancel, heartbeat and saving happen. Limits and recovery rules are in docs/WORKFLOWS.md.

### Database
Migration `db/migrations/012_workflows.sql` (apply with `./db/migrate.sh`): tables `workflows`, `workflow_revisions` (immutable), `workflow_runs`, `workflow_run_events`, row-level security on all four, and the function `due_workflow_runs()`. No existing table or row is changed.

### API (new, under `/api/v1`)
`GET /workflow-components`; `GET`/`POST /projects/{id}/workflows`; `GET`/`PUT`/`DELETE /workflows/{id}`; `POST /workflows/{id}/validate` and `/run`; `GET /workflow-runs`, `GET /workflow-runs/{id}`, `POST /workflow-runs/{id}/cancel`. Changed existing answers: project / folder dependencies also carry a `workflows` entry; `DELETE /sessions/{id}` can answer 409.

### Validation
Missing or repeated Start, missing End (a Terminate also ends a workflow), bad or unconnected connections, unreachable steps, cycles, conditions and expressions, unknown names, switch cases, parallel without Merge, merge inputs, loop settings, Break / Continue outside a loop, connections across a loop boundary, jump targets, catch scope, missing session or connection; warnings for unhandled errors and shared variables.

### Test workflows
`samples/m41_orchestration_integration_test.json` (**DataFlowX Orchestration Integration Test**), `m41_orchestration_abort_test.json`, `m41_orchestration_failure_test.json`; data `samples/source_files/customer_batches/`. All three were run and give the documented results. Expected sequence and results: [docs/WORKFLOWS.md](docs/WORKFLOWS.md#test-workflows).

### Tests executed
- **Backend:** `tests/test_workflow_engine.py`, 62 passed (all components, invalid settings, combinations, cancellation, persistence, recovery, review regressions, samples). `tests/api_smoke_workflows.py` against PostgreSQL 16: 56 / 56. Server killed during a Wait, and during parallel loop iterations with nested Waits: both runs resumed and succeeded.
- **Frontend:** `tests/ui/workflow_designer.test.js`, 20 passed. `tests/browser/m41_ui.py` in headless Chromium (1280x720, 1440x900, 1920x1080): 48 / 48.
- **Upgrade:** mapping, session and run history created with M40, migration 012 applied, read back unchanged on M41; the M40 session ran again, also from a workflow.

### Regression
| Suite | M40 baseline | M41 |
|---|---|---|
| Python `pytest tests` | 1947 passed, 1 failed, 7 skipped | 2009 passed, 1 failed (same test), 7 skipped |
| JavaScript `node --test` | 696 tests, 1 failed once (flaky) | 716 passed |

API scripts, run on both versions with identical results: `api_smoke`, `designer`, `transforms`, `sessions`, `explore`, `mappings`, `delete` (on M41), `dedup_exists`, `flatten`, `preview`, `project_delete`, `validation`, `m33` all pass.

**Failures that exist in M40 as well (not changed by M41):**
- `tests/test_sample_paths.py::test_no_sample_file_is_left_outside_the_two_folders`: `samples/orders_json.csv` lies outside the two sample folders.
- JavaScript "M10 Validate: a failing expression..." failed once in a full M40 run and passed 3 of 3 runs alone.
- `api_smoke_pg` 22 / 7 and `api_smoke_mysql` 25 / 7: the scripts create connections `db_demo_pg` / `db_demo_mysql` while their mappings still name `demo_pg` / `demo_mysql`, and one check rejects the response field `has_password`.
- `api_smoke_m12` (3 failed) and `api_smoke_reshape` (1 failed): the checks expect older error texts.

Not run: the other manual browser scripts in `tests/browser/`, and the Docker Compose build (no Docker in the build environment; PostgreSQL and MariaDB ran directly).

Two tests in `tests/ui/render.test.js` asserted the placeholder and were updated to assert the real Workflows area.

### Bugs found and fixed (all in new M41 code)
Before review: a failed error handler could be selected again; errors accepted by a Merge were not recorded as handled; step states after cancelled or trimmed frames; a Decision inside a loop was wrongly required to connect both paths; a long run log was cut at 1,000 entries in the designer.
From an independent review: (1) a late Run Session result in a closed iteration crashed the run; (2) Merge "any" with "continue" ran the next steps and then failed; (3) Merge "any" did not cancel steps after a nested Merge; (4) "wait all" was ignored after a nested Merge; (5) cancel was ignored during a long loop; (6) NUL or NaN in input gave HTTP 500, now 422; (7) user data shaped like the saved-state tags was altered; (8) decimal overflow bypassed Catch Error.
No M40 defect was changed.

### Files
**Created:** `backend/app/routes_workflows.py`, `backend/app/workflow_service.py`, `db/migrations/012_workflows.sql`, `docs/WORKFLOWS.md`, `engine/workflow/__init__.py`, `engine/workflow/catalog.py`, `engine/workflow/driver.py`, `engine/workflow/model.py`, `engine/workflow/runtime.py`, `engine/workflow/sources.py`, `engine/workflow/validate.py`, `engine/workflow/values.py`, `frontend/css/workflow.css`, `frontend/js/workflow_designer.js`, `frontend/js/workflow_model.js`, `frontend/js/workflow_props.js`, `frontend/js/workflow_templates.js`, `samples/m41_orchestration_abort_test.json`, `samples/m41_orchestration_failure_test.json`, `samples/m41_orchestration_integration_test.json`, `tests/api_smoke_workflows.py`, `tests/browser/m41_ui.py`, `tests/test_workflow_engine.py`, `tests/ui/workflow_designer.test.js`

**Modified:** `NOTES.md`, `README.md`, `backend/app/main.py`, `backend/app/routes_assets.py`, `backend/app/routes_sessions.py`, `frontend/index.html`, `frontend/js/app.js`, `frontend/js/components.js`, `frontend/js/delete_ui.js`, `frontend/js/pages.js`, `tests/ui/render.test.js`

### Backward compatibility
No existing functionality was removed. Changes to existing files are additions, except: the Workflows placeholder was replaced, and the README sentences saying there is no workflow engine were corrected. M40 had no saved workflows, so none needed converting.

### Known limitations and pending work
No publish / version labels for workflows, no scheduling or triggers, no restart from a failed step, no sub-workflows, no undo or multi-select in the designer. Cancel and Terminate do not interrupt a mapping already running. The records source reads delimited files, not database queries. Parallel branches writing the same target or variable are not coordinated. Full list and limits: [docs/WORKFLOWS.md](docs/WORKFLOWS.md#limitations).

## Version M40: Normalizer UI/UX redesign

**Baseline:** M39. Designer (frontend) change only. **No change to `engine/`, `backend/`, `db/`, the saved configuration or any default.** Existing Normalizer mappings load, save and run as before.

### Panel
- **Header:** transformation title and **Delete** above the Properties / Data Preview / Mapping / Results tabs, on every tab, pinned while scrolling. Delete asks first; the Delete key behaves as before (no question), like for every node.
- **Sections** (collapsible, keyboard operable, a closed section still shows its problem count): General, Input fields, Repeating groups, Output fields, Processing options; last-run statistics below.
- **General:** name (model's uniqueness / naming rule, also shown while typing) and description. The read-only "Transformation type" box and its note about disabling were removed (the header names the type).
- **Input fields:** field count; a kept field that no longer arrives, or that is now repeating, is listed with a remove button.
- **Repeating groups:** Enabled, Group name, Output field, Output datatype, Group identifier, column table (On, Input column, Datatype, Occurrence, Move up / down, Remove). Removing a group with columns asks first. Hint and **Number by row order** when row order and occurrence order differ.
- **Output fields:** #, name, datatype, kind, group, source column(s), derived from the configuration; occurrence / group / source field names. The generic "Fields leaving this node" list is no longer repeated under this panel.
- **Processing options:** all seven options, same values and defaults, in "Input data handling" and "Record processing".
- **Messages:** each problem is shown in its section (group problems under their group); anything unplaced is at the top.

### Faults fixed (all reproduced on M39 first)
1. Typing in Occurrence / Group / Source column field lost the focus after one character.
2. Group boxes lost the focus when the engine re-check returned (about 0.5 s after typing stopped).
3. "Add input column" after removing one could reuse an occurrence number.
4. A column carried while disabled and then enabled again stayed in `keep`: the engine refused the mapping and no control could fix it.

### Files
Created: `samples/m40_normalizer_test_mapping.json`, `samples/source_files/m40_normalizer_{students,edge,labs}.csv`, `tests/test_normalizer_m40.py`, `tests/ui/m40.test.js`, `tests/browser/m40_ui.mjs`.
Modified: `frontend/js/normalizer_ui.js`, `normalizer_logic.js` (panel helpers), `designer.js` (header), `model.js` (`renameProblem` split out of `renameNode`), `components.js` (one icon), `templates.js` (starter template), `frontend/css/theme.css` (`nrm-` block), `tests/ui/m36.test.js` (type box gone, group removal confirms, problems per section, `@container`), `tests/browser/m36_ui.mjs` (same, and the palette count 26 -> 28 that was already stale), `tests/test_sample_paths.py` (new sample listed), `tests/browser/README.md`, `README.md`, `docs/NORMALIZER_TRANSFORMATION.md`.

### Test mapping `M40_Normalizer_Test_Mapping`
Student scores (main scenario: 3 records -> 9 rows with ATTEMPT 1-3), NULL, empty and spaces-only values, invalid conversion (NULL or reject), ignored missing column, two groups sequential and aligned, disabled group and column, excluded field, reordered and custom occurrence numbers, records without rows. Duplicate assignments are design errors and are tested in `tests/test_normalizer_m40.py`. Note: the CSV source turns spaces-only cells into NULL unless `empty_as_null` is off, so the whitespace scenarios use a source with it off.

### Test results
- JavaScript (`node --test`): 696 passed, 0 failed (M39 baseline: 684 passed).
- Python (`pytest tests`): see the delivery report; `tests/test_sample_paths.py::test_no_sample_file_is_left_outside_the_two_folders` fails on the untouched M39 too (`samples/orders_json.csv`), and `test_lookup_m30` "expired cache" failed once on M39 and passed on later runs.
- Real backend with PostgreSQL 16: `m36_api_check.py` 30 / 30. Headless Chromium: `m36_ui.mjs` 80 / 80, `m40_ui.mjs` 53 / 53 (1912x927, 1366x768, 1024x700, 800x700).
- Not run: the other milestones' manual browser / database scripts.

### Known limitations
- Long option texts are cut off inside the closed dropdown in a narrow panel (the open list shows them in full).
- A Source whose declared column types name a column its file no longer has reports no fields, so the panel shows plain text boxes until the Source is corrected.

## Version M39: UI refinements and project folder deletion

M39 includes UI/UX refinements and project folder deletion with privilege-based access.

## Version M38: Stored Procedure Transformation

**Baseline:** M37. A new transformation, **Stored Procedure** (`stored_procedure`), that calls a database stored procedure or function once for every incoming record, binds the IN / INOUT values as parameters, and adds the OUT / INOUT / RETURN values and (optionally) the rows of a result set to the record. It runs through the one existing execution path (an operator registered like the others), the designer, save / reload, Data Preview, lineage and the real backend. Nothing existing was removed or rewritten; the SQL Transformation (M31, read-only SELECT) is untouched. Full reference: [docs/STORED_PROCEDURE.md](docs/STORED_PROCEDURE.md). (Placement note: `tests/test_docs_sync.py` requires the newest milestone to be the first section of this file, so M38 is inserted above M37; no earlier text was changed.)

### Feature summary
- **Execution:** one call per record on **its own connection** (resolved by name through the existing connection framework: no credentials in the mapping). Values come from an incoming field, a DataFlowX expression or a constant, are converted to the parameter's type, and are **bound as parameters**; identifiers (schema, procedure, parameter names) are checked plain names and quoted; a PostgreSQL cast type is checked by a strict pattern. Never string concatenation of values.
- **Parameters:** IN, OUT, INOUT and RETURN (function return value), nullable, default values (a NULL falls back to the default; an unmapped PostgreSQL parameter with a database default uses `DEFAULT`), ordering as given, manual configuration when metadata is not available, validation of required parameters and datatypes before the database is asked.
- **Result sets:** PostgreSQL: a function that returns a table, `SETOF` a table, a composite row, or `SETOF record` with OUT parameters (columns from the catalog; see the shapes table in docs/STORED_PROCEDURE.md); MySQL / MariaDB: any number of sets, one chosen (`result_set_index`), columns declared or detected with a rolled-back test call. One input record can produce several output records (one per result row); an empty set keeps the record (NULL columns) or drops it; unexpected structure is a clear `result` error.
- **Execution settings:** timeout (1 to 3600 s), error handling (`fail` / `reject`), four transaction modes (`commit_each_call`, `commit_at_end`, `rollback_at_end`, `autocommit`), retries for deadlocks / serialization failures, parameter logging (`off`, `metadata`, `values`; sensitive values always `***`). Advanced: execution mode, binding mode (name binding on PostgreSQL only), metadata check (fail / warn / off) that compares the routine with the saved parameters before the first call, Data Preview behaviour (rolled back, or skipped).
- **Designer:** palette entry (Transformations, alphabetical between SQL Transformation and Surrogate Key, own icon), a seven-card panel (General, Connection configuration, Procedure parameters grid, Result set configuration, Execution settings with last-run facts, Advanced settings, Ports), Browse schemas / Browse procedures / Refresh procedure metadata, overload choice, "Detect result set (test call)" with a warning first, live status of the routine (found / missing / changed), the parameter grid with add / edit / delete / reorder / direction / mapping / default / output field, validation with the engine's wording, ports and datatypes propagated to downstream nodes before a run.
- **Backend / API:** three routes on existing connections: `GET /connections/{id}/procedures`, `GET /connections/{id}/procedure`, `POST /connections/{id}/procedure/probe`; `/analyze` returns read-only `meta` for the node. No migration, no schema change.
- **Core changes (small, additive):** the runner calls an operator's optional `finish_run(success)` once after the targets decided (commit / rollback of the operator's own transaction); the run context carries `mapping_id` / `mapping_name` for log lines; `connectors/mysql.connect` accepts `read_timeout`; the PostgreSQL and MySQL connector modules gain `list_procedures`, `get_procedure`, `probe_procedure`.
- **Lineage:** OUT / INOUT / RETURN values and result columns are *derived* from the input fields mapped to the parameters; other columns pass through.

### Database compatibility (implemented AND tested; nothing else is claimed)
| Database | Status |
|---|---|
| PostgreSQL | implemented, tested on PostgreSQL 16 (procedures with IN / OUT / INOUT via `CALL`, functions with a return value, OUT values and table results, overloads, named binding, `COMMIT` inside a procedure in `autocommit` mode) |
| MySQL / MariaDB | implemented, tested on **MariaDB 10.11** through the MySQL connector (procedures with IN / OUT / INOUT, a result set, several result sets, functions, the test call). **MySQL 8 itself was not available and has not been run.** |
| Oracle, SQL Server | **not supported**: DataFlowX has no connector for them. Not implemented. |

### Files created
`engine/sp_meta.py`, `engine/sp_exec.py`, `engine/ops_storedproc.py`, `frontend/js/sp_logic.js`, `frontend/js/sp_ui.js`, `docs/STORED_PROCEDURE.md`, `samples/sql/m38_stored_procedure_postgres.sql`, `samples/sql/m38_stored_procedure_mysql.sql`, `samples/m38_stored_procedure_test_postgres.json`, `samples/m38_stored_procedure_test_mysql.json`, `samples/source_files/m38_customer_accounts.csv`, `tests/sp_db.py`, `tests/test_storedproc_m38.py`, `tests/test_storedproc_db_m38.py`, `tests/ui/m38.test.js`, `tests/browser/m38_api_check.py`, `tests/browser/m38_ui.py`.

### Files modified (smallest possible, backward compatible)
`engine/spec.py` (registry entry, `mapping_id` / `mapping_name` in the context), `engine/runner.py` (`finish_run` hook, two small blocks), `engine/types.py` (one branch), `engine/connectors/postgres.py` and `mysql.py` (three entry points each; `read_timeout` argument), `engine/lineage/analyzers.py`, `resolver.py`, `explain.py` (one block each), `backend/app/routes_connections.py` (three routes), `frontend/js/model.js`, `types.js`, `forms.js`, `designer.js`, `node_icons.js`, `components.js` (one icon), `templates.js` (two starter templates equal to the sample mappings), `frontend/css/theme.css` (an `sp-` block), `README.md`, `NOTES.md`, `tests/browser/README.md`, `tests/test_docs_sync.py` (one test added).
**Existing tests touched (two expectations extended, nothing weakened or skipped):** `tests/ui/m27.test.js` (alphabetical list contains `stored_procedure`), `tests/ui/render.test.js` (palette count 27 -> 28).

### Function shapes and qualified names (added after a review of PostgreSQL discovery)
A systematic check of PostgreSQL function shapes against the catalog code found three gaps, now fixed: `RETURNS SETOF <table>` and a function returning one composite row were reported as a single `string` column instead of the table's columns; `RETURNS SETOF record` with OUT parameters was treated as one row of OUT values instead of a multi-row result set. Verified as already correct: scalar, `void`, OUT, INOUT, `RETURNS TABLE`, `SETOF` scalar, defaults, overloads (asks for the signature), mixed-case names, procedures vs functions (`prokind`), schema handling. Also added: a schema-qualified name (`dfx_sp.fn_customer_account_result`) in the Procedure Name box is accepted (engine and designer; a conflicting Schema setting is a clear error). Setup objects for the new shapes are in `samples/sql/m38_stored_procedure_postgres.sql`; each shape is tested by description AND by a real run. A routine that is not found now produces a diagnostic message: the database and user that were searched, the other schemas that contain a routine with that name, or similar names in the schema (instead of the bare "not found").

### Test scenario: Customer Account Processing
`sp_process_customer_account(IN customer_id, IN customer_name, IN account_type, IN account_balance, OUT process_status, OUT process_message, OUT account_reference)` (+ a result set CUSTOMER_ID, CUSTOMER_NAME, ACCOUNT_REFERENCE, ACCOUNT_STATUS, PROCESSED_TIMESTAMP) with the rule: invalid id / blank name / unknown type / negative or NULL balance -> `REJECTED` with a message; PREMIUM below 10000 -> `REVIEW` (reference assigned, status PENDING); otherwise `OK` with reference `ACC-<TYPE>-<id padded to 6>`; every call is logged to an audit table. Setup scripts for PostgreSQL and MySQL are in `samples/sql/`.
Mappings (saved through the normal persistence API, also starter templates): **M38_Stored_Procedure_Test_PostgreSQL** (Source -> Expression -> Stored Procedure -> Target, plus the same input into a second Stored Procedure node that calls the result-set function -> Target) and **M38_Stored_Procedure_Test_MySQL** (Source -> Expression -> Stored Procedure with OUT values **and** the result set -> Target). Input `m38_customer_accounts.csv`: 12 customers: valid (SAVINGS, CURRENT, lower-case `savings`, PREMIUM 25000), boundaries (PREMIUM exactly 10000 -> OK, 9999.99 -> REVIEW, balance 0), invalid (blank name, unknown type GOLD, negative balance, id 0), a NULL balance. **Expected and actual results are identical** for all 12 rows on both databases (statuses 6 OK, 1 REVIEW, 5 REJECTED; references; result-set status ACTIVE / PENDING / REJECTED); the tests compare the target files and the audit tables with values written by hand. Rejected-record handling is tested with a procedure that raises an error (`sp_fail_if_negative`): the 5 failing records land in the rejects file with `SP_ERROR_EXECUTION` and the database's message, the 7 others continue, the failed calls were undone alone.

### Tests added and actual results (this build: Ubuntu 24, Python 3.12, Node 22, PostgreSQL 16, MariaDB 10.11.14, headless Chromium 158)
- `tests/test_storedproc_m38.py` (no database): **84 tests, all pass.** SQL construction for both dialects, values never in statement text, identifier / datatype checks (injection attempts), value conversion and redaction, error classification (PostgreSQL SQLSTATEs, MySQL error numbers), 60 validation messages, and the operator against a fake session: parameter errors, reject vs fail, structural errors always stop, deadlock retries and limits, lost-connection reconnect rules, all four transaction modes, failed commit, cleanup / close on every path, no records = no connection, result expansion (keep / drop / several rows / by-name matching / bad structure), logging levels and secrets, preview (rolled back / skipped / autocommit), metadata drift (fail / warn / off), balance accounting.
- `tests/test_storedproc_db_m38.py` (real databases): **112 tests, 111 pass, 1 skipped** (the wrong-password test: this sandbox's PostgreSQL uses trust authentication and accepts any password). Per database: list / describe (procedure, INOUT, function return, no-argument routine, errors), IN / OUT calls for all 12 customers against hand-written expectations, INOUT round trip, function return and NULL, whole mappings with batches, expression and constant inputs, NULL and default values, unconvertible value (rejected), out-of-range value, missing procedure, wrong argument count, procedure error, permission denied (second user), timeout (stops at the timeout, not after the sleep), cannot connect / wrong password (no password in any message), missing procedure and changed signature found before any call, all transaction modes (commit each call, commit at end succeeds / fails, invisible to other connections until the end, rollback at end, a failed call undone alone, fail vs reject), connections released after success / failure (checked on the server), empty input, 4 simultaneous runs, preview (real values, nothing kept; skip), analyze meta, missing input field, downstream Expression. PostgreSQL only: every function shape described and run (RETURNS TABLE, SETOF table, composite row, SETOF record with OUT, SETOF scalar), a schema-qualified name, table function result set, renamed result columns, empty result keep / drop, OUT values of a function, overloads (ask, then choose), named binding, `COMMIT` inside a procedure (refused in a transaction, works in `autocommit`), retry of a serialization failure, session usable after a timeout, probe. MySQL / MariaDB only: OUT values and result set together, several result sets (choose 1, 2, wrong structure, missing set), probe (columns found, rolled back), result sets unknown to the catalog, reconnect after a timeout under `commit_each_call`, stop under `commit_at_end`. Plus the two shipped sample mappings run end to end on both databases (6 tests).
- `tests/ui/m38.test.js`: **28 tests, all pass** (palette and icon, defaults, datatype rules and 12 + 18 type names checked against the engine, cleaning, summary, metadata merge keeps the user's work, output columns and datatypes equal to the engine's for 5 configurations, 30 validation messages checked in the browser code AND the engine, templates equal to the samples, save / load incl. parameter order, panel sections and every control with a stubbed network, grid add / edit / delete / reorder / direction / mapping, result-set section and the detection warning, execution and advanced settings, ports, last-run block, routine status line, CSS scope).
- Real backend + PostgreSQL + MariaDB: `tests/browser/m38_api_check.py` **68 / 68** (connections created, password never returned, browse schemas / procedures, metadata of procedures / functions / INOUT / overloads / missing, probe, sample mappings saved / reloaded identical / validated / analyzed, 12 invalid configurations reported, preview, both runs compared with expectations incl. audit tables, failures: missing procedure, changed signature, unknown connection, rejected records with reasons).
- Real browser: `tests/browser/m38_ui.py` **143 / 143 at 1912 x 927 and at 1366 x 768**, **142 / 143 at 1280 x 720** (the one failure is the existing Router panel scrolling horizontally there; present in the untouched M36 frontend, checked earlier in M37). Includes a flow that types `dfx_sp.fn_customer_account_result`, browses, refreshes and checks the 5 result columns and ports. Covers the toolbox (one entry, name, icon, group, order, 28 entries), saved nodes with summary and ports, every panel section, connection / schema / procedure browsing, refresh metadata (PostgreSQL and MySQL, precision and scale), auto-mapping, the parameter grid (map field / expression / constant / default, validation messages, add, move, delete, direction change, output fields), result-set section and the MySQL test call, execution and advanced settings, save + reload preserving order and settings, a downstream Expression offered the output fields, Data Preview (real values, nothing kept), Validate, Run draft from the UI (targets compared, last-run block), failures shown in Results (timeout, missing procedure, changed signature in the panel, unknown connection), rejected records, layout (no overflow, no overlapping cells, no clipped labels, independent panel scrolling), regression over all 28 palette entries, no console errors.
- Findings fixed during this build: (0) PostgreSQL discovery of `SETOF <table>`, composite and `SETOF record` functions, and schema-qualified names (see above); (1) a default value that failed conversion raised a KeyError instead of a validation message; (2) the operator connected to the database even when no records arrived; (3) PostgreSQL procedures with OUT values reported `returns: none` (now `record`, like MySQL); (4) a long procedure name pushed the parameter count out of the canvas summary; (5) result columns could not be renamed, so a column named like an incoming field could never be used (each result column now has an output field, like parameters); (6) the Advanced toggle kept saying "Show"; (7) grid cells truncated names (wider columns, taller selects). Several test mistakes of mine were corrected (a helper named `run` shadowing `unittest`'s method, wrong failing expression, untyped CSV, a connection-count test that needed a quiet server): the engine was right in those cases.

### Final results (last full run)
- Python, whole project: **1948 tests, 24 skipped (Docker / MySQL-server / network checks, and the trust-auth test), 2 failures that are not from M38**: `tests.test_sample_paths.test_no_sample_file_is_left_outside_the_two_folders` (the stray `samples/orders_json.csv` already in the delivered M36 / M37 ZIP, byte-identical to `samples/source_files/orders_json.csv`; left alone) and one case of `tests/test_lookup_m30.py` (a timing-dependent cache test: a different case of that file failed in different runs of this build, passed in the others, and also failed in 1 of 6 runs on the untouched M36 code). Baseline M37 was 1751 tests; 1948 = 1751 + 197 new (84 + 112 + the docs-sync test). The README inventory test failed until the documentation was updated and now passes.
- JavaScript UI suite: **668 tests, 668 pass** (640 + 28). The existing "M10 Validate" timing-sensitive test (noted in M35 / M36 / M37) can fail in a parallel full run and passes alone.

### Regression
All previously existing Python and JS tests pass except the two environment failures above. The two expectations extended are listed above. In the real browser all 28 palette entries were added and rendered without new console errors; the M37 Sequence Generator tests (94 engine, 19 browser-code) still pass. Existing endpoints (auth, workspaces, projects, connections, mappings, analyze, validate, preview, run) were exercised by the API check. No existing file or behaviour was removed. **Version control:** the delivered ZIP contains no `.git` folder, so no tags exist to preserve or modify; the version is stated as M38 in README.md and this file.

### Known limitations and not implemented
- **Implemented and tested:** everything under "Feature summary", for PostgreSQL and MySQL / MariaDB as stated above.
- **Not implemented:** Oracle and SQL Server (no connector); set-based / batched calls (one call per record); PostgreSQL `refcursor` / `RETURNS record` without declared columns and procedures returning rows (PostgreSQL procedures cannot); quoted or special routine names; copy / paste of nodes (the designer has none for any node).
- **Partially / with caveats:** MySQL 8 itself untested (MariaDB 10.11 was); result columns on MySQL need the test call or manual declaration, and the test call cannot undo DDL / implicit commits inside a procedure; the `commit_at_end` commit happens after the targets committed (a failing commit is reported as a failed run although the targets stay committed); under `commit_each_call` the effects of calls made before a later failure stay; `autocommit` cannot undo anything; Data Preview runs the procedure rolled back (use `skip` for procedures with effects a rollback cannot undo: sequences, files, other systems); parameter diagnostics keep the first 10 lines only; SSL connections and multi-host setups not tested.
- Visual check was by screenshots, not pixel comparison.

### Documentation changes (exact)
- **NOTES.md:** new first section "Version M38: Stored Procedure Transformation" (this section; earlier sections untouched).
- **README.md:** "Current version" line M37 -> M38; new first row **M38** in the "Milestone index" (M37 row and all older rows kept); inventory row `stored_procedure | Stored Procedure | M38` (bold, between `sql_transform` and `surrogate_key`; the `sequence_generator` row lost its bold marking, text unchanged); rows for Sequence Generator and Stored Procedure in the "Transformations" table; new section "M38 Stored Procedure in short" above "M37 Sequence Generator in short" (capabilities, database compatibility, limitations); a Stored Procedure paragraph in "Connections and secrets"; the M38 test commands and environment variables in "Run all tests"; pointer line at the end of the file.
- **docs/STORED_PROCEDURE.md:** new reference. **tests/browser/README.md:** two rows. **tests/test_docs_sync.py:** one test checking that both documents describe M38.

## Version M37: Sequence Generator Transformation

**Baseline:** M36. A new transformation, **Sequence Generator** (`sequence_generator`), that gives every incoming record a unique, sequential whole number (`NEXTVAL`, `CURRVAL`). It runs through the one existing execution path (an operator in `engine/`, registered like the others), the designer, save / reload, Data Preview, lineage and the real backend. Nothing existing was removed or rewritten; the existing Surrogate Key (`surrogate_key`, M13) is untouched and remains a separate, simpler transformation. Full reference: [docs/SEQUENCE_GENERATOR.md](docs/SEQUENCE_GENERATOR.md). (Placement note: `tests/test_docs_sync.py` requires the newest milestone to be the first section of this file, so M37 is inserted above M36 instead of appended at the end; no earlier text was changed.)

### Implementation summary
- **Operator** `engine/ops_sequence.py` (`SequenceGeneratorOp`, kind `sequence_generator`): streaming, one input / one output. Output = incoming columns + `NEXTVAL` + `CURRVAL` (names configurable; an empty CURRVAL name means no CURRVAL column). Incoming records are copied, never modified; NULL values in a record do not matter.
- **Allocation** `engine/sequence_state.py`: `SeqSpec` (configuration, immutable), `Counter` (runtime state, lock-protected), `SequenceStore` (named persistent sequences). Values are handed out in **blocks** (first, count, step) reserved under a lock, then assigned to rows without a lock, so large inputs are fast (300,000 rows in the unit test) and a value is never given out twice. There is no module-level counter: every run builds its own Counter.
- **Settings:** start value (1), increment by (1, negative allowed, 0 refused), optional end value, cycle (off), data type SMALLINT / INTEGER / **BIGINT (default)** / DECIMAL(p,0) (p 1 to 38), sequence name, description, scope, block size, NEXTVAL / CURRVAL names. Floating point is refused on purpose (cannot count exactly).
- **NEXTVAL / CURRVAL:** NEXTVAL advances; CURRVAL is the current value (the value just issued to the same record, Oracle / PostgreSQL meaning, **not** Informatica's NEXTVAL + increment) and never advances anything. Datatype of both: integer, or decimal for DECIMAL. Names, order and datatypes are computed at design time (engine `types.py`, browser `types.js`, lineage resolver), so Expression and Target nodes after it see them before a run.
- **Scope:** `execution` (default): every run and every preview starts at the start value; internal batches of one run continue (one counter per run). `persistent`: a named sequence stored in `<data root>/.dfx_sequences/<name>.json`, reserved in blocks under a thread lock + file lock (`flock`), unused tail handed back when the run ends if nobody reserved after it (no gaps in the serial case); values used by a failed run are never reissued (gaps allowed, repeats never); a stored sequence keeps its definition (changing it is an error that names the differing settings). Data Preview reads the stored position and never writes it. Validation and empty input never touch the state.
- **End value / cycle:** the sequence stops at the end value (or the datatype limit). Cycle off: the next record fails the run with `SEQUENCE_EXHAUSTED` (names the sequence, the limit and the number of values issued); the targets roll back. Cycle on: restarts at the start value, values then repeat by design (run warning + "cycles completed"). Cycle without an end value is refused at validation.
- **Validation (before any run, readable messages, node id in front):** start / increment / end must be whole numbers; increment cannot be 0; end must lie in the direction of the increment (message says which way to change it); start / end / increment inside the datatype range; datatype and precision valid; cycle needs an end value; scope, block size, sequence name, output names valid and not equal to an incoming column; persistent needs a name. The browser repeats the checks that need no engine, with the engine's wording (a test compares them).
- **Parallel / partitions (honest):** the engine runs a mapping as one stream (no partitions, no parallel branches), so inside one run values are unique **and** strictly ordered. The allocator is built and tested for parallel use (threads sharing a Counter; threads and separate processes sharing one persistent sequence): uniqueness always; order only per user, concurrent users receive whole blocks and interleave. See the reference doc.
- **Workflows:** DataFlowX has no workflow engine yet (Workflows is "soon"), so "new workflow execution" is not a separate case. A session run is one execution of one mapping; persistent sequences can be shared between mappings / sessions by name.
- **Statistics:** `details` = sequence_name, scope, data_type, start_value, increment_by, end_value, cycle, values_generated, first_value, last_value, next_value, status (`not_started`, `completed`, `end_value_reached`, `failed_exhausted`), cycles_completed, blocks_reserved / block_size (persistent). Numbers beyond 2^53 are reported as text so a browser cannot round them. Balanced check: rows in = rows out = values generated, nothing rejected or filtered. Logger `dataflowx.sequence`.
- **Lineage:** NEXTVAL / CURRVAL are *generated* (start, increment recorded, explanation sentence), other columns pass through.
- **Designer:** palette entry (Transformations, alphabetical between Row Existence and Sorter, own numbered-list icon, one input, one output), drag and drop, canvas summary text (`from 1,000 · step +10 · to 0 cycle`), panel with four cards: **General** (name, read-only type, sequence name, description), **Sequence configuration** (start, increment, end, data type [+ precision], cycle, scope [+ block size], plain-language meaning line), **Ports** (input ports with datatypes, output ports NEXTVAL / CURRVAL with editable names and the sequence datatype, CURRVAL on / off), **Sequence information** (three clearly separated blocks: *Configured (saved settings)*, *Last run (runtime, not a setting)*, and for persistent scope *Stored sequence*). Before a run the runtime block says there is no run yet and shows no numbers. Problems list below. Typing in a port name does not redraw the table (focus kept; unit tested).
- **Backend / API:** no new endpoints and no schema change. `/analyze` returns the fields, datatypes and the `meta` of the node (stored position of a persistent sequence, read only); `/validate`, `/preview`, `/run` work through the existing code.
- **Database / metadata:** no migration. Persistent state is a small JSON file per sequence in the data root (hidden folder `.dfx_sequences`, skipped by the file connectors).

### Files created
`engine/ops_sequence.py`, `engine/sequence_state.py`, `frontend/js/sequence_logic.js`, `frontend/js/sequence_ui.js`, `docs/SEQUENCE_GENERATOR.md`, `samples/m37_sequence_generator_test.json`, `samples/source_files/m37_sequence_orders.csv`, `samples/source_files/m37_sequence_empty.csv`, `tests/fixtures/m37_sequence_exhaustion_test.json`, `tests/test_sequence_m37.py`, `tests/ui/m37.test.js`, `tests/browser/m37_api_check.py`, `tests/browser/m37_ui.py`.

### Files modified (smallest possible, backward compatible)
`engine/spec.py` (registry: one import, one entry), `engine/types.py` (one branch + doc line), `engine/lineage/analyzers.py` (analyzer, label, properties), `engine/lineage/resolver.py`, `engine/lineage/explain.py` (one block each), `frontend/js/model.js` (palette entry, import, clean, summary, keep an empty CURRVAL name), `frontend/js/types.js` (one case), `frontend/js/forms.js` (import + one case), `frontend/js/designer.js` (the node-id field is offered for this type too, two conditions), `frontend/js/node_icons.js`, `frontend/js/components.js` (one icon), `frontend/js/templates.js` (one starter template, exactly the sample mapping), `frontend/css/theme.css` (a `seq-` block before the M36 block), `README.md`, `NOTES.md`, `tests/browser/README.md`, `tests/test_docs_sync.py` (one test added).
**Existing tests touched (three expectations extended, nothing weakened or skipped):** `tests/ui/m27.test.js` (alphabetical list now contains `sequence_generator`), `tests/ui/render.test.js` (palette count 26 -> 27), `tests/test_sample_paths.py` (the new sample mapping is in the list of samples that must run).

### Test mapping `M37_Sequence_Generator_Test` (`samples/m37_sequence_generator_test.json`, also a starter template `sequence_sample`)
Source -> Sequence Generator -> Target, ten Sequence Generator nodes in one mapping, saved through the normal persistence API. t1 start 1 / increment 1 (also "every record exactly one value"), t2 start 1000, t3 start 10 step 5, t4 start 100 step -10, t5 every record, t6 empty input (header-only file), t8 end value 5 with cycle (1..5,1..5,1,2), t9 SMALLINT 32756..32767 (ends exactly at the limit), t13 NEXTVAL / CURRVAL, t15 Sequence Generator -> Expression (`'ORD-' || ORDER_ID || '-' || LPAD(NEXTVAL, 6, '0')`) -> Target. The failing end-value-without-cycle case (t7, test case 7) cannot share a run with the others (a failed run rolls everything back), so it is its own mapping `M37_Sequence_Exhaustion_Test` in `tests/fixtures/` (kept out of `samples/` because the generic "every sample runs" test requires samples to succeed). Test cases 10, 11, 12, 14 are covered by the tests below (several runs, batch sizes, threads / processes, save and reopen).

### Tests added and actual results (this build, Ubuntu 24, Python 3.12, Node 22, local PostgreSQL 16, headless Chromium 158)
- `tests/test_sequence_m37.py`: **94 tests, all pass.** Allocator (blocks, end value, increment not hitting the end, negative, cycle, peek, datatype limits, give-back, 2^63 exactness); the brief's cases 1 to 9, 11, 13 on the operator with hand-written expected values (start 1000 / step 10, negative crossing zero, empty input, exhaustion in the middle of a batch, last value is not an error, cycle up and down and across batches, SMALLINT / INTEGER / BIGINT / DECIMAL limits, NULL records, 300,000 rows); validation messages; runner (target file contents, statistics, batch sizes 1 to 1000, empty source, run twice, rollback on exhaustion, downstream Expression, plan fields and types, two runs at once); persistent sequences (continue between runs without gaps, small blocks, case-insensitive names, failed run leaves a gap, definition change refused, reset, unreadable state file, cycle, no state created by validation / empty input, designer meta); concurrency (12 threads on one counter: unique **and** gap-free; threads and 4 separate processes on one persistent sequence; 5 simultaneous runs of one persistent sequence); preview (shows the run's values, persistent preview reads and writes nothing, exhaustion shown as an error, big numbers as text); the shipped mapping run end to end and compared with hand-written values.
- `tests/ui/m37.test.js`: **19 tests, all pass** (palette and icon, defaults equal to the engine's, datatype ranges and choice lists equal to the engine's, cleaning, summary, output columns and datatype propagation equal to the engine's for four configurations, 20 messages checked in browser **and** engine, template equals the sample, save / load, panel sections and every control, port editing and CURRVAL on / off, runtime values absent before a run and labelled afterwards, stored-position block, CSS scope).
- Real backend + PostgreSQL: `tests/browser/m37_api_check.py` **42 / 42** (save, reload equal, list, validate, 9 engine messages through `/analyze`, downstream field check, invalid draft saved and refused by validate / run, preview, run, 8 target files compared, empty input, exhaustion fails and rolls back, persistent sequence continues across two runs, stored position visible to the designer, preview does not move it, changed definition refused).
- Real browser: `tests/browser/m37_ui.py` **95 / 95 at 1912 x 927 and at 1366 x 768**, **94 / 95 at 1280 x 720** (the one failure is the existing Router panel scrolling horizontally there, present in the untouched M36 frontend as well; verified by running the same check against it). Covers palette group / order / icon / 27 entries, 10 saved nodes with labels and ports, drag and drop, connect upstream and downstream (Expression offers NEXTVAL / CURRVAL, Target), rename, every control and validation message, datatype switch with precision, scope switch with block size, port rename and CURRVAL toggle, no overflow / clipped labels, save + reload restores every setting and port name, Data Preview, Validate, Run draft from the UI, target files, runtime block after a run (current 1,011 / next 1,012, cycles, empty input), Delete key, regression over **all 27 palette entries** (added, panel renders, no horizontal overflow, no console errors), no console error in the whole session.
- Findings fixed during this build: (1) the canvas summary showed a typed `1000` without separators until saved (now formatted); (2) the first version of the definition-mismatch message said `increment:` instead of the setting's name `increment_by`; (3) a hand-calculation error in one of my own test expectations (run 2 of a persistent sequence ends with next value 1240, not 1360) was corrected in the test, the engine was right; (4) the panel kept a temporary field in the config for the CURRVAL toggle: replaced by a local variable before it could be saved.

### Final results (last full run)
- Python, whole project: **1750 tests, 23 skipped (need Docker / MySQL / network), 1 failure that is not from M37**: `tests.test_sample_paths.test_no_sample_file_is_left_outside_the_two_folders` (the stray `samples/orders_json.csv` already present in the delivered M36 ZIP, as reported in M36; it is byte-identical to `samples/source_files/orders_json.csv` and was left alone because deleting files was not part of this task). Baseline M36 was 1656 tests; 1750 = 1656 + 94 new. In the first runs `tests.test_lookup_m30...test_a_damaged_file_is_replaced` also failed; it fails identically on the untouched M36 code in this environment (checked) and passed in the last full run: it is environment dependent (it ran as root here), not related to M37.
- JavaScript UI suite: **640 tests, 640 pass** (621 + 19). The existing `render.test.js` "M10 Validate: a failing expression ..." is the timing-sensitive test already noted in M35 / M36: it failed in one of the four full parallel runs of this build and passes alone and in the reruns.

### Regression
All previously existing Python and JS tests pass except the two environment failures above. The three expectations extended are listed above. In the real browser all 27 palette entries were added and rendered without new console errors, and the saved M37 mappings survive save / reload. Existing endpoints (auth, workspaces, projects, mappings, analyze, validate, preview, run) were exercised by the API check. No existing file or behavior was removed. **Version control:** the delivered ZIP contains no `.git` folder, so no tags or history exist to preserve or modify; the version is stated as M37 in README.md and this file.

### Known limitations and not implemented
- **Implemented and tested:** everything listed above under "Implementation summary", except the items below.
- **Partially implemented:** *Partitions / parallel execution*: the engine has none; the allocator and the persistent store are implemented and tested for concurrent users (threads, processes, simultaneous runs), but there is no partitioned mapping to run a full end-to-end parallel test against. *Persistent sequences*: a file-based foundation in the data root; it protects concurrent runs on one machine (or a shared file system that supports `flock`), not a multi-host cluster; there is no reset button or sequence browser in the designer (reset = `SequenceStore.reset(name)` or deleting the file); named sequences are not yet a workspace object shared through the UI.
- **Not implemented / planned:** workflow-level reset (no workflow engine yet); copy / paste or duplicate of nodes (the designer has none for any node); designer entry of numbers beyond ±9,007,199,254,740,991 (the engine and API accept the full range); an enable / disable switch (the engine has none); run-level warnings (the cycle notice) are in the API result and logs and shown as "Cycles completed" in the node, but the existing Results tab does not render the run's `warnings` list for any transformation.
- Cycle on means values repeat; uniqueness is then only per cycle.
- CURRVAL equals NEXTVAL within one record by definition; a "previous value" column is not offered.
- Visual check was by screenshots, not pixel comparison.

### Documentation changes (exact)
- **NOTES.md:** new first section "Version M37: Sequence Generator Transformation" (this section; earlier sections untouched).
- **README.md:** "Current version" line M36 -> M37 (Sequence Generator transformation); new first row **M37** in the "Milestone index" table (M36 row and all older rows kept); inventory row `sequence_generator | Sequence Generator | M37` (bold, between `row_existence` and `sorter`; the `normalizer` row lost its bold marking because bold marks the newest milestone, its text is unchanged); new section "M37 Sequence Generator in short" (what is and is not implemented) placed above "M36 Normalizer in short"; pointer line at the end of the file.
- **docs/SEQUENCE_GENERATOR.md:** new reference. **tests/browser/README.md:** two rows. **tests/test_docs_sync.py:** one test checking that both documents describe M37.

## Version M36: Normalizer Transformation

**Baseline:** M35. A new transformation, **Normalizer** (`normalizer`), that turns repeating columns (`SKILL_1, SKILL_2, SKILL_3`) or repeating groups of columns into rows. It runs through the one existing execution path (an operator in `engine/`, registered like the others), the designer, save / reload, validation, Data Preview, lineage and the run results. Reference for users: [docs/NORMALIZER_TRANSFORMATION.md](docs/NORMALIZER_TRANSFORMATION.md). *This entry is placed first, as for every milestone since M27 (newest first).*

### Implementation summary
- **Operator** `engine/ops_normalizer.py` (`NormalizerOp`, kind `normalizer`): streaming, one input / one output, one input record gives at most as many rows as it has repeating columns. Groups with free names, output fields, per-column occurrence numbers (unique, whole, >= 1), `enabled` per group and per column.
- **Several groups, defined and explicit:** `sequential` (default; each group expands on its own, other groups' fields are NULL, rows = sum) or `align` (zipped by row number, rows = longest group). A Cartesian product is not offered. Groups may share an output field in sequential mode when datatypes agree; aligned groups need distinct output fields and cannot use group / source fields.
- **NULL / empty handling:** `null_handling` skip | emit; `empty_handling` skip | keep | null; `blank_handling` as_empty | as_value; `empty_record` drop | keep_one; `missing_columns` error | ignore; `on_error` reject | null. Zero and `false` are values, not empty.
- **Generated fields:** occurrence (integer, `position` or `sequence` numbering), optional group identifier and **source column name** fields (`PHONE_TYPE` = `PHONE_2`).
- **Datatypes:** `auto` = common type of the group's columns (integer < decimal < float, other mixes refused until a type is chosen), or a chosen type with conversion; an unconvertible value rejects the whole input record (`NORMALIZER_ERROR`), or becomes NULL with `on_error: null`.
- **Metadata:** output names, order and datatypes are computed at design time (engine `types.py`, browser `types.js`, lineage resolver), so later transformations and targets see them before a run; an Expression that uses a repeating column after the Normalizer is reported.
- **Lineage:** output values are *derived* from the repeating columns of their group, kept fields pass through, generated fields are marked generated.
- **Statistics:** `details` = values_written, values_skipped, records_without_output (+ values set to NULL after failed conversion); balanced check rows in = processed + rejected, rows out = emitted.
- **Designer:** palette entry (Transformations, alphabetical between Masking and Pivot, own icon), drag and drop, canvas summary text, panel with the sections General, Input fields (Keep tickboxes, datatypes, role), Repeating groups (table per group: on, input column, datatype, occurrence, move up / down, remove; *Add input column*, *Add repeating group*, *Find repeating columns* = discovery of `stem + number` columns without fixed names), Output fields (schema table plus occurrence / group / source field names), Processing options (with a plain-language sentence of what the settings mean), validation list (own checks and the engine's words), last-run statistics. Starter template `normalizer_sample` (= the sample mapping).
- **Preview:** the existing Data Preview runs the same operator on the sample, so preview and run give the same rows (checked for the 9-row test case: 5 input rows, 9 output rows). No separate preview card inside the panel: the Data Preview tab is the preview.

### Files created
`engine/ops_normalizer.py`, `frontend/js/normalizer_logic.js`, `frontend/js/normalizer_ui.js`, `docs/NORMALIZER_TRANSFORMATION.md`, `samples/m36_normalizer_test_mapping.json`, `samples/source_files/m36_normalizer_{skills,customers,employees,scores}.csv`, `tests/test_normalizer_m36.py`, `tests/ui/m36.test.js`, `tests/browser/m36_api_check.py`, `tests/browser/m36_ui.mjs`.

### Files modified (smallest possible, backward compatible)
`engine/spec.py` (registry: one import, one entry), `engine/types.py` (one branch + doc line), `engine/lineage/resolver.py`, `engine/lineage/analyzers.py` (analyzer, label, properties), `engine/lineage/explain.py` (sentence), `frontend/js/model.js` (palette entry, defaults, clean, summary; keeps `""` / `[]` that dropEmpty would remove), `frontend/js/forms.js` (panel case), `frontend/js/types.js` (propagation), `frontend/js/node_icons.js`, `frontend/js/components.js` (`normalize` icon), `frontend/js/designer.js` (editable name field, as for Masking), `frontend/js/templates.js` (template), `frontend/css/theme.css` (`.nrm-*` block placed between the M32 and M35 blocks, because two older tests scan fixed regions of the file), `README.md`, `NOTES.md`, `tests/browser/README.md`.
**Existing tests touched (three expectations extended, nothing weakened or skipped):** `tests/ui/m27.test.js` (alphabetical order list now contains `normalizer`), `tests/ui/render.test.js` (palette count 25 -> 26, as M35 did 24 -> 25), `tests/test_sample_paths.py` (the new sample is in the list of shipped samples).

### Test mapping `M36_Normalizer_Test_Mapping` (`samples/m36_normalizer_test_mapping.json`)
Six scenarios in one mapping. t1 the brief (Source -> Normalizer -> Target, plus Normalizer -> Expression -> Target): the 5 employees give exactly the 9 expected rows, 104 none. t2 phones with `PHONE_TYPE`. t3 SKILL + CERT sequential with `GROUP_NAME`. t4 the same aligned. t5 integer conversion with one rejected record. t6 empty text kept (source keeps empty text) and `keep_one`. **Note on NULL in the sample files:** the CSV Source reads empty cells as NULL (its default), so NULL is an empty cell, not the word `NULL`.

### Tests added and actual results (this build, Ubuntu 24, Python 3.12, Node 22, local PostgreSQL 16, headless Chromium)
- `tests/test_normalizer_m36.py`: **68 tests, all pass.** The brief's example, phones, product example, free names; NULL / empty / blank / zero; occurrence position / sequence / custom / reordered / 200 occurrences; sequential vs aligned vs shared output vs disabled group (no product: employee with 0 skills + 2 certs gives 2 rows); datatypes (convert, reject, null, auto, incompatible); the validation cases (every message of the list in the reference doc); runner balance and statistics, small batches, validation stops the run before any write, fields and types in the plan, downstream Expression and its error, 100,000 records streamed (200,000 rows); preview = run; lineage; all six scenarios of the shipped mapping run for real and every output file compared with rows written by hand; JS designer model -> save -> reload -> engine run.
- `tests/ui/m36.test.js`: **26 tests, all pass** (palette, lists equal to the engine's, defaults, cleaning, summary, output columns / datatype propagation equal to the engine's for all six sample nodes, messages checked against the engine's, discovery, template = sample, save / load, panel interaction, CSS scoping).
- Real backend + PostgreSQL: `m36_api_check.py` **30 / 30**. Real browser: `m36_ui.mjs` **78 / 78 at 1912 x 927 and at 1366 x 768**.
- Browser findings fixed during the run: (1) "Several groups" stayed disabled after adding a second group (stale state; now redrawn, plus a unit test); (2) `occurrence_field: ""` (= none) was dropped on save and would have come back as `OCCURRENCE` (model.js now keeps it; unit test); (3) an unsupported, disabled "Enabled" tickbox was removed from the panel.

### Final results (last full run)
- Python, whole project: **1656 tests, 23 skipped (need Docker / MySQL / network), 1 failure that is not from M36**: `tests.test_sample_paths.test_no_sample_file_is_left_outside_the_two_folders` - the delivered ZIP still contains the stray `samples/orders_json.csv` (byte-identical to `samples/source_files/orders_json.csv`) that the M35 entry below says was removed. It was **not** deleted in M36 (not asked for); deleting it makes the test pass. The database-dependent tests were skipped in the unit run; the database path was exercised by the API check above.
- JavaScript UI suite: **621 tests, 621 pass** (595 existing + 26 new). `render.test.js` "M10 Validate: a failing expression ..." failed intermittently in about 3 of 7 full parallel runs during this build and passes every time when run alone (`node --test render.test.js`): a timing-sensitive test under parallel load (M35 recorded the same), no M36 code is involved in it. The last full run had all 621 passing.

### Regression
All previously existing UI tests pass (see above). In the real browser every palette entry (all 26, including Source, Target, Expression, Lookup, Joiner, Aggregator, Sorter, Rank, Window, SQL Transformation, Web Service, Transaction Control, Masking) was added to the canvas and its panel rendered without horizontal overflow or console errors; no existing sample mapping was changed. **Not re-run in M36:** execution of the existing transformations against MySQL / PostgreSQL targets and real web services (no Docker / network here); they are covered only by the unchanged existing unit tests.

### Known limitations and not implemented
- No enable / disable switch for the node (the engine has none; the panel says so).
- No nested / hierarchical repeating structures (Flatten / Explode does that) and no Cartesian product of groups.
- Repeating columns are fixed at design time; *Find repeating columns* only proposes groups from names.
- There is no separate preview card inside the panel; the existing Data Preview tab is used.
- Aligned groups have no group / source field and always number by row.
- Visual check was by screenshots of the 1912 x 927 and 1366 x 768 runs, not by pixel comparison.

### Documentation (the README problem)
README.md now names M36 as the current version, has the M36 row in the milestone index, `normalizer` in the transformation inventory, an "M36 Normalizer in short" section stating what is and is not implemented, and a pointer line at the end; `tests/test_docs_sync.py` (unchanged) passes. M1 - M35 text was not removed.

## Version M35: Masking Transformation

**Baseline:** M34. A new transformation, **Masking** (`masking`), that protects sensitive columns while data flows through a mapping. It works through the whole product (designer, save / reload, validation, type propagation, planning, execution, preview, lineage, results), not only in the UI. Mappings without a Masking node behave exactly as before.

### What it is, and what it is not
- **Irreversible masking, not encryption.** There is no key that gives the original back. Character replacement, partial and random masking only *obscure* data: a value that keeps a prefix, a suffix or its format still reveals that part. The panel and this file say so; nothing claims cryptographic protection.
- **Non-deterministic mode (default)** draws every random choice from the operating system's CSPRNG (`secrets`): different on every run, not repeatable.
- **Deterministic mode** is *keyed pseudonymization*: `HMAC-SHA-256(key, column | canonical value)` drives every random choice, so the same value and key always give the same result (masked keys still join). It is **not** one-to-one (collisions are possible) and whoever holds the key can recreate and compare values. The key is never stored in a mapping: only a reference `env:DFX_SECRET_NAME` (existing secret mechanism, `engine/secrets.py`); the secret must be at least 16 characters.
- **Random seed: not offered, deliberately.** A seeded generator is predictable. Repeatable results are what deterministic mode is for.

### Techniques (all implemented, each with execution logic and tests; `engine/masking.py`)
| Technique | Behaviour |
|---|---|
| Full | every character replaced by the masking character, as long as the original, or a fixed length |
| Partial | keep N characters at the start / end, mask the rest; a value too short to hide anything is masked completely (never shown) |
| Character replacement | replace letters, digits, letters + digits, only listed characters, or everything except listed characters; case-sensitivity setting for lists |
| Random | text: character set (digits, letters, upper, lower, alphanumeric, custom) and length (same / fixed / range); integer: same number of digits or min..max; decimal / float: same digits and scale or min..max + decimals; date / timestamp: earliest..latest; boolean. Re-drawn (up to 8 times) if it equals the original |
| NULL | the value becomes NULL |
| Constant | the user's value, validated against the output datatype at design time |
| Format-preserving | phone (digits changed, separators kept, optional retained prefix / suffix), email (`user######@domain`, validates the input), date (shifted by 1..N days, in a chosen text format or as a real date / timestamp), numeric identifier (same length, scale and sign; typed numbers stay typed), alphanumeric identifier (letter to letter of the same case, digit to digit); "auto" decides by datatype |
| Conditional | ordered branches (condition + technique), first true branch wins; an "otherwise" technique or, if absent, **keep the original value** (shown as an explicit choice in the panel) |
Any single-technique rule may also carry a **condition**: mask only the rows where it is true. Conditions use the existing expression language and are checked (syntax, unknown fields, undeclared parameters, datatype mismatch) at design time through `/analyze` and `/validate`. A condition that evaluates to NULL counts as **true** (mask; the safe default) or false, setting `unknown_condition`.

### Configuration (`config`)
`rules` (one per column: `column`, `enabled`, `technique`, `output`, `output_type`, `condition`, the technique's settings, or `branches` / `otherwise`), `keep_original`, `mode`, `key_ref`, `null_handling`, `empty_handling`, `unknown_condition`, `on_error`, `case_sensitive`, `description`. Settings that do not belong to the chosen technique are **reported, never silently ignored** (engine) and are dropped from what is saved (UI cleaning). Full reference: module text of `engine/ops_masking.py`.

### Metadata, ports and datatypes
One input port, one output port, like Filter. Column order is preserved. A rule without an output name replaces its column in place; with a new output name the original is **removed** (default) or kept (`keep_original`: the panel warns that originals then travel downstream). Datatypes: full / partial / character replacement give `string` (a digit as masking character may fit a numeric output type); every other technique keeps the column's datatype; an explicit output type wins and is validated. Propagation to downstream nodes is in `engine/types.py` (`out_types`) and `frontend/js/types.js`, lineage in `engine/lineage/` (masked column = *derived*, constant / NULL = *constant*, condition columns listed with the role *condition*).

### Execution
Row by row, streaming, nothing buffered. NULL stays NULL and empty text stays empty by default; `null_handling` / `empty_handling` = `mask` masks them too, but only the techniques that need no input can (constant, random, NULL, fixed-length full), the others leave them as they are. A value that cannot be masked (not an email, not a date in the chosen format, masked text that does not fit the output type) follows `on_error`: **reject the row** (default; goes to the normal rejects mechanism, code `MASK_ERROR`) or write NULL. The original value is never passed on in either case.

### Security (what was done and checked)
- Error messages, statistics (`details`: counts and the mode only), run results, rejects files and the rejects sample never contain an input value. A rejected row is stored with **every masked column replaced by `***`**. Condition evaluation errors are replaced by a fixed message (the evaluator's text can contain the value). Unexpected exceptions are reported by class name only.
- The Data Preview of a Masking node shows the **input side** with masked columns as `***` (`engine/preview.py`). Previews of upstream nodes (for example the Source) show their own data as before: they are the data, not the masking.
- Mapping configuration holds rules, never data; a test compares the sample mapping with the sample input.
- Known gap: rows rejected by *another* node before masking (for example a Filter or Data Validation) keep their original values in the rejects file, as before M35.

### UI (`frontend/js/masking_ui.js`, `masking_logic.js`; styles `.msk-*` in `theme.css`)
Palette entry **Masking** (alphabetical, own icon; click or drag onto the canvas). Panel cards in the order of the brief: **General** (name, read-only type, description, security note), **Input columns** (name, datatype, tick to mask, status), **Masking rules** (editable table: on, column, datatype, technique, output column, output type; under each row only the fields of the chosen technique, the optional condition, branches for conditional rules), **Output columns** (final names, datatypes, source, status, "keep originals" with a warning), **Advanced settings** (mode, key reference, NULL / empty / unknown condition / error handling, case sensitivity). The list of problems combines instant checks (same wording as the engine) with the engine's own messages. Existing panels, canvas and action bar are unchanged (one icon, one palette entry, one `case` in `forms.js`, the node id box also on this panel).

### Test mapping
**`M35_MASKING_TRANSFORMATION_TEST`**: `samples/m35_masking_transformation_test.json` (inputs `samples/source_files/m35_masking_customers.csv`, `m35_masking_invalid.csv`; outputs `target_files/m35_t1..t5_*.csv`, `m35_rejects.csv`; also the starter template "Sample: M35_MASKING_TRANSFORMATION_TEST"). Five scenarios from one source: **t1** all techniques on the nine columns of the brief, then an Expression proving the masked columns arrive; **t2** new output columns, originals removed; **t3** NULL and empty values masked (an upstream Expression makes an empty string); **t4** rule-level conditions; **t5** invalid email and impossible date: rejected without values. How to run: engine only `python3 -m engine.cli run samples/m35_masking_transformation_test.json --data-root samples`; in the product: start the stack, open the project, create a mapping from the template (or open the saved one), **Run draft**; expected status *Succeeded with warnings* (2 intended rejects in t5).

### Tests added and results (run in this build)
- `tests/test_masking_m35.py`: **39 tests**, all pass (algorithms per technique, operator, validation messages, deterministic mode, secrets, rejects, preview, lineage, CLI, and the five sample scenarios against real output files).
- `tests/ui/m35.test.js`: **25 tests**, all pass (logic, cleaning, summary, output columns, datatypes, panel rendering and interaction with the DOM stand-in, CSS scoping, technique lists compared with the engine's).
- `tests/test_docs_sync.py`: 7 tests, see Documentation below.
- Changed expectations of existing tests: palette now has 25 entries (was 24) in `render.test.js`; `m27.test.js` order list includes `masking`; `test_sample_paths.py` includes the new sample.
- **Full suites:** see "Final results" below.
- **Real stack** (local PostgreSQL 16, backend, headless Chromium through `puppeteer-core`): `tests/browser/m35_api_check.py` **32/32** (save, reload identical, explorer list, validate, 11 engine validation scenarios, invalid draft refused by validate and run, run, outputs, no original value in the run result); `tests/browser/m35_ui.mjs` exercises the real designer (palette, drag and drop, connect, rename, delete, every technique's dynamic fields, validation messages, deterministic key rules, layout / overflow / clipping checks, save + reload persistence, Data Preview, Run draft, regression add of every palette entry, console errors). Results in "Final results". Screenshots were taken; they are not part of the source tree.

### Final results (last run of this build, on Ubuntu 24 / Python 3.12 / Node 22, local PostgreSQL 16)
| Suite | Result |
|---|---|
| Python `unittest discover` (all tests) | **1588 run, OK, 23 skipped** (skips need Docker / MySQL / external services and were not run) |
| `tests/test_masking_m35.py` | 39 / 39 |
| `tests/test_docs_sync.py` | 7 / 7 |
| UI `node --test tests/ui/*.test.js` (all) | **595 / 595** (570 before M35 + 25 new) |
| `tests/browser/m35_api_check.py` (real backend + PostgreSQL) | **32 / 32** |
| `tests/browser/m35_ui.mjs` (real headless Chromium against the running stack) | **105 / 105** |
Notes: the baseline M34 tree had 1 failing Python test (`test_sample_paths`: the stray files described under Files, now removed) and `test_lookup_m30` (`test_rebuild_cache_builds_it_again_every_time`) fails intermittently on this machine both with and without M35 (it passed on re-runs; not investigated). Two UI tests (`M10 Validate`, one palette timing test) failed once during development and passed on every later run. Browser-script mistakes found and fixed while testing were mistakes in the script (a wrong remove button, an expectation about the Expression panel, a check that ignored that t2 does not mask the account number); the one product bug found was the confusing engine message for a Masking node with no rules yet ("config.rules must be a list"), now "at least one enabled masking rule".

### Regression
Existing Python and UI suites pass (numbers below). The brief names Source, Target, Expression, Filter, Router, Lookup, Joiner, Aggregator, Rank, Sorter, SQL, Web Service and Transaction Control: their unit / integration tests are in those suites and ran. Tests that need Docker, MySQL, a Web Service mock or the Transaction Control database were **not** run against live external services here (`skipped` in the Python run); the browser regression only adds every palette entry and checks that its panel renders without console errors.

### Files
Created: `engine/masking.py`, `engine/ops_masking.py`, `frontend/js/masking_logic.js`, `frontend/js/masking_ui.js`, `samples/m35_masking_transformation_test.json`, `samples/source_files/m35_masking_customers.csv`, `samples/source_files/m35_masking_invalid.csv`, `tests/test_masking_m35.py`, `tests/test_docs_sync.py`, `tests/ui/m35.test.js`, `tests/browser/m35_api_check.py`, `tests/browser/m35_ui.mjs`.
Modified (small, backward-compatible): `engine/spec.py` (registry), `engine/types.py` (propagation), `engine/preview.py` (hide masked input values), `engine/lineage/{analyzers,resolver,explain}.py`, `frontend/js/{model,forms,types,node_icons,components,designer,templates}.js`, `frontend/css/theme.css` (section placed before the M33 block that a test scans), `README.md`, `NOTES.md`, `tests/ui/{m27,render}.test.js`, `tests/test_sample_paths.py`.
Deleted: `samples/orders_json.csv` (a byte-identical duplicate of `samples/source_files/orders_json.csv`) and the leftover `samples/data/` tree (two old output files). Both were already forbidden by `test_sample_paths.py` (the M24 notes say they were removed) and made that test fail on the M34 tree as delivered.

### Documentation (the README problem)
**Root cause:** nothing generated or overwrote README.md. From M30 to M34 each milestone was written up in NOTES.md only (the instructions said "update NOTES.md"), the README kept its M29 sections, and M32 / M33 got a loose one-line pointer at the very bottom while M30, M31 and M34 got none; the "Transformations" table was last extended long before. **Fix:** README now starts with `**Current version: M35**`, a *Milestone index* (M27 to M35, linked to the NOTES anchors) and a *Transformation inventory* with every palette transformation; no earlier README text was removed. `tests/test_docs_sync.py` fails when the README version differs from the newest NOTES entry, when a NOTES milestone is missing from the index, when a linked file does not exist, or when a palette transformation is missing from the inventory, so the sync is now part of the test run instead of memory. Process rule: a milestone is not finished until `python3 -m unittest tests.test_docs_sync` passes.

### Known limitations and not implemented
- Masking is irreversible; reversible tokenization / encryption / format-preserving encryption are **not** implemented.
- Preview of upstream nodes (Source etc.) shows their own data; rows rejected by other nodes keep their original values (see Security).
- Deterministic mode needs the secret in the server environment; the sample mapping therefore uses non-deterministic mode (deterministic mode is covered by unit tests).
- Phone masking is not country-aware (it keeps separators and changes all other digits unless a prefix is retained). Date shifting can change year and weekday.
- Expression, Filter and the other transformations are not changed to know about masking (they just see the masked columns).
- The test-suite file `render.test.js` / `m27.test.js` assertions were extended, not rewritten.
- Browser tests are scripts (`tests/browser/`), not part of `unittest` / `node --test`; they need a running stack. Drag and drop was exercised with synthetic HTML5 drag events carrying the palette's data (not a real mouse drag from the palette); connections and renaming used real mouse input.

## Version M34: Transaction Control Transformation

A new transformation, **Transaction Control**, decides row by row where the database target commits or rolls back its transaction. It works through the whole run (designer, save/reload, validation, planning, execution, results), not only in the UI. Existing behaviour is unchanged when the node is not used.

### How it works
- **The node** (`engine/ops_txn.py`, type `transaction_control`, one input `in`, one output `out`) evaluates its expression for every row with the existing expression engine (`engine/expression.py`). Rows pass through **unchanged and in order**: no field is added or removed, datatypes are those of the input (`engine/types.py`, lineage and analysis treat it as a pass-through).
- **The result is a marker, not a database call.** The node tags each batch (`TCRows`, an ordinary list of the same rows that also carries the actions: row index, action, record number). The **database target** that receives it (`TxnTargetMixin.process_tc`, `engine/txn.py`, mixed into `SqlOperations`, so PostgreSQL and MySQL targets) applies the actions **in row order, on its own connection**. So BEFORE / AFTER are exact, and the result does not depend on batch size (checked at 1000, 3 and 1 rows per batch).
- If evaluation fails at record N, the rows before N are **still delivered to the target with their actions first** and only then the run fails (`process_chunks`). Without this the outcome would have depended on the batch size (a bug found while testing; fixed).

### Constants (single table: `engine/txn.py` `TC_CONSTANTS`; the browser's copy in `txn_logic.js` is checked against it by a test)
| Constant | Value | Behaviour |
|---|---|---|
| `TC_CONTINUE_TRANSACTION` | 0 | nothing happens; the row joins the open transaction |
| `TC_COMMIT_BEFORE` | 1 | commit what was written so far, **then** write the row (it starts the next transaction) |
| `TC_COMMIT_AFTER` | 2 | write the row, **then** commit (the row is in the committed transaction) |
| `TC_ROLLBACK_BEFORE` | 3 | roll back what was written so far, **then** write the row (it starts the next transaction) |
| `TC_ROLLBACK_AFTER` | 4 | write the row, **then** roll back (the row is rolled back with the transaction) |

Rows still open when the data ends are committed by the run's final commit (as in PowerCenter). `ABORT('message')` can be used as a result (it stops the run); `IIF` and `DECODE` choose between constants. Constants are substituted by their numeric code before the standard evaluator runs; nothing in `expression.py` was changed.

### Validation (at design time, before any run; reported through `/analyze` and `/validate`)
Empty expression; syntax errors; unknown fields; undeclared `$parameters`; unsupported `TC_*` names; constants used anywhere except as the result (not inside a condition or calculation); results that are not a transaction-control constant (a field, number, text, calculation, function); `DECODE` without a default; an incoming field named like a constant. **Graph rules** (`graph_errors`, called from `engine/spec.py`): the node must feed a **PostgreSQL or MySQL target directly** (a transformation in between could add, drop or reorder rows and move the boundaries; file targets commit only when the whole run succeeds), and such a target must not use `operation.commit_interval` or `truncate_load` (the expression decides when to commit; a truncate must stay undoable until the run succeeds).
A runtime evaluation problem (an error in the expression for a row, or a result that is not a constant) is **not** a rejected row: a lost boundary would silently change what is committed, so the run stops, the open transaction is rolled back and the message names the record number.

### Database transaction handling and scope
- Each target uses its own connection (autocommit off, as before). `commit` / `rollback` are issued on **that** connection only; the target's `early_committed_rows` / `rows_written` are kept consistent so the run result stays honest (`committed`, `rolled_back`, `partially_committed`, plus `rows_rolled_back`).
- **On failure only the open transaction is rolled back; transactions committed earlier by Transaction Control are permanent** and the target is reported `partially_committed` (same wording the commit interval already used). This is the point of the feature and differs from the all-or-nothing default without it.
- **Several targets after one node** each commit on their own connection, one after the other. There is **no atomic commit across connections or databases**: if the commit succeeds on the first and fails on the second, the first stays committed and the run fails.
- **Several Transaction Control nodes** are independent (each controls only the target(s) it feeds). One target has one input, so it has one controller. A mapping can mix branches with and without Transaction Control; targets without it behave exactly as before.
- **Parallel execution:** targets are driven round-robin in one thread by the existing runner; no change was needed. There is no concurrency inside a target.
- `engine/runner.py`: (1) a batch that carries actions is written with `process_tc`; (2) **a failing rollback (for example a lost connection) can no longer hide the original error or stop the other targets' rollback** (before, it could escape `run_spec`); the result gets `rollback_error`; (3) the run result gets `transaction_log`; (4) the target's stats get `tc_commits` / `tc_rollbacks` / `tc_rows_*`.
- **Execution log** (`result.transaction_log`, also the Python logger `dataflowx.txn`; at most 1,000 events per node, the rest counted in `log_events_dropped`): transaction started, commit, rollback, commit failed, rollback failed, expression failed, run-level commit / rollback; each with timestamp, node, target, record number, action, rows in the transaction, status, short error. **No row values and no credentials** are logged (database messages go through each connector's existing safe-message function). Counters per node: rows evaluated, continued, each action, commits, rollbacks, failures. "Continue" is counted, not logged per row.

### Using it for "previous row" and "record count" rules
The expression engine has no previous-row or counter function and none was invented. Both are done with the existing **Window** transformation placed **before** Transaction Control, which supplies them as ordinary fields: `LAG(DEPARTMENT)` as `PREV_DEPARTMENT` → `IIF(NOT ISNULL(PREV_DEPARTMENT) AND DEPARTMENT != PREV_DEPARTMENT, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION)`; `ROW_NUMBER` as `RN` → `IIF(MOD(RN, 3) = 0, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)`. Both run end to end (tests below).

### Metadata, saving, UI
- **Registry / persistence:** `spec.py` (`TXN_OPS`), `model.js` (`NODE_TYPES.transaction_control`, cleaning, summary), `types.js`, lineage (`analyzers.py`, `explain.py`, `resolver.py`). The mapping JSON is `{"type": "transaction_control", "config": {"expression": "...", "description": "..."}}`; nothing is stored only in the browser. Older mappings are unaffected.
- **Palette:** Transformations, alphabetical between Surrogate Key and Union, own icon (`txn`). Ports: one in, one out, like Filter.
- **Panel** (`txn_ui.js`, `txn_logic.js`, `.tc-*` CSS placed before the M33 block because an existing test treats everything after that marker as M33's): *General* (name, type read-only "Transaction Control", description) · *Transaction control configuration* (expression box with the existing insert-at-cursor, a status badge, messages, three clickable examples, the five constants with Insert, incoming fields with datatypes and Insert, the standard function and operator lists) · *How it works* · last-run counters. Messages combine quick local checks with the engine's own (`/analyze`). The expression is a plain monospace text box: the existing Filter / Expression editors do not highlight syntax either.
- **Test mapping:** `samples/m34_tc_transaction_control_test.json` (**M34_TC_TRANSACTION_CONTROL_TEST**), template "Sample: M34_TC_TRANSACTION_CONTROL_TEST" in the template list, data `samples/source_files/m34_tc_transactions.csv` (the 8 rows of the specification), tables `db/demo/m34_tc_setup.sql` (connection name `demo_pg`, database `dfx_demo`, like the other PostgreSQL samples). Six branches, each Source → Expression → Transaction Control → PostgreSQL target:
  | Branch | Expression | Rows in the target after the run |
  |---|---|---|
  | t1 commit before | `ROLLBACK_AFTER` at ID 8, `COMMIT_BEFORE` at ID 5 | 1–4 |
  | t2 commit after | `ROLLBACK_AFTER` at ID 8, `COMMIT_AFTER` at ID 5 | 1–5 |
  | t3 rollback before | `ROLLBACK_BEFORE` at ID 5 | 5–8 |
  | t4 rollback after | `ROLLBACK_AFTER` at ID 5 | 6–8 |
  | t5 continue | `TC_CONTINUE_TRANSACTION` | 1–8 |
  | t6 conditional | `ERROR` → `ROLLBACK_AFTER`, ID 4 → `COMMIT_AFTER`, else continue | 1–4, 6–8 |
  The end result of a successful run is the same for commit-before and commit-after, so those two branches end with a rollback to make the difference visible. The pure "commit then fail" contrast is in the automated tests.

### Tests (actual results; commands run from the project root)
| Command | Result |
|---|---|
| `python3 -m unittest tests.test_txn_m34` (PostgreSQL 16 and MariaDB 10.11 reachable) | **43 run, 0 failures** |
| same, no database reachable | 43 run, 0 failures, **15 skipped** (the real-database classes skip themselves) |
| `python3 -m unittest discover -s tests -t .` | **1542 run, 1 failure, 8 skipped** (M33 baseline: 1499 run, 1 failure, 8 skipped). The failure is the **pre-existing** `test_sample_paths.test_no_sample_file_is_left_outside_the_two_folders` (`samples/orders_json.csv`); it fails identically on the untouched M33 zip. |
| `cd tests/ui && node --test *.test.js` | **570 tests**; passes 570 in two of three consecutive runs. `M10 Validate: a failing expression shows the engine's error…` fails intermittently (**it also does, about 2 runs in 5, on the untouched M33 zip**); M33 baseline: 552. |
| `cd tests/ui && node --test m34.test.js` | 18 pass, 0 fail |
Two existing assertions were updated, exactly as M33 did for Web Service: `tests/ui/m27.test.js` (A–Z palette list) and `tests/ui/render.test.js` (palette entry count 23 → 24).

**Backend tests (`tests/test_txn_m34.py`)** cover: validation of every rule above; operator output and record numbering; actions kept when a later row fails; exact **call order** (write / commit / rollback) per constant against a fake connection, multiple boundaries in one batch, independence from batch size, commit failure, rollback failure, log content (no credentials); on **real PostgreSQL**: all scenarios × batch sizes 1000/3/1, rolled-back row counts in the run result, a database error (duplicate key) rolling back only the open transaction, a connection killed before a commit and after one, no Transaction Control = unchanged result, the department-change and every-3-records examples, the shipped sample mapping; on **real MySQL (MariaDB)**: the scenarios, a database error with `error_policy: fail`, killed connections, `commit_interval` refused; graph rules (non-database target, transformation in between, commit interval, truncate load).
**Frontend tests (`tests/ui/m34.test.js`)** cover: palette position and icon, ports, defaults and cleaning, summary, save/reload through `fromSpec`/`toSpec` of the shipped mapping, template equals sample file, constants match the engine, local checks, panel sections, constant and field insertion, validation status and messages, long expression, redraw when fields change, class naming.

### Specification tests 1–10 and where each was actually executed
| # | Test | Where | Result |
|---|---|---|---|
| 1 | Commit before | PostgreSQL + MySQL tests; shipped mapping t1 | pass |
| 2 | Commit after | same; t2 | pass |
| 3 | Rollback before | same; t3 | pass |
| 4 | Rollback after | same; t4 | pass |
| 5 | Continue | same; t5 (plus "continue then failure" leaves the table empty) | pass |
| 6 | Conditional | same; t6 | pass |
| 7 | Invalid expression | unit tests; **real backend** `/analyze` for 7 invalid forms (empty, syntax, unsupported constant, unknown field, not-a-constant, number, constant in a condition) and `/validate` of a saved invalid draft; the browser panel shows each message | pass (a draft with an invalid expression can still be saved, like any unfinished transformation; running it fails) |
| 8 | Database failure | duplicate key and killed connections, PostgreSQL and MySQL | pass |
| 9 | No Transaction Control | `test_no_transaction_control_is_unchanged` plus the entire existing suite | pass |
| 10 | Save and reload | real backend (`PUT` spec, `GET` identical, revision 3 after a re-save) and real browser (edit, Save, reload: expression, description, connections, input metadata unchanged) | pass |

### Manual checks in a real browser and against the real backend (scripts in `tests/browser/`, see its README)
Headless Chromium 158, real app, PostgreSQL app database, real stored connection: **76 checks, 76 pass** (screenshots in `m34_ui_screenshots/`): palette (entry, order, icon, 24 entries); six TC nodes on the canvas; panel sections; type read-only; saved expression, status, incoming fields with datatypes; five constants and their Insert; field Insert at the cursor; six validation states with their messages; a ≈2,500-character expression with no horizontal overflow and no overlap, panel scrolls on its own; adding a node from the palette; connecting Source → node (input metadata then loads); an invalid connection is not created; a TC → Expression link is flagged "must be linked directly to a PostgreSQL or MySQL target"; rename; delete with its links; save + reload; adding every one of the 24 palette entries (all existing transformations plus the new one) renders a panel without horizontal overflow and without new console errors.

**Pre-existing items seen in the untouched M33 build (identical there; not changed)**: one console message per node added, `Applying inline style violates … style-src 'self'`; and the Window panel overflows horizontally by about 225 px (`pc-check`, `warn`). Both were compared side by side with `m34_baseline_compare.mjs`.

### Known limitations
- **Database targets only, directly after the node** (PostgreSQL, MySQL). File targets and other transformations between are refused at validation.
- **No atomic commit across several targets / connections** (see scope).
- **Not combinable** with `commit_interval` or `truncate_load` (refused at validation).
- **Evaluation failure stops the run** (earlier commits stay); it is not turned into a rejected row.
- **MySQL non-transactional tables (MyISAM)** cannot roll back; that is a database property, not checked.
- The expression engine has no previous-row or counter function; use the Window node before Transaction Control (above).
- The expression box has no syntax highlighting (none exists in the other editors).
- **Duplicate node:** the designer has no duplicate command, so none was tested.
- The shipped sample names its connection `demo_pg` (like the other PostgreSQL samples). Connections created in the browser today must be named `db_...`; create the connection with the name the mapping uses, or choose the connection on the nodes.
- Not run in this work: Docker-backed `api_smoke_*` scripts and the project's own `db/run_db_tests.sh`; the sandbox used a locally installed PostgreSQL 16 and MariaDB 10.11 instead of the Docker services. Not tried: SSL connections, very large runs (performance), a database that drops the connection in the middle of a statement other than the two kill points tested.
- Status "Expression is valid" in the panel is the quick local check plus the engine's last analysis; the authority is the engine's validation when the mapping is validated or run.

### Files
**New:** `engine/txn.py`, `engine/ops_txn.py`, `frontend/js/txn_logic.js`, `frontend/js/txn_ui.js`, `samples/m34_tc_transaction_control_test.json`, `samples/source_files/m34_tc_transactions.csv`, `db/demo/m34_tc_setup.sql`, `tests/test_txn_m34.py`, `tests/ui/m34.test.js`, `tests/browser/` (README, `m34_ui.mjs`, `m34_baseline_compare.mjs`, `m34_api_check.py`, `m34_pg_scenarios.py`, `m34_mysql_scenarios.py`).
**Modified (small, targeted):** `engine/runner.py`, `engine/spec.py`, `engine/sql_target_ops.py`, `engine/types.py`, `engine/lineage/analyzers.py`, `engine/lineage/explain.py`, `engine/lineage/resolver.py`, `frontend/js/model.js`, `frontend/js/forms.js`, `frontend/js/designer.js`, `frontend/js/components.js`, `frontend/js/node_icons.js`, `frontend/js/types.js`, `frontend/js/templates.js` (one template entry), `frontend/css/theme.css`, `tests/ui/m27.test.js`, `tests/ui/render.test.js`, `NOTES.md`. Nothing was deleted.

### Status summary
- **Implemented and tested:** everything above except the items below.
- **Implemented, tested only partly:** the browser panel's behaviour on narrow screens (only a 1500 px window was exercised); logging at the 1,000-event cap (logic written, not exercised by a test).
- **Not implemented:** transaction control for file targets; atomic multi-target commit; previous-row / counter functions in the expression engine; syntax highlighting.


## Version M33: Web Service Transformation

A transformation that calls a REST service for every incoming row and adds values from the JSON answer to the row: node type `web_service`, one input port (`in`), one output port (`out`). It is a normal
streaming node of the existing runner (shape `unary`): palette, canvas, links, save / load, validation, Data Preview, run, rejected rows, `error_policy`, run statistics, lineage and datatype propagation all work
like for the other transformations; there is no second execution framework. Full description: `docs/WEB_SERVICE_TRANSFORMATION.md`.

### 1–2. What it does (new capabilities)
- **Request**: address template with `{{ expression }}` placeholders (fields, `$PARAMETERS`, functions; values from fields are percent-encoded; fields are refused in the host part), any number of headers and query parameters (enabled / skip-when-empty), JSON body from a **field-mapping table** (`customer.id ← CUSTOMER_ID`, typed, skip-when-empty, "Map all incoming fields") or a **JSON template** (a bare placeholder keeps its type), form bodies. `Content-Type` / `Accept` are set automatically.
- **Response**: JSON parsed by the existing `jsonx` framework. JSON-path columns with datatypes, `required` and `default`; a **records path** gives one output row per array element (incoming fields repeated); `$.x` reads from the whole answer; `no_records` (null row / drop / reject); `accept_status` (e.g. 404 as data); conversion errors reject or become NULL; optional HTTP-status and error-text output fields; choice of passed-through incoming fields.
- **Failure behaviour** `on_error`: `reject` (default), `continue` (row kept, answer fields NULL), `fail` (run stops, targets roll back).
- **Reliability**: keep-alive connection reuse, per-attempt timeout, response size ceiling (read in pieces, gzip bomb safe), bounded `concurrency` (1–10, output order preserved), `requests_per_second`, optional single-flight reuse of identical GET requests, cleanup of connections and threads however the run ends.

### 3. Supported HTTP methods
GET, POST, PUT, PATCH, DELETE. A body only for POST / PUT / PATCH (anything else is refused by validation and hidden in the designer).

### 4. Authentication
None, Basic, Bearer, API key (header or query), **OAuth 2.0 client credentials** (token fetched on demand, cached until shortly before expiry, refreshed once after a 401, same guarded client). Credentials are **only** `env:DFX_SECRET_*` references (the existing secret mechanism). Plain text is refused three times: the designer never copies it into the mapping, validation names the problem, and the **server refuses to save or create** a mapping that contains one (HTTP 422, value never repeated). Credential boxes are masked with a show / hide toggle. Secret values are scrubbed from messages, rejects, statistics, previews and Test API output; URLs are shown without credentials. The Authorization row is shown as "Runtime-managed" in the headers table.

### 5. Request configuration – see 1–2. Parameterised endpoint: the sample uses `{{$WS_BASE_URL}}/verify`.

### 6. Response parsing and schema discovery
**Test API** (button in the panel, `POST /api/v1/transformations/web_service/test`, permission `asset.write`, audited as `webservice.test` with method and host only) sends ONE real request built from the *unsaved* settings and typed test values for the incoming fields. It shows the status badge with an explanation, timing and size, the response (laid out for reading), the request exactly as sent (credentials hidden) and **discovered fields** (path, type, nullable, example, with the repeating group suggested as "Records"). Fields are ticked and added with **"Add selected fields to Response"**; nothing in the mapping changes before that button, names are made unique against the incoming fields, and changing an existing Records path asks first. Anything but GET needs a confirmation (the browser asks; the API needs `confirm_unsafe`).

### 7. Error and retry handling
Every status is a reject with a stable code and category (`WS_HTTP_<status>`, `WS_AUTH` for 401 / 403, `WS_TIMEOUT`, `WS_CONNECTION`, `WS_TOO_LARGE`, `WS_BAD_RESPONSE`, `WS_MISSING_FIELD`, `WS_CONVERSION`, `WS_NO_RECORDS`, `WS_BLOCKED`, `WS_REDIRECT`, `WS_REQUEST`). Retries 0–10, fixed or exponential delay capped by `max_delay_seconds`, configurable status list, `Retry-After` (seconds or date) honoured, network retries switchable. **Retry safety**: GET / PUT / DELETE are repeated; **POST / PATCH are not**, unless "Retry non-idempotent requests" is ticked or an idempotency-key header is configured (one key per row, same on every attempt); a request that never left the server is always safe to repeat. A secret that is not set stops the run instead of rejecting every row. Statistics count every attempt.

### 8. UI changes
New `frontend/js/ws_ui.js` + `ws_logic.js`; cards in the order of the brief: General, Service configuration, Authentication, Headers, Query parameters, Request body, Test API and response discovery, Response, Error handling, Advanced, then the list of problems and last-run statistics. Same card / table / field classes as the Lookup, SQL and Rank panels; all new CSS classes start with `ws-` (appended to `theme.css`). Typing never rebuilds the field you are typing in. Globe icon, palette entry A–Z between Unpivot and Window. **Palette entries can now also be dragged onto the canvas** (the node lands where it is dropped); click-to-add is unchanged. Unsaved changes use the designer's existing guard (status line, leave-page confirmation).

### 9. Execution engine integration
`engine/ops_webservice.py` (operator, registered in `spec.py`), `ws_http.py`, `ws_template.py`, `ws_test.py`; `types.py` (datatype propagation), `lineage/analyzers.py` (answer columns are *derived* from the incoming fields / parameters that build the request; passthrough fields stay direct), `backend/app/util.py` (credential check on every save). Stdlib only. **Safety built in**: address policy against server-side request forgery (link-local / cloud-metadata addresses always refused; loopback and private ranges refused unless the administrator sets `DFX_WS_ALLOWED_HOSTS` or `DFX_WS_ALLOW_PRIVATE=1`; the name is resolved once, all answers checked, the connection goes to the checked address; redirects off by default and re-checked per hop), TLS always verified with no switch to disable it, **Data Preview** sends at most 25 GET requests and never POST / PUT / PATCH / DELETE unless ticked, validation never sends a request. `docker-compose.yml` passes `DFX_WS_ALLOWED_HOSTS` through (empty by default).

### 10. Test mapping
`M33_WebService_Transformation_Test` – `samples/m33_webservice_transformation_test.json` (also *Create mapping → Sample* in the app), source `samples/source_files/m33_customers.csv` (C1001 John India, C1002 David USA, C1003 Smith UK). Three branches: **(1)** Source → Web Service (POST `/verify`, JSON payload mapped from the three fields, `X-API-Version` header, 2 retries with an idempotency key) → Expression (`CUSTOMER_DISPLAY_NAME = CUSTOMER_NAME || ' (' || VERIFICATION_STATUS || ')'`) → Target with exactly `CUSTOMER_ID, CUSTOMER_NAME, COUNTRY, VERIFICATION_STATUS, CUSTOMER_DISPLAY_NAME`; **(2)** GET `/customers/{{CUSTOMER_ID}}` with a nested answer, 404 treated as data with a default; **(3)** GET `/customers?country=…` with an array answer (several output rows per input row). It was **saved through the real persistence API into PostgreSQL**, read back identical, validated, analysed, previewed, opened in the designer and run (from the API and from the Run button). Service: the deterministic local mock `tests/mock_ws_server.py` (`python3 -m tests.mock_ws_server --port 8089`): success, errors 400 / 401 / 404 / 429 / 500 etc., timeouts, flaky-then-OK, nulls, sparse, 204, HTML, malformed JSON, gzip, large, unicode, redirects, Basic / Bearer / API-key / OAuth2 endpoints, request log.

### 11. Automated tests added
- `tests/test_webservice_m33.py` (52) – request construction, templates, headers / query substitution, dynamic payloads, authentication and secret handling, response processing, nested extraction, datatypes.
- `tests/test_webservice_m33_more.py` (55) – every HTTP status, timeouts, retries and retry safety, address policy and DNS pinning, **real HTTPS with a throw-away certificate**, concurrency / ordering / rate limit / reuse, Data Preview safety.
- `tests/test_webservice_m33_e2e.py` (35) – ports and propagation, lineage, serialization, the shipped mapping end to end (engine and CLI), Test API engine, backend route (FastAPI test client).
- `tests/ui/m33.test.js` (65) – pure rules, model / palette / save-reopen, the whole panel with a fake Test API (loading, success, every error, confirmation, discovery apply).
- `tests/api_smoke_m33.py` (33 checks) and `tests/browser_m33.py` (83 checks, real Chromium via Playwright) – both against the running stack; see "How to run".
- Existing tests changed because the palette gained one entry: `tests/ui/m27.test.js` (explicit A–Z list), `tests/ui/render.test.js` (22 → 23 entries), `tests/test_sample_paths.py` (allowed sample name).

### 12. Test execution results (all executed in this session)
| Suite | Result |
|---|---|
| `python3 -m unittest discover -s tests -t .` | **1499 run, 1 failure, 4 skipped.** Baseline M32 was 1357 / 1 / 4; +142 M33 tests all pass. The one failure is the known `test_sample_paths…test_no_sample_file_is_left_outside_the_two_folders` (`samples/orders_json.csv`), identical to M32. |
| `node --test tests/ui/*.test.js` | **552 pass, 0 fail** (M32: 487; +65). |
| `tests/api_smoke_m33.py` against the live stack | **33 / 33** (save + read back, validate, analyse, Test API incl. refusals, preview, run, target files, failure runs). |
| `tests/browser_m33.py` (headless Chromium, live stack, mock service) | **83 / 83**: palette, drag and drop, click-add, mouse-drawn connections, all ten panel sections, every dropdown / table / editor, plaintext-credential refusal, real Test API incl. loading state and 400 / 401 / 404 / 429 / 500 / timeout / blocked / unreachable, discovery → Response → downstream Expression ports, save, **reload persistence**, unsaved-changes guard, opening and running the sample mapping, Data Preview, Results tab, and a **regression pass over all 23 palette entries**. No console errors except the pre-existing CSP ones below; no 5xx. |
| Earlier milestones' live smoke scripts (`api_smoke_*`) | dedup_exists, delete, designer, explore, flatten, mappings, preview, sessions, transforms, validation: all pass. `m12` (3 checks), `reshape` (1), `pg` and `mysql` fail the **same way on the untouched M32 code** in this sandbox (no demo PostgreSQL host / MySQL server; m12 / reshape fail on the baseline too), so they are not regressions. |
Bugs the live and browser tests found in M33's own code (all fixed, each now has a regression test): a typed credential was lost after switching the authentication type; the Authorization "Runtime-managed" row did not appear until a redraw; Test API sent only the typed test values (blank fields were "unknown"); statistics counted only the final attempt; a variable-shadowing slip that disabled the GET reuse cache; an OAuth deadlock; a plain-text credential could be saved through the API.

### 13. Dependencies introduced
**None** (Python standard library only: `http.client`, `ssl`, `socket`, `zlib`, `concurrent.futures`). Tests use `cryptography` (already a backend dependency) for the throw-away TLS certificate, `fastapi`'s test client for the route tests (skipped when not installed) and Playwright for `browser_m33.py` (a developer tool, not in `requirements.txt`).

### 14. Known limitations
- **No reusable authentication profile / connection type.** Reuse = the same `env:DFX_SECRET_*` reference in several nodes. A "REST connection" type needs a DB migration and backend / Connections UI work that could not be verified here.
- JSON only (no XML / SOAP, no multipart or file upload); one records array per node (nested arrays stay as JSON text, use Flatten / Explode downstream); no pagination, no per-request response caching beyond identical GETs.
- OAuth 2.0: client-credentials only (no authorization code, refresh-token, JWT-bearer or mTLS); no proxy support; custom CAs only through `SSL_CERT_FILE` / the system store.
- Retry delays have no jitter; concurrency and rate limit are per node, not global.
- Data Preview truncates to 25 rows for web service nodes and does not send non-GET requests by default (by design; a run is unaffected).
- Docker: the mock service is not on the backend container's loopback (see the doc for `host.docker.internal`). The Docker image build itself was not run here; the stack was run as PostgreSQL 16 + uvicorn.
- **Pre-existing, not caused by M33:** the page's CSP (`style-src 'self'`) blocks the inline `--nc` colour style set by the shared `nodeIcon()` helper: one console error per palette entry / node icon (22 on opening a mapping in M32, 23 now because the palette has one more entry). Left untouched because changing the shared helper would change how every existing icon looks. `samples/orders_json.csv` still trips the sample-path test.
- Not tested: a very large (hundreds of MB) answer end to end, long-running soak tests, behaviour behind a real corporate proxy, real third-party APIs (the suite deliberately never touches the internet).

### 15. Future enhancement opportunities
REST connection type (saved URL + auth, reusable and permission-controlled); pagination (offset / cursor / link header) and "loop until"; OAuth authorization-code / JWT; XML / SOAP; response caching with TTL and a persistent cache like the Lookup's; jitter and a circuit breaker; a global concurrency budget per run; request / response sample capture in run history for support; OpenAPI import to fill the address, parameters and response schema.

### How to run
```
docker compose up -d --build                       # or: PostgreSQL + `uvicorn backend.app.main:app`
python3 -m tests.mock_ws_server --port 8089        # the deterministic service
# backend started with:  DFX_WS_ALLOWED_HOSTS=127.0.0.1  DFX_SECRET_WS_TOKEN=mock-token-123   (DATAFLOWX_DATA_ROOT must hold the samples)
DATA_ROOT=samples python3 tests/api_smoke_m33.py
DATA_ROOT=samples python3 tests/browser_m33.py     # needs: pip install playwright + a Chromium
python3 -m unittest tests.test_webservice_m33 tests.test_webservice_m33_more tests.test_webservice_m33_e2e
node --test tests/ui/m33.test.js
```

### Files
**New** – `engine/`: `ops_webservice.py`, `ws_http.py`, `ws_template.py`, `ws_test.py`. `frontend/js/`: `ws_ui.js`, `ws_logic.js`. `samples/`: `m33_webservice_transformation_test.json`, `source_files/m33_customers.csv`. `docs/WEB_SERVICE_TRANSFORMATION.md`. `tests/`: `mock_ws_server.py`, `test_webservice_m33.py`, `test_webservice_m33_more.py`, `test_webservice_m33_e2e.py`, `api_smoke_m33.py`, `browser_m33.py`, `ui/m33.test.js`.
**Modified** – `engine/`: `spec.py` (registration), `types.py`, `lineage/analyzers.py`. `backend/app/`: `routes_mappings.py` (Test API route), `util.py` (credential check on save). `frontend/js/`: `model.js`, `forms.js`, `designer.js` (context hook, id field, palette drag and drop), `types.js`, `components.js` (icon), `node_icons.js`, `templates.js` (sample). `frontend/css/theme.css` (`ws-` rules appended). `docker-compose.yml` (one env pass-through). Tests: `test_sample_paths.py`, `ui/m27.test.js`, `ui/render.test.js` (see 11).

## Version M32: Rank Transformation

New transformation `rank` ("Rank"): ranks the rows of each partition and can keep only the Top N or Bottom N of them. Blocking operator, like the Sorter and the Window.

### Features
- Ranking functions: **Rank** (1, 2, 2, 4), **Dense Rank** (1, 2, 2, 3), **Row Number** (1, 2, 3, 4; equal values keep their arrival order, so results are repeatable).
- **Partition by** (zero or more columns; ranking restarts at 1 in each; none = one partition for all rows). An empty partition value is a partition of its own.
- **Several ranking columns** in priority order, each with its own direction (asc/desc) and null position (first/last). Two rows tie when ALL ranking columns are equal; an empty value equals another empty value.
- **Rank output**: column name (default `RANK`) and datatype `integer` (default), `decimal`, `float` or `string`. Every incoming column passes through; the rank column is added last.
- **Selection**: All records, Top N, Bottom N, with tie handling `keep` (default) or `exact`.
- Datatypes: any type the engine reads (integer incl. values beyond 64 bits, decimal, float, string, date, timestamp, boolean); comparison is the Sorter's, so strings order as the Sorter orders them.

### Top N / Bottom N: exact semantics (also shown in the panel)
- **Top N keeps the highest rows, Bottom N the lowest**, judged by the FIRST ranking column (the end of the order where its largest / smallest values are). Descending + Top and Ascending + Bottom therefore keep the rows ranked 1..N.
  The opposite pairings (Ascending + Top, Descending + Bottom) keep the other end of the order; their rank numbers are still those of the configured order (e.g. 4, 5 of 5) and the panel says so.
  *This is an interpretation: the brief's Test 6 (DESC + Top) and Test 7 (ASC + Bottom = "lowest-paid") only agree with each other under this reading.*
- Counting starts at the kept end, per partition, with the SELECTED function: `rank` keeps every row whose rank is <= N, so **a tie that crosses the boundary keeps all its rows** (Top 3 can return 4 or more rows);
  `dense_rank` keeps N distinct values; `row_number` keeps exactly N rows. `ties = exact` never returns more than N rows: of rows tied at the boundary the ones that **arrived first** stay (at either end).
- Empty values sit where Nulls first / Nulls last puts them, so they count as the lowest values at the start of the order and the highest at its end (ascending + nulls last: empty = highest).
- N larger than a partition keeps the partition whole. N is ignored (and not saved) when the selection is All records.

### Null handling
Nulls first / Nulls last per ranking column, independent of direction (same helper as the Sorter and Window). Covered for ascending and descending, in a second ranking column, in partition columns, all-empty columns and with Top N.

### UI
- `frontend/js/rank_ui.js` + `rank_logic.js`: five cards in the Lookup / SQL Transformation card style: **General** (name, description, function), **Partition by** (available columns, selected columns, add / remove / reorder; a column removed upstream is flagged),
  **Ranking columns** (table: Column, Datatype (read-only, from the incoming metadata), Sort direction, Null position; add, remove, priority up/down), **Rank output** (name, datatype), **Top N / Bottom N** (selection, N, tie handling, and the exact meaning in words).
  Quick checks plus the engine's own messages are listed under the cards; the last run's statistics are shown when there is one.
- Palette entry between Pivot and Remove Null Rows (alphabetical), podium icon, canvas summary (e.g. `Rank by SALARY ↓ per DEPARTMENT · top 3`), starter template "Sample: M32_Rank_Transformation_Test".
- Designer: Rank shows its name in the General card (like Lookup / SQL Transformation) instead of the header "Node id" box. Nothing else in the designer changed.
- Saved config: `partition_by, order_by[{field,order,nulls}], function, output, type, selection, n (Top/Bottom only), ties (only "exact"), description`. A mapping without Rank is untouched.

### Metadata and ports
Same port architecture (one input `in`, one output `out`). Output fields = incoming + rank column. Datatypes propagate in both `engine/types.py` and `frontend/js/types.js` (incoming types kept, rank column typed). Validation (existing framework, messages prefixed with the node id):
missing / duplicate partition or ranking column, a column deleted or renamed upstream, no ranking column, bad direction / null position / function, invalid or duplicate output name (also case-insensitive, via the existing "column name conflict" check),
output datatype that cannot hold a rank (boolean, date, timestamp), bad selection, N missing / zero / negative / fractional / boolean, bad tie mode, wrong shapes, no input connected. All are reported together. Lineage: `rank` analyzer (the rank column is `RANK() OVER (PARTITION BY ... ORDER BY ...)`, depending on the partition and ranking columns).

### Execution engine
`engine/ops_rank.py`: `RankOp` **subclasses `WindowOp`**: grouping into partitions (`consume`), the three ranking functions (`_compute`) and the stable null-aware multi-key sort (`ops_multi._sort_rows`) are the Window's / Sorter's code, not a copy; `ops_window.py` is unchanged.
Rank adds the selection (`_kept`), the output cast and its own `finish`, `out_fields` and `balanced`. Each partition is sorted once, partitions are handled one at a time and released as they are emitted. Like the Sorter and Window it holds all rows in memory and stops with
the clear `settings.max_buffered_rows` message. Statistics: `partitions`, `ranked_rows`, `rows_excluded`. Runs in the normal runner and in Data Preview (blocking shape). No new dependency. Registered in `engine/spec.py`.

### Test mapping: `M32_Rank_Transformation_Test`
`samples/m32_rank_transformation_test.json` (mapping id `m_m32_rank_transformation_test`; offered as the starter template "Sample: M32_Rank_Transformation_Test", name the new mapping as you like), input `samples/source_files/m32_employees.csv`
(20 employees: EMP_ID, EMP_NAME, DEPARTMENT, SALARY, EXPERIENCE, JOIN_DATE; duplicate salaries, 4 departments, two empty salaries, one empty experience, ties inside and across departments).
Source -> 10 Rank nodes -> 10 targets (`target_files/m32_t*.csv`): T1 Rank by salary, T2 Dense Rank, T3 Row Number, T4 department rank, T5 department + SALARY desc, EXPERIENCE desc, T6 Top 3 per department, T7 Bottom 3 per department (ASC),
T8 nulls last / nulls first, T9 Rank -> Filter (`DEPT_POSITION = 1`) -> target (downstream use). Run it: `python -m engine.cli run samples/m32_rank_transformation_test.json --data-root <folder with source_files/m32_employees.csv>`.
Results (verified by `tests/test_rank_m32.py::ShippedMapping`, run through the real runner and the CLI):
- T1 (no partition, SALARY desc): Carol 1, Dan 2, Eve 2, Mary/Frank/Grace 4, John 7, David/Peter/Linda 8, Susan/Tom 11, Raj/Ivy 13, Jack/Kate 15, Alice/Bob 17, Nina/Hank (empty) 19.
- T2: the same rows get 1..10 with no gaps. T3: 1..20, equal salaries in file order.
- T4: IT John 1, David/Peter/Linda 2, Raj 5, Nina 6; HR Mary 1, Susan/Tom 2, Alice/Bob 4; FINANCE Carol 1, Dan/Eve 2, Frank/Grace 4, Hank 6; SALES Ivy 1, Jack/Kate 2.
- T5: IT John 1, Peter 2, David/Linda 3 (tied in both columns); Dan/Eve still tied.
- T6: 13 rows (IT keeps 4: three rows tie at rank 2; HR 3, FINANCE 3, SALES 3). T7: 15 rows: IT Raj, David, Peter, Linda; HR Alice, Bob, Susan, Tom; FINANCE Frank, Grace, Dan, Eve; SALES Jack, Kate, Ivy (ties at the boundary kept).
- T8: nulls last Nina/Hank 19, Carol 1; nulls first Nina/Hank 1, Carol 3, Alice 19. T9: Carol, Ivy, John, Mary.

### Automated tests
- `tests/test_rank_m32.py` (104): the three functions, partitions (incl. the brief's example), several columns and mixed directions, Top/Bottom N with every tie mode and both pairings, nulls, all datatypes and output datatypes, empty / single / large inputs, row limit,
  every validation message, metadata and datatype propagation, a column removed or renamed upstream, downstream Filter / Expression / Sorter / Aggregator / second Rank / two branches, lineage, equality with the Window and the Sorter,
  **120 random inputs checked against an independent reference implementation**, and the shipped mapping executed (engine and CLI).
- `tests/ui/m32.test.js` (14): palette, defaults, saving / reopening, summary, selection wording, quick checks, every card of the panel (partition, ranking table, output, Top / Bottom N), problem list, template.
- Existing tests edited (two assertions that hard-code the number / list of transformations, as in M31): `tests/ui/m27.test.js` (list now includes `rank`), `tests/ui/render.test.js` (palette count 21 -> 22). `tests/test_sample_paths.py`: the new sample added to the list of samples checked.

### Test execution results
- `python3 -m unittest discover -s tests -t .`: 1357 run (M31: 1253; +104), 4 skipped, 1 failure: `test_sample_paths...outside_the_two_folders`, pre-existing and identical to M30 / M31 (`samples/orders_json.csv`).
- `node --test tests/ui/*.test.js`: 487 pass, 0 fail (M31: 473; +14).
- `test_window`, `test_router`, `test_m12_integration`: 66 pass (Window is unchanged).

### Files
New: `engine/ops_rank.py`, `frontend/js/rank_logic.js`, `rank_ui.js`, `tests/test_rank_m32.py`, `tests/ui/m32.test.js`, `samples/m32_rank_transformation_test.json`, `samples/source_files/m32_employees.csv`.
Modified (additive): `engine/spec.py`, `engine/types.py`, `engine/lineage/analyzers.py`, `explain.py`, `resolver.py`, `frontend/js/model.js`, `forms.js`, `designer.js`, `types.js`, `components.js`, `node_icons.js`, `templates.js`, `frontend/css/theme.css`, `README.md`.
APIs: none added or changed. No metadata migration.

### Limitations / not done
- Not run: the Docker-backed `api_smoke_*.py` scripts. The panel was exercised with the DOM stand-in only, **not in a real browser**; no visual check was made.
- Holds all rows in memory (like Sorter / Window); there is no distributed or spill-to-disk path in this engine to integrate with.
- Top N / Bottom N judge "highest / lowest" by the first ranking column (see above); other columns only break ties for the rank numbers.
- No Git repository was included in the upload, so no commit or tag was made. Suggested tag by convention: `M32`.
- The test mapping must be created from the template (or the JSON loaded) in the app; nothing is seeded into a database.

## Version M31: SQL Transformation

New transformation `sql_transform` ("SQL Transformation"): the user's own read-only `SELECT` inside a mapping, executed by the existing engine (blocking operator), with
preview, validation, lineage and run statistics like every other node. Full description: `docs/SQL_TRANSFORMATION.md`.

### Architecture
- `engine/sql_exec.py` (new): the one execution layer. Dialects (`sqlite`, `postgres`, `mysql`), statement checks (one read-only statement, forbidden words, locking clauses), `:name` parameter
  detection and binding (`?` / `%s`, values never in the text), staging of the incoming rows into a session-private table, read-only sessions, query timeout, error classification
  (`SqlValidationError` vs `SqlExecutionError` with category connection / permission / object / syntax / timeout / execution; passwords redacted).
- `engine/ops_sql.py` (new): `SqlTransformOp` (shape `blocking`: collects all incoming rows, runs the SQL once, streams the result). Output schema is asked of the engine/database with a `LIMIT 0` describe.
- Modes: **database** (PostgreSQL / MySQL connection, the database does the work) and **managed** (in-process SQLite over the incoming rows, no new dependency). Database mode is the default.
  `input_mode auto|staged|none`: the incoming rows are staged as a TEMPORARY table (`INPUT`) only when the SQL names it; otherwise a warning says the rows are NOT available to the SQL. Nothing is assumed.
- Connections: resolved through the existing resolver (workspace scoped, secrets resolved server side); only PostgreSQL/MySQL connection types are accepted; no new credential handling.
- Parameters: `parameters: [{name, type, value | mapping_parameter}]`, typed by the existing `cast_value`; mapping parameters and RUN_START / RUN_DATE can be referenced.
- Preview / Test SQL: the existing Data Preview (`POST /mappings/{id}/preview`) of the node; `ctx["preview"]` (new key in `build_plan`) makes the node cap its result at `preview_limit` (default 100, flagged `truncated`).
- Lineage: new `sql_transform` analyzer built on the existing `lineage/sql_deps.py`: input-table columns map to upstream columns (WHERE / JOIN / GROUP BY as context), mapping parameters are dependencies,
  columns of other database tables and unparsable SQL are reported as not fully traced / unresolved, never invented.
- Datatypes (`engine/types.py`): only what the database reports or the saved output columns say.

### SQL editor (frontend)
No library was added (the frontend has no build step): `frontend/js/sql_code_editor.js` is a textarea over a highlight layer built from text nodes (never HTML): syntax/keyword highlighting, line numbers,
auto-indent, Tab = 2 spaces (Esc then Tab leaves), comments, formatting, find and replace (Ctrl+F), early syntax problems in the gutter, Ctrl+Enter = Test SQL, maximize (Esc restores).
Pure logic in `frontend/js/sql_logic.js`; the six-section panel (General, Connection, SQL, Parameters, Output Columns, Execution Information) in `frontend/js/sql_ui.js`, using the Lookup panel's card look.

### Security
Read-only statements only (text check + read-only session; SQLite also by authorizer), bound parameters, query timeout (preview capped at 30 s), preview row limit, staging table names validated, no passwords in
messages / details / run results (tested), connections only through the workspace resolver.

### Files
New: `engine/sql_exec.py`, `engine/ops_sql.py`, `frontend/js/sql_logic.js`, `sql_code_editor.js`, `sql_ui.js`, `tests/test_sql_transform_m31.py`, `tests/test_sql_transform_samples_m31.py`, `tests/ui/m31.test.js`,
`samples/sql_transform_customers.json`, `samples/pg_sql_transform_customers.json`, `samples/source_files/sql_customers.csv`, `db/demo/sql_transform_demo.sql`, `docs/SQL_TRANSFORMATION.md`.
Modified (additive): `engine/spec.py` (registry + `preview` ctx key), `engine/types.py`, `engine/lineage/analyzers.py`, `frontend/js/model.js`, `forms.js`, `designer.js`, `components.js`, `node_icons.js`, `templates.js`, `frontend/css/theme.css`.
Existing tests edited (2 assertions that hard-code the number/list of transformations): `tests/ui/m27.test.js` (alphabetical list now includes `sql_transform`), `tests/ui/render.test.js` (palette count 20 -> 21).
APIs: none added or changed. `/analyze` and `/preview` answers now carry SQL fields (`meta`, `details`). No database or metadata migration.

### Tests run
- `python3 -m unittest discover -s tests -t .`: 1253 run (M30: 1134; +110 `test_sql_transform_m31`, +9 `test_sql_transform_samples_m31`), 4 skipped. Failures: `test_sample_paths...outside_the_two_folders` (pre-existing, identical to M30) and `test_lookup_m30...expired_cache` which is timing-flaky and also fails intermittently on the untouched M30 code (2 of 4 runs).
- `node --test tests/ui`: 473 pass (M30: 430; +43 `m31.test.js`, including two that go through `nodeForm`, the designer's entry point). `M10 Validate: a failing expression...` is flaky on untouched M30 too.
- The managed test mapping is executed through the runner and through `python -m engine.cli run`, output compared with the expected rows.

### Fix after first delivery
Clicking the node did nothing (the Source panel stayed): `forms.js` returned the panel as a single element where `nodeForm` spreads a list. Fixed (`body = [sqlProperties(node, ctx)]`); the panel also opens with a smaller share (0.6) so the canvas stays reachable. Found and verified in real Chromium; regression tests call `nodeForm` directly (they fail on the old code).

### Known limitations
- **Not run against a live PostgreSQL or MySQL server** (none available here). Those sessions are tested with fake drivers (statements, arguments, read-only setup, cleanup, error classes), not a real database. The PostgreSQL sample mapping and seed script were not executed.
- The backend HTTP layer was not run (FastAPI/Postgres not installed); it was not changed. The designer was driven in headless Chromium against a mocked API (select Source / Target / SQL node, edit, format, find/replace, maximize, Test SQL, mode switch, parameters, Test connection: no page errors). Not checked: other browsers, small screens, real server answers.
- Read-only: statements that modify data are refused, so there are no "affected rows". Only PostgreSQL, MySQL and the managed SQLite engine exist (no SQL Server / Oracle / Snowflake connectors in DataFlowX). SQL is never translated between dialects.
- The staged TEMPORARY table needs the privilege to create one; MySQL staging uses `DECIMAL(38,10)` for decimals. Unknown upstream types are staged as text.
- Managed engine: decimals are floating point; tables of other databases are not visible. Lineage does not follow columns into database tables read by the SQL.
- No user-facing cancel button exists in the runner; on failure/timeout the session is closed (and the database statement timeout applies). The palette is click-to-add (as for every transformation); there is no drag-and-drop to preserve or add.
- No git repository was in the supplied archive, so no commit or tag was created.

### Future
Further connectors (SQL Server, Oracle, Snowflake), output-column type inference for the managed engine, lineage into referenced database tables, write statements with affected-row counts, cancellation.

## Version M30: Lookup Transformation Properties workspace

**Baseline:** M29. There is no git repository in the delivered tree, so no branch or tag could be created; the version is recorded here only. A Lookup saved with M29 keys only behaves exactly as before (same engine output, details and messages).

### Redesign
Lookup properties are a 12-column card grid in the existing panel (own scroll, canvas stays visible): General & Lookup Source (5), Lookup Conditions (7), Return Fields (8), Match Behavior (4), Cache & Performance (12), then a sticky 44 px Output Fields summary with In / Lookup / Returned / Out counts. Gap and padding 12 px, radius 8 px, inputs 36 px, table rows 38 px; the grid collapses below 1180 px. Verified in Chromium at 1912x927 (no horizontal scroll, panel scrolls, summary pinned).

### Behaviour (engine)
- Operators: `=  !=/<>  >  >=  <  <=  IN  NOT IN  IS NULL  IS NOT NULL`. IN lists are comma separated; IS NULL tests the incoming field. Three-valued NULL logic.
- Boolean on row i joins it to row i+1 (AND binds tighter than OR; last row ignored). Advanced conditions are ANDed with the simple ones. The hash index is used only for a pure AND chain; OR conditions scan.
- Multiple match: first / last / any (stops at first) / all (multi-row output) / error (M29 reject codes kept).
- No match: empty-defaults / ignore (row dropped) / reject / error (run stops, targets roll back).
- Return fields: include flag, output name (duplicate validation), default, explicit type (cast).
- Cache (`engine/lookup_cache.py`): memory, disk overflow (SQLite, tagged JSON, no pickle), persistent (fingerprinted, atomic replace), rebuild, cleanup policy (after_run / keep / expire_24h / expire_7d), no-cache mode. Directory is relative to the data root; absolute and `..` refused. Missing `cache` key = M29 behaviour.
- Datatype incompatibility between condition sides is a warning only (`meta.condition_warnings`, file lookups).

### Files
Created: `engine/lookup_cache.py`, `frontend/js/lookup_logic.js`, `frontend/js/lookup_ui.js`, `tests/test_lookup_m30.py`, `tests/ui/m30.test.js`.
Modified: `engine/ops_lookup.py` (rewritten), `engine/runner.py`, `engine/preview.py` (cache cleanup hook), `engine/types.py`, `engine/lineage/analyzers.py`, `frontend/js/forms.js`, `model.js`, `designer.js`, `components.js`, `frontend/css/theme.css`, `tests/test_lookup.py` (one assertion: `"any"` is now valid), `tests/ui/render.test.js`, `NOTES.md`.

### Tests
- UI: 430 pass, 0 fail (baseline 409).
- Python: 1134 run, 1 failure, 4 skipped. The failure is the pre-existing `test_sample_paths` (stray `orders_json.csv` in `samples/source_files`), unrelated to M30. `tests/test_lookup_m30.py`: 65 tests pass.

### Status
- Fully implemented and tested: conditions, operators, booleans, match behaviour, return fields, memory/disk/persistent/no cache, layout, serialization, lineage.
- Not run here: FastAPI backend routes, real PostgreSQL/MySQL lookups with the cache (simulated only), Docker `api_smoke_*` scripts.
- Deferred / not implemented: separate Index Cache and Data Cache sizes (the single memory limit is used); "Add Column" in the schema table (the source model does not support it); folder browsing for the cache directory; automatic invalidation of persistent caches when DB content changes; cache memory size is an estimate; type warnings for DB lookups.

## Version M29: Direct and Indirect (file list) flat file loading

**Baseline:** M28. Everything below is an addition; the Direct path of M28 was not redesigned (its parser, messages and saved configuration are byte-for-byte the same, see *Backward compatibility*).
**What it is:** a file **Source** has a *Loading method*. **Direct** reads one data file (`config.path`, as before). **Indirect (File List)** reads a **list file**: a text file with one data-file name per line. The names are resolved against a **source directory**, every listed file is parsed by the *same* CSV parser as a Direct file, and all records form **one stream** in the order of the list that goes through the normal mapping pipeline.

### Behaviour
- **Direct:** unchanged. A Source without `load_method` is Direct (every mapping saved before M29).
- **Indirect list-file rules** (`engine/filelist.py`, pure module): one name per line; blank lines ignored (counted); white space trimmed; a UTF-8 BOM and CRLF are fine; `\` and `/` both separate folders; names are relative to the source directory; the order of the list is kept; the list file itself is never a data file; duplicates (also `a.csv`, `./a.csv`, `sub/../a.csv`) are detected on the resolved path; at most 10,000 names and an 8 MB list file.
- **Security (same model as file connections):** absolute paths (`/x`, `C:\x`, `\\server\share`), `..`, NUL characters and wildcards (`* ? [ ]`) are refused. After symbolic links are followed, a file must still be inside the source directory **and** inside the connection's folder, and the list file inside the connection's folder. Checked in the browser (`relativePathProblem`), at lowering (`engine/endpoints.py`) and again by the operator against the real file system (`CsvSource._within`, `filelist.build_listing`). *Absolute paths are deliberately not supported:* the existing connection model does not allow them anywhere.
- **Columns / schema:** the columns of the Source are the header of the **first usable file**. Every other file must have *exactly* the same header: same names (case-sensitive), same order, same count. The message says whether columns are missing, additional or only in another order, and hints at the delimiter when a file parses to one column. Reordered columns are refused rather than guessed. Delimiter, encoding, `empty_as_null` and column types (`schema`) are the Source's single settings and apply to every file. Header presence is as in M28 (the first row is always the header). A header-only file is valid and contributes no rows. Data-type problems are record-level (below).
- **Error handling: two clearly separate layers.**
  1. *Structural problems are found at validation, before anything runs:* list file missing / not a file / unreadable / not text / empty / too large / too many names; source directory missing; an entry that is empty, unsafe, absolute, wildcard, the list file itself, a duplicate, missing, a folder, not readable, not text in the configured encoding, without a header, with duplicate column names, or with a different header. **All problems are reported in one validation** with line number and name (first 25 shown). The mapping does not run (the engine's rule: an invalid mapping never partially runs).
  2. *Per setting `on_file_error`:* **`fail`** (default, "Stop the run") – any file problem above is a validation error. **`skip`** ("Skip that file and report it") – the file is left out and reported: a warning per file, `files_skipped` in the statistics, per-file status `skipped` with the reason, and the run ends **Succeeded with warnings**. Skipping never hides a missing list file, an unusable source directory, a schema field missing from the columns, or the case that **no** file is usable (always errors).
  3. *Record-level problems* use the existing reject framework: `MALFORMED_ROW` and `TYPE_CONVERSION` rejects now carry the file: `customer_002.csv: line 4: BALANCE: cannot convert 'x' to decimal`. They follow `settings.error_policy` (`reject` / `fail`), `max_errors` and `rejects_path` exactly as for Direct.
  4. *A file that stops being readable while the run is going* (changed or removed after validation, invalid text in the middle, a different header) always **stops the run** with `FileReadError: [src] b.csv: …` and rolls every target back (rows already passed on cannot be taken back, so skipping mid-run would corrupt the result).
- **Run statistics / logging** (the existing `details` of the node, shown under *Transformation statistics* and in *Last run*): `load_method`, `list_file`, `source_directory`, `files_listed`, `files_processed`, `files_skipped`, `files_failed`, `rows_read` (records read across all files, rejects included), `blank_lines_ignored`, and one line per file `file_N` (`a.csv: 3 row(s) read, 1 rejected`; files with a problem are always shown, the first 50 otherwise, `files_not_shown` says how many are left). The **complete per-file list** (`details.files`: line, name, status `processed|skipped|failed|interrupted|pending`, `rows_read`, `rows_rejected`, `error`) is in the stored run result / API. `rows_in`/`rows_out`/`rejected` of the node count all files together and stay balanced. Warnings for skipped files are in `result.warnings`.

### Engine
- `engine/filelist.py` (new): `read_list_file`, `build_listing`, `name_problem`, `access_problem`, `header_difference`, `ListFileError`.
- `engine/ops.py` – `CsvSource`: the row parsing moved, unchanged, into one generator `_records(path, label, expect)` used by both modes; `read_batches` batches whatever it yields (same batch sizes as before). Indirect adds `_prepare_indirect` (validation: list, entries, headers, reference columns, details/warnings), `_indirect_records` (one file open at a time, per-file counters, cleanup on early close), `FileReadError`. **Streaming:** batches of `batch_size` span file boundaries; nothing is held in memory beyond the current batch, only one data file is open at a time, and closing the stream (preview sampling, a failed run) closes the open file.
- `engine/endpoints.py`: a generic Source on a file connection with `load_method: "indirect"` is lowered to the *same* `csv_source` operator with `list_file`, `source_directory` (both from the data root, i.e. connection folder + the given relative path), `base_directory` (the connection's folder: the boundary) and `on_file_error`. A Direct Source drops every list setting, so its lowered configuration is exactly the M28 one.
- `engine/runner.py`: one change – the run status is *succeeded with warnings* also when an operator sets `run_warning` (an Indirect Source that skipped files).
- Unchanged and still working through the same operator: Data Preview (samples across files), Lookup (reads one CSV), column-type propagation (`engine/types.py` keeps `csv_source`), Router/Joiner/Aggregator etc.
- `engine/lineage/resolver.py`: a Source with a list file shows `<list file> (list of files)` where Direct shows its path.
- `engine/connectors/files.py`: `.lst` and `.list` are offered by the file browser; `inspect_list_file()` (what the list-file window and *Check list* show; reads names and checks existence, never data).

### API
- New: `GET /api/v1/connections/{id}/list-file-check?path=&source_directory=&encoding=` → `{total, usable, blank_lines, entries:[{line,name,ok,message}], truncated}`; 422 with a message for an unusable list file / directory. Same permission and audit as `file-preview`. No other route changed; mapping save/validate/run need no new fields.

### Source transformation UI (`source_ui.js`, `endpoint.js`, `endpoint_ui.js`, `theme.css`, `forms.js`)
- File connections only: a **Loading method** drop-down (*Direct* / *Indirect (File List)*) under the connection. Direct shows the same rows as in M28 (File, File format, Delimiter, Header row). Indirect shows **Source directory** (read-only box + *Select directory…*, empty = the connection's folder), **List file** (box + *Select list file…* + *Check list*), **If a file has a problem** (*Stop the run* / *Skip that file and report it*), then the same File format, Delimiter, Header row and the *Column types* card. Databases and Targets show no loading method.
- The existing selection window is reused with three modes: *file* (unchanged), *list* (shows the names in the list with ✓/✗ and reasons instead of CSV columns) and *folder* (folders only, *Use this folder*). Choosing a connection for an Indirect Source opens the list-file window.
- Switching method removes the settings of the one left, so a node never carries both; Direct is saved as *no* `load_method` (the M28 shape). Changing the connection clears list file and source directory (they belong to the old folder) and keeps the method and policy. Status badge/problem list: *Select a list file.* when missing.
- Canvas summary: `ff_In · list: customer_file_list.txt`. Run statistics have readable labels.

### Configuration persistence
- Direct: `connection`, `path`, existing `delimiter`/`schema`/`encoding` (no new key; a test asserts this).
- Indirect: `connection`, `load_method: "indirect"`, `list_file`, `source_directory` (omitted = connection folder), `on_file_error` (`fail`|`skip`), plus the same `delimiter`/`schema`. All are plain JSON config keys of the saved Source and are restored by the panel on opening.

### Backward compatibility
- No migration: a missing `load_method` means Direct. The Direct lowering test compares the exact M28 configuration; `CsvSource` Direct messages (`line N: …`, `File not found: …`) and batching are unchanged; all 964 Python and 388 UI tests of M28 pass unmodified (no existing test was edited; `render.test.js` only has tests appended).
- Legacy `csv_source` nodes can also be given `load_method: "indirect"` by hand (paths from the data root, boundary = data root); the shipped sample does this.

### Files
**New:** `engine/filelist.py`, `tests/test_indirect_loading.py`, `tests/ui/m29.test.js`, `samples/customer_indirect_load.json`, `samples/source_files/customer_batches/` (`customer_001.csv`, `customer_002.csv` (one bad value on purpose), `customer_003.csv`, `customer_file_list.txt`).
**Modified:** `engine/ops.py`, `engine/endpoints.py`, `engine/runner.py`, `engine/connectors/files.py`, `engine/lineage/resolver.py`, `backend/app/routes_connections.py`, `frontend/js/endpoint.js`, `frontend/js/endpoint_ui.js`, `frontend/js/source_ui.js`, `frontend/js/forms.js` (stat labels), `frontend/css/theme.css` (appended), `tests/ui/render.test.js` (8 tests appended), `README.md`, `NOTES.md`. **Removed:** nothing.

### Tests and results
- `tests/test_indirect_loading.py` – **105 tests**: Direct unchanged (lowering shape, no new keys, delimiter/encoding/schema, legacy node, message format); Indirect single/multiple files and order, blank lines, whitespace, CRLF/BOM/backslashes, relative paths and sub-folders, list file outside the source directory, list file not read as data, header-only file, column types, Direct vs Indirect equality, downstream Filter/Expression/Aggregator over the combined stream, two branches, Data Preview, statistics and per-file counts, reject messages with file names, rejects file, `error_policy: fail` rollback, **large total (execution of 121,234 records across 4 files)**, batch size, one open file at a time and release on early close (checked through `/proc/self/fd`), every list-file problem, every file problem (missing, folder, duplicate in different spellings, wildcard, unreadable, binary, no header, duplicate columns), schema mismatches (missing, additional, count, renamed, order, case, delimiter), skip policy, encoding, **path traversal and unauthorised access** (`..`, `..\`, absolute, drive, UNC, NUL, symlinks out of the directory / out of the connection / list-file symlink, boundary enforced by the operator without the lowering, connection at the data root), lowering rules, run-time failures (file changed, removed, bad bytes, whole-run rollback), the pure module, `inspect_list_file`, the shipped sample, lineage.
- `tests/ui/m29.test.js` – 13 pure tests; `tests/ui/render.test.js` – 8 panel tests (selector, Indirect fields, folder and list windows with the list check, Check list, policy and switching back, connection change, databases and Targets show no selector).
- **Results here:** `python3 -m unittest discover -s tests -t .`: **1069 run, 1 failure, 4 skipped** – the failure is the same pre-existing `test_sample_paths` one as in M27/M28 (`samples/orders_json.csv`); the skips are the 3 of M28 plus one that cannot run as root (an unreadable file). `node --test` in `tests/ui`: **409 pass** (M28: 388).
- **Not run here:** the new route `list-file-check` (FastAPI/PostgreSQL are not installed in the build environment; it is only byte-compiled and its logic, `inspect_list_file`, is tested) – run it against a real server before release; the Docker `api_smoke_*` scripts; a real-browser look at the new rows (checked only with the DOM stub). No `api_smoke` script was written for the new route for the same reason.

### Limitations / deferred
- Wildcards (`*.csv`), other manifest formats (JSON/CSV manifests), an explicit sort order of the files, and a "current file name" column are **not** in M29 (extension point: `filelist.build_listing` and `CsvSource._indirect_records`).
- The first usable file defines the columns; there is no way to name the reference columns separately, and different column order or case is refused rather than mapped by name.
- Header handling is as in M28: the first row is always the header; quote and escape characters are not configurable (M28 has none), only delimiter, encoding and column types.
- One encoding setting serves the list file and the data files.
- Validation opens every listed file once to read its header (cap: 10,000 names); a file that changes between validation and the run is caught while reading and stops the run.
- A skipped duplicate counts as "skipped"; loading the same file twice on purpose is not possible.
- Mid-run problems cannot be skipped (see above). The Lookup transformation still reads a single file.

## Version M28: Data Lineage (column-level, end-to-end, static)

**Baseline:** the M27 project. Nothing in M27 was changed except the additions below (nav item, one route, one designer hook, new icons/CSS); no unrelated designer change.
**What it is:** a dedicated page `#/lineage` (left nav, directly below *Run history*). Pick Folder → Mapping → Target instance → Target column (searchable, with datatype) and press **View Lineage**. The server traces that column backwards through the saved mapping (links + transformation metadata). Nothing is executed and nothing is hardcoded: every node, port and edge comes from the mapping spec.

### Components
- `engine/lineage/` (pure Python, no DB):
  - `resolver.py` – `Index` (links, static field lists) and `Builder` (recursive backward trace with memo, cycle stack, depth cap 2500; recursion limit raised during a trace). Handles Source/Target endpoints in table, file and query (override SQL) modes, parameters/variables, several sources/targets/branches.
  - `analyzers.py` – one analyzer per transformation type (source, target, expression incl. variables and legacy outputs, filter, sorter, union, router, remove_null_rows, deduplicate, row_existence, data_validation, surrogate_key, hash_key, aggregator, window, pivot, unpivot, flatten, joiner, lookup) and a `generic` fallback for any other/future type (marked as an assumption, so the result is *partial*, never invented).
  - `expr_deps.py` – expression dependency parser (uses the engine's own expression parser; token scan fallback marked approximate) and display tokens.
  - `sql_deps.py` – SQL dependency parser for override queries: aliases, joins, WHERE/GROUP BY/HAVING, CTEs, subqueries, UNION (positional), CASE/CAST/window/aggregates, `*`; unparsable or ambiguous parts are reported as unresolved.
  - `graph.py` – builds the lineage graph, propagates datatypes, computes status bottom-up, separates *value* from *context* dependencies (join keys, filters, group-by…), layers (longest path), steps, source columns, problems.
  - `explain.py` – plain-language explanation. `__init__.py` – `trace_column(...)`, `targets_of(...)`, LRU cache (128) keyed by a SHA-256 fingerprint of the spec + known schemas; the response carries `cache:{hit,key,version}`.
- `backend/app/routes_lineage.py` (registered in `main.py`).
- `frontend/js/lineage_logic.js` (pure: indexes, up/downstream highlight, layout, zoom maths, expression tokens, detailed rows/CSV, selection validation), `lineage_graph.js` (SVG renderer: pan, wheel/button zoom, fit, expand/collapse, port-level highlighting, double-click opens the designer), `lineage.js` (the page). CSS: `lin-*` / `lg-*` classes appended to `theme.css` (no inline styles). `components.js`: `lineage`, `download` icons. `app.js`: route + nav item. `designer.js`: `#/mapping/<id>?node=<node>` selects that node.

### API (permission `asset.read`)
- `GET /api/v1/lineage/catalog?workspace_id=` → `{places:[{key,project_id,project_name,folder_id,name,path,depth,mappings:[{id,name,latest_revision}]}]}` (folders with their hierarchy).
- `GET /api/v1/mappings/{id}/lineage/targets?revision=&live=` → `{mapping, targets:[{node,type,type_label,columns:[{name,source,datatype}],...}], live}`.
- `POST /api/v1/mappings/{id}/lineage` `{target_node,target_column,revision?,live}` → lineage object + `mapping`, `live`. Invalid metadata (unknown target/column) → 422. `live:true` additionally uses the engine's analysis of the connections' column lists and needs `asset.write`.

### Data structures (lineage object)
`version, status (resolved|partial|unresolved), target{node,column,datatype,...}, nodes[{id,kind(source|sql|table|lookup_source|transformation|target|parameter|system|unresolved),type,name,designer_node,props,status,layer,context_only,ports[{id "o:<out>:<col>" / "i:<in>:<col>",dir,name,datatype,kind(direct|renamed|derived|calculated|conditional|aggregated|lookup|joined|constant|system|…),expression,deps[{port,role}],origin,status,assumed,unresolved,on_value_path,selected,physical}]}], edges[{id,from_node,from_port,to_node,to_port,role,context}], steps[], source_columns[], problems[], assumptions[], warnings[], stats, explanation[], cache`.
Status rule: an assumption caps a port at *partial*; any unresolved dependency on the value path makes the result *unresolved* or *partial* (only what is truly unknown is reported as such).

### UI
Top selection strip (as in the reference), *Column Lineage* card with Graph / Detailed lineage switch (selection is kept), *Show context* toggle (filters, join keys…), zoom in/out, Fit to Screen, Expand/Collapse All; below: **Lineage Steps**, **Transformation Details** (Overview / Expression with syntax + dependency highlighting / Configuration / Dependencies) and **Selected Column Summary** (origin, status, source columns involved, logic explanation). Detailed view: Step, Instance, Type, Input, Output, Expression/condition, Upstream, Source/target info; filter, order toggle, CSV export.

### Tests
- `tests/test_lineage.py` – 44 tests on real spec JSON (all transformation types, SQL override cases, cycles, 600-deep chain, cache invalidation, samples).
- `tests/ui/m28.test.js` (+ `tests/ui/fixtures/lineage_orders.json`, real engine output) – logic, graph and page tests with a fake API.
- Results here: `python3 -m unittest discover -s tests -t .` 964 run, 1 failure, 3 skipped – the failure is the same pre-existing `test_sample_paths` one as in M27 (`samples/orders_json.csv`). `node --test` in `tests/ui`: 388 pass. A real-browser (Playwright) render of the page with a stubbed API was checked visually.
- **Not run here:** `routes_lineage.py` (FastAPI/Postgres are not installed in the build environment; it is only syntax-checked) – run the API against a real server before release. No `api_smoke_lineage.py` was written for the same reason.

### Limitations / assumptions
- Static only: column lists of files/tables come from the mapping (schemas, target fields); without them (e.g. a Joiner whose inputs have unknown columns) the engine **assumes** a side and marks the result *partial* with the reason. `live` mode narrows this.
- Override SQL: a hand-written parser (no external SQL library); dialect-specific syntax it cannot parse is reported unresolved, not guessed. Stored procedures / custom SQL steps use the generic fallback.
- Sample check: 24 of 26 target columns in `samples/*.json` resolve fully; the 2 in `orders_report.json` (Joiner without column lists) are *partial* by design.
- Graph shows only the relevant path by default; "+N more columns" expands a card. Very wide mappings are fit-to-screen (zoom to read).
- The lineage cache is per process (not shared between workers). Version string of the app (`0.6.0`) is unchanged; M-versions are tracked in README/NOTES as before.

## Version M27: transformation icons, alphabetical palette, Source properties redesign

**Baseline:** the uploaded project (`dataflowx-main`, referred to as M26). M27 was built in a separate copy (`dataflowx-m27`); the M26 folder was not modified.
**Scope:** browser UI only (`frontend/`) and its tests. No change to `engine/`, `backend/`, `db/`, the API or the spec format, so saved mappings, execution and API contracts are exactly as in M26.

> Housekeeping: the uploaded project had no `NOTES.md` (this file is new), and the README's newest version section is M24. M25 and M26 are therefore not described anywhere in the upload, and nothing is claimed about them here.

### 1. Transformation icons
- New `frontend/js/node_icons.js` is the single place that says what each node type looks like (`NODE_LOOK`: colour + icon name), with `lookOf()` and `nodeIcon()`.
- 15 new glyphs were added to the existing hand-drawn icon table in `components.js` (no icon library, no new dependency): `target, fx, layers, union, split, appWindow, pivot, unpivot, braces, book, searchCheck, emptySet, hash, key, shieldCheck`. `hasIcon()` was added for tests. (`layers` is drawn but not used by any node yet.)
- Every offered transformation has its own icon (20 of 20, none shared): Source (database), Target (bullseye), Aggregator (Σ), Data Validation (shield + check), Deduplicate (two copies), Expression (f x), Filter (funnel), Flatten / Explode ({ }), Hash Key (#), Joiner (overlapping circles), Lookup (book), Pivot / Unpivot (elbow arrows, opposite directions), Remove Null Rows (∅), Router (split arrows), Row Existence (magnifier + check), Sorter (arrows), Surrogate Key (key), Union (∪), Window (app window).
- Legacy nodes that still open in old mappings (`csv_/pg_/mysql_` source/target) use the Source / Target look. Unknown future types fall back to their group's look.
- Where it appears: palette (left pane, before each name), canvas nodes, the Properties header, and the Data Preview header. All use the same tinted 24 px tile (30 px in the Properties header) via `.nodeicon` in `theme.css`.
- Canvas nodes previously used `TYPE_LOOK` inside `designer.js` (several types shared an icon, Flatten had none); that table was removed in favour of `node_icons.js`.

### 2. Alphabetical palette
- `paletteTypes(group)` in `model.js` returns the offered types of a group sorted A–Z by displayed name (case-insensitive, numeric-aware, ties broken by type id). The designer builds the palette from it, so a transformation added to `NODE_TYPES` later sorts itself in.
- Only the order changed: names, groups, ids, defaults, ports and execution are the same objects as before. Legacy nodes are still hidden.
- Palette entries are click-to-add buttons (`data-add`) – that behaviour is unchanged. M26 has no drag-and-drop from the palette and no palette search box, so there was nothing to preserve there and none was added.

### 3. Source properties
- New `frontend/js/source_ui.js`, used only for the standard **Source** node. Target and the Lookup source keep the existing block (`endpointSection`), unchanged.
- Layout: a one-line intro with a **Configured / Needs configuration** status, then
  - **Connection settings** card: Connection (drop-down) + **Test**; for files: File (read-only box + *Select / Change file…*), File format, Delimiter, Header row; for databases: Table or SQL query (read-only box + *Select / Change table or query…*).
  - **Column types** card (files only, marked *optional*): the existing column-type editor.
  - Missing items are still listed in the existing red problem list.
- Same behaviour as before: choosing a connection opens the same file / table / query selection window; file browsing, preview columns, query validation, and the saved config keys (`connection, path, object, query, delimiter, schema`) are unchanged. A test asserts no new keys appear in a saved Source.
- `endpoint_ui.js`: the connection list, drop-down, selection-window opener, description rows and problem list were extracted into `endpointControls()` and are shared by `endpointSection()` (unchanged output) and the new layout, so there is one implementation.
- `forms.js`: the delimiter drop-down and column-types editor of the CSV source were extracted into `csvSourceParts()`; the legacy CSV form and the new Source layout both use it.
- **Test** uses the existing `POST /connections/{id}/test` and shows the result in place; it does not change the mapping.
- Responsive: two cards side by side when there is room, one column below ~760 px, labels stack above fields below 520 px.

**Deliberately not added.** The reference image shows Load Mode, Target Rows, Skip Empty Rows, a Header Row switch and a selectable File Format. M26 supports none of these (the engine always reads the first row as the header, only CSV exists, there is no load-mode setting for sources), so adding them would be controls that do nothing. *File format* and *Header row* are shown read-only ("CSV", "Yes") so the information is visible without implying a setting. An "Advanced Options" section was omitted because there are no advanced options to put in it.

### Files changed
`frontend/js/`: `components.js`, `designer.js`, `endpoint_ui.js`, `forms.js`, `model.js`, `preview.js` (modified); `node_icons.js`, `source_ui.js` (new). `frontend/css/theme.css` (M27 sections appended). `tests/ui/render.test.js` (modified), `tests/ui/m27.test.js` (new). `README.md` (pointer), `NOTES.md` (new).
`tests/ui/render.test.js`: two assertions in the existing Source test were changed because they checked the old layout's text ("Connection none selected", "Connection type …"); they now check the drop-down value, the status badge and the format row. Nothing else in existing tests was altered.

### Tests run
- `node --test tests/ui/*.test.js`: **377 pass, 0 fail** (M26: 361; 16 new – icon coverage and uniqueness, fallbacks, A–Z order incl. a type added later, palette icons before names, header icon, canvas glyphs, Source file/database/empty layouts, delimiter and column-type saving, Test button, older saved Source opening, Target unchanged).
- `python3 -m unittest discover -s tests -t .`: 920 run, 1 failure, 3 skipped – **identical to the M26 baseline**. The failure is `test_sample_paths.test_no_sample_file_is_left_outside_the_two_folders`: `samples/orders_json.csv` exists next to `samples/source_files/orders_json.csv`. It predates M27 and was left alone.
- Visual check in headless Chromium against a mocked API: all 20 transformations drawn on the canvas, palette order and icons, Source panel for file / database table / database query / no connection, at 1400, 820 and 420 px wide; no console errors.

### Known limitations / not done
- Not run: the Docker-backed `api_smoke_*.py` scripts and the real MySQL end-to-end test (they need Docker / a live server). The Source panel was exercised only against mocked API responses, not a live backend.
- Icons are judged for recognisability at 16 px by eye in one browser; Pivot / Unpivot / Router glyphs are the most abstract.
- Target properties were not redesigned (out of scope); they still use the older block, so Source and Target now look different.
- The unused `.dot` palette CSS from M26 was left in `app.css` rather than refactoring unrelated styles.


## In progress (M51): PowerCenter migration core

**Status:** first slice only. M51 as briefed is NOT complete.

**Added:** `engine/migration/{__init__,powercenter,convert}.py`, `tests/test_migration_m51.py`, `tests/fixtures/powercenter/customer.xml`. No existing code, database or API changes.

- Parser: several XML files into one IR (sources, targets, mappings, mapplets, sessions, worklets, workflows, reusable transformations); rejects invalid XML and entity declarations; reports duplicates and missing session/worklet references.
- Converter: Source, pass-through Source Qualifier, Expression, Filter, Target, port renames, linear flows only. Anything else marks the mapping Unsupported and emits no spec.
- Every emitted mapping is "Requires Manual Configuration": file paths are placeholders and load type defaults to append. Original XML metadata is not stored with the spec. Datatypes are not converted.
- The fixture is hand-written and minimal, not a real Repository Manager export.

**Not done:** Router, Joiner, Lookup, Aggregator, Sorter, Rank, Union, Normalizer, Sequence, Stored Procedure, SQL, Java, Update Strategy, Transaction Control; mapplet, session, worklet and workflow conversion; circular dependency detection; `$$` parameters; connections; API; Migration Studio UI; UI tests.

**Tests run:** `python3 -m pytest -q tests`: 2024 passed, 152 skipped, 1 failed (`test_sample_paths`: `orders_json.csv` outside the two sample folders). `python3 -m pytest -q tests/test_migration_m51.py` after adding the execution test: 4 passed. JavaScript UI tests were not run.

M51 gap scanner: `python -m engine.migration.gaps OUT_DIR file.xml ...` (`engine/migration/gaps.py`). Run on 9 user exports; no unit tests yet. Converter result on them: 0 of 440 mapping definitions converted.

M51 step 1 (partial): declared `$$` parameters, SYSDATE/SYSTIMESTAMP -> NOW(), SESSSTARTTIME -> $RUN_START, comment removal. Mapping variables are refused. GET_DATE_PART, REPLACECHR, REPLACESTR and `$$` inside SQL are not done. On the 9 user exports, still 0 of 440 mapping definitions convert.

Decision: the current project migrates sources and targets to PostgreSQL. `engine/migration/ddl.py` generates tables and synthetic rows (412 tables loaded into PostgreSQL 16; no unit tests). Lookup tables with parameterised names are not created. Keeping the original source database is wanted as an option and is not built.

M51 step 2 (partial): parameter file parsing and scope resolution (`params.py`, not yet used by the converter), mapplet inlining with shortcuts (`mapplets.py`), connected Lookup without SQL override or source filter. On the user exports, still 0 of 440 mapping definitions convert.

Migration Studio, first version: `#/migration` page (`frontend/js/migration_page.js`) and analyze/convert API (`backend/app/routes_migration.py`). XML only; parameter file upload, object tree, comparison and report export are not built.

Migration Studio additions: linear unconditional workflows of sessions become DataFlowX sessions and a workflow (`engine/migration/workflows.py`); parameter files fill parameterised lookup table names; CSV row comparison and report download in the page. Not built: history, mode/version options, zoomable diagram, scripts and stored procedures, conditional or branching workflows.
