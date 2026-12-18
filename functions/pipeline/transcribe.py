"""Pipeline steps: transcribe the rider's voice note (Amazon Transcribe, batch).

Telugu -> te-IN, Hindi -> hi-IN, English -> en-IN. Urdu has no Transcribe locale: it is
sent as hi-IN and flagged low confidence; the rider and caseworker see that flag.

The transcript JSON is written to the case's own prefix in the evidence bucket (same KMS key,
same 7-day expiry), not to a Transcribe-managed bucket, and the job record is deleted after.
"""
from __future__ import annotations

import json
import os

import boto3

from hakku_store.store import Store

LOCALES = {"te": "te-IN", "hi": "hi-IN", "en": "en-IN", "ur": "hi-IN"}
MAX_CHECKS = 40

_store = None
_tx = None
_s3 = None


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


def tx():
    global _tx
    if _tx is None:
        _tx = boto3.client("transcribe")
    return _tx


def job_name(case_id: str, evidence_id: str) -> str:
    return f"hakku-{case_id}-{evidence_id}"


def output_key(case_id: str, evidence_id: str) -> str:
    return f"cases/{case_id}/transcripts/{evidence_id}.json"


def start(event, _context):
    case_id = event["case_id"]
    items = store().items(case_id)
    meta = next(i for i in items if i["SK"] == "META")
    notes = [i for i in items if i["SK"].startswith("EVIDENCE#") and i["type"] == "voice_note"
             and i["state"] == "sealed" and not i.get("duplicateOf")]
    if not notes:
        return {"case_id": case_id, "status": "NONE", "checks": 0}
    note = sorted(notes, key=lambda x: x["createdAt"])[-1]  # latest recording
    lang = meta.get("language") or "te"
    fmt = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4", "audio/mpeg": "mp3",
           "audio/wav": "wav"}[note["contentType"]]
    name = job_name(case_id, note["evidenceId"])
    bucket = os.environ["BUCKET_NAME"]
    kms = {"OutputEncryptionKMSKeyId": os.environ["EVIDENCE_KEY_ARN"]} if os.environ.get("EVIDENCE_KEY_ARN") else {}
    try:
        tx().start_transcription_job(
            TranscriptionJobName=name, LanguageCode=LOCALES.get(lang, "te-IN"), MediaFormat=fmt,
            Media={"MediaFileUri": f"s3://{bucket}/{note['s3Key']}"},
            OutputBucketName=bucket, OutputKey=output_key(case_id, note["evidenceId"]), **kms)
    except tx().exceptions.ConflictException:
        pass  # already started (step retried)
    return {"case_id": case_id, "status": "IN_PROGRESS", "job": name, "evidence_id": note["evidenceId"],
            "language": lang, "checks": 0}


def check(event, _context):
    job = tx().get_transcription_job(TranscriptionJobName=event["job"])["TranscriptionJob"]
    status = job["TranscriptionJobStatus"]
    out = {**event, "checks": event.get("checks", 0) + 1, "status": status}
    if status == "IN_PROGRESS" or status == "QUEUED":
        out["status"] = "IN_PROGRESS" if out["checks"] < MAX_CHECKS else "FAILED"
        return out
    if status == "FAILED":
        out["reason"] = job.get("FailureReason", "")[:300]
        store().record(event["case_id"], actor="system:transcribe", action="voice_note_not_transcribed",
                       data={"evidence_id": event["evidence_id"], "reason": out["reason"]})
        return out
    obj = s3().get_object(Bucket=os.environ["BUCKET_NAME"], Key=output_key(event["case_id"], event["evidence_id"]))
    text = json.loads(obj["Body"].read())["results"]["transcripts"][0]["transcript"]
    save(event["case_id"], event["evidence_id"], text, job["LanguageCode"], event.get("language"))
    try:
        tx().delete_transcription_job(TranscriptionJobName=event["job"])
    except Exception:  # noqa: BLE001 - job metadata only; the transcript is already saved
        pass
    return {**out, "status": "COMPLETED"}


def save(case_id: str, evidence_id: str, text: str, locale: str, lang: str | None):
    low = lang == "ur"
    meta = store().meta(case_id)
    store().record(case_id, actor="system:transcribe", action="voice_note_transcribed",
                   data={"evidence_id": evidence_id, "locale": locale, "chars": len(text),
                         "low_confidence": low},
                   puts=[{"item": {"PK": f"CASE#{case_id}", "SK": f"TRANSCRIPT#{evidence_id}",
                                   "evidenceId": evidence_id, "text": text, "locale": locale,
                                   "lowConfidence": low,
                                   "note": "Urdu speech transcribed as Hindi; check carefully." if low else None,
                                   "expiresAt": meta.get("expiresAt")}}])
