"""Synthetic domain metadata and scenario fixture builders (warehouse & fintech)."""

import json
from pathlib import Path
from uuid import uuid4

from .logic import Invalid

DOMAIN_METADATA = {
    "warehouse": {
        "domain": "warehouse",
        "title": "Warehouse Inventory",
        "contract_id": "warehouse/inventory@1",
        "description": "Legacy V1 removals omit item category (sellable vs damaged).",
        "primary_metric": "sellable",
        "entity_prefix": "warehouse-a",
        "metrics": [
            {"field": "sellable", "label": "Sellable units", "min": 0, "max": 12, "default_op": ">=", "default_threshold": 7},
            {"field": "damaged", "label": "Damaged units", "min": 0, "max": 6, "default_op": "<=", "default_threshold": 1},
            {"field": "total", "label": "Total units", "min": 0, "max": 16, "default_op": ">=", "default_threshold": 8},
        ],
        "default_decisions": [
            [">=", "sellable", 5],
            [">=", "sellable", 7],
            [">=", "sellable", 9],
        ],
        "legacy_op": {"operation": "remove", "field": "units", "label": "Remove units", "default": 2, "min": 1, "max": 100},
    },
    "fintech": {
        "domain": "fintech",
        "title": "Fintech Settlement Ledger",
        "contract_id": "fintech/settlement@1",
        "description": "Legacy V1 settlements record lumped gross amount without merchant tier split (fee vs tax vs net).",
        "primary_metric": "merchant_net",
        "entity_prefix": "merchant-acme",
        "metrics": [
            {"field": "merchant_net", "label": "Merchant payout ($)", "min": 1400, "max": 1700, "default_op": ">=", "default_threshold": 1550},
            {"field": "tax_withheld", "label": "Tax liability ($)", "min": 80, "max": 180, "default_op": "<=", "default_threshold": 130},
            {"field": "reserve_coverage", "label": "Reserve coverage ($)", "min": 220, "max": 340, "default_op": ">=", "default_threshold": 275},
            {"field": "platform_fee", "label": "Platform fee ($)", "min": 140, "max": 240, "default_op": ">=", "default_threshold": 190},
        ],
        "default_decisions": [
            [">=", "merchant_net", 1450],
            [">=", "merchant_net", 1550],
            ["<=", "tax_withheld", 130],
            [">=", "reserve_coverage", 275],
        ],
        "legacy_op": {"operation": "settle", "field": "gross", "label": "Settle gross ($)", "default": 400, "min": 20, "max": 50000},
    },
}


def seed_warehouse(coordinator, availability=True, fault=None, category=1, expanded=False):
    if category not in (0, 1):
        raise Invalid("Warehouse removal category must be 0 (sellable) or 1 (damaged)")
    root = Path(__file__).resolve().parent.parent / "contracts" / "warehouse"
    contract = coordinator.put_contract(json.loads((root / "inventory.json").read_text()))
    for schema in json.loads((root / "schemas.json").read_text()):
        coordinator.put_schema(schema)
    scenario = uuid4().hex[:10]
    legacy, modern, scanner = [f"{scenario}-{kind}" for kind in ("legacy", "modern", "scanner")]
    coordinator.put_replica(legacy, scenario, 1, online=False)
    coordinator.put_replica(modern, scenario, 2)
    coordinator.put_replica(scanner, scenario, 2)
    first = coordinator.append(legacy, "warehouse-a", "remove", {"units": 2}, contract["contract_id"])
    coordinator.set_online(legacy, True)
    events = [first["event_id"]]
    if expanded:
        other = coordinator.append(modern, "warehouse-b", "add", {"sellable": 1, "damaged": 0},
                                   contract["contract_id"])
        events.append(other["event_id"])
    scope = ["warehouse-a", "warehouse-b"] if expanded else ["warehouse-a"]
    snap = coordinator.snapshot(scenario, contract["contract_id"], scope, events, True)
    if not availability:
        coordinator.set_online(scanner, False)
    observation = f"{first['event_id']}.category"
    specs = [
        ("scanner-index", "Scanner index", 1, [], 1, [1], 1),
        ("removal-receipt", "Removal receipt", 2, ["scanner-index"], observation, [0, 1], category),
        ("inventory-export", "Full inventory export", 8, [], observation, [0, 1], category),
        ("warehouse-log", "Warehouse audit log", 4, [], 0, [0], 0),
    ]
    items = [{
        "evidence_id": key, "source": scanner, "label": label, "cost": cost, "estimated_bytes": 215,
        "dependencies": deps, "observation": expr, "domain": values,
        "available": True, "associated_events": [first["event_id"]] if isinstance(expr, str) else [],
    } for key, label, cost, deps, expr, values, _ in specs]
    coordinator.add_catalog(snap["snapshot_id"], items)
    for item, spec in zip(items, specs):
        coordinator.remote.record(snap["snapshot_id"], item, spec[-1],
                                  fault if item["evidence_id"] == "removal-receipt" else None, latency_ms=7)
    return {
        "domain": "warehouse", "scenario": scenario, "snapshot": snap,
        "replicas": {"legacy": legacy, "modern": modern, "scanner": scanner},
        "events": [coordinator.event(key) for key in events], "catalog": items,
        "contract_id": contract["contract_id"], "entity": "warehouse-a",
        "metadata": DOMAIN_METADATA["warehouse"],
    }


