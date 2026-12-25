"""Command line interface.

Exit codes: 0 success, 1 standard output was closed early, 2 invalid input or usage.
"""

import argparse
import contextlib
import errno
import io
import json
import os
import sys
from collections.abc import Sequence

from applied_ai import __version__
from applied_ai.errors import AppliedAIError

_INVALID = 2
_SCHEMA_KINDS = ("dataset", "results", "corpus")


def _ids(ids: Sequence[str]) -> str:
    shown = ", ".join(ids[:5])
    return shown if len(ids) <= 5 else f"{shown} and {len(ids) - 5} more"


def _check(args: argparse.Namespace) -> int:
    from applied_ai.evaluation import check_compatibility, load_corpus, load_dataset, load_results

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
        print(f"error: unknown case IDs: {_ids(report.unknown_case_ids)}", file=sys.stderr)
    if report.missing_case_ids:
        count = len(report.missing_case_ids)
        print(
            f"warning: {count} case(s) have no result: {_ids(report.missing_case_ids)}",
            file=sys.stderr,
        )
    return _INVALID if report.status == "incompatible" else 0


def _schema(args: argparse.Namespace) -> int:
    from applied_ai.evaluation.schema import (
        Case,
        Corpus,
        DatasetHeader,
        Result,
        ResultSetHeader,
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
    }
    print(json.dumps(schemas if args.kind is None else schemas[args.kind], indent=2))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="applied-ai", description="Applied AI SDK")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    evaluation = commands.add_parser("eval", help="work with evaluation files")
    actions = evaluation.add_subparsers(metavar="ACTION", required=True)

    check = actions.add_parser(
        "check",
        help="validate evaluation files (does not score them)",
        description="Validate a dataset and, optionally, saved results and a corpus inventory. "
        "Nothing is scored.",
        epilog="Exit codes: 0 valid (warnings possible), 2 invalid or incompatible.",
    )
    check.add_argument("cases", metavar="CASES", help="dataset JSONL file")
    check.add_argument("results", metavar="RESULTS", nargs="?", help="saved results JSONL file")
    check.add_argument(
        "--corpus",
        metavar="FILE",
        help="corpus inventory JSON file (validated, not yet compared with evidence IDs)",
    )
    check.set_defaults(run=_check)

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
    except AppliedAIError as error:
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
