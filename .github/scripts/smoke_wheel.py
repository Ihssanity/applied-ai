"""Check the built wheel and sdist, then install the wheel in a fresh environment.

Usage: python smoke_wheel.py DIST_DIR. Installing downloads Pydantic from the
package index; the commands run afterwards need no network.
"""

import os
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "standalone-eval"
REQUIRED = {"applied_ai/py.typed", "applied_ai/cli.py"}


def main(dist: Path) -> None:
    wheel, sdist = next(dist.glob("*.whl")).resolve(), next(dist.glob("*.tar.gz")).resolve()
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    assert set(names) >= REQUIRED, f"wheel is missing {REQUIRED - set(names)}"
    assert any(name.endswith("/LICENSE") for name in names), "wheel has no licence"
    assert all(name.startswith(("applied_ai/", "applied_ai-")) for name in names), names
    with tarfile.open(sdist) as source:
        assert not [name for name in source.getnames() if "/tests/" in name], "tests in sdist"

    with tempfile.TemporaryDirectory() as temporary:
        environment = Path(temporary) / "venv"
        venv.create(environment, with_pip=True)
        scripts = environment / ("Scripts" if sys.platform == "win32" else "bin")
        python, cli = scripts / "python", scripts / "applied-ai"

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
        run(cli, "--help")
        cases, results = EXAMPLE / "cases.jsonl", EXAMPLE / "sample-run.jsonl"
        output = run(cli, "eval", "check", cases, results, "--corpus", EXAMPLE / "corpus.json")
        assert "compatibility: verified" in output, output
        report = Path(temporary) / "report"
        scored = run(cli, "eval", "run", cases, results, "--k", "1", "--out", report)
        assert "evidence_recall@1" in scored, scored
        assert (report / "report.json").is_file() and (report / "report.md").is_file()
        run(cli, "eval", "schema")
        # M2: diagnose a seeded failure, compare it with the baseline and fail the gates.
        seeded = EXAMPLE / "seeded"
        score = ("eval", "run", cases)
        options = ("--corpus", EXAMPLE / "corpus.json", "--k", "2", "--out")
        baseline = Path(temporary) / "baseline"
        run(cli, *score, seeded / "baseline.jsonl", *options, baseline)
        gated = ("--gates", seeded / "gates.toml", "--baseline", baseline / "report.json")
        broken = Path(temporary) / "broken"
        output = run(
            cli, *score, seeded / "broken-c-generation.jsonl", *options, broken, *gated, expect=1
        )
        assert "generation_or_citation" in output and "gates: FAILED" in output, output
        run(cli, "eval", "compare", broken / "report.json", baseline / "report.json")
        demo = run(python, ROOT / "examples" / "procurement" / "demo.py")
        assert "REQ-002: Missing required quote" in demo, demo
        run(python, "-c", "import applied_ai.providers, applied_ai.evaluation")
        # M3: one call works without the serve extra, which this environment does not have.
        run(cli, "doctor")
        procurement = EXAMPLE.parent / "procurement"
        one_shot = ("run", "service:app", "--input", "requests/missing-quote.json")
        output = run(cli, *one_shot, cwd=procurement)
        assert '"status": "Missing required quote"' in output, output
        run(cli, "run", "service:app", "--port", "8000", expect=2, cwd=procurement)
        desk = EXAMPLE.parent / "library-desk"
        output = run(cli, "run", "desk:app", "--input", "question.json", cwd=desk)
        assert "21 days" in output, output
    print(f"Wheel smoke test passed: {wheel.name}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
