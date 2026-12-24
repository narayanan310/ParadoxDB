"""Causal evidence selection over public observation functions."""

from collections import defaultdict
from fractions import Fraction
from heapq import heapify, heappop, heappush
from itertools import combinations
from time import monotonic, perf_counter_ns

from .logic import Invalid, Limit, evaluate


def topology(items):
    """Return prerequisites before dependents, including isolated nodes."""
    dependents = defaultdict(list)
    remaining = {key: len(set(deps)) for key, deps in items.items()}
    for key, deps in items.items():
        for prerequisite in set(deps):
            if prerequisite not in items:
                raise Invalid(f"Undeclared prerequisite: {prerequisite}")
            dependents[prerequisite].append(key)
    ready = [key for key, count in remaining.items() if count == 0]
    heapify(ready)
    result = []
    while ready:
        key = heappop(ready)
        result.append(key)
        for child in dependents[key]:
            remaining[child] -= 1
            if remaining[child] == 0:
                heappush(ready, child)
    if len(result) != len(items):
        raise Invalid("Dependency graph has a cycle")
    return result


class Selection:
    def __init__(self, model, decisions, catalog, acquired=(), available=None):
        self.model = model
        self.decisions = decisions
        self.items = {item["evidence_id"]: item for item in catalog}
        self.known = set(acquired)
        available = set(self.items) if available is None else set(available)
        self.order = topology({key: item["dependencies"] for key, item in self.items.items()})
        self.expressions = {key: model.expression(item["observation"], int) for key, item in self.items.items()}
        self.closures = {}
        for key in self.order:
            if key in self.known:
                self.closures[key] = frozenset()
                continue
            dependencies = self.items[key]["dependencies"]
            if key in available and all(dep in self.closures for dep in dependencies):
                self.closures[key] = frozenset({key}).union(*(self.closures[dep] for dep in dependencies))
        self.candidates = sorted(self.closures.keys() - self.known)

    def cost(self, keys):
        return sum(self.items[key]["cost"] for key in keys)

    def separation_masks(self, limit, pair_limit):
        worlds = list(self.model.worlds(limit))
        decisions = [tuple(evaluate(expr, world) for expr in self.decisions) for world in worlds]
        observations = {key: [evaluate(self.expressions[key], world) for world in worlds]
                        for key in self.candidates}
        pair_count = 0
        masks = {key: 0 for key in self.candidates}
        for i, j in combinations(range(len(worlds)), 2):
            if decisions[i] == decisions[j]:
                continue
            if pair_count >= pair_limit:
                raise Limit(f"Decision disagreement pair limit ({pair_limit}) exceeded")
            bit = 1 << pair_count
            for key, values in observations.items():
                if values[i] != values[j]:
                    masks[key] |= bit
            pair_count += 1
        return masks, (1 << pair_count) - 1, bool(worlds)

    @staticmethod
    def mask(keys, masks):
        output = 0
        for key in keys:
            output |= masks[key]
        return output

    def exact(self, masks, target, budget, max_items):
        if not target:
            return set(), True
        if len(self.candidates) > max_items:
            raise Limit(f"Exact evidence item limit ({max_items}) exceeded")
        best, rank = set(), None
        for size in range(1, len(self.candidates) + 1):
            for subset in combinations(self.candidates, size):
                ordered = tuple(sorted(subset))
                cost = self.cost(ordered)
                candidate_rank = (cost, size, ordered)
                if (budget is not None and cost > budget) or (rank is not None and candidate_rank >= rank):
                    continue
                selected = set(subset)
                if any(not self.closures[key] <= selected for key in selected):
                    continue
                if self.mask(selected, masks) == target:
                    best, rank = selected, candidate_rank
        return best, rank is not None

    def greedy(self, masks, target, budget, blind=False):
        selected = set()
        while target:
            choices = []
            for key in self.candidates:
                extra = self.closures[key] - selected
                if not extra:
                    continue
                cost = self.cost(extra)
                if budget is not None and self.cost(selected) + cost > budget:
                    continue
                covered = self.mask({key} if blind else extra, masks) & target
                if not covered:
                    continue
                gain = covered.bit_count()
                score_cost = self.items[key]["cost"] if blind else cost
                choices.append((score_cost != 0, -Fraction(gain, score_cost or 1), -gain, cost, key, extra))
            if not choices:
                break
            *_, extra = min(choices)
            selected.update(extra)
            target &= ~self.mask(extra, masks)
        return selected, not target

    def symbolic(self, solver, budget, iterations=150):
        z3 = solver.z3
        if not z3:
            raise Limit("Symbolic optimization requires Z3")
        context = z3.Context()
        deadline = monotonic() + solver.timeout / 1000
        initial = z3.Solver(ctx=context)
        solver.constrain(initial, self.model, solver.terms(self.model, "base", context))
        if not solver.checked(initial, deadline):
            return set(), False, "INCONSISTENT", 0
        master = z3.Optimize(ctx=context)
        choices = {key: z3.Bool(f"s{i}", ctx=context) for i, key in enumerate(self.candidates)}
        for key, var in choices.items():
            for dependency in sorted(self.closures[key] - {key}):
                master.add(z3.Implies(var, choices[dependency]))
        objectives = []
        if choices:
            total = z3.Sum(*(z3.If(var, self.items[key]["cost"], 0) for key, var in choices.items()))
            if budget is not None:
                master.add(total <= budget)
            objectives.append(master.minimize(total))
            objectives.append(master.minimize(z3.Sum(*(z3.If(var, 1, 0) for var in choices.values()))))
            objectives.append(master.maximize(z3.Sum(*(z3.If(var, 1 << i, 0)
                                         for i, var in enumerate(reversed(list(choices.values())))))))
        for iteration in range(iterations):
            remaining = int((deadline - monotonic()) * 1000)
            if remaining <= 0:
                raise Limit("Symbolic optimization timeout")
            master.set(timeout=remaining)
            solver.calls += 1
            result = master.check()
            if result == z3.unsat:
                return set(), False, "UNRESOLVABLE", iteration
            if result != z3.sat:
                raise Limit(master.reason_unknown())
            if any(str(goal.lower()) != str(goal.upper()) for goal in objectives):
                raise Limit("Master optimization did not prove its optimum")
            assignment = master.model()
            selected = {key for key, var in choices.items() if z3.is_true(assignment.eval(var))}
            pair = solver.conflicting_pair(self.model, self.decisions,
                                           [self.expressions[key] for key in sorted(selected)], deadline)
            if pair is None:
                return selected, True, "VERIFIED", iteration
            left, right = pair
            distinguishing = [choices[key] for key in choices
                              if evaluate(self.expressions[key], left) != evaluate(self.expressions[key], right)]
            if not distinguishing:
                return set(), False, "UNRESOLVABLE", iteration + 1
            master.add(z3.Or(*distinguishing))
        raise Limit("Counterexample iteration limit exceeded")

    def plan(self, algorithm, solver, budget=None, max_items=18, limit=1024, pair_limit=100000):
        start = perf_counter_ns()
        calls = solver.calls
        selected, verified, reason, iterations = set(), False, None, 0
        try:
            if algorithm == "symbolic":
                selected, verified, status, iterations = self.symbolic(solver, budget)
            elif algorithm in ("exact", "greedy", "blind"):
                masks, target, nonempty = self.separation_masks(limit, pair_limit)
                if not nonempty:
                    status = "INCONSISTENT"
                elif algorithm == "exact":
                    selected, verified = self.exact(masks, target, budget, max_items)
                    status = "VERIFIED" if verified else "UNRESOLVABLE"
                else:
                    selected, verified = self.greedy(masks, target, budget, algorithm == "blind")
                    status = "VERIFIED" if verified else "PARTIAL" if selected else "UNRESOLVABLE"
            else:
                raise Invalid(f"Unknown optimizer: {algorithm}")
        except Limit as error:
            status, reason = "UNKNOWN", str(error)
        if status in ("UNRESOLVABLE", "PARTIAL"):
            reason = "Available causally complete evidence cannot cover the remaining pairs within the budget"
        return {
            "algorithm": algorithm, "status": status, "verified": verified,
            "optimal": verified and algorithm in ("exact", "symbolic"), "reason": reason,
            "selected": [key for key in self.order if key in selected],
            "cost": self.cost(selected), "iterations": iterations, "solver_calls": solver.calls - calls,
            "elapsed_ms": (perf_counter_ns() - start) / 1e6,
        }
