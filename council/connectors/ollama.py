import base64
import json
import time
from collections.abc import AsyncIterator

import httpx

from council.types import ConnectorError, Message, Reply

BAD_ADDRESS = "The Ollama address in settings.json isn't valid. It should look like http://127.0.0.1:11434."


def failure(status: int, body: str, model: str) -> ConnectorError:
    try:
        detail = json.loads(body)["error"]
        detail = detail.get("message", body) if isinstance(detail, dict) else str(detail)
    except (ValueError, KeyError, TypeError):
        detail = body.strip()[:300]
    low = detail.lower()
    if status == 404:
        return ConnectorError("model", f"Ollama doesn't have {model}. Run `ollama pull {model}`.")
    if "does not support chat" in low:
        return ConnectorError("model", f"{model} can't chat. Choose another local model.")
    if any(s in low for s in ("memory", "vram", "cuda", "unable to allocate")):
        return ConnectorError(
            "other", f"{model} doesn't fit in this laptop's memory right now. Close other apps or"
            f" choose a smaller model. Ollama said: {detail}"
        )
    return ConnectorError("other", f"Ollama failed: {detail or f'error {status}'}")


def read_line(line: str) -> dict:
    try:
        data = json.loads(line)
    except ValueError as exc:
        raise ConnectorError("temporary", "Ollama sent a reply Mantrana couldn't read.") from exc
    if not isinstance(data, dict):
        raise ConnectorError("temporary", "Ollama sent a reply Mantrana couldn't read.")
    return data


async def lines_of(response: httpx.Response) -> AsyncIterator[str]:
    rest = b""
    async for piece in response.aiter_bytes():
        *lines, rest = (rest + piece).split(b"\n")
        for line in lines:
            yield line.decode("utf-8", "replace")
    yield rest.decode("utf-8", "replace")


class OllamaConnector:
    provider = "local"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", context: int = 8192):
        self.base_url = base_url
        self.context = context
        self.local_only = False

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url, timeout=httpx.Timeout(None, connect=5), trust_env=False
        )

    async def _refuse_online(self, client: httpx.AsyncClient, model: str) -> None:
        response = await client.post("/api/show", json={"model": model})
        if response.status_code != 200:
            raise failure(response.status_code, response.text, model)
        if read_line(response.text).get("remote_host"):
            raise ConnectorError("setup", f"{model} runs online, so a Local only chat can't use it.")

    async def _sees(self, client: httpx.AsyncClient, model: str, online_too: bool = False) -> bool:
        response = await client.post("/api/show", json={"model": model})
        if response.status_code != 200:
            raise failure(response.status_code, response.text, model)
        about = read_line(response.text)
        return "vision" in (about.get("capabilities") or []) and (online_too or not about.get("remote_host"))

    async def _one_that_sees(self, client: httpx.AsyncClient, model: str, needed: bool) -> str | None:
        if await self._sees(client, model, online_too=not self.local_only):
            return model
        if not needed:
            return None
        response = await client.get("/api/tags", timeout=10)
        listed = read_line(response.text).get("models") or []
        for other in sorted(filter(can_chat, listed), key=lambda m: ((m.get("size") or 0) > 12e9, -(m.get("size") or 0))):
            if other["name"] != model and await self._sees(client, other["name"]):
                return other["name"]
        raise ConnectorError(
            "model", f"{model} can't see pictures, and no other model in Ollama can. Run `ollama pull gemma4:12b`, then retry."
        )

    async def stream(
        self, messages: list[Message], model: str, system: str | None = None
    ) -> AsyncIterator[str | Reply]:
        started = time.monotonic()
        turns = [{"role": "system", "content": system}] if system else []
        turns += [
            {"role": m.role, "content": m.text}
            | ({"images": [base64.b64encode(p.data).decode() for p in m.pictures]} if m.pictures else {})
            for m in messages
        ]
        swapped = None
        body = {
            "model": model,
            "messages": turns,
            "stream": True,
            "options": {"num_ctx": self.context},
        }
        parts: list[str] = []
        final: dict = {}
        try:
            async with self._client() as client:
                if any(m.pictures for m in messages):
                    seer = await self._one_that_sees(client, model, needed=bool(messages[-1].pictures))
                    if seer is None:
                        for turn in turns:
                            turn.pop("images", None)
                    elif seer != model:
                        swapped = f"{model} can't see pictures, so {seer} answered."
                        body["model"] = model = seer
                if self.local_only:
                    await self._refuse_online(client, model)
                async with client.stream("POST", "/api/chat", json=body) as response:
                    if response.status_code != 200:
                        detail = (await response.aread()).decode("utf-8", "replace")
                        raise failure(response.status_code, detail, model)
                    async for line in lines_of(response):
                        if not line.strip():
                            continue
                        data = read_line(line)
                        if "error" in data:
                            raise failure(200, line, model)
                        text = (data.get("message") or {}).get("content") or ""
                        if text:
                            parts.append(text)
                            yield text
                        if data.get("done"):
                            final = data
        except httpx.ConnectError as exc:
            raise ConnectorError("setup", "Ollama isn't running. Start the Ollama app, then retry.") from exc
        except (httpx.InvalidURL, httpx.UnsupportedProtocol) as exc:
            raise ConnectorError("setup", BAD_ADDRESS) from exc
        except httpx.HTTPError as exc:
            raise ConnectorError("temporary", f"Lost contact with Ollama: {exc}") from exc
        if not final:
            raise ConnectorError("temporary", "Ollama stopped before finishing.")
        if not "".join(parts).strip() and final.get("done_reason") == "length":
            raise ConnectorError(
                "length", f"{model} ran out of room before it wrote an answer. Ask something shorter or start a new chat."
            )
        if not "".join(parts).strip():
            raise ConnectorError("temporary", f"{model} returned an empty answer.")
        yield Reply(
            provider=self.provider,
            model=model,
            text="".join(parts),
            input_tokens=final.get("prompt_eval_count") or 0,
            output_tokens=final.get("eval_count") or 0,
            seconds=time.monotonic() - started,
            warning=" ".join(filter(None, (
                swapped, "The answer hit the length limit." if final.get("done_reason") == "length" else None,
            ))) or None,
        )

    async def list_models(self) -> list[str]:
        try:
            async with self._client() as client:
                response = await client.get("/api/tags", timeout=10)
                response.raise_for_status()
        except httpx.ConnectError as exc:
            raise ConnectorError("setup", "Ollama isn't running. Start the Ollama app, then retry.") from exc
        except (httpx.InvalidURL, httpx.UnsupportedProtocol) as exc:
            raise ConnectorError("setup", BAD_ADDRESS) from exc
        except httpx.HTTPError as exc:
            raise ConnectorError("temporary", f"Lost contact with Ollama: {exc}") from exc
        return [m["name"] for m in read_line(response.text).get("models") or [] if can_chat(m)]


def can_chat(model: dict) -> bool:
    family = (model.get("details") or {}).get("family") or ""
    return "embed" not in model["name"].lower() and "bert" not in family.lower()
