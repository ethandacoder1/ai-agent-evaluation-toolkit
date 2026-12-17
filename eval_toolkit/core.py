"""Offline deterministic scoring of recorded LLM and agent outputs.

This toolkit does not call a model and does not use a model judge. It scores
outputs that were recorded elsewhere, from JSON or JSONL files, with rules
that are stated plainly so every result can be explained and reproduced.
Standard library only.

Scoring rules:

- Normalized exact match folds case and accents and treats most
  punctuation as a separator, so "Paris." matches "paris" and "epee"
  matches the accented spelling. It is not semantic equivalence: "C++"
  does not match "C", "1,2" does not match "12", a Unicode minus sign is
  a minus sign, "1.2.3" is one token, and empty text does not match
  punctuation-only text. A strict mode compares raw strings instead.
- Required-keyword coverage is recall of required keywords, not accuracy.
  A keyword matches only as a whole token (or a contiguous run of tokens
  for a phrase), so "cat" does not match "category" and "42" does not
  match "420" or "42nd". It cannot see negation: "not Paris" contains
  the keyword "paris".
- Micro averages pool scored runs: the numerator is the sum of per-run
  scores and the denominator is the number of scored runs, so a case
  repeated 10 times counts 10 times. Macro averages first average within
  each scored case, then average those case means with equal weight: the
  numerator is the sum of per-case means and the denominator is the
  number of scored cases. Both are reported with their basis.
- Case coverage is cases with at least one prediction divided by all
  cases. Prediction coverage is reported separately for each metric: the
  share of predictions whose case could be scored on that metric. Cases
  with no predictions are excluded from accuracy denominators, so read
  accuracy and coverage together.
- Repeatability groups repeated runs by case, model, and config label.
  Singleton groups (one run) are excluded from the mean, because a single
  run agreeing with itself proves nothing.
- Unknown is never zero. Missing token counts make total cost unknown
  (null), partial latency cannot pass a latency gate by default, and an
  unmeasured metric makes its gate indeterminate rather than passed.
- Threshold decisions use raw, unrounded values. Rounding happens only
  when a report is rendered for a human.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

SCHEMA_VERSION = 2

_COST_STATES = ("complete", "partial", "unavailable")


class EvaluationError(ValueError):
    """Raised when case, prediction, or baseline report data is malformed."""


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def _reject_duplicate_keys(pairs: list) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise EvaluationError(f"duplicate key {key!r} in JSON object")
        obj[key] = value
    return obj


def _reject_constant(name: str):
    # Python's json accepts NaN/Infinity by default; strict JSON does not,
    # and a NaN latency would silently poison every latency statistic.
    raise EvaluationError(f"invalid JSON value {name!r} (not strict JSON)")


def _parse_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise EvaluationError("JSON number outside the finite float range")
    return value


def _loads(text: str, context: str):
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_constant, parse_float=_parse_float)
    except EvaluationError as exc:
        raise EvaluationError(f"{context}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise EvaluationError(f"{context}: invalid JSON: {exc.msg} "
                              f"(line {exc.lineno}, column {exc.colno})") from exc
    except (ValueError, RecursionError) as exc:
        raise EvaluationError(f"{context}: invalid JSON: {exc}") from exc


def load_records(path: str | Path) -> list[dict]:
    """Load a .json array, a single .json object, or a .jsonl file.

    Errors name the file and, for JSONL, the physical line number in the
    file as written, counting leading blank lines, because "invalid JSON
    somewhere in 4,000 lines" helps nobody and an off-by-blank-lines line
    number sends you to the wrong record.
    """
    raw = Path(path).read_text(encoding="utf-8-sig")
    if not raw.strip():
        raise EvaluationError(f"{path} is empty")
    suffix = Path(path).suffix.lower()
    first = raw.lstrip()[:1]
    # Explicit extensions resolve the ambiguity between a JSON object and
    # multiple JSONL objects. For other extensions retain auto-detection.
    if suffix == ".json" or (suffix != ".jsonl" and first == "["):
        records = _loads(raw, str(path))
        if isinstance(records, dict):
            return [records]
        if not isinstance(records, list):
            raise EvaluationError(f"{path} must contain a JSON object or array of objects")
        for index, record in enumerate(records):
            if not isinstance(record, dict):
                raise EvaluationError(
                    f"{path} record {index + 1} is a {type(record).__name__}, "
                    "expected a JSON object")
        return records
    if suffix != ".jsonl" and first == "{":
        # Fall back only for extra data, not for invalid JSON or duplicate keys.
        try:
            single = _loads(raw, str(path))
        except EvaluationError as exc:
            if not (isinstance(exc.__cause__, json.JSONDecodeError)
                    and exc.__cause__.msg == "Extra data"):
                raise
        else:
            return [single]
    records = []
    for line_number, line in enumerate(raw.split("\n"), start=1):
        if not line.strip():
            continue
        record = _loads(line, f"{path} line {line_number}")
        if not isinstance(record, dict):
            raise EvaluationError(
                f"{path} line {line_number} is a {type(record).__name__}, "
                "expected a JSON object")
        records.append(record)
    if not records:
        raise EvaluationError(f"{path} contains no records")
    return records


def load_report(path: str | Path) -> dict:
    """Load and validate a baseline report produced by --format json."""
    text = Path(path).read_text(encoding="utf-8-sig")
    report = _loads(text, str(path))
    validate_report(report, label=f"baseline report {path}")
    return report


# --------------------------------------------------------------------------
# Text normalization and scoring primitives
# --------------------------------------------------------------------------

# A signed number, decimal, or dotted version with an optional letter
# suffix ("-5", "3.14", "1.2.3", "42nd"), or a word that may carry a
# trailing "++" or "#" ("c++", "c#") and further word characters
# ("c++17", "abc123"), or a standalone "++" / "#". Underscores stay inside
# words, so "foo_bar" is one token and does not match "foo bar".
_TOKEN_RE = re.compile(
    r"-?\d+(?:\.\d+)*[^\W\d_]*"
    r"|[^\W\d_][\w]*(?:\+\+|#)?[\w]*"
    r"|\+\+|#",
    re.UNICODE)

# Valid thousands grouping only: "1,000" and "12,345,678" lose their
# commas, but "1,2" keeps its comma as a separator and stays two tokens.
_THOUSANDS_RE = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])")


def _tokens(text: str) -> list[str]:
    if not isinstance(text, str):
        raise EvaluationError(f"expected text, got {type(text).__name__}: {text!r}")
    decomposed = unicodedata.normalize("NFKD", text)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    folded = without_accents.casefold()
    # Unicode minus and hyphen variants are minus signs, not separators:
    # a negative number written with U+2212 must not match the positive.
    folded = folded.replace("\u2212", "-").replace("\u2010", "-") \
        .replace("\u2011", "-")
    folded = _THOUSANDS_RE.sub(lambda m: m.group(0).replace(",", ""), folded)
    return _TOKEN_RE.findall(folded)


def normalize(text: str) -> str:
    """Fold case and accents, drop separator punctuation, join tokens.

    Raises EvaluationError for non-string input instead of silently
    stringifying it, which would hide data bugs upstream. Punctuation-only
    text normalizes to the empty string; normalized_exact_match handles
    that case separately so it cannot match genuinely empty text.
    """
    return " ".join(_tokens(text))


def normalized_exact_match(expected: str, output: str) -> bool:
    """True when expected and output have the same normalized tokens.

    If neither side has any tokens (empty or punctuation only), the raw
    stripped strings must be identical: "" does not match "!!!" and "!!!"
    does not match "???", while "" matches "".
    """
    expected_tokens = _tokens(expected)
    output_tokens = _tokens(output)
    if not expected_tokens and not output_tokens:
        return expected.strip() == output.strip()
    return expected_tokens == output_tokens


def strict_exact_match(expected: str, output: str) -> bool:
    """True only when the raw strings are character-for-character equal."""
    if not isinstance(expected, str) or not isinstance(output, str):
        raise EvaluationError("strict exact match needs two strings, got "
                              f"{type(expected).__name__} and "
                              f"{type(output).__name__}")
    return expected == output


def _repeatability_key(output: str) -> str:
    tokens = _tokens(output)
    if tokens:
        return " ".join(tokens)
    return "\x00punctuation-only\x00" + output.strip()


def _keyword_tokens(keywords: list[str]) -> list[tuple[str, ...]]:
    if isinstance(keywords, str) or not isinstance(keywords, (list, tuple)):
        raise EvaluationError(
            f"keywords must be a list of strings, got {type(keywords).__name__}")
    unique: list[tuple[str, ...]] = []
    for keyword in keywords:
        if not isinstance(keyword, str):
            raise EvaluationError(f"keyword must be a string, got {keyword!r}")
        tokens = tuple(_tokens(keyword))
        if not tokens:
            raise EvaluationError(
                f"keyword {keyword!r} contains no letters, digits, or "
                "recognized symbols to match on")
        if tokens not in unique:  # duplicates must not double-count
            unique.append(tokens)
    return unique


def _missing_keywords(keyword_tokens: list[tuple[str, ...]],
                      output_tokens: list[str]) -> list[tuple[str, ...]]:
    missing = []
    for keyword in keyword_tokens:
        width = len(keyword)
        found = any(tuple(output_tokens[i:i + width]) == keyword
                    for i in range(len(output_tokens) - width + 1))
        if not found:
            missing.append(keyword)
    return missing


def required_keyword_coverage(keywords: list[str], output: str) -> float:
    """Fraction of required keywords present as whole tokens (0.0 to 1.0).

    This is recall of required keywords, not accuracy: extra wrong content
    does not lower it, and negation is invisible to it ("not Paris"
    contains "paris"). An empty keyword list scores 1.0 (vacuously
    satisfied), but evaluate() excludes keyword-free cases from the
    headline coverage so they cannot inflate it.
    """
    wanted = _keyword_tokens(keywords)
    if not wanted:
        return 1.0
    missing = _missing_keywords(wanted, _tokens(output))
    return (len(wanted) - len(missing)) / len(wanted)


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile, the method most latency dashboards report.

    Small-n behavior, stated exactly: with fewer than 20 values, p95 is
    simply the maximum (at n=19 the nearest rank is 19; at n=20 it is 19,
    so p95 first drops below the maximum at n=20). The value is returned
    raw, with no rounding.
    """
    if not values:
        raise EvaluationError("cannot take a percentile of no values")
    if not _is_number(pct) or not (0 < pct <= 100):
        raise EvaluationError(f"percentile must be in (0, 100], got {pct}")
    if any(not _is_number(v) for v in values):
        raise EvaluationError("percentile values must be finite numbers")
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def latency_summary(latencies_ms: list[float],
                    total_predictions: int | None = None) -> dict:
    """Raw latency statistics plus telemetry coverage.

    Values are not rounded here; rendering rounds for display only.
    p95_is_maximum flags the fewer-than-20-values case where nearest-rank
    p95 is the maximum, so a report can label it instead of implying
    precision the sample does not have.
    """
    count = len(latencies_ms)
    total = count if total_predictions is None else total_predictions
    if not _is_count(total) or total < count:
        raise EvaluationError("total_predictions must be an integer at least the latency count")
    if any(not _is_number(v) or v < 0 for v in latencies_ms):
        raise EvaluationError("latencies must be finite non-negative numbers")
    ordered = sorted(latencies_ms)
    middle = count // 2
    # statistics.median adds the middle floats before dividing, which can
    # overflow even when both values and the true median are finite.
    middle_value = (ordered[middle] if count % 2 else
                    mean(ordered[middle - 1:middle + 1])) if count else None
    summary = {
        "count": count,
        "missing": total - count,
        "total_predictions": total,
        "coverage": (count / total) if total else None,
        "complete": total > 0 and count == total,
        "mean_ms": mean(latencies_ms) if count else None,
        "median_ms": middle_value,
        "p95_ms": percentile(latencies_ms, 95) if count else None,
        "p95_sample_size": count,
        "p95_is_maximum": 0 < count < 20,
        "max_ms": max(latencies_ms) if count else None,
    }
    return summary


