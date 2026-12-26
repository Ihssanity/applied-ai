"""Deterministic, domain-independent failure diagnostics.

Each diagnostic states what was observed and offers one likely explanation and one next
experiment. ``supported`` means the observed data rules out the neighbouring causes;
``undetermined`` means it does not. Neither is a probability, and neither proves a cause.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from kernvix.evaluation.metrics import BUILTIN_METRICS, State

if TYPE_CHECKING:
    from kernvix.evaluation.report import CaseReport

SUPPORTED, UNDETERMINED = "supported", "undetermined"
_CITATION_METRICS = (
    "citation_coverage",
    "unexpected_citations",
    "citation_precision",
    "citations_retrieved",
)


@dataclass(frozen=True)
class EvidenceRank:
    id: str
    rank: int | None  # best rank at which it was returned; None if it never was


@dataclass(frozen=True)
class Diagnostic:
    code: str
    case_id: str
    certainty: str  # "supported" or "undetermined"
    facts: tuple[str, ...]
    evidence: tuple[EvidenceRank, ...]
    explanation: str
    next_experiment: str
    reproduce: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "case_id": self.case_id,
            "certainty": self.certainty,
            "facts": list(self.facts),
            "evidence": [{"id": item.id, "rank": item.rank} for item in self.evidence],
            "explanation": self.explanation,
            "next_experiment": self.next_experiment,
            "reproduce": list(self.reproduce),
        }


def _reproduce(case_id: str, k: int, command: str) -> tuple[str, ...]:
    flag = (
        f"--case={shlex.quote(case_id)}"
        if case_id.startswith("-")
        else f"--case {shlex.quote(case_id)}"
    )
    return (
        f"Run your application again for this case: capture(dataset, your_function, "
        f"system=..., case_ids=[{case_id!r}]), then save_results(results, 'rerun.jsonl')",
        f"{command} eval run CASES rerun.jsonl --k {k} {flag}",
    )


def _short(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


def _returned(retrieved: Any) -> str:
    shown = ", ".join(f"{item['id']} (rank {item['rank']})" for item in retrieved[:10])
    more = f" and {len(retrieved) - 10} more" if len(retrieved) > 10 else ""
    return f"returned: {shown}{more}" if shown else "returned: nothing"


def diagnose(
    case: CaseReport, k: int, inventory: frozenset[str] | None, command: str
) -> list[Diagnostic]:
    """Every diagnostic for one case. ``inventory`` is the corpus IDs, when supplied."""
    found: list[Diagnostic] = []

    def add(
        code: str,
        certainty: str,
        facts: list[str],
        explanation: str,
        next_experiment: str,
        evidence: list[EvidenceRank] | None = None,
    ) -> None:
        found.append(
            Diagnostic(
                code,
                case.case_id,
                certainty,
                tuple(facts),
                tuple(evidence or ()),
                explanation,
                next_experiment,
                _reproduce(case.case_id, k, command),
            )
        )

    seen = case.observed
    if seen is None or seen["error"] is not None:
        fact = "no result for this case" if seen is None else f"system error: {seen['error']}"
        add(
            "system_error",
            SUPPORTED,
            [fact],
            "The application produced nothing to evaluate, so no other rule applies.",
            "Run this case alone and read your application's own logs for the failure.",
        )
        return found

    expected = case.expected
    states = {name: outcome.state for name, outcome in case.outcomes.items()}
    retrieved = seen["retrieved"]
    ranks: dict[str, int] = {}
    for item in retrieved or []:
        ranks[item["id"]] = min(item["rank"], ranks.get(item["id"], item["rank"]))
    wanted = expected["evidence"] or []

    # Retrieval: one diagnostic for each expected ID that is not in the top k.
    for evidence_id in wanted:
        rank = ranks.get(evidence_id)
        if rank is not None and rank <= k:
            continue
        item = [EvidenceRank(evidence_id, rank)]
        absent = inventory is not None and evidence_id not in inventory
        if absent and rank is None:
            facts = [f"expected evidence {evidence_id} is not in the corpus inventory"]
            facts += [] if retrieved is None else [_returned(retrieved)]
            add(
                "coverage_gap",
                SUPPORTED,
                facts,
                "Likely never ingested, or the label or the inventory is wrong or incomplete.",
                "Check the ingestion log for this ID, then ingest it and rerun.",
                item,
            )
        elif retrieved is None:
            continue  # nothing was recorded: insufficient_data says so
        elif rank is not None:
            facts = [f"expected evidence {evidence_id} was returned at rank {rank}, below k={k}"]
            if absent:
                facts.append(
                    "the corpus inventory does not list it: the list may be incomplete or the "
                    "ID may differ, and being returned does not show that it is indexed"
                )
            add(
                "retrieval_miss",
                SUPPORTED,
                [*facts, _returned(retrieved)],
                "Retrieved, but ranked too low to count at this k.",
                "Compare a larger k or a reranking change.",
                item,
            )
        elif inventory is not None:
            add(
                "retrieval_miss",
                SUPPORTED,
                [
                    f"expected evidence {evidence_id} is in the corpus inventory but was "
                    f"never returned",
                    _returned(retrieved),
                ],
                "Likely retrieval or filtering: the document is listed but did not come back.",
                "Check metadata filters and the query, or compare another retrieval setting.",
                item,
            )
        else:
            add(
                "retrieval_or_coverage",
                UNDETERMINED,
                [f"expected evidence {evidence_id} was never returned", _returned(retrieved)],
                "Either retrieval missed it or it is not in the corpus; no inventory was given.",
                "Pass --corpus with the indexed IDs to tell the two apart.",
                item,
            )

    failed = [name for name, state in states.items() if state is State.FAIL]
    behavior = expected["behavior"]
    abstention_failed = states["abstention"] is State.FAIL
    guessed = abstention_failed and behavior == "abstain"
    answer = seen["answer"]
    shown_answer = [] if answer is None else [f"answer: {_short(answer)}"]
    if guessed:
        add(
            "abstention_failure",
            SUPPORTED,
            ["expected the application to abstain, but it answered", *shown_answer],
            "The application likely guessed instead of declining.",
            "Test the rule that decides when to abstain or hand over for review.",
        )

    signals = [name for name in (*_CITATION_METRICS, "answer_checks") if name in failed]
    signals += [
        f"human review: {kind}" for kind, state in case.review.items() if state is State.FAIL
    ]
    if abstention_failed and behavior == "answer":
        signals.append("abstention")
    if signals and not guessed:
        facts = [f"failed: {', '.join(signals)}"]
        facts += [f"{name}: {case.outcomes[name].detail}" for name in signals if name in failed]
        facts += shown_answer
        if seen["citations"] is not None:
            facts.append(f"cited: {', '.join(seen['citations']) or 'nothing'}")
        evidence = [EvidenceRank(item, ranks.get(item)) for item in wanted]
        # Citing something never retrieved is a citation fault whatever retrieval did.
        invented = "citations_retrieved" in failed
        if invented or states["evidence_recall"] is State.PASS:
            if states["evidence_recall"] is State.PASS:
                facts.insert(0, f"all expected evidence was in the top {k}")
                facts.append("retrieval is judged by ID, not by the passage that was used")
            add(
                "generation_or_citation",
                SUPPORTED,
                facts,
                "Likely context assembly, answer constraints or citation selection.",
                "Inspect the context given to the model, then tighten answer and citation rules.",
                evidence,
            )
        elif not wanted:
            add(
                "answer_failure",
                UNDETERMINED,
                facts,
                "The answer is wrong, but retrieval was not assessed for this case.",
                "Label the expected evidence to separate retrieval from generation.",
            )

    if "escalation" in failed:
        add(
            "escalation_mismatch",
            SUPPORTED,
            [case.outcomes["escalation"].detail],
            "The hand-over condition likely does not match what the case requires.",
            "Test the hand-over rule with this case's inputs.",
        )

    # citations_retrieved needs no label, so its gaps alone are not worth a diagnosis.
    unknown = [
        name
        for name, state in states.items()
        if state is State.UNKNOWN and name != "citations_retrieved"
    ]
    if unknown:
        add(
            "insufficient_data",
            UNDETERMINED,
            [
                f"{name}: {case.outcomes[name].detail}" if name in BUILTIN_METRICS else name
                for name in unknown
            ],
            "The result does not record what these checks need.",
            "Record the missing fields in your results and score again.",
        )
    return found
