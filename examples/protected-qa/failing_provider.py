"""A service whose model call always times out, to practise diagnosis. No network or key.

kernvix run failing_provider:app --input request.json
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from kernvix import App
from kernvix.providers import GroqProvider, ModelRequest


def _no_answer(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout_s: float
) -> tuple[int, Mapping[str, str], bytes]:
    raise TimeoutError  # the stand-in for Groq: nothing is sent anywhere


model = GroqProvider(model="stand-in", api_key="not-a-real-key", transport=_no_answer)


def answer(payload: Any) -> dict[str, str]:
    question = str(payload["question"])
    return {"answer": model.generate(ModelRequest(prompt=question, max_tokens=64)).text}


app = App(answer, name="failing-provider", version="0.1.0")
