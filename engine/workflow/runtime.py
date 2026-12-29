"""The execution state machine of one workflow run.

It does no I/O of its own beyond reading For Each collections, starts no threads and never sleeps. The caller
  * calls advance() to run every step that is ready; it returns the ACTIVITIES to start (work that takes time),
  * reports each one with complete_activity(),
  * and calls advance() again when next_wake() (a Wait or a retry delay) is reached.
The whole state is one JSON document (to_state / from_state), so a waiting run survives a restart.

A FRAME is one execution of one region: the main flow, one loop iteration, or one error handler. Inside a frame
every connection is resolved exactly once as taken, skipped or failed (dead-path elimination), which makes joins
deterministic however branches finish."""
import time
from collections import deque
from datetime import datetime, timezone

from ..expression import EvalError, ExpressionError, evaluate, parse
from ..files.config import UNITS as FILE_UNITS
from ..tasks.commands import parse_lines
from .catalog import ACTIVITY_TYPES, FILE_CHECKS, LOOPS, MAX_WAIT_SECONDS, SCRIPT_TASKS, TIME_UNITS
from .model import Definition, ports_of
from .sources import SourceError, list_files, read_records
from .validate import case_key, code_matches
from .values import cast, decode, encode, plain, render

PENDING, QUEUED, RUNNING, WAITING = "pending", "queued", "running", "waiting"
COMPLETED, FAILED, SKIPPED, CANCELLED, ABORTED = "completed", "failed", "skipped", "cancelled", "aborted"
ACTIVE = (QUEUED, RUNNING, WAITING)
DONE_STATUSES = ("succeeded", "succeeded_with_warnings", "failed", "cancelled", "aborted", "terminated")
MAX_STEPS = 200_000
# refusals a task's "continue on error" never swallows: they are about permission, not about the script
NEVER_IGNORED = ("PERMISSION_DENIED", "POLICY_DENIED", "COMMAND_NOT_ALLOWED", "PATH_NOT_ALLOWED", "ENV_NOT_ALLOWED",
                 "SANDBOX_UNAVAILABLE", "TASKS_DISABLED", "TASK_CANCELLED")
RETRYABLE = ("TASK_FAILED", "TASK_TIMEOUT", "ENVIRONMENT_ERROR", "ACTIVITY_ERROR")
_KEPT = ("error", "handled", "chosen", "output", "child_run_id", "disabled", "ignored_error")
MAX_EVENTS = 5_000
STEP_BUDGET = 500          # steps per advance(): a long loop hands control back, so cancel, heartbeat and saving happen


class ActivityError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def _key(edge):
    return "|".join(edge)


