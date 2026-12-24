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

The seven-unit eligibility expression is `[">=", "sellable", 7]`. To certify it, submit a snapshot ID, a decision ID and the expression. Supply the same snapshot ID and a list of decision expressions to `/evidence/plan`. Supported planner algorithms are `exact`, `exact_partial` (with optional integer `weights` from 1 to 1,000,000 for guaranteed utility maximization), `greedy`, `symbolic` (Z3 only), and `blind`. Pass the plan's `selected` list and `evidence_revision` to acquisition as `selected` and `revision_id`. A stale revision returns 422.

`/simulator/scenarios` accepts `fault` values `partial`, `stale`, `corrupt`, `invalid_domain`, `malformed`, `conflict` (valid-domain contradiction with valid digest), and `unavailable`.

Registered `schema_versions` may include an optional `operations` map of JSON Schema Draft 2020-12 definitions used to structurally validate event payloads before semantic contract validation.

Replay defaults to evidence refinement. Use the acquisition receipt's `previous_revision` to look up original decisions. Use `mode: "original"` to reproduce an old context with its pinned evidence. Use `mode: "counterfactual"` with a target snapshot containing the same events and a revised contract. Use `mode: "new_snapshot"` for a changed event manifest in the same scenario. Alternate modes retain the original result history.

The catalog accepts public metadata and bundles. The simulator's private values are provisioned through the programmatic `RemoteEvidence` gateway and are absent from public metadata responses.


## Retry and result semantics

An append can specify a stable `request_id` scoped to the replica. Retrying an
append with the same request ID and operation returns the committed or queued
event without allocating another sequence. Use a separate request ID for each
intent. Committed events and queued offline events both reserve their IDs and
local sequences. A decision ID and version bind to the same expression across
snapshots. Submit a new version to change the expression.

The planner distinguishes `sufficient` for the full vector, `optimal_plan_found`
for a proven solution to its objective, and `infeasibility_proven` for full-vector
infeasibility under the given availability and budget. Exact-partial can prove
an optimal partial solution and full-vector infeasibility together. The
`termination_reason` separates proven results, incomplete contexts, heuristic
stops, and resource limits. The legacy `optimal` field is retained.

Acquisition `timeout_ms` governs the attempt, including source waits and solver
checks. Accepted prerequisites can persist when a later item fails. HTTP
`actual_bytes` counts response-body bytes read, including error responses, and
excludes transport headers. In-process transfers report simulated serialized
bytes. Unavailable sources incur no modeled acquisition cost.

Operation schemas are scoped by domain, version, and contract. Legacy contracts
can omit their validators. A contract can set `require_operation_schema` to
require one. Registered schemas can use local fragment references. Observation
domains are checked against the snapshot before any observations were acquired.

## HTTP evidence mode

Provision the demo once in a development directory and keep its generated
snapshot ID. Run the source and coordinator in separate terminals using the
same shell environment and the respective commands below.

```sh
export PARADOX_DATA=.paradox/http
mkdir -p "$PARADOX_DATA"
.venv/bin/python -m backend.demo --engine z3 --seed-only > "$PARADOX_DATA/fixture.json"
```

```sh
PARADOX_EVIDENCE_DB=.paradox/http/remote.sqlite3 .venv/bin/python -m uvicorn backend.remote_http:create_evidence_app_from_env --factory --host 127.0.0.1 --port 8001
```

```sh
PARADOX_DATA=.paradox/http PARADOX_REMOTE_URL=http://127.0.0.1:8001 PARADOX_ENGINE=z3 ./scripts/start.sh
```

Use the seeded snapshot ID from `.paradox/http/fixture.json` with the certification,
planning, acquisition, and replay endpoints in Swagger. In remote mode the
coordinator opens its public database and fetches values from the source.
Dashboard demo seeding requires an in-process source or a separate provisioning
step. The source API exposes reads, with private payloads provisioned locally on
the source side.