def repeatability_score(outputs: list[str]) -> float:
    """Share of repeated runs that agree with the most common answer.

    1.0 means every run produced the same normalized output. This measures
    output stability across repeats of the same case, model, and config,
    not correctness: runs can agree on a wrong answer. evaluate() excludes
    singleton groups from its headline mean.
    """
    if not outputs:
        raise EvaluationError("repeatability needs at least one output")
    counts = Counter(_repeatability_key(output) for output in outputs)
    return counts.most_common(1)[0][1] / len(outputs)


def estimate_cost(total_input_tokens: int, total_output_tokens: int,
                  input_price_per_1k: float,
                  output_price_per_1k: float) -> float:
    """Dollar cost from token totals and per-1k-token prices you configure.

    Prices must be explicit numbers here; an explicit 0.0 means free.
    Unspecified pricing is represented by None at the evaluate() level and
    never reaches this function. The result is raw, with no rounding.
    """
    for name, value in (("input tokens", total_input_tokens),
                        ("output tokens", total_output_tokens),
                        ("input price", input_price_per_1k),
                        ("output price", output_price_per_1k)):
        if not _is_number(value) or value < 0:
            raise EvaluationError(f"{name} must be a finite non-negative number")
    try:
        cost = (total_input_tokens / 1000 * input_price_per_1k
                + total_output_tokens / 1000 * output_price_per_1k)
    except OverflowError:
        raise EvaluationError("cost calculation overflowed") from None
    if not math.isfinite(cost):
        raise EvaluationError("calculated cost is not finite")
    return cost


# --------------------------------------------------------------------------
# Schema validation: fail loudly, with the record and field named
# --------------------------------------------------------------------------

def _require_id(record: dict, context: str) -> str:
    record_id = record.get("id")
    if not isinstance(record_id, str) or not record_id.strip():
        raise EvaluationError(f"{context}: id must be a non-empty string, "
                              f"got {record_id!r}")
    return record_id


def _validate_cases(cases: list[dict]) -> dict[str, dict]:
    if not isinstance(cases, list) or not cases:
        raise EvaluationError("no cases provided")
    case_by_id: dict[str, dict] = {}
    duplicates = []
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise EvaluationError(f"cases[{index}] must be an object")
        case_id = _require_id(case, f"cases[{index}]")
        context = f"case {case_id!r}"
        if "expected" in case and not isinstance(case["expected"], str):
            raise EvaluationError(f"{context}: expected must be a string, "
                                  f"got {case['expected']!r}")
        if "keywords" in case:
            try:
                _keyword_tokens(case["keywords"])
            except EvaluationError as exc:
                raise EvaluationError(f"{context}: {exc}") from exc
        if "expected" not in case and not case.get("keywords"):
            raise EvaluationError(
                f"{context}: needs an 'expected' string and/or a non-empty "
                "'keywords' list, otherwise there is nothing to score")
        if case_id in case_by_id:
            duplicates.append(case_id)
        case_by_id[case_id] = case
    if duplicates:
        raise EvaluationError("duplicate case id(s): "
                              + ", ".join(sorted(set(duplicates))))
    return case_by_id


def _validate_config_value(value: object, context: str) -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, (int, float)):
        if not _is_number(value):
            raise EvaluationError(f"{context}: config numbers must be finite")
        return
    if isinstance(value, list):
        for item in value:
            _validate_config_value(item, context)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise EvaluationError(f"{context}: config keys must be strings")
            _validate_config_value(item, context)
        return
    raise EvaluationError(f"{context}: config must be a string label or a "
                          f"JSON object, got {type(value).__name__}")


def _config_key(prediction: dict) -> tuple[str, str]:
    """Identity includes type, not just the display label."""
    config = prediction.get("config")
    if config is None:
        return ("missing", "")
    if isinstance(config, str):
        return ("label", config.strip())
    return ("object", json.dumps(_canonical_config(config), sort_keys=True,
                                 separators=(",", ":"), ensure_ascii=False,
                                 allow_nan=False))


def _model_key(prediction: dict) -> str | None:
    model = prediction.get("model")
    return model.strip() if model is not None else None


def _model_label(model: str | None) -> str:
    # Preserve ordinary by_model keys and the existing missing label. Escape
    # literal labels that would collide with the sentinel or escape prefix.
    if model is None:
        return "(unspecified)"
    if model == "(unspecified)" or model.startswith("\\"):
        return "\\" + model
    return model


def _canonical_config(value):
    # 1 and 1.0 are the same setting; canonicalize integral floats so a
    # config written either way lands in the same repeatability group.
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_canonical_config(item) for item in value]
    if isinstance(value, dict):
        return {key: _canonical_config(item) for key, item in value.items()}
    return value


def _validate_prediction(prediction: dict, index: int) -> None:
    if not isinstance(prediction, dict):
        raise EvaluationError(f"predictions[{index}] must be an object")
    prediction_id = _require_id(prediction, f"predictions[{index}]")
    context = f"predictions[{index}] (id {prediction_id!r})"
    if not isinstance(prediction.get("output"), str):
        raise EvaluationError(f"{context}: output must be a string, "
                              f"got {prediction.get('output')!r}")
    latency = prediction.get("latency_ms")
    if latency is not None and (not _is_number(latency) or latency < 0):
        raise EvaluationError(f"{context}: latency_ms must be a finite "
                              "non-negative number")
    for field in ("input_tokens", "output_tokens"):
        tokens = prediction.get(field)
        if tokens is not None and (isinstance(tokens, bool)
                                    or not isinstance(tokens, int) or tokens < 0):
            raise EvaluationError(f"{context}: {field} must be a non-negative "
                                  f"integer, got {tokens!r}")
    model = prediction.get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise EvaluationError(f"{context}: model must be a non-empty string, "
                              f"got {model!r}")
    config = prediction.get("config")
    if config is not None:
        if not isinstance(config, (str, dict)):
            raise EvaluationError(f"{context}: config must be a string label or a JSON object")
        if isinstance(config, str) and not config.strip():
            raise EvaluationError(f"{context}: config label must be non-empty")
        _validate_config_value(config, context)


def _validate_price(name: str, price: float | None) -> None:
    if price is None:
        return
    if not _is_number(price) or price < 0:
        raise EvaluationError(f"{name} must be a finite non-negative number "
                              "or None when unspecified")


# --------------------------------------------------------------------------
# Dataset fingerprint: canonical by case id, over the scoring content
# --------------------------------------------------------------------------

