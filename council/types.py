from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol


def clean(text: str) -> str:
    try:
        text.encode()
        return text
    except UnicodeEncodeError:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


ErrorKind = Literal["setup", "signin", "limit", "model", "temporary", "timeout", "length", "other"]

INSIDE = "Something went wrong inside Mantrana. Try again. Details are in council.log in your .council folder."
NEAR_LIMIT = "Claude is close to your plan limit."


@dataclass(frozen=True)
class Picture:
    name: str
    mime: str
    data: bytes


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    text: str
    pictures: tuple[Picture, ...] = ()
    files: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Reply:
    provider: str
    model: str
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    warning: str | None = None


@dataclass(frozen=True)
class Retrying:
    reason: str
    wait: float


class ConnectorError(Exception):
    def __init__(self, kind: ErrorKind, message: str):
        super().__init__(message)
        self.kind = kind


class Connector(Protocol):
    provider: str

    def stream(
        self, messages: list[Message], model: str, system: str | None = None
    ) -> AsyncIterator[str | Reply]: ...

    async def list_models(self) -> list[str]: ...
