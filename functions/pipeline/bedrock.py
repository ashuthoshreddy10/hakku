"""Bedrock Converse with a forced tool call, retries, and a fallback model."""
from __future__ import annotations

import os
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

FALLBACK_CODES = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException",
                  "AccessDeniedException", "ResourceNotFoundException", "ModelTimeoutException"}

_client = None


def client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-runtime",
                               config=Config(retries={"max_attempts": 4, "mode": "adaptive"}, read_timeout=90))
    return _client


class ModelError(Exception):
    pass


def call_tool(*, system: str, content: list, tool: dict, models: list[str], max_tokens: int = 1500) -> dict:
    """Return {"input": tool input dict, "model": model used, "usage": ..., "latency_ms": ...}."""
    name = tool["toolSpec"]["name"]
    last = None
    for model in [m for m in models if m]:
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
        for block in r["output"]["message"]["content"]:
            if "toolUse" in block and block["toolUse"]["name"] == name:
                return {"input": block["toolUse"]["input"], "model": model, "usage": r.get("usage", {}),
                        "latency_ms": int((time.monotonic() - started) * 1000)}
        last = ModelError(f"{model} returned no {name} call")
    raise ModelError(f"all models failed: {last}")


def models(primary_env: str) -> list[str]:
    return [os.environ.get(primary_env, ""), os.environ.get("FALLBACK_MODEL_ID", "")]
