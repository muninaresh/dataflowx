import pathlib, tempfile, unittest
from engine.migration import params
from engine.migration.mapplets import expand
from engine.migration.convert import Unsupported, _lookup, expression, parameters
from engine.migration import convert, parse_exports
from engine.runner import run_spec
from engine.spec import build_plan

XML = (pathlib.Path(__file__).parent / "fixtures/powercenter/customer.xml").read_text()

class Migration(unittest.TestCase):
    def test_convert_and_validate(self):
        r = convert(parse_exports([("c.xml", XML)]))
        self.assertEqual(r["mappings"]["m_load"]["status"], "Requires Manual Configuration")
        with tempfile.TemporaryDirectory() as d:
            for n in ("source_files", "target_files"):
                (pathlib.Path(d) / n).mkdir()
            (pathlib.Path(d) / "source_files/CUST.csv").write_text("ID,NAME\n1,  asha \n")
            build_plan(r["specs"]["m_load"], d)

    def test_unsupported_is_not_emitted(self):
        r = convert(parse_exports([("c.xml", XML.replace("UPPER(", "REG_EXTRACT("))]))
        self.assertNotIn("m_load", r["specs"])
        self.assertIn("REG_EXTRACT", r["mappings"]["m_load"]["notes"][0])

    def test_invalid_and_missing(self):
        with self.assertRaises(ValueError):
            parse_exports([("x.xml", "<POWERMART>")])
        r = convert(parse_exports([("c.xml", XML.replace('MAPPINGNAME="m_load"', 'MAPPINGNAME="gone"'))]))
        self.assertTrue(r["missing"])

class Execution(unittest.TestCase):
    def test_converted_mapping_runs(self):
        spec = convert(parse_exports([("c.xml", XML)]))["specs"]["m_load"]
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "source_files").mkdir(); (root / "target_files").mkdir()
            (root / "source_files/CUST.csv").write_text("ID,NAME\n1,  asha \n")
            run_spec(spec, data_root=d)
            self.assertEqual((root / "target_files/CUST_OUT.csv").read_text().split(), ["ID,FULL_NAME", "1,ASHA"])

class Expressions(unittest.TestCase):
    def test_params_builtins_comments(self):
        out = expression("IIF(A = $$P, SYSTIMESTAMP, SESSSTARTTIME) -- note", {"A"}, [], {"P"})
        self.assertEqual(out, "IIF(A = $P, NOW(), $RUN_START)")
        self.assertEqual(expression("CONCAT(A, '--x')", {"A"}, []), "CONCAT(A, '--x')")

    def test_variable_is_refused(self):
        with self.assertRaises(Unsupported):
            parameters([{"name": "$$V", "type": "string", "default": "", "isparam": "NO"}], {"$$V"})

class ParamsAndMapplets(unittest.TestCase):
    def test_scope_precedence(self):
        s = params.parse("[Global]\n$$A=1\n$$B=1\n[F.WF:w]\n$$A=2\n[F.WF:w.ST:s]\n$$A=3\n")
        self.assertEqual(params.resolve(s, "F", "w", "s"), {"$$A": "3", "$$B": "1"})
        self.assertEqual(params.resolve(s, "F", "other")["$$A"], "1")

    def test_mapplet_is_inlined(self):
        port = lambda n: {"name": n}
        ir = {"mapplets": {"mp": {"instances": {"IN": {"ref": "IN", "type": "Input Transformation"}, "E": {"ref": "E", "type": "Expression"},
                                                  "OUT": {"ref": "OUT", "type": "Output Transformation"}},
                                  "transforms": {"IN": {"ports": [port("a")]}, "OUT": {"ports": [port("b")]}},
                                  "links": [("IN", "a", "E", "x"), ("E", "y", "OUT", "b")]}}}
        m = {"instances": {"M": {"ref": "mp", "type": "Mapplet"}}, "transforms": {}, "links": [("S", "f", "M", "a"), ("M", "b", "T", "g")]}
        self.assertEqual(sorted(expand(m, ir)["links"]), [("M/E", "y", "T", "g"), ("S", "f", "M/E", "x")])

class Lookup(unittest.TestCase):
    def test_converted_lookup_runs(self):
        t = {"props": {"Lookup table name": "city", "Lookup condition": "CODE = in_code"},
             "ports": [{"name": "in_code", "porttype": "INPUT"}, {"name": "CODE", "porttype": "LOOKUP"},
                       {"name": "NAME", "porttype": "LOOKUP/OUTPUT"}]}
        config = _lookup("L", t, [("S", "code", "in_code")], [], None)
        spec = {"spec_version": "1.0", "name": "l", "nodes": [
            {"id": "s", "type": "csv_source", "config": {"path": "in.csv"}}, {"id": "l", "type": "lookup", "config": config},
            {"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "append"}}],
            "edges": [{"from": "s", "to": "l"}, {"from": "l", "to": "t"}]}
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "lookup_files").mkdir()
            (root / "lookup_files/city.csv").write_text("CODE,NAME\nT,Tirupati\n")
            (root / "in.csv").write_text("code\nT\n")
            result = run_spec(spec, data_root=d)
            self.assertIn("Tirupati", (root / "out.csv").read_text())