def _case_content_hash(case: dict) -> str:
    """Hash of what scoring depends on: id, expected, and keyword set.

    Keyword order and duplicates do not affect scoring, so they do not
    affect the hash. Extra fields such as prompts are not scoring content
    and are excluded. Changing an expected answer changes the hash.
    """
    canonical = {
        "id": case["id"],
        "expected": case.get("expected"),
        "keywords": sorted(set(case.get("keywords") or [])),
    }
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def dataset_fingerprint(cases: list[dict]) -> dict:
    """Canonical fingerprint of a case set, independent of file order.

    Cases are sorted by id; each case contributes a content hash over its
    expected answer and keywords. Two datasets with the same ids but a
    changed expected answer have different fingerprints, which is what
    makes baseline comparison refuse to diff unlike datasets.
    """
    case_by_id = _validate_cases(cases)
    entries = [{"id": case_id, "content_hash": _case_content_hash(case_by_id[case_id])}
               for case_id in sorted(case_by_id)]
    payload = "\n".join(f"{entry['id']}:{entry['content_hash']}"
                        for entry in entries)
    return {
        "fingerprint": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        "case_count": len(entries),
        "cases": entries,
    }


# --------------------------------------------------------------------------
# Cost completeness: complete, partial, or unavailable; unknown is null
# --------------------------------------------------------------------------

def _cost_block(pricing_specified: bool, known_input_tokens: int,
                known_output_tokens: int, predictions: int,
                predictions_missing_either: int,
                predictions_with_any_count: int,
                input_price_per_1k: float | None,
                output_price_per_1k: float | None) -> dict:
    """Cost state for a set of predictions.

    complete: pricing specified and every prediction reported both token
    counts (explicit zeros count as reported), so the total is a number.
    partial: pricing specified and some counts are known, so a known
    subtotal can be priced but the total is unknown (null).
    unavailable: pricing unspecified, or no token counts at all, so even a
    subtotal would mislead; total is null and the subtotal is null unless
    pricing is specified.
    """
    if not pricing_specified:
        return {"state": "unavailable", "estimated_total_usd": None,
                "known_subtotal_usd": None}
    known_subtotal = estimate_cost(known_input_tokens, known_output_tokens,
                                   input_price_per_1k, output_price_per_1k)
    if predictions > 0 and predictions_missing_either == 0:
        return {"state": "complete", "estimated_total_usd": known_subtotal,
                "known_subtotal_usd": known_subtotal}
    if predictions_with_any_count > 0:
        return {"state": "partial", "estimated_total_usd": None,
                "known_subtotal_usd": known_subtotal}
    return {"state": "unavailable", "estimated_total_usd": None,
            "known_subtotal_usd": known_subtotal}


def _token_block(entries: list[dict]) -> dict:
    """Token totals with input and output completeness tracked separately."""
    with_input = sum(1 for e in entries if e.get("input_tokens") is not None)
    with_output = sum(1 for e in entries if e.get("output_tokens") is not None)
    with_both = sum(1 for e in entries
                    if e.get("input_tokens") is not None
                    and e.get("output_tokens") is not None)
    with_any = sum(1 for e in entries
                   if e.get("input_tokens") is not None
                   or e.get("output_tokens") is not None)
    total = len(entries)
    return {
        "known_input_tokens": sum(e.get("input_tokens") or 0 for e in entries),
        "known_output_tokens": sum(e.get("output_tokens") or 0 for e in entries),
        "predictions_with_input_tokens": with_input,
        "predictions_missing_input_tokens": total - with_input,
        "predictions_with_output_tokens": with_output,
        "predictions_missing_output_tokens": total - with_output,
        "predictions_with_both_token_counts": with_both,
        "predictions_missing_either_token_count": total - with_both,
        "predictions_missing_both_token_counts": total - with_any,
        "predictions_with_any_token_count": with_any,
    }


def _micro_macro(run_scores: list[float],
                 case_means: list[float]) -> tuple[dict, dict]:
    micro = {
        "numerator": sum(run_scores),
        "denominator": len(run_scores),
        "value": mean(run_scores) if run_scores else None,
    }
    macro = {
        "numerator": sum(case_means),
        "denominator": len(case_means),
        "value": mean(case_means) if case_means else None,
    }
    return micro, macro


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------

def evaluate(cases: list[dict], predictions: list[dict],
             input_price_per_1k: float | None = None,
             output_price_per_1k: float | None = None,
             strict_exact_match: bool = False) -> dict:
    """Join predictions to cases by id and compute the full metric set.

    Case fields: id, expected (optional), keywords (optional list); at
    least one of expected/keywords is required. Prediction fields: id,
    output, latency_ms (optional), input_tokens / output_tokens (optional),
    model (optional label), config (optional string label or JSON object).
    Repeat a prediction id to represent repeated runs of the same case.
    Unknown extra fields are ignored, so files can carry prompts or
    metadata.

    Pricing defaults to None, meaning unspecified, which is different from
    an explicit 0.0, meaning free. Both prices must be specified before
    any cost total exists. All reported values are raw and unrounded;
    rounding is a rendering concern only.
    """
    _validate_price("input price", input_price_per_1k)
    _validate_price("output price", output_price_per_1k)
    pricing_specified = input_price_per_1k is not None \
        and output_price_per_1k is not None
    case_by_id = _validate_cases(cases)
    if not isinstance(predictions, list) or not predictions:
        raise EvaluationError("no predictions provided")
    for index, prediction in enumerate(predictions):
        _validate_prediction(prediction, index)
    unknown = sorted({p["id"] for p in predictions if p["id"] not in case_by_id})
    if unknown:
        raise EvaluationError("prediction(s) reference unknown case id(s): "
                              + ", ".join(unknown))

    runs_by_case: dict[str, list[dict]] = defaultdict(list)
    for prediction in predictions:
        runs_by_case[prediction["id"]].append(prediction)

    exact_scores: list[float] = []       # per scored run (micro)
    keyword_scores: list[float] = []
    exact_case_means: list[float] = []   # per scored case (macro)
    keyword_case_means: list[float] = []
    latencies: list[float] = []
    per_case: list[dict] = []
    failures: list[dict] = []
    model_runs: dict[str | None, list[dict]] = defaultdict(list)
    # Repeatability groups: (case id, model, config) -> outputs.
    groups: dict[tuple[str, str | None, tuple[str, str]], list[str]] = defaultdict(list)

    for case_id, case in case_by_id.items():
        runs = runs_by_case.get(case_id, [])
        expected = case.get("expected")
        wanted = _keyword_tokens(case.get("keywords", []))
        if not runs:
            per_case.append({
                "id": case_id, "expected": expected,
                "keywords": list(case.get("keywords", [])), "runs": 0,
                "status": "missing_predictions",
                "normalized_exact_match_rate": None,
                "required_keyword_coverage": None,
                "missing_keywords": [], "repeatability": None,
                "repeatability_groups": [], "distinct_outputs": 0,
                "most_common_output": None, "mean_latency_ms": None,
                "latency_count": 0, "latency_missing": 0,
                "known_input_tokens": 0, "known_output_tokens": 0,
                "predictions_missing_input_tokens": 0,
                "predictions_missing_output_tokens": 0,
                "cost_state": "unavailable", "estimated_cost_usd": None,
                "known_cost_subtotal_usd": None,
            })
            failures.append({"id": case_id, "run": None,
                             "reasons": ["missing_prediction"],
                             "expected": expected, "output": None,
                             "missing_keywords": []})
            continue

        case_exact: list[float] = []
        case_keywords: list[float] = []
        case_missing: set[str] = set()
        case_latencies: list[float] = []
        for run_number, run in enumerate(runs, start=1):
            output_tokens = _tokens(run["output"])
            reasons = []
            missing: list[str] = []
            if expected is not None:
                if strict_exact_match:
                    matched = expected == run["output"]
                else:
                    matched = normalized_exact_match(expected, run["output"])
                case_exact.append(1.0 if matched else 0.0)
                if not matched:
                    reasons.append("exact_mismatch")
            if wanted:
                missing = [" ".join(k)
                           for k in _missing_keywords(wanted, output_tokens)]
                case_keywords.append((len(wanted) - len(missing)) / len(wanted))
                case_missing.update(missing)
                if missing:
                    reasons.append("missing_keywords")
            if reasons:
                failures.append({"id": case_id, "run": run_number,
                                 "reasons": reasons, "expected": expected,
                                 "output": run["output"],
                                 "missing_keywords": missing})
            if run.get("latency_ms") is not None:
                case_latencies.append(float(run["latency_ms"]))
            model = _model_key(run)
            model_runs[model].append({"case": case, "run": run})
            groups[(case_id, model, _config_key(run))].append(run["output"])

        exact_scores.extend(case_exact)
        keyword_scores.extend(case_keywords)
        if case_exact:
            exact_case_means.append(mean(case_exact))
        if case_keywords:
            keyword_case_means.append(mean(case_keywords))
        latencies.extend(case_latencies)

        outputs = [run["output"] for run in runs]
        counts = Counter(_repeatability_key(output) for output in outputs)
        most_common = counts.most_common(1)[0][0]
        if most_common.startswith("\x00punctuation-only\x00"):
            most_common = most_common.split("\x00", 2)[-1]
        case_groups = []
        for (group_case, model, config), group_outputs in sorted(
                groups.items(), key=lambda item: (item[0][0],
                    _model_label(item[0][1]), item[0][2])):
            if group_case != case_id:
                continue
            group_counts = Counter(_repeatability_key(o) for o in group_outputs)
            case_groups.append({
                "model": _model_label(model),
                "config": config[1] if config[0] != "missing" else "(unspecified)",
                "config_kind": config[0], "runs": len(group_outputs),
                "repeatability": (group_counts.most_common(1)[0][1]
                                  / len(group_outputs)
                                  if len(group_outputs) > 1 else None),
                "distinct_outputs": len(group_counts),
            })
        repeated = [g["repeatability"] for g in case_groups
                    if g["repeatability"] is not None]
        tokens = _token_block(runs)
        cost = _cost_block(
            pricing_specified, tokens["known_input_tokens"],
            tokens["known_output_tokens"], len(runs),
            tokens["predictions_missing_either_token_count"],
            tokens["predictions_with_any_token_count"],
            input_price_per_1k, output_price_per_1k)
        per_case.append({
            "id": case_id, "expected": expected,
            "keywords": list(case.get("keywords", [])), "runs": len(runs),
            "status": "scored",
            "normalized_exact_match_rate":
                mean(case_exact) if case_exact else None,
            "required_keyword_coverage":
                mean(case_keywords) if case_keywords else None,
            "missing_keywords": sorted(case_missing),
            "repeatability": mean(repeated) if repeated else None,
            "repeatability_groups": case_groups,
            "distinct_outputs": len(counts),
            "most_common_output": most_common,
            "mean_latency_ms": mean(case_latencies) if case_latencies else None,
            "latency_count": len(case_latencies),
            "latency_missing": len(runs) - len(case_latencies),
            "known_input_tokens": tokens["known_input_tokens"],
            "known_output_tokens": tokens["known_output_tokens"],
            "predictions_missing_input_tokens":
                tokens["predictions_missing_input_tokens"],
            "predictions_missing_output_tokens":
                tokens["predictions_missing_output_tokens"],
            "cost_state": cost["state"],
            "estimated_cost_usd": cost["estimated_total_usd"],
            "known_cost_subtotal_usd": cost["known_subtotal_usd"],
        })

    exact_micro, exact_macro = _micro_macro(exact_scores, exact_case_means)
    keyword_micro, keyword_macro = _micro_macro(keyword_scores,
                                                keyword_case_means)
    cases_with_predictions = sum(1 for c in per_case if c["runs"] > 0)
    exact_prediction_count = sum(
        1 for p in predictions
        if case_by_id[p["id"]].get("expected") is not None)
    keyword_prediction_count = sum(
        1 for p in predictions if case_by_id[p["id"]].get("keywords"))
    total_predictions = len(predictions)
    tokens = _token_block(predictions)
    cost = _cost_block(
        pricing_specified, tokens["known_input_tokens"],
        tokens["known_output_tokens"], total_predictions,
        tokens["predictions_missing_either_token_count"],
        tokens["predictions_with_any_token_count"],
        input_price_per_1k, output_price_per_1k)

    repeated_scores = []
    singleton_groups = 0
    predictions_in_repeated = 0
    for group_outputs in groups.values():
        if len(group_outputs) > 1:
            repeated_scores.append(repeatability_score(group_outputs))
            predictions_in_repeated += len(group_outputs)
        else:
            singleton_groups += 1

    return {
        "schema_version": SCHEMA_VERSION,
        "exact_match_mode": "strict" if strict_exact_match else "normalized",
        "dataset": dataset_fingerprint(cases),
        "cases": len(case_by_id),
        "predictions": total_predictions,
        "cases_with_predictions": cases_with_predictions,
        "coverage": {
            "case_coverage": cases_with_predictions / len(case_by_id),
            "case_coverage_numerator": cases_with_predictions,
            "case_coverage_denominator": len(case_by_id),
            "normalized_exact_match_prediction_coverage":
                exact_prediction_count / total_predictions,
            "normalized_exact_match_prediction_coverage_numerator":
                exact_prediction_count,
            "normalized_exact_match_prediction_coverage_denominator":
                total_predictions,
            "required_keyword_prediction_coverage":
                keyword_prediction_count / total_predictions,
            "required_keyword_prediction_coverage_numerator":
                keyword_prediction_count,
            "required_keyword_prediction_coverage_denominator":
                total_predictions,
        },
        "normalized_exact_match_accuracy": exact_micro["value"],
        "normalized_exact_match_accuracy_macro": exact_macro["value"],
        "required_keyword_coverage": keyword_micro["value"],
        "required_keyword_coverage_macro": keyword_macro["value"],
        "metric_basis": {
            "normalized_exact_match": {"micro": exact_micro,
                                       "macro": exact_macro},
            "required_keyword_coverage": {"micro": keyword_micro,
                                          "macro": keyword_macro},
        },
        "scored_runs": {"normalized_exact_match": len(exact_scores),
                        "required_keyword_coverage": len(keyword_scores)},
        "latency": latency_summary(latencies, total_predictions),
        "repeatability": {
            "mean_repeatability":
                mean(repeated_scores) if repeated_scores else None,
            "repeated_groups": len(repeated_scores),
            "singleton_groups": singleton_groups,
            "predictions_in_repeated_groups": predictions_in_repeated,
            "predictions_in_singleton_groups":
                total_predictions - predictions_in_repeated,
        },
        "tokens": tokens,
        "pricing": {
            "input_price_per_1k": input_price_per_1k,
            "output_price_per_1k": output_price_per_1k,
            "specified": pricing_specified,
        },
        "cost": cost,
        "estimated_cost_usd": cost["estimated_total_usd"],
        "by_model": _by_model(model_runs, pricing_specified,
                              input_price_per_1k, output_price_per_1k,
                              strict_exact_match)
                    if any(p.get("model") for p in predictions) else {},
        "per_case": per_case,
        "failures": failures,
    }


