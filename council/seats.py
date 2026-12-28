from council import keys
from council.config import Settings
from council.connectors.claude import ClaudeConnector
from council.connectors.gemini import GeminiConnector
from council.connectors.ollama import OllamaConnector
from council.types import Connector

SEATS = ("claude", "gemini", "local")
PAID_ONLY = {"gemini-4-neon", "gemini-4-carbon", "gemini-4-argon", "gemini-2.5-pro"}
NOT_FOR_CHAT = (
    "image", "banana", "lyria", "omni", "antigravity", "deep-research", "tts", "live", "audio",
    "robotics", "computer-use", "embedding", "veo", "transcri",
)


def build_one(settings: Settings, seat: str) -> Connector:
    if seat == "claude":
        key = keys.get_key("claude") if settings.claude_billing == "api" else None
        return ClaudeConnector(settings.claude_billing, key)
    if seat == "gemini":
        return GeminiConnector(keys.get_key("gemini"), settings.gemini_tier)
    if seat == "local":
        return OllamaConnector(settings.ollama_url, settings.ollama_context)
    raise ValueError(f"Unknown seat {seat!r}")


def build(settings: Settings, seats: list[str]) -> dict[str, Connector]:
    return {seat: build_one(settings, seat) for seat in seats}


def model_for(settings: Settings, seat: str) -> str:
    return getattr(settings, f"{seat}_model")


def runs_on_ollama_cloud(name: str) -> bool:
    return name.rpartition(":")[2].endswith("cloud")


def describe(seat: str, names: list[str], tier: str) -> list[dict]:
    if seat == "gemini":
        names = [n for n in names if not any(word in n for word in NOT_FOR_CHAT)]
    notes = {}
    for name in names:
        if seat == "claude" and ("opus" in name or "fable" in name):
            notes[name] = "uses your limit faster"
        elif seat == "gemini" and tier == "free" and name in PAID_ONLY:
            notes[name] = "needs a paid key"
        elif seat == "local" and runs_on_ollama_cloud(name):
            notes[name] = "runs online, not on this laptop"
    return [{"name": n, "note": notes.get(n)} for n in names]
