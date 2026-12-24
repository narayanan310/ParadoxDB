"""Immutable snapshot orchestration and the selective acquisition protocol."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from time import monotonic, perf_counter_ns
from uuid import uuid4

from .contracts import compile_model, domain, event_rule, exact_keys, integer, validate_contract, validate_payload
from .logic import Invalid, Limit, Solver, _check_depth, evaluate, refs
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


def apply_fault(record):
    """Apply configured simulator fault rules consistently across in-process and HTTP gateways.

    Returns (payload_or_none, canonical_bytes, error_or_none, http_status).
    """
    if record is None or record.get("fault") == "unavailable":
        return None, 0, "source unavailable", 404
    fault = record.get("fault")
    if fault == "malformed":
        raw = "malformed-evidence-payload"
        return raw, len(encoded(raw)), None, 200
    if not isinstance(record.get("payload"), dict):
        raw = record.get("payload")
        return raw, len(encoded(raw)), None, 200
    payload = dict(record["payload"])
    domain_values = record.get("domain") or []
    if fault == "stale":
        payload["snapshot_id"] = "older-snapshot"
    elif fault == "invalid_domain":
        payload["value"] = (max(domain_values) + 1) if domain_values else payload["value"] + 1
        body = {key: value for key, value in payload.items() if key != "integrity"}
        payload["integrity"] = fingerprint(body)
    elif fault == "conflict":
        # Choose a valid-domain value that contradicts the true outcome with a valid digest.
        contradictory = next((v for v in domain_values if v != payload["value"]), payload["value"] + 1)
        payload["value"] = contradictory
        body = {key: value for key, value in payload.items() if key != "integrity"}
        payload["integrity"] = fingerprint(body)
    elif fault == "corrupt":
        payload["value"] = payload["value"] + 1
    size = len(encoded(payload))
    if fault == "partial":
        return None, size // 2, "partial transfer", 206
    return payload, size, None, 200


class RemoteEvidence:
    can_provision = True

    def __init__(self, private_store):
        self._store = private_store

    def record(self, snapshot, item, value, fault=None, latency_ms=0, bandwidth=50000):
        payload = {"snapshot_id": snapshot, "evidence_id": item["evidence_id"],
                   "source": item["source"], "value": value}
        self._store.insert("remote_payloads", f"{snapshot}/{item['evidence_id']}", {
            "payload": payload | {"integrity": fingerprint(payload)}, "fault": fault,
            "domain": list(item["domain"]), "latency_ms": latency_ms, "bandwidth": bandwidth,
        })

    def fetch(self, snapshot_id, evidence_id, *, timeout_s=None):
        record = self._store.get("remote_payloads", f"{snapshot_id}/{evidence_id}")
        payload, size, error, _ = apply_fault(record)
        if record is None or error == "source unavailable":
            return None, 0, 0.0, "source unavailable"
        latency = record["latency_ms"] + 1000 * size / record["bandwidth"]
        return payload, size, latency, error


class Coordinator:
    def __init__(self, store, remote, engine="auto"):
        self.store = store
        self.remote = remote
        self.engine = engine
        self.lock = RLock()
        self._acquisition_lock = RLock()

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
        exact_keys(schema, ("schema_id", "domain", "version", "definition", "semantic_contract_id"),
                   ("operations",))
        identifier(schema["schema_id"])
        integer(schema["version"], "Schema version", 1)
        identifier(schema["semantic_contract_id"])
        contract = self.require("semantic_contracts", schema["semantic_contract_id"])
        if contract["domain"] != schema["domain"]:
            raise Invalid("Schema and contract domains differ")
        from jsonschema import Draft202012Validator, SchemaError
        try:
            Draft202012Validator.check_schema(schema["definition"])
            if "operations" in schema:
                if not isinstance(schema["operations"], dict):
                    raise Invalid("Schema operations must be a JSON object")
                for op_name, op_schema in schema["operations"].items():
                    if not isinstance(op_name, str) or not op_name:
                        raise Invalid(f"Invalid operation schema name: {op_name!r}")
                    Draft202012Validator.check_schema(op_schema)
            definitions = [schema["definition"], *schema.get("operations", {}).values()]
            while definitions:
                part = definitions.pop()
                if isinstance(part, dict):
                    for name in ("$ref", "$dynamicRef"):
                        if name in part and isinstance(part[name], str) and not part[name].startswith("#"):
                            raise Invalid("Only local JSON Schema references are supported")
                    definitions.extend(part.values())
                elif isinstance(part, list):
                    definitions.extend(part)
        except (TypeError, RecursionError) as error:
            raise Invalid("Invalid or excessively nested JSON Schema") from error
        except SchemaError as error:
            raise Invalid(error.message) from error
        key = schema["schema_id"]
        if "operations" in schema:
            matching = self.store.list("schema_versions", domain=schema["domain"], version=schema["version"],
                                       semantic_contract_id=schema["semantic_contract_id"])
            if any(row["schema_id"] != key and "operations" in row for row in matching):
                raise Invalid("An operation schema is already registered for this contract and version")
        previous = self.store.get("schema_versions", key)
        record = schema | {"content_hash": fingerprint(schema),
                           "created_at": previous["created_at"] if previous else timestamp()}
        self.store.insert("schema_versions", key, record)
        return record

    def validate_event_schema(self, contract, event):
        schemas = self.store.list(
            "schema_versions",
            domain=contract["domain"],
            version=event["schema_version"],
            semantic_contract_id=contract["contract_id"],
        )
        with_ops = [schema for schema in schemas if "operations" in schema]
        if not with_ops:
            if contract.get("require_operation_schema", False):
                raise Invalid("The contract requires a registered operation schema")
            return
        if len(with_ops) > 1:
            ids = sorted(schema["schema_id"] for schema in with_ops)
            raise Invalid(f"Ambiguous registered operation schemas for {contract['contract_id']} v{event['schema_version']}: {ids}")
        schema = with_ops[0]
        from jsonschema import Draft202012Validator, ValidationError
        from referencing import Registry
        from referencing.exceptions import Unresolvable
        op_schema = schema["operations"].get(event["operation"])
        if op_schema is None:
            raise Invalid(f"Schema {schema['schema_id']} does not define operation {event['operation']}")
        try:
            Draft202012Validator(op_schema, registry=Registry()).validate(event["payload"])
        except (Unresolvable, RecursionError) as error:
            raise Invalid("JSON Schema reference could not be resolved safely") from error
        except ValidationError as error:
            raise Invalid(f"Schema validation failed ({schema['schema_id']}): {error.message}") from error

    def validate_document_schema(self, schema_id, document):
        schema = self.require("schema_versions", schema_id)
        from jsonschema import Draft202012Validator, ValidationError
        from referencing import Registry
        from referencing.exceptions import Unresolvable
        try:
            Draft202012Validator(schema["definition"], registry=Registry()).validate(document)
        except (Unresolvable, RecursionError) as error:
            raise Invalid("JSON Schema reference could not be resolved safely") from error
        except ValidationError as error:
            raise Invalid(f"Document schema validation failed ({schema_id}): {error.message}") from error
        return True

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

    def graph(self, scenario, extra=None, *, include_outbox=False):
        items = {}
        if include_outbox:
            items.update((event["event_id"], event)
                         for event in self.store.list("edge_log", scenario=scenario))
        items.update((event["event_id"], event)
                     for event in self.store.list("events", scenario=scenario))
        if extra:
            items[extra["event_id"]] = extra
        parents = {key: set(event["parent_event_ids"]) for key, event in items.items()}
        ordered = topology({key: deps & items.keys() for key, deps in parents.items()})
        ready = set()
        for key in ordered:
            if parents[key] <= ready:
                ready.add(key)
        return items, ready

    def _check_event_causality(self, event):
        key, sequence = event["event_id"], event["local_sequence"]
        replica, scenario = event["replica_id"], event["scenario"]
        for parent in event["parent_event_ids"]:
            identifier(parent)
            known = self.store.get("events", parent) or self.store.get("edge_log", parent)
            if known and (known["scenario"] != scenario or
                          (known["replica_id"] == replica and known["local_sequence"] >= sequence)):
                raise Invalid("Parent has incompatible scenario or local sequence")
        for collection in ("events", "edge_log"):
            for child in self.store.children(key, collection):
                if child["scenario"] != scenario:
                    raise Invalid("Parent scenario is incompatible with a pending child")
                if child["replica_id"] == replica and child["local_sequence"] <= sequence:
                    raise Invalid("Child precedes its parent on the same replica")
            collisions = self.store.list(collection, replica_id=replica, local_sequence=sequence)
            if any(record["event_id"] != key for record in collisions):
                raise Invalid("Duplicate replica sequence")
        self.graph(scenario, event, include_outbox=True)

    def _check_event_payload(self, event):
        contract = self.require("semantic_contracts", event["contract_id"])
        self.validate_event_schema(contract, event)
        validate_payload(event_rule(contract, event), event["payload"])

    def ingest(self, event):
        exact_keys(event, ("event_id", "entity_id", "replica_id", "local_sequence", "schema_version",
                           "operation", "payload", "parent_event_ids", "scenario", "contract_id"))
        for field in ("event_id", "entity_id", "replica_id", "scenario"):
            identifier(event[field])
        number = integer(event["local_sequence"], "Local sequence", 1)
        integer(event["schema_version"], "Schema version", 1)
        parents = event["parent_event_ids"]
        if not isinstance(parents, list):
            raise Invalid("Causal parents must be a list")
        for parent in parents:
            identifier(parent)
        if len(parents) != len(set(parents)):
            raise Invalid("Duplicate causal parents")
        replica = self.require("replicas", event["replica_id"])
        if (replica["scenario"], replica["schema_version"]) != (event["scenario"], event["schema_version"]):
            raise Invalid("Replica and event context differ")
        key = event["event_id"]
        record = event | {"logical_timestamp": number, "content_hash": fingerprint(event)}
        previous = self.store.get("events", key)
        if previous is not None:
            if encoded(previous) != encoded(record):
                raise Invalid(f"Conflicting event identifier: {key}")
            return self.event(key)
        queued = self.store.get("edge_log", key)
        if queued is not None:
            if encoded(queued) != encoded(event):
                raise Invalid(f"Conflicting queued event identifier: {key}")
        else:
            self._check_event_payload(event)
        self._check_event_causality(event)
        self.store.insert("events", key, record)
        return self.event(key)

    def event(self, key):
        record = self.require("events", key)
        _, ready = self.graph(record["scenario"])
        return record | {"ingestion_status": "READY" if key in ready else "PENDING"}

    def append(self, replica_id, entity, operation, payload, contract_id, parents=None, request_id=None):
        replica = self.require("replicas", replica_id)
        identifier(entity)
        parents = [] if parents is None else parents
        if not isinstance(parents, list):
            raise Invalid("Causal parents must be a list")
        for parent in parents:
            identifier(parent)
        key = None
        if request_id is not None:
            identifier(request_id)
            key = "op-" + fingerprint([replica_id, request_id])
            committed = self.store.get("events", key)
            existing = committed or self.store.get("edge_log", key)
            if existing is not None:
                requested = {"replica_id": replica_id, "entity_id": entity, "operation": operation,
                             "payload": payload, "contract_id": contract_id}
                # Implicit predecessor links can make the stored parent set larger.
                if (encoded({field: existing[field] for field in requested}) != encoded(requested)
                        or not set(parents) <= set(existing["parent_event_ids"])):
                    raise Invalid("Operation request identifier is already assigned")
                if committed:
                    return self.event(key)
                return existing | {"ingestion_status": "OFFLINE"}
        entries = self.store.list("edge_log", replica_id=replica_id)
        received = self.store.list("events", replica_id=replica_id)
        last = max(entries + received, key=lambda event: event["local_sequence"], default=None)
        seq = 1 if last is None else last["local_sequence"] + 1
        key = key or identifier(f"{replica_id}:{seq}")
        event = {
            "event_id": key, "entity_id": entity, "replica_id": replica_id,
            "local_sequence": seq, "schema_version": replica["schema_version"],
            "operation": operation, "payload": payload, "scenario": replica["scenario"],
            "contract_id": contract_id,
            "parent_event_ids": sorted(set(parents) | ({last["event_id"]} if last else set())),
        }
        if replica["online"]:
            return self.ingest(event)
        self._check_event_payload(event)
        self._check_event_causality(event)
        self.store.insert("edge_log", key, event)
        return event | {"ingestion_status": "OFFLINE"}

    def set_online(self, replica_id, online, reverse=False):
        replica = self.require("replicas", replica_id) | {"online": online}
        if online:
            entries = sorted(self.store.list("edge_log", replica_id=replica_id),
                             key=lambda event: event["local_sequence"], reverse=reverse)
            for event in entries:
                self.ingest(event)
        self.store.save("replicas", replica_id, replica)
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
        for key in ids:
            identifier(key)
        if not set(ids) <= events.keys():
            raise Invalid("Snapshot references unknown or cross-scenario events")
        selected = [events[key] for key in ids]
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
        snapshot, revision, model = self.context(snapshot_id)
        if model is None:
            raise Invalid("Evidence requires a complete snapshot")
        catalog = self.catalog(snapshot_id)
        if revision["values"]:
            _, _, model = self.context(snapshot_id, {"snapshot_id": snapshot_id, "values": {}})
        seen_batch = set()
        domain_checks = []
        for item in items:
            exact_keys(item, ("evidence_id", "source", "label", "cost", "estimated_bytes", "dependencies",
                              "observation", "domain", "available", "associated_events"))
            integer(item["cost"], "Evidence cost", 0)
            integer(item["estimated_bytes"], "Estimated bytes", 0)
            domain(item["domain"])
            identifier(item["evidence_id"])
            if type(item["available"]) is not bool:
                raise Invalid("Evidence availability must be a Boolean")
            if not isinstance(item["label"], str):
                raise Invalid("Evidence label must be a string")
            if not isinstance(item["dependencies"], list) or not isinstance(item["associated_events"], list):
                raise Invalid("Evidence dependencies and associated_events must be lists")
            for dep in item["dependencies"]:
                identifier(dep)
            if len(item["dependencies"]) != len(set(item["dependencies"])):
                raise Invalid("Duplicate evidence dependencies")
            for event_id in item["associated_events"]:
                identifier(event_id)
            key = item["evidence_id"]
            if key in seen_batch:
                raise Invalid(f"Duplicate evidence catalog item in batch: {key}")
            seen_batch.add(key)
            source = self.require("replicas", item["source"])
            if source["scenario"] != snapshot["scenario"] or not set(item["associated_events"]) <= set(snapshot["event_ids"]):
                raise Invalid("Evidence metadata refers outside the snapshot")
            expression = model.expression(item["observation"], int)
            if key not in catalog:
                domain_checks.append((expression, frozenset(item["domain"])))
            record = item | {"snapshot_id": snapshot_id}
            if key in catalog and encoded(catalog[key]) != encoded(record):
                raise Invalid(f"Conflicting evidence catalog item: {key}")
            catalog[key] = record
        ordered = topology({key: item["dependencies"] for key, item in catalog.items()})
        try:
            self.solver().check_observation_domains(model, domain_checks)
        except Limit as error:
            raise Invalid(f"Could not verify evidence outcome domains: {error}") from error
        for key in ordered:
            self.store.insert("evidence_catalog", f"{snapshot_id}/{key}", catalog[key])
        return list(catalog.values())

    def _check_decision_definition(self, decision_id, version, expression):
        for record in self.store.list("decisions", decision_id=decision_id, decision_version=version):
            if record["status"] != "UNSUPPORTED" and encoded(record["expression"]) != encoded(expression):
                raise Invalid("Decision version is already assigned to a different expression")

    def _compute_candidate_evidence(self, model, catalog_items, base):
        if not model or base.get("status") != "AMBIGUOUS":
            return []
        yes = base["counterexamples"]["true"]["variables"]
        no = base["counterexamples"]["false"]["variables"]
        found = []
        items = {item["evidence_id"]: item for item in catalog_items}
        known = set(base.get("evidence", ()))
        feasible = set(known)
        for key in topology({key: item["dependencies"] for key, item in items.items()}):
            item = items[key]
            if self.available(item) and set(item["dependencies"]) <= feasible:
                feasible.add(key)
            if key in known or key not in feasible:
                continue
            observation = model.expression(item["observation"], int)
            if evaluate(observation, yes) != evaluate(observation, no):
                found.append(item["evidence_id"])
        return sorted(found)

    def certify(self, snapshot_id, decision_id, expression, decision_version=1, timeout_ms=2000, revision_id=None,
                _external_lock=False):
        """Certify a decision; when _external_lock is True, caller does not hold self.lock."""
        identifier(decision_id)
        integer(decision_version, "Decision version", 1)
        _check_depth(expression)
        try:
            encoded(expression)
        except (TypeError, ValueError, RecursionError) as error:
            raise Invalid("Decision expression must be finite JSON") from error
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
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
            catalog_items = list(self.catalog(snapshot_id).values())
            self._check_decision_definition(decision_id, decision_version, expression)
            context = {"decision_id": decision_id, "decision_version": decision_version,
                       "expression": expression, "snapshot_id": snapshot_id,
                       "evidence_revision": revision["revision_id"]}
            cache_key = fingerprint(context)
            previous = self.store.get("decisions", cache_key)
            if previous:
                if model and previous.get("status") == "AMBIGUOUS":
                    return previous | {"candidate_evidence": self._compute_candidate_evidence(model, catalog_items, previous)}
                return previous
        finally:
            if lock_ctx:
                lock_ctx.release()
        # Pure symbolic/finite computation runs outside self.lock so reads never stall.
        solver = self.solver(timeout_ms)
        base = {"status": "UNKNOWN", "reason": "Snapshot completeness is unestablished",
                "counterexamples": {}, "differing_variables": [],
                "engine": solver.name, "solver_calls": 0, "solver_ms": 0.0}
        variables = set()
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
        if lock_ctx:
            lock_ctx.acquire()
        try:
            self._check_decision_definition(decision_id, decision_version, expression)
            previous = self.store.get("decisions", cache_key)
            if previous:
                if model and previous.get("status") == "AMBIGUOUS":
                    return previous | {"candidate_evidence": self._compute_candidate_evidence(
                        model, list(self.catalog(snapshot_id).values()), previous
                    )}
                return previous
            candidate_evidence = self._compute_candidate_evidence(
                model, list(self.catalog(snapshot_id).values()), base | {"evidence": revision["values"]}
            )
            # Deduplicate UNKNOWN outcomes by (context, reason) to prevent unbounded growth.
            key = (fingerprint([cache_key, "UNKNOWN", base.get("reason")])
                   if base["status"] == "UNKNOWN" else cache_key)
            existing_unknown = self.store.get("decisions", key) if base["status"] == "UNKNOWN" else None
            if existing_unknown:
                return existing_unknown
            result = context | base | {
                "result_id": key, "result": {"CERTIFIED_TRUE": True, "CERTIFIED_FALSE": False}.get(base["status"]),
                "contracts": {snap["contract_id"]: snap["contract_hash"]},
                "events": snap["event_ids"], "evidence": sorted(revision["values"]),
                "variables": sorted(variables), "candidate_evidence": candidate_evidence,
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
        finally:
            if lock_ctx:
                lock_ctx.release()

    def history(self, decision_id, snapshot_id=None):
        fields = {"decision_id": decision_id}
        if snapshot_id:
            fields["snapshot_id"] = snapshot_id
        return sorted(self.store.list("decisions", **fields),
                      key=lambda row: (row["created_at"], row.get("result_id", "")))

    def plan(self, snapshot_id, expressions, algorithm, budget=None, timeout_ms=2000, weights=None,
             _external_lock=False):
        if not expressions:
            raise Invalid("Specify at least one decision expression")
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
            try:
                _, revision, model = self.context(snapshot_id)
                status, reason = "UNKNOWN", "Snapshot completeness unestablished"
            except Invalid as error:
                revision, model = self.revision(snapshot_id), None
                status, reason = "UNSUPPORTED", str(error)
            if model is None:
                return {"status": status, "reason": reason, "selected": [],
                        "verified": False, "sufficient": False, "optimal": False,
                        "optimal_plan_found": False, "infeasibility_proven": False,
                        "full_vector_resolvable": None, "has_partial_solution": False,
                        "termination_reason": "unsupported" if status == "UNSUPPORTED" else "incomplete_manifest",
                        "cost": 0, "algorithm": algorithm,
                        "snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"]}
            catalog = list(self.catalog(snapshot_id).values())
            available = [item["evidence_id"] for item in catalog if self.available(item)]
            revision_id = revision["revision_id"]
            selection = Selection(model, [model.expression(expr) for expr in expressions], catalog,
                                  revision["values"], available, weights=weights)
        finally:
            if lock_ctx:
                lock_ctx.release()
        result = selection.plan(algorithm, self.solver(timeout_ms), budget)
        return result | {"snapshot_id": snapshot_id, "evidence_revision": revision_id}

    def acquire(self, snapshot_id, selected, revision_id=None, timeout_ms=2000):
        with self._acquisition_lock, self.lock:
            return self._acquire(snapshot_id, selected, revision_id, timeout_ms)

    def _acquire(self, snapshot_id, selected, revision_id, timeout_ms):
        started = perf_counter_ns()
        integer(timeout_ms, "Acquisition timeout", 1)
        deadline = monotonic() + timeout_ms / 1000
        _, revision, model = self.context(snapshot_id)
        if model is None:
            raise Invalid("Acquisition requires a complete snapshot")
        if revision_id and revision["revision_id"] != revision_id:
            raise Invalid("Evidence revision changed; create a new plan")
        catalog = self.catalog(snapshot_id)
        selected_set = set(selected)
        if not selected_set <= catalog.keys():
            raise Invalid("Unknown evidence selection")
        ordered = topology({key: item["dependencies"] for key, item in catalog.items()})
        selected_ordered = [key for key in ordered if key in selected_set]
        accepted, failures, acquired, attempted = [], [], set(revision["values"]), []
        actual_bytes, modeled_cost, simulated_ms = 0, 0, 0.0
        inconsistent = False
        for key in selected_ordered:
            if key in acquired:
                continue
            item = catalog[key]
            if not set(item["dependencies"]) <= acquired or not self.available(item):
                failures.append({"evidence_id": key, "reason": "unavailable evidence or unmet prerequisites"})
                continue
            remaining = deadline - monotonic()
            if remaining <= 0:
                failures.append({"evidence_id": key, "reason": "acquisition deadline exceeded"})
                continue
            # Only the active acquisition can mutate this evidence revision.
            # Other requests may inspect the coordinator while the source is responding.
            self.lock.release()
            try:
                payload, size, latency, error = self.remote.fetch(snapshot_id, key, timeout_s=remaining)
            finally:
                self.lock.acquire()
            attempted.append(key)
            actual_bytes += size
            simulated_ms += latency
            if error != "source unavailable":
                modeled_cost += item["cost"]
            if not error:
                if not isinstance(payload, dict) or set(payload.keys()) != {
                    "snapshot_id", "evidence_id", "source", "value", "integrity"
                }:
                    error = "malformed evidence payload"
                else:
                    body = {field: payload.get(field) for field in ("snapshot_id", "evidence_id", "source", "value")}
                    if (body["snapshot_id"], body["evidence_id"], body["source"]) != (snapshot_id, key, item["source"]):
                        error = "stale evidence or mismatched source"
                    elif type(body["value"]) is not int or payload.get("integrity") != fingerprint(body):
                        error = "invalid evidence integrity or value"
                    elif body["value"] not in item["domain"]:
                        error = "value outside declared outcome domain"
                    else:
                        expr = ["==", model.expression(item["observation"], int), body["value"]]
                        model.constraints.append(expr)
                        remaining_ms = int((deadline - monotonic()) * 1000)
                        check = "UNKNOWN"
                        if remaining_ms > 0:
                            self.lock.release()
                            try:
                                check = self.solver(remaining_ms).certify(model, True)["status"]
                            finally:
                                self.lock.acquire()
                        if check != "CERTIFIED_TRUE":
                            model.constraints.pop()
                            inconsistent |= check == "INCONSISTENT"
                            error = "inconsistent with model" if check == "INCONSISTENT" else "evidence validation unknown"
            if error:
                failures.append({"evidence_id": key, "reason": error})
                if payload is not None:
                    self.store.insert("evidence_quarantine", uuid4().hex,
                                      {"snapshot_id": snapshot_id, "payload": payload, "reason": error})
                continue
            self.store.insert("acquired_evidence", f"{snapshot_id}/{key}", payload)
            acquired.add(key)
            accepted.append(key)
        updated = self.revision(snapshot_id)
        result = {
            "acquisition_id": uuid4().hex, "snapshot_id": snapshot_id,
            "selected": selected_ordered, "attempted": attempted, "accepted": accepted, "failures": failures,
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
        if any(key not in after["values"] or encoded(after["values"][key]) != encoded(value)
               for key, value in before["values"].items()):
            raise Invalid("Current evidence revision is not a consistent refinement of the previous revision")
        changed = after["values"].keys() - before["values"].keys()
        latest = {}
        for record in sorted(self.store.list("decisions", snapshot_id=snapshot_id),
                             key=lambda d: (d["created_at"], d.get("result_id", ""))):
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
            wanted_tokens = {f"variable:{variable}" for variable in impacted}
            for link in self.store.list("decision_dependencies", snapshot_id=snapshot_id):
                if link["token"] in wanted_tokens and link["result_id"] in current_keys:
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
        for record in sorted(self.store.list("decisions", snapshot_id=snapshot_id),
                             key=lambda row: (row["created_at"], row.get("result_id", ""))):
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
        if not getattr(self.remote, "can_provision", True):
            raise Invalid("This coordinator uses an external evidence source. Provision demo data at the source.")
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
