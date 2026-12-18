"""Rider API (no login; capability link). STATUS: scaffold, routes return 501 until built."""
import json

ROUTES = {
    ("GET", "/r/cases/{id}"), ("POST", "/r/cases/{id}/consent"), ("POST", "/r/cases/{id}/evidence"),
    ("POST", "/r/cases/{id}/submit"), ("POST", "/r/cases/{id}/confirm"),
}


def handler(event, _context):
    key = (event.get("requestContext", {}).get("http", {}).get("method"), event.get("routeKey", "").split(" ")[-1])
    code = 501 if key in ROUTES else 404
    return {"statusCode": code, "headers": {"content-type": "application/json"},
            "body": json.dumps({"error": "not implemented yet" if code == 501 else "not found"})}
