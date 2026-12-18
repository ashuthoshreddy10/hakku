"""Seal evidence on arrival: hash, check, detect duplicates, then Object Lock that version.

Triggered by EventBridge "Object Created" from the evidence bucket, and again by the
pipeline's HashEvidence step (sweeps anything still pending at submission).

A SHA-256 proves the file is unchanged since it was sealed. It does not prove the
screenshot is authentic.
"""
from __future__ import annotations

import hashlib
import os
from datetime import timedelta

import boto3
from botocore.exceptions import ClientError

from hakku_store import evidence as E
from hakku_store.store import ConflictError, Store, iso, utcnow

CHUNK = 1024 * 1024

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


def seal(bucket: str, key: str, version_id: str | None = None) -> dict:
    parsed = E.parse_key(key)
    if not parsed:
        return {"sealed": False, "reason": "not an evidence key", "key": key}
    case_id, evidence_id = parsed
    items = {e["evidenceId"]: e for e in store().evidence(case_id)}
    item = items.get(evidence_id)
    if item is None:
        return {"sealed": False, "reason": "no evidence record", "key": key}
    if item["state"] != "pending_upload":
        return {"sealed": item["state"] == "sealed", "reason": f"already {item['state']}", "key": key}

    try:
        obj = s3().get_object(Bucket=bucket, Key=key, **({"VersionId": version_id} if version_id else {}))
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("NoSuchKey", "NoSuchVersion", "404"):
            raise
        return {"sealed": False, "reason": "not uploaded yet", "key": key}
    version_id = obj.get("VersionId") or version_id
    h, size, head = hashlib.sha256(), 0, b""
    for chunk in obj["Body"].iter_chunks(CHUNK):
        if len(head) < 16:
            head += chunk[: 16 - len(head)]
        h.update(chunk)
        size += len(chunk)
    digest = h.hexdigest()

    reason = None
    sniffed = E.sniff(head)
    if size > int(item["maxBytes"]):
        reason = "file larger than allowed"
    elif sniffed is None or sniffed != item["contentType"]:
        reason = f"file content is {sniffed or 'unrecognised'}, declared {item['contentType']}"

    key_ = {"PK": f"CASE#{case_id}", "SK": f"EVIDENCE#{evidence_id}"}
    if reason:
        # Unsealed, so the version can still be removed. Record why.
        s3().delete_object(Bucket=bucket, Key=key, VersionId=version_id)
        _record(case_id, "evidence_rejected", {"evidence_id": evidence_id, "reason": reason, "sha256": digest},
                key_, {"state": "rejected", "rejectReason": reason, "sha256": digest, "size": size})
        return {"sealed": False, "reason": reason, "key": key}

    duplicate_of = next((e["evidenceId"] for e in items.values()
                         if e["evidenceId"] != evidence_id and e.get("sha256") == digest
                         and e["state"] == "sealed"), None)

    mode = os.environ.get("LOCK_MODE", "COMPLIANCE")
    days = int(os.environ.get("LOCK_DAYS", "1"))
    retain_until = utcnow() + timedelta(days=days)
    s3().put_object_retention(Bucket=bucket, Key=key, VersionId=version_id,
                              Retention={"Mode": mode, "RetainUntilDate": retain_until})
    device = item.get("deviceSha256")
    fields = {"state": "sealed", "sha256": digest, "size": size, "versionId": version_id,
              "sealedAt": iso(utcnow()), "lockMode": mode, "retainUntil": iso(retain_until),
              "matchesDeviceHash": (device == digest) if device else None, "duplicateOf": duplicate_of}
    _record(case_id, "evidence_sealed",
            {"evidence_id": evidence_id, "sha256": digest, "size": size, "version_id": version_id,
             "lock_mode": mode, "duplicate_of": duplicate_of}, key_, fields)
    return {"sealed": True, "evidence_id": evidence_id, "sha256": digest, "duplicate_of": duplicate_of}


def _record(case_id, action, data, key, fields):
    fields = {k: v for k, v in fields.items() if v is not None}
    names = {f"#f{i}": k for i, k in enumerate(fields)}
    values = {f":v{i}": v for i, v in enumerate(fields.values())}
    values[":pending"] = "pending_upload"
    names["#state"] = "state"
    try:
        store().record(case_id, actor="system:seal", action=action, data=data, updates=[{
            "key": key,
            "expression": "SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields))),
            "condition": "#state = :pending",
            "names": names, "values": values}])
    except ConflictError:
        pass  # sealed concurrently by the other trigger; that write recorded it


def on_object_created(event, _context):
    """EventBridge target for S3 'Object Created'."""
    d = event.get("detail", {})
    return seal(d["bucket"]["name"], d["object"]["key"], d["object"].get("version-id"))


def sweep_case(event, _context):
    """Pipeline step: seal anything uploaded but not yet sealed; report the evidence set."""
    case_id = event["case_id"]
    bucket = os.environ["BUCKET_NAME"]
    results = [seal(bucket, e["s3Key"]) for e in store().evidence(case_id) if e["state"] == "pending_upload"]
    ev = store().evidence(case_id)
    return {**event, "evidence": [
        {"evidence_id": e["evidenceId"], "type": e["type"], "sha256": e.get("sha256"),
         "s3_key": e["s3Key"], "version_id": e.get("versionId"), "content_type": e["contentType"]}
        for e in ev if e["state"] == "sealed" and not e.get("duplicateOf")],
        "sweep": results}
