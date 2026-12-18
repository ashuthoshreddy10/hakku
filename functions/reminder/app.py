"""EventBridge Scheduler target: deadline reminder. STATUS: scaffold (logs only)."""
import json


def handler(event, _context):
    print(json.dumps({"reminder": event}))
    return {"ok": True}
