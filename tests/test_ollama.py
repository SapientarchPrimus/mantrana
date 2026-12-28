import json

import pytest

from council.connectors.ollama import OllamaConnector
from council.types import ConnectorError, Message, Reply


def lines(*items):
    return "\n".join(json.dumps(i) for i in items).encode()


async def collect(stream):
    return [item async for item in stream]


async def test_streams_text_and_reports_usage(server):
    server.response = (200, "application/x-ndjson", lines(
        {"message": {"content": "", "thinking": "hmm"}, "done": False},
        {"message": {"content": "Namaskāra "}, "done": False},
        {"message": {"content": "ನಮಸ್ಕಾರ"}, "done": False},
        {"message": {"content": ""}, "done": True, "prompt_eval_count": 7, "eval_count": 9},
    ))
    out = await collect(OllamaConnector(server.url).stream([Message("user", "hi")], "qwen3:14b", "be brief"))
    assert out[:2] == ["Namaskāra ", "ನಮಸ್ಕಾರ"]
    assert isinstance(out[-1], Reply)
    assert (out[-1].text, out[-1].input_tokens, out[-1].output_tokens) == ("Namaskāra ನಮಸ್ಕಾರ", 7, 9)
    path, body = server.requests[0]
    assert path == "/api/chat"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


async def test_missing_model(server):
    server.response = (404, "application/json", b'{"error":"model not found"}')
    with pytest.raises(ConnectorError) as err:
        await collect(OllamaConnector(server.url).stream([Message("user", "hi")], "nope"))
    assert err.value.kind == "model"


async def test_cut_off_stream_is_not_an_answer(server):
    server.response = (200, "application/x-ndjson", lines({"message": {"content": "half"}, "done": False}))
    with pytest.raises(ConnectorError) as err:
        await collect(OllamaConnector(server.url).stream([Message("user", "hi")], "qwen3:14b"))
    assert err.value.kind == "temporary"


async def test_not_running():
    with pytest.raises(ConnectorError) as err:
        await collect(OllamaConnector("http://127.0.0.1:9").stream([Message("user", "hi")], "qwen3:14b"))
    assert err.value.kind == "setup"


async def test_lists_models(server):
    server.response = (200, "application/json", b'{"models":[{"name":"qwen3:14b"}]}')
    assert await OllamaConnector(server.url).list_models() == ["qwen3:14b"]


@pytest.mark.parametrize("status,body,kind,words", [
    (500, {"error": "model requires more system memory (12 GiB) than is available (6 GiB)"}, "other", "doesn't fit"),
    (400, {"error": '"nomic-embed-text" does not support chat'}, "model", "can't chat"),
    (500, {"error": "plain reason"}, "other", "Ollama failed: plain reason"),
])
async def test_ollama_errors_are_plain(server, status, body, kind, words):
    server.response = (status, "application/json", json.dumps(body).encode())
    with pytest.raises(ConnectorError) as err:
        await collect(OllamaConnector(server.url).stream([Message("user", "hi")], "m"))
    assert err.value.kind == kind and words in str(err.value) and "{" not in str(err.value)


@pytest.mark.parametrize("payload,kind", [
    (b'{"message":{"content":"a"}}\n{"error":"it broke"}', "other"),
    (b'{"message":{"content":"a"}}\n{bad', "temporary"),
    (b"[]", "temporary"),
    (b'{"message":{"content":"","thinking":"x"}}\n{"message":{"content":""},"done":true,"done_reason":"length"}', "length"),
])
async def test_bad_streams_end_as_known_errors(server, payload, kind):
    server.response = (200, "application/x-ndjson", payload)
    with pytest.raises(ConnectorError) as err:
        await collect(OllamaConnector(server.url).stream([Message("user", "hi")], "m"))
    assert err.value.kind == kind


async def test_unusual_line_characters_and_empty_messages(server):
    body = json.dumps({"message": {"content": "a\u2028b\u0085c"}}, ensure_ascii=False)
    server.response = (200, "application/x-ndjson", f'{{"message":null}}\n{body}\n{{"done":true}}'.encode())
    out = await collect(OllamaConnector(server.url).stream([Message("user", "hi")], "m"))
    assert out[-1].text == "a\u2028b\u0085c"


async def test_local_only_refuses_a_renamed_cloud_model_before_sending(server):
    server.response = (200, "application/json", b'{"remote_host":"https://ollama.com","remote_model":"big"}')
    connector = OllamaConnector(server.url)
    connector.local_only = True
    with pytest.raises(ConnectorError, match="runs online"):
        await collect(connector.stream([Message("user", "private")], "mine"))
    assert [path for path, _ in server.requests] == ["/api/show"]


@pytest.mark.parametrize("url", ["127.0.0.1:11434", "http://127.0.0.1:abc"])
async def test_a_bad_address_is_explained(url):
    with pytest.raises(ConnectorError, match="address"):
        await OllamaConnector(url).list_models()


@pytest.mark.parametrize("payload", [b"<html>", b"[]"])
async def test_an_unreadable_model_list_is_a_known_error(server, payload):
    server.response = (200, "application/json", payload)
    with pytest.raises(ConnectorError):
        await OllamaConnector(server.url).list_models()


async def test_embedding_models_are_left_out(server):
    server.response = (200, "application/json", json.dumps({"models": [
        {"name": "qwen3:14b", "details": {"family": "qwen3"}}, {"name": "nomic-embed-text:latest"},
        {"name": "all-minilm:latest", "details": {"family": "bert"}}]}).encode())
    assert await OllamaConnector(server.url).list_models() == ["qwen3:14b"]
