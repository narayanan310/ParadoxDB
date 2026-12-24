# Evaluation

## Protocol

The latest run is [the crossed mixed-profile evaluation](#crossed-mixed-profile-follow-up).
The earlier results below are historical. Their matched-coverage statistics
pair equal counts of answered decisions, while the follow-up pairs identical
answered decisions.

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
| Exact | Exhaustively minimize (via branch-and-bound) the fixed acquisition set covering every relevant pair; abstains if the full vector is infeasible. |
| Exact (partial) | Maximize guaranteed certified decision utility under the budget, then minimize unique closure cost (`exact_partial`). Uses no ground truth. |
| Greedy | Cover the most relevant pairs per unit of incremental closure cost, followed by fixpoint reverse-delete pruning. |
| CES-Adaptive | Replan with `CES-Greedy` after each observation and acquire one causally ready item from the current joint plan, stopping early once all decisions certify. |
| CES-Adaptive-Exact | Replan with `exact_partial` after each observation and acquire one causally ready item from the optimal joint plan, stopping early once all decisions certify. |
| Symbolic | Verify a counterexample-guided optimum. This row is produced when the Z3 engine is enabled. |

## Measured results (finite engine, 24 seeds per suite, 2,000 paired bootstrap resamples)

All three suites recorded **0 incorrect confident decisions** across every certification-based method and **0 replay disagreements**. Matched-coverage comparisons control for differences in abstention rates by evaluating only seeds where both methods achieved identical coverage.

### 1. `warehouse` suite (`results/processed/summary.json`, 312 method runs, `default`: 34 incorrect)

| Method | Mean cost | 95% CI | Coverage | Median ms | Delta vs exact (18 feasible) | Diff vs EC2 (matched cov) |
|---|---:|---|---:|---:|---:|---:|
| Default | 0.00 | [0.00, 0.00] | 100.0% | 0.38 | — | — |
| Eager | 34.67 | [29.04, 40.21] | 94.6% | 9.17 | +28.50 (0/0/18) | +22.96 (n=24, 0/0/24) |
| Random | 22.21 | [19.04, 25.54] | 94.6% | 18.03 | +11.89 (1/0/17) | +10.50 (n=24, 2/2/20) |
| Blind | 17.42 | [14.17, 20.83] | 94.6% | 10.46 | +7.83 (0/5/13) | +5.71 (n=24, 0/13/11) |
| Greedy | 12.25 | [10.21, 14.67] | 94.6% | 9.66 | +0.94 (0/15/3) | +0.54 (n=24, 2/18/4) |
| Adaptive EC2 | 11.71 | [9.92, 13.92] | 94.6% | 13.27 | +0.22 (4/11/3) | ref |
| CES-Adaptive | 11.12 | [9.50, 13.21] | 94.6% | 16.31 | -0.56 (4/13/1) | -0.58 (n=24, 3/20/1) |
| Exact / Independent / Exact-Partial | 9.29 | [6.58, 12.08] | 88.0% | 7.12 | ref | -0.22 (n=18, 3/11/4) |
| CES-Adaptive-Exact | 8.75 | [6.29, 11.21] | 88.0% | 8.27 | -0.72 (2/16/0) | -0.94 (n=18, 4/11/3) |

- `ces_adaptive` beat nonadaptive `greedy` by **-1.12** cost units (95% CI `[-2.33, -0.17]`, 4W/20T/0L) at identical 94.6% coverage.
- `ces_adaptive` vs `ec2` (`-0.58`, 95% CI `[-1.58, +0.04]`) overlapped zero on this suite.

### 2. `joint` suite (`results-joint/processed/summary.json`, 312 method runs, `default`: 28 incorrect)

Two warehouses with per-entity summaries and a cheaper mixed-radix batched export.

| Method | Mean cost | 95% CI | Coverage | Median ms | Delta vs exact (19 feasible) | Diff vs EC2 (matched cov) |
|---|---:|---|---:|---:|---:|---:|
| Eager | 36.83 | [30.67, 42.54] | 85.4% | 6.78 | +35.00 (0/0/19) | +25.00 (n=24, 0/0/24) |
| Random | 16.25 | [13.08, 19.75] | 85.4% | 8.42 | +9.00 (0/6/13) | +4.42 (n=24, 5/4/15) |
| Adaptive EC2 | 11.83 | [9.33, 14.63] | 85.4% | 9.01 | +5.00 (0/8/11) | ref |
| Blind | 11.71 | [9.87, 13.71] | 85.4% | 5.72 | +4.84 (0/6/13) | -0.12 (n=24, 8/10/6) |
| CES-Adaptive | 8.83 | [7.83, 9.83] | 85.4% | 9.32 | +1.21 (0/11/8) | -3.00 (n=24, 8/15/1) |
| Greedy | 8.75 | [7.79, 9.75] | 85.4% | 5.26 | +1.11 (0/13/6) | -3.08 (n=24, 10/13/1) |
| Independent | 7.88 | [5.96, 9.62] | 81.2% | 5.27 | +1.79 (0/9/10) | -3.77 (n=22, 11/10/1) |
| Exact | 6.29 | [4.71, 7.71] | 79.2% | 3.91 | ref | -5.32 (n=22, 14/8/0) |
| Exact-Partial / CES-Adaptive-Exact | 6.46 | [5.00, 7.75] | 81.2% | 4.01 / 6.07 | 0.00 (0/19/0) | -5.32 (n=22, 14/8/0) |

- On the 19 full-vector-feasible fixtures, `exact`, `exact_partial`, and `ces_adaptive_exact` outperformed `independent` by **-1.79** (CI `[-2.63, -1.00]`, 10W/9T/0L) and `ec2` by **-5.00** (CI `[-8.16, -2.32]`, 11W/8T/0L).
- `exact_partial` lifted coverage from `79.2%` (`exact`) to `81.2%` by resolving whichever single warehouse remained certifiable under partial missingness.

### 3. `stress` suite (`results-stress/processed/summary.json`, 312 method runs, `default`: 22 incorrect)

Covers `independent-multi`, `coupled-batch`, `partial-missing`, and `ec2-favored` (early-stopping single-entity high threshold) regimes.

| Method | Mean cost | 95% CI | Coverage | Median ms | Delta vs exact (18 feasible) | Diff vs EC2 (matched cov) |
|---|---:|---|---:|---:|---:|---:|
| Eager | 10.00 | [8.54, 11.46] | 85.7% | 4.33 | +4.67 (0/6/12) | +5.08 (n=24, 0/7/17) |
| Blind | 7.12 | [6.21, 8.21] | 85.7% | 5.29 | +0.83 (0/15/3) | +2.21 (n=24, 0/16/8) |
| Random | 6.54 | [5.46, 7.54] | 85.7% | 6.06 | +0.06 (4/5/9) | +1.62 (n=24, 1/12/11) |
| Greedy / Exact-Partial / Independent | 6.50 | [5.71, 7.50] | 85.7% | 5.28 | 0.00 (0/18/0) | +1.58 (n=24, 0/19/5) |
| Exact | 5.00 | [3.58, 6.46] | 71.4% | 3.81 | ref | +2.11 (n=18, 0/13/5) |
| Adaptive EC2 | 4.92 | [4.29, 5.50] | 85.7% | 7.16 | -2.11 (5/13/0) | ref |
| CES-Adaptive / CES-Adaptive-Exact | 4.83 | [4.21, 5.38] | 85.7% | 9.27 / 9.23 | -2.22 (7/11/0) | -0.08 (n=24, 2/22/0) |

- On `partial-missing`, `exact_partial` lifted coverage from **71.4% (`exact`) to 85.7%** with 0 incorrect decisions.
- **Corrected per-profile attribution (F2):** On `ec2-favored` (`n=6`), `ec2` and `ces_adaptive` tied on **every seed at `2.67` mean cost (0W/6T/0L)**; nonadaptive policies (`exact`, `exact_partial`, `greedy`) paid `9.00`. The pooled `-0.08` (2W/22T/0L) came entirely from `independent-multi` seeds `109` (`6 vs 5`) and `117` (`7 vs 6`). On `coupled-batch`, all planners tied at `5.00`.

### 4. Historical mixed-regime suite (`results-mixed-z3/processed/summary.json`, seeds 500–535, `n=36`, 504 runs, Z3)

Six constructed profiles vary relative evidence costs, dependencies, and missingness. Each profile is tied to one history size. The historical `partial-budget` profile models missing evidence with no enforced spending cap. 0 incorrect confident decisions across all certification-based methods (`default`: 37 incorrect), 0 replay disagreements, **0/36** `exact` vs `symbolic` mismatches.

| Method | Mean cost | 95% CI | Coverage | Mean bytes | Median / p95 ms | Matched diff vs EC2 |
|---|---:|---|---:|---:|---:|---:|
| Eager | 26.11 | [24.00, 28.14] | 90.9% | 1357 | 17.68 / 26.76 | +17.94 (n=36, 0/0/36) |
| Random | 13.33 | [11.28, 15.36] | 90.9% | 681 | 23.27 / 45.63 | +5.17 (n=36, 4/4/28) |
| Blind | 10.31 | [8.94, 11.72] | 90.9% | 707 | 14.23 / 25.92 | +2.14 (n=36, 2/26/8) |
| Greedy | 10.22 | [8.89, 11.58] | 90.9% | 695 | 13.24 / 26.27 | +2.06 (n=36, 4/24/8) |
| Independent | 9.28 | [7.86, 10.83] | 90.9% | 584 | 11.63 / 25.71 | +1.11 (n=36, 10/19/7) |
| Adaptive EC2 | 8.17 | [7.00, 9.33] | 90.9% | 562 | 14.36 / 25.78 | ref |
| Exact-Partial | 8.83 | [7.42, 10.42] | 90.9% | 511 | 11.31 / 26.42 | +0.67 (n=36, 16/13/7) |
| CES-Adaptive | 7.97 | [6.83, 9.08] | 90.9% | 544 | 16.03 / 35.36 | -0.19 (n=36, 3/32/1) |
| CES-Adaptive-Exact | 6.92 | [5.94, 7.89] | 90.9% | 373 | 13.88 / 35.42 | -1.25 (n=36, 16/18/2) |
| Exact | 8.11 | [6.39, 9.97] | 81.8% | 472 | 9.13 / 26.20 | +1.57 (n=30, 12/11/7) |
| Symbolic (Z3) | 8.11 | [6.39, 9.97] | 81.8% | 472 | 26.25 / 372.31 | +1.57 (n=30, 12/11/7) |

Per-profile paired means (`per_profile_paired` in JSON): `adaptive-early` (`ec2=ces_adaptive=ces_adaptive_exact=3.33`, nonadaptive `14.83`), `break-even` (all `7.50`), `independent-favored` (`exact/independent/ces_adaptive_exact=10.00`, `ec2=10.33`, `greedy=10.50`), `competing-prereq` (`exact/exact_partial/ces_adaptive_exact=9.67`, `ec2=11.17`), `joint-favored` (`exact/exact_partial/ces_adaptive_exact=6.67`, `ec2/independent=8.50`), `partial-budget` (`exact` 0% cov, `exact_partial/ces_adaptive_exact/independent=4.33` at 50% cov, `ec2=8.17`, `greedy=9.50`).

### 5. Research question answers (RQ1–RQ7)

- **RQ1 (Soundness):** Observational evidence includes 0 incorrect confident decisions across 1,512 Z3 runs (and 936 finite runs), 0 replay disagreements, plus oracle and 3 Hypothesis property suites.
- **RQ2 (Dependency awareness):** Yes — `greedy` outperformed dependency-blind greedy on `warehouse` (`-5.17`) and `joint` (`-2.96`) and was near-tied on `stress` (`-0.62`) and `mixed` (`-0.08`).
- **RQ3 (Joint vs independent):** Helps when shared/batched observations or competing prerequisites exist (`mixed/joint-favored`: `6.67 vs 8.50`; `mixed/competing-prereq`: `9.67 vs 10.50`); ties on `break-even`, `independent-favored`, and single-entity `warehouse`.
- **RQ4 (Adaptive CES vs EC2):** On historical `mixed`, `ces_adaptive_exact` beat `ec2` by **`-1.25` (CI `[-1.94, -0.61]`, -33.6% bytes)**, whereas `ces_adaptive` (`-0.19`, CI `[-0.47, +0.03]`) overlapped zero and tied `ec2` on `adaptive-early`, `break-even`, and `ec2-favored`.
- **RQ5 (Partial-coverage exact):** Yes — `exact_partial` lifted coverage from `79.2% → 81.2%` (`joint`), `71.4% → 85.7%` (`stress`), and `81.8% → 90.9%` (`mixed`), using less modeled cost than `ec2` on the historical missing-evidence profile labeled `partial-budget` (`4.33 vs 8.17`).
- **RQ6 (Symbolic vs finite scalability):** At `1,024` events, Z3 (`32.54 ms`) was **5.29× faster** than finite enumeration (`172.05 ms`) at `12` latent variables, and avoided the 4,096-world cap at `16` variables (`34.09 ms` vs `UNKNOWN`). On non-homogeneous `if`/`floor_div`/`ceil_div` models (`results-symbolic-stress`), Z3 ran in `3.51 ms` vs `11.82 ms` finite at 8 events and `11.05 ms` at 24 events. However, `CES-Symbolic` carries higher planning latency (`mixed` `p50`: `26.25 vs 9.13 ms`; `p95`: `372.31 vs 26.20 ms`) and 15–92 counterexample iterations on hard equal-cost coupled DAGs (`173.88 ms` vs `4.58 ms` exact at 6 vars; `965.99 ms` at 12 vars/32 items). Homogeneous 64-var certification (`32.18 ms`) does **not** imply universal `2^64` scalability.
- **RQ7 (Faults & refinement):** Verified across `partial`, `stale`, `corrupt`, `invalid_domain`, `malformed`, in-domain `conflict`, and `unavailable` over both in-memory and real loopback HTTP gateways (including timeout and restart recovery).

## Crossed mixed-profile follow-up

The `mixed-balanced` suite uses seeds 800–835. Each of six synthetic profiles
occurs once at every history size from 2 through 7. Weight generation is seeded
separately from the fixture. Each of six `partial-budget` fixtures receives a
2–7-unit hard cap drawn from the seeded schedule, and every method shares the
same cap for that fixture. That profile also removes one evidence source's
informative records. Profile names refer to designed cost patterns. They do
not imply representativeness or independence from workload design.

| Policy | Overall modeled cost | Overall coverage | Weighted coverage | Mean serialized bytes |
|---|---:|---:|---:|---:|
| Adaptive EC2 comparator | 7.56 | 87.88% | 88.95% | 539 |
| CES-Greedy | 8.17 | 87.88% | 88.95% | 568 |
| CES-Adaptive | 6.89 | 87.88% | 88.95% | 483 |
| Independent exact | 7.72 | 89.39% | 91.28% | 483 |
| CES-Exact | 6.61 | 81.82% | 81.98% | 346 |
| CES-Exact-Partial | 7.11 | 89.39% | 91.28% | 378 |
| CES-Adaptive-Exact | 6.28 | 89.39% | 91.28% | 318 |
| CES-Symbolic | 6.61 | 81.82% | 81.98% | 346 |

On 35 fixtures with identical answered decisions, CES-Adaptive-Exact spent
1.37 fewer cost units than the EC2-style comparator on average (paired 95%
bootstrap interval −1.89 to −0.89, 20 wins, 14 ties, 1 loss). The byte averages
on these paired fixtures were 320 versus 548. On the remaining fixture,
CES-Adaptive-Exact answered an additional decision. The mixed-workload
comparison uses a uniform-prior EC2-style policy and acquisition costs set by
the fixture. Partial planners use the declared weights for their objective.
Report coverage and weighted coverage alongside cost.

The native Z3 run exercised 504 method runs. All 84 capped runs stayed within
budget. Exact and symbolic matched in cost, status, and answered decisions on
36 of 36 fixtures. All 361 executed replay comparisons agreed. The deterministic
baseline returned 38 incorrect confident decisions, while every certifying
method returned zero in this run.

See the [raw data](../results-mixed-balanced-z3/raw/measurements.csv),
[generated summary](../results-mixed-balanced-z3/processed/summary.json), and
[figure](../results-mixed-balanced-z3/figures/coverage-and-cost.png).

## Scalability artifacts

Generated figures: `results/figures/coverage-and-cost.png`, `results-joint/figures/coverage-and-cost.png`, `results-stress/figures/coverage-and-cost.png`, `results-z3*/figures/`, and `results-mixed-z3/figures/coverage-and-cost.png`.

## Verdict

See [FINAL_SCIENTIFIC_VERDICT.md](../FINAL_SCIENTIFIC_VERDICT.md).
