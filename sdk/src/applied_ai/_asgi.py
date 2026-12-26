"""The HTTP adapter: two routes and the lifespan protocol, written against ASGI directly."""

import json
import logging
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from uuid import uuid4

from applied_ai.errors import HandlerTimeout
from applied_ai.runtime import App, _InvalidOutput, _parse_json

type Message = MutableMapping[str, Any]
type Receive = Callable[[], Awaitable[Message]]
type Send = Callable[[Message], Awaitable[None]]

_logger = logging.getLogger("applied_ai.http")


async def _reply(send: Send, status: int, body: dict[str, Any], allow: str | None = None) -> None:
    content = json.dumps(body, allow_nan=False).encode("ascii")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(content)).encode("ascii")),
    ]
    if allow is not None:
        headers.append((b"allow", allow.encode("ascii")))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": content})


async def _lifespan(app: App, receive: Receive, send: Send) -> None:
    while True:
        phase = (await receive())["type"].removeprefix("lifespan.")
        try:
            await (app.startup() if phase == "startup" else app.shutdown())
        except Exception as error:
            failure = f"{phase} hook raised {type(error).__name__}"
            _logger.error(failure)
            await send({"type": f"lifespan.{phase}.failed", "message": failure})
            return
        await send({"type": f"lifespan.{phase}.complete"})
        if phase == "shutdown":
            return


def asgi_app(
    app: App, *, timeout_s: float, max_body_bytes: int
) -> Callable[[Message, Receive, Send], Awaitable[None]]:
    async def invoke(scope: Message, receive: Receive, send: Send) -> None:
        run_id = uuid4().hex

        async def fail(status: int, category: str) -> None:
            await _reply(send, status, {"run_id": run_id, "error": category})

        headers = dict(scope["headers"])
        # A content-type rule, not authentication and no guarantee against browser requests.
        media = headers.get(b"content-type", b"").split(b";")[0].strip().lower()
        if media != b"application/json":
            return await fail(415, "unsupported_media_type")
        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and int(declared) > max_body_bytes:
            return await fail(413, "body_too_large")
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if len(body) > max_body_bytes:  # the declared length may be absent or wrong
                return await fail(413, "body_too_large")
            if not message.get("more_body"):
                break
        try:
            payload = _parse_json(bytes(body))
        except ValueError:
            return await fail(400, "invalid_json")
        try:
            result = await app._ainvoke(payload, run_id, timeout_s)
        except HandlerTimeout:
            _logger.warning("request timed out", extra={"run_id": run_id})
            return await fail(504, "timeout")
        except _InvalidOutput:
            return await fail(500, "invalid_output")
        except Exception:  # the runtime has logged the type; the client learns the category
            return await fail(500, "handler_error")
        await _reply(send, 200, result.to_dict())

    async def asgi(scope: Message, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await _lifespan(app, receive, send)
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close"})
            return
        path, root = scope["path"], scope.get("root_path", "").rstrip("/")
        if root and path.startswith(f"{root}/"):  # mounted, or behind a path prefix
            path = path.removeprefix(root)
        route = {"/health": "GET", "/invoke": "POST"}.get(path)
        if route is None:
            return await _reply(send, 404, {"run_id": uuid4().hex, "error": "not_found"})
        if scope["method"] != route:
            error = {"run_id": uuid4().hex, "error": "method_not_allowed"}
            return await _reply(send, 405, error, allow=route)
        if path == "/health":
            return await _reply(send, 200, {"status": "ok", "version": app.version})
        await invoke(scope, receive, send)

    return asgi
