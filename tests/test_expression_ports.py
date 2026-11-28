"""The Expression node's port model: input / output / variable ports, ordering rules and what leaves the node."""
import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.ops import SpecError
from engine.runner import run_spec
from engine.spec import build_plan

DATA = "id,first,last,amount,joined\n1,  ann ,lee,10.50,2024-01-15\n2,bob,,3.00,2024-02-29\n3,cy,ray,abc,2024-03-31\n"
SCHEMA = {"id": "integer", "amount": "decimal"}


def port(name, flags="", expr=None, type=None):
    """flags: any of I (input), O (output), V (variable)."""
    p = {"name": name}
    if "I" in flags: p["input"] = True
    if "O" in flags: p["output"] = True
    if "V" in flags: p["variable"] = True
    if expr is not None: p["expr"] = expr
    if type is not None: p["type"] = type
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "in.csv").write_text(DATA)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def spec(self, ports, after=None, schema=SCHEMA, params=None):
        nodes = [{"id": "s", "type": "csv_source", "config": {"path": "in.csv", "schema": schema}},
                 {"id": "e", "type": "expression", "config": {"ports": ports}}]
        edges = [{"from": "s.out", "to": "e.in"}]
        last = "e"
        if after:
            nodes.append(after); edges.append({"from": "e.out", "to": f"{after['id']}.in"}); last = after["id"]
        nodes.append({"id": "t", "type": "csv_target", "config": {"path": "out.csv", "strategy": "truncate_load", "confirm_truncate": True}})
        edges.append({"from": f"{last}.out", "to": "t.in"})
        return {"spec_version": "1.0", "parameters": params or [], "nodes": nodes, "edges": edges}

    def run_it(self, ports, **kw):
        return run_spec(self.spec(ports, **kw), None, str(self.tmp))

    def out(self):
        with open(self.tmp / "out.csv", newline="") as fh:
            return list(csv.DictReader(fh))

    def errors(self, ports, **kw):
        try:
            build_plan(self.spec(ports, **kw), str(self.tmp))
        except SpecError as exc:
            return " | ".join(exc.messages)
        return ""


class WhatLeavesTheNode(Base):
    def test_pass_through_input_only_variable_and_output(self):
        res = self.run_it([
            port("id", "IO"),                                       # input + output: passes straight through
            port("first", "I"), port("last", "I"),                  # input only: usable, but not passed on
            port("v_clean", "V", "TRIM(first)"),                    # variable: internal helper
            port("full_name", "O", "UPPER(v_clean) || ' ' || NVL(UPPER(last), '?')")])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)   # the 'abc' amount is rejected at the source
        self.assertEqual(self.out(), [{"id": "1", "full_name": "ANN LEE"}, {"id": "2", "full_name": "BOB ?"}])
        e = res["nodes"]["e"]
        self.assertEqual((e["rows_in"], e["rows_out"]), (2, 2))
        self.assertTrue(res["balanced"])

    def test_only_output_ports_are_fields_downstream_in_port_order(self):
        plan = build_plan(self.spec([port("last", "I"), port("zeta", "O", "1"), port("v", "V", "2"), port("id", "IO"), port("alpha", "O", "zeta + v")]), str(self.tmp))
        self.assertEqual(plan.fields["e"], ["zeta", "id", "alpha"])        # the order the ports are listed in; no input-only, no variable
        self.assertEqual(plan.fields["t"], ["zeta", "id", "alpha"])

    def test_a_variable_cannot_be_used_by_the_next_node(self):
        after = {"id": "f", "type": "filter", "config": {"condition": "v_total > 1"}}
        msg = self.errors([port("id", "IO"), port("amount", "I"), port("v_total", "V", "amount * 2")], after=after)
        self.assertIn("[f] condition uses unknown field 'v_total'", msg)           # it has to leave through an output port
        ok = {"id": "f", "type": "filter", "config": {"condition": "total > 1"}}
        self.assertEqual(self.errors([port("id", "IO"), port("amount", "I"), port("v_total", "V", "amount * 2"), port("total", "O", "v_total")], after=ok), "")

    def test_unused_incoming_fields_are_simply_dropped(self):
        plan = build_plan(self.spec([port("id", "IO")]), str(self.tmp))
        self.assertEqual(plan.fields["e"], ["id"])


