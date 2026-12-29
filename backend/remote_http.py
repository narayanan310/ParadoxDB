"""Minimal HTTP remote evidence source service and client adapter.

Reuses apply_fault() from backend.service so in-process and HTTP fault
semantics stay identical. actual_bytes records HTTP response-body bytes
(excluding TCP/HTTP header overhead). On HTTP 206 partial transfers, the
server returns the exact truncated prefix of the JSON body so byte counts
match apply_fault() identically.
"""

import http.client
import ipaddress
import json
import os
import ssl
import threading
import urllib.parse
from threading import Thread
from time import perf_counter_ns, sleep

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response

from .logic import Invalid
from .service import apply_fault, sign_envelope
from .storage import encoded, fingerprint


def validate_remote_url(base_url, *, allowed_hosts=None):
    """Allow only explicit http/https remote evidence URLs with safe host and no userinfo/query/fragment."""
    if not isinstance(base_url, str) or not base_url or any(ch.isspace() or ord(ch) < 32 for ch in base_url):
        raise Invalid(f"Invalid remote evidence URL: {base_url!r}")
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise Invalid(f"Unsupported remote evidence URL scheme or host: {base_url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise Invalid(f"Remote evidence URL must not include embedded credentials: {base_url!r}")
    if parsed.query:
        raise Invalid(f"Remote evidence URL must not include a query string: {base_url!r}")
    if parsed.fragment:
        raise Invalid(f"Remote evidence URL must not include a fragment: {base_url!r}")
    host = parsed.hostname.lower()
    # Reject link-local / cloud-metadata addresses unconditionally.
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise Invalid(f"Disallowed remote evidence host address: {host!r}")
        is_loopback = ip.is_loopback
    except ValueError:
        is_loopback = host == "localhost"
    if not is_loopback:
        if allowed_hosts is None:
            raw_allowed = os.getenv("PARADOX_REMOTE_ALLOWED_HOSTS", "")
            allowed_hosts = {item.strip().lower() for item in raw_allowed.split(",") if item.strip()}
        if "*" not in allowed_hosts and host not in allowed_hosts:
            raise Invalid(f"Remote evidence host is not in allowlist: {host!r}")
    return base_url.rstrip("/")


def create_evidence_app(private_store, *, latency_ms=0.0, available=True):
    """Create a standalone FastAPI service backed by a private payload store."""
    app = FastAPI(title="ParadoxDB Evidence Source", version="0.1.0")
    app.state.store = private_store
    app.state.store_lock = threading.Lock()
    app.state.latency_ms = float(latency_ms)
    app.state.available = bool(available)

    @app.get("/health")
    def health():
        return {"status": "ok" if app.state.available else "unavailable", "role": "evidence_source"}

    @app.get("/evidence/{snapshot_id}/{evidence_id}")
    def get_evidence(snapshot_id: str, evidence_id: str):
        if not app.state.available:
            return JSONResponse({"error": "source unavailable"}, status_code=503)
        if app.state.latency_ms > 0:
            sleep(app.state.latency_ms / 1000.0)
        with app.state.store_lock:
            record = app.state.store.get("remote_payloads", f"{snapshot_id}/{evidence_id}")
        payload, size, error, status = apply_fault(record)
        if status == 404:
            return JSONResponse({"error": error}, status_code=404)
        if status == 206:
            body_source = record["payload"] if isinstance(record.get("payload"), dict) else {}
            raw_prefix = encoded(body_source)[:size]
            return Response(
                content=raw_prefix,
                status_code=206,
                media_type="application/json",
                headers={"X-Paradox-Error": error or "partial transfer"},
            )
        return Response(content=encoded(payload), status_code=200, media_type="application/json")

    return app


class HttpRemoteEvidence:
    """Coordinator gateway that fetches evidence payloads over pooled HTTP/HTTPS.

    In production/runtime remote mode, omit private_store so the coordinator
    never holds direct access to the evidence source's storage.
    """

    def __init__(self, base_url, private_store=None, *, timeout_s=2.0, hmac_key=None):
        self.base_url = validate_remote_url(base_url)
        parsed = urllib.parse.urlsplit(self.base_url)
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._base_path = parsed.path.rstrip("/")
        self._store = private_store
        self.hmac_key = hmac_key
        self.timeout_s = float(timeout_s)
        self._ssl_ctx = ssl.create_default_context() if self._scheme == "https" else None
        self._local = threading.local()
        self._conns = []
        self._conns_lock = threading.Lock()

    def _get_conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        if self._scheme == "https":
            conn = http.client.HTTPSConnection(self._host, self._port, timeout=self.timeout_s, context=self._ssl_ctx)
        else:
            conn = http.client.HTTPConnection(self._host, self._port, timeout=self.timeout_s)
        self._local.conn = conn
        with self._conns_lock:
            self._conns.append(conn)
        return conn

    def _drop_conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
            delattr(self._local, "conn")
            with self._conns_lock:
                if conn in self._conns:
                    self._conns.remove(conn)

    def close(self):
        with self._conns_lock:
            conns, self._conns = self._conns, []
        for conn in conns:
            try:
                conn.close()
            except OSError:
                pass
        if hasattr(self._local, "conn"):
            delattr(self._local, "conn")

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def record(self, snapshot, item, value, fault=None, latency_ms=0, bandwidth=50000):
        if self._store is None:
            raise RuntimeError("No local private store attached to HttpRemoteEvidence")
        payload = {
            "snapshot_id": snapshot,
            "evidence_id": item["evidence_id"],
            "source": item["source"],
            "value": value,
        }
        signed = payload | {"integrity": fingerprint(payload)}
        if self.hmac_key:
            signed["signature"] = sign_envelope(signed, self.hmac_key)
        self._store.insert("remote_payloads", f"{snapshot}/{item['evidence_id']}", {
            "payload": signed,
            "fault": fault,
            "domain": list(item["domain"]),
            "latency_ms": latency_ms,
            "bandwidth": bandwidth,
        })

    def fetch(self, snapshot_id, evidence_id, timeout_ms=None):
        started = perf_counter_ns()
        safe_snap = urllib.parse.quote(snapshot_id, safe="")
        safe_item = urllib.parse.quote(evidence_id, safe="")
        path = f"{self._base_path}/evidence/{safe_snap}/{safe_item}"
        call_timeout = self.timeout_s if timeout_ms is None else min(self.timeout_s, max(0.001, timeout_ms / 1000.0))
        # Allow one retry on a stale keep-alive connection.
        for attempt in range(2):
            conn = self._get_conn()
            prev_timeout = conn.timeout
            try:
                conn.timeout = call_timeout
                if conn.sock is not None:
                    conn.sock.settimeout(call_timeout)
                conn.request("GET", path, headers={"Connection": "keep-alive", "Accept": "application/json"})
                response = conn.getresponse()
                raw = response.read()
                elapsed_ms = (perf_counter_ns() - started) / 1e6
                if response.status in (404, 503):
                    return None, 0, elapsed_ms, "source unavailable"
                if 300 <= response.status < 400:
                    return None, 0, elapsed_ms, "redirect rejected"
                if response.status == 206:
                    return None, len(raw), elapsed_ms, "partial transfer"
                if response.status >= 400:
                    return None, 0 if not raw else len(raw), elapsed_ms, f"http error {response.status}"
                try:
                    decoded = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return raw.decode("utf-8", errors="replace"), len(raw), elapsed_ms, None
                # Report actual HTTP response-body bytes as documented.
                return decoded, len(raw), elapsed_ms, None
            except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                self._drop_conn()
                if attempt == 0:
                    continue
                elapsed_ms = (perf_counter_ns() - started) / 1e6
                return None, 0, elapsed_ms, "source unavailable"
            except (http.client.HTTPException, TimeoutError, OSError):
                self._drop_conn()
                elapsed_ms = (perf_counter_ns() - started) / 1e6
                return None, 0, elapsed_ms, "source unavailable"
            finally:
                if getattr(self._local, "conn", None) is conn:
                    conn.timeout = prev_timeout
                    if conn.sock is not None:
                        try:
                            conn.sock.settimeout(prev_timeout)
                        except OSError:
                            pass


def start_uvicorn_background(app, host="127.0.0.1", port=0):
    """Launch an ASGI app on a loopback daemon thread with a pre-bound socket (no TOCTOU)."""
    import socket
    import uvicorn

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)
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
