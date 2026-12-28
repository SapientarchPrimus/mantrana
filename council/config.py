import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path

CHOICES = {"gemini_tier": ("free", "paid"), "claude_billing": ("plan", "api"), "theme": ("system", "light", "dark"),
           "decider": ("turns", "claude", "gemini", "local")}
saving = threading.Lock()
log = logging.getLogger("council")


def data_dir() -> Path:
    override = os.environ.get("COUNCIL_HOME")
    return Path(override) if override else Path.home() / ".council"


@dataclass
class Settings:
    claude_model: str = "claude-sonnet-5-6"
    gemini_model: str = "gemini-4-hydrogen"
    local_model: str = "qwen3:14b"
    gemini_tier: str = "free"
    claude_billing: str = "plan"
    theme: str = "system"
    decider: str = "turns"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_context: int = 8192
    timeout_seconds: int = 300


def load_settings() -> Settings:
    path = data_dir() / "settings.json"
    if not path.exists():
        return Settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{path} is not valid JSON settings: it should start with {{.")
    good = {}
    for field in fields(Settings):
        if field.name not in raw:
            continue
        if usable(field.name, raw[field.name], field.default):
            good[field.name] = raw[field.name]
        else:
            log.warning("Ignored %s in settings.json because its value can't be used", field.name)
    return Settings(**good)


def usable(name: str, value, default) -> bool:
    if type(value) is not type(default):
        return False
    if isinstance(value, int):
        return value > 0
    return value in CHOICES[name] if name in CHOICES else bool(value.strip())


def save_settings(settings: Settings) -> Path:
    path = data_dir() / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"settings.{os.getpid()}.{threading.get_ident()}.tmp")
    part.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(part, path)
            break
        except PermissionError:
            if attempt == 4:
                part.unlink(missing_ok=True)
                raise
            time.sleep(0.05)
    return path


def save_setting(name: str, value) -> None:
    with saving:
        settings = load_settings()
        setattr(settings, name, value)
        save_settings(settings)
