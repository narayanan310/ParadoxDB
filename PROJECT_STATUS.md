# Project status

## Implemented (Cycles N+1–N+5)

- **Cycle N+1 — Correctness, concurrency, security & storage hardening:**
  - Fixed `symbolic_partial` `_lex_tie_break` bug (removed `claimed` decision pinning so `exact_partial` and `symbolic_partial` agree lexicographically); added explicit `budget < 0` check and canonical cap metadata (`world_limit`/`pair_limit`/`max_items=None`, `iterations_limit=150` on symbolic planners) in `backend/optimization.py`.
  - Enforced `budget` in `ec2_step()`, `adaptive_step("ec2")`, and `plan("ec2")` (`backend/optimization.py`).
  - Expanded `UNBILLABLE_ERRORS` (`http error 429/500/502/503/504`, `redirect rejected`), rejected `3xx` redirects, quarantined `HTTP 200 null` / non-dict JSON, returned `FAILED` on zero-progress total failure (preserving `PARTIAL` for committed prefixes), propagated `timeout_ms` to `HttpRemoteEvidence.fetch()`, removed port-0 TOCTOU via `sockets=[sock]`, added store lock in `create_evidence_app()`, and hardened `validate_remote_url()` (rejects embedded userinfo, query strings, link-local/metadata SSRF IPs, and non-loopback hosts unless in `PARADOX_REMOTE_ALLOWED_HOSTS`).
  - Fixed `apply_fault("invalid_domain")` to exclude `signature` consistently; pinned `revision_id=after["revision_id"]` in `replay()`'s `certify()` loop; moved `acquire()` Phase C concurrent-merge SMT validation outside `self.lock` with bounded retry (`backend/service.py`); restored MongoDB `evidence_quarantine.snapshot_id` index (`backend/storage.py`); switched `limit_body_size` to pure streaming ASGI middleware, added `Limit`/`RuntimeError` handlers, added `revision_id` pinning on `/evidence/plan`, and updated `/benchmarks` default fallback to prefer `results-factorial-v2-z3` (`backend/api.py`).
- **Cycle N+2 — De-confounded factorial v2, non-degenerate Safe-VoI + exact DP oracle, symbolic stress v3:**
  - Updated `benchmarks/factorial.py` to enforce `budget` across all methods (`eager`, `ec2`, `independent`, `ces_adaptive*`), stratify `paired_sign_flip_pvalue()` within profile, deduplicate the primary Holm–Bonferroni family (excluding `symbolic` alias and `eager` strawman), and replace the degenerate symmetric Safe-VoI ablation with an asymmetric-cost fixture + exact memoized Bayesian adaptive-DP oracle across 5 regimes (`0.90` → `0.10`).
  - Added Z3 warmup before `tracemalloc`/timing in `benchmarks/symbolic_stress.py` and updated the stale docstring (generated `results-symbolic-stress-v3/summary.json`).
  - Updated `benchmarks/plot.py` to render both legacy and factorial schemas cleanly (`results-factorial-v2-z3/figures/coverage-and-cost.png`).
- **Cycle N+3 — Frontend parity & hermetic tests:**
  - Exposed `ces_adaptive` in planner dropdown, `unavailable` in fault dropdown, non-adaptive fallback notice + `revision_id` pinning in `stepAdaptive()`, and stratified CI / Holm / Safe-VoI ablation tables on the `Benchmarks` tab (`frontend/src/main.tsx`, `frontend/src/api.ts`).
  - Replaced hardcoded `/tmp/paradox-fe-tests` with local `.test-build` cleanup in `frontend/package.json`.
- **Cycle N+4 — CI, Dockerfile & env parity:**
  - Updated `.github/workflows/ci.yml` to run `npm --prefix frontend test`, `benchmarks.factorial`, `benchmarks.storage_bench`, `benchmarks.plot`, and `docker build`.
  - Updated `Dockerfile` to copy `results-factorial-v2-z3/` and `results-symbolic-stress-v3/` (`PARADOX_RESULTS_DIR=/app/results-factorial-v2-z3`).
  - Documented all runtime env vars in `.env.example` (including `PARADOX_EVIDENCE_HMAC_KEY`, `PARADOX_CORS_ORIGINS`, `PARADOX_MAX_REQUEST_BYTES`, `PARADOX_REMOTE_URL`, `PARADOX_REMOTE_TIMEOUT_S`, `PARADOX_REMOTE_ALLOWED_HOSTS`).
- **Cycle N+5 — Verification & doc/verdict sync:**
  - Synced `FINAL_TECHNICAL_AUDIT.md`, `FINAL_SCIENTIFIC_VERDICT.md`, `README.md`, `docs/api.md`, and `docs/limitations.md` to measured Cycle N+1–N+4 artifacts.

## Verified in this workspace

