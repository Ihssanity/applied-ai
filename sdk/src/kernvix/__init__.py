"""Kernvix SDK.

``App`` and ``current_run`` run your handler; evaluation lives in ``kernvix.evaluation`` and
model providers in ``kernvix.providers``. Importing this package alone loads none of them.
"""

from __future__ import annotations

from importlib.metadata import version
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kernvix.runtime import App, Run, RunResult, Usage, current_run

__all__ = ["App", "Run", "RunResult", "Usage", "current_run"]
__version__ = version("kernvix")


def __getattr__(name: str) -> Any:
    if name in __all__:  # loaded on first use, so the evaluator never pulls in the runtime
        from kernvix import runtime

        return getattr(runtime, name)
    raise AttributeError(f"module 'kernvix' has no attribute {name!r}")
