// M43: how the state of a workflow run is shown. Presentation only: the stored status values are unchanged.
// A user's Stop is the existing cancel request: open + cancel_requested = "Stopping", cancelled + cancel_requested = "Stopped".
// "Cancelled" stays for runs ended by a Terminate / Abort step with status cancelled.
import { statusBadge } from "./components.js";

export const OPEN_STATUSES = ["queued", "running", "waiting"];
export const isOpen = (status) => OPEN_STATUSES.includes(status);

/** run: { status, cancel_requested, terminate_requested } -> the key shown to the user. */
export function runState(run) {
  if (!run || !run.status) return "";
  if (run.cancel_requested && isOpen(run.status)) return "stopping";
  if (run.cancel_requested && run.status === "cancelled") return "stopped";
  return run.status === "queued" ? "pending" : run.status;
}

export const RUN_STATE_OPTIONS = [["", "All statuses"], ["running", "Running"], ["pending", "Pending"], ["waiting", "Waiting"], ["stopping", "Stopping"], ["stopped", "Stopped"],
  ["succeeded", "Succeeded"], ["succeeded_with_warnings", "With warnings"], ["failed", "Failed"], ["cancelled", "Cancelled"], ["aborted", "Aborted"], ["terminated", "Terminated"]];

export const runBadge = (run) => statusBadge(runState(run));
