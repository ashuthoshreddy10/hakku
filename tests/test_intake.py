"""Intake flow against moto: case creation, rider link, consent, presigned upload, sealing,
duplicates, rejection, submission, and the hash-chained event log."""
import hashlib
import json

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from hakku_store import events as EV
from hakku_store.store import Store

REGION = "ap-south-1"
TABLE = "hakku-test"
BUCKET = "hakku-evidence-test"



def _image(fmt: str, colour: str, size=(64, 48)) -> bytes:
    """A real, decodable image: the extract step checks that evidence decodes before reading it."""
    import io

    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, fmt)
    return out.getvalue()


JPEG = _image("JPEG", "white")
JPEG2 = _image("JPEG", "grey", (80, 60))
PNG = _image("PNG", "white")
WEBM = b"\x1a\x45\xdf\xa3" + b"a" * 800


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("TABLE_NAME", TABLE)
    monkeypatch.setenv("BUCKET_NAME", BUCKET)
    monkeypatch.setenv("STAGE", "demo")
    monkeypatch.setenv("APP_URL", "https://app.example")
    monkeypatch.setenv("LOCK_MODE", "COMPLIANCE")
    monkeypatch.setenv("LOCK_DAYS", "1")
    with mock_aws():
        ddb = boto3.client("dynamodb")
        ddb.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{"IndexName": "Queue", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                                   {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]}])
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION},
                         ObjectLockEnabledForBucket=True)
        iam = boto3.client("iam")
        role = iam.create_role(RoleName="sfn", AssumeRolePolicyDocument="{}")["Role"]["Arn"]
        sm = boto3.client("stepfunctions").create_state_machine(
            name="pipeline", roleArn=role,
            definition=json.dumps({"StartAt": "P", "States": {"P": {"Type": "Pass", "End": True}}}))
        monkeypatch.setenv("STATE_MACHINE_ARN", sm["stateMachineArn"])

        import caseworker_api.app as cw
        import pipeline.seal as seal
        import rider_api.app as rider
        for mod in (cw, seal, rider):
            for attr in ("_store", "_s3", "_sfn"):
                if hasattr(mod, attr):
                    monkeypatch.setattr(mod, attr, None)
        yield {"s3": s3, "cw": cw, "rider": rider, "seal": seal, "store": Store(TABLE)}


# -- event helpers -------------------------------------------------------------------

def cw_event(route, body=None, case_id=None, groups="[caseworker]", sub="cw-sub-1"):
    return {"routeKey": route, "body": json.dumps(body) if body is not None else None,
            "pathParameters": {"id": case_id} if case_id else None,
            "requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub, "cognito:groups": groups}}}}}


def rider_event(route, case_id, token, body=None):
    return {"routeKey": route, "pathParameters": {"id": case_id},
            "headers": {"X-Hakku-Link": token} if token else {},
            "body": json.dumps(body) if body is not None else None}


def call(fn, event):
    r = fn(event, None)
    return r["statusCode"], json.loads(r["body"])


def new_case(aws):
    code, b = call(aws["cw"].handler, cw_event("POST /cases", {"label": "Srinu demo"}))
    assert code == 201
    return b["case_id"], b["rider_link"].split("#t=")[1]


CONSENT = {"consent": True, "union_authorisation": True, "consent_version": "consent-v1",
           "language": "te", "rider_languages": ["te", "hi"]}


def consented_case(aws):
    cid, tok = new_case(aws)
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/consent", cid, tok, CONSENT))
    assert code == 200
    return cid, tok


def upload(aws, cid, tok, data, etype="block_notice", ct="image/jpeg", device_hash=None, size=None):
    req = {"type": etype, "content_type": ct, "size_bytes": size or len(data)}
    if device_hash:
        req["sha256"] = device_hash
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok, req))
    assert code == 201, b
    key = b["upload"]["fields"]["key"]
    aws["s3"].put_object(Bucket=BUCKET, Key=key, Body=data, ContentType=ct)
    return b["evidence_id"], key


