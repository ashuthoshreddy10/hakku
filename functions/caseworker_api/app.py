"""Caseworker API (Cognito JWT, 'caseworker' group).

Routes
  POST /cases               create a case; returns the rider link token ONCE
  GET  /queue               cases ordered by nearest deadline
  GET  /cases/{id}          full case: meta, evidence (with short-lived view URLs), events, chain check
  POST /cases/{id}/approve  identity check + judgments (+ optional overrides / edited English)
                            -> Ready for filing; resumes the pipeline, which schedules reminders
  POST /cases/{id}/filed    caseworker records the IDRC acknowledgement -> Filed (ack recorded);
                            reruns the rules from the filing date and schedules those reminders

Hakku never files anything and never marks a case filed without an acknowledgement.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config

from hakku_rules import packet as P
from hakku_rules import status as S
from hakku_rules import verify as V
from hakku_rules.engine import Engine
from hakku_rules.wording import RESULT_TEXT
from hakku_store import caps, cases, reminders, resume, ruling
from hakku_store.facts import FactError, clean_value
from hakku_store.http import HttpError, body, handle, path_id, respond, route
from hakku_store.store import ConflictError, Store, iso, utcnow

IST = ZoneInfo("Asia/Kolkata")
IDENTITY_METHODS = ("in_person", "video_call", "call_to_registered_number")
JUDGMENT_VIEWS = ("concern", "no_concern", "cannot_tell")
FILING_CHANNELS = ("platform_grievance_email", "platform_app_or_portal", "in_person", "post", "other")
MAX_NOTE = 600
MAX_EDIT = 12000
HIDDEN_META = ("linkHash", "taskToken", "PK", "SK", "GSI1PK", "GSI1SK")

VIEW_URL_SECONDS = 300
STALL_MINUTES = 15  # "processing" this long with no confirmed run start is shown as needing attention
# One attempt per call inside botocore; hakku_store.resume does the bounded, classified retries.
SFN_CONFIG = Config(retries={"total_max_attempts": 1}, connect_timeout=2, read_timeout=4)

_store: Store | None = None
_s3 = None
_sfn = None
_scheduler = None
_engine = None


def now_ist() -> datetime:
    return datetime.now(IST).replace(tzinfo=None)


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = Engine()
    return _engine


def sfn():
    global _sfn
    if _sfn is None:
        _sfn = boto3.client("stepfunctions", config=SFN_CONFIG)
    return _sfn


def scheduler():
    global _scheduler
    if _scheduler is None:
        _scheduler = boto3.client("scheduler")
    return _scheduler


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
    return respond(201, cases.new_case(store(), created_by=f"caseworker:{sub}", synthetic=synthetic,
                                       label=str(b.get("label") or ""), app_url=os.environ.get("APP_URL", "")))


def attention(m: dict, now: str | None = None) -> str | None:
    """Why a case needs the caseworker's attention, if it does."""
    if m.get("escalated"):
        return m.get("escalationReason") or "escalated"
    if m.get("resumePending"):
        return "resume_pending"
    if m.get("status") == S.PROCESSING and not m.get("pipelineStartedAt") and m.get("submittedAt"):
        cutoff = iso(utcnow() - timedelta(minutes=STALL_MINUTES)) if now is None else now
        if m["submittedAt"] < cutoff:
            return "pipeline_not_started"
    return None


def queue(event):
    caseworker(event)
    rows = []
    for m in store().queue():
        why = attention(m)
        rows.append({
            "case_id": m["caseId"], "status": m["status"], "status_label": S.LABELS.get(m["status"], m["status"]),
            "synthetic": m.get("synthetic"), "label": m.get("label"), "language": m.get("language"),
            "next_deadline": m.get("nextDeadline"), "updated_at": m.get("updatedAt"),
            "escalated": why is not None, "escalation_reason": why,
        })
    return respond(200, {"cases": rows})


def load(event) -> dict:
    case_id = path_id(event)
    if not caps.valid_case_id(case_id):
        raise HttpError(404, "case not found")
    meta = store().meta(case_id)
    if not meta:
        raise HttpError(404, "case not found")
    return meta


