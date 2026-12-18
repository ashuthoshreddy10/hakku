"""Pipeline step Lambdas. One module, one handler per step (separate functions in SAM).

STATUS: scaffold. Steps marked STUB return placeholders and are replaced during the
build (hash/extract/transcribe/draft/verify). store_task_token is real.
"""
import os
import time

import boto3

TABLE = os.environ.get("TABLE_NAME", "")
_ddb = boto3.resource("dynamodb") if TABLE else None


def store_task_token(event, _context):
    """Persist a waitForTaskToken token on the case so the API can resume the run."""
    case_id, pause, token = event["case_id"], event["pause"], event["task_token"]
    if pause not in ("rider_confirmation", "caseworker_approval"):
        raise ValueError(f"unknown pause {pause}")
    _ddb.Table(TABLE).update_item(
        Key={"PK": f"CASE#{case_id}", "SK": "META"},
        UpdateExpression="SET #t = :t, #p = :p, pausedAt = :now",
        ExpressionAttributeNames={"#t": "taskToken", "#p": "pausedFor"},
        ExpressionAttributeValues={":t": token, ":p": pause, ":now": int(time.time())},
    )
    return {"stored": True}


def _stub(step):
    def handler(event, _context):
        return {**event, "stub_steps": [*event.get("stub_steps", []), step]}
    return handler


hash_evidence = _stub("hash_evidence")      # STUB: SHA-256 per object, EVIDENCE# items
extract = _stub("extract")                  # STUB: Bedrock vision -> schema JSON with evidence IDs
transcribe = _stub("transcribe")            # STUB: Transcribe batch te-IN / hi-IN
draft = _stub("draft")                      # STUB: Bedrock drafting
verify_draft = _stub("verify_draft")        # STUB: reject drafts whose facts differ from confirmed facts
schedule_deadlines = _stub("schedule_deadlines")  # STUB: EventBridge Scheduler one-time schedules
