"""Exceptions raised by the SDK."""

from __future__ import annotations

from collections.abc import Sequence

__all__ = [
    "ConfigError",
    "DeploymentError",
    "HandlerTimeout",
    "IncompatibleError",
    "KernvixError",
    "ProviderError",
    "ProviderTimeout",
    "SchemaError",
]


def _printable(text: str) -> str:
    """Escape control and other non-printing characters before they reach a terminal."""
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)


def _some(items: Sequence[str]) -> str:
    """The first five, and how many were left out."""
    shown = ", ".join(items[:5])
    return shown if len(items) <= 5 else f"{shown} and {len(items) - 5} more"


def _is_secret(value: str) -> bool:
    """Whether text can be a key or token: printable ASCII, no spaces, not empty."""
    return bool(value) and value.isascii() and value.isprintable() and " " not in value


class KernvixError(Exception):
    """Base class for every SDK error."""


class ConfigError(KernvixError, ValueError):
    """An SDK function was called with something it cannot use.

    It stops the call; a failure inside your application is recorded per case instead.
    """

    _sdk_message: str | None = None  # set by _setting_error only


def _setting_error(message: str) -> ConfigError:
    """A ConfigError with the SDK's own fixed text, which the CLI may show after an import.

    Never put a value into ``message``. What an application raises itself is not shown.
    """
    error = ConfigError(message)
    error._sdk_message = message
    return error


class HandlerTimeout(KernvixError, TimeoutError):
    """A handler overran the HTTP timeout. In-process calls are never timed out."""


class ProviderError(KernvixError):
    """A model provider call failed. The message never carries what was sent or received."""

    def __init__(
        self, message: str, *, status: int | None = None, retry_after_s: float | None = None
    ) -> None:
        self.status = status
        self.retry_after_s = retry_after_s
        super().__init__(message)


class ProviderTimeout(ProviderError, TimeoutError):
    """A model provider did not answer in time."""


class DeploymentError(KernvixError):
    """A deployment was refused or could not be followed."""


class IncompatibleError(KernvixError):
    """Saved results do not belong to the dataset they are being scored against."""


class SchemaError(KernvixError):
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
