# Causal evidence selection

Let `n` be the number of feasible evidence items, `w` the number of worlds, and `p` the number of decision-disagreement pairs. A candidate whose prerequisites are unavailable is excluded. Acquisition charges each unique unmet prerequisite once.

## CES-Exact

1. Evaluate decision and observation vectors over all assignments that satisfy the model.
2. Build a bit mask for each observation over the `p` relevant pairs.
3. Enumerate closed subsets and retain the cheapest subset whose masks cover all pairs.
4. Break ties by subset size, then sorted evidence identifiers. Deliver the subset in prerequisite order.

Mask construction takes `O(w² + np)` observation comparisons after evaluation. Subset search is exponential in `n` in the worst case. Defaults bound explicit models to 1,024 assignments and 100,000 pairs, and exact search to 18 available items. The covering problem contains weighted set cover. Add one world for each universe element and one reference world, give element worlds one decision value and the reference world the opposite value, and map sets to Boolean membership observations. Each relevant pair then corresponds to a universe element.

## CES-Greedy

Recompute each item's unmet dependency bundle. Select the bundle with the highest new pair coverage per incremental cost. Prefer useful zero-cost bundles. Remove covered pairs and repeat until coverage, resource bounds, availability or budget stops the procedure. The implementation only labels full coverage as verified. The heuristic does not provide an optimality guarantee.

## CES-Symbolic

1. Create a Boolean choice per feasible observation with implications to unmet prerequisites.
2. Solve the current master problem for minimum unique cost, with deterministic ties.
3. Ask Z3 for two worlds that agree on selected observations and disagree on a decision.
4. If a pair exists, add the clause requiring at least one observation that separates that pair.
5. If the verifier proves no such pair exists, return the selected set.

Every generated clause is necessary for any feasible solution. Thus the optimum of the master problem lower-bounds the full problem. If the verifier accepts a proven master optimum, that set is feasible in the full problem and achieves the same bound. With finite assignments, each successful cut eliminates the current inadequate selection. The solver returns UNKNOWN if optimization or verification hits a time or iteration bound.

The model contains the entire public observation function. The optimizer never reads the actual outcome to choose a plan. Adaptive acquisition can use observed values to select a new plan. The optimality argument above applies to a fixed nonadaptive set.
