# Coordinator records

| Collection | Identity and indexes | Contents |
|---|---|---|
| `schema_versions` | Schema ID | Immutable JSON Schema, contract mapping and content hash |
| `semantic_contracts` | Contract ID | Domain version, ordered rules, base fields, invariants and hash |
| `events` | Event ID, unique replica/sequence, scenario and parent indexes | Immutable operation, payload, version, logical sequence and parents |
| `replicas` | Replica ID | Scenario, schema version and connectivity |
| `edge_log` | Replica/event ID | Durable operation outbox |
| `snapshots` | Content digest, scenario index | Entity scope, event manifest and ordered hashes, causal frontier, pinned contract and completeness |
| `evidence_catalog` | Snapshot/evidence ID, snapshot index | Public observation function, finite outcomes, source, prerequisites and costs |
| `acquired_evidence` | Snapshot/evidence ID, snapshot index | Verified remote payload and integrity metadata |
| `evidence_revisions` | Content digest | Immutable accepted observations per snapshot |
| `evidence_quarantine` | Random ID, `snapshot_id` index | Rejected payload and reason |
| `decisions` | Result digest, `(snapshot_id, decision_id)`, `(snapshot_id, evidence_revision)`, and `decision_id` indexes | Expression, version, snapshot and evidence revision, solver outcome and witnesses |
| `decision_dependencies` | Dependency digest, `(snapshot_id, token)` and `decision_id` indexes | Inverted index for data, contracts and variables |
| `acquisition_logs`, `replay_logs` | Random ID | Transfer attempts, accepted evidence, outcome and replay history |

MongoDB uses the document ID as `_id`. Separate databases hold public coordinator records and private remote payloads. SQLite's records table uses a composite key of collection and record ID, backed by secondary index tables (`dep_index` and `decision_rev_index`) kept consistent on both `insert()` and `save()`. The in-memory adapter exercises the same record interface.

The DSL uses JSON operator arrays. Field aliases and arithmetic express renaming and aggregation. Category-dependent deltas express splitting, enum mapping and missing fields. `floor_div` and `ceil_div` express integer unit conversions with explicit rounding and a positive constant divisor. Multiplication requires one literal integer. Unknown names, unapproved operators, malformed payloads and conflicting IDs are rejected.