class OrderingAndScope(Base):
    def test_expressions_see_input_ports_and_ports_above_them(self):
        res = self.run_it([port("id", "I"), port("a", "V", "id * 10"), port("b", "V", "a + 1"), port("c", "O", "b * 2"), port("d", "O", "c + a")])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual([(r["c"], r["d"]) for r in self.out()], [("22", "32"), ("42", "62")])

    def test_using_a_port_that_is_defined_lower_down_is_explained(self):
        msg = self.errors([port("id", "I"), port("c", "O", "b + 1"), port("b", "V", "id")])
        self.assertIn("port c uses 'b' before it is defined: move 'b' above it", msg)

    def test_a_port_cannot_use_itself(self):
        self.assertIn("port x cannot use itself", self.errors([port("id", "I"), port("x", "O", "x + 1")]))   # no running totals yet: variables forget the previous row

    def test_incoming_fields_must_be_declared_as_input_ports(self):
        msg = self.errors([port("id", "IO"), port("shout", "O", "UPPER(first)")])            # 'first' is incoming but not an input port here
        self.assertIn("port shout uses unknown field 'first': add it as an input port", msg)

    def test_variables_are_recalculated_for_every_row(self):
        res = self.run_it([port("id", "I"), port("v", "V", "id * 100"), port("out", "O", "v")])
        self.assertEqual([r["out"] for r in self.out()], ["100", "200"])      # no value is carried from one row to the next


class RulesForFlags(Base):
    def test_each_rule_has_a_message(self):
        cases = [
            ([port("id", "I"), port("v", "VO", "1")], "is a variable, so it cannot also be input or output"),
            ([port("id", "IV", "1"), port("x", "O", "1")], "is a variable, so it cannot also be input or output"),
            ([port("id", "I"), port("x", "", "1"), port("y", "O", "1")], "tick Input, Output or Variable"),
            ([port("id", "IO", "id + 1")], "input port 'id' cannot have an expression"),
            ([port("id", "I"), port("x", "O")], "output port 'x' needs an expression"),
            ([port("id", "I"), port("v", "V"), port("x", "O", "1")], "variable port 'v' needs an expression"),
            ([port("id", "IO"), port("id", "O", "1")], "port 'id' is defined twice"),
            ([port("ghost", "IO")], "input port 'ghost' is not an incoming field"),
            ([port("id", "I"), port("not valid", "O", "1")], "port name 'not valid' is not valid"),
            ([port("id", "I"), port("x", "O", "id", "blob")], "type 'blob' is not one of"),
            ([port("id", "I"), port("x", "O", "id +")], "port x:"),
            ([port("id", "I"), port("x", "O", "NOPE(id)")], "Unknown function NOPE"),
            ([port("id", "I"), port("x", "O", "id + $p_missing")], "undeclared parameter $p_missing"),
            ([port("id", "I"), port("v", "V", "id")], "no output ports"),
            ([], "no output ports"),
        ]
        for ports, expected in cases:
            self.assertIn(expected, self.errors(ports), ports)

    def test_names_that_are_not_valid_identifiers_still_pass_through(self):
        (self.tmp / "in.csv").write_text("id,First Name\n1,ann\n")
        self.assertEqual(build_plan(self.spec([port("id", "IO"), port("First Name", "IO")], schema={"id": "integer"}), str(self.tmp)).fields["e"], ["id", "First Name"])

    def test_ports_must_be_a_list_of_named_dicts(self):
        self.assertIn("config.ports must be a list", self.errors("nonsense"))
        self.assertIn("every port needs a name", self.errors([{"input": True}, port("id", "IO")]))
        self.assertIn("every port needs a name", self.errors([5, port("id", "IO")]))


