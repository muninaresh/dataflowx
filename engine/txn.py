"""M34: Transaction Control, the parts shared by the operator (ops_txn.py) and the database targets.

Model
-----
A Transaction Control node does NOT touch a database. For every incoming row it evaluates its expression and tags the batch it passes on
(`TCRows`, an ordinary list of the unchanged rows that also carries `.tc`, a list of (row index, action code, record number) for the rows
whose action is not CONTINUE). The database target that receives such a batch (`TxnTargetMixin.process_tc`) applies the actions in row order
on ITS OWN connection, so the semantics of every action are exact:

    TC_COMMIT_BEFORE     commit what was written so far, THEN write the current row (it starts the next transaction)
    TC_COMMIT_AFTER      write the current row, THEN commit (the current row is in the committed transaction)
    TC_ROLLBACK_BEFORE   roll back what was written so far, THEN write the current row (it starts the next transaction)
    TC_ROLLBACK_AFTER    write the current row, THEN roll back (the current row is rolled back with the transaction)
    TC_CONTINUE_TRANSACTION   nothing happens; the row joins the open transaction

Rows still open when the data ends are committed by the run's final commit (as in PowerCenter). A failure rolls back only the transaction
that is open; transactions committed earlier are permanent and the run reports the target as "partially_committed".

A target commits and rolls back its own connection only: there is no atomic transaction across several targets or connections.
"""
import logging
from datetime import datetime, timezone

LOG = logging.getLogger("dataflowx.txn")
LOG.addHandler(logging.NullHandler())      # the application decides where these records go; without a handler Python would print them to stderr

TC_CONTINUE_TRANSACTION, TC_COMMIT_BEFORE, TC_COMMIT_AFTER, TC_ROLLBACK_BEFORE, TC_ROLLBACK_AFTER = 0, 1, 2, 3, 4

# name -> (code, one-line description). The values are the PowerCenter ones. This table is the single source of truth: the validator, the
# evaluator, the designer (through the API's validation message and frontend/js/txn_logic.js, which is checked against it by a test) use it.
TC_CONSTANTS = {
    "TC_CONTINUE_TRANSACTION": (TC_CONTINUE_TRANSACTION, "Continue the current transaction: the row joins the open transaction"),
    "TC_COMMIT_BEFORE": (TC_COMMIT_BEFORE, "Commit the open transaction before the current row is written; the current row starts a new transaction"),
    "TC_COMMIT_AFTER": (TC_COMMIT_AFTER, "Write the current row, then commit: the current row is part of the committed transaction"),
    "TC_ROLLBACK_BEFORE": (TC_ROLLBACK_BEFORE, "Roll back the open transaction before the current row is written; the current row starts a new transaction"),
    "TC_ROLLBACK_AFTER": (TC_ROLLBACK_AFTER, "Write the current row, then roll back: the current row is rolled back with the transaction"),
}
CODE_NAMES = {code: name for name, (code, _d) in TC_CONSTANTS.items()}
BEFORE = (TC_COMMIT_BEFORE, TC_ROLLBACK_BEFORE)
COMMITS = (TC_COMMIT_BEFORE, TC_COMMIT_AFTER)
MAX_LOG_EVENTS = 1000          # per Transaction Control node; further events are only counted (details["log_events_dropped"])


class TransactionError(RuntimeError):
    """A transaction-control action or its expression failed. The run stops and the open transactions are rolled back."""


class TCRows(list):
    """The rows of a batch, unchanged, plus the transaction actions attached to some of them.
    tc: list of (index in this batch, action code, record number counted over the whole run), ascending by index."""
    tc = ()

    def __init__(self, rows=(), tc=()):
        super().__init__(rows)
        self.tc = list(tc)