class Runtime:
    def __init__(self, spec, params=None, *, execution_id="local", data_root=".", list_tables=None, clock=time.time, trigger=None):
        self.d = Definition(spec)
        self.trigger = trigger              # M48: the file event that started this run (None: started by a user or a parent)
        self.data_root, self.list_tables, self.clock = data_root, list_tables, clock
        self.execution_id = str(execution_id)
        self.events, self.new_events = [], []
        self.queue = deque()
        self.stopping = False              # cancel / terminate asked: finish what runs, start nothing
        self.frames, self.next_frame, self.status, self.reason = {}, 1, None, None
        self.errors, self.steps, self.seq, self.outputs, self.jumps, self.activities = [], 0, 0, {}, {}, []
        self.seen = {}                      # last status of steps whose iteration frame has been trimmed
        now = datetime.fromtimestamp(clock(), timezone.utc).replace(tzinfo=None, microsecond=0)
        self.variables = {"execution_id": self.execution_id, "RUN_START": now, "RUN_DATE": now.date()}
        self.types = {}
        self._input_params = dict(params or {})

    # ------------------------------------------------------------------ start / persistence
    def start(self):
        given = self._input_params
        unknown = set(given) - {p.get("name") for p in self.d.parameters}
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
        for kind, items in (("parameter", self.d.parameters), ("variable", self.d.variables)):
            for v in items:
                name, vtype = v["name"], v.get("type", "string")
                value = given[name] if kind == "parameter" and name in given else v.get("default")
                self.variables[name] = cast(value, vtype, name)
                self.types[name] = vtype
        self._log(None, None, "workflow_started", "Workflow started", {"parameters": plain({p["name"]: self.variables[p["name"]] for p in self.d.parameters})})
        self._open_frame("root", None, None, 0, {})
        return self

    def to_state(self):
        return encode({"frames": self.frames, "next_frame": self.next_frame, "queue": [list(q) for q in self.queue],
                       "variables": self.variables, "types": self.types, "status": self.status, "reason": self.reason,
                       "errors": self.errors, "steps": self.steps, "seq": self.seq, "outputs": self.outputs, "jumps": self.jumps, "seen": self.seen})

    @classmethod
    def from_state(cls, spec, state, **kw):
        rt = cls(spec, **kw)
        s = decode(state)
        rt.frames, rt.next_frame, rt.queue = s["frames"], s["next_frame"], deque(tuple(q) for q in s["queue"])
        rt.variables, rt.types, rt.status, rt.reason = s["variables"], s["types"], s["status"], s["reason"]
        rt.errors, rt.steps, rt.seq, rt.outputs, rt.jumps = s["errors"], s["steps"], s["seq"], s["outputs"], s["jumps"]
        rt.seen = s.get("seen", {})
        return rt

    def recover(self):
        """After a restart: an activity that was running is not repeated blindly (it may already have written data)."""
        lost = [(fid, nid) for fid, f in self.frames.items() if f["status"] == "active"
                for nid, ns in f["nodes"].items() if ns["status"] == RUNNING and self.d.type(nid) in ACTIVITY_TYPES]
        for fid, nid in lost:
            if self.finished or self.frames[fid]["nodes"][nid]["status"] != RUNNING:
                continue
            if self.d.type(nid) == "call_workflow" or self.d.type(nid) in FILE_CHECKS or self.d.config(nid).get("rerun_if_interrupted"):   # a child is started only once per call; a file check only reads
                self._log(fid, nid, "node_requeued", "Running again after a service restart")
                self._queue(fid, nid)
            else:
                self._fail(fid, nid, "ACTIVITY_INTERRUPTED", "The service stopped while this step was running; check what it wrote before running it again.")

    # ------------------------------------------------------------------ logging / helpers
    def _log(self, fid, nid, event, message, data=None, level="info"):
        self.seq += 1
        if self.seq > MAX_EVENTS and event not in ("workflow_finished", "node_failed", "error_caught"):
            return
        self.new_events.append({"seq": self.seq, "at": datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="milliseconds"),
                                "frame": self.frames[fid]["path"] if fid in self.frames else None, "node": nid,
                                "event": event, "level": level, "message": message, "data": data})

    def take_events(self):
        out, self.new_events = self.new_events, []
        self.events.extend(out)
        return out

    @property
    def finished(self):
        return self.status is not None

    def next_wake(self):
        times = [ns["wake_at"] for f in self.frames.values() if f["status"] == "active"
                 for ns in f["nodes"].values() if ns["status"] == WAITING and ns.get("wake_at") is not None]
        return min(times) if times else None

    def context(self, fid):
        """Variables visible in a frame: workflow values, then the loop / error values of the frames around it (innermost wins)."""
        chain = []
        while fid is not None:
            chain.append(self.frames[fid])
            fid = self.frames[fid]["parent"]
        ctx = dict(self.variables)
        for f in reversed(chain):
            ctx.update(f["locals"])
        return ctx

    def eval(self, fid, text, extra=None):
        ctx = self.context(fid)
        ctx.update(extra or {})
        return evaluate(parse(str(text)), {}, ctx)

    def _bool(self, fid, text, extra=None):
        v = self.eval(fid, text, extra)
        if v is not None and not isinstance(v, bool):
            raise EvalError(f"the condition {text!r} gives {v!r}, not true or false")
        return v is True                     # an empty (unknown) result counts as not true, like a Filter

    # ------------------------------------------------------------------ frames
    def _open_frame(self, kind, parent, owner, index, locals_, **extra):
        fid = f"f{self.next_frame}"
        self.next_frame += 1
        if kind == "root":
            path = "main"
        else:
            base = self.frames[parent]["path"]
            path = f"{base}/{owner}[{index}]" if kind == "iteration" else f"{base}/{owner}"
        region = None if kind == "root" else owner
        frame = {"id": fid, "kind": kind, "parent": parent, "owner": owner, "index": index, "path": path, "locals": locals_,
                 "status": "active", "edges": {}, "deferred": [], "open_handlers": 0,
                 "nodes": {n: {"status": PENDING, "runs": 0} for n in self.d.members(region)}, **extra}
        self.frames[fid] = frame
        for n in self.d.entries(region):
            self._queue(fid, n)
        return fid

    def _queue(self, fid, nid):
        ns = self.frames[fid]["nodes"][nid]
        ns["status"] = QUEUED
        ns.pop("wake_at", None)
        self.queue.append((fid, nid))

    def _cancel_frame(self, fid, status=CANCELLED):
        f = self.frames[fid]
        if f["status"] != "active":
            return
        for child in [c for c in self.frames.values() if c["parent"] == fid and c["status"] == "active"]:
            self._cancel_frame(child["id"], status)
        for nid, ns in f["nodes"].items():
            if ns["status"] in ACTIVE:
                self._cancel_node(fid, nid, status)
            elif ns["status"] == PENDING:
                ns["status"] = SKIPPED
        f["status"] = "cancelled"

    def _cancel_node(self, fid, nid, status=CANCELLED):
        ns = self.frames[fid]["nodes"][nid]
        ns["status"] = status
        ns.pop("wake_at", None)
        self.queue = deque(q for q in self.queue if q != (fid, nid))
        self._log(fid, nid, f"node_{status}", f"{self.d.nodes[nid]['name']} {status}", level="warn")
        for child in [c for c in self.frames.values() if c["parent"] == fid and c["status"] == "active" and c.get("node", c["owner"]) == nid]:
            if child["kind"] == "handler":
                self.frames[fid]["open_handlers"] -= 1
            self._cancel_frame(child["id"], status)

    # ------------------------------------------------------------------ main loop
    def advance(self):
        self.activities = []
        if self.stopping:
            return []
        now = self.clock()
        due = sorted(((ns["wake_at"], fid, nid) for fid, f in self.frames.items() if f["status"] == "active"
                      for nid, ns in f["nodes"].items() if ns["status"] == WAITING and ns.get("wake_at") is not None and ns["wake_at"] <= now),
                     key=lambda x: (x[0], int(x[1][1:])))
        for _, fid, nid in due:
            ns = self.frames[fid]["nodes"][nid]
            if self.finished or ns["status"] != WAITING:
                continue
            if self.d.type(nid) == "wait_for_file":        # M48: look for the file again
                ns["status"] = RUNNING
                ns.pop("wake_at", None)
                self._file_activity(fid, nid, "wait_for_file")
            elif self.d.type(nid) == "run_session" or self.d.type(nid) in SCRIPT_TASKS:     # retry delay over
                self._queue(fid, nid)
            elif self.d.type(nid) == "call_workflow":      # look at the child run again
                ns["status"] = RUNNING
                ns.pop("wake_at", None)
                self._call_activity(fid, nid)
            else:
                self._complete(fid, nid, ["out"])
        stop_at = self.steps + STEP_BUDGET
        while not self.finished:
            while self.queue and not self.finished and self.steps < stop_at:
                fid, nid = self.queue.popleft()
                if self.frames[fid]["status"] == "active" and self.frames[fid]["nodes"][nid]["status"] == QUEUED:
                    self._run(fid, nid)
            if self.finished:
                break
            if self.steps >= stop_at and self.queue:        # hand back only while there is queued work to come back for
                break
            if not self._settle():
                break
        return self.activities if not self.finished else []

    def _settle(self):
        """Close frames that have nothing left to do (innermost first). True when that produced new work."""
        for fid in sorted(self.frames, key=lambda x: -int(x[1:])):
            f = self.frames.get(fid)
            if not f or f["status"] != "active" or f["open_handlers"] or any(ns["status"] in ACTIVE for ns in f["nodes"].values()):
                continue
            if any(c["parent"] == fid and c["status"] == "active" for c in self.frames.values()):
                continue
            for nid, ns in f["nodes"].items():
                if ns["status"] == COMPLETED and self.d.type(nid) == "merge" and self.d.config(nid).get("on_failure") == "continue":
                    self._tolerate(fid, nid)
            unhandled = [e for e in f["deferred"] if not e.get("tolerated")]
            if unhandled:
                self._frame_failed(fid, unhandled[0])
            else:
                f["status"] = "completed"
                for ns in f["nodes"].values():
                    if ns["status"] == PENDING:
                        ns["status"] = SKIPPED
                self._frame_completed(fid)
            return True
        return False

    def _frame_completed(self, fid):
        f = self.frames[fid]
        if f["kind"] == "root":
            handled = bool(self.errors)
            self._finish("succeeded_with_warnings" if handled else "succeeded", f"{len(self.errors)} error(s) were handled" if handled else None)
        elif f["kind"] == "iteration":
            self._iteration_done(f)
        else:
            self._handler_done(f)

    # ------------------------------------------------------------------ connections
    def _resolve_outputs(self, fid, nid, states):
        """states: {port: taken|skipped|failed}. Marks each outgoing connection, then looks at the targets."""
        f = self.frames[fid]
        targets = []
        for edge in self.d.all_out[nid]:
            if edge[2] in f["nodes"]:
                f["edges"][_key(edge)] = states.get(edge[1], states.get("*", "skipped"))
                targets.append(edge[2])
        for t in targets:
            self._consider(fid, t)

    def _consider(self, fid, nid):
        f = self.frames[fid]
        ns = f["nodes"][nid]
        if ns["status"] != PENDING:
            return
        states = [f["edges"].get(_key(e)) for e in self.d.all_in[nid]]
        cfg, is_merge = self.d.config(nid), self.d.type(nid) == "merge"
        tolerant = cfg.get("on_failure") == "continue"
        if is_merge and cfg.get("policy", "all") == "any" and "taken" in states and (tolerant or "failed" not in states):
            if tolerant:
                self._tolerate(fid, nid)
            self._queue(fid, nid)
            if cfg.get("cancel_remaining", True):
                self._cancel_branches(fid, nid)
            return
        if None in states:
            return
        if "failed" in states and not (is_merge and cfg.get("on_failure") == "continue" and "taken" in states):
            ns["status"] = SKIPPED
            self._log(fid, nid, "node_skipped", f"{self.d.nodes[nid]['name']} skipped: an earlier step failed", level="warn")
            self._resolve_outputs(fid, nid, {"*": "failed"})
        elif "taken" in states:
            if "failed" in states:                        # the merge accepts the failed branch
                self._tolerate(fid, nid)
            self._queue(fid, nid)
        else:
            ns["status"] = SKIPPED
            self._log(fid, nid, "node_skipped", f"{self.d.nodes[nid]['name']} skipped")
            self._resolve_outputs(fid, nid, {"*": "skipped"})

    def _tolerate(self, fid, merge):
        """A Merge set to continue accepts the errors of the branches leading to it."""
        before = self.d.upstream(merge)
        for e in self.frames[fid]["deferred"]:
            if e["node"] in before and not e.get("tolerated"):
                e["tolerated"] = True
                self.errors.append({**{k: v for k, v in e.items() if k != "tolerated"}, "handled": True, "handled_by": merge})

    def _cancel_branches(self, fid, merge):
        """Merge 'continue when any branch completes': stop what is still running on the other branches."""
        f = self.frames[fid]
        before = self.d.upstream(merge)
        forks = {p for p in before if self.d.type(p) == "parallel"}
        inside = set()
        for p in forks:
            for steps in self.d.parallel_branches(p).values():
                inside |= steps & before
        for nid in inside:
            ns = f["nodes"].get(nid)
            if ns and ns["status"] in ACTIVE + (PENDING,):
                if ns["status"] in ACTIVE:
                    self._cancel_node(fid, nid)
                else:
                    ns["status"] = CANCELLED

    def _complete(self, fid, nid, ports, note=None):
        ns = self.frames[fid]["nodes"][nid]
        ns["status"] = COMPLETED
        ns.pop("wake_at", None)
        self._log(fid, nid, "node_completed", note or f"{self.d.nodes[nid]['name']} completed")
        self._resolve_outputs(fid, nid, {p: "taken" for p in ports} | ({"jump": "taken"} if self.d.type(nid) == "jump" else {}))

    # ------------------------------------------------------------------ errors
    def _fail(self, fid, nid, code, message, details=None, origin=None):
        f = self.frames[fid]
        ns = f["nodes"][nid]
        ns["status"] = FAILED
        ns.pop("wake_at", None)
        error = {"code": code, "message": str(message)[:2000], "node": origin["node"] if origin else nid,
                 "frame": origin["frame"] if origin else f["path"], "details": details, "execution_id": self.execution_id}
        ns["error"] = {"code": code, "message": error["message"]}
        self._log(fid, nid, "node_failed", f"{self.d.nodes[nid]['name']} failed: {code}: {error['message']}", plain(error), level="error")
        tried = list(origin.get("tried", [])) if origin else []
        error["tried"] = tried
        handler = self._find_handler(fid, nid, code, tried)
        if handler:
            self.errors.append({**error, "handled": True, "handled_by": handler})
            ns["handled"] = True
            f["open_handlers"] += 1
            self._log(fid, handler, "error_caught", f"{self.d.nodes[handler]['name']} handles {code} from {nid}", level="warn")
            locals_ = {"error_code": code, "error_message": error["message"], "error_node": error["node"],
                       "error_details": "" if details is None else str(details)}
            self._open_frame("handler", fid, handler, 0, locals_, node=nid, error=error)
            return
        forks = [p for p in f["nodes"] if self.d.type(p) == "parallel" and nid in self.d.parallel_scope(p)]
        if any(self.d.config(p).get("failure_policy") == "wait_all" for p in forks):
            f["deferred"].append(error)                   # the other branches run on; the frame fails afterwards unless a Merge accepts it
            self._resolve_outputs(fid, nid, {"*": "failed"})
        else:
            self._frame_failed(fid, error)

    def _find_handler(self, fid, nid, code, tried=()):
        walk = self.frames[fid]
        active_handlers = set()
        while walk:                                        # a handler never catches its own errors
            if walk["kind"] == "handler":
                active_handlers.add(walk["owner"])
            walk = self.frames.get(walk["parent"])
        level = self.d.region[nid]
        named, general = [], []
        for cid in self.d.nodes:
            if self.d.type(cid) != "catch" or cid in active_handlers or cid in tried:
                continue
            cfg = self.d.config(cid)
            if cfg.get("codes") and not any(code_matches(p, code) for p in cfg["codes"]):
                continue
            if cfg.get("scope") == "nodes":
                if nid in (cfg.get("nodes") or []):
                    named.append(cid)
            elif level is None:
                general.append(cid)
        ranked = named or general                          # steps named explicitly win; then a filtered handler wins over a catch-all
        ranked.sort(key=lambda c: 0 if self.d.config(c).get("codes") else 1)
        return ranked[0] if ranked else None

    def _frame_failed(self, fid, error):
        f = self.frames[fid]
        self._cancel_frame(fid)
        f["status"] = "failed"
        if f["kind"] == "root":
            self.errors.append({**error, "handled": False})
            self._finish("failed", f"{error['code']}: {error['message']}")
            return
        parent = self.frames[f["parent"]]
        if f["kind"] == "handler":
            parent["open_handlers"] -= 1
            nid = f["node"]
            self._log(parent["id"], f["owner"], "handler_failed", f"Error handler failed: {error['code']}", level="error")
            error = {**error, "tried": list(error.get("tried", [])) + [f["owner"]]}     # that handler is not tried again
        else:
            nid = f["owner"]
            for sibling in [c for c in self.frames.values() if c["parent"] == parent["id"] and c["owner"] == nid and c["status"] == "active"]:
                self._cancel_frame(sibling["id"])
        self._fail(parent["id"], nid, error["code"], error["message"], error.get("details"), origin=error)

    def _handler_done(self, f):
        parent, nid, cid = self.frames[f["parent"]], f["node"], f["owner"]
        parent["open_handlers"] -= 1
        recovery = self.d.config(cid).get("recovery", "resume")
        self._log(parent["id"], cid, "handler_completed", f"{self.d.nodes[cid]['name']} finished ({recovery})")
        if recovery == "fail":
            error = f["error"]
            self.errors = [e for e in self.errors if not (e.get("handled_by") == cid and e["node"] == error["node"])]
            self._frame_failed(parent["id"], {**error, "tried": list(error.get("tried", [])) + [cid]})
        elif recovery == "resume" and self.d.type(nid) not in ("decision", "switch", "parallel", "file_exists"):
            self._resolve_outputs(parent["id"], nid, {"done" if self.d.type(nid) in LOOPS else "out": "taken"})
        else:
            self._resolve_outputs(parent["id"], nid, {"*": "skipped"})

    # ------------------------------------------------------------------ steps
    def _run(self, fid, nid):
        self.steps += 1
        node = self.d.nodes[nid]
        t, cfg = node["type"], node["config"]
        ns = self.frames[fid]["nodes"][nid]
        ns["status"] = RUNNING
        ns["runs"] += 1
        if self.steps > MAX_STEPS:
            self._finish("failed", f"STEP_LIMIT: more than {MAX_STEPS} steps were executed", ABORTED)
            return
        self._log(fid, nid, "node_started", f"{node['name']} started")
        try:
            getattr(self, f"_do_{t}")(fid, nid, cfg)
        except (ExpressionError, EvalError) as exc:
            self._fail(fid, nid, "EXPRESSION_ERROR", str(exc))
        except ArithmeticError as exc:              # e.g. a decimal overflow
            self._fail(fid, nid, "EXPRESSION_ERROR", f"the calculation failed: {type(exc).__name__}")
        except SourceError as exc:
            self._fail(fid, nid, "COLLECTION_ERROR", str(exc))
        except ValueError as exc:
            self._fail(fid, nid, "VALUE_ERROR", str(exc))

    def _do_start(self, fid, nid, cfg):
        self._complete(fid, nid, ["out"])

    def _do_merge(self, fid, nid, cfg):
        self._complete(fid, nid, ["out"])

    def _do_end(self, fid, nid, cfg):
        values = {name: self.variables.get(name) for name in cfg.get("outputs") or []}
        self.outputs.update(plain(values))
        self._complete(fid, nid, [], f"{self.d.nodes[nid]['name']} reached")

    def _do_decision(self, fid, nid, cfg):
        answer = self._bool(fid, cfg["condition"])
        port = "true" if answer else "false"
        self.frames[fid]["nodes"][nid]["chosen"] = port
        self._complete(fid, nid, [port], f"Condition is {port}")

    def _do_switch(self, fid, nid, cfg):
        value = self.eval(fid, cfg["expression"])           # evaluated once
        insensitive = bool(cfg.get("case_insensitive"))
        port = "default"
        if value is not None:
            if isinstance(value, bool):
                wanted = ("s", "true" if value else "false")
            elif isinstance(value, str):
                wanted = ("s", value.lower() if insensitive or value.strip().lower() in ("true", "false") else value)
            else:
                wanted = case_key(value, insensitive)
            for c in cfg.get("cases") or []:
                key = case_key(c.get("value"), insensitive)
                # a text value matches the case written the same way; a number matches numerically
                if key == wanted or (isinstance(value, str) and (str(c.get("value")) == value or (insensitive and str(c.get("value")).lower() == value.lower()))):
                    port = str(c["id"])
                    break
        self.frames[fid]["nodes"][nid]["chosen"] = port
        chosen = "default" if port == "default" else next(str(c["value"]) for c in cfg["cases"] if str(c["id"]) == port)
        self._complete(fid, nid, [port], f"Value {render('${v}', {'v': value})!r} chose {chosen!r}")

    def _do_parallel(self, fid, nid, cfg):
        ports = ports_of(self.d.nodes[nid])
        self._complete(fid, nid, ports, f"Started {len(ports)} parallel branches")

    def _do_set_variable(self, fid, nid, cfg):
        changed = {}
        for a in cfg.get("assignments") or []:
            name = a["name"]
            if name not in self.types:
                raise ValueError(f"'{name}' is not a declared variable")
            value = cast(self.eval(fid, a["expression"]), self.types[name], name)
            self.variables[name] = changed[name] = value
        self._complete(fid, nid, ["out"], "Set " + ", ".join(f"{k} = {render('${v}', {'v': v})}" for k, v in changed.items())[:500])

    def _do_wait(self, fid, nid, cfg):
        raw = str(cfg.get("duration", "0"))
        value = self.eval(fid, raw) if "$" in raw else raw
        try:
            seconds = float(value) * TIME_UNITS[cfg.get("unit", "seconds")]
        except (TypeError, ValueError):
            raise ValueError(f"the wait duration {value!r} is not a number")
        if not 0 <= seconds <= MAX_WAIT_SECONDS:
            raise ValueError(f"the wait duration must be from 0 to 7 days, got {seconds} seconds")
        ns = self.frames[fid]["nodes"][nid]
        ns["status"], ns["wake_at"] = WAITING, self.clock() + seconds
        self._log(fid, nid, "node_waiting", f"Waiting {value} {cfg.get('unit', 'seconds')}")

    def _do_jump(self, fid, nid, cfg):
        target = cfg["target"]
        key = f"{fid}:{nid}"
        self.jumps[key] = self.jumps.get(key, 0) + 1
        limit = int(cfg.get("max_jumps", 10))
        if self.jumps[key] > limit:
            self._fail(fid, nid, "JUMP_LIMIT", f"jumped more than {limit} times")
            return
        if nid not in self.d.back_jumps:
            self._complete(fid, nid, [], f"Jumping to {self.d.nodes[target]['name']}")
            return
        # backwards: everything from the target onwards becomes runnable again
        f = self.frames[fid]
        redo = self.d.downstream(target) & set(f["nodes"])
        if any(f["nodes"][n]["status"] in ACTIVE for n in redo if n != nid):
            self._fail(fid, nid, "JUMP_CONFLICT", "cannot jump back while steps after the target are still running")
            return
        for n in redo:
            f["nodes"][n]["status"] = PENDING
            for e in self.d.all_out[n]:
                f["edges"].pop(_key(e), None)
        self._log(fid, nid, "node_completed", f"Jumping back to {self.d.nodes[target]['name']} (jump {self.jumps[key]} of at most {limit})")
        self._queue(fid, target)

    def _do_terminate(self, fid, nid, cfg):
        status = cfg.get("status", "failed")
        reason = render(cfg.get("reason"), self.context(fid)) or f"Stopped by {self.d.nodes[nid]['name']}"
        self.frames[fid]["nodes"][nid]["status"] = COMPLETED
        self._log(fid, nid, "node_completed", f"Terminate ({status}): {reason}", level="info" if status == "succeeded" else "warn")
        self._finish(status, reason, ABORTED if status == "aborted" else CANCELLED)

    def _do_throw_error(self, fid, nid, cfg):
        self._fail(fid, nid, cfg.get("code") or "WORKFLOW_ERROR", render(cfg.get("message"), self.context(fid)))

    def _do_run_session(self, fid, nid, cfg):
        ns = self.frames[fid]["nodes"][nid]
        ns["attempt"] = ns.get("attempt", 0) + 1
        self.activities.append({"frame": fid, "node": nid, "attempt": ns["attempt"], "type": "run_session", "config": dict(cfg)})

    def _do_shell_task(self, fid, nid, cfg):
        self._script_task(fid, nid, "shell_task", cfg)

    def _do_python_task(self, fid, nid, cfg):
        self._script_task(fid, nid, "python_task", cfg)

    def _script_task(self, fid, nid, kind, cfg):
        ns = self.frames[fid]["nodes"][nid]
        name = self.d.nodes[nid]["name"]
        if cfg.get("enabled") is False:
            ns["disabled"] = True
            self._complete(fid, nid, ["out"], f"{name} is disabled: not run")
            return
        context = self.context(fid)
        inputs = {}
        for row in cfg.get("inputs") or []:
            value = self.eval(fid, row["expression"])
            if row.get("required", True) and (value is None or value == ""):
                self._fail(fid, nid, "MISSING_INPUT", f"the input '{row['name']}' has no value ({row['expression']})")
                return
            inputs[row["name"]] = plain(value)
        commands = None
        if kind == "shell_task" and cfg.get("command_type", "command") == "command":
            try:                                        # split first, substitute after: a value can never add arguments or commands
                commands = [[line[0]] + [render(t, context) for t in line[1:]] for line in parse_lines(cfg.get("command"))]
            except ValueError as exc:
                self._fail(fid, nid, "BAD_COMMAND", str(exc))
                return
        ns["attempt"] = ns.get("attempt", 0) + 1
        self.activities.append({"frame": fid, "node": nid, "attempt": ns["attempt"], "type": kind, "config": dict(cfg), "name": name,
                                "inputs": inputs, "commands": commands, "arguments": [render(a, context) for a in cfg.get("arguments") or []],
                                "env": [{"name": r["name"], "value": render(r.get("value"), context)} for r in cfg.get("env") or []]})

    def _task_done(self, fid, nid, cfg, output, error):
        """A script task finished: map its outputs into variables, then succeed, retry, carry on regardless, or fail."""
        ns = self.frames[fid]["nodes"][nid]
        info = dict((output if error is None else error.details) or {})
        produced = info.pop("outputs", None) or {}
        try:
            for row in cfg.get("outputs") or []:
                found, value = True, produced
                for part in str(row["from"]).split("."):
                    if isinstance(value, dict) and part in value:
                        value = value[part]
                    else:
                        found = False
                        break
                if found:
                    self.variables[row["name"]] = cast(value, self.types[row["name"]], row["name"])
                elif error is None:
                    self._fail(fid, nid, "OUTPUT_MISSING", f"the task produced no output '{row['from']}' for variable '{row['name']}'")
                    return
        except ValueError as exc:
            self._fail(fid, nid, "VALUE_ERROR", str(exc))
            return
        ns["output"] = plain(info)
        name = self.d.nodes[nid]["name"]
        if error is None:
            ns.pop("error", None)
            self._complete(fid, nid, ["out"])
            return
        retries = int(cfg.get("retries", 0))
        if ns["attempt"] <= retries and error.code in RETRYABLE:
            delay = int(cfg.get("retry_interval_seconds", 30))
            ns["status"], ns["wake_at"] = WAITING, self.clock() + delay
            self._log(fid, nid, "node_retry", f"Attempt {ns['attempt']} failed ({error.message}); retrying in {delay} s ({ns['attempt']} of {retries})", level="warn")
            return
        if cfg.get("continue_on_error") and error.code not in NEVER_IGNORED:
            self.errors.append({"code": error.code, "message": error.message, "node": nid, "frame": self.frames[fid]["path"], "details": plain(info),
                                "execution_id": self.execution_id, "handled": True, "handled_by": "continue_on_error"})
            ns["error"], ns["ignored_error"] = {"code": error.code, "message": error.message}, True
            self._complete(fid, nid, ["out"], f"{name} failed ({error.code}); continuing because 'Continue on error' is set")
            return
        self._fail(fid, nid, error.code, error.message, plain(info))

    # ------------------------------------------------------------------ file components (M48)
    def _do_file_watcher(self, fid, nid, cfg):
        name = self.d.nodes[nid]["name"]
        if cfg.get("enabled") is False:
            self.frames[fid]["nodes"][nid]["disabled"] = True
            self._complete(fid, nid, ["out"], f"{name} is disabled: passed through")
            return
        if not self.trigger:
            self._fail(fid, nid, "NO_TRIGGER_EVENT", "this workflow starts when a file arrives: publish it and start monitoring in the File Watcher properties")
            return
        meta = dict(self.trigger)
        if not self._map_file_outputs(fid, nid, cfg, meta):
            return
        self.frames[fid]["nodes"][nid]["output"] = plain(meta)
        count = meta.get("file_count", 1)
        self._complete(fid, nid, ["out"], f"{name}: received {meta.get('file_path')}" + (f" and {count - 1} more" if count > 1 else ""))

    def _do_file_exists(self, fid, nid, cfg):
        if cfg.get("enabled") is False:
            ns = self.frames[fid]["nodes"][nid]
            ns["disabled"], ns["chosen"] = True, "false"
            self._complete(fid, nid, ["false"], f"{self.d.nodes[nid]['name']} is disabled: nothing was checked, taking the False path")
            return
        self._file_activity(fid, nid, "file_exists")

    def _do_wait_for_file(self, fid, nid, cfg):
        ns = self.frames[fid]["nodes"][nid]
        if cfg.get("enabled") is False:
            ns["disabled"], ns["chosen"] = True, "out"          # a restart must not also take the Timeout path
            self._complete(fid, nid, ["out"], f"{self.d.nodes[nid]['name']} is disabled: not waiting")
            return
        now = self.clock()
        limit = float(cfg.get("timeout_value") or 30) * FILE_UNITS[cfg.get("timeout_unit", "minutes")]
        ns.update(wait_started=now, deadline=now + limit if cfg.get("timeout_enabled", True) else None, watch={}, access_errors=0, file_seen=False)
        self._file_activity(fid, nid, "wait_for_file")

    def _file_activity(self, fid, nid, kind):
        ns = self.frames[fid]["nodes"][nid]
        cfg = dict(self.d.config(nid))
        context = self.context(fid)
        for key in ("directory", "file_name"):            # ${name} is filled in here; the path rules apply to the result
            cfg[key] = render(cfg.get(key), context)
        ns["attempt"] = ns.get("attempt", 0) + 1
        self.activities.append({"frame": fid, "node": nid, "attempt": ns["attempt"], "type": kind, "config": cfg, "watch": ns.get("watch") or {}})

    def _map_file_outputs(self, fid, nid, cfg, meta):
        try:
            for row in cfg.get("outputs") or []:
                self.variables[row["name"]] = cast(meta.get(row["from"]), self.types[row["name"]], row["name"])
        except (ValueError, KeyError) as exc:
            self._fail(fid, nid, "VALUE_ERROR", str(exc))
            return False
        return True

    def _exists_done(self, fid, nid, cfg, output, error):
        if error is not None:
            self._fail(fid, nid, error.code, error.message, error.details)
            return
        if not self._map_file_outputs(fid, nid, cfg, output):
            return
        ns = self.frames[fid]["nodes"][nid]
        port = "true" if output.get("result") else "false"
        ns["chosen"], ns["output"] = port, plain(output)
        detail = output.get("file_path") if output.get("result") else output.get("reason")
        self._complete(fid, nid, [port], f"File Exists is {port.upper()}: {detail}")

    def _wait_done(self, fid, nid, cfg, output, error):
        ns = self.frames[fid]["nodes"][nid]
        now, name = self.clock(), self.d.nodes[nid]["name"]
        deadline, interval = ns.get("deadline"), float(cfg.get("poll_seconds") or 10)
        waited = round(max(0.0, now - ns.get("wait_started", now)), 1)
        if error is not None:
            retries = int(cfg.get("access_retries", 3) if cfg.get("access_retries") not in ("", None) else 3)
            ns["access_errors"] = ns.get("access_errors", 0) + 1
            if error.code in ("FILE_ACCESS_DENIED", "FILE_SYSTEM_ERROR") and ns["access_errors"] <= retries and (deadline is None or now < deadline):
                self._log(fid, nid, "node_retry", f"{error.message}; trying again ({ns['access_errors']} of {retries})", level="warn")
                self._sleep_wait(ns, now + interval, deadline)
                return
            self._fail(fid, nid, error.code, error.message, error.details)
            return
        ns["access_errors"] = 0
        if output.get("ready"):
            self._finish_wait(fid, nid, cfg, {**output["meta"], "wait_seconds": waited, "wait_status": "found"}, "out",
                              f"{name}: {output['meta']['file_path']} is ready after {waited} s")
            return
        ns["watch"] = output.get("watch") or {}
        if deadline is not None and now >= deadline:
            meta = {"file_found": False, "file_path": None, "file_name": None, "file_extension": None, "file_size": None,
                    "last_modified": None, "detected_at": None, "wait_seconds": waited, "wait_status": "timeout"}
            message = f"no ready file after {waited} s" + (" (a matching file was seen but was not ready)" if ns.get("file_seen") or output.get("seen") else "")
            how = cfg.get("on_timeout", "stop")
            if how == "stop":
                ns["output"] = meta
                self._map_file_outputs(fid, nid, cfg, meta) and self._fail(fid, nid, "FILE_WAIT_TIMEOUT", message)
                return
            if how == "continue":
                self.errors.append({"code": "FILE_WAIT_TIMEOUT", "message": message, "node": nid, "frame": self.frames[fid]["path"], "details": None,
                                    "execution_id": self.execution_id, "handled": True, "handled_by": "continue_with_failure"})
                ns["error"], ns["ignored_error"] = {"code": "FILE_WAIT_TIMEOUT", "message": message}, True
            self._finish_wait(fid, nid, cfg, meta, "timeout" if how == "failure_path" else "out", f"{name} timed out: {message}")
            return
        if output.get("seen") and not ns.get("file_seen"):
            ns["file_seen"] = True
            self._log(fid, nid, "node_waiting", "A matching file was found; waiting until it is ready")
        next_in = output.get("next_in")
        self._sleep_wait(ns, now + (min(interval, max(0.2, next_in)) if next_in is not None else interval), deadline)

    def _sleep_wait(self, ns, wake, deadline):
        ns["status"], ns["wake_at"] = WAITING, wake if deadline is None else min(wake, deadline)

    def _finish_wait(self, fid, nid, cfg, meta, port, message):
        ns = self.frames[fid]["nodes"][nid]
        if not self._map_file_outputs(fid, nid, cfg, meta):
            return
        ns.pop("watch", None)
        ns["output"], ns["chosen"] = plain(meta), port
        self._complete(fid, nid, [port], message)

    def _do_call_workflow(self, fid, nid, cfg):
        ns = self.frames[fid]["nodes"][nid]
        if not ns.get("open_call"):
            ns["call"] = ns.get("call", 0) + 1
            ns["call_params"] = plain({r["name"]: self.eval(fid, r["expression"]) for r in cfg.get("params") or []})
            ns["open_call"] = True
        self._call_activity(fid, nid)

    def _call_activity(self, fid, nid):
        ns = self.frames[fid]["nodes"][nid]
        self.activities.append({"frame": fid, "node": nid, "attempt": ns["call"], "type": "call_workflow", "config": dict(self.d.config(nid)),
                                "params": ns["call_params"], "key": f"{fid}:{nid}:{ns['call']}"})

    def complete_activity(self, activity, output=None, error=None):
        """Report the result of an activity. A result for a step that was cancelled meanwhile is recorded, not acted on."""
        fid, nid = activity["frame"], activity["node"]
        ns = self.frames[fid]["nodes"][nid] if fid in self.frames else None      # None: the iteration was already closed
        if ns is None or self.finished or ns["status"] != RUNNING or ns.get("call" if activity.get("type") == "call_workflow" else "attempt") != activity["attempt"]:
            if ns is not None and error is None and not (output or {}).get("pending"):
                ns["late_success"] = True              # it did run: a restart must not repeat it
            self._log(fid, nid, "activity_ignored", "A step finished after it had been cancelled", plain(output or {"error": str(error)}), level="warn")
            return
        cfg = self.d.config(nid)
        if activity.get("type") == "file_exists":
            self._exists_done(fid, nid, cfg, output, error)
            return
        if activity.get("type") == "wait_for_file":
            self._wait_done(fid, nid, cfg, output, error)
            return
        if activity.get("type") == "call_workflow":
            if output and output.get("child_run_id"):
                ns["child_run_id"] = output["child_run_id"]
            if error is None and output.get("pending"):
                ns["status"], ns["wake_at"] = WAITING, self.clock() + 2
                return
            ns["open_call"] = False
            if error is not None and error.code == "CANCELLED":      # Stop arrived while the child was being started: a stop, not a failure
                self.cancel("Stopped by a user")
                return
            if error is None:
                ns["output"] = plain(output)
                try:
                    for row in cfg.get("outputs") or []:
                        if cfg.get("wait", True):
                            name = row["name"]
                            self.variables[name] = cast((output.get("outputs") or {}).get(row["from"]), self.types[name], name)
                except ValueError as exc:
                    self._fail(fid, nid, "VALUE_ERROR", str(exc))
                    return
                self._complete(fid, nid, ["out"])
            else:
                self._fail(fid, nid, error.code, error.message, error.details)
            return
        if activity.get("type") in SCRIPT_TASKS:
            if error is not None and error.code == "TASK_CANCELLED" and self.stopping:
                return                                  # the run is being stopped: the outcome is decided there
            self._task_done(fid, nid, cfg, output, error)
            return
        status_var = cfg.get("status_variable")
        if status_var:
            self.variables[status_var] = (output or {}).get("status") if error is None else "failed"
        if error is None:
            ns["output"] = plain(output or {})
            self._complete(fid, nid, ["out"])
            return
        retries = int(cfg.get("retries", 0))
        if ns["attempt"] <= retries and error.code != "PERMISSION_DENIED":
            delay = int(cfg.get("retry_interval_seconds", 30))
            ns["status"], ns["wake_at"] = WAITING, self.clock() + delay
            self._log(fid, nid, "node_retry", f"Attempt {ns['attempt']} failed ({error.message}); retrying in {delay} s ({ns['attempt']} of {retries})", level="warn")
            return
        self._fail(fid, nid, error.code, error.message, error.details)

    # ------------------------------------------------------------------ loops
    def _do_for_each(self, fid, nid, cfg):
        items = self._collection(fid, cfg)
        limit = int(cfg.get("max_iterations", 1000))
        if len(items) > limit:
            self._fail(fid, nid, "LOOP_LIMIT", f"the collection has {len(items)} items, more than the maximum of {limit}")
            return
        ns = self.frames[fid]["nodes"][nid]
        ns["loop"] = {"items": items, "next": 0, "done": 0, "total": len(items)}
        self._log(fid, nid, "loop_started", f"{len(items)} item(s), {cfg.get('mode', 'sequential')}")
        if not items:
            self._loop_exit(fid, nid)
            return
        width = int(cfg.get("max_concurrency", 4)) if cfg.get("mode") == "parallel" else 1
        for _ in range(min(width, len(items))):
            self._next_item(fid, nid)

    def _collection(self, fid, cfg):
        source = cfg.get("source", "expression")
        if source == "list":
            return list(cfg.get("items") or [])
        if source == "files":
            return list_files(self.data_root, render(cfg.get("pattern"), self.context(fid)))
        if source == "records":
            return read_records(self.data_root, render(cfg.get("path"), self.context(fid)), cfg.get("delimiter") or ",")
        if source == "tables":
            if not self.list_tables:
                raise SourceError("table collections need a database connection service")
            return self.list_tables(cfg.get("connection"), cfg.get("schema") or None)
        value = self.eval(fid, cfg.get("collection"))
        if value is None:
            return []
        if not isinstance(value, list):
            raise SourceError(f"{cfg.get('collection')} is not an array")
        return list(value)

    def _next_item(self, fid, nid):
        loop = self.frames[fid]["nodes"][nid]["loop"]
        cfg = self.d.config(nid)
        i = loop["next"]
        loop["next"] += 1
        item = loop["items"][i]
        name = cfg.get("item_variable") or "item"
        locals_ = {cfg.get("index_variable") or "index": i, name: item}
        if isinstance(item, dict):
            locals_.update({f"{name}_{k}": v for k, v in item.items()})
        self._open_frame("iteration", fid, nid, i, locals_)

    def _do_while(self, fid, nid, cfg):
        ns = self.frames[fid]["nodes"][nid]
        ns["loop"] = {"next": 0, "done": 0}
        self._conditional_step(fid, nid)

    _do_until = _do_while

    def _conditional_step(self, fid, nid):
        """Decide whether a While / Until loop runs (another) iteration."""
        loop = self.frames[fid]["nodes"][nid]["loop"]
        cfg, t = self.d.config(nid), self.d.type(nid)
        i = loop["next"]
        name = cfg.get("index_variable") or "index"
        try:
            if t == "while":
                go = self._bool(fid, cfg["condition"], {name: i})
            else:
                after = cfg.get("check", "after") == "after"
                go = True if (after and i == 0) else not self._bool(fid, cfg["condition"], {name: i - 1 if after else i})
        except (ExpressionError, EvalError) as exc:
            self._fail(fid, nid, "EXPRESSION_ERROR", str(exc))
            return
        if not go:
            self._loop_exit(fid, nid)
            return
        limit = int(cfg.get("max_iterations", 100))
        if i >= limit:
            self._fail(fid, nid, "LOOP_LIMIT", f"the loop reached its maximum of {limit} iterations and its condition still asks for more")
            return
        loop["next"] += 1
        self._open_frame("iteration", fid, nid, i, {name: i})

    def _iteration_done(self, frame):
        fid, nid = frame["parent"], frame["owner"]
        ns = self.frames[fid]["nodes"][nid]
        loop = ns["loop"]
        loop["done"] += 1
        self._log(fid, nid, "iteration_completed", f"Iteration {frame['index']} completed")
        self._trim(frame["id"])
        if self.d.type(nid) == "for_each":
            if loop["next"] < loop["total"]:
                self._next_item(fid, nid)
            elif loop["done"] >= loop["total"]:
                self._loop_exit(fid, nid)
        else:
            self._conditional_step(fid, nid)

    def _loop_exit(self, fid, nid, how="completed"):
        loop = self.frames[fid]["nodes"][nid]["loop"]
        loop.pop("items", None)
        self._complete(fid, nid, ["done"], f"{self.d.nodes[nid]['name']} {how} after {loop['next']} iteration(s)")

    def _trim(self, fid):
        """Finished iterations are removed from the state (their history is in the log), keeping long loops small."""
        for child in [c["id"] for c in self.frames.values() if c["parent"] == fid]:
            self._trim(child)
        if len(self.frames) > 25 and fid in self.frames:
            frame = self.frames.pop(fid)
            for nid, ns in frame["nodes"].items():
                if ns["status"] != SKIPPED or nid not in self.seen:
                    self.seen[nid] = {"status": ns["status"], "runs": ns.get("runs", 0), **{k: ns[k] for k in _KEPT if k in ns}}

    def _nearest_iteration(self, fid):
        while fid is not None and self.frames[fid]["kind"] != "iteration":
            fid = self.frames[fid]["parent"]
        return fid

    def _leave_iteration(self, fid, nid, kind):
        it = self._nearest_iteration(fid)
        if it is None:
            self._fail(fid, nid, "OUTSIDE_LOOP", f"{kind} used outside a loop")
            return
        frame = self.frames[it]
        parent, loop_node = frame["parent"], frame["owner"]
        self.frames[fid]["nodes"][nid]["status"] = COMPLETED
        self._log(fid, nid, "node_completed", f"{kind}: {'leaving the loop' if kind == 'Break' else 'next iteration'}")
        walk = fid
        while walk != it:                                   # break / continue inside an error handler: that handler is finished
            self.frames[self.frames[walk]["parent"]]["open_handlers"] -= 1 if self.frames[walk]["kind"] == "handler" else 0
            walk = self.frames[walk]["parent"]
        self._cancel_frame(it)
        if kind == "Continue":
            frame["status"] = "completed"
            self._iteration_done(frame)
        else:
            for sibling in [c for c in self.frames.values() if c["parent"] == parent and c["owner"] == loop_node and c["status"] == "active"]:
                self._cancel_frame(sibling["id"])
            self._loop_exit(parent, loop_node, "left by Break")

    def _do_break(self, fid, nid, cfg):
        self._leave_iteration(fid, nid, "Break")

    def _do_continue(self, fid, nid, cfg):
        self._leave_iteration(fid, nid, "Continue")

    # ------------------------------------------------------------------ finishing
    def cancel(self, reason="Cancelled by a user", status="cancelled"):
        if not self.finished:
            self._finish(status, reason)

    # ------------------------------------------------------------------ restart from the failed step
    @classmethod
    def resume(cls, spec, state, **kw):
        """A new runtime that keeps the completed steps of a failed run and runs everything else again.
        Returns (runtime, plan). plan["risks"] lists work that would be repeated; the caller must have it confirmed."""
        old = decode(state)
        rt = cls(spec, **kw)
        d, root = rt.d, old["frames"]["f1"]
        rt.variables.update({k: v for k, v in old["variables"].items() if k not in rt.variables})
        rt.types, rt.outputs = old["types"], dict(old["outputs"])
        keep = {n: ns for n, ns in root["nodes"].items()
                if (ns["status"] == COMPLETED or ns.get("late_success")) and d.type(n) != "terminate"}
        risks = []
        for n, ns in root["nodes"].items():
            if n in keep:
                continue
            name, t = d.nodes[n]["name"], d.type(n)
            code = (ns.get("error") or {}).get("code")
            if t in LOOPS and (ns.get("loop") or {}).get("done") and any(d.type(x) in ACTIVITY_TYPES for x in d.owned.get(n, ())):
                risks.append(f"'{name}' runs again from its first item, including iterations that already completed.")
            if code == "ACTIVITY_INTERRUPTED":
                risks.append(f"'{name}' was interrupted and may have written data already.")
            if t == "call_workflow" and ns.get("child_run_id"):
                risks.append(f"'{name}' starts its child workflow again from the beginning.")
        fid = "f1"
        rt.frames[fid] = {**root, "status": "active", "edges": {}, "deferred": [], "open_handlers": 0,
                          "nodes": {n: ({k: v for k, v in keep[n].items() if k in ("runs", "chosen", "output", "call", "child_run_id", "disabled", "ignored_error", "error")} | {"status": COMPLETED})
                                    if n in keep else {"status": PENDING, "runs": 0} for n in root["nodes"]}}
        rt.next_frame = old["next_frame"]
        for n, ns in keep.items():
            t = d.type(n)
            ports = [ns.get("chosen")] if t in ("decision", "switch", "file_exists") or (t == "wait_for_file" and ns.get("chosen")) \
                else ["done"] if t in LOOPS else ports_of(d.nodes[n])
            if t == "jump" and n not in d.back_jumps:
                ports = ["jump"]
            for edge in d.all_out[n]:
                if edge[2] in root["nodes"]:
                    rt.frames[fid]["edges"][_key(edge)] = "taken" if edge[1] in ports else "skipped"
        for n in d.entries(None):
            if n not in keep:
                rt._queue(fid, n)
        for n in root["nodes"]:
            if n not in keep and d.all_in[n]:
                rt._consider(fid, n)
        reused = [d.nodes[n]["name"] for n in keep]
        rt._log(None, None, "workflow_resumed", "Restarted from the failed step", {"reused": reused})
        return rt, {"reused": reused, "rerun_from": [d.nodes[n]["name"] for _, n in rt.queue], "risks": risks}

    def _finish(self, status, reason=None, node_status=CANCELLED):
        if self.finished:
            return
        self.status, self.reason = status, reason
        for f in list(self.frames.values()):
            if f["kind"] == "root" and f["status"] == "active":
                self._cancel_frame(f["id"], node_status)
                f["status"] = "completed" if status.startswith("succeeded") else status
        self.queue.clear()
        self.activities = []
        shown = "stopped" if reason and reason.startswith("Stopped by a user") else status
        self._log(None, None, "workflow_finished", f"Workflow {shown}" + (f": {reason}" if reason else ""),
                  level="error" if status in ("failed", "aborted", "terminated") else "info")

    def summary(self):
        """Latest status of every step (for the canvas), the variables, errors and outputs."""
        nodes = {k: dict(v) for k, v in self.seen.items()}
        for fid in sorted(self.frames, key=lambda x: int(x[1:])):
            for nid, ns in self.frames[fid]["nodes"].items():
                if ns["status"] == PENDING and nid in nodes:
                    continue
                old = nodes.get(nid, {})
                if ns["status"] == SKIPPED and old.get("runs") and old.get("status") != SKIPPED:
                    continue                      # skipped in a later iteration, but it did run: keep what happened
                nodes[nid] = {"status": ns["status"], "runs": max(old.get("runs", 0), ns.get("runs", 0)),
                              **{k: ns[k] for k in _KEPT if k in ns}}
                if "loop" in ns:
                    nodes[nid]["iterations"] = ns["loop"]["next"]
        return {"status": self.status, "reason": self.reason, "nodes": nodes, "errors": plain(self.errors), "outputs": self.outputs,
                "variables": plain({k: v for k, v in self.variables.items()})}