def _by_model(model_runs: dict[str | None, list[dict]], pricing_specified: bool,
              input_price_per_1k: float | None,
              output_price_per_1k: float | None,
              strict_exact_match: bool) -> dict:
    """Per-model accuracy, latency, repeatability, and cost.

    Repeatability is grouped by case and config within each model, so a
    file mixing models never treats two models' answers to one case as
    repeated runs of one configuration.
    """
    summary = {}
    for model in sorted(model_runs, key=_model_label):
        entries = model_runs[model]
        runs = [e["run"] for e in entries]
        if strict_exact_match:
            exact = [1.0 if e["case"]["expected"] == e["run"]["output"] else 0.0
                     for e in entries if e["case"].get("expected") is not None]
        else:
            exact = [1.0 if normalized_exact_match(e["case"]["expected"],
                                                   e["run"]["output"]) else 0.0
                     for e in entries if e["case"].get("expected") is not None]
        keyword = [required_keyword_coverage(e["case"]["keywords"],
                                             e["run"]["output"])
                   for e in entries if e["case"].get("keywords")]
        latencies = [float(run["latency_ms"]) for run in runs
                     if run.get("latency_ms") is not None]
        model_groups: dict[tuple[str, tuple[str, str]], list[str]] = defaultdict(list)
        for entry in entries:
            model_groups[(entry["case"]["id"],
                          _config_key(entry["run"]))].append(
                              entry["run"]["output"])
        repeated = [repeatability_score(outputs)
                    for outputs in model_groups.values() if len(outputs) > 1]
        tokens = _token_block(runs)
        cost = _cost_block(
            pricing_specified, tokens["known_input_tokens"],
            tokens["known_output_tokens"], len(runs),
            tokens["predictions_missing_either_token_count"],
            tokens["predictions_with_any_token_count"],
            input_price_per_1k, output_price_per_1k)
        summary[_model_label(model)] = {
            "predictions": len(entries),
            "cases": len({e["case"]["id"] for e in entries}),
            "normalized_exact_match_accuracy":
                mean(exact) if exact else None,
            "required_keyword_coverage": mean(keyword) if keyword else None,
            "latency": latency_summary(latencies, len(runs)),
            "repeatability": {
                "mean_repeatability": mean(repeated) if repeated else None,
                "repeated_groups": len(repeated),
                "singleton_groups": sum(1 for outputs in model_groups.values()
                                        if len(outputs) == 1),
            },
            "tokens": tokens,
            "cost": cost,
            "estimated_cost_usd": cost["estimated_total_usd"],
        }
    return summary


# --------------------------------------------------------------------------
# Baseline report validation: a fabricated or malformed report must not
# silently produce comparison deltas
# --------------------------------------------------------------------------

def _is_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_fraction(report: dict, field: str, label: str,
                    required: bool = True) -> None:
    if field not in report:
        if required:
            raise EvaluationError(f"{label}: missing required field {field!r}")
        return
    value = report[field]
    if value is not None and not (_is_number(value) and 0 <= value <= 1):
        raise EvaluationError(f"{label}: {field} must be null or a number "
                              f"between 0 and 1, got {value!r}")


def _check_non_negative_or_null(container: dict, field: str, label: str) -> None:
    if field not in container:
        raise EvaluationError(f"{label}: missing required field {field!r}")
    value = container[field]
    if value is not None and not (_is_number(value) and value >= 0):
        raise EvaluationError(f"{label}: {field} must be null or a finite "
                              f"non-negative number, got {value!r}")


def _require_fields(container: dict, fields: tuple[str, ...], label: str) -> None:
    if not isinstance(container, dict):
        raise EvaluationError(f"{label} must be a JSON object")
    for field in fields:
        if field not in container:
            raise EvaluationError(f"{label}: missing required field {field!r}")


