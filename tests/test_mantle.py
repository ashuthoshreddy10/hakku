"""The Bedrock Mantle Chat Completions client (functions/pipeline/bedrock.py), against a fake
endpoint: request shape, SigV4 signing, forced tool selection, strict reply checks, retries,
fallback, deadlines and request-size limits. No network, no AWS account, no inference cost."""
import base64
import json
import time

import bedrock
import pytest
from fake_mantle import error, reply
from hakku_store import extraction as X

NAME = "record_evidence_fields"
ARGS = {"document_kind": "block_notice", "platform": {"value": "swiggy", "quote": "Swiggy", "confidence": "high"}}


def call(**kw):
    args = {"system": "sys", "content": [{"text": "hello"}], "tool": X.TOOL, "models": ["primary", "fallback"]}
    args.update(kw)
    return bedrock.call_tool(**args)


# -- 1, 3, 4: a successful forced tool call --------------------------------------------------------

def test_successful_reply_returns_the_tool_arguments_and_usage(mantle):
    fake = mantle([ARGS])
    r = call(max_tokens=1500)
    assert r["input"] == ARGS and r["model"] == "primary" and isinstance(r["latency_ms"], int)
    assert r["usage"] == {"inputTokens": 1000, "outputTokens": 100, "totalTokens": 1100}
    body = fake.calls[0]["body"]
    assert body["model"] == "primary" and body["max_tokens"] == 1500 and body["temperature"] == 0
    assert body["messages"] == [{"role": "system", "content": "sys"},
                                {"role": "user", "content": [{"type": "text", "text": "hello"}]}]


def test_tool_schema_is_converted_and_the_named_tool_is_forced(mantle):
    fake = mantle([ARGS])
    call()
    body = fake.calls[0]["body"]
    spec = X.TOOL["toolSpec"]
    assert body["tools"] == [{"type": "function", "function": {
        "name": NAME, "description": spec["description"], "parameters": spec["inputSchema"]["json"]}}]
    assert body["tool_choice"] == {"type": "function", "function": {"name": NAME}}


def test_endpoint_is_the_in_region_mantle_chat_completions_url(mantle, monkeypatch):
    fake = mantle([ARGS, ARGS])
    call()
    assert fake.calls[0]["url"] == "https://bedrock-mantle.ap-south-1.api.aws/v1/chat/completions"
    monkeypatch.setenv("MANTLE_REGION", "ap-southeast-2")
    call()
    assert fake.calls[1]["url"] == "https://bedrock-mantle.ap-southeast-2.api.aws/v1/chat/completions"


# -- 2: SigV4 signing --------------------------------------------------------------------------------

def test_requests_are_sigv4_signed_for_bedrock_mantle_with_the_session_token(mantle):
    fake = mantle([ARGS])
    call()
    h = {k.lower(): v for k, v in fake.calls[0]["headers"].items()}
    auth = h["authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIAFAKEFAKEFAKE/")
    assert "/ap-south-1/bedrock-mantle/aws4_request" in auth
    assert "SignedHeaders=" in auth and "Signature=" in auth
    assert h["x-amz-security-token"] == "FAKE-SESSION-TOKEN"  # role credentials are temporary
    assert "x-amz-date" in h and h["content-type"] == "application/json"
    assert "fake-secret-key-do-not-log" not in json.dumps(fake.calls[0]["headers"])


def test_default_credentials_come_from_the_standard_chain_not_a_named_profile(monkeypatch):
    seen = {}

    class Session:
        def __init__(self, **kw):
            seen.update(kw)

        def get_credentials(self):
            return None

    monkeypatch.setattr(bedrock, "_session", None)
    monkeypatch.setattr(bedrock.boto3, "Session", Session)
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    with pytest.raises(bedrock.ModelError, match="no AWS credentials"):
        bedrock.sign(bedrock.endpoint(), b"{}", "ap-south-1")
    assert seen == {"region_name": "ap-south-1"}  # no profile_name: Lambda uses its execution role
    import inspect
    assert "profile_name" not in inspect.getsource(bedrock)


# -- 5, 6, 7: strict reply validation ----------------------------------------------------------------

@pytest.mark.parametrize("bad, why", [
    (reply("delete_everything", ARGS), "called 'delete_everything'"),
    (reply(NAME, "{not json", raw_args=True), "not valid JSON"),
    (reply(NAME, '["a list"]', raw_args=True), "not a JSON object"),
    (reply(NAME, '{"x": NaN}', raw_args=True), "not valid JSON"),
    (reply(NAME, ARGS, calls=[]), "no record_evidence_fields call"),
    (reply(NAME, ARGS, calls=[{"type": "function", "function": {"name": NAME, "arguments": "{}"}}] * 2),
     "exactly one"),
    (reply(NAME, ARGS, finish="stop"), "finish_reason 'stop'"),
    (reply(NAME, ARGS, finish="length"), "cut off"),
    (bedrock.Response(200, {}, b'{"choices": []}'), "no choices"),
    (bedrock.Response(200, {}, b"<html>oops</html>"), "not valid JSON"),
])
def test_malformed_replies_are_never_accepted(mantle, bad, why):
    fake = mantle(per_model={"primary": [bad]})
    with pytest.raises(bedrock.ModelError, match=why):
        call(models=["primary"])
    assert len(fake.calls) == 1  # a bad reply is not retried on the same model


