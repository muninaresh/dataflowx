"""Executes a validated plan and reports statistics.

Execution is pull-based: every node is a stream of row batches that reads from its upstream streams, and the
targets are driven round-robin, one batch at a time. This is what lets a Joiner read its right input completely
before streaming its left input, and a Sorter or Aggregator see every row before emitting, without a scheduler.

Guarantees (design document 9.5, 9.6):
  * validation happens before anything is touched; an invalid mapping never partially runs
  * every row is accounted for at every node (each operator states its own rule: Operator.balanced)
  * targets are written to temporary files / one transaction and committed only if the whole run succeeds
  * a node feeding several consumers is buffered in memory up to settings.max_buffered_rows, then the run stops
  * layout information in the spec is ignored by the engine
"""
import csv
import json
import time
import uuid
from collections import deque
from datetime import datetime, timezone

from .ops import SpecError, resolve_path
from .spec import build_plan
from .txn import note_final


class RunFailed(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Fanout:
    """Lets several consumers read one stream. Batches wait in each consumer's queue until it takes them."""

    def __init__(self, source, consumers, limit, node_id):
        self.source, self.limit, self.node_id, self.done = source, limit, node_id, False
        self.queues = [deque() for _ in range(consumers)]
        self.counts = [0] * consumers

    def view(self, i):
        q = self.queues[i]
        while True:
            if q:
                batch = q.popleft()
                self.counts[i] -= len(batch)
                yield batch
                continue
            if self.done:
                return
            try:
                batch = next(self.source)
            except StopIteration:
                self.done = True
                return
            for j, other in enumerate(self.queues):
                other.append(batch)
                self.counts[j] += len(batch)
            if max(self.counts) > self.limit:
                raise RunFailed(f"[{self.node_id}] feeds several branches and one branch is waiting for more than {self.limit} rows "
                                f"(for example a sort or aggregate on one branch). Split the mapping, or raise settings.max_buffered_rows")

    def views(self):
        return [self.view(i) for i in range(len(self.queues))]


class SplitFanout:
    """Like Fanout, for an operator with several named outputs (for example out and rejected).
    The source yields {port: rows} for every batch. Every link leaving a port has its own queue, so one
    output can be read ahead of the other; a port nobody is linked to is simply not buffered."""

    def __init__(self, source, consumers, limit, node_id):
        self.source, self.limit, self.node_id, self.done = source, limit, node_id, False
        self.queues = {p: [deque() for _ in range(n)] for p, n in consumers.items()}
        self.counts = {p: [0] * n for p, n in consumers.items()}

    def view(self, port, i):
        q = self.queues[port][i]
        while True:
            if q:
                rows = q.popleft()
                self.counts[port][i] -= len(rows)
                yield rows
                continue
            if self.done:
                return
            try:
                item = next(self.source)
            except StopIteration:
                self.done = True
                return
            for p, lanes in self.queues.items():
                rows = item.get(p)
                if not rows:
                    continue
                for j, other in enumerate(lanes):
                    other.append(rows)
                    self.counts[p][j] += len(rows)
            if max((max(c) for c in self.counts.values() if c), default=0) > self.limit:
                raise RunFailed(f"[{self.node_id}] has several outputs and one of them is waiting for more than {self.limit} rows "
                                f"(its other output is read much later, for example behind a sort or aggregate). Split the mapping, or raise settings.max_buffered_rows")

    def views(self):
        return {p: [self.view(p, i) for i in range(len(lanes))] for p, lanes in self.queues.items()}


def run_spec(spec, params=None, data_root=".", batch_size=1000, connections=None):
    started, t0 = _now(), time.time()
    result = {"run_id": str(uuid.uuid4()), "started_at": started, "phase": "validation"}
    try:
        plan = build_plan(spec, data_root, params, connections)
    except SpecError as exc:
        result.update(status="failed", validation_errors=exc.messages, finished_at=_now(),
                      duration_ms=int((time.time() - t0) * 1000))
        return result

    result["phase"] = "execution"
    settings = plan.settings
    policy, max_errors = settings.get("error_policy", "reject"), settings.get("max_errors")
    limit = next(iter(plan.ops.values())).ctx["limit_rows"]
    stats = {nid: {"type": op.kind, "rows_in": 0, "rows_out": 0, "rejected": 0, "filtered": 0, "written": 0}
             for nid, op in plan.ops.items()}
    sample, total_rejected, total_counted = [], 0, 0
    extended = any(getattr(op, "extended_rejects", False) for op in plan.ops.values())   # operation-aware targets add context columns
    reject_fh = reject_writer = None
    if settings.get("rejects_path"):
        rp = resolve_path(data_root, settings["rejects_path"])
        rp.parent.mkdir(parents=True, exist_ok=True)
        reject_fh = open(rp, "w", newline="", encoding="utf-8")
        reject_writer = csv.writer(reject_fh, lineterminator="\n")
        reject_writer.writerow(["node", "code", "message", "row_json"] + (["operation", "category", "run_id", "timestamp"] if extended else []))

    def record_rejects(nid, rejected):
        """A reject is (row, code, message) or (row, code, message, extras). extras may carry the operation attempted,
        the error category and deliberate=True for rows an operation expression chose to reject (DF_REJECT): those are
        written and counted like any reject but are not errors, so they never trip error_policy 'fail' or max_errors."""
        nonlocal total_rejected, total_counted
        errors = []
        for item in rejected:
            row, code, message = item[:3]
            extras = item[3] if len(item) > 3 else {}
            total_rejected += 1
            if not extras.get("deliberate"):
                total_counted += 1
                errors.append(item)
            if reject_writer:
                line = [nid, code, message, json.dumps(row, default=str)]
                if extended:
                    line += [extras.get("operation") or "", extras.get("category") or "", result["run_id"], _now()]
                reject_writer.writerow(line)
            if len(sample) < 20:
                entry = {"node": nid, "code": code, "message": message}
                if extras.get("category"):
                    entry.update(category=extras["category"], operation=extras.get("operation"))
                sample.append(entry)
        if errors and policy == "fail":
            raise RunFailed(f"[{nid}] {errors[0][1]}: {errors[0][2]} (error_policy is 'fail')")
        if max_errors is not None and total_counted > max_errors:
            raise RunFailed(f"Error threshold exceeded: {total_counted} rejected rows (max_errors={max_errors})")

    def account(nid, rows_in, res):
        st = stats[nid]
        st["rows_in"] += rows_in
        st["rows_out"] += len(res.rows) + (sum(len(v) for v in res.ports.values()) if plan.ops[nid].ports_are_outputs else 0)
        st["filtered"] += res.filtered
        st["rejected"] += len(res.rejected)
        st["written"] += res.written
        record_rejects(nid, res.rejected)

    # ---- how each kind of node turns its inputs into an output stream
    def stream_source(nid, op):
        for batch in op.read_batches(batch_size):
            st = stats[nid]
            st["rows_in"] += batch.rows_in
            st["rows_out"] += len(batch.rows)
            st["rejected"] += len(batch.rejected)
            record_rejects(nid, batch.rejected)
            if batch.rows:
                yield batch.rows

    def stream_unary(nid, op, inp):
        for rows in inp:
            if hasattr(op, "process_chunks"):           # an operator that can produce many rows per row (Flatten / Explode) hands them on in pieces
                counted = 0
                for res in op.process_chunks(rows):
                    account(nid, len(rows) - counted, res)
                    counted = len(rows)
                    if res.rows:
                        yield res.rows
                continue
            res = op.process(rows)
            account(nid, len(rows), res)
            if res.rows:
                yield res.rows

    def stream_target(nid, op, inp):
        for rows in inp:
            # M34: rows that come through a Transaction Control node carry transaction actions; the target applies them in row order
            account(nid, len(rows), op.process_tc(rows) if hasattr(rows, "tc") else op.process(rows))
            yield None  # one step per batch, so targets can be driven round-robin

    def stream_split(nid, op, inp):
        for rows in inp:
            res = op.process(rows)
            account(nid, len(rows), res)
            yield {"out": res.rows, **res.ports}

    def stream_blocking_split(nid, op, inp):
        """Several outputs, and some rows can only leave at the end (Deduplicate: the last or smallest row of a key)."""
        for rows in inp:
            res = op.consume(rows)
            account(nid, len(rows), res)
            if res.rows or any(res.ports.values()):
                yield {"out": res.rows, **res.ports}
        for out in op.finish(batch_size):
            stats[nid]["rows_out"] += len(out)
            yield {"out": out}

    def stream_union(nid, op, inps):
        for inp in inps:
            yield from stream_unary(nid, op, inp)

    def stream_blocking(nid, op, inp):
        for rows in inp:
            account(nid, len(rows), op.consume(rows))
        for out in op.finish(batch_size):
            stats[nid]["rows_out"] += len(out)
            yield out

    def stream_join(nid, op, left, right):
        for rows in right:
            stats[nid]["rows_in"] += len(rows)
            op.consume_right(rows)
        for rows in left:
            res = op.process_left(rows)
            account(nid, len(rows), res)
            if res.rows:
                yield res.rows
        for out in op.finish(batch_size):
            stats[nid]["rows_out"] += len(out)
            yield out

    all_iters, views, sinks = [], {}, []

    def take(link):
        """The next unused view of an upstream output; a link is (node id, output port)."""
        return views[link].pop(0)

    def build_streams():
        for nid in plan.order:
            op, ins = plan.ops[nid], plan.links[nid]
            if op.shape == "source":
                it = stream_source(nid, op)
            elif op.is_target:
                it = stream_target(nid, op, take(ins["in"][0]))
            elif op.shape == "union":
                it = stream_union(nid, op, [take(p) for p in ins["in"]])
            elif op.shape == "blocking":
                it = stream_blocking(nid, op, take(ins["in"][0]))
            elif op.shape == "join":
                streamed, held = op.join_ports       # the held input is read completely before the streamed one starts
                it = stream_join(nid, op, take(ins[streamed][0]), take(ins[held][0]))
            elif op.shape == "split":
                it = stream_split(nid, op, take(ins["in"][0]))
            elif op.shape == "blocking_split":
                it = stream_blocking_split(nid, op, take(ins["in"][0]))
            else:
                it = stream_unary(nid, op, take(ins["in"][0]))
            all_iters.append(it)
            n = len(plan.children[nid])
            if op.is_target:
                sinks.append(it)
            elif op.shape in ("split", "blocking_split"):
                fan = SplitFanout(it, {p: len(plan.outputs[nid].get(p, [])) for p in op.output_ports}, limit, nid)
                for port, vs in fan.views().items():
                    all_iters.extend(vs)
                    views[(nid, port)] = vs
            elif n > 1:
                fan = Fanout(it, n, limit, nid)
                vs = fan.views()
                all_iters.extend(vs)
                views[(nid, "out")] = vs
            else:
                views[(nid, "out")] = [it]

    started_targets = []
    try:
        for tid in plan.targets:
            plan.ops[tid].begin()
            started_targets.append(tid)
        build_streams()
        alive = list(sinks)
        while alive:                                    # drive every target one batch at a time
            for it in list(alive):
                try:
                    next(it)
                except StopIteration:
                    alive.remove(it)
        outcomes = {}
        for tid in plan.targets:
            plan.ops[tid].commit()
            note_final(plan.ops[tid], "commit")
            outcomes[tid] = {"status": "committed", "rows_written": plan.ops[tid].rows_written}
            if getattr(plan.ops[tid], "tc_rolled_back_rows", 0):
                outcomes[tid]["rows_rolled_back"] = plan.ops[tid].tc_rolled_back_rows      # M34: rows a Transaction Control action rolled back
        status = "succeeded_with_warnings" if total_rejected or any(getattr(op, "run_warning", False) for op in plan.ops.values()) else "succeeded"   # run_warning: an indirect Source skipped files
        error = None
        finish_errors = []                              # M38: operators with their own transaction (Stored Procedure) end it now that the targets have committed
        for nid_, op_ in plan.ops.items():
            fin = getattr(op_, "finish_run", None)
            if fin:
                try:
                    fin(True)
                except Exception as exc_:
                    finish_errors.append(str(exc_))
        if finish_errors:
            status, error = "failed", "; ".join(finish_errors)
    except Exception as exc:  # any failure rolls every target back
        outcomes = {}
        for tid in started_targets:
            rollback_error = None
            try:
                plan.ops[tid].rollback()
            except Exception as rb_exc:                                   # M34: a failing rollback (lost connection) must not hide the original error or stop the other targets
                rollback_error = f"{type(rb_exc).__name__}: {rb_exc}"
            note_final(plan.ops[tid], "rollback", rollback_error)
            early = getattr(plan.ops[tid], "early_committed_rows", 0)   # rows a commit interval or a Transaction Control commit had already made permanent
            outcomes[tid] = ({"status": "partially_committed", "rows_written": early, "rows_committed": early} if early
                             else {"status": "rolled_back", "rows_written": 0})
            if getattr(plan.ops[tid], "tc_rolled_back_rows", 0):
                outcomes[tid]["rows_rolled_back"] = plan.ops[tid].tc_rolled_back_rows
            if rollback_error:
                outcomes[tid]["rollback_error"] = rollback_error
        for op_ in plan.ops.values():                   # M38: tell operators with their own transaction that the run failed (they roll back)
            fin = getattr(op_, "finish_run", None)
            if fin:
                try:
                    fin(False)
                except Exception:
                    pass
        status, error = "failed", f"{type(exc).__name__}: {exc}"
    finally:
        for it in all_iters:                            # release files and database connections of unfinished streams
            try:
                it.close()
            except Exception:
                pass
        for op in plan.ops.values():                    # M30: caches (a Lookup's temporary cache file) are released however the run ended
            release = getattr(op, "cleanup", None)
            if release:
                try:
                    release()
                except Exception:
                    pass
        if reject_fh:
            reject_fh.close()

    for nid, st in stats.items():
        op = plan.ops[nid]
        details = getattr(op, "details", None)
        if details:
            st["details"] = dict(details)
        tc_details = getattr(op, "tc_details", None)               # M34: a target under Transaction Control reports its commits / rollbacks
        if tc_details:
            st["details"] = {**st.get("details", {}), **{f"tc_{k}": v for k, v in tc_details.items() if k in ("commits", "rollbacks", "rows_committed_by_tc", "rows_rolled_back_by_tc")}}
        st["balanced"] = bool(op.balanced(st))
    for m in plan.mapplets.values():   # M49: roll internal statistics up to the instance
        inner = [stats[i] for i in m["nodes"]]
        m["rows_in"] = sum(stats[i]["rows_in"] for i in m["nodes"] if plan.ops[i].kind == "mapplet_input")
        m["rows_out"] = sum(stats[i]["rows_out"] for i in m["nodes"] if plan.ops[i].kind == "mapplet_output")
        m["rejected"] = sum(s["rejected"] for s in inner)
        m["filtered"] = sum(s["filtered"] for s in inner)
    if plan.mapplets:
        result["mapplets"] = plan.mapplets
    for mid, m in plan.mapplets.items():   # the canvas shows run figures by node id, so the instance gets its own entry
        stats[mid] = {"type": "mapplet", **{k: m[k] for k in ("rows_in", "rows_out", "rejected", "filtered")}, "written": 0,
                      "balanced": all(stats[i]["balanced"] for i in m["nodes"])}
    warnings = [{"node": nid, "message": m} for nid, op in plan.ops.items() for m in getattr(op, "warnings", [])]
    result.update(status=status, error=error, nodes=stats, warnings=warnings, node_order=list(plan.order), targets=outcomes,
                  transaction_log=[e for op in plan.ops.values() if getattr(op, "kind", "") == "transaction_control" for e in op.log.events],   # M34
                  rejected_total=total_rejected, rejects_sample=sample,
                  balanced=all(s["balanced"] for s in stats.values()),
                  finished_at=_now(), duration_ms=int((time.time() - t0) * 1000))
    return result
