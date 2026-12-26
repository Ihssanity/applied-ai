"""Offline evaluation: contracts, loading, capture, scoring, diagnostics, comparison,
release gates and human reviews.
"""

from applied_ai.errors import ConfigError, IncompatibleError, SchemaError
from applied_ai.evaluation.capturing import CaseInput, capture
from applied_ai.evaluation.compare import Change, Comparison, compare
from applied_ai.evaluation.diagnostics import Diagnostic, EvidenceRank
from applied_ai.evaluation.gates import (
    Gate,
    GateOutcome,
    GateResult,
    check_gates,
    load_gates,
)
from applied_ai.evaluation.io import (
    load_corpus,
    load_dataset,
    load_results,
    load_reviews,
    save_results,
)
from applied_ai.evaluation.metrics import Metric, Outcome, State
from applied_ai.evaluation.report import CaseReport, Failure, Report, Tally
from applied_ai.evaluation.runner import evaluate
from applied_ai.evaluation.saved import load_report
from applied_ai.evaluation.schema import (
    SCHEMA_VERSION,
    AnswerChecks,
    Case,
    Compatibility,
    Corpus,
    Dataset,
    DatasetRef,
    Expected,
    Result,
    ResultError,
    ResultSet,
    RetrievedEvidence,
    Review,
    SystemInfo,
    Usage,
    check_compatibility,
)

__all__ = [
    "SCHEMA_VERSION",
    "AnswerChecks",
    "Case",
    "CaseInput",
    "CaseReport",
    "Change",
    "Comparison",
    "Compatibility",
    "ConfigError",
    "Corpus",
    "Dataset",
    "DatasetRef",
    "Diagnostic",
    "EvidenceRank",
    "Expected",
    "Failure",
    "Gate",
    "GateOutcome",
    "GateResult",
    "IncompatibleError",
    "Metric",
    "Outcome",
    "Report",
    "Result",
    "ResultError",
    "ResultSet",
    "RetrievedEvidence",
    "Review",
    "SchemaError",
    "State",
    "SystemInfo",
    "Tally",
    "Usage",
    "capture",
    "check_compatibility",
    "check_gates",
    "compare",
    "evaluate",
    "load_corpus",
    "load_dataset",
    "load_gates",
    "load_report",
    "load_results",
    "load_reviews",
    "save_results",
]
