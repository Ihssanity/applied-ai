"""One `kernvix` command in this process, as the Python or the native variant.

python run_variant.py python|native MARKER.json -- eval run ...

MARKER records which code ran. A native run that cannot load the extension exits 70 instead of
quietly timing the Python code.
"""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

import adapter

from kernvix.cli import main as cli

UNAVAILABLE = 70


def main(argv: list[str]) -> int:
    variant, marker, separator, *command = argv
    if variant not in ("python", "native") or separator != "--":
        raise SystemExit("usage: run_variant.py python|native MARKER.json -- ARGS")
    native = None
    if variant == "native":
        native = adapter.load()
        if native is None:
            print("the native prototype is not available", file=sys.stderr)
            return UNAVAILABLE
    routed = (
        contextlib.nullcontext()
        if native is None
        else adapter.installed(adapter.native_normalize(native))
    )
    with routed:
        status = cli(command)
    record = {
        "variant": variant,
        "status": status,
        "native_calls": 0 if native is None else native.calls(),
        "fallbacks": sum(adapter.fallbacks.values()),
        "extension_imported": "kernvix_native" in sys.modules,
    }
    Path(marker).write_text(json.dumps(record), encoding="utf-8")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
