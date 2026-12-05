"""M28 column-level lineage: the engine is exercised on real mapping specs (the same JSON the designer saves). No database, no run."""
import unittest

from engine.lineage import LineageError, clear_cache, cache_info, targets_of, trace_column
from engine.lineage.sql_deps import column_lineage, output_columns
from engine.lineage import expr_deps


def tr(spec, node, col, **kw):
    return trace_column(spec, node, col, **kw)


def node_of(lin, nid):
    return next(n for n in lin["nodes"] if n["id"] == nid)


def port_of(lin, nid, name, direction="out"):
    return next(p for p in node_of(lin, nid)["ports"] if p["name"] == name and p["dir"] == direction)


def edges(lin, frm=None, to=None, role=None):
    return [e for e in lin["edges"] if (frm is None or e["from_node"] == frm) and (to is None or e["to_node"] == to) and (role is None or e["role"] == role)]


def src(nid, cols=None, **cfg):
    return {"id": nid, "type": "source", "config": {"connection": "db_x", "object": cfg.pop("object", "public.t_" + nid.lower()), **cfg}}


def tgt(nid="TGT", fields=None):
    return {"id": nid, "type": "target", "config": {"connection": "db_y", "object": "public.out", "fields": fields or []}}


def spec(nodes, edges_, **kw):
    return {"spec_version": "1.0", "nodes": nodes, "edges": [{"from": a, "to": b} for a, b in edges_], **kw}


def exp(nid, ports):
    return {"id": nid, "type": "expression", "config": {"ports": ports}}


def inp(name, **kw):
    return {"name": name, "input": True, "output": True, **kw}


class DirectAndExpression(unittest.TestCase):
    def test_direct_source_to_target(self):
        s = spec([src("S"), tgt(fields=[{"target": "ID", "source": "ID"}])], [("S", "TGT")])
        lin = tr(s, "TGT", "ID")
        self.assertEqual(lin["status"], "resolved")
        self.assertEqual({n["id"] for n in lin["nodes"]}, {"S", "TGT"})
        self.assertEqual(port_of(lin, "S", "ID")["origin"], "source")
        self.assertEqual(lin["source_columns"][0]["table"], "public.t_s")
        self.assertEqual(lin["source_columns"][0]["column"], "ID")
        self.assertEqual(len(edges(lin, "S", "TGT")), 1)

    def test_renamed_target_column(self):
        s = spec([src("S"), tgt(fields=[{"target": "CUST_ID", "source": "ID"}])], [("S", "TGT")])
        lin = tr(s, "TGT", "CUST_ID")
        self.assertEqual(port_of(lin, "TGT", "CUST_ID")["kind"], "renamed")
        self.assertEqual(edges(lin, "S", "TGT")[0]["to_port"], "i:in:ID")

    def test_expression_with_several_inputs(self):
        e = exp("EXP", [inp("QUANTITY"), inp("UNIT_PRICE"), inp("DISCOUNT_RATE"), {"name": "TOTAL_AMOUNT", "output": True, "expr": "QUANTITY * UNIT_PRICE * (1 - DISCOUNT_RATE)", "type": "decimal"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "TOTAL", "source": "TOTAL_AMOUNT"}])], [("S", "EXP"), ("EXP", "TGT")])
        lin = tr(s, "TGT", "TOTAL")
        p = port_of(lin, "EXP", "TOTAL_AMOUNT")
        self.assertEqual(p["expression"], "QUANTITY * UNIT_PRICE * (1 - DISCOUNT_RATE)")
        self.assertEqual(p["kind"], "calculated")
        self.assertEqual(p["datatype"], "decimal")
        self.assertEqual(sorted(x["name"] for x in node_of(lin, "EXP")["ports"] if x["dir"] == "in"), ["DISCOUNT_RATE", "QUANTITY", "UNIT_PRICE"])
        self.assertEqual({(e_["to_port"]) for e_ in edges(lin, "S", "EXP")}, {"i:in:QUANTITY", "i:in:UNIT_PRICE", "i:in:DISCOUNT_RATE"})
        self.assertEqual(sorted(c["column"] for c in lin["source_columns"]), ["DISCOUNT_RATE", "QUANTITY", "UNIT_PRICE"])
        # the target's datatype follows the calculated port downstream
        self.assertEqual(port_of(lin, "TGT", "TOTAL")["datatype"], "decimal")

    def test_chained_expressions_and_variables(self):
        e1 = exp("E1", [inp("A"), inp("B"), {"name": "SUM_AB", "output": True, "expr": "A + B"}])
        e2 = exp("E2", [inp("SUM_AB"), {"name": "TMP", "variable": True, "expr": "SUM_AB * 2"}, {"name": "OUT", "output": True, "expr": "TMP + 1"}])
        s = spec([src("S"), e1, e2, tgt(fields=[{"target": "OUT", "source": "OUT"}])], [("S", "E1"), ("E1", "E2"), ("E2", "TGT")])
        lin = tr(s, "TGT", "OUT")
        self.assertEqual(lin["status"], "resolved")
        self.assertEqual([c["column"] for c in lin["source_columns"]], ["A", "B"])
        chain = port_of(lin, "E2", "OUT")["props"]["chain"]
        self.assertEqual(chain, [{"port": "TMP", "expression": "SUM_AB * 2", "kind": "variable"}])
        self.assertEqual(node_of(lin, "E1")["layer"] + 1, node_of(lin, "E2")["layer"])

    def test_unrelated_columns_are_not_in_the_graph(self):
        e = exp("EXP", [inp("A"), inp("B"), inp("C"), {"name": "X", "output": True, "expr": "A + 1"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "X", "source": "X"}])], [("S", "EXP"), ("EXP", "TGT")])
        lin = tr(s, "TGT", "X")
        names = {p["name"] for n in lin["nodes"] for p in n["ports"]}
        self.assertNotIn("B", names)
        self.assertNotIn("C", names)

    def test_constant_parameter_and_system_variable(self):
        e = exp("EXP", [{"name": "K", "output": True, "expr": "'ACTIVE'"}, {"name": "P", "output": True, "expr": "$RATE * 2"}, {"name": "D", "output": True, "expr": "$RUN_DATE"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "K", "source": "K"}, {"target": "P", "source": "P"}, {"target": "D", "source": "D"}])],
                 [("S", "EXP"), ("EXP", "TGT")], parameters=[{"name": "RATE", "type": "decimal", "default": "0.2"}])
        k = tr(s, "TGT", "K")
        self.assertEqual(k["status"], "resolved")
        self.assertEqual(port_of(k, "EXP", "K")["origin"], "constant")
        self.assertEqual(port_of(k, "EXP", "K")["kind"], "constant")
        self.assertNotIn("S", {n["id"] for n in k["nodes"]})
        p = tr(s, "TGT", "P")
        self.assertEqual(node_of(p, "param:RATE")["kind"], "parameter")
        self.assertEqual(node_of(p, "param:RATE")["props"]["default"], "0.2")
        self.assertEqual(p["status"], "resolved")
        d = tr(s, "TGT", "D")
        self.assertEqual(node_of(d, "sys:RUN_DATE")["kind"], "system")

    def test_undeclared_parameter_is_unresolved(self):
        e = exp("EXP", [{"name": "P", "output": True, "expr": "$NOPE + 1"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "P", "source": "P"}])], [("S", "EXP"), ("EXP", "TGT")])
        lin = tr(s, "TGT", "P")
        self.assertNotEqual(lin["status"], "resolved")
        self.assertTrue(any("NOPE" in p["message"] for p in lin["problems"]))

    def test_conditional_expression_kind(self):
        e = exp("EXP", [inp("A"), {"name": "X", "output": True, "expr": "IIF(A > 1, 'hi', 'lo')"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "X", "source": "X"}])], [("S", "EXP"), ("EXP", "TGT")])
        self.assertEqual(port_of(tr(s, "TGT", "X"), "EXP", "X")["kind"], "conditional")

    def test_legacy_expression_outputs(self):
        e = {"id": "EXP", "type": "expression", "config": {"outputs": [{"name": "TOTAL", "expr": "A + B"}]}}
        s = spec([src("S"), e, tgt(fields=[{"target": "TOTAL", "source": "TOTAL"}, {"target": "A", "source": "A"}])], [("S", "EXP"), ("EXP", "TGT")])
        self.assertEqual([c["column"] for c in tr(s, "TGT", "TOTAL")["source_columns"]], ["A", "B"])
        self.assertEqual(port_of(tr(s, "TGT", "A"), "EXP", "A")["kind"], "direct")


