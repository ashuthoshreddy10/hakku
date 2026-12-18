"""Deadline reminders as one-time EventBridge Scheduler schedules.

Each computed deadline gets a reminder at 09:00 IST two days before it and on the day itself,
unless that time has passed. Synthetic (demo) cases also get one reminder two minutes ahead so
the flow can be shown live. Schedule names are deterministic, so re-planning updates in place
and filing can cancel the pre-filing reminders without listing anything.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Kolkata")
REMIND_AT = time(9, 0)
DAYS_BEFORE = 2
DEMO_DELAY = timedelta(minutes=2)
KINDS = ("before", "due", "demo")
PRE_FILING = ("idrc_filing", "immediate_dispute_window")


def name(case_id: str, deadline_id: str, kind: str) -> str:
    return f"hk-{case_id}-{deadline_id}-{kind}"


def _at(dt: datetime) -> str:
    return dt.astimezone(TZ).replace(tzinfo=None, second=0, microsecond=0).isoformat()


def plan(case_id: str, result: dict, now: datetime, *, filed: bool, synthetic: bool) -> list[dict]:
    deadlines = [d for d in result.get("deadlines", []) if d.get("status") == "computed"
                 and (d["anchor"] == "filed") == filed]
    out = []
    for d in sorted(deadlines, key=lambda x: x["due"]):
        due = date.fromisoformat(d["due"])
        base = {"case_id": case_id, "deadline_id": d["id"], "label": d["label"], "due": d["due"]}
        for kind, day in (("before", due - timedelta(days=DAYS_BEFORE)), ("due", due)):
            at = datetime.combine(day, REMIND_AT, TZ)
            if at > now:
                out.append({**base, "kind": kind, "name": name(case_id, d["id"], kind), "at": _at(at)})
    if synthetic and deadlines:
        d = min(deadlines, key=lambda x: x["due"])
        at = (now + DEMO_DELAY).replace(second=0, microsecond=0) + timedelta(minutes=1)
        out.append({"case_id": case_id, "deadline_id": d["id"], "label": d["label"], "due": d["due"],
                    "kind": "demo", "name": name(case_id, d["id"], "demo"), "at": _at(at)})
    return out


def apply(client, entries: list[dict], *, group: str, target_arn: str, role_arn: str) -> list[str]:
    done = []
    for e in entries:
        params = dict(
            Name=e["name"], GroupName=group,
            ScheduleExpression=f"at({e['at']})", ScheduleExpressionTimezone="Asia/Kolkata",
            FlexibleTimeWindow={"Mode": "OFF"}, ActionAfterCompletion="DELETE",
            Target={"Arn": target_arn, "RoleArn": role_arn,
                    "Input": json.dumps({k: e[k] for k in ("case_id", "deadline_id", "label", "due", "kind")}),
                    "RetryPolicy": {"MaximumRetryAttempts": 3, "MaximumEventAgeInSeconds": 3600}},
        )
        try:
            client.create_schedule(**params)
        except client.exceptions.ConflictException:
            client.update_schedule(**params)
        done.append(e["name"])
    return done


def cancel(client, case_id: str, deadline_ids, *, group: str) -> list[str]:
    gone = []
    for d in deadline_ids:
        for kind in KINDS:
            try:
                client.delete_schedule(Name=name(case_id, d, kind), GroupName=group)
                gone.append(name(case_id, d, kind))
            except client.exceptions.ResourceNotFoundException:
                pass
    return gone


def schedule_case(store, client, case_id: str, *, filed: bool, actor: str, now: datetime | None = None) -> dict:
    """Plan and create reminders for a stored case; cancel pre-filing ones once filed."""
    import os
    group, target, role = (os.environ[k] for k in ("SCHEDULE_GROUP", "REMINDER_ARN", "SCHEDULER_ROLE_ARN"))
    now = now or datetime.now(TZ)
    meta = store.meta(case_id)
    rules = store.items(case_id, "RULES#latest")[0]
    entries = plan(case_id, rules["result"], now, filed=filed, synthetic=bool(meta.get("synthetic")))
    cancelled = cancel(client, case_id, PRE_FILING, group=group) if filed else []
    names = apply(client, entries, group=group, target_arn=target, role_arn=role)
    store.record(case_id, actor=actor, action="reminders_scheduled",
                 data={"scheduled": [{"deadline_id": e["deadline_id"], "kind": e["kind"], "at": e["at"]}
                                     for e in entries], "cancelled": cancelled})
    return {"case_id": case_id, "scheduled": names, "cancelled": cancelled}
