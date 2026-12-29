"""Design-time validation. Returns {"errors": [...], "warnings": [...]}, each item {"node": id or None, "code", "message"}."""
from ..expression import ExpressionError, fields_in, params_in, parse
from ..files import config as file_config
from ..tasks.policy import check_task
from .catalog import (COMPONENTS, FILE_COMPONENTS, LOOPS, MAX_BRANCHES, MAX_ITERATIONS, MAX_NODES, MAX_WAIT_SECONDS, SCRIPT_TASKS, TERMINALS,
                      TERMINATE_STATUSES, TIME_UNITS, VARIABLE_TYPES)
from .model import Definition, WorkflowError, ports_of
from .values import NAME, cast, template_names

SYSTEM_NAMES = ("execution_id", "RUN_START", "RUN_DATE")
ERROR_NAMES = ("error_code", "error_message", "error_node", "error_details")
RESUMABLE = ("throw_error", "set_variable", "run_session", "call_workflow", "wait", "merge", "file_watcher", "wait_for_file") + SCRIPT_TASKS + LOOPS


def validate(spec, sessions=None, connections=None, workflows=None, task_environments=None, file_connections=None):
    """sessions: ids of the sessions that exist in the project (None = cannot be checked here).
    task_environments: the script task environments this organisation may use ({} = none, None = cannot be checked here)."""
    errors, warnings = [], []

    def err(node, code, message):
        errors.append({"node": node, "code": code, "message": message})

    def warn(node, code, message):
        warnings.append({"node": node, "code": code, "message": message})

    try:
        d = Definition(spec)
    except WorkflowError as exc:
        err(None, "STRUCTURE", str(exc))
        return {"errors": errors, "warnings": warnings}
    if len(d.nodes) > MAX_NODES:
        err(None, "TOO_LARGE", f"A workflow can have at most {MAX_NODES} steps.")
        return {"errors": errors, "warnings": warnings}
    label = lambda n: d.nodes[n]["name"]
    for nid in d.duplicates:
        err(nid, "DUPLICATE_ID", f"The step id '{nid}' is used twice.")
    for nid in d.nodes:
        if d.type(nid) not in COMPONENTS:
            err(nid, "UNKNOWN_TYPE", f"'{label(nid)}' has an unknown component type {d.type(nid)!r}.")
        if not NAME.match(nid):
            err(nid, "BAD_ID", f"The step id '{nid}' must use letters, digits and underscores and not start with a digit.")
    if errors:
        return {"errors": errors, "warnings": warnings}
    for e in d.bad_edges:
        err(None, "BAD_CONNECTION", f"A connection points at a step that does not exist: {e}.")

    # ---- declarations
    declared = {}
    for kind, items in (("parameter", d.parameters), ("variable", d.variables)):
        for v in items:
            name, vtype = v.get("name"), v.get("type", "string")
            if not isinstance(name, str) or not NAME.match(name):
                err(None, "BAD_VARIABLE", f"{kind} name {name!r} is not valid.")
                continue
            if name in declared or name in SYSTEM_NAMES or name in ERROR_NAMES:
                err(None, "BAD_VARIABLE", f"{kind} '{name}' is declared twice or uses a reserved name.")
            if vtype not in VARIABLE_TYPES:
                err(None, "BAD_VARIABLE", f"{kind} '{name}' has an unknown type {vtype!r}.")
                continue
            declared[name] = kind
            try:
                cast(v.get("default"), vtype, name)
            except ValueError as exc:
                err(None, "BAD_VARIABLE", f"Default of {kind} {exc}.")

    # ---- Start / End
    starts = [n for n in d.nodes if d.type(n) == "start"]
    ends = [n for n in d.nodes if d.type(n) == "end"]
    if not starts:
        err(None, "NO_START", "The workflow needs a Start component.")
    for n in starts[1:]:
        err(n, "MULTIPLE_START", "Only one Start component is allowed.")
    if not ends and not any(d.type(n) == "terminate" for n in d.nodes):
        err(None, "NO_END", "The workflow needs an End component.")

    # ---- connections
    seen_ports = set()
    for a, p, b in d.edges:
        if p not in ports_of(d.nodes[a]):
            err(a, "BAD_CONNECTION", f"'{label(a)}' has no output '{p}'.")
        if (a, p) in seen_ports:
            err(a, "BAD_CONNECTION", f"Output '{p}' of '{label(a)}' has more than one connection. Use Parallel Paths to fan out.")
        seen_ports.add((a, p))
        if d.type(b) in ("start", "catch"):
            err(b, "BAD_CONNECTION", f"'{label(b)}' cannot have an incoming connection.")
        body = d.body_port(a) == p
        if not body and d.region[a] != d.region[b]:
            err(a, "BOUNDARY", f"The connection from '{label(a)}' to '{label(b)}' crosses a loop or error-handler boundary.")
        if body and d.region[b] != a:
            err(a, "BOUNDARY", f"'{label(b)}' is also reachable from outside the {'loop body' if d.type(a) in LOOPS else 'error handler'} of '{label(a)}'.")
    for nid, inner, outer in d.overlaps:
        err(nid, "BOUNDARY", f"'{label(nid)}' belongs to both '{label(inner)}' and '{label(outer)}'.")

    # ---- cycles (drawn edges and forward jumps)
    state = {}

    def cyclic(n):
        state[n] = 1
        for _, _, m in d.all_out[n]:
            if state.get(m) == 1 or (m not in state and cyclic(m)):
                if state.get(m) == 1:
                    err(m, "CYCLE", f"'{label(m)}' is part of a cycle. Use a loop component, or a Jump to go back.")
                return False
        state[n] = 2
        return False

    for n in list(d.nodes):
        if n not in state:
            cyclic(n)
    if any(e["code"] == "CYCLE" for e in errors):
        return {"errors": errors, "warnings": warnings}

    # ---- mandatory outputs and reachability
    for nid in d.nodes:
        t = d.type(nid)
        for port in ports_of(d.nodes[nid]):
            if (nid, port) in seen_ports:
                continue
            optional_leaf = d.region[nid] is not None and (port in ("out", "done"))   # the end of an iteration / handler path
            if t in ("decision", "file_exists") and d.region[nid] is not None and any((nid, p) in seen_ports for p in ("true", "false")):
                optional_leaf = True      # inside a loop body / handler the other answer simply ends that path
            if t == "switch" and port == "default" and d.region[nid] is not None:
                optional_leaf = True
            if t == "throw_error":
                optional_leaf = True
            if not optional_leaf:
                what = {"timeout": "timeout path", "true": "True path", "false": "False path", "default": "default case", "body": "loop body", "done": "path after the loop"}.get(port, f"output '{port}'")
                if t == "switch" and port != "default":
                    what = f"case '{_case_value(d, nid, port)}'"
                if t == "parallel":
                    what = f"branch {port[1:]}"
                err(nid, "UNCONNECTED", f"'{label(nid)}': the {what} is not connected.")
    reachable = set()
    todo = list(starts) + [n for n in d.nodes if d.type(n) == "catch"] + list(d.back_jumps.values())
    while todo:
        n = todo.pop()
        if n not in reachable:
            reachable.add(n)
            todo.extend(e[2] for e in d.all_out[n])
    for n in d.nodes:
        if n not in reachable and starts:
            err(n, "UNREACHABLE", f"'{label(n)}' can never run: nothing leads to it from Start.")

    # ---- names visible to each step
    loop_names = {}
    for n in d.nodes:
        if d.type(n) in LOOPS:
            c = d.config(n)
            names = [c.get("index_variable") or "index"] + ([c.get("item_variable") or "item"] if d.type(n) == "for_each" else [])
            for name in names:
                if not NAME.match(str(name)) or name in declared or name in SYSTEM_NAMES:
                    err(n, "BAD_VARIABLE", f"'{label(n)}': loop variable name {name!r} is invalid or already used by a parameter or variable.")
            loop_names[n] = names

    def visible(n):
        names, owner, items, in_handler, seen = set(declared) | set(SYSTEM_NAMES), d.region[n], [], False, set()
        while owner is not None and owner not in seen:
            seen.add(owner)
            if d.type(owner) in LOOPS:
                names |= set(loop_names.get(owner, []))
                if d.type(owner) == "for_each":
                    items.append((d.config(owner).get("item_variable") or "item") + "_")
                owner = d.region[owner]
            else:
                in_handler = True
                owner = d.catch_level(owner)
        if in_handler:
            names |= set(ERROR_NAMES)
        return names, tuple(items)

    def check_expr(n, text, what, names=None, required=True):
        if text is None or str(text).strip() == "":
            if required:
                err(n, "MISSING", f"'{label(n)}': {what} is required.")
            return
        try:
            ast = parse(str(text))
        except ExpressionError as exc:
            err(n, "BAD_EXPRESSION", f"'{label(n)}': {what} is not a valid expression: {exc}")
            return
        if fields_in(ast):
            f = sorted(fields_in(ast))[0]
            err(n, "BAD_EXPRESSION", f"'{label(n)}': {what} uses '{f}'. Write variables with a $ sign: ${f}")
        known, prefixes = names or visible(n)
        for p in sorted(params_in(ast)):
            if p not in known and not p.startswith(prefixes or ("\0",)):
                err(n, "UNKNOWN_NAME", f"'{label(n)}': {what} uses ${p}, which is not a parameter, variable or loop variable available here.")

    def check_template(n, text, what):
        known, prefixes = visible(n)
        for p in sorted(template_names(text)):
            if p not in known and not p.startswith(prefixes or ("\0",)):
                err(n, "UNKNOWN_NAME", f"'{label(n)}': {what} uses ${{{p}}}, which is not available here.")

    def int_in(n, value, lo, hi, what):
        try:
            v = int(str(value))
        except (TypeError, ValueError):
            v = None
        if v is None or not lo <= v <= hi:
            err(n, "BAD_CONFIG", f"'{label(n)}': {what} must be a whole number from {lo} to {hi}.")

    variables = {v.get("name") for v in d.variables}

    # ---- per component
    for n, node in d.nodes.items():
        t, c = node["type"], node["config"]
        if t == "decision":
            check_expr(n, c.get("condition"), "the condition")
        elif t == "switch":
            check_expr(n, c.get("expression"), "the switch expression")
            cases = [x for x in c.get("cases") or [] if isinstance(x, dict)]
            if not cases:
                err(n, "NO_CASES", f"'{label(n)}': add at least one case.")
            ids, values = set(), {}
            for x in cases:
                cid, value = str(x.get("id") or ""), x.get("value")
                if not NAME.match(cid) or cid == "default" or cid in ids:
                    err(n, "BAD_CASE", f"'{label(n)}': case id {cid!r} is empty, repeated or reserved.")
                ids.add(cid)
                if value is None or str(value) == "":
                    err(n, "BAD_CASE", f"'{label(n)}': every case needs a value.")
                    continue
                key = case_key(value, bool(c.get("case_insensitive")))
                if key in values:
                    err(n, "DUPLICATE_CASE", f"'{label(n)}': the case value '{value}' is defined twice.")
                values[key] = True
        elif t == "parallel":
            int_in(n, c.get("branches", 2), 2, MAX_BRANCHES, "the number of branches")
            if c.get("failure_policy", "fail_fast") not in ("fail_fast", "wait_all"):
                err(n, "BAD_CONFIG", f"'{label(n)}': unknown failure policy.")
            branches = d.parallel_branches(n)
            owners = {}
            for port, steps in branches.items():
                for s in steps:
                    owners.setdefault(s, set()).add(port)
            for s, ports in sorted(owners.items()):
                if len(ports) > 1:
                    err(s, "NO_MERGE", f"'{label(s)}' is reached by several parallel branches of '{label(n)}'. Join them with a Merge / Join first.")
                st = d.type(s)
                if st == "end":
                    err(s, "NO_MERGE", f"A branch of '{label(n)}' reaches End without a Merge / Join: the other branches would be cut off.")
                if d.region[n] is None and st not in TERMINALS and st != "throw_error" and any((s, p) not in seen_ports for p in ports_of(d.nodes[s])):
                    err(s, "NO_MERGE", f"A branch of '{label(n)}' stops at '{label(s)}' without reaching a Merge / Join.")
        elif t == "merge":
            if len(d.all_in[n]) < 2:
                err(n, "BAD_MERGE", f"'{label(n)}': a Merge / Join needs at least two incoming connections.")
            if c.get("policy", "all") not in ("all", "any"):
                err(n, "BAD_CONFIG", f"'{label(n)}': unknown synchronisation policy.")
            if c.get("on_failure", "fail") not in ("fail", "continue"):
                err(n, "BAD_CONFIG", f"'{label(n)}': unknown failed-branch setting.")
        elif t == "wait":
            if c.get("unit", "seconds") not in TIME_UNITS:
                err(n, "BAD_CONFIG", f"'{label(n)}': the time unit must be seconds, minutes or hours.")
            raw = str(c.get("duration", "")).strip()
            if "$" in raw:
                check_expr(n, raw, "the duration")
            else:
                try:
                    secs = float(raw) * TIME_UNITS.get(c.get("unit", "seconds"), 1)
                    if not 0 <= secs <= MAX_WAIT_SECONDS:
                        raise ValueError
                except ValueError:
                    err(n, "BAD_CONFIG", f"'{label(n)}': the duration must be a number from 0 up to 7 days, or an expression with a $variable.")
        elif t == "jump":
            target = c.get("target")
            int_in(n, c.get("max_jumps", 10), 1, 1000, "the maximum number of jumps")
            if not target or target not in d.nodes:
                err(n, "BAD_JUMP", f"'{label(n)}': choose an existing target step.")
            elif target == n or d.type(target) in ("start", "catch"):
                err(n, "BAD_JUMP", f"'{label(n)}': '{label(target)}' cannot be a jump target.")
            elif d.region[target] != d.region[n]:
                err(n, "BAD_JUMP", f"'{label(n)}': the target must be in the same loop body / handler path as the Jump.")
            else:
                for p in d.nodes:
                    if d.type(p) == "parallel":
                        where = lambda x: tuple(sorted(k for k, s in d.parallel_branches(p).items() if x in s))
                        if where(n) != where(target):
                            err(n, "BAD_JUMP", f"'{label(n)}': a Jump cannot enter or leave a branch of '{label(p)}'.")
                if n in d.back_jumps and not any(d.type(s) in ("decision", "switch") for s in d.downstream(target) if n in d.reach([s])):
                    err(n, "BAD_JUMP", f"'{label(n)}' jumps back to '{label(target)}' with no Decision or Switch on the way, so it would always jump again.")
        elif t == "terminate":
            if c.get("status", "failed") not in TERMINATE_STATUSES:
                err(n, "BAD_CONFIG", f"'{label(n)}': unknown termination status.")
            check_template(n, c.get("reason"), "the reason")
        elif t in LOOPS:
            int_in(n, c.get("max_iterations", 100), 1, MAX_ITERATIONS, "the maximum number of iterations")
            if not d.owned.get(n):
                err(n, "BAD_LOOP", f"'{label(n)}': the loop body is empty.")
            if t == "for_each":
                _check_for_each(n, c, check_expr, err, label, int_in, connections)
            else:
                known, prefixes = visible(n)
                check_expr(n, c.get("condition"), "the loop condition", (known | set(loop_names.get(n, [])), prefixes))
                if t == "until" and c.get("check", "after") not in ("after", "before"):
                    err(n, "BAD_CONFIG", f"'{label(n)}': unknown condition check setting.")
        elif t in ("break", "continue"):
            if d.loop_of(n) is None:
                err(n, "OUTSIDE_LOOP", f"'{label(n)}': {t.title()} can only be used inside a loop body.")
        elif t == "end":
            if d.region[n] is not None:
                err(n, "BAD_END", f"'{label(n)}': End cannot be inside a loop body or error handler (use Terminate to stop there).")
            for o in c.get("outputs") or []:
                if o not in declared:
                    err(n, "UNKNOWN_NAME", f"'{label(n)}': output '{o}' is not a declared parameter or variable.")
        elif t == "throw_error":
            if not NAME.match(str(c.get("code") or "")):
                err(n, "BAD_CONFIG", f"'{label(n)}': the error code is required (letters, digits, underscores).")
            if not str(c.get("message") or "").strip():
                err(n, "MISSING", f"'{label(n)}': the error message is required.")
            check_template(n, c.get("message"), "the message")
        elif t == "catch":
            if c.get("recovery", "resume") not in ("resume", "stop_path", "fail"):
                err(n, "BAD_CONFIG", f"'{label(n)}': unknown recovery behaviour.")
            if c.get("scope", "workflow") not in ("workflow", "nodes"):
                err(n, "BAD_CONFIG", f"'{label(n)}': unknown error scope.")
            if not d.owned.get(n):
                err(n, "UNCONNECTED", f"'{label(n)}': connect the handler path.")
            if c.get("scope") == "nodes":
                scoped = c.get("nodes") or []
                if not scoped:
                    err(n, "BAD_SCOPE", f"'{label(n)}': choose the steps it protects.")
                for s in scoped:
                    if s not in d.nodes or d.type(s) == "catch":
                        err(n, "BAD_REFERENCE", f"'{label(n)}': protected step '{s}' does not exist.")
                    elif s in d.owned.get(n, ()):
                        err(n, "BAD_SCOPE", f"'{label(n)}' cannot protect its own handler path.")
                    elif c.get("recovery", "resume") == "resume" and d.type(s) not in RESUMABLE:
                        err(n, "BAD_SCOPE", f"'{label(n)}': '{label(s)}' chooses a path, so execution cannot resume after it. Use 'stop the failed path'.")
                if len({d.region[s] for s in scoped if s in d.nodes}) > 1:
                    err(n, "BAD_SCOPE", f"'{label(n)}': the protected steps must all be in the same loop body (or all outside loops).")
        elif t == "set_variable":
            rows = [a for a in c.get("assignments") or [] if isinstance(a, dict)]
            if not rows:
                err(n, "MISSING", f"'{label(n)}': add at least one assignment.")
            for a in rows:
                if a.get("name") not in variables:
                    err(n, "UNKNOWN_NAME", f"'{label(n)}': '{a.get('name')}' is not a declared workflow variable.")
                check_expr(n, a.get("expression"), f"the value of '{a.get('name')}'")
        elif t in FILE_COMPONENTS:
            _check_file_component(n, t, c, d, check_template, err, label, variables, file_connections)
        elif t in SCRIPT_TASKS:
            _check_script_task(n, t, c, check_expr, check_template, err, label, variables, task_environments)
        elif t == "call_workflow":
            if not c.get("workflow_id"):
                err(n, "MISSING", f"'{label(n)}': choose a workflow.")
            elif workflows is not None and str(c.get("workflow_id")) not in workflows:
                err(n, "BAD_REFERENCE", f"'{label(n)}': the workflow does not exist in this project or has no published version.")
            v = c.get("version", "latest")
            if v != "latest":
                int_in(n, v, 1, 1_000_000, "the version")
            for row in c.get("params") or []:
                if not row.get("name"):
                    err(n, "MISSING", f"'{label(n)}': a parameter mapping has no parameter name.")
                check_expr(n, row.get("expression"), f"the value of parameter '{row.get('name')}'")
            for row in c.get("outputs") or []:
                if row.get("name") not in variables or not row.get("from"):
                    err(n, "UNKNOWN_NAME", f"'{label(n)}': each output mapping needs a child output and a declared variable.")
        elif t == "run_session":
            if not c.get("session_id"):
                err(n, "MISSING", f"'{label(n)}': choose a session.")
            elif sessions is not None and str(c.get("session_id")) not in sessions:
                err(n, "BAD_REFERENCE", f"'{label(n)}': the session no longer exists in this project.")
            int_in(n, c.get("retries", 0), 0, 10, "retries")
            int_in(n, c.get("retry_interval_seconds", 30), 0, 3600, "the retry interval")
            if c.get("status_variable") and c["status_variable"] not in variables:
                err(n, "UNKNOWN_NAME", f"'{label(n)}': '{c['status_variable']}' is not a declared workflow variable.")

    watchers = [n for n in d.nodes if d.type(n) == "file_watcher"]
    for n in watchers[1:]:
        err(n, "MULTIPLE_WATCHERS", "Only one File Watcher is allowed in a workflow.")

    # ---- warnings
    catches = [n for n in d.nodes if d.type(n) == "catch"]
    for n in d.nodes:
        if d.type(n) == "throw_error":
            chain, cur = [n], d.region[n]
            while cur is not None and d.type(cur) in LOOPS:
                chain.append(cur)
                cur = d.region[cur]
            code = d.config(n).get("code")

            def handles(k):
                c = d.config(k)
                if c.get("codes") and not any(code_matches(p, code) for p in c["codes"]):
                    return False
                return c.get("scope", "workflow") == "workflow" or bool(set(chain) & set(c.get("nodes") or []))

            if not any(handles(k) for k in catches):
                warn(n, "UNHANDLED_ERROR", f"No Catch Error handles '{label(n)}': reaching it fails the workflow.")
        if d.type(n) == "for_each" and d.config(n).get("mode") == "parallel" and any(d.type(s) == "set_variable" for s in d.owned.get(n, ())):
            warn(n, "SHARED_VARIABLE", f"'{label(n)}' runs iterations in parallel and its body sets workflow variables, which all iterations share.")
    return {"errors": errors, "warnings": warnings}


