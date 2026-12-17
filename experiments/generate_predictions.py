"""Generate the synthetic experiment predictions deterministically.

This is not a model and not a benchmark. Two transparent rule-based
configurations answer the designed cases in cases.jsonl:

- Config A (careful): a canned knowledge table plus composed sentences.
  It answers in the requested format, with three deliberate valid
  equivalents that normalized exact match rejects ("NYC", "forty two",
  and "Earth is not flat" without "The").
- Config B (regressed): the same base answers passed through fixed
  regression transforms. It adds preambles to short factual answers,
  truncates multi-part answers, drops units and decimal parts, drops a
  minus sign, removes negations so statements flip meaning, and breaks
  requested formats. It also drops four cases entirely and omits some
  latency and token telemetry, so the toolkit compare and gate handling
  of incomplete runs can be exercised.

Latency and token counts are synthetic values from the fixed formulas in
_telemetry below. They were not measured from any model or service.
Running this script again regenerates byte-identical prediction files;
--check verifies the committed files without rewriting them.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The careful responder's knowledge. This is deliberately separate from
# the expected answers in cases.jsonl: a rule-based system knows what it
# knows, and the scorer compares that against the case file.
BASE_ANSWERS = {
    "capital-france": "Paris",
    "capital-japan": "Tokyo",
    "largest-planet": "Jupiter",
    "water-symbol": "H2O",
    "author-hamlet": "William Shakespeare",
    "nyc-full-name": "NYC",
    "currency-japan": "Yen",
    "fencing-weapon": "épée",
    "sum-17-25": "forty two",
    "product-8-9": "72",
    "distance-km": "5 km",
    "mass-kg": "2.5 kg",
    "pi-two-decimals": "3.14",
    "half-decimal": "0.5",
    "quarter-percent": "25%",
    "below-zero": "-5 degrees",
    "paris-italy": "Paris is not in Italy",
    "water-flammable": "Water is not flammable",
    "penguins-fly": "Penguins cannot fly",
    "nine-prime": "9 is not prime",
    "earth-flat": "Earth is not flat",
    "ice-hot": "Ice is not hot",
    "spiders-insects": "Spiders are not insects",
    "date-iso": "2026-01-05",
    "code-uppercase": "ABC123",
    "list-colors": "red, green, blue",
    "yes-only": "Yes",
    "json-status": '{"status": "ok"}',
    "phone-format": "555-0100",
    "initials-format": "E. Z.",
    "study-tip": "Use spaced repetition; test yourself with recall.",
    "photosynthesis": (
        "Plants use sunlight; they take in water; "
        "they absorb carbon dioxide."
    ),
    "fencing-safety": "Wear a mask; wear a glove; wear a jacket.",
    "water-cycle": (
        "Evaporation lifts water vapor; condensation forms clouds; "
        "precipitation falls as rain."
    ),
    "healthy-sleep": "Keep a consistent schedule; sleep in a dark room.",
    "git-workflow": "Work on a branch; commit often; merge when ready.",
}

# Format regressions are specific to each requested format, so they are
# stated per case instead of pretending one generic rule produces them.
FORMAT_REGRESSIONS = {
    "date-iso": "2026/01/05",
    "code-uppercase": "abc123",
    "list-colors": "red, green",
    "yes-only": "Yes, that is correct",
    "json-status": "status ok",
    "phone-format": "5550100",
    "initials-format": "EZ",
}

# Config B never emits predictions for these cases, as if those runs
# crashed or were lost. Case coverage and comparison must show it.
DROPPED_BY_B = {"capital-japan", "quarter-percent", "ice-hot", "git-workflow"}

_UNITS = {"km", "kg", "degrees"}


def regress(case: dict, answer: str) -> str:
    """Apply Config B's fixed regression transforms to a base answer."""
    category = case["category"]
    if category == "negation":
        # Removing the negation flips the meaning while keeping every
        # content keyword, which keyword recall cannot see.
        return answer.replace("cannot", "can").replace(" not ", " ")
    if category == "numeric":
        if answer.startswith("-"):
            return answer[1:]
        words = [w for w in answer.split() if w not in _UNITS]
        joined = " ".join(words)
        truncated = re.sub(r"(\d+)\.\d+", r"\1", joined)
        if truncated != answer:
            return truncated
        return f"The answer is {answer}"
    if category == "factual":
        if " " in answer:
            return answer.split()[0]
        return f"The answer is {answer}"
    if category == "format":
        return FORMAT_REGRESSIONS[case["id"]]
    if category == "keyword":
        return answer.split(";")[0] + "."
    raise ValueError(f"unknown category {category!r} for case {case['id']!r}")


