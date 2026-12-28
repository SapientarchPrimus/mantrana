import time
from collections.abc import AsyncIterator

from google import genai
from google.genai import errors, types

from council.types import ConnectorError, Message, Reply


def classify(exc: Exception, model: str, tier: str) -> ConnectorError:
    if not isinstance(exc, errors.APIError):
        if isinstance(exc, ValueError):
            return ConnectorError("temporary", "Google sent a reply Mantrana couldn't read.")
        return ConnectorError("temporary", "Couldn't reach Gemini. Check your internet connection.")
    text = exc.message or str(exc)
    if exc.code in (401, 403) or "api key" in text.lower():
        return ConnectorError("signin", "Google rejected the Gemini key. Enter it again in Settings.")
    if exc.code == 429:
        said = f"{text} {exc.details}"
        if tier == "free" and "limit: 0" in said:
            return ConnectorError("limit", f"{model} isn't on Google's free tier. Choose another Gemini model.")
        if "PerDay" in said:
            return ConnectorError(
                "limit", f"Today's requests for {model} are used up. They reset at midnight Pacific time."
                " Another Gemini model may still work."
            )
        if "PerMinute" in said:
            return ConnectorError("limit", f"Too many requests to {model} this minute. Wait a minute, then retry.")
        hint = (
            f"{model} has no free allowance left. Either today's free requests are used up, a minute's"
            " worth went too quickly, or this model isn't on the free tier."
            if tier == "free"
            else f"{model} hit a rate or spending limit."
        )
        return ConnectorError("limit", hint)
    if exc.code == 404:
        return ConnectorError("model", f"Gemini has no model called {model}. Run `.\\mantrana models`.")
    if exc.code and exc.code >= 500:
        return ConnectorError("temporary", f"{model} is overloaded at Google right now ({exc.code}).")
    return ConnectorError("other", f"Gemini failed: {text}")


DECLINED = {"SAFETY", "RECITATION", "LANGUAGE", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}


class GeminiConnector:
    provider = "gemini"

    def __init__(self, api_key: str | None, tier: str = "free", base_url: str | None = None):
        self.tier = tier
        self.api_key = api_key
        self.base_url = base_url

    def _client(self) -> genai.Client:
        if not self.api_key:
            raise ConnectorError("setup", "No Gemini key saved yet. Add one in Settings.")
        options = types.HttpOptions(base_url=self.base_url) if self.base_url else None
        return genai.Client(api_key=self.api_key, vertexai=False, http_options=options)

    async def stream(
        self, messages: list[Message], model: str, system: str | None = None
    ) -> AsyncIterator[str | Reply]:
        started = time.monotonic()
        parts: list[str] = []
        usage = None
        blocked = None
        ended = None
        client = self._client()
        try:
            chunks = await client.aio.models.generate_content_stream(
                model=model,
                contents=[
                    types.Content(
                        role="user" if m.role == "user" else "model",
                        parts=[types.Part.from_bytes(data=p.data, mime_type=p.mime) for p in m.pictures]
                        + [types.Part(text=m.text)],
                    )
                    for m in messages
                ],
                config=types.GenerateContentConfig(system_instruction=system),
            )
            async for chunk in chunks:
                usage = chunk.usage_metadata or usage
                if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                    blocked = chunk.prompt_feedback.block_reason.value
                if chunk.candidates and chunk.candidates[0].finish_reason:
                    ended = chunk.candidates[0].finish_reason.value
                if chunk.text:
                    parts.append(chunk.text)
                    yield chunk.text
        except Exception as exc:
            raise classify(exc, model, self.tier) from exc
        finally:
            await client.aio.aclose()
        if blocked:
            raise ConnectorError("other", f"Gemini declined this prompt ({blocked}).")
        if not "".join(parts).strip():
            if ended in DECLINED:
                raise ConnectorError("other", f"Gemini declined to answer this ({ended}).")
            if ended == "MAX_TOKENS":
                raise ConnectorError("length", "Gemini ran out of room before it wrote an answer. Ask for something shorter.")
            raise ConnectorError("temporary", "Gemini returned an empty answer.")
        yield Reply(
            provider=self.provider,
            model=model,
            text="".join(parts),
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=(
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0) if usage else 0
            ),
            seconds=time.monotonic() - started,
            warning=(
                "The answer hit the length limit." if ended == "MAX_TOKENS"
                else f"Gemini stopped early ({ended}), so this may be incomplete." if ended in DECLINED else None
            ),
        )

    async def list_models(self) -> list[str]:
        client = self._client()
        try:
            return [
                m.name.removeprefix("models/")
                async for m in await client.aio.models.list()
                if m.name and "generateContent" in (m.supported_actions or [])
            ]
        except Exception as exc:
            raise classify(exc, "the model list", self.tier) from exc
        finally:
            await client.aio.aclose()
