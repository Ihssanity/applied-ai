"""``applied-ai run`` and ``doctor``, import boundaries, and the same output on every path."""

import json
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from applied_ai.cli import main

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
PROCUREMENT = EXAMPLES / "procurement"
REQUESTS = {
    "missing-quote": {"request_id": "REQ-002", "status": "Missing required quote"},
    "with-quote": {"request_id": "REQ-001", "status": "Ready for review"},
}
SERVICE = """
from applied_ai import App

def handle(payload):
    print("handler chatter")
    if payload == "fail":
        raise KeyError("sk-secret-in-message")
    if payload == "bad":
        return object()
    return {"got": payload}

app = App(handle, name="scratch", version="1")
not_an_app = 3
"""


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PORT", "APPLIED_AI_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    for name in ("APPLIED_AI_LOG_LEVEL", "APPLIED_AI_LOG_FORMAT"):
        monkeypatch.delenv(name, raising=False)


def command(*args: object, cwd: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "applied_ai.cli", *map(str, args)],
        cwd=cwd,
        env={**os.environ, **environment},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )


def service(directory: Path, payload: object) -> Path:
    (directory / "scratch.py").write_text(SERVICE, encoding="utf-8")
    path = directory / "input.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_one_shot_prints_one_json_result(tmp_path: Path) -> None:
    path = service(tmp_path, {"note": "private payload"})
    done = command("run", "scratch:app", "--input", path, cwd=tmp_path)
    assert done.returncode == 0
    assert json.loads(done.stdout)["output"] == {"got": {"note": "private payload"}}
    assert "handler chatter" in done.stderr  # kept away from the JSON
    assert "outcome=ok" in done.stderr and "private" not in done.stderr


def test_json_logs_on_request(tmp_path: Path) -> None:
    path = service(tmp_path, 1)
    done = command(
        "run", "scratch:app", "--input", path, cwd=tmp_path, APPLIED_AI_LOG_FORMAT="json"
    )
    [record] = [line for line in done.stderr.splitlines() if line.startswith("{")]
    assert json.loads(record)["run_id"] == json.loads(done.stdout)["run_id"]


@pytest.mark.parametrize(
    ("payload", "category"),
    [("fail", "handler_error (KeyError)"), ("bad", "invalid_output")],
)
def test_a_failing_handler_exits_1_without_its_message(
    payload: str, category: str, tmp_path: Path
) -> None:
    done = command("run", "scratch:app", "--input", service(tmp_path, payload), cwd=tmp_path)
    assert (done.returncode, done.stdout) == (1, "")
    assert category in done.stderr
    assert "sk-secret" not in done.stderr and "Traceback" not in done.stderr


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("scratch", "MODULE:APP"),
        ("absent:app", "no module named absent"),
        ("scratch:missing", "not an applied_ai App"),
        ("scratch:not_an_app", "not an applied_ai App"),
        ("explodes:app", "it raised RuntimeError"),
    ],
)
def test_a_target_that_cannot_be_used_exits_2(target: str, message: str, tmp_path: Path) -> None:
    path = service(tmp_path, 1)
    (tmp_path / "explodes.py").write_text("raise RuntimeError('sk-secret')", encoding="utf-8")
    done = command("run", target, "--input", path, cwd=tmp_path)
    assert done.returncode == 2
    assert message in done.stderr and "sk-secret" not in done.stderr


@pytest.mark.parametrize("content", ["{", "NaN", ""])
def test_bad_input_and_configuration_exit_2(content: str, tmp_path: Path) -> None:
    path = service(tmp_path, 1)
    bad = command("run", "scratch:app", "--port", "0", cwd=tmp_path)
    assert bad.returncode == 2 and "--port" in bad.stderr
    bad = command("run", "scratch:app", "--input", path, cwd=tmp_path, PORT="sk-secret")
    assert bad.returncode == 2 and "PORT" in bad.stderr and "sk-secret" not in bad.stderr
    path.write_text(content, encoding="utf-8")
    bad = command("run", "scratch:app", "--input", path, cwd=tmp_path)
    assert (bad.returncode, bad.stdout) == (2, "") and "--input" in bad.stderr
    both = command("run", "scratch:app", "--input", path, "--port", "1", cwd=tmp_path)
    assert both.returncode == 2


