import json

import pytest

from council.connectors.gemini import GeminiConnector
from council.types import ConnectorError, Message


def sse(*items):
    return "".join(f"data: {json.dumps(i)}\r\n\r\n" for i in items).encode()


def text(value):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": value}]}}]}


async def collect(stream):
    return [item async for item in stream]


async def test_streams_and_counts_thinking(server):
    server.response = (200, "text/event-stream", sse(
        text("Hello "),
        text("there") | {"usageMetadata": {
            "promptTokenCount": 5, "candidatesTokenCount": 2, "thoughtsTokenCount": 30}},
    ))
    out = await collect(GeminiConnector("k", base_url=server.url).stream([Message("user", "hi")], "gemini-4-hydrogen", "brief"))
    assert out[:2] == ["Hello ", "there"]
    assert (out[-1].text, out[-1].input_tokens, out[-1].output_tokens) == ("Hello there", 5, 32)
    path, body = server.requests[0]
    assert "gemini-4-hydrogen:streamGenerateContent" in path
    assert "brief" in json.dumps(body["systemInstruction"])


@pytest.mark.parametrize("status,kind", [(429, "limit"), (403, "signin"), (404, "model"), (503, "temporary")])
async def test_errors(server, status, kind):
    server.response = (status, "application/json", json.dumps(
        {"error": {"code": status, "message": "nope", "status": "X"}}).encode())
    with pytest.raises(ConnectorError) as err:
        await collect(GeminiConnector("k", base_url=server.url).stream([Message("user", "hi")], "gemini-4-neon"))
    assert err.value.kind == kind


async def test_bad_key_message(server):
    server.response = (400, "application/json", json.dumps(
        {"error": {"code": 400, "message": "API key not valid.", "status": "INVALID_ARGUMENT"}}).encode())
    with pytest.raises(ConnectorError) as err:
        await collect(GeminiConnector("k", base_url=server.url).stream([Message("user", "hi")], "gemini-4-neon"))
    assert err.value.kind == "signin"


async def test_no_key():
    with pytest.raises(ConnectorError) as err:
        await collect(GeminiConnector(None).stream([Message("user", "hi")], "gemini-4-hydrogen"))
    assert err.value.kind == "setup"


async def test_lists_only_chat_models(server):
    server.response = (200, "application/json", json.dumps({"models": [
        {"name": "models/gemini-4-hydrogen", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}]}).encode())
    assert await GeminiConnector("k", base_url=server.url).list_models() == ["gemini-4-hydrogen"]


def ended(reason, value=None):
    candidate = {"finishReason": reason}
    if value:
        candidate["content"] = {"role": "model", "parts": [{"text": value}]}
    return {"candidates": [candidate]}


@pytest.mark.parametrize("payload,kind,words", [
    (sse(ended("SAFETY")), "other", "declined"),
    (sse(ended("MAX_TOKENS")), "length", "out of room"),
    (sse({"promptFeedback": {"blockReason": "SAFETY"}}), "other", "(SAFETY)"),
    (sse({"candidates": []}), "temporary", "empty"),
    (sse(text("a")) + b"data: {bad\r\n\r\n", "temporary", "couldn't read"),
])
async def test_answers_that_end_badly(server, payload, kind, words):
    server.response = (200, "text/event-stream", payload)
    with pytest.raises(ConnectorError) as err:
        await collect(GeminiConnector("k", base_url=server.url).stream([Message("user", "hi")], "m"))
    assert err.value.kind == kind and words in str(err.value)


@pytest.mark.parametrize("reason,words", [("MAX_TOKENS", "length limit"), ("SAFETY", "incomplete")])
async def test_a_cut_answer_says_so(server, reason, words):
    server.response = (200, "text/event-stream", sse(ended(reason, "half")))
    out = await collect(GeminiConnector("k", base_url=server.url).stream([Message("user", "hi")], "m"))
    assert words in out[-1].warning


@pytest.mark.parametrize("detail,words", [
    ("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "midnight Pacific"),
    ("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "Wait a minute"),
    ("Quota exceeded, limit: 0", "isn't on Google's free tier"),
])
async def test_which_allowance_ran_out(server, detail, words):
    server.response = (429, "application/json", json.dumps({"error": {
        "code": 429, "message": "Quota", "status": "X", "details": [{"violations": [{"quotaId": detail}]}]}}).encode())
    with pytest.raises(ConnectorError, match=words):
        await collect(GeminiConnector("k", base_url=server.url).stream([Message("user", "hi")], "m"))


async def test_offline_is_temporary_and_plain():
    connector = GeminiConnector("k", base_url="http://127.0.0.1:9")
    for attempt in (connector.list_models(), collect(connector.stream([Message("user", "hi")], "m"))):
        with pytest.raises(ConnectorError) as err:
            await attempt
        assert err.value.kind == "temporary" and "internet connection" in str(err.value)
