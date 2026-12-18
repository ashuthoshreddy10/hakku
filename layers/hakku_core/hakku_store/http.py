"""Small helpers for API Gateway HTTP API (payload v2) Lambda handlers."""
from __future__ import annotations

import base64
import json

from .events import plain

MAX_BODY = 16 * 1024


class HttpError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def respond(status: int, body: dict) -> dict:
    return {"statusCode": status,
            "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(plain(body), ensure_ascii=False)}


def body(event: dict) -> dict:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    if len(raw) > MAX_BODY:
        raise HttpError(413, "request body too large")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HttpError(400, "body must be JSON") from e
    if not isinstance(data, dict):
        raise HttpError(400, "body must be a JSON object")
    return data


def route(event: dict) -> str:
    return event.get("routeKey", "")


def path_id(event: dict) -> str | None:
    return (event.get("pathParameters") or {}).get("id")


def header(event: dict, name: str) -> str | None:
    return {k.lower(): v for k, v in (event.get("headers") or {}).items()}.get(name.lower())


def handle(fn):
    """Turn HttpError into a JSON response; never leak internals on other errors."""
    def wrapper(event, context):
        try:
            return fn(event, context)
        except HttpError as e:
            return respond(e.status, {"error": e.message, **e.extra})
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return respond(500, {"error": "internal error"})
    return wrapper
