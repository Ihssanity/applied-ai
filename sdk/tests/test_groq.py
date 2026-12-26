"""GroqProvider against a stand-in transport, and the shared HTTP call against loopback."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import textwrap
from collections.abc import Mapping
from typing import Any

import pytest
from test_http import app, call

from kernvix.errors import ConfigError, ProviderError, ProviderTimeout
from kernvix.providers import GroqProvider, ModelRequest

KEY = "sk-secret-key"
PROMPT = "sk-secret-prompt"
UPSTREAM = "sk-secret-upstream"


def completion(**changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": "served-model",
        "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }
    return {**body, **changes}


class Fake:
    def __init__(
        self,
        status: int = 200,
        body: object = None,
        headers: Mapping[str, str] | None = None,
        raises: Exception | None = None,
    ) -> None:
        body = completion() if body is None else body
        self.answer = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status, self.headers, self.raises = status, dict(headers or {}), raises
        self.calls: list[tuple[str, str, dict[str, str], bytes, float]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_s: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        assert body is not None
        self.calls.append((method, url, dict(headers), body, timeout_s))
        if self.raises:
            raise self.raises
        return self.status, self.headers, self.answer


def provider(fake: Fake, **options: Any) -> GroqProvider:
    return GroqProvider(model="chosen-model", api_key=KEY, transport=fake, **options)


def test_one_call_sends_the_request_and_maps_the_answer() -> None:
    fake = Fake()
    answer = provider(fake, timeout_s=5).generate(
        ModelRequest(prompt="hi", system="be brief", max_tokens=20)
    )
    assert (answer.text, answer.model, answer.stop_reason) == ("hello", "served-model", "end_turn")
    assert (answer.input_tokens, answer.output_tokens) == (7, 3)
    ((method, url, headers, body, timeout_s),) = fake.calls
    assert (method, timeout_s) == ("POST", 5.0)
    assert url == "https://api.groq.com/openai/v1/chat/completions"
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(body) == {
        "model": "chosen-model",
        "messages": [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hi"},
        ],
        "max_completion_tokens": 20,
    }


def test_usage_reaches_the_run_exactly_once() -> None:
    groq = provider(Fake())
    usage = app(lambda _: groq.generate(ModelRequest(prompt="hi")).text).invoke(None).usage
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens, usage.cost_usd) == (7, 3, None)
    assert usage.models == ("served-model",)


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (None, (None, None)),
        ({}, (None, None)),
        ({"prompt_tokens": 4}, (4, None)),
        ({"prompt_tokens": -1, "completion_tokens": "3"}, (None, None)),
        ({"prompt_tokens": True, "completion_tokens": 10**30}, (None, None)),
        ("unreadable", (None, None)),
    ],
)
def test_a_count_that_was_not_reported_stays_unknown(
    usage: object, expected: tuple[int | None, int | None]
) -> None:
    groq = provider(Fake(body=completion(usage=usage)))
    if usage == "unreadable":
        with pytest.raises(ProviderError):
            groq.generate(ModelRequest(prompt="hi"))
        return
    answer = groq.generate(ModelRequest(prompt="hi"))
    assert (answer.input_tokens, answer.output_tokens) == expected


@pytest.mark.parametrize(
    ("fake", "kind", "status", "wait", "message"),
    [
        (Fake(401, {"error": {"message": UPSTREAM}}), ProviderError, 401, None, "credentials"),
        (Fake(403, b"<html>" + UPSTREAM.encode()), ProviderError, 403, None, "credentials"),
        (Fake(429, {}, {"retry-after": "7"}), ProviderError, 429, 7.0, "retry after 7 s"),
        (Fake(429, {}, {"retry-after": UPSTREAM}), ProviderError, 429, None, "rate limit"),
        (Fake(503, UPSTREAM.encode()), ProviderError, 503, None, "request failed"),
        (Fake(302, b"", {"location": UPSTREAM}), ProviderError, 302, None, "request failed"),
        (Fake(raises=TimeoutError(UPSTREAM)), ProviderTimeout, None, None, "timeout"),
        (Fake(raises=OSError(UPSTREAM)), ProviderError, None, None, "OSError"),
        (Fake(raises=ValueError(KEY)), ProviderError, None, None, "ValueError"),
        (Fake(body=b"not json " + UPSTREAM.encode()), ProviderError, 200, None, "understood"),
        (Fake(body=[UPSTREAM]), ProviderError, 200, None, "understood"),
        (Fake(body=completion(choices=[])), ProviderError, 200, None, "understood"),
        (Fake(body=completion(model=None)), ProviderError, 200, None, "understood"),
    ],
)
def test_failures_are_clear_sanitized_and_not_retried(
    fake: Fake, kind: type, status: int | None, wait: float | None, message: str
) -> None:
    fake.calls.clear()
    with pytest.raises(ProviderError, match=message) as caught:
        provider(fake).generate(ModelRequest(prompt=PROMPT))
    error = caught.value
    assert type(error) is kind and (error.status, error.retry_after_s) == (status, wait)
    assert "sk-secret" not in f"{error} {error!r}"
    assert error.__cause__ is None and (error.__suppress_context__ or error.__context__ is None)
    assert len(fake.calls) == 1


def test_a_timeout_is_also_a_timeout_error() -> None:
    assert issubclass(ProviderTimeout, TimeoutError)


def test_an_unknown_call_makes_the_run_total_unknown() -> None:
    good, lost = provider(Fake()), provider(Fake(raises=TimeoutError()))

    def handler(_: object) -> None:
        with pytest.raises(ProviderTimeout):
            lost.generate(ModelRequest(prompt="hi"))
        good.generate(ModelRequest(prompt="hi"))

    usage = app(handler).invoke(None).usage
    assert usage is not None and usage.input_tokens is None and usage.output_tokens is None


def test_nothing_secret_reaches_logs_or_the_http_response(
    caplog: pytest.LogCaptureFixture,
) -> None:
    groq = provider(Fake(401, {"error": {"message": UPSTREAM}}))
    service = app(lambda _: groq.generate(ModelRequest(prompt=PROMPT)).text)
    with caplog.at_level(logging.DEBUG):
        status, body, _ = call(service.asgi(), "POST", "/invoke", b"1")
    assert (status, body["error"]) == (500, "handler_error")
    logged = caplog.text + "".join(str(vars(record)) for record in caplog.records)
    assert "sk-secret" not in logged + json.dumps(body)
    assert "ProviderError" in logged


@pytest.mark.parametrize(
    "options",
    [
        {"model": ""},
        {"model": "  "},
        {"api_key": ""},
        {"api_key": "sk-secret with space"},
        {"api_key": "sk-secret\n"},
        {"timeout_s": 0},
        {"timeout_s": float("inf")},
        {"timeout_s": None},
    ],
)
def test_bad_settings_are_refused_without_quoting_them(options: dict[str, Any]) -> None:
    with pytest.raises(ConfigError) as caught:
        GroqProvider(**{"model": "m", "api_key": KEY, **options})
    assert "sk-secret" not in str(caught.value)


def test_the_model_and_key_have_no_default() -> None:
    with pytest.raises(TypeError):
        GroqProvider()  # type: ignore[call-arg]


LOOPBACK = """
    import threading, time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from kernvix import _http

    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            if self.path == "/slow":
                time.sleep(1)
            if self.path == "/drip":
                self.send_response(200)
                self.end_headers()
                for _ in range(20):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)
                return
            self.send_response({"/redirect": 302, "/missing": 404}.get(self.path, 200))
            self.send_header("Location", "/target")
            self.send_header("Retry-After", "3")
            self.end_headers()
            self.wfile.write(b"body")

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, address):
            pass

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    for path in ("/ok", "/missing", "/redirect"):
        status, headers, body = _http.send("GET", base + path, {}, None, 5)
        print(status, headers["retry-after"], body.decode())
    for path in ("/slow", "/drip"):
        try:
            _http.send("GET", base + path, {}, None, 0.3)
        except TimeoutError:
            print("timeout")
    print("/target" in seen)
    server.shutdown()
    server.server_close()
    try:
        _http.send("GET", base, {}, None, 2)
    except OSError as error:
        print(type(error).__name__ in ("OSError", "TimeoutError"))
