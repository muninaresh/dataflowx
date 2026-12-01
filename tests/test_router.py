"""The Router transformation (several named outputs) tested through the engine, including the planner's link rules."""
from engine.ops_router import RouterOp
from engine.runner import run_spec

from tests.m12_util import Base, link, node, src, tgt

# id region amount status
ORDERS = ("id,region,amount,status\n1,N,50,OPEN\n2,S,500,OPEN\n3,N,1500,CLOSED\n4,S,,OPEN\n5,E,2000,OPEN\n6,N,10,CLOSED\n")
TYPES = {"id": "integer", "amount": "decimal"}


def grp(name, *conds, match=None):
    return {"name": name, **({"match": match} if match else {}), "conditions": [{"expr": c} for c in conds]}


class RouterBase(Base):
    def route(self, groups, outputs=("default",), params=None, spec_extra=None, **cfg):
        """orders -> router -> one CSV target per listed output. Returns the run result."""
        self.files(**{"o.csv": ORDERS})
        nodes = [src("s", "o.csv", TYPES), node("r", "router", groups=groups, **cfg)] + [tgt(f"t_{p}", f"{p}.csv") for p in outputs]
        edges = [link("s", "r")] + [link("r", f"t_{p}", out=p) for p in outputs]
        spec = {"spec_version": "1.0", "nodes": nodes, "edges": edges, **(spec_extra or {})}
        return run_spec(spec, params, str(self.tmp))

    def ids(self, output):
        return [int(r["id"]) for r in self.read(f"{output}.csv")]

    def errors(self, groups, outputs=("default",), **cfg):
        res = self.route(groups, outputs, **cfg)
        self.assertEqual(res["status"], "failed", res)
        self.assertEqual(res["phase"], "validation", res)
        return " | ".join(res["validation_errors"])


class RoutingBehaviour(RouterBase):
    def test_rows_go_to_their_group_and_the_rest_to_the_default_group(self):
        res = self.ok(self.route([grp("big", "amount >= 1000"), grp("south", "region = 'S'")], ["big", "south", "default"]))
        self.assertEqual(self.ids("big"), [3, 5])
        self.assertEqual(self.ids("south"), [2, 4])
        self.assertEqual(self.ids("default"), [1, 6])
        node_stats = res["nodes"]["r"]
        self.assertEqual(node_stats["details"]["groups"], {"default": 2, "big": 2, "south": 2})
        self.assertEqual((node_stats["rows_in"], node_stats["rows_out"], node_stats["details"]["routed_rows"]), (6, 6, 6))

    def test_a_router_with_no_user_groups_sends_everything_to_default(self):
        self.ok(self.route([]))
        self.assertEqual(self.ids("default"), [1, 2, 3, 4, 5, 6])

    def test_all_matches_sends_a_row_to_every_group_it_satisfies(self):
        res = self.ok(self.route([grp("big", "amount >= 1000"), grp("open", "status = 'OPEN'")], ["big", "open", "default"]))
        self.assertEqual(self.ids("big"), [3, 5])
        self.assertEqual(self.ids("open"), [1, 2, 4, 5])
        self.assertEqual(self.ids("default"), [6])
        st = res["nodes"]["r"]
        self.assertEqual((st["rows_in"], st["rows_out"], st["details"]["routed_rows"]), (6, 7, 6))   # row 5 is in two outputs

    def test_first_match_sends_a_row_to_the_first_group_only(self):
        res = self.ok(self.route([grp("big", "amount >= 1000"), grp("open", "status = 'OPEN'")], ["big", "open", "default"], mode="first_match"))
        self.assertEqual(self.ids("big"), [3, 5])
        self.assertEqual(self.ids("open"), [1, 2, 4])
        self.assertEqual(self.ids("default"), [6])
        self.assertEqual(res["nodes"]["r"]["rows_out"], 6)

    def test_first_match_follows_the_order_of_the_groups(self):
        self.ok(self.route([grp("open", "status = 'OPEN'"), grp("big", "amount >= 1000")], ["big", "open", "default"], mode="first_match"))
        self.assertEqual(self.ids("big"), [3])
        self.assertEqual(self.ids("open"), [1, 2, 4, 5])

    def test_every_condition_must_hold_by_default_and_any_one_when_asked(self):
        self.ok(self.route([grp("both", "region = 'N'", "amount > 100"), grp("either", "region = 'E'", "amount < 20", match="any")], ["both", "either", "default"]))
        self.assertEqual(self.ids("both"), [3])
        self.assertEqual(self.ids("either"), [5, 6])
        self.assertEqual(self.ids("default"), [1, 2, 4])

    def test_an_unknown_condition_is_not_a_match(self):
        self.ok(self.route([grp("low", "amount < 100")], ["low", "default"]))
        self.assertEqual(self.ids("low"), [1, 6])
        self.assertEqual(self.ids("default"), [2, 3, 4, 5])                        # row 4 has an empty amount: unknown, so default

    def test_any_expression_function_can_be_used_in_a_condition(self):
        self.ok(self.route([grp("nulls", "COALESCE(amount, 0) = 0"), grp("shout", "UPPER(LOWER(status)) = 'CLOSED' AND LENGTH(region) = 1 AND IIF(amount > 100, TRUE, FALSE)")],
                           ["nulls", "shout", "default"]))
        self.assertEqual(self.ids("nulls"), [4])
        self.assertEqual(self.ids("shout"), [3])

    def test_parameters_can_be_used_in_a_condition(self):
        self.ok(self.route([grp("mine", "region = $p_region")], ["mine", "default"], params={"p_region": "N"},
                           spec_extra={"parameters": [{"name": "p_region", "type": "string", "default": "S"}]}))
        self.assertEqual(self.ids("mine"), [1, 3, 6])

    def test_a_row_that_cannot_be_evaluated_is_rejected_not_lost(self):
        res = self.route([grp("odd", "amount = region")], ["odd", "default"])
        self.assertEqual(res["status"], "succeeded_with_warnings", res)
        st = res["nodes"]["r"]
        self.assertEqual((st["rows_in"], st["rejected"], st["details"]["routed_rows"]), (6, 5, 1))   # row 4 has no amount: unknown, goes to default
        self.assertEqual(self.ids("default"), [4])
        self.assertTrue(res["balanced"])
        self.assertEqual(res["rejects_sample"][0]["code"], "ROUTER_ERROR")

    def test_error_policy_fail_stops_the_run(self):
        res = self.route([grp("odd", "amount = region")], ["odd", "default"], spec_extra={"settings": {"error_policy": "fail"}})
        self.assertEqual(res["status"], "failed")
        self.assertIn("ROUTER_ERROR", res["error"])

    def test_a_row_routed_twice_is_two_separate_copies(self):
        op = RouterOp("r", {"groups": [grp("a", "x = 1"), grp("b", "x = 1")]}, {"params": {}})
        op.out_fields(["x"])
        res = op.process([{"x": 1}])
        out = res.ports
        self.assertEqual((out["a"], out["b"], out["default"], res.rejected), ([{"x": 1}], [{"x": 1}], [], []))
        self.assertIsNot(out["a"][0], out["b"][0])


