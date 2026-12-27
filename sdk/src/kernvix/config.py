"""Settings for serving and logging: arguments, environment, ``kernvix.toml``, defaults.

``.env`` files are never read. Errors name the setting and its source, never the value.
"""

from __future__ import annotations

import os
import sys
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from kernvix.errors import ConfigError

CONFIG_FILE = "kernvix.toml"
ENVIRONMENT = {
    "port": "PORT",
    "timeout_s": "KERNVIX_TIMEOUT_SECONDS",
    "log_level": "KERNVIX_LOG_LEVEL",
    "log_format": "KERNVIX_LOG_FORMAT",
}
_LEVELS = ("debug", "info", "warning", "error")
_FORMATS = ("text", "json")


@dataclass(frozen=True)
class Config:
    port: int = 8000
    timeout_s: float = 30.0
    log_level: str = "info"
    log_format: str = "text"


def _checked(key: str, value: Any, source: str, *, text: bool) -> Any:
    """``value`` as the setting's type. ``text`` marks a source that only has strings."""
    if key == "port":
        if text and value.isascii() and value.isdigit():
            value = int(value) if len(value) <= 5 else 0
        if type(value) is int and 1 <= value <= 65535:
            return value
        expected = "an integer from 1 to 65535"
    elif key == "timeout_s":
        if text:
            try:
                value = float(value)
            except ValueError:
                value = None
        if type(value) in (int, float) and 0 < value <= sys.float_info.max:
            return float(value)
        expected = "a positive number of seconds"
    else:
        allowed = _LEVELS if key == "log_level" else _FORMATS
        if isinstance(value, str) and value.lower() in allowed:
            return value.lower()
        expected = f"one of {', '.join(allowed)}"
    raise ConfigError(f"{source}: must be {expected}")


def _file(directory: Path) -> dict[str, Any]:
    path = directory / CONFIG_FILE
    try:
        content = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except OSError:
        raise ConfigError(f"{CONFIG_FILE}: cannot be read") from None
    except (ValueError, RecursionError):
        raise ConfigError(f"{CONFIG_FILE}: not valid TOML") from None
    unknown = sorted(set(content) - set(ENVIRONMENT))
    if unknown:
        known = ", ".join(ENVIRONMENT)
        raise ConfigError(f"{CONFIG_FILE}: unknown setting {unknown[0]!r}; known: {known}")
    return content


def load_config(
    arguments: Mapping[str, object] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    directory: Path | None = None,
    only: Collection[str] | None = None,
) -> Config:
    """An argument of None, and an empty environment variable, count as not set.

    Only the value that wins is checked. With ``only``, settings it does not name are left at
    their defaults and not checked at all.
    """
    given = arguments or {}
    environment = os.environ if environ is None else environ
    stored = _file(Path.cwd() if directory is None else directory)
    chosen = {}
    for field in fields(Config):
        key, variable = field.name, ENVIRONMENT[field.name]
        if only is not None and key not in only:
            continue
        if given.get(key) is not None:
            chosen[key] = _checked(key, given[key], f"--{key}", text=False)
        elif environment.get(variable):
            chosen[key] = _checked(key, environment[variable], variable, text=True)
        elif key in stored:
            chosen[key] = _checked(key, stored[key], f"{CONFIG_FILE}: {key}", text=False)
    return Config(**chosen)
