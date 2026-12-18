"""Case creation, shared by the caseworker API and the admin script."""
from __future__ import annotations

from datetime import timedelta

from hakku_rules import status as S

from . import caps
from .store import Store, iso, utcnow

LINK_DAYS = 3
SYNTHETIC_TTL_DAYS = 7


def new_case(store: Store, *, created_by: str, synthetic: bool, label: str = "", app_url: str = "") -> dict:
    """Create a case in draft. Returns the rider link; its token is not stored and cannot be shown again."""
    now = utcnow()
    case_id, token = caps.new_case_id(), caps.new_token()
    label = (label or "")[:80]
    meta = {
        "status": S.DRAFT, "synthetic": synthetic, "label": label, "createdBy": created_by,
        "linkHash": caps.token_hash(token), "linkExpiresAt": iso(now + timedelta(days=LINK_DAYS)),
        "GSI1PK": "QUEUE", "GSI1SK": f"9999-12-31#{iso(now)}#{case_id}",
    }
    if synthetic:
        meta["expiresAt"] = int((now + timedelta(days=SYNTHETIC_TTL_DAYS)).timestamp())
    store.create_case(case_id, meta, actor=created_by, data={"synthetic": synthetic, "label": label}, now=now)
    return {
        "case_id": case_id,
        "rider_link": f"{(app_url or '').rstrip('/')}/r/{case_id}#t={token}",
        "token_shown_once": True,
        "link_expires_at": meta["linkExpiresAt"],
        "synthetic": synthetic,
    }