def _check_script_task(n, kind, c, check_expr, check_template, err, label, variables, environments):
    if c.get("enabled") is False:             # it will not run: only its shape matters
        return
    for code, message in check_task(kind, c, environments):
        err(n, code, f"'{label(n)}': {message}")
    for i, arg in enumerate(c.get("arguments") or []):
        check_template(n, arg, f"argument {i + 1}")
    if kind == "shell_task" and c.get("command_type", "command") == "command":
        check_template(n, c.get("command"), "the command")
    for row in c.get("env") or []:
        check_template(n, row.get("value"), f"environment variable '{row.get('name')}'")
    if kind == "python_task":
        for row in c.get("inputs") or []:
            check_expr(n, row.get("expression"), f"the value of input '{row.get('name')}'")
    for row in c.get("outputs") or []:
        if row.get("name") not in variables or not str(row.get("from") or "").strip():
            err(n, "UNKNOWN_NAME", f"'{label(n)}': each output mapping needs a task output and a declared variable.")


def _check_file_component(n, kind, c, d, check_template, err, label, variables, file_connections):
    if kind == "file_watcher":
        before = d.all_in[n]
        if len(before) != 1 or d.type(before[0][0]) != "start":
            err(n, "BAD_TRIGGER", f"'{label(n)}': a File Watcher must be connected directly from Start, because it starts the workflow.")
    for row in c.get("outputs") or []:
        if row.get("name") not in variables or row.get("from") not in file_config.OUTPUTS[kind]:
            err(n, "UNKNOWN_NAME", f"'{label(n)}': each output mapping needs a file property and a declared variable.")
    if c.get("enabled") is False:             # it will not run: only its shape matters
        return
    for code, message in file_config.check(kind, c):
        err(n, code, f"'{label(n)}': {message}")
    if c.get("connection") and file_connections is not None and c["connection"] not in file_connections:
        err(n, "BAD_REFERENCE", f"'{label(n)}': file connection '{c['connection']}' does not exist.")
    for key, what in (("directory", "the directory path"), ("file_name", "the file name")):
        if kind == "file_watcher" and "${" in str(c.get(key) or ""):
            err(n, "BAD_CONFIG", f"'{label(n)}': {what} of a File Watcher cannot use ${{variables}}: nothing is running while it watches.")
        else:
            check_template(n, c.get(key), what)


