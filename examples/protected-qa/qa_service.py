"""A question answered by a model, behind a bearer token.

The offline fake provider answers unless ``QA_PROVIDER=groq`` is set together with
``GROQ_MODEL`` and ``GROQ_API_KEY``. Requests need the token in ``QA_TOKEN``.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from kernvix import App
from kernvix.errors import ConfigError
from kernvix.providers import FakeProvider, ModelRequest, Provider

FAKE_ANSWER = "This is the offline fake provider."


def _refused(message: str) -> ConfigError:
    """The CLI does not repeat what an application raises, so the example says it itself.

    Name settings here, never their values.
    """
    print(f"qa_service: {message}", file=sys.stderr)
    return ConfigError(message)


def _provider() -> Provider:
    choice = os.environ.get("QA_PROVIDER") or "fake"
    if choice == "fake":
        return FakeProvider(default=FAKE_ANSWER)
    if choice == "groq":
        from kernvix.providers import GroqProvider

        missing = [name for name in ("GROQ_MODEL", "GROQ_API_KEY") if not os.environ.get(name)]
        if missing:
            raise _refused(f"{' and '.join(missing)}: not set; QA_PROVIDER=groq needs it")
        return GroqProvider(model=os.environ["GROQ_MODEL"], api_key=os.environ["GROQ_API_KEY"])
    raise _refused("QA_PROVIDER: must be fake or groq")


model = _provider()


def answer(payload: Any) -> dict[str, str]:
    question = payload.get("question") if isinstance(payload, dict) else None
    if not isinstance(question, str) or not 0 < len(question.strip()) <= 2000:
        raise ValueError("send a question of at most 2000 characters")
    return {"answer": model.generate(ModelRequest(prompt=question, max_tokens=256)).text}


app = App(
    answer,
    name="protected-qa",
    version=os.environ.get("RENDER_GIT_COMMIT") or "0.1.0",  # Render sets the deployed commit
    http_token_env="QA_TOKEN",
)