class OutputsAndLinks(RouterBase):
    def test_an_unlinked_output_drops_its_rows_and_the_result_says_so(self):
        res = self.ok(self.route([grp("big", "amount >= 1000"), grp("south", "region = 'S'")], ["big", "default"]))
        d = res["nodes"]["r"]["details"]
        self.assertEqual(d["unlinked_outputs"], ["south"])
        self.assertEqual(d["groups"]["south"], 2)                                   # counted, then dropped
        self.assertEqual(self.ids("default"), [1, 6])

    def test_one_output_can_feed_several_nodes(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000")]), tgt("a", "a.csv"), tgt("b", "b.csv"), tgt("d", "d.csv")],
                          [link("s", "r"), link("r", "a", out="big"), link("r", "b", out="big"), link("r", "d", out="default")])
        self.ok(res)
        self.assertEqual(self.ids("a"), [3, 5])
        self.assertEqual(self.ids("b"), [3, 5])
        self.assertEqual(self.ids("d"), [1, 2, 4, 6])

    def test_two_outputs_can_meet_again_in_a_union(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000"), grp("south", "region = 'S'")]), node("u", "union"), tgt("t")],
                          [link("s", "r"), link("r", "u", out="big"), link("r", "u", out="south"), link("u", "t")])
        self.ok(res)
        self.assertEqual(sorted(self.ids("out")), [2, 3, 4, 5])

    def test_routers_can_be_chained(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r1", "router", groups=[grp("open", "status = 'OPEN'")]), node("r2", "router", groups=[grp("big", "amount >= 1000")]),
                           tgt("a", "a.csv"), tgt("b", "b.csv"), tgt("c", "c.csv")],
                          [link("s", "r1"), link("r1", "r2", out="open"), link("r1", "c", out="default"), link("r2", "a", out="big"), link("r2", "b", out="default")])
        self.ok(res)
        self.assertEqual((self.ids("a"), self.ids("b"), self.ids("c")), ([5], [1, 2, 4], [3, 6]))

    def test_a_branch_after_a_router_can_transform_its_rows(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000")]), node("sort", "sorter", keys=[{"field": "id", "order": "desc"}]),
                           tgt("a", "a.csv"), tgt("d", "d.csv")],
                          [link("s", "r"), link("r", "sort", out="big"), link("sort", "a"), link("r", "d", out="default")])
        self.ok(res)
        self.assertEqual(self.ids("a"), [5, 3])
        self.assertEqual(self.ids("d"), [1, 2, 4, 6])

    def test_a_waiting_output_cannot_pile_up_without_limit(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000")]), node("sort", "sorter", keys=[{"field": "id"}]), tgt("a", "a.csv"), tgt("d", "d.csv")],
                          [link("s", "r"), link("r", "sort", out="big"), link("sort", "a"), link("r", "d", out="default")], settings={"max_buffered_rows": 1})
        self.assertEqual(res["status"], "failed")
        self.assertIn("waiting for more than 1 rows", res["error"])

    def test_fields_leave_every_output_unchanged(self):
        from engine.spec import build_plan
        spec = {"spec_version": "1.0", "nodes": [src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000")]), tgt("a", "a.csv"), tgt("d", "d.csv")],
                "edges": [link("s", "r"), link("r", "a", out="big"), link("r", "d", out="default")]}
        self.files(**{"o.csv": ORDERS})
        plan = build_plan(spec, str(self.tmp))
        self.assertEqual(plan.fields["r"], ["id", "region", "amount", "status"])
        self.assertEqual(plan.outputs["r"], {"big": ["a"], "default": ["d"]})
        self.assertEqual(plan.links["a"], {"in": [("r", "big")]})


class RouterValidation(RouterBase):
    def test_a_group_needs_a_condition(self):
        self.assertIn("group 'big': needs at least one condition", self.errors([{"name": "big", "conditions": []}]))
        self.assertIn("group 'big': needs at least one condition", self.errors([{"name": "big"}]))

    def test_group_names_are_checked(self):
        self.assertIn("the name must be letters", self.errors([grp("1x", "id = 1")]))
        self.assertIn("the name must be letters", self.errors([{"conditions": [{"expr": "id = 1"}]}]))
        self.assertIn("'default' is reserved", self.errors([grp("default", "id = 1")]))
        self.assertIn("'Default' is reserved", self.errors([grp("Default", "id = 1")]))
        self.assertIn("'out' is reserved", self.errors([grp("out", "id = 1")]))
        self.assertIn("already used by another group", self.errors([grp("big", "id = 1"), grp("Big", "id = 2")]))

    def test_conditions_are_validated_with_their_position(self):
        self.assertIn("group 'big' condition 1 uses unknown field 'nope'", self.errors([grp("big", "nope = 1")]))
        msg = self.errors([grp("big", "id = 1", "id = = 2")])
        self.assertIn("group 'big' condition 2:", msg)
        self.assertNotIn("condition 1", msg)
        self.assertIn("Unknown function", self.errors([grp("big", "NOSUCH(id) = 1")]))
        self.assertIn("undeclared parameter $p", self.errors([grp("big", "id = $p")]))
        self.assertIn("Expression is empty", self.errors([grp("big", " ")]))

    def test_mode_and_match_are_checked(self):
        self.assertIn("mode must be one of", self.errors([grp("big", "id = 1")], mode="some"))
        self.assertIn("match must be 'all'", self.errors([grp("big", "id = 1", match="most")]))

    def test_every_problem_is_reported_in_one_go(self):
        res = self.route([grp("a", "nope = 1"), grp("b", "also_nope = 1"), {"name": "c"}])
        self.assertEqual(len(res["validation_errors"]), 3)
        self.assertTrue(all(m.startswith("[r] ") for m in res["validation_errors"]))

    def test_a_link_must_name_one_of_the_outputs(self):
        self.files(**{"o.csv": ORDERS})
        base = [src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000")]), tgt("t")]
        res = self.run_it(base, [link("s", "r"), {"from": "r.nope", "to": "t.in"}])
        self.assertIn("[r] has no output 'nope'; its outputs are ['default', 'big']", res["validation_errors"])
        res = self.run_it(base, [link("s", "r"), {"from": "r", "to": "t.in"}])
        self.assertIn("[r] has no output 'out'; its outputs are ['default', 'big']", res["validation_errors"])   # a link without an output name means 'out'; a router has none

    def test_a_router_must_lead_somewhere_and_needs_an_input(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[grp("big", "amount >= 1000")]), tgt("t")], [link("s", "r"), link("s", "t")])
        self.assertIn("[r] has no downstream node; every branch must end in a target", res["validation_errors"])
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[]), tgt("t")], [link("r", "t", out="default"), link("s", "t")])
        self.assertIn("[r] has no input connected", res["validation_errors"])

    def test_the_old_single_output_message_is_unchanged_and_targets_have_no_output(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), tgt("t"), tgt("t2")], [{"from": "s.big", "to": "t.in"}, link("s", "t2")])
        self.assertIn("[s] has only an 'out' output, not 'big'", res["validation_errors"])
        res = self.run_it([src("s", "o.csv", TYPES), tgt("t"), tgt("t2")], [link("s", "t"), link("t", "t2")])
        self.assertIn("[t] is a target: it has no output to link from", res["validation_errors"])

    def test_a_group_with_an_unusable_name_gets_no_output(self):
        self.files(**{"o.csv": ORDERS})
        res = self.run_it([src("s", "o.csv", TYPES), node("r", "router", groups=[grp("1x", "id = 1")]), tgt("t")], [link("s", "r"), {"from": "r.1x", "to": "t.in"}])
        self.assertIn("[r] has no output '1x'; its outputs are ['default']", res["validation_errors"])   # the badly named group created no output
