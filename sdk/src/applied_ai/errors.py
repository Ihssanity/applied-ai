"""Exceptions raised by the SDK."""

__all__ = ["AppliedAIError", "ConfigError", "HandlerTimeout", "IncompatibleError", "SchemaError"]


def _printable(text: str) -> str:
    """Escape control and other non-printing characters before they reach a terminal."""
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)


class AppliedAIError(Exception):
    """Base class for every SDK error."""


class ConfigError(AppliedAIError, ValueError):
    """An SDK function was called with something it cannot use.

    It stops the call; a failure inside your application is recorded per case instead.
    """


class HandlerTimeout(AppliedAIError, TimeoutError):
    """A handler overran the HTTP timeout. In-process calls are never timed out."""


class IncompatibleError(AppliedAIError):
    """Saved results do not belong to the dataset they are being scored against."""


class SchemaError(AppliedAIError):
    """An input file cannot be read or does not match its contract.

    The message names the location (including the field name) and the reason, never a
    field's value.
    """

    def __init__(
        self, path: str, reason: str, *, line: int | None = None, field: str | None = None
    ) -> None:
        self.path = path
        self.line = line
        self.field = field
        self.reason = reason
        location = path if line is None else f"{path}:{line}"
        message = ": ".join(part for part in (location, field, reason) if part)
        super().__init__(_printable(message))
