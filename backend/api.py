"""Local research API and dashboard entry point."""

import json
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .logic import Invalid, Limit
from .schemas import (
    Acquire, AdaptiveStepRequest, Append, BoundsRequest, ContractInput, Decision,
    Event, EvidenceRegistration, Plan, Replay, Replica, Scenario, SchemaInput, Snapshot,
    check_json_depth as _check_json_depth,
)
from .service import DOMAIN_METADATA, Coordinator, Missing, RemoteEvidence
from .storage import connect


def create_app(coordinator=None):
    if coordinator is None:
        public, private = connect()
        hmac_key = os.getenv("PARADOX_EVIDENCE_HMAC_KEY") or None
        remote_url = os.getenv("PARADOX_REMOTE_URL")
        if remote_url:
            from .remote_http import HttpRemoteEvidence
            gateway = HttpRemoteEvidence(
                remote_url, timeout_s=float(os.getenv("PARADOX_REMOTE_TIMEOUT_S", "2.0")), hmac_key=hmac_key
            )
        else:
            gateway = RemoteEvidence(private, hmac_key=hmac_key)
        coordinator = Coordinator(public, gateway, os.getenv("PARADOX_ENGINE", "auto"), hmac_key=hmac_key)
    app = FastAPI(title="ParadoxDB", version="0.1.0")
    app.state.coordinator = coordinator
    c = coordinator
    raw_max_bytes = os.getenv("PARADOX_MAX_REQUEST_BYTES", "1048576")
    try:
        max_body_bytes = int(raw_max_bytes)
    except ValueError as error:
        raise Invalid(f"PARADOX_MAX_REQUEST_BYTES must be a positive integer: {raw_max_bytes!r}") from error
    if max_body_bytes < 1:
        raise Invalid(f"PARADOX_MAX_REQUEST_BYTES must be a positive integer: {max_body_bytes}")
    raw_origins = os.getenv("PARADOX_CORS_ORIGINS", "")
    cors_origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "Authorization"],
        )

    class _BodySizeLimitMiddleware:
        """Pure ASGI middleware that rejects oversized or chunked bodies before full buffering."""

        def __init__(self, asgi_app, max_bytes: int):
            self.app = asgi_app
            self.max_bytes = max_bytes

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http" or scope.get("method") not in ("POST", "PUT", "PATCH"):
                await self.app(scope, receive, send)
                return
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            content_length = headers.get(b"content-length")
            if content_length is not None:
                try:
                    length = int(content_length.decode("ascii"))
                except (UnicodeDecodeError, ValueError):
                    resp = JSONResponse({"error": "InvalidRequest", "message": "Invalid Content-Length header"}, status_code=400)
                    await resp(scope, receive, send)
                    return
                if length > self.max_bytes:
                    resp = JSONResponse(
                        {"error": "PayloadTooLarge", "message": f"Request body exceeds {self.max_bytes} bytes"},
                        status_code=413,
                    )
                    await resp(scope, receive, send)
                    return
            chunks = []
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > self.max_bytes:
                    resp = JSONResponse(
                        {"error": "PayloadTooLarge", "message": f"Request body exceeds {self.max_bytes} bytes"},
                        status_code=413,
                    )
                    await resp(scope, receive, send)
                    return
                chunks.append(chunk)
                if not message.get("more_body", False):
                    break
            body = b"".join(chunks)
            content_type = headers.get(b"content-type", b"").lower()
            if body and b"json" in content_type:
                def _reject_nonstandard_float(token):
                    raise ValueError(f"Non-standard JSON constant not allowed: {token}")
                try:
                    json.loads(body.decode("utf-8"), parse_constant=_reject_nonstandard_float)
                except ValueError as err:
                    resp = JSONResponse({"error": "InvalidRequest", "message": str(err)}, status_code=422)
                    await resp(scope, receive, send)
                    return
                except UnicodeDecodeError:
                    resp = JSONResponse({"error": "InvalidRequest", "message": "Request body must be valid UTF-8"}, status_code=400)
                    await resp(scope, receive, send)
                    return
            sent = False

            async def _replay_receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            await self.app(scope, _replay_receive, send)

    app.add_middleware(_BodySizeLimitMiddleware, max_bytes=max_body_bytes)

    @app.exception_handler(Limit)
    async def limit_error(_request: Request, error):
        return JSONResponse({"error": "Limit", "message": str(error)}, status_code=503)

    @app.exception_handler(RuntimeError)
    async def runtime_error(_request: Request, error):
        return JSONResponse({"error": "RuntimeError", "message": str(error)}, status_code=500)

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
        return {"status": "ok", "engine": c.solver().name, "storage": type(c.store).__name__,
                "local": True, "hmac_enabled": bool(c.hmac_key)}

    @app.get("/domains")
    def domains():
        return list(DOMAIN_METADATA.values())

    @app.post("/schemas")
    def add_schema(body: SchemaInput):
        payload = body.model_dump(exclude_unset=True)
        _check_json_depth(payload)
        with c.lock:
            return c.put_schema(payload)

    @app.get("/schemas")
    def schemas():
        with c.lock:
            return c.store.list("schema_versions")

    @app.get("/contracts")
    def contracts():
        with c.lock:
            return c.store.list("semantic_contracts")

    @app.post("/contracts")
    def add_contract(body: ContractInput):
        payload = body.model_dump(exclude_unset=True)
        _check_json_depth(payload)
        with c.lock:
            return c.put_contract(payload)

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
            return c.append(replica_id, body.entity_id, body.operation, body.payload, body.contract_id, body.parents)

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

    @app.post("/decisions/bounds")
    def decision_bounds(body: BoundsRequest):
        return c.expression_bounds(**body.model_dump(), _external_lock=True)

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

    @app.post("/evidence/session/step")
    def session_step(body: AdaptiveStepRequest):
        return c.adaptive_session_step(**body.model_dump(), _external_lock=True)

    @app.post("/evidence/acquire")
    def acquire(body: Acquire):
        return c.acquire(**body.model_dump(), _external_lock=True)

    @app.get("/evidence/quarantine")
    def quarantine(snapshot_id: str):
        with c.lock:
            c.require("snapshots", snapshot_id)
            return c.store.list("evidence_quarantine", snapshot_id=snapshot_id)

    @app.post("/replay")
    def replay(body: Replay):
        return c.replay(**body.model_dump(), _external_lock=True)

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
        root = Path(__file__).resolve().parent.parent
        if configured:
            base = Path(configured)
        else:
            candidates = (root / "results-factorial-v2-z3", root / "results-factorial-z3", root / "results")
            base = next((p for p in candidates if (p / "processed" / "summary.json").exists()), root / "results")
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