def seed_fintech(coordinator, availability=True, fault=None, tier=1, expanded=False):
    if tier not in (0, 1, 2):
        raise Invalid("Fintech merchant tier must be 0 (standard), 1 (enterprise), or 2 (international)")
    root = Path(__file__).resolve().parent.parent / "contracts" / "fintech"
    contract = coordinator.put_contract(json.loads((root / "ledger.json").read_text()))
    for schema in json.loads((root / "schemas.json").read_text()):
        coordinator.put_schema(schema)
    scenario = uuid4().hex[:10]
    legacy, modern, gateway = [f"{scenario}-{kind}" for kind in ("legacy", "modern", "gateway")]
    coordinator.put_replica(legacy, scenario, 1, online=False)
    coordinator.put_replica(modern, scenario, 2)
    coordinator.put_replica(gateway, scenario, 2)
    first = coordinator.append(legacy, "merchant-acme", "settle", {"gross": 400}, contract["contract_id"])
    coordinator.set_online(legacy, True)
    events = [first["event_id"]]
    if expanded:
        topup = coordinator.append(modern, "merchant-beta", "reserve_topup", {"amount": 200}, contract["contract_id"])
        events.append(topup["event_id"])
    scope = ["merchant-acme", "merchant-beta"] if expanded else ["merchant-acme"]
    snap = coordinator.snapshot(scenario, contract["contract_id"], scope, events, True)
    if not availability:
        coordinator.set_online(gateway, False)
    tier_var = f"{first['event_id']}.tier"
    exempt_obs = ["if", ["==", tier_var, 1], 1, 0]
    specs = [
        ("auth-manifest", "Settlement batch manifest", 1, [], 1, [1], 1),
        ("tax-exemption-cert", "Tax-exemption certificate", 2, ["auth-manifest"], exempt_obs, [0, 1], 1 if tier == 1 else 0),
        ("gateway-tier-receipt", "Gateway tier receipt", 2, ["auth-manifest"], tier_var, [0, 1, 2], tier),
        ("batch-settlement-summary", "Full batch settlement export", 7, [], tier_var, [0, 1, 2], tier),
        ("kyc-audit-note", "KYC archival note", 4, [], 0, [0], 0),
    ]
    items = [{
        "evidence_id": key, "source": gateway, "label": label, "cost": cost, "estimated_bytes": 240,
        "dependencies": deps, "observation": expr, "domain": values,
        "available": True, "associated_events": [first["event_id"]] if key not in ("auth-manifest", "kyc-audit-note") else [],
    } for key, label, cost, deps, expr, values, _ in specs]
    coordinator.add_catalog(snap["snapshot_id"], items)
    for item, spec in zip(items, specs):
        coordinator.remote.record(snap["snapshot_id"], item, spec[-1],
                                  fault if item["evidence_id"] == "gateway-tier-receipt" else None, latency_ms=9)
    return {
        "domain": "fintech", "scenario": scenario, "snapshot": snap,
        "replicas": {"legacy": legacy, "modern": modern, "gateway": gateway},
        "events": [coordinator.event(key) for key in events], "catalog": items,
        "contract_id": contract["contract_id"], "entity": "merchant-acme",
        "metadata": DOMAIN_METADATA["fintech"],
    }
