"""Cases found by the independent review of M6."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tomllib
import venv
import zipfile
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest

from kernvix import _commands
from kernvix.cli import main
from kernvix.errors import ConfigError

ROOT = Path(__file__).resolve().parents[2]
PROTECTED = ROOT / "examples" / "protected-qa"
SECRET = "gsk_synthetic_review_only"
VERSION = tomllib.loads((ROOT / "sdk" / "pyproject.toml").read_text("utf-8"))["project"]["version"]

# --- 1. what an application raises is not an SDK message ---


@pytest.fixture
def modules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    for name in ("leaky", "qa_service"):
        monkeypatch.delitem(sys.modules, name, raising=False)


def leaky(folder: Path, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    (folder / "leaky.py").write_text(source, encoding="utf-8")
    (folder / "in.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(folder)


COMMANDS = [
    ["run", "leaky:app", "--input", "in.json"],
    ["deploy", "up", "leaky:app"],
    ["doctor", "--target", "docker"],
]
RAISES = [
    f"from kernvix.errors import ConfigError\nraise ConfigError('GROQ_API_KEY={SECRET}')",
    f"from kernvix.errors import ConfigError as E\nclass Mine(E): pass\nraise Mine('{SECRET}')",
    f"raise ValueError('token {SECRET}')",
    f"raise ModuleNotFoundError('x', name='{SECRET}')",
    f"import importlib\nimportlib.import_module('plugin_{SECRET}')",
    f"raise SystemExit('{SECRET}')",
    f"def __getattr__(name): raise RuntimeError('{SECRET}')",
    f"import asyncio\nraise asyncio.CancelledError('{SECRET}')",
    f"raise BaseException('{SECRET}')",
]


@pytest.mark.parametrize("command", COMMANDS[:2], ids=["run", "deploy-up"])
@pytest.mark.parametrize(
    "source",
    RAISES,
    ids=[
        "ConfigError",
        "subclass",
        "ValueError",
        "ModuleNotFound",
        "dynamic-import",
        "SystemExit",
        "module-getattr",
        "CancelledError",
        "BaseException",
    ],
)
def test_nothing_an_application_raises_is_copied_to_the_output(
    command: list[str],
    source: str,
    modules: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    leaky(tmp_path, monkeypatch, source)
    assert main(command) == 2
    captured = capsys.readouterr()
    assert "cannot import leaky: " in captured.err
    assert SECRET not in captured.out + captured.err and "Traceback" not in captured.err


@pytest.mark.parametrize(
    ("source", "shown"),
    [
        (
            "from kernvix.providers import GroqProvider\nGroqProvider(model='', api_key='k')",
            "model: must name a Groq model",
        ),
        (
            f"from kernvix.providers import GroqProvider\n"
            f"GroqProvider(model='m', api_key='{SECRET} with spaces')",
            "api_key: must be a non-empty key without spaces",
        ),
        ("from kernvix import App\nApp(print, name='', version='1')", "name: must be"),
    ],
)
def test_the_sdks_own_setting_messages_are_still_shown(
    source: str,
    shown: str,
    modules: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    leaky(tmp_path, monkeypatch, source)
    assert main(COMMANDS[0]) == 2
    error = capsys.readouterr().err
    assert shown in error and SECRET not in error


@pytest.mark.parametrize(
    ("settings", "named"),
    [
        ({"QA_PROVIDER": SECRET}, ["QA_PROVIDER"]),
        ({"QA_PROVIDER": "groq"}, ["GROQ_MODEL", "GROQ_API_KEY"]),
        ({"QA_PROVIDER": "groq", "GROQ_MODEL": "m"}, ["GROQ_API_KEY"]),
        ({"QA_PROVIDER": "groq", "GROQ_API_KEY": SECRET}, ["GROQ_MODEL"]),
        (
            {"QA_PROVIDER": "groq", "GROQ_MODEL": "m", "GROQ_API_KEY": f"{SECRET} x"},
            ["api_key"],
        ),
    ],
)
@pytest.mark.parametrize("command", [["run", "--input", "request.json"], ["deploy", "up"]])
def test_the_protected_example_still_names_its_settings(
    command: list[str],
    settings: dict[str, str],
    named: list[str],
    modules: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in ("QA_PROVIDER", "GROQ_MODEL", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(PROTECTED)
    at = 2 if command[0] == "deploy" else 1
    assert main([*command[:at], "qa_service:app", *command[at:]]) == 2
    captured = capsys.readouterr()
    assert all(name in captured.err for name in named), captured.err
    assert SECRET not in captured.out + captured.err


def test_an_import_error_is_still_a_config_error(
    modules: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leaky(tmp_path, monkeypatch, f"raise KeyboardInterrupt('{SECRET}')")
    with pytest.raises(KeyboardInterrupt) as interrupted:
        _commands._load_app("leaky:app")
    assert interrupted.value.args == () and interrupted.value.__suppress_context__
    with pytest.raises(ConfigError, match="no module named absent"):
        _commands._load_app("absent:app")


# --- 2. and 3. the artifact smoke test ---


def smoke() -> Any:
    spec = spec_from_file_location("smoke_wheel", ROOT / ".github" / "scripts" / "smoke_wheel.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HOSTILE = {
    "QA_PROVIDER": "groq",
    "QA_TOKEN": "synthetic-token-0123456789",
    "GROQ_MODEL": "synthetic-model",
    "GROQ_API_KEY": SECRET,
    "RENDER_API_KEY": "rnd_synthetic",
    "OPENAI_API_KEY": "sk-synthetic",
    "ANTHROPIC_AUTH_TOKEN": "synthetic-auth",
    "GH_TOKEN": "synthetic-gh",
    "PYTHONPATH": str(ROOT / "sdk" / "src"),
    "KERNVIX_LOG_LEVEL": "loud",
    "KERNVIX_TIMEOUT_SECONDS": "-1",
    "PORT": "not-a-port",
}


def build(dist: Path, *, name: str = "kernvix", version: str = VERSION) -> None:
    """A minimal wheel and sdist under the expected file names."""
    dist.mkdir(exist_ok=True)
    metadata = f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nRequires-Python: >=3.12\n"
    info = f"kernvix-{VERSION}.dist-info"
    with zipfile.ZipFile(dist / f"kernvix-{VERSION}-py3-none-any.whl", "w") as wheel:
        for member in ("kernvix/py.typed", "kernvix/cli.py", f"{info}/licenses/LICENSE"):
            wheel.writestr(member, "")
        wheel.writestr(f"{info}/METADATA", metadata)
    with tarfile.open(dist / f"kernvix-{VERSION}.tar.gz", "w:gz") as sdist:
        entry = tarfile.TarInfo(f"kernvix-{VERSION}/PKG-INFO")
        entry.size = len(metadata.encode())
        sdist.addfile(entry, io.BytesIO(metadata.encode()))


class Reached(Exception):
    """The smoke test got as far as running a command."""


def intercept(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    seen: list[dict[str, str]] = []

    def run(*_: object, **options: Any) -> None:
        seen.append(options.get("env") or dict(os.environ))
        raise Reached

    monkeypatch.setattr(venv, "create", lambda *a, **k: None)
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", run)
    return seen


def test_no_provider_setting_reaches_a_smoke_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, value in HOSTILE.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("PIP_INDEX_URL", "https://mirror.example.invalid/simple")
    module = smoke()
    build(tmp_path / "dist")
    seen = intercept(monkeypatch)
    with pytest.raises(Reached):
        module.main(tmp_path / "dist")
    with pytest.raises(Reached):
        module.serve(tmp_path / "kernvix", ROOT / "examples" / "procurement")
    assert len(seen) == 2
    for environment in seen:
        assert {k for k in HOSTILE if k in environment} == {"QA_PROVIDER"}
        assert environment["QA_PROVIDER"] == "fake"
        assert environment["PIP_INDEX_URL"] == "https://mirror.example.invalid/simple"
        assert environment["PATH"] == os.environ["PATH"]


BLOCKED = """
import sys
from kernvix import _http
def refuse(method, url, *_):
    print("provider request:", method, url, file=sys.stderr)
    raise OSError
