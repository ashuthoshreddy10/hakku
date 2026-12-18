"""Rider capability links: a random token per case. Only its SHA-256 is stored."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid

CASE_ID_RE = re.compile(r"^c_[0-9a-f]{20}$")


def new_case_id() -> str:
    return "c_" + uuid.uuid4().hex[:20]


def new_evidence_id() -> str:
    return "ev_" + uuid.uuid4().hex[:12]


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str | None, stored_hash: str | None) -> bool:
    if not token or not stored_hash:
        return False
    return hmac.compare_digest(token_hash(token), stored_hash)


def valid_case_id(case_id: str | None) -> bool:
    return bool(case_id and CASE_ID_RE.match(case_id))