def _check_for_each(n, c, check_expr, err, label, int_in, connections):
    source = c.get("source", "expression")
    if source == "expression":
        text = str(c.get("collection") or "").strip()
        if not text.startswith("$") or not NAME.match(text[1:]):
            err(n, "MISSING", f"'{label(n)}': the collection must be an array parameter or variable, for example $files.")
        else:
            check_expr(n, text, "the collection")
    elif source == "list":
        if not isinstance(c.get("items"), list) or not c["items"]:
            err(n, "MISSING", f"'{label(n)}': the list of items is empty.")
    elif source == "files":
        p = str(c.get("pattern") or "")
        if not p:
            err(n, "MISSING", f"'{label(n)}': enter a file name pattern, for example source_files/*.csv.")
        elif p.startswith(("/", "\\")) or ".." in p:
            err(n, "BAD_CONFIG", f"'{label(n)}': the pattern must stay inside the data folder.")
    elif source == "records":
        if not str(c.get("path") or ""):
            err(n, "MISSING", f"'{label(n)}': enter the delimited file to read records from.")
        if len(str(c.get("delimiter") or ",")) != 1:
            err(n, "BAD_CONFIG", f"'{label(n)}': the delimiter must be one character.")
    elif source == "tables":
        if not c.get("connection"):
            err(n, "MISSING", f"'{label(n)}': choose a database connection.")
        elif connections is not None and c["connection"] not in connections:
            err(n, "BAD_REFERENCE", f"'{label(n)}': connection '{c['connection']}' does not exist.")
    else:
        err(n, "BAD_CONFIG", f"'{label(n)}': unknown collection type.")
    if c.get("mode", "sequential") not in ("sequential", "parallel"):
        err(n, "BAD_CONFIG", f"'{label(n)}': the mode must be sequential or parallel.")
    int_in(n, c.get("max_concurrency", 4), 1, 32, "the maximum concurrency")


def case_key(value, insensitive=False):
    """Two case values that would match the same switch value are duplicates (1, '1' and 1.0 are one case)."""
    text = str(value)
    try:
        from decimal import Decimal
        d = Decimal(text.strip())
        if d.is_finite():
            return ("n", d.normalize())
    except ArithmeticError:
        pass
    return ("s", text.lower() if insensitive or text.strip().lower() in ("true", "false") else text)


def code_matches(pattern, code):
    p = str(pattern).strip()
    return str(code).startswith(p[:-1]) if p.endswith("*") else p == code


def _case_value(d, nid, port):
    for c in d.config(nid).get("cases") or []:
        if str(c.get("id")) == port:
            return c.get("value")
    return port
