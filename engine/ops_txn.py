"""M34: the Transaction Control transformation (node type `transaction_control`).

One input (`in`), one output (`out`). Every row passes through UNCHANGED and in order; no field is added or removed. For every row the
configured expression is evaluated with the existing expression engine (engine/expression.py) and must return one of the TC_* constants
(see engine/txn.py for their exact meaning). The result is attached to the batch (TCRows) and applied by the database target that follows.

Rules checked while the mapping is validated (never at run time first):
  * the expression is required, parses, and uses only incoming fields, $parameters and known functions;
  * TC_* constants may only be the RESULT of the expression (directly, or as branches of IIF / DECODE), never inside a condition or a calculation;
  * every possible result must be a transaction-control constant (a field, a number, text ... is refused); DECODE needs a default;
  * an incoming field may not be called like a transaction-control constant;
  * the node may only feed PostgreSQL / MySQL targets directly (a transformation in between could drop, add or reorder rows and so move the
    transaction boundaries; a file target commits only when the whole run succeeds), and such a target must not use commit_interval or truncate_load.
A runtime evaluation problem is NOT a rejected row (a lost boundary would silently change what is committed): it stops the run, the open
transaction is rolled back and the message names the record number.
"""
from . import expression as ex
from .ops import Batch, Op, SpecError
from .txn import CODE_NAMES, TC_CONSTANTS, TCRows, TC_CONTINUE_TRANSACTION, TransactionError, TxnLog


def _result_leaves(node, problems):
    """Walk the places the expression's RESULT can come from. Returns the leaf nodes; appends a message for anything that is not allowed."""
    kind = node[0]
    if kind == "field" and node[1] in TC_CONSTANTS:
        return [node]
    if kind == "call" and node[1] == "IIF":
        return _result_leaves(node[2][1], problems) + _result_leaves(node[2][2], problems)
    if kind == "call" and node[1] == "DECODE":
        rest = node[2][1:]
        if len(rest) % 2 == 0:
            problems.append("DECODE needs a default result (its last argument) so that every row gets a transaction action")
        leaves = []
        for i in range(0, len(rest) - 1, 2):
            leaves += _result_leaves(rest[i + 1], problems)
        if len(rest) % 2 == 1:
            leaves += _result_leaves(rest[-1], problems)
        return leaves
    if kind == "call" and node[1] in ("ABORT", "ERROR"):
        return []
    what = {"lit": "a fixed value", "bin": "a calculation or comparison", "un": "a calculation", "isnull": "a comparison"}.get(kind)
    if kind == "field":
        what = f"the field {node[1]!r}"
    elif kind == "param":
        what = f"the parameter ${node[1]}"
    elif kind == "call":
        what = f"the function {node[1]}()"
    problems.append(f"the expression can return {what}, which is not a transaction control constant. Every result must be one of: {', '.join(TC_CONSTANTS)}")
    return []


def _constants_outside_results(node, leaves, found):
    """TC_* constants used somewhere other than as a result (in a condition, a calculation ...)."""
    kind = node[0]
    if kind == "field":
        if node[1] in TC_CONSTANTS and not any(node is x for x in leaves):
            found.add(node[1])
    elif kind == "un":
        _constants_outside_results(node[2], leaves, found)
    elif kind == "bin":
        _constants_outside_results(node[2], leaves, found)
        _constants_outside_results(node[3], leaves, found)
    elif kind == "isnull":
        _constants_outside_results(node[1], leaves, found)
    elif kind == "call":
        for a in node[2]:
            _constants_outside_results(a, leaves, found)


def _substitute(node):
    """The same tree with every TC_* constant replaced by its numeric code, so the standard evaluator can run it unchanged."""
    kind = node[0]
    if kind == "field" and node[1] in TC_CONSTANTS:
        return ("lit", TC_CONSTANTS[node[1]][0])
    if kind == "un":
        return ("un", node[1], _substitute(node[2]))
    if kind == "bin":
        return ("bin", node[1], _substitute(node[2]), _substitute(node[3]))
    if kind == "isnull":
        return ("isnull", _substitute(node[1]), node[2])
    if kind == "call":
        return ("call", node[1], [_substitute(a) for a in node[2]])
    return node


