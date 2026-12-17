"""CLI: agent-eval CASES PREDICTIONS [--format markdown|json|csv] [gates]

Offline deterministic scoring of recorded LLM and agent outputs. Exit
codes: 0 = evaluated (and every threshold passed), 1 = a threshold failed
or was indeterminate, 2 = bad input or usage. That split is what makes
the tool usable as a CI gate: a regression and a typo in a file path are
different events, and "could not verify" is not a pass.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path

from .core import (EvaluationError, check_thresholds, compare_reports,
                   evaluate, load_records, load_report, report_to_csv,
                   report_to_markdown)


def _non_negative_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(
            f"must be a finite non-negative number, got {text!r}")
    return value


def _fraction(text: str) -> float:
    value = _non_negative_float(text)
    if value > 1:
        raise argparse.ArgumentTypeError(
            f"must be a fraction between 0 and 1 (for example 0.9 for 90%), "
            f"got {text!r}")
    return value


def _positive_fraction(text: str) -> float:
    value = _fraction(text)
    if value == 0:
        raise argparse.ArgumentTypeError(
            f"must be greater than 0 and at most 1, got {text!r}")
    return value


def _check_output_path(output: str, inputs: list[tuple[str, str]]) -> Path:
    """Refuse an --output that would overwrite any input file.

    Paths are compared resolved, so relative spellings, "." segments, and
    symlinks cannot sneak past, and samefile catches hard links. This runs
    before anything is read or written, so the originals stay intact.
    """
    output_path = Path(output)
    resolved_output = output_path.resolve()
    for label, input_name in inputs:
        input_path = Path(input_name)
        same = resolved_output == input_path.resolve()
        if not same and output_path.exists() and input_path.exists():
            try:
                same = os.path.samefile(output_path, input_path)
            except OSError:
                same = False
        if same:
            raise EvaluationError(
                f"--output {output} would overwrite the {label} input file "
                f"{input_name}; choose a different output path")
    if output_path.is_dir():
        raise EvaluationError(f"--output {output} is a directory; "
                              "choose a file path")
    return output_path


def _write_atomic(path: Path, text: str) -> None:
    """Write via a temporary file in the same directory, then replace.

    A crash or a full disk mid-write leaves the previous report (or no
    file) in place instead of a truncated one, and the temporary file is
    removed on failure.
    """
    directory = path.parent if str(path.parent) else Path(".")
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=directory,
        prefix=f".{path.name}.", suffix=".tmp", delete=False)
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline deterministic scoring of recorded LLM and "
                    "agent outputs from JSON/JSONL files. No model is "
                    "called and no model judge is used.")
    parser.add_argument("cases", help="Cases file (.json or .jsonl)")
    parser.add_argument("predictions",
                        help="Predictions file (.json or .jsonl)")
    parser.add_argument("--input-price-per-1k", type=_non_negative_float,
                        default=None,
                        help="USD per 1k input tokens. Omit when pricing is "
                             "unspecified; pass 0 for explicitly free input")
    parser.add_argument("--output-price-per-1k", type=_non_negative_float,
                        default=None,
                        help="USD per 1k output tokens. Omit when pricing is "
                             "unspecified; pass 0 for explicitly free output")
    parser.add_argument("--strict-exact-match", action="store_true",
                        help="Compare expected and output as raw strings "
                             "instead of normalized tokens")
    parser.add_argument("--format", choices=["markdown", "json", "csv"],
                        default="markdown",
                        help="markdown report, full JSON report, or per-case CSV")
    parser.add_argument("--output",
                        help="Write the report to this file instead of stdout. "
                             "It must not be one of the input files")
    parser.add_argument("--compare", metavar="BASELINE.json",
                        help="Previous --format json report on the same "
                             "dataset to diff against")
    gates = parser.add_argument_group(
        "threshold gates (exit 1 if any fails or is indeterminate; "
        "fractions are 0 to 1)")
    gates.add_argument("--min-normalized-exact-match", type=_fraction)
    gates.add_argument("--min-required-keyword-coverage", type=_fraction)
    gates.add_argument("--min-case-coverage", type=_fraction)
    gates.add_argument("--min-repeatability", type=_fraction)
    gates.add_argument("--max-p95-latency-ms", type=_non_negative_float)
    gates.add_argument("--min-latency-coverage", type=_positive_fraction,
                       help="Explicit latency telemetry coverage required "
                            "for the p95 gate; without it, partial latency "
                            "makes the gate indeterminate")
    gates.add_argument("--max-cost-usd", type=_non_negative_float)
    args = parser.parse_args(argv)

    thresholds = {}
    for flag, metric in (
            ("min_normalized_exact_match", "normalized_exact_match_accuracy"),
            ("min_required_keyword_coverage", "required_keyword_coverage"),
            ("min_case_coverage", "case_coverage"),
            ("min_repeatability", "mean_repeatability"),
            ("max_p95_latency_ms", "latency_p95_ms"),
            ("max_cost_usd", "estimated_cost_usd")):
        value = getattr(args, flag)
        if value is not None:
            thresholds[metric] = value

    try:
        output_path = None
        if args.output:
            inputs = [("cases", args.cases), ("predictions", args.predictions)]
            if args.compare:
                inputs.append(("baseline", args.compare))
            output_path = _check_output_path(args.output, inputs)
        if "estimated_cost_usd" in thresholds and (
                args.input_price_per_1k is None
                or args.output_price_per_1k is None):
            raise EvaluationError(
                "--max-cost-usd needs both prices: pass "
                "--input-price-per-1k and --output-price-per-1k (0 means "
                "explicitly free), otherwise cost is unknown, not zero")
        if args.min_latency_coverage is not None \
                and "latency_p95_ms" not in thresholds:
            raise EvaluationError(
                "--min-latency-coverage only applies with "
                "--max-p95-latency-ms")
        report = evaluate(load_records(args.cases),
                          load_records(args.predictions),
                          args.input_price_per_1k, args.output_price_per_1k,
                          strict_exact_match=args.strict_exact_match)
        if args.compare:
            report["comparison"] = compare_reports(
                load_report(args.compare), report)
        if thresholds:
            report["thresholds"] = check_thresholds(
                report, thresholds,
                min_latency_coverage=args.min_latency_coverage)
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return 2
    except (EvaluationError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: cannot read input: {exc}", file=sys.stderr)
        return 2

    try:
        if args.format == "json":
            text = json.dumps(report, indent=2, ensure_ascii=False,
                              allow_nan=False) + "\n"
        elif args.format == "csv":
            text = report_to_csv(report)
        else:
            text = report_to_markdown(report)
    except (ValueError, OverflowError) as exc:
        print(f"error: cannot render report: {exc}", file=sys.stderr)
        return 2
    try:
        if output_path is not None:
            _write_atomic(output_path, text)
        else:
            sys.stdout.write(text)
    except OSError as exc:
        print(f"error: cannot write report: {exc}", file=sys.stderr)
        return 2

    failed = [r["metric"] for r in report.get("thresholds", [])
              if r["status"] == "fail"]
    indeterminate = [r["metric"] for r in report.get("thresholds", [])
                     if r["status"] == "indeterminate"]
    if failed:
        print(f"threshold check failed: {', '.join(failed)}", file=sys.stderr)
    if indeterminate:
        print("threshold check indeterminate (could not verify): "
              + ", ".join(indeterminate), file=sys.stderr)
    if failed or indeterminate:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
