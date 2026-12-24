# ParadoxDB Demo Guide

This guide walks through the full end-to-end demonstration workflow required for Gate D.

## Prerequisites

- **Full stack (MongoDB + Z3):** Docker Desktop running, then `docker compose up --build`.
- **Native offline mode (SQLite + finite or Z3):**
  ```sh
  ./scripts/setup.sh
  PARADOX_ENGINE=finite ./scripts/start.sh   # or PARADOX_ENGINE=z3
  ```
- Open the [dashboard](http://127.0.0.1:8000/) or [API docs](http://127.0.0.1:8000/docs).

## Terminal demo (fastest check)

```sh
.venv/bin/python -m backend.demo --in-memory --engine finite
# With Z3 installed:
.venv/bin/python -m backend.demo --in-memory --engine z3
# With MongoDB running:
PARADOX_MONGO_URI=mongodb://127.0.0.1:27017 .venv/bin/python -m backend.demo --engine z3
```

Expected output confirms:
- Decisions for 5, 7, and 9 units are `CERTIFIED_TRUE`, `AMBIGUOUS`, and `CERTIFIED_FALSE`.
- Exact plan selects `["scanner-index", "removal-receipt"]` at modeled cost `3`.
- Selective replay transitions the 7-unit decision to `CERTIFIED_TRUE`.

## Interactive dashboard walkthrough

1. **Legacy offline operation & causal ingestion (`Replica Simulator`)**
   - Disconnect the `legacy` replica (Schema V1).
   - Emit a legacy `remove` update (e.g., `2` units). It queues locally as `OFFLINE`.
   - Reconnect with reverse delivery (`reconnect?reverse=true`) to exercise pending-event buffering and causal closure.
   - Click **Capture snapshot** to pin a new immutable event manifest.

2. **Semantic ambiguity & multiple legal interpretations (`Decision Lab`)**
   - Reset to **Baseline scenario** (8 sellable, 2 damaged; V1 removes 2 items without category).
   - Observe the three decisions: `5 units` (`Certified true`), `7 units` (`Ambiguous`), and `9 units` (`Certified false`).
   - Click `7 units` to inspect the two solver witnesses: **6 sellable / 2 damaged** (ineligible) vs **8 sellable / 0 damaged** (eligible).
   - Expand **Symbolic constraints** to inspect the compiled additive model.

3. **Dependency-aware evidence selection (`Decision Lab` / `Evidence & Replay`)**
   - Compare **CES-Exact**, **CES-Exact (partial)**, **CES-Greedy**, **CES-Symbolic** (requires Z3), and **Dependency-blind**.
   - Confirm `scanner-index` (cost 1) + `removal-receipt` (cost 2) = `3` units beats `inventory-export` (cost 8) and ignores `warehouse-log` (cost 4).

4. **Acquisition, recertification & selective replay (`Evidence & Replay`)**
   - Click **Acquire & recertify**.
   - Observe accepted records, actual serialized bytes, simulated latency, and selective replay showing `7 units: Ambiguous → Certified true` without re-evaluating certified decisions.
   - Click a decision under **Decision provenance** to inspect its revision history and dependency tokens.

5. **Fault modes (header dropdown + `Reset demo`)**
   - **Scanner offline**: `UNRESOLVABLE` plan; preserves ambiguity without fake certainty.
   - **Interrupted transfer**: commits `scanner-index` (causally valid prefix) and marks `removal-receipt` failed (`PARTIAL`).
   - **Stale receipt**: rejected for mismatched `snapshot_id` and quarantined.
   - **Corrupted digest**: rejected for SHA-256 mismatch and quarantined.
   - **Invalid domain**: rejected because value lies outside declared outcome domain.
   - **Malformed payload**: non-object payload rejected and quarantined.
   - **Conflicting receipt (in-domain)**: carries a valid-domain contradictory value (`0` vs `1`) with a valid digest; when anchored by `inventory-export` (e.g., via `POST /evidence/acquire`), triggers `INCONSISTENT` and quarantines the contradiction without altering accepted state.

6. **Experimental comparison (`Benchmarks`)**
   - Displays `results/processed/summary.json` (or `PARADOX_RESULTS_DIR` when set, e.g., `results-joint` or `results-stress`).
   - Compare coverage, mean modeled cost, mean bytes, median/P95 latency, and incorrect confident decisions (`default` vs certification-based methods).

## Reproduce benchmarks and figures

```sh
.venv/bin/python -m benchmarks.run --engine finite --suite warehouse --seeds 24 --output results
.venv/bin/python -m benchmarks.run --engine finite --suite joint --seeds 24 --output results-joint
.venv/bin/python -m benchmarks.run --engine finite --suite stress --seeds 24 --output results-stress
.venv/bin/python -m benchmarks.plot --output results
.venv/bin/python -m benchmarks.plot --output results-joint
.venv/bin/python -m benchmarks.plot --output results-stress
```


For a separate HTTP evidence source, follow [HTTP evidence mode](docs/api.md#http-evidence-mode).
For current local and blocked integration gates, see the [corrective audit](ParadoxDB_Corrective_Audit.md).
