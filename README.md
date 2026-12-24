# ParadoxDB

**Decision-Aware Semantic Reconciliation and Cost-Optimized Evidence Acquisition in Evolving NoSQL Systems**

ParadoxDB is a local research middleware for versioned NoSQL events. It preserves multiple legal meanings of a lossy update, certifies decisions that agree across those meanings, and selects remote evidence for decisions whose answers can change.

The current [corrective audit](ParadoxDB_Corrective_Audit.md) records the verified fixes,
remaining integration gates, and the follow-up benchmark. The adaptive policies
are evaluated by the benchmark harness. The API and dashboard expose the fixed
planners.

## Run the MongoDB and Z3 stack

From the project directory, with Docker Desktop running:

```sh
docker compose up --build
```

Open the [dashboard](http://127.0.0.1:8000/) or [OpenAPI interface](http://127.0.0.1:8000/docs). The Docker Compose stack keeps MongoDB and the dashboard on the loopback interface and persists data in a named volume. Run `./scripts/stop.sh` to stop it.

## Run without Docker

Use Python 3.11+ and Node 22.12+ (Node 24 is used in the container build):

```sh
./scripts/setup.sh
./scripts/start.sh
```

The native launcher uses SQLite by default. Export `PARADOX_MONGO_URI` and `PARADOX_ENGINE=z3` to require MongoDB and Z3. To install only the dependencies for the finite, durable offline mode, run:

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
npm --prefix frontend ci
npm --prefix frontend run build
PARADOX_ENGINE=finite ./scripts/start.sh
```

Use `PARADOX_DATA` to set the offline data directory. Without it, the app writes to `.paradox/`.

## Demonstrate the warehouse flow

1. Open **Decision Lab**. The fixture begins with 8 sellable items and 2 damaged items. An offline V1 client removes two items from one category and reconnects.
2. Inspect the expected decisions. Five units are eligible across both interpretations. Seven units produce conflicting witnesses. Nine units are ineligible across both interpretations.
3. Select **Acquire & recertify**. The exact plan acquires the scanner index and removal receipt for 3 modeled cost units. The fixture receipt identifies damaged items, so the seven-unit decision certifies true.
4. Open **Evidence & Replay** to inspect the recorded revision. Choose **Scanner offline** and reset to see an unresolvable plan. Choose **Interrupted transfer** to see a causally valid partial acquisition.
5. In **Replica Simulator**, disconnect the legacy replica, emit an update and reconnect. Capture a new manifest to evaluate the new event history under a fresh snapshot.

A terminal demo prints the exact results, evidence plan and replay:

```sh
.venv/bin/python -m backend.demo --in-memory --engine finite
```

## Reproduce the evaluation

```sh
.venv/bin/python -m pytest -v -rs
.venv/bin/python -m benchmarks.run --engine z3 --suite mixed --start-seed 500 --seeds 36 --output results-mixed-z3
.venv/bin/python -m benchmarks.symbolic_stress --output results-symbolic-stress
.venv/bin/python -m benchmarks.run --engine z3 --suite warehouse --seeds 24 --output results-z3
.venv/bin/python -m benchmarks.run --engine z3 --suite joint --seeds 24 --output results-z3-joint
.venv/bin/python -m benchmarks.run --engine z3 --suite stress --seeds 24 --output results-z3-stress
.venv/bin/python -m benchmarks.plot --output results-mixed-z3
```

With a running MongoDB and the research dependencies installed, set `PARADOX_TEST_MONGO_URI=mongodb://127.0.0.1:27017` to enable the integration test. See [HTTP evidence mode](docs/api.md#http-evidence-mode) for a separately provisioned source and runtime configuration. Set `PARADOX_RESULTS_DIR` to inspect a separate run on the Benchmarks page (e.g., `results-mixed-z3`).

See the [project status](PROJECT_STATUS.md), [demo guide](DEMO_GUIDE.md), [final technical audit](FINAL_TECHNICAL_AUDIT.md), [final scientific verdict](FINAL_SCIENTIFIC_VERDICT.md), [architecture](docs/architecture.md), [formal model](docs/formal_model.md), [algorithms](docs/algorithms.md), [API](docs/api.md), and [evaluation](docs/evaluation.md).


The follow-up evaluation uses disjoint seeds and crosses history size with each
synthetic profile. Results are written separately from the historical runs.

```sh
.venv/bin/python -m benchmarks.run --engine z3 --suite mixed-balanced --start-seed 800 --seeds 36 --output results-mixed-balanced-z3
.venv/bin/python -m benchmarks.plot --output results-mixed-balanced-z3
```