"""


def test_the_http_call_keeps_statuses_stops_redirects_and_times_out() -> None:
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(LOOPBACK)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "NO_PROXY": "127.0.0.1"},
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split("\n")[:-1] == [
        "200 3 body",
        "404 3 body",
        "302 3 body",
        "timeout",
        "timeout",
        "False",
        "True",
    ]


class Sequence:
    """One stand-in answer per call."""

    def __init__(self, *fakes: Fake) -> None:
        self.fakes = list(fakes)

    def __call__(self, *args: Any) -> tuple[int, Mapping[str, str], bytes]:
        return self.fakes.pop(0)(*args)


def totals(second: Fake) -> tuple[int | None, int | None]:
    groq = GroqProvider(model="chosen-model", api_key=KEY, transport=Sequence(Fake(), second))

    def handler(_: object) -> None:
        groq.generate(ModelRequest(prompt="hi"))
        try:
            groq.generate(ModelRequest(prompt="hi"))
        except ProviderError as error:
            assert "sk-secret" not in str(error)

    usage = app(handler).invoke(None).usage
    assert usage is not None and usage.cost_usd is None and usage.models == ("served-model",)
    return usage.input_tokens, usage.output_tokens


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422, 429, 500, 502, 503])
def test_a_failed_call_of_unknown_cost_makes_the_totals_unknown(status: int) -> None:
    assert totals(Fake(status, {"error": {"message": UPSTREAM}})) == (None, None)


@pytest.mark.parametrize(
    "second",
    [
        Fake(raises=TimeoutError()),
        Fake(body=b"not json"),
        Fake(body=completion(choices=[], usage=None)),
    ],
)
def test_a_call_with_no_readable_answer_makes_the_totals_unknown(second: Fake) -> None:
    assert totals(second) == (None, None)


def test_a_request_groq_says_it_will_not_process_adds_nothing() -> None:
    assert totals(Fake(498, {})) == (7, 3)


def test_every_reported_count_is_summed() -> None:
    assert totals(Fake()) == (14, 6)
