"""Bearer-token protection, and the protected example with the fake provider."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_http import app, call

from kernvix.errors import ConfigError

TOKEN = "fake-token-0123456789"
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "protected-qa"


def guarded(asgi: Any, authorization: str | None, body: bytes = b'{"question": "hi"}') -> Any:
    """One POST /invoke; the status, the body, the headers and how often the body was read."""
    headers = [(b"content-type", b"application/json")]
    if authorization is not None:
        headers.append((b"authorization", authorization.encode("latin-1")))
    scope = {"type": "http", "method": "POST", "path": "/invoke", "headers": headers}
    sent: list[Any] = []
    reads: list[None] = []

    async def receive() -> dict[str, Any]:
        reads.append(None)
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Any) -> None:
        sent.append(message)

    asyncio.run(asgi(scope, receive, send))
    start, content = sent
    return start["status"], json.loads(content["body"]), dict(start["headers"]), len(reads)


@pytest.mark.parametrize("value", [None, "", "short", "fifteen-chars!!", "with a space 0123456789"])
def test_serving_refuses_to_start_without_a_usable_token(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is not None:
        monkeypatch.setenv("T_TOKEN", value)
    else:
        monkeypatch.delenv("T_TOKEN", raising=False)
    service = app(http_token_env="T_TOKEN")
    with pytest.raises(ConfigError, match="T_TOKEN") as caught:
        service.asgi()
    assert not value or value not in str(caught.value)
    assert service.invoke({}).output == {"status": "incomplete"}  # in process needs no token


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        f"Basic {TOKEN}",
        TOKEN,
        f"Bearer {TOKEN}x",
        f"Bearer {TOKEN[:-1]}",
        "Bearer wrong-token-0123456789",
        "Bearer é-not-ascii",
    ],
)
def test_a_missing_or_wrong_token_never_reaches_the_handler(
    monkeypatch: pytest.MonkeyPatch, authorization: str | None
) -> None:
    monkeypatch.setenv("T_TOKEN", TOKEN)
    seen: list[object] = []
    asgi = app(seen.append, http_token_env="T_TOKEN").asgi()
    status, body, headers, reads = guarded(asgi, authorization)
    assert (status, body["error"], headers[b"www-authenticate"]) == (401, "unauthorized", b"Bearer")
    assert seen == [] and reads == 0 and set(body) == {"run_id", "error"}


@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
def test_the_right_token_calls_the_handler_once(
    monkeypatch: pytest.MonkeyPatch, scheme: str
) -> None:
    monkeypatch.setenv("T_TOKEN", TOKEN)
    seen: list[object] = []
    asgi = app(seen.append, http_token_env="T_TOKEN").asgi()
    status, _, _, _ = guarded(asgi, f"{scheme} {TOKEN}", b"1")
    assert status == 200 and seen == [1]


@pytest.mark.parametrize("name", ["", "A B", "A=B", 1])
def test_the_variable_name_is_checked(name: Any) -> None:
    with pytest.raises(ConfigError, match="http_token_env"):
        app(http_token_env=name)


def load_example(monkeypatch: pytest.MonkeyPatch, **environment: str) -> ModuleType:
    for name in ("QA_PROVIDER", "QA_TOKEN", "GROQ_API_KEY", "GROQ_MODEL", "RENDER_GIT_COMMIT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("qa_service", EXAMPLE / "qa_service.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_example_works_offline_and_calls_the_model_only_when_authorised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commit = "a" * 40
    example = load_example(monkeypatch, QA_TOKEN=TOKEN, RENDER_GIT_COMMIT=commit)
    calls: list[object] = []
    generate = example.model.generate

    def counted(request: Any) -> Any:
        calls.append(request)
        return generate(request)

    monkeypatch.setattr(example.model, "generate", counted)
    asgi = example.app.asgi()
    status, body, _ = call(asgi, "GET", "/health")
    assert (status, body) == (200, {"status": "ok", "version": commit}) and calls == []
    assert guarded(asgi, None)[0] == 401 and guarded(asgi, "Bearer nope")[0] == 401
    assert calls == []
    status, body, _, _ = guarded(asgi, f"Bearer {TOKEN}")
    assert (status, body["output"]) == (200, {"answer": example.FAKE_ANSWER})
    assert len(calls) == 1


def test_the_example_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="QA_TOKEN"):
        load_example(monkeypatch).app.asgi()
    with pytest.raises(ConfigError, match="GROQ_MODEL"):
        load_example(monkeypatch, QA_PROVIDER="groq", GROQ_API_KEY="fake")
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        load_example(monkeypatch, QA_PROVIDER="groq", GROQ_MODEL="m")
    with pytest.raises(ConfigError, match="QA_PROVIDER"):
        load_example(monkeypatch, QA_PROVIDER="other")


def test_the_server_command_refuses_to_start_without_the_token() -> None:
    environment = {k: v for k, v in os.environ.items() if k not in ("QA_TOKEN", "QA_PROVIDER")}
    done = subprocess.run(
        [sys.executable, "-m", "kernvix.cli", "run", "qa_service:app", "--port", "8000"],
        cwd=EXAMPLE,
        env={**environment, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 2 and "QA_TOKEN" in done.stderr and "Traceback" not in done.stderr
