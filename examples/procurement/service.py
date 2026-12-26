"""The procurement intake handler as an SDK App. The rule itself stays in demo.py."""

from demo import handle

from applied_ai import App

app = App(handle, name="procurement-intake", version="0.1.0")
