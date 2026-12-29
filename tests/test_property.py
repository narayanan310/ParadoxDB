import unittest
from itertools import product

try:
    from hypothesis import given, settings, strategies as st
except ImportError:
    st = None

from backend.contracts import compile_model
from backend.logic import Model, Solver, evaluate, get_z3
from backend.optimization import Selection
from test_core import contract, oracle_check


@unittest.skipUnless(st, "Install Hypothesis to run generated cases")
class HypothesisAgreement(unittest.TestCase):
    if st:
        @settings(max_examples=150, deadline=None, derandomize=True)
        @given(st.lists(st.integers(1, 5), max_size=6), st.integers(0, 15))
        def test_certification_matches_direct_inventory_oracle(self, units, threshold):
            self.assertTrue(oracle_check(units, threshold, "z3" if get_z3() else "finite"))

        @settings(max_examples=80, deadline=None, derandomize=True)
        @given(
            st.lists(st.tuples(st.sampled_from(["a", "b"]), st.sampled_from(["remove", "add"]), st.integers(1, 3)), max_size=5),
            st.integers(0, 12),
            st.integers(0, 12),
        )
        def test_multi_entity_mixed_ops_match_oracle(self, ops, th_a, th_b):
            events = []
            for idx, (ent, kind, amt) in enumerate(ops):
                if kind == "remove":
                    events.append({"event_id": f"e{idx}", "entity_id": ent, "schema_version": 1,
                                   "operation": "remove", "payload": {"units": amt}})
                else:
                    events.append({"event_id": f"e{idx}", "entity_id": ent, "schema_version": 2,
                                   "operation": "add", "payload": {"sellable": amt, "damaged": 0}})
            model = compile_model(contract(), events, ["a", "b"])
            dec = ["and", [">=", "a.sellable", th_a], [">=", "b.sellable", th_b]]
            rem_idx = [i for i, (_, kind, _) in enumerate(ops) if kind == "remove"]
            values = set()
            for cats in product((0, 1), repeat=len(rem_idx)):
                cat_map = dict(zip(rem_idx, cats))
                state = {"a": [8, 2], "b": [8, 2]}
                for idx, (ent, kind, amt) in enumerate(ops):
                    if kind == "remove":
                        state[ent][cat_map[idx]] -= amt
                    else:
                        state[ent][0] += amt
                if all(s >= 0 and d >= 0 for s, d in state.values()):
                    values.add(state["a"][0] >= th_a and state["b"][0] >= th_b)
            expected = {
                frozenset(): "INCONSISTENT", frozenset({False}): "CERTIFIED_FALSE",
                frozenset({True}): "CERTIFIED_TRUE", frozenset({True, False}): "AMBIGUOUS",
            }[frozenset(values)]
            engine = "z3" if get_z3() else "finite"
            self.assertEqual(Solver(engine).certify(model, model.expression(dec))["status"], expected)

        @settings(max_examples=40, deadline=None, derandomize=True)
        @given(
            st.lists(st.integers(0, 4), min_size=2, max_size=5),
            st.lists(st.sampled_from(["x", "y", "z"]), min_size=2, max_size=5),
            st.integers(1, 3),
        )
        def test_dependency_dag_exact_partial_matches_brute_force(self, costs, obs_vars, weight_y):
            n = min(len(costs), len(obs_vars))
            items = []
            for i in range(n):
                deps = [f"i{i-1}"] if i > 0 and costs[i] % 2 == 0 else []
                items.append({"evidence_id": f"i{i}", "cost": costs[i], "dependencies": deps, "observation": obs_vars[i]})
            model = Model({"x": [0, 1], "y": [0, 1], "z": [0, 1]}, [], {}, {"x": "x", "y": "y", "z": "z"})
            decisions = [["==", "x", 1], ["==", "y", 1]]
            weights = [1, weight_y]
            sel = Selection(model, decisions, items, weights=weights)
            plan = sel.plan("exact_partial", Solver("finite"))
            worlds = [{"x": x, "y": y, "z": z} for x, y, z in product((0, 1), repeat=3)]
            best = None
            for bits in product((False, True), repeat=n):
                chosen = [item for pick, item in zip(bits, items) if pick]
                keys = tuple(sorted(item["evidence_id"] for item in chosen))
                if any(set(item["dependencies"]) - set(keys) for item in chosen):
                    continue
                util = 0
                for d_idx, expr in enumerate(decisions):
                    groups = {}
                    for w in worlds:
                        sig = tuple(evaluate(item["observation"], w) for item in chosen)
                        groups.setdefault(sig, set()).add(evaluate(expr, w))
                    if all(len(v) == 1 for v in groups.values()):
                        util += weights[d_idx]
                rank = (-util, sum(item["cost"] for item in chosen), len(keys), keys)
                best = min(best, rank) if best is not None else rank
            self.assertEqual((-best[0], best[1], list(best[3])),
                             (plan["decision_utility"], plan["cost"], sorted(plan["selected"])))
            self.assertTrue(plan["optimal"])

        @settings(max_examples=50, deadline=None, derandomize=True)
        @given(st.lists(st.integers(1, 4), max_size=5))
        def test_expression_bounds_matches_brute_force(self, units):
            events = [{"event_id": f"e{i}", "entity_id": "w", "schema_version": 1,
                       "operation": "remove", "payload": {"units": u}} for i, u in enumerate(units)]
            model = compile_model(contract(), events, ["w"])
            vals = []
            for cats in product((0, 1), repeat=len(units)):
                sellable = 8 - sum(u for u, c in zip(units, cats) if c == 0)
                damaged = 2 - sum(u for u, c in zip(units, cats) if c == 1)
                if sellable >= 0 and damaged >= 0:
                    vals.append(sellable)
            engine = "z3" if get_z3() else "finite"
            res = Solver(engine).expression_bounds(model, model.expression("sellable", int))
            if not vals:
                self.assertEqual(res["status"], "INCONSISTENT")
            else:
                self.assertEqual((res["status"], res["min_val"], res["max_val"]), ("BOUNDED", min(vals), max(vals)))
    else:
        def test_certification_matches_direct_inventory_oracle(self):
            pass