class SqlOverride(unittest.TestCase):
    SQL = ("SELECT O.ORDER_ID, O.QUANTITY * O.UNIT_PRICE AS ORDER_VALUE, C.CUSTOMER_NAME "
           "FROM ORDERS O JOIN CUSTOMERS C ON O.CUSTOMER_ID = C.CUSTOMER_ID WHERE O.STATUS = 'OPEN'")

    def mapping(self):
        return spec([src("S", query=self.SQL, object=None), tgt(fields=[{"target": "VAL", "source": "ORDER_VALUE"}, {"target": "NAME", "source": "CUSTOMER_NAME"}])], [("S", "TGT")])

    def test_alias_and_physical_columns(self):
        s = self.mapping()
        s["nodes"][0]["config"].pop("object")
        lin = tr(s, "TGT", "VAL")
        sql = node_of(lin, "S#sql")
        self.assertEqual(sql["kind"], "sql")
        self.assertEqual(sql["props"]["sql"], self.SQL)
        self.assertEqual(sql["props"]["select_expression"], "O.QUANTITY * O.UNIT_PRICE AS ORDER_VALUE")
        self.assertEqual(port_of(lin, "S#sql", "ORDER_VALUE")["expression"], "O.QUANTITY * O.UNIT_PRICE")
        self.assertEqual([(c["table"], c["column"]) for c in lin["source_columns"] if not c["context"]], [("ORDERS", "QUANTITY"), ("ORDERS", "UNIT_PRICE")])
        self.assertEqual(lin["status"], "resolved")
        clauses = {c["clause"] for c in sql["props"]["clauses"]}
        self.assertEqual(clauses, {"join", "where"})
        self.assertEqual(sorted(t["name"] for t in sql["props"]["tables"]), ["CUSTOMERS", "ORDERS"])
        # the join and where columns are shown, but only as context
        ctx = {(c["table"], c["column"]) for c in lin["source_columns"] if c["context"]}
        self.assertIn(("CUSTOMERS", "CUSTOMER_ID"), ctx)
        self.assertIn(("ORDERS", "STATUS"), ctx)
        self.assertTrue(all(e["context"] for e in edges(lin, role="join")))

    def test_join_side_column(self):
        s = self.mapping()
        s["nodes"][0]["config"].pop("object")
        lin = tr(s, "TGT", "NAME")
        self.assertEqual([(c["table"], c["column"]) for c in lin["source_columns"] if not c["context"]], [("CUSTOMERS", "CUSTOMER_NAME")])
        self.assertEqual(port_of(lin, "S#sql", "CUSTOMER_NAME")["kind"], "direct")

    def test_parse_helpers(self):
        self.assertEqual(output_columns(self.SQL), ["ORDER_ID", "ORDER_VALUE", "CUSTOMER_NAME"])

    def test_cte_nested_subquery_and_aggregation(self):
        sql = """WITH t AS (SELECT cust, SUM(amt * (1 - d)) tot FROM s.sales GROUP BY cust HAVING SUM(amt) > 0)
                 SELECT x.cust, x.tot + 1 AS tt FROM (SELECT * FROM t) x"""
        r = column_lineage(sql, "tt")
        self.assertEqual([(c["table"], c["column"]) for c in r["columns"]], [("s.sales", "amt"), ("s.sales", "d")])
        self.assertEqual(r["kind"], "calculated")
        self.assertEqual({c["clause"] for c in r["context"]}, {"group_by", "having"})
        self.assertEqual([c["expression"] for c in r["chain"]], ["x.tot + 1", "SUM(amt * (1 - d))"])

    def test_union_matches_by_position(self):
        r = column_lineage("SELECT a AS v, 1 AS w FROM t1 UNION ALL SELECT b, c FROM t2", "v")
        self.assertEqual({(c["table"], c["column"]) for c in r["columns"]}, {("t1", "a"), ("t2", "b")})
        r = column_lineage("SELECT a AS v, 1 AS w FROM t1 UNION ALL SELECT b, c FROM t2", "w")
        self.assertEqual({(c["table"], c["column"]) for c in r["columns"]}, {("t2", "c")})

    def test_scalar_subquery_case_cast_and_window(self):
        r = column_lineage("SELECT (SELECT MAX(p.v) FROM prices p WHERE p.k = o.k) AS mx, CASE WHEN o.a > 1 THEN o.b ELSE 0 END AS c, CAST(o.d AS decimal(10,2)) AS e, "
                           "SUM(o.q) OVER (PARTITION BY o.g ORDER BY o.t) AS w FROM orders o", "mx")
        self.assertEqual({(c["table"], c["column"]) for c in r["columns"]}, {("prices", "v")})
        for col, kind, deps in (("c", "conditional", {"a", "b"}), ("e", "derived", {"d"}), ("w", "window", {"q", "g", "t"})):
            r = column_lineage("SELECT CASE WHEN o.a > 1 THEN o.b ELSE 0 END AS c, CAST(o.d AS decimal(10,2)) AS e, SUM(o.q) OVER (PARTITION BY o.g ORDER BY o.t) AS w FROM orders o", col)
            self.assertEqual(r["kind"], kind, col)
            self.assertEqual({c["column"] for c in r["columns"]}, deps, col)

    def test_select_star_is_honest(self):
        r = column_lineage("SELECT * FROM a JOIN b ON a.id = b.id", "X")
        self.assertTrue(r["unresolved"])
        self.assertTrue(all(c["assumed"] for c in r["columns"]))
        r = column_lineage("SELECT * FROM a", "X")
        self.assertEqual([(c["table"], c["column"]) for c in r["columns"]], [("a", "X")])

    def test_unparsable_and_unknown_column(self):
        self.assertFalse(column_lineage("SELECT FROM (", "X")["ok"])
        r = column_lineage("SELECT a FROM t", "ZZZ")
        self.assertTrue(r["unresolved"])
        self.assertEqual(r["columns"], [])

    def test_unparsable_override_is_unresolved_in_the_graph(self):
        s = spec([src("S", query="SELECT FROM (", object=None), tgt(fields=[{"target": "X", "source": "X"}])], [("S", "TGT")])
        s["nodes"][0]["config"].pop("object")
        lin = tr(s, "TGT", "X")
        self.assertEqual(lin["status"], "unresolved")
        self.assertTrue(any("could not be parsed" in p["message"] or "parsed" in p["message"] for p in lin["problems"]))

    def test_constant_in_sql(self):
        s = spec([src("S", query="SELECT 'N' AS FLAG, id FROM t", object=None), tgt(fields=[{"target": "F", "source": "FLAG"}])], [("S", "TGT")])
        s["nodes"][0]["config"].pop("object")
        lin = tr(s, "TGT", "F")
        self.assertEqual(lin["status"], "resolved")
        self.assertEqual(port_of(lin, "S#sql", "FLAG")["origin"], "constant")


