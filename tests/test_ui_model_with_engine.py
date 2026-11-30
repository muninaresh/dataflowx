"""The canvas model (JavaScript) builds a mapping from scratch; the Python engine must accept and run it.
Skipped when Node.js is not installed."""
import json, shutil, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0', mapping_id: 'built_in_canvas', parameters: [{ name: 'p_status', type: 'string', default: 'ACTIVE' }], settings: { error_policy: 'reject', rejects_path: 'out/canvas_rejects.csv' } }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source', 60, 60), f = M.addNode(m, 'filter', 320, 60), e = M.addNode(m, 'expression', 580, 60), t = M.addNode(m, 'csv_target', 840, 60);
s.config = { path: 'customers.csv', delimiter: ',', schema: { CUSTOMER_ID: 'integer', BALANCE: 'decimal', SIGNUP_DATE: 'date' } };
f.config = { condition: 'STATUS = $p_status AND BALANCE > 1000' };
e.config = { outputs: [{ name: 'NAME_UP', expr: 'UPPER(TRIM(CUSTOMER_NAME))', type: 'string' }, { name: 'TIER', expr: "IIF(BALANCE >= 10000, 'GOLD', 'STANDARD')", type: '' }, { name: '', expr: '', type: '' }] };
t.config = { path: 'out/canvas_output.csv', strategy: 'truncate_load', confirm_truncate: true, fields: [{ target: 'ID', source: 'CUSTOMER_ID' }, { target: 'NAME', source: 'NAME_UP' }, { target: 'TIER', source: 'TIER' }, { target: '', source: '' }] };
for (const [a, b] of [[s, f], [f, e], [e, t]]) { const r = M.connect(m, a.id, b.id); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_JOIN = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0' }, nodes: [], edges: [] };
const o = M.addNode(m, 'csv_source', 60, 40), c = M.addNode(m, 'csv_source', 60, 220), j = M.addNode(m, 'joiner'), a = M.addNode(m, 'aggregator'), s = M.addNode(m, 'sorter'), t = M.addNode(m, 'csv_target');
o.config = { path: 'orders.csv', schema: { ORDER_ID: 'integer', CUSTOMER_ID: 'integer', AMOUNT: 'decimal' } };
c.config = { path: 'customers.csv', schema: { CUSTOMER_ID: 'integer', BALANCE: 'decimal', SIGNUP_DATE: 'date' } };
j.config = { join_type: 'inner', conditions: [{ left: 'CUSTOMER_ID', right: 'CUSTOMER_ID' }, { left: '', right: '' }], right_prefix: 'cust_' };
a.config = { group_by: ['CUSTOMER_NAME', ''], aggregates: [{ name: 'TOTAL', function: 'sum', field: 'AMOUNT' }, { name: 'N', function: 'count_all', field: 'ignored' }, { name: '', function: 'sum', field: '' }] };
s.config = { keys: [{ field: 'TOTAL', order: 'desc', nulls: 'last' }, { field: '', order: 'asc', nulls: 'last' }] };
t.config = { path: 'out/canvas_join.csv', strategy: 'truncate_load', confirm_truncate: true };
const steps = [[o, j, 'left'], [c, j, 'right'], [j, a], [a, s], [s, t]];
for (const [x, y, port] of steps) { const r = M.connect(m, x.id, y.id, port); if (!r.ok) throw new Error(r.reason); }
const refused = M.connect(m, o.id, j.id, 'right');          // right already has a link
if (refused.ok) throw new Error('second link on the same port was accepted');
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_KEYS = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0' }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source'), n = M.addNode(m, 'remove_null_rows'), h = M.addNode(m, 'hash_key'), k = M.addNode(m, 'surrogate_key'), t = M.addNode(m, 'csv_target'), bad = M.addNode(m, 'csv_target');
s.config = { path: 'customers.csv', schema: { CUSTOMER_ID: 'integer' } };
n.config = { columns: ['BALANCE', 'STATUS', ''], remove_when: 'any', rejected_rows: 'route', blank_as_null: false };
h.config = { output: 'ROW_KEY', type: 'string', scope: 'columns', columns: ['CUSTOMER_ID', 'STATUS'], exclude: ['junk'], algorithm: 'sha256', null_handling: 'marker', salt: '', length: '' };
k.config = { output: 'SK', type: 'integer', start: '500', step: '10', prefix: 'ignored', width: '' };       // the form can hold text; the spec must hold numbers
t.config = { path: 'out/keys_good.csv', strategy: 'truncate_load', confirm_truncate: true };
bad.config = { path: 'out/keys_bad.csv', strategy: 'truncate_load', confirm_truncate: true };
for (const [a, b, port, from] of [[s, n], [n, h], [h, k], [k, t], [n, bad, undefined, 'rejected']]) { const r = M.connect(m, a.id, b.id, port, from); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_VALIDATION = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0' }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source'), v = M.addNode(m, 'data_validation'), ok = M.addNode(m, 'csv_target'), bad = M.addNode(m, 'csv_target');
s.config = { path: 'customers.csv', schema: { CUSTOMER_ID: 'integer' } };
v.config = { ...v.config, rules: [
  { name: 'id_int', type: 'data_type', column: 'CUSTOMER_ID', expected: 'integer', check: 'convertible', enabled: true, mandatory: true, junk: 'dropped' },
  { name: 'name_req', type: 'null_check', column: 'CUSTOMER_NAME', expect: 'present', missing: ['null', 'empty', 'blank'] },
  { name: 'bal_dec', type: 'data_type', column: 'BALANCE', expected: 'decimal' },
  { name: 'bal_prec', type: 'numeric_precision', column: 'BALANCE', precision: '10', scale: '2' },
  { name: 'bal_min', type: 'range', column: 'BALANCE', min: '0', max: '', mandatory: false },
  { name: 'signup', type: 'data_type', column: 'SIGNUP_DATE', expected: 'date' },
  { name: 'status', type: 'allowed_values', column: 'STATUS', values: ['ACTIVE', 'INACTIVE', ''] },
  { name: 'biz', type: 'expression', column: '', expression: 'CUSTOMER_ID > 0 AND STATUS IS NOT NULL' },
  { name: '', type: '' },
] };
ok.config = { path: 'out/v_ok.csv', strategy: 'truncate_load', confirm_truncate: true };
bad.config = { path: 'out/v_bad.csv', strategy: 'truncate_load', confirm_truncate: true };
for (const [a, b, port, from] of [[s, v], [v, ok], [v, bad, undefined, 'invalid']]) { const r = M.connect(m, a.id, b.id, port, from); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CanvasModelWithEngine(unittest.TestCase):
    def test_spec_built_on_the_canvas_runs_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        tmp = Path(tempfile.mkdtemp())
        shutil.copy(ROOT / "samples" / "customers.csv", tmp / "customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertTrue(res["balanced"])
        self.assertEqual(res["nodes"]["tgt_1"]["written"], 3)
        lines = (tmp / "out" / "canvas_output.csv").read_text().splitlines()
        self.assertEqual(lines[0], "ID,NAME,TIER")
        self.assertEqual(lines[1], "1,ALICE RAO,GOLD")
        shutil.rmtree(tmp, ignore_errors=True)

    def test_join_aggregate_sort_built_on_the_canvas_runs_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD_JOIN], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        self.assertIn({"from": "src_2.out", "to": "join_1.right"}, spec["edges"])        # ports survive into the spec
        tmp = Path(tempfile.mkdtemp())
        for f in ("customers.csv", "orders.csv"):
            shutil.copy(ROOT / "samples" / f, tmp / f)
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        lines = (tmp / "out" / "canvas_join.csv").read_text().splitlines()
        self.assertEqual(lines[0], "CUSTOMER_NAME,TOTAL,N")
        self.assertEqual(lines[1], "gita menon,980.00,1")
        self.assertEqual(lines[2], "alice rao,349.50,2")
        self.assertTrue(res["balanced"], res["nodes"])
        shutil.rmtree(tmp, ignore_errors=True)

    def test_hash_surrogate_and_null_row_nodes_built_on_the_canvas_run_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD_KEYS], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        self.assertIn({"from": "rmnull_1.rejected", "to": "tgt_2.in"}, spec["edges"])     # the second output survives into the spec
        self.assertIn({"from": "rmnull_1.out", "to": "hash_1.in"}, spec["edges"])
        cfg = {n["id"]: n["config"] for n in spec["nodes"]}
        self.assertEqual(cfg["hash_1"], {"output": "ROW_KEY", "type": "string", "scope": "columns", "columns": ["CUSTOMER_ID", "STATUS"], "algorithm": "sha256", "null_handling": "marker"})
        self.assertEqual(cfg["sk_1"], {"output": "SK", "type": "integer", "start": 500, "step": 10})
        self.assertEqual(cfg["rmnull_1"]["columns"], ["BALANCE", "STATUS"])
        tmp = Path(tempfile.mkdtemp())
        shutil.copy(ROOT / "samples" / "customers.csv", tmp / "customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded", res)
        good = (tmp / "out" / "keys_good.csv").read_text().splitlines()
        bad = (tmp / "out" / "keys_bad.csv").read_text().splitlines()
        self.assertEqual(len(good) - 1, 7)
        self.assertEqual(len(bad) - 1, 1)                                                 # customer 6 has no BALANCE
        self.assertTrue(bad[1].startswith("6,farhan ali"))
        self.assertTrue(good[0].endswith(",ROW_KEY,SK") and good[1].endswith(",500") and good[2].endswith(",510"))
        self.assertEqual(res["nodes"]["rmnull_1"]["details"]["rows_routed"], 1)
        self.assertTrue(res["balanced"], res["nodes"])
        shutil.rmtree(tmp, ignore_errors=True)

    def test_data_validation_node_built_on_the_canvas_runs_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD_VALIDATION], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        self.assertIn({"from": "dv_1.invalid", "to": "tgt_2.in"}, spec["edges"])
        cfg = {n["id"]: n["config"] for n in spec["nodes"]}["dv_1"]
        self.assertEqual(len(cfg["rules"]), 8)                                              # the blank rule is dropped
        self.assertEqual(cfg["rules"][3], {"name": "bal_prec", "type": "numeric_precision", "column": "BALANCE", "precision": 10, "scale": 2})
        self.assertNotIn("junk", cfg["rules"][0])
        tmp = Path(tempfile.mkdtemp())
        shutil.copy(ROOT / "samples" / "customers.csv", tmp / "customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded", res)
        good = (tmp / "out" / "v_ok.csv").read_text().splitlines()
        bad = (tmp / "out" / "v_bad.csv").read_text().splitlines()
        self.assertEqual((len(good) - 1, len(bad) - 1), (6, 2))                              # customers 4 (BALANCE abc) and 8 (not-a-date)
        self.assertTrue(bad[0].endswith("VALIDATION_STATUS,VALIDATION_ERROR_COUNT,VALIDATION_FAILED_RULES,VALIDATION_FAILED_COLUMNS,VALIDATION_MESSAGES"))
        self.assertTrue(res["balanced"], res["nodes"])
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
