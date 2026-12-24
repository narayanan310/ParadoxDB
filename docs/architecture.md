# Architecture

```mermaid
flowchart TD
    A["Versioned edge operations"] --> B["Event ingestion and causal validation"]
    B --> C["MongoDB coordinator records"]
    C --> D["Snapshot and contract compiler"]
    D --> E["Decision certification"]
    E --> F["Evidence optimizer"]
    F --> G["Remote evidence interface"]
    G --> H["Validation and evidence revision"]
    H --> D
    H --> I["Provenance and selective replay"]
    E --> J["React dashboard"]
    I --> J
```

The coordinator pins a caller-declared bounded manifest and an immutable contract. It derives causal readiness from stored parents and takes the selected observations from a separate replica gateway. Planning reads public observation functions, dependencies, estimated bytes and costs. Remote values are read through the evidence gateway only when requested. The remote simulator records payloads in a separate SQLite file or MongoDB database (`RemoteEvidence`), and `backend/remote_http.py` provides an equivalent loopback HTTP source service (`create_evidence_app` / `HttpRemoteEvidence`) backed by an isolated store. Both enforce the same trust and access boundary behind the `fetch(snapshot_id, evidence_id)` interface.

Offline operations enter an append-only outbox, while online operations write directly to the immutable event collection. Both collections reserve event identities, causal relationships, and per-replica sequences. Reconnect can deliver the outbox in reverse to exercise pending events, then retry the same deliveries idempotently. Sources can be unavailable or return partial, stale, altered or conflicting responses. A request records the size of serialized response bytes and models time from configured latency and bandwidth.

The contract compiler expands state aliases and operation rules into finite-domain integer constraints. The Z3 engine checks satisfiability on a per-request context. The bounded Python solver and tests provide a small offline path. A successful evidence validation adds one immutable record at a time in prerequisite order. A revision identifies the full accepted evidence map for one snapshot.

The API is designed for a single coordinator process. A reentrant coordinator lock serializes state changes and snapshot hydration. Acquisition runs are serialized by a separate lock and release the coordinator lock while waiting on evidence transport or validating its constraints. MongoDB inserts and unique indexes enforce record-level durability. Evidence prerequisites commit before their dependents. Replay uses a conservative inverted index over symbolic variables and expands through constraints that could transmit a dependency. Evidence conflicts remain visible in quarantine and acquisition logs.

See [data model](data_model.md), [assumptions](assumptions.md), and [limitations](limitations.md).
