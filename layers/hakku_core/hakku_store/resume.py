"""Bounded, classified retries for the two Step Functions calls the APIs make.

- start(): StartExecution for "Send to union". Same name + same input is idempotent while the
  run is going; ExecutionAlreadyExists means a run with that name already happened. Either way
  the pipeline has been started.
- resume(): SendTaskSuccess for the two human gates (rider confirms, caseworker approves).
  TaskTimedOut / TaskDoesNotExist / InvalidToken mean the paused run is gone; anything else is
  treated as temporary and retried with exponential backoff. The caller keeps the stored token
  until the run has actually been resumed, so a temporary failure can be retried.

The task token is never logged or returned: outcomes carry only the AWS error code.
"""
from __future__ import annotations

import time

from botocore.exceptions import BotoCoreError, ClientError

GONE = frozenset({"TaskTimedOut", "TaskDoesNotExist", "InvalidToken"})
ATTEMPTS = 3
BASE_DELAY = 0.25  # seconds: 0.25, 0.5 between the 3 attempts

RESUMED, GONE_OUTCOME, PENDING = "resumed", "gone", "pending"
STARTED, START_FAILED = "started", "failed"


def _sleep(seconds: float) -> None:  # patched in tests
    time.sleep(seconds)


def _code(err: Exception) -> str:
    if isinstance(err, ClientError):
        return err.response.get("Error", {}).get("Code", "ClientError")
    return type(err).__name__


def _retry(fn, *, done_codes=frozenset(), stop_codes=frozenset(), attempts=ATTEMPTS):
    """Call fn() up to `attempts` times. Returns (outcome, code): outcome is "ok" (fn succeeded or
    raised a done code), "stop" (a stop code) or "exhausted" (every attempt failed otherwise)."""
    code = None
    for i in range(attempts):
        try:
            fn()
            return "ok", None
        except (ClientError, BotoCoreError) as e:
            code = _code(e)
            if code in done_codes:
                return "ok", code
            if code in stop_codes:
                return "stop", code
        if i < attempts - 1:
            _sleep(BASE_DELAY * (2 ** i))
    return "exhausted", code


def start(sfn, *, state_machine_arn: str, name: str, input_json: str) -> tuple[str, str | None]:
    """("started", None|"ExecutionAlreadyExists") or ("failed", last error code)."""
    outcome, code = _retry(
        lambda: sfn.start_execution(stateMachineArn=state_machine_arn, name=name, input=input_json),
        done_codes=frozenset({"ExecutionAlreadyExists"}),
        stop_codes=frozenset({"StateMachineDoesNotExist", "InvalidArn", "InvalidName", "InvalidExecutionInput",
                              "AccessDeniedException", "ValidationException"}))
    return (STARTED, code) if outcome == "ok" else (START_FAILED, code)


def resume(sfn, *, token: str, output: str) -> tuple[str, str | None]:
    """("resumed", None), ("gone", code) or ("pending", last error code)."""
    outcome, code = _retry(lambda: sfn.send_task_success(taskToken=token, output=output), stop_codes=GONE)
    if outcome == "ok":
        return RESUMED, None
    return (GONE_OUTCOME, code) if outcome == "stop" else (PENDING, code)


def settle(store, sfn, case_id: str, token: str, *, actor: str, output: str) -> tuple[str, str | None]:
    """Resume a human gate whose decision is already recorded, and record what happened.

    resumed -> the stored token is cleared (only if unchanged); gone -> "resume_failed" is recorded
    and the dead token cleared; pending -> "resume_pending" is recorded and the token KEPT, so the
    same request can be sent again to retry."""
    outcome, code = resume(sfn, token=token, output=output)
    if outcome == RESUMED:
        try:
            store.clear_task_token(case_id, token)
        except Exception:  # noqa: BLE001 - a stale token is harmless once the run has moved on
            pass
    elif outcome == GONE_OUTCOME:
        store.record(case_id, actor=actor, action="resume_failed", data={"error": code},
                     set_meta={"taskToken": "", "resumePending": False})
    else:
        store.record(case_id, actor=actor, action="resume_pending", data={"error": code},
                     set_meta={"resumePending": True})
    return outcome, code
