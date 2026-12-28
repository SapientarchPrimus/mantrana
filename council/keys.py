import keyring

from council.types import ConnectorError

SERVICE = "Council"
NAMES = {"gemini": "gemini-api-key", "claude": "claude-api-key"}


def get_key(provider: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, NAMES[provider])
    except Exception as exc:
        raise ConnectorError("setup", f"Saved keys couldn't be read from Windows Credential Manager: {exc}") from exc


def set_key(provider: str, value: str) -> None:
    try:
        keyring.set_password(SERVICE, NAMES[provider], value.strip())
    except Exception as exc:
        raise ConnectorError("setup", f"Windows Credential Manager wouldn't save the key: {exc}") from exc


def clean_key(raw: str) -> str:
    return "".join(c for c in raw if c.isprintable()).strip().strip("\"'")


def problem_with(key: str) -> str | None:
    if not key:
        return "No key was received."
    if len(key) < 20 or not key.isascii() or any(c.isspace() for c in key):
        return f"What I received ({len(key)} characters) doesn't look like an API key."
    return None