def test_a_malformed_reply_moves_on_to_the_fallback_model(mantle):
    fake = mantle([ARGS], per_model={"primary": [reply("other_tool", ARGS)]})
    assert call()["model"] == "fallback" and fake.models == ["primary", "fallback"]


# -- 8, 9, 10: HTTP and network errors -----------------------------------------------------------------

@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_transient_errors_are_retried_once_then_succeed(mantle, status):
    fake = mantle([ARGS], per_model={"primary": [error(status, "ServiceUnavailable", headers={"Retry-After": "0"})]})
    assert call()["model"] == "primary" and fake.models == ["primary", "primary"]


def test_retry_waits_a_bounded_time(mantle, monkeypatch):
    waits = []
    monkeypatch.setattr(bedrock, "_sleep", waits.append)
    mantle([ARGS], per_model={"primary": [error(429, "ThrottlingException", headers={"Retry-After": "30"})]})
    call()
    assert waits == [bedrock.MAX_BACKOFF]  # a long Retry-After is capped


def test_persistent_throttling_falls_back_after_bounded_attempts(mantle):
    fake = mantle([ARGS], fail_models={"primary"})
    r = call()
    assert r["model"] == "fallback" and fake.models == ["primary"] * bedrock.MAX_ATTEMPTS + ["fallback"]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_access_errors_are_not_retried_but_the_fallback_is_tried(mantle, status):
    msg = "Your account is not authorized to invoke this API operation."
    fake = mantle([ARGS], per_model={"primary": [error(status, "AccessDeniedException", msg)]})
    assert call()["model"] == "fallback" and fake.models == ["primary", "fallback"]


def test_access_error_message_is_reported_when_no_model_works(mantle):
    msg = "Your account is currently being verified."
    mantle(per_model={"primary": [error(403, "AccessDeniedException", msg)]})
    with pytest.raises(bedrock.ModelError, match="HTTP 403 AccessDeniedException: Your account is currently"):
        call(models=["primary"])


@pytest.mark.parametrize("status", [400, 413, 422])
def test_invalid_requests_stop_without_retry_or_fallback(mantle, status):
    echoed = "bad image data: data:image/png;base64,SECRETEVIDENCE"
    fake = mantle(per_model={"primary": [error(status, "ValidationException", echoed)]})
    with pytest.raises(bedrock.ModelError, match=f"HTTP {status} ValidationException") as e:
        call()
    assert fake.models == ["primary"]  # the same request would fail on any model
    assert "SECRETEVIDENCE" not in str(e.value)  # a validation message may echo the request: dropped


def test_network_timeouts_are_retried_then_fall_back(mantle):
    t = bedrock.NetworkError("ReadTimeoutError")
    fake = mantle([ARGS], per_model={"primary": [t, t]})
    assert call()["model"] == "fallback" and fake.models == ["primary", "primary", "fallback"]


def test_network_error_on_every_model_is_a_model_error(mantle):
    t = bedrock.NetworkError("NewConnectionError")
    mantle(per_model={"primary": [t, t], "fallback": [t, t]})
    with pytest.raises(bedrock.ModelError, match="network error"):
        call()


def test_timeouts_are_passed_to_the_transport(mantle):
    fake = mantle([ARGS, ARGS])
    call()
    call(read_timeout=bedrock.DRAFT_READ_TIMEOUT)
    assert fake.calls[0]["timeouts"] == (bedrock.CONNECT_TIMEOUT, bedrock.READ_TIMEOUT)
    assert fake.calls[1]["timeouts"] == (bedrock.CONNECT_TIMEOUT, bedrock.DRAFT_READ_TIMEOUT)


def test_real_transport_turns_urllib3_failures_into_network_errors(monkeypatch):
    import urllib3

    class Pool:
        def request(self, *a, **kw):
            assert kw["redirect"] is False and kw["timeout"].connect_timeout == 5
            raise urllib3.exceptions.ReadTimeoutError(None, "/", "read timed out")

    monkeypatch.setattr(bedrock, "_pool", Pool())
    with pytest.raises(bedrock.NetworkError, match="ReadTimeoutError"):
        bedrock._urllib3_send("https://bedrock-mantle.ap-south-1.api.aws/v1/chat/completions", {}, b"{}", 5, 60)


# -- 11, 12: deadlines and fallback configuration ---------------------------------------------------------

def test_no_call_starts_without_a_full_model_budget(mantle):
    fake = mantle([ARGS])
    with pytest.raises(bedrock.ModelError, match="not enough time"):
        call(deadline=time.monotonic() + bedrock.MODEL_BUDGET - 1)
    assert fake.calls == []


