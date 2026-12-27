"""Check the built wheel and sdist, then install the wheel in a fresh environment.

Usage: python smoke_wheel.py DIST_DIR. Installing downloads Pydantic from the
package index; the commands run afterwards need no network.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = {"kernvix/py.typed", "kernvix/cli.py"}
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
"""


def main(dist: Path) -> None:
    wheel, sdist = next(dist.glob("*.whl")).resolve(), next(dist.glob("*.tar.gz")).resolve()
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
        environment = Path(temporary) / "venv"
        venv.create(environment, with_pip=True)
        scripts = environment / ("Scripts" if sys.platform == "win32" else "bin")
        python, cli = scripts / "python", scripts / "kernvix"

        def run(*command: object, expect: int = 0, cwd: object = temporary) -> str:
            # Only the installed package can be imported: the repository's src is not on a path.
            done = subprocess.run(
                [str(part) for part in command],
                cwd=str(cwd),
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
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
    print(f"Wheel smoke test passed: {wheel.name}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
