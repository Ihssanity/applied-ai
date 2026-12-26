"""The ASGI adapter, driven in process, and mounted inside a host application."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import pytest

from kernvix import App, current_run


async def request(
    asgi: Any,
    method: str,
    path: str,
    body: bytes | Sequence[bytes] = b"",
    *,
    content_type: str | None = "application/json",
    declared: int | None = None,
    root_path: str = "",
) -> tuple[int, dict[str, Any], dict[bytes, bytes]]:
    chunks = [body] if isinstance(body, bytes) else list(body)
    headers = [] if content_type is None else [(b"content-type", content_type.encode())]
    if declared is not None:
        headers.append((b"content-length", str(declared).encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": root_path,
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 2),
    }
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        chunk = chunks.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

    async def send(message: Any) -> None:
        sent.append(message)

    await asgi(scope, receive, send)
    start, content = sent
    return start["status"], json.loads(content["body"]), dict(start["headers"])


def call(asgi: Any, method: str, path: str, *args: Any, **options: Any) -> Any:
    return asyncio.run(request(asgi, method, path, *args, **options))


def triage(payload: dict[str, Any]) -> dict[str, Any]:
    return {"status": "ready" if payload.get("attachment") else "incomplete"}


def app(handler: Any = triage, **options: Any) -> App:
    return App(handler, name="triage", version="0.1.0", **options)


def test_invoke_answers_with_the_same_output_as_in_process() -> None:
    service = app()
    status, body, headers = call(service.asgi(), "POST", "/invoke", b'{"attachment": null}')
    assert status == 200
    assert body["output"] == service.invoke({"attachment": None}).output
    assert set(body) == {"run_id", "output", "latency_ms", "usage"} and body["usage"] is None
    assert headers[b"content-type"] == b"application/json"


def test_health_reports_without_calling_the_handler() -> None:
    def handler(payload: object) -> None:
        raise AssertionError("health must not run the handler")

    status, body, _ = call(app(handler).asgi(), "GET", "/health", content_type=None)
    assert (status, body) == (200, {"status": "ok", "version": "0.1.0"})


@pytest.mark.parametrize(
    ("method", "path", "status", "error", "allow"),
    [
        ("GET", "/", 404, "not_found", None),
        ("GET", "/invoke/", 404, "not_found", None),
        ("GET", "/invoke", 405, "method_not_allowed", b"POST"),
        ("OPTIONS", "/invoke", 405, "method_not_allowed", b"POST"),
        ("POST", "/health", 405, "method_not_allowed", b"GET"),
    ],
)
def test_other_routes_and_methods(
    method: str, path: str, status: int, error: str, allow: bytes | None
) -> None:
    got, body, headers = call(app().asgi(), method, path)
    assert (got, body["error"], headers.get(b"allow")) == (status, error, allow)
    assert body["run_id"]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"\xff",
        b"NaN",
        b"1e999",
        b'{"a": 1, "a": 2}',
        b"[" * 100_000,
        b"1" * 10_000,
        b"{} {}",
    ],
    ids=["empty", "cut", "utf8", "nan", "huge", "duplicate", "deep", "digits", "two"],
)
def test_malformed_input_is_a_400_that_quotes_nothing(body: bytes) -> None:
    calls: list[object] = []
    status, reply, _ = call(app(calls.append).asgi(), "POST", "/invoke", body)
    assert (status, reply["error"]) == (400, "invalid_json")
    assert set(reply) == {"run_id", "error"} and calls == []


@pytest.mark.parametrize("kind", [None, "text/plain", "application/x-www-form-urlencoded"])
def test_only_json_content_is_accepted(kind: str | None) -> None:
    calls: list[object] = []
    status, reply, _ = call(app(calls.append).asgi(), "POST", "/invoke", b"{}", content_type=kind)
    assert (status, reply["error"], calls) == (415, "unsupported_media_type", [])
    status, _, _ = call(
        app().asgi(), "POST", "/invoke", b"{}", content_type="Application/JSON; charset=utf-8"
    )
    assert status == 200


@pytest.mark.parametrize(
    ("chunks", "declared"),
    [([b'"123456789"'], None), ([b'"1234', b'56789"'], None), ([b'"123456789"'], 3)],
    ids=["whole", "in-parts", "length-lies"],
)
def test_the_body_limit_holds_while_reading(chunks: list[bytes], declared: int | None) -> None:
    calls: list[object] = []
    asgi = app(calls.append).asgi(max_body_bytes=8)
    status, reply, _ = call(asgi, "POST", "/invoke", chunks, declared=declared)
    assert (status, reply["error"], calls) == (413, "body_too_large", [])


def test_a_declared_length_over_the_limit_is_refused_unread() -> None:
    status, reply, _ = call(app().asgi(max_body_bytes=8), "POST", "/invoke", [], declared=9)
    assert (status, reply["error"]) == (413, "body_too_large")


def test_a_client_that_leaves_is_not_served() -> None:
    calls: list[object] = []
    sent: list[object] = []

    async def scenario() -> None:
        async def receive() -> dict[str, Any]:
            return {"type": "http.disconnect"}

        async def send(message: object) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/invoke",
            "headers": [(b"content-type", b"application/json")],
        }
        await app(calls.append).asgi()(scope, receive, send)

    asyncio.run(scenario())
    assert calls == sent == []


def fail(payload: object) -> None:
    raise ValueError("sk-secret-in-message")


def unserialisable(payload: object) -> object:
    return {"sk-secret": object()}


@pytest.mark.parametrize(
    ("handler", "category"),
    [(fail, "handler_error"), (unserialisable, "invalid_output")],
)
def test_failures_are_reduced_to_a_category(handler: Any, category: str) -> None:
    status, reply, _ = call(app(handler).asgi(), "POST", "/invoke", b"1")
    assert status == 500
    assert set(reply) == {"run_id", "error"} and reply["error"] == category


def test_a_slow_thread_gets_504_and_still_finishes() -> None:
    release, finished = threading.Event(), threading.Event()

    def slow(payload: object) -> None:
        release.wait(10)
        finished.set()  # the side effect happens although the client was told 504

    async def scenario() -> tuple[int, dict[str, Any]]:
        status, body, _ = await request(
            app(slow, http_timeout_s=0.05).asgi(), "POST", "/invoke", b"1"
        )
        assert not finished.is_set()
        release.set()
        return status, body

    status, body = asyncio.run(scenario())
    assert (status, body["error"]) == (504, "timeout")
    assert finished.wait(10)


def test_a_slow_async_handler_is_cancelled() -> None:
    cancelled = []

    async def slow(payload: object) -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    started = time.perf_counter()
    status, reply, _ = call(app(slow, http_timeout_s=0.05).asgi(), "POST", "/invoke", b"1")
    assert (status, reply["error"], cancelled) == (504, "timeout", [True])
    assert time.perf_counter() - started < 10


def test_health_answers_while_a_thread_is_busy() -> None:
    release = threading.Event()

    def slow(payload: object) -> str:
        release.wait(10)
        return "done"

    async def scenario() -> None:
        asgi = app(slow).asgi()
        busy = asyncio.create_task(request(asgi, "POST", "/invoke", b"1"))
        status, _, _ = await request(asgi, "GET", "/health")
        assert status == 200 and not busy.done()
        release.set()
        assert (await busy)[1]["output"] == "done"

    asyncio.run(scenario())


def test_concurrent_requests_report_their_own_usage() -> None:
    async def handler(number: int) -> int:
        run = current_run()
        assert run is not None
        await asyncio.sleep(0.01 * (3 - number))
        run.add_usage(input_tokens=number)
        return number

    async def scenario() -> list[tuple[int, dict[str, Any], dict[bytes, bytes]]]:
        asgi = app(handler).asgi()
        return await asyncio.gather(
            *(request(asgi, "POST", "/invoke", str(n).encode()) for n in range(3))
        )

    for number, (_, body, _) in enumerate(asyncio.run(scenario())):
        assert (body["output"], body["usage"]["input_tokens"]) == (number, number)


def test_the_timeout_comes_from_the_environment_unless_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(payload: object) -> None:
        await asyncio.sleep(0.2)

    monkeypatch.setenv("KERNVIX_TIMEOUT_SECONDS", "0.02")
    assert call(app(slow).asgi(), "POST", "/invoke", b"1")[0] == 504
    assert call(app(slow, http_timeout_s=30).asgi(), "POST", "/invoke", b"1")[0] == 200


async def lifespan(asgi: Any, *phases: str) -> list[dict[str, Any]]:
    inbox = [{"type": f"lifespan.{phase}"} for phase in phases]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return inbox.pop(0)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await asgi({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
    return sent


def test_lifespan_runs_the_hooks() -> None:
    calls = []
    service = app(
        on_startup=lambda: calls.append("start"), on_shutdown=lambda: calls.append("stop")
    )
    sent = asyncio.run(lifespan(service.asgi(), "startup", "shutdown"))
    assert calls == ["start", "stop"]
    assert [m["type"] for m in sent] == [
        "lifespan.startup.complete",
        "lifespan.shutdown.complete",
    ]


def test_a_failing_hook_fails_the_lifespan_without_its_message() -> None:
    def broken() -> None:
        raise RuntimeError("sk-secret-in-message")

    [sent] = asyncio.run(lifespan(app(on_startup=broken).asgi(), "startup"))
    assert sent == {
        "type": "lifespan.startup.failed",
        "message": "startup hook raised RuntimeError",
    }


def test_a_websocket_is_closed() -> None:
    sent: list[object] = []

    async def scenario() -> None:
        async def receive() -> dict[str, Any]:
            return {"type": "websocket.connect"}

        async def send(message: object) -> None:
            sent.append(message)

        await app().asgi()({"type": "websocket", "path": "/invoke"}, receive, send)

    asyncio.run(scenario())
    assert sent == [{"type": "websocket.close"}]


def test_a_path_prefix_is_stripped_only_when_it_is_there() -> None:
    asgi = app().asgi()
    assert call(asgi, "GET", "/api/health", root_path="/api")[0] == 200
    assert call(asgi, "GET", "/health", root_path="/api")[0] == 200
    assert call(asgi, "GET", "/apihealth", root_path="/api")[0] == 404


def test_mounted_in_fastapi_the_host_runs_the_hooks() -> None:
    fastapi = pytest.importorskip("fastapi")
    calls = []
    ai = app(on_startup=lambda: calls.append("start"), on_shutdown=lambda: calls.append("stop"))
    asyncio.run(lifespan(unmanaged := fastapi.FastAPI(), "startup", "shutdown"))
    unmanaged.mount("/ai", ai.asgi())
    asyncio.run(lifespan(unmanaged, "startup", "shutdown"))
    assert calls == []  # a mounted application's lifespan is not run for it

    @asynccontextmanager
    async def run_hooks(host: object) -> AsyncIterator[None]:
        await ai.startup()
        yield
        await ai.shutdown()

    api = fastapi.FastAPI(lifespan=run_hooks)
    api.mount("/ai", ai.asgi())
    asyncio.run(lifespan(api, "startup", "shutdown"))
    assert calls == ["start", "stop"]
    status, body, _ = call(api, "POST", "/ai/invoke", b'{"attachment": "a.pdf"}')
    assert (status, body["output"]) == (200, {"status": "ready"})
    assert call(api, "GET", "/ai/health")[0] == 200
