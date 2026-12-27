"""A second App, outside procurement: an async handler over the offline fake provider."""

from __future__ import annotations

from kernvix import App, current_run
from kernvix.providers import FakeProvider, ModelRequest

provider = FakeProvider(
    {"How long is a standard loan?": "A standard loan is 21 days."},
    default="Please ask at the desk.",
)


async def answer(question: dict[str, str]) -> dict[str, str]:
    reply = provider.generate(ModelRequest(prompt=question["question"]))
    run = current_run()
    if run is not None:  # the fake reports no token counts, so none are recorded
        run.add_usage(
            # A label of our own, because it is logged: a provider's answer is not trusted.
            # GroqProvider records its usage itself, so drop this call if you swap it in.
            model="fake",
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
        )
    return {"answer": reply.text}


app = App(answer, name="library-desk", version="0.1.0")
