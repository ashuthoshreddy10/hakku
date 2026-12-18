"""Regression tests: starting the pipeline (W2) and resuming the two human gates (W3) survive
temporary Step Functions errors, never start a second run, never lose the task token before the
run is resumed, and never put the token in an event or a response."""
import json
import os

import boto3
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from hakku_store import resume as R
from test_intake import BUCKET, JPEG, aws, call, consented_case, cw_event, rider_event, upload  # noqa: F401
from test_pipeline_flow import APPROVE, confirm_body, cw, review, steps, to_confirmation  # noqa: F401


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(R, "_sleep", slept.append)
    return slept


def err(code, op="SendTaskSuccess"):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, op)


class SeqSfn:
    """Fails with the given errors in order, then succeeds."""

    def __init__(self, *errors):
        self.errors, self.calls, self.starts = list(errors), [], []

    def _next(self):
        if self.errors:
            e = self.errors.pop(0)
            raise e if isinstance(e, Exception) else err(e)

    def send_task_success(self, **kw):
        self.calls.append(kw)
        self._next()

    def start_execution(self, **kw):
        self.starts.append(kw)
        self._next()
        return {"executionArn": "arn:fake"}


# -- the helper ---------------------------------------------------------------------------------

def test_resume_retries_temporary_errors_with_backoff(no_sleep):
    sfn = SeqSfn("ThrottlingException", EndpointConnectionError(endpoint_url="https://states"))
    assert R.resume(sfn, token="T", output="{}") == (R.RESUMED, None)
    assert len(sfn.calls) == 3 and no_sleep == [0.25, 0.5]


@pytest.mark.parametrize("code", sorted(R.GONE))
def test_resume_gives_up_at_once_when_the_run_is_gone(code, no_sleep):
    sfn = SeqSfn(code)
    assert R.resume(sfn, token="T", output="{}") == (R.GONE_OUTCOME, code)
    assert len(sfn.calls) == 1 and no_sleep == []


def test_resume_is_bounded(no_sleep):
    sfn = SeqSfn(*["ServiceUnavailable"] * 10)
    assert R.resume(sfn, token="T", output="{}") == (R.PENDING, "ServiceUnavailable")
    assert len(sfn.calls) == R.ATTEMPTS


def test_start_treats_existing_run_as_started():
    sfn = SeqSfn("ExecutionAlreadyExists")
    assert R.start(sfn, state_machine_arn="a", name="n", input_json="{}") == (R.STARTED, "ExecutionAlreadyExists")


def test_start_does_not_retry_permanent_errors():
    sfn = SeqSfn("AccessDeniedException")
    assert R.start(sfn, state_machine_arn="a", name="n", input_json="{}") == (R.START_FAILED, "AccessDeniedException")
    assert len(sfn.starts) == 1


# -- W2: submit --------------------------------------------------------------------------------

def sealed_case(aws):  # noqa: F811
    cid, tok = consented_case(aws)
    _, key = upload(aws, cid, tok, JPEG)
    aws["seal"].seal(BUCKET, key)
    return cid, tok


def executions(cid):
    sfn = boto3.client("stepfunctions")
    return [e["name"] for e in sfn.list_executions(stateMachineArn=os.environ["STATE_MACHINE_ARN"])["executions"]
            if e["name"].startswith(cid)]


def test_failed_start_returns_case_to_intake_and_can_be_resent(aws, monkeypatch):  # noqa: F811
    cid, tok = sealed_case(aws)
    real_sfn = aws["rider"].sfn()
    failing = SeqSfn(*["ServiceUnavailable"] * 3)
    monkeypatch.setattr(aws["rider"], "sfn", lambda: failing)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))
    assert code == 503 and "Send again" in b["error"]
    meta = aws["store"].meta(cid)
    assert meta["status"] == "intake" and not meta.get("pipelineStartedAt")
    assert meta["pipelineStartError"] == "ServiceUnavailable"
    assert aws["store"].events(cid)[-1]["action"] == "pipeline_start_failed"
    assert executions(cid) == []

    monkeypatch.setattr(aws["rider"], "sfn", lambda: real_sfn)
    code, b = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))
    assert code == 202 and b["status"] == "processing"
    assert executions(cid) == [f"{cid}-1"]
    assert aws["store"].meta(cid)["pipelineStartedAt"]
    assert aws["store"].events(cid)[-1]["action"] == "pipeline_started"
    assert aws["store"].verify(cid)["ok"]
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))[0] == 409