_http.send = refuse
from kernvix.cli import main
sys.exit(main(["run", "qa_service:app", "--input", "request.json"]))
"""


def test_the_protected_example_stays_offline_under_hostile_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, value in HOSTILE.items():
        monkeypatch.setenv(key, value)
    for key in ("KERNVIX_LOG_LEVEL", "KERNVIX_TIMEOUT_SECONDS", "PORT"):
        monkeypatch.delenv(key)

    def run(environment: dict[str, str]) -> str:
        done = subprocess.run(
            [sys.executable, "-B", "-c", BLOCKED],
            cwd=PROTECTED,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return done.stdout + done.stderr

    # The stand-in does see the request the inherited settings would make.
    assert "provider request: POST https://api.groq.com" in run(dict(os.environ))
    output = run(smoke().environment())
    assert "offline fake provider" in output and "provider request" not in output


def extra(name: str) -> Any:
    return lambda dist: (dist / name).write_bytes(b"x")


def sums(dist: Path, names: list[str] | None = None) -> None:
    names = names or sorted(p.name for p in dist.iterdir())
    lines = [f"{hashlib.sha256((dist / n).read_bytes()).hexdigest()}  {n}\n" for n in names]
    (dist / "SHA256SUMS").write_text("".join(lines), encoding="ascii", newline="\n")


def tampered(dist: Path) -> None:
    sums(dist)
    with (dist / f"kernvix-{VERSION}.tar.gz").open("ab") as sdist:
        sdist.write(b"\0")


def half_listed(dist: Path) -> None:
    sums(dist, [f"kernvix-{VERSION}.tar.gz"])


@pytest.mark.parametrize(
    "spoil",
    [
        extra("extra-untested.tar.gz"),
        extra("extra-untested-1-py3-none-any.whl"),
        extra("notes.txt"),
        lambda dist: (dist / f"kernvix-{VERSION}.tar.gz").unlink(),
        lambda dist: (dist / f"kernvix-{VERSION}-py3-none-any.whl").unlink(),
        lambda dist: build(dist, name="other"),
        lambda dist: build(dist, version="9.9.9"),
        tampered,
        half_listed,
    ],
    ids=[
        "extra sdist",
        "extra wheel",
        "extra file",
        "no sdist",
        "no wheel",
        "other name",
        "other version",
        "changed after checksums",
        "not all listed",
    ],
)
def test_anything_but_the_expected_pair_is_refused_before_testing(
    spoil: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = smoke()
    build(tmp_path / "dist")
    spoil(tmp_path / "dist")
    seen = intercept(monkeypatch)
    with pytest.raises(AssertionError):
        module.main(tmp_path / "dist")
    assert seen == []


def test_the_expected_pair_passes_the_check(tmp_path: Path) -> None:
    module = smoke()
    build(tmp_path / "dist")
    with pytest.raises(AssertionError, match="SHA256SUMS"):
        module.artifacts(tmp_path / "dist", need_sums=True)
    sums(tmp_path / "dist")
    wheel, sdist = module.artifacts(tmp_path / "dist", need_sums=True)
    assert (wheel.suffix, sdist.suffix) == (".whl", ".gz")
