# DataFlowX (working name)

IICS-inspired visual ETL platform. Runs on Linux (free). Design document: see `docs/`.


**M51 (in progress):** PowerCenter XML to mapping conversion core, engine only, no UI or API yet. See [NOTES.md](NOTES.md#in-progress-m51-powercenter-migration-core).

**Latest Release: M52** (PowerCenter Migration Studio, partial)

**Current version: M52** (Migration Studio). Previous: M50 (Mapplets). Previous: M48 (File Watcher, Wait for File and File Exists; see [File orchestration components](#file-orchestration-components-m48)). Previous: M47 (Shell / Command Task and Python Task for workflows; see [Workflow orchestration](#workflow-orchestration-m48)). Previous: M46 (Database SQL Editor and File Explorer; see [SQL Editor and File Explorer](#sql-editor-and-file-explorer-m46)). Previous: M45 (AI Agent: build mappings, sessions and workflows from plain language; see [docs/AI_BUILDER.md](docs/AI_BUILDER.md)). Previous: M44 (Workflow orchestration: a Workflow Designer and execution engine with sixteen control-flow components; see [Workflow orchestration](#workflow-orchestration-m48)). Detailed, milestone-level technical history (what was built, files, tests, limits) is in [NOTES.md](NOTES.md); this README is the overview of what exists now.

## What's new in M52

Migration Studio assesses PowerCenter XML and converts simple mappings and linear workflows. Most complex mappings are not supported yet.

Notes: [Version M52](NOTES.md#version-m52-migration-studio-powercenter-first-release).

## What's new in M50

Notes: [Version M50](NOTES.md#version-m50-mapplets).

**Mapplets:** reusable groups of transformations.

- Build them in a visual designer and add them to mappings from the palette, with independent instances, parameters and pinned versions.
- Dependency-checked delete, lineage through the internal logic, and data preview.
- Upgrade: `./db/migrate.sh` (adds `017_mapplets`), then restart the backend.
- Not yet verified against PostgreSQL. Sample: `samples/m50_mapplet_customer_test.json`.

## What's new in M48

Three new workflow steps under **File Management**:

- **File Watcher:** watches a folder and starts a workflow run for each matching file that has finished arriving.
- **Wait for File:** pauses the current run until an expected file is ready, with timeout handling.
- **File Exists:** checks once and takes the True or False path.

Upgrade: `./db/migrate.sh` (adds `016_file_orchestration`), then `docker compose up -d --build backend` (installs `watchdog`). Verified on Linux; **not** verified inside Docker, on Windows / WSL2 or on network mounts. Full record: [NOTES.md](NOTES.md#version-m48-file-orchestration-components).

## File orchestration components (M48)

| | File Watcher | Wait for File | File Exists |
|---|---|---|---|
| Use it when | files arrive at unpredictable times and each should start processing | a run is under way and needs a file that is not there yet | the run should branch on whether a file is there now |
| How it runs | monitors in the background once **Start monitoring** is pressed | the run is suspended and re-checks on an interval, holding no worker | one immediate check |
| Starts a new run | yes | no | no |
| Result | file metadata for the triggered run | file metadata, wait duration and status | True / False and file metadata |
| Time limit | optional maximum monitoring duration | optional timeout (up to 7 days): fail, continue, or take the Timeout path | none |

- **Using File Watcher:** connect it directly after Start, save, **Publish**, then press **Start monitoring** in its properties. The published version is what runs; after publishing again, stop and start monitoring. **Run** does not work for such a workflow, because no file has arrived.
- **Paths:** all three read only inside the server's data folder, directly or through a *file* connection. A permission error is reported as an error, never as "file missing".
- **Not included:** notification sending (DataFlowX has no notification service: put your own step on the Timeout or False path), remote file systems (SFTP, S3), and passing the detected file path into a Run Session.
- **Test mappings** (New workflow > *Sample: ...*): [M48_TEST_FILE_WATCHER](samples/m48_test_file_watcher.json), [M48_TEST_WAIT_FOR_FILE](samples/m48_test_wait_for_file.json), [M48_TEST_FILE_EXISTS](samples/m48_test_file_exists.json), [M48_TEST_COMBINED_FILE_ORCHESTRATION](samples/m48_test_combined_file_orchestration.json). Fixtures: `samples/source_files/m48/`. The target-loading step of the combined mapping needs a session of your own project; `tests/api_smoke_workflows_m48.py` creates one and runs all four.

## What was new in M47

- **Shell / Command Task:** approved commands (no shell), approved script files or, where allowed, inline shell scripts.
- **Python Task:** code editor with syntax highlighting, or approved script files; workflow inputs in, return values out.
- **Controlled execution:** off until an administrator sets an allowlist; sandboxed (unprivileged user, Landlock, seccomp, limits, no network); new permissions `task.execute` and `task.output.view`; audited.
- **Monitoring:** every attempt with status, times, exit code, retry count, stdout and stderr, in the Run tab and Run history.

Upgrade: `./db/migrate.sh` (adds `015_script_tasks`), then `docker compose up -d --build backend`. To enable the tasks follow [docs/SCRIPT_TASKS.md](docs/SCRIPT_TASKS.md). Verified on Linux; **not** verified inside Docker or on Windows / WSL2. Details: [NOTES.md](NOTES.md#version-m47-shell--command-task-and-python-task).

## What was new in M46

- **SQL Editor:** query PostgreSQL and MySQL through your existing connections: database explorer, tabs, results, history, saved scripts.
- **File Explorer:** browse, edit, upload and download files in the server's workspace folder without a terminal.

Upgrade: `./db/migrate.sh`, then `docker compose up -d --build backend`. Details: [NOTES.md](NOTES.md#version-m46-database-sql-editor--file-explorer).

## What was new in M45

- **AI Agent > Builder:** describe what you need, review the design, press Build. Needs an AI provider configured on the server.
- Analyser and Fixer are placeholders for later releases.

No migration. Set the provider as in [docs/AI_BUILDER.md](docs/AI_BUILDER.md), then `docker compose up -d --build backend`.

## What was new in M44

- Parallel Paths, Switch, Decision, For Each, While and Until show their outputs on the right, with names; the step grows with the number of branches.
- Go To / Jump To: choose a target from the list and the connection is drawn for you.
- Run Session: **Choose a Published Session** browses folders, then sessions whose mapping is published.
- **Documentation** in the sidebar shows this README and the release notes.

No migration. Upgrade with `docker compose up -d --build backend`. Details: [NOTES.md](NOTES.md#version-m44-workflow-canvas-layout-go-to-connections-and-session-selector).

## Workflow orchestration (M48)

| Capability | Status |
|---|---|
| Shell / Command Task (approved commands, scripts, inline shell by policy) | Implemented and tested on Linux; disabled by default |
| Python Task (inline code or approved file, inputs, outputs, interpreter choice) | Implemented and tested on Linux; disabled by default |
| Required Python libraries | Checked against an allowlist; never installed |
| Sandbox (Landlock, seccomp, unprivileged user, limits) | Process isolation in the backend container; no separate runner; Docker / WSL2 not verified |
| Script task executions and output in Run tab and Run history | Implemented; output appears when the task ends |
| Designer, branches, parallel paths, loops, error handling | Implemented |
| Publishing and version history | Implemented |
| Restart from start / from failed step, recovery | Implemented (see limitations) |
| Call Workflow (nested workflows) | Implemented; published workflows of the same project |
| Folder-based selector for published workflows | Implemented |
| Workflow runs and their status in Run history | Implemented; latest 50 |
| Stop (called Cancel before M43) | Implemented; a running mapping or script finishes first |
| Terminate | Partial: kills a running script (M47) but cannot interrupt a running mapping |
| For Each over records | Delimited files only; database queries not supported |
| File triggers (File Watcher), Wait for File, File Exists | Implemented (M48); see above |
| Time-based scheduling, pause | Not implemented |

- **Call Workflow:** press **Choose a Published Workflow**, browse the project's folders, pick a workflow and "Latest published" or a fixed version. Drafts are not listed. The parent waits for the child (unless told not to), receives its outputs and fails if the child fails.
- **Stop:** on the Run tab. The run shows **Stopping** while running work finishes, then **Stopped**. Children the run waits for are stopped too.
- **Run history:** **Workflow runs** lists Pending, Running, Waiting, Stopping, Stopped, Succeeded, With warnings, Failed, Cancelled, Aborted and Terminated runs with duration, execution ID and failure reason; a name opens the run and its log.
- **Icons:** every component has its own icon in the palette, canvas and properties.
- **Test workflow:** [samples/m43_orchestration_test.json](samples/m43_orchestration_test.json) with [samples/m43_child_test.json](samples/m43_child_test.json).

- **Script tasks:** [docs/SCRIPT_TASKS.md](docs/SCRIPT_TASKS.md), sample [samples/m47_shell_python_integration_test.json](samples/m47_shell_python_integration_test.json) (also under New workflow as *Sample: M47 Shell and Python Test*). A failure path is a **Catch Error** scoped to the task.

**Upgrading from M42:** no migration; `docker compose up -d --build backend`.

**Upgrading from M41:** run `./db/migrate.sh` (adds `013_workflow_m42`), then `docker compose up -d --build backend`. Details: `docs/WORKFLOWS.md` and `NOTES.md`.

## SQL Editor and File Explorer (M46)

| Feature | Status |
|---|---|
| SQL Editor, PostgreSQL and MySQL support (DQL, DML, DDL, transactions, cancel) | Implemented and tested |
| Database Explorer with context menus and object properties | Implemented and tested |
| Query Results (sort, pages, copy, CSV/JSON export) and History, saved scripts | Implemented and tested; pages come from fetched rows (at most 50,000) |
| Edit Data | Partial: generates an UPDATE script, no editable grid |
| File Explorer (folders, create, rename, copy, move, delete, upload, download, search) | Implemented and tested |
| Integrated File Editor (tabs, CSV and Markdown preview, JSON and XML checks) | Implemented and tested; formatting for JSON only |

Who can use it: `org_admin` and `designer`. **Before using it on a shared server:** workspace files are not separated by organisation (set `DFX_WORKSPACE_ORG_IDS`), and SQL runs with the connection's database rights (use a least-privilege user). Testing status and limits are in [NOTES.md](NOTES.md#version-m46-database-sql-editor--file-explorer). Sample: [m46_sql_editor_file_explorer_validation.json](samples/m46_sql_editor_file_explorer_validation.json).

## Milestone index

One row per milestone documented in `NOTES.md`. Older milestones (M9 to M26) have their own sections further down in this README. Keep this table, the line "Current version" above and `NOTES.md` in step: `tests/test_docs_sync.py` fails when they drift.

| Milestone | What it added | Details |
|---|---|---|
| M52 | **Migration Studio**: PowerCenter import, partial | [NOTES.md](NOTES.md#version-m52-migration-studio-powercenter-first-release) |
| M50 | **Mapplets**: reusable transformation logic, designer, versions, lineage | [NOTES.md](NOTES.md#version-m50-mapplets), sample `samples/m50_mapplet_customer_test.json` |
| M48 | **File Watcher, Wait for File, File Exists**: file-triggered runs, suspended file waits, file checks | [NOTES.md](NOTES.md#version-m48-file-orchestration-components), samples `samples/m48_test_*.json` |
| M47 | **Shell / Command Task and Python Task**: sandboxed script execution in workflows, allowlist policy, monitoring | [NOTES.md](NOTES.md#version-m47-shell--command-task-and-python-task), [docs/SCRIPT_TASKS.md](docs/SCRIPT_TASKS.md), sample `samples/m47_shell_python_integration_test.json` |
| M46 | **SQL Editor and File Explorer** for PostgreSQL, MySQL and workspace files | [NOTES.md](NOTES.md#version-m46-database-sql-editor--file-explorer), sample `samples/m46_sql_editor_file_explorer_validation.json` |
| M45 | **AI Agent: Builder**: natural language to mappings, sessions and workflows, with preview and approval | [NOTES.md](NOTES.md#version-m45-ai-agent-platform-builder-module), [docs/AI_BUILDER.md](docs/AI_BUILDER.md) |
| M44 | **Workflow canvas layout**: right-side branch outputs, Go To connections, published session selector, Documentation page | [NOTES.md](NOTES.md#version-m44-workflow-canvas-layout-go-to-connections-and-session-selector), sample `samples/m44_orchestration_test.json` |
| M43 | **Workflow orchestration enhancements**: Stop, component icons, workflow runs in Run history, folder-based published workflow selector | [NOTES.md](NOTES.md#version-m43-workflow-orchestration-enhancements), samples `samples/m43_orchestration_test.json`, `samples/m43_child_test.json` |
| M42 | Workflow publishing, restart and recovery, Call Workflow, Cancel / Terminate | [NOTES.md](NOTES.md#m42--workflow-orchestration-enhancements) |
| M41 | **Workflow orchestration**: Workflow Designer, background execution engine, 16 control-flow components, validation, error handling, three test workflows | [NOTES.md](NOTES.md#version-m41-workflow-orchestration-components), [docs/WORKFLOWS.md](docs/WORKFLOWS.md), sample `samples/m41_orchestration_integration_test.json` |
| M40 | **Normalizer UI/UX redesign**: header with a confirmed Delete above the tabs; collapsible General, Input fields, Repeating groups, Output fields and Processing options; problems shown in their section; output fields with group and source columns; fixes for lost focus, duplicate occurrence numbers and a stuck kept-field error; test mapping `M40_Normalizer_Test_Mapping` | [NOTES.md](NOTES.md#version-m40-normalizer-uiux-redesign), [docs/NORMALIZER_TRANSFORMATION.md](docs/NORMALIZER_TRANSFORMATION.md), sample `samples/m40_normalizer_test_mapping.json` |
| M39 | **UI/UX refinements and project folder deletion with privilege-based access** (Log out / back link sizing, Window panel alignment, Router default group last) | [NOTES.md](NOTES.md#version-m39-ui-refinements-and-project-folder-deletion) |
| M38 | **Stored Procedure transformation**: calls a database stored procedure or function once per record on its own connection; IN / OUT / INOUT / RETURN parameters bound safely, values from fields, expressions or constants; result sets (PostgreSQL table functions, MySQL / MariaDB procedures); browse schemas and procedures, read parameter metadata, detect result sets with a rolled-back test call; four transaction modes, timeout, retries, reject or fail on error, safe parameter logging; test mapping `M38_Stored_Procedure_Test_*`. Tested on PostgreSQL 16 and MariaDB 10.11; Oracle and SQL Server are not supported | [NOTES.md](NOTES.md#version-m38-stored-procedure-transformation), [docs/STORED_PROCEDURE.md](docs/STORED_PROCEDURE.md) |
| M37 | **Sequence Generator transformation**: unique sequential numbers (`NEXTVAL`, `CURRVAL`) for every record; start value, increment (negative allowed), optional end value, cycle or `SEQUENCE_EXHAUSTED` error, SMALLINT / INTEGER / BIGINT / DECIMAL; scope `execution` (restart every run, continue across batches) or `persistent` (named sequence that continues between runs, safe for concurrent runs); design-time validation; own properties panel with saved settings, last-run values and stored position kept apart; test mapping `M37_Sequence_Generator_Test`. The engine has no partitions yet: values are unique and ordered inside a run, the allocator is tested for concurrent use | [NOTES.md](NOTES.md#version-m37-sequence-generator-transformation), [docs/SEQUENCE_GENERATOR.md](docs/SEQUENCE_GENERATOR.md) |
| M36 | **Normalizer transformation**: repeating columns / groups of columns become rows; several groups sequential or aligned (never a Cartesian product); NULL / empty handling; occurrence numbers; datatype conversion with rejects | [NOTES.md](NOTES.md#version-m36-normalizer-transformation), [docs/NORMALIZER_TRANSFORMATION.md](docs/NORMALIZER_TRANSFORMATION.md), sample `samples/m36_normalizer_test_mapping.json` |
| M35 | **Masking transformation**: eight irreversible masking techniques per column, conditions, deterministic (keyed) or secure-random mode, no original values in logs / rejects / previews | [NOTES.md](NOTES.md#version-m35-masking-transformation), sample `samples/m35_masking_transformation_test.json` |
| M34 | Transaction Control transformation (commit / rollback decided row by row for database targets) | [NOTES.md](NOTES.md#version-m34-transaction-control-transformation), sample `samples/m34_tc_transaction_control_test.json` |
| M33 | Web Service transformation (REST call per row, values from the JSON answer added to the row) | [NOTES.md](NOTES.md#version-m33-web-service-transformation), [docs/WEB_SERVICE_TRANSFORMATION.md](docs/WEB_SERVICE_TRANSFORMATION.md), sample `samples/m33_webservice_transformation_test.json` |
| M32 | Rank transformation (rank per partition, Top N / Bottom N) | [NOTES.md](NOTES.md#version-m32-rank-transformation), sample `samples/m32_rank_transformation_test.json` |
| M31 | SQL transformation (the user's own read-only SELECT inside a mapping) | [NOTES.md](NOTES.md#version-m31-sql-transformation), [docs/SQL_TRANSFORMATION.md](docs/SQL_TRANSFORMATION.md) |
| M30 | Lookup transformation properties workspace | [NOTES.md](NOTES.md#version-m30-lookup-transformation-properties-workspace) |
| M29 | Direct and Indirect (file list) flat file loading | [NOTES.md](NOTES.md#version-m29-direct-and-indirect-file-list-flat-file-loading), README section below |
| M28 | Data Lineage (column-level, end-to-end, static) | [NOTES.md](NOTES.md#version-m28-data-lineage-column-level-end-to-end-static), README section below |
| M27 | Transformation icons, alphabetical palette, Source properties redesign | [NOTES.md](NOTES.md#version-m27-transformation-icons-alphabetical-palette-source-properties-redesign), README section below |

## Workflow orchestration (M41)

Projects now have **Workflows**: graphs that control what runs, in what order, and what happens when something fails. A background worker inside the backend executes them; waiting runs are stored in the database and survive a restart. Full reference: [docs/WORKFLOWS.md](docs/WORKFLOWS.md).

**Upgrading from M40:** run `./db/migrate.sh` (adds migration `012_workflows`; existing tables are unchanged), then `docker compose up -d --build backend`.

| Category | Component | What it does |
|---|---|---|
| Workflow Lifecycle | Start | Single entry point; initialises parameters and variables |
| | End | Successful completion; records outputs |
| Conditional Routing | Decision / If-Else | True or False path from a condition |
| | Switch / Case | One of several paths, with a default |
| Parallel Execution | Parallel Paths | 2 to 10 branches at the same time, fail fast or wait for all |
| | Merge / Join | Waits for all branches or continues on the first |
| Looping and Iteration | For Each | Files, records, tables, lists or arrays; sequential or parallel |
| | While | Repeats while a condition is true, with a maximum |
| | Until | Repeats until a condition becomes true, with a maximum |
| | Break | Leaves the nearest loop |
| | Continue | Skips to the next iteration |
| Execution Control | Wait / Delay | Seconds, minutes or hours without holding a worker |
| | Jump / Go To | Forward or back to a step, with loop protection |
| | Terminate / Abort | Ends the run with a chosen status and reason |
| Error Handling | Throw Error | Raises an error with a code and a dynamic message |
| | Catch Error | Handles errors by scope and code; resume, stop the path, or fail |

**File Management** (M48): **File Watcher**, **Wait for File** and **File Exists**; see [File orchestration components](#file-orchestration-components-m48).

Supporting steps under Activities: **Set Variable**, **Run Session** (runs a session's published mapping, with retries) since M42, **Call Workflow** (runs a published workflow) and, since M47, **Shell / Command Task** and **Python Task** (run approved commands, scripts and Python in a sandbox; see [docs/SCRIPT_TASKS.md](docs/SCRIPT_TASKS.md)).

- **Designer:** searchable, collapsible palette; drag and drop; connectors; loop and error-handler boundaries; distinct line styles for True / False, cases, parallel, loop, error and termination paths; zoom, pan, tidy layout; grouped properties; validation that jumps to the step; run status on the canvas, errors, outputs and log.
- **Engine:** validation before every run, concurrent branches and iterations, deterministic joins, iteration and jump limits, variables with loop and handler scope, cancellation, retry, recovery after a restart.
- **Error handling:** handled and unhandled errors are told apart; a run with handled errors ends `succeeded_with_warnings`.
- **Test workflows:** the *DataFlowX Orchestration Integration Test*, an abort test and a failure test, under New workflow; expected results in [docs/WORKFLOWS.md](docs/WORKFLOWS.md#test-workflows).
- **Testing:** `python3 -m pytest tests/test_workflow_engine.py`, `node --test tests/ui/workflow_designer.test.js`, and against a running stack `python3 tests/api_smoke_workflows.py`.
- **Not included:** time-based scheduling (file triggers arrived in M48), interrupting a mapping that is already running (a script task can be terminated). (Publishing, restart and child workflows were added in M42.)

## Transformation inventory

Every transformation in the designer palette (`frontend/js/model.js`, alphabetical in the palette). `tests/test_docs_sync.py` checks that this list contains every palette transformation.

| Type | Palette name | Since |
|---|---|---|
| `aggregator` | Aggregator | early |
| `data_validation` | Data Validation | M16 |
| `deduplicate` | Deduplicate | M17 |
| `expression` | Expression | early |
| `filter` | Filter | early |
| `flatten` | Flatten / Explode | M18 |
| `hash_key` | Hash Key | M13 |
| `joiner` | Joiner | early |
| `lookup` | Lookup | M21 (workspace M30) |
| `masking` | Masking | M35 |
| `normalizer` | Normalizer | M36 |
| `pivot` | Pivot | M14 |
| `rank` | Rank | M32 |
| `remove_null_rows` | Remove Null Rows | M13 |
| `router` | Router | M21 |
| `row_existence` | Row Existence | M17 |
| `sequence_generator` | Sequence Generator | M37 |
| `sorter` | Sorter | early |
| `sql_transform` | SQL Transformation | M31 |
| `stored_procedure` | **Stored Procedure** | **M38** |
| `surrogate_key` | Surrogate Key | M13 |
| `transaction_control` | Transaction Control | M34 |
| `union` | Union | early |
| `unpivot` | Unpivot | M14 |
| `web_service` | Web Service | M33 |
| `window` | Window | M21 |

Sources and targets: the standard Source and Target (M22) plus the legacy CSV / PostgreSQL / MySQL nodes, which are not offered in the palette.

### M40 Normalizer panel in short
The Normalizer's properties were redesigned; **what the transformation does and how it is saved did not change** (no engine, API or schema change). The header (title and **Delete**, which now asks first) sits above the Properties / Data Preview / Mapping / Results tabs. Collapsible sections: **General** (name, checked while typing; description), **Input fields** (keep, datatype, use; kept fields that no longer arrive can be removed), **Repeating groups** (enable, name, output field, datatype, identifier; columns with occurrence numbers, move and remove; removing a group that has columns asks first), **Output fields** (order, name, datatype, kind, group, source columns; occurrence / group / source field names) and **Processing options** (input data handling and record processing). Moving a row does not change the output order, which follows the occurrence numbers; the panel says so and offers **Number by row order**. Fixed: typing lost the focus, adding a column after removing one repeated an occurrence number, and a kept field that became repeating left an error nothing could clear. Test mapping **M40_Normalizer_Test_Mapping** (`samples/m40_normalizer_test_mapping.json`, 13 scenarios, also a starter template); tests `tests/test_normalizer_m40.py`, `tests/ui/m40.test.js`, browser check `tests/browser/m40_ui.mjs`.

### M38 Stored Procedure in short
Calls a database **stored procedure or function** once for every incoming record and adds what comes back to the record. **Implemented and tested:** PostgreSQL (procedures with `CALL`, functions with a return value, OUT values and table results, overloads, named binding, procedures that `COMMIT` in `autocommit` mode) and MySQL / MariaDB (procedures with IN / OUT / INOUT, a result set, several result sets, functions); IN, OUT, INOUT and RETURN parameters; values from incoming fields, expressions or constants with NULL falling back to a default value; values are bound as parameters (never pasted into a statement), names are checked plain names; result sets exposed as output columns (one output record per result row, empty set kept or dropped); browsing of schemas and procedures, parameter metadata read from the database (a refresh keeps the mappings you made), result-set detection with a rolled-back test call where the database does not publish it; a metadata check that finds a missing or changed procedure before the first call; timeout, retries for deadlocks, fail or reject on error, four transaction modes (`commit_each_call`, `commit_at_end`, `rollback_at_end`, `autocommit`) on the procedure's own connection (independent of the targets' transactions and of Transaction Control), parameter logging that never shows passwords or sensitive values; Data Preview runs the procedure in a rolled-back transaction (or skips it). Own panel with seven cards and a parameter grid. Test mappings: **M38_Stored_Procedure_Test_PostgreSQL** and **M38_Stored_Procedure_Test_MySQL** (`samples/m38_stored_procedure_test_*.json`, also starter templates; database scripts in `samples/sql/`). **Database compatibility is stated honestly:** tested on **PostgreSQL 16** and **MariaDB 10.11** (through the MySQL connector; MySQL 8 itself was not available); **Oracle and SQL Server are not supported** because DataFlowX has no connector for them. **Limitations:** one call per record; a PostgreSQL procedure cannot return rows (use a function); MySQL result columns need the test call or a manual declaration; `autocommit` cannot be undone; `commit_at_end` commits after the targets. Details: [docs/STORED_PROCEDURE.md](docs/STORED_PROCEDURE.md), "Version M38" in `NOTES.md`. PostgreSQL functions of every shape are discovered and called: `RETURNS TABLE`, `SETOF` a table, a composite row, `SETOF record` with OUT parameters, scalars, OUT / INOUT, overloads; a `schema.name` typed in the Procedure Name box is accepted. Tests: 84 + 112 Python (the 112 need the test databases and are skipped without them), 28 browser-code, 68 real-backend checks, 143 real-browser checks.

### M37 Sequence Generator in short
Gives every incoming record a unique, sequential whole number in two output columns, `NEXTVAL` (advances the sequence) and `CURRVAL` (the current value: the one just issued to the same record; never advances anything; Oracle / PostgreSQL meaning, not Informatica's). **Fully implemented and tested:** start value, increment (negative allowed, 0 refused), optional end value, cycle on / off (off: the run fails with `SEQUENCE_EXHAUSTED` and the targets roll back; on: values repeat by design; cycle needs an end value), data types SMALLINT / INTEGER / BIGINT (default) / DECIMAL(p,0) with overflow detection, sequence name, description, configurable output names; scope **execution** (restarts at the start value in every run and preview, continues across the internal batches of one run) or **persistent** (a named sequence stored in the data root, reserved in locked blocks, continues between runs, never reissues values of a failed run, refuses a changed definition, Data Preview never changes it); design-time validation with specific messages; ports and datatypes visible to later transformations before a run; lineage; Data Preview; a four-card properties panel (General, Sequence configuration, Ports, Sequence information with *saved settings*, *last run* and *stored sequence* kept visibly apart, no runtime numbers before a run). Test mapping: **M37_Sequence_Generator_Test** (`samples/m37_sequence_generator_test.json`, ten scenarios, also a starter template). **Partly implemented / not implemented:** the engine has no partitions or parallel branches, so inside one run values are unique and ordered; the allocator and the persistent store are tested with threads and separate processes (unique always, ordered only per user), but not inside a partitioned mapping; the M41 workflow engine does not reset sequences, so there is no workflow-level reset; persistent state is a file in the data root (one machine / shared file system with `flock`), without a reset button or sequence browser in the designer; designer input is limited to ±9,007,199,254,740,991 (engine and API: full range); the Results tab does not list run warnings (the cycle notice is in the node's last-run block, the API result and the log). Details: [docs/SEQUENCE_GENERATOR.md](docs/SEQUENCE_GENERATOR.md), "Version M37" in `NOTES.md`. Tests: engine 94, browser code 19, real backend 42 checks, real browser 95 checks (results and exact commands in `NOTES.md`).

### M36 Normalizer in short
Turns repeating columns (`PHONE_1, PHONE_2, PHONE_3`) or repeating groups of columns into rows; the other fields are copied to every output row. **Fully implemented:** any number of groups with free names, output fields and occurrence numbers; output datatype `auto` (common type) or chosen (with conversion, bad values reject the record); NULL, empty-text and spaces-only handling; occurrence field with `position` or `sequence` numbering; group-identifier and source-column-name fields; several groups **sequential** (sum of rows) or **aligned** (zipped), never a Cartesian product; design-time validation with readable messages; output fields and datatypes visible to later transformations before a run; properties panel (General, Input fields, Repeating groups, Output fields, Processing options, problems, last-run statistics; redesigned in M40, see above); Data Preview (same operator as the run); lineage; save / reload; sample mapping `M36_Normalizer_Test_Mapping` (six scenarios) also offered as a starter template. **Not implemented:** an enable / disable switch (the engine has none), nested / hierarchical repeating structures (use Flatten / Explode), a Cartesian product of groups. Reference: [docs/NORMALIZER_TRANSFORMATION.md](docs/NORMALIZER_TRANSFORMATION.md).

### M35 Masking in short
Protects sensitive columns while data flows through a mapping. **Irreversible masking, not encryption.** Per column: full, partial, character replacement, random, NULL, constant, format-preserving (phone, email, date, numeric, alphanumeric) and conditional masking (branches with conditions in the normal expression language); optional new output column; NULL / empty / error handling; non-deterministic (OS secure random) or deterministic (keyed HMAC-SHA-256 pseudonymization, key given only as a reference `env:DFX_SECRET_...`). Original values are never written to logs, reject files, run results or the Data Preview input side. Test mapping: **M35_MASKING_TRANSFORMATION_TEST** (`samples/m35_masking_transformation_test.json`, also the starter template "Sample: M35_MASKING_TRANSFORMATION_TEST"); tests `tests/test_masking_m35.py`, `tests/ui/m35.test.js`, `tests/test_docs_sync.py`; real-stack checks `tests/browser/m35_api_check.py` and `tests/browser/m35_ui.mjs`. Details: [NOTES.md](NOTES.md#version-m35-masking-transformation).

## UI redesign (design system, phases 1-3 in progress)

Frontend only: no backend, engine, API, spec-format or authentication change.
- **Tokens**: `:root` at the top of `frontend/css/app.css` (colours, radii, shadows, sizes; the old variable names are aliases). `frontend/css/theme.css` holds typography, the shell, shared components, page layouts and the designer's visual layer.
- **Components**: `frontend/js/components.js` (icons, button, iconButton, statusBadge, breadcrumbs, pageHeader, summaryCard, card, emptyState, loadingState, errorState, searchInput, filterSelect, filterBar, dataTable, pager, tabBar).
- **Shell**: `frontend/js/app.js` (collapsible sidebar with Projects / Connections / Run history, top header with organisation, user and log out). Project sections remain a tab row inside a project.
- **Pages**: login (password toggle), Projects dashboard (summary from real data), Mappings and Sessions lists (search, status filter, paging), Connections (connector cards for the existing types), Run history (date, mapping and status filters), Mapping Designer header, node look, palette and canvas controls.
- Data Preview tab: done, see Version M24. Not done yet: Lineage / Execution tabs and undo-redo in the designer (the features do not exist yet), restyling of every property form, Settings page (no such page exists).

## Version M29: Direct and Indirect (file list) flat file loading

A file Source now has a **Loading method**: *Direct* (one data file, as before) or *Indirect (File List)*: a list file names the data files, which are read as one source. Engine (`engine/filelist.py`, `engine/ops.py`, `engine/endpoints.py`), one new API route, Source panel, tests and sample (`samples/customer_indirect_load.json`). Existing mappings run unchanged. Details, limitations and test results: see `NOTES.md`.

## Version M28: Data Lineage

New left-nav page **Data Lineage** (below Run history): column-level, end-to-end, static lineage from the saved mapping, with a graph and a detailed table view. New engine package `engine/lineage/`, endpoints in `backend/app/routes_lineage.py`. Details, API, data structures, tests and limitations: see `NOTES.md`.

## Version M27: transformation icons, alphabetical palette, Source properties

Every transformation has its own icon (palette, canvas, Properties and Data Preview headers), the left-pane list is A-Z, and the Source properties panel has a compact two-card layout. UI only: engine, backend and saved mappings are unchanged. Details, files changed and test results: see `NOTES.md`.

## Version M24: Transformation Data Preview

**Upgrade.** Nothing to apply: no migration, no change to the spec format or to any existing endpoint. Every saved and published mapping runs as before.

### What you get
A **Data Preview** tab next to *Properties* in the designer's bottom panel, for **every** node (sources, every transformation, targets). It stays open while you click through the nodes.
- **Source**: the rows it reads (and the rows it rejected, with the reason). **Transformation**: *Input* and *Output* side by side. A Joiner shows `left` and `right`, a Union one tab per link, a Router one tab per group, Data Validation `out` / `invalid`, Deduplicate `out` / `duplicates`, Remove Null Rows `out` / `rejected`. **Target**: the rows that reach it and *To be written*, which applies the target's field mapping (renamed or dropped columns).
- Each side has the column names with datatypes, the first 50 rows (empty values show as NULL), a row count, statistics (in / out / rejected / filtered), rejected rows (folded away) and the transformation's own statistics (for example `duplicates_found`).
- **Rows to read** (100 / 500 / 1,000 / 5,000 / 10,000, default 1,000) and **Refresh**. The preview uses the **unsaved draft** on the canvas: nothing has to be saved first. An answer is reused while the mapping is unchanged (moving a node does not count) and fetched again when it changes.

### How it is worked out (`engine/preview.py`, `POST /api/v1/mappings/{id}/preview`)
The real operators and the real settings run over a **sample**: every source delivers its first *N* rows. So the numbers are those of a run **on that sample**; joins, lookups, duplicate checks and totals are computed on the sample only (the screen says so, and names the sources that have more rows: read more rows for a fuller picture). For a source that fits in the sample the preview equals the run (`tests/test_preview.py` compares every target of every sample mapping with the file a real run writes).
- **Read-only.** A target is never started, written or committed; the reject file (`settings.rejects_path`) is never opened; nothing is stored. The only side effect is one audit entry (`mapping.preview`: node, node type, ok, sample size; never the data).
- **Lenient.** The mapping need not be finished. Only the node and what feeds it are checked and run (the engine's `build_plan(..., partial=True)`: no target needed, outputs need no link). Settings problems are reported with the same messages as Validate; problems in an unrelated branch do not matter. Rejected rows are listed whatever `settings.error_policy` says. A target whose own settings are wrong still shows the rows that reach it, with the problem listed.
- **Bounded.** 30 s time limit, at most 200,000 rows held between two nodes (a Flatten or a join can multiply rows), at most 50,000 source rows and 200 rows shown, `max_buffered_rows` capped at 1,000,000.
- **Permission.** `asset.write` (the same as *Run draft* and Validate), because it shows real rows. `operator` and `viewer` get a clear message instead of data. Another organisation's mapping is a 404.
- Delimiters, quoting and column types are honoured exactly as in a run (file Source and Target, connection default delimiter, all presets and custom characters).

### Fixed while testing
- `samples/orders_json.csv` (an identical copy of `samples/source_files/orders_json.csv`) and `samples/data/target_files/out/*` (old outputs) were left over and made `tests/test_sample_paths.py` fail; removed. Nothing referenced them.

Tests: `tests/test_preview.py` (51: every node of every sample, preview = run, read-only, unfinished mappings, sampling, failures and limits, Union / Router / Validation / Dedup ports, delimiters, standard Source / Target), `tests/ui/preview.test.js` (11) and 9 designer tests in `tests/ui/render.test.js`. Live check (needs the running stack): `python3 tests/api_smoke_preview.py`.
Totals: 920 Python tests (`python3 -m unittest discover -s tests -p 'test_*.py'`) and 361 UI tests (`cd tests/ui && node --test`). Not run here: the `api_smoke_*` scripts (they need the Docker stack), the database migrations, and the real PostgreSQL / MySQL paths (no database server in the build environment). Four older UI tests (Data Validation engine messages, the database Source SQL query, MySQL connections) used to fail now and then on a busy machine, because they waited a fixed number of ticks for a designer that re-checks the mapping 500 ms after an edit; they now wait by the clock and for what is shown (8 full runs at once: no failures).

## Version M23: Bug fixes and enhancements (delete options, file delimiters)

**Upgrade.** Apply `db/migrations/010_delete_support.sql` (`./db/migrate.sh`). Nothing else changes in the spec format: every saved and published mapping keeps running as before.

### 1. Delete mappings, sessions and folders
- **Permission `asset.delete`** (new, in the role table): `org_admin` and `designer` have it, `operator` and `viewer` do not. Those two roles are exactly the ones that already had `asset.write`, so nobody who could delete a session before loses that right. The browser asks `GET /api/v1/my-permissions` and only shows Delete where it will be accepted; the server checks the permission on every request regardless.
- **Where**: a **Delete** button on every row of the Mappings and Sessions lists (mappings, sessions and folders), **Delete…** in the designer toolbar, and Delete on the session page. Each one opens the same confirmation window, which first asks the server what depends on the item and offers Delete only when nothing blocks it.
- **Dependency rules** (`GET .../dependencies` gives the same answer the window shows; `DELETE` enforces them again, under a row lock):
  - a **mapping** cannot be deleted while a **session** runs it, or while one of its runs is in progress. The message names the sessions;
  - a **folder** must be **empty** (no subfolders, mappings or sessions). Nothing is deleted behind your back;
  - a **session** can always be deleted; its run history stays.
- **A mapping is deleted softly** (`mappings.deleted_at`). Revisions and published versions are immutable by design and every run points at the revision it executed, so they are kept: the run history of a deleted mapping stays in Run history. A deleted mapping disappears from lists and counts, cannot be opened, saved, published, validated or run, and its name can be used again. It is detached from its folder so the folder can be deleted. There is no undelete screen yet.
- Every delete is written to the audit log (`mapping.delete`, `session.delete`, `folder.delete`).

### 2. File delimiters
- The delimiter box is now a **dropdown** with **Comma, Pipe, Tab, Semicolon, Colon, Caret, Tilde and Custom** (a single character of your choice), on the file **Source**, the file **Target** and the **file connection** (its default). The same list is used in the Lookup's file source.
- **Reading and writing both honour it** (the file Target ignored the delimiter before: it always wrote commas). Values that contain the delimiter, quotes or line breaks are quoted on write and read back unchanged. Appending to an existing file needs the same delimiter (otherwise the run is refused and the file is left as it was).
- A delimiter is stored as the character itself (`"|"`, tab). In a hand-written mapping the names (`"pipe"`, `"tab"`...) and the text `\t` are also understood. A delimiter must be one character; letters and digits, the double quote and line breaks are refused with a message (they occur inside the data or would make the file unreadable). A multi-character delimiter such as `||` is not supported, because Python's `csv` module works with one character.
- **Compatibility**: a node without a delimiter reads as before (the connection's delimiter, else comma) and a Target without a delimiter still writes commas. New file Sources and Targets start with the delimiter of the connection they are attached to.

Tests: `tests/test_delimiters.py` (21: every delimiter for reading and writing, quoting, all preset pairs, append, validation, old mappings unchanged), `tests/ui/delimiters.test.js` (8) and 11 new delete tests in `tests/ui/render.test.js`. `tests/api_smoke_delete.py` checks the delete rules against the running stack (permissions, dependencies, kept history, tenant isolation); it needs migration 010 and was **not run here** (no PostgreSQL in the build environment), and neither was the migration itself.

## Version M22: Standard Source, Target and Connections (built on the M21 code)

Sources, targets and connections now follow the usual ETL-tool workflow. Nothing from M2-M21 was removed.

**Palette.** *Sources* holds one entry, **Source**; *Targets* holds one entry, **Target**. The old CSV / PostgreSQL / MySQL source and target entries
are no longer offered, but those node types still exist: mappings saved earlier open, edit and run exactly as before. Selecting a legacy node shows
**Convert to standard Source / Target** (a database node keeps its connection; a CSV node asks for a file connection whose folder contains the file).

**Source / Target properties.** Choose a **connection** (the list shows each connection's type). Choosing one opens a separate **selection window**:
- *File connection*: browse the connection's folder (sub-folders included), see the file's columns, select it. A **Target** may also type a new file name.
- *Database connection*: pick a schema and a table or view (with the columns shown), or, for a **Source**, the **SQL query** tab: write a SELECT and **Validate** it
  (the engine checks it; it cannot be used until it validates). A Target is always a table; a query cannot be a target.
The properties show the selected connection, its type and the file / table / query. Changing the connection clears the old object (it belonged to the old connection);
the settings of the connection's type (CSV delimiter and column types, load strategy, key columns, data-driven operations, field mapping) appear below.
The same code serves Source and Target (`frontend/js/endpoint.js`, `endpoint_ui.js`).

**How it runs.** A saved mapping holds `{"type": "source", "config": {"connection": "ff_Customer_Data", "path": "source_files/customers.csv"}}` (database: `object` or `query`).
Before a mapping is validated or run, `engine/endpoints.py` turns each such node into the operator that fits its connection's type (`csv_source`, `pg_source`,
`mysql_target`, ...). Every operator, rule and statistic is unchanged. Run statistics name the operator that ran. A new connection type needs an entry in
`engine/connection_types.py` (and `frontend/js/connections.js`, `endpoint.js`) plus its operators.

**Connections page.** **New -> New connection**: first the **connection type** (*Database* or *Files*), then the fields of that type
(database: type PostgreSQL / MySQL, host, port, database, user, SSL mode, password; files: folder under the server's data folder and the default delimiter).
Existing connections can be edited (name and type stay fixed), tested and deleted; file connections have **Browse files**.

**Names.** New connections get a prefix automatically: `db_` for databases, `ff_` for files (`db_PostgreSQL_Prod`, `ff_Orders_Input`). The user types only the rest;
typing the prefix again never duplicates it (`db_db_X`, `DB_X` -> `db_X`), and the server refuses a name without exactly one prefix. Existing connections keep their names
(`demo_pg` still works); the rule applies to new ones.

**Passwords.** The password field is masked and is write-only:
- it is encrypted on the server (Fernet) with `DATAFLOWX_SECRET_KEY` (a key that lives only in the server environment; several comma-separated keys allow rotation) and stored in `connections.secret_enc`;
- no API response, list, audit entry, error message or browser state ever contains it: the API says only `has_password: true`; the edit form shows an empty box ("stored: leave blank to keep it");
  leaving it blank keeps the stored password, typing replaces it, the **Remove the stored password** box deletes it; **Test connection** while editing uses the stored password on the server;
- without `DATAFLOWX_SECRET_KEY` a typed password is refused with a clear message; the earlier `env:DFX_SECRET_...` password reference still works (use one or the other).
Generate a key: `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and put `DATAFLOWX_SECRET_KEY=...` in a `.env` file next to `docker-compose.yml`.

**Upgrade.** Apply `db/migrations/009_connection_standard.sql` (adds the `file` connection type and the encrypted `secret_enc` column; `db/migrate.sh` does it).

**Lookup.** The Lookup source follows the same standard: choose a connection, then the file or table in the selection window (a database lookup keeps the *Lookup override* for its own SELECT; a file lookup has column types). It is saved as `{"connection": "...", "path" | "object": "..."}`; the engine reads the connection's type (`engine/endpoints.py`, `lower_lookup_source`). A lookup saved with an explicit `type` (csv / postgres / mysql) still runs and shows **Convert to the standard source**.

**Starter templates.** A new mapping from a template starts with the standard Source / Target / Lookup. A file node is attached to the first file connection whose folder contains its sample file (the data-folder connection first); database nodes keep the connection name the template names (`demo_pg`, `demo_mysql`). If the workspace has no suitable file connection, the nodes keep their sample file, show "select a connection", and a message says to create one (Files, empty folder = the sample data); choosing it keeps the file.

New tests: `tests/test_standard_connections.py` (naming, encrypted passwords, file connector and path safety, Source/Target lowering and end-to-end runs),
`tests/ui/standard_connections.test.js` (rules, Lookup source, templates) and the "Standard Source / Target / Connections" and template tests in `tests/ui/render.test.js` (screens). The older Lookup source tests were rewritten for the new flow.
`tests/api_smoke_pg.py` and `tests/api_smoke_mysql.py` now use prefixed names (they need the Docker stack).

## Version M21: Lookup, Router and Window (merged into M20)

(Built on M11 as "M12", then merged into the M20 code base as M21: nothing from M12-M20 was removed. Some file and test names still say `m12`.)

Three transformations in the **Transformations** group of the palette.

**Window** (`window`): analytic functions over partitions, like SQL's `fn() OVER (PARTITION BY .. ORDER BY ..)`.
`ROW_NUMBER`, `RANK`, `DENSE_RANK`, `LAG`, `LEAD`, `FIRST_VALUE`, `LAST_VALUE`, running `SUM`, moving `AVG`.
Configure *Partition by*, *Order by* (field, ascending/descending, empty first/last) and one row per function: output field name, function and its own
settings (input field; `offset` and `default` for LAG/LEAD; rows before/after for the moving average). Rules: every function except ROW_NUMBER needs an ORDER BY;
ties share a rank; `LAST_VALUE` is the last row of the whole partition; sums and averages ignore empty values and reject non-numbers (`WINDOW_ERROR`).
Rows leave grouped by partition, in the ORDER BY order inside each. The node holds every row in memory (`settings.max_buffered_rows`).

**Router** (`router`): one output per group. The **default** group exists automatically (rows that match no group). Add groups, each with a name
(its output name) and a match mode (all conditions = AND, any = OR). Click a group's condition to open the **condition editor window**: add, edit and
delete conditions, insert any DataFlowX function, field, system variable or parameter, and **Validate**; Save is available only after the current text
validates. Routing mode: *every group a row satisfies* (default; a row can go to several outputs) or *only the first*. An output nobody is linked to drops
its rows on purpose and the run result says so. Link an output by dragging from its dot on the node's right edge (`router.groupname` in the spec).
Renaming a group moves its links; deleting a group removes them (after asking).

**Lookup** (`lookup`): adds columns from a lookup source to every row; the row count never changes. The source is chosen by connection type: a CSV file, or a database connection (PostgreSQL and MySQL today). After you pick the type the form offers only the connections of that type. A new connector needs one small reader in `LOOKUP_READERS` (`engine/ops_lookup.py`: `qualified`, `describe`, `error`, `chunks`); nothing else in the Lookup changes.
*Lookup conditions*: rows of *incoming field, operator (= <> < <= > >=), lookup column*. **Advanced Conditions** opens an editor window for expressions over
both sides: incoming fields are written `IN_<name>`, lookup columns `LKP_<name>` (for example `IN_AMOUNT >= LKP_MIN AND IN_AMOUNT < LKP_MAX`). **Lookup Override**
(database sources) opens a SQL editor window; your SELECT replaces the table, runs read-only as a sub-select, and is checked before it is saved: static
checks (one SELECT/WITH statement, balanced quotes and brackets, nothing else allowed; MySQL rules for backticks, `#` comments and backslash escapes) then the database describes the query, and its own message is shown.
*Return fields* choose the lookup columns to add (output name, default when nothing matches). Policies: several matches (first / last / reject) and no match
(empty values / reject). Equality conditions use a hash index; text never equals a number, so give a CSV lookup's key columns the right types.

How it plugs in: the engine's multi-output mechanism (`shape = "split"`, `output_ports`) is used by the Router; `analyze` and `validate` answers now include `meta`
(for example the lookup source's columns) for the designer's pickers; a link from a target is now refused by validation instead of failing at run time.

Tests: `tests/test_window.py`, `test_router.py`, `test_lookup.py` (CSV and a simulated PostgreSQL), `test_sql_check.py`, `test_m12_integration.py`, canvas-to-engine in
`test_ui_model_with_engine.py`, UI tests in `tests/ui/render.test.js` and `model.test.js`. Live API check (needs the running stack): `python3 tests/api_smoke_m12.py`.
Sample mapping: `samples/m12_lookup_window_router.json` (also offered as a template).

Totals after the merge: 681 Python tests (`python3 -m unittest discover -s tests -p 'test_*.py'`) and 254 UI tests (`cd tests/ui && node --test`). Not run: `tests/api_smoke_m12.py` (needs the running stack) and the real PostgreSQL lookup path.

Merge notes (M20 + M12 work): the Router uses M18's multi-output mechanism (`shape = "split"`, `output_ports`, `fromPort` on links); a Router's output rows count as the node's
`rows_out` (`ports_are_outputs`); the `analyze` / `validate` answers keep M18's `port_fields` and add `meta`; the engine hook that supplies `meta` is named `designer_meta`
(Data Validation already has its own `meta` attribute); Lookup and Router group outputs use the normal link colour (only the second outputs of Remove Null Rows, Deduplicate
and Data Validation are drawn in the "side output" colour); the statistic labels "Rows matched / not matched" apply to Lookup, Row Existence keeps its own wording.

## Version M20: Joiner checks, advanced condition and output columns

Built on the M19 code. Existing Joiner mappings run exactly as before, with the three exceptions listed under "What changes".

**1. Datatype check on join conditions.** Both columns of a column pair must have compatible types: the same type, or any two number types (integer, decimal, float). A mismatch is an error that names both columns and their types, for example `left field 'STATUS' is string but right field 'BALANCE' is decimal`. The Join tab shows the types next to every pair and marks a mismatch as soon as it is chosen. Types come from the CSV schema, PostgreSQL column types and the engine's own rules; a column whose type is not known (for example a SQL override) is never reported.

**2. Advanced Condition tab.** A formula instead of column pairs, using the existing expression language: `AND`, `OR`, `NOT`, brackets, comparisons, calculations and functions, with columns of both inputs (a right column whose name is already used on the left is called `right_` plus its name, i.e. the prefix on the Join tab). It is checked for syntax, unknown columns (with a "did you mean" hint when only the case differs) and datatypes. The column pairs stay the default: the formula is used only when "Use this condition instead of the column pairs" is ticked (`condition_mode: "advanced"`); switching back keeps both. Validate condition asks the engine about the draft and saves nothing. At run time the engine looks candidates up by key when the formula has plain `left = right` parts joined by AND, and compares every pair otherwise, so a formula with no equality (for example `AMOUNT > LIMIT`) is a nested loop: keep the right input small. A row the formula cannot judge is rejected (`JOIN_CONDITION_ERROR`) and counted.

**3. Column names are compared ignoring upper/lower case.** `CustomerID`, `customerid` and `CUSTOMERID` are duplicates. Every transformation's output fields are checked (sources, Joiner, Aggregator, Expression ports, Pivot and so on): `[node] column name conflict: 'CustomerID' and 'customerid' ...`. This is per transformation (the fields leaving one node), not across the whole mapping: a Filter that passes `CustomerID` on obviously keeps its name. The Joiner's default naming now adds the prefix to a right column that differs only by case.

**4. Output Columns tab.** Every left and right column with its type, a tick to include it, and an output name to rename it. Duplicate names (ignoring case) are highlighted on both rows. Only ticked columns leave the Joiner: the engine's field list, the types and everything downstream use the chosen columns, and an excluded column is "unknown" to the next transformation. Nothing is stored until you change something (`output_columns`, absent = all columns as before); a column that is new upstream is offered unticked, one that disappeared is flagged. The conditions can use columns that are not in the output.

**Blocking.** A datatype mismatch or a column name conflict stops the run (validation error), stops the Save button (the node is marked red and the problem is listed) and is refused by the save endpoint (`422`). Other unfinished work can still be saved as a draft.

**What changes.** (a) A join of a text column with a number column is now a validation error; before, it ran and matched nothing. (b) Names that differ only by case are now conflicts. (c) Saving is refused while a datatype mismatch or name conflict is present.

Tests: 690 Python (`python3 -m pytest -q tests`, 24 of them in `tests/test_joiner_m15.py`) and 250 UI (`cd tests/ui && node --test`). One existing Data Validation test now names its error-count column `ERR_N` instead of `N`, because the data column there is `n` and the two are the same name when case is ignored. MySQL column types are shown in the designer, but the engine does not know them yet, so a MySQL column is never reported as a datatype mismatch when the job runs (PostgreSQL, CSV and everything computed from them are). The save endpoint and the database column types were not run against real servers here; the engine, the designer and the save rule were run together in a real browser against the real engine.

## Version M19: Data Driven target operations

A database target (PostgreSQL and MySQL) can now decide, **row by row**, whether to Insert, Update, Upsert, Delete or Reject. This is a setting of the target (`config.operation`), not a transformation node, and it uses the normal expression engine.

| Setting (`config.operation`) | Meaning |
|---|---|
| `mode` | `insert`, `update`, `upsert`, `delete` or `data_driven`. No `operation` (or `enabled: false`) keeps the old `strategy` behaviour exactly. |
| `expression` | Data Driven only. An ordinary expression returning `DF_INSERT`, `DF_UPDATE`, `DF_UPSERT`, `DF_DELETE` or `DF_REJECT`. A NULL or any other result is **never** treated as Insert. |
| `keys`, `update_keys`, `upsert_keys`, `delete_keys` | Target columns (composite allowed) that find the row. `keys` is shared; a specific list overrides it. Required only for the operations the mode or expression can produce. |
| `update_columns` | Columns Update/Upsert may change (default: every mapped non-key column). Keys can never be in it. |
| `update_null_values` | Default `false`: a NULL never overwrites an existing value (`COALESCE`). `true` overwrites. |
| `unmatched_update`, `unmatched_delete` | `reject` (default), `ignore_warn`, `count`. |
| `invalid_operation` | `reject` (default) or `fail` (also applies to an expression that raises an error). |
| `duplicate_key` | Same key twice in one batch: `reject` (default; every occurrence is rejected, none chosen arbitrarily), `first_wins`, `last_wins` (by arrival order), `connector`. |
| `ordering` | `auto` groups operations only when the keys prove they touch different rows; `arrival` always keeps arrival order. |
| `batch_size`, `commit_interval`, `max_retries` | 1000 / 0 / 2. `commit_interval` 0 = one transaction for the whole run (all-or-nothing). A number commits every N rows and a later failure is reported as `partially_committed`. Retries apply only to deadlocks and serialization failures, inside a savepoint, at most 5. |

Where the operation lives: it is decided **at the target**, so upstream nodes never carry operation metadata and none can be lost. Inside the target it travels next to the row, never in it, so it cannot reach a column. Names starting with `_df_` are reserved.

Connectors declare capabilities (`PgTarget.capabilities`, `CsvTarget.capabilities`); an unsupported operation is a validation error. CSV targets accept Insert only.

Rejected rows keep the 4-column reject file for mappings without operations. With operations the file adds `operation, category, run_id, timestamp`. Rows rejected by `DF_REJECT` are written and counted, but are not errors: they never trip `error_policy: fail` or `max_errors`. The run result gains `warnings`, and each target reports counts under `details` (inserted, updated, upserted, deleted, unmatched, duplicate_key, retries, commits, rollbacks, ms per operation) that the run monitor already displays.

Files: `engine/target_ops.py` (shared semantics), `engine/sql_target_ops.py` (SQL statements, savepoints and per-row Update/Delete shared by both databases), `engine/pg_ops.py` and `engine/mysql_ops.py` (dialect: quoting, upsert statement, error classification), `frontend/js/target_ops_ui.js` (panel). Samples: `samples/pg_data_driven.json`, `samples/mysql_data_driven.json`.

Known limits: PostgreSQL and MySQL behaviour was tested against simulated servers only (`tests/test_target_operations.py`); Update/Delete run one statement per row (inside batched savepoints); duplicate detection is per batch; MySQL matches keys with the column collation (case-insensitive by default), and its upsert matches ANY unique index (a warning is shown when there are several); a MySQL deadlock rolls back the whole transaction and is therefore never retried; no PySpark engine exists yet.

Tests: 231 UI tests (`cd tests/ui && node --test`) and 670 Python tests.

## Version M18: JSON Processing Framework and Flatten / Explode

### The JSON Processing Framework (`engine/jsonx/`)

A reusable backend library, not a transformation: nothing in the mapping designer parses JSON. Transformations, connectors, the designer's back end and later the expression engine call it through one small API (`from engine import jsonx`). It never imports a transformation, the runner, the backend or the UI (a test enforces this); the only engine dependency is `types.py` using the engine's own datatype list and `cast_value`, so inferred types are always valid DataFlowX port types.

| Module | Responsibility | Main interface |
|---|---|---|
| `errors.py` | One error family with stable codes, context (`path`, `position`, `record`) and **no data values in messages** | `JsonParseError` `JSON_MALFORMED`, `JsonPathError` `JSON_PATH_INVALID`, `JsonStructureError` `JSON_STRUCTURE`, `JsonTypeError` `JSON_TYPE`, `JsonLimitError` `JSON_LIMIT`, `SchemaConflictError` `JSON_SCHEMA_CONFLICT`; `to_reject(row, error)` |
| `types.py` | JSON kinds, type inference and promotion, conversion to engine datatypes | `kind_of`, `promote`, `TypeInferer`, `infer_values`, `convert`, `engine_type` |
| `parser.py` | JSON text to the internal representation (standard-library `json`, no custom parser) | `parse(text)`, `is_valid(text)` |
| `path.py` | JSON path / field access (a JSONPath subset) | `get`, `select`, `exists`, `compile_path`, `format_path` |
| `discovery.py` | Structure discovery as reusable metadata | `discover(samples)` gives a `Structure` (`outline()`, `find()`, `arrays()`, `columns()`, `to_dict()`); `designer_view(...)` |

**Internal representation.** Plain Python: object = `dict` (key order kept), array = `list`, string = `str`, true/false = `bool`, null = `None`, integer = `int` (any size), a number with a fraction or exponent = `Decimal` (no precision lost). A database driver's already parsed dicts and lists are the same thing, so every component accepts either text or parsed values.

**Parser.** Escapes and Unicode (including surrogate pairs) are decoded; a UTF-8 BOM is ignored; bytes are accepted. Malformed means: bad syntax, `NaN` / `Infinity`, an unpaired surrogate escape, nesting deeper than the interpreter holds, an over-long integer, text above `max_bytes`, and (only with `duplicate_keys="error"`) a repeated key. Blank text and `None` are "no document" (`None`).

**Paths.** `$`, `.name`, `['quoted name']`, `[0]`, `[-1]` (from the end), `[*]` and `.*` (wildcards), and the same without the leading `$` (`customer.address.city`). `get` returns `Match(value, type, found, path)`: a missing field or out-of-range index is `found=False, type="missing"`, an explicit null is `found=True, type="null"`; anything below a null is missing. Reading a field of a number or text, a member of an array or an index of an object raises `JsonStructureError` (or is treated as missing with `strict=False`). Not supported yet, refused with a clear message and position: recursive descent `..`, slices, filters, unions. A new path feature is a new `Step` class plus an entry in `_APPLY` and a parser branch; `get` / `select` / `compile_path` stay as they are.

**Types.** Kinds: null, boolean, integer, decimal, string, object, array. Engine types: integer, decimal, boolean, string; objects and arrays are carried as JSON text (`string`); a field that is only ever null is `string`, nullable. Promotion is explicit: integer + decimal gives decimal; any kind + null keeps the kind and sets `nullable`; everything else (string + integer, boolean + integer, object + array ...) is a **conflict**: with `on_conflict="string"` (default) the field becomes `string` and is flagged `conflict`, with `"error"` `SchemaConflictError` is raised. Conversion never guesses: a number is not read as a boolean, a fraction is not cut to an integer, an object is only converted to `string`. Dates and timestamps are not detected from text (a string stays a string until a column asks for `date` / `timestamp`).

**Discovery.** Several samples merge into one `Structure` of `Field`s: name, path, JSON kind, engine type, `nullable` (null seen, or missing from some objects), `conflict`, how many times it was seen, children (objects) and `element` (arrays; an array's element fields are addressed through the array's path: `items.product`). `outline()` is the indented list a designer shows; `to_dict()` is JSON and carries `schema_version`, ready to be stored or compared (schema evolution is a future use of exactly this). Bounds: `max_depth` (deeper containers are kept as opaque JSON text), `max_items` (array elements read per array), `max_fields`. Paths in a Structure are relative to the `root` that was described.

**Errors.** Messages carry the error class's code, the field path and where known the position or a record label, and never a data value, so they are safe in logs and run results. `to_reject(row, error)` gives the `(row, code, message)` the runner already uses, so JSON problems follow the mapping's error policy, error limit and reject file; the framework has no reject mechanism of its own.

**Limitations (first version).** JSONPath: no recursive descent, slices, filters or unions. No JSON Schema validation, no serialisation / generation beyond `to_json_text`, no streaming parser (a document is parsed whole; the CSV cell limit is 64 MB), and a key containing both `'` and `\` needs care in bracket form. Python's recursion limit bounds how deep a document can be processed.

**Integration points (not built yet, the framework is ready for them).** A JSON source / target connector reads and writes through `parse` and `to_json_text`; a JSON preview shows `Structure.outline()`; expression functions such as `JSON_VALUE(field, '$.a.b')` call `jsonx.get`; schema evolution compares two `Structure.to_dict()` results; the designer already uses `designer_view` through `POST /api/v1/transformations/flatten/infer`.

### Flatten / Explode (the first user of the framework)

One new transformation (palette group "Transformations", type `flatten`) that turns a JSON field into columns (nested objects) and rows (arrays). It reads **one incoming field holding JSON**: text from a CSV column or a PostgreSQL json / jsonb column, or an object that is already parsed. Every other incoming field is repeated on each output row.

| Setting | Meaning |
|---|---|
| `source` | The incoming field with the JSON. Parsed by `jsonx.parse`. |
| `root` | Optional path of the object to read from (`data.order`). All other paths are relative to it. A document that is itself an array: leave `root` empty and explode `$`. |
| `columns` | The output columns: `path` (any `jsonx` path: `customer.address.city`, `$.customer.address.city`, `items[0].product`, `$['odd name']`; under an exploded array `$.items[*].product` and `items.product` are the same), `name` (default: path joined by the delimiter), `type` (`auto` keeps the JSON type, or any engine datatype), `include`. Declared, not discovered at run time, so the fields leaving the node are known when the mapping is validated and propagate downstream. |
| `delimiter`, `prefix` | How derived names are built: `customer_address_city`, or `customer.address.city` with `.`. Names with a dot cannot be used in expressions. |
| `explode` | Arrays that become rows, each `{path, on_empty, on_null, index_field}`. `on_empty` / `on_null`: `drop` (the record gives no row, default) or `keep` (one row with NULL element values). `index_field` adds the element position (0-based, integer). Columns under an array start with its path: `items.product`; an array of plain values is read with the array's own path. |
| `combine` | **Required when more than one array is exploded**, so rows are never multiplied by accident: `hierarchical` (each array inside the previous: `items`, then `items.tags`), `cartesian` (independent arrays, every combination) or `zip` (matched by position, shorter ones padded with NULL). Nested arrays can also be handled by chaining several Flatten nodes. |
| `null_elements` | `keep` (default; a row with NULL values) or `skip`. |
| `on_error` | Malformed JSON, an unexpected structure (an explode target that is not an array, a path through an array that is not exploded) or a value that cannot be converted: `reject` (default; code `JSON_MALFORMED`, `JSON_STRUCTURE` or `JSON_TYPE`, follows the error policy and limit), `skip` (counted as filtered) or `null` (one row with NULL columns; for a conversion error only that value becomes NULL). |
| `keep_fields` | Incoming fields that stay on the output rows (default: all). |
| `max_rows_per_record` | Default 1,000,000. A record that would produce more is rejected (`JSON_LIMIT`); this also bounds a cartesian blow-up. |
| `config_version` | Optional, 1. A later engine can read older saved configurations. |

Output names must be unique and must not collide with a kept incoming field: the validation message names the node and the column (same rule as the other nodes). A record is expanded completely before any of its rows leave the node, so a failing record never produces some of its rows. The runner hands rows on in pieces of about 2,000 (`process_chunks`), so a large array does not become one huge batch; one record's rows are held in memory, which is what `max_rows_per_record` limits.

Statistics: records read, records flattened, rows produced, empty / null arrays, null elements, malformed records, structure errors, values set to NULL, and the most rows one record gave. Every row stays accounted for (`rows_in = records flattened + rejected + filtered`, `rows_out = rows produced`).

Designer: the form detects the structure from a pasted sample document (`POST /api/v1/transformations/flatten/infer`: a tree, the arrays found, suggested columns with datatypes), you tick the arrays to explode, adjust the columns, and the designer's "Fields leaving this node" shows the output schema. Saved mappings are versioned by the existing revision / publish mechanism. Try `samples/orders_flatten.json` (with `samples/source_files/orders_json.csv`).

Engine changes behind it: `engine/ops_flatten.py` (which contains no JSON parsing, path, conversion or inference logic: it calls `jsonx`), an optional `process_chunks` hook in the runner, and the CSV reader now accepts cells up to 64 MB (the Python default of 128 KB is too small for a JSON document).

Tests: 216 UI tests (`cd tests/ui && node --test`), 569 Python tests (`python3 -m unittest discover -s tests -p 'test_*.py'`; `tests/test_jsonx.py` tests the framework alone, `tests/test_flatten.py` Flatten / Explode including its use of the framework) and `tests/api_smoke_flatten.py` against the running stack.

## Version M17: Deduplicate and Row Existence

Two transformations, built on the existing node contract, expression engine, designer and run statistics. Nothing else changes
behaviour: the only edits to shared code are a `blocking_split` runner shape (several outputs, rows that can only leave at the end),
a `join_ports` attribute so a two-input node can name its inputs (the Joiner keeps `left` / `right`), and the designer's routed-output
handling, which now works for any node with a second output through one descriptor (`route` in `model.js`): Remove Null Rows, Data Validation and
Deduplicate all use it, with the same toasts and warnings as before.

**Deduplicate** (`deduplicate`, outputs `out` and `duplicates`): one row per distinct key.

| Setting | Values |
|---|---|
| `scope` | `columns` (default; several fields = a composite key) or `all` (every field, minus `exclude`) |
| `keep` | `first` (streams), `last`, `min` / `max` of `value_column`, `sorted_first` / `sorted_last` of `sort` (several `{field, order, nulls}`) |
| `null_handling` | `equal` (default: NULLs are duplicates of each other) or `distinct` (a row with a NULL key is never a duplicate) |
| `trim`, `case_sensitive` | compare text without surrounding blanks / without case |
| `duplicate_rows` | `discard` (counted as filtered) or `route` (to the `duplicates` output, which must then be linked) |
| `output_columns` | optional subset and order of the fields that leave (both outputs) |

Results are deterministic: ties are broken by arrival order (`min`, `max` and `sorted_first` keep the earliest of equal rows, `sorted_last` the
latest), and kept rows leave in the order they arrived. NULL is never the smallest or largest value. Memory: one entry per distinct key
(one held row per key for every rule except `first`); more than `max_buffered_rows` keys stops the run with a message.

**Row Existence** (`row_existence`, inputs `primary` and `reference`): a semi-join / anti-join. Each qualifying primary row comes out once,
however many reference rows match, and no reference field is added.

| Setting | Values |
|---|---|
| `mode` | `exists` (default) or `not_exists` |
| `conditions` | `[{primary, reference, operator}]`, operator `=` (default) `<>` `<` `<=` `>` `>=`; `logic` `and` (default) or `or` |
| `expression` | optional advanced condition; primary fields by name, reference fields with `reference_prefix` (default `REF_`); with conditions, both must hold |
| `null_handling` | `no_match` (default, like SQL: a NULL matches nothing, so `not_exists` passes such rows) or `match` (NULL matches NULL with `=`) |
| `trim`, `case_sensitive`, `output_columns` | as above; only primary fields can leave |

Execution strategy is chosen from the settings and reported in the run statistics as `strategy`: `hash_set` (only `=` conditions with AND: one
entry per distinct reference key, never the rows), `hash_bucket` (an `=` condition plus others or an expression: only reference rows with the same key
are examined), `multi_hash` (`=` conditions with OR), and `scan` (no `=` to hash on: every primary row against every reference row, slow for large
inputs). An empty reference passes nothing in `exists` and everything in `not_exists`. Matching a number against text (or a date against a
timestamp) can never succeed, so such rows are rejected with `TYPE_MISMATCH` instead of silently not matching, and the designer warns about it
before the run. Database pushdown is not implemented: both inputs stream through the engine like every other node.

Sample: `samples/customer_dedup_exists.json` (with `source_files/customer_contacts.csv` and `source_files/blocked_customers.csv`; also a template in the designer).

Tests: `tests/test_dedup_exists.py` (53: retention rules, composite keys, NULLs, routing, empty inputs, multiple matches, validation messages,
all four strategies checked against a brute-force nested loop on random data, 400,000-row and 1,000,000-row inputs, both nodes after Data Validation's invalid output), a canvas-to-engine test in
`tests/test_ui_model_with_engine.py`, 13 more UI tests, and `tests/api_smoke_dedup_exists.py` (needs the running stack).
Totals: 210 UI tests (`cd tests/ui && node --test`) and 449 Python tests.

## Version M16: Data Validation

A data quality transformation (palette group "Transformations", `data_validation`). It checks every record against a list of rules and
separates valid from invalid records, with the reason for every failure. It plugs into the existing designer, expression engine,
runner and node form framework; every other transformation behaves exactly as before. Try `samples/customer_validation.json` or the
"validation" template in the designer.

**Outputs.** `out` = valid records, `invalid` = invalid records (drag from the lower dot). Invalid records keep every original field
unchanged and add the *validation columns*. Each of the two outputs has its own field list, so a node after `invalid` can use
`VALIDATION_STATUS` and a node after `out` cannot.

**Rule types** (`config.rules`, one object each; every rule has `name`, `type`, `column`, and optionally `description`, `enabled`, `mandatory`, `message`, `sensitive`)
| Category | `type` | Settings |
|---|---|---|
| Data type | `data_type` | `expected` (string, integer, decimal, float, boolean, date, timestamp), `check`: `convertible` (default; text "12" is an integer) or `strict` (the value already has that datatype), `format` for date / timestamp layouts |
| Null and empty | `null_check` | `expect`: `present` (required) or `absent`; `missing`: any of `null`, `empty` (zero characters), `blank` (spaces only), so the three can be told apart |
| Range and numeric | `range` | `min`, `max`, `min_inclusive`, `max_inclusive`, `value_type` (`number`, `date`, `timestamp`) |
| | `comparison` | `operator` (`>` `>=` `<` `<=` `=` `<>`), `value`, `value_type` |
| | `numeric_precision` | `precision` (total digits), `scale` (digits after the point), `ignore_trailing_zeros` |
| Format and pattern | `format` | `format`: email, phone, postal_code (`country`), url, uuid, ip_address, alpha, alphanumeric, digits, date, timestamp (`date_format`) |
| | `regex` | `pattern`, `match` (`full` / `contains`), `case_sensitive`, `negate` |
| | `length`, `allowed_values` | `min_length`, `max_length`, `trim`; `values`, `case_sensitive`, `negate` |
| Business rule | `expression` | `expression`: any DataFlowX expression over one or several columns (`start <= end`, `qty > 0 AND salary >= 0`, `id IS NOT NULL`), `$parameters` allowed |

NULL: every rule except `null_check` and `expression` ignores a NULL value by default (`on_null: "pass"`), which is what makes a column optional; use a
`null_check` to require it, or set `on_null: "fail"`. An expression whose answer is unknown because of a NULL fails by default (`on_null: "pass"` accepts it).
A rule that cannot be evaluated for a record (for example comparing text with a number) fails that record; it does not stop the run.

**When a record is invalid** (`invalid_when`): `any_mandatory` (default: a mandatory rule fails; optional rules only give the status `WARNING`), `any`
(any rule fails, optional too), `all_mandatory`, or `combination` (`invalid_groups`: every rule of at least one group fails, e.g. `[["qty_positive","salary_ok"]]`).
Every enabled rule is evaluated for every record, so the answer never depends on the order of the rules or the batch size.

**What happens to invalid records** (`invalid_rows`): `route` (default; link the `invalid` output), `discard` (counted as Filtered), `reject` (rejected rows of the run,
code `VALIDATION_FAILED`: reject file, error policy and error limit apply) or `flag` (nothing is separated: all records leave through `out` with the validation columns).

**Validation columns** (`metadata`: key → field name; always added in this order): `status` (VALID / WARNING / INVALID), `error_count` (failed rules), `failed_rules`,
`failed_columns`, `expected` (the condition or format), `actual_values`, `messages`, `details` (JSON list of rule, column, category, severity, expected, message).
Default: status, error_count, failed_rules, failed_columns, messages. `{}` adds none. `valid_metadata: true` adds the same columns to valid records.

**Data protection.** By default no message, detail or log line contains a data value (`actual_value: "none"`); `masked` or `full` (cut at 100 characters) must be chosen,
and a rule marked `sensitive` never shows its value. Messages can use `{column} {rule} {expected} {reason} {value}`. The records themselves are never altered.
`reject` mode writes the whole record to the reject file, like every other rejected row.

**Regular expressions are allowed here, with guards.** The expression language still has no regex (a bad pattern can hang Python's regex engine and Python cannot interrupt it).
In this node a pattern is checked when the mapping is validated: patterns that can backtrack forever are refused (a repeated group containing a variable repeat such as `(a+)+`,
alternatives starting with the same character such as `(a|ab)+`), as are back references and look-ahead / look-behind; at most two open-ended repeats (one with `match: contains`);
at most 300 characters; values longer than 512 characters fail the rule instead of being matched. The built-in formats do not use patterns from users at all.

Other checks while validating the mapping: every rule problem is reported at once, naming the node and the rule (`[dv_1] rule 'age_range': min 'x' is not a valid number`); unknown settings are refused;
rule names must be unique; disabled rules are skipped and not checked; `config_version` (currently 1) is saved with the node so later versions can migrate it.

Statistics (run results and node form): records checked, valid, valid with warnings, invalid, sent to the invalid output, rule failures, and how many records failed each rule.

**Engine change behind it**: an output port may now have its own field list (`Op.extra_fields`, `Plan.port_fields`; the API's `validate` and `analyze` answers carry `port_fields` keyed `node.port`).
Nothing changes for other nodes: a port without its own list gets the node's fields, as before.

**Designer**: the properties panel has a rule editor (add, edit, delete, duplicate, move, enable / disable, mandatory / optional, per-rule message and description) with quick hints under each rule and the engine's own message
for it after every edit; an expression editor with the function list and column chips for business rules; the combination builder; the validation-column checklist. New file: `frontend/js/validation_form.js`.

Tests: 395 Python tests (`tests/test_data_validation.py`: 86, including a 100,000-row speed check, about 60,000 records per second with 8 rules on a laptop-class machine) and 197 UI tests
(`tests/ui/validation.test.js` and the new tests at the end of `tests/ui/render.test.js`). With the stack running: `python3 tests/api_smoke_validation.py`.

## Version M15: MySQL connector

MySQL (and MariaDB) as a second database connection type, with a Source and a Target node. It uses the same connection
framework as PostgreSQL (secret references, workspace-scoped connections, audit, `DATAFLOWX_ALLOWED_DB_HOSTS`), the same
node contract and the same error framework. Full details, file list and test results: **`docs/MYSQL_CONNECTOR.md`**.

| Node | Config | Notes |
|---|---|---|
| `mysql_source` | `connection`, and exactly one of `object` (`database.table`) or `query` (a SELECT) | Read-only session, streamed in batches. In MySQL a schema is a database. |
| `mysql_target` | `connection`, `object`, `strategy` (`append`, `truncate_load`, `upsert`), `keys`, `fields` | One transaction per run on InnoDB. Bad rows are rejected row by row (duplicate key, NULL, too long, wrong type). |

Differences from PostgreSQL that the connector handles for you: `truncate_load` uses `DELETE FROM` (MySQL's `TRUNCATE` commits
implicitly and cannot be rolled back); `upsert` is `ON DUPLICATE KEY UPDATE`, so the keys must match a PRIMARY or UNIQUE index (checked
before the run); non-InnoDB tables are refused; the target session runs in strict mode so values are rejected instead of silently cut.

Connections page: choose the type (default port 3306), **Test connection** works before saving, **Edit** changes host/port/database/user/SSL/password
reference (name and type stay fixed). New endpoints: `POST /api/v1/connections/test`, `PUT /api/v1/connections/{id}`; the browse and preview
endpoints now work for both types. Needs migration `008_mysql_connection_type` (`./db/migrate.sh`) and the `pymysql` + `cryptography` packages (in `backend/requirements.txt`).

Try it: `docker compose --profile mysql up -d mysql` (loads `db/demo/mysql_setup_demo.sql`), create a connection `demo_mysql`
(host `mysql`, database `dfx_mysql_demo`, user `dfx_demo_user`, password reference `env:DFX_SECRET_DEMO_MYSQL`), then run
`samples/mysql_customer_load.json` (CSV to MySQL) or `samples/mysql_to_csv.json`, or use the "CSV to MySQL load" template.
From the command line: `python -m engine.cli run samples/mysql_customer_load.json --connections samples/mysql_connections.example.json` (with `DFX_SECRET_DEMO_MYSQL` set).

## Version M14: Pivot and Unpivot

Two reshaping transformations (palette group "Transformations"), built on the existing Aggregator helpers, the port and field
framework and the reject accounting. Try `samples/orders_pivot.json` or the "pivot" template in the designer.

**Pivot** (`pivot`): rows into columns. The new columns are fixed by `pivot_values`, so the output schema never depends on the data.
| Setting | Meaning |
|---|---|
| `group_by` | Zero or more fields; one output row per combination (empty = one total row). |
| `pivot_key`, `value`, `function` | The field whose values become columns, the field to calculate, and `sum`, `count`, `count_all`, `min`, `max`, `avg`, `first`, `last` or `single` (a duplicate is an error). |
| `pivot_values` | `[{value, column?}]`: the values to turn into columns and their names (default: the value, `V_` in front when it starts with a digit). `value: null` is a column for empty keys. |
| `unexpected` | A key that is not listed: `reject` (code `PIVOT_VALUE_UNEXPECTED`), `ignore` (counted as filtered) or `other` (summed into `other_column`). |
| `missing` | A group without a row for a pivot value: `null` (default) or `zero` (sum / count only). |
| `case_sensitive`, `trim` | How keys are matched. Keys match by value (2024 equals "2024"). |

**Unpivot** (`unpivot`): columns into rows.
| Setting | Meaning |
|---|---|
| `columns` | The columns to turn into rows. |
| `id_columns` | Optional; fields to keep (default: every other field). |
| `name_column`, `value_column`, `labels` | Output field names (defaults `ATTRIBUTE`, `VALUE`) and optional labels per old column. |
| `value_type`, `convert_errors` | `auto` keeps the values and rejects a row whose columns hold different kinds of values; or convert to a datatype, a failed conversion rejects the row (`reject`) or becomes NULL (`null`). |
| `include_nulls` | Keep rows for NULL values (default: dropped and counted in the details). |

Validation errors name the node and the setting. Both nodes report balanced statistics and details (groups, pivoted rows, unexpected
keys / values written, nulls skipped). Performance (this machine): pivot of 500,000 rows 1.5 s, unpivot of 200,000 x 5 columns 1.7 s.
Pivot holds one small state per group x column; the `settings.max_buffered_rows` limit applies.

Tests: `tests/test_reshape.py` (engine, validation, schema propagation, round trips, large input, sample), UI tests in
`tests/ui`, and `tests/api_smoke_reshape.py` (needs the running stack; written but not run where this was built).
Tests: 158 UI tests (`cd tests/ui && node --test`) and 233 Python tests.

## Version M13: Hash Key, Surrogate Key and Remove Null Rows

Three new transformations (palette group "Transformations"). They plug into the existing designer, the expression engine,
the runner and the node form framework; existing mappings behave exactly as before.

**Hash Key** (`hash_key`): a deterministic fingerprint (SHA-256 by default; SHA-384 and SHA-512 are available).
| Setting | Meaning |
|---|---|
| `output`, `type` | The new field and its datatype: `string` (hex text, optionally cut with `length` 8 to 128) or `integer` (the first 63 bits, never negative). |
| `scope: "columns"` | Hash only the fields in `columns`, **in the order you list them**: a repeatable business key. |
| `scope: "row"` | Hash **every** incoming field (minus `exclude`), in field-name order, so reordering the fields does not change the hash: a row-level hash for change detection. |
| `null_handling` | `marker` (default: NULL is different from empty text) or `empty` (NULL counts as empty text). |
| `trim`, `case_sensitive`, `salt`, `algorithm` | Optional normalisation, a salt put in front of the values, and the algorithm. |

The same values always give the same hash in every run. Rules (engine/hashing.py): values are compared by their canonical text,
not their Python type, so 1, 1.0, 1.00 and the text "1" give the same hash; numbers have no trailing zeros; dates are
`2024-03-31`, timestamps ISO in UTC; booleans `true`/`false`; each value is length-prefixed so ("ab","c") never equals ("a","bc").
Text that only looks like a number (`"1.50"`) is not reformatted: convert it upstream. The expression function
`HASH_KEY(a, b, ...)` gives exactly the same key as this node with default options.

**Surrogate Key** (`surrogate_key`): a running number, kept separate from the hash key on purpose. `output`, `type` (`integer`, or `string`
with `prefix` and zero-padded `width`), `start` (default 1) and `step` (default 1, not 0). Rows get the next number in arrival order with no
gaps; numbering restarts every run, so it is **not** repeatable: use Hash Key when the same row must always get the same key.

**Remove Null Rows** (`remove_null_rows`): `columns` to check, `remove_when` `any` (default) or `all` of them NULL, and
`blank_as_null` to treat empty or blank text as NULL. What happens to removed rows is `rejected_rows`:
- `discard` (default): dropped and counted as Filtered.
- `route`: sent out of the node's second output, **rejected** (drag from the lower dot; the form switches to this mode when you link it). Any node can follow, for example a target file.
- `reject`: counted as rejected rows of the run (code `NULL_ROW`): they appear in the reject file and follow the error policy and error limit.

Statistics: the run results show a "Transformation statistics" table (rows checked, kept, removed, routed, and NULL values per checked
column); the canvas node reads `in 7 · out 6 · removed 1`. Validation messages name the node: unknown or repeated fields, no fields chosen,
`route` without a link on the rejected output, or a linked rejected output while rows are not routed.

Engine change behind it: an operator may now have several named outputs (`output_ports`, `Batch.ports`, the runner's `SplitFanout`;
links are written `node.rejected` in the spec). Try `samples/customer_keys.json` or the "keys" template in the designer.

Tests: 154 UI tests (`cd tests/ui && node --test`) and 191 Python tests.

## Version M12: Expression UI clean-up (UI only)

The engine, the functions and the expression checks are unchanged.

- **Compact port notes.** Pass-through and input-only ports show a short note ("pass-through", "input only"); the longer explanation is a tooltip.
- **Expression tab only when needed.** Ports that take no expression are greyed out in the port list, and the Expression tab is disabled until some port is calculated (an output or variable with its own formula).
- **Original datatypes.** Input and pass-through ports show the incoming datatype instead of "(keep as calculated)". The expression editor lists the datatype of every port a formula uses. Types come from the CSV schema, PostgreSQL table metadata and the engine's own rules (join, aggregate and so on). They are display only and never saved. A PostgreSQL SQL override has no known types and shows "unknown".
- **Reordering.** Up and Down move a port exactly one place; the first port cannot go up and the last cannot go down. Formulas and drafts move with their port, and the engine's own message flags a formula that now uses a port defined later.
- **One output list.** Only "Fields leaving this node" remains, listing every output port.
- **Badge colours, not row colours.** IN blue, OUT orange, IN/OUT teal, VAR purple, used everywhere in the Expression UI. The canvas summary reads "N OUT · M VAR".

Tests: 139 UI tests (`cd tests/ui && node --test`) and 135 Python tests.

## Version M10: expression ports (M8) on the M9 designer layout

M10 is M8 (Expression node ports, 99 functions, port table, helper) combined with M9 (Mapping Explorer and sources,
transformations and targets in the left pane, canvas on top, resizable properties panel below). M8's port table
and helper now appear in the bottom panel, using the full width. The engine, API, database and node forms are exactly M8's;
M10 only merges the files both versions had changed (`README.md`, `frontend/css/app.css`, `tests/ui/render.test.js`).

### M10 addition: the Expression tab (bottom pane)

Select an Expression node and the bottom pane has two sub-tabs.

**Ports** is the table of ports: type (input, output, variable, pass-through), name, the I / O / V flags, datatype, a preview
of the expression, and a **Checks** column. The check text is the designer's own rule (as in M8) or, when that finds
nothing, what the engine last said about that port while you edited. Click a preview or **Expression…** to open that port's
Expression tab.

**Expression** shows every port in a list on the left (so you can jump between ports), then for the selected port its name,
type, checks and the **formula** area, and on the right three lists you insert from:

| List | Contents |
|---|---|
| Functions | all functions by category, with a search box; hover or click for signature, description and an example; operators and syntax below |
| Ports | input, output and variable ports (a calculated port can only use ports above it; the others are greyed out) |
| System variables | `$RUN_START` and `$RUN_DATE` (listed by the backend from the engine's own list), plus the mapping's `$parameters` |

Everything is inserted **at the cursor** (a selected piece of text is replaced; the rest of the expression stays).
Workflow: select a port, edit the formula, **Validate**, then **OK**.
- **Validate** asks the engine to check the whole draft mapping (nothing is saved) with only this port's expression replaced, and shows the
  engine's message for this port. If it fails, the editor stays open and your text is kept.
- **OK** is enabled only after the current text has been validated. It writes the expression to the port, marks the mapping unsaved and returns to the Ports tab. Save the mapping as usual.
- **Cancel** discards this port's draft (after asking) and returns.
- Drafts are kept per port: switching ports, tabs or even nodes never loses or overwrites them (marked with a pencil). Only OK changes the port.
- Opening the Expression tab raises the panel to at least half the workspace if it was smaller (your own divider position is not overwritten).

What changed in the code: new `frontend/js/expr_editor.js` (ports helpers, the single function list, the Expression tab); `forms.js` uses it
(the Filter and older-layout Expression helper keep their own list, built by the same function); `designer.js` supplies Validate (the existing analyze call).
Engine: only a documentation list `SYSTEM_VARIABLE_DOCS` in `engine/expression.py`, returned by `GET /functions` as `system_variables`
(a test keeps it equal to the engine's reserved names). **Rebuild the backend** (`docker compose up -d --build backend`) so the System variables list appears.
Tests: 121 UI tests, 135 Python tests.

## Version M9: Mapping Designer layout (UI only)

The designer is now three sections. Nothing in the engine, the API, the database, the node forms or the expression
handling changed; the existing properties code is reused as it was.

| Section | Where | What it holds |
|---|---|---|
| Left pane | left | **Mapping Explorer** on top, and below it **Add to canvas**: all Sources, Transformations and Targets. (The pane scrolls if the window is short.) The explorer part: The open mapping is highlighted and its folder is open. Click a mapping to switch to it, use the filter box to find one, or go back to the full mapping list. If you have unsaved changes you are asked before leaving. |
| Mapping canvas | top right | The canvas only: nothing sits above it, so it gets the full width. |
| Properties panel | bottom right | Everything that used to be on the right: Properties, Mapping and Results tabs, the node form, errors, field list and Delete. Selecting another node updates it; with nothing selected it shows the usual hint. |

The **divider** between canvas and properties can be dragged. It also works from the keyboard (focus it, then Up/Down,
Home for the largest panel, End for the smallest) and a double-click resets it. The panel keeps its share of the window height,
so it follows window resizing, never gets smaller than 15% or larger than 80%, and your choice is remembered in this browser.
In the wide bottom panel, short fields flow into columns; long editors (rows, expression helper) use the full width.

New files: `frontend/js/explorer.js`, `frontend/js/layout.js`. Changed: `frontend/js/designer.js`, `frontend/css/app.css`.
Tests: 17 new UI tests (`tests/ui/render.test.js`, `tests/ui/layout.test.js`); run them with `cd tests/ui && node --test`.
Python tests are unchanged (81 pass). The layout was also checked in a real Chromium window (drag, keyboard, small window).
One small fix on the way: the designer now reads the mapping id from the router's parameter list explicitly.

## Status: M2b written; first browser UI written

| Part | State |
|---|---|
| `engine/` expressions, validator, CSV and PostgreSQL source/target, reject accounting, atomic targets | Built; 45 Python tests |
| Migrations 001 to 004, auth, projects, connections API, PostgreSQL operators on a real database | **Verified** on your machine |
| `005_mappings.sql` and the mappings API (revisions, validate, publish, run, history) | Written; verify with `tests/api_smoke_mappings.py` |
| `006_mapping_folders.sql`: mappings inside folders; project mapping counts; project-level run history | Verified in a real browser (Explore, project areas, folders) |
| `007_sessions.sql` and the sessions API: pinned version, parameter values, error overrides, run, history | Verified in a real browser |
| Engine: Joiner (inner, left, right, full), Aggregator, Sorter, Union; branching; pull-based execution | Built; 77 Python tests (a deliberate-breakage check confirmed the tests catch regressions). Needs a real-browser look |
| Designer: new nodes, named input ports (left/right), forms, orders sample | Verified in a real browser |
| Designer: column pickers, target field-mapping grid, field and function helper, live field lists, run times (finished, duration) | Verified in a real browser |
| Expression node as a port table (Input / Output / Variable), older layout still runs and can be converted | Written; 88 JavaScript and 133 Python tests. **Not yet seen in a real browser** |
| Function library: 100 functions in ten groups, every documented example checked by the tests | Written |
| Browser UI: Explore (projects), project work areas with a left panel, folders, canvas designer, connections, run history | Login, designer and run history **verified in a real browser**; the new navigation is written and tested against a simulated browser only (create organisation, project, mapping; save, validate, publish, run; run history). Connections page not yet exercised. 35 automated page tests. |

## Open the web UI

    docker compose up -d --build backend      # after updates that touch backend files
    # then open  http://localhost:8000/   in your browser

How it is organised (like IICS Explore):
- After login you land on **Explore**: the projects of your organisation. **New** (top right) creates a project.
- Click a project. Its **left panel** has Mappings, Sessions, Workflows, Connections and Run history. Each area is a list with its own **New** button.
- **Mappings** shows folders and mappings. New offers *New mapping* and *New folder*; click a folder to go inside it.
- **Sessions** run a published mapping with their own parameter values, a pinned version (or always the latest) and error-handling overrides. Open one to edit it, run it and see its history. Sessions live in the same folders as mappings.
- **Workflows** orchestrate steps with branches, loops, waits and error handling (see [Workflow orchestration](#workflow-orchestration-m48)).
- **Connections** belong to the workspace and are shared by all its projects. They are also in the Explore left panel.
- Open a mapping to get the canvas designer: Save, Validate, Run draft, Publish, Run published.

If a page misbehaves, press F12, open the Console tab, and send me what it says; errors also show in a red bar at the top of the page.
The UI is plain JavaScript in `frontend/`; editing files there takes effect on browser refresh.

To try PostgreSQL: run `./db/setup_demo.sh`, add a connection (Connections > New: name `demo_pg`, host `postgres`, port 5432,
database `dfx_demo`, user `dfx_demo_user`, password reference `env:DFX_SECRET_DEMO_PG`), then create a mapping from the PostgreSQL sample.

## The Expression node: ports

Every field in an Expression node is a **port**, flagged Input, Output and/or Variable:

| Ticked | Kind | Meaning |
|---|---|---|
| Input + Output | pass-through | the incoming value goes straight through |
| Input only | input | expressions can read it; it does not leave the node |
| Output (with an expression) | output | a calculated field that leaves the node |
| Variable (with an expression) | variable | an internal helper for the ports below it; it never leaves the node |

Rules: ports are worked out **from top to bottom**. An expression can use any input port and any port **above** it.
Only output ports leave the node, so the next node can never use a variable directly: expose it through an output port.
A variable is recalculated for every row (it does not remember the previous row; running totals and "previous value"
tricks are not supported yet). Each port shows its kind, its name, its flags, its datatype (the conversion applied to
a calculated result) and its expression. *Add all incoming fields* creates the pass-through ports, and each port can
be moved up or down. Mistakes are explained next to the port.

Mappings built before this change keep running exactly as they did (every incoming field passes through and the listed
fields are added). The designer shows an **older layout** notice with a *Convert to port table* button.

## Functions (100)

The designer lists every function by group with its signature, a description and a worked example; click one to insert
it. The groups: String, Number, Math, Date and time, Conversion, Checks, Conditional, Empty values, Encoding, Errors.
Highlights: `DECODE`, `IN`, `BETWEEN`, `NVL`/`NVL2`, `SPLIT_PART`, `INSTR`, `LIKE`, `ADD_MONTHS`, `ADD_TO_DATE`,
`DATE_DIFF`, `TRUNC_DATE`, `TO_DATE`/`TO_TIMESTAMP`/`TO_CHAR` with format codes (`YYYY YY MM MON MONTH DD DY DAY HH24
HH12 MI SS AM`), `CAST`, `IS_DATE`, `MD5`, `SHA256`, `HASH_KEY`, `BASE64_ENCODE`. `ERROR('message')` rejects the current row with your
message; `ABORT('message')` stops the whole run and rolls the targets back. `NOW()` / `$RUN_START` and `CURRENT_DATE()` /
`$RUN_DATE` are the time the run started (UTC) and are the same for every row; those two names cannot be used as parameter names.

Not included, on purpose: regular expressions (Python cannot interrupt a bad pattern, so one could freeze the server;
they return when runs execute in isolated workers with time limits), `LOOKUP` (its own transformation, coming), aggregate
functions (use the Aggregator), and functions that keep state between rows.

## Designer help while you build

- **Column lists:** the designer asks the server to work out the field names at every node from your *unsaved* mapping,
  a moment after you stop editing (nothing is saved). Join conditions, group by, sort keys, aggregate fields and
  target mapping choose from drop-downs of the columns that really arrive at that input. If the columns are not known
  yet (an input is not connected, or something upstream is incomplete) you get a plain text box instead.
- **Join condition:** pick a left column and a right column for each condition.
- **Target field mapping:** a grid of target columns and the incoming field that feeds each one. *Map by name* fills it
  in; for a PostgreSQL target it loads the table's own columns (Load table columns), maps them by name, and lists
  incoming fields that are not loaded and table columns that receive nothing. Rows missing one side are not sent.
- **Expression and Filter:** incoming fields, outgoing fields, every built-in function grouped by kind (String, Number,
  Date and time, Conversion, Conditional, Empty values) with its signature, description and an example, and the
  operators. Click anything to insert it where you were typing.
- **Run history:** every list and detail page shows when a run started and finished and how long it took. Times
  are shown in your own time zone.

## Transformations

| Node | What it does | Memory |
|---|---|---|
| Filter, Expression | per-row work | streams, nothing held |
| Joiner | inner, left, right or full join on one or more equal fields; NULL keys never match; text never matches a number | holds the RIGHT input in memory: put the smaller input on the right |
| Aggregator | group by fields; sum, count, count rows, smallest, largest, average; empty values are ignored; NULL is its own group | one small state per group |
| Sorter | several keys, ascending or descending, empty values first or last; equal keys keep their order | holds every row |
| Union | stacks two or more inputs with the same field names (order may differ) | streams |
| Lookup | adds columns from a CSV file or a table / SELECT of a PostgreSQL or MySQL connection to every row; the row count never changes | holds the lookup source (hash index for `=` conditions) |
| Router | one output per group plus an automatic default group | streams |
| Window | ROW_NUMBER, RANK, DENSE_RANK, LAG, LEAD, FIRST_VALUE, LAST_VALUE, running SUM, moving AVG per partition | holds every row |
| Sequence Generator (M37) | unique sequential numbers `NEXTVAL` / `CURRVAL`: start, increment, end value, cycle, datatype, scope per run or persistent | streams, one counter |
| Stored Procedure (M38) | calls a PostgreSQL or MySQL / MariaDB stored procedure or function per record; OUT / INOUT / RETURN values and result sets become columns | streams; one extra connection per run |

A node feeding several branches is buffered while one branch waits (for example a sort). Each of these steps
stops with a clear message when it would hold more than `settings.max_buffered_rows` rows (default 5,000,000).
Set it in the mapping's settings. Run results show the rows in and out of every node, plus join, group and sort details.
Try the sample: create a mapping from "Sample: orders report with join, aggregate and sort".

## Verify the latest update (Docker running)

No database changes this time; the backend image contains the engine, so rebuild it:

    docker compose up -d --build backend
    python3 tests/api_smoke_designer.py      # expect ALL DESIGNER CHECKS PASSED
    python3 tests/api_smoke_transforms.py    # earlier checks still pass
    python3 tests/api_smoke_sessions.py
    python3 tests/api_smoke_explore.py
    python3 tests/api_smoke_mappings.py
    python3 tests/api_smoke.py

## Run all tests

    python3 -m unittest discover -s tests -t .      # Python: engine, security, utilities, canvas model against the engine
    node --test tests/ui/*.test.js                  # JavaScript: canvas model and page behaviour (needs Node 18+; optional)
    python3 -m unittest tests.test_storedproc_m38 tests.test_storedproc_db_m38   # M38 Stored Procedure: the second module needs a PostgreSQL and a MySQL / MariaDB test
                                                    # database (objects: samples/sql/m38_*.sql; connection settings: DFX_M38_PG / DFX_M38_MYSQL, see docs/STORED_PROCEDURE.md); skipped when unreachable
    python3 -m pytest tests                         # everything above plus the newer pytest-style tests, including M41 workflows
    python3 tests/e2e_mysql_real.py                 # MySQL against a REAL server (needs pymysql and DFX_E2E_ADMIN_PASSWORD; see docs/MYSQL_CONNECTOR.md)

## Script task architecture and tests (M47)

    designer -> workflow API (validates against the policy) -> run queued in PostgreSQL -> existing background worker
      -> workflow engine (engine/workflow) -> activity shell_task / python_task -> engine/tasks (policy, executor)
      -> sandbox process -> result: workflow variables + workflow_task_executions + audit_events

    python3 -m pytest tests/test_script_tasks.py                  # real sandboxed processes (needs Linux with Landlock)
    python3 -m pytest tests/test_m47_api_db.py                    # permissions and audit (DATABASE_URL, DFX_SUPER_DSN)
    python3 tests/api_smoke_workflows_m47.py                      # running stack with DFX_TASK_POLICY set
    API=http://127.0.0.1:8000 python3 tests/browser/m47_ui.py     # real browser (Playwright), same stack

## Connections and secrets

A connection stores host, port, database and user, plus a secret REFERENCE such as
`env:DFX_SECRET_DEMO_PG`. The password itself is an environment variable of the process that
connects (see `docker-compose.yml`). Only variables starting with `DFX_SECRET_` can be referenced.
Set `DATAFLOWX_ALLOWED_DB_HOSTS=host1,host2` on any shared server to limit where connections may point.
Mappings refer to connections by name: `{"type": "pg_source", "config": {"connection": "demo_pg", "object": "public.customers_src"}}`.
Target strategies: `append`, `truncate_load` (needs `confirm_truncate: true`), `upsert` (needs `keys`).
A database target is loaded in one transaction: any database error fails the run and rolls it back.
The Stored Procedure transformation (M38) uses the same connections (PostgreSQL and MySQL / MariaDB only) and opens one extra connection for its calls; its metadata routes (`/connections/{id}/procedures`, `/procedure`, `/procedure/probe`) need no new secrets. Connection types: `postgres`, `mysql` (see Version M15) and `file` (see "Standard Source, Target and Connections"). Passwords typed in the UI are stored encrypted (`DATAFLOWX_SECRET_KEY`); a reference is still accepted.

## Run the engine (no Docker needed; Python 3.12)

    python3 -m unittest discover -s tests -t .
    python3 -m engine.cli validate samples/customer_load.json
    python3 -m engine.cli run samples/customer_load.json
    python3 -m engine.cli run samples/customer_load.json --param p_status=INACTIVE

Output appears in `samples/target_files/` (target file and rejected rows).

### Sample file folders

The `samples/` folder is the data root (Docker mounts it as `/data`). File paths in a mapping are relative to it:

| What | Folder | Example |
|---|---|---|
| Input files (sources, lookups, reference files) | `samples/source_files/` | `source_files/customers.csv` |
| Output files (targets, rejects) | `samples/target_files/` | `target_files/active_customers.csv` |

A path written as `/samples/source_files/customers.csv` is accepted and means the same file. A mapping saved before these
folders existed (`customers.csv`, `out/x.csv`) still runs: an input that is not found at the data root is looked up in `source_files/`,
and an `out/...` target is still written where it says (new mappings should use `target_files/`). Paths that leave the data root are still refused.
Generated output in `samples/target_files/` is ignored by git.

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

M32 Rank transformation: see the "Version M32" section of `NOTES.md`. Sample mapping `samples/m32_rank_transformation_test.json` (also a starter template); tests `tests/test_rank_m32.py`, `tests/ui/m32.test.js`.

M33 Web Service transformation (REST calls inside a mapping): see the "Version M33" section of `NOTES.md` and `docs/WEB_SERVICE_TRANSFORMATION.md`. Sample mapping `samples/m33_webservice_transformation_test.json` (also a starter template; run the local mock with `python3 -m tests.mock_ws_server --port 8089`); tests `tests/test_webservice_m33*.py`, `tests/ui/m33.test.js`, and against a running stack `tests/api_smoke_m33.py` and `tests/browser_m33.py`.

M35 Masking transformation: see the "Version M35" section of `NOTES.md` and the milestone index at the top of this file. Sample mapping `samples/m35_masking_transformation_test.json`; tests `tests/test_masking_m35.py`, `tests/ui/m35.test.js`, `tests/test_docs_sync.py`.
M36 Normalizer transformation: see the "Version M36" section of `NOTES.md`, [docs/NORMALIZER_TRANSFORMATION.md](docs/NORMALIZER_TRANSFORMATION.md) and the milestone index at the top of this file. Sample mapping `samples/m36_normalizer_test_mapping.json` (`M36_Normalizer_Test_Mapping`, six scenarios, files `samples/source_files/m36_normalizer_*.csv`); tests `tests/test_normalizer_m36.py`, `tests/ui/m36.test.js`; real-browser checks `tests/browser/m36_api_check.py`, `m36_ui.mjs`.

M40 Normalizer panel redesign: see the "Version M40" section of `NOTES.md`; sample `samples/m40_normalizer_test_mapping.json`; tests `tests/test_normalizer_m40.py`, `tests/ui/m40.test.js`.
M37 Sequence Generator transformation: see the "Version M37" section of `NOTES.md`, [docs/SEQUENCE_GENERATOR.md](docs/SEQUENCE_GENERATOR.md) and the milestone index at the top of this file. Sample mapping `samples/m37_sequence_generator_test.json` (`M37_Sequence_Generator_Test`, files `samples/source_files/m37_sequence_*.csv`; the deliberately failing end-value case is `tests/fixtures/m37_sequence_exhaustion_test.json`); tests `tests/test_sequence_m37.py`, `tests/ui/m37.test.js`; real-backend and real-browser checks `tests/browser/m37_api_check.py`, `m37_ui.py`.
M38 Stored Procedure transformation: see the "Version M38" section of `NOTES.md`, [docs/STORED_PROCEDURE.md](docs/STORED_PROCEDURE.md) and the milestone index at the top of this file. Sample mappings `samples/m38_stored_procedure_test_postgres.json` and `..._mysql.json` (`M38_Stored_Procedure_Test_PostgreSQL` / `_MySQL`; database scripts `samples/sql/m38_stored_procedure_*.sql`; input `samples/source_files/m38_customer_accounts.csv`); tests `tests/test_storedproc_m38.py`, `tests/test_storedproc_db_m38.py`, `tests/ui/m38.test.js`; real-backend and real-browser checks `tests/browser/m38_api_check.py`, `m38_ui.py`.
