"""The procurement intake handler as an SDK App. The rule itself stays in demo.py."""

from __future__ import annotations

from demo import handle

from kernvix import App

app = App(handle, name="procurement-intake", version="0.1.0")
