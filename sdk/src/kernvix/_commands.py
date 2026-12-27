"""``kernvix run``, ``doctor`` and ``deploy``."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import importlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from importlib.metadata import version
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from kernvix import __version__, _asgi, _logging
from kernvix.config import Config, load_config
from kernvix.errors import ConfigError, _printable
from kernvix.runtime import MAX_BODY_BYTES, App, _InvalidOutput, _parse_json


def _load_app(target: str) -> App:
    module_name, _, attribute = target.partition(":")
    if not module_name or not attribute:
        raise ConfigError("MODULE:APP must name a module and an App in it, such as service:app")
    sys.path.insert(0, os.getcwd())  # an installed script does not look in the current folder
    try:
        module = importlib.import_module(module_name)
        app = getattr(module, attribute, None)  # a module __getattr__ is application code too
    except KeyboardInterrupt:
        raise KeyboardInterrupt from None  # still an interrupt, without what it was given
    except BaseException as error:
        # An application's messages, and the names it imports, can hold its secrets. Only the
        # SDK's own fixed text and parts of the module the user typed are repeated.
        reason = f"it raised {type(error).__name__}"
        if isinstance(error, ConfigError) and error._sdk_message:
            reason = error._sdk_message
        elif isinstance(error, ModuleNotFoundError) and error.name:
            if f"{module_name}.".startswith(f"{error.name}."):
                reason = f"no module named {error.name}"
            else:
                reason += " (a module it imports is not installed)"
        raise ConfigError(f"cannot import {module_name}: {reason}") from None
    if not isinstance(app, App):
        raise ConfigError(f"{target} is not a kernvix App")
    return app


def _once(app: App, path: str) -> int:
    try:
        payload = _parse_json(Path(path).read_bytes().removeprefix(codecs.BOM_UTF8))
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
            "serving needs the serve extra: install your wheel or source folder again with "
            "[serve], such as pip install './sdk[serve]'"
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
    print(f"kernvix {__version__}, pydantic {version('pydantic')}: ok")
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


@contextlib.contextmanager
def _record_file(out: str | None) -> Iterator[Callable[[str], None]]:
    """A new file for the record, or nothing when ``out`` is None.

    Only a file that did not exist is written, so no file, link or hard link is ever changed. No
    folder on the way to it may be a symbolic link or a junction; one swapped in while this runs
    is not guarded against. The file is removed again if nothing gets written to it.
    """
    if out is None:
        yield lambda body: None
        return
    target = Path(out)
    refusal = ConfigError(
        _printable(
            f"--out {out}: must be a new file in an existing folder, reached without a link; "
            "nothing was changed"
        )
    )
    try:
        # lexists first: Windows would create the target of a dangling link.
        above = target.absolute().parents  # keeps "..", so a link before it is still seen
        if os.path.lexists(target) or any(p.is_symlink() or os.path.isjunction(p) for p in above):
            raise refusal
        handle = open(target, "x", encoding="utf-8", newline="\n")  # noqa: SIM115 - closed below
    except (OSError, ValueError):
        raise refusal from None
    written = False

    def write(body: str) -> None:
        nonlocal written
        try:
            handle.write(body + "\n")
            handle.flush()
        except OSError:
            raise ConfigError(_printable(f"--out {out}: cannot be written")) from None
        written = True

    try:
        yield write
    finally:
        mine = os.fstat(handle.fileno())
        with contextlib.suppress(OSError):
            handle.close()
        if not written:
            with contextlib.suppress(OSError):
                if os.path.samestat(mine, os.lstat(target)):
                    target.unlink()


def deploy_up(
    target: str,
    *,
    service: str | None,
    commit: str | None,
    apply: bool,
    no_payment_method: bool,
    out: str | None,
) -> int:
    """0 a dry run or a verified deploy, 1 a deploy that is not verified."""
    from kernvix import deployment

    with contextlib.redirect_stdout(sys.stderr):
        app = _load_app(target)
    if app.http_token_env is None:  # a free web service is public
        raise ConfigError(f"{target}: a deployment needs App(http_token_env=...)")
    record = deployment.plan(service or "<service-id>", deployment.local_revision(commit))
    if record.local.uncommitted_changes:
        print("warning: uncommitted changes are not part of the commit", file=sys.stderr)
    if not record.local.on_remote_tracking_branch:
        print("warning: no remote-tracking branch contains the commit", file=sys.stderr)
    return _report(
        record,
        out,
        apply,
        lambda: deployment.deploy(
            record,
            api_key=os.environ.get("RENDER_API_KEY", ""),
            no_payment_method=no_payment_method,
        ),
        "deployed and verified",
        "nothing is deployed",
    )


class _Record(Protocol):
    @property
    def verified(self) -> bool: ...

    def to_dict(self) -> dict[str, Any]: ...


def _report(
    planned: _Record,
    out: str | None,
    apply: bool,
    act: Callable[[], _Record],
    done: str,
    untouched: str,
) -> int:
    """Print and save the plan, or what applying it gave. 0 for a plan or a verified change."""
    record = planned
    with _record_file(out) as write:  # reserved before anything is sent
        if apply:
            record = act()
        body = json.dumps(record.to_dict(), indent=2, allow_nan=False)
        try:
            write(body)  # saved first: printing fails when stdout is closed
        finally:
            print(body)  # and still shown when saving fails
        if not apply:
            print(f"DRY RUN: nothing was sent and {untouched}", file=sys.stderr)
        elif record.verified:
            print(done, file=sys.stderr)
        else:
            print("NOT VERIFIED: check the record and the Render dashboard", file=sys.stderr)
    return 0 if not apply or record.verified else 1


def deploy_rollback(
    *,
    service: str,
    repository: str,
    deploy_id: str,
    commit: str,
    apply: bool,
    no_payment_method: bool,
    out: str | None,
) -> int:
    from kernvix import deployment
    from kernvix.deployment import _recovery

    planned = _recovery.plan_rollback(service, repository, deploy_id, commit)
    deployment.local_revision(commit)  # the commit must be one this clone knows
    return _report(
        planned,
        out,
        apply,
        lambda: _recovery.rollback(
            planned,
            api_key=os.environ.get("RENDER_API_KEY", ""),
            no_payment_method=no_payment_method,
        ),
        "rolled back and verified",
        "nothing is rolled back",
    )


def deploy_down(
    *,
    service: str,
    name: str,
    repository: str,
    confirm: str | None,
    apply: bool,
    out: str | None,
) -> int:
    from kernvix.deployment import _recovery

    planned = _recovery.plan_down(service, name, repository)
    return _report(
        planned,
        out,
        apply,
        lambda: _recovery.down(
            planned, api_key=os.environ.get("RENDER_API_KEY", ""), confirm=confirm
        ),
        "deleted and verified as gone",
        "nothing is deleted",
    )
