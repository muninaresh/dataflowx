# Workflow orchestration (M41)

A workflow is a graph of steps inside a project: branches, parallel paths, loops, waits, jumps and error handling, plus the **Run Session** step that runs a published mapping through the same execution path as a session. Code: `engine/workflow/` (engine, no database), `backend/app/workflow_service.py` and `routes_workflows.py` (persistence, worker, API), `frontend/js/workflow_*.js` (designer), `db/migrations/012_workflows.sql`.

## Upgrade an existing installation

    ./db/migrate.sh                          # applies 012_workflows (four new tables; no existing table is changed)
    docker compose up -d --build backend     # the workflow worker runs inside the backend

## Use it

Project > **Workflows** > New (empty, or one of the three test workflows). In the designer, click or drag a component from the left palette, drag from a dot on a step to another step to connect them, and click a step to configure it. The panel below has **Properties**, **Workflow** (parameters and variables), **Validation** (click a message to go to the step) and **Run** (parameter values, start, Stop, status colours, errors, outputs, log, recent runs). Save creates a new revision; Run saves first and runs the latest revision.

A step's input is on its left. Every output is on its right; several outputs (True / False, cases, branches, Loop / Done) are stacked there, each with its name. An output holds one connection: connecting it again moves the link.

## Components

| Component | Type | Settings | Behaviour |
|---|---|---|---|
| Start | `start` | | Exactly one. Parameters and variables are initialised here. |
| End | `end` | outputs | Records the chosen variables in the run result. Several End steps are allowed. |
| Decision / If-Else | `decision` | condition | True or False path. The result must be true / false; an empty (NULL) result counts as false. |
| Switch / Case | `switch` | expression, cases, ignore case | Expression evaluated once; first matching case, else default. Duplicate cases are refused. |
| Parallel Paths | `parallel` | branches (2 to 10), failure policy | All branches start together. `fail_fast` cancels the others on an unhandled error; `wait_all` lets them finish first. |
| Merge / Join | `merge` | policy (`all` / `any`), on failure, cancel remaining | Waits for all branches, or continues on the first. With `wait_all` + on failure `continue`, one successful branch is enough and the error counts as handled. |
| Wait / Delay | `wait` | duration, unit | Seconds, minutes, hours; a number or an expression; at most 7 days. The run is stored and holds no thread while it only waits. |
| Jump / Go To | `jump` | target, maximum jumps | Forward: skips ahead. Backward: the target and everything after it run again. `JUMP_LIMIT` past the maximum. |
| For Each | `for_each` | source, item / index variable, mode, concurrency, maximum items | Sources: array variable or parameter, fixed list, files (pattern), records of a delimited file, tables of a connection. Parallel mode: 1 to 32 at once. |
| While | `while` | condition, maximum iterations | Condition checked before each iteration. |
| Until | `until` | condition, maximum iterations, check | Checked after each iteration (default, runs at least once) or before. |
| Break | `break` | | Leaves the nearest loop. |
| Continue | `continue` | | Next iteration of the nearest loop. |
| Terminate / Abort | `terminate` | status, reason | Ends the run as succeeded, failed, cancelled or aborted and stops everything else. |
| Throw Error | `throw_error` | code, message | Raises an error; `${name}` inserts a variable. |
| Catch Error | `catch` | scope, codes, recovery | Has no input; its path handles errors. Recovery: `resume`, `stop_path`, `fail`. |
| Set Variable | `set_variable` | assignments | Supporting step (not one of the sixteen). |
| Run Session | `run_session` | session, status variable, retries, interval | Supporting step: runs a session's published mapping. |
| Shell / Command Task | `shell_task` | environment, command or script, limits, outputs | Supporting step (M47); see [SCRIPT_TASKS.md](SCRIPT_TASKS.md). |
| Python Task | `python_task` | environment, code or script, interpreter, inputs, outputs | Supporting step (M47); see [SCRIPT_TASKS.md](SCRIPT_TASKS.md). |
| Call Workflow | `call_workflow` | workflow, version, wait, parameters, outputs | Supporting step: runs a published workflow of the project. |

