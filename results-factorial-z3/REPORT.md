# De-Confounded Factorial Evaluation Report (`results-factorial-z3`)

- **Design:** Full Cartesian `7 profiles × 3 sizes (2, 4, 6) × 3 replicates = 63` fixtures (`756` method runs), **2 decisions per fixture** across every profile, aligned `world_limit=4096`, engine `z3`.
- **Statistics:** Profile-stratified bootstrap 95% CIs (`B=4,000`), paired sign-flip p-values, Holm–Bonferroni multiple-comparison adjustment.
- **Runtime:** `18.26s` on `macOS-27.3.1-arm64-arm-64bit` (Python `3.11.15`).

## Overall Method Summary

| Method | Mean cost | Stratified 95% CI | Mean bytes | Decision cov | Incorrect | Replay disagree | p50 / p95 ms |
|---|---:|---|---:|---:|---:|---:|---:|
| `eager` | 25.56 | [24.56, 26.49] | 1402 | 92.9% | 0 | 0 | 19.33 / 33.68 |
| `ces_adaptive_exact` | 6.76 | [6.30, 7.21] | 434 | 85.7% | 0 | 0 | 12.70 / 30.20 |
| `exact_partial` | 7.22 | [6.63, 7.76] | 463 | 85.7% | 0 | 0 | 12.23 / 23.08 |
| `independent` | 7.78 | [7.14, 8.38] | 532 | 85.7% | 0 | 0 | 13.24 / 27.17 |
| `ces_adaptive` | 7.35 | [6.76, 7.97] | 569 | 84.9% | 0 | 0 | 12.69 / 38.06 |
| `ec2` | 8.02 | [7.37, 8.67] | 641 | 84.9% | 0 | 0 | 15.30 / 35.34 |
| `greedy` | 8.14 | [7.43, 8.84] | 622 | 84.9% | 0 | 0 | 12.83 / 25.21 |
| `blind` | 8.40 | [7.68, 9.11] | 653 | 84.9% | 0 | 0 | 12.84 / 25.15 |
| `exact` | 6.17 | [5.62, 6.71] | 393 | 71.4% | 0 | 0 | 10.84 / 21.92 |
| `symbolic` | 6.17 | [5.62, 6.71] | 393 | 71.4% | 0 | 0 | 20.30 / 51.61 |
| `defer` | 0.00 | [0.00, 0.00] | 0 | 0.0% | 0 | 0 | 6.03 / 7.40 |
| `default` | 0.00 | [0.00, 0.00] | 0 | 100.0% | 67 | 0 | 0.30 / 0.41 |

## Matched-Coverage Comparisons vs Uniform-Prior `ec2` (Holm–Bonferroni Adjusted)

| Method | n | Mean diff | Stratified 95% CI | W/T/L | raw p | Holm p |
|---|---:|---:|---|---:|---:|---:|
| `ces_adaptive_exact` | 62 | -1.31 | [-1.71, -0.88] | 28/31/3 | 0.0002 | 0.0022 |
| `exact` | 46 | -0.96 | [-1.63, -0.61] | 23/17/6 | 0.0345 | 0.1725 |
| `symbolic` | 46 | -0.96 | [-1.63, -0.61] | 23/17/6 | 0.0345 | 0.1725 |
| `exact_partial` | 62 | -0.84 | [-1.30, -0.35] | 26/28/8 | 0.0170 | 0.1020 |
| `ces_adaptive` | 63 | -0.67 | [-0.98, -0.38] | 16/47/0 | 0.0002 | 0.0022 |
| `independent` | 62 | -0.27 | [-0.71, +0.20] | 21/30/11 | 0.3767 | 0.7533 |
| `greedy` | 63 | +0.13 | [-0.32, +0.57] | 11/43/9 | 0.6838 | 0.7533 |
| `blind` | 63 | +0.38 | [-0.05, +0.81] | 5/46/12 | 0.1550 | 0.4649 |
| `eager` | 54 | +16.07 | [+15.35, +16.74] | 0/4/50 | 0.0002 | 0.0022 |

## Per-Profile Mean Cost (and Coverage)

| Profile | `ec2` | `ces_adaptive_exact` | `ces_adaptive` | `exact_partial` | `exact` | `greedy` | `independent` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `joint-favored` | 9.67 (100%) | 6.11 (100%) | 8.33 (100%) | 6.11 (100%) | 6.11 (100%) | 9.11 (100%) | 8.44 (100%) |
| `break-even` | 9.22 (100%) | 7.89 (100%) | 7.89 (100%) | 8.44 (100%) | 8.44 (100%) | 8.67 (100%) | 8.44 (100%) |
| `independent-favored` | 8.56 (100%) | 7.56 (100%) | 7.67 (100%) | 7.56 (100%) | 7.56 (100%) | 8.11 (100%) | 7.56 (100%) |
| `competing-prereq` | 12.78 (100%) | 10.78 (100%) | 12.00 (100%) | 10.78 (100%) | 10.78 (100%) | 12.00 (100%) | 12.22 (100%) |
| `partial-missing` | 5.56 (50%) | 4.33 (50%) | 5.22 (50%) | 4.33 (50%) | 0.00 (0%) | 6.11 (50%) | 4.33 (50%) |
| `true-budget-capped` | 2.67 (44%) | 3.00 (50%) | 2.67 (44%) | 3.00 (50%) | 0.00 (0%) | 2.67 (44%) | 3.11 (50%) |
| `adaptive-early` | 7.67 (100%) | 7.67 (100%) | 7.67 (100%) | 10.33 (100%) | 10.33 (100%) | 10.33 (100%) | 10.33 (100%) |

## Prior-Informed Safe-VoI Ablation (Paired on `adaptive-early`, `prior P(cat=1)=0.85`)

| True `P(cat=1)` | Regime | `ec2` cost | `ces_adaptive_exact` cost | `safe_voi` cost | Incorrect (`safe_voi`) |
|---:|---|---:|---:|---:|---:|
| 0.85 | calibrated | 7.33 | 7.33 | 7.33 | 0 |
| 0.50 | mild_mismatch | 7.78 | 7.78 | 7.78 | 0 |
| 0.15 | distribution_shift | 6.00 | 6.00 | 6.00 | 0 |

## Key Findings & Honest Boundaries

- Every main method in the factorial sweep is strictly paired on identical realized fixtures (`P(cat=1)=0.50`).
- The Safe-VoI ablation pairs `ec2`, `ces_adaptive_exact`, and `safe_voi` (`prior=0.85`) on identical `adaptive-early` realizations across calibrated (`0.85`), neutral (`0.50`), and shifted (`0.15`) ground-truth regimes.
- Every certification-based method guarantees zero unsoundness regardless of prior calibration.
- `true-budget-capped` enforces a hard cost budget allowing one entity summary but not both; `partial-missing` models unavailable bulk sources with `budget=None`.
- Historical `results*` directories were left completely unchanged.
