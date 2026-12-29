# Causal evidence selection

Let `n` be the number of feasible evidence items, `w` the number of worlds, and `p` the number of decision-disagreement pairs. A candidate whose prerequisites are unavailable is excluded. Acquisition charges each unique unmet prerequisite once.

## CES-Exact

1. Compress worlds by `(decision vector, observation vector)` signature (preserving separating subsets and unresolvable pairs).
2. Build a bit mask for each observation over the `p` relevant pairs and short-circuit immediately if the union cannot cover `target`.
3. Drop non-prerequisite observations that separate zero target pairs, then run branch-and-bound DFS over causally closed subsets.
4. Minimize `(cost, size, sorted_ids)` and deliver the subset in prerequisite order.

Mask construction takes `O(w + c² + nc')` where `c ≤ w` is the number of compressed signatures. Subset search is exponential in the pruned active count in the worst case. Defaults bound explicit models to 4,096 assignments (`DEFAULT_WORLD_LIMIT`) and 100,000 pairs (`DEFAULT_PAIR_LIMIT`), and exact search to 18 active items (`DEFAULT_MAX_ITEMS`). `Selection.__init__` excludes items marked `available=False` (and their dependents) even when `available` is omitted, and requires nonnegative integer costs. The covering problem contains weighted set cover (see [formal model](formal_model.md)), so exact selection is NP-hard.

## CES-Exact-Partial (`exact_partial`)

When full-vector resolution is infeasible or exceeds a budget, `exact` abstains entirely. `exact_partial` retains the same prerequisite closure and equivalent-world compression, tracks per-decision disagreement masks `target_k`, and minimizes:

1. `-guaranteed_utility` (sum of positive integer weights over decisions `k` whose `target_k` is fully separated across all outcomes — no ground truth used),
2. unique incremental closure cost subject to `budget`,
3. subset size and sorted identifier tuple.

Statuses distinguish `VERIFIED` (full vector resolved), `PARTIAL` (optimal subset resolves a strict subset of ambiguous decisions), `UNRESOLVABLE` (no feasible subset guarantees resolving any ambiguous decision), `INCONSISTENT`, and `UNKNOWN`.

## CES-Greedy

Recompute each item's unmet dependency bundle. Select the bundle with the highest new pair coverage per incremental cost. Prefer useful zero-cost bundles. Remove covered pairs, repeat until stopped, and apply fixpoint reverse-delete pruning to drop any non-prerequisite item subsumed by later selections while preserving achieved coverage. The implementation only labels full coverage as verified and provides no optimality guarantee.

## CES-Adaptive and CES-Adaptive-Exact

Both online policies replan after each acquired observation using `greedy` (`ces_adaptive`) or `exact_partial` (`ces_adaptive_exact`), select the single causally ready unacquired item inside the current joint plan with the highest pair-cut per cost (preferring zero-cost prerequisites), acquire it, refine the model, and stop immediately once all decisions are certified or no progress is possible. They preserve joint prerequisite awareness while exploiting early stopping when realized outcomes certify decisions before the full nonadaptive set is fetched.

## CES-Symbolic and CES-Symbolic-Partial

1. Create a Boolean choice per feasible observation with implications to unmet prerequisites (and `PbLe` cost budget when specified).
2. Solve the current master problem for minimum unique cost (or maximum guaranteed weighted decision utility in `symbolic_partial`, then minimum cost and cardinality).
3. Ask Z3 for two worlds that agree on selected observations and disagree on a decision using a persistent incremental verifier.
4. If a pair exists, add the clause requiring at least one observation that separates that pair.
5. Once verified, run deferred `PbEq`/`PbLe` linear lexicographic tie-breaking (no `1 << i` bignums) to select the canonical sorted-ID subset without pinning `claimed` decision identities in `symbolic_partial`, verifying the canonical subset if it differs.

Every generated clause is necessary for any feasible solution. Thus the optimum of the master problem lower-bounds the full problem. If the verifier accepts a proven master optimum, that set is feasible in the full problem and achieves the same bound. With finite assignments, each successful cut eliminates the current inadequate selection. Both planners report `iterations_limit: 150` and `null` for unenforced finite caps (`world_limit`, `pair_limit`, `max_items`), and return `UNKNOWN` (with verified `best_incumbent` when available in `symbolic_partial`) if optimization or verification hits a time or iteration bound.

The model contains the entire public observation function. The optimizer never reads the actual outcome to choose a plan. Adaptive acquisition can use observed values to select a new plan. The optimality argument above applies to a fixed nonadaptive set.