Loop bodies start at the `body` output and the handler path at the Catch output; the designer draws a boundary around each. Steps inside a boundary cannot be connected to steps outside it; a path inside simply ends, and the loop continues from `done`.

## File Management (M48)

| Component | Type | Behaviour |
|---|---|---|
| File Watcher | `file_watcher` | Starts the workflow. Directly after Start, one per workflow. Publish, then **Start monitoring**. |
| Wait for File | `wait_for_file` | Suspends the run and re-checks on an interval until the file is ready or the wait times out. |
| File Exists | `file_exists` | One check; True or False path. |

A file is *ready* when its size and modification time have stayed the same for the stable duration. Paths are relative to the data folder or a *file* connection.

Error codes: `PATH_NOT_ALLOWED`, `FILE_ACCESS_DENIED`, `FILE_SYSTEM_ERROR`, `DIRECTORY_NOT_FOUND`, `CONNECTION_NOT_FOUND`, `FILE_WAIT_TIMEOUT`, `NO_TRIGGER_EVENT`, `FILE_CHECK_ERROR`, `VALUE_ERROR`.

API: `GET /workflows/{id}/file-watcher` (run.view), `POST /workflows/{id}/file-watcher/start` and `.../stop` (run.execute).

Settings: `DFX_FILE_WATCHER=0` (no monitor in this process), `DFX_FILE_WATCHER_THREADS` (watchers scanned at once, 4).

## Expressions and scope

Expressions use the mapping expression language; `$name` is a parameter or variable. Loops add the index and item variables (a record item also gives `$item_FIELD`); handlers add `$error_code`, `$error_message`, `$error_node`, `$error_details`; `$execution_id`, `$RUN_START`, `$RUN_DATE` are always there. Variables are workflow-wide: parallel branches and iterations share them (validation warns). Loop and error values are local to their frame, innermost first.

## Errors

1. A failing step looks for a Catch: one naming the step, then (for steps outside loops) a whole-workflow one; one with matching codes before a catch-all. A handler never catches its own errors.
2. Not caught inside a loop body or handler: the whole loop fails, and the loop step looks for a Catch in the same way. So a whole-workflow Catch acts like try / catch around the loop; name the step to handle it and keep looping.
3. Not caught at all: the run fails.

Error codes from the engine: `EXPRESSION_ERROR`, `VALUE_ERROR`, `COLLECTION_ERROR`, `LOOP_LIMIT`, `JUMP_LIMIT`, `JUMP_CONFLICT`, `STEP_LIMIT`; from Run Session: `SESSION_FAILED`, `SESSION_NOT_FOUND`, `SESSION_NOT_PUBLISHED`, `PERMISSION_DENIED`, `ACTIVITY_INTERRUPTED`, `ACTIVITY_ERROR`.

## Call Workflow (M42)

`call_workflow`: `workflow_id`, `version` (`latest` or a number), `wait`, `params` (child parameter and expression), `outputs` (variable and child output). Error codes: `CHILD_FAILED`, `CHILD_NOT_FOUND`, `CHILD_PARAMETERS`, `CHILD_DEPTH_LIMIT`.

Choose the child with **Choose a Published Workflow**: folders, breadcrumb, then the published workflows of that folder. The step keeps `workflow_id` (what runs) and, for display, `workflow_name`, `folder_id`, `folder_path`. Validation refuses a child that is deleted or unpublished, a version that was never published, and circular calls.

## Canvas, Go To and Run Session (M44)

The input is on the left and every output on the right; Parallel Paths, Switch, Decision and the loops name each output inside the step. A Go To is drawn as an arrow to its target (`config.target`). **Choose a Published Session** browses folders; a session is published when the mapping version it would run exists.

## Stop and Run history (M43)

**Stop** is the cancel request. The stored status stays `cancelled`; screens show **Stopping** (open and `cancel_requested`) and **Stopped** (`cancelled` and `cancel_requested`), and **Pending** for `queued`. **Run history** lists workflow runs above mapping runs.

## States

