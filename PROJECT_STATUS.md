# Project status

ParadoxDB is a working single-coordinator NoSQL prototype. The corrected source
and the [technical audit](ParadoxDB_Corrective_Audit.md) cover versioned events,
causal snapshots, finite and Z3 certification, prerequisite-aware evidence
planning, acquisition, audited replay, and the React dashboard. MongoDB remains
the intended coordinator store. SQLite provides a durable local runtime.

## Corrective validation

- The full local pytest invocation reports **47 passed and 2 skipped**. The
  skipped tests require a live MongoDB server and a TCP loopback socket. A
  separate ASGI test exercises the HTTP client and source without binding TCP.
- Native-Z3/SQLite and finite/in-memory warehouse demos pass. The seven-unit
  decision resolves after acquiring the index and receipt for 3 modeled units.
- TypeScript, the Vite build, dashboard serving, and Docker Compose configuration
  validation pass. Full browser interaction was outside this run.
- The crossed `mixed-balanced` Z3 run records **504 method runs on 36 fixtures**.
  Exact and symbolic outputs agree on all 36. All 84 capped method runs stay
  within budget and all 361 replay comparisons agree.
- On 35 fixtures with the same answered decisions, CES-Adaptive-Exact spends
  **1.37 fewer modeled cost units** than the EC2-style comparator on average
  (paired bootstrap interval −1.89 to −0.89). The matched fixture byte averages
  are 320 versus 548. This is an empirical result on designed synthetic workloads.

## Pending verification

Docker Desktop is installed but its daemon socket is unavailable. The current
sandbox also denies TCP loopback binding. Run the CI-equivalent pytest gate in
an environment with a working local MongoDB daemon and loopback access.

```sh
npm --prefix frontend run build
docker compose up -d mongo
PARADOX_REQUIRE_INTEGRATIONS=1 PARADOX_TEST_MONGO_URI=mongodb://127.0.0.1:27017 .venv/bin/python -m pytest -v -rs
PARADOX_MONGO_URI=mongodb://127.0.0.1:27017 .venv/bin/python -m backend.demo --engine z3
```

See the [evaluation](docs/evaluation.md) and [scientific verdict](FINAL_SCIENTIFIC_VERDICT.md)
for historical and follow-up results, scope, and research readiness.