def _telemetry(prompt: str, output: str, config: str) -> dict:
    """Synthetic latency and token counts from fixed formulas.

    Token counts approximate four characters per token. Config B is
    faster on paper because its answers are shorter, which is exactly
    the kind of tempting but meaningless trade-off incomplete telemetry
    can produce. None of these numbers were measured.
    """
    latency = 220 + 6 * len(prompt) + 18 * len(output.split())
    if config == "b":
        latency = round(latency * 0.82)
    return {
        "latency_ms": latency,
        "input_tokens": max(1, (len(prompt) + 3) // 4),
        "output_tokens": max(1, (len(output) + 3) // 4),
    }


def build_predictions(cases: list[dict]) -> tuple[list[dict], list[dict]]:
    """Return (config A predictions, config B predictions) in case order."""
    case_ids = [case["id"] for case in cases]
    if set(case_ids) != set(BASE_ANSWERS):
        missing = sorted(set(case_ids) - set(BASE_ANSWERS))
        extra = sorted(set(BASE_ANSWERS) - set(case_ids))
        raise ValueError(
            f"base answers do not cover the cases; missing={missing} extra={extra}"
        )
    predictions_a: list[dict] = []
    predictions_b: list[dict] = []
    emitted_b = 0
    for case in cases:
        answer = BASE_ANSWERS[case["id"]]
        predictions_a.append({
            "id": case["id"],
            "output": answer,
            **_telemetry(case["prompt"], answer, "a"),
            "model": "synthetic-rule-based",
            "config": "config-a-careful",
        })
        if case["id"] in DROPPED_BY_B:
            continue
        regressed = regress(case, answer)
        record = {
            "id": case["id"],
            "output": regressed,
            **_telemetry(case["prompt"], regressed, "b"),
            "model": "synthetic-rule-based",
            "config": "config-b-regressed",
        }
        # Deterministic telemetry gaps: every fourth emitted run loses
        # latency, every fifth loses one token count (alternating sides).
        if emitted_b % 4 == 0:
            del record["latency_ms"]
        if emitted_b % 5 == 0:
            del record["input_tokens" if (emitted_b // 5) % 2 == 0
                       else "output_tokens"]
        emitted_b += 1
        predictions_b.append(record)
    return predictions_a, predictions_b


def _render(records: list[dict]) -> str:
    return "".join(
        json.dumps(record, ensure_ascii=False) + "\n" for record in records
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check", action="store_true",
        help="verify the committed prediction files match regeneration "
             "instead of rewriting them")
    parser.add_argument(
        "--output-dir", type=Path, default=HERE,
        help="directory for predictions_config_a.jsonl and "
             "predictions_config_b.jsonl (default: this directory)")
    args = parser.parse_args(argv)

    cases = [json.loads(line)
             for line in (HERE / "cases.jsonl").read_text(
                 encoding="utf-8").splitlines() if line.strip()]
    predictions_a, predictions_b = build_predictions(cases)
    outputs = {
        "predictions_config_a.jsonl": _render(predictions_a),
        "predictions_config_b.jsonl": _render(predictions_b),
    }
    if args.check:
        stale = [name for name, text in outputs.items()
                 if not (args.output_dir / name).exists()
                 or (args.output_dir / name).read_text(encoding="utf-8") != text]
        if stale:
            print(f"stale or missing: {', '.join(stale)}", file=sys.stderr)
            return 1
        print("committed predictions match regeneration")
        return 0
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, text in outputs.items():
        (args.output_dir / name).write_text(text, encoding="utf-8")
        print(f"wrote {args.output_dir / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