def analyze(text, in_fields, params):
    """Validate a transaction control expression. Returns (ast or None, [messages]). Shared by the operator and the designer's check."""
    try:
        ast = ex.parse(text)
    except ex.ExpressionError as exc:
        return None, [f"expression: {exc}"]
    msgs = []
    names = set(in_fields or [])
    for clash in sorted(names & set(TC_CONSTANTS)):
        msgs.append(f"incoming field {clash!r} has the name of a transaction control constant: rename it before using this transformation")
    used = ex.fields_in(ast)
    for f in sorted(used):
        if f in TC_CONSTANTS or f in names:
            continue
        if f.upper().startswith("TC_"):
            msgs.append(f"unsupported transaction control constant {f!r}. Supported: {', '.join(TC_CONSTANTS)}")
        else:
            msgs.append(f"expression uses unknown field {f!r}")
    msgs += [f"expression uses undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(params or {}))]
    problems = []
    leaves = _result_leaves(ast, problems)
    msgs += list(dict.fromkeys(problems))
    if not problems and not leaves and not _only_aborts(ast):
        msgs.append("the expression never returns a transaction control constant")
    outside = set()
    _constants_outside_results(ast, leaves, outside)
    msgs += [f"{c} can only be the result of the expression (for example IIF(condition, {c}, TC_CONTINUE_TRANSACTION)), not part of a condition or calculation" for c in sorted(outside)]
    return (None if msgs else ast), msgs


def _only_aborts(ast):
    return ast[0] == "call" and ast[1] in ("ABORT", "ERROR")


class TransactionControlOp(Op):
    kind = "transaction_control"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.log = TxnLog(node_id, (ctx or {}).get("mapping_name"))
        self.record_no = 0
        self.targets = []

    def out_fields(self, in_fields):
        text = self.config.get("expression")
        if not isinstance(text, str) or not text.strip():
            raise self.err("a transaction control expression is required, for example IIF(STATUS = 'COMPLETED', TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION)")
        ast, msgs = analyze(text, in_fields, self.ctx.get("params"))
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.ast, self.eval_ast = ast, _substitute(ast)
        return list(in_fields)                           # nothing is added, nothing is removed

    def graph_errors(self, ops, outputs):
        """Called once the graph is known: what may follow this node. Also tells every following target that it is under transaction control."""
        msgs = []
        for cid in outputs.get(self.id, {}).get("out", []):
            child = ops[cid]
            if not getattr(child, "supports_transaction_control", False):
                msgs.append(f"[{self.id}] must be linked directly to a PostgreSQL or MySQL target, but it feeds [{cid}] ({child.kind}). "
                            f"Put the other transformations before Transaction Control: rows changed after it could move the transaction boundaries, and file targets commit only when the whole run succeeds")
                continue
            opcfg = getattr(child, "opcfg", None)
            if opcfg is not None and opcfg.commit_interval:
                msgs.append(f"[{cid}] operation.commit_interval cannot be combined with Transaction Control [{self.id}]: the expression decides when to commit. Clear the commit interval")
            if getattr(child, "strategy", None) == "truncate_load":
                msgs.append(f"[{cid}] truncate_load cannot be combined with Transaction Control [{self.id}]: the truncate must stay undoable until the run succeeds. Use append or an operation mode")
            child.txn_ctl = self
            self.targets.append(cid)
        return msgs

    def _scan(self, rows):
        """Evaluate the expression for every row in order. Returns (actions, rows evaluated, error or None). The actions of the rows
        BEFORE a failing row are kept: they must still reach the target (see process_chunks), or the outcome would depend on the batch size."""
        params, tc, log = self.ctx.get("params"), [], self.log
        for i, row in enumerate(rows):
            self.record_no += 1
            try:
                value = ex.evaluate(self.eval_ast, row, params)
            except ex.EvalError as exc:
                log.bump("expression_failures")
                log.record("expression_failed", row=self.record_no, status="failed", error="the expression could not be evaluated for this record")
                return tc, i, TransactionError(f"[{self.id}] the transaction control expression failed at record {self.record_no}: {exc}")
            except Exception as exc:                         # ABORT(): stops the run with the user's own message
                log.bump("expression_failures")
                log.record("expression_failed", row=self.record_no, status="failed", error="the run was stopped by the expression")
                return tc, i, exc
            if isinstance(value, bool) or not isinstance(value, int) or value not in CODE_NAMES:
                log.bump("expression_failures")
                log.record("expression_failed", row=self.record_no, status="failed", error="the expression did not return a transaction control constant")
                return tc, i, TransactionError(f"[{self.id}] the transaction control expression returned {value!r} at record {self.record_no}; "
                                               f"it must return one of {', '.join(TC_CONSTANTS)}")
            log.bump("rows_evaluated")
            if value == TC_CONTINUE_TRANSACTION:
                log.bump("continued")
                continue
            log.bump(CODE_NAMES[value][3:].lower())      # TC_COMMIT_BEFORE -> commit_before
            tc.append((i, value, self.record_no))
        return tc, len(rows), None

    def process(self, rows):
        tc, _upto, error = self._scan(rows)
        if error is not None:
            raise error
        return Batch(TCRows(rows, tc), [], 0)

    def process_chunks(self, rows):
        """What the runner uses. If row N fails, rows 1..N-1 (with their commit / rollback actions) are passed on FIRST and only then the run fails,
        so the target has applied exactly the actions that came before the failing row, whatever the batch size."""
        tc, upto, error = self._scan(rows)
        if upto:
            yield Batch(TCRows(rows[:upto], tc), [], 0)
        if error is not None:
            raise error

    @property
    def details(self):
        d = dict(self.log.counts)
        if self.log.dropped:
            d["log_events_dropped"] = self.log.dropped
        return d


TXN_OPS = {TransactionControlOp.kind: TransactionControlOp}
