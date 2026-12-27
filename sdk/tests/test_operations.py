"""What a run's log says about usage and failures, and what it never says."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from kernvix import App, RunResult, _logging, current_run
from kernvix.errors import HandlerTimeout, ProviderError
from kernvix.providers import GroqProvider, ModelRequest

SECRET = "sk-secret-value"


def lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    """The records as ``kernvix run`` writes them with JSON logging."""
    return [json.loads(_logging._Json().format(record)) for record in caplog.records]


def provider(status: int | None) -> GroqProvider:
    def transport(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout_s: float
    ) -> tuple[int, Mapping[str, str], bytes]:
        if status is None:
            raise TimeoutError(SECRET)
        return status, {}, SECRET.encode()

    return GroqProvider(model="m", api_key=SECRET, transport=transport)


@pytest.mark.parametrize(
    ("status", "error", "handled"),
    [(None, "ProviderTimeout", True), (429, "ProviderError", True), (500, "ProviderError", False)],
)
def test_a_failed_call_is_logged_with_its_run(
    status: int | None, error: str, handled: bool, caplog: pytest.LogCaptureFixture
) -> None:
    model = provider(status)

    def handler(question: str) -> str:
        try:
            return model.generate(ModelRequest(prompt=question, system=SECRET)).text
        except ProviderError:
            if handled:
                return SECRET  # an answer that must not be logged either
            raise

    app = App(handler, name="a", version="1")
    with caplog.at_level(logging.DEBUG, "kernvix"):
        if handled:
            app.invoke(SECRET)
        else:
            with pytest.raises(ProviderError):
                app.invoke(SECRET)
    failed, finished = lines(caplog)
    assert failed["message"] == "provider call failed" and failed["provider"] == "groq"
    assert failed["error_type"] == error and failed.get("http_status") == status
    assert failed["run_id"] == finished["run_id"]
    assert finished["outcome"] == ("ok" if handled else "error")
    assert finished["usage"] == "incomplete" and "input_tokens" not in finished
    assert SECRET not in caplog.text + json.dumps(lines(caplog))


def test_a_call_outside_a_run_is_logged_without_an_id(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, "kernvix"), pytest.raises(ProviderError):
        provider(None).generate(ModelRequest(prompt="x"))
    (failed,) = lines(caplog)
    assert "run_id" not in failed


@pytest.mark.parametrize(
    ("reports", "state", "tokens"),
    [
        ([], "not_reported", None),
        ([(1, 2)], "complete", 1),
        ([(1, 2), (None, None)], "incomplete", None),
    ],
)
def test_the_log_says_whether_the_totals_are_complete(
    reports: list[tuple[int | None, int | None]],
    state: str,
    tokens: int | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler(_: object) -> None:
        run = current_run()
        assert run is not None
        for given, made in reports:
            run.add_usage(input_tokens=given, output_tokens=made)

    with caplog.at_level(logging.INFO, "kernvix"):
        App(handler, name="a", version="1").invoke(None)
    (finished,) = lines(caplog)
    assert (finished["usage"], finished.get("input_tokens")) == (state, tokens)


def test_a_call_still_under_way_makes_the_totals_unknown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    release = threading.Event()

    def transport(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout_s: float
    ) -> tuple[int, Mapping[str, str], bytes]:
        release.wait(5)
        return 500, {}, b""

    model = GroqProvider(model="m", api_key=SECRET, transport=transport)

    async def handler(_: object) -> None:
        run = current_run()
        assert run is not None
        run.add_usage(input_tokens=5, output_tokens=5)
        call = asyncio.to_thread(model.generate, ModelRequest(prompt="x"))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(call, 0.05)  # the handler answers without it

    async def call_app() -> RunResult:
        try:
            return await App(handler, name="a", version="1").ainvoke(None)
        finally:
            release.set()

    with caplog.at_level(logging.INFO, "kernvix.runtime"):
        result = asyncio.run(call_app())
    finished = next(line for line in lines(caplog) if line["message"] == "run finished")
    assert finished["usage"] == "incomplete" and "input_tokens" not in finished
    assert result.usage is not None and result.usage.input_tokens is None


def test_a_cancelled_handler_never_logs_its_totals_as_complete(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def handler(_: object) -> None:
        run = current_run()
        assert run is not None
        run.add_usage(input_tokens=1, output_tokens=2, cost_usd=0.5, model="m")
        await asyncio.sleep(60)  # a second call that will never report

    async def call() -> None:
        app = App(handler, name="a", version="1")
        with pytest.raises(HandlerTimeout):
            await app._ainvoke(None, "run-1", 0.2)
        await app.shutdown()

    with caplog.at_level(logging.INFO, "kernvix"):
        asyncio.run(call())
    (finished,) = lines(caplog)  # one terminal record, and no success after the timeout
    assert (finished["run_id"], finished["outcome"], finished["usage"]) == (
        "run-1",
        "timeout",
        "incomplete",
    )
    assert not {"input_tokens", "output_tokens", "cost_usd"} & finished.keys()


def test_text_that_is_not_a_model_name_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    def handler(_: object) -> None:
        run = current_run()
        assert run is not None
        run.add_usage(model="llama-3.1/8b:free")
        run.add_usage(model=f"the prompt was {SECRET}\n")

    with caplog.at_level(logging.INFO, "kernvix"):
        result = App(handler, name="a", version="1").invoke(None)
    (finished,) = lines(caplog)
    assert finished["models"] == "llama-3.1/8b:free,unrecognized"
    assert SECRET not in json.dumps(finished)
    assert result.usage is not None and len(result.usage.models) == 2  # the result is as before


def test_the_failing_provider_example_is_diagnosed_by_run_id(tmp_path: Path) -> None:
    import subprocess
    import sys

    example = Path(__file__).resolve().parents[2] / "examples" / "protected-qa"
    arguments = ("failing_provider:app", "--input", "request.json")
    done = subprocess.run(
        [*(sys.executable, "-B", "-m", "kernvix.cli", "run"), *arguments],
        cwd=example,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1 and done.stdout == ""
    run_id = done.stderr.rsplit("run_id ", 1)[1].strip()
    assert done.stderr.count(run_id) == 3  # the call, the run and the error line
    assert "ProviderTimeout" in done.stderr and "standard loan" not in done.stderr