def get_case(event):
    caseworker(event)
    meta = load(event)
    case_id = meta["caseId"]
    items = store().items(case_id)
    bucket = os.environ["BUCKET_NAME"]
    evidence = []
    for e in sorted((i for i in items if i["SK"].startswith("EVIDENCE#")), key=lambda x: x["createdAt"]):
        view = None
        if e["state"] == "sealed":
            view = s3().generate_presigned_url("get_object", ExpiresIn=VIEW_URL_SECONDS, Params={
                "Bucket": bucket, "Key": e["s3Key"], "VersionId": e["versionId"]})
        evidence.append({k: e.get(k) for k in (
            "evidenceId", "type", "contentType", "state", "sha256", "size", "sealedAt", "lockMode",
            "retainUntil", "duplicateOf", "matchesDeviceHash", "rejectReason")} | {"view_url": view})
    events = sorted((i for i in items if i["SK"].startswith("EVENT#")), key=lambda x: x["seq"])
    public = {k: v for k, v in meta.items() if k not in HIDDEN_META}
    of = lambda prefix: [i for i in items if i["SK"].startswith(prefix)]  # noqa: E731
    strip = lambda i: {k: v for k, v in i.items() if k not in ("PK", "SK", "expiresAt")}  # noqa: E731
    rules = next(iter(of("RULES#latest")), None)
    return respond(200, {
        "case": public,
        "status_label": S.LABELS.get(meta["status"], meta["status"]),
        "evidence": evidence,
        "facts": {i["SK"][5:]: strip(i) for i in of("FACT#")},
        "proposals": {i["SK"][9:]: strip(i) for i in of("PROPOSAL#")},
        "extractions": [strip(i) for i in of("EXTRACTION#")],
        "transcripts": [strip(i) for i in of("TRANSCRIPT#")],
        "rules": rules and {"result": rules["result"], "sha256": rules["sha256"]},
        "drafts": {i["SK"][6:]: strip(i) for i in of("DRAFT#")},
        "review": next((strip(i) for i in of("REVIEW")), None),
        "filing": next((strip(i) for i in of("FILING")), None),
        "events": [{k: ev[k] for k in ("seq", "ts", "actor", "action", "data", "hash", "prev_hash")}
                   for ev in events],
        "chain": store().verify(case_id),
    })


def _text(v, name, required=False, limit=MAX_NOTE) -> str:
    if v is None or v == "":
        if required:
            raise HttpError(400, f"{name} is required")
        return ""
    if not isinstance(v, str) or len(v) > limit:
        raise HttpError(400, f"{name} must be text up to {limit} characters")
    return v.strip()


