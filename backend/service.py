"""Immutable snapshot orchestration and the selective acquisition protocol."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from time import perf_counter_ns
from uuid import uuid4

from .contracts import compile_model, domain, event_rule, exact_keys, integer, validate_contract, validate_payload
from .logic import Invalid, Solver, evaluate, refs
from .optimization import Selection, topology
from .storage import encoded, fingerprint


class Missing(LookupError):
    pass


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_/:@-]{1,160}", value):
        raise Invalid(f"Invalid identifier: {value!r}")
    return value


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class RemoteEvidence:
    def __init__(self, private_store):
        self._store = private_store

    def record(self, snapshot, item, value, fault=None, latency_ms=0, bandwidth=50000):
        payload = {"snapshot_id": snapshot, "evidence_id": item["evidence_id"],
                   "source": item["source"], "value": value}
        self._store.insert("remote_payloads", f"{snapshot}/{item['evidence_id']}", {
            "payload": payload | {"integrity": fingerprint(payload)}, "fault": fault,
            "latency_ms": latency_ms, "bandwidth": bandwidth,
        })

    def fetch(self, snapshot_id, evidence_id):
        record = self._store.get("remote_payloads", f"{snapshot_id}/{evidence_id}")
        if record is None or record["fault"] == "unavailable":
            return None, 0, 0.0, "source unavailable"
        payload = record["payload"]
        if record["fault"] == "stale":
            payload = payload | {"snapshot_id": "older-snapshot"}
        if record["fault"] == "conflict":
            payload = payload | {"value": payload["value"] + 1}
            body = {key: value for key, value in payload.items() if key != "integrity"}
            payload["integrity"] = fingerprint(body)
        if record["fault"] == "corrupt":
            payload = payload | {"value": payload["value"] + 1}
        size = len(encoded(payload))
        if record["fault"] == "partial":
            size //= 2
        latency = record["latency_ms"] + 1000 * size / record["bandwidth"]
        if record["fault"] == "partial":
            return None, size, latency, "partial transfer"
        return payload, size, latency, None


class Coordinator:
    def __init__(self, store, remote, engine="auto"):
        self.store = store
        self.remote = remote
        self.engine = engine
        self.lock = RLock()

    def solver(self, timeout_ms=2000):
        return Solver(self.engine, timeout_ms)

    def require(self, collection, key):
        record = self.store.get(collection, key)
        if record is None:
            raise Missing(f"Unknown {collection} identifier: {key}")
        return record

    def put_contract(self, contract):
        validate_contract(contract)
        identifier(contract["contract_id"])
        record = contract | {"content_hash": fingerprint(contract)}
        self.store.insert("semantic_contracts", contract["contract_id"], record)
        return record

    def put_schema(self, schema):
        exact_keys(schema, ("schema_id", "domain", "version", "definition", "semantic_contract_id"))
        identifier(schema["schema_id"])
        integer(schema["version"], "Schema version", 1)
        contract = self.require("semantic_contracts", schema["semantic_contract_id"])
        if contract["domain"] != schema["domain"]:
            raise Invalid("Schema and contract domains differ")
        from jsonschema import Draft202012Validator, SchemaError
        try:
            Draft202012Validator.check_schema(schema["definition"])
        except SchemaError as error:
            raise Invalid(error.message) from error
        key = schema["schema_id"]
        previous = self.store.get("schema_versions", key)
        record = schema | {"content_hash": fingerprint(schema),
                           "created_at": previous["created_at"] if previous else timestamp()}
        self.store.insert("schema_versions", key, record)
        return record

    def put_replica(self, key, scenario, version, online=True):
        identifier(key)
        identifier(scenario)
        integer(version, "Replica schema version", 1)
        previous = self.store.get("replicas", key)
        if previous:
            if (previous["scenario"], previous["schema_version"]) != (scenario, version):
                raise Invalid("Replica identity is already assigned")
            return previous
        replica = {"replica_id": key, "scenario": scenario, "schema_version": version, "online": online}
        self.store.insert("replicas", key, replica)
        return replica

    def graph(self, scenario, extra=None):
        items = {event["event_id"]: event for event in self.store.list("events", scenario=scenario)}
        if extra:
            items[extra["event_id"]] = extra
        parents = {key: set(event["parent_event_ids"]) for key, event in items.items()}
        ordered = topology({key: deps & items.keys() for key, deps in parents.items()})
        ready = set()
        for key in ordered:
            if parents[key] <= ready:
                ready.add(key)
        return items, ready

    def ingest(self, event):
        exact_keys(event, ("event_id", "entity_id", "replica_id", "local_sequence", "schema_version",
                           "operation", "payload", "parent_event_ids", "scenario", "contract_id"))
        for key in ("event_id", "entity_id", "replica_id", "scenario"):
            identifier(event[key])
        number = integer(event["local_sequence"], "Local sequence", 1)
        if len(event["parent_event_ids"]) != len(set(event["parent_event_ids"])):
            raise Invalid("Duplicate causal parents")
        replica = self.require("replicas", event["replica_id"])
        if (replica["scenario"], replica["schema_version"]) != (event["scenario"], event["schema_version"]):
            raise Invalid("Replica and event context differ")
        contract = self.require("semantic_contracts", event["contract_id"])
        validate_payload(event_rule(contract, event), event["payload"])
        key = event["event_id"]
        previous = self.store.get("events", key)
        record = event | {"logical_timestamp": number, "content_hash": fingerprint(event)}
        if previous:
            if previous != record:
                raise Invalid(f"Conflicting event identifier: {key}")
        else:
            for parent in event["parent_event_ids"]:
                identifier(parent)
                known = self.store.get("events", parent)
                if known and (known["scenario"] != event["scenario"] or
                              (known["replica_id"] == event["replica_id"] and known["local_sequence"] >= number)):
                    raise Invalid("Parent has incompatible scenario or local sequence")
            for child in self.store.children(key):
                if child["scenario"] != event["scenario"]:
                    raise Invalid("Parent scenario is incompatible with a pending child")
                if child["replica_id"] == event["replica_id"] and child["local_sequence"] <= number:
                    raise Invalid("Child precedes its parent on the same replica")
            if self.store.list("events", replica_id=event["replica_id"], local_sequence=number):
                raise Invalid("Duplicate replica sequence")
            self.graph(event["scenario"], record)
            self.store.insert("events", key, record)
        return self.event(key)

    def event(self, key):
        record = self.require("events", key)
        _, ready = self.graph(record["scenario"])
        return record | {"ingestion_status": "READY" if key in ready else "PENDING"}

    def append(self, replica_id, entity, operation, payload, contract_id, parents=None):
        replica = self.require("replicas", replica_id)
        identifier(entity)
        entries = self.store.list("edge_log", replica_id=replica_id)
        received = self.store.list("events", replica_id=replica_id)
        last = max(entries + received, key=lambda event: event["local_sequence"], default=None)
        seq = 1 if last is None else last["local_sequence"] + 1
        key = f"{replica_id}:{seq}"
        event = {
            "event_id": key, "entity_id": entity, "replica_id": replica_id,
            "local_sequence": seq, "schema_version": replica["schema_version"],
            "operation": operation, "payload": payload, "scenario": replica["scenario"],
            "contract_id": contract_id,
            "parent_event_ids": sorted(set(parents or []) | ({last["event_id"]} if last else set())),
        }
        validate_payload(event_rule(self.require("semantic_contracts", contract_id), event), payload)
        self.store.insert("edge_log", key, event)
        return self.ingest(event) if replica["online"] else event | {"ingestion_status": "OFFLINE"}

    def set_online(self, replica_id, online, reverse=False):
        replica = self.require("replicas", replica_id) | {"online": online}
        self.store.save("replicas", replica_id, replica)
        if online:
            entries = sorted(self.store.list("edge_log", replica_id=replica_id),
                             key=lambda event: event["local_sequence"], reverse=reverse)
            for event in entries:
                self.ingest(event)
        return replica

    def snapshot(self, scenario, contract_id, entity_scope, event_ids, manifest_complete):
        identifier(scenario)
        if not entity_scope:
            raise Invalid("Snapshot needs at least one entity")
        for key in entity_scope:
            identifier(key)
        contract = self.require("semantic_contracts", contract_id)
        events, ready = self.graph(scenario)
        ids = sorted(set(event_ids))
        selected = [events[key] for key in ids if key in events]
        parents = {parent for event in selected for parent in event["parent_event_ids"]}
        if any(event["entity_id"] not in entity_scope for event in selected):
            raise Invalid("Snapshot excludes an entity in its event manifest")
        if manifest_complete and (not set(ids) <= ready or not parents <= set(ids)):
            raise Invalid("Complete snapshot requires its full causal event closure")
        record = {
            "scenario": scenario, "contract_id": contract_id, "contract_hash": contract["content_hash"],
            "entity_scope": sorted(set(entity_scope)), "event_ids": ids,
            "event_hashes": [event["content_hash"] for event in selected],
            "frontier": sorted(set(ids) - parents), "complete": bool(manifest_complete),
        }
        key = fingerprint(record)
        record |= {"snapshot_id": key, "content_hash": key}
        self.store.insert("snapshots", key, record)
        return record

    def context(self, snapshot_id, revision=None):
        snap = self.require("snapshots", snapshot_id)
        if revision is None:
            revision = self.revision(snapshot_id)
        elif revision["snapshot_id"] != snapshot_id:
            raise Invalid("Evidence revision belongs to a different snapshot")
        if not snap["complete"]:
            return snap, revision, None
        contract = self.require("semantic_contracts", snap["contract_id"])
        if contract["content_hash"] != snap["contract_hash"]:
            raise Invalid("Snapshot contract changed unexpectedly")
        events = [self.require("events", key) for key in snap["event_ids"]]
        if [event["content_hash"] for event in events] != snap["event_hashes"]:
            raise Invalid("Snapshot event hashes changed unexpectedly")
        catalog = self.catalog(snapshot_id)
        observations = [(catalog[key]["observation"], value) for key, value in revision["values"].items()]
        model = compile_model(contract, events, snap["entity_scope"], observations)
        return snap, revision, model

    def revision(self, snapshot_id):
        rows = self.store.list("acquired_evidence", snapshot_id=snapshot_id)
        values = {row["evidence_id"]: row["value"] for row in sorted(rows, key=lambda row: row["evidence_id"])}
        body = {"snapshot_id": snapshot_id, "values": values}
        record = body | {"revision_id": fingerprint(body)}
        self.store.insert("evidence_revisions", record["revision_id"], record)
        return record

    def catalog(self, snapshot_id):
        return {item["evidence_id"]: item
                for item in self.store.list("evidence_catalog", snapshot_id=snapshot_id)}

    def available(self, item):
        replica = self.store.get("replicas", item["source"])
        return item["available"] and replica is not None and replica["online"]

    def add_catalog(self, snapshot_id, items):
        snapshot, _, model = self.context(snapshot_id)
        if model is None:
            raise Invalid("Evidence requires a complete snapshot")
        catalog = self.catalog(snapshot_id)
        for item in items:
            exact_keys(item, ("evidence_id", "source", "label", "cost", "estimated_bytes", "dependencies",
                              "observation", "domain", "available", "associated_events"))
            integer(item["cost"], "Evidence cost", 0)
            integer(item["estimated_bytes"], "Estimated bytes", 0)
            domain(item["domain"])
            identifier(item["evidence_id"])
            source = self.require("replicas", item["source"])
            if source["scenario"] != snapshot["scenario"] or not set(item["associated_events"]) <= set(snapshot["event_ids"]):
                raise Invalid("Evidence metadata refers outside the snapshot")
            model.expression(item["observation"], int)
            key = item["evidence_id"]
            record = item | {"snapshot_id": snapshot_id}
            if key in catalog and catalog[key] != record:
                raise Invalid(f"Conflicting evidence catalog item: {key}")
            catalog[key] = record
        for key in topology({key: item["dependencies"] for key, item in catalog.items()}):
            self.store.insert("evidence_catalog", f"{snapshot_id}/{key}", catalog[key])
        return list(catalog.values())

    def certify(self, snapshot_id, decision_id, expression, decision_version=1, timeout_ms=2000, revision_id=None):
        identifier(decision_id)
        integer(decision_version, "Decision version", 1)
        revision = self.require("evidence_revisions", revision_id) if revision_id else None
        try:
            snap, revision, model = self.context(snapshot_id, revision)
            model_error = None
        except Invalid as error:
            snap = self.require("snapshots", snapshot_id)
            revision = revision or self.revision(snapshot_id)
            if revision["snapshot_id"] != snapshot_id:
                raise
            model, model_error = None, str(error)
        solver = self.solver(timeout_ms)
        base = {"status": "UNKNOWN", "reason": "Snapshot completeness is unestablished",
                "counterexamples": {}, "differing_variables": [],
                "engine": solver.name, "solver_calls": 0, "solver_ms": 0.0}
        variables = set()
        candidate_evidence = []
        if model_error:
            base.update(status="UNSUPPORTED", reason=model_error)
        if model:
            try:
                expr = model.expression(expression)
            except Invalid as error:
                base.update(status="UNSUPPORTED", reason=str(error))
            else:
                variables = refs(expr)
                base = solver.certify(model, expr)
                if base["status"] == "AMBIGUOUS":
                    yes = base["counterexamples"]["true"]["variables"]
                    no = base["counterexamples"]["false"]["variables"]
                    for item in self.catalog(snapshot_id).values():
                        observation = model.expression(item["observation"], int)
                        if evaluate(observation, yes) != evaluate(observation, no):
                            candidate_evidence.append(item["evidence_id"])
        context = {"decision_id": decision_id, "decision_version": decision_version,
                   "expression": expression, "snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"]}
        key = fingerprint(context)
        previous = self.store.get("decisions", key)
        if previous:
            return previous
        if base["status"] == "UNKNOWN":
            key = fingerprint([key, uuid4().hex])
        result = context | base | {
            "result_id": key, "result": {"CERTIFIED_TRUE": True, "CERTIFIED_FALSE": False}.get(base["status"]), "contracts": {snap["contract_id"]: snap["contract_hash"]},
            "events": snap["event_ids"], "evidence": sorted(revision["values"]),
            "variables": sorted(variables), "candidate_evidence": sorted(candidate_evidence),
            "created_at": timestamp(),
        }
        dependencies = {"snapshot:" + snapshot_id, "contract:" + snap["contract_id"]}
        for prefix, keys in (("event", result["events"]), ("evidence", result["evidence"]),
                             ("variable", result["variables"])):
            dependencies.update(f"{prefix}:{item}" for item in keys)
        for token in sorted(dependencies):
            self.store.insert("decision_dependencies", fingerprint([snapshot_id, decision_id, key, token]), {
                "snapshot_id": snapshot_id, "decision_id": decision_id, "result_id": key, "token": token,
            })
        self.store.insert("decisions", key, result)
        return result

    def history(self, decision_id, snapshot_id=None):
        fields = {"decision_id": decision_id}
        if snapshot_id:
            fields["snapshot_id"] = snapshot_id
        return sorted(self.store.list("decisions", **fields), key=lambda row: row["created_at"])

    def plan(self, snapshot_id, expressions, algorithm, budget=None, timeout_ms=2000):
        if not expressions:
            raise Invalid("Specify at least one decision expression")
        try:
            _, revision, model = self.context(snapshot_id)
            status, reason = "UNKNOWN", "Snapshot completeness unestablished"
        except Invalid as error:
            revision, model = self.revision(snapshot_id), None
            status, reason = "UNSUPPORTED", str(error)
        if model is None:
            return {"status": status, "reason": reason, "selected": [],
                    "verified": False, "optimal": False, "cost": 0, "algorithm": algorithm,
                    "snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"]}
        catalog = self.catalog(snapshot_id).values()
        selection = Selection(model, [model.expression(expr) for expr in expressions], catalog,
                              revision["values"], [item["evidence_id"] for item in catalog if self.available(item)])
        result = selection.plan(algorithm, self.solver(timeout_ms), budget)
        return result | {"snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"]}

    def acquire(self, snapshot_id, selected, revision_id=None):
        started = perf_counter_ns()
        _, revision, model = self.context(snapshot_id)
        if model is None:
            raise Invalid("Acquisition requires a complete snapshot")
        if revision_id and revision["revision_id"] != revision_id:
            raise Invalid("Evidence revision changed; create a new plan")
        catalog = self.catalog(snapshot_id)
        if not set(selected) <= catalog.keys():
            raise Invalid("Unknown evidence selection")
        ordered = topology({key: item["dependencies"] for key, item in catalog.items()})
        accepted, failures, acquired, attempted = [], [], set(revision["values"]), []
        actual_bytes, modeled_cost, simulated_ms = 0, 0, 0.0
        inconsistent = False
        for key in ordered:
            if key in acquired or key not in selected:
                continue
            item = catalog[key]
            if not set(item["dependencies"]) <= acquired or not self.available(item):
                failures.append({"evidence_id": key, "reason": "unavailable evidence or unmet prerequisites"})
                continue
            payload, size, latency, error = self.remote.fetch(snapshot_id, key)
            attempted.append(key)
            actual_bytes += size
            simulated_ms += latency
            modeled_cost += item["cost"]
            if not error:
                body = {field: payload.get(field) for field in ("snapshot_id", "evidence_id", "source", "value")}
                if (body["snapshot_id"], body["evidence_id"], body["source"]) != (snapshot_id, key, item["source"]):
                    error = "stale evidence or mismatched source"
                elif payload.get("integrity") != fingerprint(body) or type(body["value"]) is not int:
                    error = "invalid evidence integrity or value"
                elif body["value"] not in item["domain"]:
                    error = "value outside declared outcome domain"
                else:
                    expr = ["==", model.expression(item["observation"], int), body["value"]]
                    model.constraints.append(expr)
                    check = self.solver().certify(model, True)["status"]
                    if check != "CERTIFIED_TRUE":
                        model.constraints.pop()
                        inconsistent |= check == "INCONSISTENT"
                        error = "inconsistent with model" if check == "INCONSISTENT" else "evidence validation unknown"
            if error:
                failures.append({"evidence_id": key, "reason": error})
                if payload:
                    self.store.insert("evidence_quarantine", uuid4().hex,
                                      {"snapshot_id": snapshot_id, "payload": payload, "reason": error})
                continue
            self.store.insert("acquired_evidence", f"{snapshot_id}/{key}", payload)
            acquired.add(key)
            accepted.append(key)
        updated = self.revision(snapshot_id)
        result = {
            "acquisition_id": uuid4().hex, "snapshot_id": snapshot_id,
            "selected": selected, "attempted": attempted, "accepted": accepted, "failures": failures,
            "modeled_cost": modeled_cost, "actual_bytes": actual_bytes, "simulated_ms": simulated_ms,
            "elapsed_ms": (perf_counter_ns() - started) / 1e6,
            "status": "INCONSISTENT" if inconsistent else "PARTIAL" if failures else "COMPLETE",
            "previous_revision": revision["revision_id"], "evidence_revision": updated["revision_id"],
        }
        self.store.insert("acquisition_logs", result["acquisition_id"], result)
        return result

    def replay(self, snapshot_id, previous_revision, full=False, mode="refinement", target_snapshot_id=None):
        if mode != "refinement":
            return self.reconstruct(snapshot_id, previous_revision, mode, target_snapshot_id)
        if target_snapshot_id is not None:
            raise Invalid("Use counterfactual or new_snapshot mode for a different snapshot")
        before = self.require("evidence_revisions", previous_revision)
        _, after, model = self.context(snapshot_id)
        if before["snapshot_id"] != snapshot_id:
            raise Invalid("Replay requires the original snapshot")
        changed = after["values"].keys() - before["values"].keys()
        latest = {}
        for record in sorted(self.store.list("decisions", snapshot_id=snapshot_id), key=lambda d: d["created_at"]):
            if record["evidence_revision"] == previous_revision:
                latest[(record["decision_id"], record["decision_version"])] = record
        relevant = set(latest) if full and changed else set()
        if changed and model and not full:
            catalog = self.catalog(snapshot_id)
            impacted = set().union(*(refs(model.expression(catalog[key]["observation"], int)) for key in changed))
            components = [refs(expr) for expr in model.constraints]
            while True:
                expanded = impacted.union(*(component for component in components if component & impacted))
                if expanded == impacted:
                    break
                impacted = expanded
            current_keys = {row["result_id"]: key for key, row in latest.items()}
            for variable in impacted:
                for link in self.store.list("decision_dependencies", snapshot_id=snapshot_id, token=f"variable:{variable}"):
                    if link["result_id"] in current_keys:
                        relevant.add(current_keys[link["result_id"]])
            relevant.update(key for key, old in latest.items() if old["status"] == "UNKNOWN")
        results = []
        for key, version in sorted(relevant):
            old = latest[key, version]
            if not full and old["status"] in ("CERTIFIED_TRUE", "CERTIFIED_FALSE"):
                continue
            result = self.certify(snapshot_id, key, old["expression"], old["decision_version"])
            if (old["status"] in ("CERTIFIED_TRUE", "CERTIFIED_FALSE")
                    and result["status"] not in (old["status"], "UNKNOWN")):
                raise RuntimeError("A certificate changed under consistent evidence refinement")
            results.append({"decision_id": key, "previous": old["status"], "current": result["status"], "result": result})
        report = {"mode": "refinement", "snapshot_id": snapshot_id, "previous_revision": previous_revision,
                  "evidence_revision": after["revision_id"], "reevaluated": results,
                  "examined": len(latest), "changed_evidence": sorted(changed)}
        self.store.insert("replay_logs", uuid4().hex, report)
        return report

    def reconstruct(self, snapshot_id, revision_id, mode, target_snapshot_id):
        original = self.require("snapshots", snapshot_id)
        revision = self.require("evidence_revisions", revision_id)
        if revision["snapshot_id"] != snapshot_id:
            raise Invalid("Evidence revision belongs to a different snapshot")
        if mode == "original":
            if target_snapshot_id is not None:
                raise Invalid("Original replay uses the original snapshot")
            target = original
            target_revision = revision
        elif mode in ("counterfactual", "new_snapshot") and target_snapshot_id:
            target = self.require("snapshots", target_snapshot_id)
            if target_snapshot_id == snapshot_id or target["scenario"] != original["scenario"]:
                raise Invalid("Target must be a distinct snapshot of the same scenario")
            if mode == "counterfactual" and (
                original["event_ids"] != target["event_ids"] or original["entity_scope"] != target["entity_scope"]
                or original["contract_hash"] == target["contract_hash"]
            ):
                raise Invalid("Counterfactual replay keeps the manifest and changes the contract")
            target_revision = self.revision(target_snapshot_id)
        else:
            raise Invalid("Replay mode requires a target snapshot")
        definitions = {}
        for record in sorted(self.store.list("decisions", snapshot_id=snapshot_id), key=lambda row: row["created_at"]):
            if record["evidence_revision"] == revision_id:
                definitions[(record["decision_id"], record["decision_version"])] = record
        results = []
        for key, version in sorted(definitions):
            old = definitions[key, version]
            current = self.certify(target["snapshot_id"], key, old["expression"], version,
                                   revision_id=target_revision["revision_id"])
            results.append({"decision_id": key, "previous": old["status"], "current": current["status"],
                            "result": current})
        report = {"mode": mode, "snapshot_id": snapshot_id, "target_snapshot_id": target["snapshot_id"],
                  "previous_revision": revision_id, "evidence_revision": target_revision["revision_id"],
                  "reevaluated": results, "examined": len(definitions)}
        self.store.insert("replay_logs", uuid4().hex, report)
        return report

    def seed(self, availability=True, fault=None, category=1, expanded=False):
        root = Path(__file__).resolve().parent.parent / "contracts" / "warehouse"
        contract = self.put_contract(json.loads((root / "inventory.json").read_text()))
        for schema in json.loads((root / "schemas.json").read_text()):
            self.put_schema(schema)
        scenario = uuid4().hex[:10]
        legacy, modern, scanner = [f"{scenario}-{kind}" for kind in ("legacy", "modern", "scanner")]
        self.put_replica(legacy, scenario, 1, online=False)
        self.put_replica(modern, scenario, 2)
        self.put_replica(scanner, scenario, 2)
        first = self.append(legacy, "warehouse-a", "remove", {"units": 2}, contract["contract_id"])
        self.set_online(legacy, True)
        events = [first["event_id"]]
        if expanded:
            other = self.append(modern, "warehouse-b", "add", {"sellable": 1, "damaged": 0},
                                contract["contract_id"])
            events.append(other["event_id"])
        scope = ["warehouse-a", "warehouse-b"] if expanded else ["warehouse-a"]
        snap = self.snapshot(scenario, contract["contract_id"], scope, events, True)
        if not availability:
            self.set_online(scanner, False)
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
        self.add_catalog(snap["snapshot_id"], items)
        for item, spec in zip(items, specs):
            self.remote.record(snap["snapshot_id"], item, spec[-1],
                               fault if item["evidence_id"] == "removal-receipt" else None, latency_ms=7)
        return {"scenario": scenario, "snapshot": snap, "replicas": {"legacy": legacy, "modern": modern, "scanner": scanner},
                "events": [self.event(key) for key in events], "catalog": items,
                "contract_id": contract["contract_id"], "entity": "warehouse-a"}
