"""Pipeline pause and escalation handlers.

Other steps: seal.py (hash + lock), extract.py, transcribe.py, draft.py (draft + verify),
schedule.py (deadline reminders).
"""
PAUSES = {
    # pause name: (status while paused, status expected before)
    "rider_confirmation": ("waiting_for_rider_confirmation", "processing"),
    "caseworker_approval": ("waiting_for_caseworker_review", "waiting_for_rider_confirmation"),
}


def store_task_token(event, _context):
    """Persist a waitForTaskToken token on the case so the API can resume the run, and move
    the case into the matching waiting status. The token itself never enters the event log."""
    from hakku_store.store import Store, iso, utcnow
    case_id, pause, token = event["case_id"], event["pause"], event["task_token"]
    if pause not in PAUSES:
        raise ValueError(f"unknown pause {pause}")
    status, expected = PAUSES[pause]
    Store().record(case_id, actor="system:pipeline", action=f"paused_for_{pause}", expect_status=expected,
                   set_meta={"status": status, "taskToken": token, "pausedFor": pause, "pausedAt": iso(utcnow())})
    return {"stored": True}


def escalate(event, _context):
    """A pause timed out or a step failed. Record it on the case so it surfaces in the caseworker's
    queue; clear any stale task token. The case status is left as it was: nothing is auto-filed."""
    from hakku_store.store import Store, iso, utcnow
    err = event.get("error") or {}
    data = {"error": str(err.get("Error", "unknown"))[:100], "cause": str(err.get("Cause", ""))[:300]}
    Store().record(event["case_id"], actor="system:pipeline", action="escalated_to_caseworker", data=data,
                   set_meta={"taskToken": "", "resumePending": False, "escalated": True, "escalatedAt": iso(utcnow()),
                             "escalationReason": data["error"]})
    return {"case_id": event["case_id"], "escalated": True}
