"""Caseworker API (Cognito JWT, 'caseworker' group).

Routes
  POST /cases               create a case; returns the rider link token ONCE
  GET  /queue               cases ordered by nearest deadline
  GET  /cases/{id}          full case: meta, evidence (with short-lived view URLs), events, chain check
  POST /cases/{id}/approve  built with the pipeline (501 for now)
  POST /cases/{id}/filed    built with the pipeline (501 for now)
"""
from __future__ import annotations

import os
from datetime import timedelta

import boto3

from hakku_rules import status as S
from hakku_store import caps
from hakku_store.http import HttpError, body, handle, path_id, respond, route
from hakku_store.store import Store, iso, utcnow

LINK_DAYS = 3
SYNTHETIC_TTL_DAYS = 7
VIEW_URL_SECONDS = 300

_store: Store | None = None
_s3 = None


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def caseworker(event) -> str:
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    groups = claims.get("cognito:groups", "")
    groups = groups if isinstance(groups, list) else str(groups).strip("[]").replace(",", " ").split()
    if "caseworker" not in groups or not claims.get("sub"):
        raise HttpError(403, "caseworker group required")
    return claims["sub"]


def create_case(event):
    sub = caseworker(event)
    b = body(event)
    stage = os.environ.get("STAGE", "demo")
    synthetic = True if stage == "demo" else b.get("synthetic")
    if not isinstance(synthetic, bool):
        raise HttpError(400, "synthetic must be true or false")
    label = str(b.get("label") or "")[:80]
    now = utcnow()
    case_id, token = caps.new_case_id(), caps.new_token()
    meta = {
        "status": S.DRAFT, "synthetic": synthetic, "label": label, "createdBy": sub,
        "linkHash": caps.token_hash(token), "linkExpiresAt": iso(now + timedelta(days=LINK_DAYS)),
        "GSI1PK": "QUEUE", "GSI1SK": f"9999-12-31#{iso(now)}#{case_id}",
    }
    if synthetic:
        meta["expiresAt"] = int((now + timedelta(days=SYNTHETIC_TTL_DAYS)).timestamp())
    store().create_case(case_id, meta, actor=f"caseworker:{sub}",
                        data={"synthetic": synthetic, "label": label}, now=now)
    app_url = os.environ.get("APP_URL", "").rstrip("/")
    return respond(201, {
        "case_id": case_id,
        "rider_link": f"{app_url}/r/{case_id}#t={token}",
        "token_shown_once": True,
        "link_expires_at": meta["linkExpiresAt"],
        "synthetic": synthetic,
    })


def queue(event):
    caseworker(event)
    return respond(200, {"cases": [{
        "case_id": m["caseId"], "status": m["status"], "status_label": S.LABELS.get(m["status"], m["status"]),
        "synthetic": m.get("synthetic"), "label": m.get("label"), "language": m.get("language"),
        "next_deadline": m.get("nextDeadline"), "updated_at": m.get("updatedAt"),
    } for m in store().queue()]})


def get_case(event):
    caseworker(event)
    case_id = path_id(event)
    if not caps.valid_case_id(case_id):
        raise HttpError(404, "case not found")
    meta = store().meta(case_id)
    if not meta:
        raise HttpError(404, "case not found")
    bucket = os.environ["BUCKET_NAME"]
    evidence = []
    for e in sorted(store().evidence(case_id), key=lambda x: x["createdAt"]):
        view = None
        if e["state"] == "sealed":
            view = s3().generate_presigned_url("get_object", ExpiresIn=VIEW_URL_SECONDS, Params={
                "Bucket": bucket, "Key": e["s3Key"], "VersionId": e["versionId"]})
        evidence.append({k: e.get(k) for k in (
            "evidenceId", "type", "contentType", "state", "sha256", "size", "sealedAt", "lockMode",
            "retainUntil", "duplicateOf", "matchesDeviceHash", "rejectReason")} | {"view_url": view})
    events = sorted(store().events(case_id), key=lambda x: x["seq"])
    public = {k: v for k, v in meta.items() if k not in ("linkHash", "PK", "SK", "GSI1PK", "GSI1SK")}
    return respond(200, {
        "case": public,
        "status_label": S.LABELS.get(meta["status"], meta["status"]),
        "evidence": evidence,
        "events": [{k: ev[k] for k in ("seq", "ts", "actor", "action", "data", "hash", "prev_hash")}
                   for ev in events],
        "chain": store().verify(case_id),
    })


def later(_event):
    raise HttpError(501, "built with the pipeline")


ROUTES = {
    "POST /cases": create_case,
    "GET /queue": queue,
    "GET /cases/{id}": get_case,
    "POST /cases/{id}/approve": later,
    "POST /cases/{id}/filed": later,
}


@handle
def handler(event, _context):
    caseworker(event)
    fn = ROUTES.get(route(event))
    if fn is None:
        raise HttpError(404, "not found")
    return fn(event)
