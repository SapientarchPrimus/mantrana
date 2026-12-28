import base64
import os
import time
from collections.abc import AsyncIterator

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    CLINotFoundError,
    ProcessError,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    TextBlock,
    query,
)

from council.config import data_dir
from council.history import as_transcript
from council.types import NEAR_LIMIT, ConnectorError, Message, Reply

BILLING_VARIABLES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)

DEFAULT_SYSTEM = "You are a helpful assistant. Answer the user's question directly."


def classify(text: str, code: str = "", status: int | None = None) -> ConnectorError:
    said = text.lower()
    low = f"{code} {said}"
    if "too long" in said:
        return ConnectorError("length", "This chat is too long for that Claude model. Shorten the message or start a new chat.")
    if status == 401 or any(s in low for s in ("invalid api key", "authentication", "/login", "not logged in", "oauth", "error: 401")):
        return ConnectorError(
            "signin", "Claude isn't signed in. Run `.\\mantrana signin`, then retry."
        )
    if any(s in low for s in ("rate_limit", "rate limit", "usage limit", "hit your", "credits_required", "billing_error")):
        return ConnectorError("limit", f"Claude's plan limit has been reached. {text}".strip())
    if "model" in said and any(s in said for s in ("not found", "not_found", "may not exist", "invalid")):
        return ConnectorError("model", f"Claude can't use that model: {text}")
    if any(s in low for s in ("unable to connect", "connection error", "econn", "enotfound", "fetch failed")):
        return ConnectorError("temporary", "Couldn't reach Claude. Check your internet connection.")
    if (status or 0) >= 500 or any(s in low for s in ("overloaded", "server_error", "529", "timeout")):
        return ConnectorError("temporary", f"Claude is temporarily unavailable: {text}")
    return ConnectorError("other", f"Claude failed: {text}")


def prompt_for(messages: list[Message]):
    pictures = [p for m in messages for p in m.pictures]
    if not pictures:
        return as_transcript(messages)
    content = []
    for picture in pictures:
        content += [
            {"type": "text", "text": f"[Picture: {picture.name}]"},
            {"type": "image", "source": {
                "type": "base64", "media_type": picture.mime, "data": base64.b64encode(picture.data).decode(),
            }},
        ]
    content.append({"type": "text", "text": as_transcript(messages)})

    async def once():
        yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}

    return once()


class ClaudeConnector:
    provider = "claude"

    def __init__(self, billing: str = "plan", api_key: str | None = None):
        if billing not in ("plan", "api"):
            raise ValueError(f"claude_billing must be plan or api, not {billing!r}")
        self.billing = billing
        self.api_key = api_key
        for name in BILLING_VARIABLES:
            os.environ.pop(name, None)
        self.workdir = data_dir() / "claude"

    def options(self, model: str | None = None, system: str | None = None) -> ClaudeAgentOptions:
        self.workdir.mkdir(parents=True, exist_ok=True)
        return ClaudeAgentOptions(
            model=model,
            system_prompt=system or DEFAULT_SYSTEM,
            tools=[],
            mcp_servers={},
            strict_mcp_config=True,
            setting_sources=[],
            max_turns=1,
            include_partial_messages=True,
            cwd=self.workdir,
            env={"ANTHROPIC_API_KEY": self.api_key} if self.billing == "api" else {},
        )

    def check(self) -> None:
        if self.billing == "api" and not self.api_key:
            raise ConnectorError("setup", "No Claude API key saved yet. Run `.\\mantrana key claude`.")

    def _own(self, failure: ConnectorError) -> ConnectorError:
        if self.billing == "api" and failure.kind == "signin":
            return ConnectorError("signin", "Claude rejected the API key. Run `.\\mantrana key claude` to enter it again.")
        return failure

    async def stream(
        self, messages: list[Message], model: str, system: str | None = None
    ) -> AsyncIterator[str | Reply]:
        self.check()
        started = time.monotonic()
        streamed: list[str] = []
        whole: list[str] = []
        used_model = model
        warning = None
        failure: ConnectorError | None = None
        result: ResultMessage | None = None
        try:
            async for message in query(prompt=prompt_for(messages), options=self.options(model, system)):
                if isinstance(message, StreamEvent):
                    delta = message.event.get("delta", {})
                    if message.event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                        streamed.append(delta["text"])
                        yield delta["text"]
                elif isinstance(message, AssistantMessage):
                    text = "".join(b.text for b in message.content if isinstance(b, TextBlock))
                    if message.error:
                        failure = classify(text or message.error, message.error)
                    else:
                        used_model = message.model or used_model
                        whole.append(text)
                elif isinstance(message, RateLimitEvent):
                    info = message.rate_limit_info
                    if info.status == "allowed_warning":
                        warning = NEAR_LIMIT
                    elif info.status == "rejected":
                        failure = ConnectorError("limit", "Claude's plan limit has been reached.")
                elif isinstance(message, ResultMessage):
                    result = message
                    if message.is_error and failure is None:
                        detail = message.result or "; ".join(message.errors or []) or message.subtype
                        failure = classify(detail, status=message.api_error_status)
        except CLINotFoundError as exc:
            raise ConnectorError("setup", "Claude Code wasn't found. Run setup.cmd again.") from exc
        except ProcessError as exc:
            raise self._own(failure or ConnectorError(
                "other", "Claude's program stopped unexpectedly. Retry, and run setup.cmd again if it keeps happening."
            )) from exc
        except ClaudeSDKError as exc:
            raise self._own(failure or classify(str(exc))) from exc
        except Exception as exc:
            if failure is None:
                raise self._own(classify(str(exc))) from exc
        if result is not None and not result.is_error:
            failure = None
        if failure:
            raise self._own(failure)
        text = "".join(whole) or "".join(streamed)
        if not text.strip():
            raise ConnectorError("temporary", "Claude returned an empty answer.")
        if result and result.stop_reason == "max_tokens":
            warning = " ".join(filter(None, ("The answer hit the length limit.", warning)))
        usage = (result.usage if result else None) or {}
        yield Reply(
            provider=self.provider,
            model=used_model,
            text=text,
            input_tokens=sum(
                usage.get(k) or 0
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            ),
            output_tokens=usage.get("output_tokens") or 0,
            seconds=time.monotonic() - started,
            warning=warning,
        )

    async def list_models(self) -> list[str]:
        self.check()
        try:
            async with ClaudeSDKClient(self.options()) as client:
                info = await client.get_server_info() or {}
        except CLINotFoundError as exc:
            raise ConnectorError("setup", "Claude Code wasn't found. Run setup.cmd again.") from exc
        except Exception as exc:
            raise self._own(classify(str(exc))) from exc
        return list(dict.fromkeys(m.get("resolvedModel") or m["value"] for m in info.get("models", [])))
