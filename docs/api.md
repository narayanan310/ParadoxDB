# API

JSON request schemas are available through `/docs` and `/openapi.json`. Domain errors return a machine-readable error category and message. Payload validation errors include field paths.

| Workflow | Endpoints |
|---|---|
| Discovery | `GET /health`, `GET /domains`, `GET /schemas`, `GET /contracts` |
| Registries | `POST /schemas`, `POST /contracts` |
| Replica simulation | `POST /simulator/scenarios`, `GET /replicas?scenario=…`, `POST /replicas` |
| Edge operations | `POST /replicas/{id}/operations`, `POST /replicas/{id}/disconnect`, `POST /replicas/{id}/reconnect?reverse=true` |
| Delivery | `POST /events`, `GET /events?scenario=…`, `GET /events/{id}` |
| Snapshot | `POST /snapshots`, `GET /snapshots/{id}`, `GET /snapshots/{id}/model` |
| Decision | `POST /decisions/certify`, `POST /decisions/recertify`, `POST /decisions/bounds`, `GET /decisions/{id}` |
| Evidence | `GET /evidence/catalog?snapshot_id=…`, `POST /evidence/catalog`, `POST /evidence/plan`, `POST /evidence/session/step`, `POST /evidence/acquire`, `GET /evidence/quarantine?snapshot_id=…` |
| Replay | `POST /replay`, `GET /provenance/{decision_id}` |
| Measurement | `GET /metrics?scenario=…&snapshot_id=…`, `GET /benchmarks` |

The seven-unit eligibility expression is `[">=", "sellable", 7]`. To certify it, submit a snapshot ID, a decision ID and the expression. Supply the same snapshot ID and a list of decision expressions to `/evidence/plan`. Supported planner algorithms are `exact`, `exact_partial` (with optional positive integer `weights`), `greedy`, `symbolic` (Z3 only), `symbolic_partial` (Z3 only), `ces_adaptive`, `ces_adaptive_exact`, `ec2`, and `blind`. `/evidence/session/step` accepts `ces_adaptive_exact`, `ces_adaptive`, `ec2`, and `symbolic_partial` (Z3 only, bypassing finite world/item caps). Pass the plan's `selected` list and `evidence_revision` to acquisition as `selected` and `revision_id` (`/evidence/plan` also accepts optional `revision_id`). A stale revision returns 422. Symbolic planners report `iterations_limit: 150` and `null` for unenforced finite caps (`world_limit`, `pair_limit`, `max_items`).

`/simulator/scenarios` accepts `domain` (`warehouse` or `fintech`) and `fault` values `partial`, `stale`, `corrupt`, `invalid_domain`, `malformed`, `conflict` (valid-domain contradiction with valid digest), `forged_payload` (recomputed SHA-256 with invalid HMAC), and `unavailable`.

Environment variables (see `.env.example`): `PARADOX_MONGO_URI`, `PARADOX_DATABASE`, `PARADOX_ENGINE`, `PARADOX_RESULTS_DIR`, `PARADOX_EVIDENCE_HMAC_KEY`, `PARADOX_CORS_ORIGINS`, `PARADOX_MAX_REQUEST_BYTES`, `PARADOX_REMOTE_URL`, `PARADOX_REMOTE_TIMEOUT_S`, and `PARADOX_REMOTE_ALLOWED_HOSTS`.

Registered `schema_versions` may include an optional `operations` map of JSON Schema Draft 2020-12 definitions used to structurally validate event payloads before semantic contract validation.

Replay defaults to evidence refinement. Use the acquisition receipt's `previous_revision` to look up original decisions. Use `mode: "original"` to reproduce an old context with its pinned evidence. Use `mode: "counterfactual"` with a target snapshot containing the same events and a revised contract. Use `mode: "new_snapshot"` for a changed event manifest in the same scenario. Alternate modes retain the original result history.

The catalog accepts public metadata and bundles. The simulator's private values are provisioned through the programmatic `RemoteEvidence` gateway and are absent from public metadata responses.
