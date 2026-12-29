"""NoSQL storage & replay dependency-lookup microbenchmark (SQLite WAL + optional MongoDB).

Measures speedup from the compound (snapshot_id, token) and (snapshot_id, evidence_revision)
indexes versus full-bucket scans as decision count scales from 100 to 5,000.
"""

import argparse
import json
import os
import statistics
import tempfile
from pathlib import Path
from time import perf_counter_ns
from uuid import uuid4

from backend.storage import Mongo, SQLite

SCALES = (100, 500, 1000, 2500, 5000)


def bench_store(store, name, scales, repeats=5):
    results = []
    for n in scales:
        snap = f"snap-{n}-{uuid4().hex[:6]}"
        rev = f"rev-{n}"
        write_start = perf_counter_ns()
        for i in range(n):
            rid = f"r-{n}-{i}"
            store.insert("decisions", rid, {
                "snapshot_id": snap, "decision_id": f"d-{i}", "evidence_revision": rev,
                "status": "AMBIGUOUS", "created_at": f"2026-01-01T00:00:{i % 60:02d}Z",
                "result_id": rid,
            })
            # 3 variable dependency tokens per decision (only var:hot matches).
            for t in (f"variable:v{i % 200}", "contract:warehouse/inventory@1", f"event:e{i % 50}"):
                store.insert("decision_dependencies", f"{rid}:{t}", {
                    "snapshot_id": snap, "decision_id": f"d-{i}", "result_id": rid, "token": t,
                })
        write_ms = (perf_counter_ns() - write_start) / 1e6
        docs_written = n * 4
        wanted = ["variable:v0", "variable:v1"]

        indexed_ms = []
        scan_ms = []
        for _ in range(repeats):
            t0 = perf_counter_ns()
            idx_hits = store.lookup_dependencies(snap, wanted)
            idx_decs = store.decisions_for_revision(snap, rev)
            indexed_ms.append((perf_counter_ns() - t0) / 1e6)

            t1 = perf_counter_ns()
            wanted_set = set(wanted)
            scan_hits = {
                link["result_id"]
                for link in store.list("decision_dependencies", snapshot_id=snap)
                if link["token"] in wanted_set
            }
            scan_decs = [
                row for row in store.list("decisions", snapshot_id=snap)
                if row["evidence_revision"] == rev
            ]
            scan_ms.append((perf_counter_ns() - t1) / 1e6)
            assert idx_hits == scan_hits and len(idx_decs) == len(scan_decs)

        idx_med = statistics.median(indexed_ms)
        scan_med = statistics.median(scan_ms)
        results.append({
            "decisions": n,
            "dependency_rows": n * 3,
            "write_docs_per_sec": round(docs_written / max(write_ms / 1000.0, 1e-6), 1),
            "indexed_lookup_ms_median": round(idx_med, 3),
            "full_scan_ms_median": round(scan_med, 3),
            "speedup_x": round(scan_med / max(idx_med, 1e-6), 2),
        })
    return {"backend": name, "status": "measured", "cases": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("results-storage-bench"))
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--scales", type=int, nargs="*", default=list(SCALES))
    args = parser.parse_args()

    backends = []
    with tempfile.TemporaryDirectory() as tmp:
        sqlite_store = SQLite(Path(tmp) / "bench.sqlite3")
        try:
            backends.append(bench_store(sqlite_store, "sqlite_wal_pooled", args.scales, args.repeats))
        finally:
            sqlite_store.close()

    mongo_uri = os.getenv("PARADOX_TEST_MONGO_URI")
    if mongo_uri:
        db_name = "paradoxdb_bench_" + uuid4().hex[:8]
        mongo_store = Mongo(mongo_uri, db_name)
        try:
            backends.append(bench_store(mongo_store, "mongodb", args.scales, args.repeats))
        finally:
            mongo_store.client.drop_database(db_name)
            mongo_store.client.close()
    else:
        backends.append({
            "backend": "mongodb",
            "status": "skipped_no_mongo_uri",
            "note": "Set PARADOX_TEST_MONGO_URI to run live MongoDB index vs scan benchmark.",
            "cases": [],
        })

    args.output.mkdir(parents=True, exist_ok=True)
    report = {"scales": args.scales, "repeats": args.repeats, "backends": backends}
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
