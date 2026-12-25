"""Runs a Runtime with real concurrency: activities go to a thread pool; the coordinating call never sleeps through
a Wait. When nothing but timers is left it returns "suspended" so the worker is free until next_wake()."""
import time
from concurrent.futures import FIRST_COMPLETED, wait

from .runtime import ActivityError


def drive(runtime, execute, pool, save=lambda rt: None, cancel_requested=lambda: None, block_on_timers=False, sleep=None):
    """execute(activity) -> output dict, or raises ActivityError. Returns "finished" or "suspended".
    The state is saved BEFORE activities start, so after a crash they are known to have been started."""
    running = {}
    saved_at = 0.0

    def run_one(activity):
        try:
            return execute(activity), None
        except ActivityError as exc:
            return None, exc
        except Exception as exc:
            return None, ActivityError("ACTIVITY_ERROR", f"{type(exc).__name__}: {exc}")

    while True:
        stop = cancel_requested()          # None, a reason, or (reason, final status, child runs still open)
        if stop and not runtime.finished:
            reason, status, children = stop if isinstance(stop, tuple) else (stop, "cancelled", False)
            runtime.stopping = True
            if not running:
                if children:
                    save(runtime)
                    return "suspended"
                runtime.cancel(reason, status)          # nothing is executing any more: the outcome is now true
        activities = runtime.advance() if not runtime.finished else []
        busy = not runtime.finished and not runtime.stopping and bool(runtime.queue)        # advance() handed control back in the middle of work
        if activities or not busy or time.monotonic() - saved_at >= 1:
            save(runtime)
            saved_at = time.monotonic()
        for a in activities:
            running[pool.submit(run_one, a)] = a
        if running:                       # even a finished run waits here: a step that is still working must not be orphaned
            wake = runtime.next_wake()
            timeout = 0 if busy else 0.5 if wake is None or runtime.finished else max(0.0, min(0.5, wake - runtime.clock()))
            done, _ = wait(list(running), timeout=timeout, return_when=FIRST_COMPLETED)
            for fut in sorted(done, key=lambda f: (running[f]["frame"], running[f]["node"])):
                output, error = fut.result()
                runtime.complete_activity(running.pop(fut), output, error)
            continue
        if runtime.finished:
            save(runtime)
            return "finished"
        if runtime.stopping or activities or runtime.queue:
            continue
        wake = runtime.next_wake()
        if wake is None:
            runtime.cancel("STALLED: no step can run (please report this as a defect)")
            continue
        if wake > runtime.clock():
            if not block_on_timers:
                return "suspended"
            sleep(min(0.5, wake - runtime.clock()))
