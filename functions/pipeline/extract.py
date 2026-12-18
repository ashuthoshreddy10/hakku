"""Pipeline step: read each sealed screenshot/PDF with Bedrock and store PROPOSED facts.

Nothing here is used by the rule engine until the rider confirms it. If the model fails
for a file, that file is marked for manual entry; the rider types the facts instead.
"""
from __future__ import annotations

import os

import boto3

from hakku_store import extraction as X
from hakku_store.store import Store, iso, utcnow

import bedrock

IMAGE_FORMATS = {"image/jpeg": "jpeg", "image/png": "png", "image/webp": "webp"}

_store = None
_s3 = None


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def content_for(e: dict, data: bytes) -> list:
    if e["contentType"] == "application/pdf":
        block = {"document": {"format": "pdf", "name": "evidence", "source": {"bytes": data}}}
    else:
        block = {"image": {"format": IMAGE_FORMATS[e["contentType"]], "source": {"bytes": data}}}
    hint = f"The worker labelled this file as: {e['type'].replace('_', ' ')}."
    return [block, {"text": hint + " Record what it shows."}]


def handler(event, context):
    case_id = event["case_id"]
    deadline = bedrock.deadline_from(context)
    bucket = os.environ["BUCKET_NAME"]
    items = store().items(case_id)
    meta = next(i for i in items if i["SK"] == "META")
    answers = {i["name"]: i["value"] for i in items if i["SK"].startswith("FACT#") and i.get("source") == "rider_answer"}
    evidence = sorted((i for i in items if i["SK"].startswith("EVIDENCE#") and i["state"] == "sealed"
                       and not i.get("duplicateOf") and i["contentType"] != "" and i["type"] != "voice_note"),
                      key=lambda x: x["createdAt"])
    results, puts, failed = [], [], []
    for e in evidence:
        if bedrock.time_left(deadline) < bedrock.MODEL_BUDGET:
            # Out of time for another model call: the rider types this file's facts instead.
            failed.append(e["evidenceId"])
            puts.append({"item": {"PK": f"CASE#{case_id}", "SK": f"EXTRACTION#{e['evidenceId']}",
                                  "evidenceId": e["evidenceId"], "status": "manual_entry",
                                  "error": "not read: time limit for this step reached",
                                  "expiresAt": meta.get("expiresAt")}})
            continue
        obj = s3().get_object(Bucket=bucket, Key=e["s3Key"], VersionId=e["versionId"])
        data = obj["Body"].read()
        try:
            r = bedrock.call_tool(system=X.SYSTEM, content=content_for(e, data), tool=X.TOOL,
                                  models=bedrock.models("EXTRACT_MODEL_ID"), deadline=deadline)
        except Exception as err:  # noqa: BLE001 - any model failure falls back to manual entry
            failed.append(e["evidenceId"])
            puts.append({"item": {"PK": f"CASE#{case_id}", "SK": f"EXTRACTION#{e['evidenceId']}",
                                  "evidenceId": e["evidenceId"], "status": "manual_entry",
                                  "error": str(err)[:300], "expiresAt": meta.get("expiresAt")}})
            continue
        clean = X.validate(r["input"])
        results.append({"evidence_id": e["evidenceId"], "type": e["type"], "extraction": clean})
        puts.append({"item": {"PK": f"CASE#{case_id}", "SK": f"EXTRACTION#{e['evidenceId']}",
                              "evidenceId": e["evidenceId"], "status": "ok", "fields": clean,
                              "model": r["model"], "latencyMs": r["latency_ms"],
                              "usage": r["usage"], "expiresAt": meta.get("expiresAt")}})
    proposals = X.merge(results, answers)
    for name, p in proposals.items():
        puts.append({"item": {"PK": f"CASE#{case_id}", "SK": f"PROPOSAL#{name}", **p,
                              "expiresAt": meta.get("expiresAt")}})
    store().record(case_id, actor="system:extract", action="evidence_read",
                   data={"read": [r["evidence_id"] for r in results], "manual_entry": failed,
                         "proposed": sorted(k for k in proposals if not k.startswith("_")),
                         "instructions_in_evidence": proposals.get("_flags", {}).get("instructions_in_evidence", [])},
                   puts=puts)
    return {"case_id": case_id, "read": len(results), "manual_entry": failed, "at": iso(utcnow())}
