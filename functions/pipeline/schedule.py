"""Pipeline step after caseworker approval: create the pre-filing deadline reminders."""
from __future__ import annotations

import boto3

from hakku_store import reminders
from hakku_store.store import Store

_store = None
_scheduler = None


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


def scheduler():
    global _scheduler
    if _scheduler is None:
        _scheduler = boto3.client("scheduler")
    return _scheduler


def handler(event, _context):
    return reminders.schedule_case(store(), scheduler(), event["case_id"], filed=False, actor="system:scheduler")
