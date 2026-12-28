"""pytest plugin: run the SDK's own tests with the prototype at both call sites.

PYTHONPATH=native/benchmarks pytest -p use_native

It reaches the test process only, not the processes that tests start.
"""

from __future__ import annotations

from typing import Any

import adapter

loaded = adapter.load()
if loaded is None:
    raise RuntimeError("the native prototype is not available")
native = loaded
routed = adapter.installed(adapter.native_normalize(native))
routed.__enter__()


def pytest_terminal_summary(terminalreporter: Any) -> None:
    terminalreporter.write_line(
        f"native collapse calls: {native.calls()}, fallbacks: {sum(adapter.fallbacks.values())}"
    )
