"""Transformation Data Preview: the rows going into and coming out of ONE node, worked out on a sample of the sources.

It uses the real operators and the real settings of the draft mapping, so what the preview shows is what a run would compute
for the same input rows. It differs from a run in four deliberate ways:

  * READ-ONLY. A target is never started, written, committed or rolled back; the preview of a target shows the rows it would
    receive. The reject file (settings.rejects_path) is never opened. Nothing is stored.
  * SAMPLED. Every source (and every lookup source read through a source node) delivers only its first `sample_rows` rows, so a
    preview is quick on any table. Joins, lookups, duplicate checks and aggregates are computed on that sample only.
  * LENIENT. The mapping does not have to be finished: only the node and what feeds it are checked and run (no target needed,
    outputs need no link). Rejected rows are listed instead of failing the run, whatever settings.error_policy says.
  * BOUNDED. A time limit and a limit on the rows held between nodes keep one click from costing the server much.

Everything is plain data (lists, dicts, text, numbers) so the caller can send it as JSON.
"""
import math
import time
from datetime import date, datetime, time as dtime
from decimal import Decimal

from .endpoints import GENERIC
from .ops import SpecError
from .spec import ALL_OPS, _resolve_params, build_plan
from .mapplet import expand as expand_mapplets

DEFAULT_ROWS, MAX_ROWS = 50, 200               # rows shown per side
DEFAULT_SAMPLE_ROWS, MAX_SAMPLE_ROWS = 1000, 50_000   # rows read from each source
MAX_HELD_ROWS = 200_000                        # rows kept between two nodes (a Flatten can multiply rows)
MAX_BUFFERED_ROWS = 1_000_000                  # ceiling for settings.max_buffered_rows while previewing
MAX_CELL_CHARS = 1000                          # longer text is cut (a CSV cell can hold a whole JSON document)
MAX_REJECTS_SHOWN = 20
DEFAULT_TIME_LIMIT_S = 30
BATCH_SIZE = 1000


class _Stop(Exception):
    """The preview of one node ended early (time limit, memory limit, or an operator error). Carries the node and the message."""

    def __init__(self, node, message):
        super().__init__(message)
        self.node, self.message = node, message


def clamp(value, low, high, default):
    """A whole number inside [low, high]; the default for anything else (booleans, text, None)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


# ------------------------------------------------------------------------------------------------ values for JSON
def cell(value):
    """One value as JSON can carry it. Numbers, booleans and null stay what they are; exact decimals, dates and timestamps become
    text (a browser would round or reparse them); long text is cut."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) < 2 ** 53 else str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, dtime)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value[:32]).hex() + ("…" if len(value) > 32 else "")
    if isinstance(value, (list, tuple, dict)):
        text = repr(value)
    else:
        text = str(value)
    return text if len(text) <= MAX_CELL_CHARS else text[:MAX_CELL_CHARS - 1] + "…"


