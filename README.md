# AI Agent Evaluation Toolkit

[![Tests](https://github.com/ethandacoder1/ai-agent-evaluation-toolkit/actions/workflows/tests.yml/badge.svg)](https://github.com/ethandacoder1/ai-agent-evaluation-toolkit/actions/workflows/tests.yml)

Offline deterministic scoring of recorded LLM and agent outputs. The
toolkit reads cases and predictions from JSON or JSONL files and scores
them with stated rules: normalized exact match, required-keyword
coverage, latency, repeatability across repeated runs, and token cost.
It does not call a model, does not use a model judge, and makes no
network requests. If your outputs were recorded by another system, this
scores the recording the same way every time.

Built by Ethan Zaydman, a Stevens Institute of Technology Artificial
Intelligence student, because "the agent seemed better" is not a
measurement. Standard-library Python, no dependencies, Python 3.10+.

## What it does, concretely

- Joins predictions to cases by id. Malformed data fails with the file,
  physical line number, record, and field named: duplicate case ids,
  unknown prediction ids, wrong types, negative or NaN latency, duplicate
  JSON keys, and more.
- Normalized exact match folds case and accents and treats most
  punctuation as a separator, so "Paris." matches "paris" and "epee"
  matches the accented spelling. It is not semantic equivalence: "C++"
  does not match "C", "1,2" does not match "12", a Unicode minus sign is
  a minus sign, "1.2.3" is one token, "42" does not match "42nd", and
  empty text does not match punctuation-only text. `--strict-exact-match`
  compares raw strings character for character instead.
- Required-keyword coverage is recall of required keywords, not accuracy.
  Keywords match as whole tokens (a phrase must appear as a contiguous
  run of tokens), so "cat" does not match "category". Extra wrong content
  does not lower the score, and negation is invisible: "not Paris"
  contains the keyword "paris". Read it as "did the required terms show
  up", nothing more.
- Micro and macro averages are both reported with numerators and
  denominators. Micro pools scored runs (sum of per-run scores over
  scored runs), so a case repeated 10 times counts 10 times. Macro
  averages within each scored case first, then averages case means with
  equal weight (sum of per-case means over scored cases).
- Coverage is split three ways: case coverage (cases with predictions
  over all cases), exact-match prediction coverage, and required-keyword
  prediction coverage. Cases with no predictions are excluded from
  accuracy denominators, so accuracy and coverage have to be read
  together.
- Latency reports mean, median, p95, and max with the sample size and
  telemetry coverage. p95 uses the nearest-rank method: with fewer than
  20 reported values, p95 is simply the maximum, and the report says so
  instead of implying precision the sample does not have.
- Repeatability groups runs by case, model identity, and configuration identity. Configuration identity distinguishes missing values, string labels, and structured objects,
  and reports how often runs in a group agree with the most common
  normalized answer. Singleton groups are excluded from the mean. This
  is output stability, not correctness: runs can agree on a wrong answer.
- Cost has three states. Complete means both prices were specified and
  every prediction reported both token counts, so the total is a number.
  Partial means some counts are known: a known subtotal is shown, but the
  total is unknown (null in JSON, empty in CSV, "unknown" in Markdown).
  Unavailable means pricing was not fully specified or no counts were
  reported. Unknown cost is never shown as zero, and an explicit price of
  0 (free) is different from omitting the price (unspecified).
- Threshold gates for CI exit 0 when every gate passes, 1 when a gate
  fails or is indeterminate (could not verify), and 2 for bad input or
  usage. Missing token counts cannot pass a cost gate. Partial latency
  cannot pass a p95 gate unless you explicitly set a minimum latency
  coverage. Gate decisions use raw, unrounded values.
- Run-to-run comparison validates the baseline report (schema version,
  metric types and bounds, nested blocks, internal consistency) and
  requires a matched dataset: a canonical fingerprint by case id over
  expected answers and keywords must match, so changing an expected
  answer refuses the comparison instead of producing a meaningless delta.
  Aggregate deltas require identical per-case run counts (except case
  coverage). Cost and latency also require complete telemetry.
- `--output` refuses to overwrite the cases, predictions, or baseline
  input files (resolved paths, symlinks, and hard links included) and
  writes atomically, so a failed write cannot truncate an existing
  report.

## Installation

```bash
git clone https://github.com/ethandacoder1/ai-agent-evaluation-toolkit.git
cd ai-agent-evaluation-toolkit
pip install -e .
```

No install is required to try it: `python -m eval_toolkit ...` works from
the repository root.

## Input format

Cases file (`.jsonl`, one object per line; a `.json` array or a single
object also works). Each case needs an `id` and at least one of `expected`
or `keywords`:

```json
{"id": "capital-france", "expected": "Paris", "keywords": ["paris"]}
{"id": "study-tip", "keywords": ["spaced repetition", "recall"]}
```

Predictions file. Repeat an id for repeated runs of the same case.
`latency_ms`, `input_tokens`, `output_tokens`, `model`, and `config`
(a string label or a JSON object such as `{"temperature": 0}`) are
optional; null is treated as missing. Config labels and structured objects
are distinct identities, as are absent models and literal model names.
In `by_model`, the missing-model key remains `(unspecified)`; literal
labels equal to that key or starting with a backslash are prefixed with
a backslash to avoid collisions. Per-case repeatability groups include
`config_kind` (`missing`, `label`, or `object`). Unknown extra fields such
as the prompt are ignored. Token
counts must be integers as providers report them; fractional or string
counts are rejected as data bugs.

```json
{"id": "capital-france", "output": "Paris", "latency_ms": 420, "input_tokens": 120, "output_tokens": 8}
{"id": "capital-france", "output": "The capital is Paris", "latency_ms": 610, "input_tokens": 120, "output_tokens": 14}
```

`.json` files contain one object or an array of objects; `.jsonl` files
contain one object per physical line (blank lines are ignored).

## Usage

```bash
agent-eval examples/cases.jsonl examples/predictions.jsonl \
  --input-price-per-1k 0.15 --output-price-per-1k 0.60
agent-eval examples/cases.jsonl examples/predictions.jsonl --format json
agent-eval examples/cases.jsonl examples/predictions.jsonl --format csv
agent-eval examples/cases.jsonl examples/predictions.jsonl --output report.md
```

Actual output of the first command on the included examples:

```markdown
# Agent Evaluation Report

Offline deterministic scoring of recorded outputs. No model was called and no model judge was used.

Cases: 4 (4 with predictions, case coverage 100.0%)  
Predictions evaluated: 7  
Dataset fingerprint: `c361d335436e8f2d...` (canonical by case id, over expected answers and keywords)

## Summary

| Metric | Value | Basis |
|---|---|---|
| Normalized exact match accuracy (micro, per scored run) | 60.0% | 3/5 scored runs |
| Normalized exact match accuracy (macro, per scored case) | 55.6% | 1.667/3 scored cases |
| Required-keyword coverage (micro, per scored run) | 85.7% | 6/7 scored runs |
| Required-keyword coverage (macro, per scored case) | 75.0% | 3/4 scored cases |
| Case coverage | 100.0% | 4/4 cases |
| Exact-match prediction coverage | 71.4% | 5/7 predictions |
| Required-keyword prediction coverage | 100.0% | 7/7 predictions |
| Latency mean / median / p95 / max | 557.1 / 455.0 / 890.0 / 890.0 ms (n=7 of 7, coverage 100.0%; p95 is the maximum because fewer than 20 latency values were reported) | 7/7 predictions |
| Mean repeatability | 58.3% | 2 repeated group(s) by case, model, and config; 2 singleton group(s) excluded |
| Known tokens | 1040 input, 100 output | input counts on 7/7 predictions, output counts on 7/7 |
| Estimated cost (complete) | $0.2160 | see cost state; unknown totals are never shown as zero |

Required-keyword coverage is recall of required keywords, not accuracy: extra wrong content does not lower it and negation is invisible to it ("not Paris" contains "paris"). Repeatability is output stability across repeated runs of the same case, model, and config, not correctness.

## Per case

| Case | Runs | Exact match | Required-keyword coverage | Repeatability | Distinct outputs | Mean latency |
|---|---:|---:|---:|---:|---:|---:|
| capital-france | 3 | 66.7% | 100.0% | 66.7% | 2 | 495.0 ms |
| study-tip | 2 | n/a | 100.0% | 50.0% | 2 | 867.5 ms |
| math-sum | 1 | 100.0% | 100.0% | n/a | 1 | 300.0 ms |
| fencing-weapon | 1 | 0.0% | 0.0% | n/a | 1 | 380.0 ms |

## Failures

| Case | Run | Problem | Expected | Actual | Missing keywords |
|---|---:|---|---|---|---|
| capital-france | 3 | exact_mismatch | Paris | The capital is Paris | - |
| fencing-weapon | 1 | exact_mismatch, missing_keywords | epee | foil | epee |
```

### Threshold gates for CI

Gates are fractions from 0 to 1 (0.9 means 90%). The report is always
printed; the exit code carries the verdict: `0` evaluated and every gate
passed, `1` a gate failed or was indeterminate, `2` bad input or usage.
Indeterminate means the gate could not be verified: an unmeasured metric,
an incomplete cost total, or partial latency telemetry without an
explicit coverage floor. It exits 1, because "could not verify" must not
look like a pass in CI.

```bash
agent-eval cases.jsonl predictions.jsonl \
  --min-normalized-exact-match 0.85 --min-case-coverage 1.0 \
  --max-p95-latency-ms 2000
# To gate on latency when some predictions report no latency, state the
# telemetry coverage you accept:
agent-eval cases.jsonl predictions.jsonl \
  --max-p95-latency-ms 2000 --min-latency-coverage 0.9
```

Available gates: `--min-normalized-exact-match`,
`--min-required-keyword-coverage`, `--min-case-coverage`,
`--min-repeatability`, `--max-p95-latency-ms` (with optional
`--min-latency-coverage`), and `--max-cost-usd` (which requires both
pricing flags; pass 0 for a side that is explicitly free).

### Comparing two runs or two models

Save a JSON report from a baseline run, then diff a later run against it.
The baseline must be a report from this toolkit on the same dataset:
same case ids, same expected answers, same keywords. If the dataset
changed, the comparison is refused and the changed, added, or removed
cases are named. This is also the clean way to compare models: evaluate
each model in its own file, then compare the reports.

```bash
agent-eval cases.jsonl predictions-v1.jsonl --format json --output baseline.json
agent-eval cases.jsonl predictions-v2.jsonl --compare baseline.json
```

The report gains a table of baseline, current, and delta for accuracy,
required-keyword coverage, case coverage, repeatability, p95 latency,
and cost. Except for case coverage, aggregate deltas are suppressed when
per-case run counts differ, even when the total prediction count is the
same. Descriptive baseline/current values remain visible, with a reason
for non-comparability. Latency and cost additionally require complete
telemetry; repeatability requires matching repeated group and prediction
counts. Different model prices can affect cost even for matched workloads.
Fingerprints establish internal dataset consistency, not authenticated
provenance or a fair experimental setup. Regenerate older baseline reports
with this revision to benefit from corrected repeatability grouping.

### Library use

```python
from eval_toolkit import evaluate, load_records

report = evaluate(load_records("cases.jsonl"),
                  load_records("predictions.jsonl"),
                  input_price_per_1k=0.15, output_price_per_1k=0.60)
print(report["normalized_exact_match_accuracy"], report["failures"])
print(report["cost"])  # state, estimated_total_usd, known_subtotal_usd
```

Omit the prices and cost is unavailable rather than zero. Pass
`strict_exact_match=True` for raw-string comparison.

## Worked experiment (synthetic)

`experiments/` contains a reproducible fault-injection experiment: 36
designed cases across factual, numeric, negation, format, and keyword
categories, answered by two transparent rule-based configurations, one
careful and one deliberately regressed with dropped cases and missing
telemetry. It is not a real LLM benchmark and no model was called. The
careful configuration scores 90.0% normalized exact match (27/30) and
passes all five example gates; the regressed one scores 7.4% (2/27) on
the cases it emitted, fails three gates, and leaves the latency and cost
gates indeterminate because its telemetry is partial. Comparing it
against the careful baseline refuses aggregate deltas, since dropped
cases make the workloads incomparable. Design, reproduction commands,
full results, and the places where the metrics judge wrongly are in
[experiments/EXPERIMENT.md](experiments/EXPERIMENT.md).

## How it works

```text
cases + predictions
  -> load_records   (JSON/JSONL, physical line numbers in errors)
  -> validate       (schema checks with record and field named)
  -> evaluate       (join by id; accuracy, coverage, latency,
                     repeatability, cost completeness)
  -> render         (Markdown / JSON / CSV, optional gates and comparison)
```

- `eval_toolkit/core.py` holds loading, normalization, every metric,
  baseline validation, threshold checks, comparison, and report
  rendering, organized in labeled sections. `eval_toolkit/cli.py` is a
  thin argparse wrapper that maps outcomes to exit codes and protects
  input files from `--output`.
- Report values are raw and unrounded in JSON and CSV. Rounding happens
  only when Markdown renders a value for a human, and never before a
  threshold decision: a p95 of 100.04 ms fails a 100 ms gate.
- Cases with no predictions are reported as failures and counted in case
  coverage, not treated as fatal, so partial runs still produce a useful
  report. Predictions for unknown case ids are an error: silently
  dropping them would hide a broken join.
- The dataset fingerprint is canonical by case id, so reordering the
  cases file does not change it, but changing an expected answer or a
  keyword does. It covers scoring content only, not prompts or other
  extra fields.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite covers token boundaries and the false exact matches they used
to allow, cost completeness states and gates, output-file protection,
baseline validation and matched-dataset enforcement, repeatability
grouping by model and config, partial-latency gates, raw-value threshold
decisions, physical JSONL line numbers, and all three CLI formats. A
GitHub Actions workflow runs the suite on Python 3.10 through 3.13, then
builds a wheel, installs it into a clean virtual environment, and smoke
tests the installed `agent-eval` console script from outside the
repository.

## Limitations

- This scores recorded outputs with shallow deterministic rules. It
  cannot judge whether a long-form answer is actually correct, and it is
  not a substitute for human or model grading on open-ended tasks.
- Required-keyword coverage cannot see negation, contradiction, or extra
  wrong content. "Not Paris, it is London" scores full coverage for the
  keyword "paris".
- Normalized exact match is token equality after folding, not meaning.
  Two correct answers worded differently do not match, and repeatability
  counts them as disagreement for the same reason.
- Repeatability grouping trusts the `model` and `config` labels in the
  predictions file. Runs with no labels group together as unspecified.
  Equal run counts do not prove identical sampling settings or prompt versions.
- Accuracy on a handful of cases has wide error bars. The toolkit reports
  numerators and denominators alongside percentages; it does not compute
  confidence intervals.
- p95 from fewer than 20 latency values is the maximum. The report
  labels it, but it is still one slow run, not a percentile estimate.
- Cost is an estimate from reported token counts and prices you supply,
  not a billing record. If providers report counts differently, the
  estimate inherits that.

## Future work

- Confidence intervals for accuracy on small case sets.
- Per-run latency and cost rows in CSV export.

## License

MIT. Example data is fictional and safe to share.
