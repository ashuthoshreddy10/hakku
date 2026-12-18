"""EventBridge Scheduler target: a deadline reminder fires.

Records the reminder on the case (so it shows in the caseworker console and the event chain)
and, if REMINDER_EMAIL and SES_FROM are set, e-mails the caseworker. The e-mail carries the
case id, label and deadline only: no rider details, no evidence.
"""
from __future__ import annotations

import os

import boto3

from hakku_store.reminders import PRE_FILING
from hakku_store.store import Store

DONE = {"filed_acknowledgement_recorded", "closed"}
_store = None


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


def handler(event, _context):
    case_id = event["case_id"]
    meta = store().meta(case_id)
    if not meta:
        return {"skipped": "case no longer exists"}
    status = meta["status"]
    if status == "closed" or (event["deadline_id"] in PRE_FILING and status in DONE):
        return {"skipped": f"case is {status}"}
    data = {k: event.get(k) for k in ("deadline_id", "label", "due", "kind")}
    sent = None
    to, frm = os.environ.get("REMINDER_EMAIL"), os.environ.get("SES_FROM")
    if to and frm:
        subject = f"Hakku reminder: {event['label']} due {event['due']}"
        text = (f"Case {case_id} ({meta.get('label') or 'no label'})\n"
                f"{event['label']}: due {event['due']} ({'demo reminder' if event['kind'] == 'demo' else event['kind']}).\n"
                f"Status: {status}. Open the caseworker console for details.\n"
                + ("SYNTHETIC CASE: dramatised.\n" if meta.get("synthetic") else ""))
        try:
            boto3.client("ses").send_email(Source=frm, Destination={"ToAddresses": [to]},
                                           Message={"Subject": {"Data": subject}, "Body": {"Text": {"Data": text}}})
            sent = "email"
        except Exception as e:  # noqa: BLE001 - the recorded reminder stands even if e-mail fails
            data["email_error"] = type(e).__name__
    data["delivered"] = sent or "console"
    store().record(case_id, actor="system:reminder", action="reminder_fired", data=data,
                   set_meta={"lastReminderAt": event["due"], "lastReminderDeadline": event["deadline_id"]})
    return {"case_id": case_id, **data}
