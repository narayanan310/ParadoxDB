# De-Confounded Factorial Evaluation Report (`results-factorial-v2-z3`)

- **Design:** Full Cartesian `7 profiles × 3 sizes (2, 4, 6) × 6 replicates = 126` fixtures (`1512` method runs), **2 decisions per fixture** across every profile, aligned `world_limit=4096`, engine `z3`, **budget violations: `0`**.
- **Statistics:** Profile-stratified bootstrap 95% CIs (`B=4,000`), profile-stratified paired sign-flip p-values, deduplicated Holm–Bonferroni multiple-comparison adjustment (primary family excludes duplicate `symbolic` alias and `eager` strawman).
- **Runtime:** `29.91s` on `macOS-27.3.1-arm64-arm-64bit` (Python `3.11.15`).

## Overall Method Summary

| Method | Mean cost | Stratified 95% CI | Mean bytes | Decision cov | Incorrect | Replay disagree | p50 / p95 ms |
|---|---:|---|---:|---:|---:|---:|---:|
| `ces_adaptive_exact` | 6.55 | [6.25, 6.84] | 432 | 85.7% | 0 | 0 | 11.65 / 28.97 |
| `exact_partial` | 6.77 | [6.44, 7.09] | 446 | 85.7% | 0 | 0 | 11.08 / 21.34 |
| `independent` | 7.17 | [6.82, 7.52] | 519 | 85.7% | 0 | 0 | 11.64 / 24.75 |
| `ces_adaptive` | 7.18 | [6.80, 7.57] | 564 | 84.5% | 0 | 0 | 12.45 / 32.86 |
| `greedy` | 7.72 | [7.29, 8.14] | 599 | 84.5% | 0 | 0 | 12.49 / 21.78 |
| `blind` | 7.92 | [7.48, 8.36] | 626 | 84.5% | 0 | 0 | 12.65 / 23.71 |
| `ec2` | 7.79 | [7.33, 8.25] | 630 | 84.1% | 0 | 0 | 14.73 / 32.12 |
| `eager` | 20.87 | [20.26, 21.47] | 1229 | 82.9% | 0 | 0 | 16.69 / 31.90 |
| `exact` | 5.75 | [5.42, 6.06] | 376 | 71.4% | 0 | 0 | 10.80 / 20.29 |
| `symbolic` | 5.75 | [5.42, 6.06] | 376 | 71.4% | 0 | 0 | 18.12 / 47.22 |
| `defer` | 0.00 | [0.00, 0.00] | 0 | 0.0% | 0 | 0 | 5.77 / 7.34 |
| `default` | 0.00 | [0.00, 0.00] | 0 | 100.0% | 137 | 0 | 0.29 / 0.41 |

## Matched-Coverage Comparisons vs Uniform-Prior `ec2` (Primary Deduplicated Holm–Bonferroni Family)

| Method | n (dropped) | Mean diff | Stratified 95% CI | W/T/L | raw p | Holm p |
|---|---:|---:|---|---:|---:|---:|
| `ces_adaptive_exact` | 122 (4) | -1.30 | [-1.55, -0.95] | 52/65/5 | 0.0002 | 0.0017 |
| `exact` | 94 (32) | -1.23 | [-1.96, -1.05] | 46/39/9 | 0.0002 | 0.0017 |
| `exact_partial` | 122 (4) | -1.07 | [-1.35, -0.70] | 52/58/12 | 0.0002 | 0.0017 |
| `independent` | 122 (4) | -0.65 | [-0.92, -0.32] | 42/66/14 | 0.0010 | 0.0030 |
| `ces_adaptive` | 125 (1) | -0.62 | [-0.83, -0.40] | 27/96/2 | 0.0002 | 0.0017 |
| `greedy` | 125 (1) | -0.07 | [-0.37, +0.22] | 23/86/16 | 0.7191 | 0.8723 |
| `blind` | 125 (1) | +0.13 | [-0.15, +0.40] | 15/91/19 | 0.4361 | 0.8723 |

