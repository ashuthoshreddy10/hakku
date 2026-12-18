"""Rider API. No login: the rider holds a capability link (case id + token).

Routes
  GET  /r/cases/{id}            case view for the rider (no storage keys, no other case)
  POST /r/cases/{id}/consent    consent + union authorisation + languages -> status intake
  POST /r/cases/{id}/answers    rider's answers to the intake questions
  POST /r/cases/{id}/evidence   presigned POST for one file (type and size enforced by S3)
  POST /r/cases/{id}/submit     start the pipeline -> status processing
  POST /r/cases/{id}/confirm    rider confirms or corrects the suggested facts; resumes the pipeline

The token travels in the X-Hakku-Link header, never in the URL path or query.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import boto3
import yaml
from botocore.config import Config

from hakku_rules import status as S
from hakku_store import caps
from hakku_store import facts as F
from hakku_store import evidence as E
from hakku_store import resume as R
from hakku_store.http import HttpError, body, handle, header, path_id, respond, route
from hakku_store.store import ConflictError, Store, iso, utcnow

# One attempt per call inside botocore; hakku_store.resume does the bounded, classified retries,
# so the worst case stays well inside the 30 s Lambda and API Gateway limits.
SFN_CONFIG = Config(retries={"total_max_attempts": 1}, connect_timeout=2, read_timeout=4)
UPLOAD_URL_SECONDS = 300
VIEW_URL_SECONDS = 600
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
        _sfn = boto3.client("stepfunctions", config=SFN_CONFIG)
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
               if i["SK"].startswith("FACT#") and i["name"] in ANSWER_CHOICES}
    v = rider_view(meta, evidence, answers)
    v["facts_confirmed"] = bool(meta.get("riderConfirmedAt"))
    if meta["status"] == S.WAITING_RIDER_CONFIRMATION and not meta.get("riderConfirmedAt"):
        v["confirm"] = confirm_view(items, evidence)
    return v


def confirm_view(items: list[dict], evidence: list[dict]) -> dict:
    """What the rider checks: proposed facts, each linked to the screenshot it came from."""
    bucket = os.environ["BUCKET_NAME"]
    urls = {e["evidenceId"]: s3().generate_presigned_url(
                "get_object", ExpiresIn=VIEW_URL_SECONDS,
                Params={"Bucket": bucket, "Key": e["s3Key"], "VersionId": e["versionId"]})
            for e in evidence if e["state"] == "sealed" and e["type"] != "voice_note" and not e.get("duplicateOf")}
    proposals = [{"name": p["SK"].split("#", 1)[1],
                  **{k: p.get(k) for k in ("value", "source_evidence_id", "quote", "confidence", "note", "alternatives")}}
                 for p in items if p["SK"].startswith("PROPOSAL#") and not p["SK"].startswith("PROPOSAL#_")]
    transcript = next(({"text": t["text"], "low_confidence": t.get("lowConfidence", False), "note": t.get("note")}
                       for t in items if t["SK"].startswith("TRANSCRIPT#")), None)
    manual = [x["evidenceId"] for x in items if x["SK"].startswith("EXTRACTION#") and x["status"] != "ok"]
    return {"proposals": sorted(proposals, key=lambda p: p["name"]), "evidence_urls": urls,
            "transcript": transcript, "manual_entry": manual, "fact_specs": sorted(F.SPECS)}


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


def start_pipeline(case_id: str) -> dict:
    """Start the run for a case already marked processing. Idempotent: the run name is fixed, so a
    retry never starts a second run. If it cannot be started, the case goes back to intake so the
    rider can press "Send to union" again; nothing is left in processing without a run."""
    outcome, code = R.start(sfn(), state_machine_arn=os.environ["STATE_MACHINE_ARN"], name=f"{case_id}-1",
                            input_json=json.dumps({"case_id": case_id}))
    if outcome == R.STARTED:
        try:
            store().record(case_id, actor="system:rider_api", action="pipeline_started",
                           data={"already_existed": code == "ExecutionAlreadyExists"},
                           set_meta={"pipelineStartedAt": iso(utcnow())})
        except ConflictError:
            pass  # the run is going; its own steps record their progress
        return respond(202, view(case_id))
    try:
        store().record(case_id, actor="system:rider_api", action="pipeline_start_failed", data={"error": code},
                       expect_status=S.PROCESSING, set_meta={"status": S.INTAKE, "pipelineStartError": code})
    except ConflictError:
        pass
    raise HttpError(503, "Hakku could not send your case just now. Your files are safe; please press Send again.")


def submit(event):
    meta = authorise(event)
    case_id = meta["caseId"]
    if meta["status"] == S.PROCESSING and not meta.get("pipelineStartedAt"):
        # An earlier submit was interrupted before its run was confirmed: start it now (idempotent).
        return start_pipeline(case_id)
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
    return start_pipeline(case_id)


def confirm(event):
    """Rider confirms (or corrects) every fact. Only now can the rule engine use them."""
    meta = authorise(event)
    case_id = meta["caseId"]
    if (meta["status"] == S.WAITING_RIDER_CONFIRMATION and meta.get("riderConfirmedAt")
            and meta.get("taskToken") and meta.get("resumePending")):
        # Facts were saved but the pipeline could not be resumed: retry the resume only.
        return _resume_after_confirm(case_id, meta["taskToken"])
    if meta["status"] != S.WAITING_RIDER_CONFIRMATION or meta.get("riderConfirmedAt"):
        raise HttpError(409, "facts can be confirmed only once, when Hakku asks")
    if not meta.get("taskToken"):
        raise HttpError(409, "case is not waiting for confirmation")
    sealed = {e["evidenceId"]: e for e in store().evidence(case_id) if e["state"] == "sealed"}
    try:
        facts = F.clean(body(event).get("facts"), set(sealed))
    except F.FactError as e:
        raise HttpError(400, str(e)) from e
    proposals = {p["SK"].split("#", 1)[1]: p for p in store().items(case_id, "PROPOSAL#")}
    now = iso(utcnow())
    puts = []
    for name, (value, src) in sorted(facts.items()):
        prop = proposals.get(name)
        puts.append({"item": {"PK": f"CASE#{case_id}", "SK": f"FACT#{name}", "name": name, "value": value,
                              "source": "rider_confirmed", "sourceEvidenceId": src or "rider_statement",
                              "confirmed": True, "confirmedAt": now,
                              "proposedValue": prop.get("value") if prop else None,
                              "changedFromProposal": bool(prop) and prop.get("value") != value,
                              "expiresAt": meta.get("expiresAt")}})
    try:
        store().record(case_id, actor="rider", action="facts_confirmed", expect_status=S.WAITING_RIDER_CONFIRMATION,
                       data={n: {"value": v, "source": s or "rider_statement"} for n, (v, s) in sorted(facts.items())},
                       set_meta={"riderConfirmedAt": now}, puts=puts)  # token kept until the run resumes
    except ConflictError as e:
        raise HttpError(409, "case changed; reload") from e
    return _resume_after_confirm(case_id, meta["taskToken"])


def _resume_after_confirm(case_id: str, token: str):
    outcome, _ = R.settle(store(), sfn(), case_id, token, actor="system:rider_api",
                          output=json.dumps({"case_id": case_id}))
    if outcome == R.GONE_OUTCOME:
        raise HttpError(409, "this case timed out; your union caseworker will follow up")
    if outcome == R.PENDING:
        raise HttpError(503, "Your answers are saved, but Hakku could not continue just now. "
                             "Please press Confirm again in a minute.", saved=True)
    return respond(200, view(case_id))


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