def test_existing_run_counts_as_started(aws, monkeypatch):  # noqa: F811
    cid, tok = sealed_case(aws)
    monkeypatch.setattr(aws["rider"], "sfn", lambda: SeqSfn("ExecutionAlreadyExists"))
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))
    assert code == 202
    ev = aws["store"].events(cid)[-1]
    assert ev["action"] == "pipeline_started" and ev["data"]["already_existed"] is True


def test_interrupted_submit_is_started_by_a_retry(aws):  # noqa: F811
    # The Lambda stopped after marking the case processing but before starting the run.
    cid, tok = sealed_case(aws)
    aws["store"].record(cid, actor="rider", action="submitted", expect_status="intake",
                        set_meta={"status": "processing", "submittedAt": "2026-12-18T00:00:00.000000Z"})
    code, _ = call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))
    assert code == 202 and executions(cid) == [f"{cid}-1"]
    # and a second retry does not start another run
    assert call(aws["rider"].handler, rider_event("POST /r/cases/{id}/submit", cid, tok))[0] == 409
    assert executions(cid) == [f"{cid}-1"]


def test_queue_flags_a_case_stuck_without_a_run(aws):  # noqa: F811
    cid, tok = sealed_case(aws)
    aws["store"].record(cid, actor="rider", action="submitted", expect_status="intake",
                        set_meta={"status": "processing", "submittedAt": "2026-12-18T00:00:00.000000Z"})
    code, b = call(aws["cw"].handler, cw_event("GET /queue"))
    row = next(r for r in b["cases"] if r["case_id"] == cid)
    assert code == 200 and row["escalated"] is True and row["escalation_reason"] == "pipeline_not_started"
    m = aws["store"].meta(cid)
    assert aws["cw"].attention({**m, "submittedAt": "2026-12-18T10:00:00.000000Z"},
                               now="2026-12-18T09:00:00.000000Z") is None


# -- W3: rider confirmation ----------------------------------------------------------------------

def confirm(s, cid, tok, ev):
    return call(s["rider"].handler, rider_event("POST /r/cases/{id}/confirm", cid, tok, confirm_body(ev)))


def test_confirm_keeps_token_when_resume_is_temporarily_impossible(steps, monkeypatch):  # noqa: F811
    cid, tok, ev = to_confirmation(steps)
    failing = SeqSfn(*["ServiceUnavailable"] * 3)
    monkeypatch.setattr(steps["rider"], "sfn", lambda: failing)
    code, b = confirm(steps, cid, tok, ev)
    assert code == 503 and b["saved"] is True and "TOKEN-1" not in json.dumps(b)
    meta = steps["store"].meta(cid)
    assert meta["taskToken"] == "TOKEN-1" and meta["resumePending"] is True and meta["riderConfirmedAt"]
    assert len(failing.calls) == R.ATTEMPTS
    events = steps["store"].events(cid)
    assert [e["action"] for e in events[-2:]] == ["facts_confirmed", "resume_pending"]
    assert "TOKEN-1" not in json.dumps(events, default=str)

    # Pressing Confirm again retries the resume only: facts are not written twice.
    ok = SeqSfn()
    monkeypatch.setattr(steps["rider"], "sfn", lambda: ok)
    code, b = confirm(steps, cid, tok, ev)
    assert code == 200 and b["facts_confirmed"] is True
    assert ok.calls == [{"taskToken": "TOKEN-1", "output": json.dumps({"case_id": cid})}]
    meta = steps["store"].meta(cid)
    assert meta["taskToken"] == "" and "resumePending" not in meta
    assert [e["action"] for e in steps["store"].events(cid)].count("facts_confirmed") == 1
    assert confirm(steps, cid, tok, ev)[0] == 409


