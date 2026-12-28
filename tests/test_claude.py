import os

import pytest
from claude_agent_sdk import (
    AssistantMessage, ProcessError, RateLimitEvent, RateLimitInfo, ResultMessage, StreamEvent, TextBlock,
)

from council.connectors import claude
from council.types import ConnectorError, Message


def result(**kw):
    base = dict(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id="s")
    return ResultMessage(**(base | kw))


def delta(text):
    return StreamEvent(uuid="u", session_id="s", event={
        "type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})


def fake(monkeypatch, *messages, then=None):
    seen = {}

    async def query(*, prompt, options):
        seen["options"] = options
        for m in messages:
            yield m
        if then:
            raise then

    monkeypatch.setattr(claude, "query", query)
    return seen


async def collect():
    return [i async for i in claude.ClaudeConnector().stream([Message("user", "hi")], "claude-sonnet-5-6")]


async def test_plan_billing_and_no_tools(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    seen = fake(monkeypatch, delta("Hel"), delta("lo"),
                AssistantMessage(content=[TextBlock(text="Hello")], model="claude-sonnet-5-6"),
                result(usage={"input_tokens": 3, "cache_read_input_tokens": 4, "output_tokens": 2}))
    out = await collect()
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert out[:2] == ["Hel", "lo"]
    assert (out[-1].text, out[-1].input_tokens, out[-1].output_tokens) == ("Hello", 7, 2)
    options = seen["options"]
    assert (options.tools, options.setting_sources, options.strict_mcp_config, options.max_turns) == ([], [], True, 1)


async def test_warns_near_limit(monkeypatch):
    fake(monkeypatch,
         RateLimitEvent(rate_limit_info=RateLimitInfo(status="allowed_warning"), uuid="u", session_id="s"),
         AssistantMessage(content=[TextBlock(text="ok")], model="m"), result())
    assert "plan limit" in (await collect())[-1].warning


async def test_limit_reached(monkeypatch):
    fake(monkeypatch,
         RateLimitEvent(rate_limit_info=RateLimitInfo(status="rejected"), uuid="u", session_id="s"),
         result(is_error=True, result="limit"), then=Exception("exit code 1"))
    with pytest.raises(ConnectorError) as err:
        await collect()
    assert err.value.kind == "limit"


async def test_signed_out(monkeypatch):
    fake(monkeypatch,
         AssistantMessage(content=[TextBlock(text="Please run /login")], model="m", error="authentication_failed"),
         result(is_error=True, result="Please run /login"), then=Exception("exit code 1"))
    with pytest.raises(ConnectorError) as err:
        await collect()
    assert err.value.kind == "signin"


async def test_api_billing_is_only_a_setting(monkeypatch):
    seen = fake(monkeypatch, AssistantMessage(content=[TextBlock(text="ok")], model="m"), result())
    await collect()
    assert "ANTHROPIC_API_KEY" not in seen["options"].env
    async for _ in claude.ClaudeConnector("api", "key-1").stream([Message("user", "hi")], "m"):
        pass
    assert seen["options"].env["ANTHROPIC_API_KEY"] == "key-1"


async def test_api_billing_without_a_key():
    with pytest.raises(ConnectorError) as err:
        async for _ in claude.ClaudeConnector("api").stream([Message("user", "hi")], "m"):
            pass
    assert err.value.kind == "setup"


@pytest.mark.parametrize("code,status,said,kind,words", [
    ("server_error", 500, "API Error: 500 Internal server error", "temporary", "temporarily"),
    ("unknown", None, "API Error: Unable to connect to API (ConnectionRefused)", "temporary", "internet connection"),
    ("invalid_request", 400, "Prompt is too long for this model", "length", "too long"),
    ("rate_limit", 429, "You've hit your limit \u00b7 resets 3pm", "limit", "resets 3pm"),
    ("invalid_request", 404, "The selected model may not exist", "model", "can't use that model"),
])
async def test_errors_are_plain_and_sorted(monkeypatch, code, status, said, kind, words):
    fake(monkeypatch, AssistantMessage(content=[TextBlock(text=said)], model="<synthetic>", error=code),
         result(is_error=True, result=said, api_error_status=status), then=ProcessError("x", 1))
    with pytest.raises(ConnectorError) as err:
        await collect()
    assert err.value.kind == kind and words in str(err.value) and code not in str(err.value)


async def test_a_crash_of_the_program_is_plain(monkeypatch):
    fake(monkeypatch, delta("a"), then=ProcessError("Command failed", 3, "Check stderr output for details"))
    with pytest.raises(ConnectorError, match="stopped unexpectedly"):
        await collect()


async def test_a_cut_answer_says_so(monkeypatch):
    fake(monkeypatch, AssistantMessage(content=[TextBlock(text="half")], model="m"), result(stop_reason="max_tokens"))
    assert "length limit" in (await collect())[-1].warning


async def test_a_rejected_api_key_names_the_right_command(monkeypatch):
    fake(monkeypatch, result(is_error=True, result="Invalid API key"))
    with pytest.raises(ConnectorError, match="key claude"):
        async for _ in claude.ClaudeConnector("api", "k").stream([Message("user", "hi")], "m"):
            pass


async def test_no_folder_is_left_behind_per_question(monkeypatch, home):
    seen = fake(monkeypatch, AssistantMessage(content=[TextBlock(text="ok")], model="m"), result())
    await collect()
    first = seen["options"].cwd
    await collect()
    assert first == seen["options"].cwd == home / "claude" and first.is_dir()