def _validate_latency_block(latency: object, label: str,
                            total_predictions: int | None = None) -> None:
    _require_fields(latency, ("count", "missing", "total_predictions",
                              "coverage", "complete", "mean_ms", "median_ms",
                              "p95_ms", "p95_sample_size", "p95_is_maximum",
                              "max_ms"), label)
    for field in ("count", "missing", "total_predictions", "p95_sample_size"):
        if not _is_count(latency[field]):
            raise EvaluationError(f"{label}: {field} must be a non-negative "
                                  f"integer, got {latency[field]!r}")
    if latency["count"] + latency["missing"] != latency["total_predictions"]:
        raise EvaluationError(f"{label}: latency count plus missing must "
                              "equal total_predictions")
    if total_predictions is not None \
            and latency["total_predictions"] != total_predictions:
        raise EvaluationError(f"{label}: latency total_predictions does not "
                              "match the report prediction count")
    if latency["p95_sample_size"] != latency["count"]:
        raise EvaluationError(f"{label}: p95_sample_size must equal the "
                              "latency count")
    if not isinstance(latency["complete"], bool) \
            or latency["complete"] != (latency["total_predictions"] > 0
                                       and latency["missing"] == 0):
        raise EvaluationError(f"{label}: latency complete flag is inconsistent "
                              "with its counts")
    if not isinstance(latency["p95_is_maximum"], bool) \
            or latency["p95_is_maximum"] != (0 < latency["count"] < 20):
        raise EvaluationError(f"{label}: p95_is_maximum must be true exactly "
                              "when fewer than 20 latency values were reported")
    _check_fraction(latency, "coverage", label)
    if latency["total_predictions"] == 0:
        if latency["coverage"] is not None:
            raise EvaluationError(f"{label}: latency coverage must be null "
                                  "when there are no predictions")
    elif latency["coverage"] is None or abs(
            latency["coverage"]
            - latency["count"] / latency["total_predictions"]) > 1e-9:
        raise EvaluationError(f"{label}: latency coverage is inconsistent "
                              "with its counts")
    for field in ("mean_ms", "median_ms", "p95_ms", "max_ms"):
        _check_non_negative_or_null(latency, field, label)
        if latency["count"] == 0 and latency[field] is not None:
            raise EvaluationError(f"{label}: {field} must be null when no "
                                  "latency was reported")
        if latency["count"] > 0 and latency[field] is None:
            raise EvaluationError(f"{label}: {field} must be a number when "
                                  "latency was reported")


def _validate_tokens_block(tokens: object, label: str,
                           total_predictions: int | None = None) -> None:
    fields = ("known_input_tokens", "known_output_tokens",
              "predictions_with_input_tokens",
              "predictions_missing_input_tokens",
              "predictions_with_output_tokens",
              "predictions_missing_output_tokens",
              "predictions_with_both_token_counts",
              "predictions_missing_either_token_count",
              "predictions_missing_both_token_counts",
              "predictions_with_any_token_count")
    _require_fields(tokens, fields, label)
    for field in fields:
        if not _is_count(tokens[field]):
            raise EvaluationError(f"{label}: {field} must be a non-negative "
                                  f"integer, got {tokens[field]!r}")
    if total_predictions is not None:
        for with_field, missing_field in (
                ("predictions_with_input_tokens",
                 "predictions_missing_input_tokens"),
                ("predictions_with_output_tokens",
                 "predictions_missing_output_tokens"),
                ("predictions_with_both_token_counts",
                 "predictions_missing_either_token_count"),
                ("predictions_with_any_token_count",
                 "predictions_missing_both_token_counts")):
            if tokens[with_field] + tokens[missing_field] != total_predictions:
                raise EvaluationError(
                    f"{label}: {with_field} plus {missing_field} must equal "
                    "the prediction count")


def _validate_cost_block(cost: object, pricing: object, tokens: dict,
                         total_predictions: int, label: str) -> None:
    _require_fields(cost, ("state", "estimated_total_usd",
                           "known_subtotal_usd"), label)
    _require_fields(pricing, ("input_price_per_1k", "output_price_per_1k",
                              "specified"), label)
    for field in ("input_price_per_1k", "output_price_per_1k"):
        _check_non_negative_or_null(pricing, field, label)
    specified = pricing["input_price_per_1k"] is not None \
        and pricing["output_price_per_1k"] is not None
    if not isinstance(pricing["specified"], bool) \
            or pricing["specified"] != specified:
        raise EvaluationError(f"{label}: pricing specified flag is "
                              "inconsistent with the prices")
    if cost["state"] not in _COST_STATES:
        raise EvaluationError(f"{label}: cost state must be one of "
                              f"{', '.join(_COST_STATES)}, got {cost['state']!r}")
    _check_non_negative_or_null(cost, "estimated_total_usd", label)
    _check_non_negative_or_null(cost, "known_subtotal_usd", label)
    expected = _cost_block(
        specified, tokens["known_input_tokens"],
        tokens["known_output_tokens"], total_predictions,
        tokens["predictions_missing_either_token_count"],
        tokens["predictions_with_any_token_count"],
        pricing["input_price_per_1k"], pricing["output_price_per_1k"])
    if cost["state"] != expected["state"]:
        raise EvaluationError(
            f"{label}: cost state {cost['state']!r} is inconsistent with "
            f"pricing and token completeness (expected {expected['state']!r})")
    for field in ("estimated_total_usd", "known_subtotal_usd"):
        actual, wanted = cost[field], expected[field]
        if (actual is None) != (wanted is None) or (
                actual is not None and abs(actual - wanted) > 1e-9):
            raise EvaluationError(f"{label}: cost {field} is inconsistent "
                                  "with pricing and known token totals")


def _validate_dataset_block(dataset: object, case_count: int,
                            label: str) -> None:
    _require_fields(dataset, ("fingerprint", "case_count", "cases"), label)
    if not _is_count(dataset["case_count"]) \
            or dataset["case_count"] != case_count:
        raise EvaluationError(f"{label}: dataset case_count must equal the "
                              "report case count")
    entries = dataset["cases"]
    if not isinstance(entries, list) or len(entries) != case_count:
        raise EvaluationError(f"{label}: dataset cases must list every case")
    ids = []
    for entry in entries:
        _require_fields(entry, ("id", "content_hash"), label)
        if not isinstance(entry["id"], str) or not entry["id"].strip():
            raise EvaluationError(f"{label}: dataset case id must be a "
                                  "non-empty string")
        content_hash = entry["content_hash"]
        if not isinstance(content_hash, str) \
                or not re.fullmatch(r"[0-9a-f]{64}", content_hash):
            raise EvaluationError(f"{label}: dataset content_hash for case "
                                  f"{entry['id']!r} must be a SHA-256 hex digest")
        ids.append(entry["id"])
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        raise EvaluationError(f"{label}: dataset cases must be unique and "
                              "sorted by case id")
    payload = "\n".join(f"{entry['id']}:{entry['content_hash']}"
                        for entry in entries)
    fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if dataset["fingerprint"] != fingerprint:
        raise EvaluationError(f"{label}: dataset fingerprint does not match "
                              "its per-case content hashes")