def test_confirm_survives_one_temporary_error(steps, monkeypatch):  # noqa: F811
    cid, tok, ev = to_confirmation(steps)
    flaky = SeqSfn("ThrottlingException")
    monkeypatch.setattr(steps["rider"], "sfn", lambda: flaky)
    assert confirm(steps, cid, tok, ev)[0] == 200
    assert len(flaky.calls) == 2 and steps["store"].meta(cid)["taskToken"] == ""


def test_confirm_on_a_dead_run_clears_token_and_says_so(steps, monkeypatch):  # noqa: F811
    cid, tok, ev = to_confirmation(steps)
    monkeypatch.setattr(steps["rider"], "sfn", lambda: SeqSfn("TaskDoesNotExist"))
    code, _ = confirm(steps, cid, tok, ev)
    assert code == 409
    meta = steps["store"].meta(cid)
    assert meta["taskToken"] == "" and meta["resumePending"] is False
    assert steps["store"].events(cid)[-1]["action"] == "resume_failed"
    assert steps["store"].events(cid)[-1]["data"] == {"error": "TaskDoesNotExist"}


def test_token_is_only_cleared_if_unchanged(steps):  # noqa: F811
    cid, *_ = to_confirmation(steps)
    store = steps["store"]
    assert store.clear_task_token(cid, "SOME-OLDER-TOKEN") is False
    assert store.meta(cid)["taskToken"] == "TOKEN-1"  # a newer pause's token survives
    assert store.clear_task_token(cid, "TOKEN-1") is True and store.meta(cid)["taskToken"] == ""


# -- W3: caseworker approval ---------------------------------------------------------------------

def test_approve_keeps_token_when_resume_is_temporarily_impossible(review, monkeypatch):  # noqa: F811
    failing = SeqSfn(*["ServiceUnavailable"] * 3)
    monkeypatch.setattr(review["cw"], "sfn", lambda: failing)
    code, b = cw(review, "POST /cases/{id}/approve", APPROVE)
    assert code == 503 and b["saved"] is True and "TOKEN-2" not in json.dumps(b)
    meta = review["store"].meta(review["cid"])
    assert meta["status"] == "ready_for_filing" and meta["taskToken"] == "TOKEN-2" and meta["resumePending"]
    assert review["sched"].schedules == {}  # the run (still paused) will schedule them once resumed

    code, b = call(review["cw"].handler, cw_event("GET /queue"))
    assert next(r for r in b["cases"] if r["case_id"] == review["cid"])["escalation_reason"] == "resume_pending"

    ok = SeqSfn()
    monkeypatch.setattr(review["cw"], "sfn", lambda: ok)
    code, b = cw(review, "POST /cases/{id}/approve", APPROVE)
    assert code == 200 and b["status"] == "ready_for_filing" and b["warning"] is None
    assert ok.calls[0]["taskToken"] == "TOKEN-2"
    meta = review["store"].meta(review["cid"])
    assert meta["taskToken"] == "" and "resumePending" not in meta
    actions = [e["action"] for e in review["store"].events(review["cid"])]
    assert actions.count("caseworker_approved") == 1
    assert "TOKEN-2" not in json.dumps(review["store"].events(review["cid"]), default=str)
    assert cw(review, "POST /cases/{id}/approve", APPROVE)[0] == 409


def test_approve_on_a_dead_run_schedules_reminders_itself(review, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review["cw"], "sfn", lambda: SeqSfn("TaskTimedOut"))
    code, b = cw(review, "POST /cases/{id}/approve", APPROVE)
    assert code == 200 and b["warning"] is None
    assert any(n.endswith("-demo") for n in review["sched"].schedules)
    actions = [e["action"] for e in review["store"].events(review["cid"])]
    assert actions[-2:] == ["resume_failed", "reminders_scheduled"]
    assert review["store"].meta(review["cid"])["taskToken"] == ""
