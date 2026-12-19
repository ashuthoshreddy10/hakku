"""Amazon Bedrock Mantle Chat Completions with a forced tool call, bounded retries and an
optional fallback model.

Callers keep the interface they had with Bedrock Converse:
    call_tool(system=..., content=[{"text": ...} | {"image": {"format", "source": {"bytes"}}}],
              tool={"toolSpec": {"name", "description", "inputSchema": {"json": schema}}},
              models=[...], max_tokens=..., deadline=...)
    -> {"input": tool arguments (dict), "model": model used, "usage": {...}, "latency_ms": int}

Requests go to https://bedrock-mantle.<region>.api.aws/v1/chat/completions, signed with SigV4
(service "bedrock-mantle") using the default boto3 credential chain: the Lambda execution role
in AWS, never a stored key. The model is forced to call one named function; its arguments are
parsed as strict JSON and must be an object. Anything else is a ModelError, so no malformed
reply is ever stored as an extraction. Hakku's own validators then check every field.

Nothing logged or raised here contains evidence, prompts, model output or credentials: only the
model id, HTTP status, timings, token counts and a short service error code.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import random
import time
from typing import NamedTuple

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

log = logging.getLogger("hakku.model")
log.setLevel(logging.INFO)

SIGNING_NAME = "bedrock-mantle"
DEFAULT_REGION = "ap-south-1"

# Per attempt: up to 5 s to connect and READ_TIMEOUT to read the reply. A transient failure
# (throttling, 5xx, timeout) is retried once, after a short capped back-off, if time allows.
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 60          # one evidence file (up to PDF_MAX_PAGES page images)
DRAFT_READ_TIMEOUT = 120   # a full packet translation is a long generation
MAX_ATTEMPTS = 2
MAX_BACKOFF = 2.0


def budget(read_timeout: float = READ_TIMEOUT) -> float:
    """Worst-case seconds one model can take: every attempt times out, plus the back-offs."""
    return MAX_ATTEMPTS * (CONNECT_TIMEOUT + read_timeout) + (MAX_ATTEMPTS - 1) * MAX_BACKOFF


# A model is only tried when at least this much time is left before the caller's deadline, so
# the Lambda never times out mid-call and the callers' fallbacks (manual entry, English packet)
# always run.
MODEL_BUDGET = budget()


def _max_request_bytes() -> int:
    try:
        return max(64 * 1024, int(os.environ.get("MODEL_MAX_REQUEST_BYTES") or 8 * 1024 * 1024))
    except ValueError:
        return 8 * 1024 * 1024


TRANSIENT = {408, 429, 500, 502, 503, 504}   # retried, then the next model
NEXT_MODEL = {401, 403, 404}                 # this model is not usable here: try the next one
MIME = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class ModelError(Exception):
    pass


class NetworkError(Exception):
    """Connection failure or timeout talking to the endpoint (no response)."""


class Response(NamedTuple):
    status: int
    headers: dict
    body: bytes


def region() -> str:
    return os.environ.get("MANTLE_REGION") or os.environ.get("AWS_REGION") or DEFAULT_REGION


def endpoint(reg: str | None = None) -> str:
    return f"https://bedrock-mantle.{reg or region()}.api.aws/v1/chat/completions"


# ------------------------------------------------------------------------------- transport

_session = None
_pool = None


def _credentials():
    global _session
    if _session is None:
        _session = boto3.Session(region_name=region())
    creds = _session.get_credentials()
    if creds is None:
        raise ModelError("no AWS credentials are available to sign the model request")
    return creds.get_frozen_credentials()  # refreshes the role's temporary credentials when due


def sign(url: str, body: bytes, reg: str) -> dict:
    """SigV4 headers for one POST. The session token of temporary credentials is included."""
    req = AWSRequest(method="POST", url=url, data=body,
                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    SigV4Auth(_credentials(), SIGNING_NAME, reg).add_auth(req)
    return dict(req.headers.items())


def _urllib3_send(url: str, headers: dict, body: bytes, connect_timeout: float, read_timeout: float) -> Response:
    import urllib3  # a botocore dependency, present in every Lambda Python runtime

    global _pool
    if _pool is None:
        _pool = urllib3.PoolManager(retries=False)
    try:
        r = _pool.request("POST", url, body=body, headers=headers, redirect=False,
                          timeout=urllib3.Timeout(connect=connect_timeout, read=read_timeout))
    except urllib3.exceptions.HTTPError as err:  # timeouts, refused connections, TLS, protocol
        raise NetworkError(type(err).__name__) from None
    return Response(r.status, dict(r.headers), r.data)


# Tests replace this with a fake; it must return a Response or raise NetworkError.
_transport = _urllib3_send
_sleep = time.sleep


# ---------------------------------------------------------------------------- conversions

def _function(tool: dict) -> dict:
    spec = tool["toolSpec"]
    return {"type": "function", "function": {"name": spec["name"], "description": spec.get("description", ""),
                                             "parameters": spec["inputSchema"]["json"]}}


def _parts(content: list) -> list:
    """Converse-style content blocks -> Chat Completions content parts."""
    parts = []
    for block in content:
        if "text" in block:
            parts.append({"type": "text", "text": block["text"]})
        elif "image" in block:
            fmt = block["image"].get("format")
            data = block["image"].get("source", {}).get("bytes")
            if fmt not in MIME or not isinstance(data, (bytes, bytearray)) or not data:
                raise ModelError(f"unsupported image block (format {fmt!r})")
            url = f"data:{MIME[fmt]};base64,{base64.b64encode(data).decode('ascii')}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        elif "document" in block:
            raise ModelError("documents must be rendered to page images before they are sent to the model")
        else:
            raise ModelError("unsupported content block")
    return parts


def _strict_json(text: str):
    def no_constants(name):
        raise ValueError(f"{name} is not valid JSON")
    return json.loads(text, parse_constant=no_constants)


def _tool_input(payload, name: str) -> dict:
    """The forced call's arguments, or ModelError. Never returns anything but a dict."""
    if not isinstance(payload, dict):
        raise ModelError("reply is not a JSON object")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ModelError("reply has no choices")
    choice = choices[0]
    finish = choice.get("finish_reason")
    if finish == "length":
        raise ModelError("reply was cut off at the token limit")
    if finish != "tool_calls":
        raise ModelError(f"reply ended with finish_reason {finish!r}, not a tool call")
    message = choice.get("message")
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    if not isinstance(calls, list) or not calls:
        raise ModelError(f"reply has no {name} call")
    if len(calls) != 1:
        raise ModelError(f"reply has {len(calls)} tool calls; exactly one {name} call is expected")
    call = calls[0]
    fn = call.get("function") if isinstance(call, dict) else None
    if not isinstance(fn, dict) or call.get("type", "function") != "function":
        raise ModelError("reply tool call is not a function call")
    if fn.get("name") != name:
        raise ModelError(f"reply called {str(fn.get('name'))[:64]!r}, not {name}")
    args = fn.get("arguments")
    if isinstance(args, str):
        try:
            args = _strict_json(args)
        except ValueError:
            raise ModelError(f"{name} arguments are not valid JSON") from None
    if not isinstance(args, dict):
        raise ModelError(f"{name} arguments are not a JSON object")
    return args


