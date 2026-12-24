# ParadoxDB corrective audit

24 December 2026

## Verdict

**The corrected source is ready for a local demonstration. The live MongoDB and TCP integration gates remain open.** The application passed the native Z3 warehouse demo with SQLite, the finite in-memory demo, the dashboard build and serving test, and targeted regression checks. The empirical result remains provisional and applies to controlled synthetic workloads.

GitHub `main` was at [`19db198`](https://github.com/narayanan310/ParadoxDB/commit/19db198b0731fd9d9ecd1d1e3e1c69e13bb4541b). The Desktop working copy contained later implementation, test, and result files and had no Git metadata. Its checked source tree was `4a7e3cfd8682d2cbc8cb6cd8a5cab5aa6fb7d990`. The corrections are based on that newer local tree. The writable project copy is under `CNS/Nosql/ParadoxDB`.

## Findings register

| Finding | Severity | Confirmed issue and resolution | Verification |
|---|---|---|---|
| **F1 · Expressions** | High | An empty array could reach substitution and raise an indexing exception. Certification fingerprinted a request before applying the raw depth bound. Structural checks now run before either path can fail, and compiled expressions have a separate node bound. | Empty and deep input API regression, both solver oracles, and native Z3 scale and stress reruns |
| **F2 · Statistical attribution** | Medium | The preceding audit had already corrected the historical stress-profile attribution. The follow-up now pairs identical answered decisions. Equal counts could previously pair different answers. Summaries also handle absent profile methods. | Matched-decision regression, per-profile regression from the existing suite, and regenerated statistics |
| **F3 · Comparability** | High | The historical mixed experiment used one history size per profile. The follow-up crosses all six profiles with all six sizes using disjoint seeds. The report describes the deliberate cost constructions and data limits. | 36 crossed fixtures and 504 method runs |
| **F4 · Claimed budget experiment** | High | The historical `partial-budget` label covered missing evidence, and no method received a spending cap. The follow-up supplies the same hard cap to every method on each capped fixture and records weights and answer masks. Adaptive planning time is counted once. | Budget assertion in the runner and all-method regression. All 84 capped method runs stayed in budget. |
| **F5 · Storage paths and indexes** | Medium | Outbox reservation checks now query by replica/sequence, scenario, and parent. The MongoDB indexes follow those query paths. SQLite uses the collection filter in its existing child lookup. | Memory and SQLite behavior exercised locally. MongoDB index execution awaits a live server. |
| **F6 · Event durability and decisions** | High | Committed-only validation could miss cycles or clashes across queued offline operations. The combined graph now validates admissions and reservations. Online append writes one authoritative record. An optional replica-scoped request ID handles lost acknowledgments and resubmission. Cached evidence suggestions reflect current feasibility, and decision versions bind to one expression. | Outbox cycle, duplicate reservation, lost acknowledgment, reconnect recovery, immutable version, and stale-suggestion regressions |
| **F7 · Coordinator lock scope** | Medium | Evidence transport held the coordinator lock while awaiting a source response. Acquisition calls serialize separately and release the coordinator lock during transport and pure validation. | Blocking-source concurrency regression confirms an unrelated catalog read can complete during acquisition |
| **F8 · HTTP evidence source** | High | External mode opened a private store, demo seeding could fail after modifying state, the route could lose legal slash-containing IDs, and the byte counter discarded error-body bytes. External mode now opens only the coordinator store. A separate source factory and seed-only command support provisioning. The client reports body bytes, bounds reads, honors the acquisition timeout, and distinguishes source timeout. | ASGI client-to-source regression verifies provisioning isolation, slash IDs, byte accounting, and acquisition. Genuine TCP blocked locally. |
| **F9 · Optimizer results** | Medium | The planner represented both a proven optimum and an infeasibility proof with the legacy `optimal` flag. The added fields expose those outcomes explicitly. Phase timers use the remaining deadline and greedy stops state their heuristic nature. | Exact and partial exhaustive oracles, timeout and status regressions, and 36 exact/symbolic matches |
| **F10 · Symbolic evidence** | Medium | Larger homogeneous histories are insufficient evidence for general scalability. Re-ran coupled equal-cost and non-homogeneous stress cases. The existing deterministic tie-break remains in use. | Five symbolic cover cases proved optimal, and both tractable exact comparisons agreed. The largest tested case used a 32-item catalog and 12 variables with 92 iterations. |
| **F11 · Schema and evidence admission** | High | Duplicate schema registrations could make a previously usable contract ambiguous. Registration now rejects the duplicate, allows a contract to require an operation schema, and resolves schema references locally. New evidence catalogs must cover every observation outcome in the unrefined snapshot. | Schema policy and reference regressions, malformed input tests, and domain checks with finite and native Z3 |
| **F12 · CI and dashboard** | High | CI required zero skips before its own job had built the dashboard. It now builds before running pytest and checks skip results through pytest. The dashboard loads availability for the active snapshot, clears stale provenance, and disables optimizer changes during an outstanding action. | Production frontend build and serving test passed. The mandatory skip gate failed as expected on a deliberately invoked blocked TCP check. Hosted CI and an interactive browser rerun are pending. |
| **F13 · MongoDB** | Release gate | The MongoDB integration test now exercises direct unique-index rejection, outbox recovery through coordinator restart, and the existing decision and quarantine persistence path. Both local Docker daemon sockets were unavailable and `mongod` was absent. | Test present. Genuine MongoDB execution and database-process restart remain unverified. |

## Reproduced results

| Check | Result |
|---|---|
| Automated suite | 47 passed, 2 skipped, and 20 passing pytest subtests |
| Skipped checks | MongoDB integration needs a running MongoDB server. TCP integration needs loopback socket binding, which this sandbox denied. |
| Warehouse workflow | Both SQLite/native Z3 and in-memory/finite returned true, ambiguous, and false for 5, 7, and 9 units. The index and receipt resolved the seven-unit decision at cost 3. |
| Frontend | TypeScript, Vite build, and in-process dashboard serving passed. |
| Container configuration | Docker Compose configuration validation passed. |
| Historical mixed suite | A separate rerun reproduced all 504 original rows on the 13 compared non-timing fields, including cost, acquired bytes, coverage, and correctness. |
| Crossed follow-up | 504 runs, 84 under hard caps, 361 executed replay comparisons with zero disagreements, and 36/36 exact/symbolic matches in cost, status, and answered decisions. |
| Native symbolic checks | Solver binding 4.15.4 was active. The native engine returned `AMBIGUOUS` at 1,024 events and 16 latent variables. |

## Scientific result

| Planner | Overall mean modeled cost | Overall coverage | Weighted coverage |
|---|---:|---:|---:|
| EC2-style adaptive comparator | 7.56 | 87.88% | 88.95% |
| CES-Adaptive | 6.89 | 87.88% | 88.95% |
| CES-Adaptive-Exact | 6.28 | 89.39% | 91.28% |
| Independent exact | 7.72 | 89.39% | 91.28% |
| Fixed exact | 6.61 | 81.82% | 81.98% |
| Fixed exact-partial | 7.11 | 89.39% | 91.28% |
| Symbolic | 6.61 | 81.82% | 81.98% |

On **35 fixtures with identical answered decisions**, CES-Adaptive-Exact spent
**1.37 fewer modeled cost units** than the uniform-prior EC2-style comparator
(95% paired bootstrap interval −1.89 to −0.89, 20 wins, 14 ties, one loss).
Matched mean serialized bytes were 320.09 versus 547.60. On seed 804, with a
budget of 4, CES-Adaptive-Exact answered one additional decision. The same
experiment observed 38 incorrect confident decisions from the deterministic
default and zero from the certification-based policies.

These fixtures establish performance under the tested synthetic regimes.
Their costs were constructed, six capped fixtures also had missing evidence,
and the comparator uses a uniform prior. The results support a bounded
empirical claim. A tuned adaptive oracle, production traces, and end-to-end
disk or network throughput remain open. The adaptive-exact policy solves a
fixed problem at each step, then replans after observing evidence.

## Reproduce the audit

From the corrected project directory:

```sh
./scripts/setup.sh
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m backend.demo --in-memory --engine finite
.venv/bin/python -m backend.demo --engine z3
.venv/bin/python -m benchmarks.run --engine z3 --suite mixed-balanced --start-seed 800 --seeds 36 --output results-audit-rerun
.venv/bin/python -m benchmarks.plot --output results-audit-rerun
.venv/bin/python -m benchmarks.symbolic_stress --output results-symbolic-rerun
```

On a host with TCP loopback and a working Docker daemon:

```sh
docker compose up -d mongo
PARADOX_REQUIRE_INTEGRATIONS=1 PARADOX_TEST_MONGO_URI=mongodb://127.0.0.1:27017 .venv/bin/python -m pytest -v -rs
PARADOX_MONGO_URI=mongodb://127.0.0.1:27017 .venv/bin/python -m backend.demo --engine z3
```

The corrected package includes the [evaluation](docs/evaluation.md), the
[formal model](docs/formal_model.md), the [live HTTP mode instructions](docs/api.md#http-evidence-mode),
and the [generated follow-up summary](results-mixed-balanced-z3/processed/summary.json).
