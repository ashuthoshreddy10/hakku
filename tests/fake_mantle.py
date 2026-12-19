"""A stand-in for the Bedrock Mantle HTTP endpoint. No network, no AWS account, no cost.

FakeMantle replaces bedrock._transport: it records every signed request (URL, headers, decoded
JSON body, timeouts) and answers with Chat Completions replies, HTTP errors or network errors.
"""
from __future__ import annotations

import json

import bedrock
from botocore.credentials import Credentials


class FakeSession:
    """Temporary credentials, like a Lambda execution role's (with a session token)."""

    def __init__(self, token="FAKE-SESSION-TOKEN"):
        self.creds = Credentials("AKIAFAKEFAKEFAKE", "fake-secret-key-do-not-log", token)

    def get_credentials(self):
        return self.creds


def reply(name: str, args, *, finish="tool_calls", status=200, usage=None, calls=None, raw_args=False) -> bedrock.Response:
    """A Chat Completions reply with one forced function call (or `calls` as given)."""
    if calls is None:
        arguments = args if raw_args else json.dumps(args)
        calls = [{"id": "call_1", "type": "function", "function": {"name": name, "arguments": arguments}}]
    body = {"id": "chatcmpl-1", "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": None, "tool_calls": calls}}],
            "usage": usage or {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}}
    return bedrock.Response(status, {"Content-Type": "application/json"}, json.dumps(body).encode())


def error(status: int, code: str, message: str = "", headers=None) -> bedrock.Response:
    body = json.dumps({"error": {"code": code, "message": message}}).encode()
    return bedrock.Response(status, headers or {"Content-Type": "application/json"}, body)


class FakeMantle:
    """outputs: tool arguments (or Response / Exception objects) returned in order.
    fail_models: models that always answer 429 ThrottlingException.
    per_model: {model: [Response | Exception, ...]} consumed before `outputs`."""

    def __init__(self, outputs=(), fail_models=(), per_model=None):
        self.outputs = list(outputs)
        self.fail_models = set(fail_models)
        self.per_model = {k: list(v) for k, v in (per_model or {}).items()}
        self.calls = []

    def __call__(self, url, headers, body, connect_timeout, read_timeout):
        req = json.loads(body)
        self.calls.append({"url": url, "headers": headers, "body": req, "raw": body,
                           "timeouts": (connect_timeout, read_timeout)})
        model = req["model"]
        if model in self.fail_models:
            return error(429, "ThrottlingException", "Too many requests", {"Retry-After": "0"})
        queue = self.per_model.get(model)
        out = queue.pop(0) if queue else self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        if isinstance(out, bedrock.Response):
            return out
        return reply(req["tool_choice"]["function"]["name"], out)

    @property
    def models(self):
        return [c["body"]["model"] for c in self.calls]