class TxnLog:
    """Execution log of one Transaction Control node: a bounded list of events plus counters. Holds no row values and no credentials."""

    def __init__(self, node_id, mapping_name=None):
        self.node_id, self.mapping_name = node_id, mapping_name
        self.events, self.dropped = [], 0
        self.counts = {"rows_evaluated": 0, "continued": 0, "commit_before": 0, "commit_after": 0, "rollback_before": 0, "rollback_after": 0,
                       "commits": 0, "rollbacks": 0, "commit_failures": 0, "rollback_failures": 0, "expression_failures": 0,
                       "transactions_started": 0, "rows_committed_by_tc": 0, "rows_rolled_back_by_tc": 0}

    def bump(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    def record(self, event, *, target=None, row=None, action=None, rows_in_transaction=None, status="ok", error=None):
        entry = {"timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "node": self.node_id, "target": target,
                 "event": event, "action": action, "record": row, "rows_in_transaction": rows_in_transaction, "status": status}
        if self.mapping_name:
            entry["mapping"] = self.mapping_name
        if error:
            entry["error"] = str(error)[:300]
        LOG.log(logging.ERROR if status != "ok" else logging.INFO, "txn %s", {k: v for k, v in entry.items() if v is not None})
        if len(self.events) < MAX_LOG_EVENTS:
            self.events.append(entry)
        else:
            self.dropped += 1


class TxnTargetMixin:
    """For targets with a real database transaction (PostgreSQL, MySQL): applies the actions of a TCRows batch in row order.

    The class that mixes this in provides: conn (a DB-API connection, autocommit off), process(rows) -> Batch, rows_written,
    early_committed_rows (rows already made permanent), and op_classify_error(exc) -> (kind, code, safe message)."""
    supports_transaction_control = True
    txn_ctl = None             # the Transaction Control operator feeding this target; set by the graph check

    # ---- state
    def _tc_state(self):
        if getattr(self, "_tc_ready", None) is not self.conn:   # a fresh connection (begin()) means fresh transaction state
            self._tc_ready, self._tc_pending, self.tc_rolled_back_rows = self.conn, 0, 0
            self._tc_started_logged = False
        return self._tc_pending

    @property
    def tc_details(self):
        log = self.txn_ctl.log if self.txn_ctl else None
        return dict(log.counts) if log else {}

    def _tc_log(self, event, **kw):
        log = self.txn_ctl.log if self.txn_ctl else None
        if log:
            log.record(event, target=self.id, **kw)

    def _tc_error_text(self, exc):
        try:
            return self.op_classify_error(exc)[2]
        except Exception:
            return type(exc).__name__

    # ---- run
    def process_tc(self, rows):
        """Write a batch while honouring its transaction actions. Returns the combined Batch of everything written."""
        from .ops import Batch
        self._tc_state()
        if not self._tc_started_logged:
            self._tc_started_logged = True
            self._tc_log("transaction_started", rows_in_transaction=0)
            if self.txn_ctl:
                self.txn_ctl.log.bump("transactions_started")
        total, pos = Batch([], [], 0, written=0), 0

        def write(segment):
            if not segment:
                return
            res = self.process(list(segment))
            total.rejected.extend(res.rejected)
            total.filtered += res.filtered
            total.written += res.written
            self._tc_pending += res.written

        for index, code, record in rows.tc:
            if code in BEFORE:
                write(rows[pos:index])
                pos = index
                self._tc_action(code, record)
            else:
                write(rows[pos:index + 1])
                pos = index + 1
                self._tc_action(code, record)
        write(rows[pos:])
        return total

    def _tc_action(self, code, record):
        name, pending = CODE_NAMES[code], self._tc_pending
        log = self.txn_ctl.log if self.txn_ctl else None
        committing = code in COMMITS
        try:
            if committing:
                self.conn.commit()
            else:
                self.conn.rollback()
        except Exception as exc:
            text = self._tc_error_text(exc)
            if log:
                log.bump("commit_failures" if committing else "rollback_failures")
            self._tc_log("commit_failed" if committing else "rollback_failed", row=record, action=name, rows_in_transaction=pending, status="failed", error=text)
            raise TransactionError(f"[{self.id}] {'commit' if committing else 'rollback'} failed at record {record} ({name}): {text}") from None
        if committing:
            self.early_committed_rows += pending
            if log:
                log.bump("commits")
                log.bump("rows_committed_by_tc", pending)
        else:
            self.rows_written -= pending               # those rows no longer exist in the target
            self.tc_rolled_back_rows += pending
            if log:
                log.bump("rollbacks")
                log.bump("rows_rolled_back_by_tc", pending)
        self._tc_pending = 0
        self._tc_log("commit" if committing else "rollback", row=record, action=name, rows_in_transaction=pending)
        self._tc_log("transaction_started", row=record, rows_in_transaction=0)
        if log:
            log.bump("transactions_started")


def note_final(op, action, error=None):
    """The run's own final commit / rollback of a target fed by Transaction Control (called by the runner). Never raises."""
    ctl = getattr(op, "txn_ctl", None)
    if ctl is None:
        return
    try:
        pending = getattr(op, "_tc_pending", None)
        if action == "rollback" and pending:
            op.tc_rolled_back_rows = getattr(op, "tc_rolled_back_rows", 0) + pending
            ctl.log.bump("rows_rolled_back_by_tc", 0)
        ctl.log.record(f"run_{action}", target=op.id, rows_in_transaction=pending, status="ok" if error is None else "failed", error=error)
        ctl.log.bump("commits" if action == "commit" else "rollbacks")
        if action == "commit" and pending:
            ctl.log.bump("rows_committed_by_tc", pending)
    except Exception:
        pass