def _finish(payload) -> str | None:
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return str(choices[0].get("finish_reason"))[:32]
    return None


def _usage(payload) -> dict:
    if not isinstance(payload, dict):
        return {}
    u = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    out = {}
    for src, dst in (("prompt_tokens", "inputTokens"), ("completion_tokens", "outputTokens"),
                     ("total_tokens", "totalTokens")):
        if isinstance(u.get(src), int) and not isinstance(u.get(src), bool):
            out[dst] = u[src]
    return out


def _service_error(r: Response) -> str:
    """A short, safe description of an error reply: status and the service's error code/type.
    For access and rate errors the service message is kept too (it says why, e.g. account
    verification); for other errors it is dropped in case it echoes the request."""
    code, message = "", ""
    try:
        err = json.loads(r.body or b"{}")
        err = err.get("error", err) if isinstance(err, dict) else {}
        if isinstance(err, dict):
            code = str(err.get("code") or err.get("type") or err.get("__type") or "")[:60]
            message = str(err.get("message") or err.get("Message") or "")
    except ValueError:
        pass
    text = f"HTTP {r.status}" + (f" {code}" if code else "")
    if r.status in NEXT_MODEL | {429} and message:
        text += ": " + " ".join(message.split())[:160]
    return text


def _retry_after(r: Response) -> float:
    value = {k.lower(): v for k, v in (r.headers or {}).items()}.get("retry-after")
    try:
        return min(max(float(value), 0.0), MAX_BACKOFF)
    except (TypeError, ValueError):
        return min(0.5 + random.random() * 0.5, MAX_BACKOFF)


