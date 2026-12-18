"""Bedrock Converse with a forced tool call, retries, and a fallback model."""
from __future__ import annotations

import os
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError

FALLBACK_CODES = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException",
                  "AccessDeniedException", "ResourceNotFoundException", "ModelTimeoutException"}

# Per call: at most 2 attempts of up to 5 s connect + 45 s read. MODEL_BUDGET is that worst case
# (with a margin); a model is only tried when at least this much time is left before the
# caller's deadline, so the Lambda never times out mid-call and the callers' fallbacks
# (manual entry, English packet) always run.
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 45
MAX_ATTEMPTS = 2
MODEL_BUDGET = 100

_client = None


def client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-runtime",
                               config=Config(retries={"max_attempts": MAX_ATTEMPTS, "mode": "adaptive"},
                                             connect_timeout=CONNECT_TIMEOUT, read_timeout=READ_TIMEOUT))
    return _client


class ModelError(Exception):
    pass


def time_left(deadline: float | None) -> float:
    """Seconds until a time.monotonic() deadline; infinite when there is none."""
    return float("inf") if deadline is None else deadline - time.monotonic()


def deadline_from(context, reserve: float = 15) -> float | None:
    """A deadline `reserve` seconds before the Lambda's own timeout (None without a context)."""
    if context is None or not hasattr(context, "get_remaining_time_in_millis"):
        return None
    return time.monotonic() + context.get_remaining_time_in_millis() / 1000 - reserve


def call_tool(*, system: str, content: list, tool: dict, models: list[str], max_tokens: int = 1500,
              deadline: float | None = None) -> dict:
    """Return {"input": tool input dict, "model": model used, "usage": ..., "latency_ms": ...}.

    Tries each model in order; a model is skipped when less than MODEL_BUDGET seconds remain
    before `deadline`. Raises ModelError when no model produced the tool call."""
    name = tool["toolSpec"]["name"]
    last = None
    for model in [m for m in models if m]:
        if time_left(deadline) < MODEL_BUDGET:
            last = ModelError("not enough time left to call the model")
            break
        started = time.monotonic()
        try:
            r = client().converse(
                modelId=model,
                system=[{"text": system}],
                messages=[{"role": "user", "content": content}],
                toolConfig={"tools": [tool], "toolChoice": {"tool": {"name": name}}},
                inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
            )
        except ClientError as e:
            last = e
            if e.response["Error"]["Code"] in FALLBACK_CODES:
                continue
            raise
        except (ReadTimeoutError, ConnectTimeoutError, EndpointConnectionError) as e:
            last = e  # this model is slow or unreachable: try the fallback, if time allows
            continue
        for block in r["output"]["message"]["content"]:
            if "toolUse" in block and block["toolUse"]["name"] == name:
                return {"input": block["toolUse"]["input"], "model": model, "usage": r.get("usage", {}),
                        "latency_ms": int((time.monotonic() - started) * 1000)}
        last = ModelError(f"{model} returned no {name} call")
    raise ModelError(f"all models failed: {last}")


def models(primary_env: str) -> list[str]:
    return [os.environ.get(primary_env, ""), os.environ.get("FALLBACK_MODEL_ID", "")]