- **Full backend suite (unsandboxed, live MongoDB `mongo:8.0.17` + Z3: `PARADOX_TEST_MONGO_URI=mongodb://127.0.0.1:27017 PARADOX_ENGINE=z3 .venv/bin/python -m pytest -v -rs`)**: **61 collected — 61 passed, 0 skipped, 0 failed, 28 subtests passed in `2.79s`** (`MongoTest`, live loopback HTTP transport, `symbolic_partial` lex tie-break parity & adaptive session step beyond finite caps, `ec2` budget, SSRF/IPv4-mapped-IPv6/userinfo/query checks, HTTP `500`/`429`/`302`/`200 null` billing parity, streaming ASGI body cap, `NaN`/`Infinity` & `bool` category rejection, quarantine-before-acquire ordering, `SQLite.save()` index cleanup, `Selection` availability & nonnegative-cost validation, and 4 Hypothesis suites).
- **Live MongoDB demo (`PARADOX_MONGO_URI=mongodb://127.0.0.1:27017 PARADOX_DATABASE=paradoxdb_verify .venv/bin/python -m backend.demo --engine z3`)**: **PASSED** (`MONGO_DEMO=OK`).
- **Docker Compose config & image build**: `docker compose config -q` passed (`COMPOSE_CONFIG=OK`); `docker build -t paradoxdb:verify .` passed (`24/24` stages, `81.9s`, `node:24-bookworm-slim` + `python:3.11-slim-bookworm`).
- **Frontend tests & build**: `npm --prefix frontend test` (**6/6 passed** in `52.2 ms`); `npm --prefix frontend run build` passed (`226.27 kB` JS bundle, `70.30 kB` gzip, `70 ms`).
- **De-confounded factorial v2 Z3 benchmark (`results-factorial-v2-z3/REPORT.md`, 7×3×6 = `126` fixtures, `1,512` runs, `29.91s`, `budget_violations: 0`)**:
  - `0` incorrect confident decisions across all 11 certification methods (`default`: `137`), `0` replay disagreements, `exact == symbolic` across all fixtures.
  - Matched-coverage vs uniform-prior `ec2` (profile-stratified 95% CI, profile-stratified paired sign-flip, deduplicated Holm–Bonferroni):
    - `ces_adaptive_exact`: **`-1.30`**, CI **`[-1.55, -0.95]`**, `52W/65T/5L`, `n=122` (`4` dropped), **`holm_p = 0.0017`**, mean bytes `630 → 432` (`-31.4%`), coverage `85.7% vs 84.1%`.
    - `exact_partial`: **`-1.07`**, CI **`[-1.35, -0.70]`**, `52W/58T/12L`, `n=122` (`4` dropped), **`holm_p = 0.0017`**.
    - `exact`: **`-1.23`**, CI **`[-1.96, -1.05]`**, `46W/39T/9L`, `n=94` (`32` dropped), **`holm_p = 0.0017`**.
    - `independent`: **`-0.65`**, CI **`[-0.92, -0.32]`**, `42W/66T/14L`, `n=122`, **`holm_p = 0.0030`**.
    - `ces_adaptive`: **`-0.62`**, CI **`[-0.83, -0.40]`**, `27W/96T/2L`, `n=125`, **`holm_p = 0.0017`**.
    - `greedy` (`-0.07`, `holm_p = 0.8723`) and `blind` (`+0.13`, `holm_p = 0.8723`) did not significantly differ from `ec2`.
  - **Asymmetric Safe-VoI ablation + exact Bayesian adaptive-DP oracle (`prior=0.85`, 36 trials/regime, `0` incorrect everywhere)**:
    - `p=0.90` (strongly calibrated): `ec2=4.00`, **`safe_voi=3.06`**, `DP=2.72` (**1.12× DP**, `-23.6%` vs `ec2`).
    - `p=0.75` (calibrated): `ec2=4.00`, **`safe_voi=3.44`**, `DP=3.53` (**0.98× DP**).
    - `p=0.50` (neutral): `ec2=4.00`, `safe_voi=4.11`, `DP=4.00` (**1.03× DP**).
    - `p=0.25` (mild shift): `ec2=4.00`, `safe_voi=4.17`, `DP=3.53` (**1.18× DP**).
    - `p=0.10` (severe shift): `ec2=4.00`, `safe_voi=4.44`, `DP=2.72` (**1.63× DP**; cost penalty disclosed, still `0` unsoundness).
- **Warmed-up symbolic stress v3 (`results-symbolic-stress-v3/summary.json`)**:
  - `num_vars=4`: **`25.02 ms`**, `41,559 bytes` (eliminated cold-start spike of `473.57 ms` / `5.3 MB` in v2).
  - `num_vars=12 / 32 items / 4,096 worlds`: **`154.65 ms`** (`32` iters, `81,735 bytes`, **6.25× faster** than v1's `965.99 ms`).
  - Non-homogeneous `24` events (`if`/`floor_div`/`ceil_div`): **`12.97 ms`**. Contradiction: `INCONSISTENT` in **`2.35 ms`**.
- **Storage benchmark (`results-storage-bench/summary.json`, SQLite WAL + live MongoDB `8.0.17`)**:
  - **SQLite WAL pooled:** **`3.63×`** (100 dec), **`4.29×`** (500), **`5.27×`** (1,000), **`5.39×`** (2,500), **`5.88×`** (5,000 dec / 15,000 dep rows, `7.685 vs 45.218 ms`, `17,468–20,373 docs/s`).
  - **MongoDB `8.0.17` (`measured`):** **`1.99×`** (100 dec), **`2.47×`** (500), **`2.77×`** (1,000), **`3.76×`** (2,500 dec, `5.019 vs 18.888 ms`), **`2.87×`** (5,000 dec / 15,000 dep rows, `17.946 vs 51.517 ms`, `4,201–4,539 docs/s`).

## Remaining scope boundaries

- **Git revision metadata:** No `.git` repository in workspace.
- **Real-world production traces:** Evaluation uses local synthetic workloads only.

## Final verdict

**B — Defensible empirical research contribution with qualified originality** *(live MongoDB `8.0.17` + Z3 runtime gates passed with **60/60 tests, 0 skipped**; synthetic workloads only).* See [FINAL_SCIENTIFIC_VERDICT.md](FINAL_SCIENTIFIC_VERDICT.md) and [FINAL_TECHNICAL_AUDIT.md](FINAL_TECHNICAL_AUDIT.md).
