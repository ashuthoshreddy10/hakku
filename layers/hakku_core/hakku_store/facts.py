"""Confirmed facts: validation of what the rider confirms, and loading them for the engine."""
from __future__ import annotations

from datetime import datetime

from .extraction import mask

ANSWER_ENUMS = {
    "work_state": ["TG", "other"],
    "platform": ["zomato", "swiggy", "zepto", "blinkit", "uber", "ola", "rapido", "other"],
    "action_type": ["full_block", "temporary_suspension", "fewer_orders", "payouts_held", "not_sure"],
    "earlier_warning_reported": ["yes", "no", "not_sure"],
    "registration_status": ["registered", "not_registered", "dont_know"],
}
SPECS = {
    "notice_present": ("bool", None),
    "notice_datetime": ("datetime", None),
    "effective_datetime": ("datetime", None),
    "reason_text": ("text", None),
    "reasons_datetime": ("datetime", None),
    "claimed_exception": ("enum", ["none", "fraud", "threat", "other"]),
    "notice_language": ("enum", ["te", "hi", "en", "ur", "other"]),
    "earlier_notice_datetime": ("datetime", None),
    "final_decision_present": ("bool", None),
    **{k: ("enum", v) for k, v in ANSWER_ENUMS.items()},
}
REQUIRED = ("notice_present", "claimed_exception", "final_decision_present")


class FactError(ValueError):
    pass


def clean_value(name: str, value):
    kind, allowed = SPECS[name]
    if value is None:
        if kind in ("bool", "enum") and name in REQUIRED:
            raise FactError(f"{name} must be answered")
        return None
    if kind == "bool":
        if not isinstance(value, bool):
            raise FactError(f"{name} must be true or false")
        return value
    if kind == "enum":
        if value not in allowed:
            raise FactError(f"{name}: choose one of {allowed}")
        return value
    if kind == "text":
        if not isinstance(value, str):
            raise FactError(f"{name} must be text")
        value = value.strip()[:500]
        return mask(value) or None
    if not isinstance(value, str):
        raise FactError(f"{name} must be a date")
    v = value.strip()
    try:
        dt = datetime.fromisoformat(v)
    except ValueError as e:
        raise FactError(f"{name} must look like 2026-12-31T21:40 or 2026-12-31") from e
    if dt.tzinfo is not None or not 2024 <= dt.year <= 2028:
        raise FactError(f"{name}: give a local Indian date between 2024 and 2028")
    return dt.strftime("%Y-%m-%dT%H:%M") if "T" in v else dt.strftime("%Y-%m-%d")


def clean(body: dict, evidence_ids: set[str]) -> dict:
    """{name: {"value", "source_evidence_id"}} -> cleaned {name: (value, source)}. Raises FactError."""
    if not isinstance(body, dict) or not body:
        raise FactError("facts must be an object")
    unknown = set(body) - set(SPECS)
    if unknown:
        raise FactError(f"unknown facts: {sorted(unknown)}")
    missing = [r for r in REQUIRED if r not in body]
    if missing:
        raise FactError(f"please answer: {missing}")
    out = {}
    for name, item in body.items():
        if not isinstance(item, dict) or "value" not in item:
            raise FactError(f"{name}: give a value (null if not known)")
        src = item.get("source_evidence_id")
        if src is not None and src not in evidence_ids:
            raise FactError(f"{name}: unknown evidence {src}")
        out[name] = (clean_value(name, item["value"]), src)
    return out


def for_engine(items: list[dict]) -> tuple[dict, dict]:
    """From a case's items, return (meta, facts) in the engine's input shape. Only confirmed facts."""
    meta = next(i for i in items if i["SK"] == "META")
    facts = {i["name"]: {"value": i.get("value"), "confirmed": i.get("confirmed") is True,
                         "source_evidence_id": i.get("sourceEvidenceId")}
             for i in items if i["SK"].startswith("FACT#")}
    if meta.get("riderLanguages"):
        facts["rider_languages"] = {"value": meta["riderLanguages"], "confirmed": True,
                                    "source_evidence_id": "consent"}
    return meta, facts
