# Limitations

The prototype assumes one coordinator writer and bounded, declared manifests. `backend/remote_http.py` provides a loopback HTTP remote evidence source service backed by an isolated store, while the primary simulator models replica logs and network faults locally. It models additive state changes over finite latent choices and Boolean decisions. Production authentication, mTLS, multi-coordinator transactions, Byzantine sources, general noncommutative merges, and unrestricted schema inference are outside this model.

The bounded reasoner and explicit pair generation reach a configured resource limit quickly as uncertainty grows. The evidence validator checks observations against the model before acceptance and quarantines malformed, stale, corrupt, invalid-domain, or inconsistent payloads. Native Z3 symbolic optimization has a worst-case exponential search space and requires real Z3 benchmarking to confirm tie-breaking and scaling behavior at large catalog sizes.

A partial transfer may leave a valid prefix committed. Retrying from the current revision avoids charging accepted prerequisites again. An interrupted process can lack a final acquisition receipt for its committed prefix; the append-only acquired records remain available for recovery. Multi-process synchronization and high-throughput disk-backed benchmarking remain outside scope.

The checked-in benchmark artifacts cover seeded synthetic fixtures across:
- Finite engine (`in-memory` coordinator): `results/` (`warehouse`), `results-joint/` (`joint`), and `results-stress/` (`stress`).
- Native Z3 engine (`in-memory` coordinator): `results-z3/` (`warehouse`), `results-z3-joint/` (`joint`), `results-z3-stress/` (`stress`), `results-mixed-z3/` (historical `index % 6`-confounded 36-seed `mixed` suite, retained read-only), `results-factorial-z3/` (63-fixture factorial v1), `results-factorial-v2-z3/` (126-fixture de-confounded factorial v2 with `0` budget violations, stratified sign-flip p-values, deduplicated Holm–Bonferroni, and non-degenerate asymmetric Safe-VoI + exact Bayesian adaptive-DP oracle), `results-symbolic-stress/` (v1), `results-symbolic-stress-v2/` (v2), `results-symbolic-stress-v3/` (warmed-up v3), and `results-storage-bench/` (both SQLite WAL and live MongoDB `8.0.17` measured).

These synthetic artifacts do not establish real-world production workload generalization.