def _telemetry(**fields):
    log.info(json.dumps({"event": "model_call", **fields}, default=str))


# ------------------------------------------------------------------------------- the call

def time_left(deadline: float | None) -> float:
    """Seconds until a time.monotonic() deadline; infinite when there is none."""
    return float("inf") if deadline is None else deadline - time.monotonic()


def deadline_from(context, reserve: float = 15) -> float | None:
    """A deadline `reserve` seconds before the Lambda's own timeout (None without a context)."""
    if context is None or not hasattr(context, "get_remaining_time_in_millis"):
        return None
    return time.monotonic() + context.get_remaining_time_in_millis() / 1000 - reserve


def _try_model(model: str, body: bytes, name: str, read_timeout: float, deadline: float | None) -> dict:
    """One model with bounded retries. Returns the result, or raises:
    _Next (try the next model), ModelError (stop: the request itself is wrong)."""
    reg = region()
    url = endpoint(reg)
    last = "no attempt made"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if attempt > 1 and time_left(deadline) < CONNECT_TIMEOUT + read_timeout + MAX_BACKOFF:
            raise _Next(f"{last}; no time left to retry")
        started = time.monotonic()
        try:
            r = _transport(url, sign(url, body, reg), body, CONNECT_TIMEOUT, read_timeout)
        except NetworkError as err:
            last = f"network error ({err})"
            _telemetry(model=model, attempt=attempt, status="network_error", error=str(err),
                       latency_ms=int((time.monotonic() - started) * 1000))
            if attempt < MAX_ATTEMPTS:
                _sleep(min(0.5 + random.random() * 0.5, MAX_BACKOFF))
            continue
        latency = int((time.monotonic() - started) * 1000)
        if 200 <= r.status < 300:
            try:
                payload = _strict_json((r.body or b"").decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                _telemetry(model=model, attempt=attempt, status=r.status, latency_ms=latency, error="bad_json")
                raise _Next("reply body is not valid JSON") from None
            usage = _usage(payload)
            _telemetry(model=model, attempt=attempt, status=r.status, latency_ms=latency, usage=usage,
                       finish_reason=_finish(payload))
            try:
                args = _tool_input(payload, name)
            except ModelError as err:
                raise _Next(str(err)) from None
            return {"input": args, "model": model, "usage": usage, "latency_ms": latency}
        last = _service_error(r)
        _telemetry(model=model, attempt=attempt, status=r.status, latency_ms=latency, error=last)
        if r.status in TRANSIENT or r.status >= 500:
            if attempt < MAX_ATTEMPTS:
                _sleep(_retry_after(r))
            continue
        if r.status in NEXT_MODEL:
            raise _Next(last)
        raise ModelError(f"{model}: request rejected ({last})")  # 400/413/422...: same for any model
    raise _Next(last)


class _Next(Exception):
    pass


def call_tool(*, system: str, content: list, tool: dict, models: list[str], max_tokens: int = 1500,
              deadline: float | None = None, read_timeout: float = READ_TIMEOUT) -> dict:
    """Return {"input": tool input dict, "model": model used, "usage": ..., "latency_ms": ...}.

    Tries each model in order; a model is skipped when less than budget(read_timeout) seconds
    remain before `deadline`. Raises ModelError when no model produced the tool call."""
    name = tool["toolSpec"]["name"]
    parts = _parts(content)
    tools = [_function(tool)]
    last: str | None = None
    for model in [m for m in models if m]:
        if time_left(deadline) < budget(read_timeout):
            raise ModelError("not enough time left to call the model" + (f" (after: {last})" if last else ""))
        body = json.dumps({
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": parts}],
            "tools": tools,
            "tool_choice": {"type": "function", "function": {"name": name}},
            "max_tokens": max_tokens,
            "temperature": 0,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        limit = _max_request_bytes()
        if len(body) > limit:
            raise ModelError(f"request is {len(body) / 1048576:.1f} MB; the limit is {limit / 1048576:.1f} MB")
        try:
            return _try_model(model, body, name, read_timeout, deadline)
        except _Next as err:
            last = f"{model}: {err}"
    raise ModelError(f"all models failed: {last}")


def models(primary_env: str) -> list[str]:
    """The configured primary model, then the optional fallback (only if set and different)."""
    primary = os.environ.get(primary_env, "").strip()
    fallback = os.environ.get("FALLBACK_MODEL_ID", "").strip()
    return [m for m in (primary, fallback if fallback != primary else "") if m]
