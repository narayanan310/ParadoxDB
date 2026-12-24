# ParadoxDB — Final Technical Audit & F1–F13 Register

The [24 December corrective audit](ParadoxDB_Corrective_Audit.md) supersedes the
verification and readiness conclusions below. This file records the preceding
audit and its historical measurements.

## Scope and revision

Workspace: `~/Desktop/Nosql` (no `.git` metadata present).
Environment: macOS 27.3.1 (arm64, Apple Silicon), Python 3.11.15 (`.venv`), Node 22.21.1, `fastapi==0.133.1`, `pydantic==2.13.5`, `uvicorn==0.53.0`, `jsonschema==4.26.0`, `httpx==0.28.1`, `pymongo==4.16.0`, `z3-solver==4.15.4.0`, `hypothesis==6.151.10`, `pytest==9.0.2`, `matplotlib==3.10.8`.

## Closed findings register (F1–F13)

| ID | Confirmed status | Severity | Resolution | Regression test | Verification evidence |
|---|---|---|---|---|---|
| F1 | Confirmed | High | Separated raw user-input limits (`MAX_EXPRESSION_DEPTH=64`, `MAX_INPUT_NODES=2048`) from compiled AST limit (`MAX_INTERNAL_DEPTH=256`); converted `kind()`, `bind()`, and `evaluate()` (Python & Z3) to iterative traversal | `test_expanded_depth_and_iterative_evaluation`, `test_expression_depth_and_contract_name_safety` | Passed in `pytest` (40 passed, 1 skipped) |
| F2 | Confirmed | High | Corrected misattributed `ec2-favored` claim: raw CSV shows `ec2` and `ces_adaptive` tied `2.67` vs `2.67` (0W/6T/0L) on `ec2-favored`, while `-0.08` (2W/22T/0L) came from `independent-multi` seeds `109` & `117`. Added automated `per_profile_paired` computation to `benchmarks/run.py` | `test_optimizer_status_contract_and_profile_stats` | Verified directly against `results-z3-stress/raw/measurements.csv` and `results-mixed-z3/processed/summary.json` |
| F3 | Confirmed | Medium | Preserved historical `warehouse`, `joint`, and `stress` artifacts unchanged; added unbiased `mixed` suite (`--start-seed 500 --seeds 36`, 6 balanced profiles including `joint-favored`, `break-even`, `independent-favored`, `competing-prereq`, `partial-budget`, `adaptive-early`) with no guaranteed winner | `test_optimizer_status_contract_and_profile_stats` | `results-mixed-z3/processed/summary.json` (504 runs, 0 incorrect, 0/36 symbolic mismatches) |
| F4 | Confirmed | High | Reconciled verdict, latency, and novelty framing across `FINAL_SCIENTIFIC_VERDICT.md`, `PROJECT_STATUS.md`, `docs/evaluation.md`, `docs/related_work.md`, and `README.md` | Manual cross-check | All 5 documents state the exact same qualified verdict and bounded claims |
| F5 | Confirmed | Low | Removed 3 unused MongoDB `snapshot_id` indexes (`evidence_revisions`, `evidence_quarantine`, `replay_logs`); kept actively queried `replicas.scenario` and `edge_log.replica_id` | Code grep verified zero query sites | [storage.py](backend/storage.py) |
| F6 | Confirmed | High | Added offline `children()`/cycle checks in `append()`; kept `set_online()` offline on partial failure with idempotent recovery; recomputed `candidate_evidence` dynamically for cached `AMBIGUOUS` decisions; deduplicated `UNKNOWN` records by `(context, reason)` | `test_durability_candidate_refresh_and_unknown_dedup`, `test_storage_and_service_hardening` | Passed in `pytest` |
| F7 | Confirmed | Medium | Narrowed `c.lock` scope in `certify()` and `plan()` so pure SMT/DFS execution runs outside the lock using immutable context copies, then reacquires `c.lock` to persist idempotently | `test_benchmarks_env_and_concurrent_access` | Passed in `pytest` (6-thread concurrent read/write) |
| F8 | Confirmed | Medium | Extracted shared `apply_fault()` helper reused by both `RemoteEvidence` and `create_evidence_app()`; reported canonical bytes consistently; allowed `HttpRemoteEvidence` without `private_store`; wired `PARADOX_REMOTE_URL` in `create_app()` | `test_http_remote_evidence_transport` (now covers `200`, `404`, `503`, `206`, `malformed`, `corrupt`, `stale`, `invalid_domain`, in-domain `conflict`, timeout, restart) | Passed over real loopback TCP |
| F9 | Confirmed | Medium | Standardized optimizer return contract across all planners (`optimal`, `sufficient`, `full_vector_resolvable`, `has_partial_solution`, `termination_reason`) and extracted shared `_build_bitmask_problem()` helper | `test_optimizer_status_contract_and_profile_stats` | Passed in `pytest` |
| F10 | Confirmed | Medium | Added `benchmarks/symbolic_stress.py` testing equal-cost coupled-cover DAGs (`12–32` items, `16–4,096` implicit worlds), non-homogeneous multi-entity `if`/`floor_div`/`ceil_div`, and in-domain contradiction; retained `1 << i` tie-breaking with measured overhead disclosed honestly | `benchmarks.symbolic_stress` | `results-symbolic-stress/summary.json`: exact agreement on tractable cases; 15–92 iterations, `173.88 ms` at 6 vars vs `4.58 ms` exact; `965.99 ms` at 12 vars / 32 items |
| F11 | Confirmed | Low–Med | Scoped `validate_event_schema()` by `(domain, version, semantic_contract_id)` and rejected ambiguous duplicate schemas; added positive-int validation on `Plan.weights` and `timeout_ms` on `Acquire` | `test_schema_contract_scoping_and_ambiguity`, `test_request_validation_weights_and_acquire_timeout` | Passed in `pytest` |
| F12 | Confirmed (non-Mongo parts fixed) | Medium | Replaced dual `pytest`+`unittest` CI with single `pytest -v -rs` gate failing on any skip; added `docker compose config`, `--suite mixed`, `benchmarks.scale`, and plot smoke tests; expanded `HypothesisAgreement` (multi-entity mixed ops + dependency DAG `exact_partial`) and `MongoTest` | `test_property.py` (3 Hypothesis suites), `.github/workflows/ci.yml` | `pytest`: **40 passed, 1 skipped** (`MongoTest` only) |
| F13 | Externally blocked | High | Docker Desktop daemon is not running (`unix://~/.docker/run/docker.sock`) and `mongod` is absent locally. Not marked passed | Expanded `MongoTest` ready in `tests/test_core.py` | Blocked; remediation commands recorded in `PROJECT_STATUS.md` |

## Remaining documented limitations

- **MongoDB live runtime gate (F13):** Blocked locally until Docker Desktop is started.
- **No `.git` metadata:** Workspace has no repository revision hash.
- **SQLite scaling:** `SQLite.list()` still scans and decodes its bucket in Python (documented; adequate for offline development fixtures).
- **Single-coordinator prototype:** Multi-coordinator consensus, mTLS/auth, Byzantine sources, and noncommutative merges remain out of scope.
- **Symbolic `exact_partial`:** Partial-coverage exact planning uses the explicit finite representation (`limit=1024`); no symbolic `exact_partial` exists.
