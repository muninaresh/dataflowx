"""Executes a validated plan batch by batch and reports statistics.

Guarantees implemented here (design document, sections 9.5, 9.6):
  * Validation happens before anything is touched; an invalid mapping never partially runs.
  * Every row is accounted for at every node: in = out + rejected + filtered (+ written).
  * Targets are written to temporary files and committed only if the whole run succeeds.
  * The result reports each target's outcome separately.
  * Layout information in the spec is ignored by the engine.
"""
import csv
import json
import time
import uuid
from datetime import datetime, timezone

from .ops import SpecError, resolve_path
from .spec import build_plan


class RunFailed(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    stats = {nid: {"type": plan.ops[nid].kind, "rows_in": 0, "rows_out": 0, "rejected": 0, "filtered": 0, "written": 0}
             for nid in plan.ops}
    sample, total_rejected = [], 0
    reject_fh = reject_writer = None
    if settings.get("rejects_path"):
        rp = resolve_path(data_root, settings["rejects_path"])
        rp.parent.mkdir(parents=True, exist_ok=True)
        reject_fh = open(rp, "w", newline="", encoding="utf-8")
        reject_writer = csv.writer(reject_fh, lineterminator="\n")
        reject_writer.writerow(["node", "code", "message", "row_json"])

    def record_rejects(nid, rejected):
        nonlocal total_rejected
        for row, code, message in rejected:
            total_rejected += 1
            if reject_writer:
                reject_writer.writerow([nid, code, message, json.dumps(row, default=str)])
            if len(sample) < 20:
                sample.append({"node": nid, "code": code, "message": message})
        if rejected and policy == "fail":
            raise RunFailed(f"[{nid}] {rejected[0][1]}: {rejected[0][2]} (error_policy is 'fail')")
        if max_errors is not None and total_rejected > max_errors:
            raise RunFailed(f"Error threshold exceeded: {total_rejected} rejected rows (max_errors={max_errors})")

    def push(nid, rows):
        res = plan.ops[nid].process(rows)
        st = stats[nid]
        st["rows_in"] += len(rows)
        st["rows_out"] += len(res.rows)
        st["filtered"] += res.filtered
        st["rejected"] += len(res.rejected)
        st["written"] += res.written
        record_rejects(nid, res.rejected)
        if res.rows:
            for child in plan.children[nid]:
                push(child, res.rows)

    started_targets = []
    try:
        for tid in plan.targets:
            plan.ops[tid].begin()
            started_targets.append(tid)
        for sid in plan.sources:
            for batch in plan.ops[sid].read_batches(batch_size):
                st = stats[sid]
                st["rows_in"] += batch.rows_in
                st["rows_out"] += len(batch.rows)
                st["rejected"] += len(batch.rejected)
                record_rejects(sid, batch.rejected)
                if batch.rows:
                    for child in plan.children[sid]:
                        push(child, batch.rows)
        outcomes = {}
        for tid in plan.targets:
            plan.ops[tid].commit()
            outcomes[tid] = {"status": "committed", "rows_written": plan.ops[tid].rows_written}
        status = "succeeded_with_warnings" if total_rejected else "succeeded"
        error = None
    except Exception as exc:  # any failure rolls every target back
        outcomes = {}
        for tid in started_targets:
            plan.ops[tid].rollback()
            outcomes[tid] = {"status": "rolled_back", "rows_written": 0}
        status, error = "failed", f"{type(exc).__name__}: {exc}"
    finally:
        if reject_fh:
            reject_fh.close()

    for st in stats.values():
        st["balanced"] = st["rows_in"] == st["rows_out"] + st["rejected"] + st["filtered"] + st["written"]
    result.update(status=status, error=error, nodes=stats, targets=outcomes,
                  rejected_total=total_rejected, rejects_sample=sample,
                  balanced=all(s["balanced"] for s in stats.values()),
                  finished_at=_now(), duration_ms=int((time.time() - t0) * 1000))
    return result