def approve(event):
    """The caseworker's review. Requires the identity check and a view on every judgment item.
    Optional: overrides of overridable checks (with a note) and an edited English packet, which
    must pass the same deterministic verifier as the template."""
    sub = caseworker(event)
    meta = load(event)
    case_id = meta["caseId"]
    if meta["status"] == S.READY_FOR_FILING and meta.get("resumePending") and meta.get("taskToken"):
        # The approval is already recorded but the pipeline could not be resumed: retry the resume only.
        return _after_approval(case_id, meta["taskToken"], sub)
    if meta["status"] != S.WAITING_CASEWORKER_REVIEW:
        raise HttpError(409, f"case is '{S.LABELS.get(meta['status'], meta['status'])}', not waiting for review")
    b = body(event)
    if b.get("identity_verified") is not True:
        raise HttpError(400, "verify the rider's identity first (identity_verified: true)")
    if b.get("identity_method") not in IDENTITY_METHODS:
        raise HttpError(400, f"identity_method: choose one of {list(IDENTITY_METHODS)}")
    try:
        S.transition(meta["status"], S.READY_FOR_FILING, actor_role="caseworker", identity_verified=True)
    except S.TransitionError as e:
        raise HttpError(409, str(e)) from e

    items = store().items(case_id)
    raw_ov = b.get("overrides") or {}
    if not isinstance(raw_ov, dict):
        raise HttpError(400, "overrides must be an object")
    overrides = {}
    for cid, ov in raw_ov.items():
        if not isinstance(ov, dict) or ov.get("result") not in RESULT_TEXT:
            raise HttpError(400, f"override {cid}: result must be one of {sorted(RESULT_TEXT)}")
        overrides[cid] = {"result": ov["result"], "note": _text(ov.get("note"), f"override {cid} note", True),
                          "by": f"caseworker:{sub}"}
    try:
        meta_r, facts, all_ov, result = ruling.evaluate(engine(), items, overrides=overrides)
    except ValueError as e:
        raise HttpError(400, str(e)) from e

    judgments = b.get("judgments") or {}
    if not isinstance(judgments, dict):
        raise HttpError(400, "judgments must be an object")
    needed = [j["id"] for j in result.get("judgment_items", [])]
    missing = [j for j in needed if j not in judgments]
    if missing:
        raise HttpError(400, f"give a view on every judgment item: {missing}")
    unknown = set(judgments) - set(needed)
    if unknown:
        raise HttpError(400, f"unknown judgment items: {sorted(unknown)}")
    views = {}
    for jid in needed:
        j = judgments[jid]
        if not isinstance(j, dict) or j.get("view") not in JUDGMENT_VIEWS:
            raise HttpError(400, f"judgment {jid}: view must be one of {list(JUDGMENT_VIEWS)}")
        views[jid] = {"view": j["view"], "note": _text(j.get("note"), f"judgment {jid} note")}

    now = iso(utcnow())
    puts, updates = [], []
    rules_put, rules_meta, rules_summary = ruling.save_plan(case_id, meta_r, facts, result)
    if overrides:
        puts.append({"item": {"PK": f"CASE#{case_id}", "SK": "OVERRIDES", "overrides": all_ov,
                              "expiresAt": meta.get("expiresAt")}})
        puts.append(rules_put)
    template = P.build(result, facts)["text"]
    drafts = {i["language"]: i for i in items if i["SK"].startswith("DRAFT#")}
    edited = _text(b.get("edited_text_en"), "edited_text_en", limit=MAX_EDIT)
    final_en, source = (edited, "caseworker_edit") if edited else (template, "template")
    check = V.verify_packet(final_en, P.allowed_tokens(result, facts))
    if not check["ok"]:
        raise HttpError(400, "the English packet did not pass verification: " + "; ".join(check["problems"][:5]))
    if final_en != (drafts.get("en") or {}).get("text"):
        puts.append({"item": {"PK": f"CASE#{case_id}", "SK": "DRAFT#en", "language": "en", "text": final_en,
                              "source": source, "templateText": template, "rulesSha256": rules_summary["result_sha256"],
                              "status": "verified", "verifier": check, "expiresAt": meta.get("expiresAt")}})
        for lang, d in drafts.items():
            if lang != "en" and d.get("status") == "verified":
                updates.append({"key": {"PK": f"CASE#{case_id}", "SK": f"DRAFT#{lang}"},
                                "expression": "SET #s = :s", "names": {"#s": "status"},
                                "values": {":s": "stale_after_edit"}})
    puts.append({"item": {"PK": f"CASE#{case_id}", "SK": "REVIEW", "by": f"caseworker:{sub}", "at": now,
                          "identityMethod": b["identity_method"], "judgments": views,
                          "overrides": overrides, "packetSource": source, "expiresAt": meta.get("expiresAt")}})
    token = meta.get("taskToken")
    set_meta = {"status": S.READY_FOR_FILING, "approvedAt": now, "approvedBy": f"caseworker:{sub}",
                "identityVerifiedAt": now, "identityMethod": b["identity_method"]}  # token kept until resumed
    if overrides:
        set_meta.update(rules_meta)
    try:
        store().record(case_id, actor=f"caseworker:{sub}", action="caseworker_approved",
                       expect_status=S.WAITING_CASEWORKER_REVIEW,
                       data={"identity_method": b["identity_method"], "judgments": views,
                             "overrides": {k: v["result"] for k, v in overrides.items()},
                             "packet_source": source, "rules_sha256": rules_summary["result_sha256"]},
                       set_meta=set_meta, puts=puts, updates=updates)
    except ConflictError as e:
        raise HttpError(409, "case changed; reload") from e
    return _after_approval(case_id, token, sub)


def _after_approval(case_id: str, token: str | None, sub: str):
    """Resume the paused run (which then schedules the reminders). If the run is gone (timed out),
    schedule the reminders here. If it could not be reached just now, keep the token and ask the
    caseworker to press Approve again, which retries the resume only."""
    if token:
        outcome, _ = resume.settle(store(), sfn(), case_id, token, actor="system:caseworker_api",
                                   output=json.dumps({"case_id": case_id}))
        if outcome == resume.PENDING:
            raise HttpError(503, "Approval saved, but the case pipeline could not be resumed just now. "
                                 "Press Approve again in a minute to retry.", saved=True)
        if outcome == resume.RESUMED:
            return respond(200, {"case_id": case_id, "status": S.READY_FOR_FILING,
                                 "status_label": S.LABELS[S.READY_FOR_FILING], "warning": None})
    warning = None  # no paused run any more: schedule reminders here instead
    try:
        reminders.schedule_case(store(), scheduler(), case_id, filed=False, actor=f"caseworker:{sub}")
    except Exception as e:  # noqa: BLE001 - approval stands; the caseworker is told
        warning = f"reminders were not scheduled ({type(e).__name__})"
    return respond(200, {"case_id": case_id, "status": S.READY_FOR_FILING,
                         "status_label": S.LABELS[S.READY_FOR_FILING], "warning": warning})