class Transformations(unittest.TestCase):
    def test_aggregator_group_by(self):
        a = {"id": "AGG", "type": "aggregator", "config": {"group_by": ["CUST"], "aggregates": [{"name": "TOTAL", "function": "sum", "field": "AMT"}, {"name": "N", "function": "count_all"}]}}
        s = spec([src("S"), a, tgt(fields=[{"target": "T", "source": "TOTAL"}, {"target": "N", "source": "N"}, {"target": "CUST", "source": "CUST"}])], [("S", "AGG"), ("AGG", "TGT")])
        lin = tr(s, "TGT", "T")
        p = port_of(lin, "AGG", "TOTAL")
        self.assertEqual((p["kind"], p["expression"]), ("aggregated", "SUM(AMT)"))
        self.assertEqual(p["props"]["group_by"], ["CUST"])
        self.assertEqual(edges(lin, "S", "AGG", "group")[0]["context"], True)
        self.assertEqual([c["column"] for c in lin["source_columns"] if not c["context"]], ["AMT"])
        self.assertEqual([c["column"] for c in lin["source_columns"] if c["context"]], ["CUST"])
        n = tr(s, "TGT", "N")
        self.assertEqual(n["status"], "resolved")
        self.assertEqual(port_of(n, "AGG", "N")["expression"], "COUNT(*)")
        self.assertEqual(port_of(tr(s, "TGT", "CUST"), "AGG", "CUST")["kind"], "direct")

    def test_joiner_master_detail(self):
        j = {"id": "J", "type": "joiner", "config": {"join_type": "left", "conditions": [{"left": "DEPT_ID", "right": "ID"}],
                                                    "output_columns": [{"side": "left", "name": "EMP"}, {"side": "right", "name": "NAME", "output": "DEPT_NAME"}]}}
        s = spec([src("E"), src("D"), j, tgt(fields=[{"target": "DN", "source": "DEPT_NAME"}, {"target": "EMP", "source": "EMP"}])], [("E", "J.left"), ("D", "J.right"), ("J", "TGT")])
        s["edges"] = [{"from": "E", "to": "J.left"}, {"from": "D", "to": "J.right"}, {"from": "J", "to": "TGT"}]
        lin = tr(s, "TGT", "DN")
        self.assertEqual(port_of(lin, "J", "DEPT_NAME")["kind"], "joined")
        self.assertEqual(port_of(lin, "J", "DEPT_NAME")["props"]["join_type"], "left")
        self.assertEqual(port_of(lin, "J", "DEPT_NAME")["props"]["conditions"], ["left.DEPT_ID = right.ID"])
        value = {c["column"] for c in lin["source_columns"] if not c["context"]}
        ctx = {(c["node"], c["column"]) for c in lin["source_columns"] if c["context"]}
        self.assertEqual(value, {"NAME"})
        self.assertEqual(ctx, {("E", "DEPT_ID"), ("D", "ID")})       # BOTH pipelines contribute their join keys
        self.assertEqual({e["to_port"] for e in edges(lin, to="J", role="join")}, {"i:left:DEPT_ID", "i:right:ID"})

    def test_joiner_default_naming_with_known_fields(self):
        j = {"id": "J", "type": "joiner", "config": {"conditions": [{"left": "ID", "right": "ID"}], "right_prefix": "r_"}}
        s = spec([src("L"), src("R"), j, tgt(fields=[{"target": "X", "source": "r_ID"}, {"target": "Y", "source": "NAME"}])], [])
        s["edges"] = [{"from": "L", "to": "J.left"}, {"from": "R", "to": "J.right"}, {"from": "J", "to": "TGT"}]
        kf = {"L": ["ID", "A"], "R": ["ID", "NAME"]}
        lin = tr(s, "TGT", "X", known_fields=kf)
        self.assertEqual(edges(lin, "R", "J", "value")[0]["from_node"], "R")
        self.assertEqual(lin["status"], "resolved")
        lin = tr(s, "TGT", "Y", known_fields=kf)
        self.assertEqual([c["node"] for c in lin["source_columns"] if not c["context"]], ["R"])

    def test_joiner_unknown_columns_is_an_assumption_not_a_fact(self):
        j = {"id": "J", "type": "joiner", "config": {"conditions": [{"left": "ID", "right": "ID"}]}}
        s = spec([src("L"), src("R"), j, tgt(fields=[{"target": "Y", "source": "NAME"}])], [])
        s["edges"] = [{"from": "L", "to": "J.left"}, {"from": "R", "to": "J.right"}, {"from": "J", "to": "TGT"}]
        lin = tr(s, "TGT", "Y")
        self.assertEqual(lin["status"], "partial")
        self.assertTrue(lin["assumptions"])

    def test_joiner_default_naming_sample_traces_with_assumption(self):
        import json
        sp = json.load(open("samples/orders_report.json"))
        lin = tr(sp, "tgt_totals", "CUSTOMER")
        self.assertIn(lin["status"], ("resolved", "partial"))
        self.assertTrue(lin["source_columns"])

    def test_lookup_derived_column(self):
        lk = {"id": "LKP", "type": "lookup", "config": {"source": {"connection": "db_x", "object": "public.rates"}, "conditions": [{"input": "TIER", "operator": "=", "lookup": "T"}],
                                                      "return_fields": [{"field": "RATE", "output": "TAX_RATE", "default": 0}]}}
        s = spec([src("S"), lk, tgt(fields=[{"target": "R", "source": "TAX_RATE"}, {"target": "A", "source": "AMT"}])], [("S", "LKP"), ("LKP", "TGT")])
        lin = tr(s, "TGT", "R")
        p = port_of(lin, "LKP", "TAX_RATE")
        self.assertEqual((p["kind"], p["props"]["lookup_column"]), ("lookup", "RATE"))
        self.assertEqual(p["props"]["conditions"], ["TIER = lookup.T"])
        self.assertEqual(node_of(lin, "LKP#lkp")["kind"], "lookup_source")
        self.assertEqual([(c["table"], c["column"]) for c in lin["source_columns"] if not c["context"]], [("public.rates", "RATE")])
        self.assertEqual({(c["node"], c["column"]) for c in lin["source_columns"] if c["context"]}, {("S", "TIER"), ("LKP#lkp", "T")})
        self.assertEqual(port_of(tr(s, "TGT", "A"), "LKP", "AMT")["kind"], "direct")

    def test_lookup_with_override_sql(self):
        lk = {"id": "LKP", "type": "lookup", "config": {"source": {"connection": "db_x", "object": "public.x"}, "override": "SELECT code AS C, rate * 100 AS PCT FROM rates r",
                                                      "conditions": [{"input": "TIER", "operator": "=", "lookup": "C"}], "return_fields": [{"field": "PCT"}]}}
        s = spec([src("S"), lk, tgt(fields=[{"target": "P", "source": "PCT"}])], [("S", "LKP"), ("LKP", "TGT")])
        lin = tr(s, "TGT", "P")
        self.assertEqual(node_of(lin, "LKP#lkp#sql")["kind"], "sql")
        self.assertEqual([(c["table"], c["column"]) for c in lin["source_columns"] if not c["context"]], [("rates", "rate")])

    def test_filter_is_row_eligibility_only(self):
        f = {"id": "F", "type": "filter", "config": {"condition": "STATUS = 'A' AND AMT > $MIN"}}
        s = spec([src("S"), f, tgt(fields=[{"target": "AMT", "source": "AMT"}])], [("S", "F"), ("F", "TGT")], parameters=[{"name": "MIN", "type": "integer", "default": "1"}])
        lin = tr(s, "TGT", "AMT")
        self.assertEqual(port_of(lin, "F", "AMT")["props"]["effect"], "row eligibility")
        self.assertEqual({e["to_port"] for e in edges(lin, to="F", role="condition")}, {"i:in:STATUS", "i:in:AMT", "i:$:MIN"})
        self.assertEqual([c["column"] for c in lin["source_columns"] if not c["context"]], ["AMT"])
        self.assertIn("STATUS", [c["column"] for c in lin["source_columns"] if c["context"]])

    def test_router_branches(self):
        r = {"id": "R", "type": "router", "config": {"mode": "first_match", "groups": [{"name": "BIG", "conditions": [{"expr": "AMT > 100"}]}, {"name": "MID", "conditions": [{"expr": "AMT > 10"}]}]}}
        s = spec([src("S"), r, tgt("T1", [{"target": "AMT", "source": "AMT"}]), tgt("T2", [{"target": "AMT", "source": "AMT"}])], [])
        s["edges"] = [{"from": "S", "to": "R"}, {"from": "R.MID", "to": "T1"}, {"from": "R.default", "to": "T2"}]
        a = tr(s, "T1", "AMT")
        self.assertEqual(port_of(a, "R", "AMT")["props"]["group"], "MID")
        self.assertEqual(port_of(a, "R", "AMT")["props"]["group_condition"], "AMT > 10")
        self.assertEqual(edges(a, "R", "T1")[0]["from_port"], "o:MID:AMT")
        # first_match: MID is reached only by rows that failed BIG, so BIG's condition matters too
        self.assertIn("AMT", {e["to_port"].split(":")[-1] for e in edges(a, to="R", role="route")})
        b = tr(s, "T2", "AMT")
        self.assertEqual(port_of(b, "R", "AMT")["props"]["group"], "default")
        self.assertEqual(port_of(b, "R", "AMT")["props"]["group_condition"], "rows that match no other group")

    def test_union_with_multiple_sources_keeps_every_branch(self):
        u = {"id": "U", "type": "union", "config": {}}
        s = spec([src("A"), src("B"), u, tgt(fields=[{"target": "ID", "source": "ID"}])], [("A", "U"), ("B", "U"), ("U", "TGT")])
        lin = tr(s, "TGT", "ID")
        self.assertEqual({e["from_node"] for e in edges(lin, to="U")}, {"A", "B"})
        self.assertEqual({c["node"] for c in lin["source_columns"]}, {"A", "B"})
        self.assertEqual(port_of(lin, "U", "ID")["props"]["inputs"], 2)

    def test_shared_node_through_two_branches_appears_once(self):
        base = exp("BASE", [inp("A"), {"name": "B", "output": True, "expr": "A + 1"}])
        l = exp("L", [inp("B"), {"name": "LV", "output": True, "expr": "B * 2"}])
        r = exp("R", [inp("B"), {"name": "RV", "output": True, "expr": "B * 3"}])
        j = {"id": "J", "type": "joiner", "config": {"conditions": [{"left": "LV", "right": "RV"}], "output_columns": [{"side": "left", "name": "LV"}, {"side": "right", "name": "RV", "output": "RV2"}]}}
        ex2 = exp("FIN", [inp("LV"), inp("RV2"), {"name": "TOT", "output": True, "expr": "LV + RV2"}])
        s = spec([src("S"), base, l, r, j, ex2, tgt(fields=[{"target": "TOT", "source": "TOT"}])], [])
        s["edges"] = [{"from": "S", "to": "BASE"}, {"from": "BASE", "to": "L"}, {"from": "BASE", "to": "R"}, {"from": "L", "to": "J.left"}, {"from": "R", "to": "J.right"},
                      {"from": "J", "to": "FIN"}, {"from": "FIN", "to": "TGT"}]
        lin = tr(s, "TGT", "TOT")
        self.assertEqual(sum(1 for n in lin["nodes"] if n["id"] == "BASE"), 1)
        self.assertEqual(len(edges(lin, "BASE", "L")) + len(edges(lin, "BASE", "R")), 2)          # both branches kept
        self.assertEqual(len(edges(lin, "S", "BASE")), 1)
        self.assertEqual(lin["status"], "resolved")

    def test_multiple_source_instances_and_targets(self):
        j = {"id": "J", "type": "joiner", "config": {"conditions": [{"left": "K", "right": "K"}], "output_columns": [{"side": "left", "name": "A"}, {"side": "right", "name": "B"}]}}
        e = exp("EXP", [inp("A"), inp("B"), {"name": "AB", "output": True, "expr": "A + B"}])
        s = spec([src("S1"), src("S2"), j, e, tgt("T1", [{"target": "AB", "source": "AB"}]), tgt("T2", [{"target": "A", "source": "A"}])], [])
        s["edges"] = [{"from": "S1", "to": "J.left"}, {"from": "S2", "to": "J.right"}, {"from": "J", "to": "EXP"}, {"from": "EXP", "to": "T1"}, {"from": "EXP", "to": "T2"}]
        a = tr(s, "T1", "AB")
        self.assertEqual({c["node"] for c in a["source_columns"] if not c["context"]}, {"S1", "S2"})
        b = tr(s, "T2", "A")
        self.assertNotIn("T1", {n["id"] for n in b["nodes"]})
        self.assertEqual({c["node"] for c in b["source_columns"] if not c["context"]}, {"S1"})
        self.assertEqual([t["node"] for t in targets_of(s)], ["T1", "T2"])

    def test_window_pivot_unpivot_flatten_keys(self):
        w = {"id": "W", "type": "window", "config": {"partition_by": ["G"], "order_by": [{"field": "T"}], "functions": [{"name": "RN", "function": "row_number"}, {"name": "LG", "function": "lag", "field": "V", "offset": 1}]}}
        s = spec([src("S"), w, tgt(fields=[{"target": "LG", "source": "LG"}, {"target": "RN", "source": "RN"}])], [("S", "W"), ("W", "TGT")])
        lin = tr(s, "TGT", "LG")
        self.assertEqual(port_of(lin, "W", "LG")["expression"], "LAG(V, 1) OVER (PARTITION BY G ORDER BY T ASC)")
        self.assertEqual({e["role"] for e in edges(lin, to="W")}, {"value", "partition", "order"})
        self.assertEqual(tr(s, "TGT", "RN")["status"], "resolved")
        p = {"id": "P", "type": "pivot", "config": {"group_by": ["R"], "pivot_key": "Q", "value": "AMT", "function": "sum", "pivot_values": [{"value": "Q1", "column": "Q1_SALES"}]}}
        s = spec([src("S"), p, tgt(fields=[{"target": "Q1", "source": "Q1_SALES"}])], [("S", "P"), ("P", "TGT")])
        lin = tr(s, "TGT", "Q1")
        self.assertEqual({e["role"] for e in edges(lin, to="P")}, {"value", "pivot_key", "group"})
        u = {"id": "U", "type": "unpivot", "config": {"columns": ["A", "B"], "id_columns": ["ID"], "name_column": "K", "value_column": "V"}}
        s = spec([src("S"), u, tgt(fields=[{"target": "V", "source": "V"}, {"target": "K", "source": "K"}])], [("S", "U"), ("U", "TGT")])
        self.assertEqual([c["column"] for c in tr(s, "TGT", "V")["source_columns"]], ["A", "B"])
        k = tr(s, "TGT", "K")
        self.assertEqual(port_of(k, "U", "K")["origin"], "generated")
        hk = {"id": "H", "type": "hash_key", "config": {"output": "HK", "scope": "columns", "columns": ["A", "B"]}}
        sk = {"id": "SK", "type": "surrogate_key", "config": {"output": "ID"}}
        s = spec([src("S"), hk, sk, tgt(fields=[{"target": "HK", "source": "HK"}, {"target": "ID", "source": "ID"}])], [("S", "H"), ("H", "SK"), ("SK", "TGT")])
        self.assertEqual([c["column"] for c in tr(s, "TGT", "HK")["source_columns"]], ["A", "B"])
        self.assertEqual(port_of(tr(s, "TGT", "ID"), "SK", "ID")["origin"], "generated")

    def test_flatten_and_validation(self):
        f = {"id": "FL", "type": "flatten", "config": {"source": "DOC", "columns": [{"path": "a.b", "name": "AB", "type": "string"}], "explode": []}}
        s = spec([src("S"), f, tgt(fields=[{"target": "AB", "source": "AB"}])], [("S", "FL"), ("FL", "TGT")])
        lin = tr(s, "TGT", "AB")
        self.assertEqual([c["column"] for c in lin["source_columns"]], ["DOC"])
        dv = {"id": "DV", "type": "data_validation", "config": {"rules": [{"name": "r1", "type": "null_check", "column": "EMAIL"}], "metadata": {"status": "VSTATUS"}, "invalid_rows": "flag"}}
        s = spec([src("S"), dv, tgt(fields=[{"target": "VS", "source": "VSTATUS"}, {"target": "ID", "source": "ID"}])], [("S", "DV"), ("DV", "TGT")])
        lin = tr(s, "TGT", "VS")
        self.assertEqual(port_of(lin, "DV", "VSTATUS")["kind"], "validation")
        self.assertEqual([c["column"] for c in lin["source_columns"] if c["context"]], ["EMAIL"])
        self.assertEqual(lin["status"], "resolved")

    def test_unknown_transformation_is_not_invented(self):
        c = {"id": "CUS", "type": "custom_thing", "config": {}}
        s = spec([src("S"), c, tgt(fields=[{"target": "A", "source": "A"}])], [("S", "CUS"), ("CUS", "TGT")])
        lin = tr(s, "TGT", "A")
        self.assertEqual(lin["status"], "partial")
        self.assertTrue(any("custom_thing" in a for a in lin["assumptions"]))

    def test_legacy_endpoints_and_file_sources(self):
        s = spec([{"id": "S", "type": "csv_source", "config": {"path": "source_files/customers.csv", "schema": {"ID": "integer"}}},
                  {"id": "TGT", "type": "csv_target", "config": {"path": "target_files/out.csv", "fields": [{"target": "ID", "source": "ID"}]}}], [("S", "TGT")])
        lin = tr(s, "TGT", "ID")
        self.assertEqual(lin["source_columns"][0]["path"], "source_files/customers.csv")
        self.assertEqual(port_of(lin, "S", "ID")["datatype"], "integer")
        self.assertEqual(port_of(lin, "TGT", "ID")["datatype"], "integer")