def validate_report(report: dict, label: str = "report") -> dict:
    """Validate that a report has this toolkit's schema and sane values.

    This is the gate a baseline must pass before any delta is computed:
    schema version, required fields, metric types and bounds, nested
    latency, token, pricing, cost, coverage, and dataset blocks, and
    internal consistency between counts, coverage, cost state, and the
    dataset fingerprint. A hand-written JSON file with a few plausible
    metric names is rejected, not diffed.
    """
    if not isinstance(report, dict):
        raise EvaluationError(f"{label} must be a JSON object produced by "
                              "this toolkit (--format json)")
    required = ("schema_version", "exact_match_mode", "dataset", "cases",
                "predictions", "cases_with_predictions", "coverage",
                "normalized_exact_match_accuracy",
                "normalized_exact_match_accuracy_macro",
                "required_keyword_coverage",
                "required_keyword_coverage_macro", "metric_basis",
                "scored_runs", "latency", "repeatability", "tokens",
                "pricing", "cost", "estimated_cost_usd", "by_model",
                "per_case", "failures")
    _require_fields(report, required, label)
    if report["schema_version"] != SCHEMA_VERSION \
            or isinstance(report["schema_version"], bool):
        raise EvaluationError(
            f"{label}: schema_version must be {SCHEMA_VERSION}, got "
            f"{report['schema_version']!r}; regenerate the baseline with "
            "this version of the toolkit")
    if report["exact_match_mode"] not in ("normalized", "strict"):
        raise EvaluationError(f"{label}: exact_match_mode must be "
                              "'normalized' or 'strict'")
    for field in ("cases", "predictions", "cases_with_predictions"):
        if not _is_count(report[field]):
            raise EvaluationError(f"{label}: {field} must be a non-negative "
                                  f"integer, got {report[field]!r}")
    if report["cases"] < 1 or report["predictions"] < 1:
        raise EvaluationError(f"{label}: cases and predictions must be at "
                              "least 1")
    if report["cases_with_predictions"] > report["cases"]:
        raise EvaluationError(f"{label}: cases_with_predictions cannot "
                              "exceed cases")
    for field in ("normalized_exact_match_accuracy",
                  "normalized_exact_match_accuracy_macro",
                  "required_keyword_coverage",
                  "required_keyword_coverage_macro"):
        _check_fraction(report, field, label)
    _check_non_negative_or_null(report, "estimated_cost_usd", label)

    coverage = report["coverage"]
    _require_fields(coverage, (
        "case_coverage", "case_coverage_numerator",
        "case_coverage_denominator",
        "normalized_exact_match_prediction_coverage",
        "normalized_exact_match_prediction_coverage_numerator",
        "normalized_exact_match_prediction_coverage_denominator",
        "required_keyword_prediction_coverage",
        "required_keyword_prediction_coverage_numerator",
        "required_keyword_prediction_coverage_denominator"), label)
    for prefix, denominator in (
            ("case_coverage", report["cases"]),
            ("normalized_exact_match_prediction_coverage",
             report["predictions"]),
            ("required_keyword_prediction_coverage", report["predictions"])):
        _check_fraction(coverage, prefix, label)
        if coverage[prefix] is None:
            raise EvaluationError(f"{label}: coverage {prefix} must be a number")
        numerator = coverage[f"{prefix}_numerator"]
        if not _is_count(numerator) or numerator > denominator \
                or coverage[f"{prefix}_denominator"] != denominator:
            raise EvaluationError(f"{label}: coverage {prefix} numerator and "
                                  "denominator are inconsistent with the "
                                  "report counts")
        if abs(coverage[prefix] - numerator / denominator) > 1e-9:
            raise EvaluationError(f"{label}: coverage {prefix} is "
                                  "inconsistent with its numerator and "
                                  "denominator")
    if coverage["case_coverage_numerator"] != report["cases_with_predictions"]:
        raise EvaluationError(f"{label}: case coverage numerator must equal "
                              "cases_with_predictions")

    basis = report["metric_basis"]
    _require_fields(basis, ("normalized_exact_match",
                            "required_keyword_coverage"), label)
    for metric, headline, macro in (
            ("normalized_exact_match", "normalized_exact_match_accuracy",
             "normalized_exact_match_accuracy_macro"),
            ("required_keyword_coverage", "required_keyword_coverage",
             "required_keyword_coverage_macro")):
        _require_fields(basis[metric], ("micro", "macro"), label)
        for kind, field in (("micro", headline), ("macro", macro)):
            block = basis[metric][kind]
            _require_fields(block, ("numerator", "denominator", "value"),
                            label)
            if not _is_number(block["numerator"]) \
                    or not _is_count(block["denominator"]):
                raise EvaluationError(f"{label}: metric_basis {metric} {kind} "
                                      "numerator and denominator are malformed")
            _check_fraction(block, "value", label)
            if block["denominator"] == 0:
                if block["value"] is not None or report[field] is not None:
                    raise EvaluationError(
                        f"{label}: {field} must be null when nothing was scored")
            elif block["value"] is None or abs(
                    block["value"]
                    - block["numerator"] / block["denominator"]) > 1e-9 \
                    or report[field] is None \
                    or abs(report[field] - block["value"]) > 1e-9:
                raise EvaluationError(f"{label}: metric_basis {metric} {kind} "
                                      "is inconsistent with the headline value")

    scored = report["scored_runs"]
    _require_fields(scored, ("normalized_exact_match",
                             "required_keyword_coverage"), label)
    for field in scored:
        if not _is_count(scored[field]) \
                or scored[field] > report["predictions"]:
            raise EvaluationError(f"{label}: scored_runs {field} must be a "
                                  "count no larger than predictions")
    if scored["normalized_exact_match"] != \
            basis["normalized_exact_match"]["micro"]["denominator"] \
            or scored["required_keyword_coverage"] != \
            basis["required_keyword_coverage"]["micro"]["denominator"]:
        raise EvaluationError(f"{label}: scored_runs must match the micro "
                              "metric denominators")

    _validate_latency_block(report["latency"], label, report["predictions"])
    repeatability = report["repeatability"]
    _require_fields(repeatability, ("mean_repeatability", "repeated_groups",
                                    "singleton_groups",
                                    "predictions_in_repeated_groups",
                                    "predictions_in_singleton_groups"), label)
    _check_fraction(repeatability, "mean_repeatability", label)
    for field in ("repeated_groups", "singleton_groups",
                  "predictions_in_repeated_groups",
                  "predictions_in_singleton_groups"):
        if not _is_count(repeatability[field]):
            raise EvaluationError(f"{label}: repeatability {field} must be a "
                                  "non-negative integer")
    if repeatability["predictions_in_repeated_groups"] \
            + repeatability["predictions_in_singleton_groups"] \
            != report["predictions"]:
        raise EvaluationError(f"{label}: repeatability prediction counts must "
                              "add up to predictions")
    if (repeatability["repeated_groups"] == 0) != \
            (repeatability["mean_repeatability"] is None):
        raise EvaluationError(f"{label}: mean_repeatability must be null "
                              "exactly when there are no repeated groups")

    _validate_tokens_block(report["tokens"], label, report["predictions"])
    _validate_cost_block(report["cost"], report["pricing"], report["tokens"],
                         report["predictions"], label)
    if report["estimated_cost_usd"] != report["cost"]["estimated_total_usd"]:
        raise EvaluationError(f"{label}: estimated_cost_usd must match the "
                              "cost block total (null when unknown)")

    _validate_dataset_block(report["dataset"], report["cases"], label)
    if not isinstance(report["per_case"], list) \
            or len(report["per_case"]) != report["cases"]:
        raise EvaluationError(f"{label}: per_case must list every case")
    dataset_hashes = {entry["id"]: entry["content_hash"]
                      for entry in report["dataset"]["cases"]}
    dataset_ids = list(dataset_hashes)
    per_case_ids = []
    total_runs = 0
    cases_with_runs = 0
    exact_runs = keyword_runs = exact_cases = keyword_cases = 0
    for case in report["per_case"]:
        _require_fields(case, ("id", "runs", "status", "expected", "keywords",
                               "normalized_exact_match_rate",
                               "required_keyword_coverage", "repeatability",
                               "cost_state", "estimated_cost_usd"), label)
        if not isinstance(case["id"], str) or not _is_count(case["runs"]):
            raise EvaluationError(f"{label}: per_case entries need a string "
                                  "id and a run count")
        if case["status"] not in ("scored", "missing_predictions"):
            raise EvaluationError(f"{label}: per_case status is invalid")
        runs = case["runs"]
        if (case["status"] == "scored") != (runs > 0):
            raise EvaluationError(f"{label}: per_case status is inconsistent with runs")
        total_runs += runs
        cases_with_runs += bool(runs)
        scoring_case = {"id": case["id"], "keywords": case["keywords"]}
        if case["expected"] is not None:
            scoring_case["expected"] = case["expected"]
        if not isinstance(case["keywords"], list):
            raise EvaluationError(f"{label}: per_case keywords must be a list")
        _validate_cases([scoring_case])
        if _case_content_hash(scoring_case) != dataset_hashes.get(case["id"]):
            raise EvaluationError(f"{label}: per_case content hash does not match dataset for {case['id']!r}")
        _check_fraction(case, "normalized_exact_match_rate", label)
        _check_fraction(case, "required_keyword_coverage", label)
        has_exact = runs > 0 and case["expected"] is not None
        has_keywords = runs > 0 and bool(case["keywords"])
        if (case["normalized_exact_match_rate"] is not None) != has_exact or (
                case["required_keyword_coverage"] is not None) != has_keywords:
            raise EvaluationError(f"{label}: per_case score availability is inconsistent with runs and scoring criteria")
        if has_exact:
            exact_runs += runs
            exact_cases += 1
        if has_keywords:
            keyword_runs += runs
            keyword_cases += 1
        _check_fraction(case, "repeatability", label)
        if case["cost_state"] not in _COST_STATES:
            raise EvaluationError(f"{label}: per_case cost_state is invalid")
        _check_non_negative_or_null(case, "estimated_cost_usd", label)
        if (case["cost_state"] == "complete") != \
                (case["estimated_cost_usd"] is not None):
            raise EvaluationError(f"{label}: per_case cost total must be a "
                                  "number exactly when its cost is complete")
        per_case_ids.append(case["id"])
    if sorted(per_case_ids) != dataset_ids:
        raise EvaluationError(f"{label}: per_case ids must match the dataset "
                              "case ids")
    if total_runs != report["predictions"] or cases_with_runs != report["cases_with_predictions"]:
        raise EvaluationError(f"{label}: per_case run counts do not match report prediction counts")
    for metric, coverage_prefix, run_count, case_count in (
            ("normalized_exact_match", "normalized_exact_match", exact_runs, exact_cases),
            ("required_keyword_coverage", "required_keyword", keyword_runs, keyword_cases)):
        if (scored[metric] != run_count
                or basis[metric]["macro"]["denominator"] != case_count
                or coverage[f"{coverage_prefix}_prediction_coverage_numerator"] != run_count):
            raise EvaluationError(f"{label}: per_case scoring counts do not match {metric} denominators")
    if not isinstance(report["failures"], list):
        raise EvaluationError(f"{label}: failures must be a list")
    if not isinstance(report["by_model"], dict):
        raise EvaluationError(f"{label}: by_model must be an object")
    for model, stats in report["by_model"].items():
        _require_fields(stats, ("predictions", "cases",
                                "normalized_exact_match_accuracy",
                                "required_keyword_coverage", "latency",
                                "repeatability", "tokens", "cost",
                                "estimated_cost_usd"), label)
        if not _is_count(stats["predictions"]) \
                or not _is_count(stats["cases"]):
            raise EvaluationError(f"{label}: by_model {model!r} counts are "
                                  "malformed")
        _check_fraction(stats, "normalized_exact_match_accuracy", label)
        _check_fraction(stats, "required_keyword_coverage", label)
        _validate_latency_block(stats["latency"], label, stats["predictions"])
        _validate_tokens_block(stats["tokens"], label, stats["predictions"])
        _validate_cost_block(stats["cost"], report["pricing"], stats["tokens"],
                             stats["predictions"], label)
        if stats["estimated_cost_usd"] != stats["cost"]["estimated_total_usd"]:
            raise EvaluationError(f"{label}: by_model {model!r} cost total "
                                  "is inconsistent")
    return report