def test_serving_without_the_extra_exits_2_but_one_shot_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = service(tmp_path, 1)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(sys.modules, "uvicorn", None)  # as if it were not installed
    monkeypatch.delitem(sys.modules, "scratch", raising=False)
    assert main(["run", "scratch:app", "--port", "8123"]) == 2
    assert "applied-ai[serve]" in capsys.readouterr().err
    assert main(["run", "scratch:app", "--input", str(path)]) == 0


def test_a_port_in_use_exits_2(tmp_path: Path) -> None:
    pytest.importorskip("uvicorn")
    service(tmp_path, 1)
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        done = command("run", "scratch:app", "--port", taken.getsockname()[1], cwd=tmp_path)
    assert done.returncode == 2 and "cannot listen" in done.stderr


def test_doctor_is_offline_and_names_what_is_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    def no_subprocess(*args: object, **kwargs: object) -> None:
        raise AssertionError("doctor without --target runs no tool")

    monkeypatch.setattr(subprocess, "run", no_subprocess)
    assert main(["doctor"]) == 0
    assert "configuration: ok (port 8000" in capsys.readouterr().out
    monkeypatch.setenv("APPLIED_AI_TIMEOUT_SECONDS", "sk-secret")
    assert main(["doctor"]) == 2
    out = capsys.readouterr().out
    assert "APPLIED_AI_TIMEOUT_SECONDS" in out and "sk-secret" not in out


@pytest.mark.parametrize(
    ("found", "code", "status", "message"),
    [
        (None, 0, 1, "not on PATH"),
        ("docker", 1, 1, "does not answer"),
        ("docker", 0, 0, "docker engine 29.0.0: ok"),
    ],
)
def test_doctor_checks_docker_only_when_asked(
    found: str | None,
    code: int,
    status: int,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: found)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, code, "29.0.0\n", "sk-secret"),
    )
    assert main(["doctor", "--target", "docker"]) == status
    out = capsys.readouterr().out
    assert message in out and "sk-secret" not in out


# Import boundaries


def modules_after(statement: str, cwd: Path) -> set[str]:
    script = f"import sys; {statement}; print(*sys.modules, sep=chr(10), file=sys.stderr)"
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=cwd, capture_output=True, text=True, check=True
    )
    return set(done.stderr.split())


RUNTIME = {"applied_ai.runtime", "applied_ai.config", "applied_ai._asgi", "applied_ai._commands"}
SERVERS = {"fastapi", "starlette", "uvicorn", "httpx"}


def test_evaluation_and_providers_load_no_runtime(tmp_path: Path) -> None:
    for statement in ("import applied_ai.evaluation", "import applied_ai.providers"):
        assert not modules_after(statement, tmp_path) & (RUNTIME | SERVERS)


def test_the_runtime_needs_neither_pydantic_nor_a_server(tmp_path: Path) -> None:
    loaded = modules_after("from applied_ai import App, current_run", tmp_path)
    assert "applied_ai.runtime" in loaded
    assert not loaded & (SERVERS | {"pydantic", "applied_ai.providers", "applied_ai.evaluation"})


def test_one_shot_loads_no_server_or_evaluator(tmp_path: Path) -> None:
    path = service(tmp_path, 1)
    loaded = modules_after(
        "from applied_ai.cli import main; "
        f"assert main(['run', 'scratch:app', '--input', {str(path)!r}]) == 0",
        tmp_path,
    )
    assert not loaded & (SERVERS | {"pydantic", "applied_ai.evaluation"})


# One handler, the same output


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