# -- case creation and link auth ----------------------------------------------------------

def test_create_case_requires_caseworker_group(aws):
    code, _ = call(aws["cw"].handler, cw_event("POST /cases", {}, groups="[rider]"))
    assert code == 403


def test_create_case_stores_only_token_hash(aws):
    cid, tok = new_case(aws)
    meta = aws["store"].meta(cid)
    assert meta["linkHash"] == hashlib.sha256(tok.encode()).hexdigest()
    assert tok not in json.dumps(meta)
    assert meta["synthetic"] is True and meta["status"] == "draft" and meta["expiresAt"]


def test_demo_stage_forces_synthetic(aws):
    code, b = call(aws["cw"].handler, cw_event("POST /cases", {"synthetic": False}))
    assert code == 201 and b["synthetic"] is True


@pytest.mark.parametrize("which", ["wrong_token", "no_token", "bad_case_id", "other_case"])
def test_rider_link_cannot_read_other_or_wrong_case(aws, which):
    cid, tok = new_case(aws)
    other_cid, other_tok = new_case(aws)
    ev = {"wrong_token": (cid, "nope"), "no_token": (cid, None), "bad_case_id": ("../etc", tok),
          "other_case": (other_cid, tok)}[which]
    code, b = call(aws["rider"].handler, rider_event("GET /r/cases/{id}", *ev))
    assert code == 404 and b == {"error": "case not found"}


def test_rider_view_has_consent_text_and_badge(aws):
    cid, tok = new_case(aws)
    code, b = call(aws["rider"].handler, rider_event("GET /r/cases/{id}", cid, tok))
    assert code == 200
    assert b["status"] == "draft" and b["consent"]["version"] == "consent-v1"
    assert b["badge"] == "SYNTHETIC CASE: dramatised"
    assert "s3Key" not in json.dumps(b) and "linkHash" not in json.dumps(b)


def test_expired_link(aws):
    cid, tok = new_case(aws)
    aws["store"].table.update_item(Key={"PK": f"CASE#{cid}", "SK": "META"},
                                   UpdateExpression="SET linkExpiresAt = :p",
                                   ExpressionAttributeValues={":p": "2020-01-01T00:00:00.000000Z"})
    assert call(aws["rider"].handler, rider_event("GET /r/cases/{id}", cid, tok))[0] == 410


# -- consent -----------------------------------------------------------------------------

def test_no_upload_before_consent(aws):
    cid, tok = new_case(aws)
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok,
                                                     {"type": "block_notice", "content_type": "image/jpeg",
                                                      "size_bytes": 100}))
    assert code == 409


@pytest.mark.parametrize("change", [{"consent": False}, {"union_authorisation": None},
                                    {"language": "fr"}, {"rider_languages": []}])
def test_consent_must_be_complete(aws, change):
    cid, tok = new_case(aws)
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/consent", cid, tok, {**CONSENT, **change}))
    assert code == 400


def test_consent_version_must_match(aws):
    cid, tok = new_case(aws)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/consent", cid, tok,
                                                     {**CONSENT, "consent_version": "old"}))
    assert code == 409 and b["current"] == "consent-v1"


def test_consent_recorded_once(aws):
    cid, tok = consented_case(aws)
    meta = aws["store"].meta(cid)
    assert meta["status"] == "intake" and meta["consentAt"] and meta["unionAuthorisationAt"]
    assert meta["riderLanguages"] == ["hi", "te"]
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/consent", cid, tok, CONSENT))
    assert code == 409


# -- upload requests ------------------------------------------------------------------------

