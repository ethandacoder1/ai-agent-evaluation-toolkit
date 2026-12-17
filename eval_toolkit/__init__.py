"""Offline deterministic scoring of recorded LLM and agent outputs."""
from .core import (
    EvaluationError, check_thresholds, compare_reports, dataset_fingerprint,
    estimate_cost, evaluate, latency_summary, load_records, load_report,
    normalize, normalized_exact_match, percentile, repeatability_score,
    report_to_csv, report_to_markdown, required_keyword_coverage,
    strict_exact_match, validate_report,
)

__all__ = [
    "EvaluationError", "check_thresholds", "compare_reports",
    "dataset_fingerprint", "estimate_cost", "evaluate", "latency_summary",
    "load_records", "load_report", "normalize", "normalized_exact_match",
    "percentile", "repeatability_score", "report_to_csv",
    "report_to_markdown", "required_keyword_coverage", "strict_exact_match",
    "validate_report",
]
__version__ = "0.3.0"