class Problems(unittest.TestCase):
    def test_unconnected_input_missing_node_and_unmapped_column(self):
        e = exp("EXP", [inp("A")])
        s = spec([e, tgt(fields=[{"target": "A", "source": "A"}, {"target": "B", "source": ""}])], [("EXP", "TGT")])
        lin = tr(s, "TGT", "A")
        self.assertEqual(lin["status"], "unresolved")
        self.assertTrue(any("not connected" in p["message"] for p in lin["problems"]))
        self.assertEqual(tr(s, "TGT", "B")["status"], "unresolved")
        self.assertEqual(tr(s, "TGT", "NOPE")["status"], "unresolved")
        s["edges"].append({"from": "GHOST", "to": "EXP"})
        self.assertTrue(tr(s, "TGT", "A")["warnings"])

    def test_cycle_is_reported_not_followed(self):
        a = exp("A", [inp("X"), {"name": "Y", "output": True, "expr": "X + 1"}])
        b = exp("B", [inp("Y"), {"name": "X", "output": True, "expr": "Y + 1"}])
        s = spec([a, b, tgt(fields=[{"target": "Y", "source": "Y"}])], [("A", "B"), ("B", "A"), ("A", "TGT")])
        lin = tr(s, "TGT", "Y")
        self.assertEqual(lin["status"], "unresolved")
        self.assertTrue(any("cycle" in p["message"] for p in lin["problems"]))
        self.assertTrue(lin["warnings"])

    def test_wrong_target_and_missing_target(self):
        s = spec([src("S"), tgt(fields=[{"target": "A", "source": "A"}])], [("S", "TGT")])
        with self.assertRaises(LineageError):
            tr(s, "S", "A")
        with self.assertRaises(LineageError):
            tr(s, "NOPE", "A")
        with self.assertRaises(LineageError):
            tr(s, "TGT", "")

    def test_unparsable_expression_still_lists_names_and_is_flagged(self):
        e = exp("EXP", [inp("A"), inp("B"), {"name": "X", "output": True, "expr": "A + + (B"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "X", "source": "X"}])], [("S", "EXP"), ("EXP", "TGT")])
        lin = tr(s, "TGT", "X")
        self.assertEqual([c["column"] for c in lin["source_columns"]], ["A", "B"])
        self.assertTrue(port_of(lin, "EXP", "X")["notes"])

    def test_deep_chain(self):
        nodes, edges_ = [src("S")], []
        prev = "S"
        for i in range(600):
            nid = f"E{i}"
            nodes.append(exp(nid, [inp("A"), {"name": "B", "output": True, "expr": "A + 1"}]) if False else exp(nid, [inp("A")]))
            edges_.append((prev, nid))
            prev = nid
        nodes.append(tgt(fields=[{"target": "A", "source": "A"}]))
        edges_.append((prev, "TGT"))
        lin = tr(spec(nodes, edges_), "TGT", "A")
        self.assertEqual(lin["status"], "resolved")
        self.assertEqual(lin["stats"]["layers"], 602)


