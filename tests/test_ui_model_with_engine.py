"""The canvas model (JavaScript) builds a mapping from scratch; the Python engine must accept and run it.
Skipped when Node.js is not installed."""
import json, shutil, subprocess, tempfile, unittest
from tests.sample_files import stage_sources
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0', mapping_id: 'built_in_canvas', parameters: [{ name: 'p_status', type: 'string', default: 'ACTIVE' }], settings: { error_policy: 'reject', rejects_path: 'target_files/canvas_rejects.csv' } }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source', 60, 60), f = M.addNode(m, 'filter', 320, 60), e = M.addNode(m, 'expression', 580, 60), t = M.addNode(m, 'csv_target', 840, 60);
s.config = { path: 'source_files/customers.csv', delimiter: ',', schema: { CUSTOMER_ID: 'integer', BALANCE: 'decimal', SIGNUP_DATE: 'date' } };
f.config = { condition: 'STATUS = $p_status AND BALANCE > 1000' };
e.config = { outputs: [{ name: 'NAME_UP', expr: 'UPPER(TRIM(CUSTOMER_NAME))', type: 'string' }, { name: 'TIER', expr: "IIF(BALANCE >= 10000, 'GOLD', 'STANDARD')", type: '' }, { name: '', expr: '', type: '' }] };
t.config = { path: 'target_files/canvas_output.csv', strategy: 'truncate_load', confirm_truncate: true, fields: [{ target: 'ID', source: 'CUSTOMER_ID' }, { target: 'NAME', source: 'NAME_UP' }, { target: 'TIER', source: 'TIER' }, { target: '', source: '' }] };
for (const [a, b] of [[s, f], [f, e], [e, t]]) { const r = M.connect(m, a.id, b.id); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_JOIN = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0' }, nodes: [], edges: [] };
const o = M.addNode(m, 'csv_source', 60, 40), c = M.addNode(m, 'csv_source', 60, 220), j = M.addNode(m, 'joiner'), a = M.addNode(m, 'aggregator'), s = M.addNode(m, 'sorter'), t = M.addNode(m, 'csv_target');
o.config = { path: 'source_files/orders.csv', schema: { ORDER_ID: 'integer', CUSTOMER_ID: 'integer', AMOUNT: 'decimal' } };
c.config = { path: 'source_files/customers.csv', schema: { CUSTOMER_ID: 'integer', BALANCE: 'decimal', SIGNUP_DATE: 'date' } };
j.config = { join_type: 'inner', conditions: [{ left: 'CUSTOMER_ID', right: 'CUSTOMER_ID' }, { left: '', right: '' }], right_prefix: 'cust_' };
a.config = { group_by: ['CUSTOMER_NAME', ''], aggregates: [{ name: 'TOTAL', function: 'sum', field: 'AMOUNT' }, { name: 'N', function: 'count_all', field: 'ignored' }, { name: '', function: 'sum', field: '' }] };
s.config = { keys: [{ field: 'TOTAL', order: 'desc', nulls: 'last' }, { field: '', order: 'asc', nulls: 'last' }] };
t.config = { path: 'target_files/canvas_join.csv', strategy: 'truncate_load', confirm_truncate: true };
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
s.config = { path: 'source_files/customers.csv', schema: { CUSTOMER_ID: 'integer' } };
n.config = { columns: ['BALANCE', 'STATUS', ''], remove_when: 'any', rejected_rows: 'route', blank_as_null: false };
h.config = { output: 'ROW_KEY', type: 'string', scope: 'columns', columns: ['CUSTOMER_ID', 'STATUS'], exclude: ['junk'], algorithm: 'sha256', null_handling: 'marker', salt: '', length: '' };
k.config = { output: 'SK', type: 'integer', start: '500', step: '10', prefix: 'ignored', width: '' };       // the form can hold text; the spec must hold numbers
t.config = { path: 'target_files/keys_good.csv', strategy: 'truncate_load', confirm_truncate: true };
bad.config = { path: 'target_files/keys_bad.csv', strategy: 'truncate_load', confirm_truncate: true };
for (const [a, b, port, from] of [[s, n], [n, h], [h, k], [k, t], [n, bad, undefined, 'rejected']]) { const r = M.connect(m, a.id, b.id, port, from); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_M12 = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0', mapping_id: 'built_m12', settings: { error_policy: 'reject' } }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source'), l = M.addNode(m, 'lookup'), w = M.addNode(m, 'window'), r = M.addNode(m, 'router');
const big = M.addNode(m, 'csv_target'), other = M.addNode(m, 'csv_target');
s.config = { path: 'source_files/orders.csv', schema: { ORDER_ID: 'integer', CUSTOMER_ID: 'integer', AMOUNT: 'decimal' } };
l.config = { source: { type: 'csv', path: 'source_files/customers.csv', schema: { CUSTOMER_ID: 'integer' } }, conditions: [{ input: 'CUSTOMER_ID', operator: '=', lookup: 'CUSTOMER_ID' }, { input: '', operator: '=', lookup: '' }],
  advanced_conditions: [{ expr: 'LKP_STATUS <> IN_STATUS OR IN_AMOUNT > 0' }, { expr: '' }], return_fields: [{ field: 'CUSTOMER_NAME', output: 'CUST', default: '?' }], multiple_match: 'first', no_match: 'null' };
w.config = { partition_by: ['CUSTOMER_ID'], order_by: [{ field: 'ORDER_ID', order: 'asc', nulls: 'last' }], functions: [{ name: 'N', function: 'row_number' }, { name: 'TOTAL', function: 'running_sum', field: 'AMOUNT' }, { name: '', function: 'row_number' }] };
r.config = { mode: 'all_matches', groups: [{ name: 'big', match: 'all', conditions: [{ expr: 'AMOUNT >= 200' }, { expr: '' }] }] };
big.config = { path: 'target_files/canvas_big.csv', strategy: 'truncate_load', confirm_truncate: true, fields: [] };
other.config = { path: 'target_files/canvas_other.csv', strategy: 'truncate_load', confirm_truncate: true, fields: [] };
const links = [[s, l, 'in', 'out'], [l, w, 'in', 'out'], [w, r, 'in', 'out'], [r, big, 'in', 'big'], [r, other, 'in', 'default']];
for (const [a, b, port, from] of links) { const x = M.connect(m, a.id, b.id, port, from); if (!x.ok) throw new Error(x.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_VALIDATION = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0' }, nodes: [], edges: [] };
const s = M.addNode(m, 'csv_source'), v = M.addNode(m, 'data_validation'), ok = M.addNode(m, 'csv_target'), bad = M.addNode(m, 'csv_target');
s.config = { path: 'source_files/customers.csv', schema: { CUSTOMER_ID: 'integer' } };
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
ok.config = { path: 'target_files/v_ok.csv', strategy: 'truncate_load', confirm_truncate: true };
bad.config = { path: 'target_files/v_bad.csv', strategy: 'truncate_load', confirm_truncate: true };
for (const [a, b, port, from] of [[s, v], [v, ok], [v, bad, undefined, 'invalid']]) { const r = M.connect(m, a.id, b.id, port, from); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


BUILD_DEDUP = r"""
import * as M from './frontend/js/model.js';
const m = { base: { spec_version: '1.0' }, nodes: [], edges: [] };
const c = M.addNode(m, 'csv_source'), b = M.addNode(m, 'csv_source'), d = M.addNode(m, 'deduplicate'), x = M.addNode(m, 'row_existence'), t = M.addNode(m, 'csv_target'), dt = M.addNode(m, 'csv_target');
c.config = { path: 'source_files/customer_contacts.csv', schema: { CUSTOMER_ID: 'integer', UPDATED_AT: 'date', BALANCE: 'decimal' } };
b.config = { path: 'source_files/blocked_customers.csv', schema: { CUSTOMER_ID: 'integer' } };
// what the forms can hold: empty rows, leftovers of other settings, blank text
d.config = { scope: 'columns', columns: ['CUSTOMER_ID', ''], exclude: ['junk'], keep: 'sorted_last', value_column: 'stale', sort: [{ field: 'UPDATED_AT', order: 'asc', nulls: 'last' }, { field: '', order: 'asc', nulls: 'last' }], null_handling: 'equal', duplicate_rows: 'route', output_columns: [] };
x.config = { mode: 'not_exists', conditions: [{ primary: 'CUSTOMER_ID', reference: 'CUSTOMER_ID', operator: '=' }, { primary: '', reference: '', operator: '=' }], logic: 'and', null_handling: 'no_match', expression: '   ', reference_prefix: '' };
t.config = { path: 'target_files/canvas_clean.csv', strategy: 'truncate_load', confirm_truncate: true };
dt.config = { path: 'target_files/canvas_dups.csv', strategy: 'truncate_load', confirm_truncate: true };
for (const [a, bb, port, from] of [[c, d], [d, x, 'primary'], [b, x, 'reference'], [x, t], [d, dt, undefined, 'duplicates']]) { const r = M.connect(m, a.id, bb.id, port, from); if (!r.ok) throw new Error(r.reason); }
console.log(JSON.stringify(M.toSpec(m)));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CanvasModelWithEngine(unittest.TestCase):
    def test_spec_built_on_the_canvas_runs_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        tmp = Path(tempfile.mkdtemp())
        stage_sources(tmp, "customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertTrue(res["balanced"])
        self.assertEqual(res["nodes"]["tgt_1"]["written"], 3)
        lines = (tmp / "target_files" / "canvas_output.csv").read_text().splitlines()
        self.assertEqual(lines[0], "ID,NAME,TIER")
        self.assertEqual(lines[1], "1,ALICE RAO,GOLD")
        shutil.rmtree(tmp, ignore_errors=True)

    def test_join_aggregate_sort_built_on_the_canvas_runs_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD_JOIN], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        self.assertIn({"from": "src_2.out", "to": "join_1.right"}, spec["edges"])        # ports survive into the spec
        tmp = Path(tempfile.mkdtemp())
        stage_sources(tmp, "customers.csv", "orders.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        lines = (tmp / "target_files" / "canvas_join.csv").read_text().splitlines()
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
        stage_sources(tmp, "customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded", res)
        good = (tmp / "target_files" / "keys_good.csv").read_text().splitlines()
        bad = (tmp / "target_files" / "keys_bad.csv").read_text().splitlines()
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
        stage_sources(tmp, "customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded", res)
        good = (tmp / "target_files" / "v_ok.csv").read_text().splitlines()
        bad = (tmp / "target_files" / "v_bad.csv").read_text().splitlines()
        self.assertEqual((len(good) - 1, len(bad) - 1), (6, 2))                              # customers 4 (BALANCE abc) and 8 (not-a-date)
        self.assertTrue(bad[0].endswith("VALIDATION_STATUS,VALIDATION_ERROR_COUNT,VALIDATION_FAILED_RULES,VALIDATION_FAILED_COLUMNS,VALIDATION_MESSAGES"))
        self.assertTrue(res["balanced"], res["nodes"])
        shutil.rmtree(tmp, ignore_errors=True)


    def test_lookup_window_router_built_on_the_canvas_run_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD_M12], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        self.assertIn({"from": "rtr_1.big", "to": "tgt_1.in"}, spec["edges"])           # a group's output survives into the spec
        self.assertIn({"from": "rtr_1.default", "to": "tgt_2.in"}, spec["edges"])
        by_id = {n["id"]: n["config"] for n in spec["nodes"]}
        self.assertEqual(len(by_id["lkp_1"]["conditions"]), 1, "the empty condition row is not sent")
        self.assertEqual(len(by_id["win_1"]["functions"]), 2, "the unnamed function row is not sent")
        self.assertEqual(by_id["rtr_1"]["groups"][0]["conditions"], [{"expr": "AMOUNT >= 200"}])
        tmp = Path(tempfile.mkdtemp())
        stage_sources(tmp, "customers.csv", "orders.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
        self.assertTrue(res["balanced"], res["nodes"])
        big = (tmp / "target_files" / "canvas_big.csv").read_text().splitlines()
        other = (tmp / "target_files" / "canvas_other.csv").read_text().splitlines()
        self.assertEqual(big[0], "ORDER_ID,CUSTOMER_ID,AMOUNT,STATUS,CUST,N,TOTAL")
        self.assertEqual(len(big) - 1, 3)
        self.assertEqual(len(big) + len(other) - 2, 9)                                       # every order went to one of the two outputs
        shutil.rmtree(tmp, ignore_errors=True)


    def test_deduplicate_and_row_existence_built_on_the_canvas_run_in_the_engine(self):
        from engine.runner import run_spec
        out = subprocess.run(["node", "--input-type=module", "-e", BUILD_DEDUP], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        spec = json.loads(out)
        cfg = {n["id"]: n["config"] for n in spec["nodes"]}
        self.assertEqual(cfg["dedup_1"], {"scope": "columns", "columns": ["CUSTOMER_ID"], "keep": "sorted_last", "sort": [{"field": "UPDATED_AT", "order": "asc", "nulls": "last"}],
                                          "null_handling": "equal", "duplicate_rows": "route"})      # empty rows and the settings of other rules are not sent
        self.assertEqual(cfg["exists_1"], {"mode": "not_exists", "conditions": [{"primary": "CUSTOMER_ID", "reference": "CUSTOMER_ID", "operator": "="}], "logic": "and", "null_handling": "no_match"})
        self.assertIn({"from": "dedup_1.duplicates", "to": "tgt_2.in"}, spec["edges"])
        self.assertIn({"from": "dedup_1.out", "to": "exists_1.primary"}, spec["edges"])
        self.assertIn({"from": "src_2.out", "to": "exists_1.reference"}, spec["edges"])
        tmp = Path(tempfile.mkdtemp())
        stage_sources(tmp, "customer_contacts.csv", "blocked_customers.csv")
        res = run_spec(spec, None, str(tmp))
        self.assertEqual(res["status"], "succeeded", res)
        clean = (tmp / "target_files" / "canvas_clean.csv").read_text().splitlines()
        dups = (tmp / "target_files" / "canvas_dups.csv").read_text().splitlines()
        self.assertEqual([r.split(",")[0] for r in clean[1:]], ["1", "3", "", "5"])             # latest row per customer; customers 2 and 4 are blocked; the NULL id is not blocked
        self.assertEqual([r.split(",")[0] for r in dups[1:]], ["1", "3"])                       # the older rows
        self.assertEqual(res["nodes"]["exists_1"]["details"]["strategy"], "hash_set")
        self.assertTrue(res["balanced"], res["nodes"])
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
