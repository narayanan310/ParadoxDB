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
    def __init__(self, model, decisions, catalog, acquired=(), available=None, weights=None):
        self.model = model
        self.decisions = decisions
        if weights is None:
            self.weights = [1] * len(decisions)
        else:
            if len(weights) != len(decisions) or any(type(w) is not int or not 1 <= w <= 1_000_000 for w in weights):
                raise Invalid("Decision weights must be integers from 1 to 1000000 matching decision count")
            self.weights = list(weights)
        self.items = {}
        for item in catalog:
            key = item["evidence_id"]
            if key in self.items:
                raise Invalid(f"Duplicate evidence catalog item: {key}")
            self.items[key] = item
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

    def separation_masks(self, limit, pair_limit, timeout_ms=None, per_decision=False):
        deadline = monotonic() + timeout_ms / 1000 if timeout_ms is not None else None
        # Deduplicate worlds with identical (decision vector, observation vector);
        # merging them preserves every separating subset and every unresolvable pair.
        seen_classes = set()
        classes = []
        nonempty = False
        for world in self.model.worlds(limit, timeout_ms):
            nonempty = True
            if deadline is not None and monotonic() >= deadline:
                raise Limit("Evidence optimization timeout")
            decision_vec = tuple(evaluate(expr, world) for expr in self.decisions)
            obs_vec = tuple(evaluate(self.expressions[key], world) for key in self.candidates)
            signature = (decision_vec, obs_vec)
            if signature not in seen_classes:
                seen_classes.add(signature)
                classes.append(signature)
        pair_count = 0
        masks = {key: 0 for key in self.candidates}
        decision_targets = [0] * len(self.decisions) if per_decision else None
        for i, j in combinations(range(len(classes)), 2):
            if deadline is not None and monotonic() >= deadline:
                raise Limit("Evidence optimization timeout")
            dec_i, obs_i = classes[i]
            dec_j, obs_j = classes[j]
            if dec_i == dec_j:
                continue
            if pair_count >= pair_limit:
                raise Limit(f"Decision disagreement pair limit ({pair_limit}) exceeded")
            bit = 1 << pair_count
            if per_decision:
                for d_idx, (a, b) in enumerate(zip(dec_i, dec_j)):
                    if a != b:
                        decision_targets[d_idx] |= bit
            for index, key in enumerate(self.candidates):
                if obs_i[index] != obs_j[index]:
                    masks[key] |= bit
            pair_count += 1
        target = (1 << pair_count) - 1
        if per_decision:
            return masks, target, nonempty, decision_targets
        return masks, target, nonempty

    @staticmethod
    def mask(keys, masks):
        output = 0
        for key in keys:
            output |= masks[key]
        return output

    def _build_bitmask_problem(self, masks, target_mask, max_items, label):
        active = set()
        for key in self.candidates:
            if masks[key] & target_mask:
                active.update(self.closures[key])
        active = sorted(active)
        if len(active) > max_items:
            raise Limit(f"{label} ({max_items}) exceeded")
        index_of = {key: idx for idx, key in enumerate(active)}
        count = len(active)
        costs = [self.items[key]["cost"] for key in active]
        item_masks = [masks[key] & target_mask for key in active]
        closure_bits = [0] * count
        dependent_bits = [0] * count
        for idx, key in enumerate(active):
            bits = 0
            for dep in self.closures[key]:
                dep_idx = index_of[dep]
                bits |= 1 << dep_idx
                dependent_bits[dep_idx] |= 1 << idx
            closure_bits[idx] = bits
        return active, costs, item_masks, closure_bits, dependent_bits

    @staticmethod
    def _subset_cost(bits, costs):
        total = 0
        rem = bits
        while rem:
            lsb = rem & -rem
            total += costs[lsb.bit_length() - 1]
            rem ^= lsb
        return total

    @staticmethod
    def _ordered_keys(bits, active):
        return tuple(active[j] for j in range(len(active)) if (bits >> j) & 1)

    def exact(self, masks, target, budget, max_items, timeout_ms=None):
        if not target:
            return set(), True
        if self.mask(self.candidates, masks) != target:
            return set(), False
        active, costs, item_masks, closure_bits, dependent_bits = self._build_bitmask_problem(
            masks, target, max_items, "Exact evidence item limit"
        )
        count = len(active)
        all_bits = (1 << count) - 1
        deadline = monotonic() + timeout_ms / 1000 if timeout_ms is not None else None
        best_rank = None
        nodes = 0

        def reachable_mask(excluded_bits):
            allowed = all_bits & ~excluded_bits
            covered = 0
            rem = allowed
            while rem:
                lsb = rem & -rem
                covered |= item_masks[lsb.bit_length() - 1]
                rem ^= lsb
            return covered

        def dfs(idx, selected_bits, excluded_bits, current_cost, current_size, covered):
            nonlocal best_rank, nodes
            nodes += 1
            if deadline is not None and (nodes & 1023) == 0 and monotonic() >= deadline:
                raise Limit("Evidence optimization timeout")
            if covered == target:
                candidate = (current_cost, current_size, self._ordered_keys(selected_bits, active))
                if best_rank is None or candidate < best_rank:
                    best_rank = candidate
                return
            if idx == count:
                return
            if reachable_mask(excluded_bits) != target:
                return
            if best_rank is not None and (
                current_cost > best_rank[0] or (current_cost == best_rank[0] and current_size >= best_rank[1])
            ):
                return
            bit = 1 << idx
            if (selected_bits | excluded_bits) & bit:
                dfs(idx + 1, selected_bits, excluded_bits, current_cost, current_size, covered)
                return
            if (closure_bits[idx] & excluded_bits) == 0:
                extra = closure_bits[idx] & ~selected_bits
                new_cost = current_cost + self._subset_cost(extra, costs)
                new_size = current_size + extra.bit_count()
                within_budget = budget is None or new_cost <= budget
                beats_bound = best_rank is None or new_cost < best_rank[0] or (
                    new_cost == best_rank[0] and new_size <= best_rank[1]
                )
                if within_budget and beats_bound:
                    new_covered = covered
                    rem = extra
                    while rem:
                        lsb = rem & -rem
                        new_covered |= item_masks[lsb.bit_length() - 1]
                        rem ^= lsb
                    dfs(idx + 1, selected_bits | extra, excluded_bits, new_cost, new_size, new_covered)
            if (dependent_bits[idx] & selected_bits) == 0:
                dfs(idx + 1, selected_bits, excluded_bits | dependent_bits[idx],
                    current_cost, current_size, covered)

        dfs(0, 0, 0, 0, 0, 0)
        if deadline is not None and monotonic() >= deadline:
            raise Limit("Evidence optimization timeout")
        if best_rank is None:
            return set(), False
        return set(best_rank[2]), True

    def exact_partial(self, masks, target, decision_targets, budget, max_items, timeout_ms=None):
        """Maximize guaranteed certified decision utility, then minimize cost, size, and IDs.

        A decision d is guaranteed to become certifiable across every possible outcome
        under a fixed nonadaptive set S iff S separates every disagreement pair of d.
        """
        total_utility = sum(self.weights)
        already = [i for i, d_mask in enumerate(decision_targets) if d_mask == 0]
        if not target:
            return set(), "VERIFIED", already, sum(self.weights[i] for i in already), total_utility
        all_mask = self.mask(self.candidates, masks)
        resolvable = [i for i, d_mask in enumerate(decision_targets)
                      if d_mask != 0 and (all_mask & d_mask) == d_mask]
        if not resolvable:
            return set(), "UNRESOLVABLE", already, sum(self.weights[i] for i in already), total_utility
        resolvable_pairs = 0
        for d_idx in resolvable:
            resolvable_pairs |= decision_targets[d_idx]
        active, costs, item_masks, closure_bits, dependent_bits = self._build_bitmask_problem(
            masks, resolvable_pairs, max_items, "Exact partial evidence item limit"
        )
        count = len(active)
        all_bits = (1 << count) - 1
        d_masks = [decision_targets[i] for i in resolvable]
        d_weights = [self.weights[i] for i in resolvable]
        deadline = monotonic() + timeout_ms / 1000 if timeout_ms is not None else None
        base_utility = sum(self.weights[i] for i in already)
        # Empty selection always satisfies budget (validated >= 0) and achieves base_utility.
        best_rank = (-base_utility, 0, 0, ())
        best_certified = list(already)
        nodes = 0

        def allowed_union(excluded_bits):
            allowed = all_bits & ~excluded_bits
            covered = 0
            rem = allowed
            while rem:
                lsb = rem & -rem
                covered |= item_masks[lsb.bit_length() - 1]
                rem ^= lsb
            return covered

        def score(covered):
            gain = 0
            for d_mask, w in zip(d_masks, d_weights):
                if (covered & d_mask) == d_mask:
                    gain += w
            return gain

        def dfs(idx, selected_bits, excluded_bits, current_cost, current_size, covered):
            nonlocal best_rank, best_certified, nodes
            nodes += 1
            if deadline is not None and (nodes & 1023) == 0 and monotonic() >= deadline:
                raise Limit("Evidence optimization timeout")
            utility = base_utility + score(covered)
            candidate = (-utility, current_cost, current_size, self._ordered_keys(selected_bits, active))
            if candidate < best_rank:
                best_rank = candidate
                best_certified = already + [
                    resolvable[k] for k, d_mask in enumerate(d_masks) if (covered & d_mask) == d_mask
                ]
            if idx == count:
                return
            max_utility = base_utility + score(allowed_union(excluded_bits))
            if -max_utility > best_rank[0]:
                return
            if -max_utility == best_rank[0] and (
                current_cost > best_rank[1] or (current_cost == best_rank[1] and current_size >= best_rank[2])
            ):
                return
            bit = 1 << idx
            if (selected_bits | excluded_bits) & bit:
                dfs(idx + 1, selected_bits, excluded_bits, current_cost, current_size, covered)
                return
            if (closure_bits[idx] & excluded_bits) == 0:
                extra = closure_bits[idx] & ~selected_bits
                new_cost = current_cost + self._subset_cost(extra, costs)
                new_size = current_size + extra.bit_count()
                if budget is None or new_cost <= budget:
                    new_covered = covered
                    rem = extra
                    while rem:
                        lsb = rem & -rem
                        new_covered |= item_masks[lsb.bit_length() - 1]
                        rem ^= lsb
                    dfs(idx + 1, selected_bits | extra, excluded_bits, new_cost, new_size, new_covered)
            if (dependent_bits[idx] & selected_bits) == 0:
                dfs(idx + 1, selected_bits, excluded_bits | dependent_bits[idx],
                    current_cost, current_size, covered)

        dfs(0, 0, 0, 0, 0, 0)
        if deadline is not None and monotonic() >= deadline:
            raise Limit("Evidence optimization timeout")
        achieved_utility = -best_rank[0]
        selected = set(best_rank[3])
        if achieved_utility == total_utility:
            status = "VERIFIED"
        elif selected:
            status = "PARTIAL"
        else:
            status = "UNRESOLVABLE"
        return selected, status, sorted(best_certified), achieved_utility, total_utility

    def greedy(self, masks, target, budget, blind=False, *, deadline=None):
        original_target = target
        selected = set()
        while target:
            if deadline is not None and monotonic() >= deadline:
                raise Limit("Evidence optimization timeout")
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
        if not blind and selected:
            # Reverse-delete redundant non-prerequisite items to fixpoint without losing achieved coverage.
            achieved = self.mask(selected, masks) & original_target
            changed = True
            while changed:
                if deadline is not None and monotonic() >= deadline:
                    raise Limit("Evidence optimization timeout")
                changed = False
                for key in sorted(selected, key=lambda item: (self.items[item]["cost"], item), reverse=True):
                    if any(key in self.closures[other] for other in selected if other != key):
                        continue
                    without = selected - {key}
                    if (self.mask(without, masks) & original_target) == achieved:
                        selected = without
                        changed = True
                        break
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
        if budget is not None and (type(budget) is not int or budget < 0):
            raise Invalid("Budget must be a nonnegative integer")
        start = perf_counter_ns()
        deadline = monotonic() + solver.timeout / 1000

        def time_left():
            remaining = int((deadline - monotonic()) * 1000)
            if remaining <= 0:
                raise Limit("Evidence optimization timeout")
            return remaining

        calls = solver.calls
        selected, verified, optimal, reason, iterations = set(), False, False, None, 0
        full_resolvable = None
        termination_reason = "limit"
        extra = {}
        try:
            if algorithm == "symbolic":
                selected, verified, status, iterations = self.symbolic(solver, budget)
                if status == "VERIFIED":
                    optimal, full_resolvable, termination_reason = True, True, "optimal"
                elif status == "UNRESOLVABLE":
                    optimal, full_resolvable, termination_reason = True, False, "infeasible"
                elif status == "INCONSISTENT":
                    optimal, full_resolvable, termination_reason = False, False, "inconsistent"
            elif algorithm == "exact_partial":
                masks, target, nonempty, decision_targets = self.separation_masks(
                    limit, pair_limit, solver.timeout, per_decision=True
                )
                if not nonempty:
                    status, optimal, full_resolvable, termination_reason = "INCONSISTENT", False, False, "inconsistent"
                else:
                    selected, status, certified, utility, total_utility = self.exact_partial(
                        masks, target, decision_targets, budget, max_items, time_left()
                    )
                    verified = status == "VERIFIED"
                    optimal = True
                    full_resolvable = verified
                    termination_reason = "optimal" if verified else "optimal_partial" if selected else "infeasible"
                    extra = {
                        "guaranteed_certified": certified,
                        "guaranteed_coverage": len(certified) / len(self.decisions) if self.decisions else 1.0,
                        "decision_utility": utility,
                        "total_utility": total_utility,
                    }
            elif algorithm in ("exact", "greedy", "blind"):
                masks, target, nonempty = self.separation_masks(limit, pair_limit, solver.timeout)
                if not nonempty:
                    status, optimal, full_resolvable, termination_reason = "INCONSISTENT", False, False, "inconsistent"
                elif algorithm == "exact":
                    selected, verified = self.exact(masks, target, budget, max_items, time_left())
                    status = "VERIFIED" if verified else "UNRESOLVABLE"
                    optimal = True
                    full_resolvable = verified
                    termination_reason = "optimal" if verified else "infeasible"
                else:
                    selected, verified = self.greedy(masks, target, budget, algorithm == "blind", deadline=deadline)
                    time_left()
                    status = "VERIFIED" if verified else "PARTIAL" if selected else "UNRESOLVABLE"
                    full_resolvable = True if verified else None
                    termination_reason = ("heuristic_complete" if verified else
                                          "heuristic_partial" if selected else "heuristic_unresolvable")
            else:
                raise Invalid(f"Unknown optimizer: {algorithm}")
        except Limit as error:
            status, reason = "UNKNOWN", str(error)
            optimal, full_resolvable, termination_reason = False, None, "limit"
        if status in ("UNRESOLVABLE", "PARTIAL") and not optimal:
            reason = "Heuristic stopped before covering all disagreement pairs"
        elif status in ("UNRESOLVABLE", "PARTIAL"):
            reason = (f"Available causally complete evidence cannot cover all decision disagreements within budget {budget}"
                      if budget is not None else
                      "Available causally complete evidence cannot cover all decision disagreements")
        return {
            "algorithm": algorithm, "status": status, "verified": verified,
            "sufficient": verified, "optimal": optimal,
            "optimal_plan_found": optimal and (verified or algorithm == "exact_partial"),
            "infeasibility_proven": bool(optimal and full_resolvable is False),
            "full_vector_resolvable": full_resolvable,
            "has_partial_solution": status == "PARTIAL" and bool(selected),
            "termination_reason": termination_reason,
            "reason": reason,
            "selected": [key for key in self.order if key in selected],
            "cost": self.cost(selected), "iterations": iterations, "solver_calls": solver.calls - calls,
            "elapsed_ms": (perf_counter_ns() - start) / 1e6,
            **extra,
        }
