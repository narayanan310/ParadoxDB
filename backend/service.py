import json
import re
from datetime import datetime, timezone
from threading import RLock
from time import perf_counter_ns
from uuid import uuid4

from .contracts import compile_model, domain, event_rule, exact_keys, integer, validate_contract, validate_payload
from .evidence import UNBILLABLE_ERRORS, RemoteEvidence, apply_fault, sign_envelope, verify_envelope
from .fixtures import DOMAIN_METADATA, seed_fintech, seed_warehouse
from .logic import Invalid, Limit, Model, Solver, evaluate, refs
from .optimization import DEFAULT_MAX_ITEMS, DEFAULT_PAIR_LIMIT, DEFAULT_WORLD_LIMIT, Selection, topology
from .storage import encoded, fingerprint


class Missing(LookupError):
    pass


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_/:@-]{1,160}", value):
        raise Invalid(f"Invalid identifier: {value!r}")
    return value


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def _clone_model(model):
    """Shallow-copy Model so concurrent constraint appends cannot mutate the pinned context."""
    return Model(dict(model.domains), list(model.constraints), dict(model.state), dict(model.aliases))


class Coordinator:
    def __init__(self, store, remote, engine="auto", hmac_key=None):
        self.store = store
        self.remote = remote
        self.engine = engine
        self.hmac_key = hmac_key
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
        exact_keys(schema, ("schema_id", "domain", "version", "definition", "semantic_contract_id"),
                   ("operations",))
        identifier(schema["schema_id"])
        integer(schema["version"], "Schema version", 1)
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
        except SchemaError as error:
            raise Invalid(error.message) from error
        key = schema["schema_id"]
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
            return
        if len(with_ops) > 1:
            ids = sorted(schema["schema_id"] for schema in with_ops)
            raise Invalid(f"Ambiguous registered operation schemas for {contract['contract_id']} v{event['schema_version']}: {ids}")
        schema = with_ops[0]
        from jsonschema import Draft202012Validator, ValidationError
        op_schema = schema["operations"].get(event["operation"])
        if op_schema is None:
            raise Invalid(f"Schema {schema['schema_id']} does not define operation {event['operation']}")
        try:
            Draft202012Validator(op_schema).validate(event["payload"])
        except ValidationError as error:
            raise Invalid(f"Schema validation failed ({schema['schema_id']}): {error.message}") from error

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

    def _check_causal_neighbors(self, key, event, number):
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
        self.validate_event_schema(contract, event)
        validate_payload(event_rule(contract, event), event["payload"])
        key = event["event_id"]
        previous = self.store.get("events", key)
        record = event | {"logical_timestamp": number, "content_hash": fingerprint(event)}
        if previous:
            if encoded(previous) != encoded(record):
                raise Invalid(f"Conflicting event identifier: {key}")
        else:
            self._check_causal_neighbors(key, event, number)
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
        contract = self.require("semantic_contracts", contract_id)
        self.validate_event_schema(contract, event)
        validate_payload(event_rule(contract, event), payload)
        self._check_causal_neighbors(key, event, seq)
        self.graph(event["scenario"], event | {"logical_timestamp": seq, "content_hash": fingerprint(event)})
        if replica["online"]:
            ingested = self.ingest(event)
            self.store.insert("edge_log", key, event)
            return ingested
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
        snapshot, _, model = self.context(snapshot_id)
        if model is None:
            raise Invalid("Evidence requires a complete snapshot")
        catalog = self.catalog(snapshot_id)
        seen_batch = set()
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
            if len(item["dependencies"]) != len(set(item["dependencies"])):
                raise Invalid("Duplicate evidence dependencies")
            for dep in item["dependencies"]:
                identifier(dep)
            for event_id in item["associated_events"]:
                identifier(event_id)
            key = item["evidence_id"]
            if key in seen_batch:
                raise Invalid(f"Duplicate evidence catalog item in batch: {key}")
            seen_batch.add(key)
            source = self.require("replicas", item["source"])
            if source["scenario"] != snapshot["scenario"] or not set(item["associated_events"]) <= set(snapshot["event_ids"]):
                raise Invalid("Evidence metadata refers outside the snapshot")
            model.expression(item["observation"], int)
            record = item | {"snapshot_id": snapshot_id}
            if key in catalog and encoded(catalog[key]) != encoded(record):
                raise Invalid(f"Conflicting evidence catalog item: {key}")
            catalog[key] = record
        for key in topology({key: item["dependencies"] for key, item in catalog.items()}):
            self.store.insert("evidence_catalog", f"{snapshot_id}/{key}", catalog[key])
        return list(catalog.values())

    def _compute_candidate_evidence(self, model, catalog_items, base):
        if not model or base.get("status") != "AMBIGUOUS":
            return []
        yes = base["counterexamples"]["true"]["variables"]
        no = base["counterexamples"]["false"]["variables"]
        found = []
        for item in catalog_items:
            observation = model.expression(item["observation"], int)
            if evaluate(observation, yes) != evaluate(observation, no):
                found.append(item["evidence_id"])
        return sorted(found)

    def certify(self, snapshot_id, decision_id, expression, decision_version=1, timeout_ms=2000, revision_id=None,
                _external_lock=False):
        """Certify a decision; when _external_lock is True, caller does not hold self.lock."""
        identifier(decision_id)
        integer(decision_version, "Decision version", 1)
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
                candidate_evidence = self._compute_candidate_evidence(model, catalog_items, base)
        if lock_ctx:
            lock_ctx.acquire()
        try:
            previous = self.store.get("decisions", cache_key)
            if previous:
                if model and previous.get("status") == "AMBIGUOUS":
                    return previous | {"candidate_evidence": self._compute_candidate_evidence(
                        model, list(self.catalog(snapshot_id).values()), previous
                    )}
                return previous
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

    def expression_bounds(self, snapshot_id, expression, timeout_ms=2000, revision_id=None, _external_lock=False):
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
            revision = self.require("evidence_revisions", revision_id) if revision_id else None
            _, revision, model = self.context(snapshot_id, revision)
            if model is None:
                return {"status": "UNKNOWN", "min_val": None, "max_val": None, "ambiguous": None,
                        "reason": "Snapshot completeness is unestablished",
                        "snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"],
                        "engine": self.solver(timeout_ms).name, "solver_calls": 0, "solver_ms": 0.0}
            compiled = model.expression(expression, int)
            rev_id = revision["revision_id"]
        finally:
            if lock_ctx:
                lock_ctx.release()
        bounds = self.solver(timeout_ms).expression_bounds(model, compiled)
        return bounds | {"snapshot_id": snapshot_id, "evidence_revision": rev_id, "expression": expression}

    def plan(self, snapshot_id, expressions, algorithm, budget=None, timeout_ms=2000, weights=None,
             world_limit=DEFAULT_WORLD_LIMIT, pair_limit=DEFAULT_PAIR_LIMIT, max_items=DEFAULT_MAX_ITEMS,
             revision_id=None, _external_lock=False):
        if not expressions:
            raise Invalid("Specify at least one decision expression")
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
            pinned_rev = self.require("evidence_revisions", revision_id) if revision_id else None
            try:
                _, revision, model = self.context(snapshot_id, pinned_rev)
                status, reason = "UNKNOWN", "Snapshot completeness unestablished"
            except Invalid as error:
                revision, model = pinned_rev or self.revision(snapshot_id), None
                status, reason = "UNSUPPORTED", str(error)
            if model is None:
                return {"status": status, "reason": reason, "selected": [],
                        "verified": False, "sufficient": False, "optimal": False,
                        "full_vector_resolvable": None, "has_partial_solution": False,
                        "termination_reason": "inconsistent" if status == "UNSUPPORTED" else "limit",
                        "cost": 0, "algorithm": algorithm,
                        "world_limit": world_limit, "pair_limit": pair_limit, "max_items": max_items,
                        "snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"]}
            catalog = list(self.catalog(snapshot_id).values())
            available = [item["evidence_id"] for item in catalog if self.available(item)]
            revision_id = revision["revision_id"]
            selection = Selection(model, [model.expression(expr) for expr in expressions], catalog,
                                  revision["values"], available, weights=weights)
        finally:
            if lock_ctx:
                lock_ctx.release()
        result = selection.plan(algorithm, self.solver(timeout_ms), budget,
                                max_items=max_items, limit=world_limit, pair_limit=pair_limit)
        return result | {"snapshot_id": snapshot_id, "evidence_revision": revision_id}

    def adaptive_session_step(self, snapshot_id, expressions, algorithm="ces_adaptive_exact",
                              budget=None, timeout_ms=2000, weights=None,
                              world_limit=DEFAULT_WORLD_LIMIT, pair_limit=DEFAULT_PAIR_LIMIT,
                              max_items=DEFAULT_MAX_ITEMS, acquire=False, revision_id=None,
                              _external_lock=False):
        """Plan (and optionally execute) one adaptive evidence acquisition step."""
        if not expressions:
            raise Invalid("Specify at least one decision expression")
        if algorithm not in ("ces_adaptive_exact", "ces_adaptive", "ec2", "symbolic_partial"):
            raise Invalid(f"Unsupported adaptive session algorithm: {algorithm}")
        cap_meta = (
            {"world_limit": None, "pair_limit": None, "max_items": None, "iterations_limit": 150}
            if algorithm == "symbolic_partial" else
            {"world_limit": world_limit, "pair_limit": pair_limit, "max_items": max_items}
        )
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
            revision = self.require("evidence_revisions", revision_id) if revision_id else None
            _, revision, model = self.context(snapshot_id, revision)
            if model is None:
                return {"status": "UNKNOWN", "done": True, "next_evidence": None, "bundle": [],
                        "rationale": {"reason": "Snapshot completeness is unestablished"},
                        "snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"],
                        **cap_meta}
            catalog = list(self.catalog(snapshot_id).values())
            available = [item["evidence_id"] for item in catalog if self.available(item)]
            rev_id = revision["revision_id"]
            selection = Selection(model, [model.expression(expr) for expr in expressions], catalog,
                                  revision["values"], available, weights=weights)
        finally:
            if lock_ctx:
                lock_ctx.release()
        inner = {
            "ces_adaptive_exact": "exact_partial",
            "ces_adaptive": "greedy",
            "ec2": "ec2",
            "symbolic_partial": "symbolic_partial",
        }[algorithm]
        try:
            step = selection.adaptive_step(inner, self.solver(timeout_ms), budget=budget,
                                           max_items=max_items, limit=world_limit, pair_limit=pair_limit)
        except Limit as error:
            return {"status": "UNKNOWN", "done": True, "next_evidence": None, "bundle": [],
                    "rationale": {"reason": str(error)},
                    "algorithm": algorithm, "snapshot_id": snapshot_id, "evidence_revision": rev_id,
                    **cap_meta}
        payload = step | {
            "algorithm": algorithm, "snapshot_id": snapshot_id, "evidence_revision": rev_id,
            **cap_meta,
        }
        if acquire and step["bundle"]:
            acq = self.acquire(snapshot_id, step["bundle"], revision_id=rev_id,
                               timeout_ms=timeout_ms, _external_lock=_external_lock)
            payload["acquisition"] = acq
            payload["evidence_revision"] = acq["evidence_revision"]
        return payload

    def acquire(self, snapshot_id, selected, revision_id=None, timeout_ms=2000, _external_lock=False):
        started = perf_counter_ns()
        lock_ctx = self.lock if _external_lock else None
        # Phase A: pin snapshot context, catalog, and availability under lock.
        if lock_ctx:
            lock_ctx.acquire()
        try:
            _, initial_revision, model = self.context(snapshot_id)
            if model is None:
                raise Invalid("Acquisition requires a complete snapshot")
            if revision_id and initial_revision["revision_id"] != revision_id:
                raise Invalid("Evidence revision changed; create a new plan")
            catalog = self.catalog(snapshot_id)
            selected_set = set(selected)
            if not selected_set <= catalog.keys():
                raise Invalid("Unknown evidence selection")
            ordered = topology({key: item["dependencies"] for key, item in catalog.items()})
            selected_ordered = [key for key in ordered if key in selected_set]
            availability_map = {key: self.available(catalog[key]) for key in selected_ordered}
            model_copy = _clone_model(model)
            acquired = set(initial_revision["values"])
        finally:
            if lock_ctx:
                lock_ctx.release()
        # Phase B: execute remote fetches and validation/SMT checks without holding self.lock.
        accepted, failures, attempted = [], [], []
        accepted_payloads, quarantine_entries = [], []
        actual_bytes, modeled_cost, simulated_ms = 0, 0, 0.0
        inconsistent = False
        for key in ordered:
            if key in acquired or key not in selected_set:
                continue
            item = catalog[key]
            if not set(item["dependencies"]) <= acquired or not availability_map.get(key, False):
                failures.append({"evidence_id": key, "reason": "unavailable evidence or unmet prerequisites"})
                continue
            try:
                payload, size, latency, error = self.remote.fetch(snapshot_id, key, timeout_ms=timeout_ms)
            except TypeError:
                payload, size, latency, error = self.remote.fetch(snapshot_id, key)
            attempted.append(key)
            actual_bytes += size
            simulated_ms += latency
            if not (error and size == 0 and (error in UNBILLABLE_ERRORS or error.startswith("http error "))):
                modeled_cost += item["cost"]
            if not error:
                base_keys = {"snapshot_id", "evidence_id", "source", "value", "integrity"}
                expected_keys = (base_keys | {"signature"}) if self.hmac_key else base_keys
                if not isinstance(payload, dict):
                    error = "malformed evidence payload"
                elif self.hmac_key and "signature" not in payload:
                    error = "signature_invalid"
                elif not self.hmac_key and "signature" in payload and set(payload.keys()) == base_keys | {"signature"}:
                    error = "signature_invalid"
                elif set(payload.keys()) != expected_keys:
                    error = "malformed evidence payload"
                else:
                    body = {field: payload.get(field) for field in ("snapshot_id", "evidence_id", "source", "value")}
                    if (body["snapshot_id"], body["evidence_id"], body["source"]) != (snapshot_id, key, item["source"]):
                        error = "stale evidence or mismatched source"
                    elif payload.get("integrity") != fingerprint(body) or type(body["value"]) is not int:
                        error = "invalid evidence integrity or value"
                    elif self.hmac_key and not verify_envelope(
                        body | {"integrity": payload["integrity"]}, payload.get("signature"), self.hmac_key
                    ):
                        error = "signature_invalid"
                    elif body["value"] not in item["domain"]:
                        error = "value outside declared outcome domain"
                    else:
                        expr = ["==", model_copy.expression(item["observation"], int), body["value"]]
                        model_copy.constraints.append(expr)
                        check = self.solver(timeout_ms).certify(model_copy, True)["status"]
                        if check != "CERTIFIED_TRUE":
                            model_copy.constraints.pop()
                            inconsistent |= check == "INCONSISTENT"
                            error = "inconsistent with model" if check == "INCONSISTENT" else "evidence validation unknown"
            if error:
                failures.append({"evidence_id": key, "reason": error})
                if payload is not None or (error == "malformed evidence payload" and size > 0):
                    quarantine_entries.append({"snapshot_id": snapshot_id, "payload": payload, "reason": error})
                continue
            accepted_payloads.append((key, payload))
            acquired.add(key)
            accepted.append(key)
        # Phase C: commit under lock with optimistic revision verification.
        # Validate concurrent merges outside self.lock so reads never stall on SMT.
        final_accepted = []
        current_revision = None
        for _attempt in range(3):
            if lock_ctx:
                lock_ctx.acquire()
            try:
                current_revision = self.revision(snapshot_id)
                if revision_id and current_revision["revision_id"] != revision_id:
                    for entry in quarantine_entries:
                        self.store.insert("evidence_quarantine", uuid4().hex, entry)
                    raise Invalid("Evidence revision changed during acquisition; create a new plan")
                concurrent_change = current_revision["revision_id"] != initial_revision["revision_id"]
                if not (concurrent_change and accepted_payloads):
                    for entry in quarantine_entries:
                        self.store.insert("evidence_quarantine", uuid4().hex, entry)
                    quarantine_entries.clear()
                    for key, payload in accepted_payloads:
                        self.store.insert("acquired_evidence", f"{snapshot_id}/{key}", payload)
                        final_accepted.append(key)
                    break
                checked_rev_id = current_revision["revision_id"]
                _, _, merged_model = self.context(snapshot_id, current_revision)
                merged_copy = _clone_model(merged_model)
                rev_values = dict(current_revision["values"])
            finally:
                if lock_ctx:
                    lock_ctx.release()
            # Perform concurrent merge validation outside self.lock.
            staged_ok, staged_fail, staged_quarantine = [], [], []
            staged_inconsistent = False
            for key, payload in accepted_payloads:
                if key in rev_values:
                    if encoded(rev_values[key]) != encoded(payload["value"]):
                        staged_fail.append({"evidence_id": key, "reason": "inconsistent with model"})
                        staged_quarantine.append(
                            {"snapshot_id": snapshot_id, "payload": payload, "reason": "inconsistent with model"}
                        )
                        staged_inconsistent = True
                        continue
                    staged_ok.append((key, payload, False))
                    continue
                if merged_copy is not None:
                    item = catalog[key]
                    expr = ["==", merged_copy.expression(item["observation"], int), payload["value"]]
                    merged_copy.constraints.append(expr)
                    check = self.solver(timeout_ms).certify(merged_copy, True)["status"]
                    if check != "CERTIFIED_TRUE":
                        merged_copy.constraints.pop()
                        staged_inconsistent |= check == "INCONSISTENT"
                        reason = "inconsistent with model" if check == "INCONSISTENT" else "evidence validation unknown"
                        staged_fail.append({"evidence_id": key, "reason": reason})
                        staged_quarantine.append({"snapshot_id": snapshot_id, "payload": payload, "reason": reason})
                        continue
                staged_ok.append((key, payload, True))
            if lock_ctx:
                lock_ctx.acquire()
            try:
                latest_rev = self.revision(snapshot_id)
                if latest_rev["revision_id"] != checked_rev_id:
                    continue
                current_revision = latest_rev
                failures.extend(staged_fail)
                quarantine_entries.extend(staged_quarantine)
                inconsistent |= staged_inconsistent
                for entry in quarantine_entries:
                    self.store.insert("evidence_quarantine", uuid4().hex, entry)
                quarantine_entries.clear()
                for key, payload, needs_insert in staged_ok:
                    if needs_insert:
                        self.store.insert("acquired_evidence", f"{snapshot_id}/{key}", payload)
                    final_accepted.append(key)
                break
            finally:
                if lock_ctx:
                    lock_ctx.release()
        else:
            if lock_ctx:
                lock_ctx.acquire()
            try:
                for entry in quarantine_entries:
                    self.store.insert("evidence_quarantine", uuid4().hex, entry)
            finally:
                if lock_ctx:
                    lock_ctx.release()
            raise Invalid("Evidence revision kept changing during acquisition; retry")
        if lock_ctx:
            lock_ctx.acquire()
        try:
            for entry in quarantine_entries:
                self.store.insert("evidence_quarantine", uuid4().hex, entry)
            updated = self.revision(snapshot_id)
            if inconsistent:
                acq_status = "INCONSISTENT"
            elif failures and not final_accepted:
                acq_status = "FAILED"
            elif failures:
                acq_status = "PARTIAL"
            else:
                acq_status = "COMPLETE"
            result = {
                "acquisition_id": uuid4().hex, "snapshot_id": snapshot_id,
                "selected": selected_ordered, "attempted": attempted,
                "accepted": final_accepted, "failures": failures,
                "modeled_cost": modeled_cost, "actual_bytes": actual_bytes, "simulated_ms": simulated_ms,
                "elapsed_ms": (perf_counter_ns() - started) / 1e6,
                "status": acq_status,
                "previous_revision": current_revision["revision_id"], "evidence_revision": updated["revision_id"],
            }
            self.store.insert("acquisition_logs", result["acquisition_id"], result)
            return result
        finally:
            if lock_ctx:
                lock_ctx.release()

    def replay(self, snapshot_id, previous_revision, full=False, mode="refinement", target_snapshot_id=None,
               _external_lock=False):
        if mode != "refinement":
            return self.reconstruct(snapshot_id, previous_revision, mode, target_snapshot_id,
                                    _external_lock=_external_lock)
        if target_snapshot_id is not None:
            raise Invalid("Use counterfactual or new_snapshot mode for a different snapshot")
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
            before = self.require("evidence_revisions", previous_revision)
            _, after, model = self.context(snapshot_id)
            if before["snapshot_id"] != snapshot_id:
                raise Invalid("Replay requires the original snapshot")
            if any(key not in after["values"] or encoded(after["values"][key]) != encoded(value)
                   for key, value in before["values"].items()):
                raise Invalid("Current evidence revision is not a consistent refinement of the previous revision")
            changed = after["values"].keys() - before["values"].keys()
            latest = {}
            for record in sorted(self.store.decisions_for_revision(snapshot_id, previous_revision),
                                 key=lambda d: (d["created_at"], d.get("result_id", ""))):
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
                wanted_tokens = [f"variable:{variable}" for variable in sorted(impacted)]
                for result_id in self.store.lookup_dependencies(snapshot_id, wanted_tokens):
                    if result_id in current_keys:
                        relevant.add(current_keys[result_id])
                relevant.update(key for key, old in latest.items() if old["status"] == "UNKNOWN")
            to_eval = []
            for key, version in sorted(relevant):
                old = latest[key, version]
                if not full and old["status"] in ("CERTIFIED_TRUE", "CERTIFIED_FALSE"):
                    continue
                to_eval.append((key, version, old))
        finally:
            if lock_ctx:
                lock_ctx.release()
        results = []
        for key, version, old in to_eval:
            result = self.certify(snapshot_id, key, old["expression"], old["decision_version"],
                                  revision_id=after["revision_id"], _external_lock=_external_lock)
            if (old["status"] in ("CERTIFIED_TRUE", "CERTIFIED_FALSE")
                    and result["status"] not in (old["status"], "UNKNOWN")):
                raise RuntimeError("A certificate changed under consistent evidence refinement")
            results.append({"decision_id": key, "previous": old["status"], "current": result["status"], "result": result})
        report = {"mode": "refinement", "snapshot_id": snapshot_id, "previous_revision": previous_revision,
                  "evidence_revision": after["revision_id"], "reevaluated": results,
                  "examined": len(latest), "changed_evidence": sorted(changed)}
        if lock_ctx:
            lock_ctx.acquire()
        try:
            self.store.insert("replay_logs", uuid4().hex, report)
        finally:
            if lock_ctx:
                lock_ctx.release()
        return report

    def reconstruct(self, snapshot_id, revision_id, mode, target_snapshot_id, _external_lock=False):
        lock_ctx = self.lock if _external_lock else None
        if lock_ctx:
            lock_ctx.acquire()
        try:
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
            for record in sorted(self.store.decisions_for_revision(snapshot_id, revision_id),
                                 key=lambda row: (row["created_at"], row.get("result_id", ""))):
                definitions[(record["decision_id"], record["decision_version"])] = record
            to_eval = [(key, version, definitions[key, version]) for key, version in sorted(definitions)]
        finally:
            if lock_ctx:
                lock_ctx.release()
        results = []
        for key, version, old in to_eval:
            current = self.certify(target["snapshot_id"], key, old["expression"], version,
                                   revision_id=target_revision["revision_id"],
                                   _external_lock=_external_lock)
            results.append({"decision_id": key, "previous": old["status"], "current": current["status"],
                            "result": current})
        report = {"mode": mode, "snapshot_id": snapshot_id, "target_snapshot_id": target["snapshot_id"],
                  "previous_revision": revision_id, "evidence_revision": target_revision["revision_id"],
                  "reevaluated": results, "examined": len(definitions)}
        if lock_ctx:
            lock_ctx.acquire()
        try:
            self.store.insert("replay_logs", uuid4().hex, report)
        finally:
            if lock_ctx:
                lock_ctx.release()
        return report

    def seed(self, availability=True, fault=None, category=1, expanded=False, domain="warehouse"):
        if domain == "fintech":
            return seed_fintech(self, availability=availability, fault=fault, tier=category, expanded=expanded)
        if domain != "warehouse":
            raise Invalid(f"Unsupported scenario domain: {domain}")
        return seed_warehouse(self, availability=availability, fault=fault, category=category, expanded=expanded)

    def seed_fintech(self, availability=True, fault=None, tier=1, expanded=False):
        return seed_fintech(self, availability=availability, fault=fault, tier=tier, expanded=expanded)