def _plain(value):
    """Statistics and details as plain JSON data."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    return cell(value)


def datatype_of(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, Decimal):
        return "decimal"
    if isinstance(value, float):
        return "float"
    if isinstance(value, datetime):
        return "timestamp"
    if isinstance(value, date):
        return "date"
    return "string"


def _columns(names, rows, known):
    """[{name, type}]: the declared names in their order (plus any name only the rows have), with the datatype the engine knows,
    else the one seen in the first non-empty value."""
    names = list(names or [])
    for row in rows:
        for k in row:
            if k not in names:
                names.append(k)
    out = []
    for n in names:
        t = (known or {}).get(n)
        if not t:
            for row in rows[:MAX_SAMPLE_ROWS]:
                t = datatype_of(row.get(n))
                if t:
                    break
        out.append({"name": n, "type": t})
    return out


# ------------------------------------------------------------------------------------------------ the graph
def _node_of(endpoint):
    return str(endpoint).split(".", 1)[0]


def _port_of(endpoint, default="out"):
    parts = str(endpoint).split(".", 1)
    return parts[1] if len(parts) == 2 and parts[1] else default


def _ancestors(edges, start):
    """Every node that feeds `start`, directly or not (and `start` itself)."""
    feeds = {}
    for e in edges:
        feeds.setdefault(_node_of(e.get("to")), set()).add(_node_of(e.get("from")))
    seen, todo = {start}, [start]
    while todo:
        for a in feeds.get(todo.pop(), ()):
            if a not in seen:
                seen.add(a)
                todo.append(a)
    return seen


def _is_target(ntype):
    if ntype == "target":
        return True
    cls = ALL_OPS.get(ntype)
    return bool(cls and cls.is_target)


def _chunks(rows, n=BATCH_SIZE):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


# ------------------------------------------------------------------------------------------------ running the sample
class _Sample:
    """Runs the nodes of a plan, in order, over the sample, and remembers what left every output."""

    def __init__(self, plan, sample_rows, show_rows, deadline_at):
        self.plan, self.sample_rows, self.show_rows, self.deadline_at = plan, sample_rows, show_rows, deadline_at
        self.rows = {}        # (node, port) -> the rows that left it (kept for the nodes after it)
        self.shown = {}       # (node, port) -> copies of the first rows, taken when the node finished (later nodes cannot change them)
        self.stats = {}       # node -> {rows_in, rows_out, rejected, filtered}
        self.rejects = {}     # node -> {count, sample: [{code, message, row}]}
        self.limited = []     # sources that had more rows than the sample
        self.done = []        # nodes that finished

    # -- bookkeeping
    def _tick(self, node):
        if time.monotonic() > self.deadline_at:
            raise _Stop(node, "The preview stopped because it took too long. Read fewer source rows and try again.")

    def _reject(self, node, rejected):
        r = self.rejects.setdefault(node, {"count": 0, "sample": []})
        for item in rejected:
            row, code, message = item[:3]
            r["count"] += 1
            if len(r["sample"]) < MAX_REJECTS_SHOWN:
                r["sample"].append({"code": code, "message": message, "row": {k: cell(v) for k, v in (row or {}).items()}})

    def _guard(self, node, outs):
        """No output may hold more than MAX_HELD_ROWS rows (a Flatten or a join can multiply rows): stop instead of exhausting memory."""
        if any(len(v) > MAX_HELD_ROWS for v in outs.values()):
            raise _Stop(node, f"More than {MAX_HELD_ROWS:,} rows leave this node while previewing. Read fewer source rows.")

    def _keep(self, node, port, rows):
        self.rows[(node, port)] = rows
        self.shown[(node, port)] = [dict(r) for r in rows[:self.show_rows]]

    def _inputs(self, node, port):
        """The rows arriving on one input port, link by link."""
        return [self.rows.get(link, []) for link in self.plan.links[node].get(port, [])]

    # -- one node
    def run(self, node):
        op = self.plan.ops[node]
        st = self.stats[node] = {"rows_in": 0, "rows_out": 0, "rejected": 0, "filtered": 0}
        try:
            outs = self._execute(node, op, st)
        except _Stop:
            raise
        except Exception as exc:                     # an operator that raises: report which node and why, do not crash the request
            raise _Stop(node, f"{type(exc).__name__}: {exc}")
        finally:
            release = getattr(op, "cleanup", None)   # M30: a Lookup's cache (and its temporary file) is released when the node is done
            if release:
                release()
        for port in op.output_ports:
            self._keep(node, port, outs.get(port, []))
        st["rows_out"] = sum(len(self.rows.get((node, p), [])) for p in op.output_ports)
        st["rejected"] = (self.rejects.get(node) or {"count": 0})["count"]
        self.done.append(node)

    def _execute(self, node, op, st):
        shape, outs = op.shape, {p: [] for p in op.output_ports}

        def take(res, port_rows=outs):
            """Collect one Batch: the main rows, the rows of other outputs, rejects and filtered rows."""
            if "out" in port_rows:
                port_rows["out"].extend(res.rows)
            for p, rows in (res.ports or {}).items():
                if p in port_rows:
                    port_rows[p].extend(rows)
            self._reject(node, res.rejected)
            st["filtered"] += res.filtered
            self._guard(node, port_rows)

        if shape == "source":
            self._read_source(node, op, st, outs)
        elif shape == "union":
            for rows in self._inputs(node, "in"):
                st["rows_in"] += len(rows)
                for chunk in _chunks(rows):
                    self._tick(node)
                    take(op.process(chunk))
        elif shape in ("unary", "split"):
            rows = self._inputs(node, "in")[0]
            st["rows_in"] += len(rows)
            for chunk in _chunks(rows):
                self._tick(node)
                if hasattr(op, "process_chunks"):     # Flatten / Explode hand on many rows per row in pieces
                    for res in op.process_chunks(chunk):
                        take(res)
                else:
                    take(op.process(chunk))
        elif shape in ("blocking", "blocking_split"):
            rows = self._inputs(node, "in")[0]
            st["rows_in"] += len(rows)
            for chunk in _chunks(rows):
                self._tick(node)
                take(op.consume(chunk))
            for out in op.finish(BATCH_SIZE):
                self._tick(node)
                outs["out"].extend(out)
                self._guard(node, outs)
        elif shape == "join":
            streamed, held = op.join_ports            # the held input is read completely first, as in a run
            for rows in self._inputs(node, held):
                st["rows_in"] += len(rows)
                for chunk in _chunks(rows):
                    self._tick(node)
                    op.consume_right(chunk)
            for rows in self._inputs(node, streamed):
                st["rows_in"] += len(rows)
                for chunk in _chunks(rows):
                    self._tick(node)
                    take(op.process_left(chunk))
            for out in op.finish(BATCH_SIZE):
                self._tick(node)
                outs["out"].extend(out)
                self._guard(node, outs)
        else:
            raise _Stop(node, f"this kind of node ({shape}) cannot be previewed")
        return outs

    def _read_source(self, node, op, st, outs):
        batch_size = max(1, min(BATCH_SIZE, self.sample_rows))
        gen = op.read_batches(batch_size)
        try:
            for batch in gen:
                self._tick(node)
                st["rows_in"] += batch.rows_in if batch.rows_in is not None else len(batch.rows) + len(batch.rejected)
                outs["out"].extend(batch.rows)
                self._guard(node, outs)
                self._reject(node, batch.rejected)
                if st["rows_in"] >= self.sample_rows:
                    break
            if st["rows_in"] >= self.sample_rows:
                try:                                   # is there more behind the sample?
                    next(gen)
                    self.limited.append(node)
                except StopIteration:
                    pass
        finally:
            gen.close()                                # releases the file or the database connection


# ------------------------------------------------------------------------------------------------ the answer
def _empty(**extra):
    return {"ok": False, "node": None, "type": None, "role": None, "validation_errors": [], "error": None, "inputs": [], "outputs": [],
            "stats": None, "rejected": {"count": 0, "rows": []}, "details": {}, "warnings": [], "sample": None, "notes": [], **extra}


def preview_node(spec, node_id, data_root=".", connections=None, params=None, rows=DEFAULT_ROWS, sample_rows=DEFAULT_SAMPLE_ROWS,
                 time_limit_s=DEFAULT_TIME_LIMIT_S):
    """What goes into and out of one node, on a sample of the sources. See the module description.

    Returns {ok, node, type, role, validation_errors, error, inputs, outputs, stats, rejected, details, warnings, sample, notes}
    (notes holds codes the screen words itself; today only "target_not_written"):
      inputs / outputs  [{port, label, from, from_port, columns: [{name, type}], rows: [{column: value}], row_count, shown}]
                        a Joiner has two inputs, a Router one output per group, a Data Validation two outputs, a target no output
      role              "source", "transformation" or "target"
      validation_errors problems that stop the node from being worked out (the same messages as Validate)
      error             {node, message} when running the sample failed (the rows that were worked out before are still shown)
      stats             rows in / out / rejected / filtered at this node, for this sample
    """
    shown = clamp(rows, 1, MAX_ROWS, DEFAULT_ROWS)
    sample = clamp(sample_rows, 1, MAX_SAMPLE_ROWS, DEFAULT_SAMPLE_ROWS)
    if not isinstance(spec, dict) or not isinstance(spec.get("nodes"), list) or not isinstance(spec.get("edges"), list):
        return _empty(validation_errors=["the mapping is not valid: it needs 'nodes' and 'edges'"])
    nodes = [n for n in spec["nodes"] if isinstance(n, dict)]
    edges = [e for e in spec["edges"] if isinstance(e, dict)]
    node = next((n for n in nodes if n.get("id") == node_id), None)
    if node is None:
        return _empty(node=node_id, validation_errors=[f"node {node_id!r} is not in the mapping"])
    ntype = node.get("type")
    if ntype == "mapplet":   # M49: preview the instance's first output group on the expanded mapping
        try:
            flat, info = expand_mapplets(spec, _resolve_params(spec, params, []), ALL_OPS)
        except SpecError as exc:
            return _empty(node=node_id, type=ntype, validation_errors=list(exc.messages))
        out = next(i for i in info[node_id]["nodes"] if any(x["id"] == i and x["type"] == "mapplet_output" for x in flat["nodes"]))
        res = preview_node(flat, out, data_root, connections, params, rows, sample_rows, time_limit_s)
        return {**res, "node": node_id, "type": ntype}
    target = _is_target(ntype)
    role = "target" if target else ("source" if ntype in ("source", "csv_source", "pg_source", "mysql_source") or (ntype in ALL_OPS and not ALL_OPS[ntype].input_ports) else "transformation")

    # A target is never run (never started, written or committed). Its preview is the rows that reach it and, when its settings are
    # valid, the rows as its field mapping would write them. So the plan is built up to the node that feeds it, plus the target
    # itself only to read its mapping.
    feed = None
    if target:
        inbound = [e for e in edges if _node_of(e.get("to")) == node_id]
        if not inbound:
            return _empty(node=node_id, type=ntype, role=role, validation_errors=[f"[{node_id}] has no input connected: link a node to it to see the rows it would receive"])
        feed = (_node_of(inbound[0].get("from")), _port_of(inbound[0].get("from"), "out"))
    settings = dict(spec.get("settings") or {})
    settings.pop("rejects_path", None)                           # a preview never writes the reject file
    limit = settings.get("max_buffered_rows")
    if isinstance(limit, int) and not isinstance(limit, bool) and limit > MAX_BUFFERED_ROWS:
        settings["max_buffered_rows"] = MAX_BUFFERED_ROWS

    def plan_for(keep):
        sub = {**spec, "nodes": [n for n in nodes if n.get("id") in keep], "settings": settings,
               "edges": [e for e in edges if _node_of(e.get("from")) in keep and _node_of(e.get("to")) in keep]}
        return build_plan(sub, data_root, params, connections, partial=True)

    target_problems = []
    try:
        try:
            plan = plan_for(_ancestors(edges, node_id))          # for a target this includes the target
        except SpecError as exc:
            own = [m for m in exc.messages if str(m).startswith(f"[{node_id}]")]
            if not (target and own and len(own) == len(exc.messages)):
                raise
            target_problems = own                                # only the target's own settings are wrong: still show what reaches it
            plan = plan_for(_ancestors(edges, feed[0]))
    except SpecError as exc:
        return _empty(node=node_id, type=ntype, role=role, validation_errors=list(exc.messages))
    except Exception as exc:                                     # a half-edited configuration must give a message, not a crash
        return _empty(node=node_id, type=ntype, role=role, validation_errors=[f"[{node_id}] the settings are not valid ({type(exc).__name__}: {exc})"])

    run = _Sample(plan, sample, shown, time.monotonic() + max(1, time_limit_s))
    error = None
    for nid in plan.order:
        if plan.ops[nid].is_target:
            continue                                             # targets are never run
        try:
            run.run(nid)
        except _Stop as stop:
            error = {"node": stop.node, "message": stop.message}
            break

    def names_at(link):
        a, port = link
        if port != "out" and (a, port) in plan.port_fields:
            return plan.port_fields[(a, port)]
        return plan.fields.get(a)

    def side(port, label, link, origin=None):
        """One input or output as the answer shows it. `link` is (node, output port) whose rows are meant; `origin` names where an input comes from."""
        shown_rows = run.shown.get(link, [])
        return {"port": port, "label": label, "from": origin[0] if origin else None, "from_port": origin[1] if origin else None,
                "columns": _columns(names_at(link), shown_rows, plan.types.get(link[0])),
                "rows": [{k: cell(v) for k, v in r.items()} for r in shown_rows],
                "row_count": len(run.rows.get(link, [])), "shown": len(shown_rows), "available": link in run.rows}

    inputs, outputs = [], []
    if target:
        inputs.append(side("in", "in", feed, feed))
        top = plan.ops.get(node_id)
        mapping = getattr(top, "mapping", None) if top is not None else None
        if mapping:                                              # the rows as the target's field mapping would write them
            src = inputs[0]
            known = {c["name"]: c["type"] for c in src["columns"]}
            rows_out = [{m["target"]: r.get(m["source"]) for m in mapping} for r in src["rows"]]
            outputs.append({"port": "written", "label": "written", "from": None, "from_port": None,
                            "columns": [{"name": m["target"], "type": known.get(m["source"])} for m in mapping],
                            "rows": rows_out, "row_count": src["row_count"], "shown": src["shown"], "available": src["available"]})
    else:
        op = plan.ops[node_id]
        for port in op.input_ports:
            links = plan.links[node_id].get(port, [])
            for i, link in enumerate(links):
                label = port if len(op.input_ports) > 1 else "in"
                inputs.append(side(port, f"{label} {i + 1}" if len(links) > 1 else label, link, link))
        outputs = [side(port, port, (node_id, port)) for port in op.output_ports]

    op = plan.ops.get(node_id)
    if not target and getattr(op, "kind", "") == "masking":      # M35: the Input side of a Masking node never shows the values it is about to mask
        hidden = sorted({r.column for r in getattr(op, "rules", [])})
        for side_ in inputs:
            side_["rows"] = [{k: ("***" if k in hidden and v is not None else v) for k, v in r.items()} for r in side_["rows"]]
            side_["redacted_columns"] = hidden
    if target:
        st = {"rows_in": inputs[0]["row_count"], "rows_out": 0, "rejected": 0, "filtered": 0}
        rej = {"count": 0, "sample": []}
        details, warnings = {}, [f"The target's settings need attention: {m}" for m in target_problems]
    else:
        st = run.stats.get(node_id)
        rej = run.rejects.get(node_id, {"count": 0, "sample": []})
        details = _plain(dict(getattr(op, "details", None) or {}))
        warnings = [str(m) for m in (getattr(op, "warnings", None) or [])]

    return _empty(ok=error is None, node=node_id, type=ntype, role=role, error=error, inputs=inputs, outputs=outputs, stats=st,
                  rejected={"count": rej["count"], "rows": rej["sample"]}, details=details, warnings=warnings,
                  sample={"source_rows": sample, "rows_shown": shown, "limited_sources": list(run.limited)},
                  notes=["target_not_written"] if target else [])