@pytest.mark.parametrize("req,msg", [
    ({"type": "selfie", "content_type": "image/jpeg", "size_bytes": 10}, "unknown evidence type"),
    ({"type": "block_notice", "content_type": "image/gif", "size_bytes": 10}, "not accepted"),
    ({"type": "voice_note", "content_type": "image/jpeg", "size_bytes": 10}, "not accepted"),
    ({"type": "block_notice", "content_type": "image/jpeg", "size_bytes": 9 * 1024 * 1024}, "larger than"),
    ({"type": "block_notice", "content_type": "image/jpeg", "size_bytes": 0}, "positive integer"),
    ({"type": "block_notice", "content_type": "image/jpeg", "size_bytes": "10"}, "positive integer"),
    ({"type": "block_notice", "content_type": "image/jpeg", "size_bytes": 10, "sha256": "abc"}, "sha256"),
])
def test_upload_request_validation(aws, req, msg):
    cid, tok = consented_case(aws)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok, req))
    assert code == 400 and msg in b["error"]


def test_presigned_post_enforces_type_and_size(aws):
    cid, tok = consented_case(aws)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok,
                                                     {"type": "block_notice", "content_type": "image/png",
                                                      "size_bytes": 500}))
    assert code == 201
    fields = b["upload"]["fields"]
    policy = json.loads(__import__("base64").b64decode(fields["policy"]))
    assert ["content-length-range", 1, 8 * 1024 * 1024] in policy["conditions"]
    assert {"Content-Type": "image/png"} in policy["conditions"]
    assert fields["key"] == f"cases/{cid}/evidence/{b['evidence_id']}.png"
    assert b["upload"]["url"].startswith("https://")


def test_file_limit(aws, monkeypatch):
    from hakku_store import evidence as E
    monkeypatch.setattr(E, "MAX_FILES_PER_CASE", 2)
    cid, tok = consented_case(aws)
    req = {"type": "chat", "content_type": "image/jpeg", "size_bytes": 10}
    for _ in range(2):
        assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok, req))[0] == 201
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok, req))[0] == 409


# -- sealing ---------------------------------------------------------------------------------

def test_seal_hashes_and_locks_the_version(aws):
    cid, tok = consented_case(aws)
    digest = hashlib.sha256(JPEG).hexdigest()
    evid, key = upload(aws, cid, tok, JPEG, device_hash=digest)
    r = aws["seal"].seal(BUCKET, key)
    assert r["sealed"] and r["sha256"] == digest
    item = next(e for e in aws["store"].evidence(cid) if e["evidenceId"] == evid)
    assert item["state"] == "sealed" and item["matchesDeviceHash"] is True and item["lockMode"] == "COMPLIANCE"
    head = aws["s3"].head_object(Bucket=BUCKET, Key=key, VersionId=item["versionId"])
    assert head["ObjectLockMode"] == "COMPLIANCE" and head["ObjectLockRetainUntilDate"]


def test_locked_evidence_cannot_be_deleted(aws):
    cid, tok = consented_case(aws)
    evid, key = upload(aws, cid, tok, JPEG)
    aws["seal"].seal(BUCKET, key)
    version = next(e for e in aws["store"].evidence(cid) if e["evidenceId"] == evid)["versionId"]
    with pytest.raises(ClientError):
        aws["s3"].delete_object(Bucket=BUCKET, Key=key, VersionId=version)


def test_device_hash_mismatch_is_recorded_not_hidden(aws):
    cid, tok = consented_case(aws)
    evid, key = upload(aws, cid, tok, JPEG, device_hash="0" * 64)
    aws["seal"].seal(BUCKET, key)
    item = next(e for e in aws["store"].evidence(cid) if e["evidenceId"] == evid)
    assert item["state"] == "sealed" and item["matchesDeviceHash"] is False


def test_duplicate_detected_by_hash(aws):
    cid, tok = consented_case(aws)
    first, k1 = upload(aws, cid, tok, JPEG)
    aws["seal"].seal(BUCKET, k1)
    second, k2 = upload(aws, cid, tok, JPEG, etype="chat")
    r = aws["seal"].seal(BUCKET, k2)
    assert r["duplicate_of"] == first


