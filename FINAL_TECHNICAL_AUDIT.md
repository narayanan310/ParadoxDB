# ParadoxDB — Final Technical Audit (Cycles N+1–N+5)

## Scope and revision

Workspace: `/Users/varshinisubramanian/Desktop/Nosql` (no `.git` metadata present).
Environment: macOS (arm64, Apple Silicon), Python `3.11.15` (`.venv`), Node `22`, `z3-solver==4.15.4.0`, `pymongo==4.16.0`, `hypothesis==6.151.10`, `pytest==9.0.2`, `fastapi==0.133.1`, `pydantic==2.13.5`.

## Cycle N+1–N+5 closed register

| Cycle | ID | Severity | Resolution | Verification evidence |
|---|---|---|---|---|
| N+1 | R4-lex | High | Removed `claimed` decision pinning in `symbolic_partial._lex_tie_break()` and returned winning model so `exact_partial == symbolic_partial` lexicographically; validated `budget < 0`; reported `world_limit`/`pair_limit`/`max_items=None` and `iterations_limit=150` on symbolic planners | `test_symbolic_partial_lex_tie_break_and_cap_metadata` passed |
| N+1 | R4-ec2 | Medium | Added `budget` enforcement to `ec2_step()`, `adaptive_step("ec2")`, and `plan("ec2")` | `test_ec2_budget_and_invalid_domain_hmac_and_url_ssrf` passed |
| N+1 | R2-http | High | Expanded `UNBILLABLE_ERRORS` to HTTP `429`/`500`/`502`/`503`/`504` and `redirect rejected`; rejected `3xx` redirects; quarantined `HTTP 200 null` / non-dict JSON; returned `FAILED` on zero-progress failure (preserving `PARTIAL` for committed prefixes); propagated per-call `timeout_ms`; fixed port-0 TOCTOU via `sockets=[sock]`; added store lock in `create_evidence_app()` | `test_ec2_budget_and_invalid_domain_hmac_and_url_ssrf` + unsandboxed `test_http_remote_evidence_transport` passed |
| N+1 | R2-hmac | Medium | Excluded `signature` alongside `integrity` in `apply_fault("invalid_domain")`; verified domain error without HMAC and `signature_invalid` with HMAC | `test_ec2_budget_and_invalid_domain_hmac_and_url_ssrf` passed |
| N+1 | R2-lock | High | Pinned `revision_id=after["revision_id"]` in `replay()`'s `certify()` loop; moved `acquire()` Phase C concurrent-merge SMT validation outside `self.lock` with bounded retry (`3` attempts) and quarantine persistence | `test_concurrent_reads_during_slow_acquire_and_occ_conflict`, `test_concurrent_api_reads_during_slow_acquire` passed |
| N+1 | R5-url | High | Tightened `validate_remote_url()` to reject userinfo, query strings, link-local/metadata SSRF IPs (`169.254.0.0/16`, `fe80::/10`), and non-loopback hosts unless allowlisted via `PARADOX_REMOTE_ALLOWED_HOSTS` | `test_ec2_budget_and_invalid_domain_hmac_and_url_ssrf` passed |
| N+1 | R5-api | Medium | Converted `limit_body_size` to pure streaming ASGI middleware rejecting chunked bodies before full buffering; added `Limit` (`503`) and `RuntimeError` (`500`) handlers; added `revision_id` pinning on `/evidence/plan`; restored MongoDB `evidence_quarantine.snapshot_id` index | `test_strict_contract_schema_models_cors_and_body_cap` + full `pytest` passed |
| N+2 | R1-fact | High | Fixed `benchmarks/factorial.py`: enforced `budget` across all methods (`0` violations), stratified `paired_sign_flip_pvalue()`, deduplicated Holm–Bonferroni family, replaced degenerate symmetric Safe-VoI ablation with asymmetric-cost fixture + exact memoized Bayesian adaptive-DP oracle | `results-factorial-v2-z3/REPORT.md` (`126` fixtures, `1,512` runs, `0` violations, `0` incorrect) |
| N+2 | R4-sym | Low | Warmed up Z3 before `tracemalloc`/timing `num_vars=4` and updated stale `1 << i` docstring in `benchmarks/symbolic_stress.py`; made `benchmarks/plot.py` support both legacy and factorial schemas | `results-symbolic-stress-v3/summary.json` (`25.02 ms` at 4 vars; `154.65 ms` at 12 vars); `coverage-and-cost.png` generated |
| N+3 | R3-ui | Low–Med | Added `ces_adaptive` and `unavailable` dropdown options, non-adaptive fallback notice + `revision_id` in `stepAdaptive()`, and stratified CI / Holm / Safe-VoI tables in `Benchmarks` tab; replaced hardcoded `/tmp/paradox-fe-tests` with local `.test-build` | `npm --prefix frontend test` (`6/6`), `npm --prefix frontend run build` (`226.22 kB`) |
| N+4 | R5-ci | Medium | Updated `.github/workflows/ci.yml` (`frontend test`, `factorial`, `storage_bench`, `plot`, `docker build`), `Dockerfile` (`results-factorial-v2-z3`, `results-symbolic-stress-v3`), `.env.example` (all runtime env vars), and `/benchmarks` default dir preference | Verified file parity; `docker build` gated on CI / Docker daemon |
| N+5 | R5-doc | Medium | Synced `PROJECT_STATUS.md`, `FINAL_TECHNICAL_AUDIT.md`, `FINAL_SCIENTIFIC_VERDICT.md`, `README.md`, `docs/api.md`, `docs/algorithms.md`, `docs/evaluation.md`, `docs/data_model.md`, `docs/limitations.md`, and `DEMO_GUIDE.md` | Live MongoDB `8.0.17` + Z3 `pytest`: **61 passed, 0 skipped, 28 subtests passed (`2.79s`)**; `MONGO_DEMO=OK`; `results-storage-bench` MongoDB measured (`1.99×–3.76×`) |

## Remaining documented limitations

- **No `.git` metadata:** Workspace has no commit SHA history.
- **SQLite unindexed scans:** `SQLite.list()` still scans unindexed buckets in Python (indexed lookups used for `decision_dependencies` and `decisions_for_revision`).
- **Single-coordinator prototype:** No mTLS/bearer auth, multi-coordinator consensus, Byzantine sources, or real-world production traces.
