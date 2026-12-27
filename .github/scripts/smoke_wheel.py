"""Check the built wheel and sdist, then install them in fresh environments.

Usage: python smoke_wheel.py [--check] DIST_DIR. DIST_DIR must hold the one wheel and the one
sdist of the version in sdk/pyproject.toml, and optionally their SHA256SUMS; anything else is
refused. With --check, SHA256SUMS is required and nothing is installed.

Otherwise the wheel is installed without and with the serve extra, and the sdist once.
Installing downloads dependencies from the package index. Every command gets the environment
without model providers, keys or settings, and uses no network beyond this machine.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = {"kernvix/py.typed", "kernvix/cli.py"}
# Inherited settings that could reach a real provider, or import something not under test.
DROPPED_PREFIXES = ("KERNVIX_", "QA_", "GROQ_", "RENDER_")
DROPPED_SUFFIXES = ("_API_KEY", "_TOKEN")
DROPPED = ("PORT", "PYTHONPATH", "PYTHONHOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
# What an installed copy must say about itself, checked inside the fresh environment.
INSTALLED = """
import importlib.util, sys
from importlib.metadata import distribution
from pathlib import Path
import kernvix
from kernvix import App

found = distribution("kernvix")
assert found.metadata["Name"] == "kernvix" and kernvix.__version__ == found.version
scripts = [(e.name, e.value) for e in found.entry_points if e.group == "console_scripts"]
assert scripts == [("kernvix", "kernvix.cli:main")], scripts
assert Path(kernvix.__file__).is_relative_to(Path(sys.prefix))
assert importlib.util.find_spec("applied_ai") is None
assert importlib.util.find_spec("uvicorn") is None
assert found.metadata["Requires-Python"] == ">=3.12"
assert found.metadata["License-Expression"] == "Apache-2.0"
needs = sorted(found.requires or ())
assert [need.partition(";")[0].strip() for need in needs] == ["pydantic<3,>=2.9", "uvicorn>=0.30"]
assert 'extra == "serve"' in needs[1] and ";" not in needs[0], needs
"""


def environment() -> dict[str, str]:
    """This process's environment for a command under test: platform and pip settings stay."""
    kept = {
        name: value
        for name, value in os.environ.items()
        if not name.upper().startswith(DROPPED_PREFIXES)
        and not name.upper().endswith(DROPPED_SUFFIXES)
        and name.upper() not in DROPPED
    }
    return kept | {"QA_PROVIDER": "fake", "PYTHONDONTWRITEBYTECODE": "1"}


