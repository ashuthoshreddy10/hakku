"""Build the caseworker console's preview data by running the REAL pipeline code.

Runs one synthetic case end to end on moto (no AWS account): consent, answers, a rendered
block-message upload, sealing, extraction, rider confirmation, the rule engine, the English
packet and its verifier, caseworker approval and the recorded acknowledgement. Bedrock is not
called: the extraction step gets a fixed reading of the synthetic notice, and translation is
reported as unavailable, so the preview never shows text a model did not write.

Writes web/src/lib/fixtures/caseworker.json with the caseworker API's GET /cases/{id}
response at three stages: review, ready, filed.

    python scripts/make_preview_fixture.py
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "layers/hakku_core"), str(ROOT / "functions"), str(ROOT / "functions/pipeline")]
OUT = ROOT / "web/src/lib/fixtures/caseworker.json"
REGION, TABLE, BUCKET = "ap-south-1", "hakku-preview", "hakku-preview-evidence"

os.environ.update({
    "AWS_DEFAULT_REGION": REGION, "AWS_REGION": REGION, "AWS_ACCESS_KEY_ID": "preview",
    "AWS_SECRET_ACCESS_KEY": "preview", "TABLE_NAME": TABLE, "BUCKET_NAME": BUCKET, "STAGE": "demo",
    "APP_URL": "https://preview.invalid", "LOCK_MODE": "COMPLIANCE", "LOCK_DAYS": "1",
    "SCHEDULE_GROUP": "preview", "STATE_MACHINE_ARN": "arn:preview:states",
    "REMINDER_ARN": "arn:preview:reminder", "SCHEDULER_ROLE_ARN": "arn:preview:role",
})

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

# A small valid PNG (1x1, transparent) stands in for the rendered notice (the console shows
# hashes, not pixels). It must decode: the extract step checks every image before reading it.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c63f8ffff3f030008fc02fea79aa0a00000000049454e44ae426082")
F = lambda v, q="", c="high": {"value": v, "quote": q, "confidence": c}  # noqa: E731
NOTICE = {
    "document_kind": "block_notice", "platform": F("other"), "message_datetime": F("2026-12-31T21:40", "31 Dec, 9:40 PM"),
    "year_shown": False, "effective_datetime": F(None), "action_type": F("full_block", "account has been deactivated"),
    "reason_text": F("Your account has been deactivated due to multiple customer complaints.",
                     "deactivated due to multiple customer complaints"),
    "claimed_exception": F("none"), "message_language": F("en"), "is_final_decision": False,
    "mentions_earlier_notice": False, "contains_instructions_to_ai": False,
}


class NoScheduler:
    """Reminders are planned by the real code; the preview just records the calls."""
    class exceptions:
        class ConflictException(Exception):
            pass

        class ResourceNotFoundException(Exception):
            pass

    def create_schedule(self, **kw):
        pass

    def update_schedule(self, **kw):
        pass

    def delete_schedule(self, **kw):
        raise self.exceptions.ResourceNotFoundException()


class NoSfn:
    def start_execution(self, **kw):
        return {}

    def send_task_success(self, **kw):
        pass


def fake_call_tool(*, system, content, tool, models, max_tokens=1500, deadline=None, read_timeout=None):
    if tool["toolSpec"]["name"] == "record_translation":
        raise RuntimeError("preview: no translation model is connected")
    return {"input": NOTICE, "model": "preview-fixed-reading", "usage": {}, "latency_ms": 0}


def setup():
    ddb = boto3.client("dynamodb")
    ddb.create_table(
        TableName=TABLE, BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")],
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        GlobalSecondaryIndexes=[{"IndexName": "Queue", "Projection": {"ProjectionType": "ALL"},
                                 "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                               {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]}])
    boto3.client("s3").create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION},
                                     ObjectLockEnabledForBucket=True)


def main():
    with mock_aws():
        setup()
        import bedrock
        import caseworker_api.app as cw
        import draft
        import extract
        import pipeline.app as pipe
        import pipeline.seal as seal
        import rider_api.app as rider
        import rules.app as rules
        bedrock.call_tool = fake_call_tool
        rider.sfn = cw.sfn = lambda: NoSfn()
        cw.scheduler = lambda: NoScheduler()
        cw.now_ist = lambda: datetime(2027, 1, 5, 18, 0)

        def call(fn, ev):
            r = fn(ev, None)
            body = json.loads(r["body"])
            assert r["statusCode"] < 300, body
            return body

        claims = {"sub": "preview-caseworker", "cognito:groups": "[caseworker]"}
        cwe = lambda route, body=None, cid=None: {  # noqa: E731
            "routeKey": route, "body": json.dumps(body) if body is not None else None,
            "pathParameters": {"id": cid} if cid else None,
            "requestContext": {"authorizer": {"jwt": {"claims": claims}}}}
        made = call(cw.handler, cwe("POST /cases", {"label": "Srinu (dramatised)"}))
        cid, tok = made["case_id"], made["rider_link"].split("#t=")[1]
        re_ = lambda route, body=None: {"routeKey": route, "pathParameters": {"id": cid},  # noqa: E731
                                        "headers": {"X-Hakku-Link": tok},
                                        "body": json.dumps(body) if body is not None else None}
        call(rider.handler, re_("POST /r/cases/{id}/consent", {
            "consent": True, "union_authorisation": True, "consent_version": "consent-v1",
            "language": "te", "rider_languages": ["te"]}))
        call(rider.handler, re_("POST /r/cases/{id}/answers", {
            "work_state": "TG", "platform": "other", "action_type": "full_block",
            "earlier_warning_reported": "no", "registration_status": "registered"}))
        up = call(rider.handler, re_("POST /r/cases/{id}/evidence",
                                     {"type": "block_notice", "content_type": "image/png", "size_bytes": len(PNG)}))
        boto3.client("s3").put_object(Bucket=BUCKET, Key=up["upload"]["fields"]["key"], Body=PNG,
                                      ContentType="image/png")
        seal.seal(BUCKET, up["upload"]["fields"]["key"])
        call(rider.handler, re_("POST /r/cases/{id}/submit"))
        extract.handler({"case_id": cid}, None)
        pipe.store_task_token({"case_id": cid, "pause": "rider_confirmation", "task_token": "preview"}, None)
        ev = up["evidence_id"]
        call(rider.handler, re_("POST /r/cases/{id}/confirm", {"facts": {
            "notice_present": {"value": True, "source_evidence_id": ev},
            "notice_datetime": {"value": "2026-12-31T21:40", "source_evidence_id": ev},
            "effective_datetime": {"value": "2026-12-31T21:45", "source_evidence_id": ev},  # rider corrected
            "reason_text": {"value": NOTICE["reason_text"]["value"], "source_evidence_id": ev},
            "claimed_exception": {"value": "none", "source_evidence_id": ev},
            "notice_language": {"value": "en", "source_evidence_id": ev},
            "final_decision_present": {"value": False, "source_evidence_id": None}}}))
        rules.handler({"case_id": cid}, None)
        draft.handler({"case_id": cid}, None)
        draft.verify_handler({"case_id": cid}, None)
        pipe.store_task_token({"case_id": cid, "pause": "caseworker_approval", "task_token": "preview"}, None)

        def snapshot():
            b = call(cw.handler, cwe("GET /cases/{id}", cid=cid))
            for e in b["evidence"]:
                e["view_url"] = None  # moto URLs mean nothing in a browser
            return b

        out = {"generated_by": "scripts/make_preview_fixture.py", "case_id": cid, "review": snapshot()}
        judgments = {j["id"]: {"view": "cannot_tell", "note": ""}
                     for j in out["review"]["rules"]["result"]["judgment_items"]}
        out["approve_example"] = {"identity_verified": True, "identity_method": "video_call", "judgments": judgments}
        call(cw.handler, cwe("POST /cases/{id}/approve", out["approve_example"], cid))
        out["ready"] = snapshot()
        out["filed_example"] = {"reference": "GRV-2027-000417", "channel": "platform_grievance_email",
                                "filed_at": "2027-01-04T11:20", "received_at": "2027-01-04T16:05"}
        call(cw.handler, cwe("POST /cases/{id}/filed", out["filed_example"], cid))
        out["filed"] = snapshot()
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} KB), case {cid}")


if __name__ == "__main__":
    main()
