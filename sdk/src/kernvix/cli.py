"""Command line interface.

Exit codes: 0 success or every gate passed, 1 a gate, a handler or a doctor check failed (or
standard output was closed early), 2 invalid input, usage, configuration or incompatible files.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import io
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from kernvix import __version__
from kernvix.errors import KernvixError, _some

_GATE_FAILED, _INVALID = 1, 2
_SCHEMA_KINDS = ("dataset", "results", "corpus", "reviews")
# What --out writes. The manifest records a hash of each file, so that a later run replaces or
# removes only what a command wrote and nobody has changed since.
_REPORTS = ("report.json", "report.md")
_VERDICTS = ("comparison.json", "comparison.md", "gates.json", "gates.md")
_MANIFEST = ".applied-ai-outputs.json"


def _check(args: argparse.Namespace) -> int:
    from kernvix.evaluation import check_compatibility, load_corpus, load_dataset, load_results

    dataset = load_dataset(args.cases)
    results = None if args.results is None else load_results(args.results)
    corpus = None if args.corpus is None else load_corpus(args.corpus)

    print(
        f"dataset {dataset.dataset_id} version {dataset.dataset_version}: "
        f"{len(dataset.cases)} cases"
    )
    print(f"fingerprint: {dataset.fingerprint}")
    if corpus is not None:
        print(f"corpus: {len(corpus.ids)} IDs")
    if results is None:
        return 0

    report = check_compatibility(dataset, results)
    print(
        f"results {results.system.name} version {results.system.version}: "
        f"{len(results.results)} results"
    )
    declared = dataset.evidence_granularity
    print(
        "evidence granularity: "
        + (f"checked ({declared})" if report.granularity_checked else "not checked"),
    )
    print(f"compatibility: {report.status}", flush=True)  # stay ahead of the warnings
    level = "error" if report.status == "incompatible" else "warning"
    for problem in report.problems:
        print(f"{level}: {problem}", file=sys.stderr)
    if report.unknown_case_ids:
        print(f"error: unknown case IDs: {_some(report.unknown_case_ids)}", file=sys.stderr)
    if report.missing_case_ids:
        count = len(report.missing_case_ids)
        print(
            f"warning: {count} case(s) have no result: {_some(report.missing_case_ids)}",
            file=sys.stderr,
        )
    return _INVALID if report.status == "incompatible" else 0


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _not_ours(out: str, name: str) -> KernvixError:
    return KernvixError(
        f"--out {out}: {name} was not written by this command, or was changed since. "
        "Nothing was touched; use a fresh directory"
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _plain_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()  # writing through a link changes its target


def _manifest(out: str) -> dict[str, str]:
    path = Path(out, _MANIFEST)
    if not _present(path):
        return {}
    if _plain_file(path):
        with contextlib.suppress(ValueError, KeyError, TypeError, RecursionError):
            files = json.loads(path.read_bytes())["applied_ai_outputs"]
            if isinstance(files, dict):
                return files
    raise _not_ours(out, _MANIFEST)


def _claim(out: str, names: Sequence[str], *inputs: str | None) -> None:
    """Refuse ``out`` if the command would replace or remove a file that is not its own.

    Then remove the verdicts of an earlier run: one must not sit beside this run, or survive
    its failure.
    """
    try:
        kept = [Path(p).resolve() for p in inputs if p]
        every = (*_REPORTS, *_VERDICTS, _MANIFEST)
        if any(Path(out, name).resolve() in kept for name in every):
            raise KernvixError("--out would overwrite an input file")
        ours = _manifest(out)
        for name in names:
            path = Path(out, name)
            if _present(path) and not (_plain_file(path) and ours.get(name) == _digest(path)):
                raise _not_ours(out, name)
        for name in _VERDICTS:
            Path(out, name).unlink(missing_ok=True)
    except (OSError, ValueError):
        raise KernvixError(f"cannot write report to {out}: the path is not usable") from None


def _record(out: str, names: Sequence[str]) -> None:
    from kernvix.evaluation.report import _replace

    try:
        files = _manifest(out) | {name: _digest(Path(out, name)) for name in names}
        content = json.dumps({"applied_ai_outputs": files}, indent=2, sort_keys=True) + "\n"
        _replace(Path(out, _MANIFEST), content.encode("utf-8"))
    except (OSError, ValueError):
        raise KernvixError(f"cannot write report to {out}: cannot write {_MANIFEST}") from None


def _evaluate(args: argparse.Namespace) -> int:
    from kernvix.evaluation import (
        check_gates,
        compare,
        evaluate,
        load_corpus,
        load_dataset,
        load_gates,
        load_report,
        load_results,
        load_reviews,
    )

    if args.out is not None:
        _claim(
            args.out,
            (*_REPORTS, *_VERDICTS),
            args.cases,
            args.results,
            args.corpus,
            args.reviews,
            args.gates,
            args.baseline,
        )
    # Read the rules and the baseline first: a bad one must stop the run before anything.
    gates = None if args.gates is None else load_gates(args.gates)
    baseline = None if args.baseline is None else load_report(args.baseline)
    report = evaluate(
        load_dataset(args.cases),
        load_results(args.results),
        corpus=None if args.corpus is None else load_corpus(args.corpus),
        k=args.k,
        allow_version_mismatch=args.allow_version_mismatch,
        case_ids=args.case,
        reviews=None if args.reviews is None else load_reviews(args.reviews),
    )
    comparison = None if baseline is None else compare(baseline, report)
    verdict = None if gates is None else check_gates(report, gates, baseline=baseline)
    # Save first: printing can stop at a closed pipe.
    if args.out is not None:
        report.save(args.out)
        names = list(_REPORTS)
        if comparison is not None:
            comparison.save(args.out)
            names += _VERDICTS[:2]
        if verdict is not None:
            verdict.save(args.out)
            names += _VERDICTS[2:]
        _record(args.out, names)
    print(report.summary())
    if comparison is not None:
        print(f"\n{comparison.summary()}")
    if verdict is not None:
        print(f"\n{verdict.summary()}")
    if args.out is not None:
        written = "report.json and report.md"
        if comparison is not None:
            written += ", comparison.json and comparison.md"
        if verdict is not None:
            written += ", gates.json and gates.md"
        print(f"\nwrote {written} to {args.out}")
    return _GATE_FAILED if verdict is not None and not verdict.passed else 0


def _compare(args: argparse.Namespace) -> int:
    from kernvix.evaluation import check_gates, compare, load_gates, load_report

    if args.out is not None:
        _claim(args.out, _VERDICTS, args.baseline, args.candidate, args.gates)
    gates = None if args.gates is None else load_gates(args.gates)
    baseline, candidate = load_report(args.baseline), load_report(args.candidate)
    comparison = compare(baseline, candidate)
    verdict = None if gates is None else check_gates(candidate, gates, baseline=baseline)
    if args.out is not None:
        comparison.save(args.out)
        names = list(_VERDICTS[:2])
        if verdict is not None:
            verdict.save(args.out)
            names += _VERDICTS[2:]
        _record(args.out, names)
    print(comparison.summary())
    if verdict is not None:
        print(f"\n{verdict.summary()}")
    if args.out is not None:
        print(f"\nwrote the comparison to {args.out}")
    return _GATE_FAILED if verdict is not None and not verdict.passed else 0


def _schema(args: argparse.Namespace) -> int:
    from kernvix.evaluation.schema import (
        Case,
        Corpus,
        DatasetHeader,
        Result,
        ResultSetHeader,
        Review,
        ReviewHeader,
    )

    schemas = {
        "dataset": {
            "header": DatasetHeader.model_json_schema(),
            "record": Case.model_json_schema(),
        },
        "results": {
            "header": ResultSetHeader.model_json_schema(),
            "record": Result.model_json_schema(),
        },
        "corpus": Corpus.model_json_schema(),
        "reviews": {
            "header": ReviewHeader.model_json_schema(),
            "record": Review.model_json_schema(),
        },
    }
    print(json.dumps(schemas if args.kind is None else schemas[args.kind], indent=2))
    return 0


def _serve_or_call(args: argparse.Namespace) -> int:
    from kernvix._commands import run

    return run(args.target, input_path=args.input, host=args.host, port=args.port)


def _doctor(args: argparse.Namespace) -> int:
    from kernvix._commands import doctor

    return doctor(args.target)


def _deploy_up(args: argparse.Namespace) -> int:
    from kernvix._commands import deploy_up

    return deploy_up(
        args.target,
        service=args.service,
        commit=args.commit,
        apply=args.apply,
        no_payment_method=args.no_payment_method,
        out=args.out,
    )


def _deploy_rollback(args: argparse.Namespace) -> int:
    from kernvix._commands import deploy_rollback

    return deploy_rollback(
        service=args.service,
        repository=args.repo,
        deploy_id=args.deploy,
        commit=args.commit,
        apply=args.apply,
        no_payment_method=args.no_payment_method,
        out=args.out,
    )


def _deploy_down(args: argparse.Namespace) -> int:
    from kernvix._commands import deploy_down

    return deploy_down(
        service=args.service,
        name=args.name,
        repository=args.repo,
        confirm=args.confirm,
        apply=args.apply,
        out=args.out,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kernvix", description="Kernvix SDK")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    serve = commands.add_parser(
        "run",
        help="call an App once, or serve it over HTTP",
        description="Import MODULE from the current folder and use the App named APP in it. "
        "This runs your code.",
        epilog="Exit codes: 0 done, 1 the handler failed, 2 invalid usage, input or configuration.",
    )
    serve.add_argument("target", metavar="MODULE:APP", help="for example service:app")
    how = serve.add_mutually_exclusive_group()
    how.add_argument("--input", metavar="FILE", help="call once with this JSON value; no server")
    how.add_argument("--port", type=int, help="serve on this port (default: PORT, else 8000)")
    serve.add_argument(
        "--host", default="127.0.0.1", help="address to serve on (default: 127.0.0.1)"
    )
    serve.set_defaults(run=_serve_or_call)

    doctor = commands.add_parser(
        "doctor",
        help="check the Python setup and configuration",
        description="Check the installation and configuration. Offline; --target also asks "
        "the local tool it names.",
        epilog="Exit codes: 0 ready, 1 a tool is missing, 2 invalid configuration.",
    )
    doctor.add_argument("--target", choices=("docker",), help="also check this target")
    doctor.set_defaults(run=_doctor)

    deployment = commands.add_parser("deploy", help="deploy to a free cloud service")
    steps = deployment.add_subparsers(metavar="ACTION", required=True)
    up = steps.add_parser(
        "up",
        help="deploy a commit to an existing free Render service (dry run unless --apply)",
        description="Import MODULE, check the App requires a token, and print what a deploy of "
        "the commit would send. Nothing is sent without --apply. This runs your code.",
        epilog="Exit codes: 0 dry run or verified deploy, 1 deploy not verified, 2 refused or "
        "invalid.",
    )
    up.add_argument("target", metavar="MODULE:APP")
    up.add_argument("--service", metavar="ID", help="the Render service ID (needed to --apply)")
    up.add_argument("--commit", metavar="SHA", help="full commit SHA (default: HEAD)")
    up.add_argument(
        "--apply",
        action="store_true",
        help="send the requests (disabled until a live acceptance run is approved)",
    )
    up.add_argument(
        "--no-payment-method",
        action="store_true",
        help="state that the Render workspace has no payment method on file (needed to --apply)",
    )
    up.add_argument("--out", metavar="FILE", help="also write the record here")
    up.set_defaults(run=_deploy_up)

    back = steps.add_parser(
        "rollback",
        help="roll a free Render service back to an earlier deploy (dry run unless --apply)",
        description="Print what rolling one service back would send. Nothing is sent without "
        "--apply.",
        epilog="Exit codes: 0 dry run or verified rollback, 1 not verified, 2 refused or invalid.",
    )
    back.add_argument("--service", metavar="ID", required=True, help="the Render service ID")
    back.add_argument("--repo", metavar="URL", required=True, help="the repository it must use")
    back.add_argument("--deploy", metavar="ID", required=True, help="the earlier deploy, dep-...")
    back.add_argument("--commit", metavar="SHA", required=True, help="that deploy's full commit")
    back.add_argument(
        "--apply",
        action="store_true",
        help="send the requests (disabled until a live acceptance run is approved)",
    )
    back.add_argument(
        "--no-payment-method",
        action="store_true",
        help="state that the Render workspace has no payment method on file (needed to --apply)",
    )
    back.add_argument("--out", metavar="FILE", help="also write the record here")
    back.set_defaults(run=_deploy_rollback)

    down = steps.add_parser(
        "down",
        help="delete one free Render service (dry run unless --apply)",
        description="Print what deleting one named service would send and remove. Nothing is "
        "sent without --apply.",
        epilog="Exit codes: 0 dry run or verified deletion, 1 not verified, 2 refused or invalid.",
    )
    down.add_argument("--service", metavar="ID", required=True, help="the Render service ID")
    down.add_argument("--name", metavar="NAME", required=True, help="the name it must have")
    down.add_argument("--repo", metavar="URL", required=True, help="the repository it must use")
    down.add_argument("--confirm", metavar="ID", help="the service ID again (needed to --apply)")
    down.add_argument(
        "--apply",
        action="store_true",
        help="send the requests (disabled until a live acceptance run is approved)",
    )
    down.add_argument("--out", metavar="FILE", help="also write the record here")
    down.set_defaults(run=_deploy_down)

    evaluation = commands.add_parser("eval", help="work with evaluation files")
    actions = evaluation.add_subparsers(metavar="ACTION", required=True)

    check = actions.add_parser(
        "check",
        help="validate evaluation files (does not score them)",
        description="Validate a dataset and, optionally, saved results and a corpus inventory. "
        "Nothing is scored: use 'eval run'.",
        epilog="Exit codes: 0 valid (warnings possible), 2 invalid or incompatible.",
    )
    check.add_argument("cases", metavar="CASES", help="dataset JSONL file")
    check.add_argument("results", metavar="RESULTS", nargs="?", help="saved results JSONL file")
    check.add_argument(
        "--corpus",
        metavar="FILE",
        help="corpus inventory JSON file (validated only; 'eval run' compares IDs)",
    )
    check.set_defaults(run=_check)

    run = actions.add_parser(
        "run",
        help="score saved results",
        description="Score saved results against a dataset, offline. Cases without a result "
        "count as errors.",
        epilog="Exit codes: 0 evaluation completed (failed cases included) and every gate "
        "passed, 1 a gate failed, 2 invalid or incompatible input. Without --gates, failed "
        "cases do not change the exit code.",
    )
    run.add_argument("cases", metavar="CASES", help="dataset JSONL file")
    run.add_argument("results", metavar="RESULTS", help="saved results JSONL file")
    run.add_argument("--corpus", metavar="FILE", help="corpus inventory JSON file")
    run.add_argument(
        "--k", type=_positive, default=5, help="rank cutoff for evidence recall (default: 5)"
    )
    run.add_argument("--out", metavar="DIR", help="write report.json and report.md here")
    run.add_argument(
        "--case",
        action="append",
        metavar="ID",
        help="score only this case and show its evidence (repeatable); never passes a gate",
    )
    run.add_argument("--reviews", metavar="FILE", help="human reviews JSONL file")
    run.add_argument("--baseline", metavar="REPORT", help="a saved report.json to compare with")
    run.add_argument("--gates", metavar="FILE", help="release gates TOML file")
    run.add_argument(
        "--allow-version-mismatch",
        action="store_true",
        help="rescore results from another dataset version whose inputs are identical",
    )
    run.set_defaults(run=_evaluate)

    diff = actions.add_parser(
        "compare",
        help="compare two saved reports",
        description="Compare two report.json files case by case. Both are checked for "
        "internal consistency before use.",
        epilog="Exit codes: 0 compared and every gate passed (regressions do not fail without "
        "a gate), 1 a gate failed, 2 invalid or incompatible reports.",
    )
    diff.add_argument("baseline", metavar="BASELINE_REPORT")
    diff.add_argument("candidate", metavar="CANDIDATE_REPORT")
    diff.add_argument("--gates", metavar="FILE", help="release gates TOML file")
    diff.add_argument("--out", metavar="DIR", help="write comparison.json and comparison.md here")
    diff.set_defaults(run=_compare)

    schema = actions.add_parser(
        "schema",
        help="print JSON Schema for the file formats",
        description="Print JSON Schema for the file formats. Cross-field and uniqueness rules "
        "are enforced by 'eval check', not by the schema.",
    )
    schema.add_argument("kind", nargs="?", choices=_SCHEMA_KINDS, help="default: all")
    schema.set_defaults(run=_schema)
    return parser


def _closed_pipe(error: OSError) -> bool:
    # Windows reports a closed pipe as EINVAL instead of EPIPE.
    return isinstance(error, BrokenPipeError) or (
        sys.platform == "win32" and error.errno == errno.EINVAL
    )


def _run(argv: Sequence[str] | None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # IDs and paths may not fit a legacy Windows code page.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    args = _parser().parse_args(argv)
    try:
        status: int = args.run(args)
    except KernvixError as error:
        print(f"error: {error}", file=sys.stderr)
        return _INVALID
    return status


def main(argv: Sequence[str] | None = None) -> int:
    try:
        try:
            return _run(argv)
        finally:
            sys.stdout.flush()  # surface a closed pipe here, not during shutdown
    except OSError as error:
        if not _closed_pipe(error):
            raise
        # Point stdout at nothing so the interpreter's final flush stays quiet.
        with contextlib.suppress(OSError, ValueError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1


if __name__ == "__main__":
    sys.exit(main())