CLIENT = """
import json, sys, time, urllib.error, urllib.request
base = sys.argv[1]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(200):
    try:
        health = json.load(opener.open(base + "/health", timeout=5))
        break
    except OSError:
        time.sleep(0.05)
answers = {"health": health}
for name, path in json.loads(sys.argv[2]).items():
    request = urllib.request.Request(
        base + "/invoke", data=open(path, "rb").read(),
        headers={"content-type": "application/json"},
    )
    answers[name] = json.load(opener.open(request, timeout=10))
large = urllib.request.Request(
    base + "/invoke", data=b"[" + b" " * (1024 * 1024) + b"]",
    headers={"content-type": "application/json"},
)
try:
    opener.open(large, timeout=10)
except urllib.error.HTTPError as error:
    answers["large"] = error.code
except OSError:
    answers["large"] = 413  # the server answered and closed while we were still sending
print(json.dumps(answers))
"""


@contextmanager
def serving(cwd: Path, port: int) -> Iterator[subprocess.Popen[str]]:
    process = subprocess.Popen(
        [sys.executable, "-m", "applied_ai.cli", "run", "service:app", "--port", str(port)],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process
    finally:
        process.terminate()
        process.wait(30)


def over_http(paths: dict[str, str]) -> tuple[dict[str, Any], str, str]:
    port = free_port()
    with serving(PROCUREMENT, port) as server:
        client = subprocess.run(
            [sys.executable, "-c", CLIENT, f"http://127.0.0.1:{port}", json.dumps(paths)],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    out, err = server.communicate()
    return json.loads(client.stdout), out, err


def test_the_same_output_in_process_from_the_cli_and_over_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("uvicorn")
    monkeypatch.setattr(sys, "path", [str(PROCUREMENT), *sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    from service import app

    paths = {name: str(PROCUREMENT / "requests" / f"{name}.json") for name in REQUESTS}
    answers, out, err = over_http(paths)
    assert answers["health"] == {"status": "ok", "version": "0.1.0"}
    assert answers["large"] == 413
    for name, expected in REQUESTS.items():
        payload = json.loads(Path(paths[name]).read_bytes())
        done = command("run", "service:app", "--input", paths[name], cwd=PROCUREMENT)
        assert app.invoke(payload).output == expected
        assert json.loads(done.stdout)["output"] == expected
        assert answers[name]["output"] == expected
    assert out == ""
    assert "starting procurement-intake 0.1.0" in err and "outcome=ok" in err
    assert "REQ-00" not in err and "quote" not in err.replace("procurement", "")


def test_the_second_example_runs_offline() -> None:
    desk = EXAMPLES / "library-desk"
    done = command("run", "desk:app", "--input", "question.json", cwd=desk)
    body = json.loads(done.stdout)
    assert body["output"] == {"answer": "A standard loan is 21 days."}
    assert body["usage"] == {
        "input_tokens": None,
        "output_tokens": None,
        "cost_usd": None,
        "models": ["fake"],
    }


HOOKS = """
from applied_ai import App

def broken():
    raise RuntimeError("sk-secret-in-message")

starts = App(len, name="starts", version="1", on_startup=broken)
stops = App(len, name="stops", version="1", on_shutdown=broken)
"""


@pytest.mark.parametrize(
    ("target", "category"), [("starts", "startup_error"), ("stops", "shutdown_error")]
)
def test_a_failing_hook_is_named_for_one_shot(target: str, category: str, tmp_path: Path) -> None:
    (tmp_path / "hooks.py").write_text(HOOKS, encoding="utf-8")
    (tmp_path / "input.json").write_text("[]", encoding="utf-8")
    done = command("run", f"hooks:{target}", "--input", "input.json", cwd=tmp_path)
    assert (done.returncode, done.stdout) == (1, "")
    assert f"{category} (RuntimeError)" in done.stderr and "sk-secret" not in done.stderr


def test_a_server_that_cannot_start_exits_1(tmp_path: Path) -> None:
    pytest.importorskip("uvicorn")
    (tmp_path / "hooks.py").write_text(HOOKS, encoding="utf-8")
    done = command("run", "hooks:starts", "--port", free_port(), cwd=tmp_path)
    assert done.returncode == 1
    assert "startup hook raised RuntimeError" in done.stderr and "sk-secret" not in done.stderr
