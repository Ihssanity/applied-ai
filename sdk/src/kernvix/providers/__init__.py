"""Model provider contract and the offline fake."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from kernvix.providers.groq import GroqProvider

__all__ = ["FakeProvider", "GroqProvider", "ModelRequest", "ModelResponse", "Provider"]


def __getattr__(name: str) -> Any:
    if name == "GroqProvider":  # loaded on first use: the fake needs no network code
        from kernvix.providers.groq import GroqProvider

        return GroqProvider
    raise AttributeError(f"module 'kernvix.providers' has no attribute {name!r}")


@dataclass(frozen=True, kw_only=True)
class ModelRequest:
    prompt: str
    system: str | None = None
    max_tokens: int = 1024

    def __post_init__(self) -> None:
        if type(self.max_tokens) is not int or self.max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")


@dataclass(frozen=True, kw_only=True)
class ModelResponse:
    text: str
    model: str
    stop_reason: str = "end_turn"
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider(Protocol):
    def generate(self, request: ModelRequest) -> ModelResponse: ...


class FakeProvider:
    """Returns the reply registered for the exact prompt, otherwise the default.

    No network, credentials, clock or randomness. ``system`` and ``max_tokens``
    are ignored, and no token counts are invented.
    """

    def __init__(self, replies: Mapping[str, str] | None = None, *, default: str = "") -> None:
        self._replies = dict(replies or {})
        self._default = default

    def generate(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(text=self._replies.get(request.prompt, self._default), model="fake")
