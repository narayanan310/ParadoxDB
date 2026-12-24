# API

JSON request schemas are available through `/docs` and `/openapi.json`. Domain errors return a machine-readable error category and message. Payload validation errors include field paths.

| Workflow | Endpoints |
|---|---|
| Discovery | `GET /health`, `GET /schemas`, `GET /contracts` |
| Registries | `POST /schemas`, `POST /contracts` |
| Replica simulation | `POST /simulator/scenarios`, `GET /replicas?scenario=…`, `POST /replicas` |
| Edge operations | `POST /replicas/{id}/operations`, `POST /replicas/{id}/disconnect`, `POST /replicas/{id}/reconnect?reverse=true` |
| Delivery | `POST /events`, `GET /events?scenario=…`, `GET /events/{id}` |
| Snapshot | `POST /snapshots`, `GET /snapshots/{id}`, `GET /snapshots/{id}/model` |
| Decision | `POST /decisions/certify`, `POST /decisions/recertify`, `GET /decisions/{id}` |
| Evidence | `GET /evidence/catalog?snapshot_id=…`, `POST /evidence/catalog`, `POST /evidence/plan`, `POST /evidence/acquire` |
| Replay | `POST /replay`, `GET /provenance/{decision_id}` |
| Measurement | `GET /metrics?scenario=…&snapshot_id=…`, `GET /benchmarks` |

The seven-unit eligibility expression is `[">=", "sellable", 7]`. To certify it, submit a snapshot ID, a decision ID and the expression. Supply the same snapshot ID and a list of decision expressions to `/evidence/plan`. Pass the plan's `selected` list and `evidence_revision` to acquisition as `selected` and `revision_id`. A stale revision returns 422.

Replay defaults to evidence refinement. Use the acquisition receipt's `previous_revision` to look up original decisions. Use `mode: "original"` to reproduce an old context with its pinned evidence. Use `mode: "counterfactual"` with a target snapshot containing the same events and a revised contract. Use `mode: "new_snapshot"` for a changed event manifest in the same scenario. Alternate modes retain the original result history.

The catalog accepts public metadata and bundles. The simulator's private values are provisioned through the programmatic `RemoteEvidence` gateway and are absent from public metadata responses.
