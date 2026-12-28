"""Development only: route kernvix's two `_normalize` call sites to the prototype, then restore.

The SDK never imports this file. Without it, the SDK runs its own Python code.
"""

from __future__ import annotations

import contextlib
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from types import ModuleType

from kernvix.evaluation import metrics, schema

python_normalize = schema._normalize
# The Unicode versions whose every code point the parity tests have compared. Others use Python.
VERIFIED_UNICODE = ("15.0.0", "15.1.0", "16.0.0")
fallbacks: Counter[str] = Counter()


def load() -> ModuleType | None:
    """The extension, or None when the Python code must be used."""
    if unicodedata.unidata_version not in VERIFIED_UNICODE:
        return None
    try:
        import kernvix_native  # type: ignore[import-not-found]
    except ImportError:  # not built, or built for another interpreter
        return None
    return kernvix_native if getattr(kernvix_native, "BOUNDARY", None) == 1 else None


def native_normalize(native: ModuleType) -> Callable[[str], str]:
    collapse = native.collapse

    def normalize(text: str) -> str:
        folded = unicodedata.normalize("NFKC", text).casefold()
        try:
            return collapse(folded)  # type: ignore[no-any-return]
        except UnicodeEncodeError:  # a lone surrogate, which a Rust string cannot hold
            fallbacks["surrogate"] += 1
            return python_normalize(text)

    return normalize


@contextlib.contextmanager
def installed(normalize: Callable[[str], str]) -> Iterator[None]:
    """Use ``normalize`` at every call site inside the block."""
    modules = (schema, metrics)
    saved = [getattr(module, "_normalize") for module in modules]  # noqa: B009
    try:
        for module in modules:
            setattr(module, "_normalize", normalize)  # noqa: B010
        yield
    finally:
        for module, original in zip(modules, saved, strict=True):
            setattr(module, "_normalize", original)  # noqa: B010