def test_content_not_matching_declared_type_is_rejected_and_removed(aws):
    cid, tok = consented_case(aws)
    evid, key = upload(aws, cid, tok, JPEG, ct="image/png", size=len(JPEG))
    r = aws["seal"].seal(BUCKET, key)
    assert not r["sealed"] and "declared image/png" in r["reason"]
    item = next(e for e in aws["store"].evidence(cid) if e["evidenceId"] == evid)
    assert item["state"] == "rejected"
    assert "Versions" not in aws["s3"].list_object_versions(Bucket=BUCKET, Prefix=key)


def test_voice_note_seals(aws):
    cid, tok = consented_case(aws)
    _, key = upload(aws, cid, tok, WEBM, etype="voice_note", ct="audio/webm")
    assert aws["seal"].seal(BUCKET, key)["sealed"]


def test_seal_is_idempotent(aws):
    cid, tok = consented_case(aws)
    _, key = upload(aws, cid, tok, JPEG)
    aws["seal"].seal(BUCKET, key)
    n = len(aws["store"].events(cid))
    r = aws["seal"].seal(BUCKET, key)
    assert r == {"sealed": True, "reason": "already sealed", "key": key}
    assert len(aws["store"].events(cid)) == n


def test_eventbridge_trigger_shape(aws):
    cid, tok = consented_case(aws)
    _, key = upload(aws, cid, tok, PNG, ct="image/png")
    ev = {"detail": {"bucket": {"name": BUCKET}, "object": {"key": key}}}
    assert aws["seal"].on_object_created(ev, None)["sealed"]


def test_non_evidence_key_ignored(aws):
    assert aws["seal"].seal(BUCKET, "random/file.txt")["sealed"] is False


def test_seal_before_upload_waits(aws):
    cid, tok = consented_case(aws)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok,
                                                     {"type": "chat", "content_type": "image/jpeg",
                                                      "size_bytes": 10}))
    r = aws["seal"].seal(BUCKET, b["upload"]["fields"]["key"])
    assert r["reason"] == "not uploaded yet"


# -- submission --------------------------------------------------------------------------------

def test_submit_needs_sealed_evidence(aws):
    cid, tok = consented_case(aws)
    upload(aws, cid, tok, JPEG)  # uploaded but not sealed yet
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))
    assert code == 409


def test_submit_starts_pipeline_once(aws):
    cid, tok = consented_case(aws)
    _, key = upload(aws, cid, tok, JPEG)
    aws["seal"].seal(BUCKET, key)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))
    assert code == 202 and b["status"] == "processing"
    sfn = boto3.client("stepfunctions")
    import os
    execs = sfn.list_executions(stateMachineArn=os.environ["STATE_MACHINE_ARN"])["executions"]
    assert [e["name"] for e in execs] == [f"{cid}-1"]
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))[0] == 409
    # uploads close after submission
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/evidence", cid, tok,
                                                     {"type": "chat", "content_type": "image/jpeg",
                                                      "size_bytes": 10}))
    assert code == 409


def test_sweep_seals_pending_and_lists_evidence(aws):
    cid, tok = consented_case(aws)
    e1, _ = upload(aws, cid, tok, JPEG)
    e2, _ = upload(aws, cid, tok, JPEG2, etype="earnings")
    out = aws["seal"].sweep_case({"case_id": cid}, None)
    assert sorted(x["evidence_id"] for x in out["evidence"]) == sorted([e1, e2])
    assert all(x["sha256"] and x["version_id"] for x in out["evidence"])


# -- caseworker views and the event chain ----------------------------------------------------------

def test_caseworker_case_view_and_chain(aws):
    cid, tok = consented_case(aws)
    _, key = upload(aws, cid, tok, JPEG)
    aws["seal"].seal(BUCKET, key)
    code, b = call(aws["cw"].handler, cw_event("GET /cases/{id}", case_id=cid))
    assert code == 200
    assert b["chain"]["ok"] is True and b["chain"]["count"] == 4
    assert [e["action"] for e in b["events"]] == ["case_created", "consent_recorded", "upload_requested",
                                                   "evidence_sealed"]
    assert "linkHash" not in b["case"]
    assert b["evidence"][0]["view_url"].startswith("https://")


