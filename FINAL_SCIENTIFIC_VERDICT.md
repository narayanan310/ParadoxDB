# ParadoxDB — Final Scientific Verdict

## Verdict

**B — Defensible empirical research contribution with qualified originality** *(live MongoDB `8.0.17` + Z3 runtime gates passed with **61/61 tests, 0 skipped**; synthetic workloads only).*

The core combinatorial formulations (test cover, precedence-constrained set cover, EC2) build on established literature and no real-world production traces are evaluated.

## Verified empirical evidence (Cycles N+1–N+5)

### 1. Certification soundness & exact-symbolic parity
- Native `z3-solver==4.15.4.0` + live MongoDB `8.0.17` passed all **61 / 61** tests (**0 skipped, 0 failed, 28 subtests passed** in `2.79s`, including `MongoTest`, live loopback HTTP transport, `symbolic_partial` adaptive session stepping, and 4 Hypothesis property suites).
- Fixed `symbolic_partial` canonical lexicographic tie-breaking (`backend/optimization.py`): removed `claimed` decision pinning so `exact_partial` and `symbolic_partial` agree on asymmetric equal-utility ties.
- Across `results-factorial-v2-z3/` (`126` fixtures, `1,512` Z3 runs) plus historical suites (`108` fixtures, `1,512` runs), every certification-based method produced **0 incorrect confident decisions** (`default`: `137` in `factorial-v2`), **0 replay disagreements**, and **0 `exact` vs `symbolic` mismatches**.

### 2. De-confounded factorial v2 evaluation (`results-factorial-v2-z3`, `7 × 3 × 6 = 126` fixtures, `1,512` runs, `budget_violations = 0`)
Replaces historical `index % 6`-confounded `results-mixed-z3` (preserved read-only). Full Cartesian grid with strictly 2 decisions/fixture, budget enforced across **all** methods, profile-stratified bootstrap 95% CIs (`B=4,000`), profile-stratified paired sign-flip p-values, and deduplicated Holm–Bonferroni primary family:

- **`ces_adaptive_exact` vs `ec2`:** **`-1.30`** cost units (95% CI **`[-1.55, -0.95]`**, `52W/65T/5L`, `n=122`, `4` dropped, **`holm_p = 0.0017`**), bytes `630 → 432` (**-31.4%**), coverage `85.7% vs 84.1%`.
- **`exact_partial` vs `ec2`:** **`-1.07`** (CI `[-1.35, -0.70]`, `52W/58T/12L`, `n=122`, **`holm_p = 0.0017`**).
- **`exact` vs `ec2`:** **`-1.23`** (CI `[-1.96, -1.05]`, `46W/39T/9L`, `n=94`, `32` dropped, **`holm_p = 0.0017`**).
- **`independent` vs `ec2`:** **`-0.65`** (CI `[-0.92, -0.32]`, `42W/66T/14L`, `n=122`, **`holm_p = 0.0030`**).
- **`ces_adaptive` vs `ec2`:** **`-0.62`** (CI `[-0.83, -0.40]`, `27W/96T/2L`, `n=125`, **`holm_p = 0.0017`**).
- **`greedy` (`-0.07`, `holm_p = 0.8723`)** and **`blind` (`+0.13`, `holm_p = 0.8723`)** showed no significant advantage over `ec2`.

### 3. Non-degenerate asymmetric Safe-VoI ablation + exact Bayesian adaptive-DP oracle
Replaced the earlier degenerate symmetric i.i.d. `adaptive-early` ablation (0/27 diffs) with an asymmetric-cost 3-variable threshold fixture (`prior=0.85`, 36 trials/regime, exact memoized Bellman DP oracle):

| True `P(v=1)` | Regime | `ec2` cost | `safe_voi` cost | Exact DP oracle | `safe_voi / DP` | Incorrect |
|---:|---|---:|---:|---:|---:|---:|
| 0.90 | strongly_calibrated | 4.00 | **3.06** | 2.72 | 1.12× | 0 |
| 0.75 | calibrated | 4.00 | **3.44** | 3.53 | 0.98× | 0 |
| 0.50 | uniform_neutral | 4.00 | 4.11 | 4.00 | 1.03× | 0 |
| 0.25 | mild_shift | 4.00 | 4.17 | 3.53 | 1.18× | 0 |
| 0.10 | severe_shift | 4.00 | 4.44 | 2.72 | 1.63× | 0 |

### 4. Warmed-up symbolic stress v3 (`results-symbolic-stress-v3/summary.json`)
Deferred `PbEq`/`PbLe` linear lexicographic tie-breaking (replacing removed `1 << i` bignums) with Z3 cold-start warmup:
- `num_vars=4 / 12 items`: **`25.02 ms`**, `41,559 bytes` (vs `473.57 ms` / `5.3 MB` cold-start in v2).
- `num_vars=12 / 32 items / 4,096 worlds`: **`154.65 ms`** (`32` iters, `81,735 bytes`, **6.25× faster** than v1's `965.99 ms`).
- Non-homogeneous `24` events (`if`/`floor_div`/`ceil_div`): **`12.97 ms`**. Contradiction: `INCONSISTENT` in **`2.35 ms`**.
- `symbolic` latency in `factorial-v2`: `p50=18.12 ms`, `p95=47.22 ms` (vs `exact` `p50=10.80 ms`, `p95=20.29 ms`).

### 5. SQLite WAL & live MongoDB `8.0.17` storage indexing (`results-storage-bench/summary.json`)
- **SQLite WAL pooled:** **`3.63×`** (100 dec) → **`5.88×`** (5,000 dec / 15,000 dep rows, `7.685 vs 45.218 ms`, `17,468–20,373 docs/s`).
- **MongoDB `8.0.17` (`measured`):** **`1.99×`** (100 dec) → **`3.76×`** (2,500 dec, `5.019 vs 18.888 ms`) → **`2.87×`** (5,000 dec / 15,000 dep rows, `17.946 vs 51.517 ms`, `4,201–4,539 docs/s`).

## Strongest defensible claim

> *In evolving additive NoSQL workloads with lossy legacy operations, formal decision-level certification paired with adaptive exact joint evidence planning (`ces_adaptive_exact`) eliminates confident errors across all tested suites (`0` vs `137` default errors on `factorial-v2`), strictly reduces cost (`-1.30`, 95% CI `[-1.55, -0.95]`, `holm_p = 0.0017`) and payload bytes (`-31.4%`) relative to uniform-prior EC2 at matched coverage with zero budget violations, demonstrates calibrated prior sensitivity with zero unsoundness against a small-`n` Bayesian adaptive-DP oracle, accelerates replay lookups on both SQLite WAL (`5.88×`) and live MongoDB `8.0.17` (`2.87×–3.76×`), and solves coupled symbolic models beyond explicit finite limits.*
