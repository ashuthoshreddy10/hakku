"""Pipeline step: run the deterministic rule engine over rider-confirmed facts.

Input {"case_id"}: facts are read from DynamoDB (source of truth); the result is stored as
RULES#latest, and the nearest deadline orders the caseworker queue. No AI here.
Input {"facts": ...} (no case_id) just evaluates, for tests and replays.
"""
from hakku_rules.engine import Engine
from hakku_store import ruling
from hakku_store.store import Store

_ENGINE = Engine()  # rule pack + calendar loaded once per container
_store = None


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


def run(case_id: str) -> dict:
    return ruling.run(store(), _ENGINE, case_id)


def handler(event, _context):
    if event.get("case_id") and "facts" not in event:
        return run(event["case_id"])
    return {"case_id": event.get("case_id"),
            "rules": _ENGINE.evaluate(event.get("facts") or {}, event.get("overrides") or {})}