# --------------------------------------------------------------------------
# Thresholds (CI gates) and run-to-run comparison
# --------------------------------------------------------------------------

# metric name -> (report lookup, "min" or "max")
_THRESHOLD_METRICS = {
    "normalized_exact_match_accuracy":
        (lambda r: r.get("normalized_exact_match_accuracy"), "min"),
    "required_keyword_coverage":
        (lambda r: r.get("required_keyword_coverage"), "min"),
    "case_coverage":
        (lambda r: (r.get("coverage") or {}).get("case_coverage"), "min"),
    "mean_repeatability":
        (lambda r: (r.get("repeatability") or {}).get("mean_repeatability"),
         "min"),
    "latency_p95_ms":
        (lambda r: (r.get("latency") or {}).get("p95_ms"), "max"),
    "estimated_cost_usd":
        (lambda r: r.get("estimated_cost_usd"), "max"),
}


def check_thresholds(report: dict, thresholds: dict[str, float],
                     min_latency_coverage: float | None = None) -> list[dict]:
    """Check pass/fail gates against a report, using raw values.

    Each result has a status of pass, fail, or indeterminate. A metric
    that could not be measured, a cost total that is not complete, or a
    p95 built from partial latency telemetry is indeterminate: in CI,
    "we could not verify it" must not look like a pass, and passed is
    False for indeterminate results. Partial latency can pass only when
    the caller explicitly sets min_latency_coverage and the reported
    latency coverage meets it. No rounding happens before a decision.
    """
    if min_latency_coverage is not None and (
            not _is_number(min_latency_coverage)
            or not 0 < min_latency_coverage <= 1):
        raise EvaluationError("min_latency_coverage must be a fraction in "
                              f"(0, 1], got {min_latency_coverage!r}")
    results = []
    for metric, threshold in thresholds.items():
        if metric not in _THRESHOLD_METRICS:
            raise EvaluationError(
                f"unknown threshold metric {metric!r}; choose from "
                + ", ".join(sorted(_THRESHOLD_METRICS)))
        if not _is_number(threshold) or threshold < 0:
            raise EvaluationError(f"threshold for {metric} must be a finite "
                                  f"non-negative number, got {threshold!r}")
        lookup, direction = _THRESHOLD_METRICS[metric]
        actual = lookup(report)
        status = None
        reason = None
        if metric == "estimated_cost_usd":
            state = (report.get("cost") or {}).get("state")
            if state != "complete" or actual is None:
                status = "indeterminate"
                reason = (f"cost is {state or 'unknown'}, not complete; "
                          "missing token counts or unspecified pricing "
                          "cannot pass a cost gate")
                actual = None
        elif metric == "latency_p95_ms":
            latency = report.get("latency") or {}
            coverage = latency.get("coverage")
            if actual is None or not latency.get("count"):
                status = "indeterminate"
                reason = "no latency was reported"
                actual = None
            elif latency.get("missing"):
                if min_latency_coverage is None:
                    status = "indeterminate"
                    reason = (f"latency telemetry is partial "
                              f"({latency.get('count')} of "
                              f"{latency.get('total_predictions')} "
                              "predictions); set an explicit minimum "
                              "latency coverage to gate on partial data")
                elif coverage is None or coverage < min_latency_coverage:
                    status = "indeterminate"
                    reason = (f"latency coverage {coverage} is below the "
                              f"explicit minimum {min_latency_coverage}")
        if status is None:
            if actual is None or not _is_number(actual):
                status = "indeterminate"
                reason = "metric was not measured"
                actual = None
            elif direction == "min":
                status = "pass" if actual >= threshold else "fail"
            else:
                status = "pass" if actual <= threshold else "fail"
        results.append({"metric": metric, "direction": direction,
                        "threshold": threshold, "actual": actual,
                        "passed": status == "pass", "status": status,
                        "reason": reason})
    return results


def compare_reports(baseline: dict, current: dict) -> dict:
    """Metric-by-metric deltas between two reports (current minus baseline).

    Both reports must pass validate_report, must use the same exact-match
    mode, and must describe the same dataset: identical case ids with
    identical expected answers and keywords, proven by the dataset
    fingerprint. Aggregate deltas other than case coverage also require
    identical per-case run counts; latency and cost require complete telemetry.
    Incomparable entries retain descriptive values but have null deltas and
    reasons. Deltas are raw and unrounded.
    """
    validate_report(baseline, label="baseline report")
    validate_report(current, label="current report")
    if baseline["exact_match_mode"] != current["exact_match_mode"]:
        raise EvaluationError(
            "cannot compare reports with different exact-match modes "
            f"({baseline['exact_match_mode']} vs "
            f"{current['exact_match_mode']})")
    if baseline["dataset"]["fingerprint"] != current["dataset"]["fingerprint"]:
        baseline_hashes = {entry["id"]: entry["content_hash"]
                           for entry in baseline["dataset"]["cases"]}
        current_hashes = {entry["id"]: entry["content_hash"]
                          for entry in current["dataset"]["cases"]}
        added = sorted(set(current_hashes) - set(baseline_hashes))
        removed = sorted(set(baseline_hashes) - set(current_hashes))
        changed = sorted(case_id for case_id in
                         set(baseline_hashes) & set(current_hashes)
                         if baseline_hashes[case_id] != current_hashes[case_id])
        details = []
        if changed:
            details.append("changed expected answers or keywords for: "
                           + ", ".join(changed))
        if added:
            details.append("added cases: " + ", ".join(added))
        if removed:
            details.append("removed cases: " + ", ".join(removed))
        raise EvaluationError(
            "baseline and current reports describe different datasets ("
            + "; ".join(details) + "); comparison requires a matched dataset")
    baseline_counts = {case["id"]: case["runs"] for case in baseline["per_case"]}
    current_counts = {case["id"]: case["runs"] for case in current["per_case"]}
    matched_workload = baseline_counts == current_counts
    workload_reason = ("per-case run counts differ; aggregate metrics require "
                       "the same workload, including missing cases")
    comparison = {}
    for metric, (lookup, _direction) in _THRESHOLD_METRICS.items():
        if metric == "estimated_cost_usd":
            continue
        before, after = lookup(baseline), lookup(current)
        if before is None and after is None:
            continue
        reason = None
        if metric != "case_coverage" and not matched_workload:
            reason = workload_reason
        elif metric == "latency_p95_ms" and not (
                baseline["latency"]["complete"] and current["latency"]["complete"]):
            reason = "latency comparison requires complete telemetry in both reports"
        elif metric == "mean_repeatability" and (
                baseline["repeatability"]["repeated_groups"],
                baseline["repeatability"]["predictions_in_repeated_groups"]) != (
                current["repeatability"]["repeated_groups"],
                current["repeatability"]["predictions_in_repeated_groups"]):
            reason = "repeatability group counts or repeated prediction counts differ"
        elif not (_is_number(before) and _is_number(after)):
            reason = "metric was not measured in both reports"
        delta = after - before if reason is None else None
        comparison[metric] = {"baseline": before, "current": after,
                              "delta": delta, "comparable": delta is not None}
        if reason is not None:
            comparison[metric]["reason"] = reason
    baseline_cost = baseline["cost"]
    current_cost = current["cost"]
    complete_cost = (baseline_cost["state"] == "complete"
                     and current_cost["state"] == "complete")
    reason = None
    if not matched_workload:
        reason = workload_reason
    elif not complete_cost:
        reason = ("cost delta requires complete token counts and specified "
                  "pricing in both reports; unknown cost is not zero")
    comparison["estimated_cost_usd"] = {
        "baseline": baseline_cost["estimated_total_usd"],
        "current": current_cost["estimated_total_usd"],
        "delta": (current_cost["estimated_total_usd"]
                  - baseline_cost["estimated_total_usd"] if reason is None else None),
        "comparable": reason is None,
        "baseline_cost_state": baseline_cost["state"],
        "current_cost_state": current_cost["state"],
    }
    if reason is not None:
        comparison["estimated_cost_usd"]["reason"] = reason
    return comparison


# --------------------------------------------------------------------------
# Report rendering: rounding happens here, and only here
# --------------------------------------------------------------------------

def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _num(value: float | None, suffix: str = "") -> str:
    return "n/a" if value is None else f"{value:g}{suffix}"


def _ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}"


def _cell(text: object, limit: int = 160) -> str:
    """Make arbitrary text safe for a Markdown table cell."""
    rendered = str(text).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    if len(rendered) > limit:
        rendered = rendered[:limit - 3] + "..."
    return rendered


def _cost_text(report: dict) -> str:
    cost = report["cost"]
    pricing = report["pricing"]
    if cost["state"] == "complete":
        return f"${cost['estimated_total_usd']:.4f}"
    if not pricing["specified"]:
        return ("n/a (pricing not fully specified; pass both "
                "--input-price-per-1k and --output-price-per-1k, using 0 "
                "for a side that is explicitly free)")
    if cost["state"] == "partial":
        tokens = report["tokens"]
        return (f"unknown (partial token counts: "
                f"{tokens['predictions_missing_input_tokens']} prediction(s) "
                f"missing input tokens, "
                f"{tokens['predictions_missing_output_tokens']} missing "
                f"output tokens; known subtotal "
                f"${cost['known_subtotal_usd']:.4f} is not the total)")
    return "unknown (no token counts reported)"


def _basis_text(basis: dict, unit: str) -> str:
    numerator = basis["numerator"]
    rendered = f"{numerator:g}" if float(numerator).is_integer() \
        else f"{numerator:.3f}"
    return f"{rendered}/{basis['denominator']} {unit}"


