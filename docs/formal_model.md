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

An observation is a deterministic integer-valued function of the current world. For a decision vector `D`, a selected set `S` suffices precisely when every pair `(u, v)` with `D(u) ≠ D(v)` has an `e ∈ S` with `observation_e(u) ≠ observation_e(v)`. In one direction, an undistinguished pair yields identical observations with conflicting decision outcomes. In the other direction, every observation class has a single outcome vector. Feasible selected sets also contain the unacquired transitive prerequisites of every selected item.
