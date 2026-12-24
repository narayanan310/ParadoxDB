"""Run and verify the warehouse vertical slice."""

import argparse
import json

from .service import Coordinator, RemoteEvidence
from .storage import Memory, connect


def run(coordinator):
    fixture = coordinator.seed()
    snapshot = fixture["snapshot"]["snapshot_id"]
    expressions = [[">=", "sellable", units] for units in (5, 7, 9)]
    decisions = [coordinator.certify(snapshot, f"{fixture['scenario']}-{units}", expression)
                 for units, expression in zip((5, 7, 9), expressions)]
    plan = coordinator.plan(snapshot, expressions, "exact")
    acquisition = coordinator.acquire(snapshot, plan["selected"], plan["evidence_revision"])
    replay = coordinator.replay(snapshot, acquisition["previous_revision"])
    assert [item["status"] for item in decisions] == ["CERTIFIED_TRUE", "AMBIGUOUS", "CERTIFIED_FALSE"]
    assert plan["selected"] == ["scanner-index", "removal-receipt"] and plan["cost"] == 3
    assert [item["current"] for item in replay["reevaluated"]] == ["CERTIFIED_TRUE"]
    return {"fixture": fixture, "decisions": decisions, "plan": plan, "acquisition": acquisition, "replay": replay}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--in-memory", action="store_true")
    parser.add_argument("--seed-only", action="store_true",
                        help="Provision the public snapshot and private evidence without acquiring it")
    parser.add_argument("--engine", choices=["auto", "finite", "z3"], default="auto")
    args = parser.parse_args()
    public, private = (Memory(), Memory()) if args.in_memory else connect()
    coordinator = Coordinator(public, RemoteEvidence(private), args.engine)
    result = coordinator.seed() if args.seed_only else run(coordinator)
    print(json.dumps(result, indent=2))
