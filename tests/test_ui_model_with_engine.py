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


if __name__ == "__main__":
    unittest.main()