class ValuesAndErrors(Base):
    def test_output_types_convert_and_reject_what_cannot_convert(self):
        res = self.run_it([port("id", "I"), port("joined", "I"), port("amount", "I"), port("n", "O", "id", "string"), port("d", "O", "TO_DATE(joined)", "date"),
                           port("cents", "O", "amount * 100", "integer")], schema={"id": "integer", "amount": "decimal", "joined": "string"})
        self.assertEqual(res["status"], "succeeded_with_warnings", res)       # row 3: amount 'abc' is rejected at the source
        self.assertEqual(self.out(), [{"n": "1", "d": "2024-01-15", "cents": "1050"}, {"n": "2", "d": "2024-02-29", "cents": "300"}])

    def test_a_failing_expression_rejects_just_that_row_with_the_port_name(self):
        res = self.run_it([port("id", "IO"), port("last", "I"), port("up", "O", "IIF(ISNULL(last), ERROR('last name is missing'), UPPER(last))")])
        self.assertEqual(res["nodes"]["e"]["rejected"], 1)
        self.assertEqual([r["id"] for r in self.out()], ["1"])
        reject = [r for r in res["rejects_sample"] if r["node"] == "e"][0]
        self.assertEqual(reject["code"], "EXPRESSION_ERROR"); self.assertIn("up:", reject["message"]); self.assertIn("last name is missing", reject["message"])
        self.assertTrue(res["balanced"])

    def test_an_error_in_a_variable_rejects_the_row_too(self):
        res = self.run_it([port("id", "IO"), port("v", "V", "IIF(id = 2, ERROR('id 2 is not allowed'), id)"), port("x", "O", "v")])
        self.assertEqual([r["id"] for r in self.out()], ["1"])
        self.assertIn("v:", [r for r in res["rejects_sample"] if r["node"] == "e"][0]["message"])

    def test_parameters_and_the_run_clock_work_in_ports(self):
        spec = self.spec([port("id", "I"), port("tag", "O", "$p_prefix || TO_CHAR(id)"), port("day", "O", "TO_CHAR($RUN_DATE, 'YYYY')")],
                         params=[{"name": "p_prefix", "type": "string", "default": "ID-"}])
        res = run_spec(spec, None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(self.out()[0]["tag"], "ID-1")
        self.assertEqual(len(self.out()[0]["day"]), 4)

    def test_rows_with_missing_values_follow_null_rules(self):
        res = self.run_it([port("id", "IO"), port("last", "I"), port("n", "O", "LENGTH(last)")])
        self.assertEqual(self.out(), [{"id": "1", "n": "3"}, {"id": "2", "n": ""}])      # an empty last name gives an empty length, no error


class OlderMappingsKeepWorking(Base):
    def test_the_older_outputs_style_still_passes_every_field_through(self):
        spec = self.spec([])
        spec["nodes"][1]["config"] = {"outputs": [{"name": "shout", "expr": "UPPER(TRIM(first))"}]}
        res = run_spec(spec, None, str(self.tmp))
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        self.assertEqual(list(self.out()[0].keys()), ["id", "first", "last", "amount", "joined", "shout"])
        self.assertEqual(self.out()[0]["shout"], "ANN")

    def test_a_node_with_neither_style_is_explained(self):
        spec = self.spec([])
        spec["nodes"][1]["config"] = {}
        self.assertIn("config.ports (or the older config.outputs)", " ".join(run_spec(spec, None, str(self.tmp))["validation_errors"]))

    def test_ports_win_when_both_are_present(self):
        spec = self.spec([port("id", "IO")])
        spec["nodes"][1]["config"]["outputs"] = [{"name": "ignored", "expr": "1"}]
        self.assertEqual(build_plan(spec, str(self.tmp)).fields["e"], ["id"])


if __name__ == "__main__":
    unittest.main()


class SystemVariableDocsTests(unittest.TestCase):
    """The Expression editor lists system variables from the engine's own documentation data."""

    def test_documented_names_are_exactly_the_reserved_parameters(self):
        from engine.expression import SYSTEM_VARIABLE_DOCS
        from engine.spec import RESERVED_PARAMS
        self.assertEqual([n for n, _, _ in SYSTEM_VARIABLE_DOCS], list(RESERVED_PARAMS))
        self.assertTrue(all(t and d for _, t, d in SYSTEM_VARIABLE_DOCS))

    def test_documented_variables_are_really_usable_in_expressions(self):
        from engine.expression import SYSTEM_VARIABLE_DOCS, parse, params_in
        for name, _, _ in SYSTEM_VARIABLE_DOCS:
            self.assertEqual(params_in(parse(f"${name}")), {name})
