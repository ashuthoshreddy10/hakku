"""Rider API. No login: the rider holds a capability link (case id + token).

Routes
  GET  /r/cases/{id}            case view for the rider (no storage keys, no other case)
  POST /r/cases/{id}/consent    consent + union authorisation + languages -> status intake
  POST /r/cases/{id}/answers    rider's answers to the intake questions
  POST /r/cases/{id}/evidence   presigned POST for one file (type and size enforced by S3)
  POST /r/cases/{id}/submit     start the pipeline -> status processing
  POST /r/cases/{id}/confirm    rider confirms facts (built with the pipeline; 501 for now)

The token travels in the X-Hakku-Link header, never in the URL path or query.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import boto3
import yaml
from botocore.config import Config

from hakku_rules import status as S
from hakku_store import caps
from hakku_store import evidence as E
from hakku_store.http import HttpError, body, handle, header, path_id, respond, route
from hakku_store.store import ConflictError, Store, iso, utcnow

UPLOAD_URL_SECONDS = 300
LANGS = {"te", "hi", "en", "ur"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CONSENT = yaml.safe_load(
    (Path(__import__("hakku_rules").__file__).parent / "data" / "consent" / "consent-v1.yaml").read_text("utf-8"))

_store: Store | None = None
_s3 = None
_sfn = None


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def s3():
    global _s3
    if _s3 is None:
        region = os.environ.get("AWS_REGION", "ap-south-1")
        _s3 = boto3.client("s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com",
                           config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
    return _s3


def sfn():
    global _sfn
    if _sfn is None:
        _sfn = boto3.client("stepfunctions")
    return _sfn


# -- auth -----------------------------------------------------------------------

def authorise(event) -> dict:
    """Return META for the case if the link token matches; 404 otherwise (no enumeration)."""
    case_id = path_id(event)
    if not caps.valid_case_id(case_id):
        raise HttpError(404, "case not found")
    meta = store().meta(case_id)
    if not meta or not caps.token_matches(header(event, "x-hakku-link"), meta.get("linkHash")):
        raise HttpError(404, "case not found")
    if meta.get("linkRevoked"):
        raise HttpError(410, "this link has been withdrawn; ask your union for a new one")
    if meta.get("linkExpiresAt") and meta["linkExpiresAt"] < iso(utcnow()):
        raise HttpError(410, "this link has expired; ask your union for a new one")
    return meta


# -- views ----------------------------------------------------------------------

ANSWER_CHOICES = {
    "work_state": {"TG", "other"},
    "platform": {"zomato", "swiggy", "zepto", "blinkit", "uber", "ola", "rapido", "other"},
    "action_type": {"full_block", "temporary_suspension", "fewer_orders", "payouts_held", "not_sure"},
    "earlier_warning_reported": {"yes", "no", "not_sure"},
    "registration_status": {"registered", "not_registered", "dont_know"},
}


def view(case_id: str) -> dict:
    items = store().items(case_id)
    meta = next(i for i in items if i["SK"] == "META")
    evidence = [i for i in items if i["SK"].startswith("EVIDENCE#")]
    answers = {i["name"]: i["value"] for i in items
               if i["SK"].startswith("FACT#") and i.get("source") == "rider_answer"}
    return rider_view(meta, evidence, answers)


def rider_view(meta: dict, evidence: list[dict], answers: dict | None = None) -> dict:
    return {
        "case_id": meta["caseId"],
        "status": meta["status"],
        "status_label": S.LABELS.get(meta["status"], meta["status"]),
        "synthetic": bool(meta.get("synthetic")),
        "badge": CONSENT["languages"]["en"]["synthetic_badge"] if meta.get("synthetic") else None,
        "language": meta.get("language"),
        "consent_recorded": bool(meta.get("consentAt")),
        "rider_languages": meta.get("riderLanguages"),
        "answers": answers or {},
        "answers_complete": set(ANSWER_CHOICES) <= set(answers or {}),
        "consent": None if meta.get("consentAt") else {"version": CONSENT["version"], **CONSENT["languages"]["en"]},
        "evidence": [{
            "evidence_id": e["evidenceId"], "type": e["type"], "label": E.EVIDENCE_TYPES[e["type"]],
            "state": e["state"], "sha256": e.get("sha256"), "duplicate_of": e.get("duplicateOf"),
            "matches_device_hash": e.get("matchesDeviceHash"), "reject_reason": e.get("rejectReason"),
        } for e in sorted(evidence, key=lambda x: x["createdAt"])],
        "upload_rules": {
            "max_files": E.MAX_FILES_PER_CASE,
            "types": E.EVIDENCE_TYPES,
            "images_and_pdf": {k: v[1] for k, v in E.IMAGE_OR_PDF.items()},
            "voice_note": {k: v[1] for k, v in E.AUDIO.items()},
        },
    }


# -- handlers ---------------------------------------------------------------------

def get_case(event):
    meta = authorise(event)
    return respond(200, view(meta["caseId"]))


def consent(event):
    meta = authorise(event)
    b = body(event)
    if b.get("consent") is not True or b.get("union_authorisation") is not True:
        raise HttpError(400, "both consent and union authorisation must be given")
    if b.get("consent_version") != CONSENT["version"]:
        raise HttpError(409, "consent text has changed; reload", current=CONSENT["version"])
    lang = b.get("language")
    rider_langs = b.get("rider_languages")
    if lang not in LANGS:
        raise HttpError(400, f"language must be one of {sorted(LANGS)}")
    if not isinstance(rider_langs, list) or not rider_langs or not set(rider_langs) <= LANGS:
        raise HttpError(400, "rider_languages must list the languages the rider reads")
    try:
        S.transition(meta["status"], S.INTAKE, actor_role="rider", consent_recorded=True)
    except S.TransitionError as e:
        raise HttpError(409, str(e)) from e
    now = iso(utcnow())
    try:
        store().record(meta["caseId"], actor="rider", action="consent_recorded", expect_status=S.DRAFT,
                       data={"consent_version": CONSENT["version"], "language": lang,
                             "rider_languages": sorted(set(rider_langs))},
                       set_meta={"status": S.INTAKE, "consentAt": now, "unionAuthorisationAt": now,
                                 "consentVersion": CONSENT["version"], "language": lang,
                                 "riderLanguages": sorted(set(rider_langs))})
    except ConflictError as e:
        raise HttpError(409, "consent already recorded") from e
    return respond(200, view(meta["caseId"]))


def answers(event):
    """Rider's own answers to the intake questions. Stored as rider-stated facts; shown
    again on the confirmation screen before the rule engine uses them."""
    meta = authorise(event)
    if meta["status"] != S.INTAKE:
        raise HttpError(409, "answers can be changed only before submission")
    b = body(event)
    unknown = set(b) - set(ANSWER_CHOICES)
    if unknown:
        raise HttpError(400, f"unknown questions: {sorted(unknown)}")
    for name, value in b.items():
        if value not in ANSWER_CHOICES[name]:
            raise HttpError(400, f"{name}: choose one of {sorted(ANSWER_CHOICES[name])}")
    if not b:
        raise HttpError(400, "no answers given")
    case_id, now = meta["caseId"], iso(utcnow())
    puts = [{"item": {"PK": f"CASE#{case_id}", "SK": f"FACT#{name}", "name": name, "value": value,
                      "source": "rider_answer", "sourceEvidenceId": "rider_answer", "confirmed": True,
                      "answeredAt": now, "expiresAt": meta.get("expiresAt")}}
            for name, value in sorted(b.items())]
    store().record(case_id, actor="rider", action="answers_recorded", expect_status=S.INTAKE,
                   data=dict(sorted(b.items())), puts=puts)
    return respond(200, view(case_id))


def request_upload(event):
    meta = authorise(event)
    if meta["status"] != S.INTAKE:
        raise HttpError(409, "uploads are open only after consent and before submission")
    b = body(event)
    try:
        ext, max_bytes = E.validate_request(b.get("type"), b.get("content_type"), b.get("size_bytes"))
    except E.EvidenceError as e:
        raise HttpError(400, str(e)) from e
    device_hash = b.get("sha256")
    if device_hash is not None and not (isinstance(device_hash, str) and SHA256_RE.match(device_hash)):
        raise HttpError(400, "sha256 must be 64 lowercase hex characters")
    case_id = meta["caseId"]
    existing = [e for e in store().evidence(case_id) if e["state"] != "rejected"]
    if len(existing) >= E.MAX_FILES_PER_CASE:
        raise HttpError(409, f"a case can hold at most {E.MAX_FILES_PER_CASE} files")

    evidence_id = caps.new_evidence_id()
    key = E.object_key(case_id, evidence_id, ext)
    ct = b["content_type"].split(";")[0].strip().lower()
    now = iso(utcnow())
    item = {"PK": f"CASE#{case_id}", "SK": f"EVIDENCE#{evidence_id}", "evidenceId": evidence_id,
            "type": b["type"], "contentType": ct, "declaredSize": b["size_bytes"], "maxBytes": max_bytes,
            "deviceSha256": device_hash, "s3Key": key, "state": "pending_upload", "createdAt": now,
            "expiresAt": meta.get("expiresAt")}
    store().record(case_id, actor="rider", action="upload_requested", expect_status=S.INTAKE,
                   data={"evidence_id": evidence_id, "type": b["type"], "content_type": ct},
                   puts=[{"item": item, "condition": "attribute_not_exists(PK)"}])
    post = s3().generate_presigned_post(
        Bucket=os.environ["BUCKET_NAME"], Key=key,
        Fields={"Content-Type": ct},
        Conditions=[{"Content-Type": ct}, ["content-length-range", 1, max_bytes]],
        ExpiresIn=UPLOAD_URL_SECONDS)
    return respond(201, {"evidence_id": evidence_id, "upload": post, "expires_in": UPLOAD_URL_SECONDS,
                         "max_bytes": max_bytes})


def submit(event):
    meta = authorise(event)
    case_id = meta["caseId"]
    ev = store().evidence(case_id)
    sealed = [e for e in ev if e["state"] == "sealed" and not e.get("duplicateOf")]
    pending = [e for e in ev if e["state"] == "pending_upload"]
    try:
        S.transition(meta["status"], S.PROCESSING, actor_role="rider", evidence_count=len(sealed))
    except S.TransitionError as e:
        raise HttpError(409, str(e)) from e
    try:
        store().record(case_id, actor="rider", action="submitted", expect_status=S.INTAKE,
                       data={"sealed": len(sealed), "pending_at_submit": [e["evidenceId"] for e in pending]},
                       set_meta={"status": S.PROCESSING, "submittedAt": iso(utcnow())})
    except ConflictError as e:
        raise HttpError(409, "case already submitted") from e
    sfn().start_execution(stateMachineArn=os.environ["STATE_MACHINE_ARN"], name=f"{case_id}-1",
                          input=f'{{"case_id": "{case_id}"}}')
    return respond(202, view(case_id))


def confirm(event):
    authorise(event)
    raise HttpError(501, "fact confirmation is built with the pipeline")


ROUTES = {
    "GET /r/cases/{id}": get_case,
    "POST /r/cases/{id}/consent": consent,
    "POST /r/cases/{id}/answers": answers,
    "POST /r/cases/{id}/evidence": request_upload,
    "POST /r/cases/{id}/submit": submit,
    "POST /r/cases/{id}/confirm": confirm,
}


@handle
def handler(event, _context):
    fn = ROUTES.get(route(event))
    if fn is None:
        raise HttpError(404, "not found")
    return fn(event)