def test_draft_budget_uses_its_longer_read_timeout(mantle):
    fake = mantle([ARGS])
    with pytest.raises(bedrock.ModelError, match="not enough time"):
        call(read_timeout=bedrock.DRAFT_READ_TIMEOUT, deadline=time.monotonic() + bedrock.MODEL_BUDGET + 5)
    assert fake.calls == []


def test_retry_is_skipped_when_the_deadline_is_too_close(mantle, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(bedrock.time, "monotonic", lambda: clock[0])

    def slow_then_fail(*a):
        clock[0] += 70  # the first attempt used most of the remaining time
        raise bedrock.NetworkError("ReadTimeoutError")

    monkeypatch.setattr(bedrock, "_transport", slow_then_fail)
    with pytest.raises(bedrock.ModelError, match="no time left to retry"):
        call(models=["primary"], deadline=1000.0 + bedrock.MODEL_BUDGET + 1)


def test_models_uses_the_optional_fallback_only_when_set(monkeypatch):
    monkeypatch.setenv("EXTRACT_MODEL_ID", "qwen.qwen3-vl-235b-a22b-instruct")
    monkeypatch.setenv("FALLBACK_MODEL_ID", "")
    assert bedrock.models("EXTRACT_MODEL_ID") == ["qwen.qwen3-vl-235b-a22b-instruct"]
    monkeypatch.setenv("FALLBACK_MODEL_ID", "qwen.qwen3-vl-235b-a22b-instruct")
    assert bedrock.models("EXTRACT_MODEL_ID") == ["qwen.qwen3-vl-235b-a22b-instruct"]  # not twice
    monkeypatch.setenv("FALLBACK_MODEL_ID", "other.model")
    assert bedrock.models("EXTRACT_MODEL_ID") == ["qwen.qwen3-vl-235b-a22b-instruct", "other.model"]


def test_no_configured_model_is_a_model_error(mantle):
    mantle([])
    with pytest.raises(bedrock.ModelError, match="all models failed"):
        call(models=["", ""])


# -- content conversion and request size --------------------------------------------------------------------

@pytest.mark.parametrize("fmt, mime", [("jpeg", "image/jpeg"), ("png", "image/png"), ("webp", "image/webp")])
def test_image_blocks_become_data_urls_with_the_right_mime_type(mantle, fmt, mime):
    fake = mantle([ARGS])
    data = b"\x01\x02image-bytes"
    call(content=[{"image": {"format": fmt, "source": {"bytes": data}}}, {"text": "hint"}])
    part, hint = fake.calls[0]["body"]["messages"][1]["content"]
    assert part["type"] == "image_url"
    prefix = f"data:{mime};base64,"
    assert part["image_url"]["url"].startswith(prefix)
    assert base64.b64decode(part["image_url"]["url"][len(prefix):]) == data
    assert hint == {"type": "text", "text": "hint"}


@pytest.mark.parametrize("block", [
    {"document": {"format": "pdf", "name": "evidence", "source": {"bytes": b"%PDF-1.7"}}},
    {"image": {"format": "gif", "source": {"bytes": b"GIF89a"}}},
    {"image": {"format": "png", "source": {"bytes": b""}}},
    {"video": {}},
])
def test_unsupported_blocks_are_refused_before_any_call(mantle, block):
    fake = mantle([ARGS])
    with pytest.raises(bedrock.ModelError):
        call(content=[block])
    assert fake.calls == []


def test_request_size_limit_is_enforced_before_sending(mantle, monkeypatch):
    fake = mantle([ARGS])
    monkeypatch.setenv("MODEL_MAX_REQUEST_BYTES", str(100 * 1024))
    big = {"image": {"format": "png", "source": {"bytes": b"\x00" * (90 * 1024)}}}  # 120 KB as base64
    with pytest.raises(bedrock.ModelError, match="the limit is"):
        call(content=[big])
    assert fake.calls == []
    monkeypatch.setenv("MODEL_MAX_REQUEST_BYTES", str(8 * 1024 * 1024))
    call(content=[big])
    assert len(fake.calls) == 1


def test_telemetry_has_no_prompt_evidence_or_credentials(mantle, caplog):
    import logging
    mantle([ARGS])
    with caplog.at_level(logging.INFO, logger="hakku.model"):
        call(system="SYSTEM-PROMPT", content=[{"text": "WORKER-EVIDENCE"},
                                              {"image": {"format": "png", "source": {"bytes": b"PIXELS"}}}])
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert '"model": "primary"' in logged and '"status": 200' in logged and "inputTokens" in logged
    for secret in ("SYSTEM-PROMPT", "WORKER-EVIDENCE", base64.b64encode(b"PIXELS").decode(), "swiggy",
                   "fake-secret-key", "FAKE-SESSION-TOKEN", "Signature="):
        assert secret not in logged
