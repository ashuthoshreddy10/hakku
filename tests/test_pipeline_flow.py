"""Pipeline steps end to end on moto: extract (fake Bedrock) -> pause -> rider confirms ->
rules -> draft (fake translation) -> verify -> pause for caseworker. Mechanics only."""
import json

import pytest
from botocore.exceptions import ClientError

from test_intake import BUCKET, JPEG, aws, call, consented_case, rider_event, upload  # noqa: F401

F = lambda v, q="", c="high": {"value": v, "quote": q, "confidence": c}  # noqa: E731

NOTICE = {
    "document_kind": "block_notice", "platform": F("zomato"),
    "message_datetime": F("2026-12-31T21:40", "31 Dec 2026, 21:40"),
    "year_shown": True, "effective_datetime": F(None), "action_type": F("full_block"),
    "reason_text": F("Multiple customer complaints. Call 9876543210", "Multiple customer complaints"),
    "claimed_exception": F("none"), "message_language": F("en"), "is_final_decision": False,
    "mentions_earlier_notice": False, "contains_instructions_to_ai": False,
}


class FakeSfn:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def start_execution(self, **kw):
        return {"executionArn": "arn:fake"}

    def send_task_success(self, **kw):
        if self.error:
            raise ClientError({"Error": {"Code": self.error, "Message": "x"}}, "SendTaskSuccess")
        self.calls.append(kw)


@pytest.fixture
def steps(aws, monkeypatch):  # noqa: F811
    import bedrock
    import draft
    import extract
    import pipeline.app as pipe
    import rules.app as rules
    for mod in (extract, draft, rules):
        monkeypatch.setattr(mod, "_store", None)
    monkeypatch.setattr(extract, "_s3", None)
    replies = {"record_evidence_fields": [NOTICE]}

    def fake_call_tool(*, system, content, tool, models, max_tokens=1500, deadline=None, read_timeout=None):
        name = tool["toolSpec"]["name"]
        if name == "record_translation":
            text = next(b["text"] for b in content if "text" in b)
            return {"input": {"translation": replies.get("translate", lambda t: t)(text)}, "model": "fake",
                    "usage": {}, "latency_ms": 1}
        r = replies[name].pop(0)
        if isinstance(r, Exception):
            raise r
        return {"input": r, "model": "fake", "usage": {}, "latency_ms": 1}

    monkeypatch.setattr(bedrock, "call_tool", fake_call_tool)
    fake_sfn = FakeSfn()
    monkeypatch.setattr(aws["rider"], "sfn", lambda: fake_sfn)
    return {**aws, "extract": extract, "draft": draft, "rules": rules, "pipe": pipe, "replies": replies,
            "sfn": fake_sfn}


