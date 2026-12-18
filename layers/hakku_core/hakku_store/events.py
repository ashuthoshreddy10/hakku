"""Append-only, hash-chained case event log.

Each event's hash covers its content and the previous event's hash, so editing or
removing any earlier event breaks every later hash. This detects tampering with the
record; it does not prevent it.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal

GENESIS = "0" * 64


def plain(value):
    """DynamoDB Decimal -> int/float, recursively, so hashing is stable across reads."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def canonical(event: dict) -> str:
    body = {k: plain(event[k]) for k in ("case_id", "seq", "ts", "actor", "action", "data", "prev_hash")}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def event_hash(event: dict) -> str:
    return hashlib.sha256(canonical(event).encode("utf-8")).hexdigest()


def build_event(*, case_id: str, seq: int, ts: str, actor: str, action: str, data: dict, prev_hash: str) -> dict:
    ev = {"case_id": case_id, "seq": seq, "ts": ts, "actor": actor, "action": action,
          "data": data or {}, "prev_hash": prev_hash}
    ev["hash"] = event_hash(ev)
    return ev


def verify_chain(events: list[dict]) -> dict:
    """Check an ordered list of events. Returns {"ok": bool, "broken_at": seq | None}."""
    prev = GENESIS
    for i, ev in enumerate(sorted(events, key=lambda e: int(e["seq"])), start=1):
        if int(ev["seq"]) != i or ev["prev_hash"] != prev or event_hash(ev) != ev["hash"]:
            return {"ok": False, "broken_at": int(ev["seq"]), "count": len(events)}
        prev = ev["hash"]
    return {"ok": True, "broken_at": None, "count": len(events)}
