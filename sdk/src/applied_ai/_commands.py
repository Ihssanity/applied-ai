"""``applied-ai run`` and ``applied-ai doctor``."""

import asyncio
import contextlib
import importlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from applied_ai import _asgi, _logging
from applied_ai.config import Config, load_config
from applied_ai.errors import ConfigError, _printable
from applied_ai.runtime import MAX_BODY_BYTES, App, _InvalidOutput, _parse_json


def _load_app(target: str) -> App:
    module_name, _, attribute = target.partition(":")
    if not module_name or not attribute:
        raise ConfigError("MODULE:APP must name a module and an App in it, such as service:app")
    sys.path.insert(0, os.getcwd())  # an installed script does not look in the current folder
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        raise ConfigError(f"cannot import {module_name}: no module named {error.name}") from None
    except Exception as error:
        kind = type(error).__name__
        raise ConfigError(f"cannot import {module_name}: it raised {kind}") from None
    app = getattr(module, attribute, None)
    if not isinstance(app, App):
        raise ConfigError(f"{target} is not an applied_ai App")
    return app


def _once(app: App, path: str) -> int:
    try:
        payload = _parse_json(Path(path).read_bytes())
    except (OSError, ValueError):
        raise ConfigError(f"--input {path}: cannot be read as one JSON value") from None
    run_id = uuid4().hex
    stage = "startup_error"

    async def call() -> str:
        nonlocal stage
        await app.startup()
        try:
            stage = "handler_error"
            result = await app._ainvoke(payload, run_id)
            body = json.dumps(result.to_dict(), allow_nan=False)
            stage = "shutdown_error"  # reached only when the call worked
            return body
        finally:
            await app.shutdown()

    try:
        with contextlib.redirect_stdout(sys.stderr):  # keep stdout for the result alone
            result = asyncio.run(call())
    except Exception as error:
        category = "invalid_output" if isinstance(error, _InvalidOutput) else stage
        print(f"error: {category} ({type(error).__name__}), run_id {run_id}", file=sys.stderr)
        return 1
    print(result)
    return 0


def _serve(app: App, config: Config, host: str) -> int:
    try:
        import uvicorn
    except ImportError:
        raise ConfigError(
            "serving needs the serve extra: pip install 'applied-ai[serve]'"
        ) from None
    where = f"http://{host}:{config.port}"
    asgi = _asgi.asgi_app(app, timeout_s=config.timeout_s, max_body_bytes=MAX_BODY_BYTES)
    startup_failed = False

    async def watched(scope: _asgi.Message, receive: _asgi.Receive, send: _asgi.Send) -> None:
        async def note(message: _asgi.Message) -> None:
            nonlocal startup_failed
            startup_failed = startup_failed or message["type"] == "lifespan.startup.failed"
            await send(message)

        await asgi(scope, receive, note)

    server = uvicorn.Server(
        uvicorn.Config(
            watched,
            host=host,
            port=config.port,
            log_config=None,
            access_log=False,  # request lines can carry secrets in their query string
            lifespan="on",
        )
    )
    print(_printable(f"starting {app.name} {app.version} on {where}"), file=sys.stderr, flush=True)
    try:
        server.run()
    except SystemExit:  # uvicorn exits this way for a bad address and for a failed startup
        if not startup_failed:
            raise ConfigError(f"cannot listen on {where}") from None
    except KeyboardInterrupt:
        return 0
    if not server.started:
        print("error: the server did not start", file=sys.stderr)
        return 1
    return 0


def run(target: str, *, input_path: str | None, host: str, port: int | None) -> int:
    with contextlib.redirect_stdout(sys.stderr):
        app = _load_app(target)
    # Loaded once, after the App: what it or --port sets wins over lower, unused values.
    config = load_config({"port": port, "timeout_s": app.http_timeout_s})
    _logging.configure(config.log_level, config.log_format)
    if input_path is not None:
        return _once(app, input_path)
    return _serve(app, config, host)


def _engine_version(docker: str) -> str | None:
    try:
        done = subprocess.run(
            [docker, "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def doctor(target: str | None) -> int:
    """0 everything needed is there, 1 a tool is missing, 2 the configuration is invalid."""
    status = 0
    print(f"python {platform.python_version()}: ok")
    print(f"applied-ai {version('applied-ai')}, pydantic {version('pydantic')}: ok")
    try:
        config = load_config()
    except ConfigError as error:
        print(f"configuration: FAILED: {_printable(str(error))}")
        status = 2
    else:
        print(
            f"configuration: ok (port {config.port}, timeout {config.timeout_s:g} s, "
            f"log {config.log_level}/{config.log_format})"
        )
    served = importlib.util.find_spec("uvicorn") is not None
    extra = "installed" if served else "not installed (only run --port needs it)"
    print(f"serve extra: {extra}")
    if target == "docker":
        docker = shutil.which("docker")
        engine = None if docker is None else _engine_version(docker)
        if docker is None:
            print("docker: FAILED: the docker command is not on PATH")
        elif engine is None:
            print("docker: FAILED: the engine does not answer; is Docker running?")
        else:
            print(f"docker engine {_printable(engine)}: ok")
        status = status or int(engine is None)
    return status
