# Project status

## Implemented

- Versioned warehouse contract DSL, immutable ingestion, causal event graph, durable outbox and snapshot manifests.
- MongoDB/PyMongo coordinator adapter, private evidence database, SQLite offline adapter and in-memory test adapter.
- Z3 certification and counterexamples, bounded finite reasoning, CES-Exact, CES-Greedy and the Z3 counterexample-guided optimization extension.
- Evidence availability and fault simulation, ordered acquisition, validation, quarantine, revision checks, provenance and replay modes.
- FastAPI, React/TypeScript dashboard, limited-scope Docker Compose stack, seeded benchmarks with raw and summarized measurements, and related-work assessment.

## Verified in this workspace

- Warehouse vertical slice passed using finite reasoning and both durable SQLite and the in-memory store.
- The automated suite discovered 24 tests. 21 passed and 3 were skipped. Those skips cover the real MongoDB integration, native Z3 comparison and Hypothesis.
- TypeScript/Vite build, Compose configuration parse and in-process FastAPI integration passed. A DOM smoke test of the built React bundle exercised the real FastAPI handlers through an in-process transport.
- The 24-seed benchmark recorded 240 method runs. Greedy averaged 12.25 cost units at 94.57% coverage. The dependency-blind baseline averaged 17.42, eager averaged 34.67, and adaptive EC2 averaged 11.71 at the same coverage. No certification-based method gave an incorrect confident decision. A separate run measured compilation and certification up to 1,024 events and confirmed fail-closed handling above the finite assignment cap. See [evaluation](docs/evaluation.md).

## Remaining verification

Docker Desktop's daemon was unavailable. The shell was unable to resolve PyPI, and its socket and Chromium launch restrictions prevented normal browser serving. The MongoDB, native Z3, and Hypothesis runs require a standard local terminal with the dependencies available. The plot script requires Matplotlib. The checked-in experiments use finite reasoning and synthetic warehouse fixtures. Scale and publication-level claims remain open.

Once the research stack is available, run `./scripts/setup.sh`, `docker compose up -d mongo`, and `PARADOX_TEST_MONGO_URI=mongodb://127.0.0.1:27017 PARADOX_ENGINE=z3 PARADOX_RESULTS_DIR=results-z3 ./scripts/reproduce.sh`.