def artifacts(dist: Path, *, need_sums: bool = False) -> tuple[Path, Path]:
    """The wheel and the sdist, after checking that they are all there is to release."""
    project = tomllib.loads((ROOT / "sdk" / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    stem = f"kernvix-{version}"
    names = {f"{stem}-py3-none-any.whl", f"{stem}.tar.gz"}
    found = {path.name for path in dist.iterdir()}
    assert found - {"SHA256SUMS"} == names, f"need exactly {sorted(names)}, found {sorted(found)}"
    wheel = (dist / f"{stem}-py3-none-any.whl").resolve()
    sdist = (dist / f"{stem}.tar.gz").resolve()
    with zipfile.ZipFile(wheel) as archive:
        from_wheel = archive.read(f"{stem}.dist-info/METADATA")
    with tarfile.open(sdist) as source:
        member = source.extractfile(f"{stem}/PKG-INFO")
        assert member is not None, "sdist has no PKG-INFO"
        from_sdist = member.read()
    for raw in (from_wheel, from_sdist):
        metadata = BytesParser().parsebytes(raw)
        said = (metadata["Name"], metadata["Version"], metadata["Requires-Python"])
        assert said == ("kernvix", version, ">=3.12"), f"unexpected metadata: {said}"
    sums = dist / "SHA256SUMS"
    assert sums.is_file() or not need_sums, "SHA256SUMS is missing"
    if sums.is_file():
        digests = [
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in (wheel, sdist)
        ]
        listed = sums.read_text(encoding="ascii").splitlines()
        assert sorted(listed) == sorted(digests), "SHA256SUMS does not match the two files"
    return wheel, sdist


def fresh(folder: Path) -> tuple[Path, Path]:
    """A new environment: its python and where its kernvix command will be."""
    venv.create(folder, with_pip=True)
    scripts = folder / ("Scripts" if sys.platform == "win32" else "bin")
    return scripts / "python", scripts / "kernvix"


def serve(cli: Path, example: Path) -> None:
    """Start the procurement App on a free port, ask it twice and stop it."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    body = (example / "requests" / "missing-quote.json").read_bytes()
    headers = {"Content-Type": "application/json"}
    server = subprocess.Popen(
        [str(cli), "run", "service:app", "--port", str(port)],
        cwd=example,
        env=environment(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}"
        for attempt in range(150):
            try:
                health = opener.open(f"{url}/health", timeout=5).read()
                break
            except OSError:
                assert server.poll() is None and attempt < 149, "the server did not answer"
                time.sleep(0.2)
        assert b'"ok"' in health, health
        request = urllib.request.Request(f"{url}/invoke", body, headers)
        answer = opener.open(request, timeout=10).read()
        assert b"Missing required quote" in answer, answer
    finally:
        server.kill()
        server.wait(timeout=30)


def main(dist: Path) -> None:
    wheel, sdist = artifacts(dist)
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    assert set(names) >= REQUIRED, f"wheel is missing {REQUIRED - set(names)}"
    assert any(name.endswith("/LICENSE") for name in names), "wheel has no licence"
    assert all(name.startswith(("kernvix/", "kernvix-")) for name in names), names
    with tarfile.open(sdist) as source:
        assert not [name for name in source.getnames() if "/tests/" in name], "tests in sdist"

    with tempfile.TemporaryDirectory() as temporary:
        # Every command runs outside the repository, on a copy of the examples.
        example = Path(temporary) / "examples" / "standalone-eval"
        shutil.copytree(ROOT / "examples", example.parent)
        python, cli = fresh(Path(temporary) / "venv")

        def run(*command: object, expect: int = 0, cwd: object = temporary) -> str:
            # Only the installed package can be imported: the repository's src is not on a path.
            done = subprocess.run(
                [str(part) for part in command],
                cwd=str(cwd),
                env=environment(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            assert done.returncode == expect, f"{command}\n{done.stdout}\n{done.stderr}"
            return done.stdout

        run(python, "-m", "pip", "install", "--quiet", wheel)
        run(python, "-c", INSTALLED)
        assert run(cli, "--version").startswith("kernvix ")
        run(cli, "--help")
        cases, results = example / "cases.jsonl", example / "sample-run.jsonl"
        output = run(cli, "eval", "check", cases, results, "--corpus", example / "corpus.json")
        assert "compatibility: verified" in output, output
        report = Path(temporary) / "report"
        scored = run(cli, "eval", "run", cases, results, "--k", "1", "--out", report)
        assert "evidence_recall@1" in scored, scored
        assert (report / "report.json").is_file() and (report / "report.md").is_file()
        run(cli, "eval", "schema")
        # M2: diagnose a seeded failure, compare it with the baseline and fail the gates.
        seeded = example / "seeded"
        score = ("eval", "run", cases)
        options = ("--corpus", example / "corpus.json", "--k", "2", "--out")
        baseline = Path(temporary) / "baseline"
        run(cli, *score, seeded / "baseline.jsonl", *options, baseline)
        gated = ("--gates", seeded / "gates.toml", "--baseline", baseline / "report.json")
        broken = Path(temporary) / "broken"
        output = run(
            cli, *score, seeded / "broken-c-generation.jsonl", *options, broken, *gated, expect=1
        )
        assert "generation_or_citation" in output and "gates: FAILED" in output, output
        run(cli, "eval", "compare", broken / "report.json", baseline / "report.json")
        demo = run(python, example.parent / "procurement" / "demo.py")
        assert "REQ-002: Missing required quote" in demo, demo
        run(python, "-c", "import kernvix.providers, kernvix.evaluation")
        # M3: one call works without the serve extra, which this environment does not have.
        run(cli, "doctor")
        procurement = example.parent / "procurement"
        one_shot = ("run", "service:app", "--input", "requests/missing-quote.json")
        output = run(cli, *one_shot, cwd=procurement)
        assert '"status": "Missing required quote"' in output, output
        run(cli, "run", "service:app", "--port", "8000", expect=2, cwd=procurement)
        desk = example.parent / "library-desk"
        output = run(cli, "run", "desk:app", "--input", "question.json", cwd=desk)
        assert "21 days" in output, output
        # M4: the fake path, the lazy adapters and the closed door need no extra or account.
        run(
            python,
            "-c",
            "from kernvix.providers import GroqProvider; import kernvix.deployment",
        )
        protected = example.parent / "protected-qa"
        output = run(cli, "run", "qa_service:app", "--input", "request.json", cwd=protected)
        assert "offline fake provider" in output, output
        run(cli, "deploy", "up", "--help")
        # M5: duplicates, a diagnosable failure, and recovery without a request.
        output = run(python, "events.py", cwd=procurement)
        assert "with an inbox: notices sent after one retry: 1" in output, output
        failing = ("run", "failing_provider:app", "--input", "request.json")
        run(cli, *failing, expect=1, cwd=protected)
        output = run(python, "rehearse_recovery.py", "rehearsal", cwd=protected)
        assert "rollback: simulated succeeded, verified=False" in output, output
        target = ("--service", "srv-abc123", "--repo", "https://github.com/example/demo")
        output = run(cli, "deploy", "down", *target, "--name", "demo")
        assert '"mode": "dry-run"' in output, output
        confirmed = ("--name", "demo", "--confirm", "srv-abc123", "--apply")
        run(cli, "deploy", "down", *target, *confirmed, expect=2)
        run(cli, "deploy", "rollback", "--help")
        if shutil.which("git"):  # the dry run names a commit
            identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
            for arguments in (("init", "-q"), ("add", "."), ("commit", "-qm", "examples")):
                run("git", *identity, *arguments, cwd=protected)
            output = run(cli, "deploy", "up", "qa_service:app", cwd=protected)
            assert '"mode": "dry-run"' in output, output

        served_python, served_cli = fresh(Path(temporary) / "served")
        run(served_python, "-m", "pip", "install", "--quiet", f"{wheel}[serve]")
        run(served_cli, "doctor")
        serve(served_cli, procurement)
        # A protected App does not start without its token.
        run(served_cli, "run", "qa_service:app", "--port", "8000", expect=2, cwd=protected)

        source_python, source_cli = fresh(Path(temporary) / "from-sdist")
        run(source_python, "-m", "pip", "install", "--quiet", sdist)
        assert run(source_cli, "--version") == run(cli, "--version")
        run(source_cli, "eval", "check", cases, results, "--corpus", example / "corpus.json")
    print(f"Artifact smoke test passed: {wheel.name}, {sdist.name}")


if __name__ == "__main__":
    if sys.argv[1] == "--check":
        print("Checked:", *(path.name for path in artifacts(Path(sys.argv[2]), need_sums=True)))
    else:
        main(Path(sys.argv[1]))
