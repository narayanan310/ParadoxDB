"""Remote evidence gateway, fault injection, and optional HMAC-SHA256 envelope signing."""

import hashlib
import hmac

from .storage import encoded, fingerprint

UNBILLABLE_ERRORS = frozenset({
    "source unavailable",
    "redirect rejected",
    "http error 429",
    "http error 500",
    "http error 502",
    "http error 503",
    "http error 504",
})


def sign_envelope(body_with_integrity, hmac_key):
    """Compute HMAC-SHA256 hex signature over a canonical evidence payload body."""
    return hmac.new(hmac_key.encode("utf-8"), encoded(body_with_integrity), hashlib.sha256).hexdigest()


def verify_envelope(body_with_integrity, signature, hmac_key):
    if not isinstance(signature, str) or not hmac_key:
        return False
    expected = sign_envelope(body_with_integrity, hmac_key)
    return hmac.compare_digest(signature, expected)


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
        body = {key: value for key, value in payload.items() if key not in ("integrity", "signature")}
        payload["integrity"] = fingerprint(body)
    elif fault == "conflict":
        # Choose a valid-domain value that contradicts the true outcome with a valid digest.
        contradictory = next((v for v in domain_values if v != payload["value"]), payload["value"] + 1)
        payload["value"] = contradictory
        body = {key: value for key, value in payload.items() if key not in ("integrity", "signature")}
        payload["integrity"] = fingerprint(body)
    elif fault == "forged_payload":
        # Adversarial forgery: alters value to an in-domain contradiction and recomputes SHA-256,
        # which passes plain digests but fails HMAC-SHA256 verification.
        contradictory = next((v for v in domain_values if v != payload["value"]), payload["value"] + 1)
        payload["value"] = contradictory
        body = {key: value for key, value in payload.items() if key not in ("integrity", "signature")}
        payload["integrity"] = fingerprint(body)
        payload["signature"] = "forged-" + "0" * 57
    elif fault == "corrupt":
        payload["value"] = payload["value"] + 1
    size = len(encoded(payload))
    if fault == "partial":
        return None, size // 2, "partial transfer", 206
    return payload, size, None, 200


class RemoteEvidence:
    """In-process remote evidence adapter backed by an isolated private store."""

    def __init__(self, private_store, hmac_key=None):
        self._store = private_store
        self.hmac_key = hmac_key

    def record(self, snapshot, item, value, fault=None, latency_ms=0, bandwidth=50000):
        payload = {"snapshot_id": snapshot, "evidence_id": item["evidence_id"],
                   "source": item["source"], "value": value}
        signed = payload | {"integrity": fingerprint(payload)}
        if self.hmac_key:
            signed["signature"] = sign_envelope(signed, self.hmac_key)
        self._store.insert("remote_payloads", f"{snapshot}/{item['evidence_id']}", {
            "payload": signed, "fault": fault,
            "domain": list(item["domain"]), "latency_ms": latency_ms, "bandwidth": bandwidth,
        })

    def fetch(self, snapshot_id, evidence_id):
        record = self._store.get("remote_payloads", f"{snapshot_id}/{evidence_id}")
        payload, size, error, _ = apply_fault(record)
        if record is None or error == "source unavailable":
            return None, 0, 0.0, "source unavailable"
        latency = record["latency_ms"] + 1000 * size / record["bandwidth"]
        return payload, size, latency, error