Steps: `pending`, `queued`, `running`, `waiting`, `completed`, `failed`, `skipped`, `cancelled`, `aborted`. Runs: `queued`, `running`, `waiting`, `succeeded`, `succeeded_with_warnings` (errors happened and were handled), `failed`, `cancelled`, `aborted`, `terminated`.

## Durability

The run state is saved in the database before activities start. A worker holds a 30 second lease, renewed while it works. After a restart, waiting runs resume. A Run Session that was in progress is **not** repeated (`ACTIVITY_INTERRUPTED`) unless the step allows it, because it may already have written data. Each activity checks the current permissions of the user who started the run.

Settings: `DFX_WORKFLOW_WORKER=0` (no worker in this process), `DFX_WORKFLOW_RUNS` (runs driven at once, 8), `DFX_WORKFLOW_ACTIVITIES` (steps at once, 16).

## API (all under `/api/v1`)

| Method and path | Purpose | Permission |
|---|---|---|
| `GET /workflow-components` | component catalogue | signed in |
| `GET`, `POST /projects/{id}/workflows` | list, create | asset.read / asset.write |
| `GET`, `PUT`, `DELETE /workflows/{id}` | open, save a revision (`base_revision` gives 409 on a stale save), delete | read / write / asset.delete |
| `POST /workflows/{id}/validate` | validate a definition | asset.read |
| `POST /workflows/{id}/run` | start (202) | run.execute |
| `GET /workflow-runs`, `GET /workflow-runs/{id}?after=n` | history, status and log | run.view |
| `POST /workflow-runs/{id}/cancel` | Stop | run.execute |

## Test workflows

All in `samples/`, also offered under New workflow. They use no database.

**DataFlowX Orchestration Integration Test** (`m41_orchestration_integration_test.json`; parameters `order_total` = 1500, `priority` = high; reads `samples/source_files/customer_batches/`):

1. Start, set variables.
2. Decision: 1500 > 1000, so the bulk route. Switch: `high`, so the fast lane.
3. Parallel Paths: two 2 second checks at the same time; Merge waits for both.
4. Wait 1 second.
5. For Each of three batch files; Continue skips the second.
6. While counts up and Break leaves at 3. Until runs twice.
7. Jump skips the manual step.
8. Throw Error `ORDER_REVIEW`; Catch Error records it and resumes; End.

Expected: `succeeded_with_warnings` in about 3 seconds. Outputs: route `bulk`, lane `fast`, customer_check and stock_check `passed`, files_done 2, counter 3, attempts 2, manual_step_ran false, recovered_code `ORDER_REVIEW`, recovered_message "Order total 1500 needs review after 2 attempts". Skipped: the standard route, normal and slow lanes, manual step.

**Abort test** (`m41_orchestration_abort_test.json`): two parallel paths; a guard ends in Terminate with status aborted while the slow path is still waiting. Expected: `aborted`, reason "Guard condition hit in <execution id>", slow step aborted, late step skipped.

**Failure test** (`m41_orchestration_failure_test.json`): an unhandled Throw Error. Expected: `failed`, "NO_STOCK: No stock for A-100".

## Tests

    python3 -m pytest tests/test_workflow_engine.py          # engine and samples, no database
    node --test tests/ui/workflow_designer.test.js           # designer (simulated browser)
    python3 tests/api_smoke_workflows.py                     # running stack with migration 012 (API=http://host:port/api/v1)

## Limitations

- No time-based scheduling; the only trigger is File Watcher (M48). See M42 in `NOTES.md` for publishing, restart, child workflows and their limits.
- Stop and Terminate cannot interrupt a mapping that has started; the run stays open until it stops.
- The records source reads delimited files only, not database queries. File sources see the server's data folder only.
- Parallel branches that write the same target or variable are not coordinated.
- Limits: 300 steps, 10 parallel branches, 1,000,000 characters per text variable, 10,000 items per collection, 200,000 step executions per run, 5,000 log entries (failures and the final line are still recorded).
- A session used by a workflow cannot be deleted until the workflow no longer refers to it; projects and folders with workflows cannot be deleted.
- The designer has no undo and no multi-select.
