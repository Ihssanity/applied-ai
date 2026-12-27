"""Deterministic synthetic evaluation files: the same arguments give the same bytes.

``cases.jsonl``, ``corpus.json``, ``baseline.jsonl`` (every case right) and ``candidate.jsonl``
(the same with a fixed share of seeded faults). Nothing here is real data.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from kernvix.evaluation import load_dataset

SEED = 20261228
# Fault by case number modulo PERIOD; every other case is right.
PERIOD = 20
FAULTS = {
    1: "coverage",  # the expected document is retrieved but not cited
    3: "retrieval",  # the expected document is not retrieved
    5: "generation",  # the right document, the wrong answer
    7: "guess",  # should abstain, answers anyway
    9: "crash",  # the application raised
    11: "missing",  # no result at all
}
ENGLISH = (  # noqa: SIM905
    "the library policy says members may borrow books renew loans online return items at the "
    "desk pay fees report damage ask staff about opening hours quiet rooms and printing Straße "
    "café naïve ﬁne resumé"
).split()
ARABIC = (  # noqa: SIM905
    "سياسة المكتبة تسمح للأعضاء باستعارة الكتب وتجديد الإعارة عبر الإنترنت وإعادة المواد إلى "
    "المكتب ودفع الرسوم والإبلاغ عن التلف وسؤال الموظفين عن أوقات العمل وَالغُرَف الهَادِئَة"
).split()


def _sentence(rng: random.Random, words: list[str], count: int) -> str:
    return " ".join(rng.choice(words) for _ in range(count))


def _case(
    number: int, documents: int, rng: random.Random, answer_words: int
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """One case, its correct result and its result in the candidate run."""
    arabic = number % 4 == 0
    words = ARABIC if arabic else ENGLISH
    fault = FAULTS.get(number % PERIOD)
    case_id = f"case-{number:06d}"
    evidence = f"doc-{rng.randrange(documents):05d}@2026"
    days = 7 + number % 50
    phrase = f"{days} يومًا" if arabic else f"{days} days"
    wrong = f"{days + 1} يومًا" if arabic else f"{days + 1} days"
    # Faults that need an answerable case are on odd numbers; so are the abstentions.
    abstain = fault == "guess" or (fault is None and number % PERIOD == 13)
    case: dict[str, Any] = {
        "id": case_id,
        "query": _sentence(rng, words, 12) + ("؟" if arabic else "?"),
        "scenario": "unanswerable" if abstain else "policy",
        "split": "heldout" if number % 5 == 0 or abstain else "dev",
        "expected": {"behavior": "abstain", "escalate": False, "evidence": [], "citations": []}
        if abstain
        else {
            "behavior": "answer",
            "escalate": False,
            "evidence": [evidence],
            "citations": [evidence],
            "answer_checks": {"must_include": [phrase], "must_not_include": [wrong]},
        },
    }
    others = [f"doc-{rng.randrange(documents):05d}@2024" for _ in range(4)]
    ranked = list(dict.fromkeys(others if abstain else [others[0], evidence, *others[1:]]))
    filler = _sentence(rng, words, answer_words)

    def result(answer: str, found: list[str], cited: list[str], abstained: bool) -> dict[str, Any]:
        return {
            "case_id": case_id,
            "answer": answer,
            "abstained": abstained,
            "escalated": False,
            "retrieved": [
                {"id": one, "rank": rank, "text": _sentence(rng, words, 30)}
                for rank, one in enumerate(found, start=1)
            ],
            "citations": cited,
        }

    refused = result(filler, ranked, [], True)
    right = refused if abstain else result(f"{filler} {phrase}.", ranked, [evidence], False)
    seen: dict[str, Any] | None = right
    if fault == "coverage":
        seen = right | {"citations": []}
    elif fault == "retrieval":
        seen = result(f"{filler} {wrong}.", [one for one in ranked if one != evidence], [], False)
    elif fault == "generation":
        seen = right | {"answer": f"{filler} {wrong}."}
    elif fault == "guess":
        seen = right | {"answer": filler, "abstained": False, "citations": ranked[:1]}
    elif fault == "crash":
        seen = {"case_id": case_id, "error": {"type": "TimeoutError", "message": "synthetic"}}
    elif fault == "missing":
        seen = None
    return case, right, seen


def _jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    lines = [json.dumps(one, ensure_ascii=False, separators=(",", ":")) for one in records]
    path.write_bytes(("\n".join(lines) + "\n").encode())


def write(directory: Path, cases: int, *, answer_words: int = 60, seed: int = SEED) -> None:
    """Write the four files for ``cases`` unique cases into ``directory``."""
    if cases < 1 or answer_words < 1:
        raise ValueError("cases and answer_words must be at least 1")
    directory.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    documents = max(10, cases // 2)
    made = [_case(number, documents, rng, answer_words) for number in range(cases)]
    header = {
        "kind": "dataset",
        "schema_version": 1,
        "dataset_id": "synthetic-bench",
        "dataset_version": f"{cases}-{answer_words}-{seed}",
        "evidence_granularity": "document",
    }
    _jsonl(directory / "cases.jsonl", [header, *(case for case, _, _ in made)])
    ids = [f"doc-{n:05d}@{year}" for year in (2024, 2026) for n in range(documents)]
    corpus = {"kind": "corpus", "schema_version": 1, "corpus_version": "1", "ids": ids}
    _jsonl(directory / "corpus.json", [corpus])
    fingerprint = load_dataset(directory / "cases.jsonl").fingerprint
    for name, index in (("baseline", 1), ("candidate", 2)):
        run = {
            "kind": "results",
            "schema_version": 1,
            "system": {"name": "synthetic", "version": name},
            "dataset": {
                "id": header["dataset_id"],
                "version": header["dataset_version"],
                "fingerprint": fingerprint,
            },
            "evidence_granularity": "document",
        }
        rows = [one for item in made if (one := item[index]) is not None]
        _jsonl(directory / f"{name}.jsonl", [run, *rows])
