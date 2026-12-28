# Shell / Command Task and Python Task (M47)

Two workflow steps under **Activities**. They run through the normal workflow engine and worker. They are **off until an administrator enables them**.

## Enabling

1. Run `./db/migrate.sh` (adds `015_script_tasks`).
2. Read [config/task_policy.json](../config/task_policy.json), the allowlist, and edit it. As shipped it applies to **every organisation** (`"organizations": ["*"]`). On a server where people can register themselves, replace `*` with your organisation id.
3. In `.env` set `DFX_TASK_POLICY=/app/config/task_policy.json`.
4. `docker compose up -d --build backend`
5. Check that the server can isolate tasks: `docker compose exec backend python -m engine.tasks.check`

If step 5 says Landlock is `NOT AVAILABLE`, tasks fail with `SANDBOX_UNAVAILABLE` and nothing is started. This depends on the host kernel and the container runtime's seccomp profile. An administrator can accept weaker isolation by setting `"require_landlock": false` in an environment **and** `DFX_TASK_ALLOW_NO_LANDLOCK=1`. Scripts are then limited only by Unix permissions and can read any world-readable file in the container, including the application code and mounted folders. Do not do this on a shared server.

## Who can do what

| Action | Permission | Roles |
|---|---|---|
| Add or edit a task (including inline code) | `asset.write` | as before |
| Start or restart a workflow with an enabled task | `run.execute` **and** `task.execute` (checked again before each task) | `org_admin`, `operator` |
| See the list of executions (no output) | `run.view` | as before |
| Read standard output and error | `task.output.view` (each look is audited) | `org_admin`, `operator` |

There is no separate approval step: whoever can edit a workflow can write code that an operator or administrator later runs. Set `allow_inline_python` to `false` to permit approved script files only.

## The policy file

| Key | Meaning |
|---|---|
| `organizations` | Organisation ids, or `*`. Empty or missing = nobody |
| `commands` | Name to program path. Only these names can be used in **Approved commands** mode. Do not list shells or interpreters |
| `scripts_dir` | Approved `.sh` / `.py` files. Keep it outside the File Explorer workspace and read-only |
| `work_root`, `work_root_writable` | Parent of the optional task working directory |
| `interpreters` | Name to Python path (`@server` = the server's own). Point at a virtual environment to isolate dependencies |
| `allow_inline_python`, `allow_inline_shell` | Both default to false |
| `env_names` | Patterns of plain environment variable names a task may set |
| `env_refs` | Name to secret reference (`env:DFX_SECRET_...`). Resolved at start, masked in output |
| `allowed_libraries` | Libraries a task may declare as required. **Nothing is ever installed** |
| `max_timeout_seconds`, `memory_mb`, `max_file_mb`, `max_processes`, `max_output_kb` | Limits (output is per stream, at most 1024 KB) |
| `network` | false = no sockets at all |
| `service_accounts` | Name to uid / gid. uid 0 is refused. Used when the server runs as root; otherwise tasks run as the server's user |
| `read_paths` | Extra folders a task may read |

Relative paths are relative to the policy file's folder. The file is read on each use, so edits need no restart.

## Isolation

Each program is started without a shell through `engine/tasks/sandbox.py`, which applies: an unprivileged user; `no_new_privs`; Landlock (read-only system folders, the interpreter and approved scripts; write access only to a private temporary folder, removed afterwards); a seccomp filter (no sockets unless `network`, no ptrace, mount, namespaces, bpf or io_uring); limits on memory, CPU time, file size, open files and processes; a clean environment (no server variables); a timeout; and killing of every process the task left behind.

This is **process isolation inside the backend container**, not a separate container or virtual machine. Tasks share the host kernel. Do not use it to run code from people you do not trust at all.

## Writing tasks

**Approved commands:** one command per line, for example `echo "Loading ${region}"`. There are no pipes, redirection, `;` or `$(...)`; writing one unquoted is an error. A line is split into arguments *before* `${name}` is substituted, so a value can never add a command. A value beginning with `-` is still read by the program as an option.

**Script files and inline shell:** pass values through **Execution arguments** or **Environment variables**. They are never pasted into script text.

**Python:**

```python
value = int(inputs["input_value"])        # "Input parameters": name = expression, for example $input_value
print("working")                          # standard output
result = {"doubled": value * 2}           # map with result.doubled
outputs["rows"] = 10                      # map with rows
```

**Output variables** map `status`, `exit_code`, `stdout`, `stderr`, and for Python `result`, `result.key` or a key of `outputs`, into declared workflow variables. Later steps use those variables. Mapped values appear in the run summary, which anyone with `run.view` can read.

## Failure, retry, stop

- Failure is a timeout or an exit code not in **Success exit codes**. For a failure path add **Catch Error** scoped to the step; or set **Continue on error** and branch on the status variable.
- Retries apply to failures, timeouts and environment errors. Policy refusals are not retried and are never ignored by Continue on error.
- **Stop** lets a running script finish. **Terminate** kills it.
- A task that was running when the service stopped is marked `interrupted` and is not repeated unless **Run again if the service restarts** is set.

## Monitoring

The workflow **Run** tab and **Run history** list every attempt. Select the task name for details and output. Output is shown when the task ends, not while it runs. It is kept in `workflow_task_executions`; there is no automatic clean-up.

Secret masking replaces the exact value and its base64 form. A script that transforms a secret before printing it defeats masking.