def report_to_markdown(report: dict) -> str:
    latency = report["latency"]
    coverage = report["coverage"]
    basis = report["metric_basis"]
    exact_label = "Strict exact match" if report["exact_match_mode"] == "strict" \
        else "Normalized exact match"
    p95_note = ""
    if latency["p95_is_maximum"]:
        p95_note = (f"; p95 is the maximum because fewer than 20 latency "
                    f"values were reported")
    latency_text = (
        f"{_ms(latency['mean_ms'])} / {_ms(latency['median_ms'])} / "
        f"{_ms(latency['p95_ms'])} / {_ms(latency['max_ms'])} ms "
        f"(n={latency['count']} of {latency['total_predictions']}, "
        f"coverage {_pct(latency['coverage'])}{p95_note})")
    repeatability = report["repeatability"]
    tokens = report["tokens"]
    lines = [
        "# Agent Evaluation Report",
        "",
        "Offline deterministic scoring of recorded outputs. No model was "
        "called and no model judge was used.",
        "",
        f"Cases: {report['cases']} ({report['cases_with_predictions']} with "
        f"predictions, case coverage {_pct(coverage['case_coverage'])})  ",
        f"Predictions evaluated: {report['predictions']}  ",
        f"Dataset fingerprint: `{report['dataset']['fingerprint'][:16]}...` "
        f"(canonical by case id, over expected answers and keywords)",
        "",
        "## Summary",
        "",
        "| Metric | Value | Basis |",
        "|---|---|---|",
        f"| {exact_label} accuracy (micro, per scored run) | "
        f"{_pct(report['normalized_exact_match_accuracy'])} | "
        f"{_basis_text(basis['normalized_exact_match']['micro'], 'scored runs')} |",
        f"| {exact_label} accuracy (macro, per scored case) | "
        f"{_pct(report['normalized_exact_match_accuracy_macro'])} | "
        f"{_basis_text(basis['normalized_exact_match']['macro'], 'scored cases')} |",
        f"| Required-keyword coverage (micro, per scored run) | "
        f"{_pct(report['required_keyword_coverage'])} | "
        f"{_basis_text(basis['required_keyword_coverage']['micro'], 'scored runs')} |",
        f"| Required-keyword coverage (macro, per scored case) | "
        f"{_pct(report['required_keyword_coverage_macro'])} | "
        f"{_basis_text(basis['required_keyword_coverage']['macro'], 'scored cases')} |",
        f"| Case coverage | {_pct(coverage['case_coverage'])} | "
        f"{coverage['case_coverage_numerator']}/"
        f"{coverage['case_coverage_denominator']} cases |",
        f"| Exact-match prediction coverage | "
        f"{_pct(coverage['normalized_exact_match_prediction_coverage'])} | "
        f"{coverage['normalized_exact_match_prediction_coverage_numerator']}/"
        f"{coverage['normalized_exact_match_prediction_coverage_denominator']} "
        "predictions |",
        f"| Required-keyword prediction coverage | "
        f"{_pct(coverage['required_keyword_prediction_coverage'])} | "
        f"{coverage['required_keyword_prediction_coverage_numerator']}/"
        f"{coverage['required_keyword_prediction_coverage_denominator']} "
        "predictions |",
        f"| Latency mean / median / p95 / max | {latency_text} | "
        f"{latency['count']}/{latency['total_predictions']} predictions |",
        f"| Mean repeatability | {_pct(repeatability['mean_repeatability'])} | "
        f"{repeatability['repeated_groups']} repeated group(s) by case, "
        f"model, and config; {repeatability['singleton_groups']} singleton "
        "group(s) excluded |",
        f"| Known tokens | {tokens['known_input_tokens']} input, "
        f"{tokens['known_output_tokens']} output | "
        f"input counts on {tokens['predictions_with_input_tokens']}/"
        f"{report['predictions']} predictions, output counts on "
        f"{tokens['predictions_with_output_tokens']}/"
        f"{report['predictions']} |",
        f"| Estimated cost ({report['cost']['state']}) | {_cost_text(report)} | "
        "see cost state; unknown totals are never shown as zero |",
        "",
        "Required-keyword coverage is recall of required keywords, not "
        "accuracy: extra wrong content does not lower it and negation is "
        "invisible to it (\"not Paris\" contains \"paris\"). Repeatability "
        "is output stability across repeated runs of the same case, model, "
        "and config, not correctness.",
        "",
        "## Per case",
        "",
        "| Case | Runs | Exact match | Required-keyword coverage | "
        "Repeatability | Distinct outputs | Mean latency |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for case in report["per_case"]:
        lines.append(
            f"| {_cell(case['id'])} | {case['runs']} | "
            f"{_pct(case['normalized_exact_match_rate'])} | "
            f"{_pct(case['required_keyword_coverage'])} | "
            f"{_pct(case['repeatability'])} | {case['distinct_outputs']} | "
            f"{_ms(case['mean_latency_ms'])}"
            f"{' ms' if case['mean_latency_ms'] is not None else ''} |")
    if report.get("by_model"):
        lines += ["", "## By model", "",
                  "| Model | Predictions | Exact match | "
                  "Required-keyword coverage | Latency mean / p95 | "
                  "Repeatability | Est. cost |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for model, stats in report["by_model"].items():
            model_latency = stats["latency"]
            if stats["cost"]["state"] == "complete":
                model_cost = f"${stats['estimated_cost_usd']:.4f}"
            else:
                model_cost = f"unknown ({stats['cost']['state']})"
            lines.append(
                f"| {_cell(model)} | {stats['predictions']} | "
                f"{_pct(stats['normalized_exact_match_accuracy'])} | "
                f"{_pct(stats['required_keyword_coverage'])} | "
                f"{_ms(model_latency['mean_ms'])} / "
                f"{_ms(model_latency['p95_ms'])} ms "
                f"(n={model_latency['count']}) | "
                f"{_pct(stats['repeatability']['mean_repeatability'])} | "
                f"{model_cost} |")
    lines += ["", "## Failures", ""]
    if not report["failures"]:
        lines.append("No failures. Every scored run matched.")
    else:
        lines += ["| Case | Run | Problem | Expected | Actual | Missing keywords |",
                  "|---|---:|---|---|---|---|"]
        for failure in report["failures"]:
            expected = "(none)" if failure["expected"] is None \
                else _cell(failure["expected"]) or "(empty)"
            if failure["output"] is None:
                actual = "(no prediction)"
            else:
                actual = _cell(failure["output"]) or "(empty output)"
            lines.append(
                f"| {_cell(failure['id'])} | {failure['run'] or '-'} | "
                f"{', '.join(failure['reasons'])} | {expected} | {actual} | "
                f"{_cell(', '.join(failure['missing_keywords'])) or '-'} |")
    if report.get("thresholds"):
        lines += ["", "## Thresholds", "",
                  "| Metric | Gate | Actual | Result |",
                  "|---|---|---:|---|"]
        for result in report["thresholds"]:
            gate = f"{'>=' if result['direction'] == 'min' else '<='} " \
                   f"{result['threshold']:g}"
            outcome = result["status"].upper()
            if result.get("reason"):
                outcome += f" ({_cell(result['reason'])})"
            lines.append(
                f"| {result['metric']} | {gate} | {_num(result['actual'])} | "
                f"{outcome} |")
    if report.get("comparison"):
        lines += ["", "## Comparison vs baseline", "",
                  "| Metric | Baseline | Current | Delta |",
                  "|---|---:|---:|---:|"]
        for metric, values in report["comparison"].items():
            delta = values["delta"]
            rendered_delta = "n/a (not comparable)" if delta is None \
                else f"{delta:+g}"
            if values.get("reason"):
                rendered_delta += f": {_cell(values['reason'])}"
            lines.append(
                f"| {metric} | {_num(values['baseline'])} | "
                f"{_num(values['current'])} | {rendered_delta} |")
    return "\n".join(lines) + "\n"


def report_to_csv(report: dict) -> str:
    """Per-case rows as CSV, for spreadsheets and further analysis.

    Unknown values are empty cells, never zero: an unknown cost total, an
    unmeasured rate, and repeatability for a case with no repeated group
    are all blank, with cost_state naming why the cost is unknown. Values
    are raw and unrounded.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["id", "status", "runs", "normalized_exact_match_rate",
                     "required_keyword_coverage", "repeatability",
                     "distinct_outputs", "mean_latency_ms", "latency_count",
                     "latency_missing", "known_input_tokens",
                     "predictions_missing_input_tokens", "known_output_tokens",
                     "predictions_missing_output_tokens", "cost_state",
                     "estimated_cost_usd", "known_cost_subtotal_usd",
                     "missing_keywords"])

    def cell(value):
        return "" if value is None else value

    for case in report["per_case"]:
        writer.writerow([
            case["id"], case["status"], case["runs"],
            cell(case["normalized_exact_match_rate"]),
            cell(case["required_keyword_coverage"]),
            cell(case["repeatability"]),
            case["distinct_outputs"],
            cell(case["mean_latency_ms"]),
            case["latency_count"], case["latency_missing"],
            case["known_input_tokens"],
            case["predictions_missing_input_tokens"],
            case["known_output_tokens"],
            case["predictions_missing_output_tokens"],
            case["cost_state"],
            cell(case["estimated_cost_usd"]),
            cell(case["known_cost_subtotal_usd"]),
            ";".join(case["missing_keywords"]),
        ])
    return buffer.getvalue()
