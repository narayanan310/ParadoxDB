"""Causal evidence selection over public observation functions."""

from collections import Counter, defaultdict
from fractions import Fraction
from heapq import heapify, heappop, heappush
from itertools import combinations
from time import monotonic, perf_counter_ns

from .logic import Invalid, Limit, evaluate

DEFAULT_WORLD_LIMIT = 4096
DEFAULT_PAIR_LIMIT = 100000
DEFAULT_MAX_ITEMS = 18


def _edge_count(outcomes):
    return (sum(outcomes.values()) ** 2 - sum(count ** 2 for count in outcomes.values())) // 2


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
            if len(weights) != len(decisions) or any(type(w) is not int or w <= 0 for w in weights):
                raise Invalid("Decision weights must be positive integers matching decision count")
            self.weights = list(weights)
        self.items = {}
        for item in catalog:
            key = item["evidence_id"]
            if key in self.items:
                raise Invalid(f"Duplicate evidence catalog item: {key}")
            if type(item["cost"]) is not int or item["cost"] < 0:
                raise Invalid(f"Evidence cost must be a nonnegative integer: {key}")
            self.items[key] = item
        self.known = set(acquired)
        available = (
            {key for key, item in self.items.items() if item.get("available", True)}
            if available is None else set(available)
        )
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
        achieved_utility = -best_rank[0]
        selected = set(best_rank[3])
        if achieved_utility == total_utility:
            status = "VERIFIED"
        elif selected:
            status = "PARTIAL"
        else:
            status = "UNRESOLVABLE"
        return selected, status, sorted(best_certified), achieved_utility, total_utility

    def greedy(self, masks, target, budget, blind=False):
        original_target = target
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
        if not blind and selected:
            # Reverse-delete redundant non-prerequisite items to fixpoint without losing achieved coverage.
            achieved = self.mask(selected, masks) & original_target
            changed = True
            while changed:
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

    @staticmethod
    def _remaining_ms(deadline):
        remaining = int((deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise Limit("Symbolic optimization timeout")
        return remaining

    def _make_pair_verifier(self, solver, context):
        z3 = solver.z3
        verifier = z3.Solver(ctx=context)
        left, right = [solver.terms(self.model, prefix, context) for prefix in ("a", "b")]
        for terms in (left, right):
            solver.constrain(verifier, self.model, terms)
        dec_diff = [evaluate(expr, left, z3, context) != evaluate(expr, right, z3, context)
                    for expr in self.decisions]
        obs_same = {
            key: evaluate(self.expressions[key], left, z3, context) == evaluate(self.expressions[key], right, z3, context)
            for key in self.candidates
        }
        return verifier, left, right, dec_diff, obs_same

    def _lex_tie_break(self, solver, z3, context, base_constraints, cuts, choices,
                       cost_star, card_star, incumbent_model, deadline, extra_constraints=(),
                       return_model=False):
        """Select the lexicographically smallest sorted-ID subset at fixed primary objectives.

        Uses Z3 PbLe/PbEq constraints (zero 1 << i bignums) and skips candidates with cost > cost_star.
        """
        if card_star == 0 or not choices:
            return (set(), incumbent_model) if return_model else set()
        tie_solver = z3.Solver(ctx=context)
        cost_terms = [(choices[key], self.items[key]["cost"]) for key in self.candidates]
        card_terms = [(choices[key], 1) for key in self.candidates]
        tie_solver.add(
            *base_constraints, *cuts, *extra_constraints,
            z3.PbEq(cost_terms, cost_star),
            z3.PbEq(card_terms, card_star),
        )
        current = incumbent_model
        selected_count = 0
        for key in self.candidates:
            var = choices[key]
            if z3.is_true(current.eval(var, model_completion=True)):
                tie_solver.add(var)
                selected_count += 1
                if selected_count == card_star:
                    # Remaining variables must be False since cardinality == card_star.
                    break
                continue
            if self.items[key]["cost"] > cost_star:
                tie_solver.add(z3.Not(var))
                continue
            tie_solver.push()
            tie_solver.add(var)
            tie_solver.set(timeout=self._remaining_ms(deadline))
            solver.calls += 1
            res = tie_solver.check()
            if res == z3.sat:
                current = tie_solver.model()
                tie_solver.pop()
                tie_solver.add(var)
                selected_count += 1
                if selected_count == card_star:
                    break
            elif res == z3.unsat:
                tie_solver.pop()
                tie_solver.add(z3.Not(var))
            else:
                tie_solver.pop()
                raise Limit(tie_solver.reason_unknown())
        # Collect strictly up to card_star locked True vars.
        chosen = set()
        for key in self.candidates:
            if z3.is_true(current.eval(choices[key], model_completion=True)):
                chosen.add(key)
        return (chosen, current) if return_model else chosen

    @staticmethod
    def _opt_exact_values(z3, opt, goals):
        values = []
        for goal in goals:
            lo, hi = opt.lower(goal), opt.upper(goal)
            if not (z3.is_int_value(lo) and z3.is_int_value(hi) and lo.as_long() == hi.as_long()):
                raise Limit("Master optimization did not prove an exact integer optimum")
            values.append(lo.as_long())
        return values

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
        choices = {key: z3.Bool(f"s{i}", ctx=context) for i, key in enumerate(self.candidates)}
        cuts = []
        base_constraints = []
        for key, var in choices.items():
            for dependency in sorted(self.closures[key] - {key}):
                base_constraints.append(z3.Implies(var, choices[dependency]))
        if budget is not None and choices:
            base_constraints.append(z3.PbLe([(choices[key], self.items[key]["cost"]) for key in self.candidates], budget))
        elif budget is not None and budget < 0:
            return set(), False, "UNRESOLVABLE", 0
        master = z3.Optimize(ctx=context)
        master.set("opt.priority", "lex")
        master.add(*base_constraints)
        goals = []
        if choices:
            total_expr = z3.Sum(*(z3.If(var, self.items[key]["cost"], 0) for key, var in choices.items()))
            card_expr = z3.Sum(*(z3.If(var, 1, 0) for var in choices.values()))
            goals = [master.minimize(total_expr), master.minimize(card_expr)]
        verifier, left, right, dec_diff, obs_same = self._make_pair_verifier(solver, context)
        for iteration in range(iterations):
            if not choices:
                cost_star, card_star, selected, assignment = 0, 0, set(), None
            else:
                master.set(timeout=self._remaining_ms(deadline))
                solver.calls += 1
                result = master.check()
                if result == z3.unsat:
                    return set(), False, "UNRESOLVABLE", iteration
                if result != z3.sat:
                    raise Limit(master.reason_unknown())
                cost_star, card_star = self._opt_exact_values(z3, master, goals)
                assignment = master.model()
                selected = ({key for key in self.candidates if z3.is_true(assignment.eval(choices[key], model_completion=True))}
                            if card_star > 0 else set())
            verifier.push()
            try:
                verifier.add(z3.Or(*dec_diff))
                for key in sorted(selected):
                    verifier.add(obs_same[key])
                sat = solver.checked(verifier, deadline)
                if sat:
                    pair_model = verifier.model()
                    left_w = solver.assignment(pair_model, left)
                    right_w = solver.assignment(pair_model, right)
            finally:
                verifier.pop()
            if not sat:
                # Defer canonical lexicographic tie-break until a minimum-(cost, card) cover is verified.
                if card_star > 0:
                    canonical = self._lex_tie_break(
                        solver, z3, context, base_constraints, cuts, choices,
                        cost_star, card_star, assignment, deadline,
                    )
                    if canonical == selected:
                        return selected, True, "VERIFIED", iteration
                    verifier.push()
                    try:
                        verifier.add(z3.Or(*dec_diff))
                        for key in sorted(canonical):
                            verifier.add(obs_same[key])
                        sat_canon = solver.checked(verifier, deadline)
                        if not sat_canon:
                            return canonical, True, "VERIFIED", iteration
                        pair_model = verifier.model()
                        left_w = solver.assignment(pair_model, left)
                        right_w = solver.assignment(pair_model, right)
                    finally:
                        verifier.pop()
                else:
                    return set(), True, "VERIFIED", iteration
            distinguishing = [choices[key] for key in self.candidates
                              if evaluate(self.expressions[key], left_w) != evaluate(self.expressions[key], right_w)]
            if not distinguishing:
                return set(), False, "UNRESOLVABLE", iteration + 1
            cut = z3.Or(*distinguishing)
            cuts.append(cut)
            master.add(cut)
        raise Limit("Counterexample iteration limit exceeded")

    def symbolic_partial(self, solver, budget=None, iterations=150):
        """Anytime CEGAR MaxSMT maximizing guaranteed decision utility beyond finite caps.

        Returns (selected, status, certified_indices, utility, total_utility, iterations, optimal, best_incumbent).
        """
        if budget is not None and (type(budget) is not int or budget < 0):
            raise Invalid("Budget must be a nonnegative integer")
        z3 = solver.z3
        if not z3:
            raise Limit("Symbolic optimization requires Z3")
        total_utility = sum(self.weights)
        context = z3.Context()
        deadline = monotonic() + solver.timeout / 1000
        initial = z3.Solver(ctx=context)
        solver.constrain(initial, self.model, solver.terms(self.model, "base", context))
        if not solver.checked(initial, deadline):
            return set(), "INCONSISTENT", [], 0, total_utility, 0, False, None
        choices = {key: z3.Bool(f"s{i}", ctx=context) for i, key in enumerate(self.candidates)}
        resolved = [z3.Bool(f"r{k}", ctx=context) for k in range(len(self.decisions))]
        base_constraints = []
        for key, var in choices.items():
            for dependency in sorted(self.closures[key] - {key}):
                base_constraints.append(z3.Implies(var, choices[dependency]))
        if budget is not None and choices:
            base_constraints.append(z3.PbLe([(choices[key], self.items[key]["cost"]) for key in self.candidates], budget))
        master = z3.Optimize(ctx=context)
        master.set("opt.priority", "lex")
        master.add(*base_constraints)
        util_expr = (z3.Sum(*(z3.If(rv, w, 0) for rv, w in zip(resolved, self.weights)))
                     if resolved else z3.IntVal(0, ctx=context))
        goals = [master.maximize(util_expr)]
        if choices:
            total_expr = z3.Sum(*(z3.If(var, self.items[key]["cost"], 0) for key, var in choices.items()))
            card_expr = z3.Sum(*(z3.If(var, 1, 0) for var in choices.values()))
            goals.extend([master.minimize(total_expr), master.minimize(card_expr)])
        verifier, left, right, dec_diff, obs_same = self._make_pair_verifier(solver, context)
        cuts = []
        best_rank = None
        best_incumbent = None

        def _update_incumbent(sel, cert_list):
            nonlocal best_rank, best_incumbent
            u = sum(self.weights[k] for k in cert_list)
            c = self.cost(sel)
            ordered = tuple(sorted(sel))
            rank = (-u, c, len(ordered), ordered)
            if best_rank is None or rank < best_rank:
                best_rank = rank
                best_incumbent = {
                    "selected": [k for k in self.order if k in sel],
                    "cost": c,
                    "guaranteed_certified": sorted(cert_list),
                    "decision_utility": u,
                    "total_utility": total_utility,
                }

        def _verify_claimed(sel, claimed_indices):
            verified_resolved = []
            added = []
            for k in claimed_indices:
                verifier.push()
                try:
                    verifier.add(dec_diff[k])
                    for key in sorted(sel):
                        verifier.add(obs_same[key])
                    sat_pair = solver.checked(verifier, deadline)
                    if not sat_pair:
                        verified_resolved.append(k)
                        continue
                    pair_model = verifier.model()
                    left_w = solver.assignment(pair_model, left)
                    right_w = solver.assignment(pair_model, right)
                finally:
                    verifier.pop()
                distinguishing = [
                    choices[key] for key in self.candidates
                    if evaluate(self.expressions[key], left_w) != evaluate(self.expressions[key], right_w)
                ]
                added.append(z3.Implies(resolved[k], z3.Or(*distinguishing)) if distinguishing else z3.Not(resolved[k]))
            return verified_resolved, added

        try:
            for iteration in range(iterations):
                master.set(timeout=self._remaining_ms(deadline))
                solver.calls += 1
                result = master.check()
                if result == z3.unsat:
                    return set(), "UNRESOLVABLE", [], 0, total_utility, iteration, True, best_incumbent
                if result != z3.sat:
                    raise Limit(master.reason_unknown())
                opt_vals = self._opt_exact_values(z3, master, goals)
                util_star = opt_vals[0]
                cost_star, card_star = (opt_vals[1], opt_vals[2]) if choices else (0, 0)
                assignment = master.model()
                claimed = [k for k, rv in enumerate(resolved) if z3.is_true(assignment.eval(rv, model_completion=True))]
                selected = ({key for key in self.candidates if z3.is_true(assignment.eval(choices[key], model_completion=True))}
                            if card_star > 0 else set())
                verified_resolved, added = _verify_claimed(selected, claimed)
                _update_incumbent(selected, verified_resolved)
                if not added:
                    if card_star > 0:
                        canonical, canon_model = self._lex_tie_break(
                            solver, z3, context, base_constraints, cuts, choices,
                            cost_star, card_star, assignment, deadline,
                            extra_constraints=[
                                z3.PbEq([(rv, w) for rv, w in zip(resolved, self.weights)], util_star),
                            ],
                            return_model=True,
                        )
                        canon_claimed = [
                            k for k, rv in enumerate(resolved)
                            if z3.is_true(canon_model.eval(rv, model_completion=True))
                        ]
                        if canonical != selected or canon_claimed != claimed:
                            canon_verified, canon_added = _verify_claimed(canonical, canon_claimed)
                            _update_incumbent(canonical, canon_verified)
                            if canon_added:
                                cuts.extend(canon_added)
                                master.add(*canon_added)
                                continue
                            selected, verified_resolved = canonical, canon_verified
                    achieved = sum(self.weights[k] for k in verified_resolved)
                    status = "VERIFIED" if achieved == total_utility else "PARTIAL" if selected else "UNRESOLVABLE"
                    return selected, status, sorted(verified_resolved), achieved, total_utility, iteration, True, best_incumbent
                cuts.extend(added)
                master.add(*added)
            raise Limit("Counterexample iteration limit exceeded")
        except Limit as error:
            return set(), "UNKNOWN", [], 0, total_utility, iterations, False, (
                best_incumbent | {"reason": str(error)} if best_incumbent else None
            )

    def _plan_from_masks(self, algorithm, solver, masks, target, nonempty, decision_targets,
                         budget, max_items):
        selected, verified, optimal, reason, iterations = set(), False, False, None, 0
        full_resolvable = None
        termination_reason = "limit"
        extra = {}
        if not nonempty:
            return set(), "INCONSISTENT", False, False, False, "inconsistent", None, 0, {}
        if algorithm == "exact_partial":
            selected, status, certified, utility, total_utility = self.exact_partial(
                masks, target, decision_targets, budget, max_items, solver.timeout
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
        elif algorithm == "exact":
            selected, verified = self.exact(masks, target, budget, max_items, solver.timeout)
            status = "VERIFIED" if verified else "UNRESOLVABLE"
            optimal = True
            full_resolvable = verified
            termination_reason = "optimal" if verified else "infeasible"
        else:
            selected, verified = self.greedy(masks, target, budget, algorithm == "blind")
            status = "VERIFIED" if verified else "PARTIAL" if selected else "UNRESOLVABLE"
            full_resolvable = True if verified else None
            termination_reason = ("heuristic_complete" if verified else
                                  "heuristic_partial" if selected else "heuristic_unresolvable")
        return selected, status, verified, optimal, full_resolvable, termination_reason, reason, iterations, extra

    def ec2_step(self, limit=DEFAULT_WORLD_LIMIT, timeout_ms=None, budget=None):
        """Uniform-prior adaptive edge cutting with an explanation payload."""
        if budget is not None and (type(budget) is not int or budget < 0):
            raise Invalid("Budget must be a nonnegative integer")
        worlds = list(self.model.worlds(limit, timeout_ms))
        if not worlds:
            return {"next_evidence": None, "bundle": [], "done": True, "status": "INCONSISTENT",
                    "rationale": {"reason": "Model is inconsistent"}}
        outcomes = [tuple(evaluate(expr, world) for expr in self.decisions) for world in worlds]
        edges = _edge_count(Counter(outcomes))
        if edges == 0:
            return {"next_evidence": None, "bundle": [], "done": True, "status": "RESOLVED",
                    "rationale": {"reason": "All decisions are already certified", "remaining_edges": 0}}
        best = None
        best_meta = None
        for key in self.candidates:
            bundle = self.closures[key]
            cost = self.cost(bundle)
            if budget is not None and cost > budget:
                continue
            expressions = [self.expressions[item] for item in sorted(bundle)]
            groups = defaultdict(Counter)
            for world, outcome in zip(worlds, outcomes):
                signature = tuple(evaluate(expr, world) for expr in expressions)
                groups[signature][outcome] += 1
            expected = Fraction(sum(sum(group.values()) * _edge_count(group) for group in groups.values()), len(worlds))
            gain = edges - expected
            if gain > 0:
                rank = (cost != 0, -gain / (cost or 1), cost, key)
                if best is None or rank < best:
                    best = rank
                    best_meta = (bundle, float(gain), float(expected), cost, key)
        if best is None:
            return {"next_evidence": None, "bundle": [], "done": True, "status": "UNRESOLVABLE",
                    "rationale": {"reason": "No available evidence cuts any cross-decision edges", "remaining_edges": edges}}
        bundle, gain, expected, cost, trigger = best_meta
        ordered_bundle = [key for key in self.order if key in bundle]
        return {
            "next_evidence": ordered_bundle[0],
            "bundle": ordered_bundle,
            "done": False,
            "status": "STEP_READY",
            "rationale": {
                "reason": f"Selected bundle for {trigger} maximizing expected edge cuts per unit closure cost",
                "trigger_evidence": trigger,
                "expected_edges_cut": round(gain, 4),
                "expected_remaining_edges": round(expected, 4),
                "remaining_edges": edges,
                "closure_cost": cost,
            },
        }

    def adaptive_step(self, planner_name, solver, budget=None, max_items=DEFAULT_MAX_ITEMS,
                      limit=DEFAULT_WORLD_LIMIT, pair_limit=DEFAULT_PAIR_LIMIT):
        """Replan once (single separation_masks pass) and select the next causally ready item."""
        if planner_name == "ec2":
            step = self.ec2_step(limit=limit, timeout_ms=solver.timeout, budget=budget)
            return step | {
                "plan": {
                    "algorithm": "ec2",
                    "status": "VERIFIED" if step["status"] == "RESOLVED" else step["status"],
                    "selected": step["bundle"],
                    "cost": step["rationale"].get("closure_cost", 0),
                    "verified": step["status"] == "RESOLVED",
                    "sufficient": step["status"] == "RESOLVED",
                    "optimal": False,
                    "full_vector_resolvable": None,
                    "has_partial_solution": bool(step["bundle"]),
                    "termination_reason": "resolved" if step["status"] == "RESOLVED" else "heuristic_step",
                    "world_limit": limit, "pair_limit": pair_limit, "max_items": max_items,
                }
            }
        if planner_name == "symbolic_partial":
            plan = self.plan("symbolic_partial", solver, budget=budget)
            selected = set(plan["selected"])
            if plan["status"] == "INCONSISTENT":
                return {"next_evidence": None, "bundle": [], "done": True, "status": "INCONSISTENT",
                        "plan": plan, "rationale": {"reason": "Model is inconsistent"}}
            if plan["status"] == "UNKNOWN":
                return {"next_evidence": None, "bundle": [], "done": True, "status": "UNKNOWN",
                        "plan": plan, "rationale": {"reason": plan.get("reason") or "Symbolic optimization hit limit"}}
            if not selected:
                done_status = "RESOLVED" if plan["status"] == "VERIFIED" else plan["status"]
                reason = ("All decisions are already certified" if done_status == "RESOLVED"
                          else "No feasible evidence item can resolve remaining disagreements")
                return {"next_evidence": None, "bundle": [], "done": True, "status": done_status,
                        "plan": plan, "rationale": {"reason": reason}}
            ready = [key for key in selected if not (self.closures[key] - {key})]
            if not ready:
                return {"next_evidence": None, "bundle": [], "done": True, "status": "UNRESOLVABLE",
                        "plan": plan, "rationale": {"reason": "No causally ready item exists in the selected plan"}}
            chosen = min(ready, key=lambda key: (self.items[key]["cost"], key))
            cost = self.items[chosen]["cost"]
            return {
                "next_evidence": chosen,
                "bundle": [chosen],
                "done": False,
                "status": "STEP_READY",
                "plan": plan,
                "rationale": {
                    "reason": f"Ready item {chosen} selected from optimal symbolic partial joint plan (cost {cost})",
                    "closure_cost": cost,
                    "ready_candidates_considered": len(ready),
                },
            }
        start = perf_counter_ns()
        calls = solver.calls
        masks, target, nonempty, decision_targets = self.separation_masks(
            limit, pair_limit, solver.timeout, per_decision=True
        )
        selected, status, verified, optimal, full_resolvable, termination_reason, reason, iterations, extra = (
            self._plan_from_masks(planner_name, solver, masks, target, nonempty, decision_targets, budget, max_items)
        )
        planned = [key for key in self.order if key in selected]
        plan = {
            "algorithm": planner_name, "status": status, "verified": verified,
            "sufficient": verified, "optimal": optimal,
            "full_vector_resolvable": full_resolvable,
            "has_partial_solution": status == "PARTIAL" and bool(selected),
            "termination_reason": termination_reason, "reason": reason,
            "selected": planned, "cost": self.cost(selected),
            "iterations": iterations, "solver_calls": solver.calls - calls,
            "elapsed_ms": (perf_counter_ns() - start) / 1e6,
            "world_limit": limit, "pair_limit": pair_limit, "max_items": max_items,
            **extra,
        }
        if not nonempty:
            return {"next_evidence": None, "bundle": [], "done": True, "status": "INCONSISTENT",
                    "plan": plan, "rationale": {"reason": "Model is inconsistent"}}
        if not target:
            return {"next_evidence": None, "bundle": [], "done": True, "status": "RESOLVED",
                    "plan": plan, "rationale": {"reason": "All decisions are already certified", "remaining_disagreement_pairs": 0}}
        if not selected:
            return {"next_evidence": None, "bundle": [], "done": True, "status": status,
                    "plan": plan, "rationale": {"reason": "No feasible evidence item can resolve remaining disagreements",
                                                "remaining_disagreement_pairs": target.bit_count()}}
        ready = [key for key in selected if not (self.closures[key] - {key})]
        if not ready:
            return {"next_evidence": None, "bundle": [], "done": True, "status": "UNRESOLVABLE",
                    "plan": plan, "rationale": {"reason": "No causally ready item exists in the selected plan"}}
        remaining_pairs = target.bit_count()
        ranked = []
        for key in ready:
            gain = (masks[key] & target).bit_count()
            cost = self.items[key]["cost"]
            ranked.append((cost != 0, -Fraction(gain, cost or 1), cost, key, gain))
        _, _, cost, chosen, gain = min(ranked)
        explanation = (
            f"Prerequisite {chosen} unlocks dependent high-value evidence in the optimal joint plan"
            if gain == 0 else
            f"Ready item {chosen} cuts {gain} of {remaining_pairs} remaining disagreement pairs at cost {cost}"
        )
        return {
            "next_evidence": chosen,
            "bundle": [chosen],
            "done": False,
            "status": "STEP_READY",
            "plan": plan,
            "rationale": {
                "reason": explanation,
                "marginal_pairs_cut": gain,
                "remaining_disagreement_pairs": remaining_pairs,
                "expected_remaining_uncertainty": remaining_pairs - gain,
                "closure_cost": cost,
                "ready_candidates_considered": len(ready),
            },
        }

    def plan(self, algorithm, solver, budget=None, max_items=DEFAULT_MAX_ITEMS,
             limit=DEFAULT_WORLD_LIMIT, pair_limit=DEFAULT_PAIR_LIMIT):
        if budget is not None and (type(budget) is not int or budget < 0):
            raise Invalid("Budget must be a nonnegative integer")
        start = perf_counter_ns()
        calls = solver.calls
        selected, verified, optimal, reason, iterations = set(), False, False, None, 0
        full_resolvable = None
        termination_reason = "limit"
        extra = {}
        try:
            if algorithm in ("ces_adaptive", "ces_adaptive_exact"):
                inner = "greedy" if algorithm == "ces_adaptive" else "exact_partial"
                step = self.adaptive_step(inner, solver, budget=budget, max_items=max_items,
                                          limit=limit, pair_limit=pair_limit)
                base_plan = step["plan"]
                return base_plan | {
                    "algorithm": algorithm,
                    "planned_subset": base_plan["selected"],
                    "selected": base_plan["selected"],
                    "next_step": step["next_evidence"],
                    "rationale": step["rationale"],
                    "elapsed_ms": (perf_counter_ns() - start) / 1e6,
                    "solver_calls": solver.calls - calls,
                }
            if algorithm == "ec2":
                step = self.ec2_step(limit=limit, timeout_ms=solver.timeout, budget=budget)
                return {
                    "algorithm": "ec2",
                    "status": "VERIFIED" if step["status"] == "RESOLVED" else step["status"],
                    "verified": step["status"] == "RESOLVED",
                    "sufficient": step["status"] == "RESOLVED",
                    "optimal": False,
                    "full_vector_resolvable": None,
                    "has_partial_solution": bool(step["bundle"]),
                    "termination_reason": "resolved" if step["status"] == "RESOLVED" else "heuristic_step",
                    "reason": step["rationale"].get("reason") if step["status"] != "RESOLVED" else None,
                    "selected": step["bundle"],
                    "next_step": step["next_evidence"],
                    "rationale": step["rationale"],
                    "cost": step["rationale"].get("closure_cost", 0),
                    "iterations": 0,
                    "solver_calls": solver.calls - calls,
                    "elapsed_ms": (perf_counter_ns() - start) / 1e6,
                    "world_limit": limit, "pair_limit": pair_limit, "max_items": max_items,
                }
            if algorithm == "symbolic":
                selected, verified, status, iterations = self.symbolic(solver, budget)
                if status == "VERIFIED":
                    optimal, full_resolvable, termination_reason = True, True, "optimal"
                elif status == "UNRESOLVABLE":
                    optimal, full_resolvable, termination_reason = True, False, "infeasible"
                elif status == "INCONSISTENT":
                    optimal, full_resolvable, termination_reason = False, False, "inconsistent"
            elif algorithm == "symbolic_partial":
                selected, status, certified, utility, total_utility, iterations, optimal, incumbent = (
                    self.symbolic_partial(solver, budget)
                )
                verified = status == "VERIFIED"
                full_resolvable = verified if optimal else None
                termination_reason = (
                    "optimal" if verified else
                    "optimal_partial" if optimal and selected else
                    "infeasible" if optimal else
                    "limit"
                )
                if optimal:
                    extra = {
                        "guaranteed_certified": certified,
                        "guaranteed_coverage": len(certified) / len(self.decisions) if self.decisions else 1.0,
                        "decision_utility": utility,
                        "total_utility": total_utility,
                    }
                elif incumbent is not None:
                    extra = {"best_incumbent": incumbent}
                    reason = incumbent.get("reason")
            elif algorithm in ("exact", "exact_partial", "greedy", "blind"):
                if algorithm == "exact_partial":
                    masks, target, nonempty, decision_targets = self.separation_masks(
                        limit, pair_limit, solver.timeout, per_decision=True
                    )
                else:
                    masks, target, nonempty = self.separation_masks(
                        limit, pair_limit, solver.timeout, per_decision=False
                    )
                    decision_targets = None
                selected, status, verified, optimal, full_resolvable, termination_reason, reason, iterations, extra = (
                    self._plan_from_masks(algorithm, solver, masks, target, nonempty, decision_targets, budget, max_items)
                )
            else:
                raise Invalid(f"Unknown optimizer: {algorithm}")
        except Limit as error:
            status, reason = "UNKNOWN", str(error)
            optimal, full_resolvable, termination_reason = False, None, "limit"
        if status in ("UNRESOLVABLE", "PARTIAL") and reason is None:
            reason = (f"Available causally complete evidence cannot cover all decision disagreements within budget {budget}"
                      if budget is not None else
                      "Available causally complete evidence cannot cover all decision disagreements")
        is_symbolic = algorithm in ("symbolic", "symbolic_partial")
        cap_meta = (
            {"world_limit": None, "pair_limit": None, "max_items": None, "iterations_limit": 150}
            if is_symbolic else
            {"world_limit": limit, "pair_limit": pair_limit, "max_items": max_items}
        )
        return {
            "algorithm": algorithm, "status": status, "verified": verified,
            "sufficient": verified, "optimal": optimal,
            "full_vector_resolvable": full_resolvable,
            "has_partial_solution": status == "PARTIAL" and bool(selected),
            "termination_reason": termination_reason,
            "reason": reason,
            "selected": [key for key in self.order if key in selected],
            "cost": self.cost(selected), "iterations": iterations, "solver_calls": solver.calls - calls,
            "elapsed_ms": (perf_counter_ns() - start) / 1e6,
            **cap_meta,
            **extra,
        }
