# Evaluation

## Protocol

The checked-in run uses 24 fixtures, seeds 100–123, and 10 methods per fixture. Each fixture has 2–7 ambiguous removals, 2–4 legacy replicas, and in half the seeds a modern additive update. The four workload profiles vary dependency depth, missing evidence, and prerequisite cost. Thresholds share the same entity's uncertain inventory. A separate direct arithmetic calculation evaluates the generated ground truth after each method returns.

All methods receive the same public model, catalog, source availability, dependency DAG, and ground truth distribution. Fixture creation and the later replay audit are outside the pipeline latency measurement. The raw CSV retains baseline planning and certification latency fields, serialization bytes, simulated network delay, replay audit fields, and seeds. The checked-in summary includes medians, 95th percentiles, and bootstrap intervals for mean modeled cost.

## Baselines

| Method | Acquisition policy |
|---|---|
| Default | Select a legal deterministic interpretation and always answer when a world exists. |
| Eager | Acquire every causally feasible item. |
| Structural | Validate structural readiness and defer semantic eligibility. |
| Defer | Certify from events alone and defer ambiguous decisions. |
| Blind | Score an observation without its prerequisites, then enforce and charge the acquisition closure. |
| Independent | Solve separately for each decision and acquire the union with deduplicated costs. |
| Random | Acquire in a seeded order until the vector resolves or no available bundle remains. |
| EC2 adaptation | Use a uniform prior over current worlds and score the expected number of cross-decision edges cut by each closed bundle. Replan using acquired outcomes. |
| Exact | Exhaustively minimize the fixed acquisition set covering every relevant pair. |
| Greedy | Cover the most relevant pairs per unit of incremental closure cost. |
| Symbolic | Verify a counterexample-guided optimum. This row is produced when the Z3 engine is enabled. |

## Measured results

| Method | Mean cost | Decision coverage | Incorrect confident decisions |
|---|---:|---:|---:|
| Deterministic default | 0.00 | 100.00% | 34 |
| Eager | 34.67 | 94.57% | 0 |
| Certify and defer | 0.00 | 52.17% | 0 |
| Dependency-blind greedy | 17.42 | 94.57% | 0 |
| Adaptive EC2 comparator | 11.71 | 94.57% | 0 |
| Exact | 9.29 | 88.04% | 0 |
| Dependency-aware greedy | 12.25 | 94.57% | 0 |

Greedy spent 29.7% less than dependency-blind greedy and 64.7% less than eager at the same coverage. The adaptive EC2 comparator achieved the same coverage for a lower mean cost than greedy. Exact abstains from acquisition when any pair in the requested vector is unresolvable, which accounts for its lower overall coverage.

The full vector was feasible in 18 fixtures. On that subset, greedy cost 0.94 units more than exact on average. Independent optimization and exact tied on that subset. This workload does not establish an advantage for joint selection. All replay audits in the recorded run agreed with full replay.

A separate compiler and certification run covers synthetic histories up to 1,024 events. At 1,024 events, all three trials returned AMBIGUOUS with 4, 8, and 12 latent variables. The 16-variable case returned UNKNOWN at the finite assignment cap. This measurement excludes event ingestion, persistence and transport. The raw scalability file also reports Python allocation peaks, which exclude native solver allocations.

## Verdict

**Engineering contribution with limited research novelty.** The reference implementation demonstrates correct decision certification in the finite model and a meaningful cost difference against simpler acquisition strategies. Related theory already provides important pieces, and the stronger adaptive comparator performed better than CES-Greedy in the current sample. Generalization, a dataset with independently targeted decisions, and symbolic scaling remain empirical questions.
