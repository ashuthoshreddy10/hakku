"""Caseworker API (Cognito JWT, 'caseworker' group). STATUS: scaffold, routes return 501 until built."""
import json


def _is_caseworker(event) -> bool:
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    groups = claims.get("cognito:groups", "")
    return "caseworker" in (groups if isinstance(groups, list) else str(groups).strip("[]").split())


def handler(event, _context):
    if not _is_caseworker(event):
        return {"statusCode": 403, "body": json.dumps({"error": "caseworker group required"})}
    return {"statusCode": 501, "headers": {"content-type": "application/json"},
            "body": json.dumps({"error": "not implemented yet", "route": event.get("routeKey")})}
