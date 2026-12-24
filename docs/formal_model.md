# Formal model

A context is a tuple `(event manifest, entity scope, contract hash, evidence revision)`. The manifest is a causally closed event set within one scenario. Each event has a declared schema version, operation signature and finite latent variables when its payload loses information.

For a world assignment `w`, the state of each entity is its declared initial state plus the sum of interpreted deltas. The contract constrains operation-local choices, the resulting additive state, and derived fields. Evidence adds equalities `observation_e(w) = value_e`. Let `W` be the assignments satisfying every constraint of the pinned context.

For a Boolean decision `D`, check base satisfiability and then `Φ ∧ D` and `Φ ∧ ¬D`. The outcome is determined by these cases.

| Base model | True branch | False branch | Status |
|---|---|---|---|
| Satisfiable | Satisfiable | Unsatisfiable | CERTIFIED_TRUE |
| Satisfiable | Unsatisfiable | Satisfiable | CERTIFIED_FALSE |
| Satisfiable | Satisfiable | Satisfiable | AMBIGUOUS |
| Unsatisfiable | — | — | INCONSISTENT |
| Solver failure or unestablished manifest | — | — | UNKNOWN |
| Unsupported expression or snapshot contract | — | — | UNSUPPORTED |

Additional consistent evidence intersects `W` with a predicate and leaves a nonempty subset. Any decision that is constant on the original `W` is constant with the same value on the subset. A different contract or manifest creates an independent context. Evidence that would empty the model is quarantined.

An observation is a deterministic integer-valued function of the current world. Registration checks that its declared domain includes every possible value over the unrefined snapshot. Plans assume the modeled observations are retrieved successfully and match the pinned record context. For a decision vector `D`, a selected set `S` suffices precisely when every pair `(u, v)` with `D(u) ≠ D(v)` has an `e ∈ S` with `observation_e(u) ≠ observation_e(v)`. In one direction, an undistinguished pair yields identical observations with conflicting decision outcomes. In the other direction, every observation class has a single outcome vector. Feasible selected sets also contain the unacquired transitive prerequisites of every selected item.

## Correctness arguments and delimited guarantees

The following arguments apply to the supported finite-domain additive document model, assuming a single coordinator writer, honest pinned manifests, and deterministic observation functions.

1. **Decision certification soundness.** If `W` is the set of assignments satisfying the pinned constraints `Φ` and evidence equalities `E`, `certify` checks satisfiability of `Φ ∧ E`, `Φ ∧ E ∧ D`, and `Φ ∧ E ∧ ¬D`. It returns `CERTIFIED_TRUE` iff `W ≠ ∅` and `∀w ∈ W. D(w) = true`, and `CERTIFIED_FALSE` iff `W ≠ ∅` and `∀w ∈ W. D(w) = false`. In finite mode, exhaustive enumeration checks every world within the configured cap; if the cap or timeout is hit, the engine fails closed with `UNKNOWN`.
2. **Monotonicity under consistent evidence refinement.** Adding a consistent observation `o(w) = v` replaces `W` with `W' = {w ∈ W : o(w) = v}` where `∅ ≠ W' ⊆ W`. If `D` is constant on `W`, then `D` takes the same constant value on every nonempty subset `W'`. `replay` enforces this invariant and raises `RuntimeError` if a previously certified decision ever flips under refinement.
3. **Sufficiency of disagreement-pair separation.** For a fixed nonadaptive set `S`, the decision vector `D` is guaranteed to become certifiable under every realized observation outcome `y` iff every pair `(u, v) ∈ W × W` with `D(u) ≠ D(v)` has some `e ∈ S` such that `observation_e(u) ≠ observation_e(v)`. Per-decision separation applies the same equivalence to each coordinate `D_k` independently, defining guaranteed utility without accessing ground truth.
4. **Equivalent-world compression.** Partition worlds by signature `σ(w) = (D(w), (obs_e(w))_{e ∈ C})` where `C` is the set of available unacquired candidates. If `σ(u) = σ(v)`, then for every `w` and every `e ∈ C`, `D(u) ≠ D(w) ⇔ D(v) ≠ D(w)` and `obs_e(u) ≠ obs_e(w) ⇔ obs_e(v) ≠ obs_e(w)`. Retaining one representative per signature therefore preserves the exact set of separating subsets and every unresolvable disagreement pair.
5. **Prerequisite-closure accounting.** Because the evidence catalog is validated as a DAG by topological sort, the unacquired transitive prerequisite closure `cl(e)` is unique and finite. A subset `S` is causally feasible iff `∀e ∈ S. cl(e) ⊆ S`. Each unique unmet prerequisite is summed once in `cost(S)` regardless of how many dependents share it.
6. **Exact nonadaptive optimality and NP-hardness.** In `CES-Exact` (`exact`), pruning any candidate `e` with `mask[e] & target = 0` and no dependents in the active set preserves optimality because removing `e` from any feasible cover preserves closure and coverage, cannot increase nonnegative cost, and strictly reduces subset size. Branch-and-bound prunes only when remaining allowed items cannot cover `target` or when partial `(cost, size)` cannot improve on the incumbent. The same argument holds for `exact_partial` over the lexicographic rank `(-guaranteed_utility, cost, size, sorted_ids)`. The full-vector problem contains weighted set cover as a special case (create one world per universe element with decision `true`, one reference world with decision `false`, and map each set to its indicator observation), so exact nonadaptive selection is NP-hard in general.
7. **Selective replay correctness.** Let `V_changed` be the variables occurring in newly acquired observation constraints, and let `I` be the union of connected components of the constraint hypergraph intersecting `V_changed`. Any variable `v ∉ I` shares no constraint with any variable in `I`, so the feasible world set factors as `W_I × W_rest`. Because consistent evidence leaves `W_I` nonempty, the projection onto `W_rest` is unchanged; hence any decision whose expanded variables lie outside `I` preserves its exact certification status.
8. **Non-guarantees.** `CES-Greedy`, `CES-Adaptive`, and `CES-Adaptive-Exact` are heuristics/online policies without global competitive-ratio bounds. Adaptive replanning optimizes over the *current* remaining worlds and does not solve the full stochastic dynamic program over all future observation trees.
