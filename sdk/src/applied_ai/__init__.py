"""Applied AI SDK.

``App`` and ``current_run`` run your handler; evaluation lives in ``applied_ai.evaluation`` and
model providers in ``applied_ai.providers``. Importing this package alone loads none of them.
"""

from importlib.metadata import version
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from applied_ai.runtime import App, Run, RunResult, Usage, current_run

__all__ = ["App", "Run", "RunResult", "Usage", "current_run"]
__version__ = version("applied-ai")


def __getattr__(name: str) -> Any:
    if name in __all__:  # loaded on first use, so the evaluator never pulls in the runtime
        from applied_ai import runtime

        return getattr(runtime, name)
    raise AttributeError(f"module 'applied_ai' has no attribute {name!r}")