class OutputShapeAndCache(unittest.TestCase):
    def test_complex_end_to_end_graph_and_steps_agree(self):
        sql = "SELECT o.order_id, o.cust_id, o.qty * o.price AS ORDER_VALUE FROM orders o"
        agg = {"id": "AGG", "type": "aggregator", "config": {"group_by": ["CUST_ID"], "aggregates": [{"name": "CUST_TOTAL", "function": "sum", "field": "ORDER_VALUE"}]}}
        lk = {"id": "LKP", "type": "lookup", "config": {"source": {"connection": "db_x", "object": "public.tax"}, "conditions": [{"input": "CUST_ID", "operator": "=", "lookup": "CID"}],
                                                      "return_fields": [{"field": "TAX", "output": "TAX_AMOUNT"}]}}
        fin = exp("EXP_FINAL", [inp("CUST_TOTAL"), inp("TAX_AMOUNT"), {"name": "TOTAL_AMOUNT", "output": True, "expr": "CUST_TOTAL + TAX_AMOUNT"}])
        f = {"id": "F", "type": "filter", "config": {"condition": "CUST_TOTAL > 0"}}
        s = spec([src("S", query=sql, object=None), agg, f, lk, fin, tgt(fields=[{"target": "TOTAL_AMOUNT", "source": "TOTAL_AMOUNT"}])],
                 [("S", "AGG"), ("AGG", "F"), ("F", "LKP"), ("LKP", "EXP_FINAL"), ("EXP_FINAL", "TGT")])
        s["nodes"][0]["config"].pop("object")
        lin = tr(s, "TGT", "TOTAL_AMOUNT")
        self.assertEqual(lin["status"], "resolved")
        ids = {n["id"] for n in lin["nodes"]}
        self.assertEqual({"S", "S#sql", "tbl:db_x:orders", "AGG", "F", "LKP", "LKP#lkp", "EXP_FINAL", "TGT"}, ids)
        # every edge ends on ports that exist; every step names a real node and port; layers increase along every edge
        ports = {(n["id"], p["id"]) for n in lin["nodes"] for p in n["ports"]}
        layer = {n["id"]: n["layer"] for n in lin["nodes"]}
        for e in lin["edges"]:
            self.assertIn((e["from_node"], e["from_port"]), ports)
            self.assertIn((e["to_node"], e["to_port"]), ports)
            self.assertLess(layer[e["from_node"]], layer[e["to_node"]])
        for st in lin["steps"]:
            self.assertIn((st["node"], st["port"]), ports)
        self.assertEqual([st["step"] for st in lin["steps"]], list(range(1, len(lin["steps"]) + 1)))
        self.assertEqual(lin["steps"][-1]["node"], "TGT")
        self.assertEqual({c["column"] for c in lin["source_columns"] if not c["context"]}, {"qty", "price", "TAX"})
        text = " ".join(x["text"] for x in lin["explanation"])
        for needle in ("EXP_FINAL", "AGG", "SUM(ORDER_VALUE)", "CUST_ID", "orders.qty", "orders.price", "LKP", "public.tax.TAX"):
            self.assertIn(needle, text)

    def test_cache_hits_and_invalidates_when_the_mapping_changes(self):
        clear_cache()
        e = exp("EXP", [inp("A"), {"name": "X", "output": True, "expr": "A + 1"}])
        s = spec([src("S"), e, tgt(fields=[{"target": "X", "source": "X"}])], [("S", "EXP"), ("EXP", "TGT")])
        a = trace_column(s, "TGT", "X")
        b = trace_column(s, "TGT", "X")
        self.assertFalse(a["cache"]["hit"])
        self.assertTrue(b["cache"]["hit"])
        s["nodes"][1]["config"]["ports"][1]["expr"] = "A + 2"
        c = trace_column(s, "TGT", "X")
        self.assertFalse(c["cache"]["hit"])
        self.assertNotEqual(a["cache"]["key"], c["cache"]["key"])
        self.assertEqual(port_of(c, "EXP", "X")["expression"], "A + 2")
        self.assertEqual(cache_info()["hits"], 1)

    def test_target_listing(self):
        s = spec([src("S"), tgt(fields=[{"target": "A", "source": "A"}, {"target": "B", "source": "B2"}])], [("S", "TGT")])
        t = targets_of(s)[0]
        self.assertEqual([(c["name"], c["source"]) for c in t["columns"]], [("A", "A"), ("B", "B2")])
        s2 = spec([src("S"), tgt()], [("S", "TGT")])
        self.assertFalse(targets_of(s2)[0]["columns_known"])
        self.assertEqual([c["name"] for c in targets_of(s2, known_fields={"S": ["X", "Y"]})[0]["columns"]], ["X", "Y"])

    def test_expression_dependency_parser(self):
        i = expr_deps.analyze("IIF(A > $P, 'x', COALESCE(B, 1))")
        self.assertEqual((i["fields"], i["params"], i["kind"]), (["A", "B"], ["P"], "conditional"))
        self.assertEqual(expr_deps.analyze("'k'")["kind"], "constant")
        self.assertEqual(expr_deps.analyze("A")["kind"], "direct")
        self.assertFalse(expr_deps.analyze("A +")["ok"])
        toks = expr_deps.tokens("UPPER(A) || 'x'")
        self.assertEqual([t["t"] for t in toks if t["t"] != "ws"], ["func", "op", "field", "op", "op", "str"])


if __name__ == "__main__":
    unittest.main()