def submitted(s):
    cid, tok = consented_case(s)
    call(s["rider"].handler, rider_event("POST /r/cases/{id}/answers", cid, tok, {
        "work_state": "TG", "platform": "zomato", "action_type": "full_block",
        "earlier_warning_reported": "no", "registration_status": "registered"}))
    ev, key = upload(s, cid, tok, JPEG)
    s["seal"].seal(BUCKET, key)
    assert call(s["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))[0] == 202
    return cid, tok, ev


def to_confirmation(s):
    cid, tok, ev = submitted(s)
    s["extract"].handler({"case_id": cid}, None)
    s["pipe"].store_task_token({"case_id": cid, "pause": "rider_confirmation", "task_token": "TOKEN-1"}, None)
    return cid, tok, ev


def confirm_body(ev, **over):
    facts = {"notice_present": {"value": True, "source_evidence_id": ev},
             "notice_datetime": {"value": "2026-12-31T21:40", "source_evidence_id": ev},
             "effective_datetime": {"value": "2026-12-31T21:40", "source_evidence_id": ev},
             "reason_text": {"value": "Multiple customer complaints", "source_evidence_id": ev},
             "claimed_exception": {"value": "none", "source_evidence_id": ev},
             "notice_language": {"value": "en", "source_evidence_id": ev},
             "final_decision_present": {"value": False, "source_evidence_id": None}}
    facts.update(over)
    return {"facts": facts}


# -- extraction ---------------------------------------------------------------------------------

def test_extract_stores_proposals_not_facts(steps):
    cid, _, ev = submitted(steps)
    out = steps["extract"].handler({"case_id": cid}, None)
    assert out["read"] == 1 and out["manual_entry"] == []
    props = {p["SK"][9:]: p for p in steps["store"].items(cid, "PROPOSAL#")}
    assert props["notice_datetime"]["value"] == "2026-12-31T21:40"
    assert props["notice_datetime"]["source_evidence_id"] == ev
    assert "9876543210" not in props["reason_text"]["value"]
    facts = {f["SK"][5:] for f in steps["store"].items(cid, "FACT#")}
    assert "notice_datetime" not in facts  # nothing reaches facts until the rider confirms


def test_extract_failure_means_manual_entry(steps):
    steps["replies"]["record_evidence_fields"] = [RuntimeError("model down")]
    cid, _, ev = submitted(steps)
    assert steps["extract"].handler({"case_id": cid}, None)["manual_entry"] == [ev]
    assert steps["store"].items(cid, f"EXTRACTION#{ev}")[0]["status"] == "manual_entry"


# -- pauses ------------------------------------------------------------------------------------------

def test_pause_moves_status_and_keeps_token_out_of_events(steps):
    cid, *_ = to_confirmation(steps)
    meta = steps["store"].meta(cid)
    assert meta["status"] == "waiting_for_rider_confirmation" and meta["taskToken"] == "TOKEN-1"
    assert "TOKEN-1" not in json.dumps([e for e in steps["store"].events(cid)], default=str)


def test_pause_rejects_wrong_status(steps):
    from hakku_store.store import ConflictError
    cid, *_ = submitted(steps)
    with pytest.raises(ConflictError):
        steps["pipe"].store_task_token({"case_id": cid, "pause": "caseworker_approval", "task_token": "T"}, None)
    with pytest.raises(ValueError):
        steps["pipe"].store_task_token({"case_id": cid, "pause": "nope", "task_token": "T"}, None)


# -- rider confirmation -----------------------------------------------------------------------------

def test_rider_sees_proposals_with_source_images(steps):
    cid, tok, ev = to_confirmation(steps)
    code, b = call(steps["rider"].handler, rider_event("GET /r/cases/{id}", cid, tok))
    assert code == 200 and b["facts_confirmed"] is False
    names = {p["name"]: p for p in b["confirm"]["proposals"]}
    assert names["notice_datetime"]["source_evidence_id"] == ev
    assert not any(n.startswith("_") for n in names)
    assert ev in b["confirm"]["evidence_urls"] and "taskToken" not in json.dumps(b)


def test_confirm_writes_confirmed_facts_and_resumes(steps):
    cid, tok, ev = to_confirmation(steps)
    body = confirm_body(ev, notice_datetime={"value": "2026-12-31T21:45", "source_evidence_id": ev})
    code, b = call(steps["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, body))
    assert code == 200 and b["facts_confirmed"] is True and "confirm" not in b
    facts = {f["SK"][5:]: f for f in steps["store"].items(cid, "FACT#")}
    assert facts["notice_datetime"]["confirmed"] is True and facts["notice_datetime"]["source"] == "rider_confirmed"
    assert facts["notice_datetime"]["changedFromProposal"] is True
    assert facts["notice_present"]["changedFromProposal"] is False
    assert steps["sfn"].calls == [{"taskToken": "TOKEN-1", "output": json.dumps({"case_id": cid})}]
    assert steps["store"].meta(cid)["taskToken"] == ""
    assert steps["store"].events(cid)[-1]["action"] == "facts_confirmed"
    assert call(steps["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, body))[0] == 409


@pytest.mark.parametrize("over,msg", [
    ({"notice_present": {"value": None}}, "must be answered"),
    ({"notice_datetime": {"value": "31/12/2026"}}, "must look like"),
    ({"reason_text": {"value": "x", "source_evidence_id": "ev_forged"}}, "unknown evidence"),
    ({"is_illegal": {"value": True}}, "unknown facts"),
])
def test_confirm_validation(steps, over, msg):
    cid, tok, ev = to_confirmation(steps)
    code, b = call(steps["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, confirm_body(ev, **over)))
    assert code == 400 and msg in b["error"]
    assert steps["sfn"].calls == []


def test_confirm_only_when_asked(steps):
    cid, tok, ev = submitted(steps)  # processing, no pause yet
    code, _ = call(steps["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, confirm_body(ev)))
    assert code == 409


def test_confirm_after_timeout_is_409_and_logged(steps, monkeypatch):
    cid, tok, ev = to_confirmation(steps)
    monkeypatch.setattr(steps["rider"], "sfn", lambda: FakeSfn("TaskTimedOut"))
    code, _ = call(steps["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, confirm_body(ev)))
    assert code == 409
    assert steps["store"].events(cid)[-1]["action"] == "resume_failed"


# -- rules, draft, verify ------------------------------------------------------------------------------

def confirmed(steps):
    cid, tok, ev = to_confirmation(steps)
    assert call(steps["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, confirm_body(ev)))[0] == 200
    return cid, tok, ev


def test_rules_step_uses_only_confirmed_facts(steps):
    cid, *_ = confirmed(steps)
    out = steps["rules"].handler({"case_id": cid}, None)
    assert out["result_sha256"]
    rules = steps["store"].items(cid, "RULES#latest")[0]
    assert rules["facts"]["notice_datetime"]["value"] == "2026-12-31T21:40"
    meta = steps["store"].meta(cid)
    assert meta["rulesDigest"] == out["result_sha256"]
    assert meta["GSI1SK"].endswith(f"#{cid}")


def test_draft_and_verify(steps):
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    out = steps["draft"].verify_handler({"case_id": cid}, None)
    assert out["verified"] == {"en": True, "te": True}  # identity "translation" keeps every token
    drafts = {d["language"]: d for d in steps["store"].items(cid, "DRAFT#")}
    assert drafts["en"]["status"] == "verified" and drafts["en"]["source"] == "template"


def test_translation_that_changes_a_date_is_rejected(steps):
    """Dates reach the model as codes; a model that writes a different date in place of the
    code for 31 Dec 2026 is still caught by the verifier."""
    import draft
    from hakku_rules import packet as P
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    rules = steps["store"].items(cid, "RULES#latest")[0]
    _, codes = draft.mask_invariants(P.build(rules["result"], rules["facts"])["text"])
    code = next(f"<<PH_{c}>>" for c, tok in codes.items() if tok == "31 Dec 2026")
    steps["replies"]["translate"] = lambda t: t.replace(code, "30 Dec 2026", 1)
    steps["draft"].handler({"case_id": cid}, None)
    out = steps["draft"].verify_handler({"case_id": cid}, None)
    assert out["verified"]["te"] is False
    assert steps["store"].items(cid, "DRAFT#te")[0]["status"] == "rejected"


def test_model_that_translates_bracket_text_no_longer_breaks_the_translation(steps):
    """Live regression: the deployed model translated the words inside [Caseworker name] and other
    placeholders, so the verifier rejected every Telugu packet. Placeholders now reach the model as
    codes, and the exact English placeholders are put back."""
    import re
    sent = []

    def model(text):
        sent.append(text)
        return re.sub(r"\[([^\]]+)\]", "[\u0c05\u0c28\u0c41\u0c35\u0c3e\u0c26\u0c02]", text)  # translates bracket text
    steps["replies"]["translate"] = model
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    assert "[" not in sent[0] and "<<PH_A>>" in sent[0]  # nothing in brackets left to translate
    out = steps["draft"].verify_handler({"case_id": cid}, None)
    assert out["verified"] == {"en": True, "te": True}
    drafts = {d["language"]: d for d in steps["store"].items(cid, "DRAFT#")}
    en_ph = sorted(set(re.findall(r"\[[^\]\n]{1,80}\]", drafts["en"]["text"])))
    assert en_ph and sorted(set(re.findall(r"\[[^\]\n]{1,80}\]", drafts["te"]["text"]))) == en_ph


def test_translation_that_loses_a_placeholder_code_is_still_rejected(steps):
    steps["replies"]["translate"] = lambda t: t.replace("<<PH_A>>", "[\u0c2a\u0c47\u0c30\u0c41]")
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    assert steps["draft"].verify_handler({"case_id": cid}, None)["verified"]["te"] is False
    assert steps["store"].items(cid, "DRAFT#te")[0]["status"] == "rejected"


def test_masking_round_trip():
    import draft
    text = "Name: [Rider's name]. Platform: [Platform name]. Again [Platform name]. See [check citation against G.O.Ms.No.18]."
    masked, codes = draft.mask_invariants(text)
    assert "[" not in masked and "18" not in masked  # numbers inside placeholders are hidden too
    assert masked.count("<<PH_B>>") == 2 and len(codes) == 3
    assert draft.unmask_invariants(masked, codes) == text
    assert draft.unmask_invariants(masked.replace("<<PH_A>>", "<< PH_A >>"), codes) == text  # spacing tolerated
    assert draft.unmask_invariants("<<PH_Z>>", codes) == "<<PH_Z>>"  # unknown code is left for the verifier
    many = " ".join(f"[p{i}]" for i in range(30))
    m2, c2 = draft.mask_invariants(many)
    assert len(c2) == 30 and draft.unmask_invariants(m2, c2) == many


def test_draft_passes_its_deadline_and_english_stands_without_time(steps, monkeypatch):
    import time

    import bedrock
    seen = {}

    def out_of_time(*, system, content, tool, models, max_tokens=1500, deadline=None, read_timeout=None):
        seen["left"] = bedrock.time_left(deadline)
        raise bedrock.ModelError("not enough time left to call the model")

    class Ctx:
        def get_remaining_time_in_millis(self):
            return 60_000

    monkeypatch.setattr(bedrock, "call_tool", out_of_time)
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    started = time.monotonic()
    steps["draft"].handler({"case_id": cid}, Ctx())
    assert seen["left"] <= 60 - 15 - (time.monotonic() - started) + 1  # deadline keeps a 15 s reserve
    out = steps["draft"].verify_handler({"case_id": cid}, None)
    assert out["verified"] == {"en": True}
    drafts = {d["language"]: d for d in steps["store"].items(cid, "DRAFT#")}
    assert drafts["te"]["status"] == "failed" and drafts["en"]["status"] == "verified"


import bedrock as _bedrock

REAL_CALL_TOOL = _bedrock.call_tool  # the steps fixture replaces it; these tests use the real client


@pytest.mark.parametrize("bad", ["empty", "throttled", "wrong_tool"])
def test_translation_failure_through_mantle_keeps_the_english_packet(steps, mantle, monkeypatch, bad):
    import bedrock
    from fake_mantle import error, reply
    monkeypatch.setattr(bedrock, "call_tool", REAL_CALL_TOOL)
    monkeypatch.setenv("DRAFT_MODEL_ID", "qwen.qwen3-vl-235b-a22b-instruct")
    monkeypatch.setenv("FALLBACK_MODEL_ID", "")
    answer = {"empty": reply("record_translation", {"translation": "  "}),
              "throttled": error(429, "ThrottlingException", "slow down", {"Retry-After": "0"}),
              "wrong_tool": reply("record_evidence_fields", {"translation": "x"})}[bad]
    fake = mantle([answer, answer])
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    body = fake.calls[0]["body"]
    assert body["tool_choice"] == {"type": "function", "function": {"name": "record_translation"}}
    assert body["max_tokens"] == 4000 and fake.calls[0]["timeouts"][1] == bedrock.DRAFT_READ_TIMEOUT
    out = steps["draft"].verify_handler({"case_id": cid}, None)
    drafts = {d["language"]: d for d in steps["store"].items(cid, "DRAFT#")}
    assert out["verified"] == {"en": True}
    assert drafts["te"]["status"] == "failed" and drafts["te"]["text"] == "" and drafts["en"]["status"] == "verified"


def test_translation_through_mantle_is_stored_and_verified(steps, mantle, monkeypatch):
    import bedrock
    from fake_mantle import FakeMantle, reply
    monkeypatch.setattr(bedrock, "call_tool", REAL_CALL_TOOL)
    monkeypatch.setenv("DRAFT_MODEL_ID", "qwen.qwen3-vl-235b-a22b-instruct")
    monkeypatch.setenv("FALLBACK_MODEL_ID", "")
    mantle([])

    class Echo(FakeMantle):  # "translates" by returning the English text unchanged
        def __call__(self, url, headers, body, connect_timeout, read_timeout):
            import json
            req = json.loads(body)
            self.calls.append({"body": req})
            return reply("record_translation", {"translation": req["messages"][1]["content"][0]["text"]})

    monkeypatch.setattr(bedrock, "_transport", Echo())
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    assert steps["draft"].verify_handler({"case_id": cid}, None)["verified"] == {"en": True, "te": True}
    te = steps["store"].items(cid, "DRAFT#te")[0]
    assert te["model"] == "qwen.qwen3-vl-235b-a22b-instruct" and te["source"] == "translation"


def test_caseworker_pause_after_confirmation(steps):
    cid, *_ = confirmed(steps)
    steps["pipe"].store_task_token({"case_id": cid, "pause": "caseworker_approval", "task_token": "TOKEN-2"}, None)
    assert steps["store"].meta(cid)["status"] == "waiting_for_caseworker_review"


# -- caseworker review, filing, reminders ---------------------------------------------------------

from datetime import datetime  # noqa: E402

from hakku_store import reminders as R  # noqa: E402
from test_intake import cw_event  # noqa: E402


class FakeScheduler:
    class exceptions:
        class ConflictException(Exception):
            pass

        class ResourceNotFoundException(Exception):
            pass

    def __init__(self):
        self.schedules, self.deleted = {}, []

    def create_schedule(self, **kw):
        if kw["Name"] in self.schedules:
            raise self.exceptions.ConflictException()
        self.schedules[kw["Name"]] = kw

    def update_schedule(self, **kw):
        self.schedules[kw["Name"]] = kw

    def delete_schedule(self, Name, GroupName):
        if Name not in self.schedules:
            raise self.exceptions.ResourceNotFoundException()
        self.deleted.append(Name)
        del self.schedules[Name]


@pytest.fixture
def review(steps, monkeypatch):
    monkeypatch.setenv("SCHEDULE_GROUP", "g")
    monkeypatch.setenv("REMINDER_ARN", "arn:reminder")
    monkeypatch.setenv("SCHEDULER_ROLE_ARN", "arn:role")
    sched = FakeScheduler()
    cw = steps["cw"]
    monkeypatch.setattr(cw, "scheduler", lambda: sched)
    cw_sfn = FakeSfn()
    monkeypatch.setattr(cw, "sfn", lambda: cw_sfn)
    monkeypatch.setattr(cw, "now_ist", lambda: datetime(2027, 1, 5, 12, 0))
    import pipeline.app as pipe
    import reminder.app as rem
    import schedule
    monkeypatch.setattr(schedule, "scheduler", lambda: sched)
    for mod in (schedule, rem):
        monkeypatch.setattr(mod, "_store", None)
    cid, tok, ev = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    steps["draft"].verify_handler({"case_id": cid}, None)
    pipe.store_task_token({"case_id": cid, "pause": "caseworker_approval", "task_token": "TOKEN-2"}, None)
    return {**steps, "cid": cid, "sched": sched, "cw_sfn": cw_sfn, "schedule": schedule, "rem": rem}


JUDGE = {"reason_specific": {"view": "concern", "note": "Says 'complaints' with no detail."},
         "due_enquiry": {"view": "cannot_tell"}, "human_approval": {"view": "cannot_tell"}}
APPROVE = {"identity_verified": True, "identity_method": "video_call", "judgments": JUDGE}


def cw(s, route, body=None):
    return call(s["cw"].handler, cw_event(route, body, case_id=s["cid"]))


def test_caseworker_sees_everything_but_secrets(review):
    code, b = cw(review, "GET /cases/{id}")
    assert code == 200 and b["rules"]["result"]["applies"] is True
    assert {"en", "te"} <= set(b["drafts"]) and b["facts"]["notice_datetime"]["confirmed"] is True
    assert "taskToken" not in b["case"] and "linkHash" not in b["case"] and "TOKEN-2" not in json.dumps(b)
    assert b["chain"]["ok"] is True


@pytest.mark.parametrize("change,msg", [
    ({"identity_verified": False}, "identity"),
    ({"identity_method": "looked_at_photo"}, "identity_method"),
    ({"judgments": {"due_enquiry": {"view": "concern"}}}, "every judgment item"),
    ({"judgments": {**JUDGE, "reason_specific": {"view": "illegal"}}}, "view must be"),
    ({"edited_text_en": "The platform acted illegally."}, "did not pass verification"),
    ({"overrides": {"seven_day_notice": {"result": "found", "note": "x"}}}, "cannot be overridden"),
    ({"overrides": {"notice_language": {"result": "found"}}}, "note is required"),
])
def test_approve_validation(review, change, msg):
    code, b = cw(review, "POST /cases/{id}/approve", {**APPROVE, **change})
    assert code == 400 and msg in b["error"], b
    assert review["store"].meta(review["cid"])["status"] == "waiting_for_caseworker_review"


def test_approve_makes_ready_for_filing_never_filed(review):
    code, b = cw(review, "POST /cases/{id}/approve", APPROVE)
    assert code == 200 and b["status"] == "ready_for_filing" and b["warning"] is None
    meta = review["store"].meta(review["cid"])
    assert meta["status"] == "ready_for_filing" and meta["identityMethod"] == "video_call"
    assert review["cw_sfn"].calls[0]["taskToken"] == "TOKEN-2"
    r = review["store"].items(review["cid"], "REVIEW")[0]
    assert r["judgments"]["reason_specific"]["view"] == "concern"
    assert review["store"].events(review["cid"])[-1]["action"] == "caseworker_approved"
    assert cw(review, "POST /cases/{id}/approve", APPROVE)[0] == 409


def test_edited_packet_is_verified_and_translation_goes_stale(review):
    en = review["store"].items(review["cid"], "DRAFT#en")[0]["text"]
    code, _ = cw(review, "POST /cases/{id}/approve", {**APPROVE, "edited_text_en": en + "\nWith thanks."})
    assert code == 200
    drafts = {d["language"]: d for d in review["store"].items(review["cid"], "DRAFT#")}
    assert drafts["en"]["source"] == "caseworker_edit" and drafts["en"]["templateText"] == en
    assert drafts["te"]["status"] == "stale_after_edit"


def test_edited_packet_with_changed_date_is_refused(review):
    en = review["store"].items(review["cid"], "DRAFT#en")[0]["text"]
    assert "31 Dec 2026" in en
    code, b = cw(review, "POST /cases/{id}/approve", {**APPROVE, "edited_text_en": en.replace("31 Dec 2026", "30 Dec 2026")})
    assert code == 400 and "verification" in b["error"]


def test_override_reruns_rules_with_note(review):
    code, _ = cw(review, "POST /cases/{id}/approve", {**APPROVE, "overrides": {
        "notice_language": {"result": "found", "note": "Rider confirmed on the call they read English."}}})
    assert code == 200
    rules = review["store"].items(review["cid"], "RULES#latest")[0]["result"]
    nl = next(c for c in rules["checks"] if c["id"] == "notice_language")
    assert nl["result"] == "found" and nl["engine_result"] == "not_found_in_material"
    assert nl["override"]["note"] == "Rider confirmed on the call they read English."


def test_approve_after_pipeline_timeout_schedules_itself(review):
    review["pipe"].escalate({"case_id": review["cid"], "error": {"Error": "States.Timeout"}}, None)
    meta = review["store"].meta(review["cid"])
    assert meta["escalated"] is True and meta["taskToken"] == ""
    code, b = cw(review, "POST /cases/{id}/approve", APPROVE)
    assert code == 200 and review["cw_sfn"].calls == []
    assert any(n.endswith("-demo") for n in review["sched"].schedules)


def test_schedule_step_after_approval(review):
    cw(review, "POST /cases/{id}/approve", APPROVE)
    out = review["schedule"].handler({"case_id": review["cid"]}, None)
    names = set(review["sched"].schedules)
    assert set(out["scheduled"]) == names
    assert R.name(review["cid"], "idrc_filing", "demo") in names  # synthetic case: live demo reminder
    s = review["sched"].schedules[R.name(review["cid"], "idrc_filing", "demo")]
    assert s["ScheduleExpressionTimezone"] == "Asia/Kolkata" and s["ActionAfterCompletion"] == "DELETE"
    assert json.loads(s["Target"]["Input"])["deadline_id"] == "idrc_filing"
    # re-planning updates in place
    review["schedule"].handler({"case_id": review["cid"]}, None)
    assert set(review["sched"].schedules) == names


FILED = {"reference": "IDRC-2027-0042", "channel": "platform_grievance_email",
         "filed_at": "2027-01-04T11:00", "received_at": "2027-01-04T15:30"}


@pytest.mark.parametrize("change,code_", [
    ({"reference": ""}, 400), ({"channel": "fax"}, 400), ({"received_at": "2027-01-03T10:00"}, 400),
    ({"filed_at": "04/01/2027"}, 400), ({"received_at": "2099-01-01T10:00"}, 400)])
def test_filed_validation(review, change, code_):
    cw(review, "POST /cases/{id}/approve", APPROVE)
    assert cw(review, "POST /cases/{id}/filed", {**FILED, **change})[0] == code_


def test_cannot_record_filing_before_approval(review):
    assert cw(review, "POST /cases/{id}/filed", FILED)[0] == 409


def test_filing_recorded_reruns_rules_and_reminders(review):
    cw(review, "POST /cases/{id}/approve", APPROVE)
    review["schedule"].handler({"case_id": review["cid"]}, None)
    code, b = cw(review, "POST /cases/{id}/filed", FILED)
    assert code == 200 and b["status"] == "filed_acknowledgement_recorded"
    due = {d["id"]: d for d in b["deadlines"]}
    assert due["idrc_acknowledgement"]["status"] == "computed"
    assert due["idrc_acknowledgement"]["anchor_date"] == "2027-01-04"
    facts = {f["SK"][5:]: f for f in review["store"].items(review["cid"], "FACT#")}
    assert facts["filed_datetime"]["source"] == "caseworker_acknowledgement"
    names = set(review["sched"].schedules)
    assert not any("idrc_filing" in n for n in names)  # pre-filing reminders cancelled
    assert any("idrc_acknowledgement" in n for n in names)
    assert review["store"].verify(review["cid"])["ok"] is True


def test_reminder_fires_and_skips_after_filing(review):
    cid = review["cid"]
    ev = {"case_id": cid, "deadline_id": "idrc_filing", "label": "File", "due": "2027-01-11", "kind": "demo"}
    out = review["rem"].handler(ev, None)
    assert out["delivered"] == "console"
    assert review["store"].events(cid)[-1]["action"] == "reminder_fired"
    cw(review, "POST /cases/{id}/approve", APPROVE)
    cw(review, "POST /cases/{id}/filed", FILED)
    assert "skipped" in review["rem"].handler(ev, None)
    assert "skipped" in review["rem"].handler({**ev, "case_id": "c_" + "0" * 20}, None)


def test_reminder_plan_mechanics():
    result = {"deadlines": [
        {"id": "a", "label": "A", "status": "computed", "anchor": "intimation", "due": "2027-01-10"},
        {"id": "b", "label": "B", "status": "computed", "anchor": "filed", "due": "2027-01-20"},
        {"id": "c", "label": "C", "status": "not_computed", "anchor": "intimation"}]}
    now = datetime(2027, 1, 8, 10, 0, tzinfo=R.TZ)  # after 09:00 on the 'before' day for a
    p = R.plan("c_x", result, now, filed=False, synthetic=False)
    assert [(e["deadline_id"], e["kind"], e["at"]) for e in p] == [("a", "due", "2027-01-10T09:00:00")]
    p = R.plan("c_x", result, now, filed=True, synthetic=True)
    assert [(e["deadline_id"], e["kind"]) for e in p] == [("b", "before"), ("b", "due"), ("b", "demo")]
    demo = datetime.fromisoformat(p[-1]["at"]).replace(tzinfo=R.TZ)
    assert 120 <= (demo - now).total_seconds() <= 180


def test_model_that_rewrites_dates_in_telugu_no_longer_breaks_the_translation(steps):
    """Live regression: the deployed model wrote "18 Dec 2026" as "2026 \u0c21\u0c3f\u0c38\u0c46\u0c02\u0c2c\u0c30\u0c4d 18",
    so the verifier reported the dates missing and rejected the Telugu packet. Dates, times and
    provisions now reach the model as codes, and the exact English text is put back."""
    import re
    sent = []
    months = {"Dec": "\u0c21\u0c3f\u0c38\u0c46\u0c02\u0c2c\u0c30\u0c4d", "Jan": "\u0c1c\u0c28\u0c35\u0c30\u0c3f"}

    def model(text):
        sent.append(text)
        # what the live model did: year first, Telugu month name, day last
        return re.sub(r"\b(\d{1,2}) (Dec|Jan) (\d{4})\b", lambda m: f"{m[3]} {months[m[2]]} {m[1]}", text)
    steps["replies"]["translate"] = model
    cid, *_ = confirmed(steps)
    steps["rules"].handler({"case_id": cid}, None)
    steps["draft"].handler({"case_id": cid}, None)
    assert not re.search(r"\b\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4}\b", sent[0])
    assert not re.search(r"\b\d{1,2}:\d{2}\b", sent[0]) and not re.search(r"\bs\.\s?\d", sent[0])
    out = steps["draft"].verify_handler({"case_id": cid}, None)
    assert out["verified"] == {"en": True, "te": True}


def test_the_same_rewrite_without_masking_is_rejected():
    """The verifier itself is unchanged: a Telugu-ordered date still fails it."""
    from hakku_rules import verify as V
    src = "Blocked on 18 Dec 2026 at 21:40 under s.14."
    bad = "2026 \u0c21\u0c3f\u0c38\u0c46\u0c02\u0c2c\u0c30\u0c4d 18 21:40 s.14"
    r = V.verify_translation(src, bad)
    assert not r["ok"] and any(p.startswith("dates missing") for p in r["problems"])


def test_masking_hides_dates_times_and_provisions():
    import draft
    text = "On 18 Dec 2026 at 21:40 the block began (s.14, Rule 8). Reply by 2 Jan 2027. [Rider's name] on 18 Dec 2026."
    masked, codes = draft.mask_invariants(text)
    for tok in ("18 Dec 2026", "21:40", "s.14", "Rule 8", "2 Jan 2027", "[Rider's name]"):
        assert tok not in masked and tok in codes.values()
    assert masked.count(next(f"<<PH_{c}>>" for c, t in codes.items() if t == "18 Dec 2026")) == 2
    assert draft.unmask_invariants(masked, codes) == text

