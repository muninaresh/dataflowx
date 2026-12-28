"""The component catalogue: one definition used by validation, the API and the designer.

Sixteen orchestration components plus the activities that do work: Set Variable, Run Session, Call Workflow and (M47)
Shell / Command Task and Python Task."""

CATEGORIES = [
    ("lifecycle", "Workflow Lifecycle"),
    ("routing", "Conditional Routing"),
    ("parallel", "Parallel Execution"),
    ("looping", "Looping and Iteration"),
    ("control", "Execution Control"),
    ("errors", "Error Handling"),
    ("activities", "Activities"),
]

_TASK_DEFAULTS = {"description": "", "enabled": True, "environment": "", "arguments": [], "working_directory": "", "env": [], "env_refs": [],
                  "timeout_seconds": 60, "retries": 0, "retry_interval_seconds": 30, "continue_on_error": False,
                  "capture_stdout": True, "capture_stderr": True, "success_exit_codes": "0", "outputs": [], "service_account": "default",
                  "priority": "normal", "encoding": "utf-8", "log_output": "always", "rerun_if_interrupted": False}

# outputs: fixed output ports. "cases" / "branches" are computed from the configuration (model.ports_of).
COMPONENTS = {
    "start": ("Start", "lifecycle", "play", "Entry point; initialises variables.", ["out"], {}),
    "end": ("End", "lifecycle", "checkCircle", "Successful completion; records the outputs.", [], {"outputs": []}),
    "decision": ("Decision / If-Else", "routing", "branch", "True or False path from a condition.", ["true", "false"], {"condition": ""}),
    "switch": ("Switch / Case", "routing", "split", "One path out of many, with a default.", "cases",
               {"expression": "", "cases": [{"id": "c1", "value": ""}], "case_insensitive": False}),
    "parallel": ("Parallel Paths", "parallel", "layers", "Runs several branches at the same time.", "branches",
                 {"branches": 2, "failure_policy": "fail_fast"}),
    "merge": ("Merge / Join", "parallel", "union", "Waits for branches before continuing.", ["out"],
              {"policy": "all", "on_failure": "fail", "cancel_remaining": True}),
    "wait": ("Wait / Delay", "control", "clock", "Pauses without holding a worker.", ["out"], {"duration": "1", "unit": "seconds"}),
    "jump": ("Jump / Go To", "control", "rocket", "Continues at another step, with loop protection.", [], {"target": "", "max_jumps": 10}),
    "terminate": ("Terminate / Abort", "control", "xCircle", "Stops the whole workflow at once.", [], {"status": "failed", "reason": ""}),
    "for_each": ("For Each Loop", "looping", "list", "Runs its body once per item.", ["body", "done"],
                 {"source": "expression", "collection": "", "items": [], "pattern": "", "path": "", "delimiter": ",", "connection": "", "schema": "",
                  "item_variable": "item", "index_variable": "index", "mode": "sequential", "max_concurrency": 4, "max_iterations": 1000}),
    "while": ("While Loop", "looping", "refresh", "Repeats while a condition is true (checked first).", ["body", "done"],
              {"condition": "", "max_iterations": 100, "index_variable": "index"}),
    "until": ("Until Loop", "looping", "history", "Repeats until a condition becomes true.", ["body", "done"],
              {"condition": "", "max_iterations": 100, "check": "after", "index_variable": "index"}),
    "break": ("Break", "looping", "logout", "Leaves the nearest loop.", [], {}),
    "continue": ("Continue", "looping", "chevronRight", "Skips to the next iteration.", [], {}),
    "throw_error": ("Throw Error", "errors", "alert", "Raises a controlled error.", ["out"], {"code": "WORKFLOW_ERROR", "message": ""}),
    "catch": ("Catch Error", "errors", "shield", "Handles errors from chosen steps.", ["out"],
              {"scope": "workflow", "nodes": [], "codes": [], "recovery": "resume"}),
    "set_variable": ("Set Variable", "activities", "fx", "Assigns values to workflow variables.", ["out"],
                     {"assignments": [{"name": "", "expression": ""}]}),
    "run_session": ("Run Session", "activities", "database", "Runs an existing DataFlowX session.", ["out"],
                    {"session_id": "", "retries": 0, "retry_interval_seconds": 30, "rerun_if_interrupted": False, "status_variable": ""}),
    "call_workflow": ("Call Workflow", "activities", "branch", "Runs a published workflow of this project.", ["out"],
                      {"workflow_id": "", "version": "latest", "wait": True, "params": [], "outputs": []}),
    "shell_task": ("Shell / Command Task", "activities", "terminal", "Runs approved commands or scripts in a sandbox.", ["out"],
                   {**_TASK_DEFAULTS, "command_type": "command", "command": "", "script_path": ""}),
    "python_task": ("Python Task", "activities", "code", "Runs Python code or an approved script in a sandbox.", ["out"],
                    {**_TASK_DEFAULTS, "source": "inline", "code": "", "script_path": "", "interpreter": "", "inputs": [], "requirements": []}),
}

ORCHESTRATION_TYPES = [t for t in COMPONENTS if t not in ("set_variable", "run_session", "call_workflow", "shell_task", "python_task")]
LOOPS = ("for_each", "while", "until")
TERMINALS = ("end", "jump", "terminate", "break", "continue")   # no output port: the path ends here
VARIABLE_TYPES = ("string", "integer", "decimal", "boolean", "array")
TIME_UNITS = {"seconds": 1, "minutes": 60, "hours": 3600}
TERMINATE_STATUSES = ("succeeded", "failed", "cancelled", "aborted")
SCRIPT_TASKS = ("shell_task", "python_task")
ACTIVITY_TYPES = ("run_session", "call_workflow") + SCRIPT_TASKS     # work done outside the state machine
MAX_ITERATIONS = 10_000
MAX_BRANCHES = 10
MAX_NODES = 300
MAX_WAIT_SECONDS = 7 * 24 * 3600


def catalogue() -> dict:
    """The JSON the designer builds its palette and new nodes from."""
    return {"categories": [{"key": k, "label": v} for k, v in CATEGORIES],
            "components": [{"type": t, "label": c[0], "category": c[1], "icon": c[2], "description": c[3],
                            "outputs": c[4], "defaults": c[5], "orchestration": t in ORCHESTRATION_TYPES}
                           for t, c in COMPONENTS.items()]}
