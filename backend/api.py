"""Local research API and dashboard entry point."""

import json
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from .logic import Invalid
from .service import Coordinator, Missing, RemoteEvidence
from .storage import connect


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Replica(Input):
    replica_id: str
    scenario: str
    schema_version: int
    online: bool = True


class Event(Input):
    event_id: str
    entity_id: str
    replica_id: str
    local_sequence: int = Field(ge=1)
    schema_version: int = Field(ge=1)
    operation: str
    payload: dict[str, int]
    parent_event_ids: list[str] = Field(default_factory=list)
    scenario: str
    contract_id: str


class Append(Input):
    entity_id: str
    operation: str
    payload: dict[str, int]
    contract_id: str
    parents: list[str] = Field(default_factory=list)
    request_id: str | None = None


class Snapshot(Input):
    scenario: str
    contract_id: str
    entity_scope: list[str] = Field(min_length=1)
    event_ids: list[str]
    manifest_complete: bool


class Decision(Input):
    snapshot_id: str
    decision_id: str
    expression: JsonValue
    decision_version: int = Field(default=1, ge=1)
    timeout_ms: int = Field(default=2000, ge=1, le=30000)
    revision_id: str | None = None


class Replay(Input):
    snapshot_id: str
    previous_revision: str
    full: bool = False
    mode: Literal["refinement", "original", "counterfactual", "new_snapshot"] = "refinement"
    target_snapshot_id: str | None = None


class Plan(Input):
    snapshot_id: str
    expressions: list[JsonValue] = Field(min_length=1, max_length=64)
    algorithm: Literal["exact", "exact_partial", "greedy", "symbolic", "blind"] = "exact"
    budget: int | None = Field(default=None, ge=0)
    timeout_ms: int = Field(default=2000, ge=1, le=30000)
    weights: list[Annotated[int, Field(gt=0, le=1_000_000)]] | None = Field(default=None, max_length=64)


class EvidenceMetadata(Input):
    evidence_id: str
    source: str
    label: str
    cost: int = Field(ge=0)
    estimated_bytes: int = Field(ge=0)
    dependencies: list[str]
    observation: JsonValue
    domain: list[int]
    available: bool = True
    associated_events: list[str]


class EvidenceRegistration(Input):
    snapshot_id: str
    items: list[EvidenceMetadata] = Field(min_length=1, max_length=512)


class Acquire(Input):
    snapshot_id: str
    selected: list[str] = Field(max_length=512)
    revision_id: str | None = None
    timeout_ms: int = Field(default=2000, ge=1, le=30000)


class Scenario(Input):
    availability: bool = True
    category: Literal[0, 1] = 1
    fault: Literal["partial", "stale", "corrupt", "invalid_domain", "malformed", "conflict", "unavailable"] | None = None
    expanded: bool = False


