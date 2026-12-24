"""Minimal HTTP remote evidence source service and client adapter.

Reuses apply_fault() from backend.service so in-process and HTTP fault
semantics stay identical. actual_bytes records HTTP response-body bytes
(excluding TCP and HTTP headers).
"""

import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from threading import Thread
from time import perf_counter_ns, sleep

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .service import RemoteEvidence, apply_fault
from .storage import Mongo, SQLite


MAX_RESPONSE_BYTES = 65536


def create_evidence_app(private_store, *, latency_ms=0.0, available=True):
    """Create a standalone FastAPI service backed by a private payload store."""
    app = FastAPI(title="ParadoxDB Evidence Source", version="0.1.0")
    app.state.store = private_store
    app.state.latency_ms = float(latency_ms)
    app.state.available = bool(available)

    @app.get("/health")
    def health():
        return {"status": "ok" if app.state.available else "unavailable", "role": "evidence_source"}

    @app.get("/evidence")
    @app.get("/evidence/{snapshot_id}/{evidence_id}")
    def get_evidence(snapshot_id: str, evidence_id: str):
        if not app.state.available:
            return JSONResponse({"error": "source unavailable"}, status_code=503)
        if app.state.latency_ms > 0:
            sleep(app.state.latency_ms / 1000.0)
        record = app.state.store.get("remote_payloads", f"{snapshot_id}/{evidence_id}")
        payload, _, error, status = apply_fault(record)
        if status == 404:
            return JSONResponse({"error": error}, status_code=404)
        if status == 206:
            return JSONResponse({"error": error}, status_code=206)
        return JSONResponse(content=payload, status_code=200)

    return app



def create_evidence_app_from_env():
    uri = os.getenv("PARADOX_MONGO_URI")
    if uri:
        database = os.getenv("PARADOX_DATABASE") or "paradoxdb"
        store = Mongo(uri, database + "_remote", remote=True)
    else:
        path = os.environ["PARADOX_EVIDENCE_DB"]
        store = SQLite(path)
    return create_evidence_app(store)


class HttpRemoteEvidence:
    """Coordinator gateway that fetches evidence payloads over real HTTP.

    In production/runtime remote mode, omit private_store so the coordinator
    never holds direct access to the evidence source's storage.
    """

    def __init__(self, base_url, private_store=None, *, timeout_s=2.0):
        self.base_url = base_url.rstrip("/")
        self._store = private_store
        self.can_provision = private_store is not None
        self.timeout_s = timeout_s

    def record(self, snapshot, item, value, fault=None, latency_ms=0, bandwidth=50000):
        if self._store is None:
            raise RuntimeError("No local private store attached to HttpRemoteEvidence")
        RemoteEvidence(self._store).record(snapshot, item, value, fault, latency_ms, bandwidth)

    def fetch(self, snapshot_id, evidence_id, *, timeout_s=None):
        started = perf_counter_ns()
        query = urllib.parse.urlencode({"snapshot_id": snapshot_id, "evidence_id": evidence_id})
        url = f"{self.base_url}/evidence?{query}"
        timeout = self.timeout_s if timeout_s is None else min(self.timeout_s, timeout_s)

        def elapsed():
            return (perf_counter_ns() - started) / 1e6

        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if elapsed() > timeout * 1000:
                    return None, len(raw), elapsed(), "source timeout"
                if len(raw) > MAX_RESPONSE_BYTES:
                    return None, len(raw), elapsed(), "evidence response exceeds size limit"
                if response.status == 206:
                    return None, len(raw), elapsed(), "partial transfer"
                try:
                    decoded = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
                except (UnicodeDecodeError, ValueError, RecursionError):
                    decoded = raw.decode("utf-8", errors="replace")
                return decoded, len(raw), elapsed(), None
        except urllib.error.HTTPError as error:
            try:
                with error:
                    raw = error.read(MAX_RESPONSE_BYTES + 1)
            except (TimeoutError, OSError, http.client.HTTPException):
                return None, 0, elapsed(), "incomplete HTTP error response"
            reason = "source unavailable" if error.code in (404, 503) else f"http error {error.code}"
            return None, len(raw), elapsed(), reason
        except (TimeoutError, OSError, urllib.error.URLError, http.client.HTTPException) as error:
            cause = error.reason if isinstance(error, urllib.error.URLError) else error
            reason = "source timeout" if isinstance(cause, TimeoutError) else "source unavailable"
            return None, 0, elapsed(), reason


def _reject_constant(value):
    raise ValueError(f"Nonfinite JSON value: {value}")


def start_uvicorn_background(app, host="127.0.0.1", port=0):
    """Launch an ASGI app on a loopback daemon thread and return (url, stop_fn)."""
    import socket
    import uvicorn

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    actual_port = sock.getsockname()[1]
    config = uvicorn.Config(app, host=host, port=actual_port, log_level="error")
    server = uvicorn.Server(config)
    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    url = f"http://{host}:{actual_port}"
    deadline = perf_counter_ns() + 5_000_000_000
    while not server.started and perf_counter_ns() < deadline:
        sleep(0.02)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=2.0)
        sock.close()
        raise RuntimeError("Evidence HTTP server failed to start")

    def stop():
        server.should_exit = True
        thread.join(timeout=3.0)
        sock.close()

    return url, stop