def filed(event):
    """The caseworker filed the complaint (Hakku never does) and records the acknowledgement."""
    sub = caseworker(event)
    meta = load(event)
    case_id = meta["caseId"]
    b = body(event)
    reference = _text(b.get("reference"), "reference (the acknowledgement number or e-mail subject)", True, 120)
    channel = b.get("channel")
    if channel not in FILING_CHANNELS:
        raise HttpError(400, f"channel: choose one of {list(FILING_CHANNELS)}")
    try:
        filed_at = clean_value("notice_datetime", b.get("filed_at"))
        received_at = clean_value("notice_datetime", b.get("received_at"))
    except FactError as e:
        raise HttpError(400, str(e).replace("notice_datetime", "date")) from e
    if not filed_at or not received_at:
        raise HttpError(400, "filed_at and received_at are required")
    if received_at < filed_at:
        raise HttpError(400, "the acknowledgement cannot be received before filing")
    if datetime.fromisoformat(received_at) > now_ist() + timedelta(minutes=10):
        raise HttpError(400, "dates cannot be in the future")
    ack = {"reference": reference, "received_at": received_at}
    try:
        S.transition(meta["status"], S.FILED_ACK_RECORDED, actor_role="caseworker", acknowledgement=ack)
    except S.TransitionError as e:
        raise HttpError(409, str(e)) from e

    filed_fact = {"value": filed_at, "confirmed": True, "source_evidence_id": "caseworker_acknowledgement"}
    meta_r, facts, _, result = ruling.evaluate(engine(), store().items(case_id),
                                               extra_facts={"filed_datetime": filed_fact})
    rules_put, rules_meta, summary = ruling.save_plan(case_id, meta_r, facts, result)
    now = iso(utcnow())
    puts = [rules_put,
            {"item": {"PK": f"CASE#{case_id}", "SK": "FACT#filed_datetime", "name": "filed_datetime",
                      "value": filed_at, "confirmed": True, "source": "caseworker_acknowledgement",
                      "sourceEvidenceId": "caseworker_acknowledgement", "confirmedAt": now,
                      "expiresAt": meta.get("expiresAt")}},
            {"item": {"PK": f"CASE#{case_id}", "SK": "FILING", "reference": reference, "channel": channel,
                      "filedAt": filed_at, "receivedAt": received_at, "recordedBy": f"caseworker:{sub}",
                      "recordedAt": now, "filedTo": _text(b.get("filed_to"), "filed_to", limit=200),
                      "expiresAt": meta.get("expiresAt")}}]
    try:
        store().record(case_id, actor=f"caseworker:{sub}", action="filing_acknowledgement_recorded",
                       expect_status=S.READY_FOR_FILING,
                       data={"reference": reference, "channel": channel, "filed_at": filed_at,
                             "received_at": received_at, "rules": summary},
                       set_meta={"status": S.FILED_ACK_RECORDED, "filedAt": filed_at, **rules_meta}, puts=puts)
    except ConflictError as e:
        raise HttpError(409, "case changed; reload") from e
    warning = None
    try:
        reminders.schedule_case(store(), scheduler(), case_id, filed=True, actor=f"caseworker:{sub}")
    except Exception as e:  # noqa: BLE001 - the recorded filing stands; the caseworker is told
        warning = f"reminders were not scheduled ({type(e).__name__})"
    return respond(200, {"case_id": case_id, "status": S.FILED_ACK_RECORDED,
                         "status_label": S.LABELS[S.FILED_ACK_RECORDED],
                         "deadlines": [d for d in result["deadlines"] if d["anchor"] == "filed"],
                         "warning": warning})


ROUTES = {
    "POST /cases": create_case,
    "GET /queue": queue,
    "GET /cases/{id}": get_case,
    "POST /cases/{id}/approve": approve,
    "POST /cases/{id}/filed": filed,
}


@handle
def handler(event, _context):
    caseworker(event)
    fn = ROUTES.get(route(event))
    if fn is None:
        raise HttpError(404, "not found")
    return fn(event)