### Secondary Comparisons vs `ec2` (Excluded from Primary Holm Family)

| Method | n (dropped) | Mean diff | Stratified 95% CI | W/T/L | raw p |
|---|---:|---:|---|---:|---:|
| `symbolic` | 94 (32) | -1.23 | [-1.96, -1.05] | 46/39/9 | 0.0002 |
| `eager` | 123 (3) | +13.40 | [+12.64, +13.53] | 0/22/101 | 0.0002 |

## Per-Profile Mean Cost (and Coverage)

| Profile | `ec2` | `ces_adaptive_exact` | `ces_adaptive` | `exact_partial` | `exact` | `greedy` | `independent` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `joint-favored` | 8.78 (100%) | 5.94 (100%) | 7.72 (100%) | 5.94 (100%) | 5.94 (100%) | 8.78 (100%) | 8.06 (100%) |
| `break-even` | 8.56 (100%) | 7.67 (100%) | 7.94 (100%) | 7.67 (100%) | 7.67 (100%) | 8.50 (100%) | 7.67 (100%) |
| `independent-favored` | 9.61 (100%) | 8.00 (100%) | 8.17 (100%) | 8.00 (100%) | 8.00 (100%) | 8.17 (100%) | 8.00 (100%) |
| `competing-prereq` | 11.22 (100%) | 9.28 (100%) | 10.00 (100%) | 9.28 (100%) | 9.28 (100%) | 9.94 (100%) | 10.00 (100%) |
| `partial-missing` | 5.50 (50%) | 3.83 (50%) | 5.50 (50%) | 3.83 (50%) | 0.00 (0%) | 6.17 (50%) | 3.83 (50%) |
| `true-budget-capped` | 3.06 (39%) | 3.33 (50%) | 3.17 (42%) | 3.33 (50%) | 0.00 (0%) | 3.17 (42%) | 3.33 (50%) |
| `adaptive-early` | 7.78 (100%) | 7.78 (100%) | 7.78 (100%) | 9.33 (100%) | 9.33 (100%) | 9.33 (100%) | 9.33 (100%) |

## Non-Degenerate Asymmetric Safe-VoI Ablation + Exact Bayesian Adaptive-DP Oracle

Fixture: 3 binary vars `(x0, x1, x2)`, decision `x0 + x1 + x2 >= 2`, observations `a_obs_nor` (`x0+x1==0`, cost 2), `b_obs_and` (`x0+x1==2`, cost 2), `c_obs_x2` (`x2`, cost 2), `d_obs_sum01` (`x0+x1`, cost 3). Under uniform `P=0.50`, `ec2` ties `a_obs_nor`/`b_obs_and` and picks alphabetically (`a_obs_nor`); `safe_voi` (`prior=0.85`) prefers `b_obs_and` (certifies `TRUE` with prob `p²`).

| True `P(v=1)` | Regime | `ec2` cost | `safe_voi` cost | Exact DP oracle | `safe_voi/DP` | Incorrect |
|---:|---|---:|---:|---:|---:|---:|
| 0.90 | strongly_calibrated | 4.00 | 3.06 | 2.72 | 1.12× | 0 |
| 0.75 | calibrated | 4.00 | 3.44 | 3.53 | 0.98× | 0 |
| 0.50 | uniform_neutral | 4.00 | 4.11 | 4.00 | 1.03× | 0 |
| 0.25 | mild_shift | 4.00 | 4.17 | 3.53 | 1.18× | 0 |
| 0.10 | severe_shift | 4.00 | 4.44 | 2.72 | 1.63× | 0 |

## Key Findings & Honest Boundaries

- Every main method in the factorial sweep is strictly paired on identical realized fixtures (`P(cat=1)=0.50`) with `budget_violations == 0`.
- The asymmetric Safe-VoI ablation demonstrates genuine prior sensitivity (calibrated win, shifted loss) while preserving zero unsoundness via SMT certification.
- Historical `results*` directories were left completely unchanged.