def create_app(coordinator=None):
    if coordinator is None:
        remote_url = os.getenv("PARADOX_REMOTE_URL")
        public, private = connect(include_private=not remote_url)
        if remote_url:
            from .remote_http import HttpRemoteEvidence
            gateway = HttpRemoteEvidence(remote_url, timeout_s=float(os.getenv("PARADOX_REMOTE_TIMEOUT_S", "2.0")))
        else:
            gateway = RemoteEvidence(private)
        coordinator = Coordinator(public, gateway, os.getenv("PARADOX_ENGINE", "auto"))
    app = FastAPI(title="ParadoxDB", version="0.1.0")
    app.state.coordinator = coordinator
    c = coordinator

    @app.exception_handler(Invalid)
    @app.exception_handler(Missing)
    async def domain_error(_request: Request, error):
        code = 404 if isinstance(error, Missing) else 422
        return JSONResponse({"error": type(error).__name__, "message": str(error)}, status_code=code)

    @app.exception_handler(RequestValidationError)
    async def request_error(_request: Request, error):
        details = [{"path": entry["loc"], "message": entry["msg"]} for entry in error.errors()]
        return JSONResponse({"error": "InvalidRequest", "message": "Invalid request", "details": details},
                            status_code=422)

    @app.get("/health")
    def health():
        return {"status": "ok", "engine": c.solver().name, "storage": type(c.store).__name__, "local": True}

    @app.post("/schemas")
    def add_schema(body: dict):
        with c.lock:
            return c.put_schema(body)

    @app.get("/schemas")
    def schemas():
        with c.lock:
            return c.store.list("schema_versions")

    @app.get("/contracts")
    def contracts():
        with c.lock:
            return c.store.list("semantic_contracts")

    @app.post("/contracts")
    def add_contract(body: dict):
        with c.lock:
            return c.put_contract(body)

    @app.post("/replicas")
    def add_replica(body: Replica):
        with c.lock:
            return c.put_replica(body.replica_id, body.scenario, body.schema_version, body.online)

    @app.get("/replicas")
    def replicas(scenario: str):
        with c.lock:
            return c.store.list("replicas", scenario=scenario)

    @app.post("/replicas/{replica_id}/disconnect")
    def disconnect(replica_id: str):
        with c.lock:
            return c.set_online(replica_id, False)

    @app.post("/replicas/{replica_id}/reconnect")
    def reconnect(replica_id: str, reverse: bool = False):
        with c.lock:
            return c.set_online(replica_id, True, reverse)

    @app.post("/replicas/{replica_id}/operations")
    def append(replica_id: str, body: Append):
        with c.lock:
            return c.append(replica_id, **body.model_dump())

    @app.post("/events")
    def ingest(body: Event):
        with c.lock:
            return c.ingest(body.model_dump())

    @app.get("/events")
    def events(scenario: str):
        with c.lock:
            records, ready = c.graph(scenario)
            return [event | {"ingestion_status": "READY" if key in ready else "PENDING"}
                    for key, event in sorted(records.items())]

    @app.get("/events/{event_id}")
    def get_event(event_id: str):
        with c.lock:
            return c.event(event_id)

    @app.post("/snapshots")
    def snapshot(body: Snapshot):
        with c.lock:
            return c.snapshot(**body.model_dump())

    @app.get("/snapshots/{snapshot_id}")
    def get_snapshot(snapshot_id: str):
        with c.lock:
            return c.require("snapshots", snapshot_id) | {"revision": c.revision(snapshot_id)["revision_id"]}

    @app.get("/snapshots/{snapshot_id}/model")
    def symbolic_model(snapshot_id: str):
        with c.lock:
            snapshot, revision, model = c.context(snapshot_id)
            return {"snapshot_id": snapshot_id, "evidence_revision": revision["revision_id"],
                    "complete": snapshot["complete"], "domains": model.domains if model else {},
                    "constraints": model.constraints if model else [], "state": model.state if model else {}}

    @app.post("/decisions/certify")
    @app.post("/decisions/recertify")
    def certify(body: Decision):
        return c.certify(**body.model_dump(), _external_lock=True)

    @app.get("/decisions/{decision_id}")
    def history(decision_id: str):
        with c.lock:
            records = c.history(decision_id)
            if not records:
                raise Missing(f"Unknown decision: {decision_id}")
            return records

    @app.get("/provenance/{decision_id}")
    def provenance(decision_id: str):
        with c.lock:
            records = c.history(decision_id)
            if not records:
                raise Missing(f"Unknown decision: {decision_id}")
            return {"history": records,
                    "dependencies": c.store.list("decision_dependencies", decision_id=decision_id)}

    @app.get("/evidence/catalog")
    def catalog(snapshot_id: str):
        with c.lock:
            c.require("snapshots", snapshot_id)
            return [item | {"available": c.available(item)} for item in c.catalog(snapshot_id).values()]

    @app.post("/evidence/catalog")
    def register_evidence(body: EvidenceRegistration):
        with c.lock:
            return c.add_catalog(body.snapshot_id, [item.model_dump() for item in body.items])

    @app.post("/evidence/plan")
    def plan(body: Plan):
        return c.plan(**body.model_dump(), _external_lock=True)

    @app.post("/evidence/acquire")
    def acquire(body: Acquire):
        return c.acquire(**body.model_dump())

    @app.post("/replay")
    def replay(body: Replay):
        with c.lock:
            return c.replay(**body.model_dump())

    @app.post("/simulator/scenarios")
    def scenario(body: Scenario):
        with c.lock:
            return c.seed(**body.model_dump())

    @app.get("/metrics")
    def metrics(scenario: str, snapshot_id: str):
        with c.lock:
            snap = c.require("snapshots", snapshot_id)
            if snap["scenario"] != scenario:
                raise Invalid("Metric snapshot belongs to another scenario")
            replicas = c.store.list("replicas", scenario=scenario)
            records, ready = c.graph(scenario)
            logs = c.store.list("acquisition_logs", snapshot_id=snapshot_id)
            latest = {}
            for record in sorted(c.store.list("decisions", snapshot_id=snapshot_id),
                                 key=lambda row: (row["created_at"], row.get("result_id", ""))):
                latest[record["decision_id"]] = record["status"]
            return {
                "replicas_online": sum(replica["online"] for replica in replicas),
                "replicas_total": len(replicas), "pending": len(records) - len(ready), "events": len(records),
                "decisions": latest, "actual_bytes": sum(log["actual_bytes"] for log in logs),
                "modeled_cost": sum(log["modeled_cost"] for log in logs),
            }

    @app.get("/benchmarks")
    def benchmarks():
        configured = os.getenv("PARADOX_RESULTS_DIR")
        base = Path(configured) if configured else Path(__file__).resolve().parent.parent / "results"
        path = base / "processed" / "summary.json"
        if not path.exists():
            return {"runs": 0, "methods": []}
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            raise Invalid(f"Invalid benchmark summary file: {error}") from error

    frontend = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="dashboard")
    return app