def test_queue_lists_cases(aws):
    cid, _ = new_case(aws)
    code, b = call(aws["cw"].handler, cw_event("GET /queue"))
    assert code == 200 and cid in [c["case_id"] for c in b["cases"]]


def test_tampering_with_an_event_breaks_the_chain(aws):
    cid, tok = consented_case(aws)
    aws["store"].table.update_item(Key={"PK": f"CASE#{cid}", "SK": "EVENT#000002"},
                                   UpdateExpression="SET #d.#l = :x",
                                   ExpressionAttributeNames={"#d": "data", "#l": "language"},
                                   ExpressionAttributeValues={":x": "en"})
    assert aws["store"].verify(cid) == {"ok": False, "broken_at": 2, "count": 2}


def test_deleting_an_event_breaks_the_chain(aws):
    cid, tok = consented_case(aws)
    upload(aws, cid, tok, JPEG)
    aws["store"].table.delete_item(Key={"PK": f"CASE#{cid}", "SK": "EVENT#000002"})
    assert aws["store"].verify(cid)["ok"] is False


def test_chain_unit():
    t = "2026-12-18T00:00:00Z"
    e1 = EV.build_event(case_id="c", seq=1, ts=t, actor="a", action="x", data={"n": 1}, prev_hash=EV.GENESIS)
    e2 = EV.build_event(case_id="c", seq=2, ts=t, actor="a", action="y", data={}, prev_hash=e1["hash"])
    assert EV.verify_chain([e2, e1])["ok"]
    assert not EV.verify_chain([e1, {**e2, "prev_hash": EV.GENESIS}])["ok"]


# -- http hygiene ------------------------------------------------------------------------------------

def test_non_json_body_is_400(aws):
    cid, tok = new_case(aws)
    ev = rider_event("POST /r/cases/{id}/consent", cid, tok)
    ev["body"] = "not json"
    assert call(aws["rider"].handler, ev)[0] == 400


def test_oversized_body_is_413(aws):
    cid, tok = new_case(aws)
    ev = rider_event("POST /r/cases/{id}/consent", cid, tok)
    ev["body"] = json.dumps({"x": "a" * 20000})
    assert call(aws["rider"].handler, ev)[0] == 413


def test_unknown_route_404(aws):
    assert call(aws["rider"].handler, {"routeKey": "GET /nope"})[0] == 404


def test_confirm_before_pipeline_pause_is_409(aws):
    cid, tok = new_case(aws)
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, {}))[0] == 409



# -- intake answers ---------------------------------------------------------------------------

ANSWERS = {"work_state": "TG", "platform": "zomato", "action_type": "full_block",
           "earlier_warning_reported": "no", "registration_status": "dont_know"}


def test_answers_stored_as_rider_facts(aws):
    cid, tok = consented_case(aws)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/answers", cid, tok, ANSWERS))
    assert code == 200 and b["answers"] == ANSWERS and b["answers_complete"] is True
    facts = {f["name"]: f for f in aws["store"].items(cid, "FACT#")}
    assert facts["earlier_warning_reported"]["value"] == "no"
    assert facts["platform"]["source"] == "rider_answer"
    assert aws["store"].verify(cid)["ok"]


def test_answers_partial_then_complete(aws):
    cid, tok = consented_case(aws)
    _, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/answers", cid, tok, {"work_state": "TG"}))
    assert b["answers_complete"] is False
    _, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/answers", cid, tok,
                                                  {k: v for k, v in ANSWERS.items() if k != "work_state"}))
    assert b["answers_complete"] is True


@pytest.mark.parametrize("bad", [{"platform": "myspace"}, {"salary": "1"}, {}])
def test_answers_validated(aws, bad):
    cid, tok = consented_case(aws)
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/answers", cid, tok, bad))[0] == 400


def test_answers_need_consent(aws):
    cid, tok = new_case(aws)
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/answers", cid, tok, ANSWERS))[0] == 409
