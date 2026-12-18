"""Step Functions task: run the deterministic rule engine over rider-confirmed facts.

Input:  {"case_id": "...", "facts": {...}, "overrides": {...}}
Output: engine result (gates, checks, judgment items, deadlines). No AI here.
"""
from hakku_rules.engine import Engine

_ENGINE = Engine()  # rule pack + calendar loaded once per container


def handler(event, _context):
    result = _ENGINE.evaluate(event.get("facts") or {}, event.get("overrides") or {})
    return {"case_id": event.get("case_id"), "rules": result}
