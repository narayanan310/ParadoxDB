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

### 4. Historical mixed-regime suite (`results-mixed-z3/processed/summary.json`, seeds 500–535, `n=36`, 504 runs, Z3 — retained read-only)

> **Note:** Superseded by `results-factorial-v2-z3/` below because `benchmarks/run.py` coupled `size` to `profile` via `index % 6`, gave `adaptive-early` 1 decision instead of 2, and modeled missingness (`budget=None`) under the `partial-budget` label.

Six profiles without guaranteed winners. 0 incorrect confident decisions across all certification-based methods (`default`: 37 incorrect), 0 replay disagreements, **0/36** `exact` vs `symbolic` mismatches.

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

### 5. Primary de-confounded factorial v2 suite (`results-factorial-v2-z3/`, `7 × 3 × 6 = 126` fixtures, `1,512` runs, Z3, `budget_violations = 0`)

Full Cartesian grid across `7` profiles × sizes `(2, 4, 6)` × `6` replicates with strictly **2 decisions per fixture**, `budget` enforced across every method (`eager`, `ec2`, `independent`, `ces_adaptive*`), profile-stratified bootstrap 95% CIs (`B=4,000`), profile-stratified paired sign-flip p-values, and a deduplicated Holm–Bonferroni primary family (excluding duplicate `symbolic` alias and `eager` strawman).

- **Soundness:** `0` incorrect confident decisions across all 11 certification-based methods (`default`: `137`), `0` replay disagreements, `exact == symbolic` on all fixtures.
- **Matched-coverage vs uniform-prior `ec2`:**
  - `ces_adaptive_exact`: **`-1.30`** (95% CI **`[-1.55, -0.95]`**, `52W/65T/5L`, `n=122`, `4` dropped, **`holm_p = 0.0017`**), bytes `630 → 432` (**-31.4%**), coverage `85.7% vs 84.1%`.
  - `exact_partial`: **`-1.07`** (CI `[-1.35, -0.70]`, `52W/58T/12L`, `n=122`, **`holm_p = 0.0017`**).
  - `exact`: **`-1.23`** (CI `[-1.96, -1.05]`, `46W/39T/9L`, `n=94`, `32` dropped, **`holm_p = 0.0017`**).
  - `independent`: **`-0.65`** (CI `[-0.92, -0.32]`, `42W/66T/14L`, `n=122`, **`holm_p = 0.0030`**).
  - `ces_adaptive`: **`-0.62`** (CI `[-0.83, -0.40]`, `27W/96T/2L`, `n=125`, **`holm_p = 0.0017`**).
  - `greedy` (`-0.07`, `holm_p = 0.8723`) and `blind` (`+0.13`, `holm_p = 0.8723`) did not significantly differ from `ec2`.
- **Asymmetric Safe-VoI ablation + exact Bayesian adaptive-DP oracle (`prior=0.85`, 36 trials/regime, `0` incorrect):** `p=0.90` (`safe_voi=3.06` vs `ec2=4.00`, `DP=2.72`, `1.12×`), `p=0.75` (`3.44` vs `4.00`, `DP=3.53`, `0.98×`), `p=0.50` (`4.11` vs `4.00`, `DP=4.00`, `1.03×`), `p=0.25` (`4.17` vs `4.00`, `DP=3.53`, `1.18×`), `p=0.10` (`4.44` vs `4.00`, `DP=2.72`, `1.63×`).

See [results-factorial-v2-z3/REPORT.md](../results-factorial-v2-z3/REPORT.md) and [results-factorial-v2-z3/figures/coverage-and-cost.png](../results-factorial-v2-z3/figures/coverage-and-cost.png).

### 6. Research question answers (RQ1–RQ7)

- **RQ1 (Soundness):** Yes — 0 incorrect confident decisions across `factorial-v2` (1,512 Z3 runs), historical Z3 suites (1,512 runs), and finite suites (936 runs), 0 replay disagreements, plus oracle and 4 Hypothesis property suites.
- **RQ2 (Dependency awareness):** Yes — `greedy` outperformed dependency-blind greedy on `warehouse` (`-5.17`) and `joint` (`-2.96`) and beat `blind` directionally on `factorial-v2` (`-0.07` vs `+0.13` vs `ec2`).
- **RQ3 (Joint vs independent):** Helps when shared/batched observations or competing prerequisites exist (`factorial-v2/joint-favored`: `5.94 vs 8.06`; `factorial-v2/competing-prereq`: `9.28 vs 10.00`).
- **RQ4 (Adaptive CES vs EC2):** On `factorial-v2`, `ces_adaptive_exact` beat `ec2` by **`-1.30` (CI `[-1.55, -0.95]`, `holm_p = 0.0017`, `-31.4%` bytes)** and `ces_adaptive` beat `ec2` by **`-0.62` (CI `[-0.83, -0.40]`, `holm_p = 0.0017`)**.
- **RQ5 (Partial-coverage exact):** Yes — `exact_partial` lifted coverage from `71.4% → 85.7%` on `factorial-v2` (and `79.2% → 81.2%` on `joint`, `71.4% → 85.7%` on `stress`).
- **RQ6 (Symbolic vs finite scalability):** At `1,024` events, Z3 (`32.54 ms`) was **5.29× faster** than finite enumeration (`172.05 ms`) at `12` latent variables, and avoided the 4,096-world cap at `16` variables (`34.09 ms` vs `UNKNOWN`). With deferred `PbEq`/`PbLe` tie-breaking and warmup (`results-symbolic-stress-v3/summary.json`), `num_vars=4` ran in **`25.02 ms` / `41,559 bytes`** and `num_vars=12 / 32 items / 4,096 worlds` ran in **`154.65 ms`** (`32` iters, **6.25× faster** than v1's `965.99 ms`); non-homogeneous `24` events ran in **`12.97 ms`**. On `factorial-v2`, `symbolic` ran at `p50=18.12 ms`, `p95=47.22 ms` (vs `exact` `p50=10.80 ms`, `p95=20.29 ms`).
- **RQ7 (Faults, HTTP & storage indexing):** Verified across `partial`, `stale`, `corrupt`, `invalid_domain`, `malformed`, in-domain `conflict`, `forged_payload` (HMAC), and `unavailable` over both in-memory and real loopback HTTP gateways (including HTTP `500`/`429`/`302`/`200 null`, raw TCP chaos, timeout, and restart recovery). Compound indexes (`results-storage-bench/summary.json`) achieved **`3.63×`–`5.88×`** speedup on SQLite WAL and **`1.99×`–`3.76×`** on live MongoDB `8.0.17` (up to 5,000 decisions / 15,000 dependency rows).

### 7. Scalability artifacts

Generated figures: `results-factorial-v2-z3/figures/coverage-and-cost.png`, `results/figures/coverage-and-cost.png`, `results-joint/figures/coverage-and-cost.png`, `results-stress/figures/coverage-and-cost.png`, `results-z3*/figures/`, and `results-mixed-z3/figures/coverage-and-cost.png`.

## Verdict

See [FINAL_SCIENTIFIC_VERDICT.md](../FINAL_SCIENTIFIC_VERDICT.md).
